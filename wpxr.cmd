@echo off
rem Convenience wrapper for Windows. Standard installs can use `wpxr` directly.
setlocal
set PYTHONIOENCODING=utf-8
if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" -m wpxr %*
) else (
  uv run python -m wpxr %*
)
