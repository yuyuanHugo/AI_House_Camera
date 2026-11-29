"""流水线分段逻辑的离线单元测试（不加载真实模型）。

用假的识别器/事件检测器替换真实模型，只验证：
    - 语音段是否被正确切分并提交
    - 纯环境音窗口是否被识别并输出
    - 时间戳是否随缓冲区推进

用法：
    python tools/test_pipeline.py
"""

from __future__ import annotations

import sys
import threading
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sounds_recorder.config import AppConfig, AsrConfig, EventConfig, OutputConfig, VadConfig  # noqa: E402
from sounds_recorder.pipeline import Segment, TranscriptionPipeline  # noqa: E402
from sounds_recorder.writer import ResultWriter  # noqa: E402

SR = 16000


class FakeCapture:
    """假的麦克风：按脚本返回音频块，用完后触发停止条件。"""

    def __init__(self, blocks: list[np.ndarray]):
        self._blocks = list(blocks)
        self._stop_event = threading.Event()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    @property
    def device_description(self) -> str:
        return "fake"

    def read(self, timeout: float = 0.5):
        if self._blocks:
            return self._blocks.pop(0)
        self._stop_event.set()
        return None


class FakeRecognizer:
    """假的语音识别器：只报告是否有语音。"""

    def __init__(self):
        self.calls = 0

    def load(self):
        return None

    def transcribe(self, audio):
        from sounds_recorder.asr import Transcript

        self.calls += 1
        rms = float(np.sqrt(np.mean(np.square(audio)))) if audio.size else 0.0
        if rms > 0.05:
            return Transcript(text=f"语音#{self.calls}", language="zh", language_probability=1.0)
        return Transcript(text="")


class FakeEvents:
    """假的事件检测器：非静音就报"音乐"。"""

    def __init__(self):
        self.calls = 0

    def load(self):
        return None

    def describe(self, audio):
        self.calls += 1
        rms = float(np.sqrt(np.mean(np.square(audio)))) if audio.size else 0.0
        return ["音乐(90%)"] if rms > 0.02 else []


def tone(seconds: float, freq: float = 220.0, amp: float = 0.4) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * SR), dtype=np.float32)


def make_speech() -> np.ndarray:
    """用 Windows SAPI 合成中文语音（VAD 能识别的那种）。"""
    wav_path = Path("D:/tmp/pipeline_test_speech.wav")
    wav_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        import win32com.client

        speech = win32com.client.Dispatch("SAPI.SpVoice")
        stream = win32com.client.Dispatch("SAPI.SpFileStream")
        stream.Open(str(wav_path), 3, False)
        speech.AudioOutputStream = stream
        speech.Speak("这是一段测试语音，今天的天气非常好。")
        stream.Close()
    except Exception as exc:
        print(f"  [警告] 无法调用 SAPI 生成语音：{exc}")
        return np.empty(0, dtype=np.float32)

    with wave.open(str(wav_path), "rb") as wav:
        raw = wav.readframes(wav.getnframes())
        sr = wav.getframerate()
        channels = wav.getnchannels()

    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    if sr != SR:
        idx = np.linspace(0, len(audio) - 1, int(len(audio) * SR / sr))
        audio = np.interp(idx, np.arange(len(audio)), audio).astype(np.float32)
    return audio


def build_pipeline(blocks: list[np.ndarray], out_path: Path) -> TranscriptionPipeline:
    config = AppConfig(
        vad=VadConfig(min_silence_ms=500, speech_pad_ms=100),
        asr=AsrConfig(model="fake", language="zh"),
        events=EventConfig(threshold=0.25, window_s=4.0, repeat_suppress_s=1.0),
        output=OutputConfig(path=str(out_path)),
        duration=None,
        silence_timeout=1.0,
    )
    pipeline = TranscriptionPipeline.__new__(TranscriptionPipeline)
    pipeline.config = config
    pipeline.capture = FakeCapture(blocks)
    pipeline.vad = __import__("sounds_recorder.vad", fromlist=["x"]).VoiceActivityDetector(config.vad)
    pipeline.recognizer = FakeRecognizer()
    pipeline.events = FakeEvents()
    pipeline.writer = ResultWriter(config.output)
    pipeline._pending = np.empty(0, dtype=np.float32)
    from datetime import datetime

    pipeline._pending_start = datetime(2026, 10, 25, 14, 30, 0)
    pipeline._last_event_labels = ()
    pipeline._last_event_time = 0.0
    return pipeline


def main() -> int:
    out = Path("D:/tmp/pipeline_test.txt")
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()

    # 场景：真实语音 + 静音 + 持续音乐（无语音）
    speech = make_speech()
    if speech.size == 0:
        print("无法生成语音样本，测试中止")
        return 1

    blocks = [speech, silence(2.0), tone(6.0, 330.0, 0.35)]

    pipeline = build_pipeline(blocks, out)
    pipeline._loop(None)
    pipeline._flush_remaining()
    pipeline.writer.close()

    lines = out.read_text(encoding="utf-8").strip().splitlines() if out.exists() else []
    print("输出：")
    for line in lines:
        print(f"  {line}")

    failures: list[str] = []

    # 1) 必须有语音转写结果
    if not any("语音#" in line for line in lines):
        failures.append("没有产生语音转写结果")

    # 2) 必须有环境音结果
    if not any("[环境音]" in line for line in lines):
        failures.append("没有产生环境音结果")

    # 3) 格式必须是 [时间戳] 内容
    import re

    pattern = re.compile(r"^\[\d{4}-\d{2}-\d{2}_\d{2}:\d{2}:\d{2}\] .+$")
    for line in lines:
        if not pattern.match(line):
            failures.append(f"格式不正确：{line}")

    # 4) 语音行的时间戳应早于环境音行
    speech_idx = next((i for i, l in enumerate(lines) if "语音#" in l), None)
    event_idx = next((i for i, l in enumerate(lines) if "[环境音]" in l), None)
    if speech_idx is not None and event_idx is not None and speech_idx > event_idx:
        failures.append("时间戳顺序错误：环境音早于语音")

    print()
    if failures:
        print("测试未通过：")
        for item in failures:
            print(f"  ✗ {item}")
        return 1
    print("流水线测试通过 ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main())
