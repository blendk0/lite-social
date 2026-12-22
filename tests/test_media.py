"""미디어 링크: 판별 · 안내, SSRF 차단, 직접 파일 내려받기(진행 · 중복 · 실패 · 임시 파일 정리)."""
import http.server
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from lsocial import media, netguard, ytdl  # noqa: E402

MP4 = b'\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2' + b'\x00' * 4000
PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 500


class Classify(unittest.TestCase):
    def c(self, url):
        return media.classify(url)

    def test_youtube(self):
        for u, kind, ok in [('https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10', 'video', True), ('https://youtu.be/dQw4w9WgXcQ', 'video', True),
                            ('youtube.com/shorts/dQw4w9WgXcQ', 'shorts', True), ('https://m.youtube.com/live/dQw4w9WgXcQ', 'live', True),
                            ('https://www.youtube.com/playlist?list=PL123', 'playlist', True), ('https://www.youtube.com/@someone', 'channel', False)]:
            r = self.c(u)
            self.assertEqual((r['platform'], r['kind'], r['downloadable']), ('youtube', kind, ok), u)
            if ok:
                self.assertEqual(r['engine'], 'page')
        self.assertEqual(self.c('https://youtu.be/dQw4w9WgXcQ?si=x')['url'], 'https://www.youtube.com/watch?v=dQw4w9WgXcQ')
        self.assertEqual(self.c('https://www.youtube.com/watch?v=short')['kind'], 'invalid')

    def test_instagram(self):
        for u, kind, ok in [('https://www.instagram.com/p/C1a2B3c4D5e/', 'post', True), ('https://instagram.com/reel/C1a2B3c4D5e/?igsh=abc', 'reel', True),
                            ('https://www.instagram.com/stories/some.user/3141592653589793238/', 'story', True),
                            ('https://www.instagram.com/stories/highlights/17900000000000000/', 'highlight', True),
                            ('https://www.instagram.com/some.user/', 'profile', False), ('https://www.instagram.com/share/reel/abc/', 'share', True)]:
            r = self.c(u)
            self.assertEqual((r['platform'], r['kind'], r['downloadable']), ('instagram', kind, ok), u)
        self.assertIn('로그인', self.c('https://www.instagram.com/stories/a/1/')['reason'])

    def test_x(self):
        r = self.c('https://x.com/someone/status/1790000000000000000/video/1')
        self.assertEqual((r['platform'], r['kind'], r['downloadable'], r['url']), ('x', 'video', True, 'https://x.com/someone/status/1790000000000000000'))
        r = self.c('https://twitter.com/someone/status/1790000000000000000?s=20')
        self.assertEqual((r['kind'], r['downloadable']), ('post', True))
        self.assertFalse(self.c('https://x.com/home')['downloadable'])

    def test_direct_page_and_blocked(self):
        r = self.c('https://upload.example.org/files/My%20Clip.webm?token=secret')
        self.assertEqual((r['platform'], r['kind'], r['downloadable'], r['suggested'], r['engine']), ('direct', 'video', True, 'My Clip.webm', 'direct'))
        for u in ('https://www.tiktok.com/@a/video/1', 'https://t.co/abc', 'https://www.threads.net/@a/post/x', 'https://vimeo.com/1'):
            r = self.c(u)
            self.assertEqual((r['downloadable'], r['engine']), (True, 'page'), u)
        for u in ('', 'ftp://a.com/x.mp4', 'javascript:alert(1)', 'notaurl', 'https://a.com:99999/x.mp4', 'http://localhost/a.mp4',
                  'http://127.0.0.1/a.mp4', 'http://192.168.0.1/watch', 'http://[::1]/x'):
            self.assertFalse(self.c(u)['downloadable'], u)

    def test_options(self):
        info = {'formats': [
            {'format_id': '18', 'height': 360, 'vcodec': 'avc1', 'acodec': 'mp4a', 'ext': 'mp4', 'filesize': 1000},
            {'format_id': '137', 'height': 1080, 'vcodec': 'avc1', 'acodec': 'none', 'ext': 'mp4', 'filesize': 9000, 'fps': 60},
            {'format_id': '136', 'height': 720, 'vcodec': 'avc1', 'acodec': 'none', 'ext': 'mp4', 'filesize': 5000},
            {'format_id': '140', 'vcodec': 'none', 'acodec': 'mp4a', 'ext': 'm4a', 'filesize': 300}]}
        o = ytdl.options_for(info, has_ffmpeg=True)
        self.assertEqual([x['id'] for x in o], ['v1080', 'v720', 'v360', 'mp3', 'm4a'])
        self.assertEqual(o[0]['label'], '1080p 60fps')
        self.assertEqual(o[0]['size'], 9300)
        o = ytdl.options_for(info, has_ffmpeg=False)
        self.assertEqual([x['id'] for x in o], ['v360', 'm4a'])
        self.assertTrue(ytdl.valid_option('v1080') and ytdl.valid_option('mp3'))
        self.assertFalse(ytdl.valid_option('v1080; rm') or ytdl.valid_option(''))
        self.assertIn('로그인', ytdl.friendly('ERROR: [youtube] x: Sign in to confirm your age'))
        d = ytdl.download_opts('mp3', 'C:\\tmp', 'my 100%')
        self.assertEqual(d['outtmpl'], 'my 100%%.%(ext)s')
    def test_safe_name(self):
        self.assertEqual(media.safe_name('..\\..\\Windows\\evil.mp4'), 'evil.mp4')
        self.assertEqual(media.safe_name('CON.mp4'), '_CON.mp4')
        self.assertEqual(media.safe_name('a<b>:c?.mp4'), 'a_b__c_.mp4')
        self.assertEqual(media.safe_name('   ...  '), 'download')
        self.assertTrue(len(media.safe_name('x' * 500 + '.mp4')) <= 124)

    def test_sniff(self):
        self.assertEqual(media.sniff(MP4[:64]), ('.mp4', 'video'))
        self.assertEqual(media.sniff(PNG[:64]), ('.png', 'image'))
        self.assertEqual(media.sniff(b'\x1aE\xdf\xa3\x01\x00\x00\x00webm'), ('.webm', 'video'))
        self.assertEqual(media.sniff(b'<!DOCTYPE html>'), (None, None))


