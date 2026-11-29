# 跨系统搬运说明（Windows ⇄ Linux ⇄ macOS）

这个目录（`Text/web2`）是**自包含**的：代码、账号、设置、定时任务、视频、AI 产物全在文件夹里，
整个 `AI_House_Camera`（或至少 `Text/` + `Sounds/` + `Vedio/video_intro/`）拷到另一台机器就能直接跑，
不需要改代码、不需要重新配账号。

## 当前部署（2026-11-28 起）

| 项目 | 值 |
|---|---|
| 运行机器 | Dell R730xd，Ubuntu 22.04，`dell` |
| 路径 | `/media/dell/Data21/AI_House_Camera/Text/web2` |
| 进程管理 | systemd：`text-web.service`（`systemctl status/restart text-web`，已 enable 开机自启） |
| 访问 | http://192.168.122.1:8793 （libvirt 网段）、http://192.168.100.200:8793 （局域网） |
| Node | v12.22.9（系统自带，代码已兼容 12+） |
| GPU 侧 | 本机直连（`GPU_LOCAL=1` 自动判定），视频 AI `127.0.0.1:8791` |
| 防火墙 | ufw 已放行 8793/tcp（192.168.122.0/24 与 192.168.100.0/24） |

> 虚拟机（Windows）上那份已停用并移除了开机自启；文件都还在，需要时按下面「搬回 Windows」恢复。

## 一、目录怎么摆

服务端按相对位置找东西，只认下面这套结构（父目录名可以不一样）：

```
AI_House_Camera/
├─ Text/web2/          ← 网页服务（server.js、platform.js、users.json…）
├─ Sounds/sounds_res.txt
└─ Vedio/video_intro/*.txt
```

`Text/web2/media/`（录像）、`Text/web2/processed/`（AI 产物）、`Text/web2/reports/` 都在包内。

## 二、Windows 启动

- 双击 `启动.bat`，或
- `wscript start-monitor.vbs`（无窗口），或
- `node server.js`

## 三、Linux / macOS 启动

```bash
cd Text/web2
chmod +x start-server.sh
./start-server.sh          # 默认 8793
./start-server.sh 9000     # 换端口
```

开机自启（systemd，用户级也行，系统级示例）：

```bash
sudo cp deploy/text-web.service /etc/systemd/system/
sudo sed -i "s#/media/dell/Data21/AI_House_Camera/Text/web2#$(pwd)#" /etc/systemd/system/text-web.service
sudo systemctl daemon-reload
sudo systemctl enable --now text-web
journalctl -u text-web -f
```

## 四、服务端自动做的适配

| 项目 | Windows | Linux / macOS |
|---|---|---|
| 监听地址 | `0.0.0.0:8793`（手机可访问） | 同 |
| 磁盘信息 | `fs.statfs` → PowerShell 回退 | `fs.statfs` → `df -k` 回退 |
| 「打开目录」 | `explorer.exe` | `xdg-open` / `open` |
| GPU 产物回收 | `scp`（若 GPU 在别的机器） | 检测到本机有 `processed/`、`inbox/` → **本地复制** |
| 定时分析任务 | `scp` + `ssh bash /tmp/gpu_analyze.sh` | 本机 `bash /tmp/gpu_analyze.sh` |
| 视频 AI 地址 | 依次探测 `127.0.0.1:8791` → `192.168.122.1:8791` | 同 |
| 系统账户 / 主机名 | `os.userInfo()` / `os.hostname()` | 同 |
| 录像目录失效 | 设置里若留着 `C:\…` 或 `/home/…` 且不存在，自动退回 `web2/media` | 同 |

## 五、环境变量（都可选）

| 变量 | 默认 | 说明 |
|---|---|---|
| `TA_PORT` | `8793` | 端口 |
| `TA_HOST` | `0.0.0.0` | 想只给本机用就设 `127.0.0.1` |
| `VIDEO_AI_URL` | 自动探测 | 例 `http://127.0.0.1:8791` |
| `GPU_LAN_IP` | `192.168.122.1` | 探测不到本机时的候选 |
| `GPU_LOCAL` | 自动 | `1` 强制本地、`0` 强制走 ssh |
| `GPU_ROOT` | `/media/dell/Data21/AI_House_Camera` | GPU 机器上的包根目录 |
| `VEDIO_HOST` | `dell@192.168.122.1` | ssh 目标（远程模式） |
| `ANALYZE_SH` | `/tmp/gpu_analyze.sh` | 分析脚本路径 |

## 六、数据在哪（搬走这些就不丢）

| 文件/目录 | 内容 |
|---|---|
| `users.json` | 账号 + PBKDF2 哈希（密码不可逆，换机器照样能登） |
| `sessions.json` | 登录会话（换机器后旧 Cookie 失效，需要重登一次） |
| `settings.json` | 全部设置（含 Cookie 条款、录像目录、**AI 的 API 地址 / Key / 模型 / 温度 / 工具轮数**） |
| `tasks.json` | 定时任务与上次执行结果 |
| `media/` | 录像与封面 `.posters/` |
| `processed/` | AI 框选图 / 裁切片段 |
| `reports/` | 汇总报告 |

> AI 配置存在服务端 `settings.json` 的 `ai` 字段，换机器、换浏览器都不用重填；页面输入框只是读写它。
> Key 只有管理员能看（普通用户从 `/api/settings` 拿到的是掩码，改了也会被服务端忽略）；
> `/api/chat` 优先用服务端配置，浏览器传上来的仅作老版本兜底。


## 七、自检

登录后打开：`/api/platform`，会返回当前系统、架构、Node 版本、GPU 模式、视频 AI 地址、
监听地址、各目录真实路径、磁盘余量。

## 八、搬回 Windows（或搬到第三台机器）

1. 停掉 Linux 服务：`sudo systemctl stop text-web && sudo systemctl disable text-web`
2. 把整个 `Text/web2` 目录拷回 Windows（保持 `AI_House_Camera/Text/web2` 结构）：
   ```bash
   scp -r dell@192.168.122.1:/media/dell/Data21/AI_House_Camera/Text/web2 D:\AI_House_Camera\Text\
   ```
3. Windows 上双击 `启动.bat`，或加入开机自启：
   ```powershell
   reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v TextMonitor /t REG_SZ /d "wscript.exe \"C:\路径\start-monitor.vbs\"" /f
   ```
4. 搬运时**以最后运行的那台机器的数据为准**（users/sessions/settings/tasks/media/processed），
   不要两台同时跑同一个 8793，否则会各写各的。

## 九、注意

- **不会**因为启动服务端而加载视觉模型；服务端只在被问到时转发给已有的视频 AI 服务（`8791`）。
  跑定时「分析」任务才会调用 GPU 侧流水线，`/media/dell/...` 机器上已有 `video-ask` 时注意别同时跑多个推理。
- 换系统后 `sessions.json` 里旧会话仍然有效（同一批 token），但浏览器 Cookie 是按「地址」存的，
  换 IP/端口会要求重新登录，这是正常现象。
- Windows 的 `start-monitor.vbs` 现在自己找 node（同目录 node.exe → PATH → 标准安装目录），
  不再写死某台机器的绝对路径；Linux 用 `start-server.sh` 或 systemd。
- Node 版本：代码兼容 Node 12+（老系统直接用自带的 `node`）；有 Node 18+ 时磁盘信息走 `statfs`，
  没有就自动回退到 `df -k`。
- 端口对外：Linux 上记得 `sudo ufw allow from <网段> to any port 8793 proto tcp`，
  Windows 上首次运行会弹防火墙询问，选「专用网络」允许即可。
