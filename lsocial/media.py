"""미디어 링크: 플랫폼 · 종류 판별, 내려받기.

- YouTube · Instagram · X · Threads · TikTok 등 페이지 링크 → ytdl(yt-dlp) 엔진으로 화질을 골라 MP4 / MP3 로 받는다.
- 파일을 바로 가리키는 링크(…/video.mp4 등) → 직접 받는다 (netguard 로 내부망 차단).
"""
import os
import re
import shutil
import threading
import time
import uuid
from urllib.parse import urlsplit, parse_qs, unquote

from . import netguard, ytdl

YT_HOSTS = {'youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com', 'youtu.be',
            'youtube-nocookie.com', 'www.youtube-nocookie.com'}
IG_HOSTS = {'instagram.com', 'www.instagram.com', 'm.instagram.com', 'instagr.am'}
X_HOSTS = {'x.com', 'www.x.com', 'twitter.com', 'www.twitter.com', 'mobile.twitter.com', 'mobile.x.com',
           'fxtwitter.com', 'vxtwitter.com', 'fixupx.com'}
TH_HOSTS = {'threads.net', 'www.threads.net', 'threads.com', 'www.threads.com'}
SHORT_HOSTS = {'t.co', 'bit.ly', 'tinyurl.com', 'goo.gl', 'vt.tiktok.com', 'vm.tiktok.com'}
YT_ID = re.compile(r'^[A-Za-z0-9_-]{11}$')
IG_CODE = re.compile(r'^[A-Za-z0-9_-]{5,64}$')
X_ID = re.compile(r'^\d{1,25}$')
MEDIA_EXT = {'.mp4': 'video', '.m4v': 'video', '.mov': 'video', '.webm': 'video', '.mkv': 'video',
             '.mp3': 'audio', '.m4a': 'audio', '.ogg': 'audio', '.oga': 'audio', '.opus': 'audio', '.wav': 'audio', '.flac': 'audio',
             '.jpg': 'image', '.jpeg': 'image', '.png': 'image', '.gif': 'image', '.webp': 'image'}
LOGIN_NOTE = '로그인해야 보이는 링크예요. 안 받아지면 저장 설정의 "로그인 쿠키 브라우저"를 고르세요.'


def _res(platform, kind, label, ok=False, reason='', **kw):
    r = {'platform': platform, 'kind': kind, 'label': label, 'downloadable': ok, 'reason': reason, 'engine': '', 'alternatives': []}
    r.update(kw)
    return r


def _page(platform, kind, label, url, host, **kw):
    """yt-dlp 로 받는 페이지 링크"""
    return _res(platform, kind, label, ok=True, engine='page', url=url, host=host, **kw)


