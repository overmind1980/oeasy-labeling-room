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

**实测产出**：6 条全通，合计 30.1 秒。

---

## 五个角色的音色绑定（已写进 YAML，永久不变）

| 角色 | 音色 | 语速 | 音调 | 男女老少 | 效果 |
|---|---|---|---|---|---|
| 深度求索 | `zh-CN-YunyangNeural` | -8% | -10Hz | 男·中青年 | 专业新闻男声 → 沉稳冷静 |
| 月之暗面 | `zh-CN-XiaoxiaoNeural` | -5% | -3Hz | 女·青年 | 温暖女声压低 → 清冷 |
| 豆包 | `zh-CN-XiaoyiNeural` | +8% | +5Hz | 女·青年 | 活泼女声 → 甜暖 |
| 智谱清言 | `zh-CN-YunjianNeural` | -12% | -15Hz | 男·中老年 | 浑厚男声压最低 → 老成 |
| MiniMax | `zh-CN-YunxiNeural` | +15% | +12Hz | 男·少年 | 活泼阳光 → 少年感 |

**男女老少全覆盖**：2女 + 3男，语速从 -12% 到 +15% 拉开差距，音调从 -15Hz 到 +12Hz 拉开年龄感。

---

## edge-tts 全部可用中文音色（8个）

| 音色 | 性别 | 特点 |
|---|---|---|
| `zh-CN-XiaoxiaoNeural` | 女 | 温暖 |
| `zh-CN-XiaoyiNeural` | 女 | 活泼 |
| `zh-CN-YunjianNeural` | 男 | 浑厚体育解说 |
| `zh-CN-YunxiNeural` | 男 | 活泼阳光 |
| `zh-CN-YunxiaNeural` | 男 | 萌萌童声 |
| `zh-CN-YunyangNeural` | 男 | 专业新闻 |
| `zh-CN-liaoning-XiaobeiNeural` | 女 | 东北话 |
| `zh-CN-shaanxi-XiaoniNeural` | 女 | 陕西话 |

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
