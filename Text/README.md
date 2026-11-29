# Text —— 视频 / 声音记录的问答站（网页版）

把另外两个程序的输出当成知识库，用 agent 回答问题：

```
Vedio  → Vedio/video_intro/<视频>_介绍.txt   按时间段逐条的画面描述
Sounds → Sounds/sounds_res.txt               [时间] 语音转写 / 环境音
                     ↓
        Text/web（本项目）→ 网页里提问 → 带时间戳的回答
```

## 启动

```bat
cd C:\Users\hugoy\Desktop\AI_House_Camera\Text\web
启动.bat
```

会自动打开 <http://127.0.0.1:8790>。

- 左侧：数据概览 + 视频列表（点开看每段）+ 声音记录
- 右侧：对话，回答里的 [起-止秒] 和声音时间戳都能直接对回左侧数据
- 右上「模型设置」：填自己的 API 地址 / Key / 模型，或直接选预设

## 支持哪些模型

设置里选预设即可自动填地址和模型名：

| 预设 | 地址 | 默认模型 |
|---|---|---|
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` |
| Moonshot（Kimi） | `https://api.moonshot.cn/v1` | `moonshot-v1-8k` |
| OpenAI | `https://api.openai.com/v1` | `gpt-4o-mini` |
| 智谱 GLM | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash` |
| 通义千问 | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` |
| 本地 Ollama | `http://127.0.0.1:11434/v1` | `qwen2.5:7b` |
| 自定义 | 自己填 | 自己填 |

只要是 OpenAI 兼容的 `/chat/completions` 接口都能用。密钥只存在浏览器 localStorage，
请求经本地 `server.js` 转发（绕开跨域），不经过任何第三方中转。

> 本地小模型对 function calling 支持参差，建议 ≥7B 且确认支持工具调用；
> 不支持工具调用的模型会退化成"直接回答"，容易编，不推荐。

## 它能回答什么问题

| 问题 | 走的能力 |
|---|---|
| 视频里那个人在做什么？ | `read_video` 读整份报告 |
| 用户视频2 第 3~5 秒画面里有什么？ | `video_timeline` 按秒取片段 |
| 声音记录里有没有提到 GPT-SoVITS？ | `search` 关键词检索 |
| 9 点 01 到 03 分在讲什么？ | `sound_between` 时间范围 |
| 这些数据覆盖了什么、质量如何？ | `list_sources` + 多轮检索 |

回答会带依据，例如：

```
用户视频2 共 2 段画面：
- [0-3s] 户外餐桌上几个人在吃饭，一人用筷子夹菜品尝…
- [3-4.3s] 主人物专注地用筷子夹食物；背景是户外烧烤场景…
```

## 它是怎么工作的

不是把全部文本硬塞给模型，而是给它 5 个工具，让它自己查：

| 工具 | 作用 |
|---|---|
| `list_sources` | 有哪些报告、多少段、声音时间范围 |
| `search(keyword, source)` | 关键词检索，source 可选 video / sound / all |
| `video_timeline(video, start, end)` | 取某视频某秒数区间 |
| `read_video(name)` | 读某份视频报告全文（名字可模糊匹配） |
| `sound_between(from_ts, to_ts)` | 按时间范围取声音记录 |

对话里的蓝色小条就是它实际调过的工具，可以看到它查了哪一份数据。

## 数据从哪来

`server.js` 里的 `SOURCES`：

```js
const SOURCES = {
  video: [path.join(ROOT, 'Vedio', 'video_intro', '*.txt')],
  sound: [path.join(ROOT, 'Sounds', 'sounds_res.txt')]
};
```

`ROOT` 是 `AI_House_Camera`。要加别的目录，改这里或把文件放进上面两个目录，
然后点左上角 ↻ 重新读取。

支持两种视频报告格式：

- 新的分段格式 `[0s-3s]描述`
- 旧的「概览 + 时间线」格式 `[00:05] 画面：描述`

## 让语言 AI 直接去问视频模型（ask_video）

文本报告是"别人看过的记录"，有些细节它没写。所以 agent 还接了一个 `ask_video` 工具：

**当语言 AI 从报告里推断出答案落在某个视频的某一段，就带着时间段直接去问视频模型（Qwen2.5-VL），让它亲眼看那几帧。**

```
用户提问
   ↓
语言 AI 先查文本（read_video / search / video_timeline）
   ↓ 发现文本里没有（例如"上衣什么颜色"报告没写）
ask_video(video="用户视频2", start=0, end=3, question="主人物上衣什么颜色？")
   ↓ HTTP
GPU 机器上的视频问答服务 → 抽 6 帧 → Qwen2.5-VL 看图 → 回答
   ↓
语言 AI 带着 [0s-3s] 依据把答案写回去
```

实际跑出来是这样（工具链是真实调用记录）：

```
🔧 read_video(name="用户视频2")
🔧 ask_video(video="用户视频2", question="画面中主人物穿的上衣是什么颜色？", start=0, end=4.3)
```

### 视频问答服务

跑在有 GPU 的那台机器上，复用 Vedio 里的 `VideoVLM`。已注册成 systemd 服务（开机自启、崩溃自动重启）：

```bash
sudo systemctl status video-ask      # 看状态
sudo systemctl restart video-ask     # 重启
journalctl -u video-ask -f           # 看日志
```

单元文件 `/etc/systemd/system/video-ask.service`，实际命令：

```bash
.venv/bin/python tools/video_ask_service.py \
  --port 8791 \
  --model /media/dell/Data21/models/Qwen2.5-VL-7B-Instruct \
  --preload
```

