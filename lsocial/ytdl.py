"""페이지 링크 내려받기 엔진 (yt-dlp).

YouTube(동영상 · Shorts · 라이브 다시보기 · 재생목록) · Instagram(릴스 · 게시물 영상) · X(트위터) 영상 ·
TikTok · Facebook · Vimeo · Reddit 등 yt-dlp 가 지원하는 사이트의 링크 → 화질 목록 → MP4 / MP3 로 내려받기.
- ffmpeg: imageio-ffmpeg 에 들어 있는 것 (없으면 PATH). 영상+음성 합치기 · MP3 변환에 씀.
- deno: YouTube 재생 서명 계산용 JS 런타임 (pip 패키지 deno, 없으면 PATH).
- 로그인이 필요한 링크(비공개 · 스토리 · 연령 제한)는 설정에서 고른 브라우저의 쿠키를 이 PC 안에서만 읽어 씀.
"""
import os
import re
import shutil
import threading

_lock = threading.Lock()
_cache = {}

COOKIE_BROWSERS = ('', 'firefox', 'chrome', 'edge', 'whale', 'brave', 'opera', 'vivaldi', 'chromium')
STD_HEIGHTS = (4320, 2160, 1440, 1080, 720, 480, 360, 240, 144)


def _which(key, finder):
    with _lock:
        if key not in _cache:
            try:
                _cache[key] = finder()
            except Exception:  # noqa: BLE001  패키지가 없거나 깨졌으면 PATH 로
                _cache[key] = None
            if not _cache[key]:
                _cache[key] = shutil.which(key)
        return _cache[key]


def ffmpeg_path():
    def f():
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    return _which('ffmpeg', f)


def deno_path():
    def f():
        import sys
        bundled = os.path.join(getattr(sys, '_MEIPASS', ''), 'deno_bin', 'deno.exe')
        if getattr(sys, 'frozen', False) and os.path.isfile(bundled):
            return bundled
        import deno
        return deno.find_deno_bin()
    return _which('deno', f)


def available():
    try:
        import yt_dlp  # noqa: F401
        return True
    except ImportError:
        return False


class _Log:
    def debug(self, msg):
        pass

    info = warning = debug

    def error(self, msg):
        pass


def base_opts(cookies=''):
    o = {'quiet': True, 'no_warnings': True, 'noprogress': True, 'logger': _Log(), 'socket_timeout': 20,
         'retries': 3, 'fragment_retries': 3, 'noplaylist': True, 'windowsfilenames': True, 'color': 'never',
         'concurrent_fragment_downloads': 4}
    ff = ffmpeg_path()
    if ff:
        o['ffmpeg_location'] = ff
    dn = deno_path()
    if dn:
        o['js_runtimes'] = {'deno': {'path': dn}}
    if cookies and cookies in COOKIE_BROWSERS:
        o['cookiesfrombrowser'] = (cookies,)
    return o


# ---- 오류 문장 → 한국어 ------------------------------------------------------
_ERR = [
    (r'sign in to confirm (your age|you.re not a bot)|age.restricted|inappropriate for some users',
     '로그인이 필요한 영상이에요 (연령 제한 · 봇 확인). 아래 저장 설정의 "로그인 쿠키 브라우저"에서 YouTube 에 로그인된 브라우저를 고른 뒤 다시 시도하세요.'),
    (r'private video|this video is private', '비공개 영상이에요. 볼 권한이 있는 계정의 브라우저 쿠키를 설정하면 받을 수 있어요.'),
    (r'login required|log in|logged-in|empty media response|requested content is not available|rate-limit',
     '로그인해야 보이는 게시물이에요(Instagram 은 자주 요구해요). 저장 설정의 "로그인 쿠키 브라우저"에서 로그인된 브라우저를 고른 뒤 다시 시도하세요. Chrome · Edge 가 안 되면 Firefox 를 쓰세요.'),
    (r'no video could be found|no video formats found|there.s no video', '이 게시물에는 영상이 없어요 (사진 · 글만 있는 게시물).'),
    (r'unsupported url', '지원하지 않는 사이트이거나 영상이 없는 페이지예요.'),
    (r'video unavailable|has been removed|does not exist|not available|404', '영상을 찾을 수 없어요 (삭제 · 비공개 · 지역 제한).'),
    (r'live event will begin|premieres in|is not live|is upcoming', '아직 시작하지 않은 라이브 · 최초 공개예요. 끝난 뒤 다시 시도하세요.'),
    (r'drm', 'DRM 으로 보호된 영상이라 받을 수 없어요.'),
    (r'could not copy .* cookie|failed to decrypt|cookie', '브라우저 쿠키를 읽지 못했어요. 그 브라우저를 완전히 닫고 다시 시도하거나, Firefox 를 고르세요.'),
    (r'timed out|getaddrinfo|connection|network is unreachable|ssl', '인터넷 연결이 불안정해요. 잠시 뒤 다시 시도하세요.'),
    (r'ffmpeg', '영상 변환 도구(ffmpeg)를 찾지 못했어요. 앱을 다시 설치해 주세요.'),
]


