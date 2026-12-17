#!/usr/bin/env python3
# ============================================================
# 《打标室的日常》· Flask 管理后台（根目录版）
# 支持多集切换（红楼梦/西游记/三体...）
#
# 启动：
#   cd Flask && python3 app.py
#   或   python3 Flask/app.py
#
# 浏览器打开：http://localhost:5001
#
# ⚠️ 引擎现状（2026-12-17）
#   配音 = edge-tts（免费免 Key，脚本直调）
#   图像 = Trae 内置 GenerateImage（Agent 调，本进程无法直接调）
#   视频 = Trae 内置 GenerateVideo（Agent 调，本进程无法直接调）
#   所以网页里图像/视频按钮是「排队 + 提示 Agent 执行」
# ============================================================

import json
import time
import uuid
import base64
import struct
import subprocess
import threading
import os
from pathlib import Path
from flask import Flask, render_template, jsonify, request, send_from_directory

# ========== 路径 ==========
ROOT = Path(__file__).parent.parent         # 项目根（打标室的日常）
EPISODES_ROOT = ROOT / "episodes_output"   # 所有集的产物目录
CONFIG_ROOT = ROOT / "config"               # 角色/场景/镜头 YAML
PIPELINE = ROOT / "pipeline"

app = Flask(__name__, template_folder=str(Path(__file__).parent / "templates"), static_folder=str(Path(__file__).parent / "static"))

# 异步任务表
tasks = {}

# ========== 集 / 镜头扫描 ==========

def list_episodes():
    """扫描 episodes_output/ 下所有子文件夹作为可选集"""
    result = []
    if not EPISODES_ROOT.exists():
        return result
    for d in sorted(EPISODES_ROOT.iterdir()):
        if d.is_dir() and not d.name.startswith("."):
            shots_dirs = [x for x in d.iterdir() if x.is_dir() and x.name[:3].isdigit()]
            result.append({
                "name": d.name,
                "path": str(d),
                "shots_count": len(shots_dirs)
            })
    return result

def get_episode_root(ep_name):
    """返回某集的根目录 Path"""
    return EPISODES_ROOT / ep_name

def list_shot_dirs(ep_root):
    """扫描集里的镜头目录（{三位序号}_{人物}_{景别}），按序号排序"""
    dirs = [d for d in ep_root.iterdir() if d.is_dir() and d.name[:3].isdigit()]
    return sorted(dirs, key=lambda d: d.name[:3])

# ========== 路由 ==========

@app.route("/")
def index():
    episodes = list_episodes()
    current = request.args.get("ep", episodes[0]["name"] if episodes else "")
    return render_template("admin.html",
                           episodes=episodes,
                           current_ep=current,
                           api_status=engine_status())

def engine_status():
    """引擎可用性（当前方案：edge-tts 配音 + Agent 调图像/视频）"""
    return {
        "voice": True,          # edge-tts 免 Key
        "image": "agent",       # 需要 Agent 调 GenerateImage
        "video": "agent",       # 需要 Agent 调 GenerateVideo
        "keys_loaded_from": "无需 API Key（edge-tts 免费）"
    }

@app.route("/api/episodes")
def api_episodes():
    """所有可选集"""
    return jsonify(list_episodes())

@app.route("/api/api-status")
def api_status():
    """前端轮询引擎状态"""
    return jsonify(engine_status())

@app.route("/api/<ep>/shots")
def api_shots(ep):
    ep_root = get_episode_root(ep)
    if not ep_root.exists():
        return jsonify({"error": "集不存在"}), 404

    shots = []
    for shot_dir in list_shot_dirs(ep_root):
        shot = {"id": shot_dir.name, "num": shot_dir.name[:3], "files": {}}
        for fname in ["首帧.txt", "尾帧.txt", "首帧.jpg", "尾帧.jpg",
                      "配音.wav", "镜头视频.mp4"]:
            f = shot_dir / fname
            shot["files"][fname] = {
                "exists": f.exists(),
                "size": f.stat().st_size if f.exists() else 0,
                "url": f"/files/{ep}/{shot_dir.name}/{fname}" if f.exists() else ""
            }
        shots.append(shot)
    return jsonify(shots)

