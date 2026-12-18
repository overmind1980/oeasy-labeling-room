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
from flask import Flask, render_template, jsonify, request, send_from_directory, Response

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


@app.route("/api/<ep>/build", methods=["POST"])
def api_build(ep):
    """
    跑构建子程序。
      传 {"子程序": "剧本"}  → 只跑那一个
      传 {}                  → 跑总调用（6 个子程序 + prompt + 三道自检）
    """
    data = request.json or {}
    only = (data.get("子程序") or "").strip()

    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from pipeline.episode_builder import SUBPROGRAMS, build

    if only:
        names = [n for n, _, _, _ in SUBPROGRAMS]
        if only not in names:
            return jsonify({"ok": False,
                            "error": f"未知子程序 {only!r}，可选：{'、'.join(names)}"}), 400

    try:
        written = build(ep, only or None)
    except SystemExit as e:
        return jsonify({"ok": False, "error": str(e)}), 400

    rel = [str(Path(p).relative_to(ROOT)) for p in written]
    msg = (f"已重建「{only}」：{len(written)} 个文件" if only
           else f"已按 config/剧集/{ep}.yaml 重建整集：{len(written)} 个文件")
    return jsonify({"ok": True, "msg": msg, "文件": rel})


@app.route("/api/<ep>/build/stream")
def api_build_stream(ep):
    """
    流式 SSE：构建过程每一步都实时推给前端。
    前端 EventSource 逐条接收，实时渲染进度。
    query: ?only=剧本  （可选，只跑某个子程序）
    """
    only = (request.args.get("only") or "").strip() or None

    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from pipeline.episode_builder import SUBPROGRAMS, build_event_stream

    if only:
        names = [n for n, _, _, _ in SUBPROGRAMS]
        if only not in names:
            return jsonify({"ok": False,
                            "error": f"未知子程序 {only!r}，可选：{'、'.join(names)}"}), 400

    gen = build_event_stream(ep, only)
    resp = Response(gen, mimetype="text/event-stream")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["X-Accel-Buffering"] = "no"  # nginx: 不要缓冲
    return resp


@app.route("/api/<ep>/voice/stream")
def api_voice_stream(ep):
    """
    流式 SSE：生成配音，每生成一条推一条事件。
    query: ?folder=001_深度求索_特写  （可选，只跑某个镜头）
    """
    import json as _json
    only_folder = request.args.get("folder", "").strip() or None

    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from pipeline.tts_generator import generate_all

    ep_dir = ROOT / "episodes_output" / ep
    if not ep_dir.exists():
        def _err():
            yield f"data: {_json.dumps({'type':'error','message':f'集不存在：{ep_dir}'},ensure_ascii=False)}\n\n"
            yield "event: end\ndata: {}\n\n"
        resp = Response(_err(), mimetype="text/event-stream")
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    def stream():
        events = []
        try:
            generate_all(str(ep_dir), ep, emit=events.append, only_folder=only_folder)
        except SystemExit as e:
            events.append({"type": "error", "message": str(e)})
        except Exception as e:
            events.append({"type": "error", "message": f"{type(e).__name__}: {e}"})

        for evt in events:
            yield f"data: {_json.dumps(evt, ensure_ascii=False)}\n\n"
        yield "event: end\ndata: {}\n\n"

    resp = Response(stream(), mimetype="text/event-stream")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["X-Accel-Buffering"] = "no"
    return resp


