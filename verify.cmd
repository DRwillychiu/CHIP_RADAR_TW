@echo off
rem Cross-check for this repo on Windows. Same suite as GitHub windows-latest.
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
python tests\run_all.py
exit /b %ERRORLEVEL%
