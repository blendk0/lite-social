"""LITE Social 웹 서버 (Vercel 함수). GitHub Pages 의 웹 앱이 설치 없이 쓰는 내려받기 엔진.

- GET  /api/ping                     살아 있는지
- POST /api/check   {url}            링크 판별 + 화질 목록 (데스크톱 앱 /api/media/check 와 같은 모양)
- POST /api/plan    {url, option, filename, playlist}  → 내려받을 파일마다 서명된 /api/dl 주소
- GET  /api/dl?t=…                   파일을 그대로 흘려보냄 (Content-Disposition: attachment → 브라우저 다운로드 폴더)

Instagram 로그인이 필요한 링크(스토리 · 하이라이트)는 브라우저가 X-IG-Session 헤더로 sessionid 를 보낸다.
요청 하나 동안 /tmp 쿠키 파일로만 쓰고 지운다. 저장 · 기록하지 않는다.
lsocial/ 은 데스크톱 앱의 media · netguard · ytdl 복사본이다 (앱 쪽을 고치면 같이 복사).
"""
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import socket
import tempfile
import time
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from lsocial import media, ytdl

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

SECRET = (os.environ.get('LS_SECRET') or 'dev-only-secret').encode()
ORIGINS = {'https://blendk0.github.io'}
LOCAL_ORIGIN = re.compile(r'^http://(127\.0\.0\.1|localhost):\d{2,5}$')   # 시험용
TOKEN_TTL = 6 * 3600
CHUNK = 10 * 1024 * 1024          # YouTube 는 큰 요청을 느리게 주므로 10 MB 씩 나눠 받음
MAX_ITEMS = 200


# ---- 공통 --------------------------------------------------------------------
def _cors(req, resp):
    o = req.headers.get('origin')
    if o in ORIGINS or (o and LOCAL_ORIGIN.match(o)):
        resp.headers['Access-Control-Allow-Origin'] = o
        resp.headers['Vary'] = 'Origin'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type, X-IG-Session'
        resp.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
        resp.headers['Access-Control-Max-Age'] = '86400'
    return resp


def _json(req, data, status=200):
    return _cors(req, JSONResponse(data, status_code=status, headers={'Cache-Control': 'no-store'}))


@app.options('/api/{rest:path}')
async def preflight(req: Request, rest: str):
    return _cors(req, Response(status_code=204))


def _sign(payload):
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(',', ':')).encode()).rstrip(b'=')
    sig = base64.urlsafe_b64encode(hmac.new(SECRET, raw, hashlib.sha256).digest()[:18]).rstrip(b'=')
    return (raw + b'.' + sig).decode()


def _unsign(tok):
    try:
        raw, sig = tok.encode().split(b'.', 1)
        good = base64.urlsafe_b64encode(hmac.new(SECRET, raw, hashlib.sha256).digest()[:18]).rstrip(b'=')
        if not hmac.compare_digest(sig, good):
            return None
        p = json.loads(base64.urlsafe_b64decode(raw + b'=' * (-len(raw) % 4)))
        return p if p.get('exp', 0) > time.time() else None
    except Exception:  # noqa: BLE001
        return None


def _public_host(url):
    """내부망 · 클라우드 메타데이터 주소로 가는 요청을 막는다."""
    try:
        p = urlsplit(url)
        if p.scheme not in ('http', 'https') or not p.hostname:
            return False
        for fam, _, _, _, sa in socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == 'https' else 80)):
            ip = ipaddress.ip_address(sa[0])
            if not ip.is_global:
                return False
        return True
    except Exception:  # noqa: BLE001
        return False


class _Cookies:
    """Instagram sessionid → 요청 하나 동안만 쓰는 쿠키 파일"""

    def __init__(self, session):
        self.path = None
        s = (session or '').strip()
        if s.lower().startswith('sessionid='):
            s = s.split('=', 1)[1]
        s = s.split(';')[0].strip()
        if s and re.fullmatch(r'[A-Za-z0-9%:._-]{10,400}', s):
            fd, self.path = tempfile.mkstemp(prefix='ls-ck-', suffix='.txt')
            with os.fdopen(fd, 'w') as f:
                f.write('# Netscape HTTP Cookie File\n')
                f.write(f'.instagram.com\tTRUE\t/\tTRUE\t{int(time.time()) + 86400 * 30}\tsessionid\t{s}\n')

    def opts(self, o):
        if self.path:
            o['cookiefile'] = self.path
        return o

    def __enter__(self):
        return self

    def __exit__(self, *a):
        if self.path:
            try:
                os.remove(self.path)
            except OSError:
                pass


def _opts(ck, **kw):
    o = ytdl.base_opts('')
    o.pop('cookiesfrombrowser', None)
    o['cachedir'] = '/tmp/yt-dlp-cache'
    o.update(kw)
    return ck.opts(o)


