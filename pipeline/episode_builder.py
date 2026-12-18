#!/usr/bin/env python3
# ============================================================
# 单集构建器 · 一个 YAML → 一整集产物
#
# 输入：config/剧集/{题目}.yaml   （本集唯一配置文件）
# 输出：episodes_output/{题目}/
#         ├── 剧本/{题目}剧本.md      （人读剧本）
#         ├── 剧本/台词本.txt          （喂 TTS）
#         ├── 剧本/语音生成任务清单.yaml
#         ├── 剧本/图像生成任务清单.yaml
#         ├── 剧本/视频生成任务清单.yaml
#         ├── 分镜头脚本.md             （人读分镜）
#         └── 镜头N/首帧.txt + 尾帧.txt （喂图像模型）
#
# 用法：
#   python3 pipeline/episode_builder.py --topic 红楼梦
#
# 耗时 <1 秒，0 LLM token 消耗（台词是 YAML 里写好的）
# ============================================================

import argparse
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.roles import (  # noqa: E402
    default_emotion, emotion_cfg, load_roles, subtitle_style, support_color, voice_cfg,
)
from pipeline.emotion_infer import emotion_for_shot  # noqa: E402

EPISODES_DIR = ROOT / "config" / "剧集"
OUTPUT_ROOT = ROOT / "episodes_output"
SHOTS_CFG = ROOT / "config" / "镜头规则.yaml"

# 角色标识 → 台词本代号（台词本里直接用中文标识）
ROLE_CODE = {
    "深度求索": "深度求索",
    "月之暗面": "月之暗面",
    "豆包": "豆包",
    "智谱清言": "智谱清言",
    "MiniMax": "MiniMax",
}

# 角色标识 → 中文名
ROLE_CN = {
    "深度求索": "深度求索",
    "月之暗面": "月之暗面",
    "豆包": "豆包",
    "智谱清言": "智谱清言",
    "MiniMax": "MiniMax",
}


def load_shots_cfg() -> dict:
    return yaml.safe_load(SHOTS_CFG.read_text(encoding="utf-8"))


def load_episode(topic: str) -> dict:
    path = EPISODES_DIR / f"{topic}.yaml"
    if not path.exists():
        raise SystemExit(
            f"❌ 找不到单集配置：{path}\n"
            f"   每集一个 YAML。复制 config/剧集/_模板.yaml 改题目即可。"
        )
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def ordered_seats(cfg: dict) -> list:
    return sorted(cfg["座位"], key=lambda s: s["序号"])


def screen_order(cfg: dict) -> list:
    """正面镜头的画面顺序（从左到右）= 背镜头座次的镜像"""
    return list(reversed(ordered_seats(cfg)))


def resolve_hook(cfg: dict, shot: dict) -> dict:
    """本镜头的挂接配置：episode 优先，景别默认兜底"""
    hook = shot.get("挂接")
    if hook is None:
        hook = cfg["景别"].get(shot.get("景别", "特写"), {}).get(
            "挂接配置", {"画面左挂接": 0, "画面右挂接": 0}
        )
    if isinstance(hook, str):
        for combo in cfg.get("挂接组合", []):
            if combo["名称"] == hook:
                hook = combo
                break
    return {
        "画面左挂接": int(hook.get("画面左挂接", 0)),
        "画面右挂接": int(hook.get("画面右挂接", 0)),
        "挂接说明": shot.get("挂接说明", ""),
    }


def neighbors_in_front_view(cfg: dict, char_id: str, left_n: int, right_n: int):
    order = screen_order(cfg)
    ids = [s["角色"] for s in order]
    if char_id not in ids:
        return [], []
    i = ids.index(char_id)
    left = ids[max(0, i - left_n):i] if left_n > 0 else []
    right = ids[i + 1:i + 1 + right_n] if right_n > 0 else []
    return left, right


