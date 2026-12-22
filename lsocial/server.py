"""LITE Social 로컬 웹 서버 (127.0.0.1 전용).

- Host 는 127.0.0.1 · localhost 만 (DNS 리바인딩 차단), POST 는 X-LS 헤더 + 같은 Origin 만 (CSRF 차단).
- 접근 로그를 남기지 않는다(주소 쿼리 · 계정 정보가 로그에 남지 않게). 앱 로그에는 쿼리를 지운 주소만.
- 업로드 원본은 요청이 끝나면 버린다(16 MB 넘으면 %TEMP% 임시 파일 → 요청 끝에 삭제).
"""
import json
import logging
import logging.handlers
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, unquote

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
    """설정만 저장 (저장 폴더 · 최대 크기). 계정 데이터 · 링크 기록은 저장하지 않는다."""

    def __init__(self, path=None):
        self.path = path or os.path.join(paths.data_dir(), 'settings.json')
        self.lock = threading.Lock()
        self.data = {'folder': paths.default_downloads(), 'max_mb': 20480, 'cookies': ''}
        try:
            with open(self.path, encoding='utf-8') as f:
                d = json.load(f)
            if isinstance(d.get('folder'), str):
                self.data['folder'] = d['folder']
            if isinstance(d.get('max_mb'), int):
                self.data['max_mb'] = d['max_mb']
            if d.get('cookies') in ytdl.COOKIE_BROWSERS:
                self.data['cookies'] = d['cookies']
        except (OSError, ValueError):
            pass

    def get(self):
        with self.lock:
            return dict(self.data)

    def set(self, folder=None, max_mb=None, cookies=None):
        with self.lock:
            if cookies is not None:
                if cookies not in ytdl.COOKIE_BROWSERS:
                    raise ValueError('쿠키 브라우저 값이 잘못됐어요.')
                self.data['cookies'] = cookies
            if folder is not None:
                folder = os.path.abspath(os.path.expandvars(os.path.expanduser(str(folder).strip())))
                if not os.path.isabs(folder) or folder.startswith('\\\\'):
                    raise ValueError('이 PC 의 폴더 경로를 적어 주세요 (네트워크 경로는 받지 않아요).')
                os.makedirs(folder, exist_ok=True)
                self.data['folder'] = folder
            if max_mb is not None:
                if not isinstance(max_mb, int) or not 1 <= max_mb <= 20480:
                    raise ValueError('최대 크기는 1 ~ 20480 MB 사이로 적어 주세요.')
                self.data['max_mb'] = max_mb
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(self.data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
            return dict(self.data)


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
    def _host_ok(self):
        host = (self.headers.get('Host') or '').lower()
        name = host.rsplit(':', 1)[0] if not host.startswith('[') else host
        return name in ('127.0.0.1', 'localhost')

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
        if not self._host_ok():
            return self._err(421, 'Host 가 맞지 않아요.')
        path = urlsplit(self.path).path
        if path == '/api/ping':
            return self._send(200, {'app': APP_ID, 'version': paths.version()})
        if path == '/api/state':
            s = self.app.settings.get()
            return self._send(200, {'version': paths.version(), 'settings': s, 'jobs': self.app.downloads.list(),
                                    'limits': {'file_mb': follow.MAX_FILE // 2 ** 20, 'zip_mb': MAX_UPLOAD // 2 ** 20}})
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
        if not self._host_ok():
            return self._err(421, 'Host 가 맞지 않아요.')
        origin = self.headers.get('Origin')
        if self.headers.get('X-LS') != '1' or (origin and urlsplit(origin).hostname not in ('127.0.0.1', 'localhost')):
            self.close_connection = True
            return self._err(403, '이 앱 화면에서 보낸 요청만 받아요.')
        path = urlsplit(self.path).path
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
                job = self.app.downloads.start(body.get('url'), s['folder'], body.get('filename'), s['max_mb'] * 1024 * 1024,
                                               option=str(body.get('option') or ''), playlist=body.get('playlist') is True,
                                               cookies=s.get('cookies', ''), title=str(body.get('title') or '')[:200])
                return self._send(200, {'ok': True, 'job': {k: v for k, v in job.items() if k != 'cancel'}})
            if path == '/api/media/cancel':
                return self._send(200, {'ok': self.app.downloads.cancel(str(body.get('id')))})
            if path == '/api/media/clear':
                self.app.downloads.clear()
                return self._send(200, {'ok': True})
            if path == '/api/settings':
                mb = body.get('max_mb')
                ck = body.get('cookies')
                s = self.app.settings.set(body.get('folder'), int(mb) if isinstance(mb, (int, str)) and str(mb).isdigit() else mb,
                                          ck if isinstance(ck, str) else None)
                media.clean_parts(s['folder'])
                return self._send(200, {'ok': True, 'settings': s})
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


def make_server(app, port=0):
    handler = type('H', (Handler,), {'app': app})
    srv = _Server(('127.0.0.1', port), handler)
    srv.daemon_threads = True
    app.port = srv.server_address[1]
    return srv

