// LITE Social 화면. 파일 내용 · 아이디는 textContent 로만 넣는다(innerHTML 안 씀).
'use strict';
const $ = (s) => document.querySelector(s);
const USER_RE = /^[a-z0-9._]{1,30}$/;

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'style') el.style.cssText = v;   // CSP 가 style 속성을 막으므로 CSSOM 으로
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) el.append(c.nodeType ? c : String(c));
  return el;
}
const SVG = 'http://www.w3.org/2000/svg';
function icon(d) {
  const s = document.createElementNS(SVG, 'svg');
  s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('class', 'ico'); s.setAttribute('aria-hidden', 'true');
  for (const p of [].concat(d)) { const e = document.createElementNS(SVG, 'path'); e.setAttribute('d', p); s.append(e); }
  return s;
}
const I = {
  out: ['M14 4h6v6', 'M20 4l-9 9', 'M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5'],
  copy: ['M9 9h11v11H9z', 'M5 15H4V4h11v1'],
  x: ['M6 6l12 12', 'M18 6 6 18'],
  down: ['M12 4v11', 'M7 10l5 5 5-5', 'M5 20h14'],
  folder: ['M3 7a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z'],
};

async function api(path, body, opt = {}) {
  const init = body === undefined ? {} : {
    method: 'POST', headers: { 'X-LS': '1', 'Content-Type': opt.raw ? 'application/octet-stream' : 'application/json', ...(opt.headers || {}) },
    body: opt.raw ? body : JSON.stringify(body),
  };
  let r;
  try { r = await fetch(path, init); } catch (e) { throw Object.assign(new Error('앱 서버에 연결할 수 없어요. LITE Social 이 켜져 있는지 확인하세요.'), { net: true }); }
  let d = {};
  try { d = await r.json(); } catch (e) { /* 빈 응답 */ }
  if (!r.ok || d.ok === false) throw Object.assign(new Error(d.error || `요청 실패 (${r.status})`), { need: d.need, status: r.status });
  return d;
}

let toastT;
function toast(msg) {
  const t = $('#toast'); t.textContent = msg; t.hidden = false;
  clearTimeout(toastT); toastT = setTimeout(() => { t.hidden = true; }, 2200);
}
async function copyText(text, what) {
  try { await navigator.clipboard.writeText(text); }
  catch (e) {
    const ta = h('textarea', { style: 'position:fixed;opacity:0' }); ta.value = text; document.body.append(ta); ta.select();
    document.execCommand('copy'); ta.remove();
  }
  toast(`${what} 복사했어요`);
}
const fmtN = (n) => Number(n).toLocaleString('ko-KR');
const fmtMB = (n) => n == null ? '?' : n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`;
function fmtDate(ts) {
  if (!ts) return '';
  const d = new Date(ts * 1000);
  return `${d.getFullYear()}.${String(d.getMonth() + 1).padStart(2, '0')}.${String(d.getDate()).padStart(2, '0')}`;
}
// 아이디를 다시 검사한 뒤에만 프로필 주소를 만든다. 서버 · 파일이 준 주소는 쓰지 않는다
function profileUrl(u) {
  const n = String(u || '').toLowerCase();
  if (!USER_RE.test(n) || n.startsWith('.') || n.endsWith('.') || n.includes('..')) return null;
  return `https://www.instagram.com/${n}/`;
}

// ---- 탭 ----
const tabs = [...document.querySelectorAll('.tabs a')];
function showTab(name) {
  for (const t of tabs) {
    const on = t.dataset.tab === name;
    t.setAttribute('aria-selected', on); t.tabIndex = on ? 0 : -1;
    $(`#view-${t.dataset.tab}`).hidden = !on;
  }
  history.replaceState(null, '', name === 'media' ? '#media' : '#');
  if (name === 'media') pollJobs();
}
tabs.forEach((t, i) => {
  t.addEventListener('click', () => showTab(t.dataset.tab));
  t.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') { const n = tabs[(i + (e.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length]; n.focus(); showTab(n.dataset.tab); }
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); showTab(t.dataset.tab); }
  });
});

