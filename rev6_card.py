# -*- coding: utf-8 -*-
"""任务⑥ 深跌首板·洗盘反包 的卡片与 xlsx sheet（被 gen_daily_all.py 调用）。
选股池＝近 9 个交易日涨停过的全部个股，按状态分三档：今日反包 / 待反包 / 洗盘观察。
胜率取自 rev6_stats.json（与 reversal_screen.py 严格同口径回跑得到）。"""
import json, os
import inst_hold

PCT = chr(37)
HERE = os.path.dirname(os.path.abspath(__file__))
ST_LABEL = {"REVERSAL": "今日反包·可买", "WAITING": "已破位·待反包", "WASH": "洗盘观察", "EXPIRED": "已失效"}


def _st():
    f = os.path.join(HERE, "rev6_stats.json")
    return json.load(open(f)) if os.path.exists(f) else {}


def load(mdd):
    f = os.path.join(HERE, "reversal_" + mdd + ".json")
    if not os.path.exists(f):
        return {}
    return json.load(open(f))


def _p(v, unit=""):
    return "—" if v is None else (str(v) + unit)


def _wc(w):
    return ("<td class='up'>" + _p(w, PCT) + "</td>") if (w is not None and w >= 50) else (
        "<td class='down'>" + _p(w, PCT) + "</td>")


def _row(h, s):
    tier = h.get("tier", "")
    # 核心档用深跌统计，浅跌档用浅跌统计
    grp = s.get("shallow") if tier != "核心档" else s.get("deep")
    grp = grp or {}
    return ("<tr><td class='tl'>" + ST_LABEL.get(h["status"], h["status"]) + ("·" + tier if h.get("tier") else "")
            + "</td><td>" + h["name"] + "</td><td>" + h["code"]
            + inst_hold.html_td(h["code"])
            + "</td><td>" + h["zt_day"] + "</td><td>" + _p(h.get("zt_vr"))
            + "</td><td>" + (h.get("wash_day") or "—") + "</td><td>" + _p(h.get("wash_vr")) + "</td><td>"
            + _p(h.get("pos250"), PCT) + "</td><td>" + _p(h.get("close")) + "</td>"
            + _wc((grp.get("r1") or {}).get("win"))
            + _wc((grp.get("r3") or {}).get("win"))
            + _wc((grp.get("r5") or {}).get("win"))
            + "<td class='tl'>" + h.get("note", "") + "</td></tr>")


def _table(items, cap, s):
    if not items:
        return ""
    head = ("<div class='tblwrap'><table><tr><th>状态</th><th>名称</th><th>代码</th><th>机构票</th><th>首板日</th>"
            "<th>首板量比</th><th>洗盘日</th><th>洗盘缩量</th><th>距250日高</th><th>收盘</th>"
            "<th>T+1胜率</th><th>T+3胜率</th><th>T+5胜率</th><th>说明</th></tr>")
    return head + "".join(_row(h, s) for h in items[:cap]) + "</table></div>"


