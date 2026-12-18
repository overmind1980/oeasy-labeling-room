#!/usr/bin/env python3
# ============================================================
# 子程序④：图像生成任务清单（机器读）
#   config/剧集/{题目}.yaml  →  episodes_output/{题目}/剧本/图像生成任务清单.yaml
#
# 用法：python3 pipeline/builders/image_tasks.py --topic 红楼梦
# ============================================================

import argparse
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from pipeline.builders.common import (  # noqa: E402
    ROOT, load_episode, script_dir, write,
)


def _rel(p) -> str:
    """转成相对仓库根目录的路径（清单要可读、可跨机器）"""
    try:
        return str(Path(p).resolve().relative_to(ROOT))
    except Exception:
        return str(p)


def build_image_tasks(ep: dict, topic: str) -> str:
    """
    图像生成任务清单（机器读）

    ⭐ 2026-12-18 实测纠正：GenerateImage 【支持参考图】
       （传 image_paths 后房间布局/角色造型逐像素级复刻参考图）

    ===== 参考图策略（2026-12-18 实测确立，硬规则）=====
      首帧 → 房间参考图 + 本镜入画角色的立绘
      尾帧 → 【只传本镜首帧】，不传角色立绘
    """
    from pipeline.prompt_engine import load_cfg, ref_paths_for_shot

    cfg = load_cfg()

    tasks = []
    for shot in ep["镜头"]:
        refs_first = ref_paths_for_shot(cfg, shot, None, is_tail=False)
        # ⭐ 尾帧参考图 = 【只有本镜首帧】。
        #    不传角色立绘：实测 001 尾帧时，模型照抄了角色立绘里
        #    智谱清言的「银色金属脑袋」，把首帧里正确的米白圆脸覆盖掉了。
        #    尾帧的任务只有嘴部开合/道具状态/特效强度三项变化，
        #    其余全部锁死——首帧是唯一权威。
        tail_refs = [f"{shot['文件夹']}/首帧.jpg"]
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
            "尾帧前置条件": "本镜首帧.jpg 必须已生成且通过验收，才允许生成尾帧",
            "尺寸": "2560x1440",
        })
    return yaml.safe_dump(
        {"引擎": "trae-builtin/GenerateImage",
         "说明": "首帧和尾帧都要生成。参考图让房间布局/角色造型跨镜头锁定；"
                 "尾帧【只以本镜首帧为参考图】，首帧是唯一权威",
         "参考图策略": "首帧=房间参考图+角色立绘；尾帧=只传本镜首帧（不传角色立绘）",
         "尾帧硬规则": "尾帧的 image_paths 第一项必须是本镜首帧.jpg；"
                       "禁止把角色立绘放进尾帧参考图（会污染角色造型）",
         "尺寸": "2560x1440", "任务": tasks},
        allow_unicode=True, sort_keys=False
    )


def build(topic: str):
    ep = load_episode(topic)
    path = write(script_dir(topic) / "图像生成任务清单.yaml", build_image_tasks(ep, topic))
    print(f"✅ 图像生成任务清单：{path}")
    return path


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="生成图像生成任务清单")
    p.add_argument("--topic", required=True, help="题目，比如 红楼梦")
    args = p.parse_args()
    build(args.topic)