// =========================== 팔로워 분석 ===========================
const SRC = { instagram: 'Instagram', threads: 'Threads' };
const KIND = { followers: '팔로워', following: '팔로잉', unknown: '종류 모름' };
const F = { files: [], result: null, source: null, q: '', sort: 'name', shown: 300, busy: 0 };
let fileSeq = 0;

function addFiles(list) {
  for (const file of list) {
    const f = { id: ++fileSeq, name: file.name, size: file.size, state: 'busy', sets: [], skipped: [], error: '', need: '' };
    F.files.push(f);
    parseFile(f, file);
  }
  renderFiles(); renderResult();
}

async function parseFile(f, file) {
  F.busy++;
  try {
    const d = await api('/api/follow/parse', file, { raw: true, headers: { 'X-Name': encodeURIComponent(file.name) } });
    f.sets = d.sets; f.skipped = d.skipped || []; f.state = 'ok';
  } catch (e) {
    f.state = 'err'; f.error = e.message; f.need = e.need || '';
  }
  F.busy--;
  renderFiles();
  await compare();
}

async function compare() {
  const sets = F.files.filter((f) => f.state === 'ok').flatMap((f) => f.sets);
  if (!sets.some((s) => s.kind === 'followers' || s.kind === 'following')) { F.result = null; renderResult(); return; }
  try {
    const d = await api('/api/follow/compare', { sets });
    F.result = d.result;
    if (!F.source || !F.result[F.source]) F.source = F.result.instagram ? 'instagram' : Object.keys(F.result)[0];
  } catch (e) { F.result = { error: e.message }; }
  renderResult();
}

function renderFiles() {
  const ul = $('#file-list'); ul.replaceChildren();
  for (const f of F.files) {
    const li = h('li', { class: 'file' },
      h('div', { class: 'file-name' }, h('b', { title: f.name }, f.name), h('span', { class: 'faint small num' }, fmtMB(f.size)),
        h('button', { class: 'btn btn--ghost btn--sm', type: 'button', 'aria-label': `${f.name} 빼기`, title: '빼기',
          onclick: () => { F.files = F.files.filter((x) => x !== f); renderFiles(); compare(); } }, icon(I.x))));
    if (f.state === 'busy') li.append(h('div', { class: 'file-busy row' }, h('i', { class: 'spin' }), '읽는 중'));
    if (f.state === 'err') li.append(h('div', { class: 'file-err' }, f.error));
    if (f.state === 'ok') {
      const box = h('div', { class: 'file-sets' });
      for (const s of f.sets) {
        const label = `${SRC[s.source] || s.source} · `;
        let kindEl;
        if (s.kind === 'unknown' || s.assigned) {
          kindEl = h('select', { 'aria-label': '이 목록의 종류', onchange: (e) => { s.kind = e.target.value; s.assigned = true; compare(); } },
            h('option', { value: 'unknown' }, '종류 고르기'), h('option', { value: 'followers' }, '팔로워'), h('option', { value: 'following' }, '팔로잉'));
          kindEl.value = s.kind;
        } else kindEl = KIND[s.kind];
        box.append(h('div', { class: 'set' }, label, kindEl, h('span', { class: 'num' }, `${fmtN(s.users.length)}명`)));
      }
      li.append(box);
      if (f.sets.some((s) => s.kind === 'unknown' && !s.assigned)) li.append(h('div', { class: 'small muted' }, '제목으로 종류를 알 수 없어요. 팔로워인지 팔로잉인지 골라 주세요'));
      if (f.skipped.length) li.append(h('div', { class: 'small faint' }, `건너뜀: ${f.skipped.join(', ')}`));
    }
    ul.append(li);
  }
  $('#clear-files').hidden = !F.files.length;
}

