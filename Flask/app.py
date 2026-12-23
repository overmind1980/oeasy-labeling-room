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
import sys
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


# ========== harness 规则层构建（建镜头文件夹 + 每镜 4 个 prompt 文本）==========
# 剧本/台词本/分镜头/3 清单 由 Trae LLM 根据 harness 框架层规则撰写，不走此处。

def _build_prompts(topic, emit=None):
    """harness 规则层：建好镜头文件夹 + prompt_engine 生成每镜 4 个 txt。0 token。"""
    import yaml as _yaml, sys as _sys
    if str(ROOT) not in _sys.path:
        _sys.path.insert(0, str(ROOT))
    if emit: emit({"type": "start", "topic": topic})

    cfg_path = ROOT / "config" / "剧集" / f"{topic}.yaml"
    if not cfg_path.exists():
        raise SystemExit(f"找不到 config/剧集/{topic}.yaml")
    ep = _yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    shots = ep.get("镜头") or ep.get("shots") or []
    if not shots: raise SystemExit(f"config/剧集/{topic}.yaml 里没有镜头段")

    out = ROOT / "episodes_output" / topic
    for shot in shots:
        (out / shot["文件夹"]).mkdir(parents=True, exist_ok=True)
    if emit: emit({"type": "folders", "shots": len(shots)})

    if emit: emit({"type": "prompt_start"})
    from pipeline.prompt_engine import generate_all
    t0 = time.monotonic()
    stats = generate_all(str(out), topic)
    dt = time.monotonic() - t0
    shots_n = len(shots)

    if isinstance(stats, dict):
        tp = stats.get("total_prompts", shots_n * 4)
        tc = stats.get("chars", 0)
    else:
        tp, tc = shots_n * 4, 0
        for f in out.rglob("*.txt"):
            if "/剧本/" not in str(f.relative_to(out)).replace("\\", "/"):
                tc += f.stat().st_size

    if emit: emit({"type": "prompt_done", "shots": shots_n,
                   "total_prompts": tp, "chars": tc, "dt_ms": int(dt * 1000)})

    all_written = []
    for shot in shots:
        for f in (out / shot["文件夹"]).glob("*.txt"):
            all_written.append(f)
    all_written = sorted(set(all_written))
    total_bytes = sum(f.stat().st_size for f in all_written)

    if emit: emit({"type": "done", "topic": topic,
                   "total_files": len(all_written), "total_bytes": total_bytes})
    return all_written


def _build_prompts_stream(topic):
    """SSE 事件流生成器（harness 规则层）"""
    events = []
    def emit(evt): events.append(evt)
    try: _build_prompts(topic, emit)
    except SystemExit as e: emit({"type": "error", "message": str(e)})
    except Exception as e: emit({"type": "error", "message": f"{type(e).__name__}: {e}"})
    for evt in events:
        yield f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"
    yield "event: end\ndata: {}\n\n"


# ========== 集 / 镜头扫描 ==========

def list_episodes():
    """
    发现所有可选集：优先扫 episodes_output/ 下的产物文件夹，
    同时扫 config/剧集/*.yaml 作为候选（支持空仓库也能看到流程）。
    两者去重合并。
    """
    result = {}  # name -> dict
    import yaml as _yaml

    # 1) config/剧集/*.yaml 里的候选集（哪怕产物目录还没建）
    config_shows = CONFIG_ROOT / "剧集"
    if config_shows.exists():
        for yf in sorted(config_shows.glob("*.yaml")):
            name = yf.stem
            shots_count = None
            try:
                _y = _yaml.safe_load(yf.read_text(encoding="utf-8"))
                shots_count = len(_y.get("镜头", []) or _y.get("shots", [])) or None
            except Exception:
                pass
            result[name] = {
                "name": name,
                "path": str(EPISODES_ROOT / name),
                "shots_count": shots_count,
                "has_config": True,
                "has_output": False,
            }

    # 2) episodes_output/ 下的产物文件夹（覆盖同名的 config 项，补 shots_count）
    if EPISODES_ROOT.exists():
        for d in sorted(EPISODES_ROOT.iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                yaml_path = CONFIG_ROOT / "剧集" / f"{d.name}.yaml"
                shots_count = None
                if yaml_path.exists():
                    try:
                        _y = _yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
                        shots_count = len(_y.get("镜头", []) or _y.get("shots", [])) or None
                    except Exception:
                        pass
                if shots_count is None:
                    all_dirs = [x for x in d.iterdir() if x.is_dir() and x.name[:3].isdigit()]
                    shots_count = len(set(x.name[:3] for x in all_dirs))
                result[d.name] = {
                    "name": d.name,
                    "path": str(d),
                    "shots_count": shots_count,
                    "has_config": yaml_path.exists(),
                    "has_output": True,
                }

    return [result[k] for k in sorted(result.keys())]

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
    """从 config/剧集/{题目}.yaml 重建 harness 规则层（镜头文件夹 + prompt）"""
    topic = request.args.get("topic", request.args.get("ep", "红楼梦"))
    ep_name = request.args.get("ep", topic)
    ep_root = get_episode_root(ep_name)
    if not ep_root.exists():
        return jsonify({"error": "集不存在"}), 404
    try:
        _build_prompts(topic)
    except SystemExit as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "msg": f"已按 config/剧集/{topic}.yaml 重建 harness 规则层"})


@app.route("/api/<ep>/build", methods=["POST"])
def api_build(ep):
    """harness 规则层构建：镜头文件夹 + 每镜 4 个 prompt 文本"""
    try:
        written = _build_prompts(ep)
    except SystemExit as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    rel = [str(Path(p).relative_to(ROOT)) for p in written]
    return jsonify({"ok": True,
                    "msg": f"已按 config/剧集/{ep}.yaml 重建 harness 规则层：{len(written)} 个 prompt 文件",
                    "文件": rel})


@app.route("/api/<ep>/build/stream")
def api_build_stream(ep):
    """SSE 流式：harness 规则层构建过程实时推给前端"""
    gen = _build_prompts_stream(ep)
    resp = Response(gen, mimetype="text/event-stream")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["X-Accel-Buffering"] = "no"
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


def _video_has_audio(video_path: Path) -> bool:
    """视频里是否还有音频流（判断是否需要跑一次后处理）。"""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=index", "-of", "csv=p=0", str(video_path)],
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()
        return bool(out)
    except Exception:
        return False


