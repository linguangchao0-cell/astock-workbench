# -*- coding: utf-8 -*-
"""任务⑦ 平台蓄势·放量回踩 的卡片与 xlsx sheet（被 gen_daily_all.py 调用）。

定位（2026-11-18 全市场回测后确定）：左侧"回踩候选"整体负期望，不直接作为可买信号，
而是作为"蓄势观察池"；仅当候选在埋伏后 1-3 个交易日内出现涨停（右侧确认）才重点跟踪。
回测证据（plat7_stats.json，2026-09~11）：
  右侧确认组 n=16，T+3 胜率 93.8%/均值 +9.55%；无确认组 n=266，T+3 胜率 32.0%/均值 -1.67%。
"""
import json, os, glob
import inst_hold
import date_utils as DU

PCT = chr(37)
HERE = os.path.dirname(os.path.abspath(__file__))
ST_LABEL = {"CONFIRM": "已涨停确认·右侧跟踪", "WATCH": "蓄势观察中·不买", "EXPIRED": "超3日未确认·失效"}


def _limit_price(prev_close, board):
    rate = 1.2 if board in ("科创板", "创业板") else 1.1
    return round(prev_close * rate + 1e-8, 2)


def _stats():
    f = os.path.join(HERE, "plat7_stats.json")
    return json.load(open(f)) if os.path.exists(f) else {}


def _load_candidates(mdd, ref_date=None):
    tgt = DU.resolve_mmdd(mdd, ref_date=ref_date)
    dated = DU.list_dated_jsons("platform_pb", max_date=tgt, directory=HERE)[-5:]
    out, seen = [], set()
    for d_str, _mm, f in dated:
        d = json.load(open(f, encoding="utf-8"))
        ambush = d.get("today") or d_str
        for h in d.get("hits", []):
            key = (h["symbol"], h.get("burst_day"))
            if key in seen:
                continue
            seen.add(key)
            x = dict(h)
            x["ambush_day"] = ambush
            out.append(x)
    return out


def _state_of(h, today):
    import platform_pullback_screen as P
    kl = P.get_kline(h["symbol"], 90)
    if not kl:
        return None
    days = [x["day"] for x in kl]
    closes = [float(x["close"]) for x in kl]
    highs = [float(x["high"]) for x in kl]
    if h["ambush_day"] not in days:
        return None
    # 盘中当日日K未就绪时，自动回退到最新一根K线
    tnow = days.index(today) if today in days else len(days) - 1
    t0 = days.index(h["ambush_day"])
    gap = tnow - t0
    confirm_day = None
    for u in range(t0 + 1, min(t0 + 3, tnow) + 1):
        if highs[u] >= _limit_price(closes[u - 1], h.get("board", "主板")) - 1e-9:
            confirm_day = days[u]
            break
    if confirm_day:
        st = "CONFIRM"
    elif gap <= 3:
        st = "WATCH"
    else:
        st = "EXPIRED"
    return {"st": st, "close": closes[tnow], "confirm_day": confirm_day, "gap": gap}


def _p(v, unit=""):
    return "—" if v is None else (str(v) + unit)


def _wc(w):
    return ("<td class='up'>" + _p(w, PCT) + "</td>") if (w is not None and w >= 50) else (
        "<td class='down'>" + _p(w, PCT) + "</td>")


def _row(h, st, c_yes, c_no):
    note = ("确认日 " + st["confirm_day"]) if st["st"] == "CONFIRM" else (
        "埋伏第%d日" % st["gap"] if st["st"] == "WATCH" else "未确认移出")
    # 已确认用确认组胜率，观察/失效用无确认组胜率
    grp = c_yes if st["st"] == "CONFIRM" else c_no
    return ("<tr><td class='tl'>" + ST_LABEL[st["st"]] + "</td><td>" + h["name"]
            + "</td><td>" + h["code"] + inst_hold.html_td(h["code"])
            + "</td><td>" + h.get("board", "—")
            + "</td><td>" + h.get("kind", "—") + "</td><td>" + str(h["ambush_day"])
            + "</td><td>" + str(h.get("burst_day")) + "</td><td>" + _p(st.get("close"))
            + "</td>" + _wc((grp.get("T1") or {}).get("win"))
            + _wc((grp.get("T3") or {}).get("win"))
            + _wc((grp.get("T5") or {}).get("win"))
            + "<td class='tl'>" + note + "</td></tr>")


def _table(items, states, cap, c_yes, c_no):
    rows = [(h, states[h["symbol"]]) for h in items if states.get(h["symbol"])]
    if not rows:
        return ""
    head = ("<div class='tblwrap'><table><tr><th>状态</th><th>名称</th><th>代码</th><th>机构票</th><th>所属板</th>"
            "<th>形态</th><th>埋伏日</th><th>放量日</th><th>收盘</th>"
            "<th>T+1胜率</th><th>T+3胜率</th><th>T+5胜率</th><th>说明</th></tr>")
    return head + "".join(_row(h, s, c_yes, c_no) for h, s in rows[:cap]) + "</table></div>"


