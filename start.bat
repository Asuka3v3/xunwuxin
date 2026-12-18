@echo off
chcp 65001 >nul
cd /d %~dp0
echo === 寻物芯 · 校园失物招领相似图片匹配平台 ===
python -m unittest discover -s tests -q
if errorlevel 1 (
  echo [WARN] 请先运行 pip install -r requirements.txt 安装依赖
  pause
  exit /b 1
)
echo 正在启动本地服务，请用浏览器打开 http://127.0.0.1:8080
python backend/server.py
pause
