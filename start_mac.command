#!/bin/bash
cd "$(dirname "$0")"
echo "=========================================================="
echo "   A股实战浓缩作战舱 V3.6 · Mac 快捷控制台"
echo "=========================================================="
python3 -c "import openpyxl" 2>/dev/null || pip3 install openpyxl
echo ""
echo "请选择操作（输入数字后按回车）："
echo "  1) 首次冷启动：一键回补近 35 日历史胜率库 + 生成作战卡/孵化池/持仓预警"
echo "  2) 一键同步部署到 GitHub 云端（开启永久固定网址 + 三班错峰自动定时）"
echo "  3) 安装并启动 Mac 本地后台常驻定时服务（开机自启）"
echo "  4) 立即手动跑一次【09:25 全主板竞价抢筹 + 指数雷达 + 持仓预警】"
echo "  5) 立即手动跑一次【15:05 收盘全套选股 + 6日孵化 + 明日作战卡】"
echo "  6) 立即手动跑一次【20:40 新闻联播 × 下一交易日盘前催化预演】"
echo "  7) 打开本地作战舱首页 (index.html)"
echo ""
read -p "请输入选项 [1-7]: " choice
case "$choice" in
  1) python3 cloud_runner.py --mode=init_backfill && open index.html ;;
  2) bash ./一键部署到GitHub云端.command ;;
  3) bash install_mac_launchd.sh ;;
  4) python3 scheduler.py --run-now auction && open index.html ;;
  5) python3 scheduler.py --run-now close && open index.html ;;
  6) python3 scheduler.py --run-now news && open index.html ;;
  7) [ -f index.html ] && open index.html || echo "尚未生成 index.html，请先运行选项 1 或 5！" ;;
  *) echo "已退出。" ;;
esac
