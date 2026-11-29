"""语音转写：faster-whisper（本地模型，CPU int8）。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SpeechSegment:
    """一段语音及其时间范围（秒）。"""

    start_s: float
    end_s: float
    text: str


class SpeechTranscriber:
    """faster-whisper 封装。"""

    def __init__(self, model_path, device: str = "cpu", compute_type: str = "int8"):
        from faster_whisper import WhisperModel

        self.model = WhisperModel(str(model_path), device=device, compute_type=compute_type)

    def transcribe(
        self,
        audio_f32: "object",  # np.ndarray float32 mono 16kHz
        language: str | None = None,
        beam_size: int = 5,
        vad_filter: bool = True,
        condition_on_previous_text: bool = False,
    ) -> list[SpeechSegment]:
        """转写整段音频，返回按时间排序的语音片段。"""
        segments, _info = self.model.transcribe(
            audio_f32,
            language=language,
            beam_size=beam_size,
            vad_filter=vad_filter,
            condition_on_previous_text=condition_on_previous_text,
        )
        result: list[SpeechSegment] = []
        for seg in segments:
            text = seg.text.strip()
            if text:
                result.append(SpeechSegment(seg.start, seg.end, text))
        return result
