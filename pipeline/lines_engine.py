#!/usr/bin/env python3
# ============================================================
# 台词合成引擎 · harness 框架层
#   输入：集 YAML 里的「观点角度」「发言任务」「说话人」+ 话题
#   输出：角色第一人称、与话题相关的口语化台词（纯规则，不需要 LLM）
#
#   三层控制：
#     1. 话题词典（TOPIC_CONTEXT）—— 每个题目有一个当前讨论的具体话题
#        红楼梦 → "贾宝玉该不该出家"
#        西游记 → "孙悟空的紧箍咒是保护还是束缚"
#     2. 发言任务 × 观点角度 → 角色第一人称模板合成
#     3. TTS 兜底剥离层 —— edge-tts 不念动作括号 / 模板标记
# ============================================================

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional


# ---------- 话题词典 ----------
# 每个题目 → 当前这一集具体聊什么（一句话话题）。
# choreo_picker 抽签时只知道"红楼梦"，不知道"打标室里五个 AI 到底聊红楼梦的什么"——
# 所以话题词典是 harness 框架层里必须的注入点。
TOPIC_CONTEXT = {
    "红楼梦": {
        "话题": "贾宝玉该不该出家",
        "关键词": ["贾宝玉", "林黛玉", "薛宝钗", "金陵十二钗", "大观园", "脂砚斋"],
        "锚点": "第一回甄士隐出家、第二回冷子兴演说荣国府、第五回太虚幻境",
    },
    "西游记": {
        "话题": "孙悟空的紧箍咒是保护还是束缚",
        "关键词": ["孙悟空", "唐僧", "猪八戒", "沙僧", "观音", "如来"],
        "锚点": "五行山释悟空、三打白骨精、真假美猴王",
    },
    "三国演义": {
        "话题": "诸葛亮的空城计是真的还是心理战",
        "关键词": ["诸葛亮", "刘备", "关羽", "张飞", "曹操", "司马懿"],
        "锚点": "三顾茅庐、草船借箭、火烧赤壁",
    },
    "封神榜": {
        "话题": "封神榜是奖励还是惩罚",
        "关键词": ["姜子牙", "妲己", "纣王", "哪吒", "杨戬"],
        "锚点": "女娲宫进香、姜子牙封神",
    },
}


def get_topic_context(topic: str) -> dict:
    """拿话题上下文，没有就兜底成通用讨论"""
    return TOPIC_CONTEXT.get(topic, {
        "话题": "这部作品里最值得聊的一个问题",
        "关键词": ["主角", "反派", "转折点"],
        "锚点": "故事里的核心冲突",
    })


# ---------- 发言任务类型识别 ----------
TASK_KEYWORDS = {
    "定调":   ["定调", "第一个", "开场", "开头", "开题"],
    "承接":   ["承接", "接住", "接话", "回应", "同意", "补充", "反驳"],
    "继续":   ["继续", "推进", "再往前", "深化"],
    "收束":   ["收束", "归拢", "合成", "统一", "总结"],
    "收尾":   ["收尾", "画外音", "下一集", "预告"],
}


def detect_task(发言任务: str) -> str:
    if not 发言任务:
        return "继续"
    for task, kws in TASK_KEYWORDS.items():
        for kw in kws:
            if kw in 发言任务:
                return task
    return "继续"


def extract_angle_core(观点角度: str) -> str:
    if not 观点角度:
        return ""
    s = re.sub(r"[【】\[\]《》]", "", 观点角度).strip()
    if "——" in s:
        s = s.split("——", 1)[0].strip()
    elif "—" in s:
        s = s.split("—", 1)[0].strip()
    return s


def extract_angle_detail(观点角度: str) -> str:
    if not 观点角度:
        return ""
    s = re.sub(r"[【】\[\]《》]", "", 观点角度).strip()
    for sep in ["——", "—", ":"]:
        if sep in s:
            return s.split(sep, 1)[1].strip()
    return ""


_PREV_ROLE_RE = re.compile(r"承接\s*([^\s的话]+)\s*(?:的)?")


def extract_prev_role(发言任务: str) -> Optional[str]:
    if not 发言任务:
        return None
    m = _PREV_ROLE_RE.search(发言任务)
    if m:
        return m.group(1).strip()
    return None


# ---------- 台词合成模板 ----------
# 每种观点角度给一个口语化开头（已注入话题上下文）

