#!/usr/bin/env python3
# ============================================================
# 首尾帧 prompt 模板引擎（省 token 核心 + 首尾帧一致性控制）
#
# 数据来源（四个文件，各司其职）：
#   config/镜头规则.yaml        → 【空间规则库】座次/景别/背景切片/邻座挂接/构图锚点
#   config/机位.yaml            → 【机位库】主体数量/摄影角度/镜头运动/节奏编排
#   config/角色/*.yaml          → 【角色层】应援色（凳子/字幕/特效/氛围光）
#   config/剧集/{题目}.yaml      → 【本集内容】镜头顺序/台词/动作/挂接/机位/运动
#
# 用法：
#   python3 pipeline/prompt_engine.py --episode episodes_output/红楼梦 --topic 红楼梦
#
# ---------- 首尾帧一致性控制的三层机制 ----------
#
# 【第一层】公共段逐字复用
#   首帧和尾帧的 [画风][机位][背景][角色][光线] 段来自同一个函数、
#   同一份配置，逐字相同。模型看到的"画面底子"完全一致。
#
# 【第二层】参考图锚定（2026-12-18 实测纠正）
#   之前这里写的是「GenerateImage 是纯文生图（不支持参考图）」—— WRONG。
#   实测 A/B 对照证明它【支持参考图】：传 image_paths 后，
#   房间布局/画风/角色造型逐像素级复刻参考图，
#   连 prompt 里的修改指令（「改成坐小圆凳」）都能精确执行。
#   所以尾帧也应该把【首帧本身】当参考图传进去，
#   而不是靠 prompt 文字描述「这是同一场景的后续帧」。
#
# 【第三层】尾帧锚定引导语
#   即使有参考图，尾帧开头仍要明说："这是同一场景同一镜头的后续帧，
#   构图与首帧完全相同，只改变下面列出的几处"。
#   差异清单放在最后，形成"保持一致"+"允许变化"的双向夹逼。
#
# 【第四层】生成后自动校验
#   pipeline/consistency_check.py 比对首尾帧的感知哈希和结构差异，
#   超过阈值就报警，防止不一致的首尾帧被送进视频模型。
#
# 耗时 <1 秒，0 LLM token 消耗
# ============================================================

import argparse
import random
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
SHOTS_CFG = ROOT / "config" / "镜头规则.yaml"
CAMERA_CFG = ROOT / "config" / "机位.yaml"
EPISODES_DIR = ROOT / "config" / "剧集"
ENGINE_CFG = ROOT / "config" / "引擎.yaml"

sys.path.insert(0, str(ROOT))
from pipeline.roles import (  # noqa: E402
    default_emotion, emotion_cfg, load_roles, subtitle_style, support_color, voice_cfg,
)

# ---- 情绪推断（台词信号词匹配 config/情绪.yaml） ----
_EMOTION_CFG = None

def _emotion_cfg():
    global _EMOTION_CFG
    if _EMOTION_CFG is None:
        _EMOTION_CFG = yaml.safe_load((ROOT / "config" / "情绪.yaml").read_text(encoding="utf-8")) or {}
    return _EMOTION_CFG

def emotion_for_shot(shot: dict):
    """根据台词信号词匹配 config/情绪.yaml 推断情绪。"""
    if shot.get("情绪"):
        return shot["情绪"], "集 YAML 显式指定"
    text = (shot.get("台词") or "").strip()
    if not text:
        return "平静", "无台词"
    emotions = (_emotion_cfg().get("情绪") or {})
    best_score, best_name, best_desc = 0, "平静", "匹配不到信号词"
    for name, ec in emotions.items():
        if not isinstance(ec, dict):
            continue
        signals = ec.get("信号词") or []
        score = sum(len(s) for s in signals if s and s in text)
        if score > best_score:
            best_score, best_name, best_desc = score, name, ec.get("说明", "")
    return best_name, best_desc


def load_cfg() -> dict:
    """空间规则库（所有集共用）"""
    return yaml.safe_load(SHOTS_CFG.read_text(encoding="utf-8"))


def load_camera() -> dict:
    """机位库（所有集共用）"""
    if not CAMERA_CFG.exists():
        return {}
    return yaml.safe_load(CAMERA_CFG.read_text(encoding="utf-8")) or {}


def load_video_banned() -> list:
    """视频提示词禁用词（config/引擎.yaml 视频引擎.视频提示词.禁用词）"""
    if not ENGINE_CFG.exists():
        return []
    engine = yaml.safe_load(ENGINE_CFG.read_text(encoding="utf-8")) or {}
    v = (engine.get("视频引擎") or {}).get("视频提示词") or {}
    return [w for w in (v.get("禁用词") or []) if w]


# ----------------------------------------------------------------
# ⭐ 参考图（2026-12-18 实测：GenerateImage 支持参考图）
#
# ============ 实测证据 ============
#
# 同一句 prompt，只差一个参考图入参：
#   无参考图 → 完全不同的房间（白墙+沙发+挂画，没书架没壁炉没窗），
#              五个角色变成真人，游戏原设全丢
#   有参考图 → 房间布局逐像素级复刻（左书架/正中幕布/右壁炉/右窗/地毯），
#              五个角色造型与参考图一致，
#              连 prompt 里「改成坐小圆凳」的修改指令都精确执行了
#
# ⚠️ 工具的 JSON schema 里【没列出】这个入参，但传了确实生效。
#    所以别照 schema 改回去。
#
# ============ 参考图策略 ============
#
#   ⚠️ 参考图的效力【不是全局的】，要分域看：
#
#     【参考图说了算】房间布局、画风、角色本体造型
#       → 这些参考图比文字准，文字只做补充
#
#     【文字说了算】凳子的颜色、凳子的位置、构图锚点、应援色
#       → 这些是「系统性的规则」（五把凳子的颜色要能两两分辨、
#         位置要跟座位坐标系对得上），参考图只是「场景示意」，
#         它里面的凳子颜色是【示意性的、经常是错的】
#       → 实测：base.jpg 里 MiniMax 的凳子是米白色、智谱的是橙棕色，
#         即使 prompt 写了清单，模型仍然照抄参考图的颜色
#       → 所以这两项必须在 prompt 里【显式否定参考图】
#
#   首帧：基准图（base.png）+ 本镜主角的角色参考图
#         → 角色造型由角色参考图锁定，不用全靠 prompt 文字描述
#   尾帧：本镜【首帧】+ 基准图
#         → 构图由首帧锁定，这是首尾帧一致性的根本解法
# ----------------------------------------------------------------
# ⚠️ 基准图路径【不写死扩展名】——见 find_ref() 的说明。
#    （2026-12-18 用户把 base.png 换成了 base.jpg，写死会断链）
ROLE_REF_DIR = ROOT / "assets" / "images" / "角色"

# 支持的参考图扩展名（按优先级）
REF_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def find_ref(folder: Path, stem: str = "base") -> Path | None:
    """
    在目录里找参考图，【不写死扩展名】。

    ============ 为什么需要 ============
    2026-12-18：用户把 assets/images/场景/打标室/base.png 换成了 base.jpg。
    如果 harness 里写死 'base.png'，换扩展名就整个链路断掉——
    参考图找不到 → 一致性回退到「全靠 prompt 文字」→ 凳子又画错。

    所以：约定「文件名 stem 固定，扩展名随便」。
    查找顺序按 REF_EXTS 优先级，命中第一个就停。
    """
    if not folder.exists():
        return None
    for ext in REF_EXTS:
        cand = folder / f"{stem}{ext}"
        if cand.exists():
            return cand
    # 兜底：目录里只有一张图就直接用它（允许用户随便改名）
    imgs = sorted(p for p in folder.iterdir()
                  if p.is_file() and p.suffix.lower() in REF_EXTS)
    return imgs[0] if imgs else None


def scene_ref_path() -> Path | None:
    """
    场景参考图。

    ============ 参考图分工（2026-12-18 实测确立）============

    【房间参考图】（assets/images/场景/打标室/房间参考图.jpg）
        → 只负责：房间布局 + 画风 + 光线
        → 里面【没有角色、没有凳子】
    【角色参考图】（assets/images/角色/{角色名}/base.*）
        → 只负责：角色本体造型
    【凳子】
        → 完全交给 prompt 的【凳子清单】

    为什么必须这么分工（实测）：
      · 用带角色的 base.jpg 当参考图 → MiniMax 被画成坐在橙色扶手椅上
        （base.jpg 里就是扶手椅），凳子颜色也照抄参考图
      · 在 prompt 里显式否定（「不要照抄参考图里的凳子颜色」）→ 效果有限
      · 让 AI 修正 base.jpg → 修不动，角色位置反而乱
      · 改用【无角色无凳子】的房间参考图 → 五把凳子的颜色和位置一次全对

    房间参考图由 pipeline/scene_ref_tool.py 生成。
    """
    folder = ROOT / "assets" / "images" / "场景" / "打标室"
    # 优先房间参考图（无角色无凳子）
    for ext in REF_EXTS:
        cand = folder / f"房间参考图{ext}"
        if cand.exists():
            return cand
    # 没有就退回基准图（会有凳子污染，但至少房间是对的）
    return find_ref(folder)


