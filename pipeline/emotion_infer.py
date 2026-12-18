#!/usr/bin/env python3
# ============================================================
# 情绪推断 · 「这句话该用什么情绪念」
#
# ============ 为什么不能写死 ============
#
# 之前情绪是写在集 YAML 里的固定值。结果是：
#   同一个角色在同一集里，5 句台词都是同一个情绪——
#   听起来像机器人换行播报。
#
# 真实情况应该是：
#   「疼你呀～」是心疼   「多少钱？」是好奇
#   「你可真行！」是得意 「滚一边去」是生气
#
# 所以情绪必须由【台词本身】推出来，再叠上：
#   · 角色性格（这个人平时什么调性）
#   · 镜头位置（这是高潮还是铺陈）
#   · 标点（问号 / 感叹号 / 省略号）
#
# ============ 推断顺序 ============
#
#   1. 台词里的信号词命中 → 强证据（权重最高）
#   2. 标点符号 → 中等证据（？→ 疑问类，！→ 外放类，～→ 温柔类）
#   3. 角色性格倾向 → 基础盘（这个人整体什么调）
#   4. 镜头节奏档位 → 强度调节（高潮镜头的情绪往上抬一档）
#   5. 全都推不出来 → 角色的 默认情绪
#
# 集 YAML 里显式写的「情绪」永远优先——人说了算。
#
# ============ 用法 ============
#
#   from pipeline.emotion_infer import infer_emotion
#   name, reason = infer_emotion("豆包", "林妹妹真可怜呀", 节奏档位="推进")
# ============================================================

import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.roles import load_roles  # noqa: E402

# 情绪强度阶梯：高潮时往上抬一档
INTENSITY_LADDER = ["平静", "认真", "开心", "兴奋", "激动"]
# 疑问类情绪（被 ? 或「怎么看」类信号拉起来时用）
QUESTION_KINDS = ["质疑", "惊讶", "沉思"]
# 外放类情绪（被 ! 拉起来时用）
BURST_KINDS = ["兴奋", "激动", "得意", "生气"]


def load_table() -> dict:
    """config/情绪.yaml 的「情绪」段"""
    f = ROOT / "config" / "情绪.yaml"
    data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    return data.get("情绪") or {}


def _personality_bias(ident: str) -> dict:
    """
    角色的性格倾向：角色 YAML 的「说话.性格倾向」。

    形如：
        性格倾向:
          基础: 温柔
          加权: {兴奋: 2, 俏皮: 1}
    """
    r = load_roles().get(ident) or {}
    sp = r.get("说话") or {}
    bias = sp.get("性格倾向") or {}
    return {
        "基础": bias.get("基础") or sp.get("默认情绪") or "平静",
        "加权": bias.get("加权") or {},
    }


def _signal_scores(text: str, table: dict) -> dict:
    """台词里的信号词命中 → 各情绪得分"""
    scores = {}
    for name, cfg in table.items():
        hits = 0
        for w in (cfg.get("信号词") or []):
            if w and w in text:
                hits += 1
        if hits:
            scores[name] = hits * 3      # 强证据
    return scores


def _punct_scores(text: str) -> dict:
    """
    标点 → 各情绪得分（弱证据）

    ⚠️ 标点只是语气倾向，不是情绪本身：
      「～」既可能是温柔，也可能是心疼、俏皮。
      所以这里的权重压得很低，只有在【没有任何信号词】时才起决定作用。
    """
    scores = {}
    q = text.count("？") + text.count("?")
    e = text.count("！") + text.count("!")
    wave = text.count("～") + text.count("~")
    ell = text.count("…") + text.count("...")
    if q:
        scores["质疑"] = scores.get("质疑", 0) + q
        scores["惊讶"] = scores.get("惊讶", 0) + q
    if e:
        scores["激动"] = scores.get("激动", 0) + e
        scores["兴奋"] = scores.get("兴奋", 0) + e
    if wave:
        scores["温柔"] = scores.get("温柔", 0) + wave
        scores["开心"] = scores.get("开心", 0) + wave
    if ell:
        scores["低沉"] = scores.get("低沉", 0) + ell
        scores["沉思"] = scores.get("沉思", 0) + ell
    return scores