def classify(url):
    """붙여 넣은 링크 → 판별 결과(dict). 네트워크를 쓰지 않는다."""
    if not isinstance(url, str) or not url.strip():
        return _res('none', 'empty', '빈 칸', reason='링크를 붙여 넣어 주세요.')
    url = url.strip()
    if len(url) > 4096:
        return _res('none', 'invalid', '잘못된 링크', reason='링크가 너무 길어요 (4096자까지).')
    if not re.match(r'^https?://', url, re.I):
        if re.match(r'^[a-z][a-z0-9+.-]*:', url, re.I):
            return _res('none', 'invalid', '잘못된 링크', reason='http · https 링크만 받아요.')
        url = 'https://' + url
    try:
        p = urlsplit(url)
        _ = p.port
    except ValueError:
        return _res('none', 'invalid', '잘못된 링크', reason='주소 모양이 잘못됐어요.')
    host = (p.hostname or '').lower().rstrip('.')
    if not host or '.' not in host and host != 'localhost':
        return _res('none', 'invalid', '잘못된 링크', reason='주소에 도메인이 없어요.')
    if host == 'localhost' or netguard.is_private_literal(host):
        return _res('none', 'blocked', '내부 주소', reason='이 PC · 내부망 주소는 받지 않아요.')
    segs = [unquote(s) for s in p.path.split('/') if s]
    q = parse_qs(p.query)

    if host in YT_HOSTS:
        vid, kind, label = None, None, None
        if host == 'youtu.be' and segs:
            vid, kind, label = segs[0], 'video', '동영상'
        elif segs[:1] == ['watch']:
            vid, kind, label = (q.get('v') or [''])[0], 'video', '동영상'
        elif segs[:1] in (['shorts'], ['live'], ['embed'], ['v']) and len(segs) > 1:
            vid = segs[1]
            kind, label = {'shorts': ('shorts', 'Shorts'), 'live': ('live', '라이브'), }.get(segs[0], ('video', '동영상'))
        elif segs[:1] == ['playlist'] and q.get('list'):
            return _page('youtube', 'playlist', '재생목록', url, host, playlist=True)
        elif segs and (segs[0].startswith('@') or segs[0] in ('channel', 'c', 'user')):
            return _res('youtube', 'channel', '채널', reason='채널 주소예요. 영상 · Shorts · 재생목록 링크를 붙여 넣어 주세요.')
        if vid is not None:
            if not YT_ID.match(vid or ''):
                return _res('youtube', 'invalid', '잘못된 YouTube 링크', reason='영상 ID(11자)가 없거나 모양이 달라요.')
            return _page('youtube', kind, label, f'https://www.youtube.com/watch?v={vid}', host, id=vid)
        return _res('youtube', 'unknown', 'YouTube 페이지', reason='영상 · Shorts · 재생목록 링크가 아니에요.')

    if host in IG_HOSTS:
        if segs and segs[0] == 'share':
            return _page('instagram', 'share', '공유 링크', url, host)
        if len(segs) >= 2 and segs[0] in ('p', 'reel', 'reels', 'tv'):
            if not IG_CODE.match(segs[1]):
                return _res('instagram', 'invalid', '잘못된 Instagram 링크', reason='게시물 코드 모양이 달라요.')
            kind, label = {'p': ('post', '게시물'), 'reel': ('reel', '릴스'), 'reels': ('reel', '릴스'), 'tv': ('video', '동영상')}[segs[0]]
            return _page('instagram', kind, label, url, host, id=segs[1])
        if len(segs) >= 2 and segs[0] == 'stories':
            if segs[1] == 'highlights':
                return _page('instagram', 'highlight', '스토리 하이라이트', url, host, reason=LOGIN_NOTE)
            return _page('instagram', 'story', '스토리', url, host, owner=segs[1], reason=LOGIN_NOTE)
        if len(segs) == 1 or (len(segs) == 2 and segs[1] in ('reels', 'tagged')):
            return _res('instagram', 'profile', '프로필', reason='프로필 주소예요. 게시물 · 릴스 · 스토리 링크를 붙여 넣어 주세요.')
        return _res('instagram', 'unknown', 'Instagram 페이지', reason='게시물 · 릴스 · 스토리 링크가 아니에요.')

    if host in X_HOSTS:
        if len(segs) >= 3 and segs[1] == 'status' and X_ID.match(segs[2]):
            is_video = len(segs) >= 4 and segs[3] in ('video', 'videos')
            return _page('x', 'video' if is_video else 'post', '영상' if is_video else '게시물',
                         f'https://x.com/{segs[0]}/status/{segs[2]}', host, id=segs[2])
        if len(segs) >= 3 and segs[0] == 'i' and segs[1] == 'status' and X_ID.match(segs[2]):
            return _page('x', 'post', '게시물', f'https://x.com/i/status/{segs[2]}', host, id=segs[2])
        return _res('x', 'unknown', 'X 페이지', reason='게시물(…/status/숫자) 링크가 아니에요.')

    if host in TH_HOSTS:
        return _page('threads', 'post', 'Threads 게시물', url, host)
    if host in SHORT_HOSTS:
        return _page('short', 'short', '짧은 주소', url, host)

    ext = os.path.splitext(segs[-1])[1].lower() if segs else ''
    if ext in MEDIA_EXT:
        kind = MEDIA_EXT[ext]
        label = {'video': '동영상 파일', 'audio': '오디오 파일', 'image': '이미지 파일'}[kind]
        return _res('direct', kind, label, ok=True, engine='direct', url=url, host=host, suggested=suggest_name(url, None, None))
    site = host[4:] if host.startswith('www.') else host
    return _page('other', 'page', site, url, host)


