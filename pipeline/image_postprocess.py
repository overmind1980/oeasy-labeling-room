"""
图像后处理：擦除 GenerateImage 引擎硬塞的右下角「AI生成」印记。

引擎侧（MiniMax / 豆包 / 智谱 / ...）对带参考图的生成都强制加右下角印记，
prompt 里喊「无文字水印」压不住，只能后处理。

用法：
    python3 pipeline/image_postprocess.py --dir episodes_output/红楼梦
    python3 pipeline/image_postprocess.py --file xxx/首帧.jpg --file xxx/尾帧.jpg
"""
from __future__ import annotations

import argparse
import os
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


def main():
    ap = argparse.ArgumentParser(description="擦除右下角 AI 生成印记")
    ap.add_argument("--dir", help="集产物目录，如 episodes_output/红楼梦（扫描全部镜头）")
    ap.add_argument("--file", action="append", default=[], help="单独指定文件，可多次")
    ap.add_argument("--no-backup", action="store_true", help="不保留 .bak 备份")
    args = ap.parse_args()

    ok = fail = 0
    if args.dir:
        o, f = process_dir(args.dir)
        ok += o
        fail += f
    for fpath in args.file:
        if remove_watermark(fpath, backup=not args.no_backup):
            ok += 1
            print(f"  ✅ {fpath}")
        else:
            fail += 1

    print(f"\n完成：{ok} 成功 · {fail} 失败")


if __name__ == "__main__":
    main()
