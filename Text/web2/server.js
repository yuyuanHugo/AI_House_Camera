// Text Web —— 视频报告 + 声音转写的问答站
// 服务：静态页面、数据接口（读本地文件）、/api/chat 代理（避免浏览器跨域）
// 用法：node server.js  →  http://127.0.0.1:8793

const http = require('http');
const https = require('https');
const fs = require('fs');
const path = require('path');
const { URL } = require('url');
const { spawn } = require('child_process');
const P = require('./platform');   // 跨系统/跨架构自适应层

const WEB_DIR = P.WEB_DIR;
const ROOT = P.ROOT;               // AI_House_Camera
const PORT = Number(process.env.TA_PORT || process.argv[2]) || 8793;
const BIND_HOST = process.env.TA_HOST || '0.0.0.0';   // 手机/局域网访问；只想本机可设 TA_HOST=127.0.0.1

const SOURCES = {
  video: [path.join(ROOT, 'Vedio', 'video_intro', '*.txt')],
  sound: [path.join(ROOT, 'Sounds', 'sounds_res.txt')]
};

// ---------------- 账号与会话 ----------------
const crypto = require('crypto');

const USERS_FILE = path.join(WEB_DIR, 'users.json');
const SESS_FILE = path.join(WEB_DIR, 'sessions.json');
const COOKIE_NAME = 'ta_sess';
const DAY_MS = 24 * 3600 * 1000;
const SESSION_SHORT = 1 * DAY_MS;    // 默认：24 小时
const SESSION_LONG = 14 * DAY_MS;    // 勾选「14 天内无需登录」
const PBKDF2_ITERS = 120000;

function hashPassword(password, salt) {
  const s = salt || crypto.randomBytes(16).toString('hex');
  const dk = crypto.pbkdf2Sync(String(password), s, PBKDF2_ITERS, 32, 'sha256').toString('hex');
  return { algo: 'pbkdf2-sha256', iterations: PBKDF2_ITERS, salt: s, hash: dk };
}

function verifyPassword(password, rec) {
  try {
    const iters = Number(rec.iterations) || PBKDF2_ITERS;
    const dk = crypto.pbkdf2Sync(String(password), String(rec.salt), iters, 32, 'sha256').toString('hex');
    const a = Buffer.from(dk, 'hex');
    const b = Buffer.from(String(rec.hash), 'hex');
    return a.length === b.length && crypto.timingSafeEqual(a, b);
  } catch (e) {
    return false;
  }
}

function loadUsers() {
  const arr = readJsonFile(USERS_FILE, []);
  return Array.isArray(arr) ? arr : [];
}
function saveUsers(users) {
  writeJsonFile(USERS_FILE, users);
}

function ensureAdmin() {
  const users = loadUsers();
  if (!users.length) {
    // 首次启动：随机生成管理员密码，只在控制台打印一次（代码里不放任何口令）
    const name = process.env.TA_ADMIN_USER || 'admin';
    const pass = process.env.TA_ADMIN_PASS || crypto.randomBytes(9).toString('base64url');
    const rec = hashPassword(pass);
    users.push({
      username: name,
      ...rec,
      isAdmin: true,
      createdAt: new Date().toISOString()
    });
    saveUsers(users);
    console.log('');
    console.log('  ==========================================');
    console.log('   已创建初始管理员（只显示这一次，请保存好）');
    console.log('     用户名: ' + name);
    console.log('     密码  : ' + pass);
    console.log('   想自定义：启动前设置 TA_ADMIN_USER / TA_ADMIN_PASS');
    console.log('  ==========================================');
    console.log('');
  }
}

function parseCookies(req) {
  const out = {};
  const raw = req.headers.cookie || '';
  raw.split(';').forEach((part) => {
    const i = part.indexOf('=');
    if (i > 0) out[part.slice(0, i).trim()] = decodeURIComponent(part.slice(i + 1).trim());
  });
  return out;
}

function setSessionCookie(res, token, maxAge) {
  const parts = [COOKIE_NAME + '=' + token, 'Path=/', 'HttpOnly', 'SameSite=Lax', 'Max-Age=' + Math.floor(maxAge / 1000)];
  res.setHeader('Set-Cookie', parts.join('; '));
}

function clearSessionCookie(res) {
  res.setHeader('Set-Cookie', COOKIE_NAME + '=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0');
}

function loadSessions() {
  const obj = readJsonFile(SESS_FILE, {});
  const now = Date.now();
  let changed = false;
  Object.keys(obj).forEach((k) => {
    if (!obj[k] || !obj[k].expires || obj[k].expires < now) { delete obj[k]; changed = true; }
  });
  if (changed) writeJsonFile(SESS_FILE, obj);
  return obj;
}

function newSession(username, remember) {
  const token = crypto.randomBytes(24).toString('hex');
  const maxAge = remember ? SESSION_LONG : SESSION_SHORT;
  const all = loadSessions();
  all[token] = { username: username, expires: Date.now() + maxAge, remember: !!remember };
  writeJsonFile(SESS_FILE, all);
  return { token, maxAge };
}

function dropSession(req) {
  const tok = parseCookies(req)[COOKIE_NAME];
  if (!tok) return;
  const all = loadSessions();
  if (all[tok]) {
    delete all[tok];
    writeJsonFile(SESS_FILE, all);
  }
}

// 改名后把旧用户名下的会话迁到新用户名，避免已登录用户被踢下线
function migrateSessions(oldName, newName) {
  const all = loadSessions();
  let changed = false;
  Object.keys(all).forEach((k) => {
    if (all[k] && all[k].username === oldName) { all[k].username = newName; changed = true; }
  });
  if (changed) writeJsonFile(SESS_FILE, all);
}

// 改密码 / 删号后作废旧会话（保留当前请求自己的会话，免得管理员自己掉线）
function killSessions(username, exceptToken) {
  const all = loadSessions();
  let changed = false;
  Object.keys(all).forEach((k) => {
    if (k === exceptToken) return;
    if (all[k] && all[k].username === username) { delete all[k]; changed = true; }
  });
  if (changed) writeJsonFile(SESS_FILE, all);
}

function sessionUser(req) {
  const tok = parseCookies(req)[COOKIE_NAME];
  if (!tok) return null;
  const all = loadSessions();
  const rec = all[tok];
  if (!rec || rec.expires < Date.now()) return null;
  const users = loadUsers();
  const u = users.filter((x) => x.username === rec.username)[0];
  if (!u) return null;
  return {
    username: u.username,
    isAdmin: !!u.isAdmin,
    expires: rec.expires,
    remember: !!rec.remember
  };
}

function userRows() {
  return loadUsers().map((u) => ({
    username: u.username,
    isAdmin: !!u.isAdmin,
    createdAt: u.createdAt || null,
    hash: (u.algo || 'pbkdf2-sha256') + '$' + (u.iterations || PBKDF2_ITERS) + '$' + u.salt + '$' + u.hash
  }));
}