# ---- 파일 이름 · 형식 --------------------------------------------------------
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_RESERVED = {'con', 'prn', 'aux', 'nul', *(f'com{i}' for i in range(1, 10)), *(f'lpt{i}' for i in range(1, 10))}


def safe_name(name, fallback='download'):
    """사용자 · 서버가 준 이름 → Windows 에서 안전한 파일 이름 (경로 · 예약어 · 제어 문자 제거)."""
    name = (name or '').replace('\\', '/').split('/')[-1]
    name = _BAD.sub('_', name).strip(' .')
    stem, ext = os.path.splitext(name)
    if stem.lower() in _RESERVED or not stem:
        stem = fallback if not stem else f'_{stem}'
    stem = stem[:120].rstrip(' .') or fallback
    return stem + ext[:10]


def suggest_name(url, disposition, ctype):
    name = ''
    if disposition:
        m = re.search(r"filename\*=UTF-8''([^;]+)", disposition, re.I) or re.search(r'filename="?([^";]+)"?', disposition, re.I)
        if m:
            name = unquote(m.group(1))
    if not name:
        segs = [s for s in urlsplit(url).path.split('/') if s]
        name = unquote(segs[-1]) if segs else 'download'
    return safe_name(name)


# 앞부분 바이트 → (확장자, 종류)
def sniff(head):
    if len(head) >= 12 and head[4:8] == b'ftyp':
        brand = head[8:12]
        if brand in (b'M4A ', b'M4B '):
            return '.m4a', 'audio'
        if brand == b'qt  ':
            return '.mov', 'video'
        return '.mp4', 'video'
    if head[:4] == b'\x1aE\xdf\xa3':
        return ('.webm' if b'webm' in head[:64] else '.mkv'), 'video'
    if head[:3] == b'ID3' or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0 and head[1] & 0x06):
        return '.mp3', 'audio'
    if head[:4] == b'OggS':
        return '.ogg', 'audio'
    if head[:4] == b'fLaC':
        return '.flac', 'audio'
    if head[:4] == b'RIFF' and head[8:12] == b'WAVE':
        return '.wav', 'audio'
    if head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        return '.webp', 'image'
    if head[:3] == b'\xff\xd8\xff':
        return '.jpg', 'image'
    if head[:8] == b'\x89PNG\r\n\x1a\n':
        return '.png', 'image'
    if head[:6] in (b'GIF87a', b'GIF89a'):
        return '.gif', 'image'
    return None, None


SAME_EXT = {'.jpeg': '.jpg', '.m4v': '.mp4', '.oga': '.ogg', '.opus': '.ogg'}


def unique_path(folder, name):
    stem, ext = os.path.splitext(name)
    path = os.path.join(folder, name)
    i = 2
    while os.path.exists(path):
        path = os.path.join(folder, f'{stem} ({i}){ext}')
        i += 1
    return path


# ---- 내려받기 작업 -----------------------------------------------------------
PART = '.lsocial-part'
PARTDIR = '.lsocial-partdir'
OK_CTYPES = ('video/', 'audio/', 'image/', 'application/octet-stream', 'binary/octet-stream', 'application/mp4', 'application/ogg')


