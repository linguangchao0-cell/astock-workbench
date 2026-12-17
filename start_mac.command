#!/bin/bash
cd "$(dirname "$0")"
echo "=================================================="
echo "   A股技术形态选股工作台 · Mac 快捷控制台"
echo "=================================================="
python3 -c "import openpyxl" 2>/dev/null || pip3 install openpyxl
echo ""
echo "请选择操作（输入数字后按回车）："
echo "  1) 首次冷启动：一键回补近 35 个交易日历史胜率库并生成全套报表"
echo "  2) 安装并启动 Mac 后台常驻定时任务（开机自启，合盖外无需留终端窗口）"
echo "  3) 在当前窗口前台启动定时任务守护器"
echo "  4) 立即手动跑一次【收盘全套流水线】"
echo "  5) 立即手动跑一次【今晚新闻联播产业链梳理】"
echo "  6) 打开本地报告总导航页 (index.html)"
echo ""
read -p "请输入选项 [1-6]: " choice
case "$choice" in
  1) python3 backfill_history.py && open index.html ;;
  2) bash install_mac_launchd.sh ;;
  3) caffeinate -i python3 scheduler.py ;;
  4) python3 scheduler.py --run-now close && open index.html ;;
  5) python3 scheduler.py --run-now news && open index.html ;;
  6) [ -f index.html ] && open index.html || echo "尚未生成 index.html，请先运行选项 1！" ;;
  *) echo "已退出。" ;;
esac
