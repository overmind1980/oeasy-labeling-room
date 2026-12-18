#!/usr/bin/env python3
# ============================================================
# 配音生成器 · edge-tts（微软免费语音，免 API Key）
#
# 用法：
#   python3 pipeline/tts_generator.py --episode episodes_output/红楼梦
#
# 输入：剧本/台词本.txt  +  config/角色/*.yaml（配音段）
# 输出：镜头N/配音.wav  +  剧本/配音时长.json
#
# 依赖：pip3 install -U edge-tts   （需 7.4+ 版本，旧版会 403）
# ============================================================

import asyncio
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.roles import default_emotion, load_roles, voice_cfg  # noqa: E402
from pipeline.voice_providers import apply_emotion  # noqa: E402

# 台词本里可能出现的角色写法 → 角色标识（中文）
# 台词本现在直接写中文标识（深度求索/月之暗面/豆包/智谱清言/MiniMax），
# 这里保留英文旧代号做兼容，老台词本不用重写也能跑。
ROLE_ALIASES = {
    "DEEPSEEK": "深度求索",
    "KIMI": "月之暗面",
    "DOUBAO": "豆包",
    "ZHIPU": "智谱清言",
    "ZHIPUQUINGYAN": "智谱清言",
    "MINIMAX": "MiniMax",
    "SILENCE": "",
    "无": "",
    "静默": "",
}


def normalize_role(raw: str) -> str:
    """台词本里的角色写法 → 角色标识（中文）；空串表示这镜没台词"""
    s = (raw or "").strip()
    if not s:
        return ""
    if s in ROLE_ALIASES:
        return ROLE_ALIASES[s]
    if s.upper() in ROLE_ALIASES:
        return ROLE_ALIASES[s.upper()]
    # 已经是中文标识
    return s


def load_shot_folders(topic: str = "") -> dict:
    """
    从 config/剧集/{题目}.yaml 读「镜头N → 文件夹名」映射。
    台词本里写「镜头2」，实际文件夹叫「002_深度求索_特写」。

    题目为空时，扫描 config/剧集/ 下所有集，取第一个有镜头的。
    """
    import yaml

    ep_dir = ROOT / "config" / "剧集"
    if not ep_dir.exists():
        return {}

    topics = [topic] if topic else []
    if not topics:
        topics = [p.stem for p in sorted(ep_dir.glob("*.yaml"))
                  if not p.stem.startswith("_")]

    for t in topics:
        path = ep_dir / f"{t}.yaml"
        if not path.exists():
            continue
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        shots = data.get("镜头") or []
        if shots:
            return {f"镜头{s['序号']}": s["文件夹"] for s in shots}
    return {}


def resolve_folder(shot: str, mapping: dict) -> str:
    """镜头2 → 002_深度求索_特写；没有映射就退回「镜头2」"""
    return mapping.get(shot, shot)


def load_voice_cfg(ident: str) -> dict:
    """
    从 config/角色/{角色}.yaml 的「配音」段读 edge-tts 音色配置。

    ⚠️ 硬约束：音色/语速/音调三项必须写全，缺任何一项直接报错退出，
       不做静默兜底——否则某个角色会悄悄用别人的声音，harness 就失控了。
    """
    return voice_cfg(ident)


def parse_lines(lines_path: Path) -> list:
    """解析台词本：镜头N | 角色 | 台词"""
    shots = []
    for raw in lines_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(">") or line.startswith("---"):
            continue
        m = re.match(r"^(镜头\d+)\s*\|\s*([^|]+?)\s*\|\s*(.*)$", line)
        if not m:
            continue
        shot, role, text = m.group(1), normalize_role(m.group(2)), m.group(3).strip()
        shots.append({"shot": shot, "role": role, "text": text})
    return shots


