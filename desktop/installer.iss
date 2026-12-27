; iscc /DVersion=1.0.0 desktop\installer.iss   (after pyinstaller)
#ifndef Version
  #error Pass /DVersion=x.y.z
#endif
#define Exe "PartyJukebox.exe"

[Setup]
AppId={{7B0C6E0B-3C0F-4D0E-9A55-2F1F6C1B8A42}
AppName=Party Jukebox
AppVersion={#Version}
AppVerName=Party Jukebox {#Version}
AppPublisher=Party Jukebox contributors
AppPublisherURL=https://ndnathanrocks.github.io/Party-Jukebox/
AppSupportURL=https://github.com/NDNathanRocks/Party-Jukebox/issues
VersionInfoVersion={#Version}
DefaultDirName={autopf}\Party Jukebox
DisableProgramGroupPage=yes
DisableDirPage=auto
; for the firewall rule: without it no guest gets in
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19045
AppMutex=PartyJukeboxRunning
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\{#Exe}
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=PartyJukebox-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: desktopicon; Description: "Put a shortcut on the desktop"

[InstallDelete]
; files of an older version that this one no longer has
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\PartyJukebox\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Party Jukebox"; Filename: "{app}\{#Exe}"
Name: "{autodesktop}\Party Jukebox"; Filename: "{app}\{#Exe}"; Tasks: desktopicon

[Run]
; Phones on the same network only. Every profile, because Windows 11 calls most home Wi-Fi "Public".
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Party Jukebox"""; Flags: runhidden
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""Party Jukebox"" dir=in action=allow program=""{app}\{#Exe}"" protocol=TCP remoteip=localsubnet profile=any"; Flags: runhidden; StatusMsg: "Letting phones on your Wi-Fi in..."
Filename: "{app}\{#Exe}"; Description: "Open Party Jukebox"; Flags: postinstall nowait skipifsilent

[UninstallRun]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Party Jukebox"""; Flags: runhidden; RunOnceId: "Firewall"