class Downloads:
    """내려받기 작업 목록 (메모리). 받은 파일 말고는 아무것도 저장하지 않는다."""

    def __init__(self, guard=None, chunk=256 * 1024, max_jobs=3, log=None):
        self.guard = guard
        self.chunk = chunk
        self.max_jobs = max_jobs
        self.jobs = {}
        self.lock = threading.Lock()
        self.log = log or (lambda msg: None)

    def list(self):
        with self.lock:
            return [dict(j, cancel=None) for j in sorted(self.jobs.values(), key=lambda j: -j['started'])][:50]

    def get(self, jid):
        with self.lock:
            j = self.jobs.get(str(jid or ''))
            return dict(j, cancel=None) if j else None

    def start(self, url, folder, filename, max_bytes=None, option='', playlist=False, cookies='', title=''):
        info = classify(url)
        if not info['downloadable']:
            raise ValueError(info['reason'] or '내려받을 수 없는 링크예요.')
        if folder and not os.path.isdir(folder) and not folder.startswith('\\\\'):
            try:
                os.makedirs(folder, exist_ok=True)      # 기본 폴더(다운로드\LITE Social)는 처음엔 없음
            except OSError:
                pass
        if not folder or not os.path.isdir(folder):
            raise ValueError('저장 폴더가 없어요. 설정에서 폴더를 확인해 주세요.')
        page =info['engine'] == 'page'
        if page:
            if not ytdl.available():
                raise ValueError('내려받기 엔진(yt-dlp)이 설치되어 있지 않아요. 앱을 다시 설치해 주세요.')
            option = option or 'v1080'
            if not ytdl.valid_option(option):
                raise ValueError('형식(화질)을 골라 주세요.')
        with self.lock:
            busy = sum(1 for j in self.jobs.values() if j['state'] in ('queued', 'running', 'processing'))
            if busy >= self.max_jobs:
                raise ValueError(f'동시에 {self.max_jobs}개까지 받아요. 끝난 뒤 다시 시도하세요.')
            jid = uuid.uuid4().hex[:12]
            if page:
                stem = os.path.splitext(safe_name(filename))[0] if filename else ''
                shown = stem or safe_name((title or info.get('label') or 'download')[:120])
                name = shown + ('.' + ('mp3' if option == 'mp3' else 'm4a' if option == 'm4a' else 'mp4') if not playlist else ' (재생목록)')
            else:
                stem, name = '', safe_name(filename or info['suggested'])
            job = {'id': jid, 'url': netguard.redact(info['url']), 'host': info['host'], 'folder': folder,
                   'name': name, 'state': 'queued', 'got': 0, 'total': None, 'phase': '', 'option': option,
                   'error': '', 'path': '', 'paths': [], 'kind': '', 'started': time.time(), 'ended': None, 'cancel': False}
            self.jobs[jid] = job
        if page:
            args, target = (job, info['url'], option, stem, bool(playlist), cookies, max_bytes), self._run_page
        else:
            args, target = (job, info['url'], max_bytes), self._run
        threading.Thread(target=target, args=args, daemon=True, name=f'dl-{jid}').start()
        return dict(job)

    def _run_page(self, job, url, option, stem, playlist, cookies, max_bytes):
        import yt_dlp
        tmp = os.path.join(job['folder'], f'.{job["id"]}{PARTDIR}')
        done_bytes = {}

        def hook(d):
            if job['cancel']:
                raise yt_dlp.utils.DownloadCancelled('취소했어요.')
            fn = d.get('filename') or ''
            if d.get('status') == 'downloading':
                cur = d.get('downloaded_bytes') or 0
                tot = d.get('total_bytes') or d.get('total_bytes_estimate')
                prev = sum(v for k, v in done_bytes.items() if k != fn)
                got = prev + cur
                info = d.get('info_dict') or {}
                n, idx = info.get('n_entries'), info.get('playlist_index')
                part = '영상' if (info.get('vcodec') or 'none') != 'none' else '음성'
                phase = f'{part} 받는 중' + (f' ({idx}/{n})' if playlist and n and idx else '')
                speed = d.get('speed')
                if speed:
                    phase += f' · {_mb(speed)}/s'
                self._set(job, state='running', got=got, total=(prev + tot) if tot else None, phase=phase)
            elif d.get('status') == 'finished':
                done_bytes[fn] = d.get('total_bytes') or d.get('downloaded_bytes') or 0

        def pp_hook(d):
            if job['cancel']:
                raise yt_dlp.utils.DownloadCancelled('취소했어요.')
            if d.get('status') == 'started':
                name = d.get('postprocessor') or ''
                self._set(job, state='processing', phase='MP3 로 바꾸는 중' if 'Extract' in name else '영상 · 음성 합치는 중' if 'Merger' in name else '마무리하는 중')

        try:
            os.makedirs(tmp, exist_ok=True)
            self._set(job, state='running', phase='준비하는 중')
            o = ytdl.download_opts(option, tmp, stem, playlist, cookies)
            o['progress_hooks'] = [hook]
            o['postprocessor_hooks'] = [pp_hook]
            with yt_dlp.YoutubeDL(o) as y:
                rc = y.download([url])
            if job['cancel']:
                raise InterruptedError('취소했어요.')
            files = [f for f in os.listdir(tmp) if os.path.isfile(os.path.join(tmp, f))
                     and not f.endswith(('.part', '.ytdl', '.temp')) and '.part-Frag' not in f and not re.search(r'\.f\d+\.\w+$', f)]
            if not files:
                raise IOError('받은 파일이 없어요.' + (' 일부 항목이 실패했어요.' if rc else ''))
            files.sort()
            moved = []
            with self.lock:
                for f in files:
                    dest = unique_path(job['folder'], safe_name(f))
                    shutil.move(os.path.join(tmp, f), dest)
                    moved.append(dest)
            total = sum(os.path.getsize(p) for p in moved)
            ext = os.path.splitext(moved[0])[1].lower()
            kind = MEDIA_EXT.get(ext, 'video')
            name = os.path.basename(moved[0]) if len(moved) == 1 else f'{len(moved)}개 파일 · {os.path.basename(moved[0])} 외'
            self._set(job, state='done', path=moved[0], paths=moved, name=name, kind=kind, got=total, total=total, phase='', ended=time.time())
            self.log(f'done page {job["url"]} -> {len(moved)} files {total}B')
        except (InterruptedError, yt_dlp.utils.DownloadCancelled):
            self._set(job, state='canceled', error='취소했어요.', phase='', ended=time.time())
        except Exception as e:  # noqa: BLE001  yt-dlp 오류는 종류가 많음 → 한국어 안내로
            msg = str(e) if isinstance(e, (IOError, OSError)) and not isinstance(e, yt_dlp.utils.YoutubeDLError) and e.args and isinstance(e.args[0], str) else ytdl.friendly(e)
            self._set(job, state='failed', error=msg, phase='', ended=time.time())
            self.log(f'fail page {job["url"]}: {str(e)[:300]!r}')
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def cancel(self, jid):
        with self.lock:
            j = self.jobs.get(jid)
            if j and j['state'] in ('queued', 'running', 'processing'):
                j['cancel'] = True
                return True
        return False

    def clear(self):
        with self.lock:
            for k in [k for k, j in self.jobs.items() if j['state'] not in ('queued', 'running', 'processing')]:
                del self.jobs[k]

    def _set(self, job, **kw):
        with self.lock:
            job.update(kw)

    def _run(self, job, url, max_bytes):
        part = os.path.join(job['folder'], f'.{job["id"]}{PART}')
        conn = None
        try:
            self._set(job, state='running')
            resp, conn, final = netguard.open_url(url, self.guard)
            if resp.status == 404:
                raise IOError('파일이 없어요 (404).')
            if resp.status in (401, 403):
                raise IOError(f'서버가 접근을 거부했어요 ({resp.status}). 로그인 · 권한이 필요한 파일은 받지 않아요.')
            if resp.status >= 500:
                raise IOError(f'서버 오류예요 ({resp.status}). 잠시 뒤 다시 시도하세요.')
            if resp.status != 200:
                raise IOError(f'서버 응답이 {resp.status} 이에요.')
            ctype = (resp.getheader('Content-Type') or '').split(';')[0].strip().lower()
            if ctype and not ctype.startswith(OK_CTYPES):
                raise IOError(f'미디어 파일이 아니에요 (서버가 알려 준 형식: {ctype[:60]}).')
            total = resp.getheader('Content-Length')
            total = int(total) if total and total.isdigit() else None
            if max_bytes and total is not None and total > max_bytes:
                raise IOError(f'파일이 {_mb(total)} 로 한도({_mb(max_bytes)})를 넘어요.')
            free = shutil.disk_usage(job['folder']).free
            if total is not None and total + 200 * 1024 * 1024 > free:
                raise IOError(f'저장 폴더 디스크 공간이 모자라요 (남은 공간 {_mb(free)}).')
            self._set(job, total=total)
            got, head = 0, b''
            with open(part, 'xb') as f:
                while True:
                    if job['cancel']:
                        raise InterruptedError('취소했어요.')
                    try:
                        buf = resp.read(self.chunk)
                    except (OSError, ValueError) as e:
                        raise IOError(f'받는 중 연결이 끊겼어요 ({e.__class__.__name__}). 다시 시도하세요.')
                    if not buf:
                        break
                    got += len(buf)
                    if max_bytes and got > max_bytes:
                        raise IOError(f'파일이 한도({_mb(max_bytes)})를 넘어서 멈췄어요.')
                    if len(head) < 64:
                        head += buf[:64 - len(head)]
                    f.write(buf)
                    self._set(job, got=got)
                f.flush()
                os.fsync(f.fileno())
            if total is not None and got != total:
                raise IOError(f'받다가 끊겼어요 ({_mb(got)} / {_mb(total)}). 다시 시도하세요.')
            ext, kind = sniff(head)
            if not ext:
                raise IOError('받은 내용이 동영상 · 오디오 · 이미지 파일이 아니에요.')
            stem, uext = os.path.splitext(job['name'])
            if SAME_EXT.get(uext.lower(), uext.lower()) != ext:
                stem = job['name'] if uext.lower() not in MEDIA_EXT else stem
            name = safe_name(stem + ext)
            with self.lock:                      # 같은 이름 확인과 바꾸기를 한 번에
                dest = unique_path(job['folder'], name)
                os.replace(part, dest)
            self._set(job, state='done', path=dest, paths=[dest], name=os.path.basename(dest), kind=kind, got=got, ended=time.time())
            self.log(f'done {job["url"]} -> {os.path.basename(dest)} {got}B')
        except InterruptedError as e:
            self._set(job, state='canceled', error=str(e), ended=time.time())
        except netguard.Blocked as e:
            self._set(job, state='failed', error=str(e), ended=time.time())
        except (IOError, OSError, ConnectionError) as e:
            msg = str(e) if e.errno is None and e.args and isinstance(e.args[0], str) else _os_msg(e)
            self._set(job, state='failed', error=msg, ended=time.time())
            self.log(f'fail {job["url"]}: {msg}')
        except Exception as e:  # noqa: BLE001  예상 못 한 오류도 화면에 남기고 임시 파일 정리
            self._set(job, state='failed', error=f'알 수 없는 오류: {e.__class__.__name__}', ended=time.time())
            self.log(f'fail {job["url"]}: {e!r}')
        finally:
            if conn:
                conn.close()
            if os.path.exists(part):
                try:
                    os.remove(part)
                except OSError:
                    pass