def role_ref_path(cid: str) -> Path | None:
    """角色参考图（assets/images/角色/{角色名}/base.*）"""
    return find_ref(ROLE_REF_DIR / cid)


def ref_paths_for_shot(cfg: dict, shot: dict, episode_dir: Path | None = None,
                       is_tail: bool = False) -> list:
    """
    算出这个镜头该传哪些参考图（返回存在的路径列表）。

    ============ 首帧 ============
    房间参考图 + 本镜入画角色的立绘。
    角色立绘必须传：它是角色本体造型的唯一权威来源。

    ============ 尾帧（2026-12-18 实测修正）============
    【只传本镜首帧】，最多再带一张房间参考图，【绝不传角色立绘】。

    为什么尾帧不能传角色立绘：
      实测 001 尾帧，智谱清言的脑子被画成【银色金属球】——
      因为角色立绘 base.png 里它的头本来就是银色的，
      尾帧一旦把它当参考，模型就照抄银色，把首帧里正确的米白圆脸覆盖掉。
      （首帧的「参考图纠偏」段能纠偏，但尾帧的纠偏段反而会变成
        「参考图里是银色」这句反向诱导，害处大于好处。）

    为什么尾帧以首帧为唯一权威：
      尾帧的任务只有三个变化——嘴部开合、道具状态、特效强度。
      其余全部锁死。首帧已经把构图/造型/凳子颜色全定好了，
      直接以首帧为图生图的基准，是唯一能保证「只变该变的」的做法。
    """
    out = []

    # 1) 尾帧 → 本镜首帧（最强的锚，且是唯一权威）
    if is_tail:
        if episode_dir:
            first = episode_dir / (shot.get("文件夹") or "") / "首帧.jpg"
        else:
            first = None
        if first and first.exists():
            out.append(first)
            # 尾帧有首帧就够了，房间图是冗余的（首帧里已有房间）
            return out

    # 2) 基准场景图（扩展名自动探测）
    base = scene_ref_path()
    if base:
        out.append(base)

    # 3) 角色参考图（只取入画的主角 + 邻座，扩展名自动探测）
    for cid in (shot.get("角色") or []):
        r = role_ref_path(cid)
        if r:
            out.append(r)

    return out


def load_episode(topic: str) -> dict:
    """本集配置 config/剧集/{题目}.yaml"""
    path = EPISODES_DIR / f"{topic}.yaml"
    if not path.exists():
        raise SystemExit(
            f"❌ 找不到单集配置：{path}\n"
            f"   每集一个 YAML，复制 config/剧集/_模板.yaml 改题目即可"
        )
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not data.get("镜头"):
        raise SystemExit(f"❌ {path} 里没有「镜头」段")
    return data


def merge_shots(cfg: dict, episode: dict) -> list:
    """
    本集镜头表 + 空间规则库的默认值，合成引擎要用的镜头列表。
    episode 里的镜头字段优先，镜头规则.yaml 的景别默认挂接作为兜底。
    """
    out = []
    for shot in episode["镜头"]:
        s = dict(shot)
        s.setdefault("特效_首帧", "无")
        s.setdefault("特效_尾帧", "无")
        s.setdefault("特效", None)
        s.setdefault("挂接", None)
        s.setdefault("挂接说明", "")
        s.setdefault("站姿", False)
        s.setdefault("机位", None)
        s.setdefault("镜头运动", None)
        s.setdefault("节奏档位", None)
        out.append(s)
    return out


def build_seat_index(cfg: dict) -> dict:
    """
    角色 → 座位信息

    ⚠️ 凳子颜色以【角色层的应援色】为准（config/角色/*.yaml 的 应援色.凳子颜色），
    镜头规则.yaml 里写的只是备份值。这样改一个角色的应援色，
    凳子、字幕、特效、氛围光四处自动同步，不用改第二个文件。
    """
    idx = {s["角色"]: dict(s) for s in cfg["座位"]}
    for ident, seat in idx.items():
        c = support_color(ident) or {}
        if c.get("凳子颜色"):
            seat["凳子颜色"] = c["凳子颜色"]
        if c.get("凳子描述"):
            seat["凳子描述"] = c["凳子描述"]
    return idx


