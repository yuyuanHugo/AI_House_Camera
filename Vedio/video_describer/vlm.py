"""整段视频理解（VLM）：Qwen2.5-VL 直接看图序列，用自然语言描述整段视频。

和「逐帧 BLIP + X-CLIP 候选句打分」不同，这里是生成式的：
把整段视频的若干帧按时间顺序喂给多模态大模型，让它自己写一段中文描述。

显存说明：3B 模型 fp16 约 6 GB，Tesla P4 只有 8 GB，
所以默认只取 6 帧、限制单帧像素，并且这个阶段独占显卡（不要和 BLIP 同时加载）。
"""

from __future__ import annotations

from .devices import pick_device


class VideoVLM:
    """Qwen2.5-VL 视频描述器。"""

    def __init__(
        self,
        model_path,
        device: str | None = "auto",
        max_pixels: int = 200704,
        max_new_tokens: int = 220,
        load_4bit: bool = False,
    ):
        import torch
        from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration

        self._torch = torch
        self.device = pick_device(device)
        self.max_pixels = max_pixels
        self.max_new_tokens = max_new_tokens

        self.processor = AutoProcessor.from_pretrained(
            str(model_path), max_pixels=max_pixels, min_pixels=1024
        )

        kwargs = {"torch_dtype": torch.float16 if self.device.startswith("cuda") else torch.float32}
        if load_4bit and self.device.startswith("cuda"):
            from transformers import BitsAndBytesConfig

            kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_compute_dtype=torch.float16,
                bnb_4bit_quant_type="nf4",
            )
            kwargs["device_map"] = {"": 0}
        elif self.device.startswith("cuda"):
            kwargs["device_map"] = self.device

        self.model = Qwen2_5_VLForConditionalGeneration.from_pretrained(str(model_path), **kwargs)
        if not self.device.startswith("cuda"):
            self.model.to(self.device)
        self.model.eval()

    def describe(self, frames, prompt: str, max_new_tokens: int | None = None) -> str:
        """frames：按时间排序的 PIL 图；返回模型写的中文描述。"""
        if not frames:
            return ""
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "video", "video": list(frames)},
                    {"type": "text", "text": prompt},
                ],
            }
        ]
        chat = self.processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = self.processor(text=[chat], videos=[list(frames)], return_tensors="pt", padding=True)
        inputs = {k: (v.to(self.device) if hasattr(v, "to") else v) for k, v in inputs.items()}

        with self._torch.no_grad():
            out = self.model.generate(**inputs, max_new_tokens=max_new_tokens or self.max_new_tokens, do_sample=False)

        # 去掉输入部分，只保留新生成的内容
        trimmed = [o[len(i):] for i, o in zip(inputs["input_ids"], out)]
        text = self.processor.batch_decode(trimmed, skip_special_tokens=True)[0]
        return " ".join(str(text).split()).strip()