@app.route("/api/<ep>/assets")
def api_ep_assets(ep):
    """
    返回某集所有镜头的完整资产清单——前端「看/改/重跑」全依赖这一个接口：
      配音、首帧、尾帧、视频（文件路径）
      台词原文、情绪、首帧/尾帧/视频 prompt（可改的文本）
      文件夹 → 镜头号映射
    """
    import yaml as _yaml

    ep_dir = ROOT / "episodes_output" / ep
    if not ep_dir.exists():
        return jsonify({"error": f"集不存在：{ep_dir}"}), 404

    cfg_path = CONFIG_ROOT / "剧集" / f"{ep}.yaml"
    shots_cfg = []
    if cfg_path.exists():
        cfg = _yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        shots_cfg = cfg.get("镜头") or []

    # 台词本：镜头号 → (角色, 台词原文)
    lines_map = {}
    lines_path = ep_dir / "剧本" / "台词本.txt"
    if lines_path.exists():
        lines_text = lines_path.read_text(encoding="utf-8")
        cur_shot = None
        for raw in lines_text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("镜头") and "|" in line:
                # 新镜头
                parts = line.split("|")
                cur_shot = parts[0].strip()
                role = parts[1].strip() if len(parts) > 1 else ""
                text = "|".join(parts[2:]).strip() if len(parts) > 2 else ""
                lines_map[cur_shot] = {"role": role, "text": text}
            elif cur_shot and cur_shot in lines_map:
                lines_map[cur_shot]["text"] += "\n" + raw

    # 情绪本：镜头号 → 情绪
    emo_map = {}
    emo_path = ep_dir / "剧本" / "情绪本.txt"
    if emo_path.exists():
        for line in emo_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("镜头") and "|" in line:
                parts = line.split("|")
                emo_map[parts[0].strip()] = parts[1].strip() if len(parts) > 1 else ""

    # prompt 文件：首帧.txt / 尾帧.txt / 视频提示词.txt / 台词.txt
    def _read_text(p: Path) -> str | None:
        if p.exists():
            return p.read_text(encoding="utf-8")
        return None

    assets = []
    for shot in shots_cfg:
        folder = shot.get("文件夹")
        if not folder:
            continue
        d = ep_dir / folder
        if not d.exists():
            continue

        shot_num_str = f"镜头{shot.get('序号')}"
        line_info = lines_map.get(shot_num_str, {})
        emotion = emo_map.get(shot_num_str, "")

        # 台词原文：优先用台词本里的，镜头 YAML 里的台词作 fallback
        text_raw = line_info.get("text") or ""
        if not text_raw:
            text_raw = shot.get("台词") or ""

        item = {
            "镜头": shot.get("序号"),
            "文件夹": folder,
            "shot_key": shot_num_str,
            "人物": shot.get("人物", ""),
            "说话人": shot.get("说话人", "") or "",
            "景别": shot.get("景别", ""),
            "情绪": emotion or shot.get("情绪") or "",
            "台词原文": text_raw,
            "台词_角色": line_info.get("role") or shot.get("说话人") or "",
            # prompt 文本（可直接改）
            "首帧_prompt": _read_text(d / "首帧.txt"),
            "尾帧_prompt": _read_text(d / "尾帧.txt"),
            "视频_prompt": _read_text(d / "视频提示词.txt"),
            "镜头_台词_txt": _read_text(d / "台词.txt"),
            # 文件路径（可直接用 <audio>/<img>/<video>）
            "配音": None, "首帧": None, "尾帧": None, "视频": None,
            "已生成_首帧": False, "已生成_尾帧": False, "已生成_配音": False,
        }
        for f in d.iterdir():
            if f.is_dir() or f.name.endswith(".txt"):
                continue
            rel = f"/files/{ep}/{folder}/{f.name}"
            if f.stem.startswith("尾帧") and f.suffix in (".jpg", ".png", ".webp"):
                item["尾帧"] = rel; item["已生成_尾帧"] = True
            elif f.stem.startswith("首帧") and f.suffix in (".jpg", ".png", ".webp"):
                item["首帧"] = rel; item["已生成_首帧"] = True
            elif f.suffix == ".mp4":
                item["视频"] = rel
            elif f.suffix in (".wav", ".mp3") and ("配音" in f.stem or f.stem == "配音"):
                item["配音"] = rel; item["已生成_配音"] = True
        assets.append(item)

    return jsonify({"集": ep, "镜头数": len(assets), "镜头": assets})


@app.route("/api/<ep>/prompt/save", methods=["POST"])
def api_prompt_save(ep):
    """
    保存 prompt 文本。body: {"folder": "002_xxx", "kind": "首帧", "text": "..."}
    kind: 首帧 / 尾帧 / 视频提示词 / 台词
    """
    data = request.json or {}
    folder = data.get("folder", "").strip()
    kind = data.get("kind", "").strip()
    text = data.get("text", "")
    if not folder or not kind:
        return jsonify({"ok": False, "error": "缺少 folder 或 kind"}), 400
    mapping = {
        "首帧": "首帧.txt", "尾帧": "尾帧.txt",
        "视频提示词": "视频提示词.txt", "台词": "台词.txt",
    }
    fname = mapping.get(kind)
    if not fname:
        return jsonify({"ok": False, "error": f"未知 kind={kind}，可选 {'、'.join(mapping)}"}), 400
    path = ROOT / "episodes_output" / ep / folder / fname
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return jsonify({"ok": True, "文件": str(path.relative_to(ROOT)), "字节": len(text.encode("utf-8"))})


@app.route("/api/<ep>/lines/save", methods=["POST"])
def api_lines_save(ep):
    """
    保存台词本里某镜头的台词。body: {"shot": "镜头2", "text": "改后的台词"}
    更新 episodes_output/{ep}/剧本/台词本.txt 中对应镜头段。
    """
    data = request.json or {}
    shot = data.get("shot", "").strip()
    new_text = data.get("text", "")
    if not shot:
        return jsonify({"ok": False, "error": "缺少 shot（比如 镜头2）"}), 400

    lines_path = ROOT / "episodes_output" / ep / "剧本" / "台词本.txt"
    if not lines_path.exists():
        return jsonify({"ok": False, "error": f"台词本不存在：{lines_path}"}), 404

    # 解析并重建台词本：只替换指定 shot 的 text，其余原样保留
    text = lines_path.read_text(encoding="utf-8")
    new_text_normalized = new_text.rstrip("\n") + "\n"

    out_lines = []
    cur_shot = None
    replaced = False
    # 把文件按「镜头头行 | 续行」切分
    # 先找 shot 在第几行（头行），然后收集从这行到下一个镜头头行之前的所有续行
    raw_lines = text.splitlines(keepends=True)
    i = 0
    while i < len(raw_lines):
        line = raw_lines[i]
        stripped = line.strip()
        if stripped.startswith(shot + "|") or stripped.startswith(shot + " |"):
            # 头行：保留，把新台词写到下一行之后（跳过旧续行）
            out_lines.append(line)  # 头行不动
            # 写新台词（多行文保留原格式）
            for nl in new_text_normalized.splitlines(keepends=True):
                if nl.strip():  # 跳过空行
                    out_lines.append(nl if nl.endswith("\n") else nl + "\n")
            replaced = True
            # 跳过旧续行：直到下一个镜头头行或文件尾
            i += 1
            while i < len(raw_lines):
                next_line = raw_lines[i].strip()
                if next_line.startswith("镜头") and "|" in next_line:
                    break
                if next_line.startswith("#") or next_line == "":
                    # 注释/空行算到下一段
                    break
                i += 1
            continue
        out_lines.append(line)
        i += 1

    if not replaced:
        return jsonify({"ok": False,
                        "error": f"台词本里找不到 {shot}，现有镜头："
                                 + "、".join([l.split("|")[0].strip()
                                             for l in raw_lines
                                             if l.strip().startswith("镜头") and "|" in l])}), 400

    lines_path.write_text("".join(out_lines), encoding="utf-8")
    # 顺手也更新对应镜头文件夹里的台词.txt（tts_generator 两种来源都支持）
    folders_dir = ROOT / "episodes_output" / ep
    try:
        shot_num = int(shot.replace("镜头", "").strip())
        # 找第 N 个文件夹（按三位数字序号排序）
        shot_folders = sorted([d for d in folders_dir.iterdir()
                               if d.is_dir() and d.name != "剧本" and d.name != "剪映草稿"])
        if 1 <= shot_num <= len(shot_folders):
            (shot_folders[shot_num - 1] / "台词.txt").write_text(new_text, encoding="utf-8")
    except Exception:
        pass

    return jsonify({"ok": True, "替换": shot, "字节": len(new_text.encode("utf-8"))})


