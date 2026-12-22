"""경로: 화면 파일(소스 · PyInstaller 둘 다), 설정 폴더, 기본 저장 폴더, 버전."""
import os
import sys

APP_NAME = 'LITE Social'


def base():
    if getattr(sys, 'frozen', False):
        return getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource(*parts):
    return os.path.join(base(), *parts)


def data_dir():
    """설정 · 로그만 둔다 (LITE Prompt 의 %LOCALAPPDATA%\\PromptQueue 와 다른 폴더)."""
    root = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    return os.environ.get('LSOCIAL_DATA') or os.path.join(root, APP_NAME)


def default_downloads():
    return os.path.join(os.path.expanduser('~'), 'Downloads', APP_NAME)


def version():
    try:
        with open(resource('version.txt'), encoding='utf-8') as f:
            return f.read().strip()
    except OSError:
        return '0.0.0'
