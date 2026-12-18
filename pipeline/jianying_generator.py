#!/usr/bin/env python3
# ============================================================
# 剪映草稿生成器 · 给定一集的产物目录，生成剪映 12 原生草稿
#
# 用法：
#   python3 pipeline/jianying_generator.py --episode episodes_output/红楼梦
#   # 再装进剪映列表（先退出剪映）：
#   python3 pipeline/jianying_install.py --episode episodes_output/红楼梦
#
# 输出：
#   episodes_output/红楼梦/剪映草稿/
#     ├── draft_info.json          ← 剪映 12 原生时间线（剪映读这个）
#     ├── draft_meta_info.json     ← 草稿元信息
#     ├── draft_cover.jpg          ← 封面
#     ├── 合成.sh                  ← ffmpeg 兜底合成脚本
#     └── 导入说明.md
#
# ⚠️ 剪映 Mac 版没有「导入 JSON」入口：
#    必须把草稿文件夹放进
#      ~/Movies/JianyingPro/User Data/Projects/com.lveditor.draft/
#    并登记 root_meta_info.json —— 由 pipeline/jianying_install.py 一键完成。
# ============================================================

import json
import os
import re
import shutil
import subprocess
import argparse
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.roles import support_color, subtitle_style  # noqa: E402


def load_shots(ep: Path, lines_text: str, durations: dict) -> list:
    """
    读这一集的全部镜头，返回剪映要用的镜头列表。

    镜头顺序和文件夹名从 config/剧集/{题目}.yaml 读，
    台词和角色从 剧本/台词本.txt 读，
    时长优先用 剧本/配音时长.json 的真实配音时长。
    """
    import yaml

    topic = ep.name
    ep_cfg_path = ROOT / "config" / "剧集" / f"{topic}.yaml"
    if not ep_cfg_path.exists():
        raise SystemExit(f"❌ 找不到单集配置：{ep_cfg_path}")
    ep_cfg = yaml.safe_load(ep_cfg_path.read_text(encoding="utf-8")) or {}

    # 台词本 → {镜头N: (角色, 台词)}
    lines_map = {}
    for raw in lines_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(">"):
            continue
        m = re.match(r"^(镜头\d+)\s*\|\s*([^|]+?)\s*\|\s*(.*)$", line)
        if m:
            role = m.group(2).strip()
            lines_map[m.group(1)] = ("" if role == "无" else role, m.group(3).strip())

    default_dur = float(ep_cfg.get("基本信息", {}).get("目标时长", 26)) / 7

    raw = []
    for s in ep_cfg.get("镜头") or []:
        sid = f"镜头{s['序号']}"
        role, text = lines_map.get(sid, ("", ""))
        dur = durations.get(sid, default_dur)
        raw.append({
            "id": sid,
            "folder": s["文件夹"],
            "duration": dur,
            "text": text,
            "role": role,
            # 发声方式：本人开口 / 画外音 —— 字幕表里要标清楚
            "mode": ("画外音" if s.get("拍摄方向", "正面") == "背镜头"
                     else (s.get("说话人说明") or "本人开口")),
        })

    # ============ 时长分配 ============
    # ⚠️ 曾经的做法：把所有镜头按比例缩放到目标时长。
    #    问题——台词镜头的音频是真实长度的，缩放后音频尾巴会被裁掉，
    #    观众听到的句子是断的。方言（东北话）音素饱满、台词长 30%，这个问题更明显。
    #
    # 现在的做法：
    #   · 有台词的镜头 = 真实配音时长 + 0.1s 收尾留白（音频不被裁）
    #   · 没台词的镜头（铺陈/空镜）吃掉剩下的时间
    #   · 如果台词本身已经超过目标时长，按比例压缩并给出警告
    target = float(ep_cfg.get("基本信息", {}).get("目标时长", 26))
    PAD = 0.1

    spoken = [x for x in raw if x["text"]]
    silent = [x for x in raw if not x["text"]]

    for x in spoken:
        x["duration"] = round(x["duration"] + PAD, 2)

    t_spoken = sum(x["duration"] for x in spoken)
    if t_spoken > target:
        # 台词本身超了：压缩并警告
        scale = target / t_spoken
        for x in spoken:
            x["duration"] = round(x["duration"] * scale, 2)
        print(f"⚠️ 台词总长 {t_spoken:.1f}s 超过目标 {target:.0f}s，"
              f"已按比例压缩到 {target:.0f}s（音频尾部可能被裁）")
        t_spoken = target

    rest = max(0.0, target - t_spoken)
    if silent:
        each = round(rest / len(silent), 2)
        for x in silent:
            x["duration"] = max(1.0, each)
    elif rest > 0:
        # 全是台词镜头：把余量加给最后一个镜头（留收尾停顿）
        spoken[-1]["duration"] = round(spoken[-1]["duration"] + rest, 2)

    # ============ 无台词镜头的「呼吸时长」 ============
    # 2026-12-18 加：开场/结尾是背镜头大全景，靠「群像呼吸 + 各自小动作」
    # 撑起生命感——1 秒根本来不及看，人只会觉得是闪了一下。
    #
    # ⚠️ 关键取舍：呼吸时长【绝不从台词里匀】。
    #    台词镜头压到比配音短 = 最后一句被切掉，观众听到的句子是断的——
    #    这比开场短一秒严重得多。
    #    所以：不够就【加长成片】，成片可以略超目标时长。
    MIN_BREATH = float(ep_cfg.get("基本信息", {}).get("呼吸时长", 2.5))

    if silent:
        for x in silent:
            if x["duration"] < MIN_BREATH:
                x["duration"] = MIN_BREATH
        grew = sum(x["duration"] for x in silent) - sum(
            max(1.0, rest / len(silent)) for x in silent
        )
        if grew > 0.01:
            print(f"  · 无台词镜头呼吸时长提到 {MIN_BREATH}s："
                  f"成片加长 {grew:.2f}s（台词一帧不裁）")

    return raw


def load_subtitle_spec() -> dict:
    """
    字幕规范（config/应援色.yaml 的 字幕规范段）

    颜色由角色应援色决定，字号/描边/位置是全角色统一的节目规范。
    """
    p = ROOT / "config" / "应援色.yaml"
    if not p.exists():
        return {}
    import yaml
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return data.get("字幕规范") or {}


def load_endcard_spec() -> dict:
    """
    片尾卡字幕规范（config/应援色.yaml 的 片尾字幕规范段）

    「请看下集」这类收尾卡，不是任何角色的台词，
    所以走节目级统一样式，不跟角色的应援色/字体走。
    """
    p = ROOT / "config" / "应援色.yaml"
    if not p.exists():
        return {}
    import yaml
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return data.get("片尾字幕规范") or {}


