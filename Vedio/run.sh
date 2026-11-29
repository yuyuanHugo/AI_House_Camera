#!/usr/bin/env bash
# Linux 上的一键启动（服务器用）
# 用法：
#   ./run.sh ../samples/1000246563.mp4
#   ./run.sh /media/dell/Data21/某目录 --prefix 10
set -e
cd "$(dirname "$0")"

export HF_HOME="${HF_HOME:-/media/dell/Data21/hf_cache}"
export PYTHONIOENCODING=utf-8

if [ ! -x .venv/bin/python ]; then
  echo "未找到虚拟环境，请先运行 ./setup_env.sh"
  exit 1
fi

exec .venv/bin/python -m video_describer "$@"
