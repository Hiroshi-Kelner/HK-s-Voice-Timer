@echo off
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -Command "$shortcut = Join-Path ([Environment]::GetFolderPath('Startup')) \"HK's Voice Timer.lnk\"; Remove-Item -LiteralPath $shortcut -Force -ErrorAction SilentlyContinue"
if errorlevel 1 exit /b 1
echo Removed HK's Voice Timer from Startup.
