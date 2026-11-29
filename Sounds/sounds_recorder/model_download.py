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
import sys
import time
from pathlib import Path

from . import netenv  # noqa: F401  (导入即修复 SSL / 缓存路径)

ENDPOINT = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")

# 各模型需要下载的文件；同一组内只下载第一个远端存在的文件
WHISPER_FILES = [
    ["config.json"],
    ["preprocessor_config.json"],  # 该仓库没有此文件，缺失时忽略
    ["tokenizer.json"],
    ["vocabulary.txt"],
    ["model.bin"],
]

AST_FILES = [
    ["config.json"],
    ["preprocessor_config.json"],
    ["model.safetensors", "pytorch_model.bin"],  # 二选一，避免重复占用磁盘
]

LOCK_NAME = ".download.lock"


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
                # 遗留的僵尸锁（进程已退出）超过 10 分钟则清理
                try:
                    if time.time() - self.path.stat().st_mtime > 600:
                        self.path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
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
    try:
        import requests

        url = f"{ENDPOINT}/api/models/{repo_id}"
        resp = requests.get(url, timeout=30)
        if resp.status_code == 200:
            return resp.json().get("sha")
    except Exception:
        pass
    return None


def _remote_size(repo_id: str, filename: str) -> int:
    """查询远端文件大小（404 表示不存在，0 表示大小未知）。"""
    try:
        import requests

        url = f"{ENDPOINT}/{repo_id}/resolve/main/{filename}"
        resp = requests.head(url, allow_redirects=True, timeout=30)
        if resp.status_code == 404:
            return -1
        if resp.status_code in (200, 206):
            return int(resp.headers.get("content-length") or 0)
    except Exception:
        pass
    return 0


def _download_file(repo_id: str, filename: str, destination: Path, retries: int = 10) -> str:
    """下载单个文件到 destination，返回 "ok" / "missing" / "failed"。

    本机代理会在传输中断开连接，因此支持 HTTP Range 断点续传并自动重试。
    断点续传前会校验远端总大小，避免把损坏的文件当成完整文件。
    """
    import requests

    url = f"{ENDPOINT}/{repo_id}/resolve/main/{filename}"
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_suffix(destination.suffix + ".part")
    expected = _remote_size(repo_id, filename)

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
                if expected and done != expected:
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
    cache_root: str | Path = "D:/hf_cache",
) -> Path:
    """确保模型文件已下载到本地缓存，返回快照目录。

    groups 中每一组是候选文件名列表，只使用远端实际存在的那个；
    已存在且大小与远端一致的文件会跳过，大小不符的视为损坏并重下。
    """
    cache_root = Path(cache_root)
    snapshot = _repo_snapshot_dir(cache_root, repo_id)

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
                if expected < 0 or expected == 0 or actual == expected:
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


def download_whisper(model: str = "small", cache_root: str | Path = "D:/hf_cache") -> Path:
    """下载 faster-whisper 模型。"""
    repo_id = model if "/" in model else f"Systran/faster-whisper-{model}"
    return ensure_model(repo_id, WHISPER_FILES, cache_root)


def download_ast(cache_root: str | Path = "D:/hf_cache") -> Path:
    """下载 AudioSet AST 模型。"""
    return ensure_model(
        "MIT/ast-finetuned-audioset-10-10-0.4593",
        AST_FILES,
        cache_root,
    )


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "all"
    if target in ("all", "whisper"):
        download_whisper()
    if target in ("all", "ast"):
        download_ast()
