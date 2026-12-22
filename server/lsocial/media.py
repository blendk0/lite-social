"""미디어 링크: 플랫폼 · 종류 판별 (데스크톱 앱 lsocial/media.py 의 앞부분 복사본).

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
