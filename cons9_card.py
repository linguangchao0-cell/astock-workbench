# -*- coding: utf-8 -*-
"""任务⑨ 首板洗盘·首次触发 卡片（HTML + xlsx）。

票池仅沪深主板（剔除 ST/退市、北交所、创业板、科创板）。无偏滚动回测（同一批
n=213 有完整 T+5 数据的信号）：T+1 胜率 41.8%/均值 -0.41%；T+3 36.2%/-0.92%；
T+5 29.1%/-1.83%。各窗口均为负期望，定位为观察信号、不作可交易主信号、不纳入埋伏。
"""
import json
import os
import inst_hold

PCT = chr(37)
HERE = os.path.dirname(os.path.abspath(__file__))


def _load(mdd):
    f = os.path.join(HERE, "cons9_%s.json" % mdd)
    if not os.path.exists(f):
        return None
    return json.load(open(f, encoding="utf-8"))


def _stats():
    f = os.path.join(HERE, "_cons9_result.json")
    if not os.path.exists(f):
        return {}
    return json.load(open(f, encoding="utf-8")).get("stats", {})


def build(mdd, date):
    d = _load(mdd)
    st = _stats()
    hits = d.get("hits", []) if d else []
    head = (
        "<div class='meta'><b>用法（consolidation9_screen.py 为唯一执行标准）：</b>"
        "①近期第一个涨停（首板），且首板前20日无涨停；②首板后洗盘震荡5-10天、期间无再涨停；"
        "③震荡区间振幅≤15%、不跌破首板最低（容差2%）；④当日量比&lt;1、小阴小阳（|涨跌|≤3%）；"
        "⑤仅首次触发输出、同票不重复。票池仅沪深主板（剔除 ST/北交所/创业板/科创板）。"
        "<b>历史各窗口均为负期望（T+1 41.8%），仅作观察信号、非趋势启动，不做买卖建议。</b></div>"
    )
    if st:
        def kv(k, l):
            x = st.get(k, {})
            return ("<div class='kbox'><div class='v'>" + str(x.get("win", "—")) + PCT
                    + "</div><div class='l'>" + l + "（n=%s）</div></div>" % x.get("n", "—"))

        head += ("<div class='kpi'>" + kv("r1", "T+1胜率") + kv("r3", "T+3胜率")
                 + kv("r5", "T+5胜率") + "</div>")
    if not hits:
        head += "<div class='meta'>今日无首板洗盘首次触发信号（洗盘已进入第9-10天的票不重复计入）。</div>"
        return head

    tbl = ("<div class='tblwrap'><table><tr><th>名称</th><th>代码</th><th>机构票</th><th>所属板</th>"
           "<th>首板日</th><th>洗盘天数</th><th>收盘</th><th>今日涨跌</th><th>当日量比</th>"
           "<th>区间振幅</th><th>T+1胜率</th><th>T+3胜率</th><th>T+5胜率</th></tr>")

    def wc(w):
        if w is None:
            return "<td class='na'>—</td>"
        return "<td class='%s'>%s</td>" % ("up" if w >= 50 else "down", str(w) + PCT)

    for h in hits:
        tbl += ("<tr><td class='tl'>" + h["name"] + "</td><td>" + h["code"]
                + inst_hold.html_td(h["code"]) + "</td><td>"
                + h.get("board", "—") + "</td><td>" + h["zt_day"] + "</td><td>"
                + str(h["gap"]) + "天</td><td>" + str(h["trade"]) + "</td><td>"
                + ("%+.2f" % h["chg"]) + PCT + "</td><td>" + str(h["vr"]) + "</td><td>"
                + str(h["range"]) + PCT + "</td>"
                + wc((st.get("r1") or {}).get("win")) + wc((st.get("r3") or {}).get("win")) + wc((st.get("r5") or {}).get("win")) + "</tr>")
    return head + tbl + "</table></div>"


def write_sheet(wb, mdd, style_head, widths, Alignment):
    d = _load(mdd)
    st = _stats()
    hits = d.get("hits", []) if d else []
    ws = wb.create_sheet("⑨首板洗盘")
    style_head(ws, ["名称", "代码", "机构票", "机构持股" + PCT, "机构家数",
                    "所属板", "首板日", "洗盘天数", "收盘", "今日涨跌" + PCT,
                    "当日量比", "区间振幅" + PCT,
                    "T+1胜率" + PCT, "T+3胜率" + PCT, "T+5胜率" + PCT])
    ri = 2
    w1 = st.get("r1", {}).get("win")
    w3 = st.get("r3", {}).get("win")
    w5 = st.get("r5", {}).get("win")
    for h in hits:
        i3 = inst_hold.xlsx_fields(h["code"])
        vals = [h["name"], h["code"], i3[0], i3[1], i3[2],
                h.get("board"), h["zt_day"], h["gap"], h["trade"],
                h["chg"], h["vr"], h["range"], w1, w3, w5]
        for c, v in enumerate(vals, 1):
            ws.cell(ri, c, v).alignment = Alignment(horizontal="left" if c == 1 else "center")
        ri += 1
    if ri == 2:
        ws.cell(2, 1, "今日无首板洗盘首次触发信号").alignment = Alignment(horizontal="left")
    widths(ws, [12, 10, 8, 10, 9, 9, 11, 9, 9, 10, 9, 10, 10, 10, 10])
    ws.freeze_panes = "B2"
