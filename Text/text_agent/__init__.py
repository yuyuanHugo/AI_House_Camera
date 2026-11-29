"""Text —— 把视频报告和声音转写当成知识库，用 agent 回答用户提问。

数据来源（由另外两个程序产生）：
  * Vedio  → video_intro/<视频名>_介绍.txt（按时间段逐条描述）
  * Sounds → sounds_res.txt（[时间] 语音/环境音）
"""

__all__ = ["__version__"]

__version__ = "1.0.0"
