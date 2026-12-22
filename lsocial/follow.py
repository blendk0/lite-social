"""Instagram · Threads 계정 데이터(공식 '내 정보 다운로드')에서 팔로워 · 팔로잉 목록을 읽는다.

- 파일 이름이 아니라 내용(JSON 최상위 키 · 항목 모양, HTML 제목 · 링크)으로 종류를 정한다.
- 모든 처리는 메모리에서 한다. 원본 · 결과를 디스크에 쓰지 않는다.
- HTML 은 html.parser 로 글자만 읽는다(스크립트 실행 · 외부 자원 요청 없음).
"""
import io
import json
import re
import zipfile
from html.parser import HTMLParser
from urllib.parse import urlsplit, unquote

MAX_FILE = 50 * 1024 * 1024          # JSON · HTML 한 파일 (압축 해제 뒤)
MAX_ZIP_READ = 300 * 1024 * 1024     # ZIP 안에서 읽는 총량
MAX_ZIP_ENTRIES = 200_000            # ZIP 목록 항목 수
MAX_RATIO = 200                      # 압축률이 이보다 크면 압축 폭탄으로 보고 건너뜀
MAX_USERS = 1_000_000                # 한 목록 최대 계정 수

USER_RE = re.compile(r'^[a-z0-9._]{1,30}$')
IG_HOSTS = {'instagram.com', 'www.instagram.com', 'm.instagram.com'}
TH_HOSTS = {'threads.net', 'www.threads.net', 'threads.com', 'www.threads.com'}
# 프로필이 아닌 instagram.com 경로
RESERVED = {'p', 'reel', 'reels', 'tv', 'stories', 'explore', 'accounts', 'direct', 'about', 'legal', 'developer',
            'web', 'api', 'graphql', 'challenge', 'privacy', 'emails', 'session', 'ar', 'static', 'share'}


class ParseError(ValueError):
    """사용자에게 그대로 보여 줄 수 있는 설명을 담는다."""


NEED = ('Instagram 앱 → 설정 → 계정 센터 → 내 정보와 권한 → 내 정보 다운로드 → "기기로 다운로드"에서 '
        '"팔로워 및 팔로잉"(Threads 는 Threads 정보)을 고르고 형식을 JSON 또는 HTML 로 받으세요. '
        '받은 ZIP 을 그대로 넣거나, 안의 followers_1 · following 파일을 넣으면 돼요.')


def normalize(name):
    """아이디 → 소문자 정규형. 규칙(영문 · 숫자 · . · _ , 1~30자)에 맞지 않으면 None."""
    if not isinstance(name, str):
        return None
    u = name.strip().lstrip('@').lower()
    if not USER_RE.match(u) or u.startswith('.') or u.endswith('.') or '..' in u:
        return None
    return u


def profile_url(username):
    """검증한 아이디로만 Instagram 프로필 주소를 만든다. 파일에 적힌 주소는 쓰지 않는다."""
    u = normalize(username)
    if not u:
        raise ValueError('잘못된 아이디')
    return f'https://www.instagram.com/{u}/'


def user_from_href(href):
    """instagram.com/<아이디>, instagram.com/_u/<아이디>, threads.net/@<아이디> → (아이디, 출처) 또는 (None, None)."""
    if not isinstance(href, str) or len(href) > 2048:
        return None, None
    try:
        p = urlsplit(href.strip())
    except ValueError:
        return None, None
    if p.scheme not in ('http', 'https'):
        return None, None
    host = (p.hostname or '').lower()
    segs = [unquote(s) for s in p.path.split('/') if s]
    if host in IG_HOSTS:
        src = 'instagram'
        if segs and segs[0] == '_u':
            segs = segs[1:]
        if not segs or segs[0].lower() in RESERVED:
            return None, None
        return normalize(segs[0]), src
    if host in TH_HOSTS:
        if not segs or not segs[0].startswith('@'):
            return None, None
        return normalize(segs[0]), 'threads'
    return None, None


