# -*- coding: utf-8 -*-
"""任务③ 敏感性放宽档观察池的卡片与 xlsx sheet（被 gen_daily_all.py 调用）。

任务③正式 CV 门槛为 0.70；本模块单独列出 CV 在 (0.70, 0.90]、未进入正式 hits 的票
（如沈阳机床 2026-11-05 CV0.85）。这些票不是正式选票，仅作人工盯盘，
不参与任何正式胜率统计；同时用本地涨停数据标注其观察日之后是否出现涨停。
"""
import json
import os
import glob
import re
import inst_hold
import date_utils as DU

PCT = chr(37)
HERE = os.path.dirname(os.path.abspath(__file__))
_PAT = re.compile(r'(.+?)\(([a-z]{2}\d{6}),CV([\d.]+)\)')


def _board_of(sym):
    code = sym[2:]
    if sym.startswith('bj'):
        return '北交所'
    if code.startswith('688'):
        return '科创板'
    if code[:3] in ('300', '301', '302'):
        return '创业板'
    if code.startswith('60'):
        return '沪主板'
    return '深主板'


def _load_pool(mdd, ref_date=None):
    tgt = DU.resolve_mmdd(mdd, ref_date=ref_date)
    out = []
    for d_str, _mm, f in DU.list_dated_jsons('wave_descent', max_date=tgt, directory=HERE):
        d = json.load(open(f, encoding='utf-8'))
        date = d.get('date') or d_str
        hit_syms = {h['symbol'] for h in d.get('hits', [])}
        seen = {}
        for th, info in d.get('sensitivity', {}).items():
            for n in info.get('names', []):
                mm = _PAT.match(n)
                if not mm:
                    continue
                name, sym, cv = mm.group(1), mm.group(2), float(mm.group(3))
                if cv > 0.70 and sym not in hit_syms and sym not in seen:
                    seen[sym] = {'date': date, 'name': name, 'sym': sym, 'code': sym[2:],
                                 'cv': cv, 'th': str(th), 'board': _board_of(sym)}
        out.extend(seen.values())
    return out


def _later_zt(mdd, ref_date=None):
    tgt = DU.resolve_mmdd(mdd, ref_date=ref_date)
    zt = {}
    for d_str, _mm, f in DU.list_dated_jsons('daily_limitup', max_date=tgt, directory=HERE):
        d = json.load(open(f, encoding='utf-8'))
        date = DU.normalize_date_str(d.get('date')) or d_str
        for h in d.get('hits', []):
            zt.setdefault(h['code'], []).append(date)
    return zt


def _enrich(pool, mdd):
    zt = _later_zt(mdd)
    for x in pool:
        later = [d for d in zt.get(x['code'], []) if d > x['date']]
        x['zt_after'] = later[0] if later else ''
    return pool


def build(mdd, date, emo_level=None, emo_flags=None):
    pool = _enrich(_load_pool(mdd), mdd)
    n_zt = sum(1 for x in pool if x['zt_after'])
    head = ("<div class='meta'><b>口径：</b>任务③正式 CV 门槛 0.70，本表只列 CV 在 0.70~0.90 之间、"
            "未进正式选票的票，属于<b>放宽观察池，不参与正式胜率、不产生买卖信号</b>，仅用来人工盯"
            "“差一点达标”的标的；“后续涨停”取自本地每日涨停池（观察日之后首次涨停日）。</div>")
    kpi = ("<div class='kpi'><div class='kbox'><div class='v'>" + str(len(pool))
           + "</div><div class='l'>观察池合计</div></div>"
           + "<div class='kbox'><div class='v'>" + str(n_zt)
           + "</div><div class='l'>观察日后涨停</div></div>"
           + "<div class='kbox'><div class='v'>0.70~0.90</div><div class='l'>CV区间</div></div></div>")
    if not pool:
        return head + "<div class='meta'>暂无放宽档观察票。</div>"
    rows = []
    for x in sorted(pool, key=lambda r: (r['date'], -r['cv'])):
        ztcell = ("<span class='up'>" + x['zt_after'][5:] + "</span>") if x['zt_after'] else "<span class='na'>无</span>"
        rows.append(
            "<tr><td>" + x['date'][5:] + "</td><td class='tl'>" + x['name'] + "</td><td>"
            + x['code'] + inst_hold.html_td(x['code'])
            + "</td><td>" + x['board'] + "</td><td>" + ('%.2f' % x['cv'])
            + "</td><td>门槛" + x['th'] + "</td><td>" + ztcell + "</td></tr>")
    table = ("<div class='tblwrap'><table><tr><th>观察日</th><th>名称</th><th>代码</th><th>机构票</th><th>所属板</th>"
             "<th>CV</th><th>纳入门槛</th><th>后续涨停</th></tr>" + ''.join(rows) + "</table></div>")
    return head + kpi + table + ("<div class='meta'>观察池共 " + str(len(pool))
                                 + " 只，其中 " + str(n_zt) + " 只在观察日后涨停；涨停不等于该形态有效，"
                                 "样本仅供人工复盘，不并入正式胜率。</div>")


def write_sheet(wb, mdd, style_head, widths, Alignment):
    pool = _enrich(_load_pool(mdd), mdd)
    ws = wb.create_sheet('③放宽观察池')
    style_head(ws, ['观察日', '名称', '代码', '机构票', '机构持股' + PCT, '机构家数',
                    '所属板', 'CV', '纳入门槛', '观察日后首次涨停'])
    ri = 2
    for x in sorted(pool, key=lambda r: (r['date'], -r['cv'])):
        i3 = inst_hold.xlsx_fields(x['code'])
        vals = [x['date'], x['name'], x['code'], i3[0], i3[1], i3[2],
                x['board'], round(x['cv'], 2),
                '门槛' + x['th'], x['zt_after'] or '无']
        for c, v in enumerate(vals, 1):
            cell = ws.cell(ri, c, v)
            cell.alignment = Alignment(horizontal='left' if c == 2 else 'center')
            if c == 10 and x['zt_after']:
                cell.font = __import__('openpyxl').styles.Font(color='C00000', bold=True)
        ri += 1
    if ri == 2:
        ws.cell(2, 1, '暂无放宽档观察票')
    widths(ws, [11, 12, 10, 8, 10, 9, 9, 8, 10, 16])
    ws.freeze_panes = 'A2'
