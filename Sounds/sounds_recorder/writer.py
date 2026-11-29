"""结果输出：把识别结果按 [年-月-日_时:分:秒] 格式写入文件。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .config import OutputConfig, PROJECT_ROOT


class ResultWriter:
    """追加写入识别结果文件。

    每行格式：``[2026-10-25_14:30:05] 识别内容``
    """

    def __init__(self, config: OutputConfig) -> None:
        self.config = config
        self.path = Path(config.path).expanduser()
        if not self.path.is_absolute():
            # 相对路径统一相对于项目根目录解析
            self.path = (PROJECT_ROOT / self.path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.path.open("a", encoding=config.encoding, newline="\n")

    def format_line(self, content: str, timestamp: datetime | None = None) -> str:
        """格式化一行输出内容。"""
        stamp = (timestamp or datetime.now()).strftime(self.config.timestamp_format)
        return f"[{stamp}] {content}"

    def write(self, content: str, timestamp: datetime | None = None) -> str:
        """写入一条结果并立即落盘，返回写入的行。"""
        content = content.strip()
        if not content:
            return ""
        line = self.format_line(content, timestamp)
        self._handle.write(line + "\n")
        self._handle.flush()
        return line

    def write_raw(self, line: str) -> None:
        """写入一行已格式化的文本。"""
        self._handle.write(line.rstrip("\n") + "\n")
        self._handle.flush()

    def close(self) -> None:
        """关闭文件句柄。"""
        if not self._handle.closed:
            self._handle.close()

    def __enter__(self) -> "ResultWriter":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()