def stool_clause(cfg: dict, shot: dict, hook: dict, shot_size: str) -> str:
    """
    ⭐ 凳子清单段——把本镜每一把凳子的「颜色 + 横向坐标 + 纵深」钉死。

    ============ 为什么需要这一段（2026-12-18 踩坑）============

    003 那集的凳子乱了：
      · 豆包那把【朱砂红】凳子根本没出现（她被裁在画面边缘，凳子更靠外）
      · 中间那把空凳（本来是月之暗面的月白原木）渲染成了【橙棕色】
      · 整体看不出谁坐哪

    根因：之前凳子的信息是【零散】写在各个段落里的——
    「主角坐在自己的小圆凳上」「邻座 X 坐在朱砂红的独立小圆凳上」——
    没有一处把「本镜有几把凳子、各是什么颜色、在画面什么位置」列全。
    模型只能自己发挥。

    现在这里统一列一张清单，带：
      · 凳子颜色（写死，来自应援色）
      · 横向坐标（画面宽度的百分之几）—— 解决「位置」
      · 纵深（远/中/近）—— 解决「谁在前谁在后」
      · 归属（谁的凳子 / 是不是空的）

    ⚠️ 坐标是这个项目「屋子俯视图」的文字版。
    ⚠️ 2026-12-18：GenerateImage 现在支持参考图了（实测房间/角色能逐像素复刻），
       但参考图【不保证每把凳子的颜色和位置】——凳子仍要靠这份清单钉死。
    """
    seat_idx = build_seat_index(cfg)
    back = shot.get("拍摄方向", "正面") == "背镜头"
    x_key = "背镜头X" if back else "正面X"

    # 本镜入画的角色
    in_frame = list(shot.get("角色") or [])
    if not in_frame:
        return ""

    speaker = shot.get("说话人")
    standing = bool(shot.get("站姿"))
    is_closeup = shot_size in ("特写", "中景")

    # ---------- 位置怎么写 ----------
    # 全景/大全景：镜头看得见整排凳子 → 用【百分比坐标 + 纵深】钉死
    # 特写/中景  ：镜头只框住主角和紧邻 → 座位表的绝对 X 会误导模型
    #              （豆包在全景是 50%，特写里她却被裁在画面左边缘）
    #              所以改成【画面最左边缘 / 最右边缘 / 主角脚下】这种
    #              画面里真实存在的位置描述。
    left_ids, right_ids = [], []
    if is_closeup and speaker:
        if not hook:
            hook = resolve_hook(cfg, shot, shot_size)
        left_ids, right_ids = neighbors_in_front_view(
            cfg, speaker, hook.get("画面左挂接", 0), hook.get("画面右挂接", 0)
        )

    # 站姿主角的空凳：必须落在【构图锚点给的主角 X】正下方，
    # 否则模型会把空凳随便丢在画面别处（003 实测：空凳跑到 35% 处，
    # 而主角在 64%，看起来像邻座的凳子）。
    def _anchor_x(cid):
        anchors = cfg.get("构图锚点", {})
        a = anchors.get(cid) or {}
        pos = a.get("位置", "")
        m = re.search(r"画面宽度的\s*(\d+)%", pos)
        return int(m.group(1)) if m else None

    def _pos_text(cid, x, depth):
        if not is_closeup:
            return f"——在画面宽度约{x}%处，纵深{depth}层（越远越靠画面上方）"
        if cid == speaker:
            if standing:
                ax = _anchor_x(cid)
                at = (f"在画面宽度约{ax}%处、地板上、主角【身后偏侧一点】的位置"
                      if ax is not None else "在主角身后偏侧一点的地板上")
                return (f"——{at}；主角是【站在地板上】的，"
                        f"她的双脚踩在地板上、绝对不能踩在凳子上；"
                        f"这把凳子【完整地出现在画面里】、凳面是空的、"
                        f"凳子上没有人也没有任何东西，"
                        f"它和主角是【一站一坐两件独立的东西】，不是她脚下的台座")
            return ("——在主角【正下方】，被主角的身体挡住大半，"
                    "只露出凳面边缘的一圈颜色")
        if cid in left_ids:
            return ("——在画面【最左边缘】，跟着左边的邻座一起被画面裁掉，"
                    "只露出【一小角凳面】，绝对不要画出完整的凳子、"
                    "不要画出凳腿、不要在画面里出现第二把凳子")
        if cid in right_ids:
            return ("——在画面【最右边缘】，跟着右边的邻座一起被画面裁掉，"
                    "只露出【一小角凳面】，绝对不要画出完整的凳子、"
                    "不要画出凳腿、不要在画面里出现第二把凳子")
        return "——在画面边缘"

    lines = []
    wrong_lines = []
    for cid in in_frame:
        s = seat_idx.get(cid) or {}
        color = s.get("凳子颜色", "")
        x = s.get(x_key, "")
        depth = s.get("纵深", "")
        feat = s.get("凳子特征", "")
        wrong = s.get("凳子错色", "")
        if not color:
            continue
        lines.append(
            f"· {cid}的{color}小圆凳（{feat}）"
            f"{_pos_text(cid, x, depth)}"
        )
        if wrong:
            wrong_lines.append(f"  · {cid}的凳子绝对不能是{wrong}")

    # 站姿的主角：她的凳子空着（不重复列，只在原条目上标注）
    if standing and speaker in seat_idx:
        s = seat_idx[speaker]
        for i, ln in enumerate(lines):
            if ln.startswith(f"· {speaker}的"):
                lines[i] = ln + ("；⚠️ " + speaker + "现在是【站着】的，"
                                 "这把凳子【空着无人坐】，"
                                 "是本镜唯一一把空凳子")
                break

    if not lines:
        return ""

    out = ["[凳子清单]", "本镜出现的凳子只有下面这些，每一把的颜色和位置都必须画对："]
    # ⚠️ 2026-12-18：参考图【分工】之后，房间参考图里已经没有凳子了，
    #    所以凳子的颜色/形态完全由这份清单决定。
    #    （旧版 base.jpg 里凳子是错的颜色——MiniMax 米白、智谱橙棕——
    #      这条约束保留作为兜底：如果参考图里又出现了凳子，以清单为准。）
    out.append("⚠️ 凳子的【颜色】和【位置】一律以这份清单为准。"
               "参考图里凳子的颜色只是示意、经常是不对的，"
               "绝对不要照抄参考图里凳子的颜色；"
               "每把凳子都要按下面写明的颜色重新上色")
    out += lines
    out.append(f"· 本镜一共 {len(lines)} 把小圆凳（"
               f"{'、'.join(f'{c}的{seat_idx.get(c, {}).get('凳子颜色', '')}' for c in in_frame if c in seat_idx)}），"
               f"全部是「独立的小圆凳（矮木凳，圆凳面，四条短腿）」，"
               f"彼此分开不连接；不允许出现清单之外的凳子，"
               f"也不允许把某把凳子画成别的颜色")
    # ⚠️ 2026-12-18：有了参考图之后反而多出一个坑——
    #    旧版 base.png 里五个角色坐的是【扶手椅/沙发】，参考图会把这个形态带进来，
    #    实测智谱和 MiniMax 被画成坐在橙色扶手椅上（凳面还不是应援色）。
    #    （用户后来把 base 换成了「角色坐小圆凳」的版本，但约束保留作为兜底。）
    #    所以凳子的【形态】必须显式否定掉参考图里的样子。
    out.append("· ⭐ 凳子的【形态】必须是：【没有任何靠背、没有扶手、没有椅背的矮木凳】，"
               "只有一个圆形凳面 + 四条短腿。"
               "绝对不能画成扶手椅、靠背椅、沙发、单人椅、转椅或任何有靠背的椅子；"
               "参考图里角色所坐的椅子【不要】照抄，本镜他们坐的是小圆凳")
    out.append(f"· 画面里【总共只能有 {len(lines)} 把凳子】，"
               f"一把都不许多；邻座的凳子被画面边缘裁掉后"
               f"只允许露出一个小角，不允许再画出第二把同样的凳子")
    if wrong_lines:
        out.append("· 每把凳子的【禁止色】（模型最容易画错的就是这几色）：")
        out += wrong_lines
    out.append("· 每把凳子的【颜色】和【位置】都以上面清单为准，"
               "不许挪位置、不许换颜色、不许把两把凳子画到同一个位置")
    out.append("· 五把凳子的颜色必须两两能分辨，观众一眼能数出这是几把凳子、"
               "分别是谁的凳子")
    out.append("")
    return "\n".join(out)


def build_shot_size(cfg: dict, name: str) -> dict:
    return cfg["景别"][name]


# ============================================================
# 机位解析
#
# 集配置里写「机位: 双人_平视」或「机位: {主体数量: 双人, 角度: 侧面}」，
# 这里查表得到完整的机位描述、主体数量、摄影角度。
# ============================================================

def resolve_camera(cam: dict, shot: dict) -> dict:
    """
    解析本镜头的机位。

    优先级：
      1. 镜头自带「机位」字段（可以写机位表的名字，也可以写 {主体数量, 角度}）
      2. 景别默认：按景别推主体数量（特写→单人，中景→双人，全景→四人，大全景→五人）

    返回 {名称, 主体数量, 角度, 描述}
    """
    table = cam.get("机位表", {}) if cam else {}

    spec = shot.get("机位")
    if isinstance(spec, str) and spec in table:
        item = table[spec]
        return {
            "名称": spec,
            "主体数量": item.get("主体数量", ""),
            "角度": item.get("角度", ""),
            "描述": item.get("描述", ""),
        }

    if isinstance(spec, dict):
        count = spec.get("主体数量", "")
        angle = spec.get("角度", "")
        # 尝试在机位表里找匹配的组合
        for name, item in table.items():
            if item.get("主体数量") == count and item.get("角度") == angle:
                return {"名称": name, "主体数量": count,
                        "角度": angle, "描述": item.get("描述", "")}
        return {"名称": f"{count}_{angle}", "主体数量": count, "角度": angle,
                "描述": spec.get("描述", "")}

    # 兜底：按景别推主体数量
    size = shot.get("景别", "特写")
    fallback = {
        "特写": ("单人", "平视"),
        "中景": ("双人", "平视"),
        "全景": ("四人", "平视"),
        "大全景": ("五人", "平视"),
    }.get(size, ("单人", "平视"))
    count, angle = fallback
    for name, item in table.items():
        if item.get("主体数量") == count and item.get("角度") == angle:
            return {"名称": name, "主体数量": count,
                    "角度": angle, "描述": item.get("描述", "")}
    return {"名称": f"{count}_{angle}", "主体数量": count, "角度": angle, "描述": ""}


def camera_clause(cam: dict, shot: dict, resolved: dict, hook: dict) -> str:
    """
    生成机位描述段。

    包含：主体数量（画面里有几个人）、摄影角度（从哪儿看）、
    实际入画的人是谁（按挂接算）、对话感处理（视线错位）。
    """
    if not cam:
        return ""

    out = ["[机位]"]
    count = resolved.get("主体数量", "")
    angle = resolved.get("角度", "")

    # 数量说明
    if count and count in cam.get("主体数量", {}):
        info = cam["主体数量"][count]
        out.append(f"画面主体数量：{count}——{info.get('说明', '')}。")
        out.append(f"信息量：{info.get('信息量', '')}。")

    # 角度说明
    if angle and angle in cam.get("角度", {}):
        a = cam["角度"][angle]
        out.append(f"摄影角度：{angle}——{a.get('描述', '')}。")
        out.append(f"情绪：{a.get('情绪', '')}。观众关系：{a.get('观众关系', '')}。")

    # 机位表的具体描述
    if resolved.get("描述"):
        out.append(resolved["描述"])

    # 对话感（两人以上才需要）
    if count in ("双人", "三人", "四人") and cam.get("对话感"):
        d = cam["对话感"]
        out.append("对话感：" + d["原则"][0] + "；" + d["原则"][1])

    out.append("")
    return "\n".join(out)


def movement_clause(cam: dict, shot: dict) -> str:
    """
    镜头运动描述段。

    运动 = 从一个机位运动到另一个机位。
    集配置里写「镜头运动: 横移」或「镜头运动: {类型: 推近, 目的: 情绪上扬}」。
    """
    mv = shot.get("镜头运动")
    if not mv or not cam:
        return ""

    moves = cam.get("镜头运动", {})

    if isinstance(mv, str):
        name, purpose = mv, ""
        if name in cam.get("运动路线", {}):
            route = cam["运动路线"][name]
            purpose = route.get("目的", "")
            path = route.get("路径", "")
        else:
            path = ""
    elif isinstance(mv, dict):
        name = mv.get("类型", "")
        purpose = mv.get("目的", "")
        path = mv.get("路径", "")
    else:
        return ""

    item = moves.get(name)
    if not item:
        return ""

    out = ["[镜头运动]", f"运镜方式：{name}——{item.get('描述', '')}。"]
    if item.get("幅度"):
        out.append(f"幅度：{item.get('幅度')}。")
    if item.get("适用"):
        out.append(f"适用：{item.get('适用')}。")
    if path:
        out.append(f"机位路径：{path}。")
    if purpose:
        out.append(f"叙事目的：{purpose}。")
    out.append("⚠️ 运镜必须平滑连续，不能有跳切、不能改变房间布局、不能改变角色造型。")
    out.append("")
    return "\n".join(out)


