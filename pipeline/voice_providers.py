#!/usr/bin/env python3
# ============================================================
# 配音提供方插件表
#
# ============ 为什么做成插件 ============
#
# 之前配音是「写死 edge-tts」，角色 YAML 的「音色/语速/音调」三件套就是
# edge-tts 的参数。想换 MiniMax 语音、火山豆包、OpenAI 或本地克隆模型，
# 就得改 tts_generator 的核心代码——每换一次动一次，越改越脆。
#
# 现在：每个提供方一个函数，注册到 PROVIDERS 里。
# 角色 YAML 写「提供方: minimax」，tts_generator 按名字分发，核心不再动。
#
# ============ 角色 YAML 里怎么写 ============
#
#   配音:
#     提供方: minimax          # edge-tts（默认）| minimax | volcengine
#     音色: female-shaonv      # 提供方各自的音色标识
#     语速: "+0%"              # edge-tts: 百分比；minimax: 转成 speed 倍率
#     音调: "-3Hz"             # edge-tts: Hz；minimax: 转成 pitch 档位
#     提供方参数:              # 可选，提供方专属参数
#       情感: calm
#       模型: speech-02-hd
#
# ============ 密钥从哪来 ============
#
# 环境变量（推荐）：
#   export MINIMAX_API_KEY=...       export MINIMAX_GROUP_ID=...
#   export MINIMAX_API_HOST=api.minimaxi.com   # 国际版用 api.minimax.io
#   export VOLC_TTS_API_KEY=...       export VOLC_TTS_RESOURCE_ID=...
#
# 或本地文件 config/voice_keys.local.yaml（已被 .gitignore 覆盖）。
#
# ============ 降级策略 ============
#
# 任何提供方调用失败 → 打警告 → 回落到 edge-tts，不中断整集。
# 理由：配音失败不该让一整集 20~30 秒的片子和视频素材全部作废。
# ============================================================

import json
import os
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent.parent


# ----------------------------------------------------------------
# 凭据
# ----------------------------------------------------------------
def load_keys() -> dict:
    """
    读本地密钥文件（不读环境变量，环境变量由各 provider 自己读）。

    优先级：环境变量 > config/voice_keys.local.yaml
    """
    keys = {}
    env = os.environ

    def _get(*names):
        for n in names:
            v = env.get(n, "").strip()
            if v:
                return v
        return ""

    keys["minimax_api_key"] = _get("MINIMAX_API_KEY")
    keys["minimax_group_id"] = _get("MINIMAX_GROUP_ID")
    keys["minimax_api_host"] = _get("MINIMAX_API_HOST") or "api.minimaxi.com"
    keys["volc_api_key"] = _get("VOLC_TTS_API_KEY")
    keys["volc_resource_id"] = _get("VOLC_TTS_RESOURCE_ID")

    f = ROOT / "config" / "voice_keys.local.yaml"
    if f.exists():
        try:
            import yaml
            d = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            keys["minimax_api_key"] = keys["minimax_api_key"] or str(d.get("minimax_api_key") or "").strip()
            keys["minimax_group_id"] = keys["minimax_group_id"] or str(d.get("minimax_group_id") or "").strip()
            keys["minimax_api_host"] = keys["minimax_api_host"] or str(d.get("minimax_api_host") or "").strip()
            keys["volc_api_key"] = keys["volc_api_key"] or str(d.get("volc_api_key") or "").strip()
            keys["volc_resource_id"] = keys["volc_resource_id"] or str(d.get("volc_resource_id") or "").strip()
        except Exception:
            pass

    return keys


# ----------------------------------------------------------------
# 参数换算
# ----------------------------------------------------------------
def parse_rate(rate: str) -> float:
    """'+5%' → 1.05；'105%' → 1.05；'1.05' → 1.05"""
    s = str(rate or "").strip().rstrip("%")
    try:
        v = float(s)
    except ValueError:
        return 1.0
    if v > 100:            # 105% 这种写法
        return v / 100.0
    if v > 3:              # 120% 这种写法
        return v / 100.0
    return v               # 1.05 倍率写法


