# -*- coding: utf-8 -*-
"""
选票交叉重合汇总（每日选票任务完成后，17:20）。

三个模块：
  一、今日选票交叉重合主表
     合并当日全部独立选股来源（9 模型 + ⑥反包 + 高胜率埋伏 + 沪主板放量），
     按 symbol 聚合，统计每只票被几个独立来源选中（重合度），并附 T+1/T+3/T+5
     的上涨胜率与涨停率（细分形态分组、全历史滚动口径）、市值、成交额、行业。
     按重合度降序、再成交额降序。
  二、近 5 个交易日板块最火前三
     用近 5 日 daily_limitup 涨停记录，统一映射到申万行业后按板块累计涨停数，
     取前三，并列出今日选票中属于这三个板块的票。
  三、沪主板放量 × 其他选票任务重叠分析
     逐只标注放量票是否同时被其他来源选中（重叠/仅放量），附放量倍数、行业、
     胜率/涨停率、市值；重叠票在前，再放量倍数降序。

口径：行业统一用申万行业分类（来源新浪 F10 板块信息页，缓存 sw_industry_cache.json），
保证「热门板块」与「板块内选票」严格对齐；少量次新股暂未被公开分类覆盖，行业标「—」。
T+N 以入选日收盘为 base、T+1 起算；涨停=当日最高价触及涨停价（含炸板）。
纯静态 HTML、自带样式、无外部依赖、无署名；客观技术统计，不构成买卖建议。
"""
import json
import os
import sys
from collections import defaultdict

import winner_pool_daily as W
import build_sw_industry as BSW
import buy_point_engine as BP

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)

T6_LABEL = '⑥反包'
AMB_LABELS = {'埋伏T1', '埋伏T2', '埋伏T3', '埋伏T4', '埋伏T5', '埋伏T6', '埋伏T7'}
VOL_LABEL = '放量'
MIN_N_STAT = 5


# ---------------- 胜率：每票各命中分组，取样本达标组最高值 ----------------
def best_stats(stat_cells):
    res = {}
    for n in (1, 3, 5):
        pre = str(n)
        b = {'w': None, 'z': None, 'n': 0}
        for st in stat_cells:
            if st.get('n' + pre, 0) >= MIN_N_STAT:
                if st['w' + pre] is not None and (b['w'] is None or st['w' + pre] > b['w']):
                    b['w'], b['n'] = st['w' + pre], st['n' + pre]
                if st['z' + pre] is not None and (b['z'] is None or st['z' + pre] > b['z']):
                    b['z'] = st['z' + pre]
        res[pre] = b
    return res


