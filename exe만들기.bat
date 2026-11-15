@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo  exe 만들기 (PyInstaller)
echo  처음만: pip install pyinstaller
echo ============================================================

pip install pyinstaller >/dev/null 2>&1

rem 9_main.py 를 하나의 exe 로. 번호 붙은 모듈(1_config 등)은 코드로 강제 포함.
rem 1_config.py 만 exe 옆에 따로 둬어 각자 API 키를 넣게 함.
pyinstaller --onefile --noconsole --name 바이낸스봇 ^
  --add-data "2_api.py;." --add-data "3_indicators.py;." --add-data "4_bot.py;." ^
  --add-data "5_gui.py;." --add-data "6_gui_panels.py;." --add-data "7_gui_controls.py;." ^
  --add-data "8_gui_signals.py;." --add-data "license_core.py;." --add-data "telegram_bot.py;." ^
  --add-data "1_config.py;." ^
  9_main.py

echo.
echo ============================================================
echo  끝났습니다. dist\바이낸스봇.exe
echo  배포할 때: 바이낸스봇.exe + license.key + 1_config.py(키 빈 것) 세 개를 같이
echo ============================================================
pause