function renderResult() {
  const box = $('#result'); box.replaceChildren();
  const errs = F.files.filter((f) => f.state === 'err');
  if (!F.files.length) return box.append(emptyState());
  if (F.busy && !F.result) {
    box.append(h('div', { class: 'empty' }, h('div', { class: 'row' }, h('i', { class: 'spin' }), h('b', {}, '파일을 읽는 중이에요')),
      h('p', { class: 'small' }, '큰 ZIP 은 몇 초 걸릴 수 있어요. 필요한 팔로워 · 팔로잉 파일만 읽어요.')));
    return;
  }
  if (errs.length && !F.result) {
    const need = errs.find((f) => f.need)?.need;
    box.append(h('div', { class: 'notice notice--bad' }, h('b', {}, '목록을 읽지 못했어요'),
      ...errs.map((f) => h('p', {}, f.error)), need ? h('p', {}, need) : null));
    return;
  }
  if (!F.result) {
    box.append(h('div', { class: 'notice' }, h('b', {}, '팔로워인지 팔로잉인지 정해 주세요'), h('p', {}, '왼쪽 목록에서 각 파일의 종류를 고르면 분석해요.')));
    return;
  }
  if (F.result.error) { box.append(h('div', { class: 'notice notice--bad' }, h('b', {}, '분석하지 못했어요'), h('p', {}, F.result.error))); return; }

  const srcs = Object.keys(F.result);
  if (srcs.length > 1) {
    box.append(h('div', { class: 'src-tabs', role: 'group', 'aria-label': '서비스' }, ...srcs.map((s) =>
      h('button', { type: 'button', 'aria-pressed': String(s === F.source), onclick: () => { F.source = s; F.shown = 300; renderResult(); } }, SRC[s] || s))));
  }
  const r = F.result[F.source];
  if (r.missing.length) {
    const need = r.missing.map((k) => KIND[k]).join(' · ');
    box.append(h('div', { class: 'notice' }, h('b', {}, `${SRC[F.source]} ${need} 목록이 더 필요해요`),
      h('p', {}, `지금 넣은 것: 팔로워 ${fmtN(r.followers)}명 · 팔로잉 ${fmtN(r.following)}명. `
        + (r.missing.includes('followers') ? 'followers_1(여러 개면 _2, _3 …) 파일' : 'following 파일')
        + `을 넣어 주세요. 계정 센터 → 내 정보 다운로드 → "팔로워 및 팔로잉"에 들어 있어요.`)));
    return;
  }
  box.append(ledger(r), balance(r), peopleList(r));
  if (errs.length) box.append(h('p', { class: 'caveat' }, `읽지 못한 파일 ${errs.length}개는 빼고 계산했어요.`));
}

function emptyState() {
  return h('div', { class: 'empty' },
    h('h1', {}, '나를 팔로우하지 않는 계정을 찾아요'),
    h('p', {}, 'Instagram · Threads 에서 직접 내려받은 계정 데이터로 계산해요. 로그인하지 않고, 파일은 이 기기 밖으로 나가지 않아요.'),
    h('ol', { class: 'steps' },
      h('li', {}, h('i', {}, '01'), h('span', {}, '계정 센터 → 내 정보 다운로드에서 "팔로워 및 팔로잉"을 JSON 또는 HTML 로 요청')),
      h('li', {}, h('i', {}, '02'), h('span', {}, '받은 ZIP 이나 followers_1 · following 파일을 왼쪽에 넣기')),
      h('li', {}, h('i', {}, '03'), h('span', {}, '아이디를 누르면 그 계정의 Instagram 프로필이 새 탭으로 열려요'))));
}

function ledger(r) {
  const cell = (label, n, key) => h('div', { class: key ? 'key' : '' }, h('span', {}, label), h('b', {}, fmtN(n)));
  return h('div', { class: 'ledger' }, cell('팔로워', r.followers), cell('팔로잉', r.following), cell('맞팔로우', r.mutual),
    cell('나를 팔로우하지 않음', r.not_back.length, true));
}

