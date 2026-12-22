"""LITE Social 시작: 127.0.0.1 웹 서버를 켜고 기본 브라우저로 연다. 트레이에서 다시 열기 · 끝내기.

    python app.py [--port 47980] [--no-browser] [--no-tray]
"""
import argparse
import json
import os
import sys
import threading
import urllib.request
import webbrowser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lsocial import media, paths, server  # noqa: E402

PORT = 47980     # LITE Prompt 47950 · LITE LocalAI 47960~ · 47970 과 겹치지 않게


def _running(port):
    """같은 포트에 이미 LITE Social 이 떠 있으면 True."""
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/ping', timeout=1.5) as r:
            return json.load(r).get('app') == server.APP_ID
    except (OSError, ValueError):
        return False


def _mutex():
    try:
        import ctypes
        _mutex.h = ctypes.windll.kernel32.CreateMutexW(None, False, 'LITE.Social.Single')
    except (AttributeError, OSError):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=PORT)
    ap.add_argument('--no-browser', action='store_true')
    ap.add_argument('--no-tray', action='store_true')
    a = ap.parse_args()

    _mutex()                              # 설치 파일이 '켜져 있음'을 알아보는 표식
    if _running(a.port):
        webbrowser.open(f'http://127.0.0.1:{a.port}/')
        return
    server.setup_log()
    done = threading.Event()
    app = server.App(on_quit=done.set)
    try:
        srv = server.make_server(app, a.port)
    except OSError:                       # 다른 프로그램이 포트를 씀 → 빈 포트
        srv = server.make_server(app, 0)
    url = f'http://127.0.0.1:{app.port}/'
    folder = app.settings.get()['folder']
    if os.path.isdir(folder):
        n = media.clean_parts(folder)
        if n:
            server.log.info(f'남은 임시 파일 {n}개 정리')
    threading.Thread(target=srv.serve_forever, daemon=True, name='http').start()
    server.log.info(f'시작 {paths.version()} {url}')
    print(f'LITE Social: {url}', flush=True)
    if not a.no_browser:
        webbrowser.open(url)

    icon = None
    if not a.no_tray:
        try:
            import pystray
            from PIL import Image
            img = Image.open(paths.resource('web', 'img', 'icon.png'))
            icon = pystray.Icon('LITESocial', img, 'LITE Social', menu=pystray.Menu(
                pystray.MenuItem('열기', lambda: webbrowser.open(url), default=True),
                pystray.MenuItem('끝내기', lambda: done.set())))
            threading.Thread(target=icon.run, daemon=True, name='tray').start()
        except Exception as e:  # noqa: BLE001  트레이가 없어도 서버는 돌게
            server.log.info(f'트레이 없음: {e!r}')
    try:
        while not done.wait(1):
            pass
    except KeyboardInterrupt:
        pass
    if icon:
        icon.stop()
    for j in app.downloads.list():            # 받는 중인 것은 취소 → 임시 파일 정리
        app.downloads.cancel(j['id'])
    srv.shutdown()
    threading.Event().wait(0.5)
    media.clean_parts(app.settings.get()['folder'])
    server.log.info('끝')


if __name__ == '__main__':
    main()
