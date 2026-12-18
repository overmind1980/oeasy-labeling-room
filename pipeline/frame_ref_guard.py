#!/usr/bin/env python3
# ============================================================
# 帧参考图自检 —— 保证「尾帧只以本镜首帧为参考图」这条硬规则不被违反
#
# ============ 为什么需要 ============
# 2026-12-18 实测踩坑：001 尾帧生成时，参考图列表里除了本镜首帧，
# 还带了角色立绘（角色/*/base.png）。模型照抄了立绘里
# 智谱清言的「银色金属脑袋」，把首帧里正确的米白色圆脸覆盖掉了。
#
# 根因不是模型不听话，而是 harness 没说清楚：
#   ① 尾帧的参考图列表塞了不该塞的东西
#   ② 尾帧.txt 的提示词没告诉模型「<图片1> 就是本镜首帧」
#
# 所以本脚本把规则变成可执行的自检：
#   1. 图像生成任务清单.yaml 里，尾帧参考图必须【只有本镜首帧】
#   2. 尾帧.txt 必须声明「<图片1> 就是本镜首帧」
#   3. 尾帧.txt 不许出现「参考图纠偏」段（那是首帧专属）
#
# 用法：
#   python3 pipeline/frame_ref_guard.py --episode episodes_output/红楼梦
# ============================================================

import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
TASK_FILE = "剧本/图像生成任务清单.yaml"


def check(episode_dir: str, topic: str = "") -> list:
    ep = Path(episode_dir)
    problems = []

    # ---- 1. 任务清单：尾帧参考图必须只有本镜首帧 ----
    task_path = ep / TASK_FILE
    if not task_path.exists():
        return [f"缺少 {TASK_FILE}（先跑 episode_builder.py）"]

    try:
        data = yaml.safe_load(task_path.read_text(encoding="utf-8")) or {}
    except Exception as e:
        return [f"{TASK_FILE} 解析失败：{e}"]

    for task in data.get("任务") or []:
        folder = task.get("文件夹") or ""
        tail_refs = task.get("尾帧参考图") or []
        expected = f"{folder}/首帧.jpg"

        if not tail_refs:
            problems.append(f"{folder}: 尾帧参考图为空（应为本镜首帧 {expected}）")
            continue
        if len(tail_refs) != 1:
            problems.append(
                f"{folder}: 尾帧参考图有 {len(tail_refs)} 张，必须只有 1 张（本镜首帧）——"
                f"多传角色立绘会污染角色造型：{tail_refs}")
        first = str(tail_refs[0]).split("#")[0].strip()
        if first != expected:
            problems.append(
                f"{folder}: 尾帧第一参考图应为 {expected}，实际是 {first}")

        # ---- 2. 尾帧.txt 必须声明 <图片1> 是首帧 ----
        tail_txt = ep / folder / "尾帧.txt"
        if not tail_txt.exists():
            continue
        text = tail_txt.read_text(encoding="utf-8")

        if "<图片1>" not in text or "首帧" not in text:
            problems.append(
                f"{folder}/尾帧.txt: 没有声明「<图片1> 就是本镜首帧」"
                "（模型不知道哪张参考图是基准帧）")

        # ---- 3. 尾帧不该有「参考图纠偏」段 ----
        if "[参考图纠偏]" in text:
            problems.append(
                f"{folder}/尾帧.txt: 出现了「[参考图纠偏]」段——"
                "尾帧只以本镜首帧为参考，不该纠偏"
                "（「参考图里是银色」这种句子会反向诱导模型画错）")

    return problems


def main():
    ap = argparse.ArgumentParser(description="帧参考图自检")
    ap.add_argument("--episode", required=True, help="产物目录，比如 episodes_output/红楼梦")
    ap.add_argument("--topic", default="", help="题目（默认取目录名）")
    args = ap.parse_args()

    problems = check(args.episode, args.topic)
    if problems:
        print(f"❌ 帧参考图自检未通过（{len(problems)} 处）：")
        for p in problems:
            print(f"   · {p}")
        print("\n修法：改 pipeline/prompt_engine.py 的 ref_paths_for_shot() 和 assemble()，"
              "再重跑 episode_builder.py。")
        sys.exit(1)

    print(f"✅ 帧参考图自检通过：{args.episode}（尾帧只以本镜首帧为参考图）")
    sys.exit(0)


if __name__ == "__main__":
    main()
