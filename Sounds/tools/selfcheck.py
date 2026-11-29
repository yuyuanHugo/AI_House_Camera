"""离线自检脚本：验证 VAD、语音识别、环境声音识别与输出格式。

用 Windows SAPI 合成中文语音、用 numpy 合成音乐与喇叭声，
确认整条链路（无需麦克风）能正确产出 [时间戳] 内容 格式的结果。

用法：
    python tools/selfcheck.py
"""

from __future__ import annotations

import sys
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sounds_recorder import netenv  # noqa: E402,F401  (导入即修复 SSL/缓存)
from sounds_recorder.asr import SpeechRecognizer  # noqa: E402
from sounds_recorder.config import AsrConfig, EventConfig, OutputConfig, VadConfig  # noqa: E402
from sounds_recorder.events import AudioEventDetector  # noqa: E402
from sounds_recorder.vad import VoiceActivityDetector  # noqa: E402
from sounds_recorder.writer import ResultWriter  # noqa: E402

SAMPLE_RATE = 16000
CACHE = "D:/hf_cache"
TMP = Path("D:/tmp")


def make_speech() -> tuple[np.ndarray, str]:
    """用 Windows SAPI 合成中文语音。"""
    text = "这是一段中文语音识别测试，今天的天气非常好。"
    wav_path = TMP / "selftest_speech.wav"
    TMP.mkdir(parents=True, exist_ok=True)

    try:
        import win32com.client

        speech = win32com.client.Dispatch("SAPI.SpVoice")
        stream = win32com.client.Dispatch("SAPI.SpFileStream")
        stream.Open(str(wav_path), 3, False)
        speech.AudioOutputStream = stream
        speech.Speak(text)
        stream.Close()
    except Exception as exc:
        print(f"  [跳过] 无法调用 SAPI 生成语音：{exc}")
        return np.empty(0, dtype=np.float32), text

    with wave.open(str(wav_path), "rb") as wav:
        raw = wav.readframes(wav.getnframes())
        sr = wav.getframerate()
        channels = wav.getnchannels()

    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    if sr != SAMPLE_RATE:
        idx = np.linspace(0, len(audio) - 1, int(len(audio) * SAMPLE_RATE / sr))
        audio = np.interp(idx, np.arange(len(audio)), audio).astype(np.float32)
    return audio, text


def make_music() -> np.ndarray:
    """合成一段接近真实音乐的片段（旋律 + 和弦 + 鼓点 + 噪声质感）。"""
    duration = 10.0
    t = np.arange(int(duration * SAMPLE_RATE)) / SAMPLE_RATE
    audio = np.zeros_like(t)

    # 旋律：五声音阶，每 0.5 秒换一个音，带谐波与衰减包络
    scale = [261.63, 293.66, 329.63, 392.00, 440.00]
    for i in range(int(duration / 0.5)):
        start = i * 0.5
        f0 = scale[i % len(scale)] * (2 if i % 7 == 0 else 1)
        s = int(start * SAMPLE_RATE)
        e = min(s + int(0.5 * SAMPLE_RATE), len(audio))
        if e <= s:
            continue
        seg = t[s:e] - start
        env = np.exp(-3.0 * seg)
        audio[s:e] += env * (
            0.35 * np.sin(2 * np.pi * f0 * seg)
            + 0.20 * np.sin(2 * np.pi * f0 * 2 * seg)
            + 0.12 * np.sin(2 * np.pi * f0 * 3 * seg)
            + 0.07 * np.sin(2 * np.pi * f0 * 4 * seg)
        )

    # 和弦伴奏：每 2 秒换一次和弦
    chords = [
        [130.81, 164.81, 196.00],
        [146.83, 174.61, 220.00],
        [123.47, 164.81, 196.00],
        [130.81, 196.00, 261.63],
    ]
    for i in range(int(duration / 2.0)):
        start = i * 2.0
        s = int(start * SAMPLE_RATE)
        e = min(s + int(2.0 * SAMPLE_RATE), len(audio))
        seg = t[s:e] - start
        env = np.minimum(1.0, seg * 8) * np.exp(-0.5 * seg)
        for f in chords[i % len(chords)]:
            audio[s:e] += 0.10 * env * np.sin(2 * np.pi * f * seg)

    # 鼓点：低频冲击 + 高频噪声
    for beat in np.arange(0, duration, 0.5):
        s = int(beat * SAMPLE_RATE)
        e = min(s + int(0.15 * SAMPLE_RATE), len(audio))
        n = e - s
        if n <= 0:
            continue
        env = np.exp(-np.linspace(0, 14, n))
        sweep = np.cumsum(np.linspace(110, 45, n)) / SAMPLE_RATE
        audio[s:e] += 0.30 * env * np.sin(2 * np.pi * sweep)
        audio[s:e] += 0.05 * env * np.random.default_rng(42).standard_normal(n)

    peak = np.max(np.abs(audio))
    return (audio / peak * 0.85).astype(np.float32) if peak > 0 else audio


