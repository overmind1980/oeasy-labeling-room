#!/usr/bin/env python3
# ============================================================
# 子程序①：人读剧本
#   config/剧集/{题目}.yaml  →  episodes_output/{题目}/剧本/{题目}剧本.md
#
# 用法：python3 pipeline/builders/script.py --topic 红楼梦
# ============================================================

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from pipeline.builders.common import (  # noqa: E402
    ROLE_CN, hook_desc, load_episode, load_shots_cfg, script_dir, voice_tag, write,
)
from pipeline.emotion_infer import emotion_for_shot  # noqa: E402
from pipeline.roles import emotion_cfg, subtitle_style, voice_cfg  # noqa: E402


def build_script_md(ep: dict, cfg: dict, topic: str) -> str:
    """人读剧本"""
    meta = ep.get("基本信息", {})
    lines = [
        f"# 《{topic}》· 五人打标 · 剧本",
        "",
        f"> 集号：{meta.get('集号', '')}　|　场景：{meta.get('场景', '打标室主场景')}",
        f"> 目标时长：{meta.get('目标时长', '')} 秒　|　镜头数：{len(ep['镜头'])}",
        "",
        "---",
        "",
    ]
    for shot in ep["镜头"]:
        lines.append(f"## 镜头{shot['序号']} · {shot['人物']} · {shot['景别']}")
        lines.append("")
        lines.append(f"- **机位**：{shot.get('机位', '（按景别自动推断）')}"
                     f"　|　**运镜**：{shot.get('镜头运动', '固定')}"
                     f"　|　**节奏**：{shot.get('节奏档位', '—')}")
        lines.append(f"- **挂接**：{hook_desc(cfg, shot)}")
        lines.append(f"- **视角**：{shot.get('视角说明', '')}")
        if shot.get("站姿"):
            lines.append(f"- **站姿**：{shot.get('站姿说明', '站着')}")
        # 说话人的语气标签（口音/口癖），让人读剧本时就知道这话该怎么念
        if shot.get("说话人"):
            tag = voice_tag(shot["说话人"])
            if tag:
                lines.append(f"- **语气**：{tag}")
        lines.append("")
        if shot.get("说话人"):
            sp = shot["说话人"]
            sub = subtitle_style(sp)
            vf = voice_cfg(sp)
            emo_name, emo_reason = emotion_for_shot(shot)
            emo = emotion_cfg(emo_name)
            who = ROLE_CN.get(sp, sp)
            if shot.get("说话人说明"):
                who += f"（{shot['说话人说明']}）"
            lines.append(f"**{who}**：")
            lines.append("")
            lines.append(f"> {shot['台词']}")
            lines.append("")
            lines.append(f"- 字幕显示为：**{sub.get('名字', sp)}：{shot['台词']}**")
            lines.append(f"- 配音：{vf.get('音色名称', '')}（{vf.get('音色', '')}，"
                         f"语速 {vf.get('语速', '')}，音调 {vf.get('音调', '')}）")
            lines.append(f"- **情绪**：{emo_name}（{emo.get('说明', '')}）——"
                         f"表情：{emo.get('表情', '')}")
            lines.append(f"  （{emo_reason}）")
            lines.append("")
        else:
            lines.append("（无台词，纯画面）")
            lines.append("")
        lines.append(f"- 首帧动作：{shot.get('动作_首帧', '').replace('{题目}', topic)}")
        lines.append(f"- 尾帧动作：{shot.get('动作_尾帧', '').replace('{题目}', topic)}")
        lines.append("")
        lines.append("---")
        lines.append("")
    return "\n".join(lines)


def build(topic: str):
    cfg = load_shots_cfg()
    ep = load_episode(topic)
    path = write(script_dir(topic) / f"{topic}剧本.md", build_script_md(ep, cfg, topic))
    print(f"✅ 人读剧本：{path}")
    return path


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="生成人读剧本")
    p.add_argument("--topic", required=True, help="题目，比如 红楼梦")
    args = p.parse_args()
    build(args.topic)
