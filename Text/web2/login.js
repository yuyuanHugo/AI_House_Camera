(function () {
  'use strict';
  var form = document.getElementById('loginForm');
  var errBox = document.getElementById('errBox');
  var btn = document.getElementById('submitBtn');

  // 跟随主界面主题
  try {
    if (localStorage.getItem('ta2.theme') === 'dark') document.body.classList.add('dark');
  } catch (e) {}

  function showErr(msg) {
    errBox.textContent = msg;
    errBox.classList.remove('hidden');
  }

  // 如果已经登录，直接进主界面
  fetch('api/me').then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
    .then(function (res) {
      if (res.ok && res.j && res.j.user) location.replace('/');
    }).catch(function () {});

  /* ---- Cookie / 本地存储提示（登录页同样会写凭证）---- */
  var COOKIE_KEY = 'ta2.cookieAck';
  var COOKIE_DAYS = 7;

  function cookieAcked() {
    try {
      var t = Number(localStorage.getItem(COOKIE_KEY) || 0);
      return !!t && (Date.now() - t) < COOKIE_DAYS * 86400000;
    } catch (e) { return false; }
  }

  // 整行横幅：量高度后把页面内容顶上去
  function cookieShow(bar) {
    bar.classList.remove('hidden');
    document.body.classList.add('cookie-open');
    var sync = function () {
      document.documentElement.style.setProperty('--cookie-h', bar.offsetHeight + 'px');
    };
    sync();
    setTimeout(sync, 260);
    window.addEventListener('resize', sync);
  }
  function cookieHide(bar) {
    bar.classList.add('hidden');
    document.body.classList.remove('cookie-open');
    document.documentElement.style.removeProperty('--cookie-h');
  }

  function initCookieNotice() {
    var bar = document.getElementById('cookieBar');
    if (!bar) return;

    document.getElementById('cookieAccept').addEventListener('click', function () {
      try { localStorage.setItem(COOKIE_KEY, String(Date.now())); } catch (e) {}
      cookieHide(bar);
    });

    document.getElementById('cookieReject').addEventListener('click', function () {
      try { localStorage.removeItem(COOKIE_KEY); } catch (e) {}
      cookieHide(bar);
      try { location.replace('about:blank'); } catch (e) {}
      setTimeout(function () {
        try { document.documentElement.innerHTML = '<head><title></title></head><body></body>'; } catch (e) {}
      }, 300);
    });

    fetch('api/cookie-notice').then(function (r) { return r.json(); }).then(function (j) {
      if (!j || j.enabled === false || cookieAcked()) return;
      COOKIE_DAYS = Number(j.ackDays) || 7;
      document.getElementById('cookieTitle').textContent = j.title || '本地存储与 Cookie 说明';
      document.getElementById('cookieBody').textContent = j.text || '';
      cookieShow(bar);
    }).catch(function () {});
  }

  initCookieNotice();

  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    errBox.classList.add('hidden');
    var username = document.getElementById('username').value.trim();
    var password = document.getElementById('password').value;
    var remember = document.getElementById('remember').checked;
    if (!username || !password) { showErr('请填写用户名和密码'); return; }

    btn.disabled = true;
    btn.textContent = '登录中…';
    fetch('api/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: username, password: password, remember: remember })
    }).then(function (r) { return r.json().then(function (j) { return { status: r.status, j: j }; }); })
      .then(function (res) {
        if (res.status === 200 && res.j && res.j.ok) {
          location.replace('/');
          return;
        }
        showErr((res.j && res.j.error) || '登录失败');
        btn.disabled = false;
        btn.textContent = '登录';
      })
      .catch(function (e) {
        showErr('请求失败：' + e.message);
        btn.disabled = false;
        btn.textContent = '登录';
      });
  });
})();