def rhythm_clause(cam: dict, shot: dict) -> str:
    """节奏档位提示——让观众感觉得到这一镜在全集中的位置"""
    tier = shot.get("节奏档位")
    if not tier or not cam:
        return ""
    tiers = cam.get("节奏档位", {})
    if tier not in tiers:
        return ""
    t = tiers[tier]
    return "\n".join([
        "[节奏]",
        f"这一镜处于本集的「{tier}」阶段：{t.get('特点', '')}",
        f"作用：{t.get('作用', '')}",
        "",
    ])


def ordered_seats(cfg: dict) -> list:
    """按【背镜头从左到右】排序的座位列表"""
    return sorted(cfg["座位"], key=lambda s: s["序号"])


def screen_order(cfg: dict) -> list:
    """
    正面镜头的画面顺序（从左到右）。
    正面 = 背镜头座次的镜像：序号越大越靠画面左。
    """
    return list(reversed(ordered_seats(cfg)))


def neighbors_in_front_view(cfg: dict, char_id: str, left_n: int, right_n: int):
    """
    计算正面镜头里，主角【画面左/右】各挂接的几个邻座是谁。

    正面画面顺序：minimax → zhipuqingyan → doubao → kimi → deepseek
    所以画面左边 = 背镜头序号更大的方向。
    """
    order = screen_order(cfg)
    ids = [s["角色"] for s in order]
    if char_id not in ids:
        return [], []
    i = ids.index(char_id)
    left = ids[max(0, i - left_n):i] if left_n > 0 else []
    right = ids[i + 1:i + 1 + right_n] if right_n > 0 else []
    return left, right


def resolve_hook(cfg: dict, shot: dict, shot_size: str) -> dict:
    """
    解析本镜头的挂接配置。
    优先级：镜头自带 挂接 字段 > 景别默认 挂接配置。
    """
    size = build_shot_size(cfg, shot_size)
    default = size.get("挂接配置", {"画面左挂接": 0, "画面右挂接": 0})

    hook = shot.get("挂接")
    if hook is None:
        hook = default
    if isinstance(hook, str):
        # 挂接组合名称
        for combo in cfg.get("挂接组合", []):
            if combo["名称"] == hook:
                hook = combo
                break
    return {
        "画面左挂接": int(hook.get("画面左挂接", 0)),
        "画面右挂接": int(hook.get("画面右挂接", 0)),
        "挂接说明": shot.get("挂接说明", ""),
    }


def neighbor_reactions(cfg: dict, char_ids: list, shot: dict) -> str:
    """
    邻座反应：画面边缘的邻座不能像静止道具，要从各自的「邻座反应」池里
    抽一条带态度的动作（用 镜头号+角色 做种子，同一镜头首尾帧一致，
    不同镜头换一条）。
    """
    if not char_ids:
        return ""
    roles = load_roles()
    seq = shot.get("序号", 0)
    out = []
    for cid in char_ids:
        pool = ((roles.get(cid) or {}).get("镜头") or {}).get("邻座反应") or []
        if pool:
            rng = random.Random(f"{seq}-{cid}")
            out.append(f"{cid}：{rng.choice(pool)}")
        else:
            out.append(f"{cid}：微微侧头看向说话人，表情跟着变化，不要像静止的摆设")
    return "；".join(out) + "。"


def neighbor_clause(cfg: dict, seat: dict, shot_size: str, hook: dict,
                    shot: dict | None = None) -> str:
    """
    生成邻座挂接描述。
    画面左邻 = 正面镜头里出现在画面左边缘的角色。

    ⚠️ 邻座不能只用「角色简写」——那会让模型把天平精灵画成灰色人形。
       这里每个邻座都拼上完整的「角色长相」+「邻座识别要点」，
       并显式禁止替换成普通人形角色。
    """
    if shot_size == "大全景":
        # 五人全景也要有反应：背影也能看出谁在点头、谁在晃肩
        # （没人说话的铺陈镜头不动，保持"五个角色一动不动坐着"）
        if shot is None or not shot.get("说话人"):
            return ""
        return ("全员反应：画面里的每个角色都要有轻微的身体动作"
                "（点头、歪头、晃肩、抬手），不能像静止的人偶。")

    short = cfg["角色简写"]
    looks = cfg.get("角色长相", {})
    tips = cfg.get("邻座识别要点", {})
    size = build_shot_size(cfg, shot_size)
    parts = []

    left, right = neighbors_in_front_view(
        cfg, seat["角色"], hook["画面左挂接"], hook["画面右挂接"]
    )

    if shot_size == "全景":
        mode = "完整入画（全身可见，坐在自己的小圆凳上）"
    elif shot_size == "中景":
        mode = "露出半边身子（从画面边缘切入，只看到一半，坐在自己的小圆凳上）"
    else:  # 特写
        mode = "只在画面边缘露出半个身子和一部分脸（轻微虚化，能看出表情和坐在小圆凳上）"

    seat_idx = build_seat_index(cfg)

    def _neighbor_desc(c: str) -> str:
        full = looks.get(c, short[c])
        tip = tips.get(c, "")
        stool = seat_idx.get(c, {}).get("凳子颜色", "")
        stool_s = f"，坐在{stool}的独立小圆凳上" if stool else ""
        return f"{short[c]}——{full}{stool_s}" + (f"（{tip}）" if tip else "")

    if left:
        parts.append(f"画面左边缘{mode}：" + "；".join(_neighbor_desc(c) for c in left))
    if right:
        parts.append(f"画面右边缘{mode}：" + "；".join(_neighbor_desc(c) for c in right))

    if not parts:
        return "画面里只有主角一个人，没有其他角色入画。"

    out = "邻座挂接：" + "；".join(parts) + f"。（景别规则：{size['邻座处理']}）"
    out += ("\n邻座身份锁定：以上邻座必须是同一批角色本人——按各自的本体造型画，"
            "只允许被画面边缘裁掉一部分，不允许替换成普通人形角色，也不允许新增或减少角色。")
    if hook.get("挂接说明"):
        out += f"\n挂接说明：{hook['挂接说明']}。"
    if shot is not None and shot.get("说话人"):
        react = neighbor_reactions(cfg, left + right, shot)
        if react:
            out += ("\n邻座反应（边缘的邻座必须跟着说话内容做态度动作，"
                    "不能像静止的道具）：" + react)
    return out


def identity_lock_clause(cfg: dict, shot: dict, shot_size: str, hook: dict) -> str:
    """
    [角色锁定] ——把本镜入画的每个角色（主角 + 邻座）的完整外形逐条再锁一遍。
    治的是「邻座被画成普通灰人」「尾帧换发型/道具消失」这类漂移。
    """
    if shot.get("拍摄方向", "正面") == "背镜头":
        return ""
    speaker = shot.get("说话人")
    if not speaker:
        return ""
    seat = build_seat_index(cfg)[speaker]
    looks = cfg.get("角色长相", {})
    tips = cfg.get("邻座识别要点", {})
    feats = cfg.get("角色不可变特征", {}) or {}
    # 角色形象禁区（负向描述）：防「画成别的东西」
    # 2026-12-18 实测：005 尾帧里智谱的米白圆脸被画成了冰淇淋甜筒。
    # 正面描述挡不住，必须显式写「不能画成什么」。
    bans = cfg.get("角色形象禁区", {}) or {}

    def _feat(c: str) -> str:
        """把该角色的不可变特征写成一段硬约束（颜色必须写死）"""
        items = feats.get(c) or []
        return "；必须逐项画成：" + "、".join(items) if items else ""

    def _ban(c: str) -> str:
        """把该角色的负向清单写成硬约束"""
        items = bans.get(c) or []
        if not items:
            return ""
        return "；⚠️ 形象禁区：" + "；".join(items)

    line = [f"· 主角 {speaker}（画面{seat['正面镜头位置']}）：{looks.get(speaker, '')}"
            + (f"（{tips[speaker]}）" if tips.get(speaker) else "")
            + _feat(speaker) + _ban(speaker)]
    if shot_size != "大全景":
        left, right = neighbors_in_front_view(
            cfg, speaker, hook["画面左挂接"], hook["画面右挂接"]
        )
        for side, ids in (("画面左边缘", left), ("画面右边缘", right)):
            for c in ids:
                cseat = build_seat_index(cfg).get(c, {})
                stool = cseat.get("凳子颜色", "")
                stool_s = f"，坐在{stool}的独立小圆凳上" if stool else ""
                line.append(
                    f"· 邻座 {c}（{side}，按景别只露出一部分）：{looks.get(c, '')}{stool_s}"
                    + (f"（{tips[c]}）" if tips.get(c) else "")
                    + _feat(c) + _ban(c)
                )
    out = ["[角色锁定]",
           "本镜每个入画角色都必须严格按各自本体造型画，位置、服饰、配色、本体结构锁定不变；"
           "不能被替换成普通人形角色，不能少画不能多画。",
           "⚠️ 下面列出的不可变特征（本体颜色、配件颜色、材质）必须逐项照抄，"
           "任何一项颜色画错都算画错——尤其别把黑框画成银框、把深蓝画成浅蓝；",
           "⚠️ 每条角色后面的【形象禁区】同样必须遵守："
           "那是模型最容易画错成的东西，画错成禁区里的东西就算画错。"]
    out += line
    out.append("")
    return "\n".join(out)