def hook_desc(cfg: dict, shot: dict) -> str:
    """这个镜头的邻座挂接描述（人读）"""
    if shot.get("拍摄方向", "正面") == "背镜头":
        return "五人全部入画"
    char_id = shot.get("说话人")
    if not char_id:
        return "无"
    hook = resolve_hook(cfg, shot)
    left, right = neighbors_in_front_view(
        cfg, char_id, hook["画面左挂接"], hook["画面右挂接"]
    )
    cn = {c: ROLE_CN.get(c, c) for c in cfg.get("角色简写", {})}
    parts = []
    if left:
        parts.append("画面左挂 " + "、".join(cn[c] for c in left))
    if right:
        parts.append("画面右挂 " + "、".join(cn[c] for c in right))
    if not parts:
        return "独角戏（只有主角入画）"
    return "；".join(parts)


def voice_tag(ident: str) -> str:
    """
    说话人的语气标签（口音 + 口癖）。

    读剧本的人（配音演员 / TTS 提示 / Agent）一眼就该知道这话该怎么念：
    什么口音、拿哪几个口头禅、往哪个方向说。
    """
    roles = load_roles()
    r = roles.get(ident)
    if not r:
        return ""
    sp = r.get("说话") or {}
    parts = []

    # 口音：角色 YAML 里可能带「东北味」「川渝味」这类方言子段
    #
    # ⚠️ 2026-12-18 重要澄清（之前这里写错了）：
    #   「TTS 不是西南腔」这个说法只对 edge-tts 成立。
    #   edge-tts 的中文方言【只有东北话和陕西话】，确实没有四川话，
    #   所以用 edge-tts 念「巴适得板」只是念四川【词】、念的仍是普通话【发音】。
    #   但火山豆包语音【有真川渝话音色】（重庆小伙 BV019 / 四川甜妹儿 BV221 /
    #   重庆幺妹儿 BV423 / 方言灿灿 BV704 + language=zh_chengdu）。
    #   → 用火山 provider 时，「川渝味」段是可以正常生效的。
    for key in ("东北味", "川渝味", "四川味", "粤味", "台湾味"):
        sub = sp.get(key)
        if not isinstance(sub, dict):
            continue
        words = list((sub.get("常用词") or {}).keys())[:5]
        tag = f"{key.replace('味', '口音')}"
        if words:
            tag += f"（{'、'.join(words)}）"
        parts.append(tag)
        break

    # 口癖
    habits = sp.get("口癖") or []
    if habits:
        parts.append("口癖：" + "、".join(f"「{h}」" for h in habits[:3]))

    # 音色提示
    vf = r.get("配音") or {}
    if vf.get("音色名称"):
        parts.append(f"音色：{vf['音色名称']}")

    return "　|　".join(parts)


def build_script_md(ep: dict, cfg: dict, topic: str) -> str:
    """人读剧本"""
    meta = ep.get("基本信息", {})
    lines = [
        f"# 《{topic}》· 五人打标 · 剧本",
        "",
        f"> 集号：{meta.get('集号', '')}　|　场景：{meta.get('场景', '打标室主场景')}",
        f"> 目标时长：{meta.get('目标时长', '')} 秒　|　镜头数：{len(ep['镜头'])}",
        "",
        "---",
        "",
    ]
    for shot in ep["镜头"]:
        lines.append(f"## 镜头{shot['序号']} · {shot['人物']} · {shot['景别']}")
        lines.append("")
        lines.append(f"- **机位**：{shot.get('机位', '（按景别自动推断）')}"
                     f"　|　**运镜**：{shot.get('镜头运动', '固定')}"
                     f"　|　**节奏**：{shot.get('节奏档位', '—')}")
        lines.append(f"- **挂接**：{hook_desc(cfg, shot)}")
        lines.append(f"- **视角**：{shot.get('视角说明', '')}")
        if shot.get("站姿"):
            lines.append(f"- **站姿**：{shot.get('站姿说明', '站着')}")
        # 说话人的语气标签（口音/口癖），让人读剧本时就知道这话该怎么念
        if shot.get("说话人"):
            tag = voice_tag(shot["说话人"])
            if tag:
                lines.append(f"- **语气**：{tag}")
        lines.append("")
        if shot.get("说话人"):
            sp = shot["说话人"]
            sub = subtitle_style(sp)
            vf = voice_cfg(sp)
            emo_name, emo_reason = emotion_for_shot(shot)
            emo = emotion_cfg(emo_name)
            who = ROLE_CN.get(sp, sp)
            if shot.get("说话人说明"):
                who += f"（{shot['说话人说明']}）"
            lines.append(f"**{who}**：")
            lines.append("")
            lines.append(f"> {shot['台词']}")
            lines.append("")
            lines.append(f"- 字幕显示为：**{sub.get('名字', sp)}：{shot['台词']}**")
            lines.append(f"- 配音：{vf.get('音色名称', '')}（{vf.get('音色', '')}，"
                         f"语速 {vf.get('语速', '')}，音调 {vf.get('音调', '')}）")
            lines.append(f"- **情绪**：{emo_name}（{emo.get('说明', '')}）——"
                         f"表情：{emo.get('表情', '')}")
            lines.append(f"  （{emo_reason}）")
            lines.append("")
        else:
            lines.append("（无台词，纯画面）")
            lines.append("")
        lines.append(f"- 首帧动作：{shot.get('动作_首帧', '').replace('{题目}', topic)}")
        lines.append(f"- 尾帧动作：{shot.get('动作_尾帧', '').replace('{题目}', topic)}")
        lines.append("")
        lines.append("---")
        lines.append("")
    return "\n".join(lines)


