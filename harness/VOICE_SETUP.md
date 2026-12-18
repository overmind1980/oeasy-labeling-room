# 语音配置说明（已合并）

> 📖 **完整内容已移到 [README_VOICE.md](./README_VOICE.md)**

新的 `README_VOICE.md` 里包含：

| 章节 | 内容 |
|---|---|
| 一、当前分配 | 五个角色的完整音色表 + 设计说明 |
| 二、三条设计原则 | 方言点到为止 / MiniMax 不用方言 / 推理角色不用方言 |
| 三、先试听 | `voice_audition.py` 用法 |
| 四、可选增强：豆包官方语音 | 火山引擎接入 + 开通自检清单 + 上次的坑 |
| 五、硬约束 | 音色/语速/音调三项缺一不可 |
| 六、edge-tts 全部中文音色 | 14 个（含方言/粤语/台湾国语） |
| 七、故障排查 | 常见报错对照表 |

---

## 速查

```bash
# 试听所有候选音色
python3 pipeline/voice_audition.py --out /tmp/音色试听

# 重生成整集配音
python3 pipeline/tts_generator.py --episode episodes_output/{题目} --topic {题目}

# 豆包官方语音自检
python3 pipeline/voice_volcengine.py --check
```

角色音色配置在 `config/角色/*.yaml` 的「配音」段（硬约束，缺项直接报错）。