@app.route("/api/<ep>/assets")
def api_ep_assets(ep):
    """
    返回某集所有镜头的完整资产清单——前端「看/改/重跑」全依赖这一个接口：
      配音、首帧、尾帧、视频（文件路径）
      台词原文、情绪、首帧/尾帧/视频 prompt（可改的文本）
      文件夹 → 镜头号映射

    顺带做视频后处理（擦水印 + 去音轨），只在还有音轨时跑一次。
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

    # 视频自动后处理：擦右下角「AI生成」印记 + 去音轨。
    # 视频是 Trae 里 GenerateVideo 生成的，模型自带印记、且带无人声的环境音，
    # 成片声音只来自 TTS 配音，所以统一在这里收口。
    # 用「还有音轨」作为判据，已处理过的不会再重复跑。
    for item in assets:
        vid = ep_dir / item["文件夹"] / "镜头视频.mp4"
        if not vid.exists():
            continue
        try:
            if _video_has_audio(vid):
                sys.path.insert(0, str(ROOT / "pipeline"))
                from image_postprocess import remove_video_watermark
                if remove_video_watermark(vid, backup=True):
                    print(f"[assets] ✅ 视频后处理：{item['文件夹']}/镜头视频.mp4")
        except Exception as e:
            print(f"[assets] ⚠️ 视频后处理失败 {item['文件夹']}: {e}")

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

    # 每个文件都带来源标记（harness / Trae LLM）
    files = [
        {"相对路径": "剧本/红楼梦剧本.md",
         "显示名": "📝 Trae LLM 根据 harness 生成 · 剧本.md",
         "类型": "md", "来源": "Trae LLM 根据 harness 生成"},
        {"相对路径": "剧本/台词本.txt",
         "显示名": "💬 Trae LLM 根据 harness 生成 · 台词本.txt",
         "类型": "txt", "来源": "Trae LLM 根据 harness 生成"},
        {"相对路径": "剧本/语音生成任务清单.yaml",
         "显示名": "⚙️ harness 规则生成 · 语音生成任务清单.yaml",
         "类型": "yaml", "来源": "harness 规则生成（0 token）"},
        {"相对路径": "剧本/图像生成任务清单.yaml",
         "显示名": "⚙️ harness 规则生成 · 图像生成任务清单.yaml",
         "类型": "yaml", "来源": "harness 规则生成（0 token）"},
        {"相对路径": "剧本/视频生成任务清单.yaml",
         "显示名": "⚙️ harness 规则生成 · 视频生成任务清单.yaml",
         "类型": "yaml", "来源": "harness 规则生成（0 token）"},
        {"相对路径": "分镜头脚本.md",
         "显示名": "🎬 Trae LLM 根据 harness 生成 · 分镜头脚本.md",
         "类型": "md", "来源": "Trae LLM 根据 harness 生成"},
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
    """读 config/ 下某个 YAML。query: ?path=镜头规则.yaml 或 config/镜头规则.yaml"""
    rel = request.args.get("path", "").strip()
    # 前端有时候会把 "config/" 前缀也传进来，去掉
    if rel.startswith("config/"):
        rel = rel[len("config/"):]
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
    if rel.startswith("config/"):
        rel = rel[len("config/"):]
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

    # 产物目录还没建没关系，只要 config/剧集/{ep}.yaml 存在就算"集存在"
    yaml_path = ROOT / "config" / "剧集" / f"{ep}.yaml"
    if not ep_root.exists() and not yaml_path.exists():
        return jsonify({"error": "集不存在 —— episodes_output/ 和 config/剧集/ 里都没找到"}), 404
    # 确保 ep_root 目录本身存在（后续脚本/图片会往里写）
    ep_root.mkdir(parents=True, exist_ok=True)

    script_dir = ep_root / "剧本"

    # ---- 镜头数：从 config/剧集/{ep}.yaml 读真实镜头条目数（不是数磁盘文件夹，避免孤儿）----
    import yaml as _yaml
    n_shots_from_yaml = None
    yaml_path = ROOT / "config" / "剧集" / f"{ep}.yaml"
    if yaml_path.exists():
        try:
            _y = _yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
            n_shots_from_yaml = len(_y.get("镜头", []) or _y.get("shots", [])) or None
        except Exception:
            pass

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

    # ---- 统计镜头（只统计 YAML 里存在的文件夹名，自动过滤孤儿）----
    shot_dirs = []
    if yaml_path.exists() and n_shots_from_yaml:
        try:
            _y = _yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
            for i, s in enumerate(_y.get("镜头", []) or _y.get("shots", []), 1):
                fld = s.get("文件夹") or f"{i:03d}_{s.get('说话人','')}_{s.get('景别','')}"
                p = ep_root / fld
                if p.is_dir():
                    shot_dirs.append(p)
        except Exception:
            pass
    if not shot_dirs:
        # fallback：按前缀去重（同一镜头号只取一个）
        all_dirs = sorted([d for d in ep_root.iterdir() if d.is_dir() and d.name[:3].isdigit()],
                          key=lambda d: d.name[:3])
        seen = set()
        for d in all_dirs:
            prefix = d.name[:3]
            if prefix not in seen:
                seen.add(prefix)
                shot_dirs.append(d)

    n_shots = len(shot_dirs) or n_shots_from_yaml or 0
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

    # ---- 整体预览详情 ----
    if has(f"整体预览/{ep}-整体预览.mp4"):
        n_preview_str = f"✅ 整体预览视频已生成 · {n_start}/{n_shots} 张首帧 · 总时长 {total_dur:.1f}s"
    elif n_start and dur_file.exists():
        n_preview_str = f"素材就绪：{n_start}/{n_shots} 张首帧 · 配音时长已记录 → 点「生成整体预览」即可"
    else:
        n_preview_str = f"待素材：首帧 {n_start}/{n_shots} · 配音时长文件 {'✅' if dur_file.exists() else '❌'}"

    # 统计镜头文件夹里 prompt 文本的数量（步骤 4 的状态）
    n_prompts = 0
    ep_dir = ROOT / "episodes_output" / ep
    if ep_dir.exists():
        for shot_dir in sorted([d for d in ep_dir.iterdir() if d.is_dir() and d.name[:3].isdigit()]):
            n_prompts += len(list(shot_dir.glob("*.txt")))

    # ---- 侧 color scheme（前端按侧着色：蓝输入/绿构建/红生产/紫收尾）----
    def side_of(seq):
        if seq <= 2: return "输入侧", "blue"
        if seq <= 4: return "构建侧", "emerald"
        if seq <= 10: return "生产侧", "red"
        return "收尾侧", "purple"

    def mk_btn(text, color, action, kind="primary", hint=""):
        """按钮生成器。color: blue/emerald/red/purple/slate；kind: primary/secondary"""
        bg = f"bg-{color}-600 hover:bg-{color}-700" if kind == "primary" else f"bg-{color}-800 hover:bg-{color}-700"
        return {"文字": text, "颜色": color, "背景类": bg, "动作": action, "提示": hint, "主按钮": kind == "primary"}

    # ---- 按状态生成按钮的规则：后端自己看磁盘产物决定 ----
    def build_buttons(seq, status, ep):
        side, color = side_of(seq)
        # 跳转按钮（蓝 slate 中性）
        nav_blue = {"文字": "← 回到第 1 步", "颜色": "slate", "背景类": "bg-slate-700 hover:bg-slate-600", "动作": "flowJump(1)", "提示": "", "主按钮": False}

        B = []

        # 步骤 0：介绍 → 引导
        if seq == 0:
            B.append(mk_btn("⚙️ 去看固定配置", "blue", "flowJump(1)"))
            B.append(mk_btn("📝 写一集 YAML", "emerald", "flowJump(3)"))

        # 步骤 1：固定配置 → 引导下一步
        elif seq == 1:
            B.append(mk_btn("📝 写一集 YAML", "emerald", "flowJump(3)"))

        # 步骤 2：输入题目 → 一键流水线
        elif seq == 2:
            B.append(mk_btn("📝 写一集 YAML", "emerald", "flowJump(3)"))
            B.append(mk_btn("🚀 一键流水线（0→12）", "violet", "runPipeline()", "secondary"))

        # 步骤 3：写一集配置
        elif seq == 3:
            if status == "完成":
                B.append(mk_btn("📖 编辑 config/剧集/" + ep + ".yaml", "blue", "flowJump(3)"))
            else:
                B.append(mk_btn("🎲 一键生成骨架（" + ep + "）", "emerald", "runFlowStep('genConfig')"))

        # 步骤 4：harness 规则层（Flask 后端自动执行，按钮已移走）
        elif seq == 4:
            pass  # 无按钮，构建已集成到「写一集配置」完成后的自动流程

        # 步骤 5：配音（流式生成 + 重跑）
        elif seq == 5:
            if status == "完成":
                B.append(mk_btn("🎤 🔁 重跑全部配音", "red", "streamVoice()", "secondary"))
            elif status == "部分完成":
                B.append(mk_btn("🎤 补全剩余配音", "red", "streamVoice()"))
            else:  # 待执行
                B.append(mk_btn("🎤 流式生成全部配音", "red", "streamVoice()"))

        # 步骤 6：组装 prompt（harness 规则层已自动执行）
        elif seq == 6:
            B.append(mk_btn("🖼️ 去生成首帧图片", "red", "flowJump(7)"))

        # 步骤 7：首帧图片（MCP GenerateImage → Agent 在 Trae 里手动调）
        elif seq == 7:
            B.append(mk_btn("🔄 刷新磁盘状态（图片会自动出现）", "red", "reloadAll()"))
            if status == "完成":
                B.append(mk_btn("🎞️ 去生成占位剪映工程", "red", "flowJump(8)", "secondary"))

        # 步骤 8：占位预览版剪映工程（首帧静帧占位 + 配音时长对齐）
        elif seq == 8:
            if status == "完成":
                B.append(mk_btn("🎞️ 🔁 重新生成占位剪映工程", "red", "generateJianyingPreview()", "secondary"))
            else:
                B.append(mk_btn("🎞️ 生成占位剪映工程", "red", "generateJianyingPreview()"))
            B.append(mk_btn("🔄 刷新磁盘状态", "slate", "reloadAll()", "secondary"))
            if status == "完成":
                B.append(mk_btn("🎥 去生成整体预览", "red", "flowJump(9)", "secondary"))

        # 步骤 9：整体预览（首帧图片 + 配音时长 → 幻灯片视频）
        elif seq == 9:
            if status == "完成":
                B.append(mk_btn("🎥 🔁 重新生成整体预览", "red", "generatePreview()", "secondary"))
            else:
                B.append(mk_btn("🎥 生成整体预览", "red", "generatePreview()"))
            B.append(mk_btn("🔄 刷新磁盘状态", "slate", "reloadAll()", "secondary"))
            if status == "完成":
                B.append(mk_btn("🎬 去生成镜头视频", "red", "flowJump(10)", "secondary"))

        # 步骤 10：镜头视频（MCP GenerateVideo → Agent 在 Trae 里手动调）
        elif seq == 10:
            B.append(mk_btn("🔄 刷新磁盘状态（视频会自动出现）", "red", "reloadAll()"))
            if status == "完成":
                B.append(mk_btn("🎞️ 去生成剪映工程", "purple", "flowJump(11)", "secondary"))

        # 步骤 11：剪映工程（最终版）
        elif seq == 11:
            if status == "完成":
                B.append(mk_btn("✅ 去导出成片", "purple", "flowJump(12)"))
            else:
                B.append(mk_btn("🎞️ 生成剪映工程草稿", "purple", "flowJump(11)"))

        # 步骤 12：成片（剪映里手动微调+导出）
        elif seq == 12:
            if status == "完成":
                B.append(mk_btn("✅ 成片已生成 🎉", "purple", "", "secondary"))
            else:
                # 成片是剪映里手动导出的，这里给一个空动作按钮 + 详情区有命令说明
                B.append(mk_btn("✅ 剪映里微调 → 导出成片", "purple", "alert('成片导出需要在剪映里手动完成，\\n命令：cd 剪映草稿 && bash 合成.sh')"))

        # 步骤 7/8/9/10 自己有刷新按钮了，跳过底部通用刷新
        if seq not in (7, 8, 9, 10):
            B.append(mk_btn("🔄 刷新磁盘状态", "slate", "reloadAll()", "secondary"))
        return B

    steps = [
        {
            "序号": 0, "图标": "🗺️", "标题": "主线流程描述",
            "副标题": "从一句话到一条成片，整条流水线",
            "说明": "整条主线一共 13 步，你只需要参与第 2 步（输入题目）、"
                    "第 3 步（写一集配置），其余每一步都是脚本自动跑的。\n\n"
                    "【输入侧】0 了解流程 → 1 确认全局固定配置 → 2 输入题目\n"
                    "【构建侧】3 写一集配置 → 4 harness 规则层自动执行（建镜头文件夹 + 每镜 4 个 prompt）\n"
                    "【生产侧】5 配音 → 6 组装首尾帧 prompt → 7 首帧图片 → 8 占位预览版剪映工程 → 9 整体预览 → 10 镜头视频\n"
                    "【收尾侧】11 剪映工程（最终版）→ 12 成片\n\n"
                    "每一步的状态都是读磁盘上的实际产物算出来的——文件真在就是已完成。",
            "产出": ["剧本/、分镜头脚本.md、镜头N/、整体预览/、剪映草稿/、成片/"],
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
            "状态": "完成" if (CONFIG_ROOT / "镜头规则.yaml").exists() else "待执行",
        },
        {
            "序号": 2, "图标": "🎯", "标题": "输入题目",
            "副标题": f"你只说了「{ep}」三个字",
            "说明": "harness 的全部魔法在这一步——之后每一步都是脚本自动跑的，不需要你再说话。",
            "产出": [],
            "状态": "完成",
        },
        {
            "序号": 3, "图标": "📝", "标题": "写一集配置",
            "副标题": f"【构建侧 · 第 1 步】Trae LLM 根据 harness 框架层规则撰写 config/剧集/{ep}.yaml",
            "说明": "一集 = 一个 YAML。Trae LLM 按题目写出 config/剧集/{题目}.yaml，写完后：\n"
                    "  · 基本信息（集号/标题/题目/场景/时长）\n"
                    "  · 节奏编排（铺陈/推进/高潮/回落 四段式）\n"
                    "  · 镜头表（文件夹/机位/运镜/挂接/说话人/台词/动作/特效）\n\n"
                    "【参考的 harness 框架层规则 · 文件 → 参考了什么】\n\n"
                    "  config/镜头规则.yaml\n"
                    "    → 五把独立小圆凳、朝向投影幕的空间铁律；座次表 5 人顺序和应援色；\n"
                    "      景别定义（大全景/全景/中景/特写的挂接配置）；8 种合法挂接组合；\n"
                    "      角色长相锚点；构图锚点百分比\n\n"
                    "  config/机位.yaml\n"
                    "    → 机位表所有命名机位（单人_特写、双人_正反打、三人_平视、五人_背面 等）；\n"
                    "      镜头运动（固定/推近/拉远/横移/环绕）；四段式节奏档位及典型机位；\n"
                    "      节奏铁律（连续机位不重名、至少一次明显运动）\n\n"
                    "  config/剧集/_模板.yaml\n"
                    "    → YAML 结构模板（基本信息/节奏/镜头表）；镜头字段规范；\n"
                    "      挂接说明写法；对话感视线错位技巧\n\n"
                    "  config/角色/深度求索.yaml\n"
                    "    → 口癖（东北话「等一下儿——」「我先给你捋明白啊」）、\n"
                    "      观点角度（拆结构逻辑）、动作池、特效池、邻座反应\n\n"
                    "  config/角色/月之暗面.yaml\n"
                    "    → 口癖（「根据原文……」「我引用一下……」）、\n"
                    "      观点角度（文本考据）、动作池\n\n"
                    "  config/角色/豆包.yaml\n"
                    "    → 口癖（「我懂我懂～」「说白了就是……」）、\n"
                    "      观点角度（人情共情）、动作池\n\n"
                    "  config/角色/智谱清言.yaml\n"
                    "    → 口癖（「从 A 的角度看……但从 B 的角度看……」）、\n"
                    "      观点角度（辩证权衡）、动作池\n\n"
                    "  config/角色/MiniMax.yaml\n"
                    "    → 口癖（「想象一下！」「如果……会怎样？」）、\n"
                    "      观点角度（脑洞发散）、动作池",
            "产出": [f"config/剧集/{ep}.yaml"],
            "可点击": True,
            "状态": "完成" if (ROOT / "config" / "剧集" / f"{ep}.yaml").exists() else "待执行",
        },
        {
            "序号": 4, "图标": "🏗️", "标题": "构建细节",
            "副标题": f"【构建侧 · 第 2 步】harness 规则层 · 0 token",
            "说明": "每个构建产物文件具体参考哪些 harness 配置——\n\n"
                    "═ A 类 · Trae LLM 根据 harness 框架层规则撰写（需要 LLM）═\n\n"
                    f"  剧本/{ep}剧本.md\n"
                    "    → config/镜头规则.yaml（空间铁律/座次表/景别/挂接/构图锚点/角色长相）\n"
                    "    → config/机位.yaml（机位命名表/镜头运动/四段式节奏/节奏铁律）\n"
                    f"    → config/剧集/{ep}.yaml（每集唯一配置：基本信息/节奏/镜头表）\n\n"
                    f"  剧本/台词本.txt\n"
                    "    → config/角色/*.yaml（口癖/观点角度/切入方式，每个角色一份）\n"
                    f"    → config/剧集/{ep}.yaml（镜头表 .台词 字段）\n"
                    "    → config/情绪.yaml（情绪标签池）\n\n"
                    "  分镜头脚本.md\n"
                    "    → config/镜头规则.yaml（座次表/角色长相/构图锚点百分比/群像小动作池）\n"
                    "    → config/机位.yaml（机位/运镜/节奏）\n"
                    "    → config/应援色.yaml（凳子颜色/字幕颜色/特效颜色）\n"
                    f"    → config/剧集/{ep}.yaml\n\n"
                    "═ B 类 · harness 规则层（0 token，纯模板变量替换）═\n\n"
                    "  剧本/语音生成任务清单.yaml\n"
                    "    → config/引擎.yaml（语音引擎：edge-tts + 各角色音色分配）\n"
                    "    → config/角色/*.yaml（配音段：音色/语速/音调）\n"
                    f"    → config/剧集/{ep}.yaml（镜头表 .台词/.情绪 字段）\n\n"
                    "  剧本/图像生成任务清单.yaml\n"
                    "    → config/引擎.yaml（图像引擎：参考图策略/参考图分工规则）\n"
                    "    → config/镜头规则.yaml（构图锚点/角色不可变特征/角色形象禁区）\n"
                    "    → config/机位.yaml（主体数量决定参考图挂载人数）\n"
                    f"    → config/剧集/{ep}.yaml（镜头表 .挂接/.机位 字段）\n\n"
                    "  剧本/视频生成任务清单.yaml\n"
                    "    → config/引擎.yaml（视频引擎：视频提示词禁台词原文规则/音轨静音规则）\n"
                    "    → config/机位.yaml（镜头运动 → 视频 prompt 起点到终点）\n"
                    f"    → config/剧集/{ep}.yaml（镜头表 .镜头运动/.说话人/.拍摄方向 字段）\n\n"
                    "  每镜 4 个 prompt 文本（首帧/尾帧/视频提示词/台词.txt）\n"
                    "    → config/镜头规则.yaml（空间铁律/座次表/景别挂接/构图锚点百分比/角色长相锚点/角色不可变特征/角色形象禁区/群像小动作池）\n"
                    "    → config/机位.yaml（机位命名表/镜头运动/节奏档位）\n"
                    "    → config/引擎.yaml（视频提示词禁台词原文规则/参考图策略与分工）\n"
                    "    → config/角色/*.yaml（每个角色的应援色 → 凳子颜色 + 字幕颜色 + 特效颜色）\n"
                    f"    → config/剧集/{ep}.yaml（镜头表全部字段：机位/运镜/挂接/动作/特效/说话人/台词）",
            "产出": [
                {"路径": f"剧本/{ep}剧本.md", "显示": f"剧本/{ep}剧本.md（A 类 · Trae LLM）"},
                {"路径": "剧本/台词本.txt",    "显示": "剧本/台词本.txt（A 类 · Trae LLM）"},
                {"路径": "分镜头脚本.md",     "显示": "分镜头脚本.md（A 类 · Trae LLM）"},
                {"路径": "剧本/语音生成任务清单.yaml", "显示": "剧本/语音生成任务清单.yaml（B 类 · harness 规则）"},
                {"路径": "剧本/图像生成任务清单.yaml", "显示": "剧本/图像生成任务清单.yaml（B 类 · harness 规则）"},
                {"路径": "剧本/视频生成任务清单.yaml", "显示": "剧本/视频生成任务清单.yaml（B 类 · harness 规则）"},
            ],
            "详情": f"{n_prompts}/{n_shots * 4} 个 prompt 文本已生成",
            "状态": "完成" if n_prompts == n_shots * 4 and n_shots else (
                "部分完成" if n_prompts else "待执行"),
        },
        {
            "序号": 5, "图标": "🎤", "标题": "生成配音，拿真实时长",
            "副标题": "tts_generator.py · edge-tts",
            "说明": "从台词本逐条合成，每个角色绑定固定的音色、语速、音调（硬约束，"
                    "缺一项直接报错，不做静默兜底）。\n"
                    "合完用 ffprobe 量出每条台词的真实时长——"
                    "后面剪映工程的时间轴就是按这些真实时长分配的。",
            "产出": [f"{n_shots} 个镜头文件夹里的 配音.wav", "剧本/配音时长.json"],
            "详情": f"{n_voice}/{n_shots} 条配音已生成 · 台词总时长 {total_dur:.1f} 秒",
            "状态": "完成" if n_voice and n_voice == n_shots else ("部分完成" if n_voice else "待执行"),
        },
        {
            "序号": 6, "图标": "📝", "标题": "组装首尾帧 prompt",
            "副标题": "prompt_engine.py · 0 token",
            "说明": "每个镜头文件夹里生成 4 个 .txt 文件（首帧.txt / 尾帧.txt / 视频提示词.txt / 台词.txt），"
                    "控制这些文件的所有约束都来自 config/ 下的 YAML（见下面每个文件的详细生成链路）。",
            "产出": [],  # 步骤 6 不用产出列表，下方用产出详情按磁盘状态渲染
            "详情": f"{n_prompt}/{n_shots} 个镜头的 prompt 已生成（harness 规则层自动跑这一步）",
            "状态": "完成" if n_prompt == n_shots and n_shots else "待执行",
            # ===== 按磁盘实际状态渲染：每个镜头文件夹 × 首帧.txt + 尾帧.txt =====
            "产出详情": [
                {
                    "镜头文件夹": d.name,
                    "说话人": "",
                    "机位": "",
                    "文件": [
                        {"文件名": "首帧.txt", "相对路径": f"{d.name}/首帧.txt",
                         "harness来源": "config/镜头规则.yaml + 机位.yaml + 角色/*.yaml + 场景/*.yaml + 引擎.yaml + 剧集 YAML(.机位/.挂接/.动作_首帧)"},
                        {"文件名": "尾帧.txt", "相对路径": f"{d.name}/尾帧.txt",
                         "harness来源": "config/镜头规则.yaml + 机位.yaml + 角色/*.yaml + 引擎.yaml(差异白名单) + 剧集 YAML(.动作_尾帧/.特效_尾帧)"},
                    ],
                }
                for d in shot_dirs
            ] if shot_dirs else [],
            # ===== 前端展示用：四个 prompt 文件的详细生成链路 =====
            "prompt_files": [
                {
                    "文件": "首帧.txt",
                    "harness来源": [
                        "config/镜头规则.yaml → 凳子清单 stool_clause()、景别挂接 build_shot_size()、构图锚点百分比",
                        "config/机位.yaml → resolve_camera() 机位命名、camera_clause() 机位描述、运镜",
                        "config/角色/*.yaml → identity_lock_clause() 身份锁死、应援色 → 凳子/字幕/特效颜色",
                        "config/场景/*.yaml → scene_ref_path() 场景参考图路径",
                        "config/引擎.yaml → 通用.禁止 全局禁令",
                        f"config/剧集/{ep}.yaml → 镜头表 .机位/.挂接/.动作_首帧/.特效_首帧/.角色/.拍摄方向",
                    ],
                    "模板骨架": [
                        "{文件夹} · 首帧 + 参考图分工说明",
                        "公共段: common_block() — 机位/凳子清单/邻座挂接/身份锁死/应援色/背景切片",
                        "差异段: diff_block() — 首帧版动作/表情",
                        "tail: 禁止清单 + 「尾帧只能改嘴/道具/特效」的锚定句",
                    ],
                    "跳转": "首帧",
                },
                {
                    "文件": "尾帧.txt",
                    "harness来源": [
                        "config/镜头规则.yaml → 同首帧（凳子清单/挂接/构图锚点）",
                        "config/机位.yaml → 同首帧（机位/运镜）",
                        "config/角色/*.yaml → 同首帧（身份锁死/应援色）",
                        "config/引擎.yaml → 硬编码差异白名单：只允许 嘴部开合 / 道具状态 / 特效强度",
                        f"config/剧集/{ep}.yaml → 镜头表 .动作_尾帧/.特效_尾帧",
                    ],
                    "模板骨架": [
                        "⚠️ 这是同一场景的后续帧，不是新图 —— <图片1> 就是本镜首帧",
                        "公共段: 同首帧（common_block is_tail=True）",
                        "差异段: diff_block() — 尾帧版动作/表情",
                        "tail: 差异白名单 3 条 + 逐项复现 <图片1> 的角色本人不变 + 凳子颜色位置不变",
                    ],
                    "跳转": "尾帧",
                },
                {
                    "文件": "视频提示词.txt",
                    "harness来源": [
                        "config/镜头规则.yaml → 凳子清单/挂接/群像小动作池（背镜头时自动加呼吸起伏）",
                        "config/机位.yaml → .镜头运动 字段 → 视频 prompt 起点到终点",
                        "config/引擎.yaml → 视频引擎.视频提示词.禁用词（台词原文/方言/引号对白）",
                        "config/引擎.yaml → 视频引擎.音轨.静音规则",
                        f"config/剧集/{ep}.yaml → 镜头表 .动作_首帧/.动作_尾帧/.特效_尾帧/.说话人/.拍摄方向/.情绪",
                    ],
                    "模板骨架": [
                        "公共段: common_block() 同首帧（凳子清单在这里带一份）",
                        "动作: 起始=动作_首帧 / 结束=动作_尾帧 / 特效=特效_尾帧",
                        "群像呼吸: 背镜头 + 机位.群像小动作 自动加",
                        "嘴型: 只写「嘴巴随说话节奏自然开合」，绝不带台词",
                        "⭐ 运动中保持不变: 配件颜色/位置 + 凳子颜色/位置/数量 双重锁死",
                        "最后保险: 禁用词过滤器（删掉任何含禁用词的行）",
                    ],
                    "跳转": "视频提示词",
                },
                {
                    "文件": "台词.txt",
                    "harness来源": [
                        "config/角色/*.yaml → 每个角色的 应援色 / 配音音色 / 语速 / 音调 / 情绪表情映射",
                        "config/引擎.yaml → 配音引擎 → edge-tts 各角色音色分配",
                        "config/情绪.yaml → 情绪标签池",
                        f"config/剧集/{ep}.yaml → 镜头表 .说话人/.台词/.情绪/.拍摄方向（背镜头=画外音判定）",
                    ],
                    "模板骨架": [
                        "说话人 / 字幕显示 / 台词原文",
                        "发声方式（背镜头=画外音 / 镜头侧着说=画外音 / 本人开口说话）",
                        "配音音色 / 语速 / 音调 + 情绪 + 情绪表情",
                        "配音文件: 配音.wav",
                    ],
                    "跳转": "台词",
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
            "产出": ["每镜头一行：首帧/尾帧 缩略图 + 改 prompt + 上传替换 + Trae 提示"],
            "详情": f"{n_start}/{n_shots} 张首帧已生成 · {n_end}/{n_shots} 张尾帧已生成",
            "状态": "完成" if n_start == n_shots and n_shots else ("部分完成" if n_start else "待执行"),
            "可点击": True,
        },
        {
            "序号": 8, "图标": "🎞️", "标题": "占位预览版剪映工程",
            "副标题": "首帧静帧占位 + 配音真实时长",
            "说明": "不用等镜头视频生成完，先用每个镜头的 首帧.jpg 做一段静帧占位视频，停留时长 = 该镜头的配音真实时长，生成一个剪映工程。"
                    "这样能提前在剪映里把整条片子过一遍：镜头顺序、时长分配、字幕位置、配音节奏，有问题当场改，不用等所有视频跑完才发现要返工。"
                    "时长严格按配音真实时长来，不做任何压缩——压缩会把配音尾巴裁掉，观众听到的句子是断的。"
                    "这一版和最终版在同一个文件夹里，文件名不同、互不覆盖：占位版是 draft_info_占位预览版.json，最终版是 draft_info.json。",
            "产出": ["剪映草稿/draft_info_占位预览版.json",
                     "剪映草稿/draft_meta_info_占位预览版.json",
                     "剪映草稿/draft_cover_占位预览版.jpg",
                     "剪映草稿/占位预览版说明.md"],
            "详情": (f"占位版剪映工程已生成 · {n_shots} 段静帧占位"
                     if has("剪映草稿/draft_info_占位预览版.json")
                     else f"需要 {n_shots} 个镜头都有首帧才能生成占位版"),
            "状态": "完成" if has("剪映草稿/draft_info_占位预览版.json") else "待执行",
            "可点击": True,
        },
        {
            "序号": 9, "图标": "🎥", "标题": "整体预览",
            "副标题": "首帧图片 + 配音时长 → ffmpeg 幻灯片",
            "说明": "把每个镜头文件夹里的 首帧.jpg 拿出来，按 剧本/配音时长.json 里对应镜头的真实配音时长停留，"
                    "ffmpeg 拼成幻灯片式的预览视频；同时把每个镜头的 配音.wav 按顺序接成一条音轨合进去——"
                    "每帧停几秒、停哪一帧，都和配音严格对齐，整体节奏和成片时间轴完全一致，点开就能边看边听。\n\n"
                    "这一步的意义：不用等镜头视频全部生成完，只要首帧图有了、配音有了，就能先把整条片子的"
                    "节奏、镜头编排、时长分布、配音效果整体过一遍，有问题立刻改镜头表，省得后面返工。\n\n"
                    "harness 规则层：ffmpeg concat demuxer 自动生成，无需 LLM token。",
            "产出": [f"整体预览/{ep}-整体预览.mp4"],
            "详情": f"{n_preview_str}",
            "状态": "完成" if has(f"整体预览/{ep}-整体预览.mp4") else "待执行",
            "可点击": True,
        },
        {
            "序号": 10, "图标": "🎬", "标题": "生成镜头视频",
            "副标题": "Trae 内置 GenerateVideo",
            "说明": "对每个镜头调 GenerateVideo，串行，一个一个来。\n"
                    "只传首帧，让视频模型从首帧起动；prompt 直接读 视频提示词.txt 全文（已去台词/方言）。\n"
                    "⚠️ duration 参数有序列化 bug，传了会报 validation failed，用默认值 5 秒。\n"
                    "⚠️ 视频不需要声音：生成完跑 ffmpeg -i 镜头视频.mp4 -an 镜头视频_无声.mp4\n"
                    "成片声音只来自 配音.wav。\n"
                    "⚠️ 不要把 首帧.txt 里的台词原文 / 方言词粘进视频 prompt，会触发内容安全审核"
                    "（code=2001 video security check failed）——harness 已自动生成安全版 视频提示词.txt，"
                    "台词/方言在 prompt_engine.py 组装时就剥掉了。",
            "产出": ["每镜头一行：视频播放器 + 视频提示词 + 首帧缩略图 + Trae 提示"],
            "详情": f"{n_video}/{n_shots} 个镜头视频已生成",
            "状态": "完成" if n_video == n_shots and n_shots else ("部分完成" if n_video else "待执行"),
            "可点击": True,
        },
        {
            "序号": 11, "图标": "🎞️", "标题": "生成剪映工程",
            "副标题": "jianying_generator.py",
            "说明": "生成剪映 12 原生草稿：视频轨 + 音频轨 + 2 条字幕轨（对白 + 片尾卡）。\n"
                    "字幕带「鲸鱼：」「月亮：」这样的角色名前缀，颜色取该角色的应援色。\n"
                    "这一版用的是真实镜头视频，和占位预览版在同一个文件夹里，文件名不同、互不覆盖。\n"
                    "另外附一个 ffmpeg 兜底合成脚本（剪映没装好时用）。",
            "产出": ["剪映草稿/draft_info.json", "剪映草稿/draft_meta_info.json",
                     "剪映草稿/draft_cover.jpg", "剪映草稿/合成.sh", "剪映草稿/导入说明.md"],
            "状态": "完成" if has("剪映草稿/draft_info.json") else "待执行",
        },
        {
            "序号": 12, "图标": "✅", "标题": "成片",
            "副标题": "成片/{ep}-最终成片.mp4",
            "说明": "把草稿导进剪映微调，或直接跑兜底脚本一键合成。",
            "产出": [f"成片/{ep}-最终成片.mp4"],
            "状态": "完成" if has(f"成片/{ep}-最终成片.mp4") else "待执行",
        },
    ]

    # ---- 给每步补上动态按钮（按真实磁盘状态生成）----
    for s in steps:
        s["按钮"] = build_buttons(s["序号"], s["状态"], ep)
        s["侧名"], s["侧色"] = side_of(s["序号"])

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
    生成一集配置占位（步骤 3：写一集配置）。
    body: { "topic": "西游记" }
    过程：从 config/剧集/_模板.yaml 复制 → config/剧集/{题目}.yaml
    （骨架/台词/镜头结构由 Trae LLM 根据 harness 框架层规则撰写）
    """
    import shutil, yaml as _yaml
    data = request.json or {}
    topic = (data.get("topic") or request.args.get("topic") or "").strip()
    if not topic:
        return jsonify({"ok": False, "error": "缺少 topic（题目）"}), 400

    path = ROOT / "config" / "剧集" / f"{topic}.yaml"
    tmpl = ROOT / "config" / "剧集" / "_模板.yaml"

    if path.exists():
        return jsonify({"ok": False,
                        "error": f"{path.name} 已存在，不想覆盖（手动删或改别的题目）"}), 400

    if tmpl.exists():
        shutil.copy(tmpl, path)
        # 在模板头部加个来源注释
        body = path.read_text(encoding="utf-8")
        header = (
            f"# 《{topic}》· 单集配置\n"
            f"# Trae LLM 根据 harness 框架层规则撰写（参考 config/镜头规则.yaml、机位.yaml、角色/*.yaml 等）\n"
            f"# ============================================================\n"
        )
        path.write_text(header + body, encoding="utf-8")
    else:
        # 没有模板就写个空骨架
        skeleton = {
            "基本信息": {"集号": f"{topic[:2].upper()}-01", "标题": f"{topic} · 五人打标",
                        "题目": topic, "场景": "打标室主场景", "目标时长": 26},
            "节奏": {"曲线": "铺陈 → 推进 → 高潮 → 回落", "镜头数": {"铺陈": 2, "推进": 2, "高潮": 2, "回落": 1}},
            "镜头": [],
        }
        path.write_text(_yaml.safe_dump(skeleton, allow_unicode=True, sort_keys=False), encoding="utf-8")

    # 统计骨架里的关键数字
    cfg = _yaml.safe_load(path.read_text(encoding="utf-8"))
    shots_list = cfg.get("镜头") or []
    speakers = [s["说话人"] for s in shots_list if s.get("说话人")]

    # harness 框架层规则摘要（Trae LLM 写 YAML 时参考）
    harness_rules = []
    for name in ["镜头规则.yaml", "机位.yaml", "引擎.yaml"]:
        p = ROOT / "config" / name
        if p.exists():
            harness_rules.append(str(p.relative_to(ROOT)))
    role_dir = ROOT / "config" / "角色"
    if role_dir.exists():
        for p in role_dir.glob("*.yaml"):
            harness_rules.append(str(p.relative_to(ROOT)))

    return jsonify({
        "ok": True,
        "msg": f"已创建占位 → {path.name}。Trae LLM 请参考 harness 框架层规则撰写镜头结构。",
        "topic": topic,
        "文件": str(path.relative_to(ROOT)),
        "统计": {
            "镜头总数": len(shots_list),
            "说话镜头": len(speakers),
            "发言顺序": speakers,
        },
        "harness 框架层规则": harness_rules,
        "下一步": f"Trae LLM 参考 harness 框架层规则，把 config/剧集/{topic}.yaml 里的镜头结构/台词写满",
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

# ========== 剪映工程（占位预览版 / 最终版）============

@app.route("/api/<ep>/generate/jianying-preview", methods=["POST"])
def api_gen_jianying_preview(ep):
    """
    生成「占位预览版」剪映工程：视频轨用首帧静帧占位，
    每段停留时长 = 该镜头的配音真实时长。
    产物和最终版在同一个文件夹里，文件名不同、互不覆盖。
    """
    ep_root = get_episode_root(ep)
    if not ep_root.exists():
        return jsonify({"error": "集不存在"}), 404

    lines_file = ep_root / "剧本" / "台词本.txt"
    if not lines_file.exists():
        return jsonify({"error": "剧本/台词本.txt 不存在 —— 先跑步骤 3~4 生成剧本"}), 400

    shot_dirs = list_shot_dirs(ep_root)
    if not shot_dirs:
        return jsonify({"error": "没有镜头文件夹"}), 400

    missing = [d.name for d in shot_dirs if not (d / "首帧.jpg").exists()]
    if missing:
        return jsonify({
            "error": f"这些镜头还没有 首帧.jpg，无法生成占位版：{', '.join(missing)}",
            "缺失镜头": missing,
        }), 400

    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from pipeline.jianying_generator import build_jianying_preview_draft
        result = build_jianying_preview_draft(str(ep_root))
    except Exception as e:
        return jsonify({"error": f"生成占位版剪映工程失败：{e}"}), 500

    return jsonify({"ok": True, "结果": result})


@app.route("/api/<ep>/install-draft", methods=["POST"])
def api_install_draft(ep):
    """
    把剪映工程装进剪映的草稿列表。

    variant: final（默认，最终版）/ preview（占位预览版）
    剪映 Mac 没有导入 JSON 的入口，必须复制到剪映自己的草稿目录
    并登记 root_meta_info.json，剪映启动时才会把它列出来。
    """
    ep_root = get_episode_root(ep)
    if not ep_root.exists():
        return jsonify({"error": "集不存在"}), 404

    data = request.get_json(silent=True) or {}
    variant = data.get("variant") or "final"
    force = bool(data.get("force"))

    draft_dir = ep_root / "剪映草稿"
    if not draft_dir.exists():
        return jsonify({"error": "还没有剪映草稿 —— 先在步骤 8 或步骤 11 生成"}), 400

    name = f"打标室的日常·{ep_root.name}"
    if variant == "preview":
        name += "·占位预览版"

    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from pipeline.jianying_generator import install_draft
        ok, msg = install_draft(str(draft_dir), name, variant=variant, force=force)
    except Exception as e:
        return jsonify({"error": f"装进剪映失败：{e}"}), 500

    return jsonify({"ok": ok, "消息": msg}), (200 if ok else 400)


# ========== 整体预览 ==========

@app.route("/api/<ep>/generate/preview", methods=["POST"])
def api_gen_preview(ep):
    """
    把每个镜头的 首帧.jpg 按 配音时长.json 的真实时长拼成幻灯片预览视频，
    并把对应的 配音.wav 作为音轨合进去 —— 带声音的整体预览。
    产物：整体预览/{ep}-整体预览.mp4
    """
    import tempfile

    ep_root = get_episode_root(ep)
    if not ep_root.exists():
        return jsonify({"error": "集不存在"}), 404

    shot_dirs = list_shot_dirs(ep_root)
    if not shot_dirs:
        return jsonify({"error": "没有镜头文件夹"}), 400

    # 读配音时长
    dur_file = ep_root / "剧本" / "配音时长.json"
    if not dur_file.exists():
        return jsonify({"error": "剧本/配音时长.json 不存在 —— 先跑步骤 5 生成配音"}), 400
    try:
        dur_map = {row["folder"]: float(row.get("duration") or 0)
                   for row in json.loads(dur_file.read_text(encoding="utf-8"))
                   if row.get("folder")}
    except Exception as e:
        return jsonify({"error": f"配音时长.json 解析失败：{e}"}), 400

    # 挑选有首帧的镜头来拼接（缺素材的自动跳过）
    picked = []
    for d in shot_dirs:
        if (d / "首帧.jpg").exists():
            dur = dur_map.get(d.name, 0) or 3.0
            picked.append((d, float(dur)))

    if not picked:
        return jsonify({"error": "没有可拼接的镜头 —— 至少需要 1 张 首帧.jpg"}), 400

    out_dir = ep_root / "整体预览"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{ep}-整体预览.mp4"

    # ---- 1. 视频 concat list：每张首帧停留对应时长 ----
    video_list = out_dir / "_video_concat.txt"
    vl = []
    for d, dur in picked:
        img = (d / "首帧.jpg").resolve()
        vl.append(f"file '{img}'")
        vl.append(f"duration {dur:.2f}")
    vl.append(f"file '{(picked[-1][0] / '首帧.jpg').resolve()}'")
    video_list.write_text("\n".join(vl) + "\n", encoding="utf-8")

    # ---- 2. 音频 concat list：有配音用配音，无配音生成对应时长静音 ----
    audio_list = out_dir / "_audio_concat.txt"
    silent_tmp = []  # 生成的静音临时文件，最后清理
    al = []
    for d, dur in picked:
        wav = d / "配音.wav"
        if wav.exists():
            al.append(f"file '{wav.resolve()}'")
        else:
            # 生成 dur 秒静音（单声道 24kHz，和配音一致）
            swav = out_dir / f"_silent_{d.name}.wav"
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error",
                 "-f", "lavfi", "-i", f"anullsrc=r=24000:cl=mono",
                 "-t", f"{dur:.2f}", str(swav)],
                check=True, timeout=30)
            silent_tmp.append(swav)
            al.append(f"file '{swav.resolve()}'")
    audio_list.write_text("\n".join(al) + "\n", encoding="utf-8")

    # ---- 3. 一条 ffmpeg 同时拼视频 + 音频并合并 ----
    cmd = [
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0", "-i", str(video_list),   # 视频输入
        "-f", "concat", "-safe", "0", "-i", str(audio_list),   # 音频输入
        "-vf", "scale=2560:1440:force_original_aspect_ratio=decrease,pad=2560:1440:(ow-iw)/2:(oh-ih)/2,setsar=1",
        "-r", "30",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-shortest",
        "-movflags", "+faststart",
        str(out_file),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)

    # 清理临时文件
    video_list.unlink(missing_ok=True)
    audio_list.unlink(missing_ok=True)
    for f in silent_tmp:
        f.unlink(missing_ok=True)

    if proc.returncode != 0:
        return jsonify({"error": f"ffmpeg 失败 (code={proc.returncode})\n{proc.stderr[-1000:]}"}), 500

    # 算总时长 & 音轨统计
    total_sec = sum(dur for _, dur in picked)
    n_voice = sum(1 for d, _ in picked if (d / "配音.wav").exists())
    return jsonify({
        "ok": True,
        "文件": str(out_file.relative_to(ROOT)),
        "时长": f"{total_sec:.1f}s",
        "镜头数": len(picked),
        "有配音": n_voice,
        "跳过": len(shot_dirs) - len(picked),
    })