def parse_emotions(lines_path: Path) -> dict:
    """
    解析情绪本：镜头N | 角色 | 情绪 → {镜头N: 情绪名}

    文件不存在就返回空 dict——情绪是增强项，
    没有情绪本时按角色默认情绪走，不影响旧集。
    """
    out = {}
    if not lines_path.exists():
        return out
    for raw in lines_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(">") or line.startswith("---"):
            continue
        m = re.match(r"^(镜头\d+)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*$", line)
        if m:
            out[m.group(1)] = m.group(3).strip()
    return out


def probe_duration(path: Path) -> float:
    """用 ffprobe 拿真实时长（秒）"""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, timeout=30
        )
        return round(float(out.stdout.strip()), 2)
    except Exception:
        return 0.0


async def synth(text: str, voice: str, rate: str, pitch: str, out_mp3: Path,
                volume: str = "+0%"):
    import edge_tts
    # 兜底：剥离模板元信息。即使台词本里残留了【观点角度：xxx】，
    # harness 框架层也不让 edge-tts 念这些括号标记。
    from pipeline.lines_engine import strip_template_meta
    text = strip_template_meta(text) or text
    if not text.strip():
        raise ValueError("台词为空，无法合成")
    com = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, volume=volume)
    await com.save(str(out_mp3))


def synthesize_with_provider(text: str, v: dict, out_wav: Path) -> tuple:
    """
    按角色配置选择语音提供方，合成到 wav。

    ============ 分发 + 降级 ============
    1. 角色 YAML 的「提供方」决定用哪个引擎（注册表在 voice_providers.py）
    2. 角色配了「升级提供方」且本地有火山凭据 → 优先用升级提供方
    3. 任何一步失败 → 打印警告，回落到 edge-tts（不中断整集）

    返回 (实际用的提供方, 是否走了回落)
    """
    import tempfile

    from pipeline import voice_providers as vp

    provider = v.get("提供方", "edge-tts")
    upgrade = v.get("升级提供方")

    def _fallback(reason: str):
        print(f"   ⚠️ {reason}，回落到 edge-tts")
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
            mp3 = Path(tf.name)
        try:
            asyncio.run(synth(text, v["音色"], v["语速"], v["音调"], mp3,
                              v.get("音量", "+0%")))
            to_wav(mp3, out_wav)
        finally:
            mp3.unlink(missing_ok=True)
        return "edge-tts", True

    # ---- 优先尝试升级提供方 ----
    if upgrade:
        try:
            from pipeline import voice_volcengine as volc
            if volc.is_available():
                out_wav = Path(out_wav)
                out_wav.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
                    mp3 = Path(tf.name)
                try:
                    volc.synthesize(text, v.get("升级音色") or "", mp3)
                    to_wav(mp3, out_wav)
                finally:
                    mp3.unlink(missing_ok=True)
                return upgrade, False
        except Exception as e:
            return _fallback(f"火山语音调用失败（{e}）")

    # ---- 按角色配置走注册的提供方 ----
    if provider == "edge-tts":
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
            mp3 = Path(tf.name)
        try:
            asyncio.run(synth(text, v["音色"], v["语速"], v["音调"], mp3,
                              v.get("音量", "+0%")))
            to_wav(mp3, out_wav)
        finally:
            mp3.unlink(missing_ok=True)
        return provider, False

    try:
        used = vp.synthesize(text, v, out_wav)
        return used, False
    except Exception as e:
        return _fallback(f"{provider} 语音调用失败（{e}）")


def to_wav(mp3: Path, wav: Path):
    """转成 wav（剪映/ffmpeg 通用），单声道 24kHz"""
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(mp3),
         "-ar", "24000", "-ac", "1", str(wav)],
        check=True, timeout=60
    )


def synthesize_one(text: str, role: str, out_wav: Path) -> float:
    """
    单条配音（Flask 后台任务复用这个）。

    role 传角色标识（深度求索/月之暗面/豆包/智谱清言/MiniMax），
    也兼容旧英文代号（DEEPSEEK/KIMI/...）。
    返回真实时长（秒）。
    """
    ident = normalize_role(role)
    if not ident:
        raise SystemExit(f"❌ 角色「{role}」不存在，无法配音")
    v = load_voice_cfg(ident)

    out_wav = Path(out_wav)
    out_wav.parent.mkdir(parents=True, exist_ok=True)

    synthesize_with_provider(text, v, out_wav)

    return probe_duration(out_wav)


