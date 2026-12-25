@echo off
setlocal
set "VOICE_TIMER_TARGET=%~dp0main.pyw"
set "VOICE_TIMER_ICON=%~dp0icon.ico"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$startup = [Environment]::GetFolderPath('Startup'); $shell = New-Object -ComObject WScript.Shell; $shortcut = $shell.CreateShortcut((Join-Path $startup \"HK's Voice Timer.lnk\")); $shortcut.TargetPath = $env:VOICE_TIMER_TARGET; $shortcut.WorkingDirectory = Split-Path -Parent $env:VOICE_TIMER_TARGET; $shortcut.IconLocation = $env:VOICE_TIMER_ICON; $shortcut.Save()"
if errorlevel 1 exit /b 1
echo Added HK's Voice Timer to Startup.
