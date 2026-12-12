@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "VIBEDISC_DIR=%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo ============================================
    echo   VibeDisc Ilk Kurulum / First-Time Setup
    echo ============================================
    echo.

    REM Verify a real Python 3.10+ interpreter (avoids the empty Windows Store python.exe stub)
    python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
    if errorlevel 1 (
        echo [!] Bilgisayarinizda Python 3.10+ bulunamadi.
        echo     VibeDisc'in calismasi icin Python 3.10 veya uzeri gereklidir.
        echo.
        set /p INSTALL_PY="Python 3.12 simdi otomatik olarak kurulsun mu? (E/H): "
        if /I "%INSTALL_PY%"=="E" goto :install_python
        if /I "%INSTALL_PY%"=="Y" goto :install_python
        echo.
        echo Kurulum iptal edildi. Python'u https://www.python.org/downloads/ adresinden kurup tekrar deneyin.
        pause
        exit /b 1
    )
    goto :setup_venv
)

goto :launch_app

:install_python
where winget >nul 2>&1
if errorlevel 1 (
    echo [!] winget bulunamadi. Lutfen https://www.python.org/downloads/ adresinden Python 3.12 kurun.
    pause
    exit /b 1
)
echo [1/3] Python 3.12 indiriliyor ve kuruluyor...
winget install --id Python.Python.3.12 -e --source winget --accept-package-agreements --accept-source-agreements
if errorlevel 1 (
    echo [!] Python kurulumu basarisiz oldu. Lutfen https://www.python.org/downloads/ adresinden kurun.
    pause
    exit /b 1
)
set "PATH=%LOCALAPPDATA%\Programs\Python\Python312;%LOCALAPPDATA%\Programs\Python\Python312\Scripts;%PATH%"

:setup_venv
echo [2/3] Sanal ortam (.venv) ve gerekli paketler kuruluyor...
python -m venv .venv
if errorlevel 1 (
    echo [!] Sanal ortam olusturulamadi. Terminali kapatip VIBEDISC.cmd'yi tekrar acin.
    pause
    exit /b 1
)
".venv\Scripts\pip.exe" install -r requirements.txt
if errorlevel 1 (
    echo [!] Paket kurulumu sirasinda hata olustu.
    pause
    exit /b 1
)

echo [3/3] Masaustu kisayolu olusturuluyor...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$base = $env:VIBEDISC_DIR.TrimEnd('\'); $d = [Environment]::GetFolderPath('Desktop'); $lnk = Join-Path $d 'VibeDisc.lnk'; if (-not (Test-Path -LiteralPath $lnk)) { $ws = New-Object -ComObject WScript.Shell; $sc = $ws.CreateShortcut($lnk); $sc.TargetPath = (Join-Path $base 'VIBEDISC.cmd'); $sc.WorkingDirectory = $base; $ico = Join-Path $base 'assets\vibedisc.ico'; if (Test-Path -LiteralPath $ico) { $sc.IconLocation = ($ico + ',0') }; $sc.Save() }"

echo.
echo [OK] Kurulum tamamlandi! VibeDisc baslatiliyor...

:launch_app
start "" /B ".venv\Scripts\pythonw.exe" desktop_widget.py
endlocal
