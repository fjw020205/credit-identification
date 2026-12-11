@echo off
rem Local backend: nginx (8011) + 4 php-cgi workers (9000-9003)
rem Usage: double-click this file, or run it from the project root.
rem Stop: tools\stop-backend.bat
setlocal
set "DIR=%~dp0"
set "PHP=%DIR%php84\php-cgi.exe"
set "INI=%DIR%php84\php.ini"
set "NGX=%DIR%nginx\nginx.exe"
set "NGP=%DIR%nginx"

rem nginx reads an env var literally named NGINX as inherited sockets; clear it.
set NGINX=

if not exist "%PHP%" (
    echo [ERROR] php-cgi not found: %PHP%
    exit /b 1
)

start "php-cgi-9000" /min "%PHP%" -b 127.0.0.1:9000 -c "%INI%"
start "php-cgi-9001" /min "%PHP%" -b 127.0.0.1:9001 -c "%INI%"
start "php-cgi-9002" /min "%PHP%" -b 127.0.0.1:9002 -c "%INI%"
start "php-cgi-9003" /min "%PHP%" -b 127.0.0.1:9003 -c "%INI%"
start "nginx-8011" /min "%NGX%" -p "%NGP%"

rem recognition-api (8021): upload / extraction service
set "API=%DIR%..\middle-platform\recognition-api"
set "PY=%API%\.venv\Scripts\python.exe"
if exist "%PY%" (
    start "recognition-api-8021" /min /D "%API%" "%PY%" -m uvicorn app.main:app --host 127.0.0.1 --port 8021
)

echo Backend started: nginx 127.0.0.1:8011 + php-cgi 9000-9003 + recognition-api 8021
