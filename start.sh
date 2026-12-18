#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
echo "=== 寻物芯 · 校园失物招领相似图片匹配平台 ==="
python3 -m unittest discover -s tests -q && echo "[OK] 全链路自检测试通过"
echo "正在启动本地服务，请用浏览器打开 http://127.0.0.1:${XWX_PORT:-8080}"
python3 backend/server.py
