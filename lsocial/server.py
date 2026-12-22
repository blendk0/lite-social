"""LITE Social 로컬 웹 서버 (이 PC + 같은 Wi-Fi 의 휴대폰).

- 이 PC: Host 는 127.0.0.1 · localhost 만 (DNS 리바인딩 차단), POST 는 X-LS 헤더 + 같은 Origin 만 (CSRF 차단).
- 휴대폰: 내부망 IP 에서 IP 주소 Host 로만, QR 주소의 열쇠(?k=) → HttpOnly 쿠키가 있어야 한다.
  휴대폰에서는 끝내기 · 설정 바꾸기 · PC 폴더 열기를 못 한다.
- 접근 로그를 남기지 않는다(주소 쿼리 · 계정 정보가 로그에 남지 않게). 앱 로그에는 쿼리를 지운 주소만.
- 업로드 원본은 요청이 끝나면 버린다(16 MB 넘으면 %TEMP% 임시 파일 → 요청 끝에 삭제).
"""
import hmac
import ipaddress
import json
import logging
import logging.handlers
import os
import secrets
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, unquote, parse_qs, quote

from . import follow, media, paths, ytdl

WEB = paths.resource('web')
STATIC = {'/': 'index.html', '/index.html': 'index.html', '/app.css': 'app.css', '/app.js': 'app.js',
          '/img/icon.png': 'img/icon.png', '/favicon.ico': 'img/icon.ico',
          **{f'/fonts/{n}': f'fonts/{n}' for n in ('Pretendard-Regular.ttf', 'Pretendard-Medium.ttf', 'Pretendard-SemiBold.ttf', 'Pretendard-Bold.ttf')}}
CTYPE = {'.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
         '.png': 'image/png', '.ico': 'image/x-icon', '.ttf': 'font/ttf'}