@app.route("/api/<ep>/files/upload", methods=["POST"])
def api_files_upload(ep):
    """
    上传替换文件（图片/音频/视频）。multipart: file + folder + kind
    kind: 首帧 / 尾帧 / 配音 / 视频
    上传后自动覆盖对应文件（首帧.jpg、尾帧.jpg、配音.wav、镜头视频.mp4）。
    """
    folder = request.form.get("folder", "").strip()
    kind = request.form.get("kind", "").strip()
    if not folder or not kind or "file" not in request.files:
        return jsonify({"ok": False, "error": "需要 folder + kind + file"}), 400

    f = request.files["file"]
    mapping = {
        "首帧": "首帧.jpg", "尾帧": "尾帧.jpg",
        "配音": "配音.wav", "视频": "镜头视频.mp4",
    }
    target_name = mapping.get(kind)
    if not target_name:
        return jsonify({"ok": False, "error": f"未知 kind={kind}，可选 {'、'.join(mapping)}"}), 400

    # 如果用户传的扩展名跟 target 不一样（比如上传 png 想当首帧），也用 target 名
    target_path = ROOT / "episodes_output" / ep / folder / target_name
    target_path.parent.mkdir(parents=True, exist_ok=True)
    f.save(target_path)
    size = target_path.stat().st_size
    return jsonify({"ok": True, "文件": str(target_path.relative_to(ROOT)), "字节": size})


@app.route("/api/<ep>/build_files")
def api_build_files(ep):
    """
    返回某集的 6 个构建产物文件列表（剧本文件夹 + 分镜头脚本）。
    """
    ep_dir = ROOT / "episodes_output" / ep
    if not ep_dir.exists():
        return jsonify({"error": f"集不存在：{ep_dir}"}), 404

    files = [
        {"相对路径": "剧本/红楼梦剧本.md", "显示名": "剧本/红楼梦剧本.md", "类型": "md"},
        {"相对路径": "剧本/台词本.txt", "显示名": "剧本/台词本.txt", "类型": "txt"},
        {"相对路径": "剧本/语音生成任务清单.yaml", "显示名": "剧本/语音生成任务清单.yaml", "类型": "yaml"},
        {"相对路径": "剧本/图像生成任务清单.yaml", "显示名": "剧本/图像生成任务清单.yaml", "类型": "yaml"},
        {"相对路径": "剧本/视频生成任务清单.yaml", "显示名": "剧本/视频生成任务清单.yaml", "类型": "yaml"},
        {"相对路径": "分镜头脚本.md", "显示名": "分镜头脚本.md", "类型": "md"},
    ]
    # 把路径里的占位符换成真实集名
    for f in files:
        f["相对路径"] = f["相对路径"].replace("红楼梦", ep)
        f["完整路径"] = str(ep_dir / f["相对路径"])
        p = ep_dir / f["相对路径"]
        f["存在"] = p.exists()
        if p.exists():
            f["字节"] = p.stat().st_size
            f["行数"] = p.read_text(encoding="utf-8", errors="replace").count("\n") + 1
            f["修改时间"] = int(p.stat().st_mtime)
        else:
            f["字节"] = 0; f["行数"] = 0; f["修改时间"] = 0

    return jsonify({"集": ep, "文件": files})


# ========== config/ 下的固定配置文件（路径安全：只允许读/写 config/ 根下的 YAML）==========
CONFIG_WHITELIST = []
for _cfg_path in CONFIG_ROOT.rglob("*.yaml"):
    CONFIG_WHITELIST.append(str(_cfg_path.relative_to(CONFIG_ROOT)))


