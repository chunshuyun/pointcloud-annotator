@echo off
setlocal
set "ROOT=%~dp0"
if exist "%ROOT%.venv\Scripts\pythonw.exe" (
    start "" "%ROOT%.venv\Scripts\pythonw.exe" "%ROOT%main.py"
) else if exist "%ROOT%dist\PointCloudAnnotator\PointCloudAnnotator.exe" (
    start "" "%ROOT%dist\PointCloudAnnotator\PointCloudAnnotator.exe"
) else (
    echo Virtual environment not found. Run Setup.ps1 first:
    echo   powershell -ExecutionPolicy Bypass -File .\Setup.ps1
    pause
)
