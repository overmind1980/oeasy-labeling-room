# 语音配置说明

> 五个角色怎么分配声音、怎么换、怎么开豆包官方音色。
>
> ⚠️ 语音链路与「编排模型」无关：换 DeepSeek / MiniMax 等编排 LLM 只影响写脚本和调工具，
> TTS 永远只认 `config/角色/*.yaml` 的「配音」段 → `pipeline/tts_generator.py` → edge-tts/其它提供方。

---

## 一、当前分配（已生效）

| 角色 | 音色 | 口音 | 语速 | 音调 | 性别/年龄 | 人设 |
|---|---|---|---|---|---|---|
| 深度求索 | `zh-CN-liaoning-XiaobeiNeural` | **东北话** | +8% | -20Hz | 女·青年 | 东北推理侦探 |
| 月之暗面 | `zh-CN-XiaoxiaoNeural` | 标准普通话 | -8% | -6Hz | 女·青年 | 引用原文 |
| 豆包 | `zh-CN-XiaoyiNeural` | 标准普通话 | +8% | +5Hz | 女·青年 | 共情安慰 |
| 智谱清言 | `zh-CN-YunxiaNeural` | 标准普通话 | -5% | -4Hz | 男·少年 | 辩证思辨 |
| MiniMax | `zh-CN-YunxiNeural` | 标准普通话 | +18% | +12Hz | 男·少年 | 跳脱脑洞 |

**实测**：台词总长 26.6 秒，成片 29.0 秒（无台词的镜头 1 吃掉余量）。

> 2026-12-18：月之暗面从台湾国语 `zh-TW-HsiaoChenNeural` 换成普通话
> `zh-CN-XiaoxiaoNeural`——台湾国语念古文会「飘」，像在念文献而不像在说话；
> 现在靠 -8% 语速 + -6Hz 音调压出清冷克制感。
>
> 2026-12-18：智谱清言从浑厚男声 `zh-CN-YunjianNeural` 换成童声
> `zh-CN-YunxiaNeural`——他的形象是「戴圆框眼镜的小天平」，童声才贴；
> 原来的老学究腔跟小可爱形象割裂。语速压到 -5% 走「小大人讲道理」的感觉。

### 智谱清言为什么用童声

形象是「戴黑框眼镜的小天平 + 拳头小手 + 米色长袍」——**小可爱**。
`zh-CN-YunjianNeural`（浑厚中年男声）听着像大学老教授讲哲学，跟形象完全两回事。

换成 `zh-CN-YunxiaNeural`（清亮童声）后，配合 -5% 语速 / -4Hz 音调，
出来是「小大人一本正经讲道理」的效果——**可爱但不幼稚**，
正好对上「从A角度看…但从B角度看…」这种辩证句式。

> ⚠️ 童声念得快会显得幼齿，所以语速给的是**负值**（慢），
> 而不是让它更快更活泼。

### 深度求索为什么是女声

edge-tts 的中文**真方言只有 2 个，而且都是女声**：

| 音色 | 方言 | 性别 |
|---|---|---|
| `zh-CN-liaoning-XiaobeiNeural` | 东北话 | 女 |
| `zh-CN-shaanxi-XiaoniNeural` | 陕西话 | 女 |

要东北话就只能是女声。好在深度求索的立绘（鲸鱼 + 侦探风衣 + 礼帽）
**没有任何性别描述**，换音色不需要重画任何一张图。

人设上反而更成立：「东北大侦探」比「东北男侦探」更有喜剧感，
而且跟豆包的活泼甜美女声拉开了区分度。

> ⚠️ 实测：edge-tts 的 `pitch` 参数对这两个方言音色**几乎无效**
> （-30Hz ~ +0Hz 时长完全相同），音色已定型，靠音调造不出男声。

### 区分度靠语速 + 音调

```
语速：-2%（天平，老成） → +18%（章鱼，跳脱）
音调：-20Hz（鲸鱼，压稳） → +12Hz（章鱼，兴奋）
```

