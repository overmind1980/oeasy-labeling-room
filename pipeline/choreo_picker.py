#!/usr/bin/env python3
# ============================================================
# 镜头骨架抽签器 —— 从机位池 / 运镜池 / 节奏池 / 角色动作池里抽一份骨架
#
# 为什么要它：
#   集 YAML 之前靠手写复制，每集的结构/机位/动作都长得差不多。
#   写新一集之前先跑这个脚本，按权重抽一份「镜头骨架建议」，
#   再照骨架写台词和动作——既保留系列的固定规则，又每集不一样。
#
# 怎么抽（有概率、也有硬约束）：
#   · 机位：单人_特写 权重最高（默认 95%），其余机位分剩下的 5%
#           —— 大部分时间是「一个人说话的特写」，偶尔切双人/三人/俯视/环绕
#   · 节奏：铺陈 → 推进 → 高潮 → 回落 四段式固定，每段机位从典型机位里抽
#   · 挂接：由机位的主体数量决定（双人=1 个邻座、三人=2 个、五人=全员）
#   · 邻座：只要画面边缘有邻座，就必然给每个邻座抽一条「邻座反应」
#           —— 两边的角色要做出相应反应和动作，表示态度
#   · 运镜：按权重抽，但整集至少有一个「推近」或「环绕」
#   · 动作/特效：从说话人角色 YAML 的 动作/特效 池里抽
#   · 单人_特写可以连续（95% 就是会连续），但运镜/邻座方向/反应词要变
#   · 跨集去重：不做（用户明确说算了），只靠权重 + 种子自然变化
#   · 发言顺序：推进/高潮的说话人由随机种子抽签决定，不按座次轮流
#   · 观点分工：每个角色 YAML 的 说话.观点角度 / 切入方式 写进骨架，
#               并要求首位定调、中间承接上一位、末位收束成统一整体
#
# 用法：
#   python3 pipeline/choreo_picker.py --topic 西游记
#   python3 pipeline/choreo_picker.py --topic 西游记 --seed 7 --shots 7
# 产出：
#   episodes_output/{题目}/镜头骨架建议.yaml
# ============================================================

import argparse
import random
import sys
import zlib
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from pipeline.roles import load_roles  # noqa: E402

CAMERA_CFG = ROOT / "config" / "机位.yaml"
SHOTS_CFG = ROOT / "config" / "镜头规则.yaml"
OUTPUT_ROOT = ROOT / "episodes_output"

# 兜底权重（如果 机位.yaml 里没写 抽签权重）
DEFAULT_CAM_WEIGHTS = {
    "单人_特写": 95, "双人_平视": 3, "双人_正反打": 2, "三人_平视": 1.5,
    "单人_平视": 1, "单人_俯视": 0.5, "双人_环绕": 0.3, "三人_俯视": 0.3,
    "四人_平视": 0.2, "五人_平视": 0.1, "五人_俯视": 0.1,
}
DEFAULT_MOVE_WEIGHTS = {
    "固定": 55, "推近": 15, "横移": 10, "环绕": 8, "拉远": 5,
    "升降": 5, "固定_角色动": 2,
}

# 五人全景/收尾/开场机位（按权重）
OPEN_CAMS = {"五人_背面": 60, "五人_俯视": 20, "五人_平视": 20}
CLOSE_CAMS = {"五人_背面": 65, "五人_平视": 25, "五人_俯视": 10}
OPEN_MOVES = {"固定": 70, "升降": 15, "拉远": 15}
CLOSE_MOVES = {"拉远": 60, "固定": 20, "环绕": 10, "升降": 10}

# 机位 → 景别（单人俯视/背面 不用特写——俯视+特写会丢角色特征）
SIZE_OVERRIDE = {
    "单人_特写": "特写",
    "单人_平视": "中景",
    "单人_俯视": "中景",
    "单人_背面": "中景",
    "双人_平视": "中景",
    "双人_正反打": "特写",
    "双人_环绕": "中景",
    "三人_平视": "中景",
    "三人_俯视": "中景",
    "四人_平视": "全景",
    "四人_环绕": "全景",
    "五人_平视": "大全景",
    "五人_背面": "大全景",
    "五人_俯视": "大全景",
    "五人_环绕": "大全景",
}