def _os_msg(e):
    if getattr(e, 'errno', None) == 28:
        return '디스크 공간이 모자라요.'
    if isinstance(e, PermissionError):
        return '저장 폴더에 쓸 권한이 없어요.'
    if isinstance(e, FileExistsError):
        return '임시 파일 이름이 겹쳤어요. 다시 시도하세요.'
    if getattr(e, 'errno', None):
        return f'파일을 쓰지 못했어요 ({e.__class__.__name__}).'
    return str(e) or e.__class__.__name__


def _mb(n):
    return f'{n / 1024 / 1024:.1f} MB'


def clean_parts(folder, older=0):
    """앱이 강제로 꺼져 남은 임시 파일(.lsocial-part) 정리. → 지운 개수"""
    n = 0
    try:
        for f in os.listdir(folder):
            p = os.path.join(folder, f)
            if f.endswith(PARTDIR) and os.path.isdir(p) and (older <= 0 or time.time() - os.path.getmtime(p) >= older):
                shutil.rmtree(p, ignore_errors=True)
                n += 1
            elif f.endswith(PART):
                if older <= 0 or time.time() - os.path.getmtime(p) >= older:   # 시각이 살짝 미래로 찍혀도 0 이면 지움
                    try:
                        os.remove(p)
                        n += 1
                    except OSError:
                        pass
    except OSError:
        pass
    return n