function validName(name) {
  return /^[A-Za-z0-9_\u4e00-\u9fa5.-]{2,32}$/.test(String(name || ''));
}

// ---------------- 监控台：设置 / 媒体 / 任务 ----------------
const SETTINGS_FILE = path.join(WEB_DIR, 'settings.json');
const TASKS_FILE = path.join(WEB_DIR, 'tasks.json');
const DEFAULT_SETTINGS = {
  mediaDir: 'media',
  segSec: 3,
  keepDays: 30,
  keepRaw: true,
  audio: true,
  autoAnalyze: false,
  diskWarn: 10,
  cleanup: 'oldest',
  theme: 'light',
  lang: 'zh',
  startView: 'chat',
  sendKey: 'enter',
  displayName: '',
  role: 'admin',
  // AI 配置存在服务端，换机器 / 换浏览器都不用重填
  ai: {
    preset: 'custom',
    base: '',
    key: '',
    model: '',
    temperature: 0.3,
    maxRounds: 6
  },
  cookieNoticeEnabled: true,
  cookieNoticeText: '本系统是去中心化部署，所有数据都保存在你访问的这台机器上，不存在第三方服务器。' +
    '为了记住登录状态，浏览器会保存一个本地凭证（Cookie）与少量界面偏好（本地存储），不用于广告、不做跨站追踪、不外传。' +
    '凭证只在「保持登录」期间有效：默认 24 小时，勾选长期登录则 14 天，退出登录或清除浏览器数据即失效。' +
    '继续使用表示你同意这些本地存储；点击「拒绝」将离开本页面。该提示在你确认后 7 天内不再出现。'
};
const VIDEO_EXT = new Set(['.mp4', '.mkv', '.mov', '.avi', '.webm', '.flv', '.m4v']);

function readJsonFile(file, def) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch (e) { return def; }
}
function writeJsonFile(file, obj) {
  fs.writeFileSync(file, JSON.stringify(obj, null, 2), 'utf8');
}
function currentSettings() {
  return Object.assign({}, DEFAULT_SETTINGS, readJsonFile(SETTINGS_FILE, {}));
}
function mediaDir() {
  const s = currentSettings();
  // 设置里可能留着别的系统写下的绝对路径（C:\... 或 /home/...），
  // 这里做容错：绝对路径失效时退回 web2/media
  return P.resolveUserPath(s.mediaDir, 'media');
}
function listVideos() {
  const dir = mediaDir();
  let names = [];
  try { names = fs.readdirSync(dir); } catch (e) { return { dir: dir, videos: [] }; }
  let manifest = {};
  try {
    manifest = JSON.parse(fs.readFileSync(path.join(dir, '.posters', 'manifest.json'), 'utf8')) || {};
  } catch (e) {}
  const videos = names
    .filter((n) => VIDEO_EXT.has(path.extname(n).toLowerCase()))
    .map((n) => {
      const full = path.join(dir, n);
      let st = null;
      try { st = fs.statSync(full); } catch (e) {}
      if (!st || !st.isFile()) return null;
      const posterFile = path.join(dir, '.posters', n + '.jpg');
      const hasPoster = fs.existsSync(posterFile);
      const dur = typeof manifest[n] === 'number' ? manifest[n] : null;
      return {
        name: n,
        bytes: st.size,
        mb: Math.round(st.size / 1048576 * 10) / 10,
        mtime: st.mtime.toISOString(),
        duration: dur,
        poster: hasPoster ? ('/api/poster?f=' + encodeURIComponent(n)) : null,
        url: '/api/stream?f=' + encodeURIComponent(n)
      };
    })
    .filter(Boolean)
    .sort((a, b) => (a.mtime < b.mtime ? 1 : -1));
  return { dir: dir, videos: videos };
}
function posterPath(name) {
  const base = mediaDir();
  const target = path.resolve(base, '.posters', path.basename(String(name || '')) + '.jpg');
  if (!target.startsWith(base)) return null;
  return fs.existsSync(target) ? target : null;
}
function safeMediaPath(name) {
  const base = mediaDir();
  const target = path.resolve(base, path.basename(String(name || '')));
  if (!target.startsWith(base)) return null;
  if (!VIDEO_EXT.has(path.extname(target).toLowerCase())) return null;
  return target;
}
function dirStats(dir) {
  let bytes = 0, count = 0;
  try {
    fs.readdirSync(dir).forEach((n) => {
      if (!VIDEO_EXT.has(path.extname(n).toLowerCase())) return;
      try { const st = fs.statSync(path.join(dir, n)); if (st.isFile()) { bytes += st.size; count++; } } catch (e) {}
    });
  } catch (e) {}
  return { bytes: bytes, count: count };
}
function diskInfo(dir) {
  const r = P.diskSpaceSync(dir);
  if (r) return r;
  return { totalGB: 0, freeGB: 0, usedPct: 0, error: '当前系统读不到磁盘信息' };
}

// ---------------- 调度器 ----------------
// GPU 侧目录：整包在 GPU 机器上时走本地，否则走 ssh/scp（由 platform.js 自动判定）
const GPU_HOST = P.GPU_HOST;
const GPU_LOCAL = P.GPU_LOCAL;
const GPU_VEDIO = P.GPU_DIRS.vedio;
const GPU_INBOX = P.GPU_DIRS.inbox;
const GPU_PROCESSED = P.GPU_DIRS.processed;
const GPU_ANALYZE = process.env.ANALYZE_SH || (GPU_LOCAL ? '/tmp/gpu_analyze.sh' : '/tmp/gpu_analyze.sh');
const REPORT_DIR = path.join(ROOT, 'Vedio', 'video_intro');
const REPORT_OUT = path.join(WEB_DIR, 'reports');
const PROCESSED_DIR = path.join(WEB_DIR, 'processed');
const runningTasks = new Set();

// 把 GPU 机器上生成的文件（框选图/裁切片段）收进本机 processed/ 目录
async function fetchArtifact(remotePath, fileName) {
  try {
    fs.mkdirSync(PROCESSED_DIR, { recursive: true });
    const safe = path.basename(String(fileName || path.basename(String(remotePath || ''))));
    if (!safe) return { ok: false, error: '产物文件名为空' };
    const rel = String(remotePath || '').startsWith(GPU_PROCESSED)
      ? path.basename(String(remotePath))
      : safe;
    const local = path.join(PROCESSED_DIR, safe);

    if (GPU_LOCAL) {
      const src = path.join(GPU_PROCESSED, rel);
      if (!fs.existsSync(src)) return { ok: false, error: '产物不存在：' + src };
      fs.copyFileSync(src, local);
      return { ok: true, local: local };
    }

    const r = await sh('scp', ['-o', 'BatchMode=yes', GPU_HOST + ':' + GPU_PROCESSED + '/' + rel, local], 180000);
    if (r.code !== 0 || !fs.existsSync(local)) {
      return { ok: false, error: '回传失败：' + (r.err || '').slice(0, 120) };
    }
    return { ok: true, local: local };
  } catch (e) {
    return { ok: false, error: e.message };
  }
}