class Guard(unittest.TestCase):
    def test_blocks_internal(self):
        g = netguard.Guard()
        for u in ('http://127.0.0.1/a.mp4', 'http://10.0.0.5/a.mp4', 'http://192.168.0.1/a.mp4', 'http://169.254.169.254/latest/meta-data',
                  'http://[::1]/a.mp4', 'http://[::ffff:127.0.0.1]/a.mp4', 'http://100.64.0.1/a.mp4', 'http://0.0.0.0/a.mp4',
                  'http://localhost/a.mp4', 'http://printer.local/a.mp4', 'https://example.com:8443/a.mp4',
                  'http://user:pw@example.com/a.mp4', 'file:///C:/Windows/win.ini', 'gopher://example.com/'):
            with self.assertRaises(netguard.Blocked, msg=u):
                g.check(u)

    def test_dns_to_private_blocked(self):
        g = netguard.Guard(resolver=lambda h, p: ['93.184.216.34', '10.1.2.3'])     # 하나라도 내부면 막음
        with self.assertRaises(netguard.Blocked):
            g.check('https://mixed.example/a.mp4')
        g = netguard.Guard(resolver=lambda h, p: ['93.184.216.34'])
        self.assertEqual(g.check('https://ok.example/a.mp4?x=1')[1:], ('ok.example', 443, '/a.mp4?x=1', '93.184.216.34'))

    def test_redact(self):
        self.assertEqual(netguard.redact('https://u:p@cdn.example.com/a/b.mp4?sig=SECRET#frag'), 'https://cdn.example.com/a/b.mp4?…')
        self.assertNotIn('SECRET', netguard.redact('https://x.com/a?token=SECRET'))


