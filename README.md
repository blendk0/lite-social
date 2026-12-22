# LITE Social

Windows 로컬 앱. 링크를 붙여 넣으면 **YouTube · Instagram · X(트위터) · TikTok** 등의 영상을 화질을 골라 MP4 / MP3 로 내려받고,
Instagram · Threads 계정 데이터로 **나를 맞팔하지 않는 계정**을 찾아 줘요. 화면은 브라우저(`http://127.0.0.1:47980/`)로 열리고, 모든 처리는 이 PC 안에서만 해요.

**내려받기 · 소개 페이지:** https://blendk0.github.io/lite-social/
**설치 파일:** [최신 릴리스](https://github.com/blendk0/lite-social/releases/latest) → `LITESocial-Setup.exe` (관리자 권한 필요 없음)

## 미디어 다운로드

| 링크 | 형식 |
|---|---|
| YouTube 동영상 · Shorts · 라이브 다시보기 · 재생목록 | MP4 144p ~ 4K, MP3, M4A |
| Instagram 릴스 · 게시물(사진 · 여러 장) · 스토리 · **스토리 하이라이트** | MP4, JPG, MP3 — 하이라이트는 사진 + 영상 전부 (로그인이 필요한 링크는 "로그인 쿠키 브라우저" 설정) |
| X(트위터) 영상 · GIF | MP4, MP3 |
| TikTok · Facebook · Vimeo · Reddit · Threads 등 | MP4, MP3 ([yt-dlp 지원 사이트](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md)) |
| 파일을 바로 가리키는 링크 (`.mp4` `.mp3` `.jpg` …) | 원본 그대로 |

- 링크 → **확인** → 썸네일 · 제목 · 길이와 화질별 버튼이 나오고, 누르면 받기 시작해요. 진행률 · 속도 · 변환(합치기 · MP3) 단계가 보여요.
- 엔진: [yt-dlp](https://github.com/yt-dlp/yt-dlp) + FFmpeg(영상 · 음성 합치기, MP3 변환) + Deno(YouTube 서명 계산). 모두 설치 파일에 들어 있어요.
- 저장 위치 기본값은 이 PC 의 **다운로드 폴더** (옮겼으면 옮긴 곳). 화면 아래 **저장 설정**에서 바꿔요. 파일 크기 제한 없음.
- **휴대폰에서 쓰기**: 미디어 링크 탭의 QR 코드를 같은 Wi-Fi 의 휴대폰으로 찍으면 휴대폰 브라우저에서 앱이 열려요. 받은 파일은 PC 의 저장 폴더에 저장되고, 완료 항목의 **휴대폰에 저장** 버튼으로 휴대폰에도 받을 수 있어요.
- DRM 으로 보호된 유료 콘텐츠는 받지 않아요. 개인 소장 · 감상용으로만 쓰고, 남의 저작물을 다시 올리거나 배포하지 마세요.

## 팔로워 분석

Instagram 앱 → 계정 센터 → 내 정보와 권한 → **내 정보 다운로드** → "팔로워 및 팔로잉"(JSON 또는 HTML)을 받아 ZIP 을 그대로 넣으면
팔로워 · 팔로잉 · 맞팔 · **나를 팔로우하지 않는 계정** 목록이 나와요. 로그인하지 않고, 파일은 이 PC 밖으로 나가지 않아요.

![팔로워 분석](Docs/screenshots/follow-result.png)

## 보안

- 이 PC 에서는 `127.0.0.1` Host 만, 휴대폰은 내부망 IP + QR 주소의 열쇠(HttpOnly 쿠키)가 있어야 들어와요. Origin · 전용 헤더를 확인해요 (DNS 리바인딩 · CSRF 차단). 휴대폰에서는 끝내기 · 설정 변경 · PC 폴더 열기가 막혀 있어요.
- 직접 파일 링크는 내부망 · 이 PC 주소로 이어지면 막아요 (SSRF 방어, 리다이렉트마다 재검사).
- 쿠키 브라우저를 고르면 그 브라우저의 쿠키를 내려받는 순간에만 읽고, 저장하거나 밖으로 보내지 않아요.

## 개발

```powershell
python -m venv .venv; .venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python app.py            # http://127.0.0.1:47980/
.venv\Scripts\python -m unittest discover -s tests -p "test_*.py"
```

`version.txt` 를 올려 `main` 에 푸시하면 GitHub Actions 가 Windows 에서 설치 파일을 만들어 릴리스에 올리고, `site/` 를 GitHub Pages 로 배포해요.