function sh(cmd, args, timeoutMs) {
  return new Promise((resolve) => {
    let out = '', err = '';
    let p;
    try {
      p = spawn(cmd, args, { timeout: timeoutMs || 15 * 60 * 1000 });
    } catch (e) {
      return resolve({ code: -1, out: '', err: String(e) });
    }
    p.stdout.on('data', (d) => (out += d.toString()));
    p.stderr.on('data', (d) => (err += d.toString()));
    p.on('error', (e) => resolve({ code: -1, out, err: err + String(e) }));
    p.on('close', (code) => resolve({ code, out, err }));
  });
}

function stemOf(name) { return name.replace(/\.[^.]+$/, ''); }

// 1) 清理过期录像
async function actionCleanup(task, s) {
  const dir = mediaDir();
  const keepDays = Number(task.keepDays || s.keepDays || 30);
  const cutoff = Date.now() - keepDays * 86400000;
  let removed = 0, freed = 0, kept = 0;
  let names = [];
  try { names = fs.readdirSync(dir); } catch (e) { return { ok: false, text: '读不到录像目录：' + e.message }; }
  for (const n of names) {
    if (!VIDEO_EXT.has(path.extname(n).toLowerCase())) continue;
    const full = path.join(dir, n);
    let st;
    try { st = fs.statSync(full); } catch (e) { continue; }
    if (st.mtime.getTime() < cutoff) {
      try { fs.unlinkSync(full); removed++; freed += st.size; } catch (e) {}
      const pf = path.join(dir, '.posters', n + '.jpg');
      try { fs.unlinkSync(pf); } catch (e) {}
    } else kept++;
  }
  const mb = Math.round(freed / 1048576);
  return { ok: true, text: '删除 ' + removed + ' 个超过 ' + keepDays + ' 天的录像（释放 ' + mb + ' MB），保留 ' + kept + ' 个' };
}

// 2) 汇总当天报告
async function actionReport() {
  let files = [];
  try { files = fs.readdirSync(REPORT_DIR).filter((n) => n.endsWith('.txt')); } catch (e) {}
  const today = new Date();
  const lines = ['# 监控报告汇总 ' + today.toISOString().slice(0, 10), ''];
  let count = 0;
  for (const f of files) {
    const full = path.join(REPORT_DIR, f);
    let st, text;
    try { st = fs.statSync(full); text = fs.readFileSync(full, 'utf8'); } catch (e) { continue; }
    if (st.mtime.toDateString() !== today.toDateString()) continue;
    count++;
    const segs = (text.match(/^\[[^\]]+\]/gm) || []).length;
    lines.push('- **' + f.replace(/_介绍\.txt$/, '') + '** — ' + segs + ' 段，' + Math.round(text.length / 1024 * 10) / 10 + ' KB');
  }
  if (!count) lines.push('（今天没有新的报告）');
  try {
    fs.mkdirSync(REPORT_OUT, { recursive: true });
    fs.writeFileSync(path.join(REPORT_OUT, 'report-' + today.toISOString().slice(0, 10) + '.md'), lines.join('\n'), 'utf8');
  } catch (e) {}
  return { ok: true, text: '汇总了 ' + count + ' 份今日报告' };
}

// 3) 分析新录像（传到 GPU 机器跑 Vedio 流水线，再把报告拉回来）
async function actionAnalyze(task) {
  const dir = mediaDir();
  let names = [];
  try { names = fs.readdirSync(dir).filter((n) => VIDEO_EXT.has(path.extname(n).toLowerCase())); } catch (e) {
    return { ok: false, text: '读不到录像目录：' + e.message };
  }
  if (!names.length) return { ok: true, text: '目录里没有视频' };

  const results = [];
  let doneCount = 0;
  for (const name of names.slice(0, 3)) {
    const reportLocal = path.join(REPORT_DIR, stemOf(name) + '_介绍.txt');
    if (fs.existsSync(reportLocal) && !task.force) {
      results.push(name + '：已有报告，跳过');
      continue;
    }
    const localPath = path.join(dir, name);
    let run;
    if (GPU_LOCAL) {
      // 整包就在 GPU 机器上：本机直接跑分析脚本，不经过 ssh
      run = await sh('bash', [GPU_ANALYZE, localPath], 20 * 60 * 1000);
    } else {
      const up = await sh('scp', ['-o', 'BatchMode=yes', localPath, GPU_HOST + ':' + GPU_INBOX + '/'], 5 * 60 * 1000);
      if (up.code !== 0) { results.push(name + '：上传失败 ' + up.err.slice(0, 80)); continue; }
      const remoteFile = GPU_INBOX + '/' + name;
      run = await sh('ssh', ['-o', 'BatchMode=yes', GPU_HOST,
        'bash ' + GPU_ANALYZE + ' ' + JSON.stringify(remoteFile)], 20 * 60 * 1000);
    }
    if (run.code !== 0) { results.push(name + '：分析失败 ' + (run.err || run.out).slice(-120)); continue; }
    const remoteReport = GPU_VEDIO + '/video_intro/' + stemOf(name) + '_介绍.txt';
    try { fs.mkdirSync(REPORT_DIR, { recursive: true }); } catch (e) {}
    if (GPU_LOCAL) {
      if (!fs.existsSync(remoteReport)) { results.push(name + '：报告没生成'); continue; }
      if (path.resolve(remoteReport) !== path.resolve(reportLocal)) {
        try { fs.copyFileSync(remoteReport, reportLocal); } catch (e) { results.push(name + '：报告复制失败'); continue; }
      }
    } else {
      const back = await sh('scp', ['-o', 'BatchMode=yes',
        GPU_HOST + ':' + remoteReport, reportLocal], 3 * 60 * 1000);
      if (back.code !== 0) { results.push(name + '：报告拉回失败'); continue; }
    }
    doneCount++;
    results.push(name + '：已生成报告');
  }
  return { ok: doneCount > 0 || results.length > 0, text: results.join('；') };
}

async function executeTask(task) {
  const s = currentSettings();
  if (task.action === 'cleanup') return actionCleanup(task, s);
  if (task.action === 'report') return actionReport(task, s);
  if (task.action === 'analyze') return actionAnalyze(task, s);
  return { ok: false, text: '未知动作：' + task.action };
}

async function runTask(id, trigger) {
  const tasks = readJsonFile(TASKS_FILE, []);
  const task = tasks.filter((t) => t.id === id)[0];
  if (!task) return { error: '任务不存在' };
  if (runningTasks.has(id)) return { error: '任务正在执行中' };
  runningTasks.add(id);
  const startedAt = new Date().toISOString();
  let result;
  try {
    result = await executeTask(task);
  } catch (e) {
    result = { ok: false, text: '异常：' + e.message };
  }
  runningTasks.delete(id);

  const latest = readJsonFile(TASKS_FILE, []);
  const t2 = latest.filter((t) => t.id === id)[0];
  if (t2) {
    t2.lastRun = startedAt;
    t2.lastStatus = result.ok ? 'ok' : 'fail';
    t2.lastResult = String(result.text || '').slice(0, 300);
    t2.lastTrigger = trigger || 'manual';
    writeJsonFile(TASKS_FILE, latest);
  }
  console.log('[task] ' + (task.name || id) + ' (' + trigger + ') -> ' + (result.ok ? 'ok' : 'fail') + ': ' + result.text);
  return { ok: result.ok, text: result.text, task: t2 };
}

