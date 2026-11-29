"""命令行入口。

用法示例：
    python -m sounds_recorder                      # 自动检测语言，持续录音
    python -m sounds_recorder -l zh                # 指定中文
    python -m sounds_recorder --duration 60       # 只录 60 秒
    python -m sounds_recorder --list-devices      # 查看可用麦克风
"""

from __future__ import annotations

import sys

# 最早阶段修复 SSL 信任链与缓存路径
from . import netenv  # noqa: F401  (导入即生效)

from .audio_capture import list_devices
from .config import build_parser, config_from_args
from .pipeline import TranscriptionPipeline


def main(argv: list[str] | None = None) -> int:
    """程序主入口。"""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_devices:
        list_devices()
        return 0

    config = config_from_args(args)
    pipeline = TranscriptionPipeline(config)
    if config.input_path:
        pipeline.run_file()
    else:
        pipeline.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