function balance(r) {
  const total = r.mutual + r.not_back.length + r.fans || 1;
  const seg = (cls, n, label) => h('i', { class: cls, style: `width:${(n / total * 100).toFixed(3)}%`, title: `${label} ${fmtN(n)}명` });
  return h('div', { class: 'balance' },
    h('div', { class: 'bar', role: 'img', 'aria-label': `맞팔로우 ${r.mutual}명, 나만 팔로우 ${r.not_back.length}명, 나를만 팔로우 ${r.fans}명` },
      seg('b-mut', r.mutual, '맞팔로우'), seg('b-nb', r.not_back.length, '나만 팔로우'), seg('b-fan', r.fans, '상대만 팔로우')),
    h('div', { class: 'legend' },
      h('span', {}, h('i', { style: 'background:var(--ink-2)' }), `맞팔로우 ${fmtN(r.mutual)}`),
      h('span', {}, h('i', { style: 'background:var(--yellow)' }), `내가 팔로우만 ${fmtN(r.not_back.length)}`),
      h('span', {}, h('i', { style: 'background:var(--line-2)' }), `상대가 팔로우만 ${fmtN(r.fans)}`)));
}

function visible(r) {
  const q = F.q.trim().toLowerCase().replace(/^@/, '');
  let list = q ? r.not_back.filter((x) => x.username.includes(q)) : r.not_back.slice();
  if (F.sort === 'new') list.sort((a, b) => (b.followed_at || 0) - (a.followed_at || 0));
  else if (F.sort === 'old') list.sort((a, b) => (a.followed_at || Infinity) - (b.followed_at || Infinity));
  else list.sort((a, b) => a.username.localeCompare(b.username));
  return list;
}

function peopleList(r) {
  const wrap = h('div', {});
  if (!r.not_back.length) {
    wrap.append(h('div', { class: 'notice', style: 'border-left-color:var(--ok)' }, h('b', {}, '모두 맞팔로우하고 있어요'),
      h('p', {}, `팔로잉 ${fmtN(r.following)}명이 모두 나를 팔로우해요.`)));
    return wrap;
  }
  const hasTime = r.not_back.some((x) => x.followed_at);
  const search = h('input', { class: 'inp', type: 'search', placeholder: '아이디 찾기', 'aria-label': '아이디 찾기', value: F.q, spellcheck: 'false' });
  const sort = h('select', { class: 'inp', 'aria-label': '정렬' }, h('option', { value: 'name' }, '이름순'),
    hasTime ? h('option', { value: 'new' }, '최근 팔로우한 순') : null, hasTime ? h('option', { value: 'old' }, '오래전 팔로우한 순') : null);
  sort.value = F.sort;
  const count = h('span', { class: 'count num' });
  const copyBtn = h('button', { class: 'btn', type: 'button' }, icon(I.copy), '목록 복사');
  const ul = h('ul', { class: 'people' });
  const more = h('div', { class: 'more' });
  const draw = () => {
    const list = visible(r);
    count.textContent = F.q ? `${fmtN(list.length)} / ${fmtN(r.not_back.length)}명` : `${fmtN(list.length)}명`;
    ul.replaceChildren();
    list.slice(0, F.shown).forEach((p, i) => {
      const url = profileUrl(p.username);
      if (!url) return;
      ul.append(h('li', {},
        h('span', { class: 'n' }, i + 1),
        h('a', { href: url, target: '_blank', rel: 'noopener noreferrer', title: `${url} 열기` }, `@${p.username}`, icon(I.out)),
        p.followed_at ? h('time', { datetime: new Date(p.followed_at * 1000).toISOString(), title: '내가 팔로우한 날' }, fmtDate(p.followed_at)) : h('time', {}, ''),
        h('button', { class: 'btn btn--ghost btn--sm copy1', type: 'button', 'aria-label': `${p.username} 복사`, title: '아이디 복사',
          onclick: () => copyText(p.username, `@${p.username}`) }, icon(I.copy))));
    });
    more.replaceChildren();
    if (list.length > F.shown) more.append(h('button', { class: 'btn btn--sm', type: 'button', onclick: () => { F.shown += 500; draw(); } }, `${fmtN(list.length - F.shown)}명 더 보기`));
    if (!list.length) ul.append(h('li', { class: 'muted' }, `"${F.q}" 와 맞는 아이디가 없어요`));
    copyBtn.disabled = !list.length;
  };
  search.addEventListener('input', () => { F.q = search.value; F.shown = 300; draw(); });
  sort.addEventListener('change', () => { F.sort = sort.value; draw(); });
  copyBtn.addEventListener('click', () => { const l = visible(r); copyText(l.map((x) => x.username).join('\n'), `${fmtN(l.length)}명`); });
  wrap.append(h('div', { class: 'tools' }, search, sort, copyBtn, count), ul, more,
    h('p', { class: 'caveat' }, '비활성화 · 삭제된 계정이나 내보낸 뒤 바뀐 관계도 목록에 남을 수 있어요. 숫자는 내보낸 시점 기준이에요.'));
  draw();
  return wrap;
}

