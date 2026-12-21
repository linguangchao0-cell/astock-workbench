# A股实战浓缩作战舱 V3.6 · GitHub 云端全自动永久链接使用指南

电脑关机也能每天按时自动运行全套净化选股模型、近 6 日动态蓄势孵化、三锚着重买卖点与仓位测算、09:25 全主板四通道竞价抢筹 & 大盘指数竞价量比预警雷达、手头持仓五态走势预警（已预置 `002197` / 成本 `8.636` / 仓位 `15%`），以及每晚（含周末三晚滚动累加）《新闻联播》× 盘前催化预演，并自动发布至你的 **GitHub Pages 永久固定看板网址**。

---

## 一、一键全自动部署同步（推荐，自动上传隐藏的 `.github` 定时配置）

1. 双击解压压缩包，得到 `A股选股_V3.6最全终极定型版` 文件夹。
2. 打开 Mac **「终端（Terminal）」**，输入 `bash `（注意 `bash` 后面带 1 个空格），把文件夹里的 **`一键部署到GitHub云端.command`** 拖进终端窗口按回车。
3. 按弹窗提示粘贴你的 GitHub Token（需勾选 `repo` 与 `workflow` 权限），仓库名保持 `astock-workbench`，脚本会自动把全部 **72 个文件（含隐藏的 `.github/workflows/astock_cloud.yml` 三班防拥堵定时配置与 `my_holdings.json`）** 无损同步到云端并自动触发运行。

> **网页拖拽上传防漏提醒**：若你不使用终端脚本、而是用 GitHub 网页 `Add file -> Upload files` 拖拽上传，请务必先在 Mac 访达文件夹中按快捷键 **`Command + Shift + .`** 显示隐藏的 `.github` 文件夹后再全选拖入；或者上传后单独点开云端仓库的 `.github/workflows/astock_cloud.yml` 编辑，将文件夹内可见的 **`github_workflow_备用复制.yml`** 全文复制粘贴进去保存。

---

## 二、早盘 09:25 严格准点双层保障说明

1. **内置「UTC 零点洪峰前抢占 + 三班兜底」定时（零外部配置）**：
   - `astock_cloud.yml` 已增设 **`UTC 23:48`（北京时间周一至周五早 `07:48`）** 首班预热，在全球百万仓库 `UTC 00:00`（北京时间 `08:00`）定时洪峰到来前 12 分钟提前抢占空闲容器，容器内静默读秒至 **`09:25:12`** 准时抓取竞价并在 `09:25:35` 前发布；辅以 `08:33` 与 `09:07` 双重备份班次及跨分支防重锁（首班跑完后备份班 1 秒静默跳过）。
2. **可选外部 API 秒级高优唤醒（`cron-job.org` 或 iPhone 快捷指令，彻底绕开 GitHub 内部 schedule 队列）**：
   - 请求地址：`POST https://api.github.com/repos/<你的用户名>/astock-workbench/actions/workflows/astock_cloud.yml/dispatches`
   - 请求头：`Accept: application/vnd.github+json`、`Authorization: Bearer <你的ghp_令牌>`、`Content-Type: application/json`
   - 四个时点请求体（时区 `Asia/Shanghai`）：
     - 周一至周五 `09:22`：`{"ref":"main","inputs":{"mode":"auction"}}`（内部卡点 `09:25:12`）
     - 周一至周五 `14:27`：`{"ref":"main","inputs":{"mode":"intraday_zt"}}`（内部卡点 `14:30:05`）
     - 周一至周五 `15:01`：`{"ref":"main","inputs":{"mode":"close_all"}}`（内部卡点 `15:03:30`）
     - 每日（含周末）`20:39`：`{"ref":"main","inputs":{"mode":"news"}}`（内部卡点 `20:40:00`）

---

## 三、如何修改手头持仓自动盯盘名单

- **日常手机/电脑即填即算**：直接打开固定看板上的《💼 手头持仓买入点录入 & 明日走势预警器》，输入 6 位代码与买入成本价即可 1 秒实时测算。
- **云端每日 09:25 竞价自动置顶报警**：在 GitHub 仓库根目录直接编辑 **`my_holdings.json`** 修改 `holdings` 数组（支持保留 3 位小数成本价如 `8.636`），保存后次日 `09:25` 集合竞价表及每日收盘首页均会自动置顶输出该持仓的五态预警。
