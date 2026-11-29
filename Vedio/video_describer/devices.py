"""设备选择：auto 表示有 CUDA 就用 GPU，否则回退 CPU。

服务器上是 Tesla P4（CUDA），本机 VM 上是纯 CPU，同一份配置两边都能跑。
"""

from __future__ import annotations


def pick_device(pref: str | None = "auto") -> str:
    """把配置里的 device 值解析成 torch 认识的设备字符串。"""
    p = (pref or "auto").strip().lower()
    if p and p not in ("auto", "default", ""):
        return p
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def describe_device(device: str) -> str:
    """给日志用的一句话。"""
    if device.startswith("cuda"):
        try:
            import torch

            idx = int(device.split(":")[-1]) if ":" in device else 0
            return f"{device}（{torch.cuda.get_device_name(idx)}）"
        except Exception:
            return device
    return device