def load_yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def weighted_choice(rng: random.Random, weights: dict):
    items = [(k, float(v)) for k, v in weights.items() if float(v) > 0]
    total = sum(w for _, w in items)
    r = rng.random() * total
    acc = 0.0
    for k, w in items:
        acc += w
        if r <= acc:
            return k
    return items[-1][0]


def front_order(shoot_cfg: dict) -> list:
    """正面镜头里的画面顺序（左 → 右）= 背镜头座次的镜像"""
    seats = sorted(shoot_cfg["座位"], key=lambda s: s["序号"])
    return [s["角色"] for s in reversed(seats)]


def all_roles(shoot_cfg: dict) -> list:
    return [s["角色"] for s in sorted(shoot_cfg["座位"], key=lambda s: s["序号"])]


def neighbors_for(order: list, speaker: str, left_n: int, right_n: int):
    i = order.index(speaker)
    left = order[max(0, i - left_n):i] if left_n > 0 else []
    right = order[i + 1:i + 1 + right_n] if right_n > 0 else []
    return left, right


def hook_for_cam(rng: random.Random, cam: str, n_subjects: int, dir_w: dict):
    """由机位的主体数量决定挂接人数"""
    if n_subjects == 1 or cam.startswith("单人"):
        return 0, 0
    if n_subjects == 2:
        side = weighted_choice(rng, dir_w)
        return (1, 0) if side == "左" else (0, 1)
    if n_subjects == 3:
        return 1, 1
    if n_subjects == 4:
        return rng.choice([(2, 1), (1, 2)])
    return 2, 2  # 五人


def pick_camera(rng: random.Random, rhythm: str, weights: dict,
                prev_cam: str | None) -> str:
    if rhythm == "铺陈":
        return weighted_choice(rng, OPEN_CAMS)
    if rhythm == "回落":
        return weighted_choice(rng, CLOSE_CAMS)

    w = dict(weights)
    close_w = float(w.get("单人_特写", 95))
    others = {k: v for k, v in w.items() if k != "单人_特写"}

    if rhythm == "高潮":
        # 高潮只会是最紧的构图：单人特写 / 双人正反打
        allowed = {"单人_特写": close_w,
                   "双人_正反打": float(others.get("双人_正反打", 2))}
        return weighted_choice(rng, allowed)

    # 推进：单人_特写按「95% 概率」处理，其余 5% 按相对权重摊给其他机位
    p_close = close_w / 100.0 if close_w <= 100 else 0.95
    if rng.random() < p_close:
        return "单人_特写"
    pool = {k: v for k, v in others.items()
            if k not in ("五人_背面", "单人_背面")}  # 背镜头不能承载说话情绪
    if prev_cam and len(pool) > 1:
        pool.pop(prev_cam, None)
    return weighted_choice(rng, pool or others)


def pick_movement(rng: random.Random, rhythm: str, cam: str,
                  prev_move: str | None, move_w: dict) -> str:
    if rhythm == "铺陈":
        return weighted_choice(rng, OPEN_MOVES)
    if rhythm == "回落":
        return weighted_choice(rng, CLOSE_MOVES)
    w = dict(move_w)
    mv = weighted_choice(rng, w)
    # 连续两个单人特写：运镜别也一样，否则画面看着卡住
    if cam == "单人_特写" and prev_move == mv and len(w) > 1:
        w.pop(mv, None)
        mv = weighted_choice(rng, w)
    return mv


