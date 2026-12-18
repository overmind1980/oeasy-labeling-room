#!/usr/bin/env python3
# ============================================================
# 子程序⑤：视频生成任务清单（机器读）
#   config/剧集/{题目}.yaml  →  episodes_output/{题目}/剧本/视频生成任务清单.yaml
#
# 用法：python3 pipeline/builders/video_tasks.py --topic 红楼梦
# ============================================================

import argparse
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from pipeline.builders.common import load_episode, script_dir, write  # noqa: E402


def build_video_tasks(ep: dict, topic: str) -> str:
    """视频生成任务清单（机器读）"""
    tasks = []
    for shot in ep["镜头"]:
        sp = shot.get("说话人")
        has_line = bool(sp) and bool((shot.get("台词") or "").strip())
        task = {
            "镜头": shot["序号"],
            "文件夹": shot["文件夹"],
            "机位": shot.get("机位", ""),
            "镜头运动": shot.get("镜头运动", "固定"),
            "输入首帧": f"{shot['文件夹']}/首帧.jpg",
            "视频prompt": f"{shot['文件夹']}/视频提示词.txt",
            "输出视频": f"{shot['文件夹']}/镜头视频.mp4",
            "分辨率": "720p", "比例": "16:9",
            "时长": "omit-use-default",
            # 只告诉视频模型「要不要开口」，不给台词原文/方言——
            # 台词原文会触发 GenerateVideo 内容安全审核（code=2001）
            "有台词": has_line,
            "嘴型": ("画外音·不对口型" if has_line and shot.get("拍摄方向", "正面") == "背镜头"
                     else ("开口说话·嘴巴开合" if has_line else "闭嘴不说话")),
            "配音文件": f"{shot['文件夹']}/配音.wav" if has_line else "",
        }
        tasks.append(task)
    return yaml.safe_dump(
        {"引擎": "trae-builtin/GenerateVideo",
         "模式": "image-to-video-from-start（只传首帧）",
         "视频prompt来源": "每镜的 视频提示词.txt（安全版：不含台词原文/方言/口音，唯一允许喂给 GenerateVideo 的 prompt）",
         "⚠️禁止": "不要把 首帧.txt 或台词原文、方言词粘进视频 prompt（触发安全审核 code=2001）",
         "⚠️自查": f"python3 pipeline/video_prompt_guard.py --episode episodes_output/{topic}",
         "音轨": "视频不需要声音——GenerateVideo 自带的音轨一律丢弃；成片声音只来自 各镜头 配音.wav",
         "⚠️去音轨": f"视频生成完后跑 python3 pipeline/video_mute.py --episode episodes_output/{topic}",
         "任务": tasks},
        allow_unicode=True, sort_keys=False
    )


def build(topic: str):
    ep = load_episode(topic)
    path = write(script_dir(topic) / "视频生成任务清单.yaml", build_video_tasks(ep, topic))
    print(f"✅ 视频生成任务清单：{path}")
    return path


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="生成视频生成任务清单")
    p.add_argument("--topic", required=True, help="题目，比如 红楼梦")
    args = p.parse_args()
    build(args.topic)
