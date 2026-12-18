#!/usr/bin/env python3
"""
场景参考图工具 —— 从基准图切出「无角色、无凳子」的房间参考图。

============ 为什么需要这个 ============

有了参考图之后，模型会【照抄参考图里的样子】。实测（2026-12-18）：
  · 用带角色的 base.jpg 当参考图 → MiniMax 被画成坐在橙色扶手椅上
    （base.jpg 里就是扶手椅），凳子颜色也照抄参考图（米白、橙棕）
  · 用文字在 prompt 里显式否定（「不要照抄参考图里的凳子颜色」）
    → 效果有限，模型仍以参考图为准
  · 先让 AI「修正」base.jpg → 修不动，角色位置反而乱了

============ 解法：参考图分工 ============

  房间参考图（无角色无凳子）→ 只负责【房间布局 + 画风 + 光线】
  角色参考图（单角色立绘）    → 只负责【角色本体造型】
  凳子                        → 完全交给 prompt 的【凳子清单】

实测：用这个分工生成 001 首帧，五把凳子的颜色和位置【一次全对】。

============ 怎么用 ============

    python3 pipeline/scene_ref_tool.py            # 生成房间参考图
    python3 pipeline/scene_ref_tool.py --check    # 只检查不生成

生成的图：assets/images/场景/{场景名}/房间参考图.jpg
harness 会自动优先用它作为场景参考图（见 prompt_engine.scene_ref_path）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
SCENE_DIR = ROOT / "assets" / "images" / "场景"
REF_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def find_base(scene_dir: Path) -> Path | None:
    """找基准图 base.*（扩展名不写死）"""
    for ext in REF_EXTS:
        cand = scene_dir / f"base{ext}"
        if cand.exists():
            return cand
    return None


def make_room_ref(src: Path, dst: Path, cut_ratio: float = 0.43,
                  feather: int = 70) -> Path:
    """
    从基准图切出房间参考图：
      上半 = 角色头顶以上的房间（幕布/书架/壁炉/窗户）
      下半 = 纯地板色（用底部像素基色）+ 轻微纹理
    """
    im = Image.open(src).convert("RGB")
    W, H = im.size
    CUT = int(H * cut_ratio)

    top = im.crop((0, 0, W, CUT))

    # 下半：地板基色取最底行均值，再混入一点底部纹理
    px = im.load()
    row = H - 8
    step = 20
    samples = list(range(0, W, step))
    avg = tuple(sum(px[x, row][i] for x in samples) // len(samples) for i in range(3))

    bottom = Image.new("RGB", (W, H - CUT), avg)
    tex = im.crop((0, H - 40, W, H)).filter(ImageFilter.GaussianBlur(3)).resize((W, H - CUT))
    bottom = Image.blend(bottom, tex, 0.35)

    out = Image.new("RGB", (W, H))
    out.paste(top, (0, 0))
    out.paste(bottom, (0, CUT))

    # 接缝羽化
    band = out.crop((0, CUT - feather, W, CUT + feather // 2)).filter(
        ImageFilter.GaussianBlur(feather // 3))
    out.paste(band, (0, CUT - feather))

    dst.parent.mkdir(parents=True, exist_ok=True)
    out.save(dst, quality=92)
    return dst


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scene", default="打标室")
    ap.add_argument("--check", action="store_true", help="只检查，不生成")
    ap.add_argument("--cut-ratio", type=float, default=0.43,
                    help="切割线（画面高度比例），要在角色头顶以上")
    args = ap.parse_args()

    scene_dir = SCENE_DIR / args.scene
    if not scene_dir.exists():
        print(f"❌ 场景目录不存在：{scene_dir}")
        return 1

    base = find_base(scene_dir)
    if not base:
        print(f"❌ 找不到基准图：{scene_dir}/base.*")
        return 1

    room_ref = scene_dir / "房间参考图.jpg"
    print(f"基准图    ：{base.relative_to(ROOT)}")
    print(f"房间参考图：{room_ref.relative_to(ROOT)}")

    if args.check:
        print("（--check：只检查不生成）")
        return 0

    make_room_ref(base, room_ref, cut_ratio=args.cut_ratio)
    print(f"✅ 已生成：{room_ref.relative_to(ROOT)}")
    print("   ⚠️ 请人眼确认：上半部房间完整、下半部无角色无凳子、接缝自然")
    return 0


if __name__ == "__main__":
    sys.exit(main())
