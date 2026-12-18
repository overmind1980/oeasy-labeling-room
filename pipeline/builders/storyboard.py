#!/usr/bin/env python3
# ============================================================
# 子程序⑥：人读分镜头脚本
#   config/剧集/{题目}.yaml  →  episodes_output/{题目}/分镜头脚本.md
#
# 用法：python3 pipeline/builders/storyboard.py --topic 红楼梦
# ============================================================

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from pipeline.builders.common import (  # noqa: E402
    ROLE_CN, hook_desc, load_episode, load_shots_cfg, ordered_seats, out_dir, write,
)
from pipeline.roles import subtitle_style, support_color, voice_cfg  # noqa: E402


def build_storyboard_md(ep: dict, cfg: dict, topic: str) -> str:
    """人读分镜头脚本"""
    meta = ep.get("基本信息", {})
    out = [
        f"# 《{topic}》· 分镜头脚本",
        "",
        f"> 镜头数：{len(ep['镜头'])}　|　目标时长：{meta.get('目标时长', '')} 秒",
        "",
        "## 空间设定（全片通用）",
        "",
    ]
    rules = cfg["空间铁律"]
    out += [
        f"- **座椅**：{rules['座椅']['类型']}，共 {rules['座椅']['数量']} 把",
        f"- **数量约束**：{rules['座椅']['数量约束']}",
        f"- **间距**：{rules['座椅']['间距']}",
        f"- **朝向**：{rules['朝向']['基准朝向']}",
        f"- **扭头规则**：{rules['朝向']['扭头规则']}",
        "",
        "## 座次表（背镜头从左到右）",
        "",
        "| 序号 | 角色 | 背镜头位置 | 正面镜头位置 | 身后背景 | 凳子颜色 |",
        "|---|---|---|---|---|---|",
    ]
    for s in ordered_seats(cfg):
        out.append(
            f"| {s['序号']} | {ROLE_CN.get(s['角色'], s['角色'])} | {s['背镜头位置']} "
            f"| {s['正面镜头位置']} | {s['身后背景']} | {s['凳子颜色']} |"
        )

    # ---- 应援色 ----
    out += ["", "## 应援色（谁的凳子、谁的字幕）", "",
            "| 角色 | 主色 | 凳子 | 字幕色 | 特效色 |", "|---|---|---|---|---|"]
    for ident in ("深度求索", "月之暗面", "豆包", "智谱清言", "MiniMax"):
        c = support_color(ident)
        if not c:
            continue
        out.append(
            f"| {ROLE_CN.get(ident, ident)} | {c.get('主色', '')} | {c.get('凳子颜色', '')} "
            f"| {c.get('字幕颜色', '')}（{c.get('字幕代码', '')}） "
            f"| {c.get('特效颜色', '')} |"
        )

    out += ["", "---", "", "## 镜头清单", ""]

    # ---- 对白表：谁说的、说了什么、用什么音色 ----
    out += ["### 对白表（本集全部配音）", "",
            "| 镜头 | 说话人 | 字幕显示名 | 音色 | 发声方式 | 台词原文 |",
            "|---|---|---|---|---|---|"]
    for shot in ep["镜头"]:
        sp = shot.get("说话人")
        line = (shot.get("台词") or "").strip()
        if not sp or not line:
            continue
        sub = subtitle_style(sp)
        vf = voice_cfg(sp)
        if shot.get("拍摄方向", "正面") == "背镜头":
            mode = "画外音"
        else:
            mode = shot.get("说话人说明") or "本人开口"
        out.append(
            f"| {shot['序号']} | {ROLE_CN.get(sp, sp)} "
            f"| {sub.get('名字', sp)} "
            f"| {vf.get('音色名称', '')}（{vf.get('音色', '')}） "
            f"| {mode} | {line} |"
        )
    out.append("")

    # ---- 节奏编排 ----
    rhythm = ep.get("节奏")
    if rhythm:
        out += ["### 节奏编排（起伏落伏）", ""]
        out.append(f"- **曲线**：{rhythm.get('曲线', '')}")
        if rhythm.get("设计意图"):
            out.append(f"- **设计意图**：{rhythm['设计意图'].strip()}")
        out.append("")
        out.append("| 镜头 | 人物 | 机位 | 运镜 | 节奏档位 |")
        out.append("|---|---|---|---|---|")
        for shot in ep["镜头"]:
            out.append(
                f"| {shot['序号']} | {shot['人物']} | {shot.get('机位', '自动')} "
                f"| {shot.get('镜头运动', '固定')} | {shot.get('节奏档位', '—')} |"
            )
        out += ["", "---", ""]

    for shot in ep["镜头"]:
        out += [
            f"### 镜头{shot['序号']} · {shot['人物']} · {shot['景别']}",
            "",
            f"- **文件夹**：`{shot['文件夹']}/`",
            f"- **机位**：{shot.get('机位', '（按景别自动推断）')} — {shot.get('视角说明', '')}",
            f"- **拍摄方向**：{shot.get('拍摄方向', '正面')}",
            f"- **运镜**：{shot.get('镜头运动', '固定')}",
            f"- **节奏档位**：{shot.get('节奏档位', '—')}",
            f"- **挂接**：{hook_desc(cfg, shot)}"
            + (f"（{shot['挂接说明']}）" if shot.get("挂接说明") else ""),
            f"- **动作**：{shot.get('动作_首帧', '').replace('{题目}', topic)} → "
            f"{shot.get('动作_尾帧', '').replace('{题目}', topic)}",
        ]
        if shot.get("特效_尾帧") and shot["特效_尾帧"] != "无":
            out.append(f"- **特效**：{shot['特效_尾帧']}")
        if shot.get("说话人"):
            sp = shot["说话人"]
            sub = subtitle_style(sp)
            vf = voice_cfg(sp)
            who = ROLE_CN.get(sp, sp)
            if shot.get("说话人说明"):
                who += f"（{shot['说话人说明']}）"
            out.append(f"- **说话人**：{who}")
            out.append(f"- **字幕显示为**：{sub.get('名字', sp)}：{shot['台词']}")
            out.append(f"- **配音音色**：{vf.get('音色名称', '')}"
                       f"（{vf.get('音色', '')}，语速 {vf.get('语速', '')}）")
            out.append(f"- **台词原文**：「{shot['台词']}」")
        else:
            out.append("- **说话人**：无（本镜头无配音）")
        out += [
            f"- **首尾帧**：`{shot['文件夹']}/首帧.txt` · `{shot['文件夹']}/尾帧.txt`",
            "",
        ]
    return "\n".join(out)


def build(topic: str):
    cfg = load_shots_cfg()
    ep = load_episode(topic)
    path = write(out_dir(topic) / "分镜头脚本.md", build_storyboard_md(ep, cfg, topic))
    print(f"✅ 分镜头脚本：{path}")
    return path


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="生成分镜头脚本")
    p.add_argument("--topic", required=True, help="题目，比如 红楼梦")
    args = p.parse_args()
    build(args.topic)
