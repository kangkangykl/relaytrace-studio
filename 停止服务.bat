@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -I -B -X utf8 -c "import sqlite3,sys;sys.exit(sys.version_info[:2] < (3,11))" >nul 2>&1
    if not errorlevel 1 goto venv
)
python -I -B -X utf8 -c "import sqlite3,sys;sys.exit(sys.version_info[:2] < (3,11))" >nul 2>&1
if not errorlevel 1 goto regular
py -3 -I -B -X utf8 -c "import sqlite3,sys;sys.exit(sys.version_info[:2] < (3,11))" >nul 2>&1
if not errorlevel 1 goto launcher
echo 没有找到可用的 Python 3.11+ 和 SQLite。请查看 README.md。
popd
pause
exit /b 1
:venv
".venv\Scripts\python.exe" -I -B -X utf8 app.py --stop %*
goto done
:regular
python -I -B -X utf8 app.py --stop %*
goto done
:launcher
py -3 -I -B -X utf8 app.py --stop %*
:done
set "LAB_RESULT=%errorlevel%"
popd
if not "%LAB_RESULT%"=="0" pause
exit /b %LAB_RESULT%