def build_lines_txt(ep: dict) -> str:
    """台词本（喂 TTS）"""
    out = [
        "# ============================================================",
        "# 台词本 · 纯台词（pipeline/tts_generator.py 按这个格式解析）",
        "# 格式：镜头号 | 角色标识 | 台词（角色标识＝中文名，如 深度求索）",
        "# ============================================================",
        "",
    ]
    for shot in ep["镜头"]:
        code = ROLE_CODE.get(shot.get("说话人"), "无")
        text = (shot.get("台词") or "").strip()
        out.append(f"镜头{shot['序号']} | {code} | {text}")
    out.append("")
    return "\n".join(out)


def build_emotion_txt(ep: dict) -> str:
    """
    情绪本（喂 TTS）——镜头号 | 角色标识 | 情绪

    为什么单独一个文件而不是塞进台词本：
    台词本是「逐字原文」，字幕/配音/审核都靠它对齐，动不得；
    情绪是「怎么念」，独立成表，TTS 按它调参。

    情绪来源（优先级）：
      1. 集 YAML 显式写的「情绪」——人说了算
      2. 自动推断（台词 + 角色性格 + 镜头节奏）——见 pipeline/emotion_infer.py
    """
    out = [
        "# ============================================================",
        "# 情绪本 · 每个镜头用什么情绪念（pipeline/tts_generator.py 按这个格式解析）",
        "# 格式：镜头号 | 角色标识 | 情绪（情绪名见 config/情绪.yaml）",
        "# ============================================================",
        "",
    ]
    for shot in ep["镜头"]:
        role = shot.get("说话人")
        if not role:
            continue
        emo, _ = emotion_for_shot(shot)
        out.append(f"镜头{shot['序号']} | {role} | {emo}")
    out.append("")
    return "\n".join(out)


