; LITE Social 설치 파일 (Inno Setup 6). build.ps1 이 부름
; LITE Prompt · LITE GameRec 과 AppId · 설치 폴더 · exe · 데이터 폴더 · 포트(47960)가 모두 달라 서로 건드리지 않음
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef SrcDir
  #define SrcDir "dist\LITESocial"
#endif
#ifndef OutDir
  #define OutDir "dist"
#endif

[Setup]
AppId={{8E4B2D17-5C3A-4F69-A0D8-7B1E9C6F2A53}
AppName=LITE Social
AppVersion={#AppVersion}
AppVerName=LITE Social {#AppVersion}
VersionInfoVersion={#AppVersion}
VersionInfoDescription=LITE Social 설치
AppPublisher=LITE
DefaultDirName={localappdata}\Programs\LITE Social
DefaultGroupName=LITE
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
MinVersion=10.0.19041
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutDir}
OutputBaseFilename=LITESocial-Setup-{#AppVersion}
SetupIconFile=web\img\icon.ico
UninstallDisplayIcon={app}\LITESocial.exe
UninstallDisplayName=LITE Social
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; 켜져 있으면(받는 중일 수 있음) 끄라고 안내 — 강제로 끄지 않음
AppMutex=LITE.Social.Single
CloseApplications=no

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Files]
Source: "{#SrcDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\LITE Social"; Filename: "{app}\LITESocial.exe"; Comment: "팔로워 분석 · 미디어 링크 (브라우저로 열림)"
Name: "{userdesktop}\LITE Social"; Filename: "{app}\LITESocial.exe"; Comment: "팔로워 분석 · 미디어 링크 (브라우저로 열림)"

[Run]
Filename: "{app}\LITESocial.exe"; Description: "LITE Social 실행"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 로그만 지움. 설정(%LOCALAPPDATA%\LITE Social\settings.json)과 받은 파일(다운로드\LITE Social)은 남김
Type: files; Name: "{localappdata}\LITE Social\social.log*"