@app.route("/api/<ep>/file/read")
def api_file_read(ep):
    ep_root = get_episode_root(ep)
    rel = request.args.get("path", "")
    full = ep_root / rel
    if not full.exists():
        return jsonify({"error": "文件不存在"}), 404
    return jsonify({"content": full.read_text(encoding="utf-8"), "path": rel})

@app.route("/api/<ep>/file/write", methods=["POST"])
def api_file_write(ep):
    ep_root = get_episode_root(ep)
    data = request.json
    rel = data.get("path", "")
    content = data.get("content", "")
    full = ep_root / rel
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(content, encoding="utf-8")
    return jsonify({"ok": True})

@app.route("/api/<ep>/generate/image", methods=["POST"])
def api_gen_image(ep):
    data = request.json
    shot = data.get("shot")
    frame_type = data.get("frame")
    prompt = data.get("prompt", "")
    task_id = f"img-{uuid.uuid4().hex[:8]}"
    tasks[task_id] = {"status": "queued", "progress": 0, "shot": shot, "episode": ep}
    threading.Thread(target=_gen_image, args=(task_id, ep, shot, frame_type, prompt)).start()
    return jsonify({"task_id": task_id})

@app.route("/api/<ep>/generate/voice", methods=["POST"])
def api_gen_voice(ep):
    data = request.json
    shot = data.get("shot")
    text = data.get("text", "")
    role = data.get("role", "doubao")
    task_id = f"voice-{uuid.uuid4().hex[:8]}"
    tasks[task_id] = {"status": "queued", "progress": 0, "shot": shot, "episode": ep}
    threading.Thread(target=_gen_voice, args=(task_id, ep, shot, text, role)).start()
    return jsonify({"task_id": task_id})

@app.route("/api/<ep>/generate/video", methods=["POST"])
def api_gen_video(ep):
    data = request.json
    shot = data.get("shot")
    task_id = f"video-{uuid.uuid4().hex[:8]}"
    tasks[task_id] = {"status": "queued", "progress": 0, "shot": shot, "episode": ep}
    threading.Thread(target=_gen_video, args=(task_id, ep, shot)).start()
    return jsonify({"task_id": task_id})

@app.route("/api/regenerate/prompts")
def api_regen_prompts():
    """从 config/剧集/{题目}.yaml 重建整集产物（含首尾帧prompt）"""
    topic = request.args.get("topic", request.args.get("ep", "红楼梦"))
    ep_name = request.args.get("ep", topic)
    ep_root = get_episode_root(ep_name)
    if not ep_root.exists():
        return jsonify({"error": "集不存在"}), 404

    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from pipeline.episode_builder import build
    build(topic)
    return jsonify({"ok": True, "msg": f"已按 config/剧集/{topic}.yaml 重建 {ep_name} 全部产物"})

@app.route("/api/task/<task_id>")
def api_task_status(task_id):
    return jsonify(tasks.get(task_id, {"status": "not_found"}))


# ========== 主线流程（翻页页）============

