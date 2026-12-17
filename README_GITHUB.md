# A股技术形态选股工作台 · GitHub 云端零部署永久链接版

电脑关机也能每天自动跑全套 10 大选股模型、滚动回测、七窗口高胜率埋伏、沪主板 1.3 倍放量、盘前集合竞价和每晚《新闻联播》产业链梳理，并自动发布到 **GitHub Pages 永久固定网址**，手机微信或电脑浏览器点开即看。

---

## 全程在网页上点鼠标完成（仅需 4 步，不用敲一行本地命令）

### 第 1 步：新建一个 GitHub 仓库
1. 登录 GitHub 网页，点击右上角 **`+` -> `New repository`**。
2. **Repository name** 填一个名字（例如 `astock-workbench`）。
3. 可见性建议选 **`Public`（公开）**：GitHub 免费版对 Public 仓库提供**无限 Actions 运行时长** + **免费直开 GitHub Pages 固定链接**（代码里不含任何私人账号密码，全是公开技术指标统计）。
4. 勾选 **`Add a README file`**，点击 **`Create repository`**。

### 第 2 步：把解压出来的文件拖进仓库上传
1. 在你电脑上双击解压 `A股选股系统_GitHub云端自动版.zip`，打开里面的 `A股选股_GitHub云端版` 文件夹。
2. **关键一步（显示隐藏的 `.github` 文件夹）**：在 Mac 的 Finder 窗口里按一下快捷键 **`Command + Shift + .`**（命令键 + Shift + 句号），你会看到灰色的 **`.github`** 文件夹显现出来。
3. 在 GitHub 仓库网页点 **`Add file` -> `Upload files`**，回到 Finder 按 `Command + A` 全选文件夹里的所有内容（包含 `.github`），直接拖进网页上传框，点底部的 **`Commit changes`**。
   *(备用方案：如果你上传时忘了按 `Command + Shift + .` 漏掉了 `.github`，只需在仓库点 `Add file -> Create new file`，文件名输入 `.github/workflows/astock_cloud.yml`，把 `github_workflow_备用复制.yml` 里的内容粘进去提交即可。)*

### 第 3 步：点一次「Run workflow」完成首次 35 日历史回补
1. 点击仓库顶部的 **`Actions`** 标签页，左侧点击 **`A股选股云端工作台`**。
2. 点击右侧的 **`Run workflow`** 按钮（下拉框保持默认的 `auto` 不变），再点绿色的 **`Run workflow`**。
3. 首次运行会自动识别空仓并执行 `backfill_history.py`（拉取全市场 260 日 K 线、回补近 35 个交易日历史信号与胜率库、生成今日全套 17 份 HTML + Excel 报表，约 5～8 分钟跑完）。

### 第 4 步：开启 GitHub Pages 永久固定查看链接（只设一次，永久生效）
1. 等第 3 步首次运行变成绿勾 ✅ 后（此时 `gh-pages` 分支已自动建好），点击仓库顶部的 **`Settings` -> 左侧 `Pages`**。
2. 在 **Build and deployment -> Branch** 下拉框中，把 `None` 改成 **`gh-pages`**，右侧目录保持 `/ (root)`，点击 **`Save`**。
3. 等待约 1 分钟，你的永久固定看板网址就生效了：
   `https://<你的GitHub用户名>.github.io/<仓库名>/`
   把这个网址收藏到手机浏览器或微信置顶，每天到点打开就是最新全套报表（顶部还带**最近 15 个交易日历史切换栏**）！

---

## 可选：配置手机微信 / 飞书 / 钉钉跑完自动推送
进入仓库 **`Settings` -> `Secrets and variables` -> `Actions` -> `New repository secret`**：
- **Name** 填：`WEBHOOK_URL`
- **Secret** 填：你的企业微信 / 飞书 / 钉钉群机器人 Webhook 地址。
配置后每次跑完报表，机器人会自动把永久网址和产出清单推到你手机上。