def parse_pitch(pitch: str) -> int:
    """'-3Hz' → -3；'-3' → -3（minimax 档位 -12~12）"""
    s = str(pitch or "").strip().replace("Hz", "").replace("hz", "")
    try:
        return int(round(float(s)))
    except ValueError:
        return 0


def _to_wav(src: Path, dst: Path):
    import subprocess
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(src), "-ar", "24000", "-ac", "1", str(dst)],
        check=True, timeout=120,
    )


# ----------------------------------------------------------------
# 情绪 → 韵律 / emotion 参数
# ----------------------------------------------------------------
def _pct(base: str, delta: str) -> str:
    """
    百分比叠加：base "+8%" + delta "+12%" → "+20%"；"-2%" + "-8%" → "-10%"
    """
    def _num(x):
        s = str(x or "0").strip().rstrip("%")
        try:
            return float(s)
        except ValueError:
            return 0.0
    total = _num(base) + _num(delta)
    return f"{total:+.0f}%"


def _hz(base: str, delta: str) -> str:
    """音调叠加："-15Hz" + "+8Hz" → "-7Hz" """
    def _num(x):
        s = str(x or "0").strip().replace("Hz", "").replace("hz", "")
        try:
            return float(s)
        except ValueError:
            return 0.0
    total = _num(base) + _num(delta)
    return f"{total:+.0f}Hz"


def apply_emotion(v: dict, emotion: str) -> dict:
    """
    把情绪叠加到角色的配音参数上，返回新的参数副本。

    · edge-tts：情绪 → 语速/音调/音量偏移（它没有真正的情感标签，
      只能靠这三个物理量近似——所以「生气」会更快更响，「心疼」更慢更轻）
    · minimax：情绪 → 真正的 emotion 参数（happy/sad/angry/calm…）
    """
    from pipeline.roles import emotion_cfg

    if not emotion:
        return v

    e = emotion_cfg(emotion)
    out = dict(v)
    out["情绪"] = emotion

    if out.get("提供方") == "edge-tts":
        edge = e.get("edge") or {}
        out["语速"] = _pct(out.get("语速", "+0%"), edge.get("语速", "+0%"))
        out["音调"] = _hz(out.get("音调", "+0Hz"), edge.get("音调", "+0Hz"))
        out["音量"] = edge.get("音量", "+0%")
    else:
        # 其它提供方：情绪走「提供方参数.情感」
        params = dict(out.get("提供方参数") or {})
        params["情感"] = e.get("minimax") or params.get("情感") or "neutral"
        out["提供方参数"] = params

    return out


# ----------------------------------------------------------------
# 提供方实现
# ----------------------------------------------------------------
def _edge_tts(text: str, v: dict, out_wav: Path):
    """微软 edge-tts：免费免 Key，普通话/方言/多语种"""
    import asyncio
    import tempfile
    import edge_tts

    async def run():
        comm = edge_tts.Communicate(
            text, v["音色"],
            rate=v["语速"], pitch=v["音调"],
            volume=v.get("音量", "+0%"),
        )
        await comm.save(str(mp3))

    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
        mp3 = Path(tf.name)
    try:
        asyncio.run(run())
        _to_wav(mp3, out_wav)
    finally:
        mp3.unlink(missing_ok=True)


