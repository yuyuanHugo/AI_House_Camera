// Text Web —— 视频报告 + 声音转写的问答站
// 服务：静态页面、数据接口（读本地文件）、/api/chat 代理（避免浏览器跨域）
// 用法：node server.js  →  http://127.0.0.1:8790

const http = require('http');
const https = require('https');
const fs = require('fs');
const path = require('path');
const { URL } = require('url');

const WEB_DIR = __dirname;
const ROOT = path.resolve(WEB_DIR, '..', '..'); // AI_House_Camera
const PORT = Number(process.argv[2]) || 8790;

const SOURCES = {
  video: [path.join(ROOT, 'Vedio', 'video_intro', '*.txt')],
  sound: [path.join(ROOT, 'Sounds', 'sounds_res.txt')]
};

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
    let base = String(payload.base || '').trim().replace(/\/+$/, '');
    if (!base) return resolve({ error: 'API 地址为空' });
    if (!/^https?:\/\//i.test(base)) base = 'https://' + base;

    const body = JSON.stringify(payload.body || {});
    let url;
    try { url = new URL(base + '/chat/completions'); } catch (e) { return resolve({ error: 'API 地址不合法：' + e.message }); }

    const lib = url.protocol === 'http:' ? http : https;
    const req = lib.request({
      hostname: url.hostname,
      port: url.port || (url.protocol === 'http:' ? 80 : 443),
      path: url.pathname + url.search,
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Content-Length': Buffer.byteLength(body),
        Authorization: 'Bearer ' + (payload.key || ''),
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
// 视频 AI（Qwen2.5-VL）跑在有 GPU 的那台机器上；这里只做转发，避免浏览器跨域。
const VIDEO_AI_URL = (process.env.VIDEO_AI_URL || 'http://192.168.122.1:8791').replace(/\/+$/, '');

function callVideoAI(route, payload, method) {
  return new Promise((resolve) => {
    let url;
    try { url = new URL(VIDEO_AI_URL + route); }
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
    req.on('error', (e) => resolve({ error: '连不上视频 AI（' + VIDEO_AI_URL + '）：' + e.message }));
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

server.listen(PORT, '127.0.0.1', () => {
  console.log('Text Agent Web 已启动');
  console.log('  打开: http://127.0.0.1:' + PORT);
  console.log('  数据根目录: ' + ROOT);
});
