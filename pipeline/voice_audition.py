#!/usr/bin/env python3
# ============================================================
# 音色试听样音生成器
#
# 用途：一次生成所有候选音色的样音，人耳直接挑，比看表格准。
#
#   python3 pipeline/voice_audition.py --out /tmp/试听
#
# 每个样音念的是该角色在《红楼梦》里的真实台词，
# 这样听到的就是观众实际会听到的效果。
# ============================================================

import argparse
import asyncio
import subprocess
import sys
import tempfile
from pathlib import Path

import edge_tts

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

# ------------------------------------------------------------
# 候选音色表
#
# 字段：音色ID / 描述 / 语速 / 音调 / 适合的角色
# ------------------------------------------------------------
CANDIDATES = [
    # ---- 普通话标准音 ----
    ("zh-CN-XiaoxiaoNeural", "标准女声·温暖",  "-5%", "-3Hz",  ["月之暗面"]),
    ("zh-CN-XiaoyiNeural",   "标准女声·活泼",  "+8%", "+5Hz",  ["豆包"]),
    ("zh-CN-YunjianNeural",  "标准男声·浑厚",  "-12%", "-15Hz", ["智谱清言"]),
    ("zh-CN-YunxiNeural",    "标准男声·阳光",  "+15%", "+12Hz", ["MiniMax"]),
    ("zh-CN-YunyangNeural",  "标准男声·播报",  "-8%", "-10Hz", ["深度求索"]),
    ("zh-CN-YunxiaNeural",   "标准男声·童声",  "+10%", "+14Hz", ["MiniMax"]),

    # ---- 方言（普通话带口音）----
    ("zh-CN-liaoning-XiaobeiNeural", "东北话·女·幽默", "-5%", "+2Hz",  ["豆包", "月之暗面"]),
    ("zh-CN-shaanxi-XiaoniNeural",   "陕西话·女·爽朗", "+3%", "+3Hz",  ["豆包", "MiniMax"]),

    # ---- 粤语 ----
    ("zh-HK-HiuGaaiNeural",   "粤语·女·亲切", "-5%", "-2Hz",  ["月之暗面", "豆包"]),
    ("zh-HK-HiuMaanNeural",   "粤语·女·活泼", "+5%", "+4Hz",  ["豆包", "MiniMax"]),
    ("zh-HK-WanLungNeural",   "粤语·男·沉稳", "-8%", "-8Hz",  ["深度求索", "智谱清言"]),

    # ---- 台湾国语 ----
    ("zh-TW-HsiaoChenNeural", "台湾国语·女·温柔", "-5%", "-3Hz", ["月之暗面"]),
    ("zh-TW-HsiaoYuNeural",   "台湾国语·女·活泼", "+5%", "+3Hz",  ["豆包"]),
    ("zh-TW-YunJheNeural",    "台湾国语·男·稳重", "-8%", "-6Hz",  ["深度求索", "智谱清言"]),
]

# ------------------------------------------------------------
# MiniMax 语音候选（配了 MINIMAX_API_KEY 才跑）
#
# 字段：voice_id / 描述 / 语速 / 音调 / 适合的角色
# MiniMax 的情感用「提供方参数.情感」控制，见 pipeline/voice_providers.py
# ------------------------------------------------------------
MINIMAX_CANDIDATES = [
    ("female-shaonv",  "MiniMax·少女音·neutral", "+0%", "-3Hz", ["月之暗面"]),
    ("female-shaonv",  "MiniMax·少女音·calm",    "-5%", "-3Hz", ["月之暗面"]),
    ("female-yuehu",   "MiniMax·御姐音·calm",    "-5%", "-6Hz", ["月之暗面", "智谱清言"]),
    ("female-tianmei", "MiniMax·甜美音·happy",   "+3%", "+2Hz", ["豆包"]),
    ("male-qn-qingse", "MiniMax·青涩男声·calm",  "-5%", "-4Hz", ["MiniMax", "智谱清言"]),
    ("presenter_male", "MiniMax·播报男声·neutral", "-8%", "-6Hz", ["深度求索"]),
]