def _lift_intensity(name: str, rhythm: str) -> str:
    """高潮镜头 → 情绪强度往上抬一档"""
    if rhythm != "高潮":
        return name
    if name in INTENSITY_LADDER:
        i = INTENSITY_LADDER.index(name)
        return INTENSITY_LADDER[min(i + 1, len(INTENSITY_LADDER) - 1)]
    return name


def infer_emotion(ident: str, text: str, rhythm: str = "", shot_no: int = 0) -> tuple:
    """
    推断一句台词该用什么情绪念。

    返回 (情绪名, 依据说明)
    """
    table = load_table()
    if not table:
        return "平静", "没有情绪表，退回平静"

    text = (text or "").strip()
    bias = _personality_bias(ident)

    scores = {}
    reasons = []

    # ---- 1. 信号词（强证据）----
    for k, v in _signal_scores(text, table).items():
        scores[k] = scores.get(k, 0) + v
        reasons.append(f"台词含「{k}」类表达")

    # ---- 2. 标点（中等证据）----
    for k, v in _punct_scores(text).items():
        scores[k] = scores.get(k, 0) + v
        reasons.append("标点语气")

    # ---- 3. 角色性格（基础盘）----
    base = bias["基础"]
    if base in table:
        scores[base] = scores.get(base, 0) + 2
        reasons.append(f"{ident}的性格底色是「{base}」")

    for k, w in (bias.get("加权") or {}).items():
        if k in table:
            scores[k] = scores.get(k, 0) + int(w)

    if not scores:
        default = base if base in table else "平静"
        return default, f"没有明显信号，按角色默认「{default}」"

    # ---- 4. 情绪互斥修正 ----
    # 疑问类和外放类撞车时，看谁的分数高；都低就偏向性格底色
    top = max(scores, key=lambda k: scores[k])
    if scores[top] <= 2 and base in table:
        top = base
        reasons.append("信号不明显，回到性格底色")

    # ---- 5. 高潮抬强度 ----
    # 只抬「强度型」情绪（兴奋→激动），不抬「性质型」（沉思→？、心疼→？）
    lifted = _lift_intensity(top, rhythm)
    if lifted != top:
        reasons.append(f"「{top}」在高潮镜头上抬到「{lifted}」")

    return lifted, "；".join(dict.fromkeys(reasons)) or "按角色性格"


def emotion_for_shot(shot: dict, roles: dict = None) -> tuple:
    """
    给一个镜头定情绪。

    优先级：
      1. 集 YAML 显式写的「情绪」——人说了算
      2. 自动推断
    """
    explicit = shot.get("情绪")
    ident = shot.get("说话人")
    if explicit:
        return explicit, "集配置显式指定"
    if not ident:
        return "", ""
    return infer_emotion(
        ident,
        shot.get("台词") or "",
        rhythm=shot.get("节奏档位") or "",
        shot_no=shot.get("序号") or 0,
    )


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", default="", help="对某集的所有台词做推断预览")
    args = ap.parse_args()

    if args.topic:
        f = ROOT / "config" / "剧集" / f"{args.topic}.yaml"
        ep = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        print(f"🎭 情绪推断预览：{args.topic}\n")
        for shot in ep.get("镜头") or []:
            if not shot.get("说话人"):
                continue
            name, reason = emotion_for_shot(shot)
            mark = "显式" if shot.get("情绪") else "推断"
            print(f"  镜头{shot['序号']} {shot['说话人']:<6} → {name:<4} [{mark}] {reason}")
            print(f"        「{(shot.get('台词') or '')[:32]}」")
    else:
        for ident in ("深度求索", "月之暗面", "豆包", "智谱清言", "MiniMax"):
            name, reason = infer_emotion(ident, "想象一下！这也太好玩了吧！")
            print(f"{ident:<6} → {name:<4} {reason}")
