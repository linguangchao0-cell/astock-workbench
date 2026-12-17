# -*- coding: utf-8 -*-
"""任务⑧ 地量→放量确认 的卡片与 xlsx sheet（被 gen_daily_all.py 调用）。

定位：在放量当天确认"昨日地量+今日放量"，偏右侧、隔日超短信号。
票池仅沪深主板（剔除 ST/退市、北交所、创业板、科创板），并要求近 9 个交易日内有涨停。
无偏滚动回测（近9涨停∩主板，同一批 n=31 有完整 T+5 数据的信号）：
  T+1 胜率 48.4%/均值 +0.14%；T+3 41.9%/-1.40%；T+5 38.7%/-2.85%。
隔日优势温和、接近随机，持有越久越弱，需快进快出；样本有限，不构成买卖建议。
"""
import json
import os
import inst_hold

PCT = chr(37)
HERE = os.path.dirname(os.path.abspath(__file__))


def _load(mdd):
    f = os.path.join(HERE, 'dormant_%s.json' % mdd)
    if not os.path.exists(f):
        return None
    return json.load(open(f))


def _bt_stats():
    f = os.path.join(HERE, '_burst_confirm_result.json')
    if not os.path.exists(f):
        return None
    sigs = json.load(open(f))
    if not sigs:
        return None

    def line(key):
        vals = [s[key] for s in sigs]
        win = sum(1 for v in vals if v > 0)
        return 'n=%d 胜率 %.1f%s 均值 %+.2f%s' % (
            len(vals), win / len(vals) * 100, PCT, sum(vals) / len(vals), PCT)

    def wnum(key):
        vals = [s[key] for s in sigs]
        return round(sum(1 for v in vals if v > 0) / len(vals) * 100, 1)

    return {'r1': line('r1'), 'r3': line('r3'), 'r5': line('r5'), 'n': len(sigs),
            'w1': wnum('r1'), 'w3': wnum('r3'), 'w5': wnum('r5')}


def build(mdd, date):
    d = _load(mdd)
    bt = _bt_stats()
    hits = d.get('hits', []) if d else []
    head = (
        "<div class='meta'><b>用法（dormant_burst_screen.py 为唯一执行标准）：</b>"
        "①昨日地量（昨日量比≤0.70、近10日最低量）；②今日量/昨日量≥2.0 明显放量且收阳；"
        "③距高点仍有回撤、不追绝对高位；④近9个交易日内有涨停（强势前置）。"
        "票池仅沪深主板（剔除 ST/北交所/创业板/科创板）。"
        "<b>放量当天确认，隔日超短、快进快出，不做买卖建议。</b></div>"
    )
    if bt:
        head += (
            "<div class='kpi'>"
            "<div class='kbox'><div class='v'>" + str(bt['n']) + "</div><div class='l'>信号样本</div></div>"
            "<div class='kbox'><div class='v'>" + bt['r1'] + "</div><div class='l'>T+1</div></div>"
            "<div class='kbox'><div class='v'>" + bt['r3'] + "</div><div class='l'>T+3</div></div>"
            "<div class='kbox'><div class='v'>" + bt['r5'] + "</div><div class='l'>T+5</div></div>"
            "</div>"
        )
    if not hits:
        head += "<div class='meta'>今日无地量→放量确认信号。</div>"
        return head

    tbl = ("<div class='tblwrap'><table><tr><th>名称</th><th>代码</th><th>机构票</th><th>所属板</th>"
           "<th>收盘</th><th>今日涨跌</th><th>昨日量比</th><th>今日放量倍数</th>"
           "<th>距高点回撤</th><th>成交额(亿)</th><th>换手</th>"
           "<th>模式T+1胜率</th><th>模式T+3胜率</th><th>模式T+5胜率</th></tr>")

    def wc(w):
        if w is None:
            return "<td class='na'>—</td>"
        return "<td class='%s'>%.1f%s</td>" % ('up' if w >= 50 else 'down', w, PCT)

    for h in hits:
        tbl += ("<tr><td class='tl'>" + h['name'] + "</td><td>" + h['code']
                + inst_hold.html_td(h['code']) + "</td><td>"
                + h.get('board', '—') + "</td><td>" + str(h['trade']) + "</td><td>"
                + ('%+.2f' % h['chg']) + PCT + "</td><td>" + str(h['vr_y'])
                + "</td><td>" + str(h['expand']) + "倍</td><td>" + str(h['drawdown'])
                + PCT + "</td><td>" + str(h['amount_yi']) + "</td><td>"
                + str(h['turn']) + PCT + "</td>"
                + wc((bt or {}).get('w1')) + wc((bt or {}).get('w3')) + wc((bt or {}).get('w5')) + "</tr>")
    return head + tbl + "</table></div>"


def write_sheet(wb, mdd, style_head, widths, Alignment):
    d = _load(mdd)
    hits = d.get('hits', []) if d else []
    bt = _bt_stats()
    ws = wb.create_sheet("⑧地量放量")
    style_head(ws, ["名称", "代码", "机构票", "机构持股" + PCT, "机构家数",
                    "所属板", "收盘", "今日涨跌" + PCT, "昨日量比",
                    "今日放量倍数", "距高点回撤" + PCT, "成交额(亿)", "换手" + PCT,
                    "模式T+1胜率" + PCT, "模式T+3胜率" + PCT, "模式T+5胜率" + PCT])
    ri = 2
    for h in hits:
        i3 = inst_hold.xlsx_fields(h['code'])
        vals = [h['name'], h['code'], i3[0], i3[1], i3[2],
                h.get('board'), h['trade'], h['chg'], h['vr_y'],
                h['expand'], h['drawdown'], h['amount_yi'], h['turn'],
                (bt or {}).get('w1'), (bt or {}).get('w3'), (bt or {}).get('w5')]
        for c, v in enumerate(vals, 1):
            ws.cell(ri, c, v).alignment = Alignment(horizontal="left" if c == 1 else "center")
        ri += 1
    if ri == 2:
        ws.cell(2, 1, "今日无地量→放量确认信号").alignment = Alignment(horizontal="left")
    widths(ws, [12, 10, 8, 10, 9, 9, 9, 10, 10, 11, 11, 10, 9, 11, 11, 11])
    ws.freeze_panes = "B2"
