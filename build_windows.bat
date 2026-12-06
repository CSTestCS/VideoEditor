@echo off
REM Builds dist\Clipcraft.exe. Requires Python 3.10+ (64-bit) on PATH.
setlocal
cd /d "%~dp0"
if not exist .venv (
    python -m venv .venv || goto :error
)
call .venv\Scripts\activate.bat || goto :error
python -m pip install --upgrade pip || goto :error
pip install -r requirements-build.txt || goto :error
pyinstaller --noconfirm --clean Clipcraft.spec || goto :error
echo.
echo Build finished: %~dp0dist\Clipcraft\Clipcraft.exe
goto :eof
:error
echo Build failed.
exit /b 1
