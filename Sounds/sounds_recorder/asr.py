"""语音识别：基于 faster-whisper 的本地多语言转写。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import netenv
from .config import AsrConfig


@dataclass
class Transcript:
    """一段语音的识别结果。"""

    text: str
    language: str | None = None
    language_probability: float = 0.0
    start: float = 0.0
    end: float = 0.0

    @property
    def is_empty(self) -> bool:
        """文本是否为空（仅含空白/标点）。"""
        return not self.text.strip()


class SpeechRecognizer:
    """封装 faster-whisper 模型，提供多语言转写能力。

    language=None 时开启自动语言检测，可识别中文、英文、日文、韩文、
    俄语、法语、德语等 90+ 种语言。
    """

    def __init__(self, config: AsrConfig) -> None:
        self.config = config
        self._model = None

    def load(self) -> None:
        """加载模型（首次使用会下载权重到缓存目录）。"""
        if self._model is not None:
            return

        from faster_whisper import WhisperModel

        kwargs = {
            "device": self.config.device,
            "compute_type": self.config.compute_type,
        }
        if self.config.cpu_threads:
            kwargs["cpu_threads"] = self.config.cpu_threads

        model_name = self.config.model
        # 本机代理会让 huggingface_hub 的下载器失败，改用自带下载器，
        # 并直接指向本地快照目录，加载过程完全不联网。
        if Path(model_name).exists():
            model_path = str(Path(model_name).resolve())
        else:
            from .model_download import download_whisper

            model_path = str(download_whisper(model_name, self.config.download_root or netenv.cache_root()))

        self._model = WhisperModel(model_path, download_root=self.config.download_root, **kwargs)

    @property
    def model(self):
        """确保模型已加载后返回模型对象。"""
        self.load()
        return self._model

    def transcribe(self, audio: np.ndarray) -> Transcript:
        """转写一段音频。

        参数:
            audio: 单声道 float32 音频，采样率 16kHz。

        返回:
            Transcript 识别结果。
        """
        if audio.size == 0:
            return Transcript(text="")

        # 电平过低时模型容易产生臆测文本，直接跳过
        rms = float(np.sqrt(np.mean(np.square(audio))))
        if rms < self.config.min_rms:
            return Transcript(text="")

        model = self.model
        segments, info = model.transcribe(
            audio,
            language=self.config.language,
            beam_size=self.config.beam_size,
            condition_on_previous_text=self.config.condition_on_previous_text,
            initial_prompt=self.config.initial_prompt,
            vad_filter=False,
            word_timestamps=False,
            language_detection_threshold=self.config.lang_detect_threshold,
            language_detection_segments=self.config.lang_detect_segments,
        )

        pieces: list[str] = []
        start = end = 0.0
        for seg in segments:
            text = seg.text.strip()
            if not text:
                continue
            pieces.append(text)
            if start == 0.0:
                start = seg.start
            end = seg.end

        text = " ".join(pieces).strip()
        language = getattr(info, "language", None)
        probability = float(getattr(info, "language_probability", 0.0) or 0.0)

        # 自动语种模式下校正语言误判：模型把中文整句翻成英文（或相反）时，
        # 输出文本与检测到的语种明显不符，此时按检测语种强制重转写一次。
        if self.config.language is None and text and language:
            fixed = self._fix_language_mismatch(audio, text, language, probability)
            if fixed is not None:
                return fixed

        return Transcript(
            text=text,
            language=language,
            language_probability=probability,
            start=start,
            end=end,
        )

    def _transcribe_forced(self, audio: np.ndarray, language: str) -> str:
        """用指定语种重新转写，仅返回文本。"""
        segments, _ = self.model.transcribe(
            audio,
            language=language,
            beam_size=self.config.beam_size,
            condition_on_previous_text=False,
            vad_filter=False,
            word_timestamps=False,
        )
        return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()

    def _fix_language_mismatch(self, audio: np.ndarray, text: str, language: str, probability: float) -> Transcript | None:
        """检测输出文本与语种不符的情况并尝试修复。

        典型症状：说中文被检测成英文，模型直接输出了英文翻译。
        修正手段：按检测到的语种强制重转写，若新结果与语种一致则采用。
        """
        if _text_matches_language(text, language):
            return None

        retried = self._transcribe_forced(audio, language)
        if retried and _text_matches_language(retried, language):
            return Transcript(
                text=retried,
                language=language,
                language_probability=max(probability, 0.99),
            )
        return None

    def detect_language(self, audio: np.ndarray) -> tuple[str, float]:
        """检测音频语言，返回 (语言代码, 置信度)。"""
        model = self.model
        segments, info = model.transcribe(
            audio,
            beam_size=1,
            vad_filter=False,
            condition_on_previous_text=False,
        )
        # 触发一次迭代以得到 info
        for _ in segments:
            break
        return getattr(info, "language", None), float(getattr(info, "language_probability", 0.0) or 0.0)


def _text_matches_language(text: str, language: str) -> bool:
    """粗略判断输出文本的书写系统是否与语种相符。

    用于发现"说中文却输出英文翻译"这类整段错转。
    """
    letters = sum(1 for ch in text if ch.isalpha())
    if letters == 0:
        return True  # 纯数字/标点，无从判断，视为一致

    cjk = sum(
        1
        for ch in text
        if "\u4e00" <= ch <= "\u9fff"  # 汉字
        or "\u3040" <= ch <= "\u30ff"  # 假名
        or "\uac00" <= ch <= "\ud7af"  # 谚文
    )
    cyrillic = sum(1 for ch in text if "\u0400" <= ch <= "\u04ff")
    latin = letters - cjk - cyrillic

    if language in ("zh", "ja", "ko"):
        return cjk / letters > 0.25
    if language in ("ru", "uk", "bg", "sr", "mk"):
        return cyrillic / letters > 0.25
    return latin / letters > 0.6
