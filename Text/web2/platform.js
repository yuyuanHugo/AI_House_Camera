// platform.js —— 跨系统 / 跨架构自适应层
// 目标：整个文件夹在 Windows / Linux / macOS（x64 / arm64）之间来回搬，不改代码就能跑。
// 约定：所有路径都相对本文件推算；允许用环境变量覆盖。
'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');
const http = require('http');
const https = require('https');
const { spawn, execFileSync } = require('child_process');

const IS_WIN = process.platform === 'win32';
const IS_MAC = process.platform === 'darwin';
const IS_LINUX = process.platform === 'linux';

// 目录：__dirname 是 <包>/Text/web2，ROOT 是 <包>
const WEB_DIR = __dirname;
const ROOT = path.resolve(WEB_DIR, '..', '..');

function exists(p) {
  try { return !!p && fs.existsSync(p); } catch (e) { return false; }
}

// 绝对路径失效时（比如从 Windows 搬到 Linux），退回到同名子目录
function resolveUserPath(value, fallbackRel) {
  const fallback = path.resolve(WEB_DIR, fallbackRel);
  const raw = String(value == null ? '' : value).trim();
  if (!raw) return fallback;
  if (!path.isAbsolute(raw)) return path.resolve(WEB_DIR, raw);
  if (exists(raw)) return raw;
  const tail = raw.split(/[\\/]+/).filter(Boolean).pop();
  if (tail) {
    const guess = path.resolve(WEB_DIR, tail);
    if (exists(guess)) return guess;
  }
  return fallback;
}

// ---------------- GPU 机器：本地模式 / SSH 模式 ----------------
// 如果整包就放在有 GPU 的那台机器上（能看到 <包>/processed、<包>/inbox），直接本地读写；
// 否则走 ssh/scp。可用 GPU_LOCAL=1/0 强制。
const GPU_REMOTE_ROOT = (process.env.GPU_ROOT || '/media/dell/Data21/AI_House_Camera').replace(/[\\/]+$/, '');
const GPU_LOCAL_DEFAULT = !IS_WIN &&
  exists(path.join(ROOT, 'processed')) &&
  exists(path.join(ROOT, 'inbox'));
const GPU_LOCAL = process.env.GPU_LOCAL
  ? String(process.env.GPU_LOCAL) === '1'
  : GPU_LOCAL_DEFAULT;

const GPU_HOST = process.env.VEDIO_HOST || 'dell@192.168.122.1';
const GPU_ROOT = GPU_LOCAL ? ROOT : GPU_REMOTE_ROOT;

function joinFor(localMode, base, name) {
  return localMode ? path.join(base, name) : base.replace(/[\\/]+$/, '') + '/' + name;
}
const GPU_DIRS = {
  root: GPU_ROOT,
  inbox: joinFor(GPU_LOCAL, GPU_ROOT, 'inbox'),
  processed: joinFor(GPU_LOCAL, GPU_ROOT, 'processed'),
  vedio: joinFor(GPU_LOCAL, GPU_ROOT, 'Vedio')
};

// ---------------- 视频 AI 服务地址自动探测 ----------------
const VIDEO_AI_CANDIDATES = [
  process.env.VIDEO_AI_URL,
  'http://127.0.0.1:8791',
  'http://' + (process.env.GPU_LAN_IP || '192.168.122.1') + ':8791'
].filter(Boolean).map((s) => s.replace(/\/+$/, ''));

let videoAIUrl = VIDEO_AI_CANDIDATES[0] || 'http://127.0.0.1:8791';

function probeUrl(base, timeoutMs) {
  return new Promise((resolve) => {
    let url;
    try { url = new URL(base + '/health'); } catch (e) { return resolve(false); }
    const lib = url.protocol === 'https:' ? https : http;
    const req = lib.request({
      hostname: url.hostname,
      port: url.port || (url.protocol === 'https:' ? 443 : 80),
      path: url.pathname,
      method: 'GET',
      timeout: timeoutMs || 1500
    }, (res) => { res.resume(); resolve(res.statusCode === 200); });
    req.on('timeout', () => { req.destroy(); resolve(false); });
    req.on('error', () => resolve(false));
    req.end();
  });
}

