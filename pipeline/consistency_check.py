#!/usr/bin/env python3
# ============================================================
# 首尾帧一致性校验器 v2（分维度）
#
# 首尾帧控制机制的第【三层】：生成后自动比对，不一致立刻报警并给降级建议。
#
# ---------- 为什么不能只看"整体相似度" ----------
#   整体相似度把"位置漂移"和"背景变形"混在一起，救不了决策：
#     位置漂移 → 视频模型会做成"角色瞬移"，很假
#     背景变形 → 观众立刻出戏（壁炉挪位置、窗户变形）
#   两者危害不同，必须分开量、分开判。
#
# ---------- 四个维度 ----------
#   1. 主体位置：角色在画面里的重心漂移（占画面宽度的百分比差）
#   2. 主体尺度：角色占画面高度的比例差
#   3. 背景结构：边缘图相似度（家具轮廓是否变形）
#   4. 色调：整体色差
#
# ---------- 判定与降级 ----------
#   ✅ 结构兼容   → 送视频模型做【双图演化】（首帧 + 尾帧）
#   ⚠️ 勉强可用   → 只送首帧，尾帧仅作参考
#   ❌ 不可用     → 重生成尾帧
#
# 用法：
#   python3 pipeline/consistency_check.py --episode episodes_output/红楼梦
#   python3 pipeline/consistency_check.py --episode episodes_output/红楼梦 --json
# ============================================================

import argparse
import json
import sys
from pathlib import Path

try:
    from PIL import Image, ImageFilter
except ImportError:
    print("❌ 需要 Pillow：pip3 install Pillow")
    sys.exit(1)

ROOT = Path(__file__).parent.parent


