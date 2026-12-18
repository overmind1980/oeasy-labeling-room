#!/usr/bin/env python3
# ============================================================
# 火山引擎 · 豆包语音（可选增强）
#
# ============ 为什么做成「可选」而不是「默认」 ============
#
# 本项目的默认语音引擎是 edge-tts：
#   · 免费
#   · 免 API Key
#   · clone 下来就能跑
#
# 火山引擎的豆包语音能拿到「官方本尊音色」和方言，
# 但需要 API Key —— 那意味着别人用这个 harness 得自己申请 key。
#
# 所以这里的定位是【增强项】：
#   · 没配 key  → 静默走 edge-tts，harness 照常跑，零门槛
#   · 配了 key  → 自动升级到豆包官方音色
#
# ============ 上次的踩坑（别重蹈） ============
#
# 2026-12-17 首次尝试失败，报 `grant not found`：
#   试了 3 个 Access Token、2 个 App ID、4 种 Resource-Id 组合，全部失败。
#
# 根因不是参数写错，而是【控制台开通服务 ≠ API 能调通】：
# 火山这边授权是「产品 + 资源 + 账号」三层绑定的，
# 光在控制台点开通，授权关系不一定落到你的账号上。
#
# 所以这次的开通自检清单（见 README_VOICE.md）：
#   1. 开通「语音合成」大模型服务，且确认是【大模型音色】不是【小模型音色】
#   2. 在「API Key 管理」里新建 key，注意区分【推理】和【语音合成】两种 key
#   3. 资源 ID 要选「语音合成」那个，不是「方舟」的
#   4. 先跑 python3 pipeline/voice_volcengine.py --check 自检
#
# ============ 密钥从哪来 ============
#
# 环境变量（推荐）：
#   export VOLC_TTS_API_KEY=你的key
#   export VOLC_TTS_RESOURCE_ID=你的资源ID
#
# 或本地文件（自动读取，不进仓库）：
#   config/voice_keys.local.yaml
#   → 已被 .gitignore 覆盖
# ============================================================

import json
import os
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent.parent

# 火山引擎豆包语音 v3 接口
API_URL = "https://openspeech.bytedance.com/api/v3/tts/create"

# ----------------------------------------------------------------
# 经典豆包音色（voice_type）
#
# 都是火山官方标注「豆包同款 / 抖音同款 / 剪映同款」的经典音色。
# 具体哪个最像豆包 APP 本尊，取决于 APP 版本，可以都试一遍。
# ----------------------------------------------------------------
CLASSIC_VOICES = {
    "甜美女声":   "zh_female_tianmeitaozi_mars_bigtts",
    "爽快感丝":   "zh_female_shuangkuai_uranus_bigtts",
    "活泼灵动":   "zh_female_vv_jupiter_bigtts",
    "甜美活泼":   "zh_female_xiaohe_jupiter_bigtts",
    "知性女声":   "zh_female_linxiao_uranus_bigtts",
    "贴心女声":   "zh_female_tiexinnvsheng_uranus_bigtts",
    "清爽男声":   "zh_male_yunzhou_jupiter_bigtts",
    "浑厚男声":   "zh_male_lubanqihao_uranus_bigtts",
    "阳光男声":   "zh_male_zhengxin_uranus_bigtts",
}

# 适合豆包角色（活泼、共情、大白话）的候选
DOUBO_CANDIDATES = [
    "zh_female_tianmeitaozi_mars_bigtts",   # 甜美桃子
    "zh_female_shuangkuai_uranus_bigtts",   # 爽快感丝
    "zh_female_xiaohe_jupiter_bigtts",      # 小何（甜美活泼）
]

# ----------------------------------------------------------------
# ⭐ 方言音色（川渝话 / 东北话 / 西安话 …）
#
# ============ 为什么单独列一组 ============
#
# 2026-12-18 实测踩坑：
#   有人以为「川渝词版」= 川渝话配音，其实在 edge-tts 上是做不到的。
#   edge-tts 的中文方言只有【东北话】和【陕西话】两个，没有四川话。
#   用普通音色念「巴适得板」只是念四川**词**，发音仍是普通话 → 听着很怪。
#
#   真正有川渝话音色的只有火山豆包（官方文档「方言」段）：
#     重庆小伙   BV019_streaming
#     四川甜妹儿 BV221_streaming
#     重庆幺妹儿 BV423_streaming
#     方言灿灿   BV704_streaming  ← 配合 language=zh_chengdu
#
#   另有「方言灿灿」可以用 language 参数切方言：
#     cn / zh_dongbei / zh_yueyu / zh_shanghai /
#     zh_xian / zh_chengdu / zh_taipu / zh_guangxi
#
#   ⚠️ 小模型音色用 /api/v3/tts/create 也支持 language 参数。
# ----------------------------------------------------------------
DIALECT_VOICES = {
    "重庆小伙":   {"voice_type": "BV019_streaming", "language": ""},
    "四川甜妹儿": {"voice_type": "BV221_streaming", "language": ""},
    "重庆幺妹儿": {"voice_type": "BV423_streaming", "language": ""},
    "方言灿灿_成都": {"voice_type": "BV704_streaming", "language": "zh_chengdu"},
    "方言灿灿_东北": {"voice_type": "BV704_streaming", "language": "zh_dongbei"},
    "方言灿灿_西安": {"voice_type": "BV704_streaming", "language": "zh_xian"},
    "方言灿灿_粤语": {"voice_type": "BV704_streaming", "language": "zh_yueyu"},
    "东北老铁":   {"voice_type": "BV021_streaming", "language": ""},
    "西安佟掌柜": {"voice_type": "BV210_streaming", "language": ""},
    "台普甜妹":   {"voice_type": "BV025_streaming", "language": ""},
}