@app.route("/api/<ep>/pipeline")
def api_pipeline(ep):
    """
    这一集的主线流程：输入「红楼梦」三个字之后，逐步都做了什么。

    每一步的状态是【读磁盘实际产物】算出来的，不是写死的文案——
    文件真在就显示已完成，没生成就显示待执行。
    """
    ep_root = get_episode_root(ep)
    if not ep_root.exists():
        return jsonify({"error": "集不存在"}), 404

    script_dir = ep_root / "剧本"

    def has(p):
        return (ep_root / p).exists()

    def count(p, pat="*"):
        d = ep_root / p
        return len(list(d.glob(pat))) if d.exists() else 0

    def n_files(p):
        d = ep_root / p
        if not d.exists():
            return 0
        return sum(1 for x in d.rglob("*") if x.is_file())

    # ---- 统计镜头 ----
    shot_dirs = sorted([d for d in ep_root.iterdir()
                         if d.is_dir() and d.name[:3].isdigit()],
                        key=lambda d: d.name[:3])
    n_shots = len(shot_dirs)
    n_start = sum(1 for d in shot_dirs if (d / "首帧.jpg").exists())
    n_end = sum(1 for d in shot_dirs if (d / "尾帧.jpg").exists())
    n_prompt = sum(1 for d in shot_dirs if (d / "首帧.txt").exists())
    n_voice = sum(1 for d in shot_dirs if (d / "配音.wav").exists())
    n_video = sum(1 for d in shot_dirs if (d / "镜头视频.mp4").exists())

    # ---- 配音真实总时长 ----
    dur_file = script_dir / "配音时长.json"
    total_dur = 0.0
    if dur_file.exists():
        try:
            for row in json.loads(dur_file.read_text(encoding="utf-8")):
                total_dur += float(row.get("duration") or 0)
        except Exception:
            pass

    steps = [
        {
            "序号": 0, "图标": "🎯", "标题": "输入题目",
            "副标题": f"你只说了「{ep}」三个字",
            "说明": "harness 的全部魔法在这一步——之后每一步都是脚本自动跑的，不需要你再说话。",
            "产出": [],
            "命令": "",
            "状态": "完成",
        },
        {
            "序号": 1, "图标": "📝", "标题": "写一集配置",
            "副标题": f"config/剧集/{ep}.yaml",
            "说明": "一集 = 一个 YAML。里面写清楚这一集的题目、台词、镜头顺序、"
                    "每个镜头的动作/挂接/景别/机位/运镜/节奏档位。\n"
                    "空间规则（凳子数量、朝向、座次）、机位库、角色应援色都不在这里，"
                    "它们是全局的，改一次所有集生效。",
            "产出": [f"config/剧集/{ep}.yaml"],
            "命令": f"cp config/剧集/_模板.yaml config/剧集/{ep}.yaml",
            "状态": "完成" if (ROOT / "config" / "剧集" / f"{ep}.yaml").exists() else "待执行",
        },
        {
            "序号": 2, "图标": "🏗️", "标题": "一条命令构建整集",
            "副标题": "episode_builder.py",
            "说明": "把那个 YAML 展开成全部产物：剧本、台词本、三个任务清单、分镜头脚本、"
                    "每个镜头的文件夹，以及首帧/尾帧 prompt。\n"
                    "耗时不到 1 秒，0 LLM token 消耗——因为 prompt 全是模板变量替换出来的。",
            "产出": [
                f"剧本/{ep}剧本.md",
                "剧本/台词本.txt",
                "剧本/语音生成任务清单.yaml",
                "剧本/图像生成任务清单.yaml",
                "剧本/视频生成任务清单.yaml",
                "分镜头脚本.md",
            ],
            "命令": f"python3 pipeline/episode_builder.py --topic {ep}",
            "状态": "完成" if all(has(p) for p in
                                [f"剧本/{ep}剧本.md", "剧本/台词本.txt",
                                 "分镜头脚本.md"]) else "待执行",
        },
        {
            "序号": 3, "图标": "🎤", "标题": "生成配音，拿真实时长",
            "副标题": "tts_generator.py · edge-tts",
            "说明": "从台词本逐条合成，每个角色绑定固定的音色、语速、音调（硬约束，"
                    "缺一项直接报错，不做静默兜底）。\n"
                    "合完用 ffprobe 量出每条台词的真实时长——"
                    "后面剪映工程的时间轴就是按这些真实时长分配的。",
            "产出": [f"{n_shots} 个镜头文件夹里的 配音.wav", "剧本/配音时长.json"],
            "命令": f"python3 pipeline/tts_generator.py --episode episodes_output/{ep} --topic {ep}",
            "详情": f"{n_voice}/{n_shots} 条配音已生成 · 台词总时长 {total_dur:.1f} 秒",
            "状态": "完成" if n_voice and n_voice == n_shots else ("部分完成" if n_voice else "待执行"),
        },
        {
            "序号": 4, "图标": "📝", "标题": "组装首尾帧 prompt",
            "副标题": "prompt_engine.py · 0 token",
            "说明": "从【空间规则库】+【机位库】+【角色应援色】+【本集配置】四层拼出 prompt。\n"
                    "首帧和尾帧共用一段逐字复用的公共段（凳子数量、朝向、座次、背景切片、"
                    "构图锚点、机位、运镜、应援色），只允许动作和特效变——这是首尾帧一致性的第一层保证。\n"
                    "每个有台词的镜头还会带 [本镜配音] 段：说话人 + 发声方式 + 台词原文，"
                    "写清楚是谁在说、说了什么；无台词镜头不输出这段。\n"
                    "另出一份【视频提示词.txt】：不含台词/方言，嘴型只写开口/画外音/闭嘴，"
                    "并自动跑 video_prompt_guard.py 安全自检（防 GenerateVideo 审核拒收）。",
            "产出": [f"{n_shots} 个镜头文件夹里的 首帧.txt / 尾帧.txt / 视频提示词.txt / 台词.txt"],
            "命令": f"python3 pipeline/prompt_engine.py --episode episodes_output/{ep} --topic {ep}",
            "详情": f"{n_prompt}/{n_shots} 个镜头的 prompt 已生成（episode_builder 会自动调用这一步）",
            "状态": "完成" if n_prompt == n_shots and n_shots else "待执行",
        },
        {
            "序号": 5, "图标": "🖼️", "标题": "生成首帧图片",
            "副标题": "Trae 内置 GenerateImage",
            "说明": "Agent 调 GenerateImage，把 prompt 作为文生图提示词，输出 2560x1440 的首帧。\n"
                    "⚠️ 只生成首帧，不做首尾帧插值——独立生成的首尾帧房间布局会变，插值会让画面变形。\n"
                    "⚠️ 工具不覆盖已存在的文件，会另存成 _1，所以生成前必须先删旧图（Flask 已内置）。",
            "产出": [f"{n_shots} 个镜头文件夹里的 首帧.jpg"],
            "命令": "",
            "详情": f"{n_start}/{n_shots} 张首帧已生成 · {n_end}/{n_shots} 张尾帧已生成",
            "状态": "完成" if n_start == n_shots and n_shots else ("部分完成" if n_start else "待执行"),
            "可点击": True,
        },
        {
            "序号": 6, "图标": "🎬", "标题": "生成镜头视频",
            "副标题": "Trae 内置 GenerateVideo",
            "说明": "对每个镜头调 GenerateVideo，串行，一个一个来。\n"
                    "只传首帧，让视频模型从首帧起动；prompt 直接读 视频提示词.txt 全文（已去台词/方言）。\n"
                    "⚠️ duration 参数有序列化 bug，传了会报 validation failed，用默认值 5 秒。\n"
                    "⚠️ 视频不需要声音：生成完跑 python3 pipeline/video_mute.py 去掉 mp4 自带音轨，"
                    "成片声音只来自 配音.wav。\n"
                    "⚠️ 不要把 首帧.txt 里的台词原文 / 方言词粘进视频 prompt，会触发内容安全审核"
                    "（code=2001 video security check failed）——harness 已自动生成安全版 视频提示词.txt，"
                    "并由 video_prompt_guard.py 自检把关。",
            "产出": [f"{n_shots} 个镜头文件夹里的 镜头视频.mp4"],
            "命令": "",
            "详情": f"{n_video}/{n_shots} 个镜头视频已生成",
            "状态": "完成" if n_video == n_shots and n_shots else ("部分完成" if n_video else "待执行"),
            "可点击": True,
        },
        {
            "序号": 7, "图标": "🎞️", "标题": "生成剪映工程",
            "副标题": "jianying_generator.py",
            "说明": "生成剪映 12 原生草稿：视频轨 + 音频轨 + 2 条字幕轨（对白 + 片尾卡）。\n"
                    "字幕带「鲸鱼：」「月亮：」这样的角色名前缀，颜色取该角色的应援色。\n"
                    "⚠️ 剪映 Mac 没有「导入 JSON」入口：要再跑一次 jianying_install.py，"
                    "把草稿装进剪映草稿目录并登记 root_meta_info.json（装之前先退出剪映）。\n"
                    "另外附一个 ffmpeg 兜底合成脚本。",
            "产出": ["剪映草稿/draft_info.json", "剪映草稿/draft_meta_info.json",
                     "剪映草稿/draft_cover.jpg", "剪映草稿/合成.sh", "剪映草稿/导入说明.md"],
            "命令": f"python3 pipeline/jianying_generator.py --episode episodes_output/{ep} && "
                    f"python3 pipeline/jianying_install.py --episode episodes_output/{ep}",
            "状态": "完成" if has("剪映草稿/draft_info.json") else "待执行",
        },
        {
            "序号": 8, "图标": "✅", "标题": "成片",
            "副标题": "成片/{ep}-最终成片.mp4",
            "说明": "把草稿导进剪映微调，或直接跑兜底脚本一键合成。",
            "产出": [f"成片/{ep}-最终成片.mp4"],
            "命令": f"cd episodes_output/{ep}/剪映草稿 && bash 合成.sh",
            "状态": "完成" if has(f"成片/{ep}-最终成片.mp4") else "待执行",
        },
    ]

    done = sum(1 for s in steps if s["状态"] == "完成")
    return jsonify({
        "集": ep,
        "步骤": steps,
        "总步骤": len(steps),
        "已完成": done,
        "镜头数": n_shots,
        "总时长": round(total_dur, 1),
    })