# ============================================================
# 剪映 12 原生草稿结构（draft_info.json）
#
# 剪映 Mac 12 读的字段名是 draft_info.json（不是 5.x 的 draft_content.json），
# 也没有「导入 JSON」这个入口——必须把草稿文件夹放进
#   ~/Movies/JianyingPro/User Data/Projects/com.lveditor.draft/
# 并在 root_meta_info.json 里登记（见 pipeline/jianying_install.py）。
#
# 下面的字段名是照着剪映自己写出的草稿反推的：
#   · 每条 video/audio 片段必须带 speed / canvas_color / sound_channel_mapping
#     之类成对的引用素材，否则剪映打开时会把片段当成损坏
#   · 文本的字体/颜色/描边不是独立字段，而是塞在 material.content 里的一段 JSON
# ============================================================

MATERIAL_KEYS = [
    "flowers", "videos", "tail_leaders", "audios", "images", "texts", "effects",
    "stickers", "canvases", "transitions", "audio_effects", "audio_fades", "beats",
    "material_animations", "placeholders", "placeholder_infos", "speeds", "common_mask",
    "chromas", "text_templates", "realtime_denoises", "video_trackings", "hsl", "drafts",
    "color_curves", "primary_color_wheels", "log_color_wheels", "video_effects",
    "audio_balances", "handwrites", "manual_deformations", "plugin_effects",
    "sound_channel_mappings", "green_screens", "shapes", "material_colors",
    "digital_humans", "smart_crops", "ai_translates", "audio_track_indexes", "loudnesses",
    "vocal_beautifys", "vocal_separations", "smart_relights", "time_marks",
    "multi_language_refs",
]

DEFAULT_CONFIG = {
    "video_mute": False, "record_audio_last_index": 1, "extract_audio_last_index": 1,
    "original_sound_last_index": 1, "subtitle_recognition_id": "", "lyrics_recognition_id": "",
    "subtitle_sync": True, "lyrics_sync": True, "sticker_max_index": 1, "adjust_max_index": 1,
    "material_save_mode": 0, "maintrack_adsorb": True, "combination_max_index": 1,
    "multi_language_mode": "none", "multi_language_main": "none",
    "multi_language_current": "none", "export_range": None, "zoom_info_params": None,
    "subtitle_keywords_config": None, "subtitle_taskinfo": [], "lyrics_taskinfo": [],
    "attachment_info": [], "system_font_list": [], "multi_language_list": [],
}

EMPTY_KEYFRAMES = {"videos": [], "audios": [], "texts": [], "stickers": [],
                   "filters": [], "adjusts": [], "handwrites": [], "effects": []}


def _uid() -> str:
    return str(uuid.uuid4()).upper()


def _hex01(h: str) -> list:
    h = (h or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return [round(int(h[i:i + 2], 16) / 255.0, 4) for i in (0, 2, 4)]


def _ffprobe(path: Path):
    """返回 (width, height, duration_sec)；文件不存在或探测失败返回 (None, None, None)"""
    if not path.exists():
        return None, None, None
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height:format=duration", "-of", "json", str(path)],
            text=True)
        data = json.loads(out)
        st = (data.get("streams") or [{}])[0]
        dur = float((data.get("format") or {}).get("duration") or 0)
        return st.get("width"), st.get("height"), (dur or None)
    except Exception:
        return None, None, None


def _ffprobe_dur(path: Path):
    if not path.exists():
        return None
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)], text=True)
        return float(out.strip())
    except Exception:
        return None


def _text_content_json(text: str, color: str, border: str, size: float, stroke_w: float) -> str:
    """剪映文本素材 content 字段：内嵌一段带 styles 的 JSON 字符串"""
    obj = {
        "styles": [{
            "alignment": 1,
            "fill": {"content": {"render_type": "solid", "solid": {"color": _hex01(color)}}},
            "font": {"id": "", "path": ""},
            "range": [0, len(text)],
            "size": size,
            "strokes": [{"content": {"solid": {"color": _hex01(border)}}, "width": stroke_w}],
            "useLetterColor": True,
        }],
        "text": text,
    }
    return json.dumps(obj, ensure_ascii=False)


def _video_material(mid: str, path: str, name: str, w: int, h: int, dur_us: int) -> dict:
    return {
        "id": mid, "type": "video", "path": path, "media_path": "", "local_id": "",
        "has_audio": True, "reverse_path": "", "intensifies_path": "",
        "reverse_intensifies_path": "", "intensifies_audio_path": "", "cartoon_path": "",
        "width": w, "height": h, "category_id": "", "category_name": "", "material_id": "",
        "material_name": name, "material_url": "", "crop_ratio": "free", "crop_scale": 1,
        "extra_type_option": 0, "source": 0, "source_platform": 0, "formula_id": "",
        "check_flag": 62978047, "is_unified_beauty_mode": False, "picture_from": "none",
        "picture_set_category_id": "", "picture_set_category_name": "", "team_id": "",
        "local_material_id": "", "origin_material_id": "", "request_id": "",
        "has_sound_separated": False, "is_text_edit_overdub": False,
        "is_ai_generate_content": False, "aigc_type": "none", "is_copyright": False,
        "aigc_history_id": "", "aigc_item_id": "", "local_material_from": "",
        "beauty_body_preset_id": "", "live_photo_cover_path": "", "duration": dur_us,
        "live_photo_timestamp": -1,
        "crop": {"upper_left_x": 0, "upper_left_y": 0, "upper_right_x": 1, "upper_right_y": 0,
                 "lower_left_x": 0, "lower_left_y": 1, "lower_right_x": 1, "lower_right_y": 1},
        "audio_fade": None,
        "stable": {"stable_level": 0, "matrix_path": "", "time_range": {"start": 0, "duration": 0}},
        "matting": {"path": "", "has_use_quick_brush": False, "has_use_quick_eraser": False,
                    "reverse": False, "custom_matting_id": "", "blendMode": 0, "blendColor": "",
                    "flag": 0, "expansion": 0, "feather": 0, "interactiveTime": [], "strokes": []},
        "video_algorithm": {"path": "", "time_range": None, "complement_frame_config": None,
                            "motion_blur_config": None, "deflicker": None,
                            "noise_reduction": None, "quality_enhance": None,
                            "super_resolution": None, "smart_complement_frame": None,
                            "aigc_generate": None, "mouth_shape_driver": None,
                            "ai_expression_driven": None, "ai_motion_driven": None,
                            "algorithms": [], "gameplay_configs": [],
                            "ai_background_configs": []},
        "object_locked": None, "smart_motion": None, "multi_camera_info": None,
        "freeze": None, "smart_match_info": None, "beauty_face_preset_infos": [],
    }