def _minimax(text: str, v: dict, out_wav: Path):
    """
    MiniMax 语音合成 T2A v2（海螺 AI 语音）。

    接口：POST https://{host}/v1/t2a_v2?GroupId={group_id}
    返回 data.audio 是十六进制字符串，解码后是 mp3。

    音色用 MiniMax 的 system voice id，例如：
      female-shaonv / female-yuehu / male-qn-qingse / presenter_male
    情感 emotion：happy / sad / angry / calm / surprised / neutral / shy / disgusted / fearful / aroused
    """
    import tempfile

    keys = load_keys()
    if not keys["minimax_api_key"] or not keys["minimax_group_id"]:
        raise RuntimeError("没配置 MiniMax 凭据（MINIMAX_API_KEY / MINIMAX_GROUP_ID）")

    host = keys["minimax_api_host"].rstrip("/")
    url = f"https://{host}/v1/t2a_v2?GroupId={keys['minimax_group_id']}"

    extra = v.get("提供方参数") or {}
    voice_setting = {
        "voice_id": v["音色"],
        "speed": float(extra.get("速度", parse_rate(v["语速"]))),
        "vol": float(extra.get("音量", 1.0)),
        "pitch": int(extra.get("音调档位", parse_pitch(v["音调"]))),
    }
    if extra.get("情感"):
        voice_setting["emotion"] = extra["情感"]

    payload = {
        "model": extra.get("模型", "speech-02-hd"),
        "text": text,
        "stream": False,
        "voice_setting": voice_setting,
        "audio_setting": {
            "sample_rate": int(extra.get("采样率", 32000)),
            "bitrate": int(extra.get("码率", 128000)),
            "format": "mp3",
            "channel": 1,
        },
    }
    if extra.get("语种增强"):
        payload["language_boost"] = extra["语种增强"]

    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {keys['minimax_api_key']}")

    with urllib.request.urlopen(req, timeout=90) as r:
        resp = json.loads(r.read().decode("utf-8"))

    base = resp.get("base_resp") or {}
    if base.get("status_code") not in (0, None):
        raise RuntimeError(f"MiniMax 返回错误：{base.get('status_code')} {base.get('status_msg')}")

    hex_audio = ((resp.get("data") or {}).get("audio") or "")
    if not hex_audio:
        raise RuntimeError(f"MiniMax 没返回音频：{json.dumps(resp, ensure_ascii=False)[:200]}")

    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
        mp3 = Path(tf.name)
    try:
        mp3.write_bytes(bytes.fromhex(hex_audio))
        _to_wav(mp3, out_wav)
    finally:
        mp3.unlink(missing_ok=True)


def _volcengine(text: str, v: dict, out_wav: Path):
    """火山引擎豆包语音（大模型音色）"""
    from pipeline import voice_volcengine as volc

    extra = v.get("提供方参数") or {}
    voice_type = extra.get("音色类型") or v["音色"]
    out_wav = Path(out_wav)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    volc.synthesize(
        text, voice_type, out_wav,
        speed=float(extra.get("速度", 1.0)),
        volume=float(extra.get("音量", 1.0)),
        pitch=float(extra.get("音调档位", 1.0)),
        # 方言：方言灿灿 BV704_streaming 传 zh_chengdu 就是成都话。
        # 角色 YAML 里写「提供方参数.方言: zh_chengdu」即可。
        language=extra.get("方言", ""),
    )


# ----------------------------------------------------------------
# 注册表
# ----------------------------------------------------------------
PROVIDERS = {
    "edge-tts": _edge_tts,
    "minimax": _minimax,
    "volcengine": _volcengine,
}


def available_providers() -> list:
    """当前环境里真的能用的提供方（其余的列出来但标灰）"""
    keys = load_keys()
    ok = ["edge-tts"]
    if keys["minimax_api_key"] and keys["minimax_group_id"]:
        ok.append("minimax")
    if keys["volc_api_key"]:
        ok.append("volcengine")
    return ok


def synthesize(text: str, v: dict, out_wav: Path) -> str:
    """
    按角色配置调用对应提供方，返回实际使用的提供方名。

    失败抛异常（由 tts_generator 决定回落）。
    """
    provider = v.get("提供方", "edge-tts")
    fn = PROVIDERS.get(provider)
    if fn is None:
        raise RuntimeError(
            f"未知提供方 {provider!r}，可用：{'、'.join(PROVIDERS)}"
        )
    fn(text, v, out_wav)
    return provider


if __name__ == "__main__":
    print("=" * 56)
    print("配音提供方状态")
    print("=" * 56)
    keys = load_keys()
    print(f"edge-tts    ✅ 永远可用（免 Key）")
    print(f"minimax     {'✅' if keys['minimax_api_key'] and keys['minimax_group_id'] else '⚠️  缺 MINIMAX_API_KEY / MINIMAX_GROUP_ID'}")
    print(f"volcengine  {'✅' if keys['volc_api_key'] else '⚠️  缺 VOLC_TTS_API_KEY'}")
    print(f"\n可用：{'、'.join(available_providers())}")
