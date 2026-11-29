# 回放助手 · AI House Camera

一套跑在本地/自有服务器上的「AI 监控回放」系统：**看视频 → 转文字 → 听声音 → 转文字 → 用自然语言问它**。
全部离线可部署，模型在本机 GPU 上跑，数据不出内网。

三层结构：

```
Vedio/   看画面   视频 → 关键帧 → 视觉模型 → 分段画面描述（*_介绍.txt）
Sounds/  听声音   麦克风/系统回环 → VAD → ASR → 带时间戳的声音记录（sounds_res.txt）
Text/    问答     读上面两份文本建索引 → 大模型 + 工具调用回答问题，并能让视觉模型"亲眼看"某几秒
```

## 功能一览

- **视频理解**：抽帧 + 视觉模型（BLIP / Qwen2.5-VL / Qwen3-VL）生成逐段画面描述
- **声音转写**：Whisper 系列 ASR，VAD 分段，输出时间戳 + 语音/事件
- **自然语言问答**：先把文本检索出来再回答，答案带 `[起-止秒]` / 时间戳依据
- **视频直问（ask_video）**：文本回答不了时，语言模型可调用 GPU 侧的视觉模型针对某一小段画面追问
- **目标框选 / 截取**：让模型给出画面中某物体的位置，服务端用彩色框标注并保存图片，或裁出该段时间的视频
- **Web 控制台**：类 DeepSeek 的对话界面 + 原视频 / 处理产物 / 定时任务 / 账号 / 设置
- **账号系统**：PBKDF2 密码哈希、24 小时或 14 天会话、管理员可在后台增删账号
- **定时任务**：每天/工作日/每周执行分析、清理、汇总；**关机错过的时间点不会补跑**
- **跨系统可搬运**：Windows / Linux / macOS 同一份目录直接跑（见 `Text/web2/README-PORTABLE.md`）

## 界面

| 桌面 | 手机 |
|---|---|
| ![chat](docs/screenshot-chat.png) | ![mobile](docs/screenshot-mobile.png) |

![account](docs/screenshot-account.png)

## 快速开始

### 1. 视频模块（需要 GPU 才快）

```bash
cd Vedio
bash setup_env.sh          # Windows: setup_env.bat
python -m video_describer --input /path/to/video.mp4
# 输出：video_intro/<视频名>_介绍.txt
```

### 2. 声音模块

```bash
cd Sounds
bash setup_env.bat         # Windows: setup_env.bat
python -m sounds_recorder            # 采集 + 转写，追加写 sounds_res.txt
```

### 3. 问答 + Web 控制台

```bash
cd Text
pip install -r requirements.txt
cp config.example.yaml config.yaml   # 填入你的 API Key
python -m text_agent "昨天下午有人进过客厅吗？"

# 网页版（零依赖，只要 Node 18+）
cd Text/web2
node server.js            # http://127.0.0.1:8793
```

首次启动会自动创建管理员，**密码随机生成并在控制台打印一次**（也可用 `TA_ADMIN_USER` / `TA_ADMIN_PASS` 环境变量预设）。

### 4. 视频直问服务（有 GPU 的机器上）

```bash
cd Vedio
python tools/video_ask_service.py --port 8791 --model /path/to/Qwen3-VL-8B-Instruct --preload
```

Web 控制台会自动探测 `127.0.0.1:8791` 或局域网 GPU 机器，不用手填地址。

## 目录结构

```
.
├─ Vedio/
│  ├─ video_describer/      视频理解流水线（抽帧、描述、合成、翻译）
│  ├─ tools/                video_ask_service.py（视觉问答 HTTP 服务）、switch_vlm.sh
│  ├─ video_intro/          输出：每个视频一份分段画面描述
│  └─ config.yaml           模型与参数
├─ Sounds/
│  ├─ sounds_recorder/      采集 + VAD + ASR 流水线
│  ├─ tools/                自检、回环测试、麦克风测试
│  └─ sounds_res.txt        输出：声音记录
├─ Text/
│  ├─ text_agent/           命令行问答 agent（读两份文本 + 工具调用）
│  ├─ web/                  第一版 Web UI（简单问答页）
│  └─ web2/                 现在的主力控制台（Node，无外部依赖）
│     ├─ server.js          静态资源 + API + 账号 + 定时任务 + 视频 AI 代理
│     ├─ platform.js        跨系统适配（路径 / GPU 本地或 SSH / 视频 AI 探测 / 磁盘信息）
│     ├─ app.js, index.html, style.css, login.*
│     ├─ deploy/            systemd 单元模板
│     └─ README-PORTABLE.md 搬机器说明
└─ config.example.yaml      配置模板（复制成 config.yaml 后填 Key）
```

## 环境要求

| 模块 | 依赖 |
|---|---|
| Vedio | Python 3.10+、torch（CUDA 可选）、transformers、Pillow、ffmpeg |
| Sounds | Python 3.10+、torch、faster-whisper / whisper、sounddevice、ffmpeg |
| Text (agent) | Python 3.10+、requests、pyyaml |
| Text (web2) | Node.js 12+（建议 18+），**无需 npm install** |
| GPU | 视觉问答建议 ≥8GB 显存（已在 Tesla P4 8GB 上跑 Qwen3-VL-8B） |

## 隐私与安全

- 所有模型本地推理，录像/录音/文本都在你自己的机器上
- Web 端密码用 PBKDF2-SHA256 加盐存储，仓库里不含任何真实凭据（`config.yaml` 中的 Key 需自填）
- 录像（`media/`）、处理产物（`processed/`）、账号数据（`*.json`）都不进版本库，见 `.gitignore`

## License

MIT