def _audio_material(mid: str, path: str, name: str, dur_us: int) -> dict:
    return {
        "id": mid, "type": "music", "name": name, "path": path, "category_name": "",
        "music_id": "", "text_id": "", "tone_type": "", "source_platform": 0,
        "video_id": "", "effect_id": "", "resource_id": "", "third_resource_id": "",
        "category_id": "", "intensifies_path": "", "formula_id": "", "check_flag": 1,
        "team_id": "", "local_material_id": "", "tone_speaker": "", "tone_effect_id": "",
        "tone_effect_name": "", "tone_platform": "", "tone_category_id": "",
        "tone_category_name": "", "tone_second_category_id": "", "tone_second_category_name": "",
        "tone_emotion_name_key": "", "tone_emotion_style": "", "tone_emotion_role": "",
        "tone_emotion_selection": "", "tone_emotion_scale": 0, "request_id": "",
        "query": "", "search_id": "", "sound_separate_type": "", "is_text_edit_overdub": False,
        "is_ugc": False, "is_ai_clone_tone": False, "is_ai_clone_tone_post": False,
        "source_from": "", "copyright_limit_type": "none", "aigc_history_id": "",
        "aigc_item_id": "", "music_source": "", "pgc_id": "", "pgc_name": "",
        "ai_music_type": 0, "lyric_type": 0, "tts_task_id": "", "tts_generate_scene": "",
        "ai_music_generate_scene": 0, "duration": dur_us, "app_id": 0,
        "similiar_music_info": {"original_song_id": "", "original_song_name": ""},
        "wave_points": [],
    }


def _text_material(mid: str, text: str, color: str, border: str, size: float,
                   stroke_w: float) -> dict:
    return {
        "recognize_task_id": "", "id": mid, "name": "", "type": "text",
        "content": _text_content_json(text, color, border, size, stroke_w),
        "base_content": "", "global_alpha": 1, "background_color": "",
        "background_alpha": 1, "background_style": 0, "layer_weight": 1,
        "letter_spacing": 0, "line_spacing": 0.2, "has_shadow": False,
        "shadow_color": "", "shadow_alpha": 0.8, "shadow_smoothing": 0,
        "shadow_distance": 8, "shadow_angle": -45, "border_alpha": 1,
        "border_color": "", "border_width": 0.08, "style_name": "", "text_color": "",
        "text_alpha": 1, "font_name": "", "font_title": "none", "font_size": 15,
        "font_path": "", "font_id": "", "font_resource_id": "", "initial_scale": 1,
        "font_url": "", "typesetting": 0, "alignment": 1, "line_feed": 1,
        "use_effect_default_color": False, "is_rich_text": False, "shape_clip_x": False,
        "shape_clip_y": False, "ktv_color": "", "bold_width": 0, "italic_degree": 0,
        "underline": False, "underline_width": 0.05, "underline_offset": 0.22, "sub_type": 0,
        "check_flag": 7, "text_size": 30, "font_category_name": "", "font_source_platform": 0,
        "font_third_resource_id": "", "font_category_id": "", "add_type": 0,
        "recognize_type": 0, "background_round_radius": 0, "background_width": 0.14,
        "background_height": 0.14, "background_vertical_offset": 0,
        "background_horizontal_offset": 0, "background_fill": "", "font_team_id": "",
        "tts_auto_update": False, "text_preset_resource_id": "", "group_id": "",
        "preset_id": "", "preset_name": "", "preset_category": "", "preset_category_id": "",
        "preset_index": 0, "preset_has_set_alignment": False, "force_apply_line_max_width": True,
        "language": "", "fixed_width": -1, "fixed_height": -1, "line_max_width": -1,
        "oneline_cutoff": False, "cutoff_postfix": "", "subtitle_template_original_fontsize": 0,
        "inner_padding": -1, "multi_language_current": "none", "source_from": "",
        "is_lyric_effect": False, "lyric_group_id": "", "is_words_linear": False,
        "ssml_content": "", "sub_template_id": -1, "is_blank_text": False, "text": text,
        "words": {"start_time": [], "end_time": [], "text": []},
        "combo_info": {"text_templates": []},
        "caption_template_info": {"resource_id": "", "third_resource_id": "",
                                  "resource_name": "", "category_id": "", "category_name": "",
                                  "effect_id": "", "request_id": "", "path": "",
                                  "is_new": False, "source_platform": 0},
        "text_curve": None, "shadow_point": {"x": 0, "y": 0},
        "subtitle_keywords": None,
        "lyrics_template": {"resource_id": "", "resource_name": "", "panel": "",
                            "effect_id": "", "path": "", "category_id": "", "category_name": "",
                            "request_id": ""},
        "subtitle_keywords_config": None,
        "rich_text_command": {"isDirty": False, "exeState": 0, "iOpCode": -1, "iParam1": 0,
                              "iParam2": 0, "iParam3": 0, "iParam4": 0, "iParam5": ""},
        "text_to_audio_ids": [], "fonts": [], "relevance_segment": [], "original_size": [],
    }


def _video_segment(mid: str, mat_id: str, start_us: int, dur_us: int,
                   src_dur_us: int, extra_refs: list) -> dict:
    return {
        "id": mid, "desc": "", "state": 0, "speed": 1, "is_loop": False,
        "is_tone_modify": False, "reverse": False, "intensifies_audio": False,
        # ⚠️ 视频自带的音轨一律静音：GenerateVideo 会自己编一段不相关的语音，
        #    成片的声音只认 镜头N/配音.wav（独立音频轨）
        "cartoon": False, "volume": 0, "last_nonzero_volume": 0, "material_id": mat_id,
        "render_index": 0, "enable_lut": True, "enable_adjust": True, "enable_hsl": False,
        "visible": True, "group_id": "", "enable_color_curves": True, "track_render_index": 0,
        "enable_color_wheels": True, "track_attribute": 0, "is_placeholder": False,
        "template_id": "", "enable_smart_color_adjust": False, "template_scene": "default",
        "enable_color_match_adjust": False, "enable_color_correct_adjust": False,
        "enable_adjust_mask": False, "raw_segment_id": "", "enable_video_mask": True,
        "offset": 0,
        "source_timerange": {"start": 0, "duration": min(dur_us, src_dur_us)},
        "target_timerange": {"start": start_us, "duration": dur_us},
        "render_timerange": {"start": 0, "duration": 0},
        "clip": {"rotation": 0, "alpha": 1, "scale": {"x": 1, "y": 1},
                 "transform": {"x": 0, "y": 0},
                 "flip": {"vertical": False, "horizontal": False}},
        "uniform_scale": {"on": True, "value": 1},
        "hdr_settings": {"mode": 1, "intensity": 1, "nits": 1000},
        "caption_info": None,
        "responsive_layout": {"enable": False, "target_follow": "", "size_layout": 0,
                              "horizontal_pos_layout": 0, "vertical_pos_layout": 0},
        "lyric_keyframes": None, "extra_material_refs": extra_refs,
        "keyframe_refs": [], "common_keyframes": [],
    }