// 进程启动时刻：用来判断"这一分钟是不是在我们启动之前就开始了"
const BOOT_AT = Date.now();
const TICK_MS = 30000;

function isDue(task, now) {
  const parts = String(task.time || '').split(':');
  const h = Number(parts[0]), m = Number(parts[1]);
  if (!isFinite(h) || !isFinite(m)) return false;
  if (now.getHours() !== h || now.getMinutes() !== m) return false;

  // 重复规则
  const dow = now.getDay(); // 0=周日
  if (task.repeat === 'weekday' && (dow === 0 || dow === 6)) return false;
  if (task.repeat === 'weekly' && dow !== 1) return false;

  // 【关键】只补"未来"，绝不补"过去"：
  // 当前这一分钟必须是在本进程启动之后才开始的，才允许触发；
  // 否则说明这一段调度器没在运行（关机/重启/进程晚起），按"错过就跳过"处理。
  const minuteStart = Math.floor(now.getTime() / 60000) * 60000;
  if (BOOT_AT > minuteStart) return false;

  // 同一天同一时刻只触发一次（去重键持久化在 tasks.json）
  const key = now.toISOString().slice(0, 10) + 'T' + String(task.time);
  if (task.lastFireKey === key) return false;
  return key;
}

// 启动后第一次检查时，把"今天已经过去但没跑"的执行点标成"错过"（只记录，绝不补跑）
function markMissed(now, tasks) {
  const today = now.toISOString().slice(0, 10);
  const dow = now.getDay();
  let changed = false;
  tasks.forEach((t) => {
    if (!t || !t.enabled || !t.id) return;
    const parts = String(t.time || '').split(':');
    const h = Number(parts[0]), m = Number(parts[1]);
    if (!isFinite(h) || !isFinite(m)) return;
    if (t.repeat === 'weekday' && (dow === 0 || dow === 6)) return;
    if (t.repeat === 'weekly' && dow !== 1) return;
    const sched = new Date(now.getTime());
    sched.setHours(h, m, 0, 0);
    const key = today + 'T' + String(t.time);
    if (sched.getTime() <= now.getTime() && t.lastFireKey !== key && t.lastSkipped !== key) {
      t.lastSkipped = key;
      changed = true;
    }
  });
  return changed;
}

function schedulerTick() {
  let now;
  try { now = new Date(); } catch (e) { return; }
  let tasks;
  try { tasks = readJsonFile(TASKS_FILE, []); } catch (e) { return; }
  if (!Array.isArray(tasks)) return;

  const fired = [];
  tasks.forEach((t) => {
    if (!t || !t.enabled || !t.id) return;
    if (runningTasks.has(t.id)) return;                 // 别把正在跑的任务再塞一次
    const key = isDue(t, now);
    if (!key) return;
    t.lastFireKey = key;
    fired.push(t.id);
  });

  if (fired.length) {
    try { writeJsonFile(TASKS_FILE, tasks); } catch (e) {}
    fired.forEach((id) => {
      try { runTask(id, 'schedule'); } catch (e) { console.error('[scheduler] runTask 异常:', e.message); }
    });
  }
}

// 每 30 秒检查；启动时先把"今天已错过的点"标记出来
setTimeout(function () {
  try {
    const t0 = readJsonFile(TASKS_FILE, []);
    if (Array.isArray(t0) && markMissed(new Date(), t0)) {
      writeJsonFile(TASKS_FILE, t0);
      console.log('  已标记启动前错过的执行点（不补跑）');
    }
  } catch (e) { console.error('[scheduler] markMissed 异常:', e.message); }

  schedulerTick();
  setInterval(function () {
    try { schedulerTick(); } catch (e) { console.error('[scheduler] tick 异常:', e.message); }
  }, TICK_MS);
  console.log('  调度器已启动（每 ' + (TICK_MS / 1000) + ' 秒检查一次；错过的时间点不补跑）');
}, 5000);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon'
};

// ---------------- 数据解析 ----------------
const RE_SEG = /^\[(\d+(?:\.\d+)?)s\s*-\s*(\d+(?:\.\d+)?)s\]\s*(.*)$/;
const RE_CLASSIC = /^\[(\d{1,2}:\d{2})(?:\s*-\s*(\d{1,2}:\d{2}))?\]\s*(?:画面|语音)：(.*)$/;
const RE_SOUND = /^\[(\d{4}-\d{2}-\d{2}_\d{2}:\d{2}:\d{2})\]\s*(.*)$/;
const END_MARKS = ['视频结束'];

function mmss(v) {
  const p = String(v).split(':').map(Number);
  return p.length === 2 ? p[0] * 60 + p[1] : 0;
}