def generate_all(episode_dir: str, topic: str, emit=None, only_folder: str = None):
    """
    生成全部配音，每生成一条 emit 一条事件。

    事件流：
      {"type": "start", "topic": "红楼梦", "total": 7}
      {"type": "voice_start", "seq": 1, "total": 7, "shot": "镜头1", "folder": "001_...",
       "role": "深度求索", "emotion": "平静", "音色": "晓晓 · 女 · 青年 · 温柔"}
      {"type": "voice_done", "seq": 1, "shot": "镜头1", "file": "001_.../配音.wav",
       "duration": 3.8, "provider": "edge-tts", "dt_ms": 1234, "skipped": false, "error": null}
      {"type": "done", "total": 7, "ok": 6, "total_duration": 28.3,
       "files": ["001_.../配音.wav", ...]}
    """
    import time as _time
    ep = Path(episode_dir)
    lines_path = ep / "剧本" / "台词本.txt"
    if not lines_path.exists():
        raise SystemExit(f"❌ 找不到台词本：{lines_path}")

    shots = parse_lines(lines_path)
    emo_map = parse_emotions(ep / "剧本" / "情绪本.txt")
    folder_map = load_shot_folders(topic)

    results = []
    n_total = len(shots)
    if emit:
        emit({"type": "start", "topic": topic, "total": n_total})

    seq = 0
    for s in shots:
        seq += 1
        shot, role, text = s["shot"], s["role"], s["text"]
        folder = resolve_folder(shot, folder_map)

        # 只跑某个镜头（调试用）
        if only_folder and folder != only_folder:
            continue

        shot_dir = ep / folder
        shot_dir.mkdir(parents=True, exist_ok=True)

        # 无台词镜头跳过
        if not role:
            if emit:
                emit({"type": "voice_start", "seq": seq, "total": n_total,
                      "shot": shot, "folder": folder, "role": "", "skipped": True})
                emit({"type": "voice_done", "seq": seq, "shot": shot, "folder": folder,
                      "skipped": True})
            results.append({"shot": shot, "folder": folder, "role": "",
                            "text": text, "skipped": True, "duration": 0})
            continue

        cfg = load_voice_cfg(role)
        emo_name = emo_map.get(shot) or default_emotion(role)
        cfg = apply_emotion(cfg, emo_name)
        wav = shot_dir / "配音.wav"

        if emit:
            emit({
                "type": "voice_start",
                "seq": seq, "total": n_total,
                "shot": shot, "folder": folder, "role": role,
                "emotion": emo_name,
                "音色": f"{cfg['音色名称']} · {cfg['性别']} · {cfg['年龄段']}",
                "语速": cfg['语速'], "音调": cfg['音调'],
                "台词预览": text[:24] + ("…" if len(text) > 24 else ""),
            })

        t0 = _time.monotonic()
        try:
            provider, _ = synthesize_with_provider(text, cfg, wav)
            dur = probe_duration(wav)
            dt_ms = int((_time.monotonic() - t0) * 1000)
            if emit:
                emit({"type": "voice_done", "seq": seq, "shot": shot,
                      "folder": folder, "file": f"{folder}/配音.wav",
                      "duration": dur, "provider": provider,
                      "dt_ms": dt_ms, "skipped": False, "error": None})
            results.append({
                "shot": shot, "folder": folder, "role": role, "text": text,
                "音色": cfg["音色"], "语速": cfg["语速"], "音调": cfg["音调"],
                "情绪": emo_name, "提供方": provider,
                "file": f"{folder}/配音.wav", "duration": dur,
            })
        except Exception as e:
            dt_ms = int((_time.monotonic() - t0) * 1000)
            if emit:
                emit({"type": "voice_done", "seq": seq, "shot": shot,
                      "folder": folder, "skipped": False, "error": str(e),
                      "dt_ms": dt_ms})
            results.append({"shot": shot, "folder": folder, "role": role,
                            "text": text, "error": str(e), "duration": 0})

    # 写时长清单
    out_json = ep / "剧本" / "配音时长.json"
    out_json.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    ok = sum(1 for r in results if r.get("duration", 0) > 0)
    total_dur = sum(r.get("duration", 0) for r in results)
    if emit:
        files = [f"{r['folder']}/配音.wav" for r in results if r.get("duration", 0) > 0]
        emit({"type": "done", "total": n_total, "ok": ok,
              "total_duration": round(total_dur, 2), "files": files})

    return results