这是**性格差**。口音做**地域差**，两者叠加才立体。

---

## 二、三条设计原则

**1. 方言位给了深度求索，不是给豆包**

edge-tts 的东北话音色本身幽默、直爽，跟「侦探一本正经拆解推理」这个反差
天然契合——观众一听就笑，但内容还是严谨的拆解。

豆包反过来：它的定位是**共情安慰**，标准甜美女声更贴，音色不能抢戏。

**2. ⭐ 方言要"从台词倾斜"，不只是换个音色**

这是本项目最重要的一条。**音色只能让观众「听出有方言」，
台词里的用词和句式才能让观众「看到这个人是东北的」。**

所以剧本生成阶段就要按方言词表写，而不是等 TTS 完再去调音色。
深度求索的东北味词表在 `config/角色/深度求索.yaml` 的「东北味」段：

| 词 | 意思 |
|---|---|
| 贼 / 贼拉 | 非常、特别 |
| 老鼻子了 | 多得数不过来 |
| 整 | 搞、弄（整明白了吗） |
| 这块儿 | 这一块、这方面 |
| 事儿 | 事情 |
| 嘎嘎 | 非常 |
| 磕 | 较真、抠细节 |
| 得亏 | 幸亏 |

句式上：「先……然后……最后……」「我给你捋一捋啊」「这么地……」「……呗」。

各角色的实际演绎：

| 角色 | 台词 |
|---|---|
| 深度求索 | 等一下儿——一、贾史王薛四大家族，贼复杂！ |
| 月之暗面 | 原文里，甄士隐与贾雨村是镜像关系—— |
| 豆包 | 林妹妹是寄人篱底的孤独，真需要人疼呀～ |
| 智谱清言 | 阶级上是制度悲剧，人性上是情感悲剧。怎么说？ |
| MiniMax | 想象一下！大观园就是个梦境乐园，舒服得不像话！ |

剧本里每个说话人镜头会自动带一行「**语气**」标签（口音 + 口癖 + 音色），
配音的人和 TTS 提示都不用猜怎么念。

**3. MiniMax 不用方言（2026-12-18 调整）**

原来 MiniMax 配的是「川渝味」：音色用标准普通话少年声，靠台词里的
「安逸得板」「要得」硬加西南味。

现在**撤掉了方言强化**——因为配音音色（`zh-CN-YunxiNeural`）本身是标准普通话，
声音里没有西南腔，台词再堆川渝词就成了**假方言**：听着违和，还让角色过度地域化。

> edge-tts 也没有川渝/云贵方言音色（中文音色里真方言只有东北话和陕西话，
> 且都是女声——换音色会把 MiniMax 从少年男声变成女声，性别就崩了）。

现在 MiniMax 的辨识度全部由三样东西承担，**跟口音无关**：

| 抓手 | 怎么体现 |
|---|---|
| 脑洞画面感 | 把题目改写成一个场景或假设 |
| 口癖「想象一下！」 | 每集至少一次，开场就喊 |
| 语速音调 | 音色 `zh-CN-YunxiNeural`，语速 +18%、音调 +12Hz（最跳的那个） |

台词写法要求：标准普通话能正常读出来，**不堆方言词**；兴奋靠句式和感叹号，
不靠土话。规则在 `config/角色/MiniMax.yaml` 的「口语风格」段。

**4. 智谱清言不用方言**

智谱清言要的是**权威感**——方言会让人下意识觉得在演，反而削弱专业感。
它的台词靠「从 A 的角度看……但从 B 的角度看……」这种句式撑住辩证感，
不需要靠口音。

### ⚠️ 方言的硬成本：台词长 30%

方言音素饱满，同样一句话长约 30%（豆包东北话 4.9s → 6.46s；
深度求索东北话 4.1s → 5.5s）。改方言后**必须重算整集时长**：

```bash
python3 pipeline/episode_builder.py --topic {题目}
python3 pipeline/tts_generator.py --episode episodes_output/{题目} --topic {题目}
```