def background_clause(seat: dict) -> str:
    return f"背景：{seat['背景描述']}。"


def ref_correction_clause(cfg: dict, shot: dict | None = None) -> str:
    """
    参考图纠偏段——把「参考图里长这样、但配置要求是那样」的地方显式否定掉。

    ============ 为什么需要 ============
    2026-12-18：有了参考图之后，模型会【照抄参考图里的样子】，
    哪怕那样子和配置冲突。实测（用 base.jpg 生成 001 首帧）：
      · MiniMax 被画成坐在橙色扶手椅上（base.jpg 里就是扶手椅）
      · 智谱清言的脑袋是银色金属（角色参考图里就是银色的）
        而配置要求的是米白色奶油色圆脸

    这些偏差模型不会自己纠正，只能写进 prompt 否定掉。
    维护方式见 config/镜头规则.yaml → 空间铁律.参考图已知偏差。

    ============ 只输出本镜相关的条目 ============
    条目里的「目标」如果带了角色名（如「智谱清言的脑袋」），
    而这个角色不在本镜入画名单里 → 这条纠偏跟本镜无关，跳过。
    否则会出现「002 镜（没有智谱）却在纠正智谱的脑袋」这种噪音。
    """
    dev = (cfg.get("空间铁律") or {}).get("参考图已知偏差") or {}
    items = dev.get("条目") or []
    if not items:
        return ""

    in_frame = set(shot.get("角色") or []) if shot else set()
    # 已知角色名（从配置的角色长相段拿）
    known = set(cfg.get("角色长相") or {})
    picked = []
    for it in items:
        target = it.get("目标", "")
        # 目标里出现的角色名，如果本镜没这个角色 → 跳过
        mentioned = [c for c in known if c in target]
        if shot and mentioned and not (set(mentioned) & in_frame):
            continue
        picked.append(it)

    if not picked:
        return ""

    out = ["[参考图纠偏]",
           "⚠️ 参考图里有几处和本镜要求不一致，以【下面的文字要求】为准，"
           "不要照抄参考图里的样子："]
    for it in picked:
        out.append(f"· {it.get('目标', '')}："
                   f"参考图里是「{it.get('参考图里是', '')}」，"
                   f"但本镜【必须】画成「{it.get('应该是', '')}」，"
                   f"绝对不要画成参考图里的样子")
    out.append("")
    return "\n".join(out)


def space_rules_clause(cfg: dict, shot: dict, seat: dict) -> str:
    """
    空间铁律段——每个正面镜头都要重复声明：
    凳子数量、朝向规则、禁止面对面。
    """
    rules = cfg["空间铁律"]
    chair = rules["座椅"]
    face = rules["朝向"]
    sit = rules["坐站"]

    out = ["[空间规则]", f"座椅：{chair['类型']}。"]

    # 形态禁止：参考图里角色坐的是扶手椅，会污染凳子形态
    if chair.get("形态禁止"):
        out.append(f"⚠️ {chair['形态禁止']}")

    # 数量约束要跟本镜的实际入画凳子数对上：
    # 全景/大全景 = 屋里一共五把；特写/中景 = 只框住镜头里的那几把。
    # 写死「只能出现这五把」会和特写的凳子清单打架（003 只画 3 把）。
    size = shot.get("景别", "特写")
    if size in ("全景", "大全景"):
        out.append(f"{chair['数量约束']}")
    else:
        out.append(f"本镜只框住本镜角色和他们各自的凳子，"
                   f"画面外还有别的凳子但【不要】画进来；"
                   f"画面里出现的凳子数量必须和上面[凳子清单]完全一致，"
                   f"一把不多一把不少")
    out.append(f"间距：{chair['间距']}。")

    char_id = shot.get("说话人")
    standing = bool(shot.get("站姿"))
    if standing:
        out.append(
            f"坐站：主角这场是【站着】的（{shot.get('站姿说明', '')}），"
            f"她的双脚踩在地板/地毯上，绝对不能踩在凳面上；"
            f"她自己的小圆凳立在她身侧的地板上、凳面空着没人坐。"
        )
    else:
        out.append("坐站：主角坐在自己的小圆凳上，身体朝向投影幕方向。")

    out.append(f"朝向：{face['基准朝向']}。{face['扭头规则']}。{face['禁止']}。")

    if char_id and char_id in rules.get("角色专属", {}):
        out.append(f"主角专属：{rules['角色专属'][char_id]}。")

    out.append("")
    return "\n".join(out)


def anchor_clause(cfg: dict, shot: dict) -> str:
    """
    定量构图锚点——把主体的位置和大小用百分比钉死。
    首尾帧用完全相同的坐标串 → 两帧构图自然对齐。
    """
    anchors = cfg.get("构图锚点", {})
    if shot.get("拍摄方向", "正面") == "背镜头":
        a = anchors.get("五人合影")
    else:
        a = anchors.get(shot["说话人"])
    if not a:
        return ""
    text = f"构图锚点（必须精确遵守）：{a['位置']}；{a['尺度']}。"
    if shot.get("站姿"):
        text += (" 站姿：主体下端是【双脚踩在地面/地毯上】，"
                 "绝对不能是坐在凳子上、也绝对不能是踩在凳面上；"
                 "她自己的空凳子立在她身侧的地板上。")
    return text


def support_color_clause(shot: dict) -> str:
    """
    应援色段——把角色的代表色写进 prompt。

    凳子、氛围光、特效都按应援色走，观众一眼认出是谁。
    字幕颜色不进图像 prompt（字幕在剪映里加），但这里也写上，
    方便特效/光晕跟字幕色一致。
    """
    ident = shot.get("说话人")
    if not ident:
        return ""
    c = support_color(ident)
    if not c:
        return ""

    out = ["[应援色]"]
    out.append(f"主角应援色：主色 {c.get('主色', '')}，辅助色 {c.get('辅助色', '')}，"
               f"强调色 {c.get('强调色', '')}。")
    if c.get("凳子描述"):
        out.append(f"主角的凳子：{c['凳子描述']}。")
    if c.get("氛围光"):
        out.append(f"主角身上带的氛围光：{c['氛围光']}（{c.get('氛围光代码', '')}），"
                   f"只轻微染在角色边缘，不要盖过角色本体颜色。")
    if c.get("特效颜色"):
        out.append(f"特效颜色：{c['特效颜色']}（{c.get('特效代码', '')}），"
                   f"字幕颜色也用 {c.get('字幕颜色', '')}（{c.get('字幕代码', '')}），保持整套视觉统一。")
    out.append("")
    return "\n".join(out)


