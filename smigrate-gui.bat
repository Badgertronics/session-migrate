@echo off
rem Launch the Session Migrate Console (graphical dashboard) on Windows.
rem Requires Python 3.11+; run from a clone (uses src\ layout) or after
rem `pip install .` / `uv tool install session-migrate`.
setlocal
cd /d "%~dp0"
where python >nul 2>nul
if %ERRORLEVEL%==0 (
  python -m session_migrate.gui %*
) else (
  py -3 -m session_migrate.gui %*
)
pause
