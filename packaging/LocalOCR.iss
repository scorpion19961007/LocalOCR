; Compile with the verified portable ISCC 6.7.4.
#ifndef Payload
  #define Payload AddBackslash(ExtractFileDir(SourcePath)) + "work\stage6\dist\LocalOCR"
#endif
[Setup]
AppId={{0C58BCCF-457C-4DDE-B10F-74CF25B0E566}
AppName=Local OCR
AppVersion=0.7.6
DefaultDirName={localappdata}\Programs\LocalOCR
DefaultGroupName=Local OCR
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
DisableProgramGroupPage=yes
SetupIconFile=..\resources\LocalOCR.ico
UninstallDisplayIcon={app}\LocalOCR.exe
OutputDir=..\outputs
OutputBaseFilename=LocalOCR-0.7.6-Windows-x64-Setup
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "shortcut"; Description: "Create a Start menu shortcut"; Flags: unchecked

[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "\runtime\ocr-gpu\*,*.pyc"

[Icons]
Name: "{userdesktop}\Local OCR"; Filename: "{app}\LocalOCR.exe"; WorkingDir: "{app}"; IconFilename: "{app}\LocalOCR.exe"; IconIndex: 0; AppUserModelID: "LocalOCR.Desktop"
Name: "{userprograms}\Local OCR"; Filename: "{app}\LocalOCR.exe"; Tasks: shortcut

[Registry]
; Leave the current preference untouched on install; remove only this app's value on uninstall.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "LocalOCR"; Flags: dontcreatekey uninsdeletevalue

[UninstallDelete]
Type: files; Name: "{app}\runtime\.gpu-lock"
