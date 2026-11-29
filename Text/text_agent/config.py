"""配置：YAML + 命令行覆盖。"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"


@dataclass
class DataConfig:
    """数据来源（支持通配符，相对路径按项目根解析）。"""

    video_reports: list[str] = field(default_factory=lambda: ["../Vedio/video_intro/*.txt"])
    """视频报告文件，可多个通配符。"""

    sound_logs: list[str] = field(default_factory=lambda: ["../Sounds/sounds_res.txt"])
    """声音转写日志，一行一条。"""


@dataclass
class LlmConfig:
    """OpenAI 兼容接口。"""

    base: str = "https://api.deepseek.com/v1"
    key: str = ""
    model: str = "deepseek-chat"
    temperature: float = 0.3
    max_rounds: int = 6
    """工具调用最多几轮。"""
    timeout: int = 60


@dataclass
class AnswerConfig:
    """回答策略。"""

    max_context_chars: int = 12000
    """一次塞给模型的上下文上限。"""

    search_top_k: int = 12
    """关键词检索返回多少条。"""

    language: str = "zh"

    system_prompt: str = (
        "你是「回放助手」，只根据提供的视频报告和声音转写回答问题。\n"
        "规则：\n"
        "1. 先用工具查数据，不要凭记忆或常识编造；\n"
        "2. 回答里带上依据：视频说话要带 [起-止秒]，声音说话要带原始时间戳；\n"
        "3. 数据里没有的，直接说「记录里没有」，不要猜；\n"
        "4. 中文回答，简短、分点，不超过 150 字。"
    )


@dataclass
class AppConfig:
    """顶层配置。"""

    data: DataConfig = field(default_factory=DataConfig)
    llm: LlmConfig = field(default_factory=LlmConfig)
    answer: AnswerConfig = field(default_factory=AnswerConfig)

    @classmethod
    def load(cls, path: str | Path | None = None, overrides: dict[str, Any] | None = None) -> "AppConfig":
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
    parser = argparse.ArgumentParser(
        prog="text-agent",
        description="把视频报告 + 声音转写当知识库的问答 agent",
    )
    parser.add_argument("question", nargs="*", help="要问的问题；不给则进入交互模式")
    parser.add_argument("-c", "--config", help="YAML 配置文件路径")
    parser.add_argument("--base", help="API 地址")
    parser.add_argument("--key", help="API Key")
    parser.add_argument("--model", help="模型名")
    parser.add_argument("--video", action="append", help="额外的视频报告路径/通配符（可多次）")
    parser.add_argument("--sound", action="append", help="额外的声音日志路径（可多次）")
    parser.add_argument("--list", action="store_true", help="只列出已载入的数据源后退出")
    parser.add_argument("--debug", action="store_true", help="打印工具调用过程")
    return parser


def config_from_args(args: argparse.Namespace) -> AppConfig:
    overrides: dict[str, Any] = {}
    if args.base or args.key or args.model:
        overrides["llm"] = {}
        if args.base:
            overrides["llm"]["base"] = args.base
        if args.key:
            overrides["llm"]["key"] = args.key
        if args.model:
            overrides["llm"]["model"] = args.model

    data_over: dict[str, Any] = {}
    if args.video:
        data_over["video_reports"] = list(args.video)
    if args.sound:
        data_over["sound_logs"] = list(args.sound)
    if data_over:
        overrides["data"] = data_over

    return AppConfig.load(args.config, overrides)
