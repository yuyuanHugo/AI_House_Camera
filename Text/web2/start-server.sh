#!/usr/bin/env bash
# 跨平台启动脚本（Linux / macOS）——Windows 用 start-monitor.vbs 或 启动.bat
# 用法： ./start-server.sh [端口]
set -euo pipefail
cd "$(dirname "$0")"

PORT_ARG="${1:-}"
if [ -n "$PORT_ARG" ]; then export TA_PORT="$PORT_ARG"; fi

NODE_BIN="$(command -v node || command -v nodejs || true)"
if [ -z "$NODE_BIN" ]; then
  echo "没找到 node，请先安装 Node.js 18+（或把 node 放进 PATH）" >&2
  exit 1
fi

echo "[start] $(hostname) · $(uname -srm) · $($NODE_BIN -v)"
exec "$NODE_BIN" server.js
