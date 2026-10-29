; Per-user installer: no UAC, no HKLM, nothing written outside the user profile.
#define AppVersion "0.1.0"

[Setup]
AppId={{B6F0C1E2-5D3A-4C8B-9E71-2A4F6D8B1C03}
AppName=投研面板
AppVersion={#AppVersion}
AppPublisher=ResearchPanel
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\ResearchPanel
DefaultGroupName=投研面板
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=ResearchPanel-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName=投研面板
UninstallDisplayIcon={app}\ResearchPanel.exe

#if FileExists(AddBackslash(CompilerPath) + "Languages\ChineseSimplified.isl")
[Languages]
Name: "chinesesimp"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; Flags: unchecked

[Files]
Source: "..\dist\ResearchPanel\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\投研面板"; Filename: "{app}\ResearchPanel.exe"
Name: "{autodesktop}\投研面板"; Filename: "{app}\ResearchPanel.exe"; Tasks: desktopicon

[Registry]
; Uninstall removes the per-user autostart value if the user enabled it in settings.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "ResearchPanel"; Flags: uninsdeletevalue dontcreatekey

[Run]
Filename: "{app}\ResearchPanel.exe"; Description: "启动投研面板"; Flags: nowait postinstall skipifsilent

; Uninstall removes only {app}. User data in %LOCALAPPDATA%\ResearchPanel\workspaces
; (and %APPDATA%\ResearchPanel\bootstrap.json) is deliberately NOT listed here, so it is kept.
