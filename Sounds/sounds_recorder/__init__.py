"""基于麦克风录音 + 本地 AI 语音识别的实时转写工具。

模块划分：
    config        配置定义（YAML + 命令行覆盖）
    audio_capture 麦克风采集
    vad           语音活动检测（Silero VAD）
    asr           多语言语音识别（faster-whisper）
    events        环境声音事件识别（AudioSet AST 模型）
    pipeline      采集 -> 分段 -> 识别 -> 输出 的编排
    writer        结果文件写入（[时间戳] 内容）
"""

__all__ = [
    "config",
    "audio_capture",
    "vad",
    "asr",
    "events",
    "pipeline",
    "writer",
]
