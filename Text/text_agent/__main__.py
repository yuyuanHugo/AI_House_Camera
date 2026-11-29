"""命令行入口。

用法：
    python -m text_agent "视频里那个人在做什么？"
    python -m text_agent                 # 交互模式
    python -m text_agent --list          # 看载入了哪些数据
"""

from __future__ import annotations

import sys

from .agent import ask
from .config import build_parser, config_from_args
from .ingest import Corpus


def _print_sources(corpus: Corpus) -> None:
    stats = corpus.stats()
    print("已载入：")
    print(f"  视频报告 {stats['视频报告']} 个（{stats['视频片段']} 段）")
    for name in corpus.video_names():
        print(f"    - {name}")
    print(f"  声音记录 {stats['声音记录']} 行（语音 {stats['语音行']}、环境音 {stats['环境音行']}）")
    if corpus.sounds:
        print(f"    时间范围：{corpus.sounds[0].raw_ts} ~ {corpus.sounds[-1].raw_ts}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = config_from_args(args)

    corpus = Corpus.load(cfg)
    _print_sources(corpus)
    if args.list:
        return 0
    if not corpus.segments and not corpus.sounds:
        print("\n没有找到任何数据，检查 config.yaml 里 data.video_reports / data.sound_logs 的路径。")
        return 2

    if args.question:
        question = " ".join(args.question)
        try:
            print(f"\n问：{question}")
            print(f"答：{ask(cfg, corpus, question, debug=args.debug)}")
        except Exception as exc:
            print(f"失败：{exc}")
            return 1
        return 0

    print("\n交互模式：直接输入问题，空行或 Ctrl+C 退出。")
    while True:
        try:
            question = input("\n问：").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见。")
            return 0
        if not question:
            return 0
        try:
            print(f"答：{ask(cfg, corpus, question, debug=args.debug)}")
        except Exception as exc:
            print(f"失败：{exc}")


if __name__ == "__main__":
    sys.exit(main())
