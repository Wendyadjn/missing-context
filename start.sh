#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

echo "======================================================"
echo "  Missing Context · 一键环境自检与网页启动器 (macOS/Linux)"
echo "======================================================"

if [ -x ".venv/bin/python" ]; then
  exec ".venv/bin/python" -X utf8 run.py "$@"
fi

for candidate in python3.12 python3.11 python3.10 python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >/dev/null 2>&1; then
      echo "[检测到 $candidate] 正在初始化项目环境..."
      exec "$candidate" -X utf8 run.py "$@"
    fi
  fi
done

echo "[环境错误] 未找到 Python 3.10 及以上版本（推荐 Python 3.12）。请先通过 brew / apt 或 https://www.python.org 安装。"
exit 1