# ---- 종류 판별 ---------------------------------------------------------------
# JSON 최상위 키 → 종류. 순서대로 비교 (제외 먼저)
_SKIP_WORDS = ('request', 'close_friend', 'blocked', 'unfollowed', 'restricted', 'hide_story', 'removed_suggestion',
               'dismissed', 'pending', 'hashtag')


def _kind_from_key(key):
    k = key.lower()
    if any(w in k for w in _SKIP_WORDS):
        return 'skip'
    if 'following' in k:
        return 'following'
    if 'follower' in k:
        return 'followers'
    return None


def _source_from_key(key):
    return 'threads' if key.lower().startswith('text_post_app') else None


_T_SKIP = ('request', 'close friend', 'blocked', 'unfollow', 'restricted', 'hide story', 'removed', 'pending',
           '요청', '친한 친구', '차단', '취소', '제한', '숨기', '삭제', 'リクエスト', '親しい友達', 'ブロック', '制限',
           'solicitud', 'demande', 'anfrage')
_T_FOLLOWING = ('following', '팔로잉', '팔로우 중', 'フォロー中', 'seguidos', 'seguindo', 'abonnements', 'gefolgt',
                'seguiti', '正在关注', '關注中')
_T_FOLLOWERS = ('followers', '팔로워', 'フォロワー', 'seguidores', 'abonnés', 'follower', '粉丝', '粉絲')


def _kind_from_title(title):
    t = (title or '').strip().lower()
    if not t:
        return None
    if any(w in t for w in _T_SKIP):
        return 'skip'
    if any(w in t for w in _T_FOLLOWING):
        return 'following'
    if any(w in t for w in _T_FOLLOWERS):
        return 'followers'
    return None


# ---- JSON --------------------------------------------------------------------
def _entry_user(e):
    """관계 항목 하나 → (아이디, 출처, 시각). 2024 이전: string_list_data[0].value,
    2025 이후 following: title + href(_u/아이디). 아이디 칸이 없으면 주소에서 읽는다."""
    if not isinstance(e, dict):
        return None, None, None
    sld = e.get('string_list_data')
    first = sld[0] if isinstance(sld, list) and sld and isinstance(sld[0], dict) else {}
    href = first.get('href') or e.get('href')
    hu, hsrc = user_from_href(href) if href else (None, None)
    ts = first.get('timestamp') if isinstance(first.get('timestamp'), (int, float)) else None
    for cand in (first.get('value'), e.get('title'), e.get('value')):
        u = normalize(cand) if isinstance(cand, str) and cand.strip() else None
        if u:
            return u, hsrc, ts
    return hu, hsrc, ts


def _looks_like_entries(lst):
    return isinstance(lst, list) and any(isinstance(e, dict) and isinstance(e.get('string_list_data'), list) for e in lst[:20])


def parse_json(data, name=''):
    """→ [{'source', 'kind', 'users': {아이디: 시각|None}, 'file', 'note'}]"""
    try:
        doc = json.loads(data.decode('utf-8-sig') if isinstance(data, bytes) else data)
    except (UnicodeDecodeError, ValueError) as e:
        raise ParseError(f'{name}: JSON 으로 읽을 수 없어요 ({e.__class__.__name__}). 파일이 잘렸거나 다른 형식이에요.')
    groups = []
    if isinstance(doc, list):              # Instagram followers_N.json: 최상위가 바로 목록
        if _looks_like_entries(doc):
            groups.append((None, None, doc))
    elif isinstance(doc, dict):
        for key, val in doc.items():
            if _looks_like_entries(val):
                groups.append((_kind_from_key(key), _source_from_key(key), val))
    out = []
    for kind, src, entries in groups:
        if kind == 'skip':
            continue
        users, srcs = {}, set()
        for e in entries:
            u, hsrc, ts = _entry_user(e)
            if u:
                users[u] = ts
                if hsrc:
                    srcs.add(hsrc)
                if len(users) > MAX_USERS:
                    raise ParseError(f'{name}: 계정이 {MAX_USERS:,}개를 넘어요.')
        if kind is None:
            # 키 없는 최상위 목록은 Instagram 팔로워 파일 모양
            kind = 'followers' if isinstance(doc, list) else 'unknown'
        source = src or ('threads' if srcs == {'threads'} else 'instagram')
        out.append({'source': source, 'kind': kind, 'users': users, 'file': name, 'note': ''})
    return out