台词总长超过目标时长时，成片生成器会按比例压缩并打印警告——
那时候音频尾巴会被裁，听起来是断句。

---

## 二·补、情绪：台词怎么念

之前每句台词只有三个物理量（音色/语速/音调），同一个音色念任何句子听起来都一样。
现在加了「情绪」这一层：**集 YAML 的每个镜头写一个情绪，情绪表决定各提供方怎么表现。**

```yaml
# config/剧集/{题目}.yaml
- 序号: 4
  说话人: 豆包
  情绪: 心疼          # ← 可选，不写就用角色 YAML 的 说话.默认情绪
  台词: "林妹妹是寄人篱下的孤独，真需要人疼呀～"
```

情绪表在 [config/情绪.yaml](../config/情绪.yaml)，内置 15 种：平静/认真/严肃/沉思/质疑/
温柔/心疼/委屈/低沉/开心/俏皮/得意/兴奋/激动/惊讶/生气。

### ⭐ 情绪是【推出来的】，不是写死的

集 YAML 的「情绪」字段是**可选的显式覆盖**。不写的话，
`episode_builder` 会用「**台词内容 + 人物性格 + 镜头位置**」自动推断：

```
1. 台词里的信号词命中      → 强证据（config/情绪.yaml 每个情绪有「信号词」）
   「寄人篱下」→心疼   「等一下」→认真   「想象一下」→兴奋   「离谱」→生气
2. 标点语气                → 弱证据（？→质疑/惊讶，！→激动/兴奋，～→温柔/开心）
3. 人物性格底色            → 基础盘（角色 YAML 的 说话.性格倾向）
4. 镜头节奏档位            → 强度调节（高潮镜头把「兴奋」抬到「激动」）
5. 都推不出来              → 角色的 默认情绪
```

**人物性格**写在角色 YAML 的 `说话.性格倾向`：

```yaml
性格倾向:
  基础: 沉思                        # 这个人的底色
  加权: {沉思: 3, 质疑: 2, 认真: 1} # 更容易往这些情绪走
```

五个角色现在的底色：深度求索=认真、月之暗面=平静、豆包=温柔、
智谱清言=沉思、MiniMax=兴奋。

所以同一句「阶级上是制度悲剧，人性上是情感悲剧。怎么说？」——
智谱会念成「沉思」（他在权衡），豆包念成「心疼」（她在共情）。
**情绪跟着人物走，不是跟着模板走。**

> 显式写的情绪永远优先于推断（人说了算）。
> 预览某一集的推断结果：`python3 pipeline/emotion_infer.py --topic 红楼梦`

### 各提供方怎么落地情绪

| 提供方 | 情绪怎么实现 |
|---|---|
| `edge-tts` | **韵律近似**：情绪 → 语速/音调/音量偏移（「生气」更快更响、「心疼」更慢更轻） |
| `minimax` | **真情绪**：直接映射到 MiniMax 的 `emotion` 参数（happy/sad/angry/calm…） |

> ⚠️ edge-tts 7.4 不支持 SSML `<mstts:express-as>`（文本会被转义切割），
> 所以免费方案下的情绪只能靠三个物理量近似。想要真情绪就得用 MiniMax。

### 情绪还会带到画面

同一份情绪写进三处，保证「声音有情绪、脸也有情绪」：

| 产物 | 体现 |
|---|---|
| `剧本/{题目}剧本.md` | 「情绪：心疼（共情到对方，语速慢下来）——表情：眉头轻皱…」 |
| `镜头N/台词.txt` | 情绪 + 情绪表情两行 |
| `镜头N/首帧.txt` / `尾帧.txt` | 「情绪表情：心疼——眉头轻皱，目光下垂，嘴角收着」 |
| `镜头N/视频提示词.txt` | 「情绪表情：…」——视频里角色的脸跟着情绪走 |

### 情绪本（机器读）

`episode_builder` 额外产出 `剧本/情绪本.txt`：

```
镜头2 | 深度求索 | 认真
镜头3 | 月之暗面 | 平静
镜头4 | 豆包     | 心疼
```