function expand(pattern) {
  const dir = path.dirname(pattern);
  const base = path.basename(pattern);
  if (!base.includes('*')) return fs.existsSync(pattern) ? [pattern] : [];
  let names;
  try { names = fs.readdirSync(dir); } catch (e) { return []; }
  const re = new RegExp('^' + base.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*') + '$', 'i');
  return names.filter((n) => re.test(n)).map((n) => path.join(dir, n)).filter((p) => {
    try { return fs.statSync(p).isFile(); } catch (e) { return false; }
  });
}

function loadCorpus() {
  const videos = [];
  const segments = [];
  const sounds = [];
  const files = [];

  for (const pattern of SOURCES.video) {
    for (const file of expand(pattern).sort()) {
      let text;
      try { text = fs.readFileSync(file, 'utf8'); } catch (e) { continue; }
      const lines = text.split(/\r?\n/).map((l) => l.trim());
      let name = path.basename(file, path.extname(file)).replace(/_介绍$/, '');
      for (const ln of lines) {
        if (ln.endsWith('报告') && !ln.startsWith('[')) {
          name = ln.slice(0, -2).trim() || name;
          break;
        }
      }
      let count = 0;
      for (const ln of lines) {
        if (!ln || END_MARKS.some((m) => ln.endsWith(m))) continue;
        let m = ln.match(RE_SEG);
        if (m) {
          const start = Number(m[1]);
          const end = Number(m[2]);
          const body = m[3].trim();
          if (body) { segments.push({ video: name, start, end, text: body, file }); count++; }
          continue;
        }
        m = ln.match(RE_CLASSIC);
        if (m) {
          const start = mmss(m[1]);
          const end = m[2] ? mmss(m[2]) : start;
          const body = m[3].trim();
          if (body) { segments.push({ video: name, start, end, text: body, file }); count++; }
        }
      }
      if (!videos.find((v) => v.name === name)) {
        videos.push({ name, file, segments: count, modified: fs.statSync(file).mtime.toISOString().slice(0, 16).replace('T', ' ') });
        files.push(file);
      }
    }
  }

  for (const pattern of SOURCES.sound) {
    for (const file of expand(pattern)) {
      let text;
      try { text = fs.readFileSync(file, 'utf8'); } catch (e) { continue; }
      for (const ln of text.split(/\r?\n/)) {
        const m = ln.trim().match(RE_SOUND);
        if (!m) continue;
        const body = m[2].trim();
        if (body) sounds.push({ ts: m[1], text: body, event: body.startsWith('[环境音]') });
      }
      files.push(file);
    }
  }

  segments.sort((a, b) => (a.video === b.video ? a.start - b.start : a.video.localeCompare(b.video)));
  sounds.sort((a, b) => a.ts.localeCompare(b.ts));

  return {
    videos,
    segments,
    sounds,
    stats: {
      videos: videos.length,
      segments: segments.length,
      sounds: sounds.length,
      speech: sounds.filter((s) => !s.event).length,
      events: sounds.filter((s) => s.event).length,
      soundFrom: sounds.length ? sounds[0].ts : null,
      soundTo: sounds.length ? sounds[sounds.length - 1].ts : null
    },
    files
  };
}

// ---------------- 代理 ----------------
function proxyChat(payload) {
  return new Promise((resolve) => {
    // 优先用服务端存好的 AI 配置；浏览器传上来的只作为兜底（老版本兼容）
    const ai = (currentSettings().ai || {});
    let base = String(ai.base || payload.base || '').trim().replace(/\/+$/, '');
    if (!base) return resolve({ error: 'API 地址为空' });
    if (!/^https?:\/\//i.test(base)) base = 'https://' + base;

    const bodyObj = Object.assign({}, payload.body || {});
    if (!bodyObj.model && ai.model) bodyObj.model = ai.model;
    if (bodyObj.temperature == null && ai.temperature != null) bodyObj.temperature = ai.temperature;
    const body = JSON.stringify(bodyObj);
    let url;
    try { url = new URL(base + '/chat/completions'); } catch (e) { return resolve({ error: 'API 地址不合法：' + e.message }); }

    const lib = url.protocol === 'http:' ? http : https;
    const apiKey = ai.key || payload.key || '';
    const req = lib.request({
      hostname: url.hostname,
      port: url.port || (url.protocol === 'http:' ? 80 : 443),
      path: url.pathname + url.search,
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Content-Length': Buffer.byteLength(body),
        Authorization: 'Bearer ' + apiKey,
        'User-Agent': 'TextAgent/1.0'
      },
      timeout: 90000
    }, (resp) => {
      let text = '';
      resp.setEncoding('utf8');
      resp.on('data', (c) => (text += c));
      resp.on('end', () => {
        let parsed = null;
        try { parsed = JSON.parse(text); } catch (e) {}
        if (resp.statusCode !== 200) {
          const msg = (parsed && parsed.error && (parsed.error.message || parsed.error)) || text.slice(0, 300) || ('HTTP ' + resp.statusCode);
          return resolve({ error: String(msg), status: resp.statusCode });
        }
        const choice = parsed && parsed.choices && parsed.choices[0];
        if (!choice) return resolve({ error: '返回格式不认识：' + text.slice(0, 200) });
        resolve({ message: choice.message, finish_reason: choice.finish_reason || null });
      });
    });
    req.on('timeout', () => req.destroy(new Error('超时')));
    req.on('error', (e) => resolve({ error: '连接失败：' + e.message }));
    req.write(body);
    req.end();
  });
}

// ---------------- 视频 AI 代理 ----------------
// 视频 AI（视觉模型）跑在有 GPU 的那台机器上；这里只做转发，避免浏览器跨域。
// 地址由 platform.js 自动探测：本机 8791 → 局域网 GPU；
// 也可用环境变量 VIDEO_AI_URL 或设置里的「视频 AI 地址」覆盖。
function videoAIBase() { return P.getVideoAIUrl(); }

function callVideoAI(route, payload, method) {
  return new Promise((resolve) => {
    let url;
    try { url = new URL(videoAIBase() + route); }
    catch (e) { return resolve({ error: '视频 AI 地址不合法：' + e.message }); }

    const lib = url.protocol === 'http:' ? http : https;
    const body = payload ? JSON.stringify(payload) : null;
    const headers = {};
    if (body) {
      headers['Content-Type'] = 'application/json; charset=utf-8';
      headers['Content-Length'] = Buffer.byteLength(body);
    }
    const req = lib.request({
      hostname: url.hostname,
      port: url.port || (url.protocol === 'http:' ? 80 : 443),
      path: url.pathname + url.search,
      method: method || (body ? 'POST' : 'GET'),
      headers: headers,
      timeout: 300000,          // 首次调用要等模型加载进显存，给足 5 分钟
    }, (resp) => {
      let text = '';
      resp.setEncoding('utf8');
      resp.on('data', (c) => (text += c));
      resp.on('end', () => {
        let parsed = null;
        try { parsed = JSON.parse(text); } catch (e) {}
        if (resp.statusCode !== 200) {
          const msg = (parsed && parsed.error) || text.slice(0, 300) || ('HTTP ' + resp.statusCode);
          return resolve({ error: String(msg), status: resp.statusCode, available: parsed && parsed.available });
        }
        if (!parsed) return resolve({ error: '视频 AI 返回的不是 JSON：' + text.slice(0, 200) });
        resolve(parsed);
      });
    });
    req.on('timeout', () => req.destroy(new Error('视频 AI 超时')));
    req.on('error', (e) => resolve({ error: '连不上视频 AI（' + videoAIBase() + '）：' + e.message }));
    if (body) req.write(body);
    req.end();
  });
}

// ---------------- HTTP ----------------
function sendJson(res, code, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8', 'Content-Length': Buffer.byteLength(body) });
  res.end(body);
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    let data = '';
    req.on('data', (c) => { data += c; if (data.length > 8 * 1024 * 1024) { reject(new Error('body too large')); req.destroy(); } });
    req.on('end', () => resolve(data));
    req.on('error', reject);
  });
}

