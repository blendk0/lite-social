"""밖의 주소를 가져올 때 쓰는 안전한 HTTP 클라이언트 (SSRF 방어).

- http · https 만, 포트는 80 · 443 만, 주소 안 사용자 정보(user:pass@) 거부.
- 이름을 직접 풀어서 모든 IP 가 공인(global) 주소일 때만 연결하고, 검사한 그 IP 로 연결한다
  (검사와 연결 사이에 DNS 가 바뀌는 리바인딩 차단). HTTPS 는 원래 호스트 이름으로 인증서를 확인한다.
- 리다이렉트는 직접 따라가며 단계마다 같은 검사를 다시 한다(최대 3번).
- 쿠키 · 인증 헤더를 보내지 않는다.
"""
import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit, urljoin

UA = 'LITE-Social/1.0 (+local app; user-initiated download)'
MAX_REDIRECTS = 3


class Blocked(Exception):
    """정책상 막은 주소. 메시지는 화면에 그대로 보여 줄 수 있다."""


def redact(url):
    """로그 · 화면용: 쿼리 · 조각 · 사용자 정보를 지운 주소."""
    try:
        p = urlsplit(url)
    except ValueError:
        return '(잘못된 주소)'
    host = p.hostname or ''
    port = f':{p.port}' if p.port else ''
    path = p.path if len(p.path) <= 120 else p.path[:117] + '...'
    q = '?…' if p.query else ''
    return f'{p.scheme}://{host}{port}{path}{q}'


def ip_allowed(ip):
    a = ipaddress.ip_address(ip)
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return a.is_global and not (a.is_multicast or a.is_reserved or a.is_loopback or a.is_link_local or a.is_private)


def is_private_literal(host):
    """주소에 IP 가 그대로 적혀 있고 그게 내부망 · 이 PC 면 True (DNS 조회 안 함)."""
    try:
        return not ip_allowed(host.strip('[]'))
    except ValueError:
        return False


class Guard:
    """주소 정책. 시험에서만 resolver · ip_ok · ports 를 바꿔 끼운다."""

    def __init__(self, ports=(80, 443), resolver=None, ip_ok=ip_allowed, timeout=15):
        self.ports = set(ports)
        self.resolver = resolver or self._resolve
        self.ip_ok = ip_ok
        self.timeout = timeout

    @staticmethod
    def _resolve(host, port):
        return [ai[4][0] for ai in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]

    def check(self, url):
        """→ (scheme, host, port, path+query, ip). 막히면 Blocked."""
        if not isinstance(url, str) or len(url) > 4096:
            raise Blocked('주소가 너무 길거나 비어 있어요.')
        try:
            p = urlsplit(url.strip())
            port = p.port
        except ValueError:
            raise Blocked('주소 모양이 잘못됐어요.')
        if p.scheme not in ('http', 'https'):
            raise Blocked('http · https 주소만 받아요.')
        if p.username is not None or p.password is not None:
            raise Blocked('주소 안에 아이디 · 비밀번호가 들어 있으면 받지 않아요.')
        host = (p.hostname or '').rstrip('.')
        if not host:
            raise Blocked('주소에 호스트가 없어요.')
        port = port or (443 if p.scheme == 'https' else 80)
        if port not in self.ports:
            raise Blocked(f'포트 {port} 는 받지 않아요 (80 · 443 만).')
        if host.lower() in ('localhost',) or host.lower().endswith(('.localhost', '.local', '.internal', '.lan', '.home.arpa')):
            raise Blocked('이 PC · 내부망 주소는 받지 않아요.')
        try:
            ipaddress.ip_address(host)
            ips = [host]
        except ValueError:
            try:
                ips = self.resolver(host, port)
            except (socket.gaierror, UnicodeError, OSError):
                raise Blocked('호스트 이름을 찾을 수 없어요.')
        if not ips:
            raise Blocked('호스트 이름을 찾을 수 없어요.')
        for ip in ips:
            try:
                ok = self.ip_ok(ip.split('%')[0])
            except ValueError:
                ok = False
            if not ok:
                raise Blocked('이 PC · 사설망 · 링크 로컬 같은 내부 주소로 이어져서 막았어요.')
        path = (p.path or '/') + (f'?{p.query}' if p.query else '')
        return p.scheme, host, port, path, ips[0]


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, ip, port, timeout, context):
        super().__init__(host, port, timeout=timeout, context=context)
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host, ip, port, timeout):
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


def open_url(url, guard=None, method='GET', headers=None):
    """→ (응답, 연결, 최종 주소). 호출한 쪽이 conn.close() 해야 한다."""
    guard = guard or Guard()
    ctx = ssl.create_default_context()
    for _ in range(MAX_REDIRECTS + 1):
        scheme, host, port, path, ip = guard.check(url)
        if scheme == 'https':
            conn = _PinnedHTTPS(host, ip, port, guard.timeout, ctx)
        else:
            conn = _PinnedHTTP(host, ip, port, guard.timeout)
        h = {'User-Agent': UA, 'Accept': '*/*', 'Accept-Encoding': 'identity', 'Connection': 'close'}
        h.update(headers or {})
        try:
            conn.request(method, path, headers=h)
            resp = conn.getresponse()
        except (OSError, http.client.HTTPException) as e:
            conn.close()
            raise ConnectionError(_net_msg(e))
        if resp.status in (301, 302, 303, 307, 308):
            loc = resp.getheader('Location')
            conn.close()
            if not loc:
                raise ConnectionError('서버가 빈 리다이렉트를 보냈어요.')
            url = urljoin(url, loc)
            continue
        return resp, conn, url
    raise Blocked(f'리다이렉트가 {MAX_REDIRECTS}번을 넘어서 멈췄어요.')


def _net_msg(e):
    if isinstance(e, ssl.SSLError):
        return '보안 연결(인증서)을 확인하지 못했어요.'
    if isinstance(e, socket.timeout):
        return '서버가 응답하지 않아요 (시간 초과).'
    if isinstance(e, ConnectionRefusedError):
        return '서버가 연결을 거부했어요.'
    return f'네트워크 오류: {e.__class__.__name__}'