# ---- HTML --------------------------------------------------------------------
class _Html(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ''
        self.heads = []           # 처음 몇 개 제목 글자 (title 이 비었을 때)
        self.users = {}
        self.srcs = set()
        self._in = None
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self._skip += 1
        elif tag == 'title':
            self._in = 'title'
        elif tag in ('h1', 'h2') and len(self.heads) < 3:
            self._in = 'head'
            self.heads.append('')
        elif tag == 'a':
            href = dict(attrs).get('href')
            u, src = user_from_href(href)
            if u:
                self.users.setdefault(u, None)
                self.srcs.add(src)
                if len(self.users) > MAX_USERS:
                    raise ParseError(f'계정이 {MAX_USERS:,}개를 넘어요.')

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self._skip = max(0, self._skip - 1)
        elif tag in ('title', 'h1', 'h2'):
            self._in = None

    def handle_data(self, d):
        if self._skip:
            return
        if self._in == 'title':
            self.title += d
        elif self._in == 'head' and self.heads:
            self.heads[-1] += d


def parse_html(data, name=''):
    text = data.decode('utf-8', errors='replace') if isinstance(data, bytes) else data
    p = _Html()
    try:
        p.feed(text)
        p.close()
    except ParseError as e:
        raise ParseError(f'{name}: {e}')
    if not p.users:
        return []
    kind = _kind_from_title(p.title)
    if kind is None:
        # 2025 이후 following.html 은 항목마다 h2 에 아이디가 있어 제목으로 못 쓰는 경우가 있음
        for h in p.heads:
            kind = _kind_from_title(h)
            if kind:
                break
    if kind == 'skip':
        return []
    source = 'threads' if p.srcs == {'threads'} else 'instagram'
    return [{'source': source, 'kind': kind or 'unknown', 'users': p.users, 'file': name, 'note': ''}]


# ---- 입구 --------------------------------------------------------------------
def _sniff(data):
    head = data[:512].lstrip(b'\xef\xbb\xbf \t\r\n')
    if data[:4] == b'PK\x03\x04':
        return 'zip'
    if head[:1] in (b'{', b'['):
        return 'json'
    if head[:1] == b'<':
        return 'html'
    return None


def _candidate(path):
    """ZIP 안에서 읽어 볼 후보. 종류는 내용으로 정하고, 여기서는 읽는 양만 줄인다."""
    p = path.replace('\\', '/').lower()
    return p.endswith(('.json', '.html', '.htm')) and ('follow' in p or '/threads/' in p or 'connections/' in p)


def parse_zip(fileobj, name=''):
    try:
        zf = zipfile.ZipFile(fileobj)
    except zipfile.BadZipFile:
        raise ParseError(f'{name}: ZIP 파일이 손상됐어요. 다시 내려받아 주세요.')
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ParseError(f'{name}: ZIP 안 파일이 너무 많아요 ({len(infos):,}개).')
        out, total, skipped = [], 0, []
        for zi in infos:
            if zi.is_dir() or not _candidate(zi.filename):
                continue
            if zi.flag_bits & 0x1:
                skipped.append(f'{zi.filename} (암호 걸림)')
                continue
            if zi.file_size > MAX_FILE:
                skipped.append(f'{zi.filename} (50 MB 초과)')
                continue
            if zi.compress_size and zi.file_size / zi.compress_size > MAX_RATIO:
                skipped.append(f'{zi.filename} (압축률 비정상)')
                continue
            if total + zi.file_size > MAX_ZIP_READ:
                raise ParseError(f'{name}: 읽어야 할 데이터가 300 MB 를 넘어요. "팔로워 및 팔로잉"만 골라 다시 받아 주세요.')
            with zf.open(zi) as f:
                data = f.read(MAX_FILE + 1)      # 헤더의 크기가 거짓이어도 한도 이상 읽지 않음
            if len(data) > MAX_FILE:
                skipped.append(f'{zi.filename} (50 MB 초과)')
                continue
            total += len(data)
            base = zi.filename.replace('\\', '/').split('/')[-1]
            try:
                out += parse_bytes(data, base, _nested=True)
            except ParseError:
                skipped.append(f'{zi.filename} (읽을 수 없음)')
        for s in out:
            s['note'] = f'{name} 안'
        return out, skipped


def parse_bytes(data, name='', _nested=False):
    """파일 하나(JSON · HTML · ZIP 바이트) → 목록 묶음들."""
    kind = _sniff(data)
    if kind == 'zip':
        if _nested:
            return []                      # ZIP 안의 ZIP 은 열지 않음
        sets, _ = parse_zip(io.BytesIO(data), name)
        return sets
    if len(data) > MAX_FILE:
        raise ParseError(f'{name}: 파일이 50 MB 를 넘어요.')
    if kind == 'json':
        return parse_json(data, name)
    if kind == 'html':
        return parse_html(data, name)
    raise ParseError(f'{name}: JSON · HTML · ZIP 파일이 아니에요.')


def parse_any(fileobj, name, size):
    """서버 입구. 큰 ZIP 은 파일 객체 그대로(메모리에 다 올리지 않음). → (묶음들, 건너뛴 것들)"""
    head = fileobj.read(4)
    fileobj.seek(0)
    if head == b'PK\x03\x04':
        return parse_zip(fileobj, name)
    if size > MAX_FILE:
        raise ParseError(f'{name}: JSON · HTML 파일은 50 MB 까지 받아요.')
    return parse_bytes(fileobj.read(), name), []


def to_wire(sets):
    """묶음 → 화면으로 보낼 모양 (아이디 목록 + 시각)."""
    return [{'source': s['source'], 'kind': s['kind'], 'file': s['file'], 'note': s['note'],
             'users': [[u, t] for u, t in s['users'].items()]} for s in sets]


def compare(sets):
    """출처별로 팔로잉 - 팔로워. sets: to_wire 모양(화면이 고른 종류 반영). → {출처: 결과}"""
    by = {}
    for s in sets:
        src = s.get('source') if s.get('source') in ('instagram', 'threads') else 'instagram'
        kind = s.get('kind')
        if kind not in ('followers', 'following'):
            continue
        d = by.setdefault(src, {'followers': {}, 'following': {}, 'files': {'followers': [], 'following': []}})
        users = s.get('users') or []
        if len(users) > MAX_USERS:
            raise ParseError('계정 수가 한도를 넘어요.')
        for item in users:
            if not isinstance(item, (list, tuple)) or not item:
                continue
            u = normalize(item[0])
            t = item[1] if len(item) > 1 and isinstance(item[1], (int, float)) else None
            if u:
                d[kind][u] = t
        d['files'][kind].append(str(s.get('file', ''))[:200])
    out = {}
    for src, d in by.items():
        fol, ing = d['followers'], d['following']
        missing = [k for k in ('followers', 'following') if not d['files'][k]]
        res = {'followers': len(fol), 'following': len(ing), 'missing': missing, 'files': d['files']}
        if not missing:
            nb = [{'username': u, 'url': profile_url(u), 'followed_at': t} for u, t in ing.items() if u not in fol]
            nb.sort(key=lambda r: r['username'])
            res.update(not_back=nb, mutual=sum(1 for u in ing if u in fol), fans=sum(1 for u in fol if u not in ing))
        out[src] = res
    return out
