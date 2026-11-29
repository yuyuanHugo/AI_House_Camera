"""自检：生成一段带语音的测试视频，跑通"转写 + 画面描述 + 翻译 + 输出"全流程。

用法（需先运行 setup_env.bat）：
    J:\AI_House_Camera\Vedio\.venv\Scripts\python.exe tools\selfcheck.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

TMP_DIR = Path("D:/tmp/video_selfcheck")

ZH_SENTENCE = "你好，这是一段用于测试的视频介绍生成功能。"
EN_SENTENCE = "Hello world, this is a test video for the video describer."
COLORS = [(220, 30, 30), (30, 60, 220), (30, 170, 40), (240, 200, 30)]
SEGMENT_S = 3.0
FPS = 25
SR = 16000


def tts_wav(text: str, path: Path) -> bool:
    """用 Windows SAPI 合成语音 wav。"""
    ps = (
        "Add-Type -AssemblyName System.Speech;"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$zh = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'zh*' } | Select-Object -First 1;"
        "if ($zh) { $s.SelectVoice($zh.VoiceInfo.Name) };"
        f"$s.SetOutputToWaveFile('{path}');"
        f"$s.Speak('{text}');"
        "$s.Dispose()"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True,
            timeout=120,
        )
    except Exception as exc:
        print(f"  ! TTS 调用失败：{exc}")
        return False
    return result.returncode == 0 and path.exists() and path.stat().st_size > 44


def build_audio(wavs: list[Path]) -> "object":
    """把若干 wav 拼接（中间加静音）为 float32 单声道 16kHz PCM。"""
    import av
    import numpy as np

    resampler = av.AudioResampler(format="s16", layout="mono", rate=SR)
    chunks: list = []
    silence = np.zeros(int(SR * 0.4), dtype=np.int16)
    for wav in wavs:
        with av.open(str(wav)) as container:
            for frame in container.decode(audio=0):
                for rf in resampler.resample(frame):
                    arr = rf.to_ndarray().reshape(-1)
                    if arr.size:
                        chunks.append(arr)
        chunks.append(silence)
    if not chunks:
        return np.zeros(int(4 * SR), dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0


def build_video(audio_f32, out_path: Path) -> None:
    """纯色画面 + 语音音轨，合成为测试 mp4。"""
    import av
    import numpy as np

    total_s = len(audio_f32) / SR + 0.5
    n_frames = int(total_s * FPS)

    container = av.open(str(out_path), mode="w")
    try:
        try:
            vstream = container.add_stream("libx264", rate=FPS)
        except Exception:
            vstream = container.add_stream("mpeg4", rate=FPS)
        vstream.width = 640
        vstream.height = 360
        vstream.pix_fmt = "yuv420p"

        astream = container.add_stream("aac", rate=SR)
        astream.layout = "mono"

        for i in range(n_frames):
            t = i / FPS
            color = COLORS[int(t // SEGMENT_S) % len(COLORS)]
            frame = av.VideoFrame.from_ndarray(
                np.full((360, 640, 3), color, dtype=np.uint8), format="rgb24"
            )
            for packet in vstream.encode(frame):
                container.mux(packet)
        for packet in vstream.encode(None):
            container.mux(packet)

        # AAC 需要 fltp 平面格式；分块送入编码器
        block_f32 = np.clip(audio_f32, -1.0, 1.0).astype(np.float32)
        chunk = SR  # 每块 1 秒
        for start in range(0, len(block_f32), chunk):
            block = block_f32[start : start + chunk]
            if block.size == 0:
                continue
            aframe = av.AudioFrame.from_ndarray(block.reshape(1, -1), format="fltp", layout="mono")
            aframe.sample_rate = SR
            for packet in astream.encode(aframe):
                container.mux(packet)
        for packet in astream.encode(None):
            container.mux(packet)
    finally:
        container.close()


def main() -> int:
    print("== video_describer 自检 ==")
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    zh_wav = TMP_DIR / "zh.wav"
    en_wav = TMP_DIR / "en.wav"

    checks: list[tuple[str, bool]] = []

    print("[1/5] 合成语音（Windows TTS）…")
    ok_zh = tts_wav(ZH_SENTENCE, zh_wav)
    ok_en = tts_wav(EN_SENTENCE, en_wav)
    wavs = [w for w, ok in ((zh_wav, ok_zh), (en_wav, ok_en)) if ok]
    checks.append(("TTS 语音合成", bool(wavs)))
    print(f"  TTS：中文 {'OK' if ok_zh else 'FAIL'}，英文 {'OK' if ok_en else 'FAIL'}")
    if not wavs:
        print("  ! TTS 不可用，测试视频将没有语音")

    print("[2/5] 合成测试视频（4 段纯色画面 + 语音）…")
    audio = build_audio(wavs)
    demo = TMP_DIR / "demo.mp4"
    build_video(audio, demo)
    print(f"  测试视频：{demo}（{demo.stat().st_size / 1e6:.1f} MB）")
    checks.append(("测试视频生成", demo.exists() and demo.stat().st_size > 10000))

    print("[3/5] 运行完整流程（语音转写 + 画面描述 + 翻译）…")
    from video_describer.config import AppConfig
    from video_describer.pipeline import Services, describe_video
    from video_describer.writer import write_report

    cfg = AppConfig.load()
    cfg.video.interval = 3.0
    cfg.output.path = str(TMP_DIR / "demo_介绍.txt")

    services = Services(cfg)
    report = describe_video(demo, cfg, services)

    print("[4/5] 写出结果文件…")
    out = write_report(report, demo, cfg.output, PROJECT_ROOT)
    text = out.read_text(encoding="utf-8")
    checks.append(("结果文件写出", out.exists() and len(text) > 100))

    print("[5/5] 校验输出内容…")
    checks.append(("概览段落", "【概览】" in text))
    checks.append(("时间线段落", "【时间线】" in text))
    checks.append(("语音转写结果", "语音：" in text))
    checks.append(("画面描述结果", "画面：" in text))

    ok = True
    for name, passed in checks:
        print(f"  {'PASS' if passed else 'FAIL'}  {name}")
        ok = ok and passed

    print("\n== 结果预览 ==")
    print(report)
    print(f"输出文件：{out}")
    print("== 自检" + ("通过 ==" if ok else "未通过 =="))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
