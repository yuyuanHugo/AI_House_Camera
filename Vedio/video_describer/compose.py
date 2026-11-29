"""结果整合：概览 + 时间线 → 介绍文本。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .speech import SpeechSegment
from .video_io import VideoMeta


@dataclass
class VisionItem:
    """一条画面描述：英文原文 + 中文翻译。"""

    timestamp_s: float
    text_en: str
    text_cn: str


@dataclass
class TimelineItem:
    """时间线条目。"""

    start_s: float
    end_s: float | None
    kind: str  # "speech" | "vision"
    text: str


def format_ts(seconds: float) -> str:
    """秒 → "mm:ss"（超过 1 小时用 h:mm:ss）。"""
    total = max(0, int(round(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_duration(seconds: float) -> str:
    """秒 → "X分X秒" 之类的中文时长。"""
    total = max(0, int(round(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}小时{m}分{s}秒"
    if m:
        return f"{m}分{s}秒"
    return f"{s}秒"


def _similar(a: str, b: str) -> bool:
    """两段描述是否在说同一件事（字符相似度 ≥ 0.45）。"""
    from difflib import SequenceMatcher

    a2 = "".join(ch for ch in a if ch not in " ，。、,.;；!！?？")
    b2 = "".join(ch for ch in b if ch not in " ，。、,.;；!！?？")
    if not a2 or not b2:
        return False
    return SequenceMatcher(None, a2, b2).ratio() >= 0.45


_CN_GAP = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])")


def tidy_cn(text: str) -> str:
    """整理机翻中文：去掉汉字之间的空格，统一标点。"""
    t = _CN_GAP.sub("", str(text))
    t = t.replace(" ,", "，").replace(",", "，").replace(" .", "。")
    t = re.sub(r"[，。]{2,}", "。", t)
    t = re.sub(r"^[，。]+", "", t)
    return t.strip()


def merge_vision_runs(vision: list[VisionItem], gap_s: float) -> list[TimelineItem]:
    """把时间相邻、内容相同（或高度相似）的画面描述合并为持续时间段。

    相似合并能避免「同一个镜头被抽了 5 帧、时间线里出现 5 行几乎一样的话」。
    """
    runs: list[TimelineItem] = []
    for item in vision:
        text = tidy_cn((item.text_cn or item.text_en).strip())
        if not text:
            continue
        if runs:
            prev = runs[-1]
            prev_end = prev.end_s if prev.end_s is not None else prev.start_s
            gap = item.timestamp_s - prev_end
            if gap <= gap_s and (prev.text == text or _similar(prev.text, text)):
                prev.end_s = item.timestamp_s
                if len(text) > len(prev.text):
                    prev.text = text
                continue
        runs.append(TimelineItem(item.timestamp_s, item.timestamp_s, "vision", text))
    return runs


def build_timeline(speech: list[SpeechSegment], vision_runs: list[TimelineItem]) -> list[TimelineItem]:
    """把语音片段与画面场景段合并为按时间排序的时间线。"""
    items: list[TimelineItem] = list(vision_runs)
    for seg in speech:
        items.append(TimelineItem(seg.start_s, seg.end_s, "speech", seg.text))
    items.sort(key=lambda it: it.start_s)
    return items


def build_overview(
    meta: VideoMeta,
    vision: list[VisionItem],
    vision_runs: list[TimelineItem],
    speech: list[SpeechSegment],
    clip: list[tuple[str, float]] | None = None,
    clip_action: tuple[str, float] | None = None,
    vlm_text: str = "",
) -> list[str]:
    """生成概览段落：基本信息 + 整段判断 + 主要画面 + 语音概况。"""
    lines: list[str] = []
    lines.append(f"视频文件：{meta.path.name}")
    res = f"{meta.width}x{meta.height}" if meta.width else "未知"
    lines.append(f"时长：{format_duration(meta.duration_s)}｜分辨率：{res}｜帧率：{meta.fps:.2f} fps")

    if vlm_text:
        # 生成式 VLM 的描述最接近「人话」，放在最前面
        for i, chunk in enumerate(str(vlm_text).splitlines()):
            chunk = chunk.strip()
            if not chunk:
                continue
            lines.append(f"整体描述：{chunk}" if i == 0 else f"          {chunk}")

    if clip:
        top, score = clip[0]
        lines.append(f"整段判断：{top}（置信 {score * 100:.0f}%）")
        if clip_action and clip_action[0] != top:
            act, ascore = clip_action
            lines.append(f"整段动作：{act}（置信 {ascore * 100:.0f}%）")
        if len(clip) > 1:
            others = "、".join(f"{t}（{s * 100:.0f}%）" for t, s in clip[1:])
            lines.append(f"其他可能：{others}")
        lines.append(f"一句话概括：{clip_action[0] if clip_action else top}")

    if vision:
        # 没有整段判断时，退而求其次：挑信息量最大的那一帧描述
        if vision_runs and not clip:
            best = max(vision_runs, key=lambda r: len(r.text))
            lines.append(f"一句话概括：{best.text}")

        stats: dict[str, dict] = {}
        order: list[str] = []
        for run in vision_runs:
            key = run.text.strip().lower()
            if key not in stats:
                stats[key] = {"shown": run.text, "runs": 0, "span_s": 0.0}
                order.append(key)
            stats[key]["runs"] += 1
            stats[key]["span_s"] += (run.end_s or run.start_s) - run.start_s
        ranked = sorted(order, key=lambda k: -stats[k]["runs"])
        lines.append(
            f"画面概览：共捕捉 {len(vision)} 个关键帧、{len(vision_runs)} 个画面片段，主要内容："
        )
        for key in ranked[:8]:
            info = stats[key]
            if info["runs"] > 1:
                span = format_duration(info["span_s"]) if info["span_s"] >= 1.0 else f"出现 {info['runs']} 次"
                lines.append(f"  - {info['shown']}（{span}）")
            else:
                lines.append(f"  - {info['shown']}")
        if len(ranked) > 8:
            lines.append(f"  … 其余 {len(ranked) - 8} 种画面见下方时间线")
    else:
        lines.append("画面概览：未启用画面描述。")



    return lines


def _item_head(item: TimelineItem) -> str:
    """时间线表头：语音/画面段带起止时间，单点画面只有起点。"""
    if item.end_s is not None and item.end_s - item.start_s >= 1.0:
        return f"[{format_ts(item.start_s)}-{format_ts(item.end_s)}]"
    return f"[{format_ts(item.start_s)}]"


def render_report(
    meta: VideoMeta,
    overview: list[str],
    timeline: list[TimelineItem],
    vision_enabled: bool,
    speech_enabled: bool,
) -> str:
    """渲染最终介绍文本。"""
    parts: list[str] = []
    parts.append(f"视频介绍 —— {meta.path.stem}")
    parts.append("=" * 36)
    parts.append("")
    parts.append("【概览】")
    parts.extend(overview)
    parts.append("")
    parts.append("【时间线】")
    if not timeline:
        if not vision_enabled and not speech_enabled:
            parts.append("（画面描述与语音转写均已关闭，无可展示内容）")
        else:
            parts.append("（该视频没有可识别的语音或画面变化）")
    for item in timeline:
        if item.kind == "speech":
            parts.append(f"{_item_head(item)} 语音：{item.text}")
        else:
            parts.append(f"{_item_head(item)} 画面：{item.text}")
    return "\n".join(parts) + "\n"
def format_seg_ts(seconds: float) -> str:
    """秒 → "3s" / "3.5s"。"""
    s = float(seconds)
    if abs(s - round(s)) < 0.05:
        return f"{int(round(s))}s"
    return f"{s:.1f}s"


_TS_PREFIX = re.compile(
    r"^(在\s*)?第?\s*\d+(?:\.\d+)?\s*秒?\s*(?:至|到|和|与|-|~)\s*(第\s*)?\d+(?:\.\d+)?\s*秒(?:之间)?"
    r"(?:这段时间里|期间)?[，,：:\s]*"
)


def strip_ts_prefix(text: str) -> str:
    """去掉模型自己加在开头的「在第3秒至第5秒，」——时间段已经由外层标注了。"""
    t = str(text or "").strip()
    for _ in range(2):
        new = _TS_PREFIX.sub("", t, count=1).strip()
        if new == t or not new:
            break
        t = new
    return t


def render_segments_report(meta: VideoMeta, segments: list[tuple[float, float, str]], ended_text: str = "视频结束") -> str:
    """按时间段逐条输出，格式：

    xxx.mp4报告
    [0s-3s]一个男人正在缓缓张开嘴
    [3s-5s]这个人在挥手
    视频结束
    """
    lines: list[str] = [f"{meta.path.name}报告"]
    for start, end, text in segments:
        t = " ".join(strip_ts_prefix(text).split())
        if not t:
            continue
        lines.append(f"[{format_seg_ts(start)}-{format_seg_ts(end)}]{t}")
    if len(lines) == 1:
        lines.append("（没有识别到画面内容）")
    lines.append(ended_text)
    return "\n".join(lines) + "\n"