# ========== 固定配置（harness 的"永远不变"那部分）============

@app.route("/api/config/tree")
def api_config_tree():
    """
    配置目录树。
    这些就是 harness 里【固定下来】的东西：改一次，所有集自动同步。
    """
    import yaml as _yaml

    def read(rel):
        p = CONFIG_ROOT / rel
        if not p.exists():
            return None
        return _yaml.safe_load(p.read_text(encoding="utf-8"))

    tree = []
    shots = read("镜头规则.yaml")
    if shots:
        tree.append({
            "key": "镜头规则",
            "文件": "config/镜头规则.yaml",
            "作用": "⭐ 全局空间规则库：凳子数量、朝向、座次、景别、邻座挂接、构图锚点。改这里，所有集的 prompt 立刻同步。",
            "数据": shots,
        })

    cam = read("机位.yaml")
    if cam:
        tree.append({
            "key": "机位库",
            "文件": "config/机位.yaml",
            "作用": "⭐ 摄影机位库：几人入画、从哪个角度拍、镜头怎么运动、整集节奏怎么起伏。改这里，所有集的运镜和机位立刻同步。",
            "数据": cam,
        })

    colors = read("应援色.yaml")
    if colors:
        tree.append({
            "key": "应援色总表",
            "文件": "config/应援色.yaml",
            "作用": "⭐ 节目视觉规范：五个角色的代表色 + 字幕/凳子/特效/氛围光的统一规则。角色自己的颜色在 config/角色/*.yaml 的「应援色」段，这里是汇总视图。",
            "数据": colors,
        })

    roles_dir = CONFIG_ROOT / "角色"
    if roles_dir.exists():
        for f in sorted(roles_dir.glob("*.yaml")):
            if f.stem.startswith("_"):
                continue
            tree.append({
                "key": f"角色/{f.stem}",
                "文件": f"config/角色/{f.name}",
                "作用": "角色设定：长相、口癖、声音绑定、性格。改这里，这个角色在所有集里都变。",
                "数据": _yaml.safe_load(f.read_text(encoding="utf-8")),
            })

    scenes_dir = CONFIG_ROOT / "场景"
    if scenes_dir.exists():
        for f in sorted(scenes_dir.glob("*.yaml")):
            if f.stem.startswith("_"):
                continue
            tree.append({
                "key": f"场景/{f.stem}",
                "文件": f"config/场景/{f.name}",
                "作用": "场景设定：房间长什么样、有哪些家具、默认镜头。",
                "数据": _yaml.safe_load(f.read_text(encoding="utf-8")),
            })

    eng = read("引擎.yaml")
    if eng:
        tree.append({
            "key": "引擎",
            "文件": "config/引擎.yaml",
            "作用": "引擎配置：图像/视频/语音/合成走哪条路。换引擎只改这一个文件。",
            "数据": eng,
        })

    return jsonify(tree)


