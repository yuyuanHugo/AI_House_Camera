"""麦克风采集：持续读取 16kHz 单声道音频块。"""

from __future__ import annotations

import threading
from collections import deque
from typing import Iterator

import numpy as np
import sounddevice as sd


class MicrophoneCapture:
    """后台线程持续从麦克风读取音频。

    音频块放入内部队列，供上层消费。上下文管理器负责资源释放。
    """

    def __init__(
        self,
        sample_rate: int = 16000,
        channels: int = 1,
        device: str | None = None,
        device_index: int | None = None,
        block_ms: int = 100,
        buffer_seconds: float = 30.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.channels = channels
        self.block_ms = block_ms
        self._blocks: deque[np.ndarray] = deque()
        self._buffered_samples = 0
        self._max_samples = int(buffer_seconds * sample_rate)
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._stream: sd.Stream | None = None
        self._device_index = device_index
        self._device_name = device

    def _resolve_device(self) -> int | None:
        """确定要使用的输入设备索引。"""
        if self._device_index is not None:
            return self._device_index

        devices = sd.query_devices()
        inputs = [d for d in devices if d["max_input_channels"] > 0]

        if self._device_name:
            keyword = self._device_name.lower()
            for dev in inputs:
                if keyword in dev["name"].lower():
                    return dev["index"]
            raise RuntimeError(f"未找到名称包含 '{self._device_name}' 的输入设备")

        # 未指定设备时，优先使用系统默认输入设备。
        # sd.default.device 是 (输入, 输出) 对：
        # 0.5.x 起它是普通类而非 namedtuple，不能用 isinstance 判断，
        # 必须取输入端 [0]，否则整对会被当成单个设备索引传下去。
        default = sd.default.device
        try:
            default = default[0]
        except (TypeError, IndexError, KeyError):
            pass
        if default is not None and int(default) >= 0:
            return default
        return inputs[0]["index"] if inputs else None

    def _callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        """sounddevice 回调：把音频块放入队列。"""
        if status:
            # 溢出等状态只做记录，不中断录音
            pass
        block = indata[:, 0].astype(np.float32, copy=True)
        with self._lock:
            self._blocks.append(block)
            self._buffered_samples += len(block)
            # 丢弃超出上限的最旧数据，防止长时间不消费时无限增长
            while self._buffered_samples > self._max_samples and len(self._blocks) > 1:
                dropped = self._blocks.popleft()
                self._buffered_samples -= len(dropped)

    def start(self) -> None:
        """打开设备并开始采集。"""
        device_index = self._resolve_device()
        if device_index is not None:
            info = sd.query_devices(device_index)
            self._device_name = info["name"]

        block_size = int(self.sample_rate * self.block_ms / 1000)
        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            blocksize=block_size,
            device=device_index,
            channels=self.channels,
            dtype="float32",
            callback=self._callback,
        )
        self._stream.start()
        self._stop_event.clear()

    def stop(self) -> None:
        """停止采集并释放设备。"""
        self._stop_event.set()
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None

    def __enter__(self) -> "MicrophoneCapture":
        self.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self.stop()

    @property
    def device_description(self) -> str:
        """当前输入设备描述。"""
        return self._device_name or "系统默认输入设备"

    def read(self, timeout: float = 0.5) -> np.ndarray | None:
        """取出一个音频块；超时或已停止返回 None。"""
        deadline = timeout
        step = 0.05
        while deadline > 0:
            with self._lock:
                if self._blocks:
                    block = self._blocks.popleft()
                    self._buffered_samples -= len(block)
                    return block
            if self._stop_event.is_set():
                return None
            threading.Event().wait(step)
            deadline -= step
        return None

    def drain(self) -> np.ndarray:
        """取走当前队列中所有音频并拼接。"""
        chunks: list[np.ndarray] = []
        with self._lock:
            while self._blocks:
                chunk = self._blocks.popleft()
                self._buffered_samples -= len(chunk)
                chunks.append(chunk)
        if not chunks:
            return np.empty(0, dtype=np.float32)
        return np.concatenate(chunks)

    def iter_blocks(self, timeout: float = 0.5) -> Iterator[np.ndarray]:
        """持续产出音频块，直到采集停止。"""
        while not self._stop_event.is_set():
            block = self.read(timeout=timeout)
            if block is not None:
                yield block


def list_devices() -> None:
    """打印所有可用的输入/输出设备。"""
    print("可用设备：")
    for idx, dev in enumerate(sd.query_devices()):
        kind = []
        if dev["max_input_channels"] > 0:
            kind.append("输入")
        if dev["max_output_channels"] > 0:
            kind.append("输出")
        if not kind:
            continue
        print(f"  [{idx}] {dev['name']}  ({'/'.join(kind)}, 默认采样率 {int(dev['default_samplerate'])}Hz)")
