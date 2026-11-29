#!/usr/bin/env bash
# Linux 环境准备：复用系统已装的 torch（服务器上已有 CUDA 版），只补项目依赖
set -e
cd "$(dirname "$0")"

export HF_HOME="${HF_HOME:-/media/dell/Data21/hf_cache}"
mkdir -p "$HF_HOME"

echo "[1/3] 创建虚拟环境（--system-site-packages，复用系统 torch）…"
python3 -m venv --system-site-packages .venv || true

echo "[2/3] 安装依赖…"
.venv/bin/python -m pip install -q --upgrade pip
.venv/bin/python -m pip install -q -r requirements.txt

echo "[3/3] 预下载模型（首次需要联网）…"
.venv/bin/python -m video_describer.model_download all || true

echo
echo "完成。用法： ./run.sh ../samples/1000246563.mp4"