YT_BLOCKED = ('YouTube 가 클라우드 서버의 접속을 "봇 확인"으로 막고 있어서, 설치 없는 웹에서는 YouTube 를 받을 수 없어요. '
              'Instagram · TikTok · X 등은 웹에서 그대로 돼요. YouTube 는 Windows 앱으로 받으세요 (4K · MP3 까지).')
APP_ALT = {'title': 'Windows 앱으로 받기', 'how': '설치하면 YouTube 4K · 1080p · MP3 까지 받아요',
           'url': 'https://github.com/blendk0/lite-social/releases/latest/download/LITESocial-Setup.exe'}
YT_FALLBACK = (['tv_embedded'], ['web_embedded'], ['android_vr'], ['mweb'], ['tv'], ['ios'])
_BOT = re.compile(r'sign in to confirm|not a bot|po token|http error 403|unable to extract|failed to extract', re.I)


def _extract(url, o):
    """YouTube 가 클라우드 IP 를 봇으로 막으면 다른 재생 클라이언트로 다시 시도한다."""
    import yt_dlp
    first = None
    for clients in (None,) + (YT_FALLBACK if re.search(r'youtu\.?be', url or '') else ()):
        oo = dict(o)
        if clients:
            oo['extractor_args'] = {'youtube': {'player_client': clients}}
        y = yt_dlp.YoutubeDL(oo)
        try:
            return y, y.extract_info(url, download=False)
        except Exception as e:  # noqa: BLE001
            y.close()
            first = first or e
            if not _BOT.search(str(e)):
                raise
    raise first


async def _body(req):
    try:
        d = await req.json()
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


# ---- 화면용 -------------------------------------------------------------------
@app.get('/api/ping')
async def ping(req: Request):
    import yt_dlp
    return _json(req, {'ok': True, 'yt_dlp': yt_dlp.version.__version__})


@app.post('/api/check')
async def check(req: Request):
    from starlette.concurrency import run_in_threadpool
    data = await run_in_threadpool(_check, await _body(req), req.headers.get('x-ig-session'))
    return _json(req, data)


def _check(body, session):
    info = media.classify(body.get('url'))
    if info.get('downloadable') and info.get('engine') == 'page':
        ytdl.available()
        with _Cookies(session) as ck:
            try:
                info['meta'] = _probe(info['url'], ck, playlist=info.get('playlist', False))
                if info.get('platform') in ('other', 'short') and info['meta'].get('site'):
                    info['platform'] = info['meta']['site'].lower()      # 화면은 모르는 키면 사이트 이름(TikTok 등)을 보여 줌
            except Exception as e:  # noqa: BLE001
                if info.get('platform') == 'youtube' and _BOT.search(str(e)):
                    info.update(downloadable=False, kind='blocked', reason=YT_BLOCKED, alternatives=[APP_ALT])
                    return {'ok': True, 'info': info}
                info.update(downloadable=False, reason=ytdl.friendly(e).replace(
                    '저장 설정의 "로그인 쿠키 브라우저"에서 로그인된 브라우저를 고른 뒤 다시 시도하세요. Chrome · Edge 가 안 되면 Firefox 를 쓰세요.',
                    '아래 "Instagram 로그인"에 sessionid 를 넣고 저장한 뒤 다시 시도하세요.').replace(
                    '아래 저장 설정의 "로그인 쿠키 브라우저"에서 YouTube 에 로그인된 브라우저를 고른 뒤 다시 시도하세요.',
                    '웹 서버에서는 YouTube 가 로그인을 요구하는 영상을 받을 수 없어요. 데스크톱 앱(Windows)을 쓰세요.'))
    elif info.get('engine') == 'direct':
        info['suggested'] = info.get('suggested') or media.suggest_name(info['url'], None, None)
    return {'ok': True, 'info': info}