const drop = $('#drop');
$('#files').addEventListener('change', (e) => { addFiles(e.target.files); e.target.value = ''; });
drop.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('#files').click(); } });
['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('over'); }));
['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove('over'); }));
drop.addEventListener('drop', (e) => addFiles(e.dataTransfer.files));
window.addEventListener('dragover', (e) => e.preventDefault());
window.addEventListener('drop', (e) => e.preventDefault());
$('#clear-files').addEventListener('click', () => { F.files = []; F.result = null; F.q = ''; renderFiles(); renderResult(); });

// =========================== 미디어 링크 ===========================
const PLAT = { youtube: 'YouTube', instagram: 'Instagram', x: 'X', threads: 'Threads', direct: '파일 링크', cdn: '플랫폼 내부 주소', short: '짧은 주소', other: '알 수 없는 사이트', none: '링크' };
const M = { settings: null, jobs: [], timer: null };

$('#link-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const v = $('#verdict');
  v.replaceChildren(h('div', { class: 'row muted' }, h('i', { class: 'spin' }), '확인하는 중'));
  try {
    const d = await api('/api/media/check', { url: $('#link').value });
    v.replaceChildren(verdict(d.info));
  } catch (err) { v.replaceChildren(h('div', { class: 'notice notice--bad' }, h('b', {}, '확인하지 못했어요'), h('p', {}, err.message))); }
});

function safeHttps(u) { try { const x = new URL(u); return x.protocol === 'https:' ? x.href : null; } catch (e) { return null; } }

const fmtDur = (s) => { if (!s) return ''; s = Math.round(s); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60; return (h ? `${h}:${String(m).padStart(2, '0')}` : `${m}`) + `:${String(x).padStart(2, '0')}`; };

function pageCard(info) {
  const m = info.meta;
  const thumb = m.thumbnail && safeHttps(m.thumbnail);
  const name = h('input', { class: 'inp', id: 'dl-name', placeholder: m.playlist ? '재생목록은 영상 제목으로 저장해요' : (m.title || '영상 제목으로 저장'), spellcheck: 'false', maxlength: '120', disabled: m.playlist || null });
  const msg = h('span', { class: 'small' });
  const vids = m.options.filter((o) => o.kind === 'video'), auds = m.options.filter((o) => o.kind === 'audio');
  const alls = m.options.filter((o) => o.kind === 'all' || o.kind === 'image');
  const go = async (o, btn) => {
    btn.disabled = true; msg.textContent = ''; msg.style.color = '';
    try {
      await api('/api/media/download', { url: info.url, option: o.id, filename: name.value, title: m.title, playlist: !!m.playlist });
      msg.textContent = `${o.label} 받기 시작 · 아래 목록에서 진행 상황을 볼 수 있어요`;
      pollJobs();
    } catch (err) { msg.textContent = err.message; msg.style.color = 'var(--bad)'; }
    setTimeout(() => { btn.disabled = false; }, 1500);
  };
  const optBtn = (o, primary) => {
    const b = h('button', { class: `opt ${primary ? 'opt--main' : ''}`, type: 'button' },
      h('b', {}, o.label), h('span', {}, `${o.ext.toUpperCase()}${o.size ? ' · ' + fmtMB(o.size) : ''}`), icon(I.down));
    b.addEventListener('click', () => go(o, b));
    return b;
  };
  const card = h('div', { class: 'verdict verdict--page' },
    h('div', { class: 'verdict-head' }, h('span', { class: 'plat' }, PLAT[info.platform] || m.site || info.platform),
      h('span', { class: 'kind' }, m.playlist ? `${info.platform === 'instagram' ? info.label : '재생목록'} · ${m.count}개` : info.label), h('span', { class: 'tag tag--ok' }, '내려받기 가능')),
    h('div', { class: 'pv' },
      thumb ? h('img', { class: 'pv-thumb', src: thumb, alt: '', referrerpolicy: 'no-referrer', loading: 'lazy' }) : h('div', { class: 'pv-thumb pv-thumb--none' }),
      h('div', { class: 'pv-info' },
        h('b', { class: 'pv-title' }, m.title || '(제목 없음)'),
        h('span', { class: 'faint small' }, [m.uploader, fmtDur(m.duration), m.mix ? `사진 ${m.mix.images}장 · 영상 ${m.mix.videos}개` : ''].filter(Boolean).join(' · ')),
        info.reason ? h('span', { class: 'faint small' }, info.reason) : null)),
    alls.length ? h('div', { class: 'opt-group' }, h('small', { class: 'faint' }, '원본 그대로'), h('div', { class: 'opts' }, ...alls.map((o) => optBtn(o, true)))) : null,
    vids.length ? h('div', { class: 'opt-group' }, h('small', { class: 'faint' }, '동영상 (MP4)'), h('div', { class: 'opts' }, ...vids.map((o, i) => optBtn(o, i === 0)))) : null,
    auds.length ? h('div', { class: 'opt-group' }, h('small', { class: 'faint' }, '음성만'), h('div', { class: 'opts' }, ...auds.map((o) => optBtn(o, false)))) : null,
    h('div', { class: 'field', style: 'margin:0' }, h('label', { for: 'dl-name' }, '파일 이름 (비우면 제목)'), name,
      h('small', { class: 'faint' }, `저장 위치: ${M.settings?.folder || '(설정 확인)'} · 같은 이름이 있으면 (2), (3)을 붙여요`)),
    h('div', { class: 'row' }, msg));
  return card;
}

function verdict(info) {
  if (info.downloadable && info.engine === 'page' && info.meta) return pageCard(info);
  const ok = info.downloadable;
  const invalid = ['invalid', 'empty', 'unsupported', 'blocked', 'short'].includes(info.kind) || ['other', 'none', 'cdn', 'short', 'threads'].includes(info.platform);
  const tag = ok ? h('span', { class: 'tag tag--ok' }, '내려받기 가능') : invalid ? h('span', { class: 'tag tag--bad' }, '지원 안 함') : h('span', { class: 'tag tag--warn' }, '이 앱에서 내려받지 않음');
  const card = h('div', { class: 'verdict' },
    h('div', { class: 'verdict-head' }, h('span', { class: 'plat' }, PLAT[info.platform] || info.platform), h('span', { class: 'kind' }, info.label), tag));
  const body = h('div', { class: 'verdict-body' });
  if (info.id || info.owner) body.append(h('div', { class: 'id' }, info.id ? `ID ${info.id}` : `계정 @${info.owner}`));
  if (info.reason) body.append(h('p', {}, info.reason));
  if (info.alternatives?.length) {
    body.append(h('b', { class: 'small' }, '대신 할 수 있는 방법'));
    body.append(h('ul', { class: 'alts' }, ...info.alternatives.map((a) => {
      const href = a.url && safeHttps(a.url);
      return h('li', {}, h('b', {}, a.title), h('span', {}, a.how, href ? [' · ', h('a', { href, target: '_blank', rel: 'noopener noreferrer' }, new URL(href).host)] : null));
    })));
  }
  if (ok) body.append(downloadForm(info));
  card.append(body);
  return card;
}

function downloadForm(info) {
  const name = h('input', { class: 'inp', id: 'dl-name', value: info.suggested || '', spellcheck: 'false', maxlength: '120' });
  const btn = h('button', { class: 'btn btn--dark', type: 'submit' }, '내려받기');
  const msg = h('span', { class: 'small' });
  const form = h('form', { class: 'dl-form' },
    h('p', {}, `${info.host} 의 ${info.label}이에요. 받은 뒤 파일 내용이 실제 동영상 · 오디오 · 이미지인지 확인하고, 아니면 지워요.`),
    h('div', { class: 'field', style: 'margin:0' }, h('label', { for: 'dl-name' }, '파일 이름'), name,
      h('small', { class: 'faint' }, `저장 위치: ${M.settings?.folder || '(설정 확인)'} · 같은 이름이 있으면 (2), (3)을 붙여요`)),
    h('div', { class: 'row' }, btn, msg));
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    btn.disabled = true; msg.textContent = '';
    try {
      await api('/api/media/download', { url: info.url, filename: name.value });
      msg.textContent = '아래 내려받기 목록에서 진행 상황을 볼 수 있어요';
      pollJobs();
    } catch (err) { msg.textContent = err.message; msg.style.color = 'var(--bad)'; }
    btn.disabled = false;
  });
  return form;
}

