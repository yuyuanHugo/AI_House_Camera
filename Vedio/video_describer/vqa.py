"""画面细节增强：视觉问答（VQA）——对关键帧提问，得到动作/主体等细节。

支持两种模型，按 config.json 的 model_type 自动选择：
  * ViLT  （dandelin/vilt-b32-finetuned-vqa，约 450 MB，CPU 上快，动作类问题答得好）
  * BLIP  （Salesforce/blip-vqa-base，约 1.5 GB，通用性强但更慢）
设备由 devices.pick_device() 决定：有 CUDA 用 GPU，否则 CPU。
"""

from __future__ import annotations

from .devices import pick_device


class VisualQA:
    """视觉问答器（ViLT / BLIP 自动适配）。"""

    def __init__(self, model_path, max_new_tokens: int = 20, num_beams: int = 3, device: str | None = "auto"):
        import torch
        from transformers import AutoConfig

        self._torch = torch
        self.max_new_tokens = max_new_tokens
        self.num_beams = num_beams
        self.device = pick_device(device)

        model_type = ""
        try:
            model_type = (AutoConfig.from_pretrained(str(model_path)).model_type or "").lower()
        except Exception:
            pass

        if model_type == "vilt":
            from transformers import ViltForQuestionAnswering, ViltProcessor

            self.kind = "vilt"
            self.processor = ViltProcessor.from_pretrained(str(model_path))
            self.model = ViltForQuestionAnswering.from_pretrained(str(model_path))
        else:
            from transformers import BlipForQuestionAnswering, BlipProcessor

            self.kind = "blip"
            self.processor = BlipProcessor.from_pretrained(str(model_path))
            self.model = BlipForQuestionAnswering.from_pretrained(str(model_path))

        self.model.to(self.device)
        self.model.eval()

    def answer(self, image, question: str) -> str:
        """对单张 PIL 图像回答一个英文问题，返回英文答案。"""
        torch = self._torch
        with torch.no_grad():
            inputs = self.processor(image, question, return_tensors="pt")
            inputs = {k: v.to(self.device) for k, v in inputs.items()}
            if self.kind == "vilt":
                logits = self.model(**inputs).logits
                idx = int(logits.argmax(-1))
                return self.model.config.id2label[idx].strip()

            out = self.model.generate(
                **inputs,
                max_new_tokens=self.max_new_tokens,
                num_beams=self.num_beams,
            )
        return self.processor.decode(out[0], skip_special_tokens=True).strip()
