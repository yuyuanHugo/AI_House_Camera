"""真实麦克风测试：扬声器播放测试音频，同时用真实麦克风采集。

验证真实环境（房间声学、真实麦克风灵敏度）下能否正确识别语音与环境音。

用法：
    python tools/real_mic_test.py [麦克风索引] [扬声器索引]
"""

from __future__ import annotations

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
    audio = np.concatenate(parts).astype(np.float32)
    peak = float(np.max(np.abs(audio)))
    if peak > 0:
        audio = audio / peak * 0.7
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SR)
        wav.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())


def pick_output(devices, sd) -> int:
    """挑一个能用的输出设备。"""
    candidates: list[int] = []
    if len(sys.argv) > 2:
        candidates.append(int(sys.argv[2]))
    else:
        default = sd.default.device
        try:
            candidates.append(int(default[1]))
        except (TypeError, IndexError, KeyError):
            pass
    candidates += [
        d["index"]
        for d in devices
        if d["max_output_channels"] > 0 and "CABLE" not in d["name"] and d["name"]
    ]

    for idx in candidates:
        try:
            sd.check_output_settings(device=idx, samplerate=SR)
            return idx
        except Exception:
            continue
    raise RuntimeError("没有可用的音频输出设备")


def main() -> int:
    import sounddevice as sd

    devices = sd.query_devices()
    mic_idx = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    spk_idx = pick_output(devices, sd)

    print(f"麦克风[{mic_idx}]：{devices[mic_idx]['name']}")
    print(f"扬声器[{spk_idx}]：{devices[spk_idx]['name']}")

    wav_path = Path("D:/tmp/real_mic_input.wav")
    speech, _ = make_speech()
    build_wav(wav_path, [speech, make_music(), make_horn()])

    out_res = Path("D:/tmp/real_mic_res.txt")
    if out_res.exists():
        out_res.unlink()

    def play() -> None:
        time.sleep(1.5)
        with wave.open(str(wav_path), "rb") as wav:
            data = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        sd.play(data, samplerate=SR, device=spk_idx, blocking=True)
        print("（播放结束）", flush=True)

    config = AppConfig(
        vad=VadConfig(min_silence_ms=500, speech_pad_ms=150),
        asr=AsrConfig(model="small", language=None, download_root="D:/hf_cache"),
        events=EventConfig(threshold=0.25, window_s=8.0, repeat_suppress_s=2.0, download_root="D:/hf_cache"),
        output=OutputConfig(path=str(out_res)),
        duration=40.0,
        silence_timeout=1.0,
    )

    pipeline = TranscriptionPipeline(config)
    pipeline.capture._device_index = mic_idx

    pipeline.recognizer.load()
    pipeline.events.load()

    threading.Thread(target=play, daemon=True).start()

    with pipeline.capture:
        print(f"正在监听：{pipeline.capture.device_description}", flush=True)
        deadline = time.monotonic() + config.duration

        # 旁路保存采集到的音频，便于事后分析电平
        collected: list[np.ndarray] = []
        original_read = pipeline.capture.read

        def read_and_keep(timeout: float = 0.5):
            block = original_read(timeout)
            if block is not None:
                collected.append(block)
            return block

        pipeline.capture.read = read_and_keep

        pipeline._loop(deadline)
        pipeline._flush_remaining()
    pipeline.writer.close()

    # 保存采集到的音频，便于分析电平与识别质量
    cap_file = Path("D:/tmp/real_mic_captured.wav")
    if collected:
        captured = np.concatenate(collected).astype(np.float32)
        with wave.open(str(cap_file), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(SR)
            wav.writeframes((np.clip(captured, -1, 1) * 32767).astype(np.int16).tobytes())
        rms = float(np.sqrt(np.mean(np.square(captured))))
        print(f"采集 RMS {rms:.5f}（{20 * np.log10(rms + 1e-9):.1f} dBFS）已存 {cap_file}")

    print()
    print("=" * 64)
    if out_res.exists():
        content = out_res.read_text(encoding="utf-8").strip()
        print("结果：")
        for line in content.splitlines() if content else []:
            print(f"  {line}")
        if content:
            return 0
    print("没有产生任何结果")
    return 1


if __name__ == "__main__":
    sys.exit(main())
