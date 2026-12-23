#!/usr/bin/env python3
"""
一集的完整流水线 harness —— 串行跑完 0→11 步骤。

核心机制：
  每步执行完，把状态写到 剧本/流水线进度.json：
    {
      "当前步骤": 6,
      "总步骤": 12,
      "步骤": [{"序号":0,"标题":"...","状态":"完成/待执行/需LLM介入","耗时":"2.3s","产物":"...","预览":"/files/xxx"}, ...],
      "llm_task": {...}   ← 当需要 LLM/MCP 介入时才出现
    }

  exit code 约定：
    0 = 全部跑完
    2 = 停在某步，需要 Trae LLM 读进度 JSON 自己去调 MCP 工具，回来写回进度
    1 = 真的出错了

用法：
  python3 pipeline/episode_runner.py --topic 红楼梦 --mode auto
  python3 pipeline/episode_runner.py --topic 三国演义 --resume   # 从中断点继续（只跑未完成步骤）

  # Trae LLM 接手 LLM 步骤后：
  python3 pipeline/episode_runner.py --topic 红楼梦 --step-done 7
  python3 pipeline/episode_runner.py --topic 红楼梦 --resume      # 继续往下
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

CONFIG_ROOT = ROOT / "config"
EPISODES_ROOT = ROOT / "episodes_output"


# ---------------------------------------------------------------------------
# 12 步定义（和 Flask 管理后台严格对齐）
# ---------------------------------------------------------------------------

STEPS = [
    {"序号": 0, "图标": "🗺️", "标题": "主线流程描述", "侧": "输入侧"},
    {"序号": 1, "图标": "⚙️", "标题": "当前固定配置", "侧": "输入侧"},
    {"序号": 2, "图标": "🎯", "标题": "输入题目",     "侧": "输入侧"},
    {"序号": 3, "图标": "📝", "标题": "写一集配置",   "侧": "构建侧", "需LLM": True},
    {"序号": 4, "图标": "🏗️", "标题": "构建细节",     "侧": "构建侧",
     "run": "run_build"},
    {"序号": 5, "图标": "🎤", "标题": "生成配音",     "侧": "生产侧",
     "run": "run_voice"},
    {"序号": 6, "图标": "📝", "标题": "组装首尾帧prompt", "侧": "生产侧",
     "run": "run_build"},   # 和步骤4是同一个 build，跑完就到
    {"序号": 7, "图标": "🖼️", "标题": "生成首帧图片", "侧": "生产侧", "需LLM": True},
    {"序号": 8, "图标": "🎞️", "标题": "占位预览版剪映工程", "侧": "生产侧",
     "run": "run_jianying_preview"},
    {"序号": 9, "图标": "🎥", "标题": "整体预览",     "侧": "生产侧",
     "run": "run_preview"},
    {"序号": 10, "图标": "🎬", "标题": "生成镜头视频", "侧": "生产侧", "需LLM": True},
    {"序号": 11, "图标": "🎞️", "标题": "生成剪映工程", "侧": "收尾侧",
     "run": "run_jianying"},
    {"序号": 12, "图标": "✅", "标题": "成片",         "侧": "收尾侧"},
]


# ---------------------------------------------------------------------------
# 进度文件读写
# ---------------------------------------------------------------------------

def progress_path(topic: str) -> Path:
    return EPISODES_ROOT / topic / "剧本" / "流水线进度.json"


def load_progress(topic: str) -> dict:
    p = progress_path(topic)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return init_progress(topic)


def init_progress(topic: str) -> dict:
    d = {
        "集": topic,
        "总步骤": len(STEPS),
        "时间": int(time.time()),
        "步骤": [],
        "当前步骤": -1,
    }
    for s in STEPS:
        d["步骤"].append({
            "序号": s["序号"],
            "图标": s["图标"],
            "标题": s["标题"],
            "侧": s["侧"],
            "状态": "待执行",
            "耗时": "",
            "产物": "",
            "预览": "",
        })
    return d


def save_progress(topic: str, data: dict):
    ep_dir = EPISODES_ROOT / topic
    ep_dir.mkdir(parents=True, exist_ok=True)
    script_dir = ep_dir / "剧本"
    script_dir.mkdir(parents=True, exist_ok=True)
    progress_path(topic).write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                     encoding="utf-8")


def mark_step(data: dict, seq: int, status: str,
              elapsed: str = "", output: str = "", preview: str = ""):
    for s in data["步骤"]:
        if s["序号"] == seq:
            s["状态"] = status
            if elapsed: s["耗时"] = elapsed
            if output:  s["产物"] = output
            if preview: s["预览"] = preview
            break
    if status not in ("待执行",):
        data["当前步骤"] = seq


# ---------------------------------------------------------------------------
# 各步骤实际执行
# ---------------------------------------------------------------------------

def run_build(topic: str) -> tuple[bool, str]:
    """步骤 4/6：harness 规则层构建（纯 Python，0 token）"""
    sys.path.insert(0, str(ROOT))
    from pipeline.prompt_engine import generate_all

    ep_dir = EPISODES_ROOT / topic
    ep_dir.mkdir(parents=True, exist_ok=True)
    try:
        result = generate_all(str(ep_dir), topic)
        if result:
            return True, f"已生成 {len(result)} 个 prompt 文件"
        return True, "构建完成"
    except SystemExit as e:
        return False, str(e)
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def run_voice(topic: str) -> tuple[bool, str]:
    """步骤 5：edge-tts 生成配音"""
    cmd = [sys.executable, str(ROOT / "pipeline" / "tts_generator.py"),
           "--episode", str(EPISODES_ROOT / topic), "--topic", topic]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if p.returncode != 0:
        return False, (p.stderr or p.stdout)[-500:]
    # 从日志里找 "完成 N/M 条"
    out = p.stdout + p.stderr
    for line in reversed(out.splitlines()):
        if "完成" in line and "条配音" in line:
            return True, line.strip()
    return True, "配音生成完毕"


def run_preview(topic: str) -> tuple[bool, str]:
    """步骤 8：ffmpeg 整体预览"""
    sys.path.insert(0, str(ROOT / "Flask"))
    from app import api_gen_preview  # noqa: WPS433
    from flask import Flask
    # 用 Flask test client 调（省得再起进程）
    fake_app = Flask(__name__)
    with fake_app.test_request_context(f"/api/{topic}/generate/preview", method="POST"):
        resp = api_gen_preview(topic)
    code, body = resp if len(resp) == 2 else (200, resp)
    if isinstance(body, tuple): body = body[0]
    try:
        data = json.loads(body) if isinstance(body, str) else body.get_json() if hasattr(body, "get_json") else body
    except Exception:
        data = {"error": str(body)[:200]}
    if data.get("ok"):
        return True, f"{data.get('时长','')} · {data.get('镜头数','')}镜头"
    return False, data.get("error", str(data)[:300])


def run_jianying_preview(topic: str) -> tuple[bool, str]:
    """步骤 8：占位预览版剪映工程（首帧静帧占位 + 配音真实时长对齐）"""
    cmd = [sys.executable, str(ROOT / "pipeline" / "jianying_generator.py"),
           "--episode", str(EPISODES_ROOT / topic), "--preview"]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if p.returncode != 0:
        return False, (p.stderr or p.stdout)[-500:]
    return True, "剪映草稿/draft_info_占位预览版.json 已生成"


def run_jianying(topic: str) -> tuple[bool, str]:
    """步骤 11：剪映草稿（最终版）"""
    cmd = [sys.executable, str(ROOT / "pipeline" / "jianying_generator.py"),
           "--episode", str(EPISODES_ROOT / topic)]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if p.returncode != 0:
        return False, (p.stderr or p.stdout)[-500:]
    return True, "剪映草稿/ 已生成"


# ---------------------------------------------------------------------------
# LLM 步骤：生成任务清单，exit(2) 等 Trae LLM 接手
# ---------------------------------------------------------------------------

def llm_task_for(topic: str, seq: int, step_def: dict) -> dict:
    """生成某个 LLM 步骤需要的任务清单 JSON"""
    ep_dir = EPISODES_ROOT / topic
    task = {"步骤": seq, "标题": step_def["标题"], "说明": step_def.get("标题", "")}

    if seq == 3:
        task["MCP"] = "Trae LLM 直接写 config/剧集/{topic}.yaml"
        task["输入"] = {
            "topic": topic,
            "模板": "config/剧集/_模板.yaml（7 镜头，参考）",
            "输出": f"config/剧集/{topic}.yaml",
        }
        task["怎么做"] = (
            "1. 读 config/剧集/_模板.yaml 理解结构\n"
            "2. 结合 topic 写出新剧集 YAML（镜头数、台词锚点、角色观点）\n"
            "3. 写到 config/剧集/{topic}.yaml\n"
            "4. 调本脚本 `--step-done 3` 继续往下跑"
        )

    elif seq == 7:
        # 列出所有需要 GenerateImage 的首帧.txt / 尾帧.txt
        shots = []
        for sd in sorted(ep_dir.iterdir()):
            if not sd.is_dir() or not sd.name[:3].isdigit():
                continue
            # 首帧：没有首帧.jpg 才需要生成
            first_prompt = sd / "首帧.txt"
            if first_prompt.exists() and not (sd / "首帧.jpg").exists():
                shots.append({
                    "folder": sd.name,
                    "帧": "首帧",
                    "prompt_txt": str(first_prompt),
                    "参考图清单": f"剧本/图像生成任务清单.yaml 里找这个镜头",
                    "输出": str(sd / "首帧.jpg"),
                })
            # 尾帧：必须以首帧为参考图；首帧还没生成就不能做尾帧
            end_prompt = sd / "尾帧.txt"
            if end_prompt.exists() and (sd / "首帧.jpg").exists() and not (sd / "尾帧.jpg").exists():
                shots.append({
                    "folder": sd.name,
                    "帧": "尾帧",
                    "prompt_txt": str(end_prompt),
                    "参考图清单": [str(sd / "首帧.jpg")],
                    "输出": str(sd / "尾帧.jpg"),
                })
        task["MCP"] = "GenerateImage（内置）"
        task["待生成镜头数"] = len(shots)
        task["镜头清单"] = shots
        task["怎么做"] = (
            "1. 逐个调 GenerateImage，prompt 读对应的 首帧.txt / 尾帧.txt 全文\n"
            "2. 首帧的 image_paths 读剧本/图像生成任务清单.yaml 里对应的参考图列表\n"
            "   尾帧的 image_paths 固定为该镜头的 首帧.jpg（尾帧必须以首帧为参考）\n"
            "3. path 设为 folder/首帧 或 folder/尾帧（GenerateImage 会自动加 .jpg）\n"
            "4. 全部生成完 → python3 pipeline/image_postprocess.py --dir episodes_output/{topic}\n"
            "5. 擦水印完 → 调本脚本 `--step-done 7` 继续"
        )

    elif seq == 10:
        shots = []
        for sd in sorted(ep_dir.iterdir()):
            if not sd.is_dir() or not sd.name[:3].isdigit():
                continue
            video_prompt = sd / "视频提示词.txt"
            first_frame = sd / "首帧.jpg"
            end_frame = sd / "尾帧.jpg"
            if video_prompt.exists() and first_frame.exists() and not (sd / "镜头视频.mp4").exists():
                shots.append({
                    "folder": sd.name,
                    "prompt_txt": str(video_prompt),
                    "首帧": str(first_frame),
                    "尾帧": str(end_frame) if end_frame.exists() else None,
                    "输出": str(sd / "镜头视频.mp4"),
                })
        task["MCP"] = "GenerateVideo（内置）"
        task["待生成镜头数"] = len(shots)
        task["镜头清单"] = shots
        task["怎么做"] = (
            "1. 逐个调 GenerateVideo，prompt 读 视频提示词.txt 全文\n"
            "2. image_paths=[首帧.jpg, 尾帧.jpg]（数组顺序即 <图片1>首帧起、<图片2>尾帧止），"
            "duration 不要传（有 bug）\n"
            "3. 画面必须从 <图片1> 的姿态构图开始，连续运动到 <图片2> 的姿态构图结束\n"
            "4. 每条生成完跑 python3 pipeline/image_postprocess.py --video {输出} "
            "（一步擦右下角「AI生成」印记 + 去音轨）\n"
            "5. 全部完成 → 调本脚本 `--step-done 10`"
        )

    return task


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def run(topic: str, *, resume: bool = False, step_done: int | None = None) -> int:
    """
    主循环：串行跑 0→11。
    step_done=N 模式：表示 LLM 刚完成了步骤 N，从 N+1 继续往下跑。
    """
    if step_done is not None:
        data = load_progress(topic)
        # 标记 N 为已完成
        for s in data["步骤"]:
            if s["序号"] == step_done:
                s["状态"] = "完成"
                data["当前步骤"] = step_done
                break
        data.pop("llm_task", None)
        save_progress(topic, data)
        print(f"\n✅ LLM 回报：步骤 {step_done} 已完成，继续往下跑")
    elif resume:
        data = load_progress(topic)
    else:
        # 全新开始
        data = init_progress(topic)

    save_progress(topic, data)

    cfg_exists = (CONFIG_ROOT / "剧集" / f"{topic}.yaml").exists()

    for step_def in STEPS:
        seq = step_def["序号"]
        # 已经完成的跳过
        cur = next((s for s in data["步骤"] if s["序号"] == seq), None)
        if cur and cur["状态"] == "完成":
            print(f"  [{seq:>2}] {step_def['图标']} {step_def['标题']} ✅ 已完成")
            continue

        t0 = time.time()
        print(f"\n🚀 开始步骤 [{seq:>2}] {step_def['图标']} {step_def['标题']} ...")

        # ---- 需要 LLM/MCP 介入的步骤 ----
        if step_def.get("需LLM"):
            # 步骤 3 特殊：config yaml 还没建的话必须先让 LLM 写
            if seq == 3 and cfg_exists:
                # 已有 yaml，直接标完成跳过
                ok, msg = True, "config yaml 已存在，跳过"
            else:
                task = llm_task_for(topic, seq, step_def)
                mark_step(data, seq, "需LLM介入", output="等待 Trae LLM 接手",
                           preview=f"/files/{topic}/?step={seq}")
                data["llm_task"] = task
                save_progress(topic, data)
                print(f"  ⏸️  停住，写入 llm_task（步骤 {seq} 需 LLM/MCP）")
                print(f"  📄 进度文件：{progress_path(topic)}")
                print(f"  🤖 Trae LLM 读 progress → 跑 → `--step-done {seq}`")
                return 2  # 特殊 exit code = 等 LLM

            ok, msg = True, "跳过（已存在）"

        # ---- 步骤 0/1/2：直接标记完成（静态/用户输入）----
        elif seq in (0, 1, 2):
            ok, msg = True, ("固定展示" if seq in (0, 1) else f"题目={topic}")

        # ---- 有 run 函数的步骤 ----
        elif "run" in step_def:
            func = {"run_build": run_build,
                    "run_voice": run_voice,
                    "run_preview": run_preview,
                    "run_jianying_preview": run_jianying_preview,
                    "run_jianying": run_jianying}[step_def["run"]]
            ok, msg = func(topic)

        # ---- 步骤 12 成片：剪映装好就算 ----
        elif seq == 12:
            jianying_dir = EPISODES_ROOT / topic / "剪映草稿"
            ok = jianying_dir.exists()
            msg = "剪映草稿已生成，在剪映 12 里导入" if ok else "等剪映工程生成"

        else:
            ok, msg = True, "（无动作）"

        elapsed = f"{time.time() - t0:.1f}s"
        status = "完成" if ok else "失败"
        mark_step(data, seq, status, elapsed=elapsed, output=msg)
        save_progress(topic, data)

        # 打印进度条
        print(f"  {'✅' if ok else '❌'} [{seq:>2}] {step_def['图标']} {step_def['标题']}  "
              f"[{status}]  {elapsed}  {msg}")

        if not ok:
            print(f"\n❌ 步骤 {seq} 失败，停住。进度文件里能看到。")
            return 1

    # 全部跑完
    print(f"\n🎉 全部 {len(STEPS)} 步完成！")
    print(f"   进度文件：{progress_path(topic)}")
    print(f"   Flask 打开：http://localhost:5001/?topic={topic}")
    return 0


def main():
    ap = argparse.ArgumentParser(description="一集的完整流水线 harness")
    ap.add_argument("--topic", required=True, help="主题词，如 红楼梦 / 三国演义")
    ap.add_argument("--resume", action="store_true", help="从中断点继续跑")
    ap.add_argument("--step-done", type=int, help="告诉 runner：步骤 N 已被 LLM 完成，从 N+1 继续")
    ap.add_argument("--mode", choices=["auto"], help="保留占位，当前只跑 harness 层")
    args = ap.parse_args()

    # 保证 config/剧集 里有 yaml（如果没有，让步骤 3 生成 llm_task）
    cfg_path = CONFIG_ROOT / "剧集" / f"{args.topic}.yaml"
    if not cfg_path.exists() and args.step_done != 3:
        print(f"⚠️  config/剧集/{args.topic}.yaml 不存在 —— 步骤 3 会自动停住让 LLM 生成")

    rc = run(args.topic, resume=args.resume, step_done=args.step_done)
    sys.exit(rc)


if __name__ == "__main__":
    main()
