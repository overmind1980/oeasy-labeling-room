#!/usr/bin/env python3
# ============================================================
# 剪映草稿生成器 · 给定一集的产物目录，生成可直接导入剪映的草稿
# 
# 用法：
#   python pipeline/jianying_generator.py --episode episodes_output/红楼梦
# 
# 输出：
#   episodes_output/红楼梦/剪映草稿/
#     ├── draft_content.json      ← 剪映主时间线文件
#     ├── meta_info.json          ← 草稿元信息
#     └── 合成.sh                 ← ffmpeg兜底合成脚本
# 
# 剪映Mac版草稿路径：~/Movies/JianyingPro/User Data/Projects/com.lveditor.draft/
# 把整个「剪映草稿」文件夹复制过去就行
# ============================================================

import json
import os
import re
import argparse
import sys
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


def build_jianying_draft(episode_dir: str):
    ep = Path(episode_dir)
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

    # ========== 组装 draft_content.json ==========
    # 剪映的JSON结构参考开源项目 jianying-draft-format
    draft = {
        "canvas_config": {
            "width": 1920,
            "height": 1080,
            "ratio": "16:9"
        },
        "fps": 24,
        "duration": total_duration_ms,
        # 素材列表
        "materials": {
            "videos": [{"id": f"video_{s['id']}", "path": f"../{s['folder']}/镜头视频.mp4"} for s in shots],
            "audios": [{"id": f"audio_{s['id']}", "path": f"../{s['folder']}/配音.wav"} for s in shots],
            "texts": [{"id": f"text_{s['id']}", "content": s["text"]} for s in shots if s["text"]]
            + ([{"id": "text_endcard", "content": (ep_cfg.get("片尾字幕") or {}).get("文字", "")}]
               if endcard_segments else [])
        },
        # 轨道列表
        "tracks": [
            {
                "id": "track_video",
                "type": "video",
                "attribute": "normal",
                "segments": video_segments
            },
            {
                "id": "track_audio",
                "type": "audio",
                "attribute": "normal",
                "segments": audio_segments
            },
            {
                "id": "track_text",
                "type": "text",
                "attribute": "normal",
                "segments": text_segments
            }
        ] + ([
            {
                # ⭐ 片尾卡字幕单独一条轨道——「请看下集」不是角色台词，
                #    独立出来才能在剪映里单独调位置、时长、开关
                "id": "track_endcard",
                "type": "text",
                "attribute": "normal",
                "segments": endcard_segments
            }
        ] if endcard_segments else []),
        # 转场（每个镜头之间加淡入淡出）
        "transitions": [
            {
                "type": "fade",
                "duration": 300,
                "position": sum(int(s["duration"]*1000) for s in shots[:i+1])
            }
            for i in range(len(shots)-1)
        ]
    }
    
    # ========== 写 draft_content.json ==========
    draft_json_path = draft_dir / "draft_content.json"
    with open(draft_json_path, "w", encoding="utf-8") as f:
        json.dump(draft, f, ensure_ascii=False, indent=2)
    print(f"✓ draft_content.json → {draft_json_path}")
    
    # ========== 写 meta_info.json ==========
    meta_info = {
        "draft_id": "hongloumeng_episode_1",
        "draft_name": "红楼梦·五人打标",
        "create_time": "2026-12-16T20:00:00Z",
        "update_time": "2026-12-16T20:00:00Z",
        "width": 1920,
        "height": 1080,
        "fps": 24,
        "duration_ms": total_duration_ms
    }
    meta_path = draft_dir / "meta_info.json"
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta_info, f, ensure_ascii=False, indent=2)
    print(f"✓ meta_info.json → {meta_path}")
    
    # ========== 写 ffmpeg 兜底合成脚本 ==========
    n = len(shots)
    inputs = " \\\n  ".join(f'-i "../{s["folder"]}/镜头视频.mp4"' for s in shots)
    streams = "".join(f"[{i}:v][{i}:a]" for i in range(n))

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
        drawtext_chain = ";\\\n    ".join(drawtext_parts) + ";"
        final_v = cur
    else:
        drawtext_chain = ""
        final_v = "[cv]"

    ffmpeg_script = f'''#!/bin/bash
# ============================================================
# 《红楼梦》兜底合成脚本（不依赖剪映，直接 ffmpeg 合成）
# 运行方式：cd episodes_output/红楼梦/剪映草稿 && bash 合成.sh
# 输出：同目录下的 红楼梦-最终成片.mp4
# ============================================================

cd "$(dirname "$0")"
OUTPUT="红楼梦-最终成片.mp4"

# 把 {n} 个镜头视频按顺序拼接（每个镜头都有配音轨），
# 再把字幕和片尾卡烧进画面
ffmpeg -y \\
  {inputs} \\
  -filter_complex "\\
    {streams}concat=n={n}:v=1:a=1[cv][a];\\
    {drawtext_chain}\\
    {final_v}[a]\\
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

## 导入剪映Mac版

1. 打开剪映Mac版
2. 菜单 →「文件」→「导入草稿」→ 选择这个文件夹里的 draft_content.json
3. 或者直接把整个文件夹复制到：
   `~/Movies/JianyingPro/User Data/Projects/com.lveditor.draft/`
4. 重新打开剪映就能看到草稿了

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
    print(f"   - draft_content.json（剪映时间线）")
    print(f"   - meta_info.json（草稿元信息）")
    print(f"   - 合成.sh（ffmpeg兜底）")
    print(f"   - 导入说明.md")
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