def _probe(url, ck, playlist):
    """ytdl.probe 와 같지만 ffmpeg 없는 웹 서버용 (영상+음성이 한 파일인 형식 · 사진 · M4A 만)"""
    import yt_dlp
    o = _opts(ck, skip_download=True, extract_flat='in_playlist', noplaylist=not playlist, playlistend=MAX_ITEMS)
    y, raw = _extract(url, o)
    with y:
        info = y.sanitize_info(raw)
    res = {'title': (info.get('title') or info.get('id') or '')[:300], 'uploader': (info.get('uploader') or info.get('channel') or '')[:120],
           'duration': info.get('duration'), 'thumbnail': ytdl._thumb(info), 'site': info.get('extractor_key') or '',
           'page': info.get('webpage_url') or url}
    if info.get('_type') == 'playlist':
        entries = [e for e in (info.get('entries') or []) if e]
        if not entries:
            raise ValueError('No video formats found')
        res.update(playlist=True, count=len(entries))
        if not res['thumbnail']:
            res['thumbnail'] = ytdl._thumb(entries[0])
        if len(entries) == 1 and entries[0].get('formats'):
            res['options'] = ytdl.options_for(entries[0], has_ffmpeg=False)
            res['playlist'] = False
        elif any(e.get('formats') for e in entries):      # Instagram 스토리 · 하이라이트 · 여러 장 게시물
            n_img = sum(1 for e in entries if e.get('formats') and all(f.get('ext') in ytdl.IMAGE_EXT for f in e['formats']))
            res['mix'] = {'images': n_img, 'videos': len(entries) - n_img}
            res['options'] = [{'id': 'best', 'label': f'전부 받기 ({len(entries)}개)', 'kind': 'all', 'ext': '사진 · 영상', 'size': None}]
        else:
            res['options'] = [{'id': f'v{h}', 'label': f'{h}p 까지', 'kind': 'video', 'ext': 'mp4', 'size': None} for h in (720, 480, 360)]
            res['options'].append({'id': 'm4a', 'label': 'M4A 음성만', 'kind': 'audio', 'ext': 'm4a', 'size': None})
    else:
        res.update(playlist=False, options=ytdl.options_for(info, has_ffmpeg=False))
    if not res['options']:
        raise ValueError('No video formats found')
    return res


def _fmt_spec(option):
    if option == 'm4a' or option == 'mp3':
        return 'ba[ext=m4a]/ba/b'
    if option.startswith('v') and option[1:].isdigit():
        h = int(option[1:])
        return f'b[height<={h}][ext=mp4]/b[height<={h}]/b'
    return 'b/bv*'


def _pick_entry_format(e):
    fmts = [f for f in (e.get('formats') or []) if f.get('url')]
    if not fmts:
        return None
    imgs = [f for f in fmts if f.get('ext') in ytdl.IMAGE_EXT and (f.get('vcodec') or 'none') in ('none', None)]
    if imgs and len(imgs) == len(fmts):
        return max(imgs, key=lambda f: f.get('quality') or (f.get('width') or 0) * (f.get('height') or 0))
    muxed = [f for f in fmts if (f.get('vcodec') or 'none') != 'none' and (f.get('acodec') or 'none') != 'none']
    pool = muxed or [f for f in fmts if (f.get('vcodec') or 'none') != 'none'] or fmts
    return max(pool, key=lambda f: ((f.get('height') or 0), f.get('tbr') or 0))


def _name(stem, ext, fallback):
    return media.safe_name(f'{(stem or fallback)[:120]}.{ext or "mp4"}', 'download')


@app.post('/api/plan')
async def plan(req: Request):
    from starlette.concurrency import run_in_threadpool
    data, status = await run_in_threadpool(_plan, await _body(req), req.headers.get('x-ig-session'))
    return _json(req, data, status)