@app.route("/api/config_files")
def api_config_files():
    """列出 config/ 根下所有 YAML（角色/场景/机位/镜头规则/引擎 + 剧集）。"""
    files = []
    for p in sorted(CONFIG_ROOT.rglob("*.yaml")):
        rel = str(p.relative_to(CONFIG_ROOT))
        files.append({
            "相对路径": rel,
            "完整路径": str(p),
            "存在": True,
            "字节": p.stat().st_size,
            "行数": p.read_text(encoding="utf-8", errors="replace").count("\n") + 1,
            "修改时间": int(p.stat().st_mtime),
        })
    return jsonify({"根": str(CONFIG_ROOT), "文件": files})


@app.route("/api/config/read")
def api_config_read():
    """读 config/ 下某个 YAML。query: ?path=镜头规则.yaml"""
    rel = request.args.get("path", "").strip()
    if not rel or ".." in rel or rel.startswith("/"):
        return jsonify({"ok": False, "error": "非法路径"}), 400
    full = CONFIG_ROOT / rel
    if not full.exists() or not full.is_file() or full.suffix != ".yaml":
        return jsonify({"ok": False, "error": f"不存在或非 YAML：{full}"}), 404
    text = full.read_text(encoding="utf-8", errors="replace")
    return jsonify({"ok": True, "path": rel, "content": text, "bytes": len(text.encode("utf-8"))})


@app.route("/api/config/write", methods=["POST"])
def api_config_write():
    """写回 config/ 下某个 YAML。body: {"path": "镜头规则.yaml", "content": "..."}"""
    data = request.json or {}
    rel = (data.get("path") or "").strip()
    content = data.get("content") or ""
    if not rel or ".." in rel or rel.startswith("/"):
        return jsonify({"ok": False, "error": "非法路径"}), 400
    full = CONFIG_ROOT / rel
    if full.suffix != ".yaml":
        return jsonify({"ok": False, "error": "只能写 .yaml 文件"}), 400
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(content, encoding="utf-8")
    return jsonify({"ok": True, "path": rel, "字节": len(content.encode("utf-8"))})