# ------------------------------------------------------------
# 主体检测：用边缘密度 + 中心先验找角色重心
# ------------------------------------------------------------
def subject_metrics(img: Image.Image, work: int = 256) -> dict:
    """
    在缩略图上找"画面主体"（角色）的重心和尺度。

    ⚠️ v1 的 bug：用"均值×1.2"当阈值，导致几乎所有像素都入选，
       测出来宽/高占比都是 0.996（等于整张图），指标失效。
    修正：改用【边缘强度绝对阈值】筛主体像素，
          尺度用【5%~95% 分位范围】而不是 min/max（避免孤立噪点拉大范围）。
    """
    small = img.convert("RGB").resize((work, work), Image.LANCZOS)
    gray = small.convert("L")
    edges = gray.filter(ImageFilter.FIND_EDGES).filter(ImageFilter.MaxFilter(3))

    px = list(edges.getdata())
    # 绝对阈值：边缘强度 > 35 且亮度 < 235（排除过曝墙面）
    cand = [i for i, v in enumerate(px) if v > 35 and gray.getpixel((i % work, i // work)) < 235]
    if len(cand) < 50:
        return {"重心X": 0.5, "重心Y": 0.5, "宽度占比": 0.0, "高度占比": 0.0}

    # 中心先验加权（角色通常在画面中部）
    cx = cy = work / 2
    weights = []
    for i in cand:
        x, y = i % work, i // work
        d = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5 / (work * 0.5)
        weights.append(px[i] * max(0.2, 1.0 - d * 0.8))

    total = sum(weights)
    wx = [(i % work) * w for i, w in zip(cand, weights)]
    wy = [(i // work) * w for i, w in zip(cand, weights)]
    sx = sum(wx) / total / work
    sy = sum(wy) / total / work

    # 尺度：主体像素的 5%~95% 分位跨度
    xs = sorted(i % work for i in cand)
    ys = sorted(i // work for i in cand)
    lo_x, hi_x = xs[int(len(xs) * 0.05)], xs[int(len(xs) * 0.95)]
    lo_y, hi_y = ys[int(len(ys) * 0.05)], ys[int(len(ys) * 0.95)]

    return {"重心X": round(sx, 3), "重心Y": round(sy, 3),
            "宽度占比": round((hi_x - lo_x) / work, 3),
            "高度占比": round((hi_y - lo_y) / work, 3)}


def coarse_corr(a: Image.Image, b: Image.Image, cw: int = 24, ch: int = 14) -> float:
    """
    粗粒度结构相关度（0~1，越接近 1 越一致）。

    为什么不用像素级比较：
      纯文生图两次采样，书脊排列/纹理必然不同，像素级指标恒为"差"，
      没有区分力（实测同 prompt 两次采样的边缘差就有 0.50）。
    重度降采样到 24×14 会抹掉纹理，只保留大结构
    （窗户位置、书架范围、墙面明暗块），这才对应"观众会不会看出背景变了"。

    实测标定：
      同 prompt 两次采样（噪声底）≈ 0.35
      不同角色+不同背景        ≈ 0.02
    """
    A = a.convert("L").resize((cw, ch), Image.LANCZOS)
    B = b.convert("L").resize((cw, ch), Image.LANCZOS)
    pa, pb = list(A.getdata()), list(B.getdata())
    ma, mb = sum(pa) / len(pa), sum(pb) / len(pb)
    num = sum((x - ma) * (y - mb) for x, y in zip(pa, pb))
    den = (sum((x - ma) ** 2 for x in pa) * sum((y - mb) ** 2 for y in pb)) ** 0.5
    return num / den if den else 0.0


def edge_map(img: Image.Image, size: int = 160) -> Image.Image:
    g = img.convert("L").resize((size, size), Image.LANCZOS)
    return g.filter(ImageFilter.FIND_EDGES).filter(ImageFilter.MaxFilter(3))


def edge_diff(a: Image.Image, b: Image.Image) -> float:
    ea, eb = edge_map(a), edge_map(b)
    pa, pb = list(ea.getdata()), list(eb.getdata())
    mse = sum((x - y) ** 2 for x, y in zip(pa, pb)) / len(pa)
    return (mse ** 0.5) / 255.0


def hist_diff(a: Image.Image, b: Image.Image) -> float:
    ha = a.convert("RGB").histogram()
    hb = b.convert("RGB").histogram()
    total = sum(ha)
    return sum(abs(x - y) for x, y in zip(ha, hb)) / (2 * total)


def dhash(img: Image.Image, size: int = 16) -> list:
    g = img.convert("L").resize((size + 1, size), Image.LANCZOS)
    px = list(g.getdata())
    return [px[r * (size + 1) + c] > px[r * (size + 1) + c + 1]
            for r in range(size) for c in range(size)]


def compare(start_path: Path, end_path: Path) -> dict:
    a = Image.open(start_path).convert("RGB")
    b = Image.open(end_path).convert("RGB")

    sa, sb = subject_metrics(a), subject_metrics(b)
    pos_drift = abs(sa["重心X"] - sb["重心X"])
    scale_drift = max(abs(sa["宽度占比"] - sb["宽度占比"]),
                       abs(sa["高度占比"] - sb["高度占比"]))
    corr = coarse_corr(a, b)
    hd = hist_diff(a, b)

    return {
        "尺寸一致": a.size == b.size,
        "首帧尺寸": f"{a.size[0]}x{a.size[1]}",
        "尾帧尺寸": f"{b.size[0]}x{b.size[1]}",
        "主体位置漂移": round(pos_drift, 3),
        "主体尺度漂移": round(scale_drift, 3),
        "结构相关度": round(corr, 3),
        "整体色差": round(hd, 3),
        "首帧主体": sa,
        "尾帧主体": sb,
    }


# ------------------------------------------------------------
# 阈值（按维度分判）
#
# 关键：纯文生图两次采样必然有纹理差异，结构相关度的天花板约 0.35
#（= 同 prompt 两次采样的实测值，即"噪声底"）。
# 所以判定必须【相对噪声底】，而不是要求接近 1.0。
# ------------------------------------------------------------
NOISE_FLOOR = 0.35   # 同 prompt 两次采样的结构相关度实测值

LIMITS = {
    "主体位置漂移": {"可用": 0.06, "勉强": 0.12},
    "主体尺度漂移": {"可用": 0.08, "勉强": 0.16},
}
CORR_LIMITS = {"可用": 0.30, "勉强": 0.15}


def judge(m: dict) -> tuple:
    """返回 (状态, 视频策略, 原因列表)"""
    reasons = []
    level = 0  # 0=可用 1=勉强 2=不可用

    for key, lim in LIMITS.items():
        v = m[key]
        if v >= lim["勉强"]:
            level = 2
            reasons.append(f"{key} {v} ≥ {lim['勉强']}（超限）")
        elif v >= lim["可用"]:
            level = max(level, 1)
            reasons.append(f"{key} {v} ≥ {lim['可用']}（偏大）")

    corr = m["结构相关度"]
    if corr < CORR_LIMITS["勉强"]:
        level = 2
        reasons.append(f"结构相关度 {corr} < {CORR_LIMITS['勉强']}（背景结构明显不同）")
    elif corr < CORR_LIMITS["可用"]:
        level = max(level, 1)
        reasons.append(f"结构相关度 {corr} < {CORR_LIMITS['可用']}（低于噪声底 {NOISE_FLOOR}）")

    if not m["尺寸一致"]:
        level = 2
        reasons.append(f"尺寸不同（{m['首帧尺寸']} vs {m['尾帧尺寸']}）")

    if level == 0:
        return "✅ 结构兼容", "双图演化（首帧 + 尾帧）", reasons or ["各维度均在阈值内"]
    if level == 1:
        return "⚠️ 勉强可用", "只送首帧，尾帧仅作参考", reasons
    return "❌ 不可用", "重生成尾帧", reasons


def check_episode(episode_dir: str, as_json: bool = False, topic: str = ""):
    import yaml
    ep = Path(episode_dir)
    topic = topic or ep.name

    ep_cfg_path = ROOT / "config" / "剧集" / f"{topic}.yaml"
    if not ep_cfg_path.exists():
        raise SystemExit(f"❌ 找不到单集配置：{ep_cfg_path}")
    ep_cfg = yaml.safe_load(ep_cfg_path.read_text(encoding="utf-8")) or {}

    rows, details = [], {}
    for shot in ep_cfg.get("镜头") or []:
        folder = ep / shot["文件夹"]
        sp, ep_ = folder / "首帧.jpg", folder / "尾帧.jpg"

        if not sp.exists() or not ep_.exists():
            miss = "首帧" if not sp.exists() else "尾帧"
            rows.append({"镜头": shot["文件夹"], "状态": "缺图", "策略": "先补图",
                         "详情": f"缺 {miss}.jpg"})
            details[shot["文件夹"]] = {"状态": "缺图", "缺": miss}
            continue

        m = compare(sp, ep_)
        state, strategy, reasons = judge(m)
        rows.append({"镜头": shot["文件夹"], "状态": state, "策略": strategy,
                     "位置漂移": m["主体位置漂移"], "尺度漂移": m["主体尺度漂移"],
                     "结构相关度": m["结构相关度"], "色差": m["整体色差"],
                     "详情": "；".join(reasons)})
        details[shot["文件夹"]] = {**m, "状态": state, "策略": strategy, "原因": reasons}

    if as_json:
        print(json.dumps(details, ensure_ascii=False, indent=2))
        return all(r["状态"] != "❌ 不可用" for r in rows)

    print(f"🔍 首尾帧一致性校验（分维度）：{ep}\n")
    print(f"  {'镜头':<22}{'状态':<12}{'位置漂移':<11}{'尺度漂移':<11}{'结构相关度':<13}{'建议策略'}")
    print("  " + "-" * 94)
    for r in rows:
        if r["状态"] == "缺图":
            print(f"  {r['镜头']:<22}{r['状态']:<12}{'-':<11}{'-':<11}{'-':<13}{r['策略']}")
        else:
            print(f"  {r['镜头']:<22}{r['状态']:<12}{r['位置漂移']:<11}{r['尺度漂移']:<11}"
                  f"{r['结构相关度']:<13}{r['策略']}")

    print()
    bad = [r for r in rows if r["状态"] == "❌ 不可用"]
    warn = [r for r in rows if r["状态"] == "⚠️ 勉强可用"]
    miss = [r for r in rows if r["状态"] == "缺图"]

    if bad:
        print(f"❌ {len(bad)} 个镜头不可用：")
        for r in bad:
            print(f"   · {r['镜头']}：{r['详情']}")
        print("   → 处理：① 重新生成尾帧；② 或把公共段的构图描述写得更死（加定量坐标锚点）")
    if warn:
        print(f"⚠️ {len(warn)} 个镜头勉强可用：")
        for r in warn:
            print(f"   · {r['镜头']}：{r['详情']}")
        print("   → 处理：视频生成时只送首帧，尾帧当参考")
    if miss:
        print(f"📋 {len(miss)} 个镜头缺图：")
        for r in miss:
            print(f"   · {r['镜头']}：{r['详情']}")

    ok = not bad
    print()
    print("✅ 全部镜头通过，可送视频模型" if ok else "⚠️ 存在不可用镜头，见上")
    return ok


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--episode", required=True)
    p.add_argument("--topic", default="")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    sys.exit(0 if check_episode(args.episode, args.json, args.topic) else 1)
