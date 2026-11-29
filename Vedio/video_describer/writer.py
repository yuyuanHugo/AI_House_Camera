"""结果输出。"""

from __future__ import annotations

from pathlib import Path

from .config import OutputConfig


def output_path_for(video_path: Path, cfg: OutputConfig, project_root: Path) -> Path:
    """决定单个视频的输出文件路径。"""
    if cfg.path:
        p = Path(cfg.path)
        if p.suffix.lower() == ".txt":
            return p
        return p / f"{video_path.stem}_介绍.txt"

    outdir = Path(cfg.dir)
    if not outdir.is_absolute():
        outdir = project_root / outdir
    return outdir / f"{video_path.stem}_介绍.txt"


def write_report(report: str, video_path: Path, cfg: OutputConfig, project_root: Path) -> Path:
    """写出介绍文本，返回实际文件路径。"""
    target = output_path_for(video_path, cfg, project_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(report, encoding=cfg.encoding)
    return target
