// Text Agent Web 端到端测试 + 截图
const { spawn } = require('child_process');
const fs = require('fs'), path = require('path'), os = require('os'), http = require('http');
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PROFILE = path.join(os.tmpdir(), 'edge-textagent');
const PORT = 9240, APP = 'http://127.0.0.1:8790/';
const KEY = process.argv[2] || '';
const OUT = path.join(__dirname, '..', 'shots');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
function getJson(u) { return new Promise((res, rej) => { const q = http.get(u, (r) => { let t = ''; r.on('data', (c) => t += c); r.on('end', () => { try { res(JSON.parse(t)); } catch (e) { rej(e); } }); }); q.on('error', rej); q.setTimeout(2000, () => q.destroy(new Error('to'))); }); }
let ws, id = 1; const p = new Map(); const errs = [];
function call(m, params) { const i = id++; return new Promise((res, rej) => { p.set(i, { res, rej }); ws.send(JSON.stringify({ id: i, method: m, params: params || {} })); setTimeout(() => { if (p.has(i)) { p.delete(i); rej(new Error('timeout ' + m)); } }, 30000); }); }
async function ev(e) { const r = await call('Runtime.evaluate', { expression: e, returnByValue: true, awaitPromise: true, userGesture: true }); if (r.exceptionDetails) throw new Error('JS: ' + ((r.exceptionDetails.exception || {}).description || r.exceptionDetails.text)); return r.result.value; }
async function shot(n) { const r = await call('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(path.join(OUT, n), Buffer.from(r.data, 'base64')); console.log('  截图 →', n); }
async function waitFor(e, ms, label) { const t0 = Date.now(); while (Date.now() - t0 < (ms || 60000)) { let v = false; try { v = await ev(e); } catch (x) {} if (v) return true; await sleep(500); } throw new Error('超时：' + label); }

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  fs.rmSync(PROFILE, { recursive: true, force: true });
  const c = spawn(EDGE, ['--headless=new', '--disable-gpu', '--remote-debugging-port=' + PORT, '--user-data-dir=' + PROFILE, '--window-size=1360,900', 'about:blank'], { stdio: 'ignore' });
  let t = null;
  for (let i = 0; i < 50; i++) { try { const l = await getJson('http://127.0.0.1:' + PORT + '/json/list'); t = l.find((x) => x.type === 'page'); if (t) break; } catch (e) {} await sleep(300); }
  ws = new WebSocket(t.webSocketDebuggerUrl);
  await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id && p.has(m.id)) { const q = p.get(m.id); p.delete(m.id); m.error ? q.rej(new Error(m.error.message)) : q.res(m.result); }
    else if (m.method === 'Log.entryAdded' && m.params.entry.level === 'error') errs.push('log: ' + m.params.entry.text);
    else if (m.method === 'Runtime.exceptionThrown') errs.push('exc: ' + ((m.params.exceptionDetails.exception || {}).description || m.params.exceptionDetails.text));
  };
  await call('Page.enable'); await call('Runtime.enable'); await call('Log.enable');
  await call('Emulation.setDeviceMetricsOverride', { width: 1360, height: 900, deviceScaleFactor: 1, mobile: false });
  await call('Page.navigate', { url: APP });
  await sleep(1500);

  await ev(`localStorage.setItem('textagent.cfg', JSON.stringify({preset:'deepseek',base:'https://api.deepseek.com/v1',key:${JSON.stringify(KEY)},model:'deepseek-chat',temperature:0.3,maxRounds:6})); localStorage.removeItem('textagent.chat'); 'ok'`);
  await call('Page.reload');
  await sleep(1800);
  await shot('01-home.png');

  console.log('打开一个视频详情…');
  await ev(`document.querySelectorAll('#videoList .vitem')[1].click(); 'ok'`);
  await sleep(500);
  await shot('02-video-detail.png');

  console.log('提问…');
  await ev(`document.getElementById('input').value='用户视频2 这个视频里画面在做什么？'; document.getElementById('send').click(); 'ok'`);
  await waitFor(`!document.getElementById('send').disabled`, 120000, '回答完成');
  await sleep(600);
  console.log('回答:', (await ev(`(function(){var a=document.querySelectorAll('.msg .bubble');return a[a.length-1].textContent})()`)).slice(0, 200));
  await shot('03-answer.png');

  console.log('打开设置…');
  await ev(`document.getElementById('openSettings').click(); 'ok'`);
  await sleep(500);
  await shot('04-settings.png');

  console.log('errors:', errs.length ? errs : 'none');
  c.kill();
  process.exit(0);
})().catch((e) => { console.error('FAIL', e.message); process.exit(1); });
