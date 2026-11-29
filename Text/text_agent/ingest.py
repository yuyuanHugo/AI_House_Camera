"""把视频报告与声音转写读成结构化记录，并提供检索。"""

from __future__ import annotations

import glob
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .config import PROJECT_ROOT, AppConfig

# 分段格式：[0s-3s]xxx     经典格式：[00:05] 画面：xxx
_SEG = re.compile(r"^\[(\d+(?:\.\d+)?)s\s*-\s*(\d+(?:\.\d+)?)s\]\s*(.*)$")
_CLASSIC = re.compile(r"^\[(\d{1,2}:\d{2})(?:\s*-\s*(\d{1,2}:\d{2}))?\]\s*(?:画面|语音)：(.*)$")
_SOUND = re.compile(r"^\[(\d{4}-\d{2}-\d{2}_\d{2}:\d{2}:\d{2})\]\s*(.*)$")
_END_MARKS = ("视频结束",)


@dataclass
class VideoSegment:
    """视频报告里的一段。"""

    file: str
    """视频文件名（报告头去掉「报告」）。"""

    path: str
    start: float
    end: float
    text: str

    @property
    def label(self) -> str:
        def fmt(v: float) -> str:
            return f"{v:.1f}".rstrip("0").rstrip(".") + "s"

        if self.end <= self.start + 0.05:
            return fmt(self.start)
        return f"{fmt(self.start)}-{fmt(self.end)}"

    def __str__(self) -> str:
        return f"[{self.file} {self.label}] {self.text}"


@dataclass
class SoundLine:
    """声音日志里的一行。"""

    when: datetime
    raw_ts: str
    text: str

    @property
    def is_event(self) -> bool:
        return self.text.startswith("[环境音]")

    def __str__(self) -> str:
        return f"[{self.raw_ts}] {self.text}"