`tts_generator.py` 读它来调参。**台词本保持原样**（逐字原文，字幕/配音/审核都靠它对齐，不动）。

---

## 二·补二、提供方可插拔（换 TTS 不用改核心代码）

配音引擎以前写死 edge-tts，想换 MiniMax 语音、火山豆包、本地克隆模型就得改
`tts_generator.py` 的核心——每换一次动一次。现在做成插件表：

| 提供方 | 引擎 | 凭据 | 说明 |
|---|---|---|---|
| `edge-tts` | 微软 Edge 在线 TTS | 免 Key | 默认，永远可用 |
| `minimax` | MiniMax 语音 T2A v2（海螺） | `MINIMAX_API_KEY` + `MINIMAX_GROUP_ID` | 音色/情感/模型可选，音质最好 |
| `volcengine` | 火山豆包语音 | `VOLC_TTS_API_KEY` + `VOLC_TTS_RESOURCE_ID` | 豆包同款音色 |

注册表在 [pipeline/voice_providers.py](../pipeline/voice_providers.py)，
角色 YAML 里写 `提供方: minimax` 即切换，**调用失败自动回落 edge-tts**，
不中断整集。

### 查当前哪些提供方能用

```bash
python3 pipeline/voice_providers.py
```

### 切到 MiniMax 语音

```bash
export MINIMAX_API_KEY=你的key
export MINIMAX_GROUP_ID=你的group id
export MINIMAX_API_HOST=api.minimaxi.com     # 国际版用 api.minimax.io
```

角色 YAML 改成：

```yaml
配音:
  提供方: minimax
  音色: female-shaonv        # MiniMax system voice id
  语速: "+0%"
  音调: "-3Hz"
  提供方参数:
    情感: calm                # happy/sad/angry/calm/surprised/neutral…
    模型: speech-02-hd
```

试听（念该角色的真实台词）：

```bash
python3 pipeline/voice_audition.py --provider minimax --role 月之暗面
```

> MiniMax 语速/音调会自动换算：`"+5%"` → speed 1.05，`"-3Hz"` → pitch -3 档。

---

## 三、想换音色？先试听

**别凭想象挑音色，先听。**

```bash
# 生成全部候选音色的样音（念该角色在《红楼梦》里的真实台词）
python3 pipeline/voice_audition.py --out /tmp/音色试听

# 只试听某个角色的候选
python3 pipeline/voice_audition.py --out /tmp/试听 --role 豆包
```

样音按角色分好组，每句都是观众实际会听到的台词。

---

## 四、可选增强：豆包官方语音（火山引擎）

豆包这个角色用**官方本尊音色**当然最贴。火山引擎的豆包语音有专门的音色库，
包括标注「豆包同款 / 抖音同款 / 剪映同款」的经典音色。

但它**需要 API Key**，所以做成**可选增强**而不是默认：

```
没配 key  → 静默走 edge-tts，harness 照常跑，零门槛
配了 key  → 自动升级到豆包官方音色
```

### 怎么开启

**方式 A（推荐，不落盘）**：

```bash
export VOLC_TTS_API_KEY=你的key
export VOLC_TTS_RESOURCE_ID=你的资源ID
```

**方式 B（本地文件）**：

```bash
cp config/voice_keys.local.yaml.example config/voice_keys.local.yaml
# 填上自己的 key
```

> `config/voice_keys.local.yaml` 已被 `.gitignore` 覆盖，**永远不会被提交**。

### ⚠️ 开启前必须先自检

```bash
python3 pipeline/voice_volcengine.py --check
```

会逐个试豆包的候选音色，打印哪个能通。**别直接跑整集**。

### ⚠️ 上次的坑（别重蹈）

2026-12-17 首次尝试报 `grant not found`：试了 3 个 Access Token、2 个 App ID、
4 种 Resource-Id 组合，全部失败。

根因不是参数写错，而是 **控制台开通服务 ≠ API 能调通**——火山这边授权是
「产品 + 资源 + 账号」三层绑定的，光在控制台点开通，授权关系不一定落到你账号上。

