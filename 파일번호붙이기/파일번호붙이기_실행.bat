@echo off
chcp 65001 >nul
cd /d "%~dp0"
python 파일번호붙이기.py
if errorlevel 1 pause
