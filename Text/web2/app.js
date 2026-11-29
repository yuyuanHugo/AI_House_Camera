/* 回放助手 · 监控台前端 */
(function () {
  'use strict';

  var PRESETS = {
    deepseek: { base: 'https://api.deepseek.com/v1', model: 'deepseek-chat', name: 'DeepSeek' },
    moonshot: { base: 'https://api.moonshot.cn/v1', model: 'moonshot-v1-8k', name: 'Moonshot' },
    openai: { base: 'https://api.openai.com/v1', model: 'gpt-4o-mini', name: 'OpenAI' },
    zhipu: { base: 'https://open.bigmodel.cn/api/paas/v4', model: 'glm-4-flash', name: '智谱' },
    dashscope: { base: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus', name: '通义' },
    ollama: { base: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:7b', name: 'Ollama' },
    custom: { base: '', model: '', name: '自定义' }
  };
  var LS = { cfg: 'ta2.cfg', convs: 'ta2.convs', cur: 'ta2.cur', theme: 'ta2.theme', prefs: 'ta2.prefs' };

  var cfg = { preset: 'deepseek', base: PRESETS.deepseek.base, key: '', model: PRESETS.deepseek.model, temperature: 0.3, maxRounds: 6 };
  var useVideoAI = true, useSound = true;
  var store = { convs: [], curId: null };
  var corpus = { videos: [], segments: [], sounds: [], stats: {} };
  var settings = {};
  var account = {};
  var tasks = [];
  var videos = [];
  var view = 'chat';
  var busy = false;

  var $ = function (id) { return document.getElementById(id); };
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function load(k, def) { try { var v = localStorage.getItem(k); return v ? JSON.parse(v) : def; } catch (e) { return def; } }
  function save(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
  function api(path, body) {
    var opt = body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), credentials: 'same-origin' } : { credentials: 'same-origin' };
    return fetch(path, opt).then(function (r) {
      if (r.status === 401) { location.href = 'login.html'; throw new Error('未登录'); }
      return r.json();
    });
  }

  function apiMethod(method, path, body) {
    return fetch(path, {
      method: method,
      credentials: 'same-origin',
      headers: body ? { 'Content-Type': 'application/json' } : {},
      body: body ? JSON.stringify(body) : undefined
    }).then(function (r) {
      if (r.status === 401) { location.href = 'login.html'; throw new Error('未登录'); }
      return r.json().then(function (j) { return { status: r.status, j: j }; });
    });
  }
  function toast(msg) {
    var t = $('toast');
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(toast._h);
    toast._h = setTimeout(function () { t.classList.remove('show'); }, 1800);
  }
  function fmtDur(sec) {
    if (!isFinite(sec) || sec <= 0) return '--:--';
    var m = Math.floor(sec / 60), s = Math.round(sec % 60);
    return m + ':' + (s < 10 ? '0' : '') + s;
  }
  function fmtTime(iso) {
    var d = new Date(iso);
    var p = function (n) { return n < 10 ? '0' + n : n; };
    return (d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  /* ================= 视图切换 ================= */
  var TITLES = { chat: '新对话', videos: '原视频', live: '实时画面', processed: '处理后的图片视频', tasks: '定时任务' };
  function setView(name) {
    view = name;
    ['chat', 'videos', 'live', 'processed', 'tasks'].forEach(function (v) {
      var el = $('view-' + v);
      if (el) el.classList.toggle('hidden', v !== name);
    });
    Array.prototype.forEach.call(document.querySelectorAll('.nav-item'), function (b) {
      b.classList.toggle('active', b.getAttribute('data-view') === name);
    });
    $('main').setAttribute('data-view', name);
    $('pageTitle').textContent = TITLES[name] || '';
    $('topAction').textContent = '清空对话';
    $('topAction').style.display = (name === 'chat') ? '' : 'none';
    if (name === 'chat') { renderChat(); }
    if (name === 'videos') { loadVideos(); }
    if (name === 'tasks') { renderTasks(); }
    if (name === 'processed') { loadProcessed(); }
  }

  /* ================= 对话 ================= */
  function newConv() {
    var c = { id: 'c' + Date.now(), title: '新对话', messages: [], ts: Date.now() };
    store.convs.unshift(c);
    store.curId = c.id;
    persistConvs();
    return c;
  }
  function curConv() {
    var c = store.convs.filter(function (x) { return x.id === store.curId; })[0];
    if (!c) c = newConv();
    return c;
  }
  function persistConvs() {
    save(LS.convs, store.convs.slice(0, 40));
    save(LS.cur, store.curId);
  }
  function groupLabel(ts) {
    var d = new Date(ts), now = new Date();
    if (d.toDateString() === now.toDateString()) return '今天';
    if (now - d < 7 * 864e5) return '7 天内';
    return '更早';
  }
  function renderConvs() {
    var kw = ($('convSearch').value || '').trim().toLowerCase();
    var list = store.convs.filter(function (c) { return !kw || (c.title || '').toLowerCase().indexOf(kw) >= 0; });
    var html = '', last = '';
    if (!list.length) html = '<div class="conv-empty">还没有对话</div>';
    list.forEach(function (c) {
      var g = groupLabel(c.ts);
      if (g !== last) { html += '<div class="conv-group">' + g + '</div>'; last = g; }
      html += '<button class="conv-item' + (c.id === store.curId ? ' active' : '') + '" data-id="' + c.id + '">' + esc(c.title || '新对话') + '</button>';
    });
    $('convList').innerHTML = html;
    Array.prototype.forEach.call($('convList').querySelectorAll('.conv-item'), function (el) {
      el.addEventListener('click', function () {
        store.curId = el.getAttribute('data-id');
        persistConvs();
        if (view !== 'chat') setView('chat');
        renderChat();
        sideClose();
      });
    });
  }

  function segLabel(s) {
    if (s.end == null || Math.abs(s.end - s.start) < 0.05) return s.start + 's';
    return s.start + 's-' + s.end + 's';
  }

  var TOOLS_ALL = [
    { type: 'function', function: { name: 'list_sources', description: '列出已载入的数据概况：视频数量、片段数、声音行数、时间范围', parameters: { type: 'object', properties: {} } } },
    { type: 'function', function: { name: 'search', description: '按关键词在视频画面描述和声音转写里搜索，返回带时间标记的命中片段', parameters: { type: 'object', properties: { keyword: { type: 'string' }, source: { type: 'string', enum: ['all', 'video', 'sound'] }, top_k: { type: 'integer' } }, required: ['keyword'] } } },
    { type: 'function', function: { name: 'video_timeline', description: '取某个视频在指定秒数区间内的画面描述', parameters: { type: 'object', properties: { video: { type: 'string' }, start: { type: 'number' }, end: { type: 'number' } }, required: ['start', 'end'] } } },
    { type: 'function', function: { name: 'read_video', description: '读某份视频报告的全文（名字可以只写一部分）', parameters: { type: 'object', properties: { name: { type: 'string' }, limit: { type: 'integer' } }, required: ['name'] } } },
    { type: 'function', function: { name: 'sound_between', description: '取某时间范围内的声音记录，格式 2026-11-26_09:00:00', parameters: { type: 'object', properties: { from_ts: { type: 'string' }, to_ts: { type: 'string' } }, required: ['from_ts', 'to_ts'] } } },
    {
      type: 'function', function: {
        name: 'ask_video',
        description: '直接问视频模型（Qwen2.5-VL），让它亲眼看某段视频的真实画面后回答。用于文本报告里没有的细节、' +
          '需要确认某一段画面（人物动作/表情/衣服颜色/画面文字/物体数量）时。已能确定时间区间就带上 start/end。每次约 15-60 秒。',
        parameters: { type: 'object', properties: { video: { type: 'string' }, question: { type: 'string' }, start: { type: 'number' }, end: { type: 'number' } }, required: ['video', 'question'] }
      }
    },
    {
      type: 'function', function: {
        name: 'locate_object',
        description: '让视频模型在某一帧里找出所有同名物体，每个都用鲜艳的框圈出来（颜色由模型自己挑，彼此不同）。' +
          '成功返回 {ok:1, count, objects:[{label,color,bbox_px}], url}，失败返回 {ok:0, error}。一张图可能有多个目标，count 是命中数量。产物存进「处理后的图片视频」。约 20-90 秒。',
        parameters: {
          type: 'object',
          properties: {
            video: { type: 'string', description: '视频名，例如 用户视频2' },
            object: { type: 'string', description: '要框出来的物体，尽量具体，如「筷子」「白色的餐盒」' },
            start: { type: 'number', description: '取第几秒的画面，默认 0' }
          },
          required: ['video', 'object']
        }
      }
    },
    {
      type: 'function', function: {
        name: 'cut_clip',
        description: '从视频里截取一段时间做成小片段发给用户，可选只裁物体周围的一块。' +
          '成功返回 {ok:1, url}，失败返回 {ok:0, error}。产物存进「处理后的图片视频」。',
        parameters: {
          type: 'object',
          properties: {
            video: { type: 'string' },
            start: { type: 'number' },
            end: { type: 'number' },
            bbox: { type: 'array', items: { type: 'number' }, description: '可选，[x1,y1,x2,y2]，0-1000 归一化，只保留这块区域' }
          },
          required: ['video', 'start', 'end']
        }
      }
    }
  ];
  function activeTools() {
    return TOOLS_ALL.filter(function (t) {
      var n = t.function.name;
      if (n === 'ask_video') return useVideoAI;
      if (n === 'sound_between') return useSound;
      return true;
    });
  }

  function runTool(name, args) {
    args = args || {};
    try {
      if (name === 'list_sources') {
        return { stats: corpus.stats, videos: corpus.videos.map(function (v) { return v.name; }), sound_range: corpus.stats.soundFrom ? [corpus.stats.soundFrom, corpus.stats.soundTo] : [] };
      }
      if (name === 'search') {
        var kw = String(args.keyword || '').trim();
        if (!kw) return { error: '关键词为空' };
        var tokens = kw.split(/[\s,，。;；]+/).filter(Boolean);
        var source = args.source || 'all';
        var topK = Math.max(1, Number(args.top_k) || 12);
        var hits = [];
        if (source === 'all' || source === 'video') {
          corpus.segments.forEach(function (s) {
            var sc = (s.text.indexOf(kw) >= 0 ? 5 : 0);
            tokens.forEach(function (t) { if (s.text.indexOf(t) >= 0) sc += 2; });
            if (sc) hits.push({ score: sc, order: s.start, text: '[视频 ' + s.video + ' ' + segLabel(s) + '] ' + s.text });
          });
        }
        if ((source === 'all' || source === 'sound') && useSound) {
          corpus.sounds.forEach(function (s) {
            var sc = (s.text.indexOf(kw) >= 0 ? 5 : 0);
            tokens.forEach(function (t) { if (s.text.indexOf(t) >= 0) sc += 2; });
            if (sc) hits.push({ score: sc, order: 0, text: '[声音 ' + s.ts + '] ' + s.text });
          });
        }
        hits.sort(function (a, b) { return b.score - a.score || a.order - b.order; });
        return { keyword: kw, count: hits.length, hits: hits.slice(0, topK).map(function (h) { return h.text; }) };
      }
      if (name === 'video_timeline') {
        var start = Number(args.start) || 0;
        var end = args.end == null ? 1e9 : Number(args.end);
        var vid = args.video ? String(args.video) : null;
        var out = corpus.segments.filter(function (s) {
          if (vid && s.video !== vid) return false;
          return s.end >= start && s.start <= end;
        }).slice(0, 40).map(function (s) { return '[' + s.video + ' ' + segLabel(s) + '] ' + s.text; });
        return { count: out.length, hits: out };
      }
      if (name === 'read_video') {
        var key = String(args.name || '').trim();
        var limit = Math.max(1, Number(args.limit) || 60);
        var match = corpus.segments.filter(function (s) { return key && s.video.indexOf(key) >= 0; }).slice(0, limit);
        if (!match.length) return { error: '没有找到这个视频报告' };
        var lines = [match[0].video + ' 共 ' + match.length + ' 段：'];
        match.forEach(function (s) { lines.push('[' + segLabel(s) + '] ' + s.text); });
        return { text: lines.join('\n') };
      }
      if (name === 'sound_between') {
        if (!useSound) return { error: '声音记录已在界面上关闭' };
        var lo = String(args.from_ts || ''), hi = String(args.to_ts || '');
        if (!lo || !hi) return { error: '时间范围为空' };
        var r = corpus.sounds.filter(function (s) { return s.ts >= lo && s.ts <= hi; }).slice(0, 60)
          .map(function (s) { return '[' + s.ts + '] ' + s.text; });
        return { count: r.length, hits: r };
      }
      if (name === 'ask_video') {
        var vid2 = String(args.video || '').trim();
        var q = String(args.question || '').trim();
        if (!vid2 || !q) return { error: 'video 和 question 都不能为空' };
        var payload = { video: vid2, question: q };
        if (args.start != null && args.start !== '') payload.start = Number(args.start) || 0;
        if (args.end != null && args.end !== '') payload.end = Number(args.end);
        return api('api/video_ask', payload).then(function (j) {
          if (j.error) return { error: j.error, available_videos: j.available || undefined };
          return { source: '视频模型直接看画面', video: j.video, range: '[' + j.start + 's-' + (j.end == null ? '末' : j.end + 's') + ']', frames: j.frames, answer: j.answer, seconds: j.seconds };
        }).catch(function (e) { return { error: '调用视频 AI 失败：' + e.message }; });
      }
      return { error: '未知工具 ' + name };
    } catch (e) {
      return { error: '工具执行失败：' + e.message };
    }
  }

  function md(s) {
    var out = [], inList = false;
    String(s || '').split('\n').forEach(function (raw) {
      var line = esc(raw).replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>').replace(/`([^`]+)`/g, '<code>$1</code>');
      if (/^\s*[-*·]\s+/.test(line)) {
        if (!inList) { out.push('<ul>'); inList = true; }
        out.push('<li>' + line.replace(/^\s*[-*·]\s+/, '') + '</li>');
      } else {
        if (inList) { out.push('</ul>'); inList = false; }
        if (line.trim() !== '') out.push('<p>' + line + '</p>');
      }
    });
    if (inList) out.push('</ul>');
    return out.join('');
  }

  function renderChat() {
    var c = curConv();
    renderConvs();
    var has = c.messages.length > 0;
    $('main').classList.toggle('empty', !has && view === 'chat');
    $('thread').innerHTML = c.messages.map(function (m) {
      if (m.role === 'tool') {
        return '<div class="toolrow"><span class="tool"><span class="tname">' + esc(m.name) + '</span> ' + esc(m.label || '') + '</span></div>';
      }
      if (m.role === 'loading') {
        return '<div class="msg ai"><div class="avatar">AI</div><div class="body"><div class="dots"><i></i><i></i><i></i></div></div></div>';
      }
      if (m.role === 'user') {
        return '<div class="msg user"><div class="avatar">你</div><div class="body"><div class="bubble">' + esc(m.content) + '</div></div></div>';
      }
      return '<div class="msg ai"><div class="avatar">AI</div><div class="body"><div class="text">' + md(m.content) + '</div></div></div>';
    }).join('');
    var el = $('content');
    el.scrollTop = el.scrollHeight;
    updatePill();
  }

  function updatePill() {
    var p = PRESETS[cfg.preset] || {};
    $('modelPillText').textContent = (p.name || '自定义') + (cfg.model ? ' · ' + cfg.model : '');
  }

  function ask(question) {
    if (busy || !question.trim()) return;
    var c = curConv();
    if (!c.messages.length) c.title = question.slice(0, 24) + (question.length > 24 ? '…' : '');
    c.messages.push({ role: 'user', content: question });
    c.ts = Date.now();
    busy = true;
    $('send').disabled = true;
    c.messages.push({ role: 'loading' });
    renderChat();
    persistConvs();

    var convo = c.messages.filter(function (m) { return m.role === 'user' || (m.role === 'assistant' && m.content); })
      .map(function (m) { return { role: m.role, content: m.content }; });

    var sys = [
      {
        role: 'system', content: '你是「回放助手」，服务于一个监控系统，只根据监控录像的画面报告和声音转写回答问题。' +
          '规则：1) 先用工具查数据，不要凭记忆编造；2) 回答里带依据，视频带 [起-止秒]，声音带时间戳；' +
          '3) 数据里没有就直接说「记录里没有」；4) 中文回答，简短分点，不超过 200 字；' +
          '5) 文本不足以回答、或需核实某段画面细节（人物动作、表情、衣着颜色、画面文字、物体数量）时，用 ask_video 直接问视频模型，' +
          '能判断是哪一段就带上 start/end；6) ask_video 很慢（十几秒到一分钟），只在必要时调用；它说「画面里看不出来」就如实转述。'
      },
      {
        role: 'system', content: '数据概况：视频 ' + (corpus.stats.videos || 0) + ' 个 / 画面片段 ' +
          (corpus.stats.segments || 0) + ' 段；声音记录 ' + (corpus.stats.sounds || 0) + ' 行（' +
          (corpus.stats.soundFrom || '无') + ' ~ ' + (corpus.stats.soundTo || '无') + '）。'
      },
      useSound ? null : { role: 'system', content: '用户已关闭「声音记录」，不要查声音，也不要引用声音内容。' },
      useVideoAI ? null : { role: 'system', content: '用户已关闭「视频直问」，不能调用 ask_video，只能依赖现有文本记录。' }
    ].filter(Boolean);

    var round = 0, maxRounds = Math.max(1, Number(cfg.maxRounds) || 6);

    function step() {
      round++;
      if (round > maxRounds) { finish('（工具调用轮数达到上限，先停一下）'); return; }
      return api('api/chat', {
        base: cfg.base, key: cfg.key,
        body: { model: cfg.model, temperature: Number(cfg.temperature) || 0.3, messages: sys.concat(convo), tools: activeTools(), tool_choice: 'auto' }
      }).then(function (res) {
        if (res.error) throw new Error(res.error);
        var msg = res.message || {};
        var calls = msg.tool_calls || [];
        if (!calls.length) { finish(msg.content || '（空回复）'); return; }
        convo.push({ role: 'assistant', content: msg.content || '', tool_calls: calls });
        var chain = Promise.resolve();
        calls.forEach(function (call) {
          chain = chain.then(function () {
            var args = {};
            try { args = JSON.parse(call.function.arguments || '{}'); } catch (e) {}
            var label = '(' + Object.keys(args).map(function (k) { return k + '=' + JSON.stringify(args[k]).slice(0, 32); }).join(', ') + ')';
            c.messages.push({ role: 'tool', name: call.function.name, label: label });
            renderChat();
            return Promise.resolve(runTool(call.function.name, args)).then(function (result) {
              convo.push({ role: 'tool', tool_call_id: call.id, content: JSON.stringify(result) });
            });
          });
        });
        return chain.then(step);
      });
    }
    function finish(text) {
      c.messages = c.messages.filter(function (m) { return m.role !== 'loading'; });
      c.messages.push({ role: 'assistant', content: text });
      persistConvs();
      busy = false;
      $('send').disabled = false;
      renderChat();
    }
    step().catch(function (err) { finish('（请求失败：' + err.message + '）'); });
  }

  /* ================= 原视频 ================= */
  function loadVideos() {
    return api('api/videos').then(function (j) {
      videos = j.videos || [];
      $('videoCount').textContent = videos.length;
      $('mediaDirLabel').textContent = j.dir || 'media';
      $('videoGrid').innerHTML = videos.map(function (v, i) {
        var thumb = v.poster
          ? '<img src="' + v.poster + '" alt="">'
          : '<video src="' + v.url + '#t=0.4" preload="metadata" muted playsinline></video>';
        var dur = (v.duration != null) ? fmtDur(v.duration) : '--:--';
        return '<div class="video-card" data-i="' + i + '">' +
          '<div class="video-thumb">' + thumb + '<span class="video-dur">' + dur + '</span></div>' +
          '<div class="video-info"><div class="video-name" title="' + esc(v.name) + '">' + esc(v.name) + '</div>' +
          '<div class="video-meta"><span>' + v.mb + ' MB</span><span>' + fmtTime(v.mtime) + '</span></div></div></div>';
      }).join('');
      $('videoEmpty').classList.toggle('hidden', videos.length > 0);
      bindVideoCards();
    }).catch(function (e) {
      toast('读取录像目录失败：' + e.message);
    });
  }
  function bindVideoCards() {
    Array.prototype.forEach.call(document.querySelectorAll('.video-card'), function (card) {
      var v = videos[Number(card.getAttribute('data-i'))];
      var vt = card.querySelector('video');
      if (vt) {
        if (!v.poster) {
          vt.addEventListener('loadedmetadata', function () { vt.currentTime = Math.min(Math.max(vt.duration * 0.3, 0.5), 5); });
        }
      }
      card.addEventListener('click', function () { openPlayer(v); });
    });
  }
  function openPlayer(v) {
    $('playerTitle').textContent = v.name;
    $('playerMeta').textContent = v.mb + ' MB · ' + fmtTime(v.mtime) + ' · 直接读取本地录像目录';
    var p = $('player');
    p.src = v.url;
    $('playerMask').classList.remove('hidden');
    p.play().catch(function () {});
  }
  function closePlayer() {
    var p = $('player');
    p.pause();
    p.removeAttribute('src');
    p.load();
    $('playerMask').classList.add('hidden');
  }

  /* ================= 定时任务 ================= */
  var ACTION_LABEL = { analyze: '分析新录像并生成报告', cleanup: '清理过期录像', report: '汇总当天报告' };
  var REPEAT_LABEL = { daily: '每天', weekday: '工作日', weekly: '每周一' };
  var runningIds = [];
  function loadTasks() {
    return api('api/tasks').then(function (j) {
      tasks = (j.tasks || []).map(function (t, i) {
        if (!t.id) t.id = 't' + (Date.now() + i);
        return t;
      });
      runningIds = j.running || [];
      $('taskCount').textContent = tasks.length;
      renderTasks();
    });
  }
  function saveTasks() {
    return api('api/tasks', { tasks: tasks }).then(function () {
      $('taskCount').textContent = tasks.length;
      renderTasks();
    });
  }
  function lastRunHtml(t) {
    var skipped = '';
    if (t.lastSkipped) {
      var sk = new Date(t.lastSkipped);
      var last = t.lastRun ? new Date(t.lastRun) : null;
      if (!last || last < sk) skipped = ' · <span class="skip-note">错过 ' + esc(t.lastSkipped.slice(11)) + '（当时服务未运行）</span>';
    }
    if (!t.lastRun) return '<div class="task-sub">尚未执行过' + skipped + '</div>';
    var ok = t.lastStatus === 'ok';
    var when = fmtTime(t.lastRun);
    var trig = t.lastTrigger === 'schedule' ? '定时' : '手动';
    return '<div class="task-sub"><span class="run-dot ' + (ok ? 'ok' : 'fail') + '"></span>' +
      esc(when + ' ' + trig + (ok ? ' 成功' : ' 失败')) + ' · ' + esc((t.lastResult || '').slice(0, 60)) + skipped + '</div>';
  }
  function renderTasks() {
    $('taskList').innerHTML = tasks.map(function (t, i) {
      var isRunning = runningIds.indexOf(t.id) >= 0;
      return '<div class="task-item">' +
        '<div class="task-time">' + esc(t.time || '--:--') + '</div>' +
        '<div class="task-main"><div class="task-name">' + esc(t.name || '未命名任务') +
        ' <span class="pill' + (t.enabled ? ' on' : '') + '">' + (t.enabled ? '已启用' : '已停用') + '</span></div>' +
        '<div class="task-sub">' + esc(ACTION_LABEL[t.action] || t.action) + ' · ' + esc(REPEAT_LABEL[t.repeat] || t.repeat) + '</div>' +
        lastRunHtml(t) + '</div>' +
        '<div class="task-actions">' +
        '<button class="run-btn' + (isRunning ? ' busy' : '') + '" data-run="' + i + '" ' + (isRunning ? 'disabled' : '') + '>' +
        (isRunning ? '执行中…' : '立即执行') + '</button>' +
        '<button class="switch' + (t.enabled ? ' on' : '') + '" data-toggle="' + i + '" title="启用/停用"></button>' +
        '<button class="icon-del" data-del="' + i + '" title="删除">✕</button></div></div>';
    }).join('');
    $('taskEmpty').classList.toggle('hidden', tasks.length > 0);

    Array.prototype.forEach.call($('taskList').querySelectorAll('[data-run]'), function (b) {
      b.addEventListener('click', function () {
        var i = Number(b.getAttribute('data-run'));
        var t = tasks[i];
        api('api/tasks/run', { id: t.id }).then(function (r) {
          if (r.error) { toast(r.error); return; }
          toast('已开始执行「' + t.name + '」');
          pollTasks(t.id);
        });
      });
    });
    Array.prototype.forEach.call($('taskList').querySelectorAll('[data-toggle]'), function (b) {
      b.addEventListener('click', function () {
        var i = Number(b.getAttribute('data-toggle'));
        tasks[i].enabled = !tasks[i].enabled;
        saveTasks();
      });
    });
    Array.prototype.forEach.call($('taskList').querySelectorAll('[data-del]'), function (b) {
      b.addEventListener('click', function () {
        var i = Number(b.getAttribute('data-del'));
        var name = tasks[i].name;
        tasks.splice(i, 1);
        saveTasks();
        toast('已删除「' + name + '」');
      });
    });
  }
  function pollTasks(id) {
    var tries = 0;
    var h = setInterval(function () {
      tries++;
      api('api/tasks').then(function (j) {
        var still = (j.running || []).indexOf(id) >= 0;
        tasks = (j.tasks || []).map(function (t, i) { if (!t.id) t.id = 't' + (Date.now() + i); return t; });
        runningIds = j.running || [];
        renderTasks();
        if (!still || tries > 200) {
          clearInterval(h);
          var t = tasks.filter(function (x) { return x.id === id; })[0];
          if (t && t.lastStatus) toast(t.name + '：' + (t.lastStatus === 'ok' ? '成功' : '失败'));
        }
      }).catch(function () { clearInterval(h); });
    }, 2000);
  }
  function openTaskModal() {
    $('taskName').value = '';
    $('taskAction').value = 'analyze';
    $('taskTime').value = '02:00';
    $('taskRepeat').value = 'daily';
    $('taskEnabled').checked = true;
    $('taskMask').classList.remove('hidden');
  }
  function saveNewTask() {
    var t = {
      id: 't' + Date.now(),
      name: $('taskName').value.trim() || '未命名任务',
      action: $('taskAction').value,
      time: $('taskTime').value || '02:00',
      repeat: $('taskRepeat').value,
      enabled: $('taskEnabled').checked,
      created: new Date().toISOString()
    };
    if (!/^\d{2}:\d{2}$/.test(t.time)) { toast('请填写执行时间'); return; }
    tasks.push(t);
    saveTasks().then(function () {
      $('taskMask').classList.add('hidden');
      toast('已创建「' + t.name + '」');
    });
  }

  /* ================= 处理后的图片视频 ================= */
  function loadProcessed() {
    return api('api/processed').then(function (j) {
      var items = j.items || [];
      $('procCount').textContent = items.length;
      $('procDirLabel').textContent = j.dir || 'processed';
      $('procGrid').innerHTML = items.map(function (v, i) {
        var inner = v.kind === 'video'
          ? '<video src="' + v.url + '#t=0.3" preload="metadata" muted playsinline></video>'
          : '<img src="' + v.url + '" alt="">';
        return '<div class="video-card" data-pi="' + i + '">' +
          '<div class="video-thumb">' + inner + '<span class="video-dur">' + (v.kind === 'video' ? '视频' : '图片') + '</span></div>' +
          '<div class="video-info"><div class="video-name" title="' + esc(v.file) + '">' + esc(v.file) + '</div>' +
          '<div class="video-meta"><span>' + v.kb + ' KB</span><span>' + fmtTime(v.mtime) + '</span></div></div></div>';
      }).join('');
      $('procEmpty').classList.toggle('hidden', items.length > 0);
      Array.prototype.forEach.call($('procGrid').querySelectorAll('.video-card'), function (card) {
        var it = items[Number(card.getAttribute('data-pi'))];
        card.addEventListener('click', function () {
          if (it.kind === 'video') {
            openPlayer({ name: it.file, url: it.url, mb: (it.kb / 1024).toFixed(1), mtime: it.mtime });
          } else {
            window.open(it.url, '_blank');
          }
        });
      });
    }).catch(function () {});
  }

  /* ================= 视频模型显存策略 ================= */
  var vaskInfo = null;
  function loadVaskStatus() {
    return api('api/vask/config').then(function (j) {
      vaskInfo = j;
      var c = j.config || {};
      $('vaskMode').value = c.offload ? 'offload' : 'gpu';
      $('vaskScale').value = String(c.input_scale != null ? c.input_scale : 1);
      $('vaskGpu').value = c.gpu_mib || 6000;
      $('vaskCpu').value = c.cpu_gb || 40;
      renderVaskStatus();
    }).catch(function () {
      $('vaskStatus').textContent = '连不上视频模型服务（GPU 机器）';
    });
  }
  function renderVaskStatus() {
    if (!vaskInfo) return;
    var d = vaskInfo.param_devices || {};
    var parts = [];
    Object.keys(d).forEach(function (k) { parts.push((k === 'meta' ? '内存' : k) + ' ' + d[k]); });
    var loaded = vaskInfo.model_loaded ? '已加载' : '未加载';
    var html = '模型' + loaded + ' · 参数分布：' + esc(parts.join(' / ') || '未知');
    if (vaskInfo.config) html += '<br>输入缩放：' + Math.round((vaskInfo.config.input_scale != null ? vaskInfo.config.input_scale : 1) * 100) + '%';
    if (vaskInfo.active) {
      html += '<br>当前生效：' + (vaskInfo.active.offload ? '借用内存' : '仅用显存') +
        '（GPU ' + vaskInfo.active.gpu_mib + ' MiB / 内存 ' + vaskInfo.active.cpu_gb + ' GB）';
    }
    $('vaskStatus').innerHTML = html;
  }
  function applyVask() {
    var body = {
      offload: $('vaskMode').value === 'offload',
      gpu_mib: Number($('vaskGpu').value) || 6000,
      cpu_gb: Number($('vaskCpu').value) || 40,
      input_scale: Number($('vaskScale').value) || 1,
      reload: true
    };
    $('vaskStatus').textContent = '正在重载模型（可能要 1-3 分钟）…';
    return api('api/vask/config', body).then(function (j) {
      if (j.error) { $('vaskStatus').textContent = '失败：' + j.error; return; }
      vaskInfo = { config: j.config, active: j.active, param_devices: j.param_devices, model_loaded: j.model_loaded };
      renderVaskStatus();
      toast('已应用（重载 ' + j.seconds + ' 秒）');
      settings.vaskMode = j.config.offload ? 'offload' : 'gpu';
      settings.vaskGpu = j.config.gpu_mib;
      settings.vaskCpu = j.config.cpu_gb;
      api('api/settings', settings);
      loadVaskStatus();
    }).catch(function (e) { $('vaskStatus').textContent = '失败：' + e.message; });
  }
  /* ================= 设置 ================= */
  function openSettings(tab) {
    tab = tab || 'general';
    switchTab(tab);
    $('settingsMask').classList.remove('hidden');
    refreshDisk();
    fillSettings();
  }
  function switchTab(name) {
    Array.prototype.forEach.call(document.querySelectorAll('.tab'), function (b) {
      b.classList.toggle('active', b.getAttribute('data-tab') === name);
    });
    Array.prototype.forEach.call(document.querySelectorAll('.panel'), function (p) {
      p.classList.toggle('hidden', p.getAttribute('data-panel') !== name);
    });
  }
  function fillSettings() {
    var s = settings || {};
    $('setTheme').value = s.theme || 'light';
    $('setLang').value = s.lang || 'zh';
    $('setStartView').value = s.startView || 'chat';
    $('setSendKey').value = s.sendKey || 'enter';
    $('setCookieNotice').checked = s.cookieNoticeEnabled !== false;
    $('setCookieText').value = s.cookieNoticeText || DEFAULT_COOKIE_TEXT;

    $('kvHost').textContent = account.host || '-';
    $('kvUser').textContent = account.user || '-';
    if ($('kvPlatform')) $('kvPlatform').textContent = (account.platform || '-') + (account.gpu ? ' · GPU ' + account.gpu : '');
    if ($('kvVideoAI')) $('kvVideoAI').textContent = (account.videoAI || '-').replace(/^https?:\/\//, '');
    $('kvMedia').textContent = account.mediaDir || '-';
    $('kvVideos').textContent = (account.videos || 0) + ' 个';

    // AI 配置以服务端 settings.ai 为准；普通用户拿到的是掩码 Key
    var ai = s.ai || {};
    var useAi = {
      preset: ai.preset || cfg.preset || 'custom',
      base: ai.base || cfg.base || '',
      key: ai.key || cfg.key || '',
      model: ai.model || cfg.model || '',
      temperature: ai.temperature != null ? ai.temperature : cfg.temperature,
      maxRounds: ai.maxRounds != null ? ai.maxRounds : cfg.maxRounds
    };
    $('preset').value = useAi.preset;
    $('base').value = useAi.base;
    $('key').value = useAi.key;
    $('key').placeholder = (ai.keySet && !ai.key) ? '已保存在服务器（仅管理员可见）' : 'sk-…';
    $('model').value = useAi.model;
    $('temperature').value = useAi.temperature;
    $('maxRounds').value = useAi.maxRounds;
    $('setUseVideo').checked = useVideoAI;
    $('setUseSound').checked = useSound;

    $('setMediaDir').value = s.mediaDir || 'media';
    $('setSegSec').value = s.segSec || 3;
    $('setKeepDays').value = s.keepDays || 30;
    $('setKeepRaw').checked = s.keepRaw !== false;
    $('setAudio').checked = s.audio !== false;
    $('setAutoAnalyze').checked = !!s.autoAnalyze;

    $('setDiskWarn').value = s.diskWarn || 10;
    $('setCleanup').value = s.cleanup || 'oldest';
  }
  function saveSettings() {
    var next = Object.assign({}, settings, {
      theme: $('setTheme').value,
      lang: $('setLang').value,
      startView: $('setStartView').value,
      sendKey: $('setSendKey').value,
      mediaDir: $('setMediaDir').value.trim() || 'media',
      segSec: Number($('setSegSec').value) || 3,
      keepDays: Number($('setKeepDays').value) || 30,
      keepRaw: $('setKeepRaw').checked,
      audio: $('setAudio').checked,
      autoAnalyze: $('setAutoAnalyze').checked,
      diskWarn: Number($('setDiskWarn').value) || 10,
      cleanup: $('setCleanup').value,
      cookieNoticeEnabled: $('setCookieNotice').checked,
      cookieNoticeText: $('setCookieText').value.trim() || DEFAULT_COOKIE_TEXT
    });

    cfg.preset = $('preset').value;
    cfg.base = $('base').value.trim();
    cfg.key = $('key').value.trim() || cfg.key;
    cfg.model = $('model').value.trim();
    cfg.temperature = Number($('temperature').value) || 0.3;
    cfg.maxRounds = Number($('maxRounds').value) || 6;
    useVideoAI = $('setUseVideo').checked;
    useSound = $('setUseSound').checked;
    $('chipVideo').classList.toggle('on', useVideoAI);
    $('chipSound').classList.toggle('on', useSound);
    save(LS.cfg, cfg);

    // AI 配置随设置一起写到服务端 settings.json
    next.ai = {
      preset: cfg.preset,
      base: cfg.base,
      key: cfg.key,
      model: cfg.model,
      temperature: cfg.temperature,
      maxRounds: cfg.maxRounds
    };

    api('api/settings', next).then(function (j) {
      settings = j.settings || next;
      applyAiConfig(settings.ai);
      updatePill();
      api('api/account').then(function (a) { account = a; renderAccount(); });
      applyTheme(settings.theme);
      $('settingsMask').classList.add('hidden');
      toast('设置已保存（AI 配置存在服务器）');
      loadVideos();
    }).catch(function (e) {
      toast('保存失败：' + e.message);
    });
  }
  function applyTheme(theme) {
    var dark = theme === 'dark';
    document.body.classList.toggle('dark', dark);
    document.body.classList.toggle('light', !dark);
    localStorage.setItem(LS.theme, theme || 'light');
  }
  function renderAccount() {
    var name = (settings && settings.displayName) || account.user || 'user';
    $('acctName').textContent = name;
    $('acctAvatar').textContent = name.slice(0, 1).toUpperCase();
    var roleLabel = ((settings && settings.role) || account.role) === 'viewer' ? '只读成员' : '管理员';
    $('acctSub').textContent = '本机 · ' + roleLabel;
  }
  function refreshDisk() {
    return api('api/disk').then(function (j) {
      $('kvMediaSize').textContent = (j.mediaGB || 0) + ' GB';
      $('kvMediaCount').textContent = (j.mediaCount || 0) + ' 个';
      $('kvDiskFree').textContent = (j.disk.freeGB || 0) + ' GB';
      $('kvDiskTotal').textContent = (j.disk.totalGB || 0) + ' GB';
      var pct = Math.min(100, Math.max(0, 100 - (j.disk.freeGB / (j.disk.totalGB || 1)) * 100));
      $('diskBar').style.width = pct.toFixed(1) + '%';
      $('diskHint').textContent = '磁盘已用 ' + (j.disk.usedPct || 0) + '%（' +
        (j.disk.totalGB - j.disk.freeGB).toFixed(1) + ' / ' + j.disk.totalGB + ' GB）· 媒体目录 ' + j.dir;
    }).catch(function () {});
  }

  /* ================= 事件 ================= */
  var input = $('input');
  function autoGrow() {
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 180) + 'px';
  }
  input.addEventListener('input', autoGrow);
  input.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && !e.shiftKey && e.ctrlKey) { e.preventDefault(); $('send').click(); return; }
    if (e.key === 'Enter' && !e.shiftKey && (settings.sendKey !== 'ctrl')) { e.preventDefault(); $('send').click(); }
  });
  $('send').addEventListener('click', function () {
    var t = input.value.trim();
    if (!t) return;
    input.value = '';
    autoGrow();
    ask(t);
  });
  Array.prototype.forEach.call(document.querySelectorAll('.chip'), function (b) {
    b.addEventListener('click', function () { input.value = b.textContent; autoGrow(); input.focus(); });
  });

  $('navNewChat').addEventListener('click', function () {
    newConv();
    if (view !== 'chat') setView('chat');
    renderChat();
    sideClose();
    if (!isPhone()) input.focus();
  });
  $('brandHome').addEventListener('click', function (e) { e.preventDefault(); $('navNewChat').click(); });

  Array.prototype.forEach.call(document.querySelectorAll('.nav-item'), function (b) {
    b.addEventListener('click', function () { setView(b.getAttribute('data-view')); sideClose(); });
  });

  $('convSearch').addEventListener('input', renderConvs);

  /* ---------- 侧边栏：桌面折叠 / 手机抽屉 ---------- */
  function isPhone() { return window.matchMedia('(max-width: 820px)').matches; }
  function sideOpen() { document.querySelector('.app').classList.add('mobile-nav-open'); }
  function sideClose() { document.querySelector('.app').classList.remove('mobile-nav-open'); }

  $('toggleSide').addEventListener('click', function () {
    var app = document.querySelector('.app');
    if (isPhone()) { sideClose(); return; }
    app.classList.add('collapsed');
  });
  $('toggleSide2').addEventListener('click', function () {
    var app = document.querySelector('.app');
    if (isPhone()) { app.classList.toggle('mobile-nav-open'); return; }
    app.classList.remove('collapsed');
  });
  if ($('navBackdrop')) $('navBackdrop').addEventListener('click', sideClose);
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') sideClose();
  });
  window.addEventListener('resize', function () {
    if (!isPhone()) sideClose();
  });

  $('chipVideo').addEventListener('click', function () {
    useVideoAI = !useVideoAI;
    this.classList.toggle('on', useVideoAI);
    settings.useVideoAI = useVideoAI;
  });
  $('chipSound').addEventListener('click', function () {
    useSound = !useSound;
    this.classList.toggle('on', useSound);
    settings.useSound = useSound;
  });

  $('topAction').addEventListener('click', function () {
    if (view === 'chat') {
      var c = curConv();
      c.messages = [];
      c.title = '新对话';
      persistConvs();
      renderChat();
      toast('已清空');
    } else if (view === 'videos') {
      loadVideos().then(function () { toast('已刷新'); });
    } else if (view === 'tasks') {
      openTaskModal();
    }
  });

  $('reloadVideos').addEventListener('click', function () {
    loadVideos().then(function () { toast('已刷新'); });
  });
  $('addTask').addEventListener('click', openTaskModal);
  $('reloadProcessed').addEventListener('click', function () { loadProcessed().then(function () { toast('已刷新'); }); });
  $('vaskApply').addEventListener('click', applyVask);

  if ($('logoutBtn')) $('logoutBtn').addEventListener('click', function () {
    apiMethod('POST', 'api/logout', {}).then(function () { location.href = 'login.html'; });
  });
  if ($('addUserBtn')) $('addUserBtn').addEventListener('click', function () {
    $('userForm').classList.remove('hidden');
    $('nuName').focus();
  });
  if ($('nuCancel')) $('nuCancel').addEventListener('click', function () {
    $('userForm').classList.add('hidden');
    $('nuName').value = ''; $('nuPass').value = ''; $('nuAdmin').checked = false;
  });
  if ($('nuSave')) $('nuSave').addEventListener('click', function () {
    var name = $('nuName').value.trim();
    var pass = $('nuPass').value;
    if (!name || pass.length < 8) { toast('用户名必填，密码至少 8 位'); return; }
    apiMethod('POST', 'api/users', { username: name, password: pass, isAdmin: $('nuAdmin').checked })
      .then(function (r) {
        if (r.status !== 200) return toast('失败：' + ((r.j && r.j.error) || r.status));
        renderUsers(r.j.users);
        $('userForm').classList.add('hidden');
        $('nuName').value = ''; $('nuPass').value = ''; $('nuAdmin').checked = false;
        toast('已创建用户「' + name + '」');
      });
  });

  $('vaskRefresh').addEventListener('click', function () { loadVaskStatus().then(function () { toast('已刷新'); }); });

  /* ---------- Cookie 条款 ---------- */
  if ($('cookiePreview')) $('cookiePreview').addEventListener('click', function () {
    $('cookieTitle').textContent = '本地存储与 Cookie 说明';
    $('cookieBody').textContent = $('setCookieText').value.trim() || DEFAULT_COOKIE_TEXT;
    $('settingsMask').classList.add('hidden');
    cookieShow($('cookieBar'));
  });
  if ($('cookieResetText')) $('cookieResetText').addEventListener('click', function () {
    $('setCookieText').value = DEFAULT_COOKIE_TEXT;
    toast('已恢复默认文案，记得点保存');
  });
  $('closeTask').addEventListener('click', function () { $('taskMask').classList.add('hidden'); });
  $('cancelTask').addEventListener('click', function () { $('taskMask').classList.add('hidden'); });
  $('saveTask').addEventListener('click', saveNewTask);

  $('closePlayer').addEventListener('click', closePlayer);
  $('playerMask').addEventListener('click', function (e) { if (e.target === $('playerMask')) closePlayer(); });

  $('openSettings').addEventListener('click', function () { sideClose(); openSettings('general'); });
  $('accountCard').addEventListener('click', function () { sideClose(); openSettings('account'); });
  $('modelPill').addEventListener('click', function () { openSettings('ai'); });
  $('closeSettings').addEventListener('click', function () { $('settingsMask').classList.add('hidden'); });
  $('cancelSettings').addEventListener('click', function () { $('settingsMask').classList.add('hidden'); });
  $('saveSettings').addEventListener('click', saveSettings);

  Array.prototype.forEach.call(document.querySelectorAll('.tab'), function (b) {
    b.addEventListener('click', function () { switchTab(b.getAttribute('data-tab')); });
  });
  $('preset').addEventListener('change', function () {
    var p = PRESETS[this.value];
    if (p) { $('base').value = p.base; $('model').value = p.model; }
  });
  $('refreshDisk').addEventListener('click', function () { refreshDisk().then(function () { toast('已刷新'); }); });
  $('openMediaFolder').addEventListener('click', function () {
    api('api/reveal', {}).then(function () { toast('已打开目录'); }).catch(function () {});
  });


  /* ================= 账号 ================= */
  var me = null;

  function loadMe() {
    return api('api/me').then(function (j) {
      me = j.user;
      applyMe();
    }).catch(function () {});
  }

  function applyMe() {
    if (!me) return;
    if ($('kvLogin')) $('kvLogin').textContent = me.username;
    if ($('kvRole')) $('kvRole').textContent = me.isAdmin ? '管理员' : '普通用户';
    $('acctName').textContent = me.username;
    $('acctAvatar').textContent = me.username.slice(0, 1).toUpperCase();
    $('acctSub').textContent = '本机 · ' + (me.isAdmin ? '管理员' : '成员');

    if ($('setAcctName')) $('setAcctName').textContent = me.username;
    if ($('setAcctAvatar')) $('setAcctAvatar').textContent = me.username.slice(0, 1).toUpperCase();
    if ($('setAcctRoleTag')) {
      $('setAcctRoleTag').textContent = me.isAdmin ? '管理员' : '普通用户';
      $('setAcctRoleTag').className = 'role-tag' + (me.isAdmin ? '' : ' plain');
    }
    if ($('setAcctExpire')) {
      var left = Math.max(0, Math.round(((me.expires || 0) - Date.now()) / 3600000));
      var d = Math.floor(left / 24), h = left % 24;
      var span = d > 0 ? d + ' 天 ' + h + ' 小时' : h + ' 小时';
      $('setAcctExpire').textContent = '本次登录有效期还剩 ' + span +
        (me.remember ? '（14 天免登录）' : '（24 小时免登录）');
    }
    var um = document.querySelector('[data-panel="account"] .subsec');
    if (um) um.style.display = me.isAdmin ? '' : 'none';
    if ($('cookieSubsec')) $('cookieSubsec').style.display = me.isAdmin ? '' : 'none';
  }

  function fmtDate(s) {
    if (!s) return '';
    try {
      var t = new Date(s);
      function p(n) { return (n < 10 ? '0' : '') + n; }
      return t.getFullYear() + '-' + p(t.getMonth() + 1) + '-' + p(t.getDate()) + ' ' + p(t.getHours()) + ':' + p(t.getMinutes());
    } catch (e) { return ''; }
  }

  function renderUsers(list) {
    var body = $('userTableBody');
    if (!body) return;
    body.innerHTML = (list || []).map(function (u) {
      var when = fmtDate(u.createdAt);
      return '<tr>' +
        '<td class="uname">' + esc(u.username) + (u.isAdmin ? '<span class="role-tag">管理员</span>' : '') +
        (when ? '<span class="created">创建于 ' + esc(when) + '</span>' : '') + '</td>' +
        '<td class="hash">' + esc(u.hash) + '</td>' +
        '<td class="ops">' +
        '<button class="mini-btn" data-rename="' + esc(u.username) + '">改名</button>' +
        '<button class="mini-btn" data-pass="' + esc(u.username) + '">改密码</button>' +
        '<button class="mini-btn" data-admin="' + esc(u.username) + '" data-isadmin="' + (u.isAdmin ? '1' : '0') + '">' +
        (u.isAdmin ? '取消管理员' : '设为管理员') + '</button>' +
        '<button class="mini-btn danger" data-del="' + esc(u.username) + '">删除</button>' +
        '</td></tr>';
    }).join('') || '<tr><td colspan="3" class="muted">还没有用户</td></tr>';
    bindUserOps();
  }

  function loadUsers() {
    if (!me || !me.isAdmin) return Promise.resolve();
    return api('api/users').then(function (j) { renderUsers(j.users || []); }).catch(function () {});
  }

  function bindUserOps() {
    var body = $('userTableBody');
    if (!body) return;
    Array.prototype.forEach.call(body.querySelectorAll('[data-rename]'), function (b) {
      b.addEventListener('click', function () {
        var old = b.getAttribute('data-rename');
        var nv = window.prompt('新的用户名（' + old + '）', old);
        if (!nv || nv === old) return;
        apiMethod('PATCH', 'api/users/' + encodeURIComponent(old), { username: nv }).then(function (r) {
          if (r.status !== 200) return toast('失败：' + ((r.j && r.j.error) || r.status));
          renderUsers(r.j.users); toast('已改名'); if (me && me.username === old) loadMe();
        });
      });
    });
    Array.prototype.forEach.call(body.querySelectorAll('[data-pass]'), function (b) {
      b.addEventListener('click', function () {
        var name = b.getAttribute('data-pass');
        var nv = window.prompt('为「' + name + '」设置新密码（至少 8 位，保存为哈希）');
        if (!nv) return;
        apiMethod('PATCH', 'api/users/' + encodeURIComponent(name), { password: nv }).then(function (r) {
          if (r.status !== 200) return toast('失败：' + ((r.j && r.j.error) || r.status));
          renderUsers(r.j.users); toast('密码已重置');
        });
      });
    });
    Array.prototype.forEach.call(body.querySelectorAll('[data-admin]'), function (b) {
      b.addEventListener('click', function () {
        var name = b.getAttribute('data-admin');
        var isAdmin = b.getAttribute('data-isadmin') === '1';
        if (isAdmin && me && me.username === name &&
            !window.confirm('取消自己的管理员权限后，你将看不到「用户管理」，需要别的管理员帮你恢复。确定？')) return;
        apiMethod('PATCH', 'api/users/' + encodeURIComponent(name), { isAdmin: !isAdmin }).then(function (r) {
          if (r.status !== 200) return toast('失败：' + ((r.j && r.j.error) || r.status));
          renderUsers(r.j.users); toast(isAdmin ? '已取消管理员' : '已设为管理员');
          if (me && me.username === name) loadMe();
        });
      });
    });
    Array.prototype.forEach.call(body.querySelectorAll('[data-del]'), function (b) {
      b.addEventListener('click', function () {
        var name = b.getAttribute('data-del');
        if (!window.confirm('确定删除用户「' + name + '」？')) return;
        apiMethod('DELETE', 'api/users/' + encodeURIComponent(name)).then(function (r) {
          if (r.status !== 200) return toast('失败：' + ((r.j && r.j.error) || r.status));
          renderUsers(r.j.users); toast('已删除');
        });
      });
    });
  }

  /* ================= Cookie / 本地存储提示 ================= */
  var COOKIE_KEY = 'ta2.cookieAck';
  var COOKIE_DAYS = 7;
  var DEFAULT_COOKIE_TEXT = '本系统是去中心化部署，所有数据都保存在你访问的这台机器上，不存在第三方服务器。' +
    '为了记住登录状态，浏览器会保存一个本地凭证（Cookie）与少量界面偏好（本地存储），不用于广告、不做跨站追踪、不外传。' +
    '凭证只在「保持登录」期间有效：默认 24 小时，勾选长期登录则 14 天，退出登录或清除浏览器数据即失效。' +
    '继续使用表示你同意这些本地存储；点击「拒绝」将离开本页面。该提示在你确认后 7 天内不再出现。';

  function cookieAcked() {
    try {
      var t = Number(localStorage.getItem(COOKIE_KEY) || 0);
      return !!t && (Date.now() - t) < COOKIE_DAYS * 86400000;
    } catch (e) { return false; }
  }

  // 整行横幅：显示时量高度，把 .app 顶上去，避免盖住输入框
  function cookieShow(bar) {
    bar.classList.remove('hidden');
    document.body.classList.add('cookie-open');
    var sync = function () {
      document.documentElement.style.setProperty('--cookie-h', bar.offsetHeight + 'px');
    };
    sync();
    setTimeout(sync, 260);
    window.addEventListener('resize', sync);
    bar._sync = sync;
  }
  function cookieHide(bar) {
    bar.classList.add('hidden');
    document.body.classList.remove('cookie-open');
    document.documentElement.style.removeProperty('--cookie-h');
    if (bar._sync) { window.removeEventListener('resize', bar._sync); bar._sync = null; }
  }

  function initCookieNotice() {
    var bar = $('cookieBar');
    if (!bar) return;

    $('cookieAccept').addEventListener('click', function () {
      try { localStorage.setItem(COOKIE_KEY, String(Date.now())); } catch (e) {}
      cookieHide(bar);
      toast('已记录，' + COOKIE_DAYS + ' 天内不再提示');
    });

    $('cookieReject').addEventListener('click', function () {
      try { localStorage.removeItem(COOKIE_KEY); } catch (e) {}
      cookieHide(bar);
      // 拒绝即离开：跳到空白页并抹掉当前文档
      try { location.replace('about:blank'); } catch (e) {}
      setTimeout(function () {
        try { document.documentElement.innerHTML = '<head><title></title></head><body></body>'; } catch (e) {}
      }, 300);
    });

    fetch('api/cookie-notice', { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (!j || j.enabled === false) return;
        if (cookieAcked()) return;
        COOKIE_DAYS = Number(j.ackDays) || 7;
        $('cookieTitle').textContent = j.title || '本地存储与 Cookie 说明';
        $('cookieBody').textContent = j.text || '';
        cookieShow(bar);
      })
      .catch(function () {});
  }

  /* ================= 启动 ================= */
  cfg = Object.assign(cfg, load(LS.cfg, {}));
  store.convs = load(LS.convs, []);
  store.curId = load(LS.cur, null);
  if (!store.convs.length) newConv();

  // AI 配置以服务端为准（换机器/换浏览器都不用重填）
  function applyAiConfig(ai) {
    if (!ai) return false;
    var hit = false;
    ['base', 'key', 'model', 'preset'].forEach(function (k) {
      if (ai[k]) { cfg[k] = ai[k]; hit = true; }
    });
    if (ai.temperature != null) cfg.temperature = Number(ai.temperature);
    if (ai.maxRounds != null) cfg.maxRounds = Number(ai.maxRounds);
    save(LS.cfg, cfg);
    return hit;
  }

  // 老版本把 Key 存在浏览器里：服务端为空时把它补写上去（仅管理员）
  function migrateAiToServer() {
    var ai = settings.ai || {};
    if (ai.base && ai.key) return Promise.resolve();
    if (!cfg.base) return Promise.resolve();
    if (!me || !me.isAdmin) return Promise.resolve();
    var payload = {
      ai: {
        preset: cfg.preset || 'custom',
        base: cfg.base || '',
        key: cfg.key || '',
        model: cfg.model || '',
        temperature: Number(cfg.temperature) || 0.3,
        maxRounds: Number(cfg.maxRounds) || 6
      }
    };
    return api('api/settings', payload).then(function (j) {
      if (j && j.settings) settings = j.settings;
      toast('AI 配置已保存到服务器');
    }).catch(function () {});
  }

  Promise.all([
    api('api/data').catch(function () { return {}; }),
    api('api/settings').catch(function () { return { settings: {} }; }),
    api('api/account').catch(function () { return {}; }),
    api('api/tasks').catch(function () { return { tasks: [] }; }),
    api('api/videos').catch(function () { return { videos: [] }; })
  ]).then(function (r) {
    corpus = r[0] || {};
    corpus.stats = corpus.stats || {};
    settings = (r[1] && r[1].settings) || {};
    account = r[2] || {};
    tasks = (r[3] && r[3].tasks) || [];
    videos = (r[4] && r[4].videos) || [];

    if (typeof settings.useVideoAI === 'boolean') useVideoAI = settings.useVideoAI;
    if (typeof settings.useSound === 'boolean') useSound = settings.useSound;
    $('chipVideo').classList.toggle('on', useVideoAI);
    $('chipSound').classList.toggle('on', useSound);
    $('videoCount').textContent = videos.length;
    $('taskCount').textContent = tasks.length;

    applyAiConfig(settings.ai);
    updatePill();

    applyTheme(localStorage.getItem(LS.theme) || settings.theme || 'light');
    renderAccount();
    renderConvs();
    renderTasks();
    setView(settings.startView || 'chat');
    loadProcessed();
    loadVaskStatus();
    loadMe().then(function () { loadUsers(); return migrateAiToServer(); });
    initCookieNotice();
    input.focus();
  });
})();
