@echo off
rem Launch the Session Migrate Console (graphical dashboard) on Windows.
rem Requires Python 3.11+. Works both after `pip install .` and directly
rem from a source clone: the clone layout keeps the package under src\,
rem so src\ is prepended to PYTHONPATH when present (without this, plain
rem `python -m session_migrate.gui` fails with ModuleNotFoundError).
setlocal
cd /d "%~dp0"
if exist "%~dp0src\session_migrate\gui\__main__.py" (
  if defined PYTHONPATH (
    set "PYTHONPATH=%~dp0src;%PYTHONPATH%"
  ) else (
    set "PYTHONPATH=%~dp0src"
  )
)
where python >nul 2>nul
if %ERRORLEVEL%==0 (
  python -m session_migrate.gui %*
) else (
  py -3 -m session_migrate.gui %*
)
pause
