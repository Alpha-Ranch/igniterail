@echo off
setlocal
set "PYTHONPATH=%~dp0.."
py -3.11 -m igniterail %*
exit /b %errorlevel%
