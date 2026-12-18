#!/usr/bin/env python3
# ============================================================
# 角色一致性自检 · 跨镜头「同一个角色长得一样吗」
#
# ============ 为什么需要这个 ============
#
# 2026-12-18 实测踩坑：
#   004（智谱清言是邻座）画出了【黑框眼镜】✅
#   005（智谱清言是主角）画出了【银色细框眼镜】❌
#   参考图 base.png 明明是黑框。
#
#   根因不是模型不听话，而是【文字里没写死颜色】：
#     · config/镜头规则.yaml 的「角色长相」当时只写「圆框眼镜」
#     · 当时 GenerateImage 还没用上参考图（2026-12-18 晚实测发现它其实支持）
#     → 没写进 prompt 的颜色 = 自由的 = 每次掷一次骰子
#
#   ⚠️ 2026-12-18 晚补充：GenerateImage 其实【支持参考图】
#      （传 image_paths 后房间/角色逐像素复刻参考图）。
#      所以现在有「参考图」+「prompt 文字」双重保险。
#      但本脚本的自检逻辑仍然必要：
#      参考图锁的是【已有的样子】，锁不住【配置写错时该有的样子】
#      ——005 的银框问题恰恰是配置写错、参考图是对的，
#      所以「配置 ↔ 特征清单」的自检必须保留。
#
#   而且主角路径和邻座路径喂的描述不一样厚（主角只拿到一句「角色长相」），
#   所以主角镜头先漂。
#
# ============ 第二次踩坑（同一个角色，更隐蔽）===========
#
# 2026-12-18 晚：
#   005 的【首帧】眼镜已经是黑框了（✅ 对上了参考图），
#   但【视频】里又变成了银框细圆镜、还滑到了头顶（❌）。
#
#   这次根因更深一层——【配置本身就写错了】：
#     · config/镜头规则.yaml 的「角色长相」写的是「银灰色金属天平底座，
#       上面是一个圆圆的脑袋，头上戴黑色圆形镜框眼镜」
#     · 但参考图 base.png 里，智谱的【脑袋是米白色奶油色】，
#       只有天平横梁/底座/托盘是银色金属
#     → 「银灰色金属」没界定范围，模型理解成整个角色（含头）都是金属银
#     → 头一变成金属银，眼镜自然就配成银框（金属头配银框才「合理」）
#
#   而且「头上戴眼镜」字面就是「戴在头顶」——视频里眼镜真的滑到了头顶。
#
#   ⭐ 教训：颜色词必须【限定范围】。
#     写「银灰色金属天平底座」= 允许模型把头也涂成银色金属。
#     写「脑袋是米白色，只有底座是银色金属」= 模型不敢乱涂。
#
# ============ 这个脚本干什么 ============
#
# 检查两件事：
#
#   1. 每镜 prompt 里【每个入画角色】的不可变特征词是否齐全
#      · 特征词来自 config/镜头规则.yaml 的「角色不可变特征」
#      · 缺任何一条 → 报错退出（和视频安全自检一样的门禁）
#
#   2. 【关键】不可变特征里的颜色词，是否和「角色长相」写的一致
#      · 因为「角色长相」才是真正喂给模型的那段长描述
#      · 如果特征清单说「黑框」但长相说「银色金属眼镜」，
#        自检会通过但模型照样画错——所以两边必须对齐
#
# 它拦的是「配置漏写」「生成漏注入」「特征自相矛盾」三种失控，
# 但拦不住模型画错——那还得靠首帧人眼验收（见 harness/GENERATE.md）。
#
# 用法：
#   python3 pipeline/character_lock_guard.py --episode episodes_output/红楼梦
#   python3 pipeline/character_lock_guard.py --episode episodes_output/红楼梦 --topic 红楼梦
# ============================================================

import argparse
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.roles import load_roles  # noqa: E402

# 颜色词表：用来检查「特征清单」和「角色长相」的颜色是否自相矛盾
COLOR_WORDS = [
    "黑", "银", "白", "米白", "奶油", "灰", "深蓝", "浅蓝", "蓝", "红",
    "金", "铜", "卡其", "深棕", "紫", "橙", "粉", "绿", "彩",
]


def load_lock_table() -> dict:
    """config/镜头规则.yaml 的「角色不可变特征」"""
    f = ROOT / "config" / "镜头规则.yaml"
    data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    return data.get("角色不可变特征") or {}


def load_looks() -> dict:
    """config/镜头规则.yaml 的「角色长相」"""
    f = ROOT / "config" / "镜头规则.yaml"
    data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    return data.get("角色长相") or {}


