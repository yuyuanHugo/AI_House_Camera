"""处理流程编排：单个视频 → 介绍文本。模型按需加载、跨视频复用。"""

from __future__ import annotations

import re

from pathlib import Path

from . import model_download
from .caption import Captioner
from .clipr import ClipClassifier
from .compose import (
    VisionItem,
    build_overview,
    build_timeline,
    merge_vision_runs,
    render_report,
    render_segments_report,
)
from .config import AppConfig
from .speech import SpeechTranscriber
from .translate import Translator
from .video_io import extract_audio, extract_keyframes, probe, sample_frames
from .vlm import VideoVLM
from .vqa import VisualQA

DEFAULT_CACHE_ROOT = None  # 由 netenv 按剩余空间决定，不再写死 D 盘

# VQA 答案中的无效词：丢弃以免污染描述
_BAD_ANSWERS = {"no", "none", "n/a", "na", "unknown", "nothing", "yes", "it", "they", "0", "there"}


def _default_cache_root() -> str:
    """模型缓存目录。"""
    try:
        from . import netenv as _netenv

        return str(_netenv.cache_root())
    except Exception:
        return str(Path.home() / ".cache" / "hf_cache")


def _local_or_download(model_value: str, downloader, cache_root: str | None):
    """模型配置值若是本地路径则直接用，否则当作仓库名下载/复用缓存。"""
    p = Path(model_value)
    if p.exists():
        return p
    return downloader(model_value, cache_root or _default_cache_root())


class Services:
    """按需加载并复用的模型服务（处理多个视频时只加载一次）。"""

    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self._speech: SpeechTranscriber | None = None
        self._captioner: Captioner | None = None
        self._vqa: VisualQA | None = None
        self._clip: ClipClassifier | None = None
        self._vlm: VideoVLM | None = None
        self._translator: Translator | None = None

    def speech(self) -> SpeechTranscriber:
        if self._speech is None:
            cfg = self.cfg.speech
            print(f"加载语音识别模型：{cfg.model}")
            snapshot = _local_or_download(cfg.model, model_download.download_whisper, cfg.download_root)
            self._speech = SpeechTranscriber(snapshot, device=cfg.device, compute_type=cfg.compute_type)
        return self._speech

    def captioner(self) -> Captioner:
        if self._captioner is None:
            cfg = self.cfg.vision
            print(f"加载画面描述模型：{cfg.model}")
            snapshot = _local_or_download(cfg.model, model_download.download_blip, cfg.download_root)
            self._captioner = Captioner(snapshot, cfg.max_new_tokens, cfg.num_beams, cfg.device)
        return self._captioner

    def vqa(self) -> VisualQA:
        if self._vqa is None:
            cfg = self.cfg.vision
            print(f"加载画面细节问答模型：{cfg.vqa_model}")
            snapshot = _local_or_download(cfg.vqa_model, model_download.download_vqa, cfg.download_root)
            self._vqa = VisualQA(snapshot, device=cfg.device)
        return self._vqa

    def clip(self) -> ClipClassifier:
        if self._clip is None:
            cfg = self.cfg.clip
            print(f"加载整段视频识别模型：{cfg.model}")
            snapshot = _local_or_download(cfg.model, model_download.download_clip, cfg.download_root)
            self._clip = ClipClassifier(snapshot, cfg.num_frames, cfg.device)
        return self._clip

    def unload_visual(self) -> None:
        """VLM 很吃显存：加载前先把逐帧描述/问答/分类模型释放掉。"""
        freed = False
        for attr in ("_captioner", "_vqa", "_clip"):
            if getattr(self, attr, None) is not None:
                setattr(self, attr, None)
                freed = True
        if freed:
            try:
                import gc

                import torch

                gc.collect()
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
                print("  已释放逐帧模型，给 VLM 让显存")
            except Exception:
                pass

    def vlm(self) -> VideoVLM:
        if self._vlm is None:
            cfg = self.cfg.vlm
            print(f"加载整段视频理解模型：{cfg.model}（{cfg.device}）")
            snapshot = _local_or_download(cfg.model, model_download.download_vlm, cfg.download_root)
            self._vlm = VideoVLM(
                snapshot,
                device=cfg.device,
                max_pixels=cfg.max_pixels,
                max_new_tokens=cfg.max_new_tokens,
                load_4bit=cfg.load_4bit,
            )
        return self._vlm

    def translator(self) -> Translator:
        if self._translator is None:
            cfg = self.cfg.translate
            print(f"加载翻译模型：{cfg.model}")
            snapshot = _local_or_download(cfg.model, model_download.download_opus, cfg.download_root)
            self._translator = Translator(snapshot, cfg.num_beams, cfg.batch_size, cfg.device)
        return self._translator


