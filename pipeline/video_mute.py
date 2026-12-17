#!/usr/bin/env python3
# ============================================================
# 去掉镜头视频自带的音轨 —— 成片的声音只认 配音.wav
#
# 为什么需要：
#   GenerateVideo 一定会给视频配一条音轨，而且内容是模型自己编的
#   （跟我们 tts_generator 生成的 配音.wav 完全无关）。
#   成片的声音必须来自 配音.wav（剪映里是独立音频轨；ffmpeg 兜底也是读 配音.wav），
#   所以把 镜头视频.mp4 的音轨去掉，只留画面。
#
# 用法：
#   python3 pipeline/video_mute.py --episode episodes_output/红楼梦
# ============================================================

import argparse
import subprocess
import sys
from pathlib import Path


def has_audio(path: Path) -> bool:
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=index", "-of", "csv=p=0", str(path)],
            text=True)
        return bool(out.strip())
    except Exception:
        return False


def mute(path: Path) -> bool:
    """有音轨就去掉（-c:v copy 无损、不重编码画面）"""
    if not path.exists() or not has_audio(path):
        return False
    tmp = path.with_suffix(".tmp.mp4")
    try:
        subprocess.check_call(
            ["ffmpeg", "-y", "-v", "error", "-i", str(path),
             "-map", "0:v:0", "-c:v", "copy", "-an", "-movflags", "+faststart",
             str(tmp)])
        tmp.replace(path)
        return True
    finally:
        if tmp.exists():
            tmp.unlink()


def mute_episode(episode_dir: str) -> int:
    ep = Path(episode_dir).resolve()
    if not ep.exists():
        print(f"❌ 目录不存在：{ep}")
        return 1
    fixed, silent, missing = [], [], []
    for shot_dir in sorted(ep.iterdir()):
        if not shot_dir.is_dir():
            continue
        vid = shot_dir / "镜头视频.mp4"
        if not vid.exists():
            continue
        if mute(vid):
            fixed.append(shot_dir.name)
        else:
            silent.append(shot_dir.name)
    if fixed:
        print(f"✓ 已去掉音轨：{', '.join(fixed)}")
    if silent:
        print(f"· 本来就没有音轨：{', '.join(silent)}")
    if not fixed and not silent:
        print("没有找到 镜头视频.mp4")
    print(f"\n成片的声音只来自各镜头 配音.wav（剪映音频轨 / ffmpeg 兜底都读它）")
    return 0


def main():
    ap = argparse.ArgumentParser(description="去掉镜头视频自带的音轨")
    ap.add_argument("--episode", required=True, help="产物目录，比如 episodes_output/红楼梦")
    args = ap.parse_args()
    sys.exit(mute_episode(args.episode))


if __name__ == "__main__":
    main()
