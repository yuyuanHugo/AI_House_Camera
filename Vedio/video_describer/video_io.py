"""视频读取：元信息、关键帧抽取、音轨提取（基于 PyAV）。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import av
import numpy as np

VIDEO_EXTS = {".mp4", ".avi", ".mkv", ".mov", ".flv", ".wmv", ".webm", ".m4v", ".ts", ".mpg", ".mpeg", ".3gp"}


@dataclass
class VideoMeta:
    """视频基本信息。"""

    path: Path
    duration_s: float
    width: int
    height: int
    fps: float
    has_audio: bool


@dataclass
class KeyFrame:
    """关键帧：时间戳 + 缩放后的 PIL 图像。"""

    timestamp_s: float
    image: "object"  # PIL.Image.Image


def collect_videos(paths: list[str], prefix: str | None = None, recursive: bool = False) -> list[Path]:
    """展开输入：文件直接收集；目录收集其中的视频；支持通配符（如 C:/Users/x/Desktop/10*.mp4）。"""
    result: list[Path] = []
    seen: set[str] = set()

    def add(f: Path) -> None:
        key = str(f.resolve()).lower()
        if key not in seen:
            seen.add(key)
            result.append(f)

    for p in paths:
        raw = str(p)
        if any(ch in raw for ch in "*?["):
            import glob as _glob

            matches = [Path(m) for m in sorted(_glob.glob(raw))]
            if not matches:
                print(f"! 通配符没有匹配到文件：{raw}")
            for f in matches:
                if f.is_file() and f.suffix.lower() in VIDEO_EXTS:
                    add(f)
            continue

        path = Path(p)
        if path.is_dir():
            it = path.rglob("*") if recursive else path.iterdir()
            for f in sorted(it):
                if not f.is_file() or f.suffix.lower() not in VIDEO_EXTS:
                    continue
                if prefix and not f.name.lower().startswith(prefix.lower()):
                    continue
                add(f)
        elif path.is_file():
            add(path)
        else:
            print(f"! 跳过不存在的路径：{p}")
    return result


def probe(path: Path) -> VideoMeta:
    """读取视频元信息。"""
    with av.open(str(path)) as container:
        vstreams = container.streams.video
        if not vstreams:
            raise ValueError(f"文件中没有视频流：{path}")
        v = vstreams[0]
        rate = getattr(v, "average_rate", None) or getattr(v, "guessed_rate", None)
        fps = float(rate) if rate else 25.0
        duration = 0.0
        if container.duration:
            duration = container.duration / av.time_base
        elif v.duration and v.time_base:
            duration = float(v.duration * v.time_base)
        return VideoMeta(
            path=path,
            duration_s=max(0.0, duration),
            width=int(v.width or 0),
            height=int(v.height or 0),
            fps=fps,
            has_audio=bool(container.streams.audio),
        )


def _frame_time(frame, stream) -> float | None:
    if frame.time is not None:
        return float(frame.time)
    if frame.pts is not None and stream.time_base:
        return float(frame.pts * stream.time_base)
    return None


def _resize_for_model(img, frame_width: int):
    """按等比把图像缩放到目标宽度（偶数高度）。"""
    if frame_width and img.width > frame_width:
        target_h = max(1, round(img.height * frame_width / img.width / 2) * 2)
        img = img.resize((frame_width, target_h))
    return img


def _rotation_of(frame, stream) -> float:
    """取出视频的旋转角（手机竖拍常见 90/270），单位度。"""
    rot = getattr(frame, "rotation", None)
    if rot is None:
        try:
            rot = float((stream.metadata or {}).get("rotate", 0) or 0)
        except (TypeError, ValueError):
            rot = 0.0
    return float(rot or 0.0) % 360


def _frame_to_image(frame, stream):
    """解码帧 → PIL 图像，并按旋转元数据把画面摆正。"""
    img = frame.to_image()
    rot = _rotation_of(frame, stream)
    if rot:
        # PIL 的 rotate 是逆时针；ffmpeg 的 rotation 也是逆时针角
        img = img.rotate(rot, expand=True)
    return img


def extract_keyframes(
    path: Path,
    interval: float = 5.0,
    max_frames: int = 60,
    frame_width: int = 640,
    diff_threshold: float = 8.0,
) -> list[KeyFrame]:
    """按时间间隔抽帧，并用帧差分跳过与上一关键帧几乎相同的画面。

    返回的关键帧时间上均匀覆盖全片，静态画面（如片头板、重复镜头）
    会被去重，只保留真正变化的场景。
    """
    frames: list[KeyFrame] = []
    prev_small: np.ndarray | None = None
    next_tick = 0.0

    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        for frame in container.decode(video=0):
            t = _frame_time(frame, stream)
            if t is None or t < next_tick - 1e-6:
                continue
            next_tick = t + interval

            small = frame.reformat(width=96, height=54, format="gray").to_ndarray().astype(np.float32)
            if prev_small is not None:
                diff = float(np.abs(small - prev_small).mean())
                if diff < diff_threshold:
                    continue  # 与上一关键帧几乎相同，跳过
            prev_small = small

            img = _resize_for_model(_frame_to_image(frame, stream), frame_width)
            frames.append(KeyFrame(timestamp_s=t, image=img))

    if not frames:
        # 视频极短时的兜底：取第一帧
        with av.open(str(path)) as container:
            stream = container.streams.video[0]
            for frame in container.decode(video=0):
                t = _frame_time(frame, stream) or 0.0
                img = _resize_for_model(_frame_to_image(frame, stream), frame_width)
                frames.append(KeyFrame(timestamp_s=t, image=img))
                break

    if max_frames and len(frames) > max_frames:
        idx = np.linspace(0, len(frames) - 1, max_frames).round().astype(int)
        uniq = list(dict.fromkeys(idx.tolist()))
        frames = [frames[i] for i in uniq]

    return frames


def sample_frames(path: Path, count: int = 8, width: int = 224, start_s: float = 0.0, end_s: float | None = None) -> list:
    """在 [start_s, end_s] 区间内均匀取 count 帧，用作一段 clip。

    不传区间就是整段视频。区间比视频本身还短时也能正常工作，
    用于「按时间段逐段描述」。
    """
    count = max(1, int(count))
    meta = probe(path)
    duration = meta.duration_s or 0.0
    if duration <= 0:
        return [kf.image for kf in extract_keyframes(path, interval=0.5, max_frames=count, frame_width=width, diff_threshold=0)]

    lo = max(0.0, min(float(start_s), duration - 0.05))
    hi = duration if end_s is None else max(lo + 0.05, min(float(end_s), duration))

    # 取每段的中间时刻，避开首尾的黑场/转场
    span = hi - lo
    targets = [lo + span * (i + 0.5) / count for i in range(count)]
    out = []
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        for target in targets:
            try:
                container.seek(int(target / stream.time_base), stream=stream, backward=True)
            except Exception:
                pass
            picked = None
            for frame in container.decode(video=0):
                t = _frame_time(frame, stream)
                if t is None:
                    continue
                picked = frame
                if t >= target - 0.05:
                    break
            if picked is not None:
                out.append(_resize_for_model(_frame_to_image(picked, stream), width))
    return out


def extract_audio(path: Path, sample_rate: int = 16000) -> np.ndarray | None:
    """提取音轨为 float32 单声道 PCM（范围约 -1..1）；无音轨返回 None。"""
    with av.open(str(path)) as container:
        if not container.streams.audio:
            return None
        resampler = av.AudioResampler(format="s16", layout="mono", rate=sample_rate)
        chunks: list[np.ndarray] = []
        for frame in container.decode(audio=0):
            for rf in resampler.resample(frame):
                arr = rf.to_ndarray().reshape(-1)
                if arr.size:
                    chunks.append(arr)
        if not chunks:
            return None
        pcm = np.concatenate(chunks)
        return pcm.astype(np.float32) / 32768.0