def common_block(cfg: dict, shot: dict, topic: str, cam: dict = None,
                 is_tail: bool = False) -> str:
    """
    首尾帧【共用段】——逐字复用，绝不允许有差异。
    这是第一层一致性保证。

    is_tail=True 时跳过「参考图纠偏」段（原因见下方注释）。
    """
    seat_idx = build_seat_index(cfg)
    common = cfg["通用"]
    shot_size = shot["景别"]
    size = build_shot_size(cfg, shot_size)
    hook = resolve_hook(cfg, shot, shot_size)
    cam = cam or {}

    out = ["[画风]", common["画风"], ""]

    # ---- 机位（机位库：主体数量 + 摄影角度）----
    resolved = resolve_camera(cam, shot)
    cc = camera_clause(cam, shot, resolved, hook)
    if cc:
        out += [cc.rstrip(), ""]

    # ---- 拍摄方向 + 景别 ----
    mv_name = ""
    if isinstance(shot.get("镜头运动"), str):
        mv_name = shot["镜头运动"]
    elif isinstance(shot.get("镜头运动"), dict):
        mv_name = shot["镜头运动"].get("类型", "")

    out += [
        "[拍摄]",
        shot.get("视角说明", ""),
        f"景别：{shot_size}——{size['画面范围']}",
    ]
    if mv_name in ("固定", "固定_角色动", ""):
        out.append("固定机位，画面稳定无抖动。")
    else:
        out.append("⚠️ 本镜有运镜：机位会移动，画面会有连续位移，但全程保持同一房间、同一角色造型。")
    out.append("")

    # ---- 镜头运动 ----
    mc = movement_clause(cam, shot)
    if mc:
        out += [mc.rstrip(), ""]

    # ---- 节奏 ----
    rc = rhythm_clause(cam, shot)
    if rc:
        out += [rc.rstrip(), ""]

    # ---- 背景 ----
    if shot.get("拍摄方向", "正面") == "背镜头":
        chair = cfg["空间铁律"]["座椅"]
        out += [
            "[背景]",
            "参考图是同一个房间的【上半部分】（幕布、书架、壁炉、窗户、沙发），"
            "请严格沿用它的房间布局、画风、光线，"
            "下半部分请补上木地板和米色地毯。",
            f"温馨的室内房间，木地板、米色墙壁、木质天花板横梁。"
            f"远墙正中央挂着大投影幕（幕布上的内容见本镜「当前帧状态」）。"
            f"远墙左侧是米色双人沙发（空着），远墙右侧是石砌壁炉，柴火在燃烧。"
            f"左墙是高高的木质书架，彩色书籍满满当当。"
            f"右墙是木框大窗户，窗外是绿色草地，窗下有木质矮柜。"
            f"房间中央铺着米色地毯，地毯上摆着{chair['数量']}把{chair['类型']}。",
            "",
        ]
    else:
        seat = seat_idx[shot["说话人"]]
        out += ["[背景]",
                "参考图是同一个房间的【上半部分】，"
                "请严格沿用它的房间布局、画风、光线、材质（书架/壁炉/窗户/墙面色调）。",
                background_clause(seat),
                "（投影幕在相机身后，角色身后只出现上面写的背景；画面里不要画投影幕、白板或屏幕）",
                common["背景静止"], ""]

    # ---- 角色 ----
    if shot.get("拍摄方向", "正面") == "背镜头":
        short = cfg["角色简写"]
        looks = cfg.get("角色长相", {})
        feats = cfg.get("角色不可变特征", {}) or {}
        bans = cfg.get("角色形象禁区", {}) or {}
        seats = ordered_seats(cfg)
        order = "、".join(short[s["角色"]] for s in seats)
        stool_colors = "、".join(s["凳子颜色"] for s in seats)
        chair = cfg["空间铁律"]["座椅"]
        out += [
            "[角色]",
            f"五个角色各自坐在{chair['数量']}把{chair['类型']}上，全部是背影（背对镜头），只能看到后脑勺和背部。",
            f"从画面左到右依次是：{order}。",
            f"他们各自的小圆凳从左到右依次是：{stool_colors}。",
            f"{chair['间距']}。{chair['排列']}。",
            "五个角色横向排开，占满画面中下部。",
            "",
        ]
        # 背镜头的凳子清单（带坐标）
        sc = stool_clause(cfg, shot, hook, shot_size)
        if sc:
            out += [sc]
        # 背镜头也锁特征：背影同样要能认出是谁（帽子颜色、卷轴、天平底座…）
        lock_lines = []
        for s in seats:
            c = s["角色"]
            items = feats.get(c) or []
            if not items:
                continue
            ban = bans.get(c) or []
            ban_s = ("；⚠️ 形象禁区：" + "；".join(ban)) if ban else ""
            lock_lines.append(f"· {c}：{looks.get(c, '')}；必须逐项画成："
                              + "、".join(items) + ban_s)
        if lock_lines:
            out += [
                "[角色锁定]",
                "虽然只拍背影，但每个人的本体配色必须和正脸镜头完全一致，"
                "不许在这个镜头里换颜色（比如黑框眼镜不能变成银框、深蓝鲸鱼不能变成浅蓝）：",
            ] + lock_lines + [""]

        # ---- 群像小动作：集体呼吸（同频）+ 每人一个招牌动作 ----
        g = cfg.get("群像小动作") or {}
        if g:
            rhythm = g.get("集体节奏")
            if rhythm:
                out += ["[群像呼吸]", rhythm, ""]
            pose_lines = []
            for s in seats:
                c = s["角色"]
                act = g.get(c)
                if act:
                    pose_lines.append(f"· {c}：{act}")
            if pose_lines:
                out += [
                    "[各自小动作]",
                    "每个人做一件符合自己人设的小事，动作幅度都要小、都要能坐着做、彼此不打架：",
                ] + pose_lines + [""]
    else:
        seat = seat_idx[shot["说话人"]]
        standing = bool(shot.get("站姿"))
        scol = support_color(shot["说话人"])
        stool_detail = scol.get("凳子描述", "")
        if standing:
            role_line = (
                f"画面{seat['正面镜头位置']}的位置上，{cfg['角色长相'][shot['说话人']]}"
                f"双脚踩在【地板/地毯】上正站着发言，"
                f"她自己的那把{seat['凳子颜色']}的独立小圆凳立在她【身侧的地板上】、"
                f"凳面是空的没人坐。"
                f"⚠️ 她【不是】站在凳子上、也不是踩在凳面上，"
                f"凳子在她脚边的地上，和她是分开的两件东西。"
            )
        else:
            role_line = (
                f"画面{seat['正面镜头位置']}有一把{seat['凳子颜色']}的独立小圆凳，"
                f"凳上坐着{cfg['角色长相'][shot['说话人']]}。"
            )
        out += [
            "[角色]",
            role_line,
            f"这个角色在五人座位的第{seat['序号']}号位"
            f"（背镜头视角的{seat['背镜头位置']}，正面镜头里在画面{seat['正面镜头位置']}）。",
        ]
        if stool_detail:
            out.append(f"凳子细节：{stool_detail}。")
        out += [neighbor_clause(cfg, seat, shot_size, hook, shot), ""]
        # 凳子清单（带坐标 + 纵深）
        sc = stool_clause(cfg, shot, hook, shot_size)
        if sc:
            out += [sc]
        lock = identity_lock_clause(cfg, shot, shot_size, hook)
        if lock:
            out += [lock]

    # ---- 空间规则（座位数量/朝向/禁止面对面）----
    if shot.get("拍摄方向", "正面") != "背镜头":
        out += [space_rules_clause(cfg, shot, seat_idx[shot["说话人"]])]
    else:
        rules = cfg["空间铁律"]
        chair = rules["座椅"]
        space_out = [
            "[空间规则]",
            f"座椅：{chair['类型']}。{chair['数量约束']}",
            f"间距：{chair['间距']}。{chair['排列']}。",
            f"朝向：{rules['朝向']['基准朝向']}。",
            "所有角色都背对镜头面朝投影幕，只看到背影。",
        ]
        # 形态禁止：参考图里角色坐的是扶手椅，会污染凳子形态
        if chair.get("形态禁止"):
            space_out.append(f"⚠️ {chair['形态禁止']}")
        space_out.append("")
        out += space_out

    # ---- 应援色（凳子/氛围光/特效色）----
    sc = support_color_clause(shot)
    if sc:
        out += [sc.rstrip(), ""]

    # ---- 参考图纠偏（参考图与配置冲突的地方，显式否定掉）----
    # ⚠️ 只给【首帧】输出。尾帧的参考图只有本镜首帧（首帧里已经是正确的米白圆脸），
    #    这时候再写「参考图里是银色金属球」等于反向诱导模型画银色——
    #    实测 001 尾帧智谱清言的脑子就失控成了银色金属球。
    if not is_tail:
        corr = ref_correction_clause(cfg, shot)
        if corr:
            out += [corr.rstrip(), ""]

    # ---- 构图锚点（量化坐标）----
    ac = anchor_clause(cfg, shot)
    if ac:
        out += ["[构图锚点]", ac, ""]

    # ---- 光线 ----
    out += ["[光线]", common["光线"], ""]

    return "\n".join(out)


