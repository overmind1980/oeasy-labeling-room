#!/usr/bin/env python3
# ============================================================
# 单集构建器 · 一个 YAML → 一整集产物（总调用）
#
# 输入：config/剧集/{题目}.yaml   （本集唯一配置文件）
# 输出：episodes_output/{题目}/
#         ├── 剧本/{题目}剧本.md      （人读剧本）
#         ├── 剧本/台词本.txt          （喂 TTS）
#         ├── 剧本/情绪本.txt          （喂 TTS）
#         ├── 剧本/语音生成任务清单.yaml
#         ├── 剧本/图像生成任务清单.yaml
#         ├── 剧本/视频生成任务清单.yaml
#         ├── 分镜头脚本.md             （人读分镜）
#         └── 镜头N/首帧.txt + 尾帧.txt （喂图像模型）
#
# 用法：
#   python3 pipeline/episode_builder.py --topic 红楼梦        ← 总调用，跑完全部
#   python3 pipeline/episode_builder.py --topic 红楼梦 --只 剧本  ← 只跑一个子程序
#
# 子程序可单独运行（每个都是一个独立程序）：
#   python3 pipeline/builders/script.py       --topic 红楼梦
#   python3 pipeline/builders/lines.py        --topic 红楼梦
#   python3 pipeline/builders/voice_tasks.py  --topic 红楼梦
#   python3 pipeline/builders/image_tasks.py  --topic 红楼梦
#   python3 pipeline/builders/video_tasks.py  --topic 红楼梦
#   python3 pipeline/builders/storyboard.py   --topic 红楼梦
#
# 耗时 <1 秒，0 LLM token 消耗（台词是 YAML 里写好的）
#
# ============== emit 事件流 ==============
# build() 接受可选回调 emit(evt_dict)。每个事件形如：
#   {"type": "start",  "topic": "红楼梦", "only": null}
#   {"type": "sub_start", "seq": 1, "total": 6, "name": "剧本"}
#   {"type": "sub_done",  "seq": 1, "name": "剧本",
#    "files": ["剧本/红楼梦剧本.md"], "count": 1}
#   {"type": "prompt_start"}
#   {"type": "prompt_done", "shots": 7, "total_prompts": 28, "chars": 105471}
#   {"type": "guard_start", "name": "视频提示词安全自检"}
#   {"type": "guard_pass",  "name": "视频提示词安全自检"}
#   {"type": "guard_fail",  "name": "角色一致性自检", "problems": [...]}
#   {"type": "done",  "topic": "红楼梦", "total_files": 35,
#    "total_bytes": 123456, "files": [...]}
#   {"type": "error", "message": "..."}
#
# Flask SSE 端点：/api/<ep>/build/stream
# ============================================================

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.builders import (  # noqa: E402
    image_tasks, lines, script, storyboard, video_tasks, voice_tasks,
)
from pipeline.builders.common import load_episode, out_dir  # noqa: E402

# 子程序注册表：名字 → (模块, 说明, 产出文件)
SUBPROGRAMS = [
    ("剧本", script, "人读剧本：机位/运镜/挂接/语气/情绪/字幕/配音，逐镜头展开",
     "剧本/{题目}剧本.md"),
    ("台词本", lines, "喂 TTS 的纯台词表 + 情绪表（怎么念）",
     "剧本/台词本.txt、剧本/情绪本.txt"),
    ("语音清单", voice_tasks, "机器读的配音任务清单（音色/语速/音调/情绪/字幕色）",
     "剧本/语音生成任务清单.yaml"),
    ("图像清单", image_tasks, "机器读的图像任务清单（首尾帧 prompt 路径 + 参考图）",
     "剧本/图像生成任务清单.yaml"),
    ("视频清单", video_tasks, "机器读的视频任务清单（首帧 → 视频提示词 → mp4）",
     "剧本/视频生成任务清单.yaml"),
    ("分镜头", storyboard, "人读分镜头脚本（座次表/应援色/对白表/节奏/逐镜）",
     "分镜头脚本.md"),
]


def _rel(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(ROOT))
    except Exception:
        return str(p)


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except Exception:
        return 0


