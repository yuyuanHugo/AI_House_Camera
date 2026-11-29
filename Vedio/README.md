# Vedio —— 视频介绍生成（本地 AI，完全离线）

把一个视频丢进来，输出一份中文介绍：**画面描述 + 动作细节 + 时间线**，有语音的话还会转写。

```
python -m video_describer "C:\Users\me\Desktop\10*.mp4"
```

## 快速开始

```bat
:: 第一次：建环境、装依赖、下模型（约 2.2 GB，走镜像会快很多）
set HF_ENDPOINT=https://hf-mirror.com
setup_env.bat

:: 之后：把视频拖到 run.bat 上，或者命令行
run.bat "C:\Users\me\Desktop" --prefix 10
run.bat "C:\Users\me\Desktop\10*.mp4"
run.bat demo.mp4 --interval 1.5 --no-speech
```

## 输入怎么写

| 写法 | 含义 |
|---|---|
| `demo.mp4` | 单个文件 |
| `C:\Users\me\Desktop` | 目录里所有视频 |
| `C:\Users\me\Desktop` `--prefix 10` | 只处理文件名以 `10` 开头的 |
| `C:\Users\me\Desktop\10*.mp4` | 通配符（`*` `?` 都行） |
| 目录 + `--recursive` | 递归子目录 |

## 常用参数

| 参数 | 作用 |
|---|---|
| `--interval 1.5` | 抽帧间隔（秒）。短视频会自动加密，不用手调 |
| `--max-frames 60` | 关键帧上限 |
| `--no-clip` | 关掉整段视频识别（X-CLIP），只保留逐帧描述 |
| `--clip-model xxx` | 换整段识别模型 |
| `--style segments` | 按时间段逐条描述（默认） |
| `--no-speech` | 不转写语音 |
| `--no-translate` | 保留英文，不翻中文 |
| `-o 输出.txt` | 指定输出文件 |
| `--vision-model microsoft/git-base` | 换描述模型（更保守，只说静态内容） |

输出默认写到 `video_intro/<视频名>_介绍.txt`。

## 模型（都会自动下载到缓存目录）

| 用途 | 模型 | 大小 |
|---|---|---|
| **整段视频识别** | `microsoft/xclip-base-patch32`（X-CLIP 零样本视频分类） | 750 MB |
| 画面描述 | `Salesforce/blip-image-captioning-base` | 944 MB |
| 动作问答 | `dandelin/vilt-b32-finetuned-vqa` | 449 MB |
| 英译中 | `Helsinki-NLP/opus-mt-en-zh` | 298 MB |
| 语音转写 | `Systran/faster-whisper-base` | 145 MB |

缓存目录不再写死 `D:\hf_cache`：`netenv.cache_root()` 会挑剩余空间最大的数据盘，
没有就放到 `%LOCALAPPDATA%\video_describer\hf_cache`。下载优先用系统 `curl`（比
`requests` 快一个数量级），主站不通自动换 `hf-mirror.com`。

想换模型：改 `config.yaml`，或命令行 `--vision-model` / `-m`（whisper）/ `--vqa-model`。

## 服务器上跑（GPU，推荐）

项目在服务器上的位置：`/media/dell/Data21/AI_House_Camera/Vedio`（R730xd，Tesla P4 8G）。

```bash
cd /media/dell/Data21/AI_House_Camera/Vedio
./setup_env.sh                     # 首次：建 venv（复用系统 torch）+ 装依赖
./run.sh ../samples/1000246563.mp4 # 之后直接用
```

`run.sh` 已经设好 `HF_HOME=/media/dell/Data21/hf_cache`、`PYTHONIOENCODING=utf-8`。
服务器连不上 huggingface.co，模型齐了就用离线模式：

```bash
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
```

实测同一段 5 秒视频：

| 机器 | 设备 | 耗时 |
|---|---|---|
| 服务器 | Tesla P4（CUDA） | 28.8 秒 |
| 本机 VM | CPU | 165.2 秒 |

设备自动选择（`device: auto`），配置文件两边通用；想强制 CPU 就写 `device: cpu`。
模型缓存可以直接从 Windows 拷（局域网 58 MB/s，3.2 GB 约 1 分钟），比在服务器重下快得多。


### 整段视频理解（Qwen2.5-VL，生成式）

前面那条线是「逐帧描述 + 候选句打分」，这一段是**多模态大模型自己写**：

```bash
./run.sh ../samples/1000246563.mp4 --vlm-only --vlm --vlm-4bit
```

输出会在【概览】最前面多一行「整体描述」，例如：

```
整体描述：1. 画面里有一个年轻人，穿着白色衬衫和蓝色夹克。 2. 他的右手抬起，似乎在比出一个手势。
          3. 环境看起来像是一个办公室或教室，背景中有窗户、办公桌和椅子。
```