MAX_UPLOAD = 2 * 1024 * 1024 * 1024    # ZIP 업로드 한도 (JSON · HTML 은 follow.MAX_FILE)
MAX_JSON = 64 * 1024 * 1024            # 비교 요청(아이디 목록) 한도
CSP = ("default-src 'self'; img-src 'self' data: https:; style-src 'self'; script-src 'self'; connect-src 'self'; "
       "font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
APP_ID = 'lite-social'

log = logging.getLogger('lsocial')


def setup_log():
    os.makedirs(paths.data_dir(), exist_ok=True)
    h = logging.handlers.RotatingFileHandler(os.path.join(paths.data_dir(), 'social.log'), maxBytes=512 * 1024,
                                             backupCount=2, encoding='utf-8')
    h.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    log.addHandler(h)
    log.setLevel(logging.INFO)


class Settings:
    """설정만 저장 (저장 폴더 · 쿠키 브라우저 · 휴대폰 접속). 계정 데이터 · 링크 기록은 저장하지 않는다.
    파일 크기 한도는 없다 (디스크 공간만 확인)."""

    PUBLIC = ('folder', 'cookies', 'lan')

    def __init__(self, path=None):
        self.path = path or os.path.join(paths.data_dir(), 'settings.json')
        self.lock = threading.Lock()
        self.data = {'folder': paths.default_downloads(), 'cookies': '', 'lan': True, 'token': ''}
        dirty = False
        try:
            with open(self.path, encoding='utf-8') as f:
                d = json.load(f)
            if isinstance(d.get('folder'), str) and d['folder'].strip():
                old = os.path.normcase(os.path.abspath(paths.old_default_downloads()))
                if os.path.normcase(os.path.abspath(d['folder'])) == old:
                    dirty = True                  # 예전 기본값(다운로드\LITE Social) → 다운로드 폴더
                else:
                    self.data['folder'] = d['folder']
            if d.get('cookies') in ytdl.COOKIE_BROWSERS:
                self.data['cookies'] = d['cookies']
            if isinstance(d.get('lan'), bool):
                self.data['lan'] = d['lan']
            if isinstance(d.get('token'), str) and len(d['token']) >= 20:
                self.data['token'] = d['token']
        except (OSError, ValueError):
            pass
        if not self.data['token']:
            self.data['token'] = secrets.token_urlsafe(18)
            dirty = True
        if dirty:
            try:
                with self.lock:
                    self._save()
            except OSError:
                pass

    def get(self, private=False):
        with self.lock:
            d = dict(self.data)
        return d if private else {k: d[k] for k in self.PUBLIC}

    def token(self):
        with self.lock:
            return self.data['token']

    def _save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def set(self, folder=None, cookies=None, lan=None, new_token=False, **_ignored):
        with self.lock:
            if cookies is not None:
                if cookies not in ytdl.COOKIE_BROWSERS:
                    raise ValueError('쿠키 브라우저 값이 잘못됐어요.')
                self.data['cookies'] = cookies
            if folder is not None:
                folder = str(folder).strip() or paths.default_downloads()
                folder = os.path.abspath(os.path.expandvars(os.path.expanduser(folder)))
                if not os.path.isabs(folder) or folder.startswith('\\\\'):
                    raise ValueError('이 PC 의 폴더 경로를 적어 주세요 (네트워크 경로는 받지 않아요).')
                os.makedirs(folder, exist_ok=True)
                self.data['folder'] = folder
            if lan is not None:
                self.data['lan'] = bool(lan)
            if new_token:
                self.data['token'] = secrets.token_urlsafe(18)
            self._save()
            return {k: self.data[k] for k in self.PUBLIC}


def lan_ips():
    """이 PC 의 내부망 IPv4 주소들 (휴대폰 접속 주소용). 기본 경로 주소를 앞에."""
    import socket
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(('10.255.255.255', 1))      # 패킷은 안 보냄: 기본 경로의 내 주소만 알아냄
            ips.append(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    out = []
    for ip in ips:
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if a.is_private and not a.is_loopback and not a.is_link_local:
            out.append(ip)
    return out


class App:
    def __init__(self, settings=None, downloads=None, on_quit=None):
        self.settings = settings or Settings()
        self.downloads = downloads or media.Downloads(log=lambda m: log.info(m))
        self.on_quit = on_quit
        self.port = None


class Handler(BaseHTTPRequestHandler):
    server_version = 'LITE-Social'
    sys_version = ''
    protocol_version = 'HTTP/1.1'
    app: App = None

    def log_message(self, *a):        # 접근 로그 끔
        pass

    # ---- 공통 ----
    def _host_name(self):
        host = (self.headers.get('Host') or '').lower()
        return host.rsplit(':', 1)[0] if not host.startswith('[') else host

    def _role(self):
        """'local' (이 PC) · 'lan' (같은 Wi-Fi 의 휴대폰, 열쇠 확인됨) · 'need-key' · None (거절)."""
        ip = self.client_address[0]
        name = self._host_name()
        if ip in ('127.0.0.1', '::1', '::ffff:127.0.0.1'):
            return 'local' if name in ('127.0.0.1', 'localhost') else None
        s = self.app.settings.get(private=True)
        if not s.get('lan'):
            return None
        try:
            if not ipaddress.ip_address(ip.removeprefix('::ffff:')).is_private:
                return None
            ipaddress.ip_address(name)        # Host 는 IP 주소만 (DNS 리바인딩 차단)
        except ValueError:
            return None
        got = ''
        for part in (self.headers.get('Cookie') or '').split(';'):
            k, _, v = part.strip().partition('=')
            if k == 'ls_k':
                got = v
        return 'lan' if got and hmac.compare_digest(got, s['token']) else 'need-key'

    def _key_page(self):
        self._send(401, '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
                        '<title>LITE Social</title><body style="font-family:sans-serif;padding:24px;line-height:1.6">'
                        '<h2>LITE Social</h2><p>PC 의 LITE Social → 미디어 링크 → <b>휴대폰에서 쓰기</b>에 있는 QR 코드를 찍거나 '
                        '그 주소를 그대로 여세요. (주소 끝의 열쇠가 있어야 들어올 수 있어요)</p></body>',
                   'text/html; charset=utf-8')

    def _send(self, code, body, ctype='application/json; charset=utf-8', extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode('utf-8')
        elif isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', CSP)
        self.send_header('Cross-Origin-Opener-Policy', 'same-origin')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def _err(self, code, msg, **kw):
        self._send(code, {'ok': False, 'error': msg, **kw})

    def _drain(self, n):
        """거절한 요청 본문을 읽어 버려야 연결이 깨끗이 닫힌다(너무 크면 그냥 닫음)."""
        if n <= 1024 * 1024:
            self.rfile.read(n)
        else:
            self.close_connection = True

    def _length(self):
        v = self.headers.get('Content-Length')
        if v is None or not v.isdigit():
            return None
        return int(v)

    def _read_json(self):
        n = self._length()
        if n is None:
            raise ValueError('Content-Length 가 필요해요.')
        if n > MAX_JSON:
            self._drain(n)
            raise OverflowError('요청이 너무 커요.')
        try:
            d = json.loads(self.rfile.read(n) or b'{}')
        except ValueError:
            raise ValueError('JSON 형식이 아니에요.')
        if not isinstance(d, dict):
            raise ValueError('JSON 객체가 필요해요.')
        return d

    # ---- GET ----
    def do_GET(self):
        role = self._role()
        if role is None:
            return self._err(421, 'Host 가 맞지 않아요.')
        u = urlsplit(self.path)
        path = u.path
        if role == 'need-key':
            key = (parse_qs(u.query).get('k') or [''])[0]
            if key and hmac.compare_digest(key, self.app.settings.token()):
                # 열쇠를 쿠키로 바꾸고 주소창에서는 지운다
                return self._send(302, b'', 'text/plain', {'Location': '/#media',
                                  'Set-Cookie': f'ls_k={key}; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000'})
            if path.startswith('/api/'):
                return self._err(401, '휴대폰 접속 열쇠가 없어요. PC 화면의 QR 코드로 다시 들어오세요.')
            return self._key_page()
        if path == '/api/ping':
            return self._send(200, {'app': APP_ID, 'version': paths.version()})
        if path == '/api/state':
            s = self.app.settings.get()
            st = {'version': paths.version(), 'settings': s, 'jobs': self.app.downloads.list(), 'remote': role == 'lan',
                  'limits': {'file_mb': follow.MAX_FILE // 2 ** 20, 'zip_mb': MAX_UPLOAD // 2 ** 20}}
            if role == 'local':
                st['phone'] = self._phone()
            return self._send(200, st)
        if path == '/api/phone.svg' and role == 'local':
            ph = self._phone()
            if not ph['url']:
                return self._err(404, '내부망 주소가 없어요.')
            import segno
            svg = segno.make(ph['url'], error='m').svg_inline(scale=5, border=2, dark='#111', light='#fff')
            return self._send(200, svg, 'image/svg+xml; charset=utf-8')
        if path == '/api/file':
            return self._send_file(parse_qs(u.query))
        if path == '/api/media/jobs':
            return self._send(200, {'jobs': self.app.downloads.list()})
        rel = STATIC.get(path)
        if not rel:
            return self._err(404, '없는 주소예요.')
        fp = os.path.join(WEB, *rel.split('/'))
        try:
            with open(fp, 'rb') as f:
                data = f.read()
        except OSError:
            return self._err(404, '없는 파일이에요.')
        self._send(200, data, CTYPE.get(os.path.splitext(rel)[1], 'application/octet-stream'))

    do_HEAD = do_GET

    # ---- POST ----
    def do_POST(self):
        role = self._role()
        if role is None:
            return self._err(421, 'Host 가 맞지 않아요.')
        if role == 'need-key':
            self.close_connection = True
            return self._err(401, '휴대폰 접속 열쇠가 없어요. PC 화면의 QR 코드로 다시 들어오세요.')
        origin = self.headers.get('Origin')
        ok_origin = ('127.0.0.1', 'localhost') if role == 'local' else (self._host_name(),)
        if self.headers.get('X-LS') != '1' or (origin and urlsplit(origin).hostname not in ok_origin):
            self.close_connection = True
            return self._err(403, '이 앱 화면에서 보낸 요청만 받아요.')
        path = urlsplit(self.path).path
        if role == 'lan' and path in ('/api/quit', '/api/open-folder', '/api/settings', '/api/phone'):
            self.close_connection = True
            return self._err(403, '이 기능은 PC 화면에서만 쓸 수 있어요.')
        try:
            if path == '/api/follow/parse':
                return self._parse_upload()
            body = self._read_json()
            if path == '/api/follow/compare':
                sets = body.get('sets')
                if not isinstance(sets, list) or len(sets) > 200:
                    raise ValueError('목록 형식이 잘못됐어요.')
                return self._send(200, {'ok': True, 'result': follow.compare(sets)})
            if path == '/api/media/check':
                return self._send(200, {'ok': True, 'info': self._check(body)})
            if path == '/api/media/download':
                s = self.app.settings.get()
                job = self.app.downloads.start(body.get('url'), s['folder'], body.get('filename'), None,
                                               option=str(body.get('option') or ''), playlist=body.get('playlist') is True,
                                               cookies=s.get('cookies', ''), title=str(body.get('title') or '')[:200])
                return self._send(200, {'ok': True, 'job': {k: v for k, v in job.items() if k != 'cancel'}})
            if path == '/api/media/cancel':
                return self._send(200, {'ok': self.app.downloads.cancel(str(body.get('id')))})
            if path == '/api/media/clear':
                self.app.downloads.clear()
                return self._send(200, {'ok': True})
            if path == '/api/settings':
                ck = body.get('cookies')
                fd = body.get('folder')
                s = self.app.settings.set(fd if isinstance(fd, str) else None, ck if isinstance(ck, str) else None)
                media.clean_parts(s['folder'])
                return self._send(200, {'ok': True, 'settings': s})
            if path == '/api/phone':
                lan = body.get('lan')
                s = self.app.settings.set(lan=lan if isinstance(lan, bool) else None, new_token=body.get('new_token') is True)
                return self._send(200, {'ok': True, 'settings': s, 'phone': self._phone()})
            if path == '/api/open-folder':
                folder = self.app.settings.get()['folder']
                target = str(body.get('path') or '')
                # 저장 폴더 안의 파일만 탐색기로 보여 줌
                if target and os.path.dirname(os.path.abspath(target)) == os.path.abspath(folder) and os.path.exists(target):
                    _reveal(target)
                elif os.path.isdir(folder):
                    os.startfile(folder)  # noqa: S606
                return self._send(200, {'ok': True})
            if path == '/api/quit':
                self._send(200, {'ok': True})
                if self.app.on_quit:
                    threading.Thread(target=self.app.on_quit, daemon=True).start()
                return
            return self._err(404, '없는 주소예요.')
        except follow.ParseError as e:
            return self._err(422, str(e), need=follow.NEED)
        except OverflowError as e:
            return self._err(413, str(e))
        except (ValueError, TypeError) as e:
            return self._err(400, str(e))
        except OSError as e:
            return self._err(500, f'파일 작업 실패: {e.__class__.__name__}')

    def _phone(self):
        s = self.app.settings.get(private=True)
        ips = lan_ips() if s['lan'] else []
        port = self.server.server_address[1]
        lan_bound = self.server.server_address[0] not in ('127.0.0.1', 'localhost')
        url = f'http://{ips[0]}:{port}/?k={s["token"]}' if ips and lan_bound else ''
        return {'on': s['lan'], 'url': url, 'ips': ips, 'bound': lan_bound,
                'others': [f'http://{ip}:{port}/?k={s["token"]}' for ip in ips[1:]] if lan_bound else []}

    def _send_file(self, q):
        """완료된 파일을 브라우저로 보내기 (휴대폰에 저장용). 이 앱이 받은 파일만."""
        jid = (q.get('id') or [''])[0]
        i = (q.get('i') or ['0'])[0]
        job = self.app.downloads.get(jid)
        if not job or job['state'] != 'done' or not i.isdigit():
            return self._err(404, '없는 파일이에요.')
        files = job.get('paths') or ([job['path']] if job.get('path') else [])
        if int(i) >= len(files):
            return self._err(404, '없는 파일이에요.')
        fp = files[int(i)]
        if os.path.normcase(os.path.dirname(os.path.abspath(fp))) != os.path.normcase(os.path.abspath(job['folder'])) or not os.path.isfile(fp):
            return self._err(404, '파일이 옮겨졌거나 지워졌어요.')
        name = os.path.basename(fp)
        ext = os.path.splitext(name)[1].lower()
        ctype = {'.mp4': 'video/mp4', '.m4a': 'audio/mp4', '.mp3': 'audio/mpeg', '.webm': 'video/webm', '.jpg': 'image/jpeg',
                 '.jpeg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp', '.gif': 'image/gif', '.mov': 'video/quicktime',
                 '.heic': 'image/heic'}.get(ext, 'application/octet-stream')
        size = os.path.getsize(fp)
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(size))
        self.send_header('Content-Disposition', f"attachment; filename*=UTF-8''{quote(name)}")
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        if self.command == 'HEAD':
            return
        with open(fp, 'rb') as f:
            while True:
                buf = f.read(1024 * 1024)
                if not buf:
                    break
                self.wfile.write(buf)

    def _check(self, body):
        info = media.classify(body.get('url'))
        if info['downloadable'] and info['engine'] == 'page':
            if not ytdl.available():
                info.update(downloadable=False, reason='내려받기 엔진(yt-dlp)이 설치되어 있지 않아요. 앱을 다시 설치해 주세요.')
                return info
            try:
                info['meta'] = ytdl.probe(info['url'], self.app.settings.get().get('cookies', ''), playlist=info.get('playlist', False))
            except Exception as e:  # noqa: BLE001  사이트마다 오류가 달라서 한국어 안내로 바꿔 보여 줌
                log.info(f"probe fail {info.get('host')}: {str(e)[:300]!r}")
                info.update(downloadable=False, reason=ytdl.friendly(e))
        return info

    def _parse_upload(self):
        n = self._length()
        name = media.safe_name(unquote(self.headers.get('X-Name') or 'upload'), 'upload')[:120]
        if n is None:
            raise ValueError('Content-Length 가 필요해요.')
        if n == 0:
            raise follow.ParseError(f'{name}: 빈 파일이에요.')
        if n > MAX_UPLOAD:
            self._drain(n)
            raise OverflowError(f'{name}: 파일이 {MAX_UPLOAD // 2 ** 30} GB 를 넘어요. 계정 센터에서 "팔로워 및 팔로잉"만 골라 다시 받으면 작아져요.')
        # 16 MB 까지 메모리, 넘으면 %TEMP% 임시 파일 (with 를 벗어나면 바로 지워짐)
        with tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024, prefix='lsocial-') as tmp:
            left = n
            while left:
                buf = self.rfile.read(min(left, 1024 * 1024))
                if not buf:
                    raise ValueError('업로드가 중간에 끊겼어요.')
                tmp.write(buf)
                left -= len(buf)
            tmp.seek(0)
            sets, skipped = follow.parse_any(tmp, name, n)
        useful = [s for s in sets if s['users']]
        if not useful:
            raise follow.ParseError(f'{name}: 팔로워 · 팔로잉 목록을 찾지 못했어요.')
        return self._send(200, {'ok': True, 'sets': follow.to_wire(useful), 'skipped': skipped[:20]})


def _reveal(path):
    import subprocess
    subprocess.Popen(['explorer.exe', '/select,', os.path.normpath(path)])  # noqa: S603  인자 목록으로 전달 (셸 안 씀)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False      # Windows 의 SO_REUSEADDR 는 남이 쓰는 포트에도 겹쳐 열림 → 끔

    def server_bind(self):
        import socket
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):     # 다른 프로그램이 같은 포트를 가로채지 못하게
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        # 브라우저가 연결을 먼저 끊는 일은 흔함 → 조용히. 그 밖의 오류는 앱 로그에(요청 내용은 남기지 않음)
        import sys
        e = sys.exc_info()[1]
        if not isinstance(e, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError)):
            log.warning(f'요청 처리 오류: {e!r}')


def make_server(app, port=0, lan=None):
    """lan=True 면 같은 Wi-Fi 의 휴대폰도 접속할 수 있게 모든 주소에서 듣는다 (열쇠 없는 요청은 거절)."""
    handler = type('H', (Handler,), {'app': app})
    if lan is None:
        lan = app.settings.get().get('lan', False)
    try:
        srv = _Server(('0.0.0.0' if lan else '127.0.0.1', port), handler)
    except OSError:
        if not lan:
            raise
        srv = _Server(('127.0.0.1', port), handler)
    srv.daemon_threads = True
    app.port = srv.server_address[1]
    return srv

