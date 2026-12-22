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


def old_default_downloads():
    """1.1.0 까지의 기본값 (다운로드\\LITE Social) — 이 값이면 새 기본값으로 옮긴다."""
    return os.path.join(os.path.expanduser('~'), 'Downloads', APP_NAME)


def default_downloads():
    """이 PC 의 '다운로드' 폴더 (D: 등으로 옮겼으면 옮긴 곳)."""
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [('a', wintypes.DWORD), ('b', wintypes.WORD), ('c', wintypes.WORD), ('d', ctypes.c_ubyte * 8)]

        fid = GUID(0x374DE290, 0x123F, 0x4565, (ctypes.c_ubyte * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))  # FOLDERID_Downloads
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(out)) == 0:
            p = out.value
            ctypes.windll.ole32.CoTaskMemFree(out)
            if p and os.path.isdir(p):
                return p
    except (AttributeError, OSError, ValueError):
        pass
    return os.path.join(os.path.expanduser('~'), 'Downloads')


def version():
    try:
        with open(resource('version.txt'), encoding='utf-8') as f:
            return f.read().strip()
    except OSError:
        return '0.0.0'
