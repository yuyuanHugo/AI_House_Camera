"""video_describer：视频 → 介绍文字（本地 AI，完全离线）。

音轨用 faster-whisper 转写，画面用 BLIP 生成英文描述并经 opus-mt
翻译成中文，最终输出"概览 + 时间线"形式的介绍文本。
"""

from . import netenv  # noqa: F401  (导入即修复 SSL / 缓存路径)

__version__ = "0.1.0"
