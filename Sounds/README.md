# 麦克风实时录音转写工具

打开电脑麦克风持续录音，用**本地 AI** 把语音转成文字，同时识别音乐、喇叭等环境声音，
结果按 `[年-月-日_时:分:秒] 内容` 的格式追加写入 `sounds_res.txt`。

## 功能

| 能力 | 实现 |
|---|---|
| 麦克风录音 | `sounddevice`（PortAudio），16kHz 单声道 |
| 语音转文字 | `faster-whisper`（CTranslate2），支持中文/英文/日文/韩文等 90+ 种语言，可自动检测语种 |
| 语音切分 | Silero VAD（随 faster-whisper 内置，离线可用），避免切断语句 |
| 环境声音识别 | AudioSet AST 模型，识别音乐、喇叭/汽笛、掌声、狗叫、警报等 527 类声音 |
| 结果输出 | `sounds_res.txt`，每行 `[2026-10-25_14:30:05] 内容` |

## 输出示例

```
[2026-10-25_14:30:05] 这是一段中文语音识别测试，今天的天气非常好。
[2026-10-25_14:30:12] [环境音] 音乐(88%), 打击乐(31%)
[2026-10-25_14:30:20] [环境音] 汽车喇叭声(95%)
[2026-10-25_14:30:28] hello, this is an english test  [环境音: 音乐(41%)]
```

## 快速开始

环境与模型**已经装好**，直接双击 `run.bat` 即可开始录音转写：

```bat
run.bat                :: 开始录音转写（Ctrl+C 结束）
```

首次在别的机器上使用时才需要执行：

```bat
setup_env.bat          :: 创建虚拟环境、装依赖、预下载模型
```

或者直接用 Python：

```bat
.venv\Scripts\python.exe -m sounds_recorder
```

启动后会看到：

```
语音识别模型：small
环境声音模型：MIT/ast-finetuned-audioset-10-10-0.4593
正在监听麦克风：麦克风 (适用于数字麦克风的英特尔® 智音技术)
结果写入：J:\AI_House_Camera\Sounds\sounds_res.txt
按 Ctrl+C 结束录制。
```

每识别到一段内容，控制台和 `sounds_res.txt` 会同步追加一行。
`Ctrl+C` 结束录制，剩余音频会在退出前处理完。

## 常用参数

```bat
run.bat --list-devices              :: 查看可用麦克风
run.bat -l zh                      :: 强制中文（不指定则自动检测语种）
run.bat --duration 60              :: 只录 60 秒
run.bat -m medium                  :: 换更准的模型（tiny/base/small/medium/large-v3）
run.bat --device "麦克风"           :: 指定麦克风名称
run.bat --device-index 8           :: 指定麦克风索引
run.bat --no-events                :: 关闭环境声音识别（更快）
run.bat -o D:\result.txt           :: 换输出文件
```

## 结果文件

`sounds_res.txt` 位于 `Sounds\` 目录下，每行格式为 `[年-月-日_时:分:秒] 内容`：

```
[2026-10-25_14:00:32] 这是一段中文语音识别测试,今天的天气非常好。
[2026-10-25_14:00:37] [环境音] 音乐(62%)
[2026-10-25_14:00:53] [环境音] 气喇叭声(32%), 汽车喇叭声(28%)
```

- 纯语音：直接是转写文本
- 语音 + 环境音：文本后追加 `  [环境音: 标签]`
- 纯环境音（音乐、喇叭、警报等）：`[环境音] 标签`

文件是**追加**写入的，多次运行会累积在同一文件里。
想从空文件开始，删掉旧的 `sounds_res.txt` 即可。

## 配置

`config.yaml` 可调整全部参数：

```yaml
asr:
  model: small          # 越大越准也越慢；CPU 建议 small/medium
  compute_type: int8    # CPU 上的最佳平衡点
  language: null        # null = 自动检测语种
  lang_detect_segments: 3   # 多段联合检测语言，减少中英互混误判
  min_rms: 0.003        # 语音能量下限，低于此值不转写（防臆测文本）

vad:
  min_silence_ms: 350   # 停顿 0.35 秒即切句，越小输出越实时
  max_speech_s: 15.0    # 连续语音最长 15 秒强制切段

events:
  enabled: true         # 关闭可减少约 30% 耗时
  threshold: 0.15       # 事件置信度阈值（远场采集偏低，不宜过高）
  min_rms: 0.0015       # 环境音能量下限，麦克风灵敏度低时调小
  window_s: 10.0        # 连续环境音的识别窗口
  repeat_suppress_s: 15.0   # 相同标签不重复输出的时间窗

output:
  path: "sounds_res.txt"

duration: null
silence_timeout: 0.8    # 停顿 0.8 秒即提交结果（实时性关键参数）
```

## 模型选择

| 模型 | 大小 | CPU 速度 | 说明 |
|---|---|---|---|
| tiny | 75MB | 最快 | 仅够测试 |
| base | 145MB | 很快 | 简单场景 |
| **small**（默认） | 480MB | 较快 | 日常使用推荐 |
| medium | 1.5GB | 中等 | 精度明显提升 |
| large-v3 | 3.1GB | 较慢 | 最高精度，多语种最佳 |

环境声音模型 `MIT/ast-finetuned-audioset-10-10-0.4593`（约 350MB）固定不变。

模型缓存在 `D:\hf_cache`，首次运行自动下载，之后离线可用。

## 项目结构

```
Sounds/
├─ config.yaml            配置文件
├─ requirements.txt       依赖列表
├─ run.bat                运行脚本
├─ setup_env.bat          环境安装脚本
├─ sounds_recorder/
│  ├─ __main__.py         命令行入口
│  ├─ config.py           配置定义与命令行覆盖
│  ├─ audio_capture.py    麦克风采集
│  ├─ vad.py              语音活动检测
│  ├─ asr.py              多语言语音识别
│  ├─ events.py           环境声音识别
│  ├─ pipeline.py         流程编排
│  ├─ writer.py           结果写入
│  ├─ model_download.py   模型下载（绕过代理限制）
│  └─ netenv.py           SSL/缓存路径适配
└─ tools/
   ├─ selfcheck.py        离线自检（VAD / 语音 / 环境音 / 输出格式）
   ├─ test_pipeline.py    分段逻辑单元测试
   ├─ loopback_test.py    虚拟声卡端到端测试（需 VB-CABLE）
   └─ real_mic_test.py    扬声器播放 + 真实麦克风采集测试
```

## 验证脚本

```bat
.venv\Scripts\python.exe tools\selfcheck.py       :: 离线自检，四步全通过即正常
.venv\Scripts\python.exe tools\test_pipeline.py   :: 分段逻辑单元测试
.venv\Scripts\python.exe tools\loopback_test.py   :: 端到端（需安装 VB-CABLE）
```

## 常见问题

**识别不出声音？** 先跑 `run.bat --list-devices` 看默认输入设备是不是麦克风；
笔记本可能默认选中了扬声器回放设备，用 `--device-index` 指定真实麦克风。

**速度慢？** 用 `--no-events` 关掉环境声音识别，或把模型换成 `base`。

**下载模型失败？** 本机 `requests` 的 certifi 证书包缺少部分中间证书，
`netenv.py` 会自动把 Windows 系统证书库导出为 PEM 并注入，无需手动配置。

**C 盘空间不足？** `netenv.py` 自动把 pip / HuggingFace / 临时目录指向 D 盘。