@app.route("/api/config/episode")
def api_config_episode():
    """某集的配置（config/剧集/{题目}.yaml）"""
    import yaml as _yaml
    topic = request.args.get("topic", "")
    p = CONFIG_ROOT / "剧集" / f"{topic}.yaml"
    if not p.exists():
        return jsonify({"error": "集配置不存在"}), 404
    return jsonify({
        "文件": f"config/剧集/{p.name}",
        "作用": "这一集的全部内容：台词、镜头顺序、动作、挂接。一集 = 一个 YAML。",
        "数据": _yaml.safe_load(p.read_text(encoding="utf-8")),
    })

# 静态文件服务
@app.route("/files/<ep>/<path:filepath>")
def serve_file(ep, filepath):
    return send_from_directory(str(get_episode_root(ep)), filepath)


# ========== 清理冗余产物 ==========

# 镜头文件夹里"应该存在"的正式产物（其余都是残留）
_CANON_FILES = {"首帧.txt", "尾帧.txt", "首帧.jpg", "尾帧.jpg",
                "配音.wav", "配音.mp3", "镜头视频.mp4"}


@app.route("/api/<ep>/cleanup", methods=["POST"])
def api_cleanup(ep):
    """
    清掉镜头文件夹里的冗余产物：工具留下的 _1 副本、手工备份的 _旧背景 等。
    正式产物（首帧/尾帧/配音/视频）保留不动——重新生成时直接覆盖。
    """
    ep_root = get_episode_root(ep)
    if not ep_root.exists():
        return jsonify({"error": "集不存在"}), 404

    removed = []
    for shot_dir in list_shot_dirs(ep_root):
        for f in shot_dir.iterdir():
            if not f.is_file():
                continue
            if f.name in _CANON_FILES:
                continue
            # 保留所有非图片/视频的文本类产物（如分镜说明）
            if f.suffix.lower() not in (".jpg", ".jpeg", ".png", ".mp4", ".mov", ".webm"):
                continue
            removed.append(f"{shot_dir.name}/{f.name}")
            f.unlink()

    return jsonify({
        "ok": True,
        "removed": removed,
        "msg": (f"已清理 {len(removed)} 个冗余文件" if removed else "没有冗余文件"),
    })