# ========== 项目根静态文件 ==========
@app.route("/config_file/<path:relpath>")
def api_config_static(relpath):
    """给页面里直接 <img src=/config_file/角色/月之暗面.png> 用。"""
    if ".." in relpath:
        return "非法路径", 400
    return send_from_directory(str(CONFIG_ROOT), relpath)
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

    # ---- 构建子程序注册表（与 pipeline/episode_builder.py 的 SUBPROGRAMS 一一对应）----
    sub_programs = [
        {
            "名称": "剧本",
            "程序": "pipeline/builders/script.py",
            "命令": f"python3 pipeline/builders/script.py --topic {ep}",
            "产出": f"剧本/{ep}剧本.md",
            "说明": "人读剧本：机位/运镜/挂接/语气/情绪/字幕/配音，逐镜头展开",
            "状态": "完成" if has(f"剧本/{ep}剧本.md") else "待执行",
        },
        {
            "名称": "台词本",
            "程序": "pipeline/builders/lines.py",
            "命令": f"python3 pipeline/builders/lines.py --topic {ep}",
            "产出": "剧本/台词本.txt、剧本/情绪本.txt",
            "说明": "喂 TTS 的纯台词表 + 情绪表（这个镜头怎么念）",
            "状态": "完成" if has("剧本/台词本.txt") else "待执行",
        },
        {
            "名称": "语音清单",
            "程序": "pipeline/builders/voice_tasks.py",
            "命令": f"python3 pipeline/builders/voice_tasks.py --topic {ep}",
            "产出": "剧本/语音生成任务清单.yaml",
            "说明": "机器读的配音任务清单：音色/语速/音调/情绪/字幕色",
            "状态": "完成" if has("剧本/语音生成任务清单.yaml") else "待执行",
        },
        {
            "名称": "图像清单",
            "程序": "pipeline/builders/image_tasks.py",
            "命令": f"python3 pipeline/builders/image_tasks.py --topic {ep}",
            "产出": "剧本/图像生成任务清单.yaml",
            "说明": "机器读的图像任务清单：首尾帧 prompt 路径 + 参考图策略",
            "状态": "完成" if has("剧本/图像生成任务清单.yaml") else "待执行",
        },
        {
            "名称": "视频清单",
            "程序": "pipeline/builders/video_tasks.py",
            "命令": f"python3 pipeline/builders/video_tasks.py --topic {ep}",
            "产出": "剧本/视频生成任务清单.yaml",
            "说明": "机器读的视频任务清单：首帧 → 视频提示词 → mp4",
            "状态": "完成" if has("剧本/视频生成任务清单.yaml") else "待执行",
        },
        {
            "名称": "分镜头",
            "程序": "pipeline/builders/storyboard.py",
            "命令": f"python3 pipeline/builders/storyboard.py --topic {ep}",
            "产出": "分镜头脚本.md",
            "说明": "人读分镜头脚本：座次表/应援色/对白表/节奏编排/逐镜",
            "状态": "完成" if has("分镜头脚本.md") else "待执行",
        },
    ]
    n_sub_done = sum(1 for s in sub_programs if s["状态"] == "完成")

    steps = [
        {
            "序号": 0, "图标": "🗺️", "标题": "主线流程描述",
            "副标题": "从一句话到一条成片，整条流水线",
            "说明": "整条主线一共 11 步，你只需要参与第 2 步（输入题目）、"
                    "第 3 步（写一集配置），其余每一步都是脚本自动跑的。\n\n"
                    "【输入侧】0 了解流程 → 1 确认全局固定配置 → 2 输入题目\n"
                    "【构建侧】3 写一集配置 → 4 一条命令构建整集（拆成 6 个子程序 + 1 个总调用）\n"
                    "【生产侧】5 配音 → 6 组装首尾帧 prompt → 7 首帧图片 → 8 镜头视频\n"
                    "【收尾侧】9 剪映工程 → 10 成片\n\n"
                    "每一步的状态都是读磁盘上的实际产物算出来的——文件真在就是已完成。",
            "产出": ["剧本/、分镜头脚本.md、镜头N/、剪映草稿/、成片/"],
            "命令": "python3 pipeline/episode_builder.py --topic " + ep,
            "状态": "完成" if n_shots else "待执行",
        },
        {
            "序号": 1, "图标": "⚙️", "标题": "当前固定配置",
            "副标题": "config/ 全局固定层 · 改一次所有集生效",
            "说明": "这些是 harness 里【永远不变】那部分，跟具体某一集无关：\n"
                    "① 空间规则层 config/镜头规则.yaml —— 凳子数量、朝向、座次、景别、邻座挂接、构图锚点\n"
                    "② 机位层 config/机位.yaml —— 几人入画、从哪个角度拍、镜头怎么运动、整集节奏起伏\n"
                    "③ 角色/场景层 config/角色/、config/场景/ —— 长相、口癖、音色、应援色、房间长什么样\n"
                    "④ 引擎层 config/引擎.yaml —— 图像/视频/语音/合成走哪条路\n\n"
                    "点顶部「⚙️ 固定配置」标签页可以逐项查看和修改。",
            "产出": ["config/镜头规则.yaml", "config/机位.yaml",
                     "config/角色/*.yaml", "config/场景/*.yaml", "config/引擎.yaml"],
            "命令": "",
            "状态": "完成" if (CONFIG_ROOT / "镜头规则.yaml").exists() else "待执行",
        },
        {
            "序号": 2, "图标": "🎯", "标题": "输入题目",
            "副标题": f"你只说了「{ep}」三个字",
            "说明": "harness 的全部魔法在这一步——之后每一步都是脚本自动跑的，不需要你再说话。",
            "产出": [],
            "命令": "",
            "状态": "完成",
        },
        {
            "序号": 3, "图标": "📝", "标题": "写一集配置",
            "副标题": f"【构建侧 · 第 1 步】模板 + 骨架 → config/剧集/{ep}.yaml",
            "说明": "一集 = 一个 YAML。这是【构建侧】的起点——写好这个文件才能跑后面的构建程序。\n\n"
                    "✅ 不是手动 cp 模板！config_writer.py 会自动：\n"
                    "  ① 用题目（比如「红楼梦」）+ 随机种子 抽镜头骨架\n"
                    "  ② 模板里的基本信息按题目填好\n"
                    "  ③ 镜头结构按骨架展开（机位/运镜/挂接/说话人/发言顺序全抽签）\n"
                    "  ④ 每个镜头的台词里带上「观点角度 / 发言任务」提示——你只需补台词正文\n\n"
                    "写完后 YAML 里的内容：\n"
                    "  · 基本信息（集号/标题/题目/场景/时长）\n"
                    "  · 节奏编排（铺陈/推进/高潮/回落 四段式镜头分配）\n"
                    "  · 镜头表（每个镜头的机位/运镜/挂接/说话人/台词占位/动作/特效）\n\n"
                    "空间规则（凳子数量、朝向、座次）、机位库、角色应援色都不在这里，"
                    "它们是全局的（见第 1 步），改一次所有集生效。",
            "产出": [f"config/剧集/{ep}.yaml"],
            "命令": f"python3 pipeline/config_writer.py --topic {ep}",
            "可点击": True,
            "状态": "完成" if (ROOT / "config" / "剧集" / f"{ep}.yaml").exists() else "待执行",
        },
        {
            "序号": 4, "图标": "🏗️", "标题": "一条命令构建整集",
            "副标题": f"【构建侧 · 第 2 步】episode_builder.py（总调用）→ 6 个子程序",
            "说明": "把那个 YAML 展开成全部产物。\n\n"
                    "【总调用】一条命令跑完全部：\n"
                    "  python3 pipeline/episode_builder.py --topic {ep}\n\n"
                    "【拆成多个程序】每一步也能单独跑（改剧本只重出剧本、"
                    "改配音参数只重出配音清单，互不牵连）：\n"
                    + "\n".join(f"  · {s['名称']}：python3 {s['程序']} --topic {ep}"
                                f"   → {s['产出']}" for s in sub_programs)
                    + "\n\n"
                    "【总调用还额外做三件事】\n"
                    "  ① 建好每个镜头的文件夹\n"
                    "  ② 生成每个镜头的 首帧.txt / 尾帧.txt / 视频提示词.txt / 台词.txt\n"
                    "  ③ 跑三道自检：视频提示词安全自检、角色一致性自检、帧参考图自检\n\n"
                    "耗时不到 1 秒，0 LLM token 消耗——因为 prompt 全是模板变量替换出来的。",
            "产出": [f"剧本/{ep}剧本.md",
                     "剧本/台词本.txt",
                     "剧本/语音生成任务清单.yaml",
                     "剧本/图像生成任务清单.yaml",
                     "剧本/视频生成任务清单.yaml",
                     "分镜头脚本.md"],
            "命令": f"python3 pipeline/episode_builder.py --topic {ep}",
            "子程序": sub_programs,
            "详情": f"子程序 {n_sub_done}/{len(sub_programs)} 已产出",
            "状态": "完成" if n_sub_done == len(sub_programs) else (
                "部分完成" if n_sub_done else "待执行"),
        },
        {
            "序号": 5, "图标": "🎤", "标题": "生成配音，拿真实时长",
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
            "序号": 6, "图标": "📝", "标题": "组装首尾帧 prompt",
            "副标题": "prompt_engine.py · 0 token",
            "说明": "每个镜头文件夹里生成 4 个 .txt 文件（首帧.txt / 尾帧.txt / 视频提示词.txt / 台词.txt），"
                    "控制这些文件的所有约束都来自 config/ 下的 YAML（见下面每个文件的详细生成链路）。",
            "产出": [f"{n_shots} 个镜头文件夹里的 首帧.txt / 尾帧.txt / 视频提示词.txt / 台词.txt"],
            "命令": f"python3 pipeline/prompt_engine.py --episode episodes_output/{ep} --topic {ep}",
            "详情": f"{n_prompt}/{n_shots} 个镜头的 prompt 已生成（episode_builder 会自动调用这一步）",
            "状态": "完成" if n_prompt == n_shots and n_shots else "待执行",
            # ===== 前端展示用：四个 prompt 文件的详细生成链路 =====
            "prompt_files": [
                {
                    "文件": "首帧.txt",
                    "生成函数": "pipeline/prompt_engine.py → assemble(frame='首帧')",
                    "来源": "公共段 common_block + 首帧差异段 diff_block",
                    "参考图": "房间参考图 + 本镜入画角色立绘（ref_paths_for_shot is_tail=False）",
                    "约束来源": "config/引擎.yaml → 通用.禁止",
                    "模板骨架": [
                        "{文件夹} · 首帧 + 参考图分工说明",
                        "公共段: common_block() — 机位/凳子清单/邻座挂接/身份锁死/应援色/背景切片",
                        "差异段: diff_block() — 首帧版动作/表情",
                        "tail: 禁止清单 + 「尾帧只能改嘴/道具/特效」的锚定句",
                    ],
                },
                {
                    "文件": "尾帧.txt",
                    "生成函数": "pipeline/prompt_engine.py → assemble(frame='尾帧')",
                    "来源": "锚定引导语 + 公共段 + 尾帧差异段 + 差异白名单",
                    "参考图": "⭐ 只传【本镜首帧】作为 <图片1>（绝不传角色立绘，实测会漂）",
                    "约束来源": "「允许的差异白名单」硬编码：只允许 嘴部开合 / 道具状态 / 特效强度",
                    "模板骨架": [
                        "⚠️ 这是同一场景的后续帧，不是新图 —— <图片1> 就是本镜首帧",
                        "公共段: 同首帧（common_block is_tail=True）",
                        "差异段: diff_block() — 尾帧版动作/表情",
                        "tail: 差异白名单 3 条 + 逐项复现 <图片1> 的角色本人不变 + 凳子颜色位置不变",
                    ],
                },
                {
                    "文件": "视频提示词.txt",
                    "生成函数": "pipeline/prompt_engine.py → video_prompt()",
                    "来源": "公共段 + 动作起止 + 情绪 + 嘴型 + 运动中保持不变",
                    "参考图": "GenerateVideo 自动把首帧当 <图片1>",
                    "约束来源": "config/引擎.yaml → 视频引擎.视频提示词.禁用词（load_video_banned）",
                    "⚠️ 绝对不能写": "台词原文 / 方言描述 / 引号对白（GenerateVideo 审核会被触发 code=2001）",
                    "模板骨架": [
                        "公共段: common_block() 同首帧（凳子清单在这里带一份，视频里不重复）",
                        "动作: 起始=动作_首帧 / 结束=动作_尾帧 / 特效=特效_尾帧",
                        "群像呼吸: 背镜头 + 机位.群像小动作 自动加",
                        "嘴型: 只写「嘴巴随说话节奏自然开合」，绝不带台词",
                        "⭐ 运动中保持不变: 配件颜色/位置 + 凳子颜色/位置/数量 双重锁死",
                        "最后保险: 禁用词过滤器（删掉任何含禁用词的行）",
                    ],
                },
                {
                    "文件": "台词.txt",
                    "生成函数": "pipeline/prompt_engine.py → dialogue_txt()",
                    "来源": "config/角色/*.yaml 应援色 / config/引擎.yaml 配音音色 / config/剧集/{题目}.yaml 台词原文",
                    "模板骨架": [
                        "说话人 / 字幕显示 / 台词原文",
                        "发声方式（背镜头=画外音 / 镜头侧着说=画外音 / 本人开口说话）",
                        "配音音色 / 语速 / 音调 + 情绪 + 情绪表情",
                        "配音文件: 配音.wav",
                    ],
                },
            ],
            "prompt_engine_code": (
                "入口: pipeline/prompt_engine.py::generate_all(episode_dir, topic)\n"
                "  遍历每个镜头文件夹，对每个镜头生成 4 份 .txt\n"
                "\n"
                "函数分工:\n"
                "  assemble(cfg, shot, frame, topic, lines_map, cam)   → 首帧.txt 和 尾帧.txt 共用（frame 参数决定）\n"
                "  video_prompt(cfg, shot, topic, cam)                 → 视频提示词.txt（独立函数，绝不出现台词原文）\n"
                "  dialogue_txt(shot, line)                            → 台词.txt（独立函数，喂字幕和配音核对用）\n"
                "\n"
                "控制文件全来自 config/ + 剧本/:\n"
                "  config/镜头规则.yaml    → stool_clause() 凳子清单、build_shot_size() 景别\n"
                "  config/机位.yaml        → resolve_camera() 机位、camera_clause() 机位描述\n"
                "  config/角色/*.yaml      → identity_lock_clause() 身份锁死、应援色、emotion_cfg()\n"
                "  config/场景/*.yaml      → scene_ref_path() 场景参考图、ref_correction_clause() 参考图纠偏\n"
                "  config/引擎.yaml        → common_cfg[禁止] 全局禁令、视频引擎[禁用词] 视频清洗、voice_cfg() 配音音色\n"
                "  config/剧集/{题目}.yaml → shot.动作_首帧/尾帧、shot.特效_尾帧、shot.挂接、shot.机位\n"
                "  剧本/台词本.txt          → lines_map：真实台词（load_lines 正则解析）\n"
            ),
        },
        {
            "序号": 7, "图标": "🖼️", "标题": "生成首帧图片",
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
            "序号": 8, "图标": "🎬", "标题": "生成镜头视频",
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
            "序号": 9, "图标": "🎞️", "标题": "生成剪映工程",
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
            "序号": 10, "图标": "✅", "标题": "成片",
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
    配置目录树（按 5 类固定配置分组）。
    这些就是 harness 里【固定下来】的东西：改一次，所有集自动同步。

    5 类固定配置：
      ① 镜头规则   config/镜头规则.yaml
      ② 机位       config/机位.yaml
      ③ 角色       config/角色/*.yaml（含应援色/配音/字幕）
      ④ 场景       config/场景/*.yaml
      ⑤ 引擎       config/引擎.yaml（图像/视频/语音/合成走哪条路）
    """
    import yaml as _yaml

    def read(rel):
        p = CONFIG_ROOT / rel
        if not p.exists():
            return None
        return _yaml.safe_load(p.read_text(encoding="utf-8"))

    def mk_item(key, rel, purpose, data):
        return {"key": key, "文件": rel, "作用": purpose, "数据": data}

    # ① 镜头规则
    shots = read("镜头规则.yaml")
    group_shots = {
        "名称": "镜头规则",
        "图标": "🎯",
        "说明": "⭐ 全局空间规则库：凳子数量、朝向、座次、景别、邻座挂接、构图锚点。改这里，所有集的 prompt 立刻同步。",
        "文件": "config/镜头规则.yaml",
        "items": [mk_item("镜头规则", "config/镜头规则.yaml",
                          "全局空间规则库：凳子数量、朝向、座次、景别、邻座挂接、构图锚点。",
                          shots)] if shots else [],
    }

    # ② 机位
    cam = read("机位.yaml")
    group_cam = {
        "名称": "机位",
        "图标": "🎬",
        "说明": "⭐ 摄影机位库：几人入画、从哪个角度拍、镜头怎么运动、整集节奏怎么起伏。改这里，所有集的运镜和机位立刻同步。",
        "文件": "config/机位.yaml",
        "items": [mk_item("机位库", "config/机位.yaml",
                          "摄影机位库：几人入画、从哪个角度拍、镜头怎么运动、整集节奏怎么起伏。",
                          cam)] if cam else [],
    }

    # ③ 角色（每角色一个 YAML）
    roles_dir = CONFIG_ROOT / "角色"
    role_items = []
    if roles_dir.exists():
        for f in sorted(roles_dir.glob("*.yaml")):
            if f.stem.startswith("_"):
                continue
            role_items.append(mk_item(f"角色/{f.stem}", f"config/角色/{f.name}",
                                       "角色设定：长相、口癖、声音绑定、性格、应援色、字幕样式。",
                                       _yaml.safe_load(f.read_text(encoding="utf-8"))))
    group_roles = {
        "名称": "角色",
        "图标": "👤",
        "说明": "每个角色一个 YAML（config/角色/*.yaml），长相、口癖、音色、应援色都在这。改这里，这个角色在所有集里都变。",
        "文件": "config/角色/*.yaml",
        "items": role_items,
    }

    # 补充：应援色总表（单独汇总视图，归在角色组里）
    colors = read("应援色.yaml")
    if colors:
        role_items.insert(0, mk_item("应援色总表", "config/应援色.yaml",
                                      "⭐ 节目视觉规范：五个角色的代表色 + 字幕/凳子/特效/氛围光的统一规则。角色自己的颜色在 config/角色/*.yaml 的「应援色」段，这里是汇总视图。",
                                      colors))

    # 情绪表也归在角色组（情绪是角色的「怎么念」的统一约定）
    emo = read("情绪.yaml")
    if emo:
        role_items.append(mk_item("情绪", "config/情绪.yaml",
                                   "角色的情绪库：念台词时可选的情绪、语速/音调/表情对应关系。",
                                   emo))

    # ④ 场景
    scenes_dir = CONFIG_ROOT / "场景"
    scene_items = []
    if scenes_dir.exists():
        for f in sorted(scenes_dir.glob("*.yaml")):
            if f.stem.startswith("_"):
                continue
            scene_items.append(mk_item(f"场景/{f.stem}", f"config/场景/{f.name}",
                                       "场景设定：房间长什么样、有哪些家具、默认镜头。",
                                       _yaml.safe_load(f.read_text(encoding="utf-8"))))
    group_scenes = {
        "名称": "场景",
        "图标": "🏠",
        "说明": "每个场景一个 YAML（config/场景/*.yaml），打标室主场景长什么样、有哪些家具、默认镜头。",
        "文件": "config/场景/*.yaml",
        "items": scene_items,
    }

    # ⑤ 引擎
    eng = read("引擎.yaml")
    group_eng = {
        "名称": "引擎",
        "图标": "⚙️",
        "说明": "引擎配置：图像/视频/语音/合成走哪条路。换引擎只改这一个文件。",
        "文件": "config/引擎.yaml",
        "items": [mk_item("引擎", "config/引擎.yaml",
                          "引擎配置：图像/视频/语音/合成走哪条路。换引擎只改这一个文件。",
                          eng)] if eng else [],
    }

    groups = [group_shots, group_cam, group_roles, group_scenes, group_eng]

    # 所有剧集（config/剧集/*.yaml）——不属于固定配置，放在单独的子标签页
    episodes_dir = CONFIG_ROOT / "剧集"
    episode_items = []
    if episodes_dir.exists():
        for f in sorted(episodes_dir.glob("*.yaml")):
            if f.stem.startswith("_"):
                continue
            cfg = _yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            shots_cnt = len(cfg.get("镜头") or [])
            title = ((cfg.get("基本信息") or {}).get("标题")) or f.stem
            episode_items.append({
                "key": f"剧集/{f.stem}",
                "文件": f"config/剧集/{f.name}",
                "作用": f"《{title}》· {shots_cnt} 个镜头。改完只影响这一集（不影响其他集）。",
                "数据": cfg,
            })
    group_all_eps = {
        "名称": "所有剧集",
        "图标": "📚",
        "说明": f"config/剧集/*.yaml —— 共 {len(episode_items)} 集。一集 = 一个 YAML。不属于固定配置，改完只影响当前集。",
        "文件": "config/剧集/*.yaml",
        "items": episode_items,
    }

    groups.append(group_all_eps)

    # 顺手给当前选中的那集也加进来（保持「当前集」子标签页，跟主线流程对齐）
    ep_cfg_item = None
    topic = request.args.get("topic", "")
    if topic:
        ep_path = CONFIG_ROOT / "剧集" / f"{topic}.yaml"
        if ep_path.exists():
            ep_cfg_item = mk_item(f"剧集/{topic}", f"config/剧集/{ep_path.name}",
                                  f"这一集的全部内容（不属于固定配置，改完只影响《{topic}》）。",
                                  _yaml.safe_load(ep_path.read_text(encoding="utf-8")))

    return jsonify({"groups": groups, "当前集": ep_cfg_item})


@app.route("/api/config/episode/generate", methods=["POST"])
def api_config_episode_generate():
    """
    生成一集配置（步骤 3：写一集配置）。
    body: { "topic": "西游记", "seed": 42, "shots": 7 }
    过程：题目 → 模板 + choreo_picker 骨架 → config/剧集/{题目}.yaml
    """
    import zlib
    data = request.json or {}
    topic = (data.get("topic") or request.args.get("topic") or "").strip()
    seed = data.get("seed")
    shots = int(data.get("shots") or 7)

    if not topic:
        return jsonify({"ok": False, "error": "缺少 topic（题目）"}), 400

    if seed is None or seed == "":
        seed = zlib.crc32(topic.encode("utf-8")) & 0xFFFFFFFF
    seed = int(seed)

    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from pipeline.config_writer import build_episode_config

    try:
        path = build_episode_config(topic, seed, shots)
    except SystemExit as e:
        return jsonify({"ok": False, "error": str(e)}), 400

    # 顺便统计骨架里的关键数字，给前端展示
    import yaml as _yaml
    cfg = _yaml.safe_load(path.read_text(encoding="utf-8"))
    shots_list = cfg.get("镜头") or []
    n_with_line = sum(1 for s in shots_list if s.get("台词") and "观点角度" not in str(s.get("台词"))[:10])
    n_skeleton_only = sum(1 for s in shots_list if s.get("台词") and "观点角度" in str(s.get("台词"))[:30])
    speakers = [s["说话人"] for s in shots_list if s.get("说话人")]

    return jsonify({
        "ok": True,
        "msg": f"已按题目「{topic}」生成骨架 → {path.name}",
        "topic": topic,
        "seed": seed,
        "shots": shots,
        "文件": str(path.relative_to(ROOT)),
        "统计": {
            "镜头总数": len(shots_list),
            "说话镜头": len(speakers),
            "发言顺序": speakers,
            "已写台词": n_with_line,
            "待补台词占位": n_skeleton_only,
            "节奏": cfg.get("节奏", {}).get("曲线", ""),
        },
        "下一步": f"打开 config/剧集/{topic}.yaml 补台词 → python3 pipeline/episode_builder.py --topic {topic}",
    })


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
