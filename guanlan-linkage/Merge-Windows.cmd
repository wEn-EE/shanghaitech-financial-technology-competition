@echo off
setlocal
cd /d "%~dp0.."
if not exist "Project\data\market.sqlite" goto missing
if not exist "Project\results\research.sqlite" goto missing
if not exist "Runtime\python.exe" goto missing
if exist "Merged" goto conflict
if exist "Merged.building" goto conflict
echo Building a fresh copy. Keep this window open until Ready.
set "OPENBLAS_NUM_THREADS=1"
set "OMP_NUM_THREADS=1"
"Runtime\python.exe" -E -s -B -X utf8 "%~dp0merge.py" Project Merged
if errorlevel 1 goto failed
echo Ready. Use Start-Merged.cmd to open the new version.
pause
exit /b 0
:missing
echo Please put guanlan-linkage next to the complete Project and Runtime folders.
goto failed
:conflict
echo Merged or Merged.building already exists. Keep existing work and choose a fresh directory.
:failed
pause
exit /b 1
