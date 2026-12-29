@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul

if exist ".venv\Scripts\python.exe" goto :use_venv

py -3.12 -c "import sys; assert sys.hexversion//0x030a0000" >nul 2>&1 && set "PY_CMD=py -3.12" && goto :boot
py -3.11 -c "import sys; assert sys.hexversion//0x030a0000" >nul 2>&1 && set "PY_CMD=py -3.11" && goto :boot
py -3.10 -c "import sys; assert sys.hexversion//0x030a0000" >nul 2>&1 && set "PY_CMD=py -3.10" && goto :boot
python -c "import sys; assert sys.hexversion//0x030a0000" >nul 2>&1 && set "PY_CMD=python" && goto :boot

for %%P in (
    "%LocalAppData%\Programs\Python\Python312\python.exe"
    "%LocalAppData%\Programs\Python\Python311\python.exe"
    "%LocalAppData%\Programs\Python\Python310\python.exe"
) do if exist "%%~P" set "PY_CMD="%%~P"" && goto :boot

for %%D in (
    "%UserProfile%\miniconda3\envs"
    "%UserProfile%\anaconda3\envs"
    "D:\ProgramData\Anaconda3\envs"
    "C:\ProgramData\Anaconda3\envs"
) do if exist "%%~D" (
    for /d %%E in ("%%~D\*") do if exist "%%~E\python.exe" (
        "%%~E\python.exe" -c "import sys; assert sys.hexversion//0x030a0000" >nul 2>&1 && set "PY_CMD="%%~E\python.exe"" && goto :boot
    )
)

echo [Missing Context] Python 3.10+ (64-bit Python 3.12 recommended) was not found.
echo Download: https://www.python.org/downloads/  (check "Add python.exe to PATH")
pause
exit /b 1

:use_venv
".venv\Scripts\python.exe" -X utf8 run.py %*
goto :finish

:boot
%PY_CMD% -X utf8 run.py %*

:finish
if errorlevel 1 pause
