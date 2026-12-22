"""화면 시험: 실제 서버 + Edge(headless) 로 파일 넣기 → 결과 · 링크 · 검색 · 복사, 미디어 링크 판별 · 내려받기 · 실패 표시.
    ..\\.venv\\Scripts\\python.exe -m tests.ui_social     (social 폴더에서)
스크린샷: Docs/screenshots/*.png
"""
import http.server
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(os.path.dirname(ROOT), 'tests'))
os.environ['LSOCIAL_DATA'] = tempfile.mkdtemp(prefix='lstest-ui-data-')
from cdp import CDP  # noqa: E402
from lsocial import media, netguard, server  # noqa: E402
from tests.test_media import FileHandler, MP4  # noqa: E402

SHOTS = os.path.join(ROOT, 'Docs', 'screenshots')
EDGE = r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
FX = os.path.join(HERE, 'fixtures')


def check(cond, msg):
    print(('ok   ' if cond else 'FAIL ') + msg, flush=True)
    if not cond:
        raise SystemExit(1)


def main():
    os.makedirs(SHOTS, exist_ok=True)
    dl_dir = tempfile.mkdtemp(prefix='lstest-ui-dl-')
    fs = http.server.ThreadingHTTPServer(('127.0.0.1', 0), FileHandler)
    threading.Thread(target=fs.serve_forever, daemon=True).start()
    fport = fs.server_address[1]
    guard = netguard.Guard(ports=(fport, 80, 443), resolver=lambda h, p: ['127.0.0.1'] if h == 'files.test' else netguard.Guard._resolve(h, p),
                           ip_ok=lambda ip: ip == '127.0.0.1' or netguard.ip_allowed(ip), timeout=5)
    st = server.Settings()
    st.set(folder=dl_dir)
    app = server.App(settings=st, downloads=media.Downloads(guard=guard, chunk=512))
    srv = server.make_server(app, 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{app.port}/'
    prof = tempfile.mkdtemp(prefix='lstest-ui-edge-')
    edge = subprocess.Popen([EDGE, '--headless=new', '--remote-debugging-port=9341', f'--user-data-dir={prof}', '--no-first-run',
                             '--window-size=1280,860', '--disable-gpu', url])
    try:
        c = CDP(9341, match=f'127.0.0.1:{app.port}')
        c.call('Page.enable')
        c.call('DOM.enable')
        c.call('Emulation.setDeviceMetricsOverride', width=1280, height=860, deviceScaleFactor=1, mobile=False)
        c.wait("document.fonts.status === 'loaded' && !!document.querySelector('.steps')")
        c.shot(os.path.join(SHOTS, 'follow-empty.png'))
        check(c.js("document.querySelector('#result h1').textContent").startswith('나를 팔로우하지'), '빈 상태 안내')

        # 파일 넣기 (HTML 팔로워 + 2025 JSON 팔로잉 + 필요 없는 파일)
        root = c.call('DOM.getDocument')['root']['nodeId']
        node = c.call('DOM.querySelector', nodeId=root, selector='#files')['nodeId']
        c.call('DOM.setFileInputFiles', nodeId=node, files=[os.path.join(FX, n) for n in ('ig_followers_1.html', 'ig_following_2025.json')])
        c.wait("!!document.querySelector('.ledger')")
        nums = c.js("[...document.querySelectorAll('.ledger b')].map(b => b.textContent).join(',')")
        check(nums == '3,5,3,2', f'팔로워 · 팔로잉 · 맞팔 · 언팔로워 숫자 {nums}')
        links = c.js("[...document.querySelectorAll('.people a')].map(a => a.href + '|' + a.target + '|' + a.rel).join(' ')")
        check(links == 'https://www.instagram.com/delta.x/|_blank|noopener noreferrer https://www.instagram.com/echo__/|_blank|noopener noreferrer',
              f'프로필 링크 {links}')
        c.shot(os.path.join(SHOTS, 'follow-result.png'))
        c.js("const s=document.querySelector('.tools input'); s.value='ech'; s.dispatchEvent(new Event('input'))")
        check(c.js("document.querySelectorAll('.people a').length") == 1, '검색')
        c.js("const s=document.querySelector('.tools select'); s.value='new'; s.dispatchEvent(new Event('change'));"
             "const q=document.querySelector('.tools input'); q.value=''; q.dispatchEvent(new Event('input'))")
        check(c.js("document.querySelector('.people a').textContent") == '@echo__', '최근 팔로우 순 정렬')

        # 잘못된 파일 → 안내
        c.call('DOM.setFileInputFiles', nodeId=node, files=[os.path.join(FX, 'ig_close_friends.json')])
        c.wait("!!document.querySelector('.file-err')")
        check('찾지 못했어요' in c.js("document.querySelector('.file-err').textContent"), '필요 없는 파일 오류 표시')
        # 다 지우고 팔로워만 → 부족 안내
        c.js("document.querySelector('#clear-files').click()")
        c.call('DOM.setFileInputFiles', nodeId=node, files=[os.path.join(FX, 'ig_followers_1.json')])
        c.wait("!!document.querySelector('.notice')")
        check('팔로잉 목록이 더 필요해요' in c.js("document.querySelector('.notice b').textContent"), '팔로잉 파일 부족 안내')
        c.shot(os.path.join(SHOTS, 'follow-missing.png'))
        c.js("document.querySelector('#clear-files').click()")
        c.call('DOM.setFileInputFiles', nodeId=node, files=[os.path.join(FX, 'ig_followers_1.json'), os.path.join(FX, 'ig_following_ko_2025.html'),
                                                            os.path.join(FX, 'threads_followers.json'), os.path.join(FX, 'threads_following.json')])
        c.wait("document.querySelectorAll('.src-tabs button').length === 2 && !!document.querySelector('.ledger')")
        check(True, 'Instagram · Threads 나눠 보기')

        # 작은 화면
        c.call('Emulation.setDeviceMetricsOverride', width=390, height=844, deviceScaleFactor=2, mobile=True)
        time.sleep(0.3)
        check(c.js("document.documentElement.scrollWidth <= 390"), '작은 화면 가로 넘침 없음')
        c.shot(os.path.join(SHOTS, 'follow-mobile.png'))
        c.call('Emulation.setDeviceMetricsOverride', width=1280, height=860, deviceScaleFactor=1, mobile=False)

        # 미디어 탭
        c.js("document.querySelector('#tab-media').click()")
        def check_link(u):
            c.js(f"document.querySelector('#link').value={u!r}; document.querySelector('#link-form').requestSubmit()")
            c.wait("!!document.querySelector('.verdict')")
            return c.js("document.querySelector('.verdict-head').textContent")
        check(c.js("!document.querySelector('#phone-block').hidden"), '휴대폰에서 쓰기 칸 보임')
        check(not c.js("!!document.querySelector('#set-max')"), '최대 크기 설정 없음')
        head = check_link('https://www.youtube.com/watch?v=jNQXAC9IVRw')
        if '가능' in head:               # 인터넷이 될 때만: 화질 버튼까지
            check(c.js("document.querySelectorAll('.opt').length") >= 2, f'YouTube 화질 버튼 {head}')
            c.shot(os.path.join(SHOTS, 'media-youtube.png'))
        else:
            check('YouTube' in head, f'YouTube 판별 {head}')
        head = check_link('https://www.instagram.com/stories/some.user/3141592653589793238/')
        check('스토리' in head, 'Instagram 스토리 판별')
        head = check_link('https://x.com/someone/status/1790000000000000000/video/1')
        check('X' in head and '영상' in head, 'X 영상 판별')
        head = check_link('http://127.0.0.1:8080/secret.mp4')
        check('지원 안 함' in head or '내려받지' in head or '가능' in head, '내부 주소 판별 표시')

        head = check_link(f'http://files.test:{fport}/clip.mp4?sig=SECRET')
        check('내려받기 가능' in head, '직접 파일 링크')
        c.js("document.querySelector('.dl-form').requestSubmit()")
        c.wait("[...document.querySelectorAll('.job .tag')].some(t => t.textContent === '완료')", timeout=15)
        check(os.path.exists(os.path.join(dl_dir, 'clip.mp4')) and open(os.path.join(dl_dir, 'clip.mp4'), 'rb').read() == MP4, '파일 저장 · 내용 확인')
        check('SECRET' not in c.js("document.querySelector('#jobs').textContent"), '목록에 쿼리 안 보임')
        head = check_link(f'http://files.test:{fport}/fake.mp4')
        c.js("document.querySelector('.dl-form').requestSubmit()")
        c.wait("!!document.querySelector('.job-err')", timeout=15)
        check('아니에요' in c.js("document.querySelector('.job-err').textContent"), '가짜 파일 실패 표시')
        c.js("window.scrollTo(0,0)")
        c.shot(os.path.join(SHOTS, 'media-download.png'))
        check([f for f in os.listdir(dl_dir) if f.endswith(media.PART)] == [], '임시 파일 없음')
        c.call('Emulation.setDeviceMetricsOverride', width=390, height=844, deviceScaleFactor=2, mobile=True)
        time.sleep(0.3)
        check(c.js("document.documentElement.scrollWidth <= 390"), '미디어 작은 화면 가로 넘침 없음')
        c.shot(os.path.join(SHOTS, 'media-mobile.png'))
        print('UI 시험 통과')
    finally:
        edge.terminate()
        srv.shutdown()
        fs.shutdown()
        time.sleep(0.5)
        for d in (dl_dir, prof, os.environ['LSOCIAL_DATA']):
            shutil.rmtree(d, ignore_errors=True)


if __name__ == '__main__':
    main()
