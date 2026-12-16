# VOICE_SETUP.md · 配音怎么配

---

## 当前方案：edge-tts（免费、免 API Key）

**2026-12-17 实测跑通**。不需要注册任何平台，不需要 Key，装个 Python 包就能用。

### 一条命令装好

```bash
pip3 install -U edge-tts
```

⚠️ **必须 7.4 以上版本**。旧版本握手协议已失效，会一直报 `403`。

### 一条命令跑配音

```bash
python3 pipeline/tts_generator.py --episode episodes_output/红楼梦 --topic 红楼梦
```

**自动做的事**：
1. 解析 `剧本/台词本.txt`（格式：`镜头N | 角色标识 | 台词`，角色标识是中文名）
2. 读 `config/角色/{角色}.yaml` 的 `配音` 段拿音色/语速/音调
3. 调 edge-tts 生成 → ffmpeg 转 wav（24kHz 单声道）
4. ffprobe 量真实时长 → 写进 `剧本/配音时长.json`

**实测产出**：6 条全通，合计 28.8 秒，成片 25.99 秒。

---

## 五个角色的音色绑定（已写进 YAML，永久不变）

| 角色 | 音色 | 口音 | 语速 | 音调 | 男女老少 | 设计意图 |
|---|---|---|---|---|---|---|
| 深度求索 | `zh-CN-YunyangNeural` | 标准普通话 | -4% | -10Hz | 男·中青年 | 播报腔念分析报告，推理角色要可信度 |
| 月之暗面 | `zh-TW-HsiaoChenNeural` | 台湾国语 | +0% | -3Hz | 女·青年 | 台湾国语念文献的克制感，配「根据原文……」 |
| 豆包 | `zh-CN-liaoning-XiaobeiNeural` | **东北话** | +15% | +5Hz | 女·青年 | ⭐ 全场唯一真方言，配「说白了就是……」的热络劲 |
| 智谱清言 | `zh-CN-YunjianNeural` | 标准普通话 | -2% | -15Hz | 男·中年 | 浑厚男声 + 音调压低做老成，学究的权威靠音调 |
| MiniMax | `zh-CN-YunxiNeural` | 标准普通话 | +18% | +12Hz | 男·少年 | 语速最快音调最高，童声版会把「创意艺术家」变成小孩 |

### ⭐ 音色设计的三条原则

**1. 方言只给一个，而且给「情绪角色」**

豆包是五个人里唯一共情型、最接地气的人格，东北话那股自来熟的热络劲儿最贴她。
其他四个保持标准音——不然就变成「五人方言闹哄哄」，专业打标室的感觉全没了。

**2. 不用粤语**

粤语（`zh-HK-*`）跟普通话差太远，而这些台词是要**传递信息**的（打标 = 讲评）。
台湾国语（`zh-TW-*`）本质是华语，听得懂，只多一分柔和的地域感——这个度刚好。

**3. 区分度靠语速 + 音调，不靠口音**

语速音调能做**性格差**（-2% 沉稳 → +18% 跳脱），口音只能做**地域差**。
五个角色语速从 -4% 到 +18%、音调从 -15Hz 到 +12Hz，不用听声音就能一眼分清。

### ⚠️ 硬约束：男声没有方言

edge-tts 的中文音色里，**只有两个真方言且都是女声**（东北话、陕西话）。
男声可选的只有标准普通话和粤语/台湾国语。
所以鲸鱼（男）和天平（男）**在技术上不可能有东北话/陕西话**——
这就是为什么方言只能给豆包。

### ⚠️ 方言会让台词变长

实测：豆包那句 25 字台词，标准音 4.9s → 东北话 6.46s（+32%）。
方言音素更饱满，这是硬成本，**只能靠精简台词 + 提速来对冲**。

| 豆包台词 | 标准音 | 东北话 +15% |
|---|---|---|
| 原句「林妹妹真的好需要有人疼呀～说白了就是寄人篱下的孤独」 | 4.9s | 6.46s |
| 精简「林妹妹真好需要有人疼呀～说白了就是寄人篱底的孤独」 | — | 5.88s |

> ⚠️ 精简时**必须保住角色口癖的核心词**：
> 豆包的「说白了就是……寄人篱底的孤独」不能砍，
> 天平的「从X看…但从Y看…你怎么看？」三段式不能砍。

