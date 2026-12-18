#!/usr/bin/env python3
# ============================================================
# 方言试听台 · 一次听遍所有方言音色
#
# ============ 为什么要这个脚本 ============
#
# 2026-12-18 踩坑：
#   之前有人做了一批「西南话对比」试听，文件名写着「川渝词版」，
#   听起来却不是四川话。原因：
#
#   ❌ 那批全部是 edge-tts 生成的（采样率 24000Hz = edge-tts 的特征，
#      MiniMax 默认是 32000Hz；而且当时 MiniMax 凭据根本没配）。
#   ❌ edge-tts 的中文方言【只有东北话和陕西话】，根本没有四川话。
#      用普通音色念「巴适得板」= 念四川【词】但用普通话【发音】，
#      所以听着特别别扭。
#
#   ✅ 真正有川渝话音色的只有火山豆包（官方文档「方言」段）：
#      重庆小伙 BV019 / 四川甜妹儿 BV221 / 重庆幺妹儿 BV423 /
#      方言灿灿 BV704 + language=zh_chengdu
#
# ============ 怎么用 ============
#
#   # 1. 先看有哪些方言可用（不需要 key）
#   python3 pipeline/dialect_audition.py --list
#
#   # 2. 配了火山凭据 → 生成真方言试听
#   export VOLC_TTS_API_KEY=xxx
#   export VOLC_TTS_RESOURCE_ID=xxx
#   python3 pipeline/dialect_audition.py --text "巴适得板！"
#
#   # 3. 没配凭据 → 只生成 edge-tts 能做的（东北/陕西/普通话）
#   #    并明确告诉你「川渝话做不到」，不拿假的糊弄
#   python3 pipeline/dialect_audition.py
#
# 输出目录：配音试听/方言对比/
# ============================================================

import argparse
import asyncio
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline import voice_volcengine as volc  # noqa: E402

OUT_DIR = ROOT / "配音试听" / "方言对比"

# ----------------------------------------------------------------
# 台词：默认就是用户点名的那句
# ----------------------------------------------------------------
DEFAULT_TEXTS = [
    "巴适得板，这个大观园安逸得很哦！",
    "你说得对，我晓得晓得。",
]

# ----------------------------------------------------------------
# edge-tts 能做的方言（就这两个，没有四川话）
# ----------------------------------------------------------------
EDGE_DIALECTS = {
    "普通话女声": "zh-CN-XiaoxiaoNeural",
    "普通话男声": "zh-CN-YunxiNeural",
    "陕西话女声": "zh-CN-shaanxi-XiaoniNeural",
    "东北话女声": "zh-CN-liaoning-XiaobeiNeural",
}

# edge-tts 里【真的是方言】的（其余是普通话）
EDGE_REAL_DIALECTS = {"陕西话女声", "东北话女声"}


def edge_tts_wav(text: str, voice: str, out_wav: Path) -> float:
    """用 edge-tts 合成，存成 24kHz 单声道 wav，返回时长"""
    import edge_tts

    async def run():
        mp3 = Path(tempfile.mktemp(suffix=".mp3"))
        try:
            await edge_tts.Communicate(text, voice).save(str(mp3))
            out_wav.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", str(mp3),
                 "-ar", "24000", "-ac", "1", str(out_wav)],
                check=True, timeout=120,
            )
        finally:
            mp3.unlink(missing_ok=True)

    asyncio.run(run())
    return _duration(out_wav)


def volc_wav(text: str, voice_type: str, out_wav: Path, language: str = "") -> float:
    """用火山豆包合成，存成 24kHz 单声道 wav，返回时长"""
    tmp = Path(tempfile.mktemp(suffix=".mp3"))
    try:
        volc.synthesize(text, voice_type, tmp, language=language)
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(tmp),
             "-ar", "24000", "-ac", "1", str(out_wav)],
            check=True, timeout=120,
        )
    finally:
        tmp.unlink(missing_ok=True)
    return _duration(out_wav)


def _duration(wav: Path) -> float:
    r = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(wav)], text=True,
    )
    return float(r.strip())


def list_available() -> int:
    print("=" * 62)
    print("方言能力总览")
    print("=" * 62)
    print("\n【edge-tts】免费免 Key —— 但中文方言只有这两个：")
    for name, v in EDGE_DIALECTS.items():
        tag = "（真方言）" if name in EDGE_REAL_DIALECTS else "（普通话）"
        print(f"   {name:<12} {v}{tag}")
    print("\n   ⚠️ edge-tts 【没有四川话/川渝话】。")
    print("      用普通话音色念「巴适得板」只是念四川词、念的仍是普通话发音，")
    print("      所以听感上「不像四川话」——这是引擎能力上限，不是词写得不对。")

    print("\n【火山豆包】需要 API Key —— 这里才有真川渝话：")
    for name, spec in volc.DIALECT_VOICES.items():
        lang = f" / {spec['language']}" if spec["language"] else ""
        print(f"   {name:<14} {spec['voice_type']}{lang}")
    print("\n   开启方式：")
    print("     export VOLC_TTS_API_KEY=xxx")
    print("     export VOLC_TTS_RESOURCE_ID=xxx")
    print("     python3 pipeline/voice_volcengine.py --check")
    print(f"\n当前凭据状态：{'✅ 已配置' if volc.is_available() else '❌ 未配置（只能跑 edge-tts）'}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="方言试听台")
    ap.add_argument("--list", action="store_true", help="只看有哪些方言可用")
    ap.add_argument("--text", default="", help="要念的台词（默认两句）")
    ap.add_argument("--only", default="", help="只跑名字里含这个字的音色")
    ap.add_argument("--out", default="", help="输出目录")
    args = ap.parse_args()

    if args.list:
        return list_available()

    texts = [args.text] if args.text else DEFAULT_TEXTS
    out_dir = Path(args.out) if args.out else OUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"台词：{texts[0]}")
    print(f"输出：{out_dir}\n")

    made = []

    # ---- edge-tts 部分 ----
    print("── edge-tts（免费；只有东北话/陕西话）──")
    for name, voice in EDGE_DIALECTS.items():
        if args.only and args.only not in name:
            continue
        try:
            for i, t in enumerate(texts):
                tag = f"{i+1}" if len(texts) > 1 else ""
                f = out_dir / f"edge_{name}{('_' + tag) if tag else ''}.wav"
                d = edge_tts_wav(t, voice, f)
                made.append(f)
                print(f"  ✅ {name:<12} {d:5.2f}s  {f.name}")
        except Exception as e:
            print(f"  ❌ {name:<12} {e}")

    # ---- 火山部分 ----
    print("\n── 火山豆包（有真川渝话；需要凭据）──")
    if not volc.is_available():
        print("  ⚠️  没配置 VOLC_TTS_API_KEY，跳过。")
        print("      配好后重跑本脚本，就能听到真正的川渝话。")
        print("      （当前 edge-tts 产出的那些「川渝词版」不是川渝话，已在说明里标清）")
    else:
        for name, spec in volc.DIALECT_VOICES.items():
            if args.only and args.only not in name:
                continue
            try:
                for i, t in enumerate(texts):
                    tag = f"{i+1}" if len(texts) > 1 else ""
                    f = out_dir / f"volc_{name}{('_' + tag) if tag else ''}.wav"
                    d = volc_wav(t, spec["voice_type"], f, spec["language"])
                    made.append(f)
                    print(f"  ✅ {name:<14} {d:5.2f}s  {f.name}")
            except Exception as e:
                print(f"  ❌ {name:<14} {e}")

    print(f"\n共生成 {len(made)} 个文件")
    return 0


if __name__ == "__main__":
    sys.exit(main())
