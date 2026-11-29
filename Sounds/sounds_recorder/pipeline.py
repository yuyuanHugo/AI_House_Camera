"""转写流程编排：采集 -> 分段 -> 识别 -> 输出。

处理策略：
    1. 麦克风持续输出音频块，累积到缓冲区；
    2. 用 VAD 找出语音片段，语音段结束后保留一小段静音再提交，
       避免把一句话切断；
    3. 语音片段交给 faster-whisper 做多语言转写；
    4. 非语音片段（音乐、喇叭声等）按固定窗口交给 AudioSet 模型识别事件；
    5. 结果按 [时间戳] 内容 写入文件。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

from .asr import SpeechRecognizer, Transcript
from .audio_capture import MicrophoneCapture
from .config import AppConfig
from .events import AudioEventDetector
from .vad import VoiceActivityDetector
from .writer import ResultWriter

SAMPLE_RATE = 16000


@dataclass
class Segment:
    """一个待识别的音频片段。"""

    audio: np.ndarray
    start: float
    """片段在当前缓冲区中的起始秒数。"""
    is_speech: bool


def decode_audio(path: Path, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """从视频/音频文件里解码出单声道 float32 PCM（16kHz）。"""
    import av

    with av.open(str(path)) as container:
        if not container.streams.audio:
            raise SystemExit(f"这个文件里没有音轨：{path}")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=sample_rate)
        chunks: list[np.ndarray] = []
        for frame in container.decode(audio=0):
            for rf in resampler.resample(frame):
                arr = rf.to_ndarray().reshape(-1)
                if arr.size:
                    chunks.append(arr)
    if not chunks:
        return np.empty(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0

class TranscriptionPipeline:
    """把麦克风音频实时转写并落盘。"""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.capture = MicrophoneCapture(
            sample_rate=config.audio.sample_rate,
            channels=config.audio.channels,
            device=config.audio.device,
            device_index=config.audio.device_index,
            block_ms=config.audio.block_ms,
            buffer_seconds=config.audio.buffer_seconds,
        )
        self.vad = VoiceActivityDetector(config.vad)
        self.recognizer = SpeechRecognizer(config.asr)
        self.events = AudioEventDetector(config.events)
        self.writer = ResultWriter(config.output)

        self._pending = np.empty(0, dtype=np.float32)
        """尚未处理的音频。"""
        self._pending_start = datetime.now()
        """_pending[0] 对应的真实时间。"""

        self._last_event_labels: tuple[str, ...] = ()
        """上一次写入的环境音标签，用于抑制重复输出。"""
        self._last_event_time = 0.0
        """上一次写入环境音的时刻（monotonic）。"""

    # ------------------------------------------------------------------
    # 时间换算
    # ------------------------------------------------------------------
    def _time_at(self, offset: float) -> datetime:
        """把缓冲区内的偏移秒数换算为真实时间。"""
        return self._pending_start + timedelta(seconds=offset)

    def _consume(self, samples: int) -> None:
        """丢弃缓冲区开头已经处理完的样本，并推进起始时间。"""
        if samples <= 0:
            return
        self._pending = self._pending[samples:]
        self._pending_start = self._pending_start + timedelta(seconds=samples / SAMPLE_RATE)

    # ------------------------------------------------------------------
    # 分段
    # ------------------------------------------------------------------
    def _spans(self, audio: np.ndarray) -> list[tuple[int, int]]:
        """返回语音区间的采样点索引。"""
        if not self.config.vad.enabled:
            return []
        return self.vad.detect_samples(audio)

    def _segments(self, audio: np.ndarray, spans: list[tuple[int, int]]) -> list[Segment]:
        """按语音区间把音频切分为语音片段与非语音片段。"""
        segments: list[Segment] = []
        cursor = 0
        for start, end in spans:
            if start > cursor:
                segments.append(
                    Segment(audio=audio[cursor:start], start=cursor / SAMPLE_RATE, is_speech=False)
                )
            segments.append(
                Segment(audio=audio[start:end], start=start / SAMPLE_RATE, is_speech=True)
            )
            cursor = end
        if cursor < len(audio):
            segments.append(
                Segment(audio=audio[cursor:], start=cursor / SAMPLE_RATE, is_speech=False)
            )
        return segments

    def _has_energy(self, audio: np.ndarray) -> bool:
        """判断非语音片段是否有足够能量（过滤纯静音）。"""
        if audio.size == 0:
            return False
        rms = float(np.sqrt(np.mean(np.square(audio))))
        return rms > self.config.events.min_rms

    # ------------------------------------------------------------------
    # 识别
    # ------------------------------------------------------------------
    def _process_segment(self, segment: Segment) -> str | None:
        """识别单个片段，返回可写入的文本。"""
        if segment.is_speech:
            transcript: Transcript = self.recognizer.transcribe(segment.audio)
            if not transcript.is_empty:
                text = transcript.text
                if self.config.events.enabled and self.config.events.merge_into_speech:
                    labels = self.events.describe(segment.audio)
                    if labels:
                        text = f"{text}  [环境音: {', '.join(labels)}]"
                return text
            # 语音片段没有文字：多半是音乐、喇叭等被 VAD 误判为语音的声音，
            # 用更低的阈值做事件识别找回它们（片段较短，AST 置信度被稀释）
            if self.config.events.enabled:
                labels = self.events.describe(
                    segment.audio, threshold=self.config.events.threshold * 0.7
                )
                if labels:
                    return f"[环境音] {', '.join(labels)}"
            return None

        # 非语音片段：只对有能量、且足够长的部分做事件识别
        if not self.config.events.enabled:
            return None
        if segment.audio.size / SAMPLE_RATE < self.config.events.min_event_duration_s:
            return None
        if not self._has_energy(segment.audio):
            return None

        labels = self.events.describe(segment.audio)
        if not labels:
            return None
        return f"[环境音] {', '.join(labels)}"

    def _emit(self, segment: Segment) -> None:
        """识别片段并把结果写入文件。"""
        text = self._process_segment(segment)
        if not text:
            return
        timestamp = self._time_at(segment.start)
        line = self.writer.write(text, timestamp)
        print(f"  {line}", flush=True)

    def _emit_event_window(self, audio: np.ndarray, start: float) -> None:
        """识别一个纯环境音窗口，重复标签会被抑制。"""
        if not self.config.events.enabled:
            return
        if audio.size / SAMPLE_RATE < self.config.events.min_event_duration_s:
            return
        if not self._has_energy(audio):
            return

        labels = self.events.describe(audio)
        if not labels:
            return

        key = tuple(labels)
        now = time.monotonic()
        if key == self._last_event_labels and (now - self._last_event_time) < self.config.events.repeat_suppress_s:
            return
        self._last_event_labels = key
        self._last_event_time = now

        line = self.writer.write(f"[环境音] {', '.join(labels)}", self._time_at(start))
        print(f"  {line}", flush=True)

    # ------------------------------------------------------------------
    # 主循环
    # ------------------------------------------------------------------
    def run(self) -> None:
        """开始录音并持续转写，直到达到设定时长或用户中断。"""
        # 先加载模型再开麦：模型加载可能耗时十几秒，
        # 若在开麦之后加载，这段时间的音频会被丢弃，录制时长也不准。
        print(f"语音识别模型：{self.config.asr.model}", flush=True)
        if self.config.events.enabled:
            print(f"环境声音模型：{self.config.events.model}", flush=True)
        self.recognizer.load()
        if self.config.events.enabled:
            self.events.load()

        deadline = None
        if self.config.duration:
            deadline = time.monotonic() + self.config.duration

        with self.capture:
            print(f"正在监听麦克风：{self.capture.device_description}", flush=True)
            print(f"结果写入：{self.writer.path}", flush=True)
            print("按 Ctrl+C 结束录制。\n", flush=True)

            try:
                self._loop(deadline)
            except KeyboardInterrupt:
                print("\n正在结束录制…", flush=True)

            # 处理缓冲区中剩余的音频
            self._flush_remaining()

        self.writer.close()
        print(f"录制结束，结果已保存到 {self.writer.path}", flush=True)

    def run_file(self) -> None:
        """识别一个文件里的声音（不用麦克风）。"""
        from pathlib import Path

        path = Path(str(self.config.input_path))
        if not path.is_file():
            raise SystemExit(f"文件不存在：{path}")

        print(f"语音识别模型：{self.config.asr.model}", flush=True)
        if self.config.events.enabled:
            print(f"环境声音模型：{self.config.events.model}", flush=True)
        self.recognizer.load()
        if self.config.events.enabled:
            self.events.load()

        audio = decode_audio(path, SAMPLE_RATE)
        total = len(audio) / SAMPLE_RATE
        if not len(audio):
            raise SystemExit("文件里没有可解码的音频")
        print(f"文件：{path.name}  时长 {total:.1f} 秒", flush=True)
        print(f"结果写入：{self.writer.path}\n", flush=True)

        self._pending_start = datetime.now()
        chunk = int(15 * SAMPLE_RATE)
        for start in range(0, len(audio), chunk):
            self._pending = audio[start : start + chunk].astype(np.float32)
            spans = self._spans(self._pending)
            self._emit_region(self._pending, spans)
            self._consume(len(self._pending))

        self.writer.close()
        print(f"识别结束，结果已保存到 {self.writer.path}", flush=True)

    def _loop(self, deadline: float | None) -> None:
        """主采集循环。"""
        silence_samples = int(self.config.silence_timeout * SAMPLE_RATE)

        while True:
            if deadline is not None and time.monotonic() >= deadline:
                break

            block = self.capture.read(timeout=0.5)
            if block is None:
                # 采集设备已停止（如被拔出）时退出，而不是空转
                stop_event = getattr(self.capture, "_stop_event", None)
                if stop_event is not None and stop_event.is_set():
                    break
                continue

            self._pending = (
                np.concatenate([self._pending, block]) if self._pending.size else block.astype(np.float32)
            )

            spans = self._spans(self._pending)

            if not self.config.vad.enabled:
                # 关闭 VAD 时按固定窗口整体转写
                window = int(self.config.asr.window_s * SAMPLE_RATE)
                ready = (len(self._pending) // window) * window
                if ready > 0:
                    self._emit(
                        Segment(self._pending[:ready], 0.0, is_speech=True)
                    )
                    self._consume(ready)
                continue

            if spans:
                # 最后一段语音还没确认结束（后面静音不足），先只提交到它开始之前
                last_end = spans[-1][1]
                closed = last_end if (len(self._pending) - last_end) >= silence_samples else spans[-1][0]
            else:
                closed = 0

            if closed > 0:
                self._emit_region(self._pending[:closed], spans)
                self._consume(closed)
                continue

            # 整个缓冲区都没有语音：按固定窗口做环境音识别
            if not spans:
                self._scan_event_window()

    def _emit_region(self, audio: np.ndarray, spans: list[tuple[int, int]]) -> None:
        """处理一段已经确定结束的音频。"""
        clipped = [(s, e) for s, e in spans if e <= len(audio)]
        for segment in self._segments(audio, clipped):
            self._emit(segment)

    def _scan_event_window(self) -> None:
        """在没有语音时，取出一个定长窗口做环境音识别。"""
        window = int(self.config.events.window_s * SAMPLE_RATE)
        if len(self._pending) < window:
            return
        chunk = self._pending[:window]
        self._emit_event_window(chunk, 0.0)
        self._consume(window)

    def _flush_remaining(self) -> None:
        """处理停止时缓冲区里的残留音频。"""
        if self._pending.size == 0:
            return
        spans = self._spans(self._pending)
        self._emit_region(self._pending, spans)
        self._pending = np.empty(0, dtype=np.float32)