def _plan(body, session):
    import yt_dlp
    url, option = body.get('url'), str(body.get('option') or 'best')
    filename = str(body.get('filename') or '').strip()
    info = media.classify(url)
    exp = int(time.time()) + TOKEN_TTL
    if info.get('engine') == 'direct':
        if not _public_host(info['url']):
            return {'ok': False, 'error': '이 주소는 받을 수 없어요.'}, 400
        name = media.safe_name(filename + os.path.splitext(info.get('suggested') or '')[1] if filename else info.get('suggested') or 'download')
        return {'ok': True, 'files': [{'name': name, 't': _sign({'m': 'd', 'u': info['url'], 'n': name, 'exp': exp})}]}, 200
    if not info.get('downloadable'):
        return {'ok': False, 'error': info.get('reason') or '받을 수 없는 링크예요.'}, 400
    if not ytdl.valid_option(option):
        return {'ok': False, 'error': '잘못된 형식이에요.'}, 400
    ytdl.available()
    files = []
    with _Cookies(session) as ck:
        try:
            o = _opts(ck, skip_download=True, noplaylist=not info.get('playlist'), playlistend=MAX_ITEMS,
                      extract_flat='in_playlist')
            y, raw = _extract(info['url'], o)
            with y:
                full = y.sanitize_info(raw)
        except Exception as e:  # noqa: BLE001
            return {'ok': False, 'error': ytdl.friendly(e)}, 400
    title = filename or full.get('title') or full.get('id') or 'download'
    if full.get('_type') == 'playlist':
        entries = [e for e in (full.get('entries') or []) if e][:MAX_ITEMS]
        for i, e in enumerate(entries, 1):
            stem = f'{title} ({i:02d})' if len(entries) > 1 else title
            if e.get('formats'):                         # Instagram: 항목마다 원본 주소가 이미 있음
                f = _pick_entry_format(e)
                if not f:
                    continue
                ext = f.get('ext') or 'mp4'
                name = _name(stem, ext, 'instagram')
                files.append({'name': name, 't': _sign({'m': 'd', 'u': f['url'], 'h': _hdrs(f), 'n': name, 'exp': exp})})
            elif e.get('url'):                           # 재생목록: 받을 때 영상마다 다시 확인
                ext = 'm4a' if option in ('m4a', 'mp3') else 'mp4'
                name = _name(f'{i:03d} {e.get("title") or e.get("id") or ""}'.strip(), ext, 'video')
                files.append({'name': name, 't': _sign({'m': 'p', 'u': e['url'], 'o': option, 'n': name, 'exp': exp})})
    else:
        if full.get('formats') and (info.get('platform') == 'instagram' or all(f.get('ext') in ytdl.IMAGE_EXT for f in full['formats'])):
            f = _pick_entry_format(full)   # Instagram 원본 주소는 받는 곳 IP 에 묶이지 않음 → 로그인 없이 바로
            if not f:
                return {'ok': False, 'error': '받을 파일을 찾지 못했어요.'}, 400
            name = _name(title, f.get('ext') or 'jpg', 'instagram')
            files.append({'name': name, 't': _sign({'m': 'd', 'u': f['url'], 'h': _hdrs(f), 'n': name, 'exp': exp})})
        else:
            ext = 'm4a' if option in ('m4a', 'mp3') else 'mp4'
            name = _name(title, ext, 'video')
            files.append({'name': name, 't': _sign({'m': 'p', 'u': full.get('webpage_url') or info['url'], 'o': option, 'n': name, 'exp': exp})})
    if not files:
        return {'ok': False, 'error': '받을 파일을 찾지 못했어요.'}, 400
    return {'ok': True, 'files': files}, 200


def _hdrs(f):
    h = f.get('http_headers') or {}
    return {k: v for k, v in h.items() if k.lower() in ('user-agent', 'referer', 'origin', 'accept')}


# ---- 파일 흘려보내기 -----------------------------------------------------------
@app.get('/api/dl')
def dl(t: str = ''):
    p = _unsign(t)
    if not p:
        return Response('링크가 만료됐어요. 웹 앱에서 다시 받기를 눌러 주세요.', status_code=410, media_type='text/plain; charset=utf-8')
    import yt_dlp
    from yt_dlp.networking import Request as YReq
    ytdl.available()
    base = _opts(_Cookies(''), skip_download=True, noplaylist=True)
    y = yt_dlp.YoutubeDL(base)
    try:
        if p['m'] == 'd':
            if not _public_host(p['u']):
                return Response('이 주소는 받을 수 없어요.', status_code=400, media_type='text/plain; charset=utf-8')
            url, headers, size = p['u'], p.get('h') or {}, None
        else:
            y.close()
            y, info = _extract(p['u'], {**base, 'format': _fmt_spec(p.get('o') or 'best')})
            if info.get('requested_formats'):
                info = info['requested_formats'][0]
            url, headers = info['url'], info.get('http_headers') or {}
            size = info.get('filesize')
        first = y.urlopen(YReq(url, headers={**headers, **({'Range': f'bytes=0-{CHUNK - 1}'} if size else {})}))
    except Exception as e:  # noqa: BLE001
        y.close()
        return Response(ytdl.friendly(e), status_code=502, media_type='text/plain; charset=utf-8')

    status = getattr(first, 'status', 200)
    total = size
    if status == 206:
        cr = first.headers.get('Content-Range') or ''
        m = re.search(r'/(\d+)$', cr)
        total = int(m.group(1)) if m else size
    elif first.headers.get('Content-Length'):
        total = int(first.headers['Content-Length'])

    def gen():
        try:
            got = 0
            r = first
            while True:
                while True:
                    buf = r.read(256 * 1024)
                    if not buf:
                        break
                    got += len(buf)
                    yield buf
                r.close()
                if status != 206 or not total or got >= total:
                    break
                r = y.urlopen(YReq(url, headers={**headers, 'Range': f'bytes={got}-{min(got + CHUNK, total) - 1}'}))
        finally:
            y.close()

    name = p.get('n') or 'download'
    ctype = first.headers.get('Content-Type') or 'application/octet-stream'
    if ctype.startswith(('text/', 'application/json')):
        ctype = 'application/octet-stream'
    ascii_name = re.sub(r'[^A-Za-z0-9._ -]', '_', name) or 'download'
    hdr = {'Content-Disposition': f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(name)}',
           'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}
    if total:
        hdr['Content-Length'] = str(total)
    return StreamingResponse(gen(), media_type=ctype, headers=hdr)
