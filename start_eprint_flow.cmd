@echo off
cd /d "%~dp0"
set "VENV_PYTHON=%~dp0.venv\Scripts\python.exe"
if exist "%VENV_PYTHON%" (
    "%VENV_PYTHON%" "%~dp0scripts\start_eprint_flow.py"
) else (
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3 "%~dp0scripts\start_eprint_flow.py"
    ) else (
        python "%~dp0scripts\start_eprint_flow.py"
    )
)