// 依次探测候选地址，挑第一个能连上的；都不通就留第一个（后面调用会报错提示）
async function initVideoAI() {
  for (const base of VIDEO_AI_CANDIDATES) {
    if (await probeUrl(base)) {
      videoAIUrl = base;
      return base;
    }
  }
  return null;
}

function getVideoAIUrl() { return videoAIUrl; }
function setVideoAIUrl(u) {
  const s = String(u || '').trim().replace(/\/+$/, '');
  if (s) videoAIUrl = s;
}

// ---------------- 打开文件管理器 ----------------
function revealInFileManager(dir) {
  const cmd = IS_WIN ? 'explorer.exe' : (IS_MAC ? 'open' : 'xdg-open');
  try {
    spawn(cmd, [dir], { detached: true, stdio: 'ignore' }).unref();
    return true;
  } catch (e) {
    return false;
  }
}

// ---------------- 磁盘空间（Node 18+ 用 statfs，老版本回退 df / PowerShell）----------------
function diskSpaceSync(dir) {
  const gb = (v) => Math.round(v / 1073741824 * 10) / 10;
  // 1) Node >= 18.15
  if (typeof fs.statfsSync === 'function') {
    try {
      const s = fs.statfsSync(dir);
      const total = s.blocks * s.bsize;
      const free = s.bavail * s.bsize;
      if (total > 0) return { totalGB: gb(total), freeGB: gb(free), usedPct: Math.round((1 - free / total) * 100) };
    } catch (e) {}
  }
  // 2) POSIX：df -k
  if (!IS_WIN) {
    try {
      const out = execFileSync('df', ['-k', dir], { encoding: 'utf8', timeout: 4000 });
      const line = out.trim().split('\n').filter(Boolean).pop() || '';
      const f = line.split(/\s+/);
      const total = Number(f[1]) * 1024;
      const free = Number(f[3]) * 1024;
      if (total > 0) return { totalGB: gb(total), freeGB: gb(free), usedPct: Math.round((1 - free / total) * 100) };
    } catch (e) {}
  } else {
    // 3) Windows：PowerShell 取可用空间
    try {
      const drive = path.parse(path.resolve(dir)).root.replace(/\\$/, '');
      const out = execFileSync('powershell', ['-NoProfile', '-Command',
        '(Get-PSDrive -Name \'' + drive.replace(':', '') + '\').Free'
      ], { encoding: 'utf8', timeout: 6000 });
      const free = Number(String(out).trim());
      if (free > 0) return { totalGB: 0, freeGB: gb(free), usedPct: 0 };
    } catch (e) {}
  }
  return null;
}

// ---------------- 机器信息 ----------------
function userName() {
  try { return os.userInfo().username; } catch (e) {
    return process.env.USER || process.env.USERNAME || 'user';
  }
}
function hostName() {
  try { return os.hostname(); } catch (e) { return process.env.COMPUTERNAME || 'localhost'; }
}
function platformLabel() {
  const p = IS_WIN ? 'Windows' : (IS_MAC ? 'macOS' : 'Linux');
  return p + ' ' + process.arch;
}
function lanIPs() {
  const out = [];
  const ifs = os.networkInterfaces();
  Object.keys(ifs).forEach((name) => {
    (ifs[name] || []).forEach((a) => {
      if (a && a.family === 'IPv4' && !a.internal) out.push({ name: name, ip: a.address });
    });
  });
  return out;
}

module.exports = {
  IS_WIN, IS_MAC, IS_LINUX,
  WEB_DIR, ROOT,
  exists, resolveUserPath,
  GPU_LOCAL, GPU_HOST, GPU_ROOT, GPU_DIRS,
  VIDEO_AI_CANDIDATES, initVideoAI, getVideoAIUrl, setVideoAIUrl, probeUrl,
  revealInFileManager, diskSpaceSync,
  userName, hostName, platformLabel, lanIPs
};