def rhythm_plan(n_shots: int) -> list:
    """铺陈 1 → 推进 → 高潮 → 回落 1"""
    if n_shots <= 2:
        return (["铺陈"] + ["回落"])[:n_shots]
    mid = n_shots - 2
    n_climax = max(1, mid // 2) if mid >= 3 else 1
    n_push = mid - n_climax
    return ["铺陈"] + ["推进"] * n_push + ["高潮"] * n_climax + ["回落"]


def pick_shot(rng, seq, rhythm, speaker, cam, move, cfg_cam, shoot_cfg,
              roles, order, all_ids, dir_w):
    cam_cfg = cfg_cam["机位表"][cam]
    n_subjects = {
        "单人": 1, "双人": 2, "三人": 3, "四人": 4, "五人": 5,
    }[cam_cfg["主体数量"]]
    angle = cam_cfg.get("角度", "平视")
    is_back = angle == "背面"
    shot_size = SIZE_OVERRIDE.get(cam, "中景")

    left_n, right_n = hook_for_cam(rng, cam, n_subjects, dir_w)
    left, right = [], []
    if speaker and not is_back and n_subjects > 1:
        left, right = neighbors_for(order, speaker, left_n, right_n)

    if is_back or n_subjects == 5:
        cast = list(all_ids)
    else:
        cast = [speaker] + left + right
        # 去重保序
        seen, cast2 = set(), []
        for c in cast:
            if c and c not in seen:
                seen.add(c)
                cast2.append(c)
        cast = cast2

    person = speaker if speaker else "五人合影"
    folder_name = f"{seq:03d}_{person}_{shot_size}"

    hook_desc = ""
    if n_subjects == 1 or is_back:
        hook_desc = ("独角戏——只有一个人入画，镜头只对着说话人，没有其他角色" if speaker
                     else "五人全部入画，相机在五个角色身后")
    else:
        parts = []
        if left:
            parts.append("画面左挂 " + "、".join(left))
        if right:
            parts.append("画面右挂 " + "、".join(right))
        hook_desc = "；".join(parts) + "；两人以上入画时视线错开，不面对面，靠扭头和反应制造对话感"

    # 动作 / 特效 / 表情：从角色池里抽
    rl = (roles.get(speaker) or {}).get("镜头", {}) if speaker else {}
    actions = list(rl.get("动作") or [])
    effects = list(rl.get("特效") or [])
    emos = list(rl.get("可用表情") or [])
    rng_sh = random.Random(f"{seq}-{speaker}-pick")
    action_words = rng_sh.sample(actions, min(2, len(actions))) if actions else []
    effect = rng_sh.choice(effects) if effects and rng_sh.random() < 0.8 else "无"
    emo = rng_sh.choice(emos) if emos else ""

    # 邻座反应：每个邻座抽一条带态度的
    reactions = {}
    for cid in left + right:
        pool = ((roles.get(cid) or {}).get("镜头") or {}).get("邻座反应") or []
        if pool:
            reactions[cid] = random.Random(f"{seq}-{cid}").choice(pool)

    shot = {
        "序号": seq,
        "文件夹": folder_name,
        "人物": person,
        "景别": shot_size,
        "拍摄方向": "背镜头" if is_back else "正面",
        "机位": cam,
        "镜头运动": move,
        "节奏档位": rhythm,
        "视角说明": cam_cfg.get("描述", ""),
        "角色": cast,
        "说话人": speaker,
    }
    if speaker and is_back:
        shot["说话人说明"] = "画外音，用该角色的音色"
    shot["台词"] = ""
    if not is_back and n_subjects > 1:
        shot["挂接"] = {"画面左挂接": left_n, "画面右挂接": right_n}
        shot["挂接说明"] = hook_desc
    elif not is_back and n_subjects == 1:
        shot["挂接"] = {"画面左挂接": 0, "画面右挂接": 0}
        shot["挂接说明"] = hook_desc
    if action_words:
        shot["动作词建议"] = action_words
    if emo:
        shot["表情建议"] = emo
    shot["特效词建议"] = effect
    if reactions:
        shot["邻座反应建议"] = reactions
    return shot


def group_gestures(shoot_cfg: dict, rng: random.Random) -> dict:
    """
    群像小动作抽签——开场/结尾的「呼吸感」。

    两条同时成立：
      1. 集体节奏：五人同频的呼吸起伏（统一整体）
      2. 个人招牌动作：每人一件符合人设的小事（各具特色）

    备用池按角色抽，每集换一套，避免每集开场结尾都一样。
    """
    g = shoot_cfg.get("群像小动作") or {}
    out = {}
    if not g:
        return out
    out["集体节奏"] = g.get("集体节奏", "")
    pool_all = g.get("备用池") or {}
    for cid, main_act in g.items():
        if cid in ("集体节奏", "备用池"):
            continue
        pool = pool_all.get(cid) or []
        if pool:
            # 一半概率用固定招牌动作，一半概率抽备用池里的
            act = main_act if rng.random() < 0.5 else rng.choice(pool)
        else:
            act = main_act
        if act:
            out[cid] = act
    return out


def build_skeleton(topic: str, seed: int, n_shots: int) -> dict:
    cam_cfg = load_yaml(CAMERA_CFG)
    shoot_cfg = load_yaml(SHOTS_CFG)
    roles = load_roles()

    weights_all = cam_cfg.get("抽签权重") or {}
    cam_weights = weights_all.get("机位") or DEFAULT_CAM_WEIGHTS
    move_weights = weights_all.get("运镜") or DEFAULT_MOVE_WEIGHTS
    dir_w = weights_all.get("挂接方向") or {"左": 50, "右": 50}

    rng = random.Random(seed)
    order = front_order(shoot_cfg)
    all_ids = all_roles(shoot_cfg)
    plan = rhythm_plan(n_shots)

    speaking_rhythms = [i for i, r in enumerate(plan) if r not in ("铺陈", "回落")]
    speaker_order = rng.sample(all_ids, min(len(speaking_rhythms), len(all_ids)))
    while len(speaker_order) < len(speaking_rhythms):
        speaker_order += rng.sample(all_ids, len(speaking_rhythms) - len(speaker_order))

    shots = []
    prev_cam, prev_move = None, None
    si = 0
    for idx, rhythm in enumerate(plan):
        seq = idx + 1
        if rhythm == "铺陈":
            speaker = None
        elif rhythm == "回落":
            speaker = "豆包"          # 系列固定收尾：豆包画外音「好了收工！下一个题目。」
        else:
            speaker = speaker_order[si]
            si += 1

        cam = pick_camera(rng, rhythm, cam_weights, prev_cam)
        move = pick_movement(rng, rhythm, cam, prev_move, move_weights)
        shot = pick_shot(rng, seq, rhythm, speaker, cam, move, cam_cfg,
                         shoot_cfg, roles, order, all_ids, dir_w)
        shots.append(shot)
        prev_cam, prev_move = cam, move

    # 硬约束 1：整集至少有一个「非单人_特写」的机位（不是完全靠概率）
    mid_idxs = speaking_rhythms
    if mid_idxs and all(s["机位"] == "单人_特写" for s in shots if s["序号"] - 1 in mid_idxs):
        j = rng.choice(mid_idxs)
        old = shots[j]
        alt = {"双人_平视": 3, "双人_正反打": 2, "三人_平视": 1.5,
               "单人_平视": 1, "单人_俯视": 0.5, "四人_平视": 0.2}
        new_cam = weighted_choice(rng, alt)
        if new_cam == "双人_正反打" and old["节奏档位"] != "高潮":
            pass
        new_move = old["镜头运动"]
        shots[j] = pick_shot(rng, old["序号"], old["节奏档位"],
                             old["说话人"], new_cam, new_move, cam_cfg,
                             shoot_cfg, roles, order, all_ids, dir_w)

    # 硬约束 2：整集至少有一个幅度明显的运镜（推近 / 环绕）
    if not any(s["镜头运动"] in ("推近", "环绕") for s in shots):
        cand = [i for i, s in enumerate(shots)
                if s["节奏档位"] in ("推进", "高潮")]
        if cand:
            j = rng.choice(cand)
            shots[j]["镜头运动"] = rng.choice(["推近", "环绕"])
            # 运动变了，挂接描述里的运镜一致性不靠字段，无需重建

    # 硬约束 3：其他机位（非单人_特写）相邻不能同名
    for i in range(1, len(shots)):
        if (shots[i]["机位"] == shots[i - 1]["机位"]
                and shots[i]["机位"] != "单人_特写"):
            alt = {"双人_平视": 3, "双人_正反打": 2, "三人_平视": 1.5,
                   "单人_特写": 1}
            alt.pop(shots[i]["机位"], None)
            new_cam = weighted_choice(rng, alt)
            s = shots[i]
            shots[i] = pick_shot(rng, s["序号"], s["节奏档位"], s["说话人"],
                                 new_cam, s["镜头运动"], cam_cfg, shoot_cfg,
                                 roles, order, all_ids, dir_w)

    # ── 讨论线索：随机顺序 + 各具特色的观点角度 + 收束成统一整体 ──
    speak_shots = [s for s in shots
                   if s["说话人"] and s["节奏档位"] in ("推进", "高潮")]
    for i, s in enumerate(speak_shots):
        sp = s["说话人"]
        talk = (roles.get(sp) or {}).get("说话") or {}
        angle = talk.get("观点角度") or "（该角色 YAML 未写 观点角度）"
        approach = talk.get("切入方式") or "（该角色 YAML 未写 切入方式）"
        prev_sp = speak_shots[i - 1]["说话人"] if i > 0 else None
        if i == 0:
            task = (f"定调：亮出「{angle}」这一角度，把题目拆开，"
                    "结尾把话头抛给下一位，让人想接")
            carry = "开场第一句，直接给出本集第一个角度"
        elif i < len(speak_shots) - 1:
            task = (f"承接 {prev_sp} 的角度（同意 / 补充 / 反驳都行），"
                    f"再用自己的角度往前推一步，把话头递给下一位")
            carry = f"接 {prev_sp} 的话头——先点他一句，再转自己这一味"
        else:
            task = ("收束：先归拢前面几位的角度，再把它们合成一个统一判断，"
                    "给全集落一个共同结论，不要各说各话")
            carry = f"接 {prev_sp} 的话头，并负责把整段讨论收成一个整体"
        s["观点角度"] = angle
        s["切入方式"] = approach
        s["承接上一位"] = carry
        s["发言任务"] = task

    for s in shots:
        if s["节奏档位"] == "回落" and s["说话人"]:
            s["发言任务"] = "收尾：用系列固定画外音关掉本集讨论，留一个下一集的钩子"

    speak_order_list = [s["说话人"] for s in speak_shots]
    angle_map = {s["说话人"]: s["观点角度"] for s in speak_shots}
    if angle_map:
        last_speaker = speak_order_list[-1] if speak_order_list else ""

    # 节奏分组
    groups = {"铺陈镜头": [], "推进镜头": [], "高潮镜头": [], "回落镜头": []}
    for s in shots:
        key = f"{s['节奏档位']}镜头"
        groups.setdefault(key, [])
        groups[key].append(s["序号"])

    return {
        "题目": topic,
        "随机种子": seed,
        "镜头数": n_shots,
        "生成方式": "pipeline/choreo_picker.py 从机位/运镜/节奏/角色动作池抽签",
        "抽签规则": [
            "单人_特写 权重最高（默认 95%），其余机位分剩余 5%",
            "整集至少 1 个非单人特写机位、至少 1 个推近/环绕运镜",
            "挂接人数由机位的主体数量决定；有邻座就必抽邻座反应（表态度）",
            "动作/特效/表情从说话人角色 YAML 的池子里抽",
            "单人_特写可连续，但运镜/挂接方向/邻座反应要变化",
            "发言顺序由随机种子抽签，不按座次轮流；换 seed 就换顺序",
            "开场/结尾的群像小动作：集体呼吸同频 + 每人一个招牌动作（备用池抽签，每集不重样）",
        ],
        # ── 群像小动作：开场/结尾的呼吸感 ──
        "群像小动作": group_gestures(shoot_cfg, rng),
        # ── 讨论线索：一集是一个多角度但统一的整体 ──
        "讨论线索": {
            "主线": (
                f"同一道题目，{len(speak_order_list)} 个人 {len(angle_map)} 个角度，"
                "各具特色、互相承接或反驳，最后收成同一个整体判断"
                "——不是五段各说各话的自我介绍"
            ),
            "发言顺序": speak_order_list,
            "顺序说明": "由随机种子抽签决定（不按座次轮流）；换种子会换顺序，换题目会换顺序",
            "角度分工": angle_map,
            "收束": (
                f"最后发言的 {last_speaker} 负责归拢前面所有角度、合成统一判断；"
                "回落镜头用豆包画外音「好了收工！下一个题目。」收尾"
                if angle_map else ""
            ),
        },
        "节奏": {
            "曲线": "铺陈 → 推进 → 高潮 → 回落",
            "铺陈镜头": groups["铺陈镜头"],
            "推进镜头": groups["推进镜头"],
            "高潮镜头": groups["高潮镜头"],
            "回落镜头": groups["回落镜头"],
        },
        "说明": (
            "这是骨架建议，不是成片配置。照着它写 config/剧集/{题目}.yaml：\n"
            "  · 补上每个镜头的台词：按「观点角度 / 切入方式 / 发言任务 / 承接上一位」写——\n"
            "      每人只说自己那一味角度，但要接住上一位，末位把大家收成一个统一整体\n"
            "  · 把 动作词建议 / 表情建议 / 特效词建议 展开成 动作_首帧 / 动作_尾帧 / 特效_尾帧 的文字描述\n"
            "  · 邻座反应建议 写进 挂接说明，或直接由 prompt_engine 从角色 YAML 的邻座反应池自动注入\n"
            "  · 收尾镜头保持豆包画外音「好了收工！下一个题目。」"
        ),
        "镜头": shots,
    }


def main():
    ap = argparse.ArgumentParser(description="镜头骨架抽签器")
    ap.add_argument("--topic", required=True, help="题目，比如 西游记")
    ap.add_argument("--seed", type=int, default=None,
                    help="随机种子（默认用题目的 CRC32，同题目可复现）")
    ap.add_argument("--shots", type=int, default=7, help="镜头数（默认 7）")
    ap.add_argument("--out", default=None, help="输出路径（默认 episodes_output/{题目}/镜头骨架建议.yaml）")
    args = ap.parse_args()

    seed = args.seed if args.seed is not None else (zlib.crc32(args.topic.encode("utf-8")) & 0xFFFFFFFF)
    sk = build_skeleton(args.topic, seed, args.shots)

    out = Path(args.out) if args.out else (OUTPUT_ROOT / args.topic / "镜头骨架建议.yaml")
    out.parent.mkdir(parents=True, exist_ok=True)
    header = (
        f"# 镜头骨架建议 · {args.topic}\n"
        f"# 由 pipeline/choreo_picker.py 生成（随机种子 {seed}）\n"
        f"# 发言顺序随机抽签；每人按自己的「观点角度 / 切入方式」发言，\n"
        f"# 中间接住上一位、末位收束成统一整体（见下方「讨论线索」）\n"
        f"# 用法：照骨架写 config/剧集/{args.topic}.yaml，补台词、展开动作描述\n"
        f"# 重新抽一次：python3 pipeline/choreo_picker.py --topic {args.topic} --seed <数字>\n"
        "# ============================================================\n"
    )
    out.write_text(header + yaml.safe_dump(sk, allow_unicode=True, sort_keys=False),
                   encoding="utf-8")

    # 终端摘要
    print(f"✓ {out}")
    print(f"  种子 {seed} · {len(sk['镜头'])} 个镜头\n")
    for s in sk["镜头"]:
        sp = s.get("说话人") or "（无台词）"
        nb = ""
        if s.get("邻座反应建议"):
            nb = " 邻座反应: " + "、".join(s["邻座反应建议"].keys())
        print(f"  {s['序号']:02d} {s['节奏档位']} {s['机位']} / {s['镜头运动']} / {s['景别']} "
              f"| 主角 {sp}{nb}")
    clue = sk.get("讨论线索") or {}
    if clue.get("发言顺序"):
        print("\n  发言顺序（随机）: " + " → ".join(clue["发言顺序"]))
        for who, ang in (clue.get("角度分工") or {}).items():
            print(f"    {who}：{ang}")
    print("\n下一步：照骨架补台词 → 写 config/剧集/%s.yaml → episode_builder.py" % args.topic)


if __name__ == "__main__":
    main()
