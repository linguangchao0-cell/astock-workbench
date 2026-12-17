#!/bin/bash
set -e
cd "$(dirname "$0")"
WORK_DIR="$(pwd)"

echo "=========================================================="
echo "   A股技术形态选股工作台 · 一键全自动部署到 GitHub 云端"
echo "=========================================================="

# 优先检测系统是否已安装真实 Python3（不触发 macOS 1.5GB Xcode 开发者工具弹窗）
find_real_python3() {
  for p in /opt/homebrew/bin/python3 /usr/local/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3; do
    if [ -x "$p" ]; then
      echo "$p"
      return 0
    fi
  done
  if xcode-select -p >/dev/null 2>&1 && [ -x /usr/bin/python3 ]; then
    echo "/usr/bin/python3"
    return 0
  fi
  return 1
}

if PY_BIN="$(find_real_python3)"; then
  echo "使用 Python3 快速并发引擎: $PY_BIN"
  "$PY_BIN" "$WORK_DIR/deploy_to_github.py" "$@"
else
  echo "当前 Mac 未装 Python3，自动切换 macOS 原生免安装引擎 (osascript + curl)..."
  /usr/bin/osascript -l JavaScript "$WORK_DIR/deploy_to_github_mac.js" "$WORK_DIR"
fi