---

## edge-tts 全部可用中文音色（14个）

### 普通话（6个）
| 音色 | 性别 | 特点 |
|---|---|---|
| `zh-CN-XiaoxiaoNeural` | 女 | 温暖 |
| `zh-CN-XiaoyiNeural` | 女 | 活泼 |
| `zh-CN-YunjianNeural` | 男 | 浑厚体育解说 |
| `zh-CN-YunxiNeural` | 男 | 活泼阳光 |
| `zh-CN-YunxiaNeural` | 男 | 萌萌童声 |
| `zh-CN-YunyangNeural` | 男 | 专业新闻 |

### 方言（2个，都是女声）
| 音色 | 性别 | 特点 |
|---|---|---|
| `zh-CN-liaoning-XiaobeiNeural` | 女 | **东北话**·幽默 |
| `zh-CN-shaanxi-XiaoniNeural` | 女 | **陕西话**·明亮 |

### 粤语（3个）
| 音色 | 性别 | 特点 |
|---|---|---|
| `zh-HK-HiuGaaiNeural` | 女 | 粤语·亲切 |
| `zh-HK-HiuMaanNeural` | 女 | 粤语·活泼 |
| `zh-HK-WanLungNeural` | 男 | 粤语·沉稳 |

### 台湾国语（3个）
| 音色 | 性别 | 特点 |
|---|---|---|
| `zh-TW-HsiaoChenNeural` | 女 | 台湾国语·温柔 |
| `zh-TW-HsiaoYuNeural` | 女 | 台湾国语·活泼 |
| `zh-TW-YunJheNeural` | 男 | 台湾国语·稳重 |

---

## 🎧 想换音色？先试听

**别凭想象挑音色，先听。**

```bash
# 生成全部 14 个候选音色的样音（念该角色在《红楼梦》里的真实台词）
python3 pipeline/voice_audition.py --out /tmp/音色试听

# 只试听某个角色的候选
python3 pipeline/voice_audition.py --out /tmp/试听 --role 豆包
```

样音按角色分好组，每句都是观众实际会听到的台词。

---

## 想换音色怎么办？

改 `config/角色/{角色}.yaml` 的 `配音` 段就行：

```yaml
配音:
  提供方: edge-tts
  音色: zh-CN-YunxiaNeural   # ← 换这里
  语速: "+10%"                # ← 语速（正数快，负数慢）
  音调: "+8Hz"               # ← 音调（正数高，负数低）
```

⚠️ 三项必须写全，缺任何一项脚本会**直接报错退出**，不做静默兜底——
否则某个角色会悄悄用别人的声音。

改完全部集自动生效，不用动脚本。

---

## 为什么不用火山引擎了？

**踩坑记录（2026-12-17 实测）**：

火山引擎豆包语音 API 一直返回：

```json
{"error":"grant not found","status":3,"message":"resource grant not found"}
```

试过的所有组合都失败：

| 尝试 | 结果 |
|---|---|
| 3 个不同的 Access Token | ❌ grant not found |
| 2 个不同的 App ID | ❌ grant not found |
| Resource-Id = `seed-tts-2.0` | ❌ grant not found |
| Resource-Id = `seed-tts-3.0` | ❌ grant not found |
| Resource-Id = `doubao-tts` | ❌ grant not found |
| 不传 Resource-Id | ❌ grant not found |
| `Authorization: Bearer` 代替 `X-Api-Access-Key` | ❌ grant not found |
| 换官方通用音色 `BV002_V2_streaming` | ❌ grant not found |

**根因**：控制台「开通服务」≠ API 授权绑定。grant 授权关系在控制台里很难找，绑定流程不透明。

**火山方舟 Ark** 也不行：鉴权通过了（不再 AuthenticationError），但报 `ModelNotFound` —— 模型需要在方舟控制台单独「开通」，开通 ≠ 有 Key 就能调。

**结论**：两个平台都要反复折腾授权，edge-tts 5 分钟跑通，放弃火山引擎。

---

## 安全提醒

✅ 当前方案**不需要任何 API Key**，不存在泄露风险

✅ 如果你之前填过火山引擎的 key（在 `.env` 或 `api_keys.yaml` 里），现在可以删掉：
```bash
rm -f .env api_keys.yaml
```
两个文件都已在 `.gitignore` 里，不会被提交。