def run_subprograms(topic: str, only: str = None, emit=None):
    """按顺序跑子程序，返回写出的文件路径列表 + emit 进度事件"""
    written = []
    total = len(SUBPROGRAMS)
    seq = 0
    for name, mod, _desc, _out in SUBPROGRAMS:
        if only and name != only:
            continue
        seq += 1
        if emit:
            emit({"type": "sub_start", "seq": seq, "total": total, "name": name})
        t0 = time.monotonic()
        result = mod.build(topic)
        dt = time.monotonic() - t0
        if isinstance(result, list):
            written += result
            files = [_rel(p) for p in result]
        elif result:
            written.append(result)
            files = [_rel(result)]
        else:
            files = []
        if emit:
            emit({"type": "sub_done", "seq": seq, "name": name,
                  "files": files, "count": len(files), "dt_ms": int(dt * 1000)})
    return written


def build(topic: str, only: str = None, emit=None):
    """构建整集。only 非空时只跑对应的子程序（跳过 prompt 与自检）。"""
    if emit:
        emit({"type": "start", "topic": topic, "only": only})

    if only:
        names = [n for n, _, _, _ in SUBPROGRAMS]
        if only not in names:
            raise SystemExit(
                f"❌ 未知子程序 {only!r}\n"
                f"   可选：{'、'.join(names)}"
            )

    ep = load_episode(topic)
    _ = ep  # 配置文件校验（缺「镜头」段会在这里报错退出）

    # 镜头文件夹
    for shot in ep["镜头"]:
        (out_dir(topic) / shot["文件夹"]).mkdir(parents=True, exist_ok=True)

    if emit:
        emit({"type": "folders", "shots": len(ep["镜头"]),
              "folders": [s["文件夹"] for s in ep["镜头"]]})

    written = run_subprograms(topic, only, emit)

    if only:
        if emit:
            total_bytes = sum(_size(p) for p in written)
            emit({"type": "done", "topic": topic, "total_files": len(written),
                  "total_bytes": total_bytes, "files": [_rel(p) for p in written]})
        return written

    # ---- prompt 生成 ----
    if emit:
        emit({"type": "prompt_start"})
    from pipeline.prompt_engine import generate_all
    t0 = time.monotonic()
    prompt_stats = generate_all(str(out_dir(topic)), topic)
    dt = time.monotonic() - t0
    # prompt_stats 可能返回一个 dict（prompt_engine 的 generate_all 改返回值时）
    if isinstance(prompt_stats, dict):
        total_prompts = prompt_stats.get("total_prompts", 0)
        total_chars = prompt_stats.get("chars", 0)
        shots_n = prompt_stats.get("shots", len(ep["镜头"]))
    else:
        # 旧版 generate_all 返回 None 或没有统计
        shots_n = len(ep["镜头"])
        total_prompts = shots_n * 4  # 首帧 + 尾帧 + 视频提示词 + 台词
        total_chars = 0
        out = out_dir(topic)
        for f in out.rglob("*.txt"):
            if "/剧本/" not in str(f.relative_to(out)).replace("\\", "/"):
                total_chars += _size(f)
    if emit:
        emit({"type": "prompt_done", "shots": shots_n,
              "total_prompts": total_prompts, "chars": total_chars,
              "dt_ms": int(dt * 1000)})

    # ---- 三道自检 ----
    guards = [
        ("视频提示词安全自检", "video_prompt_guard", "check",
         "防止把台词原文/方言喂进 GenerateVideo"),
        ("角色一致性自检", "character_lock_guard", "check",
         "每个入画角色的不可变特征必须都在 prompt 里"),
        ("帧参考图自检", "frame_ref_guard", "check",
         "尾帧必须只以本镜首帧为参考图"),
    ]
    for gname, gmod, gfn, _purpose in guards:
        if emit:
            emit({"type": "guard_start", "name": gname, "purpose": _purpose})
        t0 = time.monotonic()
        mod = __import__(f"pipeline.{gmod}", fromlist=[gfn])
        fn = getattr(mod, gfn)
        problems = fn(str(out_dir(topic)), topic)
        dt = time.monotonic() - t0
        if problems:
            if emit:
                emit({"type": "guard_fail", "name": gname,
                      "problems": list(problems), "dt_ms": int(dt * 1000)})
            raise SystemExit(f"❌ {gname} 未通过\n" + "\n".join(f"   · {p}" for p in problems))
        if emit:
            emit({"type": "guard_pass", "name": gname, "dt_ms": int(dt * 1000)})

    # ---- 统计最终产物 ----
    all_written = sorted({p for p in written})
    for shot in ep["镜头"]:
        folder = out_dir(topic) / shot["文件夹"]
        for f in folder.glob("*.txt"):
            # prompt_engine 刚写的 txt
            all_written.append(f)
    all_written = sorted(set(all_written))
    total_bytes = sum(_size(p) for p in all_written)

    if emit:
        emit({"type": "done", "topic": topic,
              "total_files": len(all_written),
              "total_bytes": total_bytes,
              "files": [_rel(p) for p in all_written]})

    return written