const STATE = { queued: ['기다림', ''], running: ['받는 중', ''], processing: ['변환 중', ''], done: ['완료', 'tag--ok'], failed: ['실패', 'tag--bad'], canceled: ['취소함', ''] };
function renderJobs() {
  const ul = $('#jobs'); ul.replaceChildren();
  for (const j of M.jobs) {
    const [label, cls] = STATE[j.state] || [j.state, ''];
    const live = ['running', 'queued', 'processing'].includes(j.state);
    const acts = h('div', { class: 'job-acts' }, h('span', { class: `tag ${cls}` }, label));
    if (live) acts.append(h('button', { class: 'btn btn--sm', type: 'button', onclick: () => api('/api/media/cancel', { id: j.id }).then(pollJobs) }, '취소'));
    if (j.state === 'done' && !M.remote) acts.append(h('button', { class: 'btn btn--sm', type: 'button', onclick: () => api('/api/open-folder', { path: j.path }) }, icon(I.folder), '폴더에서 보기'));
    if (j.state === 'done' && M.remote) {
      const n = (j.paths || []).length || 1;
      for (let i = 0; i < Math.min(n, 30); i++) {
        acts.append(h('a', { class: 'btn btn--sm', href: `/api/file?id=${encodeURIComponent(j.id)}&i=${i}`, download: '' }, icon(I.down), n > 1 ? `${i + 1}` : '휴대폰에 저장'));
      }
    }
    const size = j.got == null ? '' : j.total ? `${fmtMB(j.got)} / ${fmtMB(j.total)}` : fmtMB(j.got);
    const li = h('li', { class: 'job' }, h('div', { class: 'job-name', title: j.path || j.name }, j.name), acts,
      h('div', { class: 'job-meta', title: j.url }, [j.phase, size, j.url].filter(Boolean).join(' · ')));
    if (live) {
      const p = h('div', { class: `prog ${j.total ? '' : 'prog--open'}`, role: 'progressbar', 'aria-label': `${j.name} 받는 중`,
        'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': j.total ? Math.round(j.got / j.total * 100) : null });
      const bar = h('i', {});
      if (j.total) bar.style.transform = `scaleX(${Math.min(1, j.got / j.total)})`;
      p.append(bar); li.append(p);
    }
    if (j.error && j.state !== 'canceled') li.append(h('div', { class: 'job-err' }, j.error));
    ul.append(li);
  }
  $('#clear-jobs').hidden = !M.jobs.some((j) => !['running', 'queued', 'processing'].includes(j.state));
}

