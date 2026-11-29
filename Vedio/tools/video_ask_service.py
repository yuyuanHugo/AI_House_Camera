#!/usr/bin/env python3
"""视频问答服务：给一段视频 + 一个时间区间 + 一个问题，用 Qwen2.5-VL 直接看画面回答。

供 Text（语言 AI）调用：当文本报告不足以回答、或答案锁定在某个视频的某一段时，
Text 通过 HTTP 把问题转给这个服务，由视频模型"亲眼看"那几帧再回答。

启动：
    cd /media/dell/Data21/AI_House_Camera/Vedio
    HF_HOME=/media/dell/Data21/hf_cache nohup .venv/bin/python tools/video_ask_service.py --port 8791 --preload &

接口：
    GET  /health          模型/显存/可用视频数
    GET  /videos          列出可查询的视频
    POST /ask             {"video","start","end","question","frames","max_new_tokens"}
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VEDIO_ROOT = Path(__file__).resolve().parents[1]
if str(VEDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(VEDIO_ROOT))

from video_describer import model_download          # noqa: E402
from video_describer.video_io import sample_frames   # noqa: E402
from video_describer.vlm import VideoVLM            # noqa: E402

MODEL_NAME = os.environ.get("VASK_MODEL", "Qwen/Qwen2.5-VL-3B-Instruct")
CACHE_ROOT = os.environ.get("HF_HOME") or "/media/dell/Data21/hf_cache"

# 视频搜索目录（按顺序找，文件名模糊匹配）
VIDEO_DIRS = [
    VEDIO_ROOT,
    VEDIO_ROOT.parent / "samples",
    VEDIO_ROOT.parent / "inbox",
    VEDIO_ROOT / "samples",
]
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".m4v"}

DEFAULT_FRAMES = int(os.environ.get("VASK_FRAMES", "4"))
DEFAULT_WIDTH = 512
DEFAULT_MAX_NEW = 120
# 每帧像素预算：7B 4bit 在 8G 卡上余量很小，默认收紧
MAX_PIXELS = int(os.environ.get("VASK_MAX_PIXELS", "196608"))
# 4bit 量化省显存，但会削弱细粒度感知；VLM_4BIT=0 可切回 fp16（3B 约需 6GB 显存）
LOAD_4BIT = os.environ.get("VLM_4BIT", "1") != "0"


def log(msg: str) -> None:
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def discover_videos() -> list[Path]:
    seen: dict[str, Path] = {}
    for d in VIDEO_DIRS:
        if not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            if f.is_file() and f.suffix.lower() in VIDEO_EXT:
                seen.setdefault(f.name.lower(), f)
    return list(seen.values())


def resolve_video(name: str) -> Path | None:
    """按文件名模糊匹配：完全等于 > 主干等于 > 包含。"""
    if not name:
        return None
    raw = Path(name)
    if raw.is_file():
        return raw
    key = raw.stem.lower() if raw.suffix else raw.name.lower()
    cands = discover_videos()
    exact = [f for f in cands if f.name.lower() == name.lower() or f.stem.lower() == key]
    if exact:
        return exact[0]
    part = [f for f in cands if key in f.stem.lower() or f.stem.lower() in key]
    if part:
        return sorted(part, key=lambda p: len(p.stem))[0]
    return None


TOOL_DIR = Path(__file__).resolve().parent
CONF_FILE = TOOL_DIR / "vask_config.json"
OFFLOAD_DIR = Path("/media/dell/Data21/hf_cache/offload")
DEFAULT_CONF = {
    "offload": True,     # 显存不够时把部分层放到内存
    "cpu_gb": 40,        # 最多借用多少 GB 内存
    "gpu_mib": 7000,     # 给模型用的显存上限（留一点给 CUDA 上下文）
}


def load_conf():
    conf = dict(DEFAULT_CONF)
    try:
        conf.update(json.loads(CONF_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass
    return conf


def save_conf(conf):
    try:
        CONF_FILE.write_text(json.dumps(conf, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except Exception:
        return False


def _device_summary(model):
    """统计参数分别在哪些设备上，便于在 webui 看有没有真的卸载到内存。"""
    from collections import Counter
    c = Counter()
    try:
        for _, p in model.named_parameters():
            key = "cpu" if p.device.type == "cpu" else str(p.device)
            c[key] += 1
    except Exception:
        return {}
    return dict(c)


class Qwen25VL:
    """Qwen2.5-VL 封装，支持"显存不够就借内存"（accelerate 自动把部分层卸载到 CPU）。"""

    def __init__(self, model_path, max_pixels: int = 196608, max_new_tokens: int = 120,
                 load_4bit: bool = True, conf=None):
        import torch
        from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration

        conf = conf or load_conf()
        self._torch = torch
        self.max_new_tokens = max_new_tokens
        self.conf = conf
        self.processor = AutoProcessor.from_pretrained(
            str(model_path), max_pixels=max_pixels, min_pixels=1024)

        kwargs = {"torch_dtype": torch.float16}
        # 卸载模式用 fp16 + device_map=auto：bnb 4bit 的 CPU 卸载会产生 meta 权重、无法推理
        if load_4bit and not conf.get("offload"):
            from transformers import BitsAndBytesConfig
            kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_compute_dtype=torch.float16,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
            )

        if conf.get("offload"):
            OFFLOAD_DIR.mkdir(parents=True, exist_ok=True)
            kwargs["device_map"] = "auto"
            kwargs["max_memory"] = {
                0: "%dMiB" % int(conf.get("gpu_mib", 7000)),
                "cpu": "%dGiB" % int(conf.get("cpu_gb", 40)),
            }
            kwargs["offload_folder"] = str(OFFLOAD_DIR)
            kwargs["low_cpu_mem_usage"] = True
            log("显存不够会借用内存：GPU≤%dMiB，内存≤%dGiB"
                % (int(conf.get("gpu_mib", 7000)), int(conf.get("cpu_gb", 40))))
        else:
            kwargs["device_map"] = {"": 0}
            log("关闭卸载：全部放 GPU")

        self.model = Qwen2_5_VLForConditionalGeneration.from_pretrained(str(model_path), **kwargs)
        self.model.eval()
        log("参数分布：%s" % (_device_summary(self.model),))

    def _input_device(self):
        try:
            d = self.model.device
            if d is not None and str(d) != "meta":
                return d
        except Exception:
            pass
        return "cuda:0"

    def describe(self, frames, prompt: str, max_new_tokens: int | None = None) -> str:
        messages = [{
            "role": "user",
            "content": [{"type": "image"}] * len(frames) + [{"type": "text", "text": prompt}],
        }]
        chat = self.processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = self.processor(text=[chat], images=list(frames), return_tensors="pt")
        inputs = inputs.to(self._input_device())
        with self._torch.no_grad():
            out = self.model.generate(
                **inputs,
                max_new_tokens=max_new_tokens or self.max_new_tokens,
                do_sample=False,
            )
        gen = out[0][inputs["input_ids"].shape[1]:]
        return self.processor.batch_decode([gen], skip_special_tokens=True)[0].strip()


class Qwen3VLM:
    """Qwen3-VL 的轻量封装，接口与 video_describer.vlm.VideoVLM 保持一致。

    只在装了新版 transformers（>=4.57）的环境里可用；--model 指向 Qwen3-VL 目录时自动选中。
    """

    def __init__(self, model_path, max_pixels: int = 196608,
                 max_new_tokens: int = 120, load_4bit: bool = True):
        import torch
        from transformers import AutoProcessor, Qwen3VLForConditionalGeneration

        self._torch = torch
        self.max_pixels = max_pixels
        self.max_new_tokens = max_new_tokens
        self.processor = AutoProcessor.from_pretrained(
            str(model_path), max_pixels=max_pixels, min_pixels=1024)
        kwargs = {"torch_dtype": torch.float16, "device_map": {"": 0}}
        if load_4bit:
            from transformers import BitsAndBytesConfig
            kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_compute_dtype=torch.float16,
                bnb_4bit_quant_type="nf4",
            )
        self.model = Qwen3VLForConditionalGeneration.from_pretrained(str(model_path), **kwargs)
        self.model.eval()

    def describe(self, frames, prompt: str, max_new_tokens: int | None = None) -> str:
        messages = [{
            "role": "user",
            "content": [{"type": "image"}] * len(frames) + [{"type": "text", "text": prompt}],
        }]
        chat = self.processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = self.processor(text=[chat], images=list(frames), return_tensors="pt").to(self.model.device)
        with self._torch.no_grad():
            out = self.model.generate(
                **inputs,
                max_new_tokens=max_new_tokens or self.max_new_tokens,
                do_sample=False,
            )
        gen = out[0][inputs["input_ids"].shape[1]:]
        return self.processor.batch_decode([gen], skip_special_tokens=True)[0].strip()


def load_vlm(model_path, max_pixels: int, max_new_tokens: int, load_4bit: bool):
    """按 config.json 的 model_type 选加载器：qwen3_vl 用新封装，其余沿用 Vedio 的 VideoVLM。"""
    model_type = ""
    try:
        cfg_path = Path(model_path) / "config.json"
        if cfg_path.is_file():
            model_type = str(json.loads(cfg_path.read_text(encoding="utf-8")).get("model_type") or "")
    except Exception:
        pass
    log("模型架构：%s" % (model_type or "(未知，按 qwen2_5_vl 处理)"))
    conf = load_conf()
    if "qwen3" in model_type:
        return Qwen3VLM(model_path, max_pixels=max_pixels,
                        max_new_tokens=max_new_tokens, load_4bit=load_4bit)
    if conf.get("offload"):
        # 用支持 CPU 卸载的封装，避免再爆显存把整机拖死
        return Qwen25VL(model_path, max_pixels=max_pixels,
                        max_new_tokens=max_new_tokens, load_4bit=load_4bit, conf=conf)
    return VideoVLM(model_path, device="auto", max_pixels=max_pixels,
                    max_new_tokens=max_new_tokens, load_4bit=load_4bit)


class VLMHolder:
    """懒加载 + 单实例；GPU 只有 8G，串行执行。"""

    def __init__(self) -> None:
        self._vlm: VideoVLM | None = None
        self.snapshot = None
        self.lock = threading.Lock()
        self.load_seconds: float | None = None
        self.calls = 0

    def get(self) -> VideoVLM:
        if self._vlm is None:
            t0 = time.time()
            log("加载模型 %s ...（4bit=%s）" % (MODEL_NAME, LOAD_4BIT))
            snapshot = Path(MODEL_NAME)
            if not snapshot.exists():
                snapshot = model_download.download_vlm(MODEL_NAME, CACHE_ROOT)
            self.snapshot = snapshot
            log("模型路径：%s" % snapshot)
            self._vlm = load_vlm(snapshot, MAX_PIXELS, DEFAULT_MAX_NEW, LOAD_4BIT)
            self.conf = load_conf()
            try:
                self.param_devices = _device_summary(self._vlm.model)
            except Exception:
                self.param_devices = {}
            self.load_seconds = round(time.time() - t0, 1)
            log("模型就绪，用时 %.1fs" % self.load_seconds)
        return self._vlm


HOLDER = VLMHolder()


def build_prompt(video_name: str, t0: float, t1: float, n_frames: int, question: str) -> str:
    span = "第 %.1f 秒到第 %.1f 秒之间" % (t0, t1) if t1 > t0 else "中"
    return (
        "这是视频《%s》%s的 %d 帧连续画面。\n"
        "请只根据这几帧画面回答下面的问题，不要凭常识或想象补充画面里没有的东西。\n"
        "问题：%s\n"
        "要求：用中文；只说你真正看到的；如果画面里看不出来，就直接回答「画面里看不出来」；"
        "不要复述这段提示词，不超过 150 字。"
        % (video_name, span, n_frames, question)
    )


CANNOT_SEE = ("看不出来", "看不清楚", "无法判断", "看不到", "无法确认")


def cannot_see(text: str) -> bool:
    """模型是否在说"我看不出来"。长回答里顺带提到不算。"""
    t = (text or "").strip()
    if not t:
        return True
    return len(t) <= 40 and any(k in t for k in CANNOT_SEE)


# ---------- 定位 / 裁切 辅助 ----------
import re
import subprocess
import datetime

PROCESSED_DIR = VEDIO_ROOT.parent / "processed"
COLOR_FALLBACK = ["#ff3b30", "#34c759", "#0a84ff", "#ffd60a", "#ff9f0a", "#bf5af2", "#64d2ff"]


def _color_for(text: str) -> str:
    h = 0
    for ch in text:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return COLOR_FALLBACK[h % len(COLOR_FALLBACK)]


def parse_grounding(text: str):
    """从模型输出里抠出 {"bbox_2d":[..], "label":"", "color":"#rrggbb"}。"""
    if not text:
        return None
    m = re.search(r"\{[^{}]*\}", text, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except Exception:
        return None
    bbox = obj.get("bbox_2d") or obj.get("bbox") or obj.get("box")
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        bbox = [float(v) for v in bbox]
    except Exception:
        return None
    if bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
        return None
    color = str(obj.get("color") or "").strip()
    if not re.match(r"^#[0-9a-fA-F]{6}$", color):
        color = ""
    return {"bbox": bbox, "label": str(obj.get("label") or "").strip(), "color": color}


def bbox_to_px(bbox, w: int, h: int):
    """模型给的是 0-1000 归一化坐标；若明显超过 1000 就当像素处理。"""
    if max(bbox) <= 1000.0:
        return [bbox[0] / 1000.0 * w, bbox[1] / 1000.0 * h,
                bbox[2] / 1000.0 * w, bbox[3] / 1000.0 * h]
    return list(bbox)


FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def _load_font(size: int):
    """找一个能渲染中文的 TrueType 字体；找不到就返回 None（只画框不写字）。"""
    from PIL import ImageFont
    for p in FONT_CANDIDATES:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return None


def draw_box(img, box_px, label: str, color: str):
    from PIL import ImageDraw
    draw = ImageDraw.Draw(img)
    w, h = img.size
    lw = max(3, int(min(w, h) / 140))
    x1, y1, x2, y2 = [int(round(v)) for v in box_px]
    x1, y1 = max(0, min(x1, w - 1)), max(0, min(y1, h - 1))
    x2, y2 = max(0, min(x2, w - 1)), max(0, min(y2, h - 1))
    draw.rectangle([x1, y1, x2, y2], outline=color, width=lw)
    if label:
        size = max(16, int(min(w, h) / 24))
        font = _load_font(size)
        try:
            if font is None:
                raise RuntimeError("no font")
            tb = draw.textbbox((0, 0), label, font=font)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            ty = y1 - th - 12
            if ty < 0:
                ty = min(y2 + 6, max(0, h - th - 12))
            draw.rectangle([x1, ty, x1 + tw + 16, ty + th + 12], fill=color)
            draw.text((x1 + 8, ty + 6), label, fill="#ffffff", font=font)
        except Exception:
            # 字体不可用也绝不能让整个请求失败：只画框
            pass
    return img


def _ffprobe_size(path):
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0", str(path)],
            timeout=30).decode().strip().splitlines()[0]
        w, h = out.split(",")[:2]
        return int(w), int(h)
    except Exception:
        return None, None


class Handler(BaseHTTPRequestHandler):
    server_version = "VideoAsk/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/health":
            gpu = None
            try:
                import torch
                if torch.cuda.is_available():
                    free, total = torch.cuda.mem_get_info()
                    gpu = {
                        "name": torch.cuda.get_device_name(0),
                        "free_gb": round(free / 1024 ** 3, 2),
                        "total_gb": round(total / 1024 ** 3, 2),
                    }
            except Exception:
                pass
            self._send(200, {
                "ok": True,
                "model": MODEL_NAME,
                "model_loaded": HOLDER._vlm is not None,
                "load_seconds": HOLDER.load_seconds,
                "calls": HOLDER.calls,
                "gpu": gpu,
                "videos": len(discover_videos()),
                "offload": HOLDER.conf,
                "param_devices": HOLDER.param_devices,
            })
            return
        if path == "/config":
            self._send(200, {"ok": 1, "config": load_conf(), "active": HOLDER.conf,
                             "param_devices": HOLDER.param_devices,
                             "model_loaded": HOLDER._vlm is not None})
            return
        if path == "/videos":
            items = [{"name": p.name, "stem": p.stem, "mb": round(p.stat().st_size / 1024 ** 2, 1)}
                     for p in discover_videos()]
            self._send(200, {"count": len(items), "videos": items})
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        route = self.path.split("?")[0]
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            req = json.loads(raw.decode("utf-8") or "{}")
        except Exception as exc:
            self._send(400, {"ok": 0, "error": "bad json: %s" % exc})
            return
        if route == "/ask":
            return self._handle_ask(req)
        if route == "/locate":
            return self._handle_locate(req)
        if route == "/config":
            return self._handle_config(req)
        if route == "/clip":
            return self._handle_clip(req)
        self._send(404, {"ok": 0, "error": "not found: " + route})

    # ---------- 问答 ----------
    def _handle_ask(self, req):
        question = str(req.get("question") or "").strip()
        if not question:
            self._send(400, {"error": "question 不能为空"})
            return

        video_name = str(req.get("video") or "").strip()
        path = resolve_video(video_name)
        if path is None:
            self._send(404, {
                "error": "找不到视频文件：%s" % (video_name or "(空)"),
                "available": [p.name for p in discover_videos()],
            })
            return

        start = float(req.get("start") or 0)
        end_raw = req.get("end")
        end = float(end_raw) if end_raw not in (None, "", "null") else None
        if end is not None and end <= start:
            end = None
        frames = int(req.get("frames") or DEFAULT_FRAMES)
        frames = max(2, min(12, frames))
        max_new = int(req.get("max_new_tokens") or DEFAULT_MAX_NEW)

        t0 = time.time()
        try:
            imgs = sample_frames(path, count=frames, width=DEFAULT_WIDTH,
                                 start_s=start, end_s=end)
            if not imgs:
                self._send(500, {"error": "抽帧失败：%s" % path.name})
                return
            span_end = end if end else start + 3.0
            prompt = build_prompt(path.stem, start, span_end, len(imgs), question)
            retried = False
            with HOLDER.lock:
                vlm = HOLDER.get()
                answer = vlm.describe(imgs, prompt, max_new_tokens=max_new)
                HOLDER.calls += 1
                if req.get("retry") and cannot_see(answer):
                    # 第二遍：窗口收窄到中间 60%，像素预算翻倍，专门再看一次
                    mid = (start + span_end) / 2.0
                    half = max(1.0, (span_end - start) * 0.3)
                    s2, e2 = max(0.0, mid - half), mid + half
                    imgs2 = sample_frames(path, count=min(frames, 6), width=DEFAULT_WIDTH,
                                          start_s=s2, end_s=e2)
                    if imgs2:
                        old_proc = vlm.processor
                        try:
                            try:
                                from transformers import AutoProcessor
                                vlm.processor = AutoProcessor.from_pretrained(
                                    str(HOLDER.snapshot), max_pixels=MAX_PIXELS * 2, min_pixels=1024)
                            except Exception:
                                pass
                            answer2 = vlm.describe(
                                imgs2,
                                build_prompt(path.stem, s2, e2, len(imgs2), question),
                                max_new_tokens=max_new)
                            HOLDER.calls += 1
                            retried = True
                            if not cannot_see(answer2):
                                answer = answer2
                                imgs = imgs2
                                start, span_end = s2, e2
                        finally:
                            vlm.processor = old_proc
            took = round(time.time() - t0, 2)
            log("ask %.1fs %s[%s-%s] retry=%s q=%s"
                % (took, path.name, start, span_end, retried, question[:40]))
            self._send(200, {
                "answer": (answer or "").strip(),
                "video": path.name,
                "start": start,
                "end": span_end,
                "frames": len(imgs),
                "retried": retried,
                "seconds": took,
            })
        except Exception as exc:
            log("ERROR %s" % exc)
            traceback.print_exc()
            self._send(500, {"error": "%s: %s" % (type(exc).__name__, exc)})


    # ---------- 定位并框选（按 AI 选的颜色）----------
    def _gen_json(self, vlm, img, prompt, max_new):
        """显存很紧：先清缓存，OOM 就缩小图片再试一次。"""
        try:
            import torch
            torch.cuda.empty_cache()
        except Exception:
            pass
        try:
            return vlm.describe([img], prompt, max_new_tokens=max_new)
        except Exception as exc:
            log("locate 第一次推理失败（%s），降级重试" % type(exc).__name__)
            try:
                import torch
                torch.cuda.empty_cache()
            except Exception:
                pass
            small = img.copy()
            small.thumbnail((352, 352))
            return vlm.describe([small], prompt, max_new_tokens=min(64, max_new))

    def _handle_locate(self, req):
        obj = str(req.get("object") or req.get("question") or "").strip()
        video_name = str(req.get("video") or "").strip()
        if not obj:
            self._send(400, {"ok": 0, "error": "object 不能为空"})
            return
        path = resolve_video(video_name)
        if path is None:
            self._send(404, {"ok": 0, "error": "找不到视频文件：%s" % (video_name or "(空)"),
                             "available": [p.name for p in discover_videos()]})
            return

        start = float(req.get("start") or 0)
        t0 = time.time()
        try:
            imgs = sample_frames(path, count=1, width=448,
                                 start_s=start, end_s=start + 0.4)
            if not imgs:
                self._send(500, {"ok": 0, "error": "抽帧失败：%s" % path.name})
                return
            img = imgs[0]
            prompt = (
                "请在这张图片里定位「%s」。只输出一个 JSON 对象，不要输出任何别的文字：\n"
                '{"bbox_2d": [x1, y1, x2, y2], "label": "简短中文名", "color": "#RRGGBB"}\n'
                "bbox_2d 用 0-1000 的归一化整数（左上角 x1,y1 和右下角 x2,y2）。\n"
                "color 请你挑一个和该物体颜色对比明显、人眼一眼能看到的十六进制颜色。\n"
                "如果图里没有这个物体，就输出 {\"bbox_2d\": [], \"label\": \"\", \"color\": \"\"}。"
                % obj
            )
            with HOLDER.lock:
                vlm = HOLDER.get()
                raw = self._gen_json(vlm, img, prompt, 80)
                HOLDER.calls += 1

            parsed = parse_grounding(raw)
            if not parsed:
                self._send(200, {
                    "ok": 0,
                    "error": "模型没有给出可用的坐标（可能画面里没有这个物体）",
                    "object": obj, "video": path.name, "start": start,
                    "raw": (raw or "").strip()[:200],
                })
                return

            w, h = img.size
            box_px = bbox_to_px(parsed["bbox"], w, h)
            color = parsed["color"] or _color_for(obj)
            label = parsed["label"] or obj
            draw_box(img, box_px, label, color)

            PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            fname = "locate_%s_%s.png" % (stamp, path.stem)
            out = PROCESSED_DIR / fname
            img.save(out, "PNG")

            took = round(time.time() - t0, 2)
            log("locate %.1fs %s[%.1fs] obj=%s color=%s" % (took, path.name, start, obj, color))
            self._send(200, {
                "ok": 1,
                "file": fname,
                "path": str(out),
                "kind": "image",
                "video": path.name,
                "start": start,
                "object": obj,
                "label": label,
                "color": color,
                "bbox_2d": parsed["bbox"],
                "bbox_px": [round(v, 1) for v in box_px],
                "width": w,
                "height": h,
                "seconds": took,
            })
        except Exception as exc:
            log("locate ERROR %s" % exc)
            traceback.print_exc()
            self._send(500, {"ok": 0, "error": "%s: %s" % (type(exc).__name__, exc)})

    # ---------- 运行时配置（显存不够借内存）----------
    def _handle_config(self, req):
        conf = load_conf()
        for k in ("offload", "cpu_gb", "gpu_mib"):
            if k in req:
                conf[k] = req[k]
        save_conf(conf)
        t0 = time.time()
        reloaded = False
        if req.get("reload"):
            with HOLDER.lock:
                try:
                    HOLDER._vlm = None
                    HOLDER.param_devices = {}
                    import torch
                    torch.cuda.empty_cache()
                except Exception:
                    pass
                HOLDER.get()
                reloaded = True
        self._send(200, {
            "ok": 1,
            "config": load_conf(),
            "active": HOLDER.conf,
            "param_devices": HOLDER.param_devices,
            "model_loaded": HOLDER._vlm is not None,
            "reloaded": reloaded,
            "seconds": round(time.time() - t0, 1),
        })
    # ---------- 截取一段视频（可选按框裁切）----------
    def _handle_clip(self, req):
        video_name = str(req.get("video") or "").strip()
        path = resolve_video(video_name)
        if path is None:
            self._send(404, {"ok": 0, "error": "找不到视频文件：%s" % (video_name or "(空)"),
                             "available": [p.name for p in discover_videos()]})
            return

        try:
            start = float(req.get("start") or 0)
            end = float(req.get("end") or 0)
        except Exception:
            self._send(400, {"ok": 0, "error": "start/end 必须是数字"})
            return
        if end <= start:
            self._send(400, {"ok": 0, "error": "end 必须大于 start"})
            return
        if end - start > 120:
            end = start + 120
        start = max(0.0, start)

        bbox = req.get("bbox") or req.get("bbox_2d")
        vf = None
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            try:
                box = [float(v) for v in bbox]
                vw, vh = _ffprobe_size(path)
                if vw and vh:
                    px = bbox_to_px(box, vw, vh)
                    pad = float(req.get("pad") or 0.12)
                    bw, bh = px[2] - px[0], px[3] - px[1]
                    cx1 = max(0.0, px[0] - bw * pad)
                    cy1 = max(0.0, px[1] - bh * pad)
                    cx2 = min(float(vw), px[2] + bw * pad)
                    cy2 = min(float(vh), px[3] + bh * pad)
                    cw, ch = int(cx2 - cx1), int(cy2 - cy1)
                    cw -= cw % 2
                    ch -= ch % 2
                    if cw > 16 and ch > 16:
                        vf = "crop=%d:%d:%d:%d" % (cw, ch, int(cx1), int(cy1))
            except Exception:
                vf = None

        PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        fname = "clip_%s_%s_%s-%s.mp4" % (stamp, path.stem, str(start).replace(".", "p"),
                                          str(end).replace(".", "p"))
        out = PROCESSED_DIR / fname

        cmd = ["ffmpeg", "-y", "-loglevel", "error",
               "-ss", "%.3f" % start, "-to", "%.3f" % end, "-i", str(path)]
        if vf:
            cmd += ["-vf", vf]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-c:a", "aac", "-movflags", "+faststart", str(out)]

        t0 = time.time()
        try:
            subprocess.run(cmd, check=True, timeout=180,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if not out.exists() or out.stat().st_size == 0:
                self._send(500, {"ok": 0, "error": "ffmpeg 没有产出文件"})
                return
            took = round(time.time() - t0, 2)
            log("clip %.1fs %s[%s-%s] crop=%s" % (took, path.name, start, end, bool(vf)))
            self._send(200, {
                "ok": 1,
                "file": fname,
                "path": str(out),
                "kind": "video",
                "video": path.name,
                "start": start,
                "end": end,
                "cropped": bool(vf),
                "crop": vf or "",
                "mb": round(out.stat().st_size / 1048576, 2),
                "seconds": took,
            })
        except subprocess.CalledProcessError as exc:
            msg = (exc.stderr or b"").decode("utf-8", "replace")[-300:]
            log("clip ERROR %s" % msg)
            self._send(500, {"ok": 0, "error": "ffmpeg 失败：%s" % msg})
        except Exception as exc:
            log("clip ERROR %s" % exc)
            self._send(500, {"ok": 0, "error": "%s: %s" % (type(exc).__name__, exc)})


def main() -> None:
    global MODEL_NAME
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--model", default=MODEL_NAME,
                    help="模型名或本地目录，默认 Qwen2.5-VL-3B-Instruct")
    ap.add_argument("--preload", action="store_true", help="启动时就把模型加载进显存")
    args = ap.parse_args()

    MODEL_NAME = args.model
    log("模型：%s" % MODEL_NAME)
    log("视频目录：%s" % ", ".join(str(d) for d in VIDEO_DIRS))
    for p in discover_videos():
        log("  可查询：%s (%.1f MB)" % (p.name, p.stat().st_size / 1024 ** 2))

    if args.preload:
        try:
            HOLDER.get()
        except Exception:
            traceback.print_exc()

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    log("listening on http://%s:%d  (health: /health)" % (args.host, args.port))
    srv.serve_forever()


if __name__ == "__main__":
    main()
