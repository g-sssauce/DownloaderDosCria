@echo off
cd /d "%~dp0"

rem Usa o "py" (instalador oficial do Python) ou o "python"
where py >nul 2>&1 && (set PY=py) || (set PY=python)

echo === Atualizando bibliotecas (yt-dlp, PyInstaller, PyQt6) ===
%PY% -m pip install -U pyinstaller "yt-dlp[default]" PyQt6 requests
if errorlevel 1 goto erro

echo.
echo === Gerando o .exe ===
%PY% -m PyInstaller --noconfirm --clean DownloaderDosCria.spec
if errorlevel 1 goto erro

echo.
echo PRONTO! O programa novo esta em: dist\DownloaderDosCria.exe
explorer dist
pause
exit /b 0

:erro
echo.
echo DEU ERRO - veja a mensagem acima.
pause
exit /b 1
