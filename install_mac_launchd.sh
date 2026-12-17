#!/bin/bash
set -e
cd "$(dirname "$0")"
WORK_DIR="$(pwd)"
PY_BIN="$(command -v python3)"
PLIST_PATH="$HOME/Library/LaunchAgents/com.astock.screener.plist"

echo "=== 配置 A股选股工作台 macOS 开机后台定时服务 ==="
echo "工作目录: $WORK_DIR"
echo "Python3 : $PY_BIN"

"$PY_BIN" -c "import openpyxl" 2>/dev/null || {
  echo "正在安装唯一依赖库 openpyxl..."
  "$PY_BIN" -m pip install --user openpyxl || pip3 install openpyxl
}

mkdir -p "$HOME/Library/LaunchAgents" "$WORK_DIR/logs"

cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.astock.screener</string>
    <key>ProgramArguments</key>
    <array>
        <string>/usr/bin/caffeinate</string>
        <string>-i</string>
        <string>$PY_BIN</string>
        <string>$WORK_DIR/scheduler.py</string>
    </array>
    <key>WorkingDirectory</key>
    <string>$WORK_DIR</string>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>StandardOutPath</key>
    <string>$WORK_DIR/logs/launchd_stdout.log</string>
    <key>StandardErrorPath</key>
    <string>$WORK_DIR/logs/launchd_stderr.log</string>
</dict>
</plist>
EOF

launchctl unload "$PLIST_PATH" 2>/dev/null || true
launchctl load "$PLIST_PATH"

echo ""
echo "已启动 macOS 后台定时守护服务 (com.astock.screener)！"
echo "查看实时运行日志: tail -f "$WORK_DIR/logs/launchd_stdout.log""
echo "如需停止服务，运行: bash uninstall_mac_launchd.sh"