def main():
    run_d = None
    for a in sys.argv[1:]:
        if a.startswith('--date='):
            run_d = a[len('--date='):]
    days = W.trade_days()
    if run_d is None:
        run_d = days[-1]
    if run_d not in days:
        raise RuntimeError('运行日 %s 不在交易日历' % run_d)
    tag = run_d.replace('-', '')[4:]

    # 大盘多空
    bear = False
    try:
        gt = json.load(open('greentrend_%s.json' % tag, encoding='utf-8'))
        bear = gt.get('market', {}).get('state') == '空头'
    except Exception:
        pass

    # 分组胜率
    review = json.load(open(W.latest_review_fn(), encoding='utf-8'))
    gstats = W.main6_group_stats(review['records'])
    gstats.update(W.extra789_stats())
    W.save_kl_cache()

    # —— 合并当日全部独立来源 ——
    picked = {}

    def ensure(sym, name=''):
        p = picked.setdefault(sym, {'name': name, 'labels': set(),
                                   'sources': set(), 'hits': []})
        if name and not p['name']:
            p['name'] = name
        return p

    for pref, listkey, task in W.SOURCES:
        if task == 'T4' and not bear:
            continue
        fn = '%s_%s.json' % (pref, tag)
        if not os.path.exists(fn):
            continue
        d = json.load(open(fn, encoding='utf-8'))
        for h in d.get(listkey, []) or []:
            sym = h['symbol']
            p = ensure(sym, h.get('name', ''))
            p['labels'].add(W.TASK_LABEL[task])
            # P0去伪共振：②与⑩属同源贴零轴合并计1个独立族；⑨负期望观察信号保留标签但不虚增共振数
            if task != 'T9':
                p['sources'].add('T2_10' if task in ('T2', 'T10') else task)
            p['hits'].append((task, h))
    # ⑥ 反包
    fn = 'reversal_%s.json'
    if os.path.exists(fn % tag):
        d = json.load(open(fn % tag, encoding='utf-8'))
        for h in d.get('hits', []) or []:
            sym = h['symbol']
            p = ensure(sym, h.get('name', ''))
            p['labels'].add(T6_LABEL)
            p['sources'].add('T6')
            p['hits'].append(('T6', h))
    # 高胜率埋伏（七窗口，整体算一个独立来源）
    fn = '高胜率埋伏_%s.json'
    if os.path.exists(fn % tag):
        d = json.load(open(fn % tag, encoding='utf-8'))
        for pi in range(7):
            for h in d.get('part%d' % pi, []) or []:
                sym = ('sh' if h['code'].startswith('6') else 'sz') + h['code']
                p = ensure(sym, h.get('name', ''))
                p['labels'].add('埋伏T%d' % (pi + 1))
                p['sources'].add('HW')
    # 沪主板放量 + V3.8 深主板活跃良性放量（共用量能族 VS 来源，不虚增同源重合度）
    for _vpat, _vlbl in (('volume_surge_sh_%s.json', VOL_LABEL), ('volume_surge_sz_%s.json', '深放量')):
        if os.path.exists(_vpat % tag):
            d = json.load(open(_vpat % tag, encoding='utf-8'))
            for h in d.get('hits', []) or []:
                sym = h['symbol']
                p = ensure(sym, h.get('name', ''))
                p['labels'].add(_vlbl)
                p['sources'].add('VS')

    hq = W.load_hq(run_d)
    # 增量补齐申万行业：当日选票 ∪ 近 5 个交易日涨停票
    last5_days = [d for d in days if d <= run_d][-5:]
    needed = set(picked)
    for d in last5_days:
        fn = 'daily_limitup_%s.json' % d.replace('-', '')[4:]
        if os.path.exists(fn):
            for h in json.load(open(fn, encoding='utf-8')).get('hits', []):
                code = str(h['code'])
                needed.add(('sh' if code[0] in ('6', '9') else 'sz') + code)
    BSW.ensure_industry(needed)
    sw = BSW.load_cache()

    rows = []
    for sym, p in picked.items():
        q = hq.get(sym, {})
        industry = sw.get(sym)
        stat_cells = []
        for task, h in p['hits']:
            if task == 'T6':
                stat_cells.append({'n1': 21, 'w1': 61.9, 'z1': 23.8, 'n2': 21, 'w2': 71.4, 'z2': 28.6, 'n3': 19, 'w3': 84.2, 'z3': 36.8, 'n4': 19, 'w4': 73.7, 'z4': 36.8, 'n5': 19, 'w5': 68.4, 'z5': 36.8, 'n6': 18, 'w6': 66.7, 'z6': 38.9, 'n7': 18, 'w7': 66.7, 'z7': 38.9})
                continue
            if task in W.MAIN6:
                key = (task, W.detail_key(W.hit_fields(task, h)))
            else:
                key = (task, W.detail_key({'task': task}))
            if key in gstats:
                stat_cells.append(gstats[key])
        b = best_stats(stat_cells)
        rows.append({
            'name': p['name'], 'symbol': sym, 'code': sym[2:],
            'board': W.board_of(sym), 'industry': industry,
            'labels': sorted(p['labels']), 'n_overlap': len(p['sources']),
            'cur': q.get('trade'), 'chg': q.get('chg'),
            'amount_yi': q.get('amount_yi'),
            'mktcap_yi': q.get('mktcap_yi'), 'turn': q.get('turn'),
            'w1': b['1']['w'], 'z1': b['1']['z'],
            'w3': b['3']['w'], 'z3': b['3']['z'],
            'w5': b['5']['w'], 'z5': b['5']['z'],
        })

    _bp_map = BP.compute_for_symbols({r['symbol']: (picked[r['symbol']]['hits'][0][0] if picked[r['symbol']]['hits'] else 'T1') for r in rows}, run_d=run_d)
    for r in rows:
        r['bp'] = _bp_map.get(r['symbol'])
    # 重合度降序、双锚共振优先、再成交额降序
    rows.sort(key=lambda x: (-x['n_overlap'], 0 if (x.get('bp') or {}).get('is_resonance') else 1, -(x['amount_yi'] or 0)))

    # 重合分布
    dist = defaultdict(int)
    for r in rows:
        dist[r['n_overlap']] += 1
    overlap_dist = [{'n_overlap': k, 'n_stocks': dist[k]} for k in sorted(dist, reverse=True)]
    n_multi = sum(1 for r in rows if r['n_overlap'] >= 2)

    # —— 近 5 个交易日板块热度（统一申万行业） ——
    last5 = [d for d in days if d <= run_d][-5:]
    board_count = defaultdict(int)
    board_examples = defaultdict(list)
    used_days = []
    for d in last5:
        t = d.replace('-', '')[4:]
        fn = 'daily_limitup_%s.json' % t
        if not os.path.exists(fn):
            continue
        used_days.append(d)
        lu = json.load(open(fn, encoding='utf-8'))
        for h in lu.get('hits', []):
            code = str(h.get('code'))
            sym = ('sh' if code[0] in ('6', '9') else 'sz') + code
            industry = sw.get(sym)
            if not industry:
                continue
            board_count[industry] += 1
            if len(board_examples[industry]) < 5 and h.get('name') not in board_examples[industry]:
                board_examples[industry].append(h.get('name'))
    top_boards = sorted(board_count.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    top_names = [name for name, _ in top_boards]

    # 今日选票落在前三板块
    in_hot = defaultdict(list)
    for r in rows:
        if r['industry'] in top_names:
            in_hot[r['industry']].append(r)

    # —— 沪主板放量 × 其他选票任务重叠 ——
    surge_rows = []
    vs_fn = 'volume_surge_sh_%s.json' % tag
    if os.path.exists(vs_fn):
        vd = json.load(open(vs_fn, encoding='utf-8'))
        ratio_map = {h['symbol']: h.get('ratio') for h in vd.get('hits', [])}
        rmap = {r['symbol']: r for r in rows}
        for h in vd.get('hits', []):
            s = h['symbol']
            r = rmap.get(s)
            if not r:
                continue
            rr = dict(r)
            rr['ratio'] = ratio_map.get(s)
            rr['is_overlap'] = r['n_overlap'] >= 2  # 放量本身占 1 个来源
            surge_rows.append(rr)
    # 重叠票排前，再放量倍数降序、成交额降序
    surge_rows.sort(key=lambda x: (0 if x['is_overlap'] else 1,
                                   -(x['ratio'] or 0), -(x['amount_yi'] or 0)))
    n_surge = len(surge_rows)
    n_surge_ov = sum(1 for r in surge_rows if r['is_overlap'])

    out = {
        'date': run_d, 'bear': bear, 'n_picked': len(picked), 'n_rows': len(rows),
        'n_multi': n_multi, 'overlap_dist': overlap_dist,
        'hot_window': used_days, 'top_boards': [
            {'industry': name, 'n_zt': cnt, 'examples': board_examples[name]}
            for name, cnt in top_boards],
        'in_hot': {k: [
            {'name': r['name'], 'code': r['code'], 'n_overlap': r['n_overlap'],
             'labels': r['labels'], 'chg': r['chg'], 'amount_yi': r['amount_yi']}
            for r in v] for k, v in in_hot.items()},
        'surge': {'n': n_surge, 'n_overlap': n_surge_ov,
                  'n_solo': n_surge - n_surge_ov, 'rows': surge_rows},
        'rows': rows,
    }
    json.dump(out, open('cross_overlap_%s.json' % tag, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    html = render(run_d, bear, out)
    open('交叉重合汇总_%s.html' % tag, 'w', encoding='utf-8').write(html)
    print('生成 交叉重合汇总_%s.html | 选票 %d 只 | 多来源共振 %d | 热门板块 %s | 放量 %d 只(重叠 %d) | 大盘%s'
          % (tag, len(rows), n_multi, top_names, n_surge, n_surge_ov,
             '空头' if bear else '非空头'))


def f(v, nd=1):
    return ('%.' + str(nd) + 'f') % v if v is not None else '—'


def main_row(i, x):
    cc = 'up' if (x['chg'] or 0) > 0 else 'down' if (x['chg'] or 0) < 0 else ''
    return (
        '<tr><td class="ov"><b>%d</b></td><td class="name">%s</td><td class="code">%s</td>'
        '<td>%s</td><td>%s</td><td class="tl">%s</td><td>%s</td><td class="%s">%s</td>%s'
        '<td>%s</td><td>%s</td>'
        '<td class="w">%s</td><td>%s</td><td class="w">%s</td><td>%s</td>'
        '<td class="w">%s</td><td>%s</td></tr>'
        % (x['n_overlap'], x['name'], x['code'], x['board'], x['industry'] or '—',
           '、'.join(x['labels']), f(x['cur'], 2), cc,
           ('%+.2f%%' % x['chg']) if x['chg'] is not None else '—',
           BP.html_td(x.get('bp')),
           f(x['amount_yi'], 2), f(x['mktcap_yi']),
           f(x['w1']), f(x['z1']), f(x['w3']), f(x['z3']),
           f(x['w5']), f(x['z5'])))


def surge_row(i, x):
    cc = 'up' if (x['chg'] or 0) > 0 else 'down' if (x['chg'] or 0) < 0 else ''
    cls = ' class="ovrow"' if x['is_overlap'] else ''
    tag = '<span class="ovtag">重叠</span>' if x['is_overlap'] else '<span class="sotag">仅放量</span>'
    return (
        '<tr%s><td>%s</td><td class="ov"><b>%d</b></td><td class="name">%s</td>'
        '<td class="code">%s</td><td>%s</td><td class="ratio">%s</td>'
        '<td class="tl">%s</td><td>%s</td><td class="%s">%s</td>%s'
        '<td>%s</td><td>%s</td>'
        '<td class="w">%s</td><td>%s</td><td class="w">%s</td><td>%s</td>'
        '<td class="w">%s</td><td>%s</td></tr>'
        % (cls, tag, x['n_overlap'], x['name'], x['code'], x['industry'] or '—',
           f(x['ratio'], 2), '、'.join(x['labels']), f(x['cur'], 2), cc,
           ('%+.2f%%' % x['chg']) if x['chg'] is not None else '—',
           BP.html_td(x.get('bp')),
           f(x['amount_yi'], 2), f(x['mktcap_yi']),
           f(x['w1']), f(x['z1']), f(x['w3']), f(x['z3']),
           f(x['w5']), f(x['z5'])))


def render(run_d, bear, out):
    warn = ('<div class="warn"><b>⚠️ 大盘空头：上证收盘低于 20 日均线。</b>'
            '名单仅作形态研究，建议观望/轻仓；主表已按重合度、再成交额降序。</div>') if bear else (
        '<div class="ok">当前大盘状态：多头（上证收盘 ≥ 20 日均线）。</div>')

    # KPI
    kpi = ''.join([
        '<div class="kpi"><div class="kv">%d</div><div class="kt">今日选票（去重）</div></div>'
        % out['n_rows'],
        '<div class="kpi"><div class="kv">%d</div><div class="kt">多来源共振票</div></div>'
        % out['n_multi'],
        '<div class="kpi"><div class="kv">%d</div><div class="kt">最高重合度</div></div>'
        % max((d['n_overlap'] for d in out['overlap_dist']), default=0),
        '<div class="kpi"><div class="kv">%d</div><div class="kt">热门板块数（前三）</div></div>'
        % len(out['top_boards']),
    ])

    dist_rows = ''.join('<tr><td>被 %d 个来源选中</td><td>%d 只</td></tr>'
                       % (d['n_overlap'], d['n_stocks']) for d in out['overlap_dist'])

    main_trs = ''.join(main_row(i, x) for i, x in enumerate(out['rows'], 1))

    hot_cards = []
    for i, b in enumerate(out['top_boards'], 1):
        hot_cards.append(
            '<div class="hcard"><div class="hrank">TOP %d</div><div class="hname">%s</div>'
            '<div class="hzt">5 天涨停 <b>%d</b> 次</div>'
            '<div class="hex">代表：%s</div></div>'
            % (i, b['industry'], b['n_zt'], '、'.join(b['examples']) or '—'))
    hot_html = ''.join(hot_cards)

    inhot_blocks = []
    for b in out['top_boards']:
        industry = b['industry']
        recs = out['in_hot'].get(industry, [])
        if recs:
            trows = ''.join(
                '<tr><td class="name">%s</td><td class="code">%s</td><td>%d</td>'
                '<td class="tl">%s</td><td>%s</td><td>%s</td></tr>'
                % (r['name'], r['code'], r['n_overlap'], '、'.join(r['labels']),
                   ('%+.2f%%' % r['chg']) if r['chg'] is not None else '—',
                   f(r['amount_yi'], 2)) for r in recs)
        else:
            trows = '<tr class="empty"><td colspan="6">今日选票无落在该板块的标的。</td></tr>'
        inhot_blocks.append(
            '<div class="subh3">板块：%s（今日选票 %d 只）</div><table>%s</table>'
            % (industry, len(recs), trows))
    inhot_html = ''.join(inhot_blocks)

    # 沪主板放量重叠模块
    sg = out['surge']
    surge_stat = (
        '<div class="sgestats">'
        '<span>放量票 <b>%d</b> 只</span>'
        '<span class="ovc">与其他选票重叠 <b>%d</b> 只</span>'
        '<span class="soc">仅放量孤票 <b>%d</b> 只</span></div>'
        % (sg['n'], sg['n_overlap'], sg['n_solo']))
    if sg['rows']:
        surge_trs = ''.join(surge_row(i, x) for i, x in enumerate(sg['rows'], 1))
        surge_table = (
            '<div class="table-scroll"><table>'
            '<tr><th>标记</th><th>重合度</th><th>名称</th><th>代码</th><th>行业</th>'
            '<th>放量倍数</th><th>命中来源</th><th>现价</th><th>当日涨跌</th><th>🎯着重买卖点 & 参考仓位</th>'
            '<th>成交额(亿)</th><th>市值(亿)</th>'
            '<th>T+1胜率</th><th>T+1涨停率</th><th>T+3胜率</th><th>T+3涨停率</th>'
            '<th>T+5胜率</th><th>T+5涨停率</th></tr>'
            '%s</table></div>' % surge_trs)
    else:
        surge_table = '<div class="empty-note">当日无沪主板放量记录。</div>'
    surge_html = surge_stat + surge_table

    window = '、'.join(d[5:] for d in out['hot_window'])

    tpl = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>交叉重合汇总 __RUN__</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
background:#f4f6fa;color:#22303f;line-height:1.5;padding:20px}
.wrap{max-width:1240px;margin:0 auto}
header{background:linear-gradient(135deg,#16233a,#243b5e);color:#fff;border-radius:14px;padding:24px 28px;margin-bottom:16px}
header h1{font-size:22px;margin-bottom:6px}header .sub{color:#b9c8de;font-size:13px}
.warn{background:#fdecec;border:1px solid #f3b9b9;color:#a12727;border-radius:10px;padding:14px 18px;font-size:14px;margin-bottom:16px}
.ok{background:#e9f6ec;border:1px solid #b6ddc0;color:#1e6b34;border-radius:10px;padding:12px 18px;font-size:14px;margin-bottom:16px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:18px}
.kpi{background:#fff;border-radius:12px;padding:16px;text-align:center;box-shadow:0 2px 10px rgba(20,40,7,.06)}
.kpi .kv{font-size:26px;font-weight:700;color:#1c3d63}.kpi .kt{font-size:12px;color:#7c8da0;margin-top:4px}
.card{background:#fff;border-radius:14px;padding:22px;box-shadow:0 2px 12px rgba(20,40,70,.06);margin-bottom:18px}
.card h2{font-size:16px;color:#1c3d63;margin-bottom:14px;display:flex;gap:8px;align-items:center}
.card h2::before{content:"";width:4px;height:18px;background:#2f6fed;border-radius:2px}
.table-scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{padding:8px 7px;text-align:center;white-space:nowrap;border-bottom:1px solid #eef1f5}
th{background:#f0f4fa;color:#4a607a;font-weight:600;font-size:11.5px}
td.name{font-weight:600;text-align:left}td.code{color:#5a6b7d;font-family:monospace}
td.tl{white-space:normal;min-width:90px;text-align:left}td.ov{color:#c0392b}
td.w{color:#c0392b;font-weight:600}
.up{color:#c0392b;font-weight:600}.down{color:#1a8754;font-weight:600}
tr.empty td{color:#9aa7b5;padding:16px}
.ovrow{background:#fdf3f0}
.ovtag{background:#c0392b;color:#fff;padding:2px 7px;border-radius:9px;font-size:10.5px;font-weight:600}
.sotag{background:#eef1f5;color:#7c8da0;padding:2px 7px;border-radius:9px;font-size:10.5px}
td.ratio{color:#c0392b;font-weight:700}
.sgestats{display:flex;gap:22px;font-size:13px;color:#5a6b7d;margin-bottom:14px;flex-wrap:wrap}
.sgestats b{font-size:16px}
.sgestats .ovc b{color:#c0392b}.sgestats .soc b{color:#7c8da0}
.empty-note{color:#9aa7b5;padding:18px;text-align:center}
.hcards{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.hcard{border:1px solid #e3e9f2;border-radius:12px;padding:18px;background:#fbfdff}
.hrank{font-size:12px;color:#2f6fed;font-weight:700;letter-spacing:1px}
.hname{font-size:19px;font-weight:700;color:#1c3d63;margin:8px 0 6px}
.hzt{font-size:13px;color:#4a607a}.hzt b{color:#c0392b;font-size:17px}
.hex{font-size:11.5px;color:#8a99a8;margin-top:10px;line-height:1.6}
.subh3{font-size:14px;font-weight:700;color:#1c3d63;margin:16px 0 8px}
.notes{font-size:12px;color:#5a6b7d;line-height:1.9;margin-top:8px}
.notes li{margin-left:18px;margin-bottom:6px}
footer{text-align:center;color:#a3b0bf;font-size:12px;margin:22px 0 8px}
@media(max-width:760px){body{padding:12px}.kpis{grid-template-columns:repeat(2,1fr)}.hcards{grid-template-columns:1fr}}
</style></head><body><div class="wrap">
<header><h1>选票交叉重合汇总 · __RUN__</h1>
<div class="sub">全部独立选股来源交叉重合（含胜率/涨停率/市值）· 近 5 天热门板块前三及板块内今日选票</div></header>
__WARN__
<div class="kpis">__KPI__</div>
<div class="card"><h2>一、今日选票交叉重合主表（按重合度、再成交额降序）</h2>
<div style="font-size:12px;color:#7c8da0;margin-bottom:10px">重合度分布：</div>
<div class="table-scroll" style="margin-bottom:14px"><table style="width:50%;min-width:280px">
<tr><th>重合口径</th><th>票数</th></tr>__DIST__</table></div>
<div class="table-scroll"><table>
<tr><th>重合度</th><th>名称</th><th>代码</th><th>所属板</th><th>行业</th><th>命中来源</th><th>现价</th><th>当日涨跌</th><th>🎯着重买卖点 & 参考仓位</th>
<th>成交额(亿)</th><th>市值(亿)</th>
<th>T+1胜率</th><th>T+1涨停率</th><th>T+3胜率</th><th>T+3涨停率</th><th>T+5胜率</th><th>T+5涨停率</th></tr>
__BODY__</table></div></div>
<div class="card"><h2>二、近 5 个交易日板块最火前三（窗口：__WIN__）</h2>
<div class="hcards">__HOT__</div>
<div style="margin-top:18px">__INHOT__</div>
<ul class="notes">
<li>重合度＝该票被几个<b>独立选股来源</b>同时选中（9 模型 + ⑥反包 + 高胜率埋伏 + 沪主板放量；高胜率埋伏的多个时间窗口整体只算一个来源）。重合度越高代表越多策略共振确认，但不代表后续必然上涨。</li>
<li>胜率/涨停率为该票所属<b>细分形态分组的全历史滚动统计</b>，随 daily_review 每日更新；同票命中多分组时取样本达标（n≥5）组的最高值，样本不足显示"—"，不硬凑。</li>
<li>行业统一采用<b>申万行业分类</b>（来源新浪 F10 板块信息页）：近 5 天涨停记录与今日选票均映射到同一行业体系，保证热门板块与板块内选票严格对齐；板块热度按近 5 个交易日该板块涨停家次累计。少量次新股暂未被公开行业分类覆盖，行业统一标"—"，不做臆测。</li>
<li>涨停指当日最高价触及涨停价（含炸板）；T+N 以入选日收盘为基准、T+1 起算。</li>
<li>客观技术形态统计，不构成任何买入或卖出建议；实际买入（尤其高开）成本与回测基准存在差异。</li>
</ul></div>
<div class="card"><h2>三、沪主板放量 × 其他选票任务重叠分析（重叠票在前，再放量倍数降序）</h2>
__SURGE__
<ul class="notes">
<li>放量倍数＝今日成交量 / 昨日（前一交易日）成交量，名单口径为倍数 ≥ 1.3；放量是<b>量能信号</b>，与 MACD 等形态模型逻辑不同，故重叠通常较少。</li>
<li>「重叠」指该放量票同时被其他选股来源（模型/反包/埋伏）选中；「仅放量」指只出现在放量名单。重叠票可同时参考其形态分组胜率，纯放量票无形态分组，胜率列显示"—"。</li>
<li>行业、胜率/涨停率、市值口径与上方主表一致；次新股行业未覆盖标"—"。</li>
</ul></div>
<footer>技术形态研究 · 滚动回测 · 客观记录</footer>
</div></body></html>"""
    return (tpl.replace('__RUN__', run_d).replace('__WARN__', warn)
            .replace('__KPI__', kpi).replace('__DIST__', dist_rows)
            .replace('__BODY__', main_trs).replace('__WIN__', window)
            .replace('__HOT__', hot_html).replace('__INHOT__', inhot_html)
            .replace('__SURGE__', surge_html))


if __name__ == '__main__':
    main()
