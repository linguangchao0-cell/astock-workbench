# A股技术形态选股工作台 · Mac 接管升级版使用指南

本工程已在原 45 个生产脚本基础上完成 **2027 跨年防断档升级、全 7 窗口高胜率埋伏对齐、废弃旧 26 只写死竞价股（升级为动态共振池）、补齐涨停潜力 HTML 页面、移除外部 curl 依赖**，并新增 **Mac 一键冷启动历史回补** 与 **macOS 后台定时守护服务**。

---

## 一、首次到手 3 步跑通（约 3～5 分钟）

打开 Mac **「终端（Terminal）」**，进入解压后的 `A股选股系统_Mac版` 文件夹（或者直接在 Finder 双击 **`start_mac.command`** 按菜单提示操作）：

```bash
# 1. 安装唯一第三方依赖（生成 Excel 用）
pip3 install openpyxl

# 2. 冷启动一键回补近 35 个交易日历史选票、滚动胜率库与最新全套报表
python3 backfill_history.py

# 3. 打开本地总导航门户（收藏该页面到浏览器书签，以后每天点开即看最新全套表）
open index.html
```

---

## 二、开启 Mac 自动定时运行（09:26 ～ 20:40）

在终端执行一行命令即可注册为 macOS 后台守护服务（开机自启，自动使用 `caffeinate -i` 防止运行中途系统休眠）：

```bash
bash install_mac_launchd.sh
```

- **查看定时任务清单**：`python3 scheduler.py --list`
- **手动立即跑某项任务**：`python3 scheduler.py --run-now close`（可选 ID：`auction` / `noon` / `zt_intra` / `close` / `ambush` / `vol_sh` / `win_pool` / `zt_close` / `all_3080` / `track` / `overlap` / `portal` / `news`）
- **停止并卸载后台定时**：`bash uninstall_mac_launchd.sh`
- **注意电源设置**：Mac 笔记本若彻底合上盖子且未接外接显示器电源，硬件会强制睡眠；交易日白天建议保持接电或将「系统设置 -> 锁定屏幕」设为仅关闭显示器而不进入系统睡眠。

---

## 三、可选：配置企业微信 / 飞书 / 钉钉自动推送

将目录下的 `config.example.json` 复制并改名为 `config.json`，把群机器人的 Webhook URL 填入 `"webhook_url"` 字段即可。每日 `17:30` 与 `20:40` 跑完后会自动往你手机推消息摘要。

> 免责声明：本系统全部产物均为客观行情数据、技术形态与历史回测统计，不构成任何买卖建议。