async function pollJobs() {
  clearTimeout(M.timer);
  try {
    const d = await api('/api/media/jobs');
    M.jobs = d.jobs; renderJobs();
    if (M.jobs.some((j) => ['running', 'queued', 'processing'].includes(j.state))) M.timer = setTimeout(pollJobs, 600);
  } catch (e) { M.timer = setTimeout(pollJobs, 3000); }
}
$('#clear-jobs').addEventListener('click', () => api('/api/media/clear', {}).then(pollJobs));

function fillSettings(s) { M.settings = s; $('#set-folder').value = s.folder; $('#set-cookies').value = s.cookies || ''; }
function fillPhone(p) {
  const blk = $('#phone-block');
  if (!p) { blk.hidden = true; return; }
  blk.hidden = false;
  $('#phone-on').checked = !!p.on;
  const qr = $('#phone-qr');
  qr.hidden = !p.url;
  if (p.url) qr.src = `/api/phone.svg?t=${Date.now()}`;
  $('#phone-url').textContent = p.url || (p.on ? (p.bound ? '이 PC 가 Wi-Fi · 랜에 연결되어 있지 않아요' : 'LITE Social 을 끝냈다가 다시 켜면 휴대폰 주소가 생겨요') : '꺼져 있어요');
  $('#phone-copy').disabled = !p.url; $('#phone-new').disabled = !p.on;
  M.phone = p;
}
$('#phone-on').addEventListener('change', async (e) => {
  try { const d = await api('/api/phone', { lan: e.target.checked }); fillPhone(d.phone); } catch (err) { toast(err.message); }
});
$('#phone-new').addEventListener('click', async () => {
  if (!confirm('새 열쇠를 만들면 지금 휴대폰에 열린 화면은 다시 QR 코드로 들어와야 해요. 만들까요?')) return;
  try { const d = await api('/api/phone', { new_token: true }); fillPhone(d.phone); toast('새 주소를 만들었어요'); } catch (err) { toast(err.message); }
});
$('#phone-copy').addEventListener('click', () => M.phone?.url && copyText(M.phone.url, '휴대폰 주소'));
function applyRemote() {
  if (!M.remote) return;
  document.body.classList.add('remote');
  $('#quit').hidden = true;
  const loc = document.querySelector('.local');
  loc.lastChild.textContent = 'PC 에 연결됨'; loc.title = '이 화면은 PC 의 LITE Social 에 연결돼 있어요. 받은 파일은 PC 의 저장 폴더에 저장돼요';
  for (const el of document.querySelectorAll('#settings-form input, #settings-form select, #settings-form button')) el.disabled = true;
  $('#set-msg').textContent = '저장 설정은 PC 화면에서 바꿀 수 있어요';
}
$('#settings-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const msg = $('#set-msg');
  try {
    const d = await api('/api/settings', { folder: $('#set-folder').value, cookies: $('#set-cookies').value });
    fillSettings(d.settings); msg.textContent = '저장했어요'; msg.style.color = '';
  } catch (err) { msg.textContent = err.message; msg.style.color = 'var(--bad)'; }
});
$('#open-folder').addEventListener('click', () => api('/api/open-folder', {}).catch((e) => toast(e.message)));

$('#quit').addEventListener('click', async () => {
  if (!confirm('LITE Social 을 끝낼까요? 받는 중인 파일은 취소돼요.')) return;
  try { await api('/api/quit', {}); } catch (e) { /* 이미 꺼짐 */ }
  document.body.replaceChildren(h('div', { class: 'empty', style: 'margin:48px auto;padding:24px' }, h('h1', {}, 'LITE Social 을 끝냈어요'),
    h('p', {}, '다시 쓰려면 시작 메뉴나 바탕 화면의 LITE Social 을 실행하세요. 이 탭은 닫아도 돼요.')));
});

(async function init() {
  try {
    const d = await api('/api/state');
    M.remote = !!d.remote;
    fillSettings(d.settings); fillPhone(d.phone); applyRemote(); M.jobs = d.jobs; renderJobs();
    if (M.jobs.some((j) => ['running', 'queued', 'processing'].includes(j.state))) pollJobs();
  } catch (e) { toast(e.message); }
  renderFiles(); renderResult();
  showTab(location.hash === '#media' ? 'media' : 'follow');
})();