def friendly(e):
    raw = re.sub(r'\x1b\[[0-9;]*m', '', str(e))
    raw = re.sub(r'^ERROR:\s*', '', raw).strip()
    low = raw.lower()
    for pat, msg in _ERR:
        if re.search(pat, low):
            return msg
    return f'가져오지 못했어요: {raw[:200]}'


# ---- 링크 확인 (화질 목록) ---------------------------------------------------
def _fsize(f):
    return f.get('filesize') or f.get('filesize_approx') or 0


def _vfmt(h):
    return (f'bv*[height<={h}][vcodec^=avc1]+ba[ext=m4a]/bv*[height<={h}][ext=mp4]+ba[ext=m4a]/'
            f'bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b')


def options_for(info, has_ffmpeg=None):
    """yt-dlp info → 고를 수 있는 형식 목록 [{id, label, kind, ext, size}]"""
    has_ffmpeg = bool(ffmpeg_path()) if has_ffmpeg is None else has_ffmpeg
    fmts = info.get('formats') or []
    vids = [f for f in fmts if (f.get('vcodec') or 'none') != 'none' and f.get('height')]
    auds = [f for f in fmts if (f.get('acodec') or 'none') != 'none' and (f.get('vcodec') or 'none') == 'none']
    muxed = [f for f in vids if (f.get('acodec') or 'none') != 'none']
    pool = vids if has_ffmpeg else muxed
    best_a = max((_fsize(a) for a in auds if a.get('ext') == 'm4a'), default=0) or max((_fsize(a) for a in auds), default=0)
    out = []
    heights = sorted({f['height'] for f in pool}, reverse=True)
    picked = []
    for h in heights:                       # 1080 · 720 처럼 흔한 단계로 묶고, 비표준 높이는 가까운 단계로
        std = next((s for s in STD_HEIGHTS if h >= s * 0.9), h)
        if std not in [p[0] for p in picked]:
            picked.append((std, h))
    for std, h in picked[:8]:
        cand = [f for f in pool if f['height'] <= h]
        v = max(cand, key=lambda f: (f['height'], _fsize(f)), default=None)
        size = (_fsize(v) + (0 if v and (v.get('acodec') or 'none') != 'none' else best_a)) if v else 0
        fps = v.get('fps') if v else None
        label = f'{std}p' + (f' {int(fps)}fps' if fps and fps > 31 else '')
        out.append({'id': f'v{h}', 'label': label, 'kind': 'video', 'ext': 'mp4', 'size': size or None})
    if not out and (fmts or info.get('url')):
        out.append({'id': 'best', 'label': '최고 화질', 'kind': 'video', 'ext': info.get('ext') or 'mp4', 'size': None})
    if auds or muxed or info.get('acodec') not in (None, 'none'):
        if has_ffmpeg:
            out.append({'id': 'mp3', 'label': 'MP3 음성만', 'kind': 'audio', 'ext': 'mp3', 'size': best_a or None})
        out.append({'id': 'm4a', 'label': 'M4A 음성만 (원본 음질)', 'kind': 'audio', 'ext': 'm4a', 'size': best_a or None})
    return out


