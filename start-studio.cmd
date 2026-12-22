@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\researchgraph.exe" (
  echo Install ResearchGraph in the project .venv first. See README.zh-CN.md.
  pause
  exit /b 1
)
echo Starting ResearchGraph AI on this computer.
echo Leave this window open while working. Press Ctrl+C to stop.
".venv\Scripts\researchgraph.exe" studio --open
if errorlevel 1 pause
