#!/usr/bin/env python3
# ============================================================
# 子程序③：语音生成任务清单（机器读）
#   config/剧集/{题目}.yaml  →  episodes_output/{题目}/剧本/语音生成任务清单.yaml
#
# 用法：python3 pipeline/builders/voice_tasks.py --topic 红楼梦
# ============================================================

import argparse
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from pipeline.builders.common import (  # noqa: E402
    ROLE_CODE, load_episode, script_dir, write,
)
from pipeline.emotion_infer import emotion_for_shot  # noqa: E402
from pipeline.roles import (  # noqa: E402
    emotion_cfg, subtitle_style, support_color, voice_cfg,
)


def build_voice_tasks(ep: dict) -> str:
    """语音生成任务清单（机器读）"""
    tasks = []
    for shot in ep["镜头"]:
        code = ROLE_CODE.get(shot.get("说话人"))
        if not code:
            continue
        c = support_color(code) or {}
        sub = subtitle_style(code)
        vf = voice_cfg(code)
        emo_name, emo_reason = emotion_for_shot(shot)
        emo = emotion_cfg(emo_name)
        tasks.append({
            "镜头": shot["序号"],
            "文件夹": shot["文件夹"],
            "角色标识": code,
            "字幕显示名": sub.get("名字", code),
            "音色名称": vf.get("音色名称", ""),
            "音色": vf.get("音色", ""),
            "语速": vf.get("语速", ""),
            "音调": vf.get("音调", ""),
            "情绪": emo_name,
            "情绪来源": "集配置显式指定" if shot.get("情绪") else "自动推断",
            "情绪依据": emo_reason,
            "情绪说明": emo.get("说明", ""),
            "情绪表情": emo.get("表情", ""),
            "台词": shot.get("台词", ""),
            "输出": f"{shot['文件夹']}/配音.wav",
            "字幕颜色": c.get("字幕颜色", ""),
            "字幕颜色代码": c.get("字幕代码", ""),
            "字幕底色代码": c.get("字幕底色代码", ""),
        })
    return yaml.safe_dump(
        {"引擎": "edge-tts", "音色来源": "config/角色/*.yaml 的配音段",
         "字幕颜色来源": "config/角色/*.yaml 的应援色段",
         "任务": tasks},
        allow_unicode=True, sort_keys=False
    )


def build(topic: str):
    ep = load_episode(topic)
    path = write(script_dir(topic) / "语音生成任务清单.yaml", build_voice_tasks(ep))
    print(f"✅ 语音生成任务清单：{path}")
    return path


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="生成语音生成任务清单")
    p.add_argument("--topic", required=True, help="题目，比如 红楼梦")
    args = p.parse_args()
    build(args.topic)