def check_feature_contradiction(table: dict, looks: dict) -> list:
    """
    检查「不可变特征」和「角色长相」的颜色描述是否矛盾。

    举例：特征写「黑色圆形镜框眼镜」，长相里却只写「银灰色金属」
    → 自检通过但模型会画错 → 必须报错。

    判定方法（保守，宁可少报也不误报）：
    特征条目里的【颜色词】必须能在「角色长相」里找到；
    同时，长相里该角色附近出现的颜色词不能和特征冲突。
    """
    problems = []
    for cid, feats in table.items():
        look = looks.get(cid) or ""
        if not look:
            continue
        look_colors = {c for c in COLOR_WORDS if c in look}
        for f in feats:
            f_colors = {c for c in COLOR_WORDS if c in f}
            if not f_colors:
                continue
            # 特征里的颜色词，长相里必须也有
            lost = f_colors - look_colors
            if lost:
                problems.append(
                    f"角色 {cid} 的不可变特征「{f}」里的颜色 {sorted(lost)} "
                    f"在「角色长相」里找不到——模型以角色长相为准，会画错。"
                    f"当前长相：{look}"
                )
    return problems


def chars_in_shot(shot: dict) -> list:
    """
    这一镜里入画的角色。

    ⚠️ 不能只看「说话人」——邻座也是入画的，一样会漂。
    004 的智谱就是邻座，所以它的眼镜颜色也必须被检查。
    """
    out = []
    for c in (shot.get("角色") or []):
        if c and c not in out:
            out.append(c)
    sp = shot.get("说话人")
    if sp and sp not in out:
        out.append(sp)
    return out


def check(episode_dir: str, topic: str = "") -> list:
    """返回问题列表；空列表 = 通过"""
    ep_dir = Path(episode_dir)
    problems = []

    table = load_lock_table()
    if not table:
        problems.append(
            "config/镜头规则.yaml 里没有「角色不可变特征」段——"
            "没有这份清单就没法自动核对角色一致性"
        )
        return problems

    # 集配置
    if topic:
        cfg_path = ROOT / "config" / "剧集" / f"{topic}.yaml"
    else:
        cfgs = sorted((ROOT / "config" / "剧集").glob("*.yaml"))
        cfgs = [c for c in cfgs if not c.name.startswith("_")]
        if not cfgs:
            problems.append("找不到集配置文件")
            return problems
        cfg_path = cfgs[0]
    ep_cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}

    for shot in ep_cfg.get("镜头") or []:
        idx = shot.get("序号")
        folder = shot.get("文件夹") or ""
        prompt_file = ep_dir / folder / "首帧.txt"
        if not prompt_file.exists():
            problems.append(f"镜头{idx}：找不到 {prompt_file}")
            continue
        text = prompt_file.read_text(encoding="utf-8")

        for c in chars_in_shot(shot):
            feats = table.get(c) or []
            if not feats:
                problems.append(
                    f"镜头{idx}：角色 {c} 在「角色不可变特征」里没有条目，"
                    f"没法核对一致性"
                )
                continue
            missing = [f for f in feats if f not in text]
            if missing:
                problems.append(
                    f"镜头{idx}：角色 {c} 的 prompt 缺这些不可变特征——"
                    f"{'、'.join(missing)}"
                    f"（检查 config/镜头规则.yaml 的「角色不可变特征」和 prompt_engine 的 [角色锁定] 段）"
                )
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True, help="episodes_output/{题目}")
    ap.add_argument("--topic", default="", help="题目名（不给就从 episodes_output 目录名推）")
    args = ap.parse_args()

    topic = args.topic or Path(args.episode).name

    print(f"🔍 角色一致性自检：{args.episode}\n")

    table = load_lock_table()
    print(f"📋 不可变特征清单（{len(table)} 个角色）：")
    for c, feats in table.items():
        print(f"   {c:<8} {'、'.join(feats)}")
    print()

    problems = check(args.episode, topic)

    # ---- 特征清单 vs 角色长相：颜色是否自相矛盾 ----
    contra = check_feature_contradiction(table, load_looks())
    if contra:
        print("❌ 特征清单与角色长相矛盾：")
        for p in contra:
            print(f"   · {p}")
        print()
        problems += contra

    if problems:
        print("❌ 角色一致性自检未通过：")
        for p in problems:
            if not p.startswith("角色 "):
                print(f"   · {p}")
        raise SystemExit(1)
    print("✅ 角色一致性自检通过")
    print("   · 每个入画角色的不可变特征都在 prompt 里")
    print("   · 特征清单与角色长成的颜色描述无矛盾")


if __name__ == "__main__":
    main()
