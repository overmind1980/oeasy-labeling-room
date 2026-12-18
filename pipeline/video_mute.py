#!/usr/bin/env python3
# ============================================================
# 去掉镜头视频自带的音轨 + 把视频补齐到配音长度
#
# ============ 为什么要两件事 ============
#
# 1) 去音轨：
#   GenerateVideo 一定会给视频配一条音轨，而且内容是模型自己编的
#   （跟我们 tts_generator 生成的 配音.wav 完全无关）。
#   成片的声音必须来自 配音.wav（剪映里是独立音频轨；ffmpeg 兜底也是读 配音.wav），
#   所以把 镜头视频.mp4 的音轨去掉，只留画面。
#
# 2) 补时长（2026-12-18 加）：
#   视频长度是 GenerateVideo 给的，配音长度是 TTS 算的，两者不一定相等。
#   换音色（智谱清言改童声）后配音变长（6.72s）但视频还是旧的（6.04s），
#   剪映会按【素材实际时长】收窄片段 → 音频尾巴被切掉，
#   观众听到的最后几个字是断的（「…情感悲剧。怎么说？」的「怎么说」没了）。
#
#   修法：视频比配音短时，用最后一帧定格补足到配音长度。
#   宁可画面静止一秒，也不能让台词被切。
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


def duration(path: Path):
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)], text=True)
        return float(out.strip())
    except Exception:
        return None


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


def pad_to_audio(video: Path, audio: Path) -> bool:
    """
    视频比配音短 → 用最后一帧定格补足。

    宁可画面停住，也不能让台词尾巴被切掉。
    """
    if not (video.exists() and audio.exists()):
        return False
    vd, ad = duration(video), duration(audio)
    if not vd or not ad or ad <= vd + 0.05:
        return False

    tmp = video.with_suffix(".pad.mp4")
    need = round(ad - vd, 3)
    try:
        subprocess.check_call(
            ["ffmpeg", "-y", "-v", "error", "-i", str(video),
             "-vf", f"tpad=stop_mode=clone:stop_duration={need}",
             "-c:v", "libx264", "-preset", "fast", "-crf", "18",
             "-pix_fmt", "yuv420p", "-movflags", "+faststart",
             str(tmp)])
        tmp.replace(video)
        print(f"    · 视频 {vd:.2f}s 短于配音 {ad:.2f}s → 末帧定格补 {need:.2f}s")
        return True
    finally:
        if tmp.exists():
            tmp.unlink()


def mute_episode(episode_dir: str) -> int:
    ep = Path(episode_dir).resolve()
    if not ep.exists():
        print(f"❌ 目录不存在：{ep}")
        return 1
    fixed, silent, padded, missing = [], [], [], []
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
        if pad_to_audio(vid, shot_dir / "配音.wav"):
            padded.append(shot_dir.name)
    if fixed:
        print(f"✓ 已去掉音轨：{', '.join(fixed)}")
    if silent:
        print(f"· 本来就没有音轨：{', '.join(silent)}")
    if padded:
        print(f"✓ 已补齐时长（末帧定格）：{', '.join(padded)}")
    if not fixed and not silent:
        print("没有找到 镜头视频.mp4")
    print(f"\n成片的声音只来自各镜头 配音.wav（剪映音频轨 / ffmpeg 兜底都读它）")
    print("配音比视频长的镜头已补齐定格，台词不会被剪断")
    return 0


def main():
    ap = argparse.ArgumentParser(description="去掉镜头视频自带的音轨 + 补齐时长")
    ap.add_argument("--episode", required=True, help="产物目录，比如 episodes_output/红楼梦")
    args = ap.parse_args()
    sys.exit(mute_episode(args.episode))


if __name__ == "__main__":
    main()
