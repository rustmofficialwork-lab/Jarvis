#ifndef MyAppVersion
  #define MyAppVersion "5.9.1"
#endif

[Setup]
AppId={{B1A2B0C4-7A16-4B17-9B1A-4E4B9D4C6201}
AppName=JARVIS
AppVersion={#MyAppVersion}
AppPublisher=JARVIS
DefaultDirName={localappdata}\Programs\JARVIS
DefaultGroupName=JARVIS
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\dist
OutputBaseFilename=JARVIS-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\..\assets\jarvis.ico
UninstallDisplayIcon={app}\JARVIS.exe
ArchitecturesInstallIn64BitMode=x64
ArchitecturesAllowed=x64
CloseApplications=yes
RestartApplications=no
SetupLogging=yes

[Files]
Source: "..\..\dist\JARVIS-App\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\JARVIS"; Filename: "{app}\JARVIS.exe"; WorkingDir: "{app}"; IconFilename: "{app}\assets\jarvis.ico"
Name: "{autodesktop}\JARVIS"; Filename: "{app}\JARVIS.exe"; WorkingDir: "{app}"; IconFilename: "{app}\assets\jarvis.ico"; Tasks: desktopicon
Name: "{userstartup}\JARVIS"; Filename: "{app}\JARVIS.exe"; WorkingDir: "{app}"; IconFilename: "{app}\assets\jarvis.ico"; Tasks: autostart

[Tasks]
Name: "autostart"; Description: "Start JARVIS Floating Orb automatically when Windows starts"; GroupDescription: "Additional shortcuts:"
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Run]
Filename: "{app}\JARVIS.exe"; Description: "Launch JARVIS and install its dependencies automatically"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\JARVIS\runtime"
Type: filesandordirs; Name: "{localappdata}\JARVIS\runtime.old.*"

[Code]
procedure StopRunningJarvisRuntime();
var
  RuntimePrefix: String;
  PsCmd: String;
  ResultCode: Integer;
begin
  RuntimePrefix := ExpandConstant('{localappdata}\JARVIS\runtime\');
  StringChangeEx(RuntimePrefix, '''', '''''', True);
  PsCmd := '-NoProfile -NonInteractive -WindowStyle Hidden -Command "' +
    '$p = ''' + RuntimePrefix + '''; ' +
    'Get-CimInstance Win32_Process | Where-Object { ' +
    '$_.ExecutablePath -and $_.ExecutablePath.StartsWith($p, [System.StringComparison]::OrdinalIgnoreCase) ' +
    '} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"';
  Exec('powershell.exe', PsCmd, '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(500);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopRunningJarvisRuntime();
  Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  StopRunningJarvisRuntime();
  Result := True;
end;