def build_storyboard_md(ep: dict, cfg: dict, topic: str) -> str:
    """人读分镜头脚本"""
    meta = ep.get("基本信息", {})
    out = [
        f"# 《{topic}》· 分镜头脚本",
        "",
        f"> 镜头数：{len(ep['镜头'])}　|　目标时长：{meta.get('目标时长', '')} 秒",
        "",
        "## 空间设定（全片通用）",
        "",
    ]
    rules = cfg["空间铁律"]
    out += [
        f"- **座椅**：{rules['座椅']['类型']}，共 {rules['座椅']['数量']} 把",
        f"- **数量约束**：{rules['座椅']['数量约束']}",
        f"- **间距**：{rules['座椅']['间距']}",
        f"- **朝向**：{rules['朝向']['基准朝向']}",
        f"- **扭头规则**：{rules['朝向']['扭头规则']}",
        "",
        "## 座次表（背镜头从左到右）",
        "",
        "| 序号 | 角色 | 背镜头位置 | 正面镜头位置 | 身后背景 | 凳子颜色 |",
        "|---|---|---|---|---|---|",
    ]
    for s in ordered_seats(cfg):
        out.append(
            f"| {s['序号']} | {ROLE_CN.get(s['角色'], s['角色'])} | {s['背镜头位置']} "
            f"| {s['正面镜头位置']} | {s['身后背景']} | {s['凳子颜色']} |"
        )

    # ---- 应援色 ----
    out += ["", "## 应援色（谁的凳子、谁的字幕）", "",
            "| 角色 | 主色 | 凳子 | 字幕色 | 特效色 |", "|---|---|---|---|---|"]
    for ident in ("深度求索", "月之暗面", "豆包", "智谱清言", "MiniMax"):
        c = support_color(ident)
        if not c:
            continue
        out.append(
            f"| {ROLE_CN.get(ident, ident)} | {c.get('主色', '')} | {c.get('凳子颜色', '')} "
            f"| {c.get('字幕颜色', '')}（{c.get('字幕代码', '')}） "
            f"| {c.get('特效颜色', '')} |"
        )

    out += ["", "---", "", "## 镜头清单", ""]

    # ---- 对白表：谁说的、说了什么、用什么音色 ----
    out += ["### 对白表（本集全部配音）", "",
            "| 镜头 | 说话人 | 字幕显示名 | 音色 | 发声方式 | 台词原文 |",
            "|---|---|---|---|---|---|"]
    for shot in ep["镜头"]:
        sp = shot.get("说话人")
        line = (shot.get("台词") or "").strip()
        if not sp or not line:
            continue
        sub = subtitle_style(sp)
        vf = voice_cfg(sp)
        if shot.get("拍摄方向", "正面") == "背镜头":
            mode = "画外音"
        else:
            mode = shot.get("说话人说明") or "本人开口"
        out.append(
            f"| {shot['序号']} | {ROLE_CN.get(sp, sp)} "
            f"| {sub.get('名字', sp)} "
            f"| {vf.get('音色名称', '')}（{vf.get('音色', '')}） "
            f"| {mode} | {line} |"
        )
    out.append("")


    # ---- 节奏编排 ----
    rhythm = ep.get("节奏")
    if rhythm:
        out += ["### 节奏编排（起伏落伏）", ""]
        out.append(f"- **曲线**：{rhythm.get('曲线', '')}")
        if rhythm.get("设计意图"):
            out.append(f"- **设计意图**：{rhythm['设计意图'].strip()}")
        out.append("")
        out.append("| 镜头 | 人物 | 机位 | 运镜 | 节奏档位 |")
        out.append("|---|---|---|---|---|")
        for shot in ep["镜头"]:
            out.append(
                f"| {shot['序号']} | {shot['人物']} | {shot.get('机位', '自动')} "
                f"| {shot.get('镜头运动', '固定')} | {shot.get('节奏档位', '—')} |"
            )
        out += ["", "---", ""]

    for shot in ep["镜头"]:
        out += [
            f"### 镜头{shot['序号']} · {shot['人物']} · {shot['景别']}",
            "",
            f"- **文件夹**：`{shot['文件夹']}/`",
            f"- **机位**：{shot.get('机位', '（按景别自动推断）')} — {shot.get('视角说明', '')}",
            f"- **拍摄方向**：{shot.get('拍摄方向', '正面')}",
            f"- **运镜**：{shot.get('镜头运动', '固定')}",
            f"- **节奏档位**：{shot.get('节奏档位', '—')}",
            f"- **挂接**：{hook_desc(cfg, shot)}"
            + (f"（{shot['挂接说明']}）" if shot.get("挂接说明") else ""),
            f"- **动作**：{shot.get('动作_首帧', '').replace('{题目}', topic)} → "
            f"{shot.get('动作_尾帧', '').replace('{题目}', topic)}",
        ]
        if shot.get("特效_尾帧") and shot["特效_尾帧"] != "无":
            out.append(f"- **特效**：{shot['特效_尾帧']}")
        if shot.get("说话人"):
            sp = shot["说话人"]
            sub = subtitle_style(sp)
            vf = voice_cfg(sp)
            who = ROLE_CN.get(sp, sp)
            if shot.get("说话人说明"):
                who += f"（{shot['说话人说明']}）"
            out.append(f"- **说话人**：{who}")
            out.append(f"- **字幕显示为**：{sub.get('名字', sp)}：{shot['台词']}")
            out.append(f"- **配音音色**：{vf.get('音色名称', '')}"
                       f"（{vf.get('音色', '')}，语速 {vf.get('语速', '')}）")
            out.append(f"- **台词原文**：「{shot['台词']}」")
        else:
            out.append("- **说话人**：无（本镜头无配音）")
        out += [
            f"- **首尾帧**：`{shot['文件夹']}/首帧.txt` · `{shot['文件夹']}/尾帧.txt`",
            "",
        ]
    return "\n".join(out)