def diff_block(cfg: dict, shot: dict, frame: str, lines_map: dict, topic: str = "") -> str:
    """
    【差异段】——只有这里允许首尾帧不同。
    这是第一层机制里被刻意隔离出来的变量区。
    """
    is_start = frame == "首帧"
    out = []

    out.append(f"[当前帧状态 — {frame}]")
    state = shot["动作_首帧"] if is_start else shot["动作_尾帧"]
    out.append(state.replace("{题目}", topic))

    eff_key = "特效_首帧" if is_start else "特效_尾帧"
    eff = shot.get(eff_key)
    if eff and eff != "无":
        out.append(f"特效：{eff}")
        # ⚠️ 2026-12-18 实测踩坑：003 尾帧写了「半透明的幽蓝紫色文字引用标记」，
        #    模型就真的画出了「标注规则 第3项」这样的可读文字——
        #    直接违反「无文字水印」这条硬约束。
        #    特效只能是【图形/光效】，不能是文字。
        out.append("⚠️ 特效只画成抽象的图形、光点、光晕、符号，"
                   "绝对不能出现任何可读的文字、汉字、字母、数字或字幕条")

    # 情绪表情：让画面表情跟配音情绪对上（声音和脸不能各说各话）
    sp = shot.get("说话人")
    if sp:
        emo_name, _ = emotion_for_shot(shot)
        emo = emotion_cfg(emo_name)
        out.append(f"情绪表情：{emo_name}——{emo.get('表情', '')}")

    real_line = lines_map.get(f"镜头{shot['序号']}", "")
    if real_line and shot["说话人"]:
        speaker = shot["说话人"]
        # 说清三件事：是谁在说、是对着谁说/是不是画外音、说的具体文本
        if shot.get("拍摄方向", "正面") == "背镜头":
            mode = "画外音（本人不出镜，只闻其声）"
        elif shot.get("说话人说明"):
            mode = shot["说话人说明"]
        else:
            mode = "角色本人开口说话（嘴巴要动）"
        out.append(f"[本镜配音]")
        out.append(f"说话人：{speaker}")
        out.append(f"发声方式：{mode}")
        out.append(f"台词原文：「{real_line}」")
        out.append("（这是本镜头唯一需要配的音，字要念准，一个字都不能改）")

    out.append("")
    return "\n".join(out)


def assemble(cfg: dict, shot: dict, frame: str, topic: str, lines_map: dict,
            cam: dict = None) -> str:
    """
    组装完整 prompt。

    首帧：直接用公共段 + 首帧差异段。
    尾帧：在公共段【前面】加锚定引导语，并在【后面】加差异白名单，
          让模型明确知道"哪些能变、哪些绝对不能变"。
    """
    is_start = frame == "首帧"
    common_text = common_block(cfg, shot, topic, cam, is_tail=not is_start)
    diff_text = diff_block(cfg, shot, frame, lines_map, topic)
    common_cfg = cfg["通用"]

    if is_start:
        head = "\n".join([
            f"【{shot['文件夹']} · 首帧】",
            "",
            "[参考图]",
            "<图片1> 是本房间的参考图，只用它确定【房间布局、画风、光线、材质】，"
            "它里面没有角色、没有凳子。",
            "<图片2> 及之后的图片是本镜入画角色的造型参考图，"
            "只用于确定【角色本体造型、配色、配件】——每个角色对应其中一张，按出场顺序对应。",
            "⚠️ 参考图里角色的【凳子】和【椅子】是示意性的、经常是错的，"
            "凳子一律以【凳子清单】段写的颜色和位置为准。",
            "",
        ])
        tail = "\n".join([
            "[重要约束]",
            "这是首帧。后续的尾帧只能改变三件事：嘴部开合、道具状态、特效强度。"
            "背景、机位、角色位置、角色造型、邻座挂接、画风、光线全部锁死不变。",
            common_cfg["禁止"],
        ])
        return "\n".join(x for x in [head, "", common_text, diff_text, tail] if x.strip())

    # ---- 尾帧：锚定引导语 + 公共段 + 差异段 + 差异白名单 ----
    head = "\n".join([
        f"【{shot['文件夹']} · 尾帧】",
        "",
        "⚠️ 这是【同一场景、同一机位、同一镜头】的后续帧，不是新的一张图。",
        "必须严格复现首帧的画面：完全相同的房间布局、背景元素、角色造型、"
        "角色在画面中的位置、邻座挂接、画风、光线、景别。",
        "在完全相同的画面上，只做下面【允许的差异】里列出的改变，其余一切保持不变。",
        "",
        "[参考图]",
        "⭐ <图片1> 就是【本镜的首帧】——它是你这一张图要直接延续的那一帧，"
        "是唯一的画面基准。",
        "必须以 <图片1> 为底稿，只在它上面改【允许的差异白名单】里列出的那三件事，"
        "其余每一个像素都保持和 <图片1> 一致。",
        "⚠️ <图片1> 里角色的脸、头、配色、道具、凳子颜色和位置都已经定好了，"
        "直接照抄 <图片1> 里画出来的样子，不要重新设计、不要凭印象改画。",
        "",
    ])

    tail = "\n".join([
        "[允许的差异白名单 — 只允许这三项变化]",
        "1. 嘴部开合状态（首帧闭合 → 尾帧微张）",
        "2. 道具状态（书/卷轴/天平等的展开程度、手臂动作进度）",
        "3. 特效强度（首帧无特效 → 尾帧出现指定特效）",
        "",
        "[角色本人不变 — 逐项复现 <图片1>（本镜首帧）]",
        "主角和每个邻座都还是同一批角色：相同的脸型、相同的发型发色、相同的服装配饰、"
        "相同的本体造型与道具（例如天平精灵必须是天平底座 + 两个托盘 + 翻开的蓝书，"
        "月球精灵必须是带陨石坑的银白圆球，鲸鱼/章鱼保持动物本体，不能变成人形角色）。"
        "邻座仍留在首帧的同一侧、露出同样的部分（不能换边、不能消失、不能换成别的角色）。",
        "⚠️ 每个角色的脸/头/本体颜色，一律【照抄 <图片1> 里画出来的那个】，"
        "不要根据任何其他参考图或印象重新设定——"
        "曾经因为多传了一张角色立绘，智谱清言的米白色圆脸就被照抄成了银色金属球。",
        "每一把小圆凳也必须和首帧一模一样：颜色不能变、位置不能变、"
        "空着的凳子必须仍然是空的（不能突然多出人坐）。",
        "",
        "[重要约束]",
        "背景、机位、角色位置、角色造型、邻座挂接、凳子颜色与位置、画风、光线必须与首帧完全一致。"
        "不要重新构图，不要改变角色大小和位置，不要新增或删除任何元素。",
        common_cfg["禁止"],
    ])

    return "\n".join(x for x in [head, common_text, diff_text, tail] if x.strip())


