@echo off
setlocal
cd /d "%~dp0.."
if not exist "Merged\services\linkage_api.py" (
 echo Run Merge-Windows.cmd first.
 pause
 exit /b 1
)
cd Merged
"..\Runtime\python.exe" -E -s -B -X utf8 -m tools.release.desktop --port 18821
if errorlevel 1 pause