def build_voice_tasks(ep: dict) -> str:
    """语音生成任务清单（机器读）"""
    tasks = []
    for shot in ep["镜头"]:
        code = ROLE_CODE.get(shot.get("说话人"))
        if not code:
            continue
        c = support_color(code) or {}
        sub = subtitle_style(code)
        vf = voice_cfg(code)
        emo_name, emo_reason = emotion_for_shot(shot)
        emo = emotion_cfg(emo_name)
        tasks.append({
            "镜头": shot["序号"],
            "文件夹": shot["文件夹"],
            "角色标识": code,
            "字幕显示名": sub.get("名字", code),
            "音色名称": vf.get("音色名称", ""),
            "音色": vf.get("音色", ""),
            "语速": vf.get("语速", ""),
            "音调": vf.get("音调", ""),
            "情绪": emo_name,
            "情绪来源": "集配置显式指定" if shot.get("情绪") else "自动推断",
            "情绪依据": emo_reason,
            "情绪说明": emo.get("说明", ""),
            "情绪表情": emo.get("表情", ""),
            "台词": shot.get("台词", ""),
            "输出": f"{shot['文件夹']}/配音.wav",
            "字幕颜色": c.get("字幕颜色", ""),
            "字幕颜色代码": c.get("字幕代码", ""),
            "字幕底色代码": c.get("字幕底色代码", ""),
        })
    return yaml.safe_dump(
        {"引擎": "edge-tts", "音色来源": "config/角色/*.yaml 的配音段",
         "字幕颜色来源": "config/角色/*.yaml 的应援色段",
         "任务": tasks},
        allow_unicode=True, sort_keys=False
    )


def build_image_tasks(ep: dict, topic: str) -> str:
    """
    图像生成任务清单（机器读）

    ⭐ 2026-12-18 实测纠正：GenerateImage 【支持参考图】
       （传 image_paths 后房间布局/角色造型逐像素级复刻参考图）
       所以每个任务都带完整的参考图列表：
         首帧 → 基准场景图 + 本镜入画角色的参考图
         尾帧 → 本镜首帧（最强锚）+ 基准场景图 + 角色参考图
    """
    from pipeline.prompt_engine import ref_paths_for_shot, load_cfg

    cfg = load_cfg()
    base = ROOT / "assets" / "images" / "场景" / "打标室" / "base.png"

    tasks = []
    for shot in ep["镜头"]:
        refs_first = ref_paths_for_shot(cfg, shot, None, is_tail=False)
        refs_tail = ref_paths_for_shot(cfg, shot, None, is_tail=False)
        # 尾帧的第一参考图是【本镜首帧】——它在首帧生成后才存在，
        # 所以这里写成动态引用，Agent 生成尾帧时把它替换成实际路径。
        tail_refs = [_rel(p) for p in refs_tail]
        tail_refs.insert(0, f"{shot['文件夹']}/首帧.jpg  # 生成完首帧后才有")
        tasks.append({
            "镜头": shot["序号"],
            "文件夹": shot["文件夹"],
            "机位": shot.get("机位", ""),
            "节奏档位": shot.get("节奏档位", ""),
            "首帧prompt": f"{shot['文件夹']}/首帧.txt",
            "尾帧prompt": f"{shot['文件夹']}/尾帧.txt",
            "首帧输出": f"{shot['文件夹']}/首帧.jpg",
            "尾帧输出": f"{shot['文件夹']}/尾帧.jpg",
            # ⭐ 参考图列表（相对仓库根目录）
            "首帧参考图": [_rel(p) for p in refs_first],
            "尾帧参考图": tail_refs,
            "参考图入参名": "image_paths",
            "尺寸": "2560x1440",
        })
    return yaml.safe_dump(
        {"引擎": "trae-builtin/GenerateImage",
         "说明": "首帧和尾帧都要生成。参考图让房间布局/角色造型跨镜头锁定；"
                 "尾帧把本镜首帧当第一参考图，这是首尾帧一致性的根本解法",
         "参考图策略": "首帧=基准图+角色图；尾帧=本镜首帧+基准图+角色图",
         "尺寸": "2560x1440", "任务": tasks},
        allow_unicode=True, sort_keys=False
    )


