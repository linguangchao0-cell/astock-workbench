# A股技术形态选股系统 · 源码说明

本目录是一套基于公开行情接口的 A 股技术形态选股与回测脚本，全部为**客观技术形态统计与历史回测**，不包含任何买卖建议。

- 源码基准日：2026-12-17
- 脚本数量：45 个 `.py`（已剔除历史备份、临时分析、一次性脚本，仅保留当前生产链路实际运行的文件，依赖闭包完整）
- 运行环境：Python 3.12（3.9+ 应可运行）
- 第三方依赖：仅 **openpyxl**（生成 xlsx 用），安装：`pip install openpyxl`
- 其余均为 Python 标准库（json、os、re、urllib、http、socket、subprocess、concurrent、html、datetime 等）

---

## 一、整体运行架构

系统由「两个编排流水线 + 若干独立定时任务」组成，工作日按时间自动运行。

### 编排流水线（一键跑全套）

| 入口 | 触发时间 | 作用 |
|---|---|---|
| run_close_pipeline.py | 15:05 | 收盘流水线：抓收盘快照 → 并行跑全部模型/统计 → 回测复盘 → 生成收盘总表 |
| run_noon_pipeline.py | 11:32 | 午盘流水线：抓 9:30–11:30 半日快照 → 并行跑全部模型 → 生成午盘总表（不跑复盘，沿用上一交易日口径） |

两个流水线内部都通过 `subprocess` 并行启动 8 个重模型 + 2 个轻统计，再依次调用反包模型、复盘、总表生成。

### 独立定时任务（单独运行）

| 脚本 | 触发时间 | 作用 |
|---|---|---|
| preopen_auction.py | 09:26 | 集合竞价分析（不选票，对固定自选股打分） |
| high_win_screen.py | 15:40 | 高胜率埋伏名单（T+3/T+5 胜率>70%、样本≥10） |
| volume_surge_sh_daily.py | 15:50 | 沪主板放量（今天量/昨天量≥1.3、市值 30-80 亿） |
| winner_pool_daily.py | 16:30 | 高胜率总表（9 模型去重、T+1/T+3 胜率涨停率） |
| limit_up_predict.py | 14:30 / 16:45 | 涨停潜力表（盘中版 / 收盘版） |
| all_picks_3080.py | 17:00 | 全选票 30-80 亿汇总（T+1/T+3/T+5） |
| pick_daily_track.py | 17:10 | 选票逐只逐日跟踪 |
| cross_overlap_daily.py | 17:20 | 选票交叉重合统计 |
| nightly_links.py | 17:30 | 晚间链接汇总 |
| news_chain.py | 20:40 | 新闻联播→产业链→A股标的 |

---

## 二、文件清单（按功能分组）

### 1. 编排入口（2 个）
- **run_close_pipeline.py**：收盘流水线编排。
- **run_noon_pipeline.py**：午盘流水线编排。

### 2. 数据获取与基础设施（8 个）
- **fetch_today_bars.py**：抓取当日盘中/收盘快照，构造「今日 K」。
- **noon_inject.py**：把当日（半日）K 接到新浪日 K 序列末尾，让各脚本等待逻辑立即就绪。
- **build_sw_industry.py**：构建申万行业缓存 sw_industry_cache.json。
- **sina_industry_data.py**：新浪行业数据源（东财限流时的替代）。
- **inst_hold.py**：机构持仓数据（东财数据中心，判断机构票）。
- **regime_env.py**：当前多/空环境下的形态分组胜率，供各页面共用。
- **stock_dna.py**：共享「股性 / 封板质量」模块。
- **inline_echarts.py**：把 HTML 里的外部 ECharts CDN 引用替换为本地内联副本（保证离线可看）。

### 3. 十大选股模型（10 个）

| 编号 | 脚本 | 形态 |
|---|---|---|
| ① | greentrend_screen.py | 绿柱 1-7 天 + 上升趋势 |
| ② | longgreen_screen.py | 长绿柱贴零轴 / 转小红柱（横盘蓄势） |
| ③ | wave_descent_daily_screen.py | 峰谷回落段时长一致（CV≤0.70）+ 趋势向上 + 当前回落 |
| ④ | oversold_watch.py | 超跌回踩（独立观察块，不进三任务 3 日胜率） |
| ⑤ | first_zt_pullback_screen.py | 首板次日缩量回踩（脚本内旧注释写「任务④」，实际编号为⑤） |
| ⑥ | reversal_screen.py | 深跌首板·缩量洗盘·破位反包 |
| ⑦ | platform_pullback_screen.py | 平台蓄势·放量回踩 |
| ⑧ | dormant_burst_screen.py | 地量→放量确认 |
| ⑨ | consolidation9_screen.py | 首板洗盘 5-10 天（首次触发） |
| ⑩ | near_zero_screen.py | 绿柱贴零轴（比②更宽） |

