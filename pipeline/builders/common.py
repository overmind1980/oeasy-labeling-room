#!/usr/bin/env python3
# ============================================================
# 构建器公共层 · 所有子构建器共用的路径、读取、规则
#
# 每个子构建器（剧本/台词本/语音清单/图像清单/视频清单/分镜头）
# 都从这里取路径和规则，保证 6 个程序产出的口径完全一致。
#
# 总调用：pipeline/episode_builder.py
# ============================================================

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.roles import (  # noqa: E402
    load_roles, subtitle_style, support_color, voice_cfg,
)

# ---- 路径 ----
EPISODES_DIR = ROOT / "config" / "剧集"      # 单集配置（一集一个 YAML）
OUTPUT_ROOT = ROOT / "episodes_output"      # 所有集的产物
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
ROLE_CN = dict(ROLE_CODE)


# ---- 读取 ----

def load_shots_cfg() -> dict:
    """全局空间规则库（config/镜头规则.yaml）"""
    return yaml.safe_load(SHOTS_CFG.read_text(encoding="utf-8"))


def load_episode(topic: str) -> dict:
    """单集配置（config/剧集/{题目}.yaml）"""
    path = EPISODES_DIR / f"{topic}.yaml"
    if not path.exists():
        raise SystemExit(
            f"❌ 找不到单集配置：{path}\n"
            f"   每集一个 YAML。复制 config/剧集/_模板.yaml 改题目即可。"
        )
    ep = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not ep.get("镜头"):
        raise SystemExit(f"❌ config/剧集/{topic}.yaml 里没有「镜头」段")
    return ep


# ---- 输出路径 ----

def out_dir(topic: str) -> Path:
    return OUTPUT_ROOT / topic


def script_dir(topic: str) -> Path:
    d = out_dir(topic) / "剧本"
    d.mkdir(parents=True, exist_ok=True)
    return d


def write(path: Path, content: str) -> Path:
    """写文件并返回路径（调用方自己收集，用于打印产出清单）"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


# ---- 座次 / 挂接 ----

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


# ---- 语气标签 ----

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
