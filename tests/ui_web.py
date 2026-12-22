"""웹 앱 화면 시험 (설치 없는 GitHub Pages 판): site/ 정적 서버 + server/ (uvicorn) + Edge(headless).

팔로워 분석(JSON · ZIP, 브라우저 안에서만) → 결과 숫자, 미디어 링크(YouTube) → 화질 버튼 → 다운로드 폴더에 파일.
실행: python tests/ui_web.py  (server/requirements.txt + uvicorn 이 깔린 파이썬, PQ 소스 tests/cdp.py 필요)
API 를 바꾸려면 LS_TEST_API=https://lite-social-api.vercel.app
"""
import functools
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.environ.get('LS_CDP_DIR', os.path.join(ROOT, '..', '..', 'apps', 'Prompt Queue', '소스', 'tests')))
from cdp import CDP  # noqa: E402

LINK = os.environ.get('LS_TEST_LINK', 'https://www.tiktok.com/@scout2015/video/6718335390845095173')
EDGE = r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
fails = []


def check(ok, what):
    print(('PASS ' if ok else 'FAIL ') + what)
    if not ok:
        fails.append(what)


def main():
    tmp = tempfile.mkdtemp(prefix='ls-web-')
    site = os.path.join(tmp, 'site')
    shutil.copytree(os.path.join(ROOT, 'site'), site)
    app = os.path.join(site, 'app')
    os.makedirs(os.path.join(app, 'img'), exist_ok=True)
    for f in ('app.js', 'app.css'):
        shutil.copy(os.path.join(ROOT, 'web', f), app)
    shutil.copy(os.path.join(ROOT, 'web', 'img', 'icon.png'), os.path.join(app, 'img'))
    fol = [{'string_list_data': [{'href': f'https://www.instagram.com/{u}', 'value': u, 'timestamp': 1700000000}]} for u in ('amy', 'bob', 'cat')]
    ing = {'relationships_following': [{'title': u, 'string_list_data': [{'href': f'https://www.instagram.com/_u/{u}', 'timestamp': 1700000000}]} for u in ('amy', 'bob', 'dan', 'eve')]}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('connections/followers_and_following/followers_1.json', json.dumps(fol))
        z.writestr('connections/followers_and_following/following.json', json.dumps(ing))
        z.writestr('media/other.json', '{}')
    with open(os.path.join(site, 'export.zip'), 'wb') as f:
        f.write(buf.getvalue())

    httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 8793), functools.partial(http.server.SimpleHTTPRequestHandler, directory=site))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    api = os.environ.get('LS_TEST_API')
    uv = None
    if not api:
        api = 'http://127.0.0.1:8790'
        uv = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'index:app', '--port', '8790', '--log-level', 'warning'], cwd=os.path.join(ROOT, 'server'))
        time.sleep(4)
    dl = os.path.join(tmp, 'downloads')
    os.makedirs(dl)
    prof = os.path.join(tmp, 'prof')
    edge = subprocess.Popen([EDGE, '--headless=new', '--remote-debugging-port=9342', f'--user-data-dir={prof}', '--no-first-run', '--disable-cache',
                             'http://127.0.0.1:8793/app/'])
    try:
        c = CDP(9342, match='127.0.0.1:8793')
        c.call('Browser.setDownloadBehavior', behavior='allow', downloadPath=dl)
        c.wait("location.origin === 'http://127.0.0.1:8793' && document.readyState === 'complete'", timeout=20)
        c.js(f"localStorage.setItem('ls_api', {json.dumps(api)}); location.reload()")
        time.sleep(2)
        c = CDP(9342, match='127.0.0.1:8793')
        c.call('Browser.setDownloadBehavior', behavior='allow', downloadPath=dl)
        try:
            c.wait("!!(document.querySelector('#result h1'))", timeout=10)
        except TimeoutError:
            print('DEBUG', c.js("[typeof F, typeof addFiles, document.scripts.length, document.querySelector('#result').innerHTML.slice(0,200), String(window.__err)].join(' | ')"))
            raise
        check(c.js("document.querySelector('.local').textContent").strip() == '설치 없이 웹에서', '웹 표시')
        # 팔로워 분석: ZIP (브라우저 안에서 풀기)
        c.js("fetch('/export.zip').then(r => r.blob()).then(b => addFiles([new File([b], 'export.zip')]))")
        c.wait("!!(document.querySelectorAll('.ledger b').length >= 3)", timeout=15)
        nums = c.js("[...document.querySelectorAll('.ledger b')].map(b => b.textContent).join(',')")
        print('  ledger', nums)
        check(nums.startswith('3,4'), 'ZIP → 팔로워 3 · 팔로잉 4')
        people = c.js("[...document.querySelectorAll('.people a')].map(a => a.textContent).join(' ')")
        check('dan' in people and 'eve' in people and 'amy' not in people, f'맞팔 안 한 사람: {people[:80]}')
        # JSON 파일 하나 + 깨진 파일
        c.js("addFiles([new File(['not json'], 'bad.json')])")
        c.wait("!!(document.querySelector('.file .err, .file-err, .notice--bad') || [...document.querySelectorAll('.file')].some(e => e.textContent.includes('JSON')))", timeout=10)
        check(True, '깨진 파일 안내')
        # 미디어 링크
        c.js("document.querySelector('#tab-media').click()")
        c.js(f"document.querySelector('#link').value={json.dumps(LINK)}; document.querySelector('#link-form').requestSubmit()")
        ok = c.wait("!!(document.querySelector('.opt') || document.querySelector('.notice--bad'))", timeout=90)
        txt = c.js("document.querySelector('#verdict').textContent")
        print('  verdict', txt[:160])
        check(bool(c.js("!!document.querySelector('.opt')")), '화질 버튼')
        if c.js("!!document.querySelector('.opt')"):
            c.js("document.querySelector('.opt').click()")
            c.wait("[...document.querySelectorAll('.job .tag')].some(t => ['완료','실패'].includes(t.textContent))", timeout=90)
            print('  job', c.js("document.querySelector('.job').textContent")[:200])
            end = time.time() + 120
            got = []
            while time.time() < end:
                got = [f for f in os.listdir(dl) if not f.endswith('.crdownload')]
                if got:
                    break
                time.sleep(1)
            size = os.path.getsize(os.path.join(dl, got[0])) if got else 0
            check(bool(got) and size > 100000, f'다운로드 폴더에 파일: {got} {size}')
        c.shot(os.path.join(ROOT, 'Docs', 'screenshots', 'web-media.png')) if os.path.isdir(os.path.join(ROOT, 'Docs', 'screenshots')) else None
    finally:
        edge.kill()
        if uv:
            uv.kill()
        httpd.shutdown()
    print('FAILED:', fails if fails else 'none')
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
