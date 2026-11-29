"""整段视频识别：X-CLIP 零样本视频分类。

和「逐帧描述」不同，这里把整段视频（均匀取 N 帧作为一段 clip）送进视频编码器，
再和一组候选句子做图文匹配，得到「整段更像在干什么」的排序。
好处是模型看的是时间上的整体，动作类判断比单帧更稳。
设备由 devices.pick_device() 决定：有 CUDA 用 GPU，否则 CPU。
"""

from __future__ import annotations

from .devices import pick_device


class ClipClassifier:
    """X-CLIP 视频-文本匹配器。"""

    def __init__(self, model_path, num_frames: int = 8, device: str | None = "auto"):
        import torch
        from transformers import XCLIPModel, XCLIPProcessor

        self._torch = torch
        self.device = pick_device(device)
        self.processor = XCLIPProcessor.from_pretrained(str(model_path))
        self.model = XCLIPModel.from_pretrained(str(model_path))
        self.model.to(self.device)
        self.model.eval()
        self.num_frames = num_frames

    def classify(self, frames, labels: list[str], topk: int = 3) -> list[tuple[str, float]]:
        """frames 是按时间顺序排好的 PIL 帧；返回 [(标签, 概率), ...]。"""
        if not frames or not labels:
            return []
        torch = self._torch
        with torch.no_grad():
            inputs = self.processor(
                text=list(labels),
                videos=[list(frames)],   # 批次里的第 1 个视频
                return_tensors="pt",
                padding=True,
            )
            inputs = {k: v.to(self.device) for k, v in inputs.items() if hasattr(v, "to")}
            out = self.model(**inputs)
            probs = out.logits_per_video.softmax(dim=-1)[0]

        k = max(1, min(topk, len(labels)))
        values, indices = probs.topk(k)
        return [(labels[int(i)], float(v)) for v, i in zip(values, indices)]
