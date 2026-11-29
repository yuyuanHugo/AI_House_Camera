"""配置管理：YAML 配置文件 + 命令行覆盖。"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"
DEFAULT_OUTPUT_PATH = PROJECT_ROOT / "sounds_res.txt"


@dataclass
class AudioConfig:
    """麦克风采集参数。"""

    sample_rate: int = 16000
    """采样率。faster-whisper 要求 16kHz。"""

    channels: int = 1
    device: str | None = None
    """设备名称关键字。None 表示使用系统默认输入设备。"""

    device_index: int | None = None
    """设备索引，与 device 互斥；优先于 device。"""

    block_ms: int = 100
    """每次回调读取的音频块时长（毫秒）。"""

    buffer_seconds: float = 30.0
    """环形缓冲区时长，超过后丢弃最旧的音频。"""


@dataclass
class VadConfig:
    """语音活动检测参数。"""

    enabled: bool = True
    threshold: float = 0.5
    min_speech_ms: int = 200
    max_speech_s: float = 15.0
    """连续语音超过该时长强制切段，保证结果及时输出。"""
    min_silence_ms: int = 350
    """语句间静音达到该时长即切分，越小输出越及时。"""
    speech_pad_ms: int = 200
    """语音片段前后各留白，避免切掉首尾字。"""


@dataclass
class AsrConfig:
    """语音识别（faster-whisper）参数。"""

    model: str = "small"
    """模型名：tiny/base/small/medium/large-v3，或本地模型路径。"""

    device: str = "cpu"
    compute_type: str = "int8"
    """CPU 上用 int8 量化，速度与精度平衡最好。"""

    language: str | None = None
    """None 表示自动检测语言（多语言模式）。"""

    lang_detect_threshold: float = 0.45
    """语言检测置信度阈值；配合 lang_detect_segments 提升短片段检测稳定性。"""

    lang_detect_segments: int = 3
    """用最近多少段音频联合检测语言，大于 1 可显著减少中英互混误判。"""

    beam_size: int = 5
    cpu_threads: int = 0
    """0 表示由 ctranslate2 自动决定线程数。"""

    condition_on_previous_text: bool = False
    """关闭可避免长录音时的重复幻觉。"""

    initial_prompt: str | None = None
    """可选的提示词，用于引导标点与领域词汇。"""

    window_s: float = 15.0
    """关闭 VAD 时，每隔多少秒切一段做转写。"""

    min_rms: float = 0.003
    """语音片段的能量下限（RMS），低于该值不做转写。
    过低的电平会让模型产生无意义的臆测文本。"""

    download_root: str | None = None
    """模型缓存目录；None 表示使用 HuggingFace 默认缓存。"""


@dataclass
class EventConfig:
    """环境声音事件识别（AudioSet）参数。"""

    enabled: bool = True
    model: str = "MIT/ast-finetuned-audioset-10-10-0.4593"
    top_k: int = 3
    threshold: float = 0.15
    """事件置信度阈值，低于该值的标签被丢弃。
    远场麦克风采集的音乐/喇叭置信度偏低，阈值不宜过高。"""

    min_event_duration_s: float = 1.0
    """非语音片段至少要有这么长才会做事件识别。"""

    min_rms: float = 0.0015
    """能量下限（RMS），低于该值视为静音，不做事件识别。
    麦克风灵敏度低时需要调小，否则环境音会被整体丢弃。"""

    window_s: float = 10.0
    """连续环境音的识别窗口时长（秒）；窗口整体识别一次。"""

    repeat_suppress_s: float = 15.0
    """相同环境音标签在该时间内不重复输出。"""

    merge_into_speech: bool = True
    """若语音片段同时含有明显事件（如喇叭声），合并到同一条结果里。"""

    download_root: str | None = None


@dataclass
class OutputConfig:
    """输出文件参数。"""

    path: str = str(DEFAULT_OUTPUT_PATH)
    encoding: str = "utf-8"
    timestamp_format: str = "%Y-%m-%d_%H:%M:%S"
    """输出行首的时间戳格式，例如 2026-10-25_14:30:05。"""

    include_event_labels: bool = True
    """是否在结果中附带环境声音标签。"""


@dataclass
class AppConfig:
    """顶层配置。"""

    audio: AudioConfig = field(default_factory=AudioConfig)
    vad: VadConfig = field(default_factory=VadConfig)
    asr: AsrConfig = field(default_factory=AsrConfig)
    events: EventConfig = field(default_factory=EventConfig)
    output: OutputConfig = field(default_factory=OutputConfig)

    duration: float | None = None
    """录制总时长（秒）；None 表示一直录制到 Ctrl+C。"""

    silence_timeout: float = 0.8
    """一段语音结束后静音多久即提交该片段（秒）；越小结果越实时。"""

    input_path: str | None = None
    """给了文件路径就不开麦克风，直接识别文件里的音频（视频也可以）。"""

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
        prog="sounds-recorder",
        description="麦克风录音 + 本地 AI 实时转写（多语言 + 环境声音识别）",
    )
    parser.add_argument("-c", "--config", help="YAML 配置文件路径")
    parser.add_argument("-o", "--output", help="结果输出文件路径")
    parser.add_argument("-m", "--model", help="faster-whisper 模型名或路径")
    parser.add_argument("-l", "--language", help="强制指定语言代码，如 zh/en/ja；缺省为自动检测")
    parser.add_argument("--device", help="麦克风设备名称关键字")
    parser.add_argument("--device-index", type=int, help="麦克风设备索引")
    parser.add_argument("--duration", type=float, help="录制时长（秒），缺省为一直录制")
    parser.add_argument("--no-vad", action="store_true", help="关闭语音活动检测")
    parser.add_argument("--no-events", action="store_true", help="关闭环境声音识别")
    parser.add_argument("--compute-type", help="量化类型，如 int8/float16")
    parser.add_argument("--input", metavar="FILE", help="不开麦，直接读视频/音频文件里的声音来识别")
    parser.add_argument("--list-devices", action="store_true", help="列出可用音频设备后退出")
    return parser


def config_from_args(args: argparse.Namespace) -> AppConfig:
    """由命令行参数构造配置。"""
    overrides: dict[str, Any] = {}
    if args.output:
        overrides["output"] = {"path": args.output}
    if args.model:
        overrides["asr"] = {"model": args.model}
    if args.language:
        overrides["asr"] = {**overrides.get("asr", {}), "language": args.language}
    if args.compute_type:
        overrides["asr"] = {**overrides.get("asr", {}), "compute_type": args.compute_type}
    if args.device:
        overrides["audio"] = {"device": args.device}
    if args.device_index is not None:
        overrides["audio"] = {**overrides.get("audio", {}), "device_index": args.device_index}
    if args.duration is not None:
        overrides["duration"] = args.duration
    if getattr(args, "input", None):
        overrides["input_path"] = args.input
    if args.no_vad:
        overrides["vad"] = {"enabled": False}
    if args.no_events:
        overrides["events"] = {"enabled": False}

    return AppConfig.load(args.config, overrides)
