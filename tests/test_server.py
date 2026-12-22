"""로컬 서버: Host · CSRF 차단, 업로드 파싱 · 한도, 비교, 링크 확인, 권리 확인 없는 다운로드 거절, 정적 파일 경계."""
import http.client
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from lsocial import server  # noqa: E402

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures')


def fx(name):
    with open(os.path.join(FX, name), 'rb') as f:
        return f.read()


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix='lstest-srv-')
        st = server.Settings(os.path.join(cls.tmp, 'settings.json'))
        st.set(folder=os.path.join(cls.tmp, 'dl'))
        cls.quit = threading.Event()
        cls.app = server.App(settings=st, on_quit=cls.quit.set)
        cls.srv = server.make_server(cls.app, 0)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def req(self, method, path, body=None, headers=None, host=None):
        c = http.client.HTTPConnection('127.0.0.1', self.app.port, timeout=10)
        h = {'Host': host or f'127.0.0.1:{self.app.port}'}
        if method == 'POST':
            h['X-LS'] = '1'
        h.update(headers or {})
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            h.setdefault('Content-Type', 'application/json')
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        try:
            return r.status, json.loads(data), r
        except ValueError:
            return r.status, data, r

    def upload(self, data, name):
        return self.req('POST', '/api/follow/parse', data, {'X-Name': name, 'Content-Type': 'application/octet-stream'})

    def test_static_and_headers(self):
        st, body, r = self.req('GET', '/')
        self.assertEqual(st, 200)
        self.assertIn(b'LITE Social', body)
        self.assertIn("default-src 'self'", r.getheader('Content-Security-Policy'))
        self.assertEqual(r.getheader('X-Frame-Options'), 'DENY')
        for p in ('/../app.py', '/lsocial/server.py', '/%2e%2e/app.py', '/web/index.html', '/fonts/../../app.py'):
            self.assertEqual(self.req('GET', p)[0], 404, p)

    def test_host_and_csrf(self):
        self.assertEqual(self.req('GET', '/api/state', host='evil.example')[0], 421)
        self.assertEqual(self.req('POST', '/api/media/check', {'url': 'x'}, host='attacker.com:47960')[0], 421)
        self.assertEqual(self.req('POST', '/api/media/check', {'url': 'x'}, {'X-LS': ''})[0], 403)
        self.assertEqual(self.req('POST', '/api/media/check', {'url': 'x'}, {'Origin': 'https://evil.example'})[0], 403)
        self.assertEqual(self.req('POST', '/api/media/check', {'url': 'x'}, {'Origin': f'http://127.0.0.1:{self.app.port}'})[0], 200)

    def test_parse_and_compare(self):
        st, a, _ = self.upload(fx('ig_followers_1.html'), 'followers_1.html')
        self.assertEqual(st, 200, a)
        st, b, _ = self.upload(fx('ig_following_2025.json'), 'following.json')
        self.assertEqual(st, 200, b)
        st, r, _ = self.req('POST', '/api/follow/compare', {'sets': a['sets'] + b['sets']})
        ig = r['result']['instagram']
        self.assertEqual((ig['followers'], ig['following']), (3, 5))
        self.assertEqual([x['username'] for x in ig['not_back']], ['delta.x', 'echo__'])

    def test_zip_upload_streamed(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('connections/followers_and_following/followers_1.json', fx('ig_followers_1.json'))
            z.writestr('connections/followers_and_following/following.json', fx('ig_following_2025.json'))
            z.writestr('padding/blob.bin', os.urandom(17 * 1024 * 1024))     # 16 MB 넘김 → 임시 파일 경로
        st, r, _ = self.upload(buf.getvalue(), 'instagram-export.zip')
        self.assertEqual(st, 200, r)
        self.assertEqual(sorted(s['kind'] for s in r['sets']), ['followers', 'following'])
        left = [f for f in os.listdir(tempfile.gettempdir()) if f.startswith('lsocial-')]
        self.assertEqual(left, [])

    def test_bad_uploads(self):
        st, r, _ = self.upload(b'hello', 'x.txt')
        self.assertEqual(st, 422)
        self.assertIn('계정 센터', r['need'])
        st, r, _ = self.upload(fx('ig_close_friends.json'), 'close_friends.json')
        self.assertEqual(st, 422)
        self.assertIn('찾지 못했어요', r['error'])
        st, r, _ = self.upload(b'', 'empty.json')
        self.assertIn(st, (400, 422))
        old = server.MAX_UPLOAD
        server.MAX_UPLOAD = 1000
        try:
            st, r, _ = self.upload(b'[' + b' ' * 5000 + b']', 'big.json')
            self.assertEqual(st, 413)
        finally:
            server.MAX_UPLOAD = old

    def test_media_endpoints(self):
        st, r, _ = self.req('POST', '/api/media/check', {'url': 'https://youtu.be/dQw4w9WgXcQ'})
        self.assertEqual(r['info']['platform'], 'youtube')
        st, r, _ = self.req('POST', '/api/media/check', {'url': 'http://127.0.0.1/a.mp4'})
        self.assertFalse(r['info']['downloadable'])
        st, r, _ = self.req('POST', '/api/media/download', {'url': 'https://www.instagram.com/reel/ABCDEFG/', 'option': 'v1; x'})
        self.assertEqual(st, 400)

    def test_port_not_shared(self):
        # 이미 쓰는 포트에 두 번째 서버가 겹쳐 열리면 안 됨 (Windows SO_REUSEADDR 문제)
        with self.assertRaises(OSError):
            server.make_server(server.App(settings=self.app.settings), self.app.port)

    def test_settings(self):
        st, r, _ = self.req('POST', '/api/settings', {'max_mb': 99999})
        self.assertEqual(st, 400)
        st, r, _ = self.req('POST', '/api/settings', {'folder': '\\\\server\\share'})
        self.assertEqual(st, 400)
        st, r, _ = self.req('POST', '/api/settings', {'max_mb': 500})
        self.assertEqual((st, r['settings']['max_mb']), (200, 500))
        st, r, _ = self.req('GET', '/api/state')
        self.assertNotIn('users', json.dumps(r))


if __name__ == '__main__':
    unittest.main()