def _caption_frames(keyframes, captioner) -> list[str]:
    """逐帧生成英文描述（带进度显示，单帧失败不中断）。"""
    captions: list[str] = []
    for i, kf in enumerate(keyframes):
        try:
            captions.append(captioner.caption(kf.image))
        except Exception as exc:
            print(f"\n  ! 第 {i} 帧描述失败：{exc}")
            captions.append("")
        print(f"\r  画面描述 {i + 1}/{len(keyframes)}", end="", flush=True)
    print()
    return captions


def _answer_frames(keyframes, vqa, questions, captions_en: list[str]) -> list[list[str]]:
    """逐帧提问，收集动作/人数等细节答案（去重、丢弃无意义词）。"""
    details: list[list[str]] = [[] for _ in keyframes]
    for i, kf in enumerate(keyframes):
        seen: set[str] = set()
        for question in questions:
            try:
                ans = vqa.answer(kf.image, question)
            except Exception:
                continue
            norm = " ".join(str(ans).strip().lower().split())
            if not norm or norm in _BAD_ANSWERS or norm in seen:
                continue
            seen.add(norm)
            details[i].append(str(ans).strip())
        print(f"\r  画面细节 {i + 1}/{len(keyframes)}", end="", flush=True)
    print()
    return details


def _frame_clauses(caption_en: str, answers: list[str]) -> list[str]:
    """把「一句话描述 + 动作答案」拆成若干完整英文句子。

    逐句翻译比把单词堆在一起翻译质量高得多，中文也不会粘成一坨。
    """
    parts: list[str] = []
    cap = (caption_en or "").strip().rstrip(".")
    if cap:
        parts.append(cap[0].upper() + cap[1:] + ".")

    for ans in answers:
        a = str(ans).strip().rstrip(".").lower()
        if not a:
            continue
        if a.isdigit():
            n = int(a)
            # 只有「不是一个人」时才值得写出来，否则每帧都挂一句「有一个人」
            if n != 1:
                parts.append(f"There are {n} people.")
        elif not a.startswith("yes") and not a.startswith("no"):
            parts.append(f"The person is {a}.")
    return parts


def _translate_clauses(clauses: list[list[str]], translator: Translator) -> list[list[str]]:
    """把所有句子摊平后一次性批量翻译，再按原结构装回。"""
    flat = [s for group in clauses for s in group]
    translated = translator.translate(flat) if flat else []
    it = iter(translated)
    return [[next(it) for _ in group] for group in clauses]


def _join_cn(parts: list[str]) -> str:
    """中文句子拼接：已经有句末标点的不再补，避免出现「。；」。"""
    out = ""
    for part in parts:
        p = str(part).strip()
        if not p:
            continue
        if not p.endswith(("。", "！", "？", "；", ".", "!", "?")):
            p += "。"
        out += p
    return out


def _is_action_label(label: str) -> bool:
    """判断候选标签是不是「动作」而不是「构图/场景」。"""
    text = str(label).lower()
    markers = (
        "wav", "peak", "selfie", "smil", "talk", "sit", "stand", "walk", "eat",
        "drink", "play", "writ", "studi", "danc", "clap", "look",
    )
    return any(m in text for m in markers)


