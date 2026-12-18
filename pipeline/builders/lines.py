#!/usr/bin/env python3
# ============================================================
# 子程序②：台词本 + 情绪本（喂 TTS）
#   config/剧集/{题目}.yaml  →  episodes_output/{题目}/剧本/台词本.txt
#                                       episodes_output/{题目}/剧本/情绪本.txt
#
# 用法：python3 pipeline/builders/lines.py --topic 红楼梦
# ============================================================

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from pipeline.builders.common import (  # noqa: E402
    ROLE_CODE, load_episode, script_dir, write,
)
from pipeline.emotion_infer import emotion_for_shot  # noqa: E402


def build_lines_txt(ep: dict) -> str:
    """台词本（喂 TTS）"""
    out = [
        "# ============================================================",
        "# 台词本 · 纯台词（pipeline/tts_generator.py 按这个格式解析）",
        "# 格式：镜头号 | 角色标识 | 台词（角色标识＝中文名，如 深度求索）",
        "# ============================================================",
        "",
    ]
    for shot in ep["镜头"]:
        code = ROLE_CODE.get(shot.get("说话人"), "无")
        text = (shot.get("台词") or "").strip()
        out.append(f"镜头{shot['序号']} | {code} | {text}")
    out.append("")
    return "\n".join(out)


def build_emotion_txt(ep: dict) -> str:
    """
    情绪本（喂 TTS）——镜头号 | 角色标识 | 情绪

    为什么单独一个文件而不是塞进台词本：
    台词本是「逐字原文」，字幕/配音/审核都靠它对齐，动不得；
    情绪是「怎么念」，独立成表，TTS 按它调参。

    情绪来源（优先级）：
      1. 集 YAML 显式写的「情绪」——人说了算
      2. 自动推断（台词 + 角色性格 + 镜头节奏）——见 pipeline/emotion_infer.py
    """
    out = [
        "# ============================================================",
        "# 情绪本 · 每个镜头用什么情绪念（pipeline/tts_generator.py 按这个格式解析）",
        "# 格式：镜头号 | 角色标识 | 情绪（情绪名见 config/情绪.yaml）",
        "# ============================================================",
        "",
    ]
    for shot in ep["镜头"]:
        role = shot.get("说话人")
        if not role:
            continue
        emo, _ = emotion_for_shot(shot)
        out.append(f"镜头{shot['序号']} | {role} | {emo}")
    out.append("")
    return "\n".join(out)


def build(topic: str):
    ep = load_episode(topic)
    d = script_dir(topic)
    paths = [
        write(d / "台词本.txt", build_lines_txt(ep)),
        write(d / "情绪本.txt", build_emotion_txt(ep)),
    ]
    for p in paths:
        print(f"✅ {p}")
    return paths


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="生成台词本与情绪本")
    p.add_argument("--topic", required=True, help="题目，比如 红楼梦")
    args = p.parse_args()
    build(args.topic)
