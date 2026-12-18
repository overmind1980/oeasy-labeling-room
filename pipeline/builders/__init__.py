#!/usr/bin/env python3
# ============================================================
# 子构建器集合
#
# 每个子构建器都是一个独立程序，可单独运行：
#   python3 pipeline/builders/script.py       --topic 红楼梦   → 剧本/红楼梦剧本.md
#   python3 pipeline/builders/lines.py        --topic 红楼梦   → 剧本/台词本.txt + 情绪本.txt
#   python3 pipeline/builders/voice_tasks.py  --topic 红楼梦   → 剧本/语音生成任务清单.yaml
#   python3 pipeline/builders/image_tasks.py  --topic 红楼梦   → 剧本/图像生成任务清单.yaml
#   python3 pipeline/builders/video_tasks.py  --topic 红楼梦   → 剧本/视频生成任务清单.yaml
#   python3 pipeline/builders/storyboard.py   --topic 红楼梦   → 分镜头脚本.md
#
# 总调用（一次跑完全部）：
#   python3 pipeline/episode_builder.py --topic 红楼梦
# ============================================================