def _labels_to_cn(labels: list[str], services: "Services") -> list[str]:
    """候选句转中文：优先用人工对照表，没写到的才走机器翻译。"""
    from .config import LABEL_ZH

    out: list[str] = [LABEL_ZH.get(l, "") for l in labels]
    missing = [l for l, z in zip(labels, out) if not z]
    if missing:
        translated = services.translator().translate(missing)
        it = iter(translated)
        for i, label in enumerate(labels):
            if not out[i]:
                out[i] = str(next(it))
    return out


def describe_video(path: Path, cfg: AppConfig, services: Services) -> str:
    """处理单个视频，返回介绍文本（不写文件）。"""
    print(f"\n=== 处理视频：{path} ===")
    meta = probe(path)
    print(
        f"  时长 {meta.duration_s:.0f} 秒，{meta.width}x{meta.height}，"
        f"{meta.fps:.2f} fps，音轨：{'有' if meta.has_audio else '无'}"
    )

    # segments 风格 + VLM：按时间段逐段详细描述，直接出最终报告
    if cfg.output.style == "segments" and cfg.vlm.enabled:
        print("  按时间段逐段描述（Qwen2.5-VL）…")
        segments = _vlm_segments(path, meta, cfg, services)
        return render_segments_report(meta, segments)

    # ---------- 音轨：本程序不处理声音（声音由另一套程序负责） ----------
    speech_segs = []
    print("  跳过音轨（声音由独立程序处理）")

    # ---------- 画面描述 + 细节问答 ----------
    vision_items: list[VisionItem] = []
    # 短视频自动加密抽帧：5 秒的片子用 3 秒间隔只能拿到 2 帧，动作会整个丢掉
    interval = cfg.video.interval
    if meta.duration_s and meta.duration_s < 20:
        interval = max(0.5, min(interval, meta.duration_s / 8))
        if interval < cfg.video.interval:
            print(f"  短视频（{meta.duration_s:.1f} 秒），抽帧间隔自动缩短为 {interval:.2f} 秒")
    if cfg.vision.enabled:
        print("  抽取关键帧…")
        keyframes = extract_keyframes(
            path,
            interval=interval,
            max_frames=cfg.video.max_frames,
            frame_width=cfg.video.frame_width,
            diff_threshold=cfg.video.diff_threshold,
        )
        print(f"  关键帧：{len(keyframes)} 帧，生成画面描述…")
        if keyframes:
            captions_en = _caption_frames(keyframes, services.captioner())

            details_en: list[list[str]] = [[] for _ in keyframes]
            if cfg.vision.detail and cfg.vision.questions:
                print(f"  细节问答（{len(cfg.vision.questions)} 个问题/帧）…")
                details_en = _answer_frames(keyframes, services.vqa(), cfg.vision.questions, captions_en)

            clauses_en = [_frame_clauses(c, d) for c, d in zip(captions_en, details_en)]

            if cfg.translate.enabled:
                clauses_cn = _translate_clauses(clauses_en, services.translator())
                print("  画面描述翻译完成")
            else:
                clauses_cn = clauses_en

            for kf, en_parts, cn_parts in zip(keyframes, clauses_en, clauses_cn):
                text_en = " ".join(en_parts)
                text_cn = _join_cn(cn_parts)
                vision_items.append(VisionItem(kf.timestamp_s, text_en, text_cn))
    else:
        print("  画面描述已关闭（--no-vision）")

    # ---------- 整段视频识别（不是逐帧，而是把整段当一个 clip 看） ----------
    clip_hits: list[tuple[str, float]] = []
    clip_action: tuple[str, float] | None = None
    if cfg.clip.enabled and cfg.clip.labels:
        print("  整段视频识别（X-CLIP，整段当一个 clip）…")
        clip_frames = sample_frames(path, count=cfg.clip.num_frames, width=224)
        if clip_frames:
            hits = services.clip().classify(clip_frames, cfg.clip.labels, cfg.clip.topk)
            if hits:
                # 在「动作类」标签里挑一个最好的，用于一句话概括（"close-up of a face" 这类不算动作）
                action_idx = next((i for i, (label, _) in enumerate(hits) if _is_action_label(label)), None)
                if cfg.translate.enabled:
                    labels_cn = _labels_to_cn([h[0] for h in hits], services)
                    clip_hits = [(str(cn), h[1]) for cn, h in zip(labels_cn, hits)]
                else:
                    clip_hits = list(hits)
                if action_idx is not None:
                    clip_action = clip_hits[action_idx]
                print(f"  整段判断：{clip_hits[0][0]}（{clip_hits[0][1] * 100:.0f}%）")
                if clip_action:
                    print(f"  整段动作：{clip_action[0]}（{clip_action[1] * 100:.0f}%）")
        else:
            print("  取样帧失败，跳过整段识别")
    elif not cfg.clip.enabled:
        print("  整段视频识别已关闭（--no-clip）")

    # ---------- 整段视频理解（生成式 VLM） ----------
    vlm_text = ""
    if cfg.vlm.enabled:
        if cfg.vision.enabled or cfg.clip.enabled:
            services.unload_visual()
        print("  整段视频理解（Qwen2.5-VL 生成描述）…")
        vlm_frames = sample_frames(path, count=cfg.vlm.num_frames, width=448)
        if vlm_frames:
            vlm_text = services.vlm().describe(vlm_frames, cfg.vlm.prompt)
            print(f"  描述：{vlm_text[:60]}…")
        else:
            print("  取样帧失败，跳过 VLM")

    # ---------- 整合输出 ----------
    vision_runs = merge_vision_runs(vision_items, gap_s=interval * 2.5)
    overview = build_overview(meta, vision_items, vision_runs, speech_segs, clip_hits, clip_action, vlm_text)
    timeline = build_timeline(speech_segs, vision_runs)

    if cfg.output.style == "segments":
        # 没开 VLM 时也用同样的分段格式，直接复用逐帧结果
        segs = [(run.start_s, run.end_s if run.end_s is not None else run.start_s, run.text) for run in vision_runs]
        segs += [(seg.start_s, seg.end_s, seg.text) for seg in speech_segs]
        segs.sort(key=lambda x: x[0])
        return render_segments_report(meta, segs)

    return render_report(meta, overview, timeline, cfg.vision.enabled, cfg.speech.enabled)
