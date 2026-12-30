'use strict';
/* github.io 화면: 화면은 PC 화면과 같고, /api/... 요청만 Supabase 에 올라온 데이터로 답한다.
   아래 주소와 키는 공개해도 되는 값이다. 데이터는 DB 규칙(RLS) 때문에 허용된 계정만 읽을 수 있다. */
(() => {
  const local = ['localhost', '127.0.0.1'].includes(location.hostname);
  const URL_ = (local && localStorage.getItem('sw_cloud_url')) || 'https://upnvgvmgcvucclwiqgam.supabase.co';
  const KEY = 'sb_publishable_lvLDHFQ4gWwizXwQl_7D1Q_HLgE1qJq';
  const SKEY = 'sw_cloud_session';
  const realFetch = window.fetch.bind(window);

  let session = JSON.parse(localStorage.getItem(SKEY) || 'null');
  const saveSession = (j) => {
    session = { access: j.access_token, refresh: j.refresh_token, uid: j.user.id, exp: Date.now() + (j.expires_in - 120) * 1000 };
    localStorage.setItem(SKEY, JSON.stringify(session));
  };
  const logout = () => { localStorage.removeItem(SKEY); location.reload(); };
  const auth = async (grant, body) => {
    const r = await realFetch(`${URL_}/auth/v1/token?grant_type=${grant}`, {
      method: 'POST', headers: { apikey: KEY, 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (!r.ok) throw Object.assign(new Error('auth'), { status: r.status });
    saveSession(await r.json());
  };

  let refreshing = null;
  async function rest(path, opt = {}) {
    if (Date.now() > session.exp) {
      refreshing = refreshing || auth('refresh_token', { refresh_token: session.refresh })
        .catch((e) => { if (e.status === 400 || e.status === 401) logout(); throw e; })
        .finally(() => { refreshing = null; });
      await refreshing;
    }
    const r = await realFetch(`${URL_}/rest/v1/${path}`, {
      ...opt, headers: { apikey: KEY, Authorization: `Bearer ${session.access}`, 'Content-Type': 'application/json', ...(opt.headers || {}) } });
    if (!r.ok) throw new Error('연결 오류 ' + r.status);
    const t = await r.text();
    return t ? JSON.parse(t) : null;
  }

  // 자주 보는 값은 바뀐 것만 2.5초마다 한 번에 받아 둔다
  const cache = {};
  let since = '', beat = '', beatSeen = 0, syncing = null;
  const stale = () => !beatSeen || Date.now() - beatSeen > 45000;
  async function pull() {
    const filter = since ? `&updated_at=gt.${encodeURIComponent(since)}` : '';
    const rows = await rest(`stockwatch_state?select=key,data,updated_at&key=in.(lease,live,picks,alerts)${filter}`);
    for (const row of rows) {
      cache[row.key] = row.data;
      cache[row.key + '@'] = Date.parse(row.updated_at);
      if (row.key === 'lease' && row.updated_at !== beat) {
        // 처음에는 서버 시각으로, 이후에는 바뀐 것을 본 시각으로 살아 있는지 판단 (기기 시계가 달라도 됨)
        beatSeen = beat ? Date.now() : Math.min(Date.now(), Date.parse(row.updated_at) + 45000);
        beat = row.updated_at;
      }
      if (row.updated_at > since) since = row.updated_at;
    }
  }
  const ready = () => {
    syncing = syncing || pull().finally(() => setTimeout(() => { syncing = null; }, 2500));
    return syncing;
  };

  const one = async (key) => {
    const rows = await rest(`stockwatch_state?select=data&key=eq.${encodeURIComponent(key)}`);
    return rows.length ? rows[0].data : null;
  };
  const reply = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
  const fail = (msg, status = 503) => reply({ error: msg }, status);
  const NOT_HERE = 'PC 화면에서만 볼 수 있어요';
  const NO_DATA = '아직 PC에서 올라온 자료가 없어요';

  async function handle(path, q, opt) {
    const method = (opt.method || 'GET').toUpperCase();
    await ready();
    const live = cache.live;
    if (path === 'settings' && method === 'POST') {
      const body = JSON.parse(opt.body || '{}');
      await rest('stockwatch_state?on_conflict=user_id,key', {
        method: 'POST', headers: { Prefer: 'resolution=merge-duplicates,return=minimal' },
        body: JSON.stringify({ user_id: session.uid, key: 'cmd_settings', data: { ...body, ts: Date.now() } }) });
      if (live) Object.assign(live.portfolio.settings, body);
      return reply({ ...(live ? live.portfolio.settings : {}), ...body });
    }
    if (method !== 'GET') return fail('PC 화면에서만 바꿀 수 있어요', 400);
    if (path === 'account/overview') return live ? reply(live.overview) : fail(NO_DATA);
    if (path === 'portfolio') return live ? reply(live.portfolio) : fail(NO_DATA);
    if (path === 'daytrade') return cache.picks ? reply(cache.picks[q.get('market')]) : fail(NO_DATA);
    if (path === 'live') return live && !stale() ? reply({ prices: live.prices }) : fail('PC가 꺼져 있어요');
    if (path === 'alerts') {
      if (stale()) return fail('PC가 꺼져 있어요');
      const a = cache.alerts || { alerts: [], age: 0, interval_sec: 60, auto_watch: true };
      return reply({ ...a, age: 0 });
    }
    if (path === 'fx') return reply({ usdkrw: live && live.overview.fx ? live.overview.fx.mid : null });
    if (path === 'history') {
      const tf = q.get('tf');
      if (tf !== '5' && tf !== 'D') return fail('여기서는 5분봉과 일봉만 볼 수 있어요', 404);
      const d = await one(`chart:${q.get('symbol')}:${tf}`);
      return d ? reply(d) : fail('보유 종목과 추천 후보의 그래프만 볼 수 있어요', 404);
    }
    if (path === 'quote' || path === 'score') {
      const d = await one(`${path}:${q.get('symbol')}`);
      return d ? reply(d) : fail(NOT_HERE, 404);
    }
    if (path === 'names') return reply({});
    return fail(NOT_HERE, 404);
  }

  const never = new Promise(() => {});
  window.fetch = (input, opt = {}) => {
    const u = typeof input === 'string' ? input : input.url;
    if (!u.startsWith('/api/')) return realFetch(input, opt);
    if (!session) return never;
    const url = new URL(u, location.origin);
    return handle(url.pathname.slice(5), url.searchParams, opt).catch((e) => fail(e.message));
  };

  // 화면: 자세히 보기(PC 전용 기능)는 숨기고, 로그인 전에는 가린다
  document.head.insertAdjacentHTML('beforeend', '<style>#mode{display:none!important}</style>');
  if (session) {
    document.body.insertAdjacentHTML('beforeend',
      '<button id="logout" style="position:fixed;right:10px;bottom:10px;z-index:900;background:#26262d;color:#aaa;border:0;border-radius:10px;padding:6px 10px;font-size:12px;cursor:pointer">로그아웃</button>');
    document.getElementById('logout').onclick = logout;
    ready().catch(() => {});
    return;
  }
  const field = 'padding:14px;border-radius:12px;border:1px solid #333;background:#1c1c22;color:#fff;font-size:16px';
  document.body.insertAdjacentHTML('afterbegin', `
    <div id="login" style="position:fixed;inset:0;z-index:100000;background:#101013;display:flex;align-items:center;justify-content:center">
      <form id="loginForm" style="display:flex;flex-direction:column;gap:12px;width:min(320px,86vw)">
        <h2 style="margin:0 0 8px;text-align:center;color:#fff">StockWatch</h2>
        <input id="loginId" type="email" required placeholder="이메일" autocomplete="username" style="${field}">
        <input id="loginPw" type="password" required placeholder="비밀번호" autocomplete="current-password" style="${field}">
        <button type="submit" style="padding:14px;border:0;border-radius:12px;background:#3182f6;color:#fff;font-size:16px;cursor:pointer">로그인</button>
        <div id="loginErr" style="min-height:20px;text-align:center;color:#f04452"></div>
      </form>
    </div>`);
  document.getElementById('loginForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const err = document.getElementById('loginErr');
    err.textContent = '';
    try {
      await auth('password', { email: document.getElementById('loginId').value.trim(), password: document.getElementById('loginPw').value });
      const mine = await rest('stockwatch_members?select=user_id');
      if (!mine.length) { localStorage.removeItem(SKEY); session = null; err.textContent = 'StockWatch를 볼 수 있게 등록되지 않은 계정이에요'; return; }
      location.reload();
    } catch (x) {
      session = null; localStorage.removeItem(SKEY);
      err.textContent = x.status === 400 ? '이메일 또는 비밀번호가 달라요' : '연결할 수 없어요. 잠시 뒤 다시 해 주세요';
    }
  });
})();