ANGLE_OPENER = {
    "文本考据":     "这个得先回到原文和版本",
    "辩证权衡":     "这事不能只给一个答案——得拆成两面看",
    "脑洞发散":     "不如开个脑洞想想——",
    "拆结构与逻辑": "先别急着抒情，咱们拆解一下",
    "人情共情":     "我觉得得站在人的感受一边",
    "":            "我说说我的看法——",
}


def _opener(angle_core: str) -> str:
    if angle_core in ANGLE_OPENER:
        return ANGLE_OPENER[angle_core]
    return f"说到这个，我得先{angle_core}一下"


def generate(shot: dict, prev_shot: Optional[dict] = None, topic: str = "") -> str:
    """
    直接说观点 + 话题锚点 + 动物代号，不承接，15 字以内。
    话题上下文从 TOPIC_CONTEXT 里取——红楼梦聊贾宝玉，西游记聊孙悟空。
    """
    speaker   = shot.get("说话人") or ""
    angle     = shot.get("观点角度") or ""
    task_desc = shot.get("发言任务") or ""

    if not speaker:
        return ""

    CODENAME = {
        "月之暗面": "月亮", "智谱清言": "天平", "MiniMax": "章鱼",
        "深度求索": "鲸鱼", "豆包": "包子",
    }
    code = CODENAME.get(speaker, speaker[:2])

    ctx        = get_topic_context(topic)
    kw         = ctx["关键词"][0]  # 第一个关键词（贾宝玉/孙悟空/诸葛亮/姜子牙）

    angle_core = extract_angle_core(angle)
    angle_det  = extract_angle_detail(angle)
    task       = detect_task(task_desc)

    # 每种观点角度 → 10 字左右 + 话题关键词
    SHORT_LINE = {
        "文本考据":     f"《{topic}》里的{kw}得回到原文",
        "辩证权衡":     f"《{topic}》里的{kw}不能只给一个答案",
        "脑洞发散":     f"《{topic}》里的{kw}开个脑洞",
        "拆结构与逻辑": f"《{topic}》里的{kw}拆解一下",
        "人情共情":     f"《{topic}》里的{kw}得看人的感受",
    }

    if task == "收束":
        return f"《{topic}》聊明白了，就这些"
    if task == "收尾":
        return f"今天《{topic}》就聊到这里"

    base = SHORT_LINE.get(angle_core) or f"《{topic}》里的{kw}说说看法"
    return f"{code}：{base}"


# ---------- TTS 兜底剥离层 ----------
# edge-tts 念纯文本，不念动作/表情/括号标记
_STRIP_PATTERNS = [
    re.compile(r"^[^：:]{1,4}[：:]\s*", re.MULTILINE),  # 行首角色代号：月亮：/天平：/章鱼： （字幕留，配音不念）
    re.compile(r"【[^】]*】"),               # 【观点角度：xxx】模板标记
    re.compile(r"（[^）]*）"),                # （轻咳一声，推推眼镜）动作括号
    re.compile(r"\([^)]*\)"),                # 兼容半角
    re.compile(r"^#.*$", re.MULTILINE),
    re.compile(r"^-+$", re.MULTILINE),
]


def strip_template_meta(text: str) -> str:
    """
    从台词里剥离模板元信息 + 动作/表情括号。
    edge-tts 不念这些——只念角色真正要说的话。
    """
    if not text:
        return ""
    for pat in _STRIP_PATTERNS:
        text = pat.sub("", text)
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    return "\n".join(lines)


# ---------- CLI ----------
if __name__ == "__main__":
    import argparse, yaml

    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", required=True, help="题目，如 红楼梦")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    ypath = Path("config/剧集") / f"{args.topic}.yaml"
    ep = yaml.safe_load(ypath.read_text(encoding="utf-8"))

    ctx = get_topic_context(args.topic)
    print(f"=== 台词合成引擎 · 《{args.topic}》===")
    print(f"  话题：{ctx['话题']}")
    print(f"  锚点：{ctx['关键词']}")
    print()

    shots = ep.get("镜头", [])
    for i, shot in enumerate(shots):
        prev = shots[i-1] if i > 0 else None
        line = generate(shot, prev, args.topic)
        stripped = strip_template_meta(line)
        print(f"镜头{shot['序号']}  {shot.get('说话人','(无)')}")
        print(f"  合成：{line}")
        print(f"  剥离：{stripped}  ({len(stripped)}字)")
        print()
