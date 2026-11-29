"""语音活动检测（VAD）。

使用 faster-whisper 内置的 Silero VAD（ONNX 运行时），无需联网下载额外模型。
"""

from __future__ import annotations

import numpy as np

from .config import VadConfig


class VoiceActivityDetector:
    """基于 Silero VAD 的语音片段切分。"""

    def __init__(self, config: VadConfig) -> None:
        self.config = config

    def _get_vad(self):
        """延迟导入，构造 VAD 推理器。"""
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        options = VadOptions(
            threshold=self.config.threshold,
            min_speech_duration_ms=self.config.min_speech_ms,
            max_speech_duration_s=self.config.max_speech_s,
            min_silence_duration_ms=self.config.min_silence_ms,
            speech_pad_ms=self.config.speech_pad_ms,
        )
        return get_speech_timestamps, options

    def detect(self, audio: np.ndarray) -> list[tuple[float, float]]:
        """检测音频中的语音区间。

        参数:
            audio: 单声道 float32 音频，采样率 16kHz。

        返回:
            [(开始秒, 结束秒), ...] 按时间升序排列。
        """
        if audio.size == 0:
            return []

        get_speech_timestamps, options = self._get_vad()
        segments = get_speech_timestamps(audio, options)

        spans: list[tuple[float, float]] = []
        for seg in segments:
            start = seg["start"] / 16000.0
            end = seg["end"] / 16000.0
            if end > start:
                spans.append((start, end))
        return spans

    def detect_samples(self, audio: np.ndarray) -> list[tuple[int, int]]:
        """同 detect，但返回采样点索引。"""
        return [(int(s * 16000), int(e * 16000)) for s, e in self.detect(audio)]