# ========== 流水线 harness ==========

@app.route("/api/<ep>/progress")
def api_get_progress(ep):
    """读 剧本/流水线进度.json（runner 每步写完就更新）"""
    p = ROOT / "episodes_output" / ep / "剧本" / "流水线进度.json"
    if not p.exists():
        return jsonify({"集": ep, "总步骤": 12, "步骤": [], "当前步骤": -1,
                        "说明": "还没跑过流水线。点步骤 2 的 🚀 一键流水线开始。"})
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        return jsonify({"error": f"进度文件坏了：{e}"}), 500
    return jsonify(d)


@app.route("/api/<ep>/pipeline/run", methods=["POST"])
def api_pipeline_run(ep):
    """
    一键启动流水线（后台跑 runner.py）。
    query: ?step=N  → LLM 回报步骤 N 已完成，从 N+1 继续
           ?resume=1 → 从中断点继续
    """
    from pathlib import Path as _P

    # 保证 config yaml 在
    cfg = ROOT / "config" / "剧集" / f"{ep}.yaml"
    if not cfg.exists():
        return jsonify({"error": f"config/剧集/{ep}.yaml 不存在 —— 先让 Trae LLM 写这个文件"}), 400

    # 后台启动 runner
    script = ROOT / "pipeline" / "episode_runner.py"
    args = [sys.executable, str(script), "--topic", ep]

    step_done = request.args.get("step", "").strip()
    resume = request.args.get("resume", "").strip()
    if step_done.isdigit():
        args += ["--step-done", step_done]
    elif resume:
        args += ["--resume"]

    log_dir = ROOT / "episodes_output" / ep / "剧本"
    log_dir.mkdir(parents=True, exist_ok=True)
    log = log_dir / "流水线.log"

    try:
        f = open(log, "a", encoding="utf-8")
    except Exception:
        f = open(log, "a")
    f.write(f"\n=== {datetime.datetime.now():%H:%M:%S} 启动 pipeline: {' '.join(args)} ===\n")
    f.flush()

    proc = subprocess.Popen(args, stdout=f, stderr=f, cwd=str(ROOT))
    return jsonify({"ok": True, "pid": proc.pid, "日志": str(log.relative_to(ROOT))})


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
    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)