参数（`config.yaml` 的 `vlm:`）：

| 键 | 默认 | 说明 |
|---|---|---|
| `num_frames` | 8 | 送进模型的帧数，多了更连贯也更吃显存 |
| `max_pixels` | 409600 | 单帧像素上限（640×640） |
| `load_4bit` | false | 8 GB 显存必须开，用 nf4 量化 |
| `prompt` | 见配置 | 问法直接决定它有没有注意到手势，可以随便改 |

显存：3B fp16 约 7.5 GB，Tesla P4 只有 8 GB，所以**必须 `--vlm-4bit`**（量化后约 2 GB）。
`--vlm` 与逐帧模式同时用时，会自动释放 BLIP/ViLT/X-CLIP 的显存再加载 VLM。

依赖：`transformers>=4.49`、`accelerate`、`bitsandbytes`（4bit 用）。


## 输出格式

默认就是「按时间段逐条」的格式（`--style segments`）：

```
1000246563.mp4报告
[0s-3s]一个穿着白色衬衫和蓝色背带裤的男孩站在室内，背景是明亮的窗户和办公桌椅，他先是看向镜头，然后举起右手比出大拇指，接着放下手，最后低下头看向地面。
[3s-5.2s]在第3秒至第5秒之间，主人物站在室内，身穿白色衬衫和蓝色长袖内搭，背景中有一扇窗户，窗外阳光明媚，房间内有办公桌椅和一些文件资料。他先是直视镜头，随后微微低头，似乎在思考或调整自己的姿势，最后又抬头看向镜头。
视频结束
```

- 每段长度由 `--segment-seconds`（默认 3 秒）控制
- 每段让 VLM 单独描述一次，**主人物动作、表情、手部动作、穿着、背景物体、光线、其他人和物**都要写到
- 想要原来的「概览 + 时间线」格式：`--style classic`
- 不开 VLM 时也用同样的分段格式，只是内容来自逐帧描述（更快、更笼统）

## 常驻监视（新视频自动处理）

```bash
./run.sh --watch /media/dell/Data21/AI_House_Camera/inbox --vlm --vlm-4bit
```

- 模型只加载一次，之后每丢一个视频进 inbox 就自动出报告
- 只处理新出现、或还没出过报告的视频
- `--prefix 10` 只认 10 开头，`--recursive` 连子目录，`Ctrl+C` 退出

## 处理流程

```
读取元信息（时长/分辨率/帧率/有无音轨）
  └─ 有音轨 → faster-whisper 转写
整段视频识别（X-CLIP：均匀取 8 帧当一段 clip，和候选句子做图文匹配）
  └─ 得到「整段更像在干什么」的 Top3，写进【整段判断】
抽关键帧（短视频自动缩短间隔；按帧差去重；按 rotate 元数据摆正竖拍画面）
  └─ BLIP 逐帧生成一句英文描述
  └─ ViLT 逐帧问动作：what is the person doing? / how many people?
把「描述 + 动作」拼成完整英文句子 → opus-mt 逐句翻译成中文
合并相似片段（相似度 ≥ 0.45）→ 概览 + 时间线
```

### 两条线各自负责什么

| | 逐帧（BLIP + ViLT） | 整段（X-CLIP） |
|---|---|---|
| 看的东西 | 单张关键帧 | 整段视频的 8 帧序列 |
| 擅长 | 细节：谁、穿什么、在做什么 | 整体动作判断，时序更稳 |
| 输出 | 时间线里每一段的中文描述 | 【整段判断】Top3 + 一句话概括 |

X-CLIP 是**零样本**：不需要训练，靠你给的候选句子打分。想认更多动作，直接往
`config.yaml` 的 `clip.labels` 里加句子即可（英文），中文对照加在
`video_describer/config.py` 的 `LABEL_ZH` 里，没加到的会走机器翻译。

## 本机环境备忘

- 这台机器**没有装 VC++ Redistributable**（也不是管理员，装不了），torch / ctranslate2
  会报 `Could not find module ... .dll`。解决办法已经内置：
  `.venv\Lib\site-packages\_vcruntime\` 放了运行库 DLL，`sitecustomize.py` 在 Python
  启动时把它加进 DLL 搜索路径。换机器/重建 venv 后要把这两样一起带上。
- Python 用 **3.12**（`C:\Users\hugoy\Python312`），3.14 装不了 torch。
- 模型下载走镜像：`set HF_ENDPOINT=https://hf-mirror.com`。

## 已知局限

- BLIP base 很小，会把场景认错（实测把「教室椅子」认成 *dentist chair*），
  但动作类描述通常是对的（*making a peace sign with his hand*）。
- 视频没有真人说话时，语音段为空，属正常。
- 只做「看画面 + 听声音」，不做人脸识别、不认人。
