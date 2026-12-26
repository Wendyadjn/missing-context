@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
py -3.12 -V >nul 2>&1 && goto p12
py -3.11 -V >nul 2>&1 && goto p11
python -X utf8 start_speech.py
goto done
:p12
py -3.12 -X utf8 start_speech.py
goto done
:p11
py -3.11 -X utf8 start_speech.py
:done
pause