def _audio_segment(mid: str, mat_id: str, start_us: int, dur_us: int,
                   src_dur_us: int, extra_refs: list) -> dict:
    return {
        "id": mid, "desc": "", "state": 0, "speed": 1, "is_loop": False,
        "is_tone_modify": False, "reverse": False, "intensifies_audio": False,
        "cartoon": False, "volume": 1, "last_nonzero_volume": 1, "material_id": mat_id,
        "render_index": 0, "enable_lut": False, "enable_adjust": False, "enable_hsl": False,
        "visible": True, "group_id": "", "enable_color_curves": True, "track_render_index": 0,
        "enable_color_wheels": True, "track_attribute": 0, "is_placeholder": False,
        "template_id": "", "enable_smart_color_adjust": False, "template_scene": "default",
        "enable_color_match_adjust": False, "enable_color_correct_adjust": False,
        "enable_adjust_mask": False, "raw_segment_id": "", "enable_video_mask": True,
        "offset": 0,
        "source_timerange": {"start": 0, "duration": min(dur_us, src_dur_us)},
        "target_timerange": {"start": start_us, "duration": dur_us},
        "render_timerange": {"start": 0, "duration": 0},
        "clip": None, "uniform_scale": None, "hdr_settings": None, "caption_info": None,
        "responsive_layout": {"enable": False, "target_follow": "", "size_layout": 0,
                              "horizontal_pos_layout": 0, "vertical_pos_layout": 0},
        "lyric_keyframes": None, "extra_material_refs": extra_refs,
        "keyframe_refs": [], "common_keyframes": [],
    }


def _text_segment(mid: str, mat_id: str, start_us: int, dur_us: int,
                  y: float) -> dict:
    return {
        "id": mid, "desc": "", "state": 0, "speed": 1, "is_loop": False,
        "is_tone_modify": False, "reverse": False, "intensifies_audio": False,
        "cartoon": False, "volume": 1, "last_nonzero_volume": 1, "material_id": mat_id,
        "render_index": 14000, "enable_lut": False, "enable_adjust": False,
        "enable_hsl": False, "visible": True, "group_id": "", "enable_color_curves": True,
        "track_render_index": 1, "enable_color_wheels": True, "track_attribute": 0,
        "is_placeholder": False, "template_id": "", "enable_smart_color_adjust": False,
        "template_scene": "default", "enable_color_match_adjust": False,
        "enable_color_correct_adjust": False, "enable_adjust_mask": False,
        "raw_segment_id": "", "enable_video_mask": True, "offset": 0,
        "source_timerange": None,
        "target_timerange": {"start": start_us, "duration": dur_us},
        "render_timerange": {"start": 0, "duration": 0},
        "clip": {"rotation": 0, "alpha": 1, "scale": {"x": 1, "y": 1},
                 "transform": {"x": 0, "y": y},
                 "flip": {"vertical": False, "horizontal": False}},
        "uniform_scale": {"on": True, "value": 1}, "hdr_settings": None,
        "caption_info": None,
        "responsive_layout": {"enable": False, "target_follow": "", "size_layout": 0,
                              "horizontal_pos_layout": 0, "vertical_pos_layout": 0},
        "lyric_keyframes": None, "extra_material_refs": [],
        "keyframe_refs": [], "common_keyframes": [],
    }


