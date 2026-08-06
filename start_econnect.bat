@echo off
title ECOnnect
cd /d "%~dp0"

echo [Kill] Encerrando processos Python antigos...
taskkill /F /IM python.exe /T >nul 2>&1
timeout /t 2 /nobreak >nul

set PORT=9899
set ECONNECT_PORT=%PORT%
echo ========================================
echo  ECOnnect iniciando em:
echo  http://localhost:%PORT%
echo  API: http://127.0.0.1:%PORT%/docs
echo ========================================
start http://localhost:%PORT%
call .venv\Scripts\activate.bat
python frontend\main.py
pause
goto :eof