def video_prompt(cfg: dict, shot: dict, topic: str, cam: dict = None) -> str:
    """
    【视频提示词】——唯一允许喂给 GenerateVideo 的 prompt。

    ⚠️ 这里绝对不出现：台词原文、方言/口音描述、[本镜配音] 段、引号对白。
    原因：GenerateVideo 的内容安全审核会被「具体对白文本 / 方言描述」触发
    （code=2001 video security check failed）。配音本来就是 tts_generator
    单独做的（Step 2），视频模型只需要知道「嘴要不要动」。
    """
    common_text = common_block(cfg, shot, topic, cam)
    common_cfg = cfg["通用"]
    out = [
        f"【{shot['文件夹']} · 视频提示词】",
        "",
        "[参考]",
        "严格以<图片1>作为画面起始帧，以<图片2>作为画面结束帧。保持场景、房间布局、"
        "角色造型、配色、画风、机位完全不变。不要切换镜头，不要新增角色，不要改变机位。",
        "⚠️ 本视频必须从 <图片1> 的姿态与构图开始，连续运动到 <图片2> 的姿态与构图结束，"
        "中间平滑连贯、不跳切、不闪切；两帧之间的角色造型、配色、背景、机位必须完全一致。",
        "⚠️ GenerateVideo 调用参数：image_paths=[首帧.jpg, 尾帧.jpg]（数组顺序即 "
        "<图片1>=首帧、<图片2>=尾帧），prompt=本文件全文。",
        "",
        common_text,
        "",
        "[动作]",
        f"起始：{shot.get('动作_首帧', '').replace('{题目}', topic)}",
        f"结束：{shot.get('动作_尾帧', '').replace('{题目}', topic)}",
    ]
    eff = shot.get("特效_尾帧")
    if eff and eff != "无":
        out.append(f"特效：{eff}")
    # 群像呼吸：开场/结尾的背镜头，让五个人一起有生命感地轻轻起伏
    if shot.get("拍摄方向", "正面") == "背镜头":
        g = cfg.get("群像小动作") or {}
        rhythm = g.get("集体节奏")
        if rhythm:
            out.append(f"群像呼吸：{rhythm}")
            acts = [f"{c} {g[c]}" for c in g
                    if c not in ("集体节奏", "备用池") and g.get(c)]
            if acts:
                out.append("各自小动作（都要小、都能坐着做、彼此不打架）：" + "；".join(acts))
    # 情绪表情：视频里角色的表情跟着情绪走（声音有情绪，脸也得有）
    sp = shot.get("说话人")
    if sp:
        emo_name, _ = emotion_for_shot(shot)
        emo = emotion_cfg(emo_name)
        out.append(f"情绪表情：{emo.get('表情', '')}")
    # ⚠️ 凳子清单不在这里重复写——common_block() 里已经带了一份。
    #    （早先在这里再写一次，导致视频提示词出现两份完全一样的[凳子清单]，
    #      浪费 token 还让模型觉得凳子数量翻倍。）
    out.append("")

    # ---- 嘴型：只说「开合」，绝不带台词原文 / 方言 / 引号对白 ----
    has_line = bool((shot.get("台词") or "").strip()) and bool(shot.get("说话人"))
    out.append("[嘴型]")
    if not has_line:
        out.append("本镜头无人说话：画面里的角色嘴巴闭合，保持安静。")
    elif shot.get("拍摄方向", "正面") == "背镜头":
        out.append("本镜头是画外音：画面里的角色嘴巴闭合、保持安静，不要对口型。")
    else:
        out.append("本镜头角色开口说话：嘴巴随说话节奏自然开合，表情和头部有轻微的自然动作。")
    out.append("整段视频保持无声：不要生成任何声音、音乐、音效或人声。")
    out.append("画面里不要出现任何文字、字幕、字母、水印。")

    # ---- ⭐ 运动中保持不变（2026-12-18 加）----
    # 2026-12-18 实测踩坑：005 的首帧眼镜是【黑色圆形镜框】（对的），
    # 但视频里变成了【银色细框、还滑到了头顶】。
    #
    # 原因：image-to-video 会在运动过程中【重绘细节】。
    # 它看到「银色金属天平」，就把整个头也重绘成银色金属，
    # 然后自作主张配了个银框眼镜——首帧是对的，漂的是视频。
    #
    # 所以视频 prompt 里必须显式声明：
    #   · 配件的【位置】不能变（眼镜在眼睛位置，不在头顶）
    #   · 配件的【颜色】不能变（黑框不许变银框）
    #   · 本体结构不能变（米白色的头不许变成金属色）
    feats_all = cfg.get("角色不可变特征", {}) or {}
    video_chars = []
    for c in (shot.get("角色") or []):
        if c in feats_all and c not in video_chars:
            video_chars.append(c)
    if video_chars:
        out.append("")
        out.append("[运动中保持不变]")
        out.append("⚠️ 运动过程中必须保持与首帧【完全一致】的造型细节，"
                   "不允许重新设计角色：")
        for c in video_chars:
            items = feats_all.get(c) or []
            if not items:
                continue
            # 举例要跟这个角色有关，不能对所有角色都举「眼镜」
            if any("眼镜" in i for i in items):
                eg = ("（比如黑色圆框眼镜就一直是黑框、一直戴在眼睛位置，"
                      "不能变成银框、不能滑到头顶）")
            elif any("短发" in i or "头发" in i for i in items):
                eg = "（比如短发就是同一个发型同一个长度，不能在运动中变长变卷）"
            else:
                eg = "（颜色不能变、形状不能变、位置不能变）"
            out.append(f"· {c}：{'、'.join(items)}——{eg}")
        out.append("以上特征在每一帧都必须和首帧一模一样，"
                   "不能因为运动、运镜、光影变化而重新设计。")

    # ---- 凳子在运动中也不能漂 ----
    # 2026-12-18 实测：视频里凳子的颜色会自己变（红凳漂成木色）、
    # 位置会自己挪、空凳会突然多出人坐。所以凳子也要写进「保持不变」。
    seat_idx_v = build_seat_index(cfg)
    stool_lines = []
    for c in (shot.get("角色") or []):
        s = seat_idx_v.get(c) or {}
        col = s.get("凳子颜色", "")
        if not col:
            continue
        stool_lines.append(f"· {c}的{col}小圆凳——颜色不能变、"
                           f"位置不能挪动、不能凭空消失、"
                           f"不能变成别的颜色或别的凳子")
    if stool_lines:
        out.append("\n".join(stool_lines))
        out.append("凳子在整段视频里必须和首帧一模一样："
                   "颜色不能变、位置不能挪、空着的凳子必须一直是空的。")

    out += ["", "[约束]", common_cfg["禁止"], "背景保持静止不变。无文字水印，无镜头转场。", ""]
    text = "\n".join(out)

    # ---- 最后一道保险：删掉任何含禁用词的行（比如机位库里「观众注意力应该在台词上」）----
    banned = load_video_banned()
    if banned:
        text = "\n".join(ln for ln in text.splitlines()
                         if not any(w in ln for w in banned))
    return text


def dialogue_txt(shot: dict, line: str) -> str:
    """
    【台词】——每个镜头文件夹里单独一份，人读 + 喂字幕/配音核对用。

    只放台词相关的信息（谁说的、字幕怎么显示、原文、音色），
    视频 prompt 走的仍是 视频提示词.txt，两者互不干扰。
    """
    head = f"【{shot['文件夹']} · 台词】"
    sp = shot.get("说话人")
    line = (line or "").strip()
    if not sp or not line:
        return "\n".join([head, "", "本镜头无台词。"]) + "\n"
    sub = subtitle_style(sp) or {}
    vf = voice_cfg(sp) or {}
    if shot.get("拍摄方向", "正面") == "背镜头":
        mode = "画外音（本人不出镜，只闻其声）"
    elif shot.get("说话人说明"):
        mode = shot["说话人说明"]
    else:
        mode = "角色本人开口说话（嘴巴要动）"
    name = sub.get("名字") or sp
    emo_name, _ = emotion_for_shot(shot)
    emo = emotion_cfg(emo_name)
    lines = [
        head,
        "",
        f"说话人：{sp}",
        f"字幕显示：{name}：{line}",
        f"台词原文：{line}",
        f"发声方式：{mode}",
        f"配音音色：{vf.get('音色名称', '')}（{vf.get('音色', '')}，"
        f"语速 {vf.get('语速', '')}，音调 {vf.get('音调', '')}）",
        f"情绪：{emo_name}（{emo.get('说明', '')}）",
        f"情绪表情：{emo.get('表情', '')}",
        f"配音文件：配音.wav",
    ]
    return "\n".join(lines) + "\n"


def load_lines(ep: Path) -> dict:
    """从 剧本/台词本.txt 读真实台词，返回 {镜头N: 台词}"""
    import re
    p = ep / "剧本" / "台词本.txt"
    if not p.exists():
        return {}
    out = {}
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(">"):
            continue
        m = re.match(r"^(镜头\d+)\s*\|\s*([^|]+?)\s*\|\s*(.*)$", line)
        if m:
            out[m.group(1)] = m.group(3).strip()
    return out


def generate_all(episode_dir: str, topic: str):
    cfg = load_cfg()
    cam = load_camera()
    episode = load_episode(topic)
    shots = merge_shots(cfg, episode)
    ep = Path(episode_dir)
    lines_map = load_lines(ep)

    total = 0
    for shot in shots:
        folder = ep / shot["文件夹"]
        folder.mkdir(parents=True, exist_ok=True)

        for frame in ("首帧", "尾帧"):
            prompt = assemble(cfg, shot, frame, topic, lines_map, cam)
            (folder / f"{frame}.txt").write_text(prompt, encoding="utf-8")
            total += len(prompt)
            print(f"  ✓ {shot['文件夹']}/{frame}.txt  ({len(prompt)} 字符)")

        # 视频提示词（安全版）：唯一允许喂给 GenerateVideo 的 prompt
        vp = video_prompt(cfg, shot, topic, cam)
        (folder / "视频提示词.txt").write_text(vp, encoding="utf-8")
        total += len(vp)
        print(f"  ✓ {shot['文件夹']}/视频提示词.txt  ({len(vp)} 字符，不含台词/方言)")

        # 台词文本：每个镜头文件夹单独一份，写清是谁在说 + 说了什么
        line = lines_map.get(f"镜头{shot['序号']}", "")
        dx = dialogue_txt(shot, line)
        (folder / "台词.txt").write_text(dx, encoding="utf-8")
        total += len(dx)
        print(f"  ✓ {shot['文件夹']}/台词.txt  ({'有台词' if line else '无台词'})")

    print(f"\n✅ 完成 {len(shots) * 4} 个 prompt/文本，共 {total} 字符")
    print("   LLM token 消耗：≈0（全是模板变量替换）")
    return {"shots": len(shots), "total_prompts": len(shots) * 4, "chars": total}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--episode", required=True)
    p.add_argument("--topic", required=True)
    args = p.parse_args()
    print(f"正在生成《{args.topic}》所有首尾帧 prompt...\n")
    generate_all(args.episode, args.topic)
