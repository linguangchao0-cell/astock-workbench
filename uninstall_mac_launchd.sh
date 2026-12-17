#!/bin/bash
PLIST_PATH="$HOME/Library/LaunchAgents/com.astock.screener.plist"
if [ -f "$PLIST_PATH" ]; then
  launchctl unload "$PLIST_PATH" 2>/dev/null || true
  rm -f "$PLIST_PATH"
  echo "已卸载并停止 com.astock.screener 后台定时服务。"
else
  echo "未检测到已安装的后台服务。"
fi