def build(mdd, date, emo_level=None, emo_flags=None):
    cands = _load_candidates(mdd, ref_date=date)
    states = {}
    for h in cands:
        r = _state_of(h, date)
        if r:
            states[h["symbol"]] = r
    confirmed = [h for h in cands if states.get(h["symbol"], {}).get("st") == "CONFIRM"]
    watching = [h for h in cands if states.get(h["symbol"], {}).get("st") == "WATCH"]
    expired = [h for h in cands if states.get(h["symbol"], {}).get("st") == "EXPIRED"]

    s = _stats()
    cf = s.get("confirm", {})
    c_yes = cf.get("右侧确认涨停", {})
    c_no = cf.get("无确认", {})

    def cell(c):
        t3 = c.get("T3", {})
        return ("n=%s " % t3.get("n", 0)) + _p(t3.get("win"), PCT) + "/" + _p(t3.get("avg"), PCT)

    body = ""
    if confirmed:
        body += "<h3>今日/近期已涨停确认（右侧信号，确认后跟踪；封板买不到则看次日，不追一字）</h3>"
        body += _table(confirmed, states, 20, c_yes, c_no)
    if watching:
        body += "<h3>蓄势观察池（左侧候选，仅观察不买入，等 1-3 日涨停确认）</h3>"
        body += _table(watching, states, 30, c_yes, c_no)
    if expired:
        body += ("<div class='meta'>超 3 日未确认、失效移出 " + str(len(expired)) + " 只："
                 + "、".join(h["name"] for h in expired[:10]) + "。</div>")
    if not cands:
        body += "<div class='meta'>近 5 日无平台蓄势候选。</div>"

    return (
        "<div class='meta'><b>用法（回测后确定，platform_pullback_screen.py 为唯一执行标准）：</b>"
        "①近 60 日平台振幅≤25" + PCT + "、均线粘合≤4" + PCT
        + "；②近 5 日放量（长阳型：量比≥3 且涨≥6" + PCT
        + "；阶梯型：连续 3 日量比≥1.8 且累计涨≥5" + PCT
        + "）；③当日缩量回踩（量&lt;放量峰值×0.8、不破平台下沿）。"
        + "<b>左侧候选不直接买，只在埋伏后 1-3 日涨停确认后右侧跟踪。</b></div>"
        + "<div class='kpi'>"
        + "<div class='kbox'><div class='v'>" + str(len(confirmed)) + "</div><div class='l'>已确认</div></div>"
        + "<div class='kbox'><div class='v'>" + str(len(watching)) + "</div><div class='l'>观察中</div></div>"
        + "<div class='kbox'><div class='v'>" + str(len(expired)) + "</div><div class='l'>已失效</div></div>"
        + "<div class='kbox'><div class='v'>" + cell(c_yes) + "</div><div class='l'>确认组T3胜率/均值</div></div>"
        + "<div class='kbox'><div class='v'>" + cell(c_no) + "</div><div class='l'>无确认组T3</div></div>"
        + "</div>" + body
        + "<div class='meta'><b>全市场回测（2026-09~11，剔除 ST/退市/北交所）：</b>"
        + "右侧确认组 " + cell(c_yes) + "；无确认组 " + cell(c_no) + "。分化极大，说明"
        + "“蓄势”本身不产生收益，<b>涨停确认才是分水岭</b>。确认组样本仅 16 个，胜率受小样本影响，"
        + "不代表确认后必涨；实盘确认当日若一字/秒板难成交，需看次日量能，严格不追高。</div>"
    )


def write_sheet(wb, mdd, style_head, widths, Alignment):
    today = DU.resolve_mmdd(mdd)
    cands = _load_candidates(mdd, ref_date=today)
    states = {}
    for h in cands:
        r = _state_of(h, today)
        if r:
            states[h["symbol"]] = r
    s = _stats()
    cf = s.get("confirm", {})
    c_yes = cf.get("右侧确认涨停", {})
    c_no = cf.get("无确认", {})
    ws = wb.create_sheet("⑦平台回踩")
    style_head(ws, ["状态", "名称", "代码", "机构票", "机构持股" + PCT, "机构家数",
                    "所属板", "形态", "埋伏日", "放量日",
                    "粘合度" + PCT, "平台振幅" + PCT, "收盘",
                    "T+1胜率" + PCT, "T+3胜率" + PCT, "T+5胜率" + PCT,
                    "确认日", "说明"])
    ri = 2
    order = {"CONFIRM": 0, "WATCH": 1, "EXPIRED": 2}
    rows = [(h, states[h["symbol"]]) for h in cands if h["symbol"] in states]
    rows.sort(key=lambda p: order.get(p[1]["st"], 9))
    for h, st in rows:
        note = ("确认日 " + st["confirm_day"]) if st["st"] == "CONFIRM" else (
            "埋伏第%d日" % st["gap"] if st["st"] == "WATCH" else "失效移出")
        grp = c_yes if st["st"] == "CONFIRM" else c_no
        i3 = inst_hold.xlsx_fields(h["code"])
        vals = [ST_LABEL[st["st"]], h["name"], h["code"], i3[0], i3[1], i3[2],
                h.get("board"), h.get("kind"),
                h["ambush_day"], h.get("burst_day"), h.get("glue"), h.get("rng60"),
                st.get("close"), (grp.get("T1") or {}).get("win"),
                (grp.get("T3") or {}).get("win"), (grp.get("T5") or {}).get("win"),
                st.get("confirm_day") or "—", note]
        for c, v in enumerate(vals, 1):
            ws.cell(ri, c, v).alignment = Alignment(horizontal="left" if c in (2, 18) else "center")
        ri += 1
    if ri == 2:
        ws.cell(2, 1, "近5日无平台蓄势候选").alignment = Alignment(horizontal="left")
    widths(ws, [18, 12, 10, 8, 10, 9, 9, 9, 11, 11, 9, 10, 9, 10, 10, 10, 11, 14])
    ws.freeze_panes = "B2"
