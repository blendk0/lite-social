# LITE Social: exe(PyInstaller, 폴더형) + 설치 파일(Inno Setup)
#   powershell -ExecutionPolicy Bypass -File build.ps1 [-Version 1.0.1] [-SkipTests]
# 결과: dist\LITESocial-Setup-<버전>.exe  (사용자별 설치, 관리자 권한 없음)
# LITE Prompt 의 build.ps1 · dist 와 따로 (이 폴더 안의 build\ · dist\ 만 씀). 외부 실행 도구 없음 (Python 표준 라이브러리 + pystray · Pillow)
param([string]$Version = '', [switch]$SkipTests)
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
Set-Location $here
if ($Version) { Set-Content -Path version.txt -Value $Version -Encoding ascii -NoNewline } else { $Version = (Get-Content version.txt -Raw).Trim() }
$py = Join-Path $here '..\.venv\Scripts\python.exe'
New-Item -ItemType Directory -Force build | Out-Null

# 1. 글꼴 · 아이콘 (LITE Prompt 와 같은 Pretendard)
if (-not (Test-Path web\fonts)) { Copy-Item -Recurse ..\web\fonts web\fonts }
if (-not (Test-Path web\img\icon.ico)) { & $py tools\make_icon.py; if ($LASTEXITCODE) { throw '아이콘 실패' } }

# 2. 시험 (실패하면 만들지 않음)
if (-not $SkipTests) {
  & $py -m unittest discover -s tests -p 'test_*.py'
  if ($LASTEXITCODE) { throw '시험 실패' }
}

# 3. 프로그램 — LITESocial.exe
$v4 = (($Version -split '[^0-9]+' | Where-Object { $_ -ne '' }) + @('0','0','0','0'))[0..3] -join ', '
@"
VSVersionInfo(ffi=FixedFileInfo(filevers=($v4), prodvers=($v4)), kids=[StringFileInfo([StringTable('041204B0', [
  StringStruct('CompanyName', 'LITE'), StringStruct('FileDescription', 'LITE Social'), StringStruct('ProductName', 'LITE Social'),
  StringStruct('FileVersion', '$Version'), StringStruct('ProductVersion', '$Version'), StringStruct('OriginalFilename', 'LITESocial.exe'),
  StringStruct('LegalCopyright', 'LITE. Pretendard (OFL 1.1), Python (PSF), Pillow (MIT-CMU), pystray (LGPL-3.0)')])]),
  VarFileInfo([VarStruct('Translation', [1042, 1200])])])
"@ | Set-Content -Encoding utf8 build\exe_version.txt
& $py -m PyInstaller --noconfirm --clean --windowed --name LITESocial --icon web\img\icon.ico --version-file build\exe_version.txt `
  --add-data "web;web" --add-data "version.txt;." `
  --hidden-import pystray._win32 --exclude-module tkinter --exclude-module pq --exclude-module webview `
  --collect-submodules yt_dlp --collect-all yt_dlp_ejs --collect-data imageio_ffmpeg --add-binary "$(Join-Path $here '..\.venv\Scripts\deno.exe');deno_bin" `
  --distpath dist --workpath build\app app.py
if ($LASTEXITCODE) { throw 'PyInstaller 실패' }

# 4. 라이선스
$app = Join-Path $here 'dist\LITESocial'
New-Item -ItemType Directory -Force "$app\licenses" | Out-Null
Set-Content -Encoding utf8 "$app\licenses\THIRD-PARTY.txt" @"
Pretendard font - SIL Open Font License 1.1 (https://github.com/orioncactus/pretendard)
Python runtime - PSF License (https://docs.python.org/3/license.html)
Pillow - MIT-CMU License (https://github.com/python-pillow/Pillow)
pystray - LGPL-3.0 (https://github.com/moses-palmer/pystray), used unmodified as a separate Python package in _internal
PyInstaller bootloader - GPL-2.0 with bootloader exception (https://pyinstaller.org/en/stable/license.html)
yt-dlp - The Unlicense (https://github.com/yt-dlp/yt-dlp)
yt-dlp-ejs - The Unlicense (https://github.com/yt-dlp/ejs)
FFmpeg (via imageio-ffmpeg) - GPL-3.0 build, unmodified separate executable (https://ffmpeg.org/legal.html, https://github.com/imageio/imageio-ffmpeg)
Deno - MIT License (https://github.com/denoland/deno), unmodified separate executable
"@

# 5. 설치 파일
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe') | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw 'Inno Setup 6 (ISCC.exe) 없음: winget install JRSoftware.InnoSetup' }
& $iscc /Q "/DAppVersion=$Version" "/DSrcDir=$app" "/DOutDir=$here\dist" installer.iss
if ($LASTEXITCODE) { throw 'Inno Setup 실패' }
$out = Join-Path $here "dist\LITESocial-Setup-$Version.exe"
$hash = (Get-FileHash $out -Algorithm SHA256).Hash.ToLower()
"[build] $out  $([math]::Round((Get-Item $out).Length / 1MB, 1))MB  sha256=$hash"
