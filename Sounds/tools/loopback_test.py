"""端到端回环测试：把合成音频播到 CABLE Input，同时从 CABLE Output 采集。

验证真实采集 -> VAD -> 语音识别 -> 环境音识别 -> 写文件 的完整链路。
需要安装 VB-CABLE（设备名含 CABLE）。

用法：
    python tools/loopback_test.py
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sounds_recorder import netenv  # noqa: E402,F401
from sounds_recorder.config import AppConfig, AsrConfig, EventConfig, OutputConfig, VadConfig  # noqa: E402
from sounds_recorder.pipeline import TranscriptionPipeline  # noqa: E402

SR = 16000
sys.path.insert(0, str(Path(__file__).resolve().parent))
from selfcheck import make_horn, make_music, make_speech  # noqa: E402


def build_wav(path: Path, parts: list[np.ndarray]) -> None:
    """把若干段音频拼成 wav。"""
    audio = np.concatenate(parts).astype(np.float32)
    peak = float(np.max(np.abs(audio)))
    if peak > 0:
        audio = audio / peak * 0.8
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SR)
        wav.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())


def main() -> int:
    import sounddevice as sd

    devices = sd.query_devices()
    out_idx = next(
        (d["index"] for d in devices if "CABLE Input" in d["name"] and d["max_output_channels"] > 0),
        None,
    )
    in_idx = next(
        (d["index"] for d in devices if "CABLE Output" in d["name"] and d["max_input_channels"] > 0),
        None,
    )
    if out_idx is None or in_idx is None:
        print("未找到 VB-CABLE 设备，无法做回环测试。")
        print("请安装 VB-CABLE，或改用真实麦克风配合人工发声测试。")
        return 2

    print(f"播放设备：[{out_idx}] {devices[out_idx]['name']}")
    print(f"采集设备：[{in_idx}] {devices[in_idx]['name']}")

    wav_path = Path("D:/tmp/loopback_input.wav")
    speech, _ = make_speech()
    build_wav(wav_path, [speech, make_music(), make_horn()])
    print(f"输入音频：{wav_path}（语音 + 音乐 + 喇叭声）")

    out_res = Path("D:/tmp/loopback_res.txt")
    if out_res.exists():
        out_res.unlink()

    def play() -> None:
        time.sleep(1.0)
        with wave.open(str(wav_path), "rb") as wav:
            data = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        sd.play(data, samplerate=SR, device=out_idx, blocking=True)

    config = AppConfig(
        vad=VadConfig(min_silence_ms=500, speech_pad_ms=150),
        asr=AsrConfig(model="small", language=None, download_root="D:/hf_cache"),
        events=EventConfig(threshold=0.25, window_s=8.0, repeat_suppress_s=2.0, download_root="D:/hf_cache"),
        output=OutputConfig(path=str(out_res)),
        duration=45.0,
        silence_timeout=1.0,
    )

    pipeline = TranscriptionPipeline(config)
    pipeline.capture._device_index = in_idx

    # 先加载模型，再开始播放，避免模型加载时间吃掉录音窗口
    pipeline.recognizer.load()
    pipeline.events.load()

    thread = threading.Thread(target=play, daemon=True)

    with pipeline.capture:
        print(f"正在监听：{pipeline.capture.device_description}")
        thread.start()
        deadline = time.monotonic() + config.duration
        pipeline._loop(deadline)
        pipeline._flush_remaining()
    pipeline.writer.close()
    thread.join(timeout=5)

    print()
    print("=" * 64)
    if out_res.exists():
        content = out_res.read_text(encoding="utf-8").strip()
        print("结果文件内容：")
        for line in content.splitlines() if content else []:
            print(f"  {line}")
        if content:
            return 0
    print("没有产生任何结果")
    return 1


if __name__ == "__main__":
    sys.exit(main())