### 4. 模型配套卡片渲染（5 个，均被 gen_daily_all 调用）
- **sens_watch_card.py**：③敏感性放宽档观察池卡片（HTML + xlsx）。
- **rev6_card.py**：⑥深跌反包卡片。
- **plat7_card.py**：⑦平台蓄势卡片。
- **dormant_card.py**：⑧地量放量卡片。
- **cons9_card.py**：⑨首板洗盘卡片。

### 5. 统计、汇总与总表（10 个）
- **daily_limitup.py**：每日全市场涨停统计，按行业板块分组。
- **daily_review.py**：选股回测复盘（按入选日×任务×逐日展开，T+N 按实际交易日动态推算）。
- **gen_daily_all.py**：把当日选票 + 复盘回测合并成一份 HTML + 一份 XLSX。
- **high_win_screen.py**：高胜率埋伏名单（双回看口径）。
- **winner_pool_daily.py**：高胜率总表。
- **all_picks_3080.py**：全选票 30-80 亿汇总表。
- **limit_up_predict.py**：涨停潜力表。
- **pick_daily_track.py**：选票逐日跟踪。
- **cross_overlap_daily.py**：交叉重合汇总。
- **nightly_links.py**：晚间链接汇总。

### 6. 表格/HTML 工具（3 个）
- **make_core_table.py**：核心表格 HTML 生成。
- **make_sheets_html.py**：多 sheet 风格 HTML 生成。
- **make_table_only.py**：从图文版 HTML 派生纯表格版（去掉图表脚本）。

### 7. 涨停画像与回测（4 个）
- **bt_zt_profile.py**：涨停潜力画像回测（全历史 T+1 涨停标签 + 日 K 特征）。
- **volume_regime_bt.py**：沪主板放量信号的多/空环境回测。
- **zt_year_scan.py**：近一年涨停事件全市场扫描，提供事件样本。
- **zt_backtest_year.py**：涨停分档回测 + 涨停接力形态漏斗与回测。

### 8. 竞价与新闻（2 个）
- **preopen_auction.py**：集合竞价极速分析（强制 IPv4、带重试）。
- **news_chain.py**：新闻联播产业链映射与代表标的。

---

## 三、关键通用口径

1. **多空判定**：上证指数收盘（午盘按上午价）与 MA20 比较，低于即「空头」，页面挂「⚠️ 大盘空头，建议观望/轻仓」，多数表改为按成交额降序。
2. **统一剔除**：ST/退市/N/C、科创板 688、创业板 300/301/302、北交所 bj；模型⑦⑧⑨及沪主板放量进一步只保留沪深主板。
3. **MACD 口径**：EMA12、EMA26 算 DIF；DIF 的 9 日 EMA 算 DEA；hist=(DIF−DEA)×2，hist<0 即绿柱。
4. **回测口径**：T+N 以入选日收盘价为基准、T+1 起算，按上证实际交易日历动态推算；涨停统计含炸板（盘中触板）。
5. **数据来源**：新浪财经（列表、日 K、行情）、东方财富（涨停池、机构持仓）、腾讯 qt.gtimg（集合竞价）、央视网（新闻联播）。

---

## 四、快速上手

```bash
# 1. 安装依赖
pip install openpyxl

# 2. 单跑某个模型（以①绿柱趋势为例，默认当天）
python3 greentrend_screen.py

# 3. 跑完整收盘流水线（工作日收盘后）
python3 run_close_pipeline.py

# 4. 跑完整午盘流水线（工作日 11:30 后）
python3 run_noon_pipeline.py
```

**关于数据文件**：脚本运行时会在当前工作目录读写一批缓存与结果文件（如 hq_cache、daily_limitup、sw_industry_cache、pick_daily_track、各 `*_MMDD.json` 等）。本压缩包只含 `.py` 源码、不含这些数据缓存；首次运行时脚本会联网从公开接口拉取并自动生成，需保持网络可访问对应接口。

---

## 五、免责声明

本系统全部产物为客观行情数据、技术形态与历史统计，历史回测不代表未来表现，行情会变化，不构成任何投资建议或买卖依据，据此操作风险自担。
