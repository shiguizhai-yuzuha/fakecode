@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 赤石科技 · 人工智能计算器
where python >nul 2>nul
if %errorlevel%==0 (
  python server.py
) else (
  if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" (
    "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" server.py
  ) else (
    echo 找不到 Python，请先安装 Python 3。
    pause
  )
)
