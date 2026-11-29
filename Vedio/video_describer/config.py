"""配置管理：YAML 配置文件 + 命令行覆盖。"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"


@dataclass
class VideoConfig:
    """画面抽帧参数。"""

    interval: float = 3.0
    """关键帧抽帧间隔（秒）。"""

    max_frames: int = 100
    """关键帧数量上限，超出时按时间均匀抽稀。"""

    frame_width: int = 640
    """送入描述模型的帧统一缩放到的宽度（等比）。"""

    diff_threshold: float = 8.0
    """灰度帧差均值阈值（0-255），低于该值视为与上一关键帧同一场景。"""


@dataclass
class VisionConfig:
    """画面描述（BLIP）参数。"""

    enabled: bool = True
    model: str = "Salesforce/blip-image-captioning-base"

    detail: bool = True
    """启用 VQA 细节增强：对每个关键帧追加提问（主体/颜色/动作/地点等）。"""

    vqa_model: str = "dandelin/vilt-b32-finetuned-vqa"
    """细节增强使用的视觉问答模型。"""

    questions: list[str] = field(default_factory=lambda: [
        "what is the main object in the picture?",
        "what is the person doing?",
        "what are the people doing?",
        "what color is it?",
        "what is happening in the picture?",
        "where is this?",
    ])
    """对每个关键帧提出的问题（英文，答案会翻译成中文）。动作类问题放在前面，避免只描述颜色和地点。"""

    max_new_tokens: int = 30
    num_beams: int = 3
    device: str = "auto"
    """auto = 有 CUDA 用 GPU，否则 CPU；也可写 cpu / cuda / cuda:0。"""
    download_root: str | None = None
    """模型缓存目录；None 表示使用默认缓存（D:/hf_cache）。"""


@dataclass
class VlmConfig:
    """整段视频理解（生成式 VLM，Qwen2.5-VL）。

    把整段视频的若干帧按顺序喂给多模态大模型，让它自己写一段中文描述，
    不是「从候选句里选」。显存占用大（3B fp16 约 6 GB），默认关闭。
    """

    enabled: bool = False
    model: str = "Qwen/Qwen2.5-VL-3B-Instruct"
    num_frames: int = 8
    """送进模型的帧数（越多越连贯，越吃显存）。"""
    max_pixels: int = 262144
    """单帧像素上限（640x640），控制显存。"""
    max_new_tokens: int = 220
    load_4bit: bool = False
    """显存不够时打开 4bit 量化（需要 bitsandbytes）。"""
    device: str = "auto"
    prompt: str = (
        "用中文描述这段视频，分三点：\n"
        "1) 画面里有几个人、穿什么；\n"
        "2) 他/她的手在做什么（有没有抬手、挥手、比手势、拿东西），身体是什么姿态；\n"
        "3) 环境在哪里；\n"
        "4) 画面里如果有文字（纸上、屏幕上、招牌、字幕），把文字原样写出来，用「」括住。\n"
        "只写你真正看到的，不要编造。120 字以内。"
    )
    segment_max_new_tokens: int = 100
    """每段最多生成多少 token（越小越快，120 约等于 80~100 字）。"""

    segment_prompt: str = (
        "这是视频第 {t0:.0f} 秒到第 {t1:.0f} 秒之间的 {n} 帧画面。\n"
        "请用一句话，尽可能详细地描述这段时间里发生了什么：\n"
        "- 主人物的动作要具体（张嘴/挥手/低头/转身…）、表情、手部动作、穿着；\n"
        "- 背景里有什么东西、什么环境、光线明暗；\n"
        "- 画面里出现的其他人或物；\n"
        "- 画面里如果有文字（纸上的字、屏幕、招牌、字幕）：必须逐字抄下来，用「」括住；\n"
        "  如果确实看不清，就写「文字模糊」，不要用“写着一些内容”这种含糊说法；\n"
        "不要写时间戳，不要分点，不要编造。100 字以内。"
    )
    ocr_prompt: str = (
        "只做一件事：把画面里出现的文字逐字抄写出来。有多处文字就用「」分别括起来；"
        "看不清的字用 □ 代替。如果画面里没有任何文字，只输出两个字：无"
    )
    ocr_width: int = 896
    """需要抄文字时，单独再取一次高分辨率帧的宽度。"""

    download_root: str | None = None


@dataclass
class ClipConfig:
    """整段视频识别（X-CLIP 零样本分类）参数。

    和逐帧描述不同：这里把整段视频均匀抽 N 帧当作一个 clip 送进视频编码器，
    再和候选句子做图文匹配，看「整段更像在干什么」。
    """

    enabled: bool = True
    model: str = "microsoft/xclip-base-patch32"
    num_frames: int = 8
    """作为一段 clip 送进模型的帧数（X-CLIP base 用 8 帧）。"""
    topk: int = 3
    """输出前几个候选。"""
    device: str = "auto"
    labels: list[str] = field(default_factory=lambda: [
        "a video of a person taking a selfie",
        "a video of a person waving at the camera",
        "a video of a person looking at the camera",
        "a video of a person making a peace sign",
        "a video of a person smiling at the camera",
        "a video of a person talking to the camera",
        "a video of a person sitting",
        "a video of a person standing",
        "a video of a person walking",
        "a video of a person eating or drinking",
        "a video of a person playing with a phone",
        "a video of a person writing or studying",
        "a video of a person dancing",
        "a video of a person clapping",
    ])
    """候选描述（英文）。模型会给每条打分，取分数最高的几条。"""
    download_root: str | None = None


@dataclass
class TranslateConfig:
    """画面描述英译中（opus-mt）参数。"""

    enabled: bool = True
    model: str = "Helsinki-NLP/opus-mt-en-zh"
    num_beams: int = 4
    batch_size: int = 8
    device: str = "auto"
    download_root: str | None = None


@dataclass
class SpeechConfig:
    """语音转写（faster-whisper）参数。"""

    enabled: bool = True
    model: str = "base"
    device: str = "cpu"
    compute_type: str = "int8"
    language: str | None = None
    """None 表示自动检测语言。"""
    beam_size: int = 5
    vad_filter: bool = True
    """过滤静音段，只转写有人声的部分。"""
    condition_on_previous_text: bool = False
    """关闭可避免重复幻觉。"""
    download_root: str | None = None


@dataclass
class OutputConfig:
    """输出文件参数。"""

    dir: str = str(PROJECT_ROOT / "video_intro")
    """默认输出目录。"""

    encoding: str = "utf-8"

    style: str = "segments"
    """报告风格：segments = 按时间段逐条描述（默认）；classic = 概览+时间线。"""

    segment_seconds: float = 3.0
    """segments 风格下每段多长（秒）。"""

    path: str | None = None
    """-o 显式指定的输出路径；为 .txt 时作为文件，否则作为目录。"""


@dataclass
class AppConfig:
    """顶层配置。"""

    video: VideoConfig = field(default_factory=VideoConfig)
    vision: VisionConfig = field(default_factory=VisionConfig)
    clip: ClipConfig = field(default_factory=ClipConfig)
    vlm: VlmConfig = field(default_factory=VlmConfig)
    translate: TranslateConfig = field(default_factory=TranslateConfig)
    speech: SpeechConfig = field(default_factory=SpeechConfig)
    output: OutputConfig = field(default_factory=OutputConfig)

    @classmethod
    def load(cls, path: str | Path | None = None, overrides: dict[str, Any] | None = None) -> "AppConfig":
        """从 YAML 载入配置，再应用 overrides（命令行参数）。"""
        data: dict[str, Any] = {}
        cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
        if cfg_path.is_file():
            with cfg_path.open("r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}

        config = cls()
        _apply(config, data)

        if overrides:
            _apply(config, {k: v for k, v in overrides.items() if v is not None})

        return config


def _apply(target: Any, data: dict[str, Any]) -> None:
    """把嵌套字典递归写入 dataclass 实例。"""
    known = {f.name: f for f in fields(target)}
    for key, value in data.items():
        if key not in known:
            continue
        current = getattr(target, key)
        if hasattr(current, "__dataclass_fields__") and isinstance(value, dict):
            _apply(current, value)
        else:
            setattr(target, key, value)


def build_parser() -> argparse.ArgumentParser:
    """构造命令行解析器。"""
    parser = argparse.ArgumentParser(
        prog="video-describer",
        description="视频 → 介绍文字（本地 AI：语音转写 + 画面描述 + 中文翻译，完全离线）",
    )
    parser.add_argument("inputs", nargs="*", help="视频文件、目录或通配符（如 10*.mp4）")
    parser.add_argument("--prefix", help="只处理文件名以该前缀开头的视频（配合目录输入）")
    parser.add_argument("--watch", metavar="DIR", help="常驻模式：监视目录，新视频自动处理（模型只加载一次）")
    parser.add_argument("--watch-interval", type=float, default=10.0, help="监视模式扫描间隔秒，默认 10")
    parser.add_argument("--recursive", action="store_true", help="目录输入时递归查找子目录")
    parser.add_argument("-c", "--config", help="YAML 配置文件路径")
    parser.add_argument("-o", "--output", help="输出文件路径（仅单个视频时作为文件名）或输出目录")
    parser.add_argument("--style", choices=("segments", "classic"), help="报告风格：segments=按时间段逐条（默认），classic=概览+时间线")
    parser.add_argument("--segment-seconds", type=float, help="segments 风格下每段秒数，默认 3")
    parser.add_argument("--interval", type=float, help="关键帧抽帧间隔（秒），默认 3")
    parser.add_argument("--max-frames", type=int, help="关键帧数量上限，默认 100")
    parser.add_argument("--frame-width", type=int, help="描述模型输入帧宽度，默认 640")
    parser.add_argument("--no-vision", action="store_true", help="关闭画面描述，只转写语音")
    parser.add_argument("--no-clip", action="store_true", help="关闭整段视频识别（X-CLIP）")
    parser.add_argument("--vlm", action="store_true", help="启用 Qwen2.5-VL 整段视频理解（生成式描述，吃显存）")
    parser.add_argument("--vlm-only", action="store_true", help="只跑 VLM，不做逐帧描述/问答/分类")
    parser.add_argument("--vlm-model", help="VLM 模型名或路径")
    parser.add_argument("--vlm-4bit", action="store_true", help="VLM 用 4bit 量化（显存不够时）")
    parser.add_argument("--clip-model", help="整段识别模型名或路径，默认 X-CLIP base")
    parser.add_argument("--no-detail", action="store_true", help="关闭画面细节问答（更快，但介绍更简略）")
    parser.add_argument("--no-speech", action="store_true", help="关闭语音转写，只描述画面")
    parser.add_argument("--no-translate", action="store_true", help="画面描述不翻译，保留英文")
    parser.add_argument("-m", "--model", help="faster-whisper 模型名或路径")
    parser.add_argument("--vision-model", help="画面描述模型名或路径（BLIP / GIT）")
    parser.add_argument("--vqa-model", help="动作问答模型名或路径（ViLT / BLIP-VQA）")
    parser.add_argument("-l", "--language", help="强制语音语言代码，如 zh/en；缺省为自动检测")
    return parser


def config_from_args(args: argparse.Namespace) -> AppConfig:
    """由命令行参数构造配置。"""
    overrides: dict[str, Any] = {}
    if args.interval is not None:
        overrides["video"] = {"interval": args.interval}
    if args.max_frames is not None:
        overrides["video"] = {**overrides.get("video", {}), "max_frames": args.max_frames}
    if args.frame_width is not None:
        overrides["video"] = {**overrides.get("video", {}), "frame_width": args.frame_width}
    if args.vlm or getattr(args, "vlm_only", False):
        overrides["vlm"] = {"enabled": True}
    if getattr(args, "vlm_4bit", False):
        overrides["vlm"] = {**overrides.get("vlm", {}), "load_4bit": True}
    if getattr(args, "vlm_model", None):
        overrides["vlm"] = {**overrides.get("vlm", {}), "model": args.vlm_model}
    if getattr(args, "vlm_only", False):
        overrides["vision"] = {**overrides.get("vision", {}), "enabled": False}
        overrides["clip"] = {"enabled": False}
    if args.no_clip:
        overrides["clip"] = {"enabled": False}
    if getattr(args, "clip_model", None):
        overrides["clip"] = {**overrides.get("clip", {}), "model": args.clip_model}
    if args.no_vision:
        overrides["vision"] = {"enabled": False}
    if getattr(args, "no_detail", False):
        overrides["vision"] = {**overrides.get("vision", {}), "detail": False}
    if args.vision_model:
        overrides["vision"] = {**overrides.get("vision", {}), "model": args.vision_model}
    if getattr(args, "vqa_model", None):
        overrides["vision"] = {**overrides.get("vision", {}), "vqa_model": args.vqa_model}
    if args.no_translate:
        overrides["translate"] = {"enabled": False}
    if args.no_speech:
        overrides["speech"] = {"enabled": False}
    if args.model:
        overrides["speech"] = {**overrides.get("speech", {}), "model": args.model}
    if args.language:
        overrides["speech"] = {**overrides.get("speech", {}), "language": args.language}
    if args.output:
        overrides["output"] = {"path": args.output}

    return AppConfig.load(args.config, overrides)
# X-CLIP 默认候选句的人工中文对照（机翻这些短句效果很差，比如 "taking a selfie" 会翻成「采取自拍的人」）
LABEL_ZH: dict[str, str] = {
    "a video of a person taking a selfie": "一个人在自拍",
    "a video of a person waving at the camera": "一个人在对着镜头挥手",
    "a video of a person looking at the camera": "一个人在看镜头",
    "a video of a person making a peace sign": "一个人在比 V 字手势",
    "a video of a person smiling at the camera": "一个人对着镜头笑",
    "a video of a person talking to the camera": "一个人对着镜头说话",
    "a video of a person sitting": "一个人坐着",
    "a video of a person standing": "一个人站着",
    "a video of a person walking": "一个人在走路",
    "a video of a person eating or drinking": "一个人在吃喝",
    "a video of a person playing with a phone": "一个人在玩手机",
    "a video of a person writing or studying": "一个人在写字学习",
    "a video of a person dancing": "一个人在跳舞",
    "a video of a person clapping": "一个人在鼓掌",
}