# ---- 시험용 파일 서버 -----------------------------------------------------------
class FileHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        p = self.path.split('?')[0]
        if p == '/clip.mp4':
            return self._ok(MP4, 'video/mp4')
        if p == '/pic.jpg':
            big = self.path.endswith('?big')
            return self._ok(PNG_OR_JPG if big else b'\xff\xd8\xff\xe0small', 'image/jpeg')
        if p == '/pic':
            return self._ok(PNG, 'application/octet-stream', disposition='attachment; filename="photo.png"')
        if p == '/fake.mp4':
            return self._ok(b'<html>not a video</html>' + b' ' * 100, 'application/octet-stream')
        if p == '/page.mp4':
            return self._ok(b'<html></html>', 'text/html')
        if p == '/big.mp4':
            return self._ok(MP4 * 50, 'video/mp4')
        if p == '/nolen.mp4':
            self.send_response(200)
            self.send_header('Content-Type', 'video/mp4')
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(MP4 * 50)
            return
        if p == '/cut.mp4':
            self.send_response(200)
            self.send_header('Content-Type', 'video/mp4')
            self.send_header('Content-Length', str(len(MP4) * 10))
            self.end_headers()
            self.wfile.write(MP4)
            self.wfile.flush()
            self.connection.close()
            return
        if p == '/slow.mp4':
            self.send_response(200)
            self.send_header('Content-Type', 'video/mp4')
            self.send_header('Content-Length', str(len(MP4) * 100))
            self.end_headers()
            try:
                for _ in range(100):
                    self.wfile.write(MP4)
                    time.sleep(0.05)
            except OSError:
                pass
            return
        if p == '/err.mp4':
            return self._ok(b'oops', 'text/plain', code=500)
        if p == '/redir.mp4':
            return self._redir('/clip.mp4')
        if p == '/loop.mp4':
            return self._redir('/loop.mp4')
        if p == '/internal.mp4':
            return self._redir('http://10.0.0.1/clip.mp4')
        self._ok(b'no', 'text/plain', code=404)

    def _ok(self, body, ctype, code=200, disposition=None):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        if disposition:
            self.send_header('Content-Disposition', disposition)
        self.end_headers()
        self.wfile.write(body)

    def _redir(self, loc):
        self.send_response(302)
        self.send_header('Location', loc)
        self.send_header('Content-Length', '0')
        self.end_headers()


