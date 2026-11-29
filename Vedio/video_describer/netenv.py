"""网络环境适配：处理本机 SSL 信任链与缓存路径问题。

本机的 pip/requests 使用 certifi 证书包，其中缺少部分 CDN 使用的中间证书，
导致访问 pypi.org / huggingface.co 时出现
``CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate``。

而 Windows 系统证书库里是完整的（PowerShell 的 Invoke-WebRequest 可以正常
访问）。因此本模块在导入时自动把系统根证书导出为 PEM 并注入
``REQUESTS_CA_BUNDLE`` / ``SSL_CERT_FILE`` 环境变量。

同时把 HuggingFace / 临时目录指向空间充足的磁盘，避免 C 盘空间不足。
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

# 候选缓存盘：按剩余空间自动挑（以前写死 D 盘，D 盘是安装 U 盘时会直接写满）
_CANDIDATE_DISKS = ["D:/", "E:/", "F:/"]
_MIN_FREE_GB = 8.0

_BUNDLE_MARKER = "video_describer_ca_bundle.pem"


def _pick_disk(min_free_gb: float = _MIN_FREE_GB) -> str | None:
    """挑一个剩余空间最大的数据盘；都不够就返回 None。"""
    best: str | None = None
    best_free = 0
    for d in _CANDIDATE_DISKS:
        try:
            usage = shutil.disk_usage(d)
        except OSError:
            continue
        if usage.free > best_free:
            best, best_free = d, usage.free
    if best and best_free >= min_free_gb * 1024 ** 3:
        return best
    return None


def cache_root() -> Path:
    """模型缓存目录。

    优先级：环境变量 HF_HOME / HUGGINGFACE_HUB_CACHE → 空间够的数据盘 → 用户目录。
    Linux 服务器上通常直接 export HF_HOME=/media/dell/Data21/hf_cache。
    """
    for env_name in ("HF_HOME", "HUGGINGFACE_HUB_CACHE"):
        value = os.environ.get(env_name)
        if value:
            target = Path(value)
            if target.name == "hub" and target.parent.name == "hf_cache":
                target = target.parent
            try:
                target.mkdir(parents=True, exist_ok=True)
                return target
            except OSError:
                pass

    if os.name != "nt":
        # Linux：默认落到 ~/.cache/huggingface
        fallback = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "huggingface"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback

    disk = _pick_disk()
    if disk:
        try:
            target = Path(disk) / "hf_cache"
            target.mkdir(parents=True, exist_ok=True)
            return target
        except OSError:
            pass
    fallback = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "video_describer" / "hf_cache"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def _bundle_path() -> Path:
    """证书包文件位置。"""
    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "video_describer"
    base.mkdir(parents=True, exist_ok=True)
    return base / _BUNDLE_MARKER


def _export_windows_certs(destination: Path) -> bool:
    """用 PowerShell 把 Windows 证书库导出为 PEM。

    返回是否导出成功。
    """
    ps_script = r"""
$ErrorActionPreference = 'SilentlyContinue'
$lines = New-Object System.Collections.Generic.List[string]
foreach ($store in @('Root','CA')) {
    foreach ($c in (Get-ChildItem "Cert:\LocalMachine\$store")) {
        try {
            $b64 = [Convert]::ToBase64String($c.RawData, [Base64FormattingOptions]::InsertLineBreaks)
            $lines.Add('-----BEGIN CERTIFICATE-----')
            $lines.Add($b64)
            $lines.Add('-----END CERTIFICATE-----')
        } catch { }
    }
}
[IO.File]::WriteAllLines('%s', $lines)
""" % str(destination).replace("'", "''")

    try:
        import subprocess

        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            timeout=120,
        )
        return result.returncode == 0 and destination.exists() and destination.stat().st_size > 0
    except Exception:
        return False


def setup_ssl() -> bool:
    """确保 SSL 证书链可用。

    仅设置 REQUESTS_CA_BUNDLE 不够——requests 默认使用 certifi 的证书包，
    必须在 import requests 之前把它指向系统证书包。

    返回 True 表示已注入系统证书包。
    """
    if os.environ.get("VIDEO_SKIP_SSL_FIX"):
        return False

    # Linux 上 certifi 证书够用，不需要（也没法）导出 Windows 证书库
    if os.name != "nt":
        return False

    bundle = _bundle_path()
    if not bundle.exists() or bundle.stat().st_size == 0:
        if not _export_windows_certs(bundle):
            return False

    os.environ["REQUESTS_CA_BUNDLE"] = str(bundle)
    os.environ["SSL_CERT_FILE"] = str(bundle)
    os.environ["CURL_CA_BUNDLE"] = str(bundle)

    # requests 若已导入，覆盖其默认证书路径
    try:
        import requests.utils

        requests.utils.DEFAULT_CA_BUNDLE_PATH = str(bundle)
    except Exception:
        pass

    # huggingface_hub 内部使用 httpx/requests，需要分别处理
    try:
        import httpx

        httpx._config.DEFAULT_CA_BUNDLE_PATH = str(bundle)
    except Exception:
        pass

    return True


def setup_cache_dirs() -> None:
    """把模型/临时缓存指向空间充足的磁盘（按剩余空间自动选，不再写死 D 盘）。"""
    hf_home = cache_root()
    try:
        os.environ.setdefault("HF_HOME", str(hf_home))
        os.environ.setdefault("HUGGINGFACE_HUB_CACHE", str(hf_home / "hub"))
    except Exception:
        pass

    tmp_dir = hf_home.parent / "tmp"
    try:
        tmp_dir.mkdir(parents=True, exist_ok=True)
        if tmp_dir.exists() and os.access(str(tmp_dir), os.W_OK):
            os.environ.setdefault("TMP", str(tmp_dir))
            os.environ.setdefault("TEMP", str(tmp_dir))
    except Exception:
        pass


def apply() -> None:
    """在程序启动最早阶段调用，完成环境适配。"""
    setup_cache_dirs()
    setup_ssl()


if not os.environ.get("VIDEO_SSL_READY"):
    apply()
    os.environ["VIDEO_SSL_READY"] = "1"