# 角色 → 真实台词（用红楼梦里的，观众听到的就是这个）
LINES = {
    "深度求索": "一、贾史王薛四大家族构成的社交网络——",
    "月之暗面": "根据原文第一回，甄士隐与贾雨村互为镜像——",
    "豆包":     "林妹妹真的好需要有人疼呀～说白了就是寄人篱下的孤独",
    "智谱清言": "从阶级角度看是制度悲剧，但从人性角度看是情感悲剧。你怎么看？",
    "MiniMax":  "想象一下！大观园其实是一个梦境乐园！！！",
}


async def synth(text: str, voice: str, rate: str, pitch: str, out_mp3: Path):
    comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    await comm.save(str(out_mp3))


def to_wav(mp3: Path, wav: Path):
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(mp3), "-ar", "24000", "-ac", "1", str(wav)],
        capture_output=True, check=True,
    )


def duration(path: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True,
    )
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/tmp/音色试听")
    ap.add_argument("--role", default=None, help="只试听某个角色的候选")
    ap.add_argument("--provider", default="edge-tts",
                    help="edge-tts（默认）| minimax")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    print(f"🎤 生成试听样音 → {out}\n")

    if args.provider == "minimax":
        return _audition_minimax(args, out)

    total = 0
    for voice, desc, rate, pitch, roles in CANDIDATES:
        if args.role and args.role not in roles:
            continue
        role = args.role or roles[0]
        text = LINES[role]
        safe = voice.replace("Neural", "").replace("-", "_")
        wav = out / f"{role}__{safe}__{desc.replace('/', '_')}.wav"

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
            mp3 = Path(tf.name)
        try:
            asyncio.run(synth(text, voice, rate, pitch, mp3))
            to_wav(mp3, wav)
        except Exception as e:
            print(f"  ❌ {voice:<34} {e}")
            mp3.unlink(missing_ok=True)
            continue
        mp3.unlink(missing_ok=True)

        d = duration(wav)
        total += 1
        print(f"  ✅ {role:<6} {voice:<34} {desc:<16} {rate:>5} {pitch:>6}  {d:.1f}s")

    print(f"\n共 {total} 个样音。先听一遍，再定角色分配。")

    # 写个清单，方便对照
    idx = out / "试听清单.txt"
    lines = ["《打标室的日常》· 音色试听清单", "=" * 60, ""]
    for f in sorted(out.glob("*.wav")):
        lines.append(f"{f.name}    ({duration(f):.1f}s)")
    idx.write_text("\n".join(lines), encoding="utf-8")
    print(f"清单 → {idx}")


def _audition_minimax(args, out: Path):
    """试听 MiniMax 语音（需 MINIMAX_API_KEY / MINIMAX_GROUP_ID）"""
    from pipeline import voice_providers as vp

    keys = vp.load_keys()
    if not (keys["minimax_api_key"] and keys["minimax_group_id"]):
        print("❌ 没配 MiniMax 凭据，跳过。设置方式：")
        print("   export MINIMAX_API_KEY=你的key")
        print("   export MINIMAX_GROUP_ID=你的group id")
        return 1

    total = 0
    for voice, desc, rate, pitch, roles in MINIMAX_CANDIDATES:
        if args.role and args.role not in roles:
            continue
        role = args.role or roles[0]
        text = LINES[role]
        emotion = "neutral"
        if "·" in desc:
            emotion = desc.split("·")[-1]
        safe = voice.replace("-", "_")
        wav = out / f"{role}__{safe}__{desc.replace('/', '_')}.wav"
        v = {
            "提供方": "minimax",
            "音色": voice,
            "语速": rate,
            "音调": pitch,
            "提供方参数": {"情感": emotion},
        }
        try:
            vp.synthesize(text, v, wav)
        except Exception as e:
            print(f"  ❌ {voice:<20} {desc:<26} {e}")
            continue
        d = duration(wav)
        total += 1
        print(f"  ✅ {role:<6} {voice:<20} {desc:<26} {rate:>5} {pitch:>6}  {d:.1f}s")

    print(f"\n共 {total} 个样音。先听一遍，再定角色分配。")
    return 0


if __name__ == "__main__":
    main()