### 开通自检清单

| # | 检查项 | 说明 |
|---|---|---|
| 1 | 开通的是**大模型音色**不是小模型音色 | 接口不一样，代码用的是大模型的 v3 接口 |
| 2 | API Key 类型选**语音合成**不是推理 | 推理 key 调不了语音 |
| 3 | 资源 ID 选**语音合成**不是方舟 | 方舟是给大模型推理用的 |
| 4 | 账号完成实名认证 | 没认证会直接拒 |
| 5 | 跑 `--check` 自检 | 确认能通再跑整集 |

### 豆包候选音色（都是豆包/抖音/剪映同款）

| 名称 | voice_type | 感觉 |
|---|---|---|
| 甜美桃子 | `zh_female_tianmeitaozi_mars_bigtts` | 甜、软、亲和 |
| 爽快感丝 | `zh_female_shuangkuai_uranus_bigtts` | 爽朗、有劲 |
| 小何 | `zh_female_xiaohe_jupiter_bigtts` | 甜美活泼、甜口音 |

默认用「甜美桃子」，跑 `--check` 看哪个能通，然后改 `config/角色/豆包.yaml` 的
「升级音色」。

---

## 五、硬约束

**每个角色的音色/语速/音调三项必须写全，缺任何一项脚本直接报错退出**，
不做静默兜底——否则某个角色会悄悄用别人的声音，harness 就失控了。

```yaml
配音:
  提供方: edge-tts          # edge-tts / minimax / volcengine
  音色: zh-CN-XiaoyiNeural  # ← 这三项缺一不可
  语速: "+8%"
  音调: "+5Hz"
```

改完记得重跑：

```bash
python3 pipeline/tts_generator.py --episode episodes_output/{题目} --topic {题目}
```

---

## 六、edge-tts 全部可用中文音色（14 个）

### 普通话（6 个）
| 音色 | 性别 | 特点 |
|---|---|---|
| `zh-CN-XiaoxiaoNeural` | 女 | 温暖 |
| `zh-CN-XiaoyiNeural` | 女 | 活泼 |
| `zh-CN-YunjianNeural` | 男 | 浑厚体育解说 |
| `zh-CN-YunxiNeural` | 男 | 活泼阳光 |
| `zh-CN-YunxiaNeural` | 男 | 萌萌童声 |
| `zh-CN-YunyangNeural` | 男 | 专业新闻 |

### 方言（2 个，**都是女声**）
| 音色 | 性别 | 特点 |
|---|---|---|
| `zh-CN-liaoning-XiaobeiNeural` | 女 | 东北话·幽默 |
| `zh-CN-shaanxi-XiaoniNeural` | 女 | 陕西话·明亮 |

> ⚠️ **edge-tts 没有四川话/川渝话**。
> 用普通音色念「巴适得板」= 念四川**词**、念的仍是普通话**发音**，
> 所以听感上「不像四川话」——这是引擎能力上限，不是词写得不对。
> 真川渝话只有火山豆包有，见「六·补」。

---

## 六·补、方言音色对照表（谁有川渝话）

> 2026-12-18 踩坑澄清。
> 之前做了一批「川渝词版」试听，听着不像四川话。根因有两个：
> 1. 那批文件**全部是 edge-tts 生成的**（采样率 24000Hz 单声道 = edge-tts 特征；
>    MiniMax 默认 32000Hz，而且当时 MiniMax 凭据根本没配）。
> 2. edge-tts 的中文方言**只有东北话和陕西话**，压根没有四川话。

### 各引擎的方言能力

| 引擎 | 东北话 | 陕西话 | 川渝话 | 粤语 | 需要 Key |
|---|---|---|---|---|---|
| **edge-tts** | ✅ | ✅ | ❌ | ✅ | 否 |
| **MiniMax** | ❌ | ❌ | ❌ | ✅（`Chinese,Yue`） | 是 |
| **火山豆包** | ✅ | ✅ | ✅ | ✅ | 是 |

