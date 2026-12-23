#define AppName "JARVIS"
#ifndef AppVersion
  #define AppVersion "1.0.5"
#endif
#define SourceRoot AddBackslash(SourcePath) + ".."

[Setup]
AppId={{C4A3E9B8-71B4-4E5C-9D3A-8D5C9D1F6A20}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=JARVIS
DefaultDirName={localappdata}\Programs\JARVIS
DefaultGroupName=JARVIS
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
OutputDir=..\dist
OutputBaseFilename=JARVIS-Setup-v{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName=JARVIS
Uninstallable=yes
CloseApplications=yes
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked
Name: "installautomation"; Description: "Install optional external desktop automation engine (Freefall)"; GroupDescription: "Optional components:"; Flags: unchecked

[Files]
Source: "{#SourceRoot}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: ".git\*;.github\*;tests\*;installer\*;dist\*;models\*;.venv\*;venv\*;__pycache__\*;*.pyc;.gitignore;release.ps1"
Source: "{#SourceRoot}\dist\Freefall-windows-x64.msi"; DestDir: "{tmp}"; Flags: ignoreversion; Tasks: installautomation

[Icons]
Name: "{group}\JARVIS"; Filename: "{app}\Launch_JARVIS.bat"; WorkingDir: "{app}"
Name: "{group}\JARVIS Advanced"; Filename: "{app}\Run_Advanced_JARVIS.bat"; WorkingDir: "{app}"
Name: "{group}\JARVIS Unified Advanced"; Filename: "{app}\Run_Unified_JARVIS.bat"; WorkingDir: "{app}"
Name: "{group}\Uninstall JARVIS"; Filename: "{uninstallexe}"
Name: "{autodesktop}\JARVIS"; Filename: "{app}\Launch_JARVIS.bat"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{sys}\msiexec.exe"; Parameters: "/i ""{tmp}\Freefall-windows-x64.msi"" /passive"; StatusMsg: "Installing optional external desktop automation engine..."; Flags: postinstall waituntilterminated skipifsilent; Tasks: installautomation
Filename: "{app}\Launch_JARVIS.bat"; Description: "Launch JARVIS"; Flags: postinstall shellexec skipifsilent

; Models and user-created configuration are not bundled in this installer.