# ========== 真实生成 ==========

def _gen_image(task_id, ep, shot, frame_type, prompt):
    """
    图像生成 —— 当前引擎是 Trae 内置 GenerateImage（Agent 侧调用）。
    本进程无法直接调，所以这里做三件事：
      1. 把 prompt 落盘到 {镜头}/{首帧|尾帧}.txt（网页上已经能编辑保存）
      2. 清掉同名的旧图和工具留下的 _1 后缀副本（保证是「覆盖」而不是「又多一张」）
      3. 返回一个「待 Agent 执行」的明确指引
    """
    try:
        tasks[task_id]["status"] = "running"
        tasks[task_id]["progress"] = 30

        frame_cn = "首帧" if frame_type in ("start", "首帧") else "尾帧"
        shot_dir = get_episode_root(ep) / shot
        if not shot_dir.exists():
            tasks[task_id].update({"status": "error", "msg": f"镜头目录不存在：{shot}"})
            return

        txt = shot_dir / f"{frame_cn}.txt"
        if prompt.strip():
            txt.write_text(prompt, encoding="utf-8")

        # 覆盖式重生成：先删旧图，工具就会直接写 {帧}.jpg 而不会再产出 {帧}_1.jpg
        img = shot_dir / f"{frame_cn}.jpg"
        removed = []
        for stale in [img, shot_dir / f"{frame_cn}_1.jpg"]:
            if stale.exists():
                stale.unlink()
                removed.append(stale.name)

        tasks[task_id]["progress"] = 60
        tasks[task_id].update({
            "status": "await_agent",
            "progress": 60,
            "prompt_file": str(txt),
            "output_path": str(img),
            "msg": (
                f"📌 prompt 已保存到 {txt}\n"
                + (f"   已删除旧图：{'、'.join(removed)}\n" if removed else "")
                + f"请让 Agent 调用 GenerateImage：\n"
                f"  prompt = 读取 {txt}\n"
                f"  path   = {shot_dir / frame_cn}\n"
                f"  size   = 2560x1440"
            )
        })
    except Exception as e:
        tasks[task_id].update({"status": "error", "msg": str(e)})


def _gen_voice(task_id, ep, shot, text, role):
    """edge-tts 配音（免费免 Key）"""
    try:
        tasks[task_id]["status"] = "running"
        tasks[task_id]["progress"] = 10

        if not text.strip():
            tasks[task_id].update({"status": "error", "msg": "台词为空"})
            return

        shot_dir = get_episode_root(ep) / shot
        shot_dir.mkdir(parents=True, exist_ok=True)
        out = shot_dir / "配音.wav"

        # 复用 pipeline/tts_generator.py 的音色映射逻辑
        sys_path = str(ROOT)
        import sys
        if sys_path not in sys.path:
            sys.path.insert(0, sys_path)
        from pipeline.tts_generator import synthesize_one

        tasks[task_id]["progress"] = 30
        dur = synthesize_one(text, role, out)

        tasks[task_id]["progress"] = 100
        tasks[task_id].update({
            "status": "done",
            "progress": 100,
            "duration_sec": round(float(dur), 1) if dur else None,
            "output": f"/files/{ep}/{shot}/配音.wav",
            "msg": f"✅ {shot} 配音完成（{role}, {dur:.1f}s）" if dur else f"✅ {shot} 配音完成"
        })
    except Exception as e:
        tasks[task_id].update({"status": "error", "msg": f"{type(e).__name__}: {e}"})