def main():
    ep = Path(sys.argv[sys.argv.index("--episode") + 1]) if "--episode" in sys.argv \
        else ROOT / "episodes_output" / "红楼梦"
    topic = sys.argv[sys.argv.index("--topic") + 1] if "--topic" in sys.argv else ep.name

    lines_path = ep / "剧本" / "台词本.txt"
    if not lines_path.exists():
        print(f"❌ 找不到台词本：{lines_path}")
        sys.exit(1)

    shots = parse_lines(lines_path)
    emo_map = parse_emotions(ep / "剧本" / "情绪本.txt")
    folder_map = load_shot_folders(topic)
    print(f"📖 台词本：{lines_path}")
    if emo_map:
        print(f"🎭 情绪本：解析到 {len(emo_map)} 条情绪")
    print(f"🎬 解析到 {len(shots)} 条台词\n")

    results = []
    for s in shots:
        shot, role, text = s["shot"], s["role"], s["text"]
        folder = resolve_folder(shot, folder_map)
        shot_dir = ep / folder
        shot_dir.mkdir(parents=True, exist_ok=True)

        if not role:
            print(f"  ⏭️  {shot} 跳过（无台词）")
            results.append({"shot": shot, "folder": folder, "role": "", "text": text,
                            "skipped": True, "duration": 0})
            continue

        cfg = load_voice_cfg(role)

        # ---- 情绪叠加到配音参数 ----
        # 优先用情绪本（episode_builder 已写入：显式指定或自动推断的结果）
        emo_name = emo_map.get(shot) or default_emotion(role)
        cfg = apply_emotion(cfg, emo_name)

        wav = shot_dir / "配音.wav"

        print(f"  🎤 {shot} → {folder}")
        print(f"     角色 {role}（{cfg['音色名称']}·{cfg['性别']}·{cfg['年龄段']}）")
        print(f"     音色 {cfg['音色']} | 语速 {cfg['语速']} | 音调 {cfg['音调']}")
        print(f"     情绪 {emo_name}")
        print(f"     台词 {text[:28]}{'…' if len(text) > 28 else ''}")

        try:
            provider, _ = synthesize_with_provider(text, cfg, wav)
            dur = probe_duration(wav)
            print(f"     ✅ {wav.name}  {dur}秒  [{provider}]\n")
            results.append({
                "shot": shot, "folder": folder, "role": role, "text": text,
                "音色": cfg["音色"], "语速": cfg["语速"], "音调": cfg["音调"],
                "情绪": emo_name,
                "提供方": provider,
                "file": f"{folder}/配音.wav", "duration": dur,
            })
        except Exception as e:
            print(f"     ❌ 失败：{e}\n")
            results.append({"shot": shot, "folder": folder, "role": role, "text": text,
                            "error": str(e), "duration": 0})

    # 写时长清单（后续分镜/剪映草稿要用）
    out_json = ep / "剧本" / "配音时长.json"
    out_json.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    total = sum(r.get("duration", 0) for r in results)
    ok = sum(1 for r in results if r.get("duration", 0) > 0)
    print("=" * 56)
    print(f"✅ 完成 {ok}/{len(results)} 条配音")
    print(f"⏱️  台词总时长：{total:.1f} 秒")
    print(f"📄 时长清单：{out_json}")


if __name__ == "__main__":
    main()