class Download(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), FileHandler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        # files.test → 127.0.0.1 로 풀고, 시험 서버 IP 만 허용 (다른 내부 주소는 그대로 막힘)
        cls.guard = netguard.Guard(ports=(cls.port, 80), resolver=lambda h, p: ['127.0.0.1'],
                                   ip_ok=lambda ip: ip == '127.0.0.1' or netguard.ip_allowed(ip), timeout=5)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='lstest-dl-')
        self.dl = media.Downloads(guard=self.guard, chunk=1024)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def url(self, path):
        return f'http://files.test:{self.port}{path}'

    def run_job(self, path, name=None, max_bytes=10 ** 7, wait=10):
        j = self.dl.start(self.url(path), self.dir, name, max_bytes)
        end = time.time() + wait
        while time.time() < end:
            cur = {x['id']: x for x in self.dl.list()}[j['id']]
            if cur['state'] not in ('queued', 'running'):
                return cur
            time.sleep(0.02)
        self.fail('시간 초과')

    def leftovers(self):
        return [f for f in os.listdir(self.dir) if f.endswith(media.PART)]

    def test_ok_and_duplicate(self):
        a = self.run_job('/clip.mp4?sig=SECRET')
        self.assertEqual((a['state'], a['name'], a['kind'], a['got']), ('done', 'clip.mp4', 'video', len(MP4)))
        self.assertNotIn('SECRET', a['url'])
        with open(a['path'], 'rb') as f:
            self.assertEqual(f.read(), MP4)
        b = self.run_job('/clip.mp4')
        self.assertEqual(b['name'], 'clip (2).mp4')
        self.assertEqual(self.leftovers(), [])

    def test_user_name_and_extension_from_content(self):
        r = self.run_job('/clip.mp4', name='내 영상.webm')        # 실제 내용은 mp4
        self.assertEqual(r['name'], '내 영상.mp4')
        r = self.run_job('/clip.mp4', name='..\\..\\evil')
        self.assertEqual(os.path.dirname(r['path']), self.dir)
        self.assertEqual(r['name'], 'evil.mp4')

    def test_redirect_followed(self):
        self.assertEqual(self.run_job('/redir.mp4')['state'], 'done')

    def test_failures_clean_up(self):
        cases = {'/fake.mp4': '아니에요', '/page.mp4': 'text/html', '/err.mp4': '500', '/nope.mp4': '404',
                 '/loop.mp4': '리다이렉트', '/internal.mp4': '내부', '/cut.mp4': '끊'}
        for path, want in cases.items():
            r = self.run_job(path)
            self.assertEqual(r['state'], 'failed', path)
            self.assertIn(want, r['error'], (path, r['error']))
        self.assertEqual(self.leftovers(), [])
        self.assertEqual(os.listdir(self.dir), [])

    def test_size_limit(self):
        r = self.run_job('/big.mp4', max_bytes=len(MP4) * 10)          # Content-Length 로 바로 거절
        self.assertIn('한도', r['error'])
        r = self.run_job('/nolen.mp4', max_bytes=len(MP4) * 10)        # 길이 없음 → 받다가 멈춤
        self.assertEqual(r['state'], 'failed')
        self.assertIn('한도', r['error'])
        self.assertEqual(os.listdir(self.dir), [])

    def test_cancel(self):
        j = self.dl.start(self.url('/slow.mp4'), self.dir, None, 10 ** 8)
        time.sleep(0.3)
        self.assertTrue(self.dl.cancel(j['id']))
        end = time.time() + 5
        while time.time() < end and {x['id']: x for x in self.dl.list()}[j['id']]['state'] == 'running':
            time.sleep(0.05)
        self.assertEqual({x['id']: x for x in self.dl.list()}[j['id']]['state'], 'canceled')
        self.assertEqual(os.listdir(self.dir), [])

    def test_rejects_platform_links_and_bad_folder(self):
        with self.assertRaises(ValueError):
            self.dl.start('https://www.youtube.com/watch?v=dQw4w9WgXcQ', self.dir, None, 10 ** 7, option='v1;x')
        with self.assertRaises(ValueError):
            blocker = os.path.join(self.dir, 'afile')     # 파일 아래 경로는 폴더를 만들 수 없음
            open(blocker, 'w').close()
            self.dl.start(self.url('/clip.mp4'), os.path.join(blocker, 'nope'), None, 10 ** 7)
        os.remove(blocker)
        made = os.path.join(self.dir, 'new-sub')          # 없는 폴더는 만들어서 받음
        j = self.dl.start(self.url('/clip.mp4'), made, None, 10 ** 7)
        self.assertTrue(os.path.isdir(made))
        self.dl.cancel(j['id'])

    def test_disposition_name(self):
        self.assertEqual(media.classify(self.url('/pic'))['engine'], 'page')     # 확장자 없는 주소는 페이지 엔진으로
        self.assertEqual(media.suggest_name('https://a.com/x', 'attachment; filename="photo.png"', None), 'photo.png')
        self.assertEqual(media.suggest_name('https://a.com/x', "attachment; filename*=UTF-8''%EC%98%81%EC%83%81.mp4", None), '영상.mp4')

    def test_clean_parts(self):
        open(os.path.join(self.dir, '.abc' + media.PART), 'wb').close()
        open(os.path.join(self.dir, 'keep.mp4'), 'wb').close()
        self.assertEqual(media.clean_parts(self.dir), 1)
        self.assertEqual(os.listdir(self.dir), ['keep.mp4'])