def load_keys() -> dict:
    """
    读火山语音的凭据。优先级：
      1. 环境变量 VOLC_TTS_API_KEY / VOLC_TTS_RESOURCE_ID
      2. config/voice_keys.local.yaml（.gitignore 已覆盖）
    读不到就返回空 dict —— 调用方据此静默回落到 edge-tts。
    """
    key = os.environ.get("VOLC_TTS_API_KEY", "").strip()
    resid = os.environ.get("VOLC_TTS_RESOURCE_ID", "").strip()

    if not key:
        f = ROOT / "config" / "voice_keys.local.yaml"
        if f.exists():
            try:
                import yaml
                d = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
                # volc_api_key / volc_resource_id 是新写法，api_key / resource_id 是旧写法
                key = str(d.get("volc_api_key") or d.get("api_key") or "").strip()
                resid = str(d.get("volc_resource_id") or d.get("resource_id") or resid).strip()
            except Exception:
                pass

    return {"api_key": key, "resource_id": resid}


def is_available() -> bool:
    """有没有配好凭据"""
    k = load_keys()
    return bool(k["api_key"])


def _post(payload: dict, api_key: str, resource_id: str) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(API_URL, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Api-Key", api_key)
    req.add_header("X-Api-Resource-Id", resource_id)
    req.add_header("X-Api-App-Id", "1234567890")   # 通用占位，按实际改
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def synthesize(text: str, voice_type: str, out_path: Path,
               speed: float = 1.0, volume: float = 1.0, pitch: float = 1.0,
               language: str = ""):
    """
    用火山豆包语音合成，返回 wav 路径。

    language: 方言参数。留空 = 该音色自己的默认方言。
              方言灿灿（BV704_streaming）传 zh_chengdu 就是成都话。
              官方可选值：cn / zh_dongbei / zh_yueyu / zh_shanghai /
                          zh_xian / zh_chengdu / zh_taipu / zh_guangxi

    ⚠️ 失败会抛异常（由调用方决定是回落还是报错）。
    """
    keys = load_keys()
    if not keys["api_key"]:
        raise RuntimeError("没配置火山语音凭据（VOLC_TTS_API_KEY）")

    req_params = {
        "speaker": voice_type,
        "audio_params": {
            "format": "mp3",
            "sample_rate": 24000,
            "speech_rate": int(speed * 100),
            "loudness_rate": int(volume * 100),
            "pitch_rate": int(pitch * 100),
        },
    }
    if language:
        req_params["language"] = language

    payload = {
        "user": {"uid": "dabiaoshi_harness"},
        "content": text,
        "req_params": req_params,
    }

    resp = _post(payload, keys["api_key"], keys["resource_id"])

    if "data" not in resp:
        raise RuntimeError(f"火山语音返回异常：{json.dumps(resp, ensure_ascii=False)[:300]}")

    import base64
    audio = base64.b64decode(resp["data"])
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(audio)
    return out_path


def check() -> int:
    """
    自检：凭据配没配、能不能调通。

    返回码 0 = 通；非 0 = 不通（并打印原因）。
    """
    keys = load_keys()
    print("=" * 60)
    print("火山引擎 · 豆包语音 自检")
    print("=" * 60)

    if not keys["api_key"]:
        print("❌ 没找到 API Key")
        print("   设置方式（二选一）：")
        print("   export VOLC_TTS_API_KEY=你的key")
        print("   export VOLC_TTS_RESOURCE_ID=你的资源ID")
        print("   或写 config/voice_keys.local.yaml（已被 .gitignore 覆盖）")
        return 1
    print(f"✅ API Key: {keys['api_key'][:8]}…{keys['api_key'][-4:]}")
    print(f"{'✅' if keys['resource_id'] else '⚠️ '} Resource ID: {keys['resource_id'] or '(未设置)'}")

    print("\n逐个试豆包候选音色…")
    ok = 0
    for vt in DOUBO_CANDIDATES:
        try:
            p = ROOT / ".volc_check.mp3"
            synthesize("林妹妹真好需要有人疼呀～说白了就是寄人篱底的孤独", vt, p)
            size = p.stat().st_size
            p.unlink(missing_ok=True)
            print(f"   ✅ {vt}  ({size} bytes)")
            ok += 1
        except Exception as e:
            print(f"   ❌ {vt}\n      {e}")
    print(f"\n{ok}/{len(DOUBO_CANDIDATES)} 个音色可通")

    # 方言音色单独试一遍（川渝话是本项目最需要的）
    print("\n方言音色（川渝话等）…")
    dok = 0
    for name, spec in DIALECT_VOICES.items():
        try:
            p = ROOT / ".volc_check.mp3"
            synthesize("巴适得板，这个大观园安逸得很哦！",
                       spec["voice_type"], p, language=spec["language"])
            size = p.stat().st_size
            p.unlink(missing_ok=True)
            print(f"   ✅ {name}  {spec['voice_type']}"
                  f"{' / ' + spec['language'] if spec['language'] else ''}"
                  f"  ({size} bytes)")
            dok += 1
        except Exception as e:
            print(f"   ❌ {name}\n      {e}")
    print(f"{dok}/{len(DIALECT_VOICES)} 个方言音色可通")

    if ok == 0 and dok == 0:
        print("\n常见原因：")
        print("  · 控制台开通的是「小模型音色」，代码用的是「大模型音色」接口")
        print("  · API Key 类型选错（推理 key ≠ 语音合成 key）")
        print("  · Resource ID 没选「语音合成」那个")
        print("  · 账号未完成实名认证 / 未开通对应产品")
    return 0 if (ok or dok) else 1


if __name__ == "__main__":
    import sys
    sys.exit(check())