def _vlm_segments(path: Path, meta, cfg: AppConfig, services: "Services") -> list[tuple[float, float, str]]:
    """把视频切成长度 segment_seconds 的段，每段让 VLM 详细描述一次。"""
    import math

    dur = max(0.1, float(meta.duration_s or 0.0))
    seg = max(1.0, float(cfg.output.segment_seconds))
    total = max(1, math.ceil(dur / seg))
    per_window = max(2, min(4, cfg.vlm.num_frames))
    out: list[tuple[float, float, str]] = []

    for i in range(total):
        t0 = i * seg
        t1 = min(dur, t0 + seg)
        frames = sample_frames(path, count=per_window, width=int(math.sqrt(cfg.vlm.max_pixels)), start_s=t0, end_s=t1)
        if not frames:
            continue
        prompt = cfg.vlm.segment_prompt.format(t0=t0, t1=t1, n=len(frames))
        try:
            text = services.vlm().describe(frames, prompt, max_new_tokens=cfg.vlm.segment_max_new_tokens)
        except Exception as exc:
            print(f"  第 {i + 1} 段失败：{exc}")
            text = ""

        # 描述里提到「文字/字」却没抄出内容 → 单独用高清帧再问一次，只抄字
        if text and ("文字" in text or "写着" in text or "字" in text) and "「" not in text:
            try:
                hi_frames = sample_frames(path, count=2, width=cfg.vlm.ocr_width, start_s=t0, end_s=t1)
                if hi_frames:
                    ocr = services.vlm().describe(hi_frames, cfg.vlm.ocr_prompt, max_new_tokens=90)
                    ocr = " ".join(str(ocr).split()).strip()
                    if ocr and not ocr.startswith("无") and "没有" not in ocr[:4]:
                        text = text.rstrip("。") + f"。画面文字：「{ocr}」"
                        print(f"    OCR：{ocr[:40]}")
            except Exception as exc:
                print(f"    OCR 失败：{exc}")

        out.append((t0, t1, text))
        print(f"  [{t0:.0f}s-{t1:.0f}s] {text[:70]}")
    return out