class InstagramHighlight(unittest.TestCase):
    """스토리 하이라이트: 사진 항목도 버리지 않고 사진 + 영상을 전부 받는다 (Instagram 응답은 가짜로)."""

    @classmethod
    def setUpClass(cls):
        if not ytdl.available():
            raise unittest.SkipTest('yt-dlp 없음')
        cls.srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), FileHandler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        from yt_dlp.extractor import instagram as ig
        base = f'http://127.0.0.1:{cls.port}'
        reels = {'reels': {'highlight:17900': {'title': '여행', 'user': {'full_name': 'Tester'}, 'items': [
            {'pk': '3001', 'taken_at': 1700000000, 'user': {'username': 'tester', 'pk': '42'},
             'image_versions2': {'candidates': [{'url': base + '/pic.jpg?big', 'width': 1080, 'height': 1920},
                                                {'url': base + '/pic.jpg?small', 'width': 320, 'height': 568}]}},
            {'pk': '3002', 'taken_at': 1700000100, 'user': {'username': 'tester', 'pk': '42'},
             'video_versions': [{'url': base + '/clip.mp4', 'width': 720, 'height': 1280, 'type': 101}],
             'image_versions2': {'candidates': [{'url': base + '/pic.jpg?thumb', 'width': 720, 'height': 1280}]}},
        ]}}}
        cls.orig = (ig.InstagramStoryIE._download_webpage, ig.InstagramStoryIE._download_json)
        ig.InstagramStoryIE._download_webpage = lambda self, *a, **k: '"user":{"pk":"42","username":"tester"}'
        ig.InstagramStoryIE._download_json = lambda self, *a, **k: reels
        cls.ig = ig

    @classmethod
    def tearDownClass(cls):
        cls.ig.InstagramStoryIE._download_webpage, cls.ig.InstagramStoryIE._download_json = cls.orig
        cls.srv.shutdown()

    URL = 'https://www.instagram.com/stories/highlights/17900/'

    def test_probe_counts_photos(self):
        info = media.classify(self.URL)
        self.assertEqual((info['kind'], info['engine']), ('highlight', 'page'))
        m = ytdl.probe(self.URL)
        self.assertTrue(m['playlist'])
        self.assertEqual(m['count'], 2)
        self.assertEqual(m['mix'], {'images': 1, 'videos': 1})
        self.assertEqual([o['id'] for o in m['options']], ['best'])

    def test_download_all(self):
        d = tempfile.mkdtemp(prefix='lstest-ig-')
        try:
            dl = media.Downloads()
            j = dl.start(self.URL, d, '', None, option='best', playlist=True)
            end = time.time() + 30
            while time.time() < end and dl.get(j['id'])['state'] in ('queued', 'running', 'processing'):
                time.sleep(0.1)
            cur = dl.get(j['id'])
            self.assertEqual(cur['state'], 'done', cur['error'])
            names = sorted(os.listdir(d))
            self.assertEqual(len(names), 2, names)
            self.assertTrue(names[0].endswith('.jpg') and names[1].endswith('.mp4'), names)
            with open(os.path.join(d, names[0]), 'rb') as f:
                self.assertEqual(f.read(), PNG_OR_JPG)          # 가장 큰 사진(?big)을 받음
            self.assertEqual(len(cur['paths']), 2)
        finally:
            shutil.rmtree(d, ignore_errors=True)


PNG_OR_JPG = b'\xff\xd8\xff\xe0BIGJPEG' + b'0' * 64


if __name__ == '__main__':
    unittest.main()