def build_event_stream(topic: str, only: str = None):
    """
    迭代器：逐条 yield {'data': '<json>'} 用于 SSE。
    用法：Flask Response(build_event_stream(...), mimetype='text/event-stream')
    """
    import json

    events = []

    def emit(evt):
        events.append(evt)

    try:
        build(topic, only, emit)
    except SystemExit as e:
        emit({"type": "error", "message": str(e)})
    except Exception as e:
        emit({"type": "error", "message": f"{type(e).__name__}: {e}"})

    for evt in events:
        data = json.dumps(evt, ensure_ascii=False)
        yield f"data: {data}\n\n"
    # 结束标记
    yield "event: end\ndata: {}\n\n"


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="一个 YAML → 一整集产物（总调用）")
    p.add_argument("--topic", required=True, help="题目，比如 红楼梦")
    p.add_argument("--只", dest="only", default="",
                   help="只跑某个子程序：" + " / ".join(n for n, _, _, _ in SUBPROGRAMS))
    args = p.parse_args()
    print(f"正在构建《{args.topic}》...\n")

    # 命令行模式：带实时流式进度展示（用 ANSI 颜色）
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    RED = "\033[31m"
    BLUE = "\033[34m"
    RESET = "\033[0m"

    def cli_emit(evt):
        t = evt["type"]
        if t == "start":
            print(f"{BLUE}▶ 构建开始《{evt['topic']}》{RESET}")
        elif t == "sub_start":
            print(f"  {YELLOW}▶ 子程序 {evt['seq']}/{evt['total']}：{evt['name']}{RESET}")
        elif t == "sub_done":
            files = "、".join(evt["files"])
            print(f"    {GREEN}✓{RESET} {evt['name']} → {files}  ({evt['dt_ms']}ms)")
        elif t == "prompt_start":
            print(f"  {YELLOW}▶ 生成首尾帧 prompt + 视频提示词{RESET}")
        elif t == "prompt_done":
            print(f"    {GREEN}✓{RESET} {evt['total_prompts']} 个 prompt，"
                  f"{evt['chars']} 字符  ({evt['dt_ms']}ms)")
        elif t == "guard_start":
            print(f"  {YELLOW}▶ 自检：{evt['name']}{RESET}")
        elif t == "guard_pass":
            print(f"    {GREEN}✓{RESET} {evt['name']} 通过  ({evt['dt_ms']}ms)")
        elif t == "guard_fail":
            print(f"    {RED}✗{RESET} {evt['name']} 未通过：")
            for pb in evt["problems"]:
                print(f"      {RED}·{RESET} {pb}")
        elif t == "done":
            print(f"\n{GREEN}🎉 构建完成《{evt['topic']}》{RESET}")
            print(f"   共 {evt['total_files']} 个文件，"
                  f"{evt['total_bytes']/1024:.1f} KB")
            for f in evt["files"]:
                print(f"   {GREEN}·{RESET} {f}")
        elif t == "error":
            print(f"\n{RED}❌ 构建失败：{evt['message']}{RESET}")

    build(args.topic, args.only or None, cli_emit)
