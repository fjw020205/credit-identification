@echo off
rem 本地后端启动：nginx（8011）+ 4 个 php-cgi（9000-9003）
rem 用法：双击或在项目根目录执行 tools\start-backend.bat
rem 停止：tools\stop-backend.bat
setlocal
set "PHP=%~dp0php84\php-cgi.exe"
set "INI=%~dp0php84\php.ini"
set "NGINX=%~dp0nginx\nginx.exe"
set "NGPREFIX=%~dp0nginx"

if not exist "%PHP%" (
    echo [ERROR] php-cgi not found: %PHP%
    exit /b 1
)

start "php-cgi-9000" /min "%PHP%" -b 127.0.0.1:9000 -c "%INI%"
start "php-cgi-9001" /min "%PHP%" -b 127.0.0.1:9001 -c "%INI%"
start "php-cgi-9002" /min "%PHP%" -b 127.0.0.1:9002 -c "%INI%"
start "php-cgi-9003" /min "%PHP%" -b 127.0.0.1:9003 -c "%INI%"

start "nginx-8011" /min "%NGINX%" -p "%NGPREFIX%"

echo Backend started: nginx 127.0.0.1:8011 + php-cgi 9000-9003
