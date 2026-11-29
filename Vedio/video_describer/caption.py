"""画面描述：图像 → 一句英文描述（本地推理，不联网）。

自动适配两种模型：
  * BLIP  （Salesforce/blip-image-captioning-base，约 944 MB）
  * GIT   （microsoft/git-base，约 674 MB，COCO 上更准，CPU 也更快）
用哪个由 config.yaml 的 vision.model 决定，按 config.json 里的 model_type 自动选类。
设备由 devices.pick_device() 决定：有 CUDA 用 GPU，否则 CPU。
"""

from __future__ import annotations

from .devices import pick_device


class Captioner:
    """图像描述器（BLIP / GIT 自动适配）。"""

    def __init__(self, model_path, max_new_tokens: int = 30, num_beams: int = 3, device: str | None = "auto"):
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

        if model_type == "git":
            from transformers import AutoProcessor, GitForCausalLM

            self.kind = "git"
            self.processor = AutoProcessor.from_pretrained(str(model_path))
            self.model = GitForCausalLM.from_pretrained(str(model_path))
        else:
            from transformers import BlipForConditionalGeneration, BlipProcessor

            self.kind = "blip"
            self.processor = BlipProcessor.from_pretrained(str(model_path))
            self.model = BlipForConditionalGeneration.from_pretrained(str(model_path))

        self.model.to(self.device)
        self.model.eval()

    def caption(self, image) -> str:
        """对单张 PIL 图像生成英文描述。"""
        torch = self._torch
        with torch.no_grad():
            inputs = self.processor(images=image, return_tensors="pt")
            inputs = {k: v.to(self.device) for k, v in inputs.items()}
            out = self.model.generate(
                **inputs,
                max_new_tokens=self.max_new_tokens,
                num_beams=self.num_beams,
            )
        text = self.processor.decode(out[0], skip_special_tokens=True)
        # GIT 解码结果形如 "a boy sitting in a chair" 或 "a boy ... </s>"
        return " ".join(str(text).replace("</s>", "").split()).strip()