| 接口 | 说明 |
|---|---|
| `GET /health` | 模型是否已加载、显存、可查视频数 |
| `GET /videos` | 列出可查询的视频 |
| `POST /ask` | `{video, start, end, question, frames?, retry?}` → `{answer, seconds}` |

可以用环境变量调：

| 变量 | 默认 | 作用 |
|---|---|---|
| `VASK_MODEL` | `Qwen/Qwen2.5-VL-3B-Instruct` | 模型名或本地目录（`--model` 优先） |
| `VASK_FRAMES` | `4` | 每次送进模型的帧数 |
| `VASK_MAX_PIXELS` | `196608` | 单帧像素预算，越大越清楚越吃显存 |
| `VLM_4BIT` | `1` | 设 `0` 用 fp16（3B 可以，7B 会 OOM） |

### 用哪个模型：3B / 7B / Qwen3-8B

**8G 的 P4 上，7B 基本是交互速度的上限。** 实测三种：

| | Qwen2.5-VL-3B | **Qwen2.5-VL-7B**（当前默认） | Qwen3-VL-8B |
|---|---|---|---|
| venv | Vedio venv | Vedio venv | 独立 `venvs/qwen3vl` |
| 显存 | 3.7 G | 7.5 G（余 0.06 G） | 6.6 G（余 0.94 G） |
| 加载 | ~31 s | ~31–49 s | **~23 s** |
| 单次提问 | ~45 s | **~18–21 s** | 39–54 s |
| "餐盒里是什么肉" | "白色的肉，无法确定" | **"鸡肉"** ✓ | "切块的肉，无法确定" |
| 整体场景描述 | 笼统 | 准确 | **最细：白色泡沫餐盒、切好的鸡肉、烤鱼、蔬菜、饮料、简易灶台** |

三者**都答不出**"筷子夹起来的是什么食物"。

切换脚本（改 systemd 单元并重启）：

```bash
bash /media/dell/Data21/AI_House_Camera/Vedio/tools/switch_vlm.sh 7b
# 可选：3b / 7b / qwen3
```

Qwen3-VL 需要 transformers ≥ 4.57，而 Vedio 的 venv 钉在 4.51.3，所以单独建了
`/media/dell/Data21/venvs/qwen3vl`（`--system-site-packages` 复用系统 torch 2.5.1+cu121，
只把 transformers 用系统的 5.14.1 + 升级 Pillow 12）。
服务里按 `config.json` 的 `model_type` 自动选加载器：`qwen3_vl` 走内置的 `Qwen3VLM`，其余走 Vedio 的 `VideoVLM`。

模型体积：3B ≈ 7 G；7B 5 个分片 19.4 G；Qwen3-8B 4 个分片 17.6 G。
都从 ModelScope 拉（实测 18–24 MB/s），存 `/media/dell/Data21/models/`。

> 能耗比结论：B 数不是越大越好。7B 又快又果断，Qwen3-8B 描述更细但慢一倍、且更爱说"无法确定"。
> 想再往上（26B/32B）只能把大部分层放 CPU 内存（主机 94 G 够），代价是每次提问 5–10 分钟。
> 3B 的 fp16 在 P4 上会 OOM（`Tried to allocate 310 MiB`），7B/8B 必须 4bit。


Text 的 `server.js` 只做转发，避免浏览器跨域：

```
浏览器 → /api/video_ask（本机 Node）→ http://192.168.122.1:8791/ask（GPU 机器）
```

视频 AI 地址可用环境变量覆盖：`VIDEO_AI_URL=http://其他地址:8791 node server.js 8790`。

### 它会说"看不出来"

这是特性不是 bug。实测：问 `12.mp4` 里"人穿什么衣服"，它答「画面里看不出来」——
因为那是个 4K 的白色建筑空镜，确实没有人。宁可不答，也不要编。

重试默认**关闭**：早期版本会在答不出时自动再细看一遍（窗口收窄 60% + 像素翻倍），
但实测一次都没救回来，反而让失败场景从 45 秒变成 150 秒。需要时显式传 `"retry": true`。

已知限制（换了 7B 之后仍然存在）：

- **"筷子夹起来的是什么食物"这类问题答不出**。同一个视频，7B 能答出"白色餐盒里是鸡肉"，
  但对"筷子夹的是什么"6 种问法、两个时间窗都返回"看不出来"。我把抽出来的帧导出来看过，
  画面上确实能看出是白切鸡的带皮鸡块——是模型的细粒度能力边界，不是链路问题。
- 3B 对细节更弱（"白色的肉，具体哪种无法确定"）。

结论：粗粒度问题（几个人、在吃什么、室内室外、有没有文字、什么肉）比较可靠；
"手里夹着的那一小块具体是什么"这种，目前答不出来，宁可让它说"看不出来"也不要编。

## 目录

```
Text/
├── config.yaml         命令行版用的配置（网页版不需要）
├── requirements.txt    命令行版依赖
├── run.bat             ← 命令行版（保留，便于脚本化）
├── text_agent/         命令行版实现
└── web/                ← 网页版（主要入口）
    ├── index.html
    ├── style.css
    ├── app.js          数据检索 + 工具循环 + 对话
    ├── server.js       静态服务 + /api/data + /api/chat + /api/video_ask 代理
    ├── ui-test.js      无头浏览器自测（截图到 ../shots）
    ├── ui-test-videoask.js  ask_video 链路专项测试
    └── 启动.bat
```

命令行版仍在（`run.bat "问题"`），适合批处理或调试；日常用网页版即可。
配置项（数据路径、默认模型、系统提示词）见 `config.yaml`。
