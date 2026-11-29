"""命令行入口：python -m video_describer <视频路径或目录>。

用法：
  python -m video_describer a.mp4
  python -m video_describer 某个目录 --prefix 10
  python -m video_describer a.mp4 --vlm --vlm-4bit
  python -m video_describer --watch 某个目录 --vlm --vlm-4bit   # 常驻，新视频自动处理
"""

from __future__ import annotations

import sys
import time
import warnings

# transformers 会刷一堆 clean_up_tokenization_spaces 的 FutureWarning，挡住真正的输出
warnings.filterwarnings("ignore", message=".*clean_up_tokenization_spaces.*")
warnings.filterwarnings("ignore", category=FutureWarning, module="transformers.*")

from . import netenv  # noqa: F401  (尽早修复 SSL / 缓存环境)

from .config import PROJECT_ROOT, build_parser, config_from_args
from .devices import describe_device, pick_device
from .pipeline import Services, describe_video
from .video_io import collect_videos
from .writer import output_path_for, write_report


def _process_once(videos, cfg, services) -> int:
    """处理一批视频，返回失败数量。"""
    failures = 0
    for video in videos:
        try:
            report = describe_video(video, cfg, services)
            out = write_report(report, video, cfg.output, PROJECT_ROOT)
            print(f"  [完成] 已输出：{out}")
        except KeyboardInterrupt:
            raise
        except Exception as exc:  # 单个视频失败不影响其余
            failures += 1
            print(f"  [失败] {video} -> {exc}")
    return failures


def _watch_loop(args, cfg) -> int:
    """常驻模式：监视目录，新出现的视频自动处理；模型只加载一次。"""
    print(f"监视目录：{args.watch}（每 {args.watch_interval:.0f} 秒扫描一次，Ctrl+C 退出）")
    services = Services(cfg)
    done: set[tuple[str, int, int]] = set()
    print("模型会在处理第一个视频时加载，之后一直复用。")

    while True:
        videos = collect_videos([args.watch], prefix=args.prefix, recursive=args.recursive)
        pending = []
        for video in videos:
            try:
                st = video.stat()
            except OSError:
                continue
            key = (str(video.resolve()), st.st_size, st.st_mtime_ns)
            if key in done:
                continue
            # 已经有比视频更新的介绍文件 → 认为处理过，跳过
            try:
                target = output_path_for(video, cfg.output, PROJECT_ROOT)
                if target.exists() and target.stat().st_mtime >= st.st_mtime:
                    done.add(key)
                    continue
            except Exception:
                pass
            pending.append((key, video))

        for key, video in pending:
            print(f"\n=== 新视频：{video.name} ===")
            try:
                report = describe_video(video, cfg, services)
                out = write_report(report, video, cfg.output, PROJECT_ROOT)
                print(f"  [完成] 已输出：{out}")
            except Exception as exc:
                print(f"  [失败] {video} -> {exc}")
            done.add(key)

        try:
            time.sleep(max(2.0, float(args.watch_interval)))
        except KeyboardInterrupt:
            print("\n已退出监视模式。")
            return 0


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    cfg = config_from_args(args)
    if args.watch:
        print(f"推理设备：{describe_device(pick_device(cfg.vision.device))}")
        try:
            return _watch_loop(args, cfg)
        except KeyboardInterrupt:
            print("\n已退出。")
            return 0

    if not args.inputs:
        parser.print_help()
        print("\n请提供视频文件或目录，例如：python -m video_describer demo.mp4")
        return 2

    print(f"推理设备：{describe_device(pick_device(cfg.vision.device))}")
    videos = collect_videos(args.inputs, prefix=args.prefix, recursive=args.recursive)
    if not videos:
        print("没有找到可处理的视频文件。")
        return 2

    print(f"共 {len(videos)} 个视频待处理。")
    services = Services(cfg)
    try:
        failures = _process_once(videos, cfg, services)
    except KeyboardInterrupt:
        print("\n用户中断。")
        return 130
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
