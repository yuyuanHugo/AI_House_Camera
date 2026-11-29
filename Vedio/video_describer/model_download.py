"""模型下载：绕过 huggingface_hub 的下载器，直接用 requests 拉取模型文件。

原因：本机存在系统代理（127.0.0.1:26561），它对 HuggingFace 的文件请求
直接返回 200 而非 302 重定向，``huggingface_hub`` 的元数据校验因此报错
（``Distant resource does not seem to be on huggingface.co``）。
但普通的 ``requests.get`` 完全正常，所以这里自行实现下载。

下载结果保存为标准的 HuggingFace 缓存目录结构，之后即使离线
（``HF_HUB_OFFLINE=1``）也能被 faster-whisper / transformers 直接加载。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import netenv  # noqa: F401  (导入即修复 SSL / 缓存路径)

ENDPOINT = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")

# 主站不通时自动回落到镜像（国内网络下镜像通常快很多）
_ENDPOINTS: list[str] = [ENDPOINT]
if "hf-mirror.com" not in ENDPOINT:
    _ENDPOINTS.append("https://hf-mirror.com")

# 各模型需要下载的文件；同一组内只下载第一个远端存在的文件
WHISPER_FILES = [
    ["config.json"],
    ["tokenizer.json"],
    ["vocabulary.txt"],
    ["model.bin"],
]

BLIP_FILES = [
    ["config.json"],
    ["preprocessor_config.json"],
    ["vocab.txt"],
    ["tokenizer_config.json"],
    ["special_tokens_map.json"],
    ["model.safetensors", "pytorch_model.bin"],  # 二选一，避免重复占用磁盘
]

# 视觉问答模型文件（BLIP-VQA / ViLT-VQA 通用：多出来的文件远端不存在会自动跳过）
VQA_FILES = [
    ["config.json"],
    ["preprocessor_config.json"],
    ["vocab.txt"],
    ["tokenizer_config.json"],
    ["tokenizer.json"],
    ["special_tokens_map.json"],
    ["model.safetensors", "pytorch_model.bin"],
]

CLIP_FILES = [
    ["config.json"],
    ["preprocessor_config.json"],
    ["tokenizer_config.json"],
    ["tokenizer.json"],
    ["special_tokens_map.json"],
    ["vocab.json"],
    ["merges.txt"],
    ["model.safetensors", "pytorch_model.bin"],
]

VLM_FILES = [
    ["config.json"],
    ["generation_config.json"],
    ["preprocessor_config.json"],
    ["tokenizer.json"],
    ["tokenizer_config.json"],
    ["vocab.json"],
    ["merges.txt"],
    ["chat_template.json"],
    ["model.safetensors.index.json"],
    ["model-00001-of-00002.safetensors"],
    ["model-00002-of-00002.safetensors"],
]

OPUS_FILES = [
    ["config.json"],
    ["generation_config.json"],
    ["source.spm"],
    ["target.spm"],
    ["vocab.json"],
    ["tokenizer_config.json"],
    ["model.safetensors", "pytorch_model.bin"],
]

LOCK_NAME = ".download.lock"


def _pid_alive(pid: int) -> bool:
    """粗略判断进程是否还活着（Linux 上用来清理僵尸锁）。"""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


class _FileLock:
    """简易独占锁，避免多个进程同时写同一个模型文件。"""

    def __init__(self, path: Path, timeout: float = 1800.0):
        self.path = path
        self.timeout = timeout
        self._fd: int | None = None

    def __enter__(self) -> "_FileLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.time() + self.timeout
        while True:
            try:
                self._fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
                os.write(self._fd, str(os.getpid()).encode())
                return self
            except FileExistsError:
                # 进程已退出却留下锁 → 立刻清理（Linux 下能查到 pid）
                stale = False
                try:
                    age = time.time() - self.path.stat().st_mtime
                    stale = age > 300
                except OSError:
                    pass
                if os.name != "nt":
                    try:
                        pid = int((self.path.read_text() or "0").strip() or 0)
                    except Exception:
                        pid = 0
                    if pid and not _pid_alive(pid):
                        stale = True
                if stale:
                    self.path.unlink(missing_ok=True)
                    continue
                if time.time() > deadline:
                    raise TimeoutError(f"等待下载锁超时：{self.path}")
                print(f"  … 等待下载锁 {self.path.name}", file=sys.stderr)
                time.sleep(5)

    def __exit__(self, *exc_info) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
        self.path.unlink(missing_ok=True)


def _repo_snapshot_dir(cache_root: Path, repo_id: str) -> Path:
    """返回仓库在缓存中的快照目录（不存在则创建）。"""
    folder = "models--" + repo_id.replace("/", "--")
    repo_dir = cache_root / folder
    snapshots = repo_dir / "snapshots"
    snapshots.mkdir(parents=True, exist_ok=True)

    # 优先复用已存在的快照目录
    existing = [d for d in snapshots.iterdir() if d.is_dir()]
    if existing:
        return existing[0]

    # 用远端 commit 作为快照名，保持与 HF 一致
    commit = _remote_commit(repo_id)
    target = snapshots / (commit or "main")
    target.mkdir(parents=True, exist_ok=True)
    return target


def _remote_commit(repo_id: str) -> str | None:
    """查询仓库当前 commit（失败则返回 None）。"""
    if _offline():
        return None
    try:
        import requests

        url = f"{ENDPOINT}/api/models/{repo_id}"
        resp = requests.get(url, timeout=10)
        if resp.status_code == 200:
            return resp.json().get("sha")
    except Exception:
        pass
    return None


def _offline() -> bool:
    """离线模式：跳过一切远端检查（模型都在本地时用，能省掉几秒钟的超时等待）。"""
    return os.environ.get("HF_HUB_OFFLINE", "").strip() not in ("", "0", "false", "False")


_ENDPOINT_OK: dict[str, bool] = {}


def _endpoint_reachable(endpoint: str, timeout: float = 6.0) -> bool:
    """探测端点是否可用（结果缓存，避免每个文件都白等一次超时）。"""
    if endpoint in _ENDPOINT_OK:
        return _ENDPOINT_OK[endpoint]
    ok = False
    try:
        import requests

        resp = requests.head(f"{endpoint}/api/models/gpt2", timeout=timeout, allow_redirects=True)
        ok = resp.status_code < 500
    except Exception:
        ok = False
    _ENDPOINT_OK[endpoint] = ok
    if not ok:
        print(f"  ! 端点不可用：{endpoint}", file=sys.stderr)
    return ok


def _active_endpoints() -> list[str]:
    return [e for e in _ENDPOINTS if _endpoint_reachable(e)]


def _remote_size(repo_id: str, filename: str) -> int:
    """查询远端文件大小（404 表示不存在，0 表示未知/不可达）。"""
    if _offline():
        return 0
    import requests

    for endpoint in _active_endpoints():
        try:
            url = f"{endpoint}/{repo_id}/resolve/main/{filename}"
            resp = requests.head(url, allow_redirects=True, timeout=10)
            if resp.status_code == 404:
                return -1
            if resp.status_code in (200, 206):
                return int(resp.headers.get("content-length") or 0)
        except Exception:
            continue
    return 0


def _curl_path() -> str | None:
    """系统自带 curl（Win10+ 都有），下载大文件比 requests 快很多。"""
    return shutil.which("curl")


def _download_with_curl(url: str, tmp: Path, expected: int) -> bool:
    """用 curl 下载到 tmp，成功返回 True。

    注意：镜像站对 HEAD 请求有时返回错误页（content-length 只有十几字节），
    所以只有「大文件」才用 expected 校验；小文件（json/txt）只看 curl 是否成功。
    """
    curl = _curl_path()
    if not curl:
        return False
    cmd = [
        curl, "-s", "-L", "--retry", "5", "--retry-delay", "2", "--fail",
        "--connect-timeout", "20", "-C", "-", "-o", str(tmp), url,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=3600)
    except Exception as exc:
        print(f"  ! curl 失败：{exc}", file=sys.stderr)
        return False
    if proc.returncode != 0:
        msg = (proc.stderr or b"").decode("utf-8", "ignore").strip()[:160]
        print(f"  ! curl 退出码 {proc.returncode}：{msg}", file=sys.stderr)
        return False
    if not tmp.exists() or tmp.stat().st_size == 0:
        return False
    # 分片其实已经完整（上次下载完但没来得及改名），直接当成功
    if expected >= 1024 * 1024 and tmp.stat().st_size == expected:
        return True
    # 只在大文件上校验大小，避免被镜像的错误 HEAD 误伤
    if expected >= 1024 * 1024 and tmp.stat().st_size != expected:
        print(f"  ! 大小不符（{tmp.stat().st_size} != {expected}）", file=sys.stderr)
        return False
    return True


def _download_file(repo_id: str, filename: str, destination: Path, retries: int = 10) -> str:
    """下载单个文件到 destination，返回 "ok" / "missing" / "failed"。

    优先用系统 curl（快、断点续传稳），没有 curl 才退回 requests 实现。
    主站不通时自动换镜像重试。
    """
    import requests

    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_suffix(destination.suffix + ".part")
    expected = _remote_size(repo_id, filename)

    urls = [f"{ep}/{repo_id}/resolve/main/{filename}" for ep in _ENDPOINTS]
    for url in urls:
        if _curl_path():
            if _download_with_curl(url, tmp, expected):
                shutil.move(str(tmp), str(destination))
                print(f"  {filename}: 完成（{destination.stat().st_size / 1e6:.0f} MB）")
                return "ok"
            # curl 拿到 404 时远端不存在：清分片，换下一个端点
            if tmp.exists():
                tmp.unlink(missing_ok=True)
            continue

    url = urls[0]
    for attempt in range(1, retries + 1):
        have = tmp.stat().st_size if tmp.exists() else 0
        # 已有分片超过远端大小说明文件已损坏，丢弃重来
        if expected and have > expected:
            print(f"  ! {filename} 分片异常（{have} > {expected}），重新下载", file=sys.stderr)
            tmp.unlink(missing_ok=True)
            have = 0
        headers = {"Range": f"bytes={have}-"} if have else {}

        try:
            with requests.get(url, stream=True, timeout=(30, 120), headers=headers) as resp:
                # 服务端忽略 Range 从头返回时，丢弃分片重下
                if have and resp.status_code == 200:
                    have = 0
                    tmp.unlink(missing_ok=True)
                if resp.status_code == 404:
                    tmp.unlink(missing_ok=True)
                    return "missing"
                if resp.status_code not in (200, 206):
                    print(f"  ! {filename} HTTP {resp.status_code}", file=sys.stderr)
                    time.sleep(3)
                    continue

                total = int(resp.headers.get("content-length") or 0) + have
                done = have
                mode = "ab" if have else "wb"
                with tmp.open(mode) as fh:
                    for chunk in resp.iter_content(chunk_size=1024 * 1024):
                        if not chunk:
                            continue
                        fh.write(chunk)
                        done += len(chunk)
                        if total:
                            pct = done * 100 / total
                            print(
                                f"\r  {filename}: {done / 1e6:.0f}/{total / 1e6:.0f} MB ({pct:.0f}%)",
                                end="",
                                flush=True,
                            )
                print()

                if total and done < total:
                    raise IOError(f"下载不完整：{done}/{total}")
                if expected >= 1024 * 1024 and done != expected:
                    raise IOError(f"大小不符：{done} != {expected}")

                shutil.move(str(tmp), str(destination))
                return "ok"

        except Exception as exc:
            size = tmp.stat().st_size if tmp.exists() else 0
            print(
                f"\n  ! {filename} 第 {attempt}/{retries} 次中断（已存 {size / 1e6:.0f} MB）：{exc}",
                file=sys.stderr,
            )
            if attempt < retries:
                time.sleep(min(2 * attempt, 10))

    return "failed"


def ensure_model(
    repo_id: str,
    groups: list[list[str]],
    cache_root: str | Path | None = None,
) -> Path:
    """确保模型文件已下载到本地缓存，返回快照目录。

    groups 中每一组是候选文件名列表，只使用远端实际存在的那个；
    已存在且大小与远端一致的文件会跳过，大小不符的视为损坏并重下。
    """
    cache_root = Path(cache_root) if cache_root else netenv.cache_root()
    snapshot = _repo_snapshot_dir(cache_root, repo_id)

    # 离线模式：文件齐了就直接返回，一次网络请求都不发（服务器上能省掉十几秒超时）
    if _offline():
        missing = [g for g in groups if not any((snapshot / f).exists() for f in g)]
        if missing:
            raise RuntimeError(
                f"离线模式下缺少模型文件：{repo_id}/{missing[0][0]}（先联网下载一次，或把缓存复制过来）"
            )
        return snapshot

    with _FileLock(snapshot / LOCK_NAME):
        print(f"检查模型 {repo_id} -> {snapshot}")
        for group in groups:
            # 1) 找本地已有的有效文件
            chosen: str | None = None
            for filename in group:
                dest = snapshot / filename
                if not dest.exists():
                    continue
                expected = _remote_size(repo_id, filename)
                actual = dest.stat().st_size
                if expected < 0 or expected == 0 or expected < 1024 or actual == expected:
                    chosen = filename
                    break
                print(f"  ! {filename} 大小异常（{actual} != {expected}），重新下载")
                dest.unlink(missing_ok=True)

            # 2) 本地没有就挑远端存在的候选
            if chosen is None:
                for filename in group:
                    if _remote_size(repo_id, filename) >= 0:
                        chosen = filename
                        break

            if chosen is None:
                continue  # 该组文件远端不存在，忽略

            if (snapshot / chosen).exists():
                continue

            result = _download_file(repo_id, chosen, snapshot / chosen)
            if result == "failed":
                raise RuntimeError(f"模型文件下载失败：{repo_id}/{chosen}")
    return snapshot


def download_whisper(model: str = "small", cache_root: str | Path | None = None) -> Path:
    """下载 faster-whisper 模型。"""
    repo_id = model if "/" in model else f"Systran/faster-whisper-{model}"
    return ensure_model(repo_id, WHISPER_FILES, cache_root)


def download_blip(model: str = "Salesforce/blip-image-captioning-base", cache_root: str | Path | None = None) -> Path:
    """下载 BLIP 图像描述模型。"""
    return ensure_model(model, BLIP_FILES, cache_root)


def download_vqa(model: str = "Salesforce/blip-vqa-base", cache_root: str | Path | None = None) -> Path:
    """下载 BLIP 视觉问答模型。"""
    return ensure_model(model, VQA_FILES, cache_root)


def download_vlm(model: str = "Qwen/Qwen2.5-VL-3B-Instruct", cache_root: str | Path | None = None) -> Path:
    """下载 Qwen2.5-VL（分片 safetensors）。"""
    return ensure_model(model, VLM_FILES, cache_root)


def download_clip(model: str = "microsoft/xclip-base-patch32", cache_root: str | Path | None = None) -> Path:
    """下载 X-CLIP 整段视频识别模型。"""
    return ensure_model(model, CLIP_FILES, cache_root)


def download_opus(model: str = "Helsinki-NLP/opus-mt-en-zh", cache_root: str | Path | None = None) -> Path:
    """下载 opus-mt 英译中模型。"""
    return ensure_model(model, OPUS_FILES, cache_root)


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "all"
    if target in ("all", "whisper"):
        download_whisper()
    if target in ("all", "blip"):
        download_blip()
    if target in ("all", "vqa"):
        download_vqa()
    if target in ("all", "clip"):
        download_clip()
    if target in ("all", "opus"):
        download_opus()