def probe(url, cookies='', playlist=False):
    import yt_dlp
    o = base_opts(cookies)
    o.update({'skip_download': True, 'extract_flat': 'in_playlist', 'noplaylist': not playlist, 'playlistend': 200})
    with yt_dlp.YoutubeDL(o) as y:
        info = y.extract_info(url, download=False)
    info = y.sanitize_info(info)
    res = {'title': (info.get('title') or info.get('id') or '')[:300], 'uploader': (info.get('uploader') or info.get('channel') or '')[:120],
           'duration': info.get('duration'), 'thumbnail': _thumb(info), 'site': info.get('extractor_key') or info.get('extractor') or '',
           'page': info.get('webpage_url') or url}
    if info.get('_type') == 'playlist':
        entries = [e for e in (info.get('entries') or []) if e]
        res.update({'playlist': True, 'count': len(entries),
                    'entries': [{'title': (e.get('title') or e.get('id') or '')[:120], 'duration': e.get('duration')} for e in entries[:10]]})
        if len(entries) == 1 and entries[0].get('formats'):
            res['options'] = options_for(entries[0])
        else:
            res['options'] = [{'id': f'v{h}', 'label': f'{h}p', 'kind': 'video', 'ext': 'mp4', 'size': None} for h in (1080, 720, 480, 360)]
            if ffmpeg_path():
                res['options'].append({'id': 'mp3', 'label': 'MP3 음성만', 'kind': 'audio', 'ext': 'mp3', 'size': None})
            res['options'].append({'id': 'm4a', 'label': 'M4A 음성만', 'kind': 'audio', 'ext': 'm4a', 'size': None})
    else:
        res.update({'playlist': False, 'options': options_for(info)})
    if not res['options']:
        raise ValueError('No video formats found')
    return res


def _thumb(info):
    t = info.get('thumbnail')
    if not t:
        ths = [x for x in (info.get('thumbnails') or []) if x.get('url')]
        if ths:
            t = ths[-1]['url']
    return t if isinstance(t, str) and t.startswith('https://') else ''


# ---- 내려받기 ----------------------------------------------------------------
def download_opts(option, tmpdir, filename='', playlist=False, cookies=''):
    o = base_opts(cookies)
    o['noplaylist'] = not playlist
    o['playlistend'] = 200
    o['paths'] = {'home': tmpdir, 'temp': tmpdir}
    stem = re.sub(r'[%]', '%%', filename) if filename and not playlist else ''
    if playlist:
        o['outtmpl'] = '%(playlist_index)03d %(title).100B [%(id)s].%(ext)s'
    else:
        o['outtmpl'] = (stem + '.%(ext)s') if stem else '%(title).120B [%(id)s].%(ext)s'
    has_ff = bool(ffmpeg_path())
    if option == 'mp3' and has_ff:
        o['format'] = 'ba/b'
        o['postprocessors'] = [{'key': 'FFmpegExtractAudio', 'preferredcodec': 'mp3', 'preferredquality': '192'}]
    elif option == 'm4a':
        o['format'] = 'ba[ext=m4a]/ba/b'
        if has_ff:
            o['postprocessors'] = [{'key': 'FFmpegExtractAudio', 'preferredcodec': 'm4a'}]
    elif option.startswith('v') and option[1:].isdigit():
        h = int(option[1:])
        o['format'] = _vfmt(h) if has_ff else f'b[height<={h}]/b'
        if has_ff:
            o['merge_output_format'] = 'mp4'
    else:
        o['format'] = 'bv*+ba/b' if has_ff else 'b'
        if has_ff:
            o['merge_output_format'] = 'mp4'
    return o


def valid_option(option):
    return option in ('best', 'mp3', 'm4a') or (isinstance(option, str) and re.fullmatch(r'v\d{2,4}', option) is not None)