def _rel(p) -> str:
    """转成相对仓库根目录的路径（清单要可读、可跨机器）"""
    try:
        return str(Path(p).resolve().relative_to(ROOT))
    except Exception:
        return str(p)


def build_video_tasks(ep: dict) -> str:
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
         "⚠️自查": "python3 pipeline/video_prompt_guard.py --episode episodes_output/{题目}",
         "音轨": "视频不需要声音——GenerateVideo 自带的音轨一律丢弃；成片声音只来自 各镜头 配音.wav",
         "⚠️去音轨": "视频生成完后跑 python3 pipeline/video_mute.py --episode episodes_output/{题目}",
         "任务": tasks},
        allow_unicode=True, sort_keys=False
    )


def build(topic: str):
    cfg = load_shots_cfg()
    ep = load_episode(topic)

    if not ep.get("镜头"):
        raise SystemExit(f"❌ config/剧集/{topic}.yaml 里没有「镜头」段")

    out_dir = OUTPUT_ROOT / topic
    script_dir = out_dir / "剧本"
    script_dir.mkdir(parents=True, exist_ok=True)

    written = []

    def put(path: Path, content: str):
        path.write_text(content, encoding="utf-8")
        written.append(path)

    put(script_dir / f"{topic}剧本.md", build_script_md(ep, cfg, topic))
    put(script_dir / "台词本.txt", build_lines_txt(ep))
    put(script_dir / "情绪本.txt", build_emotion_txt(ep))
    put(script_dir / "语音生成任务清单.yaml", build_voice_tasks(ep))
    put(script_dir / "图像生成任务清单.yaml", build_image_tasks(ep, topic))
    put(script_dir / "视频生成任务清单.yaml", build_video_tasks(ep))
    put(out_dir / "分镜头脚本.md", build_storyboard_md(ep, cfg, topic))

    # 镜头文件夹
    for shot in ep["镜头"]:
        (out_dir / shot["文件夹"]).mkdir(parents=True, exist_ok=True)

    print(f"✅ 《{topic}》构建完成：{len(written)} 个文件")
    for p in written:
        print(f"   · {p.relative_to(ROOT)}")

    # 顺带生成首尾帧 prompt + 视频提示词
    sys.path.insert(0, str(ROOT))
    from pipeline.prompt_engine import generate_all
    generate_all(str(out_dir), topic)

    # 视频提示词安全自检（防止把台词原文/方言喂进 GenerateVideo）
    from pipeline.video_prompt_guard import check as video_prompt_guard_check
    problems = video_prompt_guard_check(str(out_dir), topic)
    if problems:
        print("\n❌ 视频提示词安全自检未通过：")
        for p in problems:
            print(f"   · {p}")
        raise SystemExit(1)
    print("✅ 视频提示词安全自检通过（视频提示词不含台词/方言）")

    # 角色一致性自检（每个入画角色的不可变特征必须都在 prompt 里）
    from pipeline.character_lock_guard import check as char_lock_check
    lock_problems = char_lock_check(str(out_dir), topic)
    if lock_problems:
        print("\n❌ 角色一致性自检未通过：")
        for p in lock_problems:
            print(f"   · {p}")
        raise SystemExit(1)
    print("✅ 角色一致性自检通过（不可变特征齐全，颜色已写死）")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--topic", required=True, help="题目，比如 红楼梦")
    args = p.parse_args()
    print(f"正在构建《{args.topic}》...\n")
    build(args.topic)
