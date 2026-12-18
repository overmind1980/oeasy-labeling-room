#!/usr/bin/env python3
# ============================================================
# 单集配置生成器 · 模板 + 骨架  →  config/剧集/{题目}.yaml
#
# 输入：题目 + 随机种子（可选）
# 过程：
#   ① choreo_picker 从机位/运镜/挂接/动作池里抽镜头骨架（0 LLM token）
#   ② _模板.yaml 填基本信息 + 骨架展开成完整镜头结构
#   ③ 写进 config/剧集/{题目}.yaml
#
# 用法：
#   python3 pipeline/config_writer.py --topic 西游记
#   python3 pipeline/config_writer.py --topic 西游记 --seed 42    # 换 seed = 换发言顺序/机位/挂接
#   python3 pipeline/config_writer.py --topic 西游记 --shots 8    # 换镜头数（默认 7）
#
# 这是构建侧第 1 步（写一集配置）。之后再跑：
#   python3 pipeline/episode_builder.py --topic 西游记              # 构建侧第 2 步
# ============================================================

import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.choreo_picker import build_skeleton  # noqa: E402

TEMPLATE = ROOT / "config" / "剧集" / "_模板.yaml"
CONFIG_DIR = ROOT / "config" / "剧集"


def fill_basic_info(template_text: str, topic: str) -> str:
    """把模板里的 {题目} 替换成真实题目"""
    return template_text.replace("{题目}", topic)


def build_episode_config(topic: str, seed: int = None, n_shots: int = 7) -> Path:
    """模板 + 骨架 → 完整集 YAML"""
    if not TEMPLATE.exists():
        raise SystemExit(f"❌ 找不到模板 {TEMPLATE}")

    skeleton = build_skeleton(topic, seed, n_shots)

    # 读模板
    raw = TEMPLATE.read_text(encoding="utf-8")
    filled = fill_basic_info(raw, topic)
    tpl = yaml.safe_load(filled) or {}

    # 基本信息按题目填好
    tpl["基本信息"] = tpl.get("基本信息") or {}
    tpl["基本信息"]["题目"] = topic
    tpl["基本信息"]["标题"] = f"{topic} · 五人打标"
    tpl["基本信息"]["集号"] = f"{topic[:4].upper()}-01"

    # 节奏骨架优先（模板里的节奏是示例，骨架才是抽签出来的真实节奏）
    tpl["节奏"] = skeleton["节奏"]

    # 镜头表按骨架展开
    new_shots = []
    for sk_shot in skeleton["镜头"]:
        shot = dict(sk_shot)
        # 骨架里没有的字段从模板占位词里拿默认值（模板里有完整字段说明）
        # 但骨架已经抽签了机位/运镜/挂接/动作建议，所以把模板的占位词展开成有意义的默认值
        shot.setdefault("节奏档位", "推进")
        # 骨架里的「动作_首帧建议」/「动作_尾帧建议」/「表情建议」是词级提示，
        # 展开成一句话（让用户直接在 YAML 里续写）
        first_act = shot.get("动作_首帧建议") or "（待补充：按骨架的动作建议词展开成描述）"
        last_act = shot.get("动作_尾帧建议") or "（待补充）"
        expr = shot.get("表情建议") or "（待补充）"
        shot["动作_首帧"] = f"嘴巴闭合；{first_act}"
        shot["动作_尾帧"] = f"嘴巴微张正在说话；{last_act}；表情{expr}"

        # 挂接说明：骨架里有邻座反应建议就写进去
        left_reacts = shot.get("邻座反应_画面左") or []
        right_reacts = shot.get("邻座反应_画面右") or []
        hooks = []
        for r in left_reacts:
            hooks.append(f"画面左侧邻座 {r}")
        for r in right_reacts:
            hooks.append(f"画面右侧邻座 {r}")
        if hooks:
            shot["挂接说明"] = "；".join(hooks)
        else:
            shot["挂接说明"] = "独角戏——四周留空"

        # 特效（骨架里一般会有特效词建议；没写就留「无」让用户改）
        effect = shot.get("特效词建议") or "无"
        shot["特效_首帧"] = "无"
        shot["特效_尾帧"] = effect if effect != "无" else "无"

        # 台词占位：骨架里有观点角度和发言任务，写进去让用户直接填
        if shot.get("说话人"):
            angle = (shot.get("观点角度") or "").strip()
            task = (shot.get("发言任务") or "").strip()
            shot["台词"] = (
                f"【观点角度：{angle}】\n"
                f"【发言任务：{task}】\n"
                f"（在这里写台词——必须用该角色的口癖开头，{len(angle) + len(task) > 0 and '同时接住上一位的话' or '让观众看懂'})"
            )
        else:
            shot["台词"] = ""

        new_shots.append(shot)

    tpl["镜头"] = new_shots

    # 讨论线索（骨架里有）
    tpl["讨论线索"] = skeleton.get("讨论线索", {})
    tpl["说明"] = skeleton.get("说明", "")

    # 写文件
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    out_path = CONFIG_DIR / f"{topic}.yaml"

    # 写 YAML 前先加一段说明头
    header = (
        f"# ============================================================\n"
        f"# 单集配置 · 《{topic}》之五人打标\n"
        f"#\n"
        f"# 由 pipeline/config_writer.py 生成\n"
        f"#   · 模板：config/剧集/_模板.yaml\n"
        f"#   · 镜头骨架：pipeline/choreo_picker.py 抽签（种子 {skeleton.get('seed', '?')}）\n"
        f"#\n"
        f"# ⚠️ 生成后请务必检查：\n"
        f"#   1. 每个镜头的「台词」——现在还是占位符，必须按骨架里的「观点角度 / 发言任务」写\n"
        f"#   2. 「动作_首帧 / 动作_尾帧」——骨架里的动作词建议展开成完整描述\n"
        f"#   3. 「挂接说明」——骨架里有邻座反应建议，可润色得更自然\n"
        f"#\n"
        f"# 写好后跑：python3 pipeline/episode_builder.py --topic {topic}\n"
        f"# ============================================================\n\n"
    )
    body = yaml.safe_dump(tpl, allow_unicode=True, sort_keys=False)
    out_path.write_text(header + body, encoding="utf-8")
    return out_path


def main():
    p = argparse.ArgumentParser(description="模板 + 骨架 生成一集 YAML 配置")
    p.add_argument("--topic", required=True, help="题目，比如 西游记")
    p.add_argument("--seed", type=int, default=None, help="随机种子（换 seed = 换发言顺序/机位/挂接）")
    p.add_argument("--shots", type=int, default=7, help="镜头数（默认 7）")
    args = p.parse_args()

    path = build_episode_config(args.topic, args.seed, args.shots)
    print(f"✅ 生成完成：{path}")
    print(f"\n下一步：")
    print(f"  1) 打开 {path} 补上每个镜头的台词和动作描述")
    print(f"  2) python3 pipeline/episode_builder.py --topic {args.topic}")


if __name__ == "__main__":
    main()