def _gen_video(task_id, ep, shot):
    """
    视频生成 —— 当前引擎是 Trae 内置 GenerateVideo（Agent 侧调用）。
    这里给出完整调用参数，Agent 照着执行即可。
    """
    try:
        tasks[task_id]["status"] = "running"
        tasks[task_id]["progress"] = 20

        ep_root = get_episode_root(ep)
        shot_dir = ep_root / shot
        first = shot_dir / "首帧.jpg"
        if not first.exists():
            tasks[task_id].update({
                "status": "error",
                "msg": "首帧.jpg 不存在 —— 请先生成首帧再生成视频"
            })
            return

        # 视频 prompt 只认安全版 视频提示词.txt（不含台词原文/方言）；
        # 没有这个文件才退回旧的「前缀 + 尾帧动作」拼法。
        vp = shot_dir / "视频提示词.txt"
        if vp.exists():
            prompt = vp.read_text(encoding="utf-8").strip()
        else:
            prompt = ""
            try:
                import yaml as _yaml
                eng = _yaml.safe_load((CONFIG_ROOT / "引擎.yaml").read_text(encoding="utf-8"))
                ve = eng.get("视频引擎", {})
                prompt = ve.get("提示词前缀", "") + " " + ve.get("提示词后缀", "")
            except Exception:
                prompt = "严格以<图片1>作为画面起始帧，保持场景、房间布局、角色造型、配色、画风完全不变。"

        # 动作描述从尾帧 prompt 的差异段里抠（只在没有 视频提示词.txt 的旧产物上兜底）
        tail_txt = shot_dir / "尾帧.txt"
        action = ""
        if not vp.exists() and tail_txt.exists():
            for line in tail_txt.read_text(encoding="utf-8").splitlines():
                if line.strip().startswith("嘴巴") or line.strip().startswith("特效"):
                    action = line.strip()
                    break

        # 覆盖式重生成：删掉旧视频，避免工具写成 镜头视频_1.mp4
        vid = shot_dir / "镜头视频.mp4"
        removed = []
        for stale in [vid, shot_dir / "镜头视频_1.mp4"]:
            if stale.exists():
                stale.unlink()
                removed.append(stale.name)

        tasks[task_id]["progress"] = 60
        tasks[task_id].update({
            "status": "await_agent",
            "progress": 60,
            "prompt": f"{prompt} {action}".strip(),
            "image_paths": [str(first)],
            "output_path": str(vid),
            "resolution": "720p",
            "ratio": "16:9",
            "msg": (
                f"📌 请让 Agent 调用 GenerateVideo：\n"
                + (f"   已删除旧视频：{'、'.join(removed)}\n" if removed else "")
                + f"  image_paths = [{first}]\n"
                f"  file_path   = {vid}\n"
                f"  resolution  = 720p   ratio = 16:9\n"
                f"  prompt      = {prompt} {action}\n"
                f"  ⚠️ 不要传 duration 参数（有序列化 bug）"
            )
        })
    except Exception as e:
        tasks[task_id].update({"status": "error", "msg": str(e)})


# ========== 启动 ==========
if __name__ == "__main__":
    port = int(os.environ.get("FLASK_PORT", "5001"))

    print(f"""
╔══════════════════════════════════════════════════════════╗
║   打标室的日常 · Flask 管理后台（根目录版）                ║
║                                                           ║
║   🎬 浏览器打开：http://localhost:{port}                         ║
║                                                           ║
║   📂 根目录：{ROOT}
║   📂 集目录：{EPISODES_ROOT}
║                                                           ║
║   🔧 引擎：                                                ║
║     配音 edge-tts : ✅ 免费免 Key                            ║
║     图像 GenerateImage : 📌 Agent 调用（本进程给参数）      ║
║     视频 GenerateVideo : 📌 Agent 调用（本进程给参数）      ║
║                                                           ║
║   📐 空间规则见 config/镜头规则.yaml（座位/朝向/邻座挂接）  ║
╚══════════════════════════════════════════════════════════╝
""")
    app.run(host="0.0.0.0", port=port, debug=True)
