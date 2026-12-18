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
#     · GenerateImage 是纯文生图，参考图不喂进模型
#     → 没写进 prompt 的颜色 = 自由的 = 每次掷一次骰子
#
#   而且主角路径和邻座路径喂的描述不一样厚（主角只拿到一句「角色长相」），
#   所以主角镜头先漂。
#
# ============ 这个脚本干什么 ============
#
# 检查每一镜的 prompt 里，【每个入画角色】的不可变特征词是否齐全：
#   · 特征词来自 config/镜头规则.yaml 的「角色不可变特征」
#   · 缺任何一条 → 报错退出（和视频安全自检一样的门禁）
#
# 它拦的是「配置漏写」和「生成漏注入」两种失控，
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


def load_lock_table() -> dict:
    """config/镜头规则.yaml 的「角色不可变特征」"""
    f = ROOT / "config" / "镜头规则.yaml"
    data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    return data.get("角色不可变特征") or {}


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
    if problems:
        print("❌ 角色一致性自检未通过：")
        for p in problems:
            print(f"   · {p}")
        raise SystemExit(1)
    print("✅ 角色一致性自检通过（每个入画角色的不可变特征都在 prompt 里）")


if __name__ == "__main__":
    main()
