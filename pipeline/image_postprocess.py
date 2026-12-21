"""
图像/视频后处理：擦除生成引擎硬塞的右下角「AI生成」印记。

引擎侧（MiniMax / 豆包 / 智谱 / ...）对带参考图的生成都强制加右下角印记，
prompt 里喊「无文字水印」压不住，只能后处理。

用法：
    python3 pipeline/image_postprocess.py --dir episodes_output/红楼梦
    python3 pipeline/image_postprocess.py --file xxx/首帧.jpg --file xxx/尾帧.jpg
    python3 pipeline/image_postprocess.py --video xxx/镜头视频.mp4
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

from PIL import Image, ImageFilter


# ---------------------------------------------------------------------------
# 水印擦除核心
# ---------------------------------------------------------------------------

# 水印区域在右下角，经验值（2560x1440 图上约 260×110 像素）
WM_RATIO_W = 260 / 2560   # 约 10% 宽
WM_RATIO_H = 110 / 1440   # 约 7.6% 高


def remove_watermark(img_path: str | Path, backup: bool = True) -> bool:
    """
    用水印正上方的背景纹理（轻微模糊）贴到水印位置，
    自然消除右下角「AI生成」印记。

    返回 True = 成功处理，False = 失败。
    """
    p = Path(img_path)
    if not p.exists():
        return False

    try:
        img = Image.open(p).convert("RGB")
    except Exception as e:
        print(f"  ⚠️  无法打开 {p.name}: {e}")
        return False

    w, h = img.size
    wm_w = max(int(w * WM_RATIO_W), 180)
    wm_h = max(int(h * WM_RATIO_H), 70)

    # 水印框
    wm_box = (w - wm_w, h - wm_h, w, h)
    # 补丁源：水印正上方的同宽度区域（2×wm_h 高，取下半段，更贴近水印上方）
    src_box = (w - wm_w, h - wm_h * 2, w, h - wm_h)
    patch = img.crop(src_box)
    # 轻微模糊让接缝不突兀
    patch = patch.filter(ImageFilter.GaussianBlur(radius=max(2, min(wm_h // 20, 4))))

    img.paste(patch, wm_box)

    if backup:
        bak = p.with_suffix(p.suffix + ".bak")
        if not bak.exists():
            try:
                p.rename(bak)
            except Exception:
                pass

    img.save(p, "JPEG", quality=92)
    return True


# ---------------------------------------------------------------------------
# 视频版：用 ffmpeg crop + overlay 覆盖水印区域
# ---------------------------------------------------------------------------

def _video_size(video_path: Path) -> tuple[int, int]:
    """ffprobe 读视频宽高。"""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "json", str(video_path)],
        capture_output=True, text=True, check=True,
    ).stdout
    st = json.loads(out)["streams"][0]
    return int(st["width"]), int(st["height"])


def remove_video_watermark(video_path: str | Path, backup: bool = True,
                           mute: bool = True) -> bool:
    """
    擦除视频右下角「AI生成」印记：取水印正上方的同宽区域，模糊后覆盖到水印位置。
    和图片版同一套几何参数，ffmpeg crop+overlay 实现。
    同时可选去掉音轨（视频本来就不需要声音，配音由 TTS 单独合成）。

    返回 True = 成功处理。
    """
    p = Path(video_path)
    if not p.exists():
        return False

    try:
        w, h = _video_size(p)
    except Exception as e:
        print(f"  ⚠️  无法读取视频尺寸 {p.name}: {e}")
        return False

    wm_w = max(int(w * WM_RATIO_W), 180)
    wm_h = max(int(h * WM_RATIO_H), 70)
    # 水印位置与补丁源位置（与图片版 src_box / wm_box 对齐）
    ox, oy = w - wm_w, h - wm_h
    sx, sy = w - wm_w, h - wm_h * 2

    fc = (
        f"[0:v]crop={wm_w}:{wm_h}:{sx}:{sy},boxblur=4:2[patch];"
        f"[0:v][patch]overlay={ox}:{oy}[v]"
    )
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(p),
           "-filter_complex", fc, "-map", "[v]"]
    if mute:
        cmd += ["-an"]
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-pix_fmt", "yuv420p", str(p.with_suffix(".wm.mp4"))]

    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError as e:
        print(f"  ⚠️  ffmpeg 失败 {p.name}: {e}")
        return False

    if backup:
        bak = p.with_suffix(p.suffix + ".bak")
        if not bak.exists():
            try:
                p.rename(bak)
            except Exception:
                pass
    p.with_suffix(".wm.mp4").replace(p)
    return True


# ---------------------------------------------------------------------------
# 批量入口
# ---------------------------------------------------------------------------

TARGET_NAMES = ("首帧.jpg", "尾帧.jpg")


def process_dir(dir_path: str | Path) -> tuple[int, int]:
    """扫描一个集的产物目录，处理所有镜头文件夹里的首尾帧.jpg。返回 (成功, 失败)。"""
    base = Path(dir_path)
    ok = fail = 0
    for shot_dir in sorted(base.iterdir()):
        if not shot_dir.is_dir() or not shot_dir.name[:3].isdigit():
            continue
        for name in TARGET_NAMES:
            f = shot_dir / name
            if f.exists():
                if remove_watermark(f):
                    ok += 1
                    print(f"  ✅ {shot_dir.name}/{name}")
                else:
                    fail += 1
    return ok, fail


def process_videos(dir_path: str | Path) -> tuple[int, int]:
    """扫描一个集的产物目录，处理所有镜头文件夹里的 镜头视频.mp4。返回 (成功, 失败)。"""
    base = Path(dir_path)
    ok = fail = 0
    for shot_dir in sorted(base.iterdir()):
        if not shot_dir.is_dir() or not shot_dir.name[:3].isdigit():
            continue
        f = shot_dir / "镜头视频.mp4"
        if f.exists():
            if remove_video_watermark(f):
                ok += 1
                print(f"  ✅ {shot_dir.name}/镜头视频.mp4")
            else:
                fail += 1
    return ok, fail


def main():
    ap = argparse.ArgumentParser(description="擦除右下角 AI 生成印记")
    ap.add_argument("--dir", help="集产物目录，如 episodes_output/红楼梦（扫描全部镜头）")
    ap.add_argument("--file", action="append", default=[], help="单独指定文件，可多次")
    ap.add_argument("--video", action="append", default=[], help="单独指定视频文件，可多次")
    ap.add_argument("--videos", action="store_true", help="配合 --dir 使用，处理目录内全部镜头视频")
    ap.add_argument("--no-backup", action="store_true", help="不保留 .bak 备份")
    args = ap.parse_args()

    ok = fail = 0
    if args.dir:
        o, f = process_dir(args.dir)
        ok += o
        fail += f
        if args.videos:
            o, f = process_videos(args.dir)
            ok += o
            fail += f
    for fpath in args.file:
        if remove_watermark(fpath, backup=not args.no_backup):
            ok += 1
            print(f"  ✅ {fpath}")
        else:
            fail += 1
    for vpath in args.video:
        if remove_video_watermark(vpath, backup=not args.no_backup):
            ok += 1
            print(f"  ✅ {vpath}")
        else:
            fail += 1

    print(f"\n完成：{ok} 成功 · {fail} 失败")


if __name__ == "__main__":
    main()