def build_native_draft(ep: Path, shots: list, text_segments: list,
                       endcard_segments: list, total_ms: int) -> dict:
    """
    把镜头/字幕组装成剪映 12 能直接打开的 draft_info.json。

    · 视频素材路径 = 绝对路径（指向 episodes_output/{题目}/镜头N/镜头视频.mp4）
    · 音频素材路径 = 绝对路径（配音.wav）
    · 字幕：颜色/描边/位置来自「应援色.yaml + 角色字幕段」；
      「请看下集」走独立 text 轨道
    """
    mats = {k: [] for k in MATERIAL_KEYS}
    video_segments, audio_segments = [], []
    text_mats, text_segs = [], []
    endcard_mats, endcard_segs = [], []
    missing_videos = []

    for shot in shots:
        # 时间单位一律是微秒：start_ms 是毫秒 → ×1000；duration 是秒 → ×1_000_000
        start_us = int(shot["start_ms"] * 1000)
        dur_us = int(round(shot["duration"] * 1_000_000))
        folder = ep / shot["folder"]

        # ---- 视频 ----
        vpath = folder / "镜头视频.mp4"
        w, h, vdur = _ffprobe(vpath)
        if vdur is None:
            missing_videos.append(shot["folder"])
            vdur = shot["duration"]
        vid = _uid()
        mats["videos"].append(_video_material(vid, str(vpath), "镜头视频.mp4",
                                              w or 1920, h or 1080, int(vdur * 1e6)))
        # 每个视频片段要带一组成对引用：speed / canvas_color / sound_channel / vocal_*
        sp_id, cv_id, sc_id, vs_id, vb_id = (_uid(), _uid(), _uid(), _uid(), _uid())
        mats["speeds"].append({"id": sp_id, "type": "speed", "mode": 0, "speed": 1,
                               "curve_speed": None})
        mats["canvases"].append({"id": cv_id, "type": "canvas_color", "color": "", "blur": 0,
                                 "image": "", "album_image": "", "image_id": "",
                                 "image_name": "", "source_platform": 0, "team_id": ""})
        mats["sound_channel_mappings"].append({"id": sc_id, "type": "",
                                               "audio_channel_mapping": 0,
                                               "is_config_open": False})
        mats["vocal_separations"].append({"id": vs_id, "type": "vocal_separation",
                                          "choice": 0, "production_path": "",
                                          "time_range": None, "removed_sounds": []})
        mats["vocal_beautifys"].append({"id": vb_id, "type": "vocal_beautify",
                                        "enable": False, "production_path": "",
                                        "ambient_sound_level": 0, "time_range": None,
                                        "voice_change_mode": None})
        video_segments.append(_video_segment(
            _uid(), vid, start_us, dur_us, int(vdur * 1e6),
            [sp_id, cv_id, sc_id, vs_id, vb_id]))

        # ---- 音频（只有有配音的镜头才有） ----
        apath = folder / "配音.wav"
        adur = _ffprobe_dur(apath)
        if adur is not None:
            aid = _uid()
            mats["audios"].append(_audio_material(aid, str(apath), "配音.wav",
                                                  int(adur * 1e6)))
            audio_segments.append(_audio_segment(
                _uid(), aid, start_us, dur_us, int(adur * 1e6), []))

    # ---- 对白字幕 ----
    for s in text_segments:
        st = s["style"]
        fsize_px = float(st.get("font_size") or 42)
        # 剪映内部字号 ≈ 像素 × 0.2（42px ≈ 8.4，实测标题 84 字号 × 0.165 缩放 ≈ 13.9）
        jy_size = round(fsize_px * 0.2, 1)
        stroke_w = round(float(st.get("outline_width") or 3) / fsize_px, 3)
        color = st.get("color") or "#FFFFFF"
        border = st.get("outline_color") or "#000000"
        margin_bottom = float(st.get("margin_bottom") or 80)
        y = round(1.0 - 2.0 * (margin_bottom + fsize_px / 2.0) / 1080.0, 3)
        mid = _uid()
        text_mats.append(_text_material(mid, s["content"], color, border,
                                        jy_size, stroke_w))
        tr = s["target_timerange"]
        text_segs.append(_text_segment(_uid(), mid, int(tr["start"] * 1000),
                                       int(tr["duration"] * 1000), y))

    # ---- 片尾卡字幕（独立轨道） ----
    for ec in endcard_segments:
        st = ec["style"]
        fsize_px = float(st.get("font_size") or 64)
        jy_size = round(fsize_px * 0.2, 1)
        stroke_w = round(float(st.get("outline_width") or 4) / fsize_px, 3)
        margin_bottom = float(st.get("margin_bottom") or 220)
        y = round(1.0 - 2.0 * (margin_bottom + fsize_px / 2.0) / 1080.0, 3)
        mid = _uid()
        endcard_mats.append(_text_material(mid, ec["content"], st.get("color") or "#FFD84D",
                                           st.get("outline_color") or "#2B2B2B",
                                           jy_size, stroke_w))
        tr = ec["target_timerange"]
        endcard_segs.append(_text_segment(_uid(), mid, int(tr["start"] * 1000),
                                          int(tr["duration"] * 1000), y))

    mats["texts"] = text_mats + endcard_mats

    tracks = [
        {"id": _uid(), "type": "video", "flag": 0, "attribute": 0, "name": "",
         "is_default_name": True, "segments": video_segments},
        {"id": _uid(), "type": "text", "flag": 0, "attribute": 0, "name": "",
         "is_default_name": False, "segments": endcard_segs},
        {"id": _uid(), "type": "text", "flag": 0, "attribute": 0, "name": "",
         "is_default_name": False, "segments": text_segs},
        {"id": _uid(), "type": "audio", "flag": 0, "attribute": 0, "name": "",
         "is_default_name": True, "segments": audio_segments},
    ]
    # 片尾卡没内容就不加那条空轨
    tracks = [t for t in tracks if t["segments"]]

    now_ms = int(time.time() * 1000)
    now_us = int(time.time() * 1e6)
    draft = {
        "id": _uid(),
        "version": 7,
        "new_version": "197.0.0",
        "name": "",
        "fps": 30,
        "is_drop_frame_timecode": False,
        "color_space": -1,
        "canvas_config": {"ratio": "16:9", "width": 1920, "height": 1080},
        "config": DEFAULT_CONFIG,
        "duration": total_ms * 1000,
        "create_time": now_ms,
        "update_time": now_us,
        "materials": mats,
        "tracks": tracks,
        "keyframes": EMPTY_KEYFRAMES,
        "platform": {"os": "", "os_version": "", "app_version": "", "app_source": "",
                     "device_id": "", "hard_disk_id": "", "mac_address": "", "app_id": 0},
        "last_modified_platform": {"os": "web", "os_version": "", "app_version": "15.4.0",
                                   "app_source": "", "device_id": "", "hard_disk_id": "",
                                   "mac_address": "", "app_id": 348188},
        "render_index_track_mode_on": True,
        "free_render_index_mode_on": False,
        "static_cover_image_path": "",
        "source": "default",
        "path": "",
        "group_container": None,
        "mutable_config": None,
        "cover": None,
        "retouch_cover": None,
        "extra_info": None,
        "time_marks": None,
        "keyframe_graph_list": [],
        "relationships": [],
        "lyrics_effects": [],
        "uneven_animation_template_info": {},
        "smart_ads_info": {},
        "function_assistant_info": {"fps": {}},
    }
    return draft, missing_videos