> MiniMax 的 `language_boost` 只支持 `Chinese` 和 `Chinese,Yue`，
> **没有四川话**（官方文档 language_boost 取值表）。

### 火山豆包的川渝话音色（官方「方言」段）

| 音色名称 | voice_type | language |
|---|---|---|
| 重庆小伙 | `BV019_streaming` | — |
| 四川甜妹儿 | `BV221_streaming` | — |
| 重庆幺妹儿 | `BV423_streaming` | — |
| 方言灿灿（成都） | `BV704_streaming` | `zh_chengdu` |

`BV704_streaming`（方言灿灿）可以切 8 种方言：
`cn` / `zh_dongbei` / `zh_yueyu` / `zh_shanghai` / `zh_xian` /
`zh_chengdu` / `zh_taipu` / `zh_guangxi`

其他方言音色：东北老铁 `BV021_streaming`、西安佟掌柜 `BV210_streaming`、
沪上阿姐 `BV217_streaming`、广东女仔 `BV424_streaming`、甜美台妹 `BV025_streaming`。

### 试听台

```bash
# 看有哪些方言可用（不需要 key）
python3 pipeline/dialect_audition.py --list

# 生成试听（默认台词就是「巴适得板，这个大观园安逸得很哦！」）
python3 pipeline/dialect_audition.py

# 配了火山凭据后，就能听到真川渝话
export VOLC_TTS_API_KEY=xxx
export VOLC_TTS_RESOURCE_ID=xxx
python3 pipeline/voice_volcengine.py --check    # 先自检
python3 pipeline/dialect_audition.py
```

输出在 `配音试听/方言对比/`。

### 角色 YAML 里怎么写方言

```yaml
说话:
  川渝味:
    常用词:
      巴适: "好、舒服"
      安逸: "舒服"
      巴适得板: "好得很"
    句式:
      - "这个XX安逸得很哦"
```

`episode_builder.py` 会把这段自动识别成「川渝口音」并写进台词本。
用 edge-tts 时这只是**词汇替换**（发音仍是普通话）；
用火山 provider 时才会真正带上川渝腔。

---

## 七、edge-tts 其余音色（粤语 / 台湾国语）

### 粤语（3 个）
| 音色 | 性别 | 特点 |
|---|---|---|
| `zh-HK-HiuGaaiNeural` | 女 | 亲切 |
| `zh-HK-HiuMaanNeural` | 女 | 活泼 |
| `zh-HK-WanLungNeural` | 男 | 沉稳 |

### 台湾国语（3 个）
| 音色 | 性别 | 特点 |
|---|---|---|
| `zh-TW-HsiaoChenNeural` | 女 | 温柔 |
| `zh-TW-HsiaoYuNeural` | 女 | 活泼 |
| `zh-TW-YunJheNeural` | 男 | 稳重 |

---

## 八、故障排查

| 症状 | 原因 | 处理 |
|---|---|---|
| `403` | edge-tts 版本太旧 | `pip3 install -U edge-tts`（必须 7.4+） |
| 声音不对 | 角色配置被改了 | 查 `config/角色/*.yaml` 的「配音」段 |
| 某角色没声音 | 三项缺一 | 脚本会直接报错，照提示补 |
| `没配置 MiniMax 凭据` | 环境变量没设 | `export MINIMAX_API_KEY=... MINIMAX_GROUP_ID=...` |
| `MiniMax 返回错误` | 音色 id 不存在 / 额度用尽 | 换 `提供方参数.模型` 或音色 id；查控制台 |
| `未知提供方 xxx` | 角色 YAML 写错了提供方名 | 只能用 `edge-tts` / `minimax` / `volcengine` |
| 火山 `grant not found` | 授权没落到账号 | 走上面的开通自检清单 |
| 火山 `HTTP 400` | key 类型或资源 ID 选错 | 换「语音合成」的 key 和资源 ID |
| 台词总时长超标 | 方言音素饱满，台词长 30% | 精简台词（但保住角色口癖的核心词） |
