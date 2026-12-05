; Inno Setup script for Tessera. Built by build_windows.ps1 -Installer.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\Tessera"
#endif

[Setup]
AppId={{8E5C2B1A-7A43-4B6E-9C1D-3F7A2E5B9D10}
AppName=Tessera
AppVersion={#AppVersion}
AppPublisher=Tessera
DefaultDirName={autopf}\Tessera
DefaultGroupName=Tessera
DisableProgramGroupPage=yes
; per-user install by default: no admin prompt, data stays in %LOCALAPPDATA%\Tessera
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputBaseFilename=Tessera-{#AppVersion}-setup
SetupIconFile=tessera.ico
UninstallDisplayIcon={app}\Tessera.exe
Compression=lzma2/max
SolidCompression=yes
LZMANumBlockThreads=2
; the compiler itself is 32-bit; compress in a separate 64-bit process so a
; ~1 GB app does not run it out of address space
LZMAUseSeparateProcess=yes
DiskSpanning=no
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Tessera"; Filename: "{app}\Tessera.exe"
Name: "{group}\Tessera (safe mode)"; Filename: "{app}\Tessera.exe"; Parameters: "--safe"
Name: "{autodesktop}\Tessera"; Filename: "{app}\Tessera.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Tessera.exe"; Description: "Launch Tessera"; Flags: nowait postinstall skipifsilent
