#!/usr/bin/env python3
# ============================================================
# 视频提示词安全自检 —— 防止把台词原文/方言喂进 GenerateVideo
#
# 背景：GenerateVideo 的内容安全审核会被「具体对白文本」「方言/口音描述」
#       触发，报 code=2001 video security check failed。
#       而首帧.txt 里按对白标注要求是带台词原文的，所以视频必须改用
#       prompt_engine 生成的 视频提示词.txt（不含台词/方言）。
#
# 用法：
#   python3 pipeline/video_prompt_guard.py --episode episodes_output/红楼梦
#
# 检查项：
#   1. 每个镜头的 视频提示词.txt 必须存在
#   2. 不得出现 [本镜配音] / 台词原文 / 说话人： / 发声方式 / 音色 等对白标注
#   3. 不得出现 方言/口音/台词/对白 等禁用词（词表来自 config/引擎.yaml）
#   4. 不得出现任何一句台词的原文片段（≥4 字的分句）
# ============================================================

import argparse
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
EPISODES_DIR = ROOT / "config" / "剧集"
ENGINE_FILE = ROOT / "config" / "引擎.yaml"


def load_rules():
    engine = yaml.safe_load(ENGINE_FILE.read_text(encoding="utf-8")) or {}
    v = (engine.get("视频引擎") or {}).get("视频提示词") or {}
    banned = v.get("禁用词") or []
    fname = v.get("文件名") or "视频提示词.txt"
    return list(banned), fname


def load_shots(topic: str):
    p = EPISODES_DIR / f"{topic}.yaml"
    if not p.exists():
        return []
    ep = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return ep.get("镜头") or []


def load_dialogues(ep: Path) -> list:
    """从 台词本.txt 读 {镜头N: 台词}"""
    out = []
    p = ep / "剧本" / "台词本.txt"
    if not p.exists():
        return out
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [x.strip() for x in line.split("|")]
        if len(parts) >= 3 and parts[2]:
            out.append(parts[2])
    return out


def fragments(line: str) -> set:
    """整句 + 标点切开的分句（≥4 字）——都会被审核抓住"""
    frs = {line.strip()}
    for seg in re.split(r"[，。！？；：、,.!?;:—\-\s「」“”\"'（）()]+", line):
        seg = seg.strip()
        if len(seg) >= 4:
            frs.add(seg)
    return frs


def check(episode_dir: str, topic: str = "") -> list:
    ep = Path(episode_dir)
    topic = topic or ep.name
    banned, fname = load_rules()
    shots = load_shots(topic)
    dialogues = load_dialogues(ep)
    problems = []

    folders = [s["文件夹"] for s in shots] if shots else [
        d.name for d in sorted(ep.iterdir())
        if d.is_dir() and (d / "首帧.txt").exists()
    ]

    for folder in folders:
        vp = ep / folder / fname
        if not vp.exists():
            problems.append(f"{folder}: 缺少 {fname}（先跑 episode_builder.py）")
            continue
        text = vp.read_text(encoding="utf-8")

        # 2. 对白标注残留
        for marker in ("[本镜配音]", "台词原文", "说话人：", "发声方式", "音色"):
            if marker in text:
                problems.append(f"{folder}/{fname}: 出现对白标注「{marker}」")

        # 3. 方言/口音/台词 等禁用词
        for w in banned:
            if w and w in text:
                problems.append(f"{folder}/{fname}: 出现禁用词「{w}」")

        # 4. 台词原文片段
        for line in dialogues:
            for frag in fragments(line):
                if frag and frag in text:
                    problems.append(
                        f"{folder}/{fname}: 出现台词原文片段「{frag}」"
                        f"（整句：{line}）")
                    break
    return problems


def main():
    ap = argparse.ArgumentParser(description="视频提示词安全自检")
    ap.add_argument("--episode", required=True, help="产物目录，比如 episodes_output/红楼梦")
    ap.add_argument("--topic", default="", help="题目（默认取目录名）")
    args = ap.parse_args()

    problems = check(args.episode, args.topic)
    if problems:
        print(f"❌ 视频提示词安全自检未通过（{len(problems)} 处）：")
        for p in problems:
            print(f"   · {p}")
        print("\n修法：删掉 镜头N/视频提示词.txt，重跑 episode_builder.py 让它重新生成；")
        print("      或检查 prompt_engine.video_prompt() 是否带进了台词/方言。")
        sys.exit(1)

    print(f"✅ 视频提示词安全自检通过：{args.episode}（无台词原文、无方言词）")
    sys.exit(0)


if __name__ == "__main__":
    main()