def build(mdd, date, emo_level=None, emo_flags=None):
    d = load(mdd)
    hits = d.get("hits", [])
    watch = d.get("watch", [])
    pool_n = d.get("pool_n", 0)
    days = d.get("pool_days", [])
    miss = d.get("pool_missing", [])
    s = _st()
    r3 = (s.get("deep") or {}).get("r3") or {}
    e3 = (s.get("deep_ex002578") or {}).get("r3") or {}
    s3 = (s.get("shallow") or {}).get("r3") or {}

    # 情绪门禁：退潮/冰点日，⑥右侧接力信号整体降级为观察
    emo_banner = ""
    if emo_level in ("退潮", "冰点"):
        emo_banner = ("<div class='warn' style='margin:8px 0'><b>⚠️ 当前情绪%s：%s。</b>"
                       "⑥反包属右侧接力信号，今日名单仅作观察、不进可买；待涨停确认当日再评估，"
                       "洗盘观察档不提前埋伏。</div>") % (
            emo_level, "、".join(emo_flags or []))
    elif emo_level == "高潮":
        emo_banner = ("<div class='meta'>情绪高潮期，反包次日易分歧分化，即便命中也需看开盘量能与封单，不追一字。</div>")

    wait_core = [h for h in watch if h["status"] == "WAITING" and h.get("tier") == "核心档"]
    wait_obs = [h for h in watch if h["status"] == "WAITING" and h.get("tier") != "核心档"]
    wash_core = sorted([h for h in watch if h["status"] == "WASH" and h.get("tier") == "核心档"],
                       key=lambda h: h["zt_day"], reverse=True)
    wash_obs = [h for h in watch if h["status"] == "WASH" and h.get("tier") != "核心档"]

    body = ""
    if hits:
        body += "<h3>今日反包（形态成立，次日开盘跟踪；一字开盘放弃）</h3>" + _table(hits, 20, s)
    elif pool_n:
        body += ("<div class='concl' style='background:#f3f7fd;border-left-color:#90a4ae'>今日池内 "
                 + str(pool_n) + " 只近 9 日涨停股中，<b>没有票在今天完成涨停反包</b>；"
                 "真正要盯的是下面的“已破位·待反包”名单。</div>")
    body += ("<h3>已破位·待反包（缩量跌破首板新低，反包窗口未用完）</h3>"
             + (_table(wait_core, 20, s) if wait_core else "<div class='meta'>今日无核心档待反包票。</div>"))
    if wait_obs:
        body += ("<div class='meta'>另有 " + str(len(wait_obs)) + " 只浅跌档（回撤不足 30"
                 + PCT + "）也已破位，属观察档、不入选："
                 + "、".join(h["name"] + "(" + h["code"] + ")" for h in wait_obs[:10])
                 + (" 等" if len(wait_obs) > 10 else "") + "。</div>")
    body += ("<h3>洗盘观察（首板后 T+2~T+6 窗口内，尚未缩量破位）</h3>"
             + (_table(wash_core, 15, s) if wash_core else "<div class='meta'>今日无核心档洗盘观察票。</div>"))
    if wash_obs:
        body += "<div class='meta'>浅跌档洗盘中 " + str(len(wash_obs)) + " 只（不列示，仅计数）。</div>"

    html = (
        emo_banner +
        "<div class='meta'><b>定型口径（2026-11-15 回测后确定，reversal_screen.py 为唯一执行标准）：</b>"
        "①首板＝收盘封涨停、前 20 日无涨停、首板量比 1~5 倍；②洗盘＝T+2~T+6 内某日量 ≤0.8 倍首板量、"
        "最低价跌破首板最低价、当天不是涨停；③反包＝洗盘后 1~2 个交易日内涨停，且该窗口内不能已被前一日涨停占用（连板不算新信号）；"
        "④前置＝首板日收盘距 250 日最高 ≤ −30" + PCT + "；⑤次日开盘买，一字开盘放弃。"
        "<b>选股池＝近 9 个交易日涨停过的全部个股</b>（首板 → 最晚 T+6 洗盘 → 再 2 日反包，跨 9 个交易日），"
        "不再只看当天涨停，所以破位后还没反包的票会提前进入观察。</div>"
        "<div class='kpi'>"
        "<div class='kbox'><div class='v'>" + str(pool_n) + "</div><div class='l'>近9日涨停池</div></div>"
        "<div class='kbox'><div class='v'>" + str(len(hits)) + "</div><div class='l'>今日反包(可买)</div></div>"
        "<div class='kbox'><div class='v'>" + str(len(wait_core)) + "</div><div class='l'>核心档待反包</div></div>"
        "<div class='kbox'><div class='v'>" + str(len(wash_core)) + "</div><div class='l'>核心档洗盘观察</div></div>"
        "<div class='kbox'><div class='v'>" + _p(r3.get("win"), PCT) + "</div><div class='l'>深跌档T+3 n=" + str(r3.get("n", 0)) + "</div></div>"
        "</div>" + body +
        "<div class='meta'><b>近一年回测（严格同口径，2025-12~2026-11，全市场主板非 ST 3052 只）：</b>"
        "深跌档 T+3 " + _p(r3.get("win"), PCT) + "/" + _p(r3.get("avg"), PCT) + "（n=" + str(r3.get("n", 0))
        + "）、剔除 002578 后 " + _p(e3.get("win"), PCT) + "/" + _p(e3.get("avg"), PCT)
        + "；浅跌档 T+3 仅 " + _p(s3.get("win"), PCT) + "/" + _p(s3.get("avg"), PCT) + "（n=" + str(s3.get("n", 0))
        + "），负期望故只取深跌档。池覆盖交易日：" + ("、".join(days) if days else "—")
        + (("；缺 " + "、".join(miss) + " 的涨停池文件（该几日涨停票未纳入池）") if miss else "") + "。</div>"
        "<div class='meta'>与⑤首板回踩的区别：⑤ 要求涨停后在首板高低区间内强势整理、不破前低；"
        "⑥ 要求先破首板新低洗出浮筹再涨停反包，方向相反，止损口径不能混用。"
        "⑥ 全年仅 21 次、低频高赔率，小样本使胜率对个别票敏感，需配单票仓位上限。</div>"
    )
    return html


def write_sheet(wb, mdd, style_head, widths, Alignment):
    d = load(mdd)
    rows = d.get("hits", []) + d.get("watch", [])
    s = _st()
    ws = wb.create_sheet("⑥深跌反包")
    style_head(ws, ["状态", "档位", "名称", "代码", "机构票", "机构持股" + PCT, "机构家数",
                    "首板日", "首板收盘", "首板最低", "首板量比",
                    "洗盘日", "洗盘缩量", "洗盘跌幅" + PCT, "反包日", "距250日高" + PCT, "收盘",
                    "T+1胜率" + PCT, "T+3胜率" + PCT, "T+5胜率" + PCT, "说明"])
    ri = 2
    for h in rows:
        grp = s.get("shallow") if h.get("tier") != "核心档" else s.get("deep")
        grp = grp or {}
        i3 = inst_hold.xlsx_fields(h["code"])
        vals = [ST_LABEL.get(h["status"], h["status"]), h.get("tier", ""), h["name"], h["code"],
                i3[0], i3[1], i3[2],
                h["zt_day"], h.get("zt_close"), h.get("zt_low"), h.get("zt_vr"),
                h.get("wash_day") or "—", h.get("wash_vr"), h.get("wash_chg"),
                h.get("sig_day") or "—", h.get("pos250"), h.get("close"),
                (grp.get("r1") or {}).get("win"), (grp.get("r3") or {}).get("win"),
                (grp.get("r5") or {}).get("win"), h.get("note", "")]
        for c, v in enumerate(vals, 1):
            ws.cell(ri, c, v).alignment = Alignment(horizontal="left" if c in (3, 21) else "center")
        ri += 1
    if ri == 2:
        ws.cell(2, 1, "近9日涨停池内无⑥相关票").alignment = Alignment(horizontal="left")
    widths(ws, [14, 8, 12, 10, 8, 10, 9, 11, 10, 10, 9, 11, 9, 9, 11, 11, 9, 10, 10, 10, 26])
    ws.freeze_panes = "C2"
