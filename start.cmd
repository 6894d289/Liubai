@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -X utf8 -m app %*
  goto done
)
where py >nul 2>&1
if not errorlevel 1 (
  py -3.12 -c "import tkinter,sqlite3" >nul 2>&1
  if not errorlevel 1 (
    py -3.12 -X utf8 -m app %*
    goto done
  )
  py -3 -X utf8 -m app %*
  goto done
)
python -X utf8 -m app %*
:done
if errorlevel 1 (
  echo.
  echo Please use Python 3.12 x64 with Tcl/Tk installed. See README.md.
  pause
  exit /b 1
)
endlocal