const server = http.createServer(async (req, res) => {
  const u = new URL(req.url, 'http://127.0.0.1');
  const pathname = decodeURIComponent(u.pathname);

  // ---------- 登录门禁（必须在所有路由之前）----------
  const me = sessionUser(req);
  const PUBLIC_API = new Set(['/api/login', '/api/logout', '/api/cookie-notice']);
  const PUBLIC_FILES = new Set(['/login.html', '/login.css', '/login.js', '/favicon.ico']);
  if (!me && !PUBLIC_API.has(pathname) && !PUBLIC_FILES.has(pathname)) {
    if (pathname.startsWith('/api/')) return sendJson(res, 401, { error: '未登录' });
    res.writeHead(302, { Location: '/login.html' });
    return res.end();
  }

  // ---------- 监控台接口 ----------
  if (pathname === '/api/account') {
    const s = currentSettings();
    return sendJson(res, 200, {
      user: P.userName(),
      host: P.hostName(),
      platform: P.platformLabel(),
      node: process.version,
      gpu: P.GPU_LOCAL ? '本机直连' : ('远程 ' + P.GPU_HOST),
      videoAI: videoAIBase(),
      displayName: s.displayName || P.userName(),
      role: s.role,
      mediaDir: mediaDir(),
      videos: listVideos().videos.length
    });
  }

  // ---------- 平台自检（登入后可看）----------
  if (pathname === '/api/platform') {
    return sendJson(res, 200, {
      platform: P.platformLabel(),
      arch: process.arch,
      node: process.version,
      webDir: P.WEB_DIR,
      root: P.ROOT,
      gpuLocal: P.GPU_LOCAL,
      gpuHost: P.GPU_HOST,
      gpuDirs: P.GPU_DIRS,
      videoAI: videoAIBase(),
      videoAICandidates: P.VIDEO_AI_CANDIDATES,
      mediaDir: mediaDir(),
      processedDir: PROCESSED_DIR,
      reportDir: REPORT_DIR,
      bind: BIND_HOST + ':' + PORT,
      lan: P.lanIPs(),
      disk: diskInfo(mediaDir())
    });
  }

  // ---------- Cookie 条款（公开，登录页也要能读到）----------
  if (pathname === '/api/cookie-notice') {
    const s = currentSettings();
    return sendJson(res, 200, {
      enabled: s.cookieNoticeEnabled !== false,
      title: '本地存储与 Cookie 说明',
      text: String(s.cookieNoticeText || ''),
      ackDays: 7
    });
  }

  if (pathname === '/api/settings' && req.method === 'GET') {
    const s = currentSettings();
    if (!me.isAdmin) {
      // 普通用户看不到 Key，只告诉他"服务器上已经存了"
      const ai = Object.assign({}, s.ai || {});
      ai.keySet = !!(s.ai && s.ai.key);
      ai.key = '';
      s.ai = ai;
    }
    return sendJson(res, 200, { settings: s, mediaDir: mediaDir() });
  }
  if (pathname === '/api/settings' && req.method === 'POST') {
    try {
      const body = JSON.parse((await readBody(req)) || '{}');
      const cur = currentSettings();
      const merged = Object.assign({}, cur, body || {});
      // 合并 ai 子对象，避免整块被覆盖掉字段
      if (body && body.ai) merged.ai = Object.assign({}, cur.ai || {}, body.ai);
      // Cookie 条款与 AI 配置只有管理员能改
      if (!me.isAdmin) {
        merged.cookieNoticeEnabled = cur.cookieNoticeEnabled;
        merged.cookieNoticeText = cur.cookieNoticeText;
        merged.ai = cur.ai;
      }
      writeJsonFile(SETTINGS_FILE, merged);
      return sendJson(res, 200, { ok: true, settings: merged, mediaDir: mediaDir() });
    } catch (e) {
      return sendJson(res, 400, { error: e.message });
    }
  }

  // 只读 AI 配置（管理员拿到完整 Key，其他用户拿掩码）
  if (pathname === '/api/ai' && req.method === 'GET') {
    const ai = Object.assign({}, currentSettings().ai || {});
    const hasKey = !!ai.key;
    if (!me.isAdmin) ai.key = '';
    ai.keySet = hasKey;
    return sendJson(res, 200, { ai: ai, isAdmin: !!me.isAdmin });
  }

  if (pathname === '/api/videos') {
    const info = listVideos();
    return sendJson(res, 200, {
      dir: info.dir,
      count: info.videos.length,
      videos: info.videos,
      stats: dirStats(info.dir),
      disk: diskInfo(info.dir)
    });
  }

  if (pathname === '/api/poster') {
    const full = posterPath(u.searchParams.get('f'));
    if (!full) { res.writeHead(404); return res.end('no poster'); }
    const st = fs.statSync(full);
    res.writeHead(200, { 'Content-Type': 'image/jpeg', 'Content-Length': st.size, 'Cache-Control': 'max-age=60' });
    return fs.createReadStream(full).pipe(res);
  }

  if (pathname === '/api/stream') {
    const full = safeMediaPath(u.searchParams.get('f'));
    if (!full || !fs.existsSync(full)) { res.writeHead(404); return res.end('not found'); }
    const st = fs.statSync(full);
    const total = st.size;
    const ext = path.extname(full).toLowerCase();
    const types = { '.mp4': 'video/mp4', '.webm': 'video/webm', '.mkv': 'video/x-matroska',
      '.mov': 'video/quicktime', '.avi': 'video/x-msvideo', '.m4v': 'video/mp4', '.flv': 'video/x-flv' };
    const type = types[ext] || MIME[ext] || 'application/octet-stream';
    const range = req.headers.range;
    if (range) {
      const m = /bytes=(\d*)-(\d*)/.exec(range) || [];
      let start = m[1] ? parseInt(m[1], 10) : 0;
      let end = m[2] ? parseInt(m[2], 10) : total - 1;
      if (isNaN(start) || start < 0) start = 0;
      if (isNaN(end) || end >= total) end = total - 1;
      if (start > end) {
        res.writeHead(416, { 'Content-Range': 'bytes */' + total });
        return res.end();
      }
      res.writeHead(206, {
        'Content-Range': 'bytes ' + start + '-' + end + '/' + total,
        'Accept-Ranges': 'bytes',
        'Content-Length': end - start + 1,
        'Content-Type': type
      });
      return fs.createReadStream(full, { start: start, end: end }).pipe(res);
    }
    res.writeHead(200, { 'Content-Length': total, 'Content-Type': type, 'Accept-Ranges': 'bytes' });
    return fs.createReadStream(full).pipe(res);
  }

  if (pathname === '/api/disk') {
    const info = listVideos();
    const st = dirStats(info.dir);
    const d = diskInfo(info.dir);
    return sendJson(res, 200, {
      mediaBytes: st.bytes,
      mediaGB: Math.round(st.bytes / 1073741824 * 100) / 100,
      mediaCount: st.count,
      dir: info.dir,
      disk: d
    });
  }

  if (pathname === '/api/tasks' && req.method === 'GET') {
    return sendJson(res, 200, { tasks: readJsonFile(TASKS_FILE, []), running: Array.from(runningTasks) });
  }
  if (pathname === '/api/tasks/run' && req.method === 'POST') {
    try {
      const body = JSON.parse((await readBody(req)) || '{}');
      if (!body.id) return sendJson(res, 400, { error: '缺少任务 id' });
      // 先返回，后台跑（analyze 可能要几分钟）
      runTask(body.id, 'manual');
      return sendJson(res, 202, { ok: true, started: body.id });
    } catch (e) {
      return sendJson(res, 400, { error: e.message });
    }
  }
  if (pathname === '/api/tasks' && req.method === 'POST') {
    try {
      const body = JSON.parse((await readBody(req)) || '{}');
      const tasks = Array.isArray(body.tasks) ? body.tasks : [];
      writeJsonFile(TASKS_FILE, tasks);
      return sendJson(res, 200, { ok: true, tasks: tasks });
    } catch (e) {
      return sendJson(res, 400, { error: e.message });
    }
  }

  if (pathname === '/api/reveal' && req.method === 'POST') {
    try {
      const dir = mediaDir();
      const ok = P.revealInFileManager(dir);
      return sendJson(res, ok ? 200 : 500, ok
        ? { ok: true, dir: dir }
        : { error: '这台机器没有可用的文件管理器（无桌面环境）', dir: dir });
    } catch (e) {
      return sendJson(res, 500, { error: e.message });
    }
  }

  // ---------- 视频模型：显存策略 ----------
  if (pathname === '/api/vask/health') {
    const out = await callVideoAI('/health', null, 'GET');
    return sendJson(res, out.error ? 502 : 200, out);
  }
  if (pathname === '/api/vask/config' && req.method === 'GET') {
    const out = await callVideoAI('/config', null, 'GET');
    return sendJson(res, out.error ? 502 : 200, out);
  }
  if (pathname === '/api/vask/config' && req.method === 'POST') {
    try {
      const body = JSON.parse((await readBody(req)) || '{}');
      const out = await callVideoAI('/config', body, 'POST');
      return sendJson(res, out.error ? 502 : 200, out);
    } catch (e) {
      return sendJson(res, 400, { error: e.message });
    }
  }

  // ---------- 定位框选 ----------
  if (pathname === '/api/locate' && req.method === 'POST') {
    let body;
    try { body = JSON.parse((await readBody(req)) || '{}'); } catch (e) { return sendJson(res, 400, { ok: 0, error: e.message }); }
    const out = await callVideoAI('/locate', body, 'POST');
    if (out.error || out.ok !== 1) {
      return sendJson(res, 200, { ok: 0, error: out.error || '定位失败' });
    }
    const local = await fetchArtifact(out.path, out.file);
    if (!local.ok) return sendJson(res, 200, { ok: 0, error: local.error });
    return sendJson(res, 200, {
      ok: 1, kind: 'image', file: out.file,
      url: '/api/processed/file?f=' + encodeURIComponent(out.file),
      object: out.object, video: out.video, start: out.start,
      count: out.count || 1,
      objects: out.objects || [],
      color: out.color, label: out.label, bbox_px: out.bbox_px,
      seconds: out.seconds
    });
  }

  // ---------- 截取片段 ----------
  if (pathname === '/api/clip' && req.method === 'POST') {
    let body;
    try { body = JSON.parse((await readBody(req)) || '{}'); } catch (e) { return sendJson(res, 400, { ok: 0, error: e.message }); }
    const out = await callVideoAI('/clip', body, 'POST');
    if (out.error || out.ok !== 1) {
      return sendJson(res, 200, { ok: 0, error: out.error || '裁切失败' });
    }
    const local = await fetchArtifact(out.path, out.file);
    if (!local.ok) return sendJson(res, 200, { ok: 0, error: local.error });
    return sendJson(res, 200, {
      ok: 1, kind: 'video', file: out.file,
      url: '/api/processed/file?f=' + encodeURIComponent(out.file),
      video: out.video, start: out.start, end: out.end,
      cropped: out.cropped, mb: out.mb, seconds: out.seconds
    });
  }

  // ---------- 处理后的图片/视频 ----------
  if (pathname === '/api/processed') {
    let files = [];
    try { files = fs.readdirSync(PROCESSED_DIR); } catch (e) {}
    const items = files
      .filter((n) => /\.(png|jpe?g|webp|mp4|webm|mov)$/i.test(n))
      .map((n) => {
        let st = null;
        try { st = fs.statSync(path.join(PROCESSED_DIR, n)); } catch (e) {}
        if (!st) return null;
        return {
          file: n,
          kind: /\.(mp4|webm|mov)$/i.test(n) ? 'video' : 'image',
          kb: Math.round(st.size / 1024),
          mtime: st.mtime.toISOString(),
          url: '/api/processed/file?f=' + encodeURIComponent(n)
        };
      })
      .filter(Boolean)
      .sort((a, b) => (a.mtime < b.mtime ? 1 : -1));
    return sendJson(res, 200, { count: items.length, items: items, dir: PROCESSED_DIR });
  }
  if (pathname === '/api/processed/file') {
    const name = path.basename(String(u.searchParams.get('f') || ''));
    const full = path.join(PROCESSED_DIR, name);
    if (!full.startsWith(PROCESSED_DIR) || !fs.existsSync(full)) { res.writeHead(404); return res.end('not found'); }
    const st = fs.statSync(full);
    const ext = path.extname(name).toLowerCase();
    const types = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp',
      '.mp4': 'video/mp4', '.webm': 'video/webm', '.mov': 'video/quicktime' };
    res.writeHead(200, {
      'Content-Type': types[ext] || 'application/octet-stream',
      'Content-Length': st.size,
      'Cache-Control': 'max-age=30'
    });
    return fs.createReadStream(full).pipe(res);
  }

// ---------------- 认证路由 ----------------
  if (pathname === '/api/login' && req.method === 'POST') {
    let body;
    try { body = JSON.parse((await readBody(req)) || '{}'); } catch (e) { return sendJson(res, 400, { error: '请求格式错误' }); }
    const name = String(body.username || '').trim();
    const pass = String(body.password || '');
    const remember = !!body.remember;
    if (!name || !pass) return sendJson(res, 400, { error: '用户名和密码都不能为空' });
    const users = loadUsers();
    const u = users.filter((x) => x.username === name)[0];
    if (!u || !verifyPassword(pass, u)) {
      return sendJson(res, 401, { error: '用户名或密码不正确' });
    }
    const s = newSession(u.username, remember);
    setSessionCookie(res, s.token, s.maxAge);
    console.log('[auth] 登录成功：' + u.username + (remember ? '（14 天）' : '（24 小时）'));
    return sendJson(res, 200, {
      ok: 1,
      user: { username: u.username, isAdmin: !!u.isAdmin },
      expiresInSeconds: Math.floor(s.maxAge / 1000)
    });
  }

  if (pathname === '/api/logout' && req.method === 'POST') {
    dropSession(req);
    clearSessionCookie(res);
    return sendJson(res, 200, { ok: 1 });
  }

  if (pathname === '/api/me') {
    const u = sessionUser(req);
    if (!u) return sendJson(res, 401, { error: '未登录' });
    return sendJson(res, 200, { ok: 1, user: u });
  }

  // ---------- 用户管理（仅管理员）----------
  if (pathname.startsWith('/api/users')) {
    if (!me || !me.isAdmin) return sendJson(res, 403, { error: '需要管理员权限' });
  }
  if (pathname === '/api/users' && req.method === 'GET') {
    return sendJson(res, 200, { users: userRows() });
  }

  if (pathname === '/api/users' && req.method === 'POST') {
    let body;
    try { body = JSON.parse((await readBody(req)) || '{}'); } catch (e) { return sendJson(res, 400, { error: '请求格式错误' }); }
    const name = String(body.username || '').trim();
    const pass = String(body.password || '');
    if (!validName(name)) return sendJson(res, 400, { error: '用户名 2-32 位，只能用字母数字下划线点横线或中文' });
    if (pass.length < 8) return sendJson(res, 400, { error: '密码至少 8 位' });
    const users = loadUsers();
    if (users.some((x) => x.username === name)) return sendJson(res, 400, { error: '用户名已存在' });
    const rec = hashPassword(pass);
    users.push({ username: name, ...rec, isAdmin: !!body.isAdmin, createdAt: new Date().toISOString() });
    saveUsers(users);
    console.log('[auth] 新增用户：' + name + (body.isAdmin ? '（管理员）' : ''));
    return sendJson(res, 200, { ok: 1, users: userRows() });
  }

  if (pathname.startsWith('/api/users/') && (req.method === 'PATCH' || req.method === 'DELETE')) {
    const target = decodeURIComponent(pathname.slice('/api/users/'.length));
    let body = {};
    if (req.method === 'PATCH') {
      try { body = JSON.parse((await readBody(req)) || '{}'); } catch (e) { return sendJson(res, 400, { error: '请求格式错误' }); }
    }
    const users = loadUsers();
    const idx = users.findIndex((x) => x.username === target);
    if (idx < 0) return sendJson(res, 404, { error: '用户不存在' });
    const me = sessionUser(req);

    if (req.method === 'DELETE') {
      if (users[idx].username === me.username) return sendJson(res, 400, { error: '不能删除当前登录的账号' });
      const admins = users.filter((x) => x.isAdmin);
      if (users[idx].isAdmin && admins.length <= 1) return sendJson(res, 400, { error: '至少要保留一个管理员' });
      users.splice(idx, 1);
      saveUsers(users);
      killSessions(target, null);
      console.log('[auth] 删除用户：' + target);
      return sendJson(res, 200, { ok: 1, users: userRows() });
    }

    // PATCH：改名 / 改密码 / 管理员
    let renamedTo = null;
    let passChanged = false;
    if (body.username != null && String(body.username).trim() !== target) {
      const newName = String(body.username).trim();
      if (!validName(newName)) return sendJson(res, 400, { error: '新用户名不合法' });
      if (users.some((x) => x.username === newName)) return sendJson(res, 400, { error: '用户名已存在' });
      users[idx].username = newName;
      renamedTo = newName;
    }
    if (body.password) {
      if (String(body.password).length < 8) return sendJson(res, 400, { error: '密码至少 8 位' });
      const rec = hashPassword(String(body.password));
      users[idx].algo = rec.algo;
      users[idx].iterations = rec.iterations;
      users[idx].salt = rec.salt;
      users[idx].hash = rec.hash;
      passChanged = true;
    }
    if (typeof body.isAdmin === 'boolean') {
      const admins = users.filter((x) => x.isAdmin);
      if (!body.isAdmin && users[idx].isAdmin && admins.length <= 1) {
        return sendJson(res, 400, { error: '至少要保留一个管理员' });
      }
      users[idx].isAdmin = body.isAdmin;
    }
    saveUsers(users);
    if (renamedTo) migrateSessions(target, renamedTo);
    if (passChanged) {
      // 旧密码的会话作废；管理员自己改自己的密码时保留当前会话
      const cur = parseCookies(req)[COOKIE_NAME];
      killSessions(renamedTo || target, me && me.username === target ? cur : null);
    }
    console.log('[auth] 更新用户：' + target + (renamedTo ? ' → ' + renamedTo : '') + (passChanged ? '（改密码）' : ''));
    return sendJson(res, 200, { ok: 1, users: userRows() });
  }

  if (pathname === '/api/data') {
    try { return sendJson(res, 200, loadCorpus()); }
    catch (e) { return sendJson(res, 500, { error: '读取数据失败：' + e.message }); }
  }

  if (pathname === '/api/chat' && req.method === 'POST') {
    try {
      const payload = JSON.parse((await readBody(req)) || '{}');
      const out = await proxyChat(payload);
      return sendJson(res, out.error ? 502 : 200, out);
    } catch (e) {
      return sendJson(res, 400, { error: '请求解析失败：' + e.message });
    }
  }

  if (pathname === '/api/video_ai/health') {
    const out = await callVideoAI('/health', null, 'GET');
    return sendJson(res, out.error ? 502 : 200, out);
  }

  if (pathname === '/api/video_ask' && req.method === 'POST') {
    try {
      const payload = JSON.parse((await readBody(req)) || '{}');
      const out = await callVideoAI('/ask', payload, 'POST');
      return sendJson(res, out.error ? 502 : 200, out);
    } catch (e) {
      return sendJson(res, 400, { error: '请求解析失败：' + e.message });
    }
  }

  if (pathname === '/favicon.ico') { res.writeHead(204); return res.end(); }

  let file = pathname === '/' ? '/index.html' : pathname;
  const full = path.join(WEB_DIR, file);
  if (!full.startsWith(WEB_DIR)) { res.writeHead(403); return res.end('forbidden'); }

  fs.readFile(full, (err, data) => {
    if (err) {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      return res.end('404 ' + file);
    }
    const ext = path.extname(full).toLowerCase();
    const headers = { 'Content-Type': MIME[ext] || 'application/octet-stream' };
    if (['.html', '.js', '.css'].includes(ext)) headers['Cache-Control'] = 'no-store';
    res.writeHead(200, headers);
    res.end(data);
  });
});

try { ensureAdmin(); } catch (e) { console.error('初始化管理员失败:', e.message); }

server.listen(PORT, BIND_HOST, () => {
  console.log('Text Agent Web 已启动  [' + P.platformLabel() + ' · Node ' + process.version + ']');
  console.log('  监听: ' + BIND_HOST + ':' + PORT);
  console.log('  本机: http://127.0.0.1:' + PORT);
  P.lanIPs().forEach((n) => console.log('  局域网: http://' + n.ip + ':' + PORT + '  (' + n.name + ')'));
  console.log('  数据根目录: ' + ROOT);
  console.log('  录像目录: ' + mediaDir());
  console.log('  GPU 侧: ' + (P.GPU_LOCAL ? '本机直连 ' + P.GPU_ROOT : 'SSH ' + P.GPU_HOST + ' ' + P.GPU_ROOT));
  const va = P.getVideoAIUrl();
  console.log('  视频 AI: ' + va);
  P.initVideoAI().then((hit) => {
    if (hit) console.log('  视频 AI 探测: ' + hit + ' 可用');
    else console.log('  视频 AI 探测: 暂时连不上（不影响页面，调用时会再试）');
  });
});
