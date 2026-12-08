@echo off
rem 停止本地后端：nginx（8011）与 4 个 php-cgi（9000-9003）
rem 注意：会结束本机所有 nginx.exe / php-cgi.exe 进程
taskkill /F /IM nginx.exe >nul 2>&1
taskkill /F /IM php-cgi.exe >nul 2>&1
echo Backend stopped.
