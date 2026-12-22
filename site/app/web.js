// LITE Social 웹 (설치 없음). 데스크톱 앱 화면(app.js)을 그대로 쓰고, app.js 가 부르는 /api/* 를 여기서 대신 처리한다.
// - 팔로워 분석: 이 브라우저 안에서만 읽는다 (follow.py 를 옮긴 것). 파일을 어디로도 보내지 않는다.
// - 미디어 링크: LITE Social 서버(Vercel, yt-dlp)에 확인 · 계획을 묻고, 파일은 브라우저 다운로드로 받는다 → 기기의 다운로드 폴더.
'use strict';
(function () {
  const API = (localStorage.getItem('ls_api') || 'https://lite-social-api.vercel.app').replace(/\/+$/, '');
  const IGKEY = 'ls_ig_session';
  const realFetch = window.fetch.bind(window);

  class PErr extends Error { constructor(m, need) { super(m); this.need = need; } }
  const json = (d, status = 200) => new Response(JSON.stringify(d), { status, headers: { 'Content-Type': 'application/json' } });

  // ======================= 팔로워 분석 (follow.py 이식) =======================
  const MAX_FILE = 50 * 1024 * 1024, MAX_ZIP_READ = 300 * 1024 * 1024, MAX_USERS = 1000000, MAX_RATIO = 200;
  const USER_RE = /^[a-z0-9._]{1,30}$/;
  const IG_HOSTS = new Set(['instagram.com', 'www.instagram.com', 'm.instagram.com']);
  const TH_HOSTS = new Set(['threads.net', 'www.threads.net', 'threads.com', 'www.threads.com']);
  const RESERVED = new Set(['p', 'reel', 'reels', 'tv', 'stories', 'explore', 'accounts', 'direct', 'about', 'legal', 'developer',
    'web', 'api', 'graphql', 'challenge', 'privacy', 'emails', 'session', 'ar', 'static', 'share']);
  const NEED = 'Instagram 앱 → 설정 → 계정 센터 → 내 정보와 권한 → 내 정보 다운로드 → "기기로 다운로드"에서 "팔로워 및 팔로잉"(Threads 는 Threads 정보)을 고르고 형식을 JSON 또는 HTML 로 받으세요. 받은 ZIP 을 그대로 넣거나, 안의 followers_1 · following 파일을 넣으면 돼요.';

  function normalize(name) {
    if (typeof name !== 'string') return null;
    const u = name.trim().replace(/^@+/, '').toLowerCase();
    if (!USER_RE.test(u) || u.startsWith('.') || u.endsWith('.') || u.includes('..')) return null;
    return u;
  }
  function userFromHref(href) {
    if (typeof href !== 'string' || href.length > 2048) return [null, null];
    let p; try { p = new URL(href.trim()); } catch (e) { return [null, null]; }
    if (p.protocol !== 'http:' && p.protocol !== 'https:') return [null, null];
    const host = p.hostname.toLowerCase();
    let segs = p.pathname.split('/').filter(Boolean).map((s) => { try { return decodeURIComponent(s); } catch (e) { return s; } });
    if (IG_HOSTS.has(host)) {
      if (segs[0] === '_u') segs = segs.slice(1);
      if (!segs.length || RESERVED.has(segs[0].toLowerCase())) return [null, null];
      return [normalize(segs[0]), 'instagram'];
    }
    if (TH_HOSTS.has(host)) {
      if (!segs.length || !segs[0].startsWith('@')) return [null, null];
      return [normalize(segs[0]), 'threads'];
    }
    return [null, null];
  }
  const SKIP_WORDS = ['request', 'close_friend', 'blocked', 'unfollowed', 'restricted', 'hide_story', 'removed_suggestion', 'dismissed', 'pending', 'hashtag'];
  function kindFromKey(key) {
    const k = key.toLowerCase();
    if (SKIP_WORDS.some((w) => k.includes(w))) return 'skip';
    if (k.includes('following')) return 'following';
    if (k.includes('follower')) return 'followers';
    return null;
  }
  const T_SKIP = ['request', 'close friend', 'blocked', 'unfollow', 'restricted', 'hide story', 'removed', 'pending', '요청', '친한 친구', '차단', '취소', '제한', '숨기', '삭제', 'リクエスト', '親しい友達', 'ブロック', '制限', 'solicitud', 'demande', 'anfrage'];
  const T_FOLLOWING = ['following', '팔로잉', '팔로우 중', 'フォロー中', 'seguidos', 'seguindo', 'abonnements', 'gefolgt', 'seguiti', '正在关注', '關注中'];
  const T_FOLLOWERS = ['followers', '팔로워', 'フォロワー', 'seguidores', 'abonnés', 'follower', '粉丝', '粉絲'];
  function kindFromTitle(title) {
    const t = (title || '').trim().toLowerCase();
    if (!t) return null;
    if (T_SKIP.some((w) => t.includes(w))) return 'skip';
    if (T_FOLLOWING.some((w) => t.includes(w))) return 'following';
    if (T_FOLLOWERS.some((w) => t.includes(w))) return 'followers';
    return null;
  }
  function entryUser(e) {
    if (!e || typeof e !== 'object' || Array.isArray(e)) return [null, null, null];
    const sld = e.string_list_data;
    const first = Array.isArray(sld) && sld[0] && typeof sld[0] === 'object' ? sld[0] : {};
    const href = first.href || e.href;
    const [hu, hsrc] = href ? userFromHref(href) : [null, null];
    const ts = typeof first.timestamp === 'number' ? first.timestamp : null;
    for (const c of [first.value, e.title, e.value]) {
      const u = typeof c === 'string' && c.trim() ? normalize(c) : null;
      if (u) return [u, hsrc, ts];
    }
    return [hu, hsrc, ts];
  }
  const looksLikeEntries = (l) => Array.isArray(l) && l.slice(0, 20).some((e) => e && typeof e === 'object' && Array.isArray(e.string_list_data));
  function parseJson(text, name) {
    let doc;
    try { doc = JSON.parse(text.replace(/^\uFEFF/, '')); } catch (e) { throw new PErr(`${name}: JSON 으로 읽을 수 없어요. 파일이 잘렸거나 다른 형식이에요.`); }
    const groups = [];
    if (Array.isArray(doc)) { if (looksLikeEntries(doc)) groups.push([null, null, doc]); }
    else if (doc && typeof doc === 'object') {
      for (const [k, v] of Object.entries(doc)) if (looksLikeEntries(v)) groups.push([kindFromKey(k), k.toLowerCase().startsWith('text_post_app') ? 'threads' : null, v]);
    }
    const out = [];
    for (let [kind, src, entries] of groups) {
      if (kind === 'skip') continue;
      const users = new Map(), srcs = new Set();
      for (const e of entries) {
        const [u, hs, ts] = entryUser(e);
        if (u) { users.set(u, ts); if (hs) srcs.add(hs); if (users.size > MAX_USERS) throw new PErr(`${name}: 계정이 너무 많아요.`); }
      }
      if (kind == null) kind = Array.isArray(doc) ? 'followers' : 'unknown';
      out.push({ source: src || (srcs.size === 1 && srcs.has('threads') ? 'threads' : 'instagram'), kind, users, file: name, note: '' });
    }
    return out;
  }
  function parseHtml(text, name) {
    const doc = new DOMParser().parseFromString(text, 'text/html');   // 스크립트 실행 · 외부 자원 요청 없음
    const users = new Map(), srcs = new Set();
    for (const a of doc.querySelectorAll('a[href]')) {
      const [u, s] = userFromHref(a.getAttribute('href'));
      if (u) { if (!users.has(u)) users.set(u, null); srcs.add(s); }
    }
    if (!users.size) return [];
    let kind = kindFromTitle(doc.title);
    if (kind == null) for (const hd of [...doc.querySelectorAll('h1, h2')].slice(0, 3)) { kind = kindFromTitle(hd.textContent); if (kind) break; }
    if (kind === 'skip') return [];
    return [{ source: srcs.size === 1 && srcs.has('threads') ? 'threads' : 'instagram', kind: kind || 'unknown', users, file: name, note: '' }];
  }
  function sniff(u8) {
    if (u8[0] === 0x50 && u8[1] === 0x4b && u8[2] === 3 && u8[3] === 4) return 'zip';
    let i = 0; if (u8[0] === 0xef && u8[1] === 0xbb && u8[2] === 0xbf) i = 3;
    while (i < u8.length && i < 512 && [32, 9, 13, 10].includes(u8[i])) i++;
    if (u8[i] === 0x7b || u8[i] === 0x5b) return 'json';
    if (u8[i] === 0x3c) return 'html';
    return null;
  }
  const dec = new TextDecoder('utf-8');
  function parseBytes(u8, name) {
    const k = sniff(u8);
    if (k === 'zip') return [];                     // ZIP 안의 ZIP 은 열지 않음
    if (u8.length > MAX_FILE) throw new PErr(`${name}: 파일이 50 MB 를 넘어요.`);
    if (k === 'json') return parseJson(dec.decode(u8), name);
    if (k === 'html') return parseHtml(dec.decode(u8), name);
    throw new PErr(`${name}: JSON · HTML · ZIP 파일이 아니에요.`);
  }

  // ---- ZIP: 필요한 항목만 잘라 읽는다 (큰 내보내기도 메모리에 다 올리지 않음) ----
  const rd = async (file, a, b) => new Uint8Array(await file.slice(a, b).arrayBuffer());
  async function inflateRaw(u8) {
    if (typeof DecompressionStream === 'undefined') throw new PErr('이 브라우저는 ZIP 을 풀 수 없어요. ZIP 을 풀어서 안의 JSON · HTML 파일을 넣어 주세요.');
    const s = new Blob([u8]).stream().pipeThrough(new DecompressionStream('deflate-raw'));
    const r = s.getReader(); const parts = []; let n = 0;
    for (;;) { const { done, value } = await r.read(); if (done) break; parts.push(value); n += value.length; if (n > MAX_FILE) { r.cancel(); throw new PErr('big'); } }
    const out = new Uint8Array(n); let o = 0; for (const p of parts) { out.set(p, o); o += p.length; }
    return out;
  }
  const candidate = (p) => { p = p.replace(/\\/g, '/').toLowerCase(); return /\.(json|html?)$/.test(p) && (p.includes('follow') || p.includes('/threads/') || p.includes('connections/')); };
  async function parseZip(file, name) {
    const size = file.size, tailLen = Math.min(size, 65557 + 20);
    const tail = await rd(file, size - tailLen, size), dv = new DataView(tail.buffer);
    let e = -1; for (let i = tail.length - 22; i >= 0; i--) if (dv.getUint32(i, true) === 0x06054b50) { e = i; break; }
    if (e < 0) throw new PErr(`${name}: ZIP 파일이 손상됐어요. 다시 내려받아 주세요.`);
    let count = dv.getUint16(e + 10, true), cdSize = dv.getUint32(e + 12, true), cdOff = dv.getUint32(e + 16, true);
    if ((cdOff === 0xffffffff || count === 0xffff) && e >= 20 && dv.getUint32(e - 20, true) === 0x07064b50) {   // ZIP64
      const z64 = Number(dv.getBigUint64(e - 12, true));
      const rec = await rd(file, z64, z64 + 56), d2 = new DataView(rec.buffer);
      count = Number(d2.getBigUint64(32, true)); cdSize = Number(d2.getBigUint64(40, true)); cdOff = Number(d2.getBigUint64(48, true));
    }
    if (count > 200000) throw new PErr(`${name}: ZIP 안 파일이 너무 많아요.`);
    const cd = await rd(file, cdOff, cdOff + cdSize), cv = new DataView(cd.buffer);
    const out = [], skipped = []; let p = 0, total = 0;
    for (let n = 0; n < count && p + 46 <= cd.length; n++) {
      if (cv.getUint32(p, true) !== 0x02014b50) break;
      const flags = cv.getUint16(p + 8, true), method = cv.getUint16(p + 10, true);
      let csize = cv.getUint32(p + 20, true), usize = cv.getUint32(p + 24, true);
      const nl = cv.getUint16(p + 28, true), xl = cv.getUint16(p + 30, true), cl = cv.getUint16(p + 32, true);
      let loff = cv.getUint32(p + 42, true);
      const fname = new TextDecoder(flags & 0x800 ? 'utf-8' : 'utf-8').decode(cd.subarray(p + 46, p + 46 + nl));
      if (csize === 0xffffffff || usize === 0xffffffff || loff === 0xffffffff) {          // ZIP64 추가 필드
        let q = p + 46 + nl; const end = q + xl;
        while (q + 4 <= end) {
          const id = cv.getUint16(q, true), sz = cv.getUint16(q + 2, true);
          if (id === 1) { let r = q + 4; if (usize === 0xffffffff) { usize = Number(cv.getBigUint64(r, true)); r += 8; } if (csize === 0xffffffff) { csize = Number(cv.getBigUint64(r, true)); r += 8; } if (loff === 0xffffffff) loff = Number(cv.getBigUint64(r, true)); }
          q += 4 + sz;
        }
      }
      p += 46 + nl + xl + cl;
      if (fname.endsWith('/') || !candidate(fname)) continue;
      if (flags & 1) { skipped.push(`${fname} (암호 걸림)`); continue; }
      if (usize > MAX_FILE) { skipped.push(`${fname} (50 MB 초과)`); continue; }
      if (csize && usize / csize > MAX_RATIO) { skipped.push(`${fname} (압축률 비정상)`); continue; }
      if (total + usize > MAX_ZIP_READ) throw new PErr(`${name}: 읽어야 할 데이터가 300 MB 를 넘어요. "팔로워 및 팔로잉"만 골라 다시 받아 주세요.`);
      try {
        const lh = await rd(file, loff, loff + 30), lv = new DataView(lh.buffer);
        const start = loff + 30 + lv.getUint16(26, true) + lv.getUint16(28, true);
        const raw = await rd(file, start, start + csize);
        const data = method === 0 ? raw : method === 8 ? await inflateRaw(raw) : null;
        if (!data) { skipped.push(`${fname} (지원 안 하는 압축)`); continue; }
        total += data.length;
        out.push(...parseBytes(data, fname.split('/').pop()));
      } catch (err) { skipped.push(`${fname} (${err.message === 'big' ? '50 MB 초과' : '읽을 수 없음'})`); }
    }
    for (const s of out) s.note = `${name} 안`;
    return [out, skipped];
  }
  async function parseFile(file, name) {
    if (!file.size) throw new PErr(`${name}: 빈 파일이에요.`);
    const head = await rd(file, 0, 4);
    if (sniff(head) === 'zip') return parseZip(file, name);
    if (file.size > MAX_FILE) throw new PErr(`${name}: JSON · HTML 파일은 50 MB 까지 받아요.`);
    return [parseBytes(new Uint8Array(await file.arrayBuffer()), name), []];
  }
  const toWire = (sets) => sets.map((s) => ({ source: s.source, kind: s.kind, file: s.file, note: s.note, users: [...s.users.entries()] }));
  function compare(sets) {
    const by = {};
    for (const s of sets || []) {
      const src = s.source === 'threads' ? 'threads' : 'instagram';
      if (s.kind !== 'followers' && s.kind !== 'following') continue;
      const d = by[src] || (by[src] = { followers: new Map(), following: new Map(), files: { followers: [], following: [] } });
      for (const it of s.users || []) {
        if (!Array.isArray(it) || !it.length) continue;
        const u = normalize(it[0]); if (u) d[s.kind].set(u, typeof it[1] === 'number' ? it[1] : null);
      }
      d.files[s.kind].push(String(s.file || '').slice(0, 200));
    }
    const out = {};
    for (const [src, d] of Object.entries(by)) {
      const fol = d.followers, ing = d.following;
      const missing = ['followers', 'following'].filter((k) => !d.files[k].length);
      const res = { followers: fol.size, following: ing.size, missing, files: d.files };
      if (!missing.length) {
        const nb = [...ing.entries()].filter(([u]) => !fol.has(u)).map(([u, t]) => ({ username: u, url: `https://www.instagram.com/${u}/`, followed_at: t }));
        nb.sort((a, b) => (a.username < b.username ? -1 : 1));
        res.not_back = nb; res.mutual = [...ing.keys()].filter((u) => fol.has(u)).length; res.fans = [...fol.keys()].filter((u) => !ing.has(u)).length;
      }
      out[src] = res;
    }
    return out;
  }

  // ======================= 미디어 링크 (서버 + 브라우저 다운로드) =======================
  const jobs = []; let seq = 0;
  async function server(path, body) {
    const headers = { 'Content-Type': 'application/json' };
    const ig = localStorage.getItem(IGKEY); if (ig) headers['X-IG-Session'] = ig;
    let r;
    try { r = await realFetch(API + path, { method: 'POST', headers, body: JSON.stringify(body) }); }
    catch (e) { throw new Error('LITE Social 서버에 연결하지 못했어요. 인터넷 연결을 확인하고 다시 시도하세요.'); }
    let d = {}; try { d = await r.json(); } catch (e) { /* */ }
    if (!r.ok || d.ok === false) throw new Error(d.error || (r.status === 504 ? '서버가 시간 안에 답하지 못했어요. 잠시 뒤 다시 시도하세요.' : `서버 오류 (${r.status})`));
    return d;
  }
  // 브라우저 다운로드로 넘김 (attachment 응답 → 페이지는 그대로, 파일은 다운로드 폴더로)
  function hand(url) {
    const f = document.createElement('iframe');
    f.style.display = 'none'; f.src = url; document.body.append(f);
    setTimeout(() => f.remove(), 10 * 60 * 1000);
  }
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  async function startJob(b) {
    const job = { id: String(++seq), name: (b.filename || b.title || b.url || '').slice(0, 120) || '내려받기', url: b.url, state: 'queued', got: 0, total: 0, phase: '서버에서 파일 찾는 중', error: '', paths: [] };
    jobs.unshift(job);
    (async () => {
      try {
        const d = await server('/api/plan', { url: b.url, option: b.option || 'best', filename: b.filename || '', playlist: !!b.playlist });
        if (job.state === 'canceled') return;
        job.state = 'running'; job.total = d.files.length;
        if (d.files.length === 1) job.name = d.files[0].name;
        else job.name = `${(b.filename || b.title || '').slice(0, 80) || d.files[0].name} · ${d.files.length}개`;
        for (const [i, f] of d.files.entries()) {
          if (job.state === 'canceled') return;
          job.phase = d.files.length > 1 ? `브라우저로 넘기는 중 (${i + 1}/${d.files.length})` : '브라우저로 넘기는 중';
          hand(`${API}/api/dl?t=${encodeURIComponent(f.t)}`);
          job.got = i + 1;
          await sleep(d.files.length > 1 ? 1500 : 300);
        }
        job.state = 'done';
        job.phase = '브라우저 다운로드 목록에서 진행 상황을 볼 수 있어요 (PC: Ctrl+J). 다운로드 폴더에 저장돼요';
      } catch (e) { if (job.state !== 'canceled') { job.state = 'failed'; job.error = e.message; job.phase = ''; } }
    })();
    return job;
  }
  const wire = (j) => ({ ...j, got: null, total: null });   // 크기 칸은 app.js 가 MB 로 보여 주므로 비움

  // ======================= /api/* 대신 처리 =======================
  async function route(path, method, init) {
    const body = method === 'POST' && init && typeof init.body === 'string' ? JSON.parse(init.body || '{}') : {};
    switch (path) {
      case '/api/state':
        return { ok: true, remote: false, phone: null, jobs: jobs.map(wire), settings: { folder: '이 기기의 다운로드 폴더', cookies: '' } };
      case '/api/follow/parse': {
        const file = init.body, name = decodeURIComponent((init.headers && init.headers['X-Name']) || file.name || 'upload').slice(0, 120);
        try { const [sets, skipped] = await parseFile(file, name); return { ok: true, sets: toWire(sets), skipped }; }
        catch (e) { return [{ ok: false, error: e.message, need: e instanceof PErr ? NEED : '' }, 400]; }
      }
      case '/api/follow/compare':
        return { ok: true, result: compare(body.sets) };
      case '/api/media/check':
        return server('/api/check', { url: body.url });
      case '/api/media/download':
        return { ok: true, job: wire(await startJob(body)) };
      case '/api/media/jobs':
        return { ok: true, jobs: jobs.map(wire) };
      case '/api/media/cancel': { const j = jobs.find((x) => x.id === String(body.id)); if (j && ['queued', 'running'].includes(j.state)) j.state = 'canceled'; return { ok: true }; }
      case '/api/media/clear': for (let i = jobs.length - 1; i >= 0; i--) if (!['queued', 'running'].includes(jobs[i].state)) jobs.splice(i, 1); return { ok: true };
      case '/api/settings': {
        const v = (document.querySelector('#set-igsession')?.value || '').trim().replace(/^sessionid=/i, '').split(';')[0].trim();
        if (v) localStorage.setItem(IGKEY, v); else localStorage.removeItem(IGKEY);
        return { ok: true, settings: { folder: '이 기기의 다운로드 폴더', cookies: '' } };
      }
      case '/api/open-folder':
        if (typeof toast === 'function') toast('받은 파일은 다운로드 폴더에 있어요 (PC: Ctrl+J 로 열기)');
        return { ok: true };
      default:
        return [{ ok: false, error: '웹에서는 쓰지 않는 기능이에요.' }, 404];
    }
  }
  window.fetch = async function (input, init = {}) {
    const url = typeof input === 'string' ? input : input.url;
    if (!url.startsWith('/api/')) return realFetch(input, init);
    try {
      const r = await route(url.split('?')[0], (init.method || 'GET').toUpperCase(), init);
      return Array.isArray(r) ? json(r[0], r[1]) : json(r);
    } catch (e) { return json({ ok: false, error: e.message }, 500); }
  };

  // ---- 화면 다듬기 (app.js 실행 뒤) ----
  document.addEventListener('DOMContentLoaded', () => {
    const inp = document.querySelector('#set-igsession');
    if (inp) inp.value = localStorage.getItem(IGKEY) || '';
    document.querySelector('#ig-clear')?.addEventListener('click', () => {
      localStorage.removeItem(IGKEY); inp.value = ''; const m = document.querySelector('#set-msg'); m.textContent = '지웠어요'; m.style.color = '';
    });
    document.querySelector('#settings-form')?.addEventListener('submit', () => {
      setTimeout(() => { const m = document.querySelector('#set-msg'); if (m.textContent === '저장했어요') m.textContent = localStorage.getItem(IGKEY) ? 'Instagram 로그인을 저장했어요 (이 브라우저에만)' : '비워 뒀어요 (공개 게시물만)'; }, 50);
    });
  });
})();
