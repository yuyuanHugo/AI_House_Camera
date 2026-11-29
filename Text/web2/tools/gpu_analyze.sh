#!/usr/bin/env bash
# 在 GPU 机器上分析单个视频（Vedio 流水线）
# 用法: bash /tmp/gpu_analyze.sh "/media/.../samples/xxx.mp4"
# 说明：跑之前临时停掉 video-ask 服务腾显存，结束后无论成败都恢复
set -u
# sudo 密码从环境变量读，不写进仓库： export SUDO_PASS='你的密码'
PW="${SUDO_PASS:-}"
FILE="${1:-}"
B=/media/dell/Data21/AI_House_Camera/Vedio
export HF_HOME=/media/dell/Data21/hf_cache
export PYTHONIOENCODING=utf-8

if [ -z "$FILE" ] || [ ! -f "$FILE" ]; then
  echo "ERROR: 文件不存在: $FILE"
  exit 2
fi

restore() {
  printf '%s\n' "$PW" | sudo -S -p '' systemctl start video-ask >/dev/null 2>&1 || true
}
trap restore EXIT

printf '%s\n' "$PW" | sudo -S -p '' systemctl stop video-ask >/dev/null 2>&1 || true
sleep 3

cd "$B" || exit 1
echo "=== 开始分析: $(basename "$FILE") ==="
.venv/bin/python -m video_describer "$FILE" --vlm --vlm-only --vlm-4bit 2>&1 | tail -25
rc=${PIPESTATUS[0]}
echo "=== 退出码: $rc ==="
exit "$rc"
