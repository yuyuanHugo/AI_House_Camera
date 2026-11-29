#!/bin/bash
# 一键切换视频问答服务用的模型：3b / 7b / qwen3
#   sudo bash switch_vlm.sh 7b
set -e
TARGET="${1:-7b}"
# sudo 密码从环境变量读，不写进仓库： export SUDO_PASS='你的密码'
PW="${SUDO_PASS:-}"
if [ -z "$PW" ]; then echo "需要先 export SUDO_PASS='你的 sudo 密码'（或用免密 sudo）"; exit 1; fi
UNIT=/etc/systemd/system/video-ask.service
VEDIO_VENV=/media/dell/Data21/AI_House_Camera/Vedio/.venv
Q3_VENV=/media/dell/Data21/venvs/qwen3vl

case "$TARGET" in
  3b)
    MODEL=/media/dell/Data21/hf_cache/models--Qwen--Qwen2.5-VL-3B-Instruct/snapshots/local
    VENV=$VEDIO_VENV; FRAMES=6; PIXELS=262144 ;;
  7b)
    MODEL=/media/dell/Data21/models/Qwen2.5-VL-7B-Instruct
    VENV=$VEDIO_VENV; FRAMES=4; PIXELS=196608 ;;
  qwen3)
    MODEL=/media/dell/Data21/models/Qwen3-VL-8B-Instruct
    VENV=$Q3_VENV; FRAMES=4; PIXELS=196608 ;;
  *)
    echo "用法: bash switch_vlm.sh {3b|7b|qwen3}"; exit 1 ;;
esac

echo "切换到：$TARGET"
echo "  model  = $MODEL"
echo "  venv   = $VENV"
echo "  frames = $FRAMES"

cat > /tmp/video-ask.service <<EOF
[Unit]
Description=Video Ask Service (Qwen-VL) for AI_House_Camera Text agent
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=dell
Group=dell
WorkingDirectory=/media/dell/Data21/AI_House_Camera/Vedio
Environment=HF_HOME=/media/dell/Data21/hf_cache
Environment=VASK_FRAMES=$FRAMES
Environment=VASK_MAX_PIXELS=$PIXELS
ExecStart=$VENV/bin/python /media/dell/Data21/AI_House_Camera/Vedio/tools/video_ask_service.py --port 8791 --model $MODEL --preload
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

pkill -f "tools/video_ask" 2>/dev/null || true
printf '%s\n' "$PW" | sudo -S -p '' cp /tmp/video-ask.service "$UNIT"
printf '%s\n' "$PW" | sudo -S -p '' systemctl daemon-reload
printf '%s\n' "$PW" | sudo -S -p '' systemctl reset-failed video-ask 2>/dev/null || true
printf '%s\n' "$PW" | sudo -S -p '' systemctl restart video-ask
sleep 3
echo "等待模型加载..."
for i in $(seq 1 80); do
  H=$(curl -sS --max-time 3 http://127.0.0.1:8791/health 2>/dev/null)
  if echo "$H" | grep -q '"model_loaded": true'; then
    echo "READY: $H"
    nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader
    exit 0
  fi
  sleep 3
done
echo "加载超时，看日志: journalctl -u video-ask -n 40"
exit 2