def make_horn() -> np.ndarray:
    """合成一段喇叭声（方波双振荡器 + 二次谐波 + 噪声 + 轻微颤音）。

    真实车笛是失谐的方波双音，AST 依赖这些特征才能判为喇叭类事件，
    正弦波会被识别成 Sine wave。
    """
    duration = 10.0
    t = np.arange(int(duration * SAMPLE_RATE)) / SAMPLE_RATE
    f0 = 460.0
    vib = 1 + 0.004 * np.sin(2 * np.pi * 5.5 * t)
    p1 = np.cumsum(f0 * vib) / SAMPLE_RATE
    p2 = np.cumsum(f0 * 1.32 * vib) / SAMPLE_RATE
    sig = 0.60 * np.sign(np.sin(2 * np.pi * p1)) + 0.40 * np.sign(np.sin(2 * np.pi * p2))
    sig += 0.10 * np.sin(2 * np.pi * p1 * 2)
    sig += 0.06 * np.random.default_rng(3).standard_normal(len(t))
    env = np.clip(t / 0.02, 0, 1) * np.clip((duration - t) / 0.2, 0, 1)
    sig = sig * env
    peak = float(np.max(np.abs(sig)))
    return (sig / peak * 0.9).astype(np.float32) if peak > 0 else sig.astype(np.float32)


def main() -> int:
    failures: list[str] = []

    print("=" * 64)
    print("[1/4] 语音活动检测 (Silero VAD)")
    print("=" * 64)
    speech, expected = make_speech()
    if speech.size:
        spans = VoiceActivityDetector(VadConfig()).detect(speech)
        print(f"  语音区间：{[(round(s, 2), round(e, 2)) for s, e in spans]}")
        if spans:
            print("  ✓ 检测到语音")
        else:
            failures.append("VAD 未检测到语音")
    else:
        print("  [跳过] 没有生成语音样本")

    print()
    print("=" * 64)
    print("[2/4] 多语言语音识别 (faster-whisper)")
    print("=" * 64)
    rec = SpeechRecognizer(AsrConfig(model="small", download_root=CACHE))
    rec.load()
    if speech.size:
        result = rec.transcribe(speech)
        print(f"  识别文本：{result.text}")
        print(f"  识别语言：{result.language} (置信度 {result.language_probability:.2f})")
        print(f"  期望文本：{expected}")
        if result.text:
            print("  ✓ 转写成功")
        else:
            failures.append("语音转写结果为空")
    else:
        print("  [跳过] 没有生成语音样本")

    print()
    print("=" * 64)
    print("[3/4] 环境声音识别 (AudioSet AST)")
    print("=" * 64)
    det = AudioEventDetector(EventConfig(download_root=CACHE))
    det.load()
    for name, audio, expect in [
        ("音乐", make_music(), "音乐"),
        ("喇叭声", make_horn(), "喇叭"),
    ]:
        labels = det.classify(audio)
        pretty = [f"{det.translate(l)}({s:.0%})" for l, s in labels]
        filtered = det.describe(audio)
        print(f"  {name} → {pretty if pretty else '未识别到事件'}")
        print(f"  {name} → 输出用：{filtered if filtered else '（已过滤）'}")
        if not labels:
            failures.append(f"{name} 未识别到事件")

    print()
    print("=" * 64)
    print("[4/4] 输出格式 ([年-月-日_时:分:秒] 内容)")
    print("=" * 64)
    out = TMP / "selfcheck_res.txt"
    if out.exists():
        out.unlink()
    writer = ResultWriter(OutputConfig(path=str(out)))
    line = writer.write("测试内容")
    writer.close()
    print(f"  写入行：{line}")
    content = out.read_text(encoding="utf-8").strip()
    if content.startswith("[") and "]" in content and content.endswith("测试内容"):
        print("  ✓ 格式正确")
    else:
        failures.append("输出格式不正确")

    print()
    print("=" * 64)
    if failures:
        print("自检未通过：")
        for item in failures:
            print(f"  ✗ {item}")
        return 1
    print("全部自检通过 ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main())
