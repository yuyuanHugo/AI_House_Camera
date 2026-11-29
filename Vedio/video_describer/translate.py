"""翻译：Helsinki-NLP opus-mt 英→中（MarianMT，本地推理）。"""

from __future__ import annotations

import re

from .devices import pick_device

_HAS_LETTER = re.compile(r"[A-Za-z]")


class Translator:
    """英文 → 中文翻译器。"""

    def __init__(self, model_path, num_beams: int = 4, batch_size: int = 8, device: str | None = "auto"):
        from transformers import MarianMTModel, MarianTokenizer

        self.device = pick_device(device)
        self.tokenizer = MarianTokenizer.from_pretrained(str(model_path))
        self.model = MarianMTModel.from_pretrained(str(model_path))
        self.model.to(self.device)
        self.model.eval()
        self.num_beams = num_beams
        self.batch_size = batch_size

    def translate(self, texts: list[str]) -> list[str]:
        """批量翻译；不含英文字母的文本（已是中文等）原样返回。"""
        results = list(texts)
        todo = [i for i, t in enumerate(texts) if t and _HAS_LETTER.search(t)]
        for start in range(0, len(todo), self.batch_size):
            batch_idx = todo[start : start + self.batch_size]
            batch = [texts[i] for i in batch_idx]
            encoded = self.tokenizer(
                batch,
                return_tensors="pt",
                padding=True,
                truncation=True,
                max_length=256,
            )
            encoded = {k: v.to(self.device) for k, v in encoded.items()}
            out = self.model.generate(
                **encoded,
                num_beams=self.num_beams,
                max_new_tokens=128,
            )
            decoded = self.tokenizer.batch_decode(out, skip_special_tokens=True)
            for i, text in zip(batch_idx, decoded):
                results[i] = text.strip()
        return results

    def translate_one(self, text: str) -> str:
        return self.translate([text])[0]