@dataclass
class Corpus:
    """全部数据 + 检索。"""

    segments: list[VideoSegment] = field(default_factory=list)
    sounds: list[SoundLine] = field(default_factory=list)
    loaded_files: list[str] = field(default_factory=list)

    # ------------------------------------------------------------------
    # 载入
    # ------------------------------------------------------------------
    @classmethod
    def load(cls, cfg: AppConfig) -> "Corpus":
        corpus = cls()
        for pattern in cfg.data.video_reports:
            for path in _expand(pattern):
                corpus._load_video(path)
        for pattern in cfg.data.sound_logs:
            for path in _expand(pattern):
                corpus._load_sound(path)
        corpus.segments.sort(key=lambda s: (s.file, s.start))
        corpus.sounds.sort(key=lambda s: s.when)
        return corpus

    def _load_video(self, path: Path) -> None:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        lines = [ln.strip() for ln in text.splitlines()]
        name = path.stem[:-3] if path.stem.endswith("_介绍") else path.stem
        for ln in lines:
            if ln.endswith("报告") and not ln.startswith("["):
                name = ln[: -len("报告")].strip() or name
                break

        found = 0
        for ln in lines:
            if not ln or ln.endswith(_END_MARKS):
                continue
            m = _SEG.match(ln)
            if m:
                start, end, body = float(m.group(1)), float(m.group(2)), m.group(3).strip()
                if body:
                    self.segments.append(VideoSegment(name, str(path), start, end, body))
                    found += 1
                continue
            m = _CLASSIC.match(ln)
            if m:
                start = _mmss(m.group(1))
                end = _mmss(m.group(2)) if m.group(2) else start
                body = m.group(3).strip()
                if body:
                    self.segments.append(VideoSegment(name, str(path), start, end, body))
                    found += 1
        if found or name:
            self.loaded_files.append(str(path))

    def _load_sound(self, path: Path) -> None:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        for ln in text.splitlines():
            m = _SOUND.match(ln.strip())
            if not m:
                continue
            raw, body = m.group(1), m.group(2).strip()
            try:
                when = datetime.strptime(raw, "%Y-%m-%d_%H:%M:%S")
            except ValueError:
                continue
            if body:
                self.sounds.append(SoundLine(when, raw, body))
        self.loaded_files.append(str(path))

    # ------------------------------------------------------------------
    # 检索
    # ------------------------------------------------------------------
    def video_names(self) -> list[str]:
        return sorted({s.file for s in self.segments})

    def stats(self) -> dict:
        return {
            "视频报告": len(self.video_names()),
            "视频片段": len(self.segments),
            "声音记录": len(self.sounds),
            "语音行": sum(1 for s in self.sounds if not s.is_event),
            "环境音行": sum(1 for s in self.sounds if s.is_event),
        }

    def search(self, keyword: str, source: str = "all", top_k: int = 12) -> list[str]:
        """关键词检索，返回带时间标记的片段字符串。"""
        kw = (keyword or "").strip()
        if not kw:
            return []
        tokens = [t for t in re.split(r"[\s,，。;；]+", kw) if t]

        def score(text: str) -> int:
            hit = 0
            if kw in text:
                hit += 5
            for t in tokens:
                if t in text:
                    hit += 2
            return hit

        results: list[tuple[int, float, str]] = []
        if source in ("all", "video"):
            for seg in self.segments:
                s = score(seg.text)
                if s:
                    results.append((s, -seg.start, f"[视频 {seg.file} {seg.label}] {seg.text}"))
        if source in ("all", "sound"):
            for line in self.sounds:
                s = score(line.text)
                if s:
                    results.append((s, -line.when.timestamp(), f"[声音 {line.raw_ts}] {line.text}"))

        results.sort(key=lambda x: (-x[0], x[1]))
        return [r[2] for r in results[: max(1, top_k)]]

    def timeline(self, start: float, end: float, video: str | None = None) -> list[str]:
        """取某个视频里 [start, end] 秒之间的片段。"""
        out = []
        for seg in self.segments:
            if video and seg.file != video:
                continue
            if seg.end >= start and seg.start <= end:
                out.append(f"[{seg.file} {seg.label}] {seg.text}")
        return out

    def sound_between(self, from_ts: str, to_ts: str) -> list[str]:
        """按时间范围取声音记录，参数形如 2026-11-26_09:00:00。"""
        try:
            lo = datetime.strptime(from_ts, "%Y-%m-%d_%H:%M:%S")
            hi = datetime.strptime(to_ts, "%Y-%m-%d_%H:%M:%S")
        except ValueError:
            return []
        return [f"[{s.raw_ts}] {s.text}" for s in self.sounds if lo <= s.when <= hi]

    def overview(self, limit: int = 20) -> str:
        """给模型的全局摘要。"""
        stats = self.stats()
        lines = [
            "数据概况：",
            f"- 视频报告 {stats['视频报告']} 个，共 {stats['视频片段']} 段",
            f"- 声音记录 {stats['声音记录']} 行（语音 {stats['语音行']}，环境音 {stats['环境音行']}）",
        ]
        names = self.video_names()
        if names:
            lines.append("- 视频清单：" + "、".join(names[:10]) + ("…" if len(names) > 10 else ""))
        if self.sounds:
            lines.append(f"- 声音时间范围：{self.sounds[0].raw_ts} ~ {self.sounds[-1].raw_ts}")
        return "\n".join(lines)

    def read_video(self, name: str, limit: int = 60) -> str:
        """按名字读整个视频报告（模糊匹配文件名）。"""
        key = (name or "").strip()
        segs = [s for s in self.segments if key and (key in s.file)]
        if not segs:
            return ""
        segs = segs[:limit]
        lines = [f"{segs[0].file} 共 {len(segs)} 段："]
        lines += [f"[{s.label}] {s.text}" for s in segs]
        return "\n".join(lines)


def _expand(pattern: str) -> list[Path]:
    p = str(pattern)
    path = Path(p)
    if not path.is_absolute():
        path = PROJECT_ROOT / p
    matches = [Path(m) for m in glob.glob(str(path))]
    return [m for m in matches if m.is_file()]


def _mmss(value: str) -> float:
    parts = value.split(":")
    try:
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(parts[1])
    except ValueError:
        pass
    return 0.0