def build_jianying_draft(episode_dir: str):
    ep = Path(episode_dir).resolve()          # 素材路径必须是绝对路径，剪映不认相对路径
    draft_dir = ep / "剪映草稿"
    sub_spec = load_subtitle_spec()
    draft_dir.mkdir(parents=True, exist_ok=True)

    # 集配置（片尾字幕等）
    import yaml
    ep_cfg_path = ROOT / "config" / "剧集" / f"{ep.name}.yaml"
    ep_cfg = {}
    if ep_cfg_path.exists():
        ep_cfg = yaml.safe_load(ep_cfg_path.read_text(encoding="utf-8")) or {}

    # 读台词本（拿字幕内容 + 角色）
    lines_text = (ep / "剧本" / "台词本.txt").read_text(encoding="utf-8")

    # 读配音时长清单（拿真实时长）
    durations = {}
    dur_json = ep / "剧本" / "配音时长.json"
    if dur_json.exists():
        for row in json.loads(dur_json.read_text(encoding="utf-8")):
            if row.get("duration"):
                durations[row["shot"]] = float(row["duration"])

    # 镜头顺序从 config/剧集/{题目}.yaml 读，台词从台词本读
    shots = load_shots(ep, lines_text, durations)

    # 片段时长不能超过素材本身（剪映会拒收「目标时长 > 源时长」的片段）
    for shot in shots:
        folder = ep / shot["folder"]
        caps = [shot["duration"]]
        _, _, vdur = _ffprobe(folder / "镜头视频.mp4")
        if vdur:
            caps.append(vdur)
        adur = _ffprobe_dur(folder / "配音.wav")
        if adur:
            caps.append(adur)
        capped = round(min(caps), 2)
        if capped < shot["duration"]:
            print(f"  · {shot['id']} 时长 {shot['duration']}s → 收窄到素材实际时长 {capped}s")
            shot["duration"] = capped

    # ========== 计算时间戳（毫秒）==========
    current_ms = 0
    video_segments = []
    audio_segments = []
    text_segments = []

    for shot in shots:
        dur_ms = int(shot["duration"] * 1000)
        shot["start_ms"] = current_ms

        # 视频片段（镜头视频.mp4）
        video_segments.append({
            "material_id": f"video_{shot['id']}",
            "source_path": f"../{shot['folder']}/镜头视频.mp4",
            "target_timerange": {
                "start": current_ms,
                "duration": dur_ms
            },
            "extra_material_refs": []
        })

        # 音频片段（配音.wav）
        audio_segments.append({
            "material_id": f"audio_{shot['id']}",
            "source_path": f"../{shot['folder']}/配音.wav",
            "target_timerange": {
                "start": current_ms,
                "duration": dur_ms
            }
        })

        # 字幕片段（只有有台词的才加）
        # 颜色 = 该角色的应援色；字体 = 该角色的字幕样式；内容带「名字：」前缀
        if shot["text"]:
            role = shot.get("role") or ""
            c = support_color(role) or {}
            ss = subtitle_style(role) or {}
            name = ss.get("名字") or role
            text_segments.append({
                "material_id": f"text_{shot['id']}",
                "content": f"{name}：{shot['text']}",
                "target_timerange": {
                    "start": current_ms,
                    "duration": dur_ms
                },
                "style": {
                    # ⭐ 字体 = 该角色的专属字体（config/角色/*.yaml 的 字幕 段）
                    "font_family": ss.get("字体") or sub_spec.get("字体", "SourceHanSansCN-Bold"),
                    "font_size": ss.get("字号") or sub_spec.get("字号", 40),
                    "bold": ss.get("粗细") == "bold",
                    "align": sub_spec.get("对齐", "center"),
                    "vertical_position": "bottom",
                    "margin_bottom": sub_spec.get("距底距离", 80),
                    "outline_color": sub_spec.get("描边颜色", "#000000"),
                    "outline_width": ss.get("描边宽度") or sub_spec.get("描边宽度", 2),
                    # ⭐ 字幕颜色 = 该角色的应援色（config/角色/*.yaml 的 应援色 段）
                    "color": c.get("字幕代码") or "#FFFFFF",
                    "background_color": c.get("字幕底色代码") or "rgba(0,0,0,0.6)",
                }
            })

        current_ms += dur_ms

    # ========== 片尾卡字幕（独立轨道，不带角色名前缀）==========
    # 「请看下集」不是角色的台词，所以：
    #   · 单独一条 text 轨道，跟对白字幕分开，剪映里能单独调位置/时长
    #   · 样式走 config/应援色.yaml 的「片尾字幕规范」段
    endcard_segments = []
    end_spec = load_endcard_spec()
    ep_end = ep_cfg.get("片尾字幕") or {}
    if end_spec.get("启用") and ep_end.get("文字"):
        target_no = int(ep_end.get("镜头", len(shots)))
        tgt = next((s for s in shots if s["id"] == f"镜头{target_no}"), None)
        if tgt:
            # 从镜头开始 +0.3s 淡入，到镜头结束前 0.3s 淡出
            start = tgt["start_ms"] + 300
            dur = max(1000, int(tgt["duration"] * 1000) - 600)
            endcard_segments.append({
                "material_id": "text_endcard",
                "content": ep_end["文字"],
                "target_timerange": {"start": start, "duration": dur},
                "style": {
                    "font_family": end_spec.get("字体", "SourceHanSansCN-Bold"),
                    "font_size": end_spec.get("字号", 64),
                    "bold": end_spec.get("粗细") == "bold",
                    "align": end_spec.get("对齐", "center"),
                    "vertical_position": "bottom",
                    "margin_bottom": end_spec.get("距底距离", 220),
                    "outline_color": end_spec.get("描边颜色", "#2B2B2B"),
                    "outline_width": end_spec.get("描边宽度", 4),
                    "color": end_spec.get("颜色", "#FFD84D"),
                    "background_color": "rgba(0,0,0,0)",
                }
            })

    total_duration_ms = current_ms

    # ========== 组装并写出剪映 12 原生草稿 ==========
    # ⚠️ 剪映 Mac 没有「导入 JSON」入口：想让它出现在草稿列表里，
    #    得把草稿文件夹放进
    #      ~/Movies/JianyingPro/User Data/Projects/com.lveditor.draft/
    #    并登记 root_meta_info.json —— 用 pipeline/jianying_install.py 一键装。
    draft, missing_videos = build_native_draft(ep, shots, text_segments,
                                               endcard_segments, total_duration_ms)

    draft_json_path = draft_dir / "draft_info.json"
    with open(draft_json_path, "w", encoding="utf-8") as f:
        json.dump(draft, f, ensure_ascii=False, separators=(",", ":"))
    print(f"✓ draft_info.json → {draft_json_path}")

    # ---- 草稿元信息（draft_meta_info.json）----
    now_us = int(time.time() * 1e6)
    draft_name = f"打标室的日常·{ep.name}"
    draft_id = draft["id"]
    root_path = str(Path.home() / "Movies" / "JianyingPro" / "User Data"
                    / "Projects" / "com.lveditor.draft")
    meta = {
        "cloud_draft_cover": False, "cloud_draft_sync": False,
        "cloud_package_completed_time": "",
        "draft_cloud_capcut_purchase_info": "", "draft_cloud_last_action_download": False,
        "draft_cloud_package_type": "", "draft_cloud_purchase_info": "",
        "draft_cloud_template_id": "", "draft_cloud_tutorial_info": "",
        "draft_cloud_videocut_purchase_info": "", "draft_cover": "draft_cover.jpg",
        "draft_deeplink_url": "",
        "draft_enterprise_info": {"draft_enterprise_extra": "", "draft_enterprise_id": "",
                                  "draft_enterprise_name": "", "enterprise_material": []},
        "draft_fold_path": f"{root_path}/{draft_name}",
        "draft_has_unfinished_aigc_video_effect": False,
        "draft_id": draft_id,
        "draft_is_ae_produce": False, "draft_is_ai_packaging_used": False,
        "draft_is_ai_shorts": False, "draft_is_ai_translate": False,
        "draft_is_article_video_draft": False, "draft_is_cloud_temp_draft": False,
        "draft_is_from_deeplink": "false", "draft_is_infinite_canvas_draft": False,
        "draft_is_invisible": False, "draft_is_pippit_draft": False,
        "draft_is_web_article_video": False, "draft_materials": [],
        "draft_materials_copied_info": [], "draft_name": draft_name,
        "draft_need_rename_folder": False, "draft_new_version": "",
        "draft_removable_storage_device": "", "draft_root_path": root_path,
        "draft_segment_extra_info": [],
        "draft_timeline_materials_size_": draft_json_path.stat().st_size,
        "draft_type": "", "draft_web_article_video_enter_from": "",
        "pippit_avatar_url": "", "pippit_extra_info": "", "pippit_id": "",
        "pippit_user_name": "", "tm_draft_cloud_completed": "",
        "tm_draft_cloud_entry_id": -1, "tm_draft_cloud_modified": 0,
        "tm_draft_cloud_parent_entry_id": -1, "tm_draft_cloud_space_id": -1,
        "tm_draft_cloud_user_id": -1, "tm_draft_create": now_us,
        "tm_draft_modified": now_us, "tm_draft_removed": 0,
        "tm_duration": total_duration_ms * 1000,
    }
    meta_path = draft_dir / "draft_meta_info.json"
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, separators=(",", ":"))
    print(f"✓ draft_meta_info.json → {meta_path}")

    # ---- 封面：拿第一镜首帧 ----
    cover = draft_dir / "draft_cover.jpg"
    first_frame = ep / shots[0]["folder"] / "首帧.jpg"
    if first_frame.exists():
        shutil.copyfile(first_frame, cover)
        print(f"✓ draft_cover.jpg → {cover}")

    if missing_videos:
        print(f"⚠️ 还没有视频的镜头：{', '.join(missing_videos)}（剪映里会显示缺失）")

    # 清掉旧版（5.x 风格）产物，避免和原生草稿混淆
    for old in ("draft_content.json", "meta_info.json"):
        p = draft_dir / old
        if p.exists():
            p.unlink()

    # ========== 写 ffmpeg 兜底合成脚本 ==========
    # ⚠️ 只取 镜头视频.mp4 的画面，绝不取它自带的音轨——
    #    GenerateVideo 会自己编一段不相关的语音，成片声音全部来自 配音.wav；
    #    没台词的镜头补一段静音，保证拼接的时长对齐。
    n = len(shots)
    in_args = []
    in_idx = 0
    norm_parts = []
    concat_labels = []
    for i, s in enumerate(shots):
        d = s["duration"]
        in_args.append(f'-i "../{s["folder"]}/镜头视频.mp4"')
        v_idx = in_idx
        in_idx += 1
        norm_parts.append(
            f"[{v_idx}:v]scale=1920:1080:force_original_aspect_ratio=decrease,"
            f"pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,"
            f"trim=duration={d:.2f},setpts=PTS-STARTPTS[v{i}]"
        )
        if (ep / s["folder"] / "配音.wav").exists():
            in_args.append(f'-i "../{s["folder"]}/配音.wav"')
            a_idx = in_idx
            in_idx += 1
            norm_parts.append(
                f"[{a_idx}:a]aresample=48000,apad,atrim=duration={d:.2f},"
                f"asetpts=PTS-STARTPTS[a{i}]"
            )
        else:
            norm_parts.append(
                f"anullsrc=r=48000:cl=stereo,atrim=duration={d:.2f},asetpts=PTS-STARTPTS[a{i}]"
            )
        concat_labels.append(f"[v{i}][a{i}]")
    norm_parts.append("".join(concat_labels) + f"concat=n={n}:v=1:a=1[cv][a]")
    inputs = " \\\n  ".join(in_args)
    streams = ";\\\n    ".join(norm_parts)

    # ---- 烧录字幕的 drawtext 滤镜链 ----
    # 剪映里字幕是独立文本轨；ffmpeg 兜底没有文本轨，只能烧进画面。
    # 链式结构：concat 出 [cv] → 逐条 drawtext 串起来 → 最终 [vout]
    # 每条字幕用 enable='between(t,开始,结束)' 控制显示时段。
    FONT = "/System/Library/Fonts/Hiragino Sans GB.ttc"

    def dt(text, color, size, borderw, bordercolor, margin_bottom, t0, t1, src):
        return (f"{src}drawtext=fontfile='{FONT}':text='{text}':"
                f"fontcolor=0x{color}:fontsize={size}:"
                f"borderw={borderw}:bordercolor=0x{bordercolor}:"
                f"x=(w-text_w)/2:y=h-{margin_bottom}-text_h:"
                f"enable='between(t,{t0:.2f},{t1:.2f})'")

    drawtext_parts = []
    cur = "[cv]"
    idx = 0
    for s in text_segments:
        role = next((sh["role"] for sh in shots if sh["id"] == s["material_id"].replace("text_", "")), "")
        c = support_color(role) or {}
        ss = subtitle_style(role) or {}
        name = ss.get("名字") or role
        color = (c.get("字幕代码") or "#FFFFFF").lstrip("#")
        # text_segments 的 content 已经是「名字：原文」，直接用
        content = s["content"]
        t0 = s["target_timerange"]["start"] / 1000
        t1 = (s["target_timerange"]["start"] + s["target_timerange"]["duration"]) / 1000
        nxt = f"[vt{idx}]"
        drawtext_parts.append(dt(
            content, color, ss.get("字号", 40) or 40,
            ss.get("描边宽度", 2) or 2, "000000",
            ss.get("距底距离", 80) or 80, t0, t1, cur) + nxt)
        cur = nxt
        idx += 1

    # 片尾卡
    for ec in endcard_segments:
        ec_style = ec["style"]
        t0 = ec["target_timerange"]["start"] / 1000
        t1 = (ec["target_timerange"]["start"] + ec["target_timerange"]["duration"]) / 1000
        nxt = f"[vt_ec{idx}]"
        drawtext_parts.append(dt(
            ec["content"], ec_style["color"].lstrip("#"), ec_style["font_size"],
            ec_style["outline_width"], ec_style["outline_color"].lstrip("#"),
            ec_style["margin_bottom"], t0, t1, cur) + nxt)
        cur = nxt
        idx += 1

    if drawtext_parts:
        # 每段自带输出标签（[vt0]、[vt1]…），末段即最终视频输出
        drawtext_chain = ";\\\n    ".join(drawtext_parts)
        final_v = cur
    else:
        drawtext_chain = ""
        final_v = "[cv]"
    # 滤镜链末尾不能有多余的分号或空标签，否则 ffmpeg 报 "No such filter"
    filter_body = streams
    if drawtext_chain:
        filter_body += ";\\\n    " + drawtext_chain

    ffmpeg_script = f'''#!/bin/bash
# ============================================================
# 《红楼梦》兜底合成脚本（不依赖剪映，直接 ffmpeg 合成）
# 运行方式：cd episodes_output/红楼梦/剪映草稿 && bash 合成.sh
# 输出：同目录下的 红楼梦-最终成片.mp4
# ============================================================

cd "$(dirname "$0")"
OUTPUT="红楼梦-最终成片.mp4"

# 把 {n} 个镜头视频按顺序拼接：
#   画面 = 镜头视频.mp4（不含它自带的音轨）
#   声音 = 配音.wav（没台词的镜头补静音）
# 再把字幕和片尾卡烧进画面
ffmpeg -y \\
  {inputs} \\
  -filter_complex "\\
    {filter_body}\\
  " \\
  -map "{final_v}" -map "[a]" \\
  -c:v libx264 -preset fast -crf 18 \\
  -c:a aac -b:a 192k \\
  -movflags +faststart \\
  "$OUTPUT"

if [ $? -eq 0 ]; then
  echo ""
  echo "✓ 合成完成！输出文件：$OUTPUT"
  echo "  格式：H.264 MP4（QuickTime/iPhone/微信直接能打开）"
else
  echo "❌ 合成失败，检查每个镜头文件夹里是否有 镜头视频.mp4"
  echo "   需要的目录：{', '.join(s['folder'] for s in shots)}"
fi
'''
    ffmpeg_path = draft_dir / "合成.sh"
    with open(ffmpeg_path, "w", encoding="utf-8") as f:
        f.write(ffmpeg_script)
    ffmpeg_path.chmod(0o755)
    print(f"✓ 合成.sh → {ffmpeg_path}")
    
    # ========== 写 README ==========
    n_videos = len(shots)
    n_texts = len(text_segments)
    color_rows = "\n".join(
        f"| {s['material_id'].replace('text_', '')} | "
        f"{next((sh['role'] for sh in shots if sh['id'] == s['material_id'].replace('text_', '')), '')} | "
        f"{next((sh.get('mode', '') for sh in shots if sh['id'] == s['material_id'].replace('text_', '')), '')} | "
        f"{s['style']['font_family']} | {s['style']['color']} | {s['content']} |"
        for s in text_segments
    )
    # ---- 片尾卡字幕的说明段 ----
    if endcard_segments:
        ec = endcard_segments[0]
        ec_style = ec["style"]
        endcard_note = (
            f"- **1 条片尾卡字幕**（{ec['content']}，独立轨道 track_endcard）"
        )
        endcard_section = f"""
## ⭐ 片尾卡字幕「{ec['content']}」

- **在哪个镜头**：{(ep_cfg.get('片尾字幕') or {}).get('镜头', '最后一镜')}
- **在哪条轨道**：`track_endcard`（独立轨道，不跟角色对白字幕混在一起）
- **时间**：{(ec['target_timerange']['start']/1000):.2f}s 起，
  持续 {(ec['target_timerange']['duration']/1000):.2f}s（镜头内淡入 0.3s、淡出 0.3s）
- **样式**：{ec_style['font_family']} · {ec_style['font_size']}px ·
  {ec_style['color']} · 描边 {ec_style['outline_width']}px {ec_style['outline_color']}

> 它不是任何角色的台词，所以**不带「角色名：」前缀**，
> 也不跟角色的应援色走——用的是节目级的统一样式。
> 样式权威来源：`config/应援色.yaml` 的「片尾字幕规范」段
> 文字与镜头号来源：`config/剧集/{ep.name}.yaml` 的「片尾字幕」段

"""
    else:
        endcard_note = ""
        endcard_section = ""

    readme = f'''# 《红楼梦》剪映草稿 · 导入说明

## 怎么进剪映（Mac 版不支持导入 JSON）

剪映 Mac 版没有「导入 JSON」这个入口。草稿是放在剪映的草稿目录里、由剪映自己扫出来的。
一条命令搞定（先退出剪映再运行，否则列表会被剪映写回旧内容）：

```bash
python3 pipeline/jianying_install.py --episode episodes_output/{ep.name}
```

脚本做三件事：
1. 把 `draft_info.json` / `draft_meta_info.json` / `draft_cover.jpg`
   复制到 `~/Movies/JianyingPro/User Data/Projects/com.lveditor.draft/打标室的日常·{ep.name}/`
2. 在 `root_meta_info.json` 里登记这条草稿（改前自动备份 `root_meta_info.json.bak`）
3. 打开剪映，草稿列表里就能看到「打标室的日常·{ep.name}」

> 手动做也行：把本目录连同 `draft_info.json` 一起复制进草稿目录即可，
> 但 `root_meta_info.json` 不登记的话剪映列表不一定能看见。

## 草稿内容

- **{n_videos} 个视频轨道片段**（各镜头的 镜头视频.mp4）
- **{n_videos} 个音频轨道片段**（各镜头的 配音.wav）
- **{n_texts} 条字幕**（有台词的镜头，居中底部，带黑描边）
- **{max(0, n_videos - 1)} 个转场**（镜头之间的淡入淡出）
{endcard_note}

总时长 **{total_duration_ms / 1000:.2f} 秒**
（按各镜头真实配音时长的比例分配，保证成片长度 = 目标时长）

## ⭐ 字幕 = 角色名 + 专属字体 + 应援色

每条字幕长这样：**鲸鱼：等一下儿——一、贾史王薛四大家族，贼复杂！**

- **名字前缀**：用观众熟悉的外号（鲸鱼/月亮/豆包/天平/章鱼）——**这个前缀就是"谁在说话"**
- **冒号后面**：该角色本镜的配音原文，一个字不差
- **字体**：每个角色一套专属字体，看一眼字体就知道谁在说话
- **颜色**：该角色的应援色（相当于偶像的应援色）

| 镜头 | 角色 | 发声方式 | 字体 | 字幕色 | 字幕（= 配音原文） |
|---|---|---|---|---|---|
{color_rows}

> 字体/名字权威来源：`config/角色/*.yaml` 的「字幕」段
> 颜色权威来源：`config/角色/*.yaml` 的「应援色」段
> 节目级规范（对齐/位置/底色）：`config/应援色.yaml` 的「字幕规范」段
{endcard_section}
## 兜底方案（剪映导入失败时）

直接运行 ffmpeg 合成脚本：
```bash
cd 剪映草稿/
bash 合成.sh
```
输出：红楼梦-最终成片.mp4（QuickTime/iPhone/微信直接能打开）

## ⚠️ 前提条件

每个镜头文件夹里必须有：
- `镜头视频.mp4`（Trae 内置 GenerateVideo 从首帧生成的镜头视频）
- `配音.wav`（edge-tts 生成的配音）

如果视频还没生成，可以先导入剪映看时间线和字幕是否正确。
'''
    readme_path = draft_dir / "导入说明.md"
    with open(readme_path, "w", encoding="utf-8") as f:
        f.write(readme)
    print(f"✓ 导入说明.md → {readme_path}")
    
    # ========== 完成 ==========
    print(f"\n🎉 剪映草稿已生成：{draft_dir}/")
    print(f"   里面包含：")
    print(f"   - draft_info.json（剪映 12 原生时间线）")
    print(f"   - draft_meta_info.json（草稿元信息）")
    print(f"   - draft_cover.jpg（封面）")
    print(f"   - 合成.sh（ffmpeg兜底）")
    print(f"   - 导入说明.md")
    print(f"\n👉 进剪映：先退出剪映，再跑")
    print(f"   python3 pipeline/jianying_install.py --episode episodes_output/{ep.name}")
    print(f"\n📌 每个镜头的时长（秒）：")
    total = 0
    for s in shots:
        total += s["duration"]
        print(f"   {s['id']}: {s['duration']}s + 台词={s['text'][:20]}...")
    print(f"   总时长: {total}s")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--episode", required=True, help="产物目录，比如 episodes_output/红楼梦")
    args = parser.parse_args()
    build_jianying_draft(args.episode)
