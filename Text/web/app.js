/* Text Agent Web —— 前端：数据浏览 + 工具调用 agent 对话 */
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

  var STORE = { cfg: 'textagent.cfg', chat: 'textagent.chat' };

  var cfg = { preset: 'deepseek', base: PRESETS.deepseek.base, key: '', model: PRESETS.deepseek.model, temperature: 0.3, maxRounds: 6 };
  var data = { videos: [], segments: [], sounds: [], stats: {} };
  var messages = [];
  var busy = false;

  // ---------------- DOM ----------------
  var $ = function (id) { return document.getElementById(id); };
  var chatEl = $('chat'), inputEl = $('input'), sendBtn = $('send');

  // ---------------- 工具函数 ----------------
  function load(key, fallback) {
    try { var raw = localStorage.getItem(key); return raw ? JSON.parse(raw) : fallback; } catch (e) { return fallback; }
  }
  function save(key, val) {
    try { localStorage.setItem(key, JSON.stringify(val)); } catch (e) {}
  }
  function esc(s) {
    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function md(s) {
    return esc(s).replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>').replace(/`([^`\n]+)`/g, '<code>$1</code>');
  }
  function toast(msg, ms) {
    var el = document.createElement('div');
    el.className = 'toast';
    el.textContent = msg;
    document.body.appendChild(el);
    setTimeout(function () { el.remove(); }, ms || 2200);
  }
  function fmtSec(v) {
    var n = Number(v) || 0;
    return (Math.round(n * 10) / 10).toString().replace(/\.0$/, '') + 's';
  }
  function segLabel(s) {
    return (s.end <= s.start + 0.05) ? fmtSec(s.start) : fmtSec(s.start) + '-' + fmtSec(s.end);
  }

  // ---------------- 数据 ----------------
  function loadData() {
    return fetch('api/data', { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d.error) throw new Error(d.error);
        data = d;
        renderStats();
        renderVideos();
        renderSounds();
      });
  }

  function renderStats() {
    var s = data.stats || {};
    $('stats').innerHTML =
      stat(s.videos || 0, '视频报告') +
      stat(s.segments || 0, '画面片段') +
      stat(s.sounds || 0, '声音记录') +
      stat((s.soundFrom || '—').slice(5, 16) + ' → ' + (s.soundTo || '').slice(5, 10), '声音时间范围');

    function stat(v, label) {
      return '<div class="stat"><b>' + esc(v) + '</b><i>' + esc(label) + '</i></div>';
    }
  }

  function renderVideos() {
    $('videoCount').textContent = '(' + data.videos.length + ')';
    var html = data.videos.map(function (v, i) {
      var segs = data.segments.filter(function (s) { return s.video === v.name; });
      var body = segs.map(function (s) {
        return '<div class="seg"><em>' + esc(segLabel(s)) + '</em>' + esc(s.text) + '</div>';
      }).join('');
      return '<div class="vitem" data-i="' + i + '">' +
        '<div class="vitem-top"><b>' + esc(v.name) + '</b><span class="muted tiny">' + segs.length + ' 段</span></div>' +
        '<div class="vitem-segs">' + (body || '<div class="seg muted">没有画面片段</div>') + '</div></div>';
    }).join('');
    $('videoList').innerHTML = html || '<div class="muted tiny">没有找到视频报告</div>';

    Array.prototype.forEach.call($('videoList').querySelectorAll('.vitem'), function (el) {
      el.onclick = function () { el.classList.toggle('open'); };
    });
  }

  function renderSounds() {
    $('soundCount').textContent = '(' + data.sounds.length + ')';
    var items = data.sounds.slice(-60).reverse();
    $('soundList').innerHTML = items.map(function (s) {
      return '<div class="sline' + (s.event ? ' ev' : '') + '"><time>' + esc(s.ts.slice(11)) + '</time>' + esc(s.text) + '</div>';
    }).join('') || '<div class="muted tiny">没有声音记录</div>';
  }

  // ---------------- 工具 ----------------
  var TOOLS = [
    {
      type: 'function',
      function: {
        name: 'list_sources',
        description: '列出已载入的数据概况：视频数量、片段数、声音行数、时间范围',
        parameters: { type: 'object', properties: {} }
      }
    },
    {
      type: 'function',
      function: {
        name: 'search',
        description: '按关键词在视频画面描述和声音转写里搜索，返回带时间标记的命中片段',
        parameters: {
          type: 'object',
          properties: {
            keyword: { type: 'string', description: '关键词，可多个' },
            source: { type: 'string', enum: ['all', 'video', 'sound'] },
            top_k: { type: 'integer' }
          },
          required: ['keyword']
        }
      }
    },
    {
      type: 'function',
      function: {
        name: 'video_timeline',
        description: '取某个视频在指定秒数区间内的画面描述',
        parameters: {
          type: 'object',
          properties: {
            video: { type: 'string', description: '视频名，可用 list_sources 查' },
            start: { type: 'number' },
            end: { type: 'number' }
          },
          required: ['start', 'end']
        }
      }
    },
    {
      type: 'function',
      function: {
        name: 'read_video',
        description: '读某份视频报告的全文（名字可以只写一部分）',
        parameters: {
          type: 'object',
          properties: { name: { type: 'string' }, limit: { type: 'integer' } },
          required: ['name']
        }
      }
    },
    {
      type: 'function',
      function: {
        name: 'sound_between',
        description: '取某时间范围内的声音记录，格式 2026-11-26_09:00:00',
        parameters: {
          type: 'object',
          properties: { from_ts: { type: 'string' }, to_ts: { type: 'string' } },
          required: ['from_ts', 'to_ts']
        }
      }
    },
    {
      type: 'function',
      function: {
        name: 'ask_video',
        description: '直接问视频模型（Qwen2.5-VL），让它亲眼看某段视频的真实画面后回答。' +
          '用于：文本报告里没有的细节、需要确认某一段画面（人物动作/表情/衣服颜色/屏幕或纸上的文字/物体数量），' +
          '或文本描述模糊需要复核时。已能确定时间区间就带上 start/end，只给该区间的画面。' +
          '注意：每次调用要跑视觉模型，约 15-60 秒，不要滥用。',
        parameters: {
          type: 'object',
          properties: {
            video: { type: 'string', description: '视频名，例如 用户视频2、12、1000246563' },
            question: { type: 'string', description: '要问视频模型的具体问题' },
            start: { type: 'number', description: '起始秒，可省略（省略=整段视频）' },
            end: { type: 'number', description: '结束秒，可省略' }
          },
          required: ['video', 'question']
        }
      }
    }
  ];

  function runTool(name, args) {
    args = args || {};
    try {
      if (name === 'list_sources') {
        return {
          stats: data.stats,
          videos: data.videos.map(function (v) { return v.name; }),
          sound_range: data.stats.soundFrom ? [data.stats.soundFrom, data.stats.soundTo] : []
        };
      }
      if (name === 'search') {
        var kw = String(args.keyword || '').trim();
        if (!kw) return { error: '关键词为空' };
        var tokens = kw.split(/[\s,，。;；]+/).filter(Boolean);
        var source = args.source || 'all';
        var topK = Math.max(1, Number(args.top_k) || 12);
        var hits = [];
        if (source === 'all' || source === 'video') {
          data.segments.forEach(function (s) {
            var score = (s.text.indexOf(kw) >= 0 ? 5 : 0);
            tokens.forEach(function (t) { if (s.text.indexOf(t) >= 0) score += 2; });
            if (score) hits.push({ score: score, order: s.start, text: '[视频 ' + s.video + ' ' + segLabel(s) + '] ' + s.text });
          });
        }
        if (source === 'all' || source === 'sound') {
          data.sounds.forEach(function (s) {
            var score = (s.text.indexOf(kw) >= 0 ? 5 : 0);
            tokens.forEach(function (t) { if (s.text.indexOf(t) >= 0) score += 2; });
            if (score) hits.push({ score: score, order: 0, text: '[声音 ' + s.ts + '] ' + s.text });
          });
        }
        hits.sort(function (a, b) { return b.score - a.score || a.order - b.order; });
        return { keyword: kw, count: hits.length, hits: hits.slice(0, topK).map(function (h) { return h.text; }) };
      }
      if (name === 'video_timeline') {
        var start = Number(args.start) || 0;
        var end = args.end == null ? 1e9 : Number(args.end);
        var vid = args.video ? String(args.video) : null;
        var out = data.segments.filter(function (s) {
          if (vid && s.video !== vid) return false;
          return s.end >= start && s.start <= end;
        }).slice(0, 40).map(function (s) {
          return '[' + s.video + ' ' + segLabel(s) + '] ' + s.text;
        });
        return { count: out.length, hits: out };
      }
      if (name === 'read_video') {
        var key = String(args.name || '').trim();
        var limit = Math.max(1, Number(args.limit) || 60);
        var match = data.segments.filter(function (s) { return key && s.video.indexOf(key) >= 0; }).slice(0, limit);
        if (!match.length) return { error: '没有找到这个视频报告' };
        var lines = [match[0].video + ' 共 ' + match.length + ' 段：'];
        match.forEach(function (s) { lines.push('[' + segLabel(s) + '] ' + s.text); });
        return { text: lines.join('\n') };
      }
      if (name === 'sound_between') {
        var lo = String(args.from_ts || '');
        var hi = String(args.to_ts || '');
        if (!lo || !hi) return { error: '时间范围为空' };
        var res = data.sounds.filter(function (s) { return s.ts >= lo && s.ts <= hi; }).slice(0, 60)
          .map(function (s) { return '[' + s.ts + '] ' + s.text; });
        return { count: res.length, hits: res };
      }
      if (name === 'ask_video') {
        // 异步：转给 GPU 那台机器上的视频模型，让它直接看画面
        var vid = String(args.video || '').trim();
        var q = String(args.question || '').trim();
        if (!vid || !q) return { error: 'video 和 question 都不能为空' };
        var payload = { video: vid, question: q };
        if (args.start != null && args.start !== '') payload.start = Number(args.start) || 0;
        if (args.end != null && args.end !== '') payload.end = Number(args.end);
        return fetch('api/video_ask', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        }).then(function (r) { return r.json(); }).then(function (j) {
          if (j.error) {
            return { error: j.error, available_videos: j.available || undefined };
          }
          return {
            source: '视频模型直接看画面',
            video: j.video,
            range: '[' + j.start + 's-' + (j.end == null ? '末' : j.end + 's') + ']',
            frames: j.frames,
            answer: j.answer,
            seconds: j.seconds
          };
        }).catch(function (e) {
          return { error: '调用视频 AI 失败：' + e.message };
        });
      }
      return { error: '未知工具 ' + name };
    } catch (e) {
      return { error: '工具执行失败：' + e.message };
    }
  }

  // ---------------- 对话 ----------------
  function renderChat() {
    chatEl.innerHTML = messages.map(function (m) {
      if (m.role === 'tool') {
        return '<div class="tool">🔧 <b>' + esc(m.label || m.name || '工具') + '</b></div>';
      }
      if (m.role === 'user') {
        return '<div class="msg user"><div class="who">你</div><div class="bubble">' + esc(m.content) + '</div></div>';
      }
      return '<div class="msg"><div class="who">AI</div><div class="bubble">' + md(m.content || '') + '</div></div>';
    }).join('');
    chatEl.scrollTop = chatEl.scrollHeight;
  }

  function pushMessage(msg) {
    messages.push(msg);
    if (messages.length > 80) messages = messages.slice(-80);
    save(STORE.chat, messages);
    renderChat();
  }

  function apiCall(body) {
    return fetch('api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ base: cfg.base, key: cfg.key, body: body })
    }).then(function (r) { return r.json(); });
  }

  function ask(question) {
    if (!cfg.key) { openSettings(); toast('先填 API Key'); return; }
    if (busy) return;
    busy = true;
    sendBtn.disabled = true;

    pushMessage({ role: 'user', content: question });

    var convo = messages.filter(function (m) { return m.role === 'user' || (m.role === 'assistant' && m.content); })
      .map(function (m) { return { role: m.role, content: m.content }; });

    var sys = [
      { role: 'system', content: '你是「回放助手」，只根据提供的视频报告和声音转写回答问题。' +
        '规则：1) 先用工具查数据，不要凭记忆编造；2) 回答里带依据，视频带 [起-止秒]，声音带时间戳；' +
        '3) 数据里没有就直接说「记录里没有」；4) 中文回答，简短分点，不超过 200 字；' +
        '5) 当文字记录不足以回答、或需要核实某段画面的细节（人物动作、表情、衣服颜色、画面里的文字、物体数量）时，' +
        '用 ask_video 直接问视频模型：能判断出是哪一段就带上 start/end，只让它看那几秒；' +
        '拿到它的答案后，把它作为「视频模型直接看画面所得」写进回答，并保留 [起-止秒] 依据；' +
        '6) ask_video 每次都要跑视觉模型（十几秒到一分钟），只在必要时调用，同一个问题不要重复问；' +
        '如果它返回「画面里看不出来」，就如实转述，不要自己补猜。' },
      { role: 'system', content: '数据概况：视频 ' + (data.stats.videos || 0) + ' 个 / 画面片段 ' +
        (data.stats.segments || 0) + ' 段；声音记录 ' + (data.stats.sounds || 0) + ' 行（' +
        (data.stats.soundFrom || '无') + ' ~ ' + (data.stats.soundTo || '无') + '）。' }
    ];

    var round = 0;
    var maxRounds = Math.max(1, Number(cfg.maxRounds) || 6);

    function step() {
      round++;
      if (round > maxRounds) {
        pushMessage({ role: 'assistant', content: '（工具调用轮数达到上限，先停一下）' });
        return finish();
      }
      return apiCall({
        model: cfg.model,
        temperature: Number(cfg.temperature) || 0.3,
        messages: sys.concat(convo),
        tools: TOOLS,
        tool_choice: 'auto'
      }).then(function (res) {
        if (res.error) throw new Error(res.error);
        var msg = res.message || {};
        var calls = msg.tool_calls || [];
        if (!calls.length) {
          pushMessage({ role: 'assistant', content: msg.content || '（空回复）' });
          return finish();
        }
        convo.push({ role: 'assistant', content: msg.content || '', tool_calls: calls });
        var chain = Promise.resolve();
        calls.forEach(function (call) {
          chain = chain.then(function () {
            var args = {};
            try { args = JSON.parse(call.function.arguments || '{}'); } catch (e) {}
            var label = call.function.name + '(' + Object.keys(args).map(function (k) {
              return k + '=' + JSON.stringify(args[k]).slice(0, 40);
            }).join(', ') + ')';
            messages.push({ role: 'tool', name: call.function.name, label: label });
            renderChat();
            // runTool 可能是异步的（ask_video 要跑视觉模型）
            return Promise.resolve(runTool(call.function.name, args)).then(function (result) {
              convo.push({ role: 'tool', tool_call_id: call.id, content: JSON.stringify(result) });
            });
          });
        });
        return chain.then(step);
      });
    }

    function finish() {
      busy = false;
      sendBtn.disabled = false;
      save(STORE.chat, messages);
      renderChat();
    }

    step().catch(function (err) {
      pushMessage({ role: 'assistant', content: '（请求失败：' + err.message + '）' });
      finish();
    });
  }

  // ---------------- 设置 ----------------
  function openSettings() {
    $('preset').value = cfg.preset || 'custom';
    $('base').value = cfg.base || '';
    $('key').value = cfg.key || '';
    $('model').value = cfg.model || '';
    $('temperature').value = cfg.temperature;
    $('maxRounds').value = cfg.maxRounds;
    $('settingsMask').classList.remove('hidden');
  }

  function saveSettings() {
    cfg.preset = $('preset').value;
    cfg.base = $('base').value.trim();
    cfg.key = $('key').value.trim();
    cfg.model = $('model').value.trim();
    cfg.temperature = Number($('temperature').value) || 0.3;
    cfg.maxRounds = Number($('maxRounds').value) || 6;
    save(STORE.cfg, cfg);
    updateModelInfo();
    $('settingsMask').classList.add('hidden');
    toast('已保存');
  }

  function updateModelInfo() {
    var name = (PRESETS[cfg.preset] || {}).name || '自定义';
    $('modelInfo').textContent = cfg.model ? name + ' · ' + cfg.model : '未配置模型';
    $('modelInfo').title = cfg.base || '';
  }

  // ---------------- 事件 ----------------
  sendBtn.addEventListener('click', function () {
    var t = inputEl.value.trim();
    if (!t) return;
    inputEl.value = '';
    autoGrow();
    ask(t);
  });
  inputEl.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      sendBtn.click();
    }
  });
  inputEl.addEventListener('input', autoGrow);
  function autoGrow() {
    inputEl.style.height = 'auto';
    inputEl.style.height = Math.min(160, inputEl.scrollHeight) + 'px';
  }

  $('openSettings').addEventListener('click', openSettings);
  $('closeSettings').addEventListener('click', function () { $('settingsMask').classList.add('hidden'); });
  $('saveSettings').addEventListener('click', saveSettings);
  $('settingsMask').addEventListener('click', function (e) {
    if (e.target === $('settingsMask')) $('settingsMask').classList.add('hidden');
  });

  $('preset').addEventListener('change', function () {
    var p = PRESETS[this.value];
    if (!p) return;
    if (p.base) $('base').value = p.base;
    if (p.model) $('model').value = p.model;
  });

  $('reloadBtn').addEventListener('click', function () {
    loadData().then(function () { toast('数据已重新读取'); }).catch(function (e) { toast('读取失败：' + e.message); });
  });

  $('clearChat').addEventListener('click', function () {
    messages = [];
    save(STORE.chat, messages);
    renderChat();
    greet();
  });

  $('toggleSide').addEventListener('click', function () { $('side').classList.toggle('open'); });

  Array.prototype.forEach.call(document.querySelectorAll('.suggest button'), function (b) {
    b.addEventListener('click', function () { ask(b.textContent); });
  });

  function greet() {
    pushMessage({
      role: 'assistant',
      content: '数据已经读进来了：' +
        (data.stats.videos || 0) + ' 个视频报告、' + (data.stats.segments || 0) + ' 段画面描述、' +
        (data.stats.sounds || 0) + ' 行声音记录。\n' +
        '问我「视频里在做什么」「第几秒画面是什么」「声音里提到过什么」都行 —— 我会先查数据再回答，查不到就说没有。'
    });
  }

  // ---------------- 启动 ----------------
  cfg = Object.assign(cfg, load(STORE.cfg, {}));
  messages = load(STORE.chat, []);
  updateModelInfo();

  loadData().then(function () {
    if (!messages.length) greet();
    else renderChat();
  }).catch(function (e) {
    chatEl.innerHTML = '<div class="msg"><div class="who">AI</div><div class="bubble">数据读取失败：' +
      esc(e.message) + '\n\n确认 server.js 还在运行，且 ../Vedio/video_intro 与 ../Sounds/sounds_res.txt 有内容。</div></div>';
  });
})();
