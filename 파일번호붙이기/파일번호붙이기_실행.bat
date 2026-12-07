@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem ---- 1) 파이썬 찾기 (python -> py 순서) ----
set "PY="
python --version >nul 2>&1 && set "PY=python"
if not defined PY py -3 --version >nul 2>&1 && set "PY=py -3"

if not defined PY (
  echo [안내] 파이썬이 없습니다. 자동으로 설치합니다... ^(몇 분 걸릴 수 있음^)
  winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
  if errorlevel 1 (
    echo.
    echo [오류] 자동 설치 실패. https://www.python.org 에서 파이썬을 설치해 주세요.
    echo        설치할 때 "Add python.exe to PATH" 를 꼭 체크하세요.
    pause
    exit /b 1
  )
  echo.
  echo [완료] 파이썬 설치됨. 이 창을 닫고 이 파일을 한 번 더 실행해 주세요.
  pause
  exit /b 0
)

rem ---- 2) 필요한 라이브러리 (없는 것만 설치) ----
rem   tkinterdnd2 = 끌어다 놓기 / pillow = 그림 미리보기 / pymupdf = PDF 미리보기
%PY% -c "import tkinterdnd2, PIL, fitz" >nul 2>&1
if errorlevel 1 (
  echo [안내] 필요한 라이브러리 설치 중... ^(처음 한 번만, 1~2분^)
  %PY% -m pip install --user --disable-pip-version-check -q tkinterdnd2 pillow pymupdf
  if errorlevel 1 echo [참고] 일부 설치 실패 - 해당 미리보기/끌어다 놓기만 안 되고 이름 바꾸기는 정상입니다.
)

rem ---- 3) 실행 ----
%PY% 파일번호붙이기.py
if errorlevel 1 pause
