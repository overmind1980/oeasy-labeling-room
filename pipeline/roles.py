#!/usr/bin/env python3
# ============================================================
# 角色索引 · config/角色/*.yaml 的统一入口
#
# 为什么要有这个模块：
#   角色 YAML 的文件名和「标识」不一定一致（标识是中文，但文件名也可能是别的），
#   而且剧本/台词本里用的是中文标识（深度求索/月之暗面/豆包/智谱清言/MiniMax）。
#   所有脚本（构建器、配音、Flask）都要「标识 → 角色配置」，
#   统一在这里扫描一次，避免每个脚本各写一套映射表。
# ============================================================

from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
ROLE_DIR = ROOT / "config" / "角色"


def load_roles() -> dict:
    """
    扫描 config/角色/ 下所有角色 YAML，返回 {标识: 配置}。

    标识是角色在座次表、剧集配置、台词本里统一使用的名字。
    """
    out = {}
    if not ROLE_DIR.exists():
        return out
    for f in sorted(ROLE_DIR.glob("*.yaml")):
        if f.stem.startswith("_"):
            continue
        data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        ident = data.get("标识")
        if not ident:
            continue
        data["_文件"] = str(f)
        out[ident] = data
    return out


def role_file(ident: str) -> Path:
    """标识 → 角色 YAML 路径"""
    roles = load_roles()
    if ident in roles:
        return Path(roles[ident]["_文件"])
    raise SystemExit(
        f"❌ 找不到角色「{ident}」的配置。\n"
        f"   现有角色：{'、'.join(load_roles().keys())}\n"
        f"   目录：{ROLE_DIR}"
    )


def voice_cfg(ident: str) -> dict:
    """
    从角色 YAML 的「配音」段读语音配置。

    ⚠️ 硬约束：音色/语速/音调三项必须写全，缺任何一项直接报错退出，
       不做静默兜底——否则某个角色会悄悄用别人的声音，harness 就失控了。

    ---- 提供方可以有两个 ----
    · 「提供方」：默认引擎（edge-tts，免 Key）
    · 「升级提供方」：可选增强（volcengine，需要 API Key）
      配了 key 就自动升级，没配就静默用默认的。
    """
    path = role_file(ident)
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    v = data.get("配音") or {}

    missing = [k for k in ("音色", "语速", "音调") if not v.get(k)]
    if missing:
        raise SystemExit(
            f"❌ 角色 {ident} 的「配音」段缺少字段：{'、'.join(missing)}\n"
            f"   文件：{path}\n"
            f"   可用音色见 harness/VOICE_SETUP.md"
        )

    provider = v.get("提供方", "edge-tts")
    if provider not in ("edge-tts", "volcengine"):
        raise SystemExit(
            f"❌ 角色 {ident} 的提供方是 {provider!r}，"
            f"应为 'edge-tts' 或 'volcengine'"
        )

    cfg = {
        "提供方": provider,
        "音色": v["音色"],
        "语速": v["语速"],
        "音调": v["音调"],
        "音色名称": v.get("音色名称", ""),
        "性别": v.get("性别", ""),
        "年龄段": v.get("年龄段", ""),
    }

    # ---- 可选增强：火山豆包语音 ----
    upgrade = v.get("升级提供方")
    if upgrade:
        cfg["升级提供方"] = upgrade
        cfg["升级音色"] = v.get("升级音色", "")
        cfg["升级音色名称"] = v.get("升级音色名称", "")

    return cfg


def display_name(ident: str) -> str:
    """标识 → 中文名（剧本里显示用）"""
    roles = load_roles()
    r = roles.get(ident) or {}
    return r.get("中文名") or ident


def support_color(ident: str) -> dict:
    """
    标识 → 应援色配置。

    相当于偶像的应援色：主色 + 辅助色 + 强调色，
    再派生出凳子颜色 / 字幕颜色 / 特效颜色 / 氛围光。
    引擎（prompt_engine / jianying_generator）都读这里。
    """
    roles = load_roles()
    r = roles.get(ident)
    if not r:
        return {}
    return r.get("应援色") or {}


def subtitle_style(ident: str) -> dict:
    """
    标识 → 字幕样式（字体/字号/描边/字幕里的名字）。

    字幕长这样：鲸鱼：一、贾史王薛四大家族构成的社交网络——
    名字用观众熟悉的外号，字体是角色识别的一部分。
    """
    roles = load_roles()
    r = roles.get(ident)
    if not r:
        return {}
    return r.get("字幕") or {}


if __name__ == "__main__":
    for k, v in load_roles().items():
        vf = v.get("配音") or {}
        print(f"{k:<8} 中文名={v.get('中文名', ''):<8} 音色={vf.get('音色', '')} "
              f"语速={vf.get('语速', '')} 音调={vf.get('音调', '')}")
