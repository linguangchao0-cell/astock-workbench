# -*- coding: utf-8 -*-
"""
全选票 30-80 亿汇总表（每日全部任务结束后）。

候选 = 当日全部选票任务的信号并集：
  9 大模型（①-⑤、⑩ + ⑦⑧⑨）+ ⑥反包 + 高胜率埋伏（T+1/T+3/T+5 三部分）+ 沪主板放量；
按 symbol 去重，只保留总市值 30-80 亿的票，逐只写出：
  T+1 / T+3 / T+5 的上涨胜率与涨停率（细分形态分组、全历史滚动口径），
  以及当前大盘环境（多/空）下的胜率拆分。
纯静态 HTML、自带样式、无外部依赖、无署名；客观技术统计，不构成买卖建议。
"""
import glob
import date_utils as DU
import json
import os
import sys
from collections import defaultdict

import regime_env as RE
import stock_dna as DNA
import winner_pool_daily as W
import buy_point_engine as BP

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)

MC_MIN, MC_MAX = 30.0, 80.0
MIN_N_STAT = 5

T6_LABEL = '⑥反包'
AMB_LABEL = {0: '埋伏T1', 1: '埋伏T2', 2: '埋伏T3', 3: '埋伏T4',
             4: '埋伏T5', 5: '埋伏T6', 6: '埋伏T7'}
VOL_LABEL = '放量'


# ---------------- 前 6 模型分组统计（T+1 至 T+7） ----------------
def main6_stats(records):
    g = defaultdict(list)
    for r in records:
        if r['task'] in W.MAIN6:
            g[(r['task'], W.detail_key(r))].append(r)
    out = {}
    for k, rs in g.items():
        cell = {}
        for n in range(1, 8):
            idx = n - 1
            t = [r for r in rs if len(r.get('per_day', [])) > idx]
            cell['n%d' % n] = len(t)
            cell['w%d' % n] = round(
                100 * sum(1 for r in t if r['per_day'][idx]['cum'] > 0) / len(t), 1) if t else None
            cell['z%d' % n] = round(
                100 * sum(1 for r in t if r['per_day'][idx]['zt']) / len(t), 1) if t else None
        out[k] = cell
    return out


# ---------------- 后 3 模型分组统计（含 T+5） ----------------
def extra789_stats():
    out = {}
    for pref, listkey, task in [
        ('platform_pb', 'hits', 'T7'),
        ('dormant', 'hits', 'T8'),
        ('cons9', 'hits', 'T9'),
    ]:
        seen, signals = set(), []
        for d0, mm, p in DU.list_dated_jsons(pref):
            d = json.load(open(p, encoding='utf-8'))
            for h in d.get(listkey, []):
                sym = h['symbol']
                if sym.startswith('bj') or (d0, sym) in seen:
                    continue
                seen.add((d0, sym))
                signals.append((d0, sym))
        buckets = {n: [] for n in range(1, 8)}
        for d0, sym in signals:
            kl = W.get_kl(sym)
            days = [x[0] for x in kl]
            if d0 not in days:
                continue
            i = days.index(d0)
            base = kl[i][1]
            for n in buckets:
                if i + n < len(kl):
                    bar = kl[i + n]
                    win = (bar[1] / base - 1) > 0
                    prev_c = kl[i + n - 1][1]
                    zt = bar[2] >= W.limit_price(prev_c, sym) - 1e-9
                    buckets[n].append((win, zt))
        cell = {}
        for n in range(1, 8):
            t = buckets[n]
            cell['n%d' % n] = len(t)
            cell['w%d' % n] = round(100 * sum(x[0] for x in t) / len(t), 1) if t else None
            cell['z%d' % n] = round(100 * sum(x[1] for x in t) / len(t), 1) if t else None
        out[(task, W.detail_key({'task': task}))] = cell
    return out


def best_of(stat_cells):
    """同票多分组：每个窗口取样本达标组的最高胜率/涨停率，返回 best 与分组键。"""
    res = {}
    for n in range(1, 8):
        pre = str(n)
        b = {'w': None, 'z': None, 'n': 0, 'key': None}
        for st, key in stat_cells:
            if st.get('n' + pre, 0) >= MIN_N_STAT:
                if st['w' + pre] is not None and (b['w'] is None or st['w' + pre] > b['w']):
                    b['w'], b['n'], b['key'] = st['w' + pre], st['n' + pre], key
                if st['z' + pre] is not None and (b['z'] is None or st['z' + pre] > b['z']):
                    b['z'] = st['z' + pre]
        res[pre] = b
    return res


# ---------------- 涨停画像（与 14:30 潜力表 classify 同口径） ----------------
PROFILE_KCACHE = 'profile_kline_cache.json'


def load_profile_klines(syms):
    """画像 K 线：优先 profile_kline_cache，缺失并行拉新浪，回写缓存。"""
    kc = {}
    if os.path.exists(PROFILE_KCACHE):
        kc = json.load(open(PROFILE_KCACHE, encoding='utf-8'))
    missing = [s for s in syms if s not in kc]
    if missing:
        import platform_pullback_screen as P
        from concurrent.futures import ThreadPoolExecutor, as_completed
        with ThreadPoolExecutor(max_workers=12) as ex:
            futs = {ex.submit(P.get_kline, s, 130): s for s in missing}
            for f in as_completed(futs):
                s = futs[f]
                try:
                    arr = f.result()
                except Exception:
                    arr = None
                if arr:
                    kc[s] = arr
        json.dump(kc, open(PROFILE_KCACHE, 'w', encoding='utf-8'), ensure_ascii=False)
    return kc


def attach_profiles(rows, run_d, kc):
    import limit_up_predict as L
    for x in rows:
        kl = kc.get(x['symbol'])
        if not kl:
            x['profile'], x['profile_rate'], x['profile_n'] = None, None, None
            continue
        board = '创业板' if x['board'] in ('创业板', '科创板') else x['board']
        ft = L.features(kl, board, sim_date=run_d, proj=1.0)
        if not ft:
            x['profile'], x['profile_rate'], x['profile_n'] = None, None, None
            continue
        pn, rate, n = L.classify(ft)
        x['profile'], x['profile_rate'], x['profile_n'] = pn, rate, n


def profile_cell(x):
    if not x.get('profile'):
        return '<span class="nm">—</span>'
    r = x['profile_rate']
    return ('<b>%s</b><span class="nm">次日涨停 %s · n%d</span>'
            % (x['profile'], ('%.1f%%' % r) if r is not None else '—',
               x.get('profile_n') or 0))


_DNA_CLS = {'高活跃': 'dha', '活跃': 'dac', '一般': 'dno', '冷门': 'dcd'}


def dna_cell(x):
    d = x.get('dna') or {}
    if d.get('count') is None:
        return '<span class="nm">—</span>'
    return ('<b class="%s">%s</b><span class="nm">触板 %d 次</span>'
            % (_DNA_CLS.get(d['label'], 'dno'), d['label'], d['count']))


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

    bear = False
    try:
        gt = json.load(open('greentrend_%s.json' % tag))
        bear = gt.get('market', {}).get('state') == '空头'
    except Exception:
        pass

    # —— 分组统计 ——
    review = json.load(open(W.latest_review_fn()))
    gstats = main6_stats(review['records'])
    gstats.update(extra789_stats())
    W.save_kl_cache()

    # —— 全信号并集 ——
    picked = {}

    def ensure(sym, name=''):
        p = picked.setdefault(sym, {'name': name, 'labels': set(), 'model_hits': [],
                                   'amb_env': None})
        if name and not p['name']:
            p['name'] = name
        return p

    # 9 模型
    for pref, listkey, task in W.SOURCES:
        if task == 'T4' and not bear:
            continue
        fn = '%s_%s.json' % (pref, tag)
        if not os.path.exists(fn):
            continue
        d = json.load(open(fn))
        for h in d.get(listkey, []) or []:
            sym = h['symbol']
            ensure(sym, h.get('name', ''))['labels'].add(W.TASK_LABEL[task])
            picked[sym]['model_hits'].append((task, h))
    # ⑥ 反包
    fn = 'reversal_%s.json' % tag
    if os.path.exists(fn):
        d = json.load(open(fn))
        for h in d.get('hits', []) or []:
            sym = h['symbol']
            ensure(sym, h.get('name', ''))['labels'].add(T6_LABEL)
            picked[sym]['model_hits'].append(('T6', h))
    # 埋伏三部分
    fn = '高胜率埋伏_%s.json' % tag
    if os.path.exists(fn):
        d = json.load(open(fn))
        for pi, part in (('part0', 0), ('part1', 1), ('part2', 2), ('part3', 3),
                         ('part4', 4), ('part5', 5), ('part6', 6)):
            for h in d.get(pi, []) or []:
                sym = ('sh' if h['code'].startswith('6') else 'sz') + h['code']
                p = ensure(sym, h.get('name', ''))
                p['labels'].add(AMB_LABEL[part])
                if p['amb_env'] is None:
                    p['amb_env'] = h
    # 放量（沪主板放量 + V3.8 深主板活跃良性放量伴侣）
    for _vfn, _vlbl in (('volume_surge_sh_%s.json' % tag, VOL_LABEL), ('volume_surge_sz_%s.json' % tag, '深放量')):
        if os.path.exists(_vfn):
            d = json.load(open(_vfn, encoding='utf-8'))
            for h in d.get('hits', []) or []:
                ensure(h['symbol'], h.get('name', ''))['labels'].add(_vlbl)

    hq = W.load_hq(run_d)
    rows = []
    for sym, p in picked.items():
        q = hq.get(sym, {})
        mc = q.get('mktcap_yi')
        if mc is None or not (MC_MIN <= mc <= MC_MAX):
            continue
        stat_cells = []
        for task, h in p['model_hits']:
            if task == 'T6':
                stat_cells.append(({'n1': 21, 'w1': 61.9, 'z1': 23.8, 'n2': 21, 'w2': 71.4, 'z2': 28.6, 'n3': 19, 'w3': 84.2, 'z3': 36.8, 'n4': 19, 'w4': 73.7, 'z4': 36.8, 'n5': 19, 'w5': 68.4, 'z5': 36.8, 'n6': 18, 'w6': 66.7, 'z6': 38.9, 'n7': 18, 'w7': 66.7, 'z7': 38.9}, ('T6', '核心档')))
                continue
            key = ((task, W.detail_key(W.hit_fields(task, h)))
                   if task in W.MAIN6 else (task, W.detail_key({'task': task})))
            if key in gstats:
                stat_cells.append((gstats[key], key))
        b = best_of(stat_cells)

        # 环境胜率：优先模型分组键，其次埋伏 item 自带环境字段
        env_key = b['3']['key'] or b['5']['key'] or b['7']['key'] or b['1']['key']
        if env_key:
            e = RE.info(env_key[0], env_key[1], run_d)
            env = {'cur': e['cur'], 'cur_w': e['cur_w'], 'cur_n': e['cur_n'],
                   'oth': e['oth'], 'oth_w': e['oth_w']}
        elif p['amb_env']:
            h = p['amb_env']
            env = {'cur': h.get('env_cur'), 'cur_w': h.get('env_cur_w'),
                   'cur_n': h.get('env_cur_n'), 'oth': h.get('env_oth'),
                   'oth_w': h.get('env_oth_w')}
        else:
            env = {'cur': None, 'cur_w': None, 'cur_n': 0, 'oth': None, 'oth_w': None}

        row = {
            'name': p['name'], 'symbol': sym, 'code': sym[2:],
            'board': W.board_of(sym),
            'labels': sorted(p['labels']),
            'cur': q.get('trade'), 'chg': q.get('chg'),
            'amount_yi': q.get('amount_yi'), 'mktcap_yi': mc, 'turn': q.get('turn'),
            'env': env,
        }
        for n in range(1, 8):
            row['w%d' % n] = b[str(n)]['w']
            row['z%d' % n] = b[str(n)]['z']
            row['n%d' % n] = b[str(n)]['n']
        rows.append(row)

    if bear:
        rows.sort(key=lambda x: -(x['amount_yi'] or 0))
    else:
        rows.sort(key=lambda x: (-(x['w3'] or -1), -(x['w5'] or -1),
                                -(x['w1'] or -1), -(x['amount_yi'] or 0)))

    # —— 股性（近130日触板）+ 涨停画像标签（与 14:30 潜力表同口径）——
    DNA.ensure_fresh([x['symbol'] for x in rows], run_d)
    for x in rows:
        x['dna'] = DNA.dna_info(x['symbol'])
    kc = load_profile_klines([x['symbol'] for x in rows])
    attach_profiles(rows, run_d, kc)
    _sym_tk = {}
    for x in rows:
        _hits = picked.get(x['symbol'], {}).get('model_hits') or []
        _sym_tk[x['symbol']] = _hits[0][0] if _hits else ('VS' if '放量' in x['labels'] else 'HW')
    _bp_map = BP.compute_for_symbols(_sym_tk, run_d=run_d)
    for x in rows:
        x['bp'] = _bp_map.get(x['symbol'])

    html = render(run_d, bear, rows, len(picked))
    hfn = '全选票30-80亿_%s.html' % tag
    open(hfn, 'w', encoding='utf-8').write(html)
    json.dump({'date': run_d, 'bear': bear, 'n_signals': len(picked),
               'mktcap_range': [MC_MIN, MC_MAX], 'n_rows': len(rows), 'rows': rows},
              open('all_picks_3080_%s.json' % tag, 'w'), ensure_ascii=False, indent=1)
    print('生成 %s | 全信号并集 %d 只 | 30-80亿 %d 只 | 大盘%s'
          % (hfn, len(picked), len(rows), '空头' if bear else '非空头'))


def f(v, nd=1):
    return ('%.' + str(nd) + 'f') % v if v is not None else '—'


def env_cell(e):
    if e.get('cur_w') is None:
        return '<span class="nm">%s — · %s %s</span>' % (
            e.get('cur') or '', e.get('oth') or '',
            ('%.1f%%' % e['oth_w']) if e.get('oth_w') is not None else '—')
    return '<b class="ec">%s %.1f%%</b><span class="nm">n=%d · %s %s</span>' % (
        e['cur'], e['cur_w'], e.get('cur_n') or 0, e['oth'],
        ('%.1f%%' % e['oth_w']) if e.get('oth_w') is not None else '—')


def row_tr(i, x):
    cc = 'up' if (x['chg'] or 0) > 0 else 'down' if (x['chg'] or 0) < 0 else ''
    stat_tds = []
    for n in range(1, 8):
        stat_tds.append('<td class="w">%s</td>' % f(x['w%d' % n]))
        stat_tds.append('<td>%s</td>' % f(x['z%d' % n]))
    return (
        '<tr><td class="idx">%d</td><td class="name">%s</td><td class="code">%s</td><td>%s</td>'
        '<td class="tl">%s</td><td class="pf">%s</td><td class="dna">%s</td><td>%s</td><td class="%s">%s</td>%s'
        '<td>%s</td><td>%s</td><td>%s</td>'
        '%s'
        '<td class="env">%s</td></tr>'
        % (i, x['name'], x['code'], x['board'], '、'.join(x['labels']), profile_cell(x),
           dna_cell(x), f(x['cur'], 2), cc,
           ('%+.2f%%' % x['chg']) if x['chg'] is not None else '—', BP.html_td(x.get('bp')),
           f(x['amount_yi'], 2), f(x['mktcap_yi']), f(x['turn'], 2),
           ''.join(stat_tds), env_cell(x['env'])))


def render(run_d, bear, rows, n_sig):
    warn = ('<div class="warn"><b>⚠️ 大盘空头：上证收盘低于 20 日均线。</b>'
            '名单仅作形态研究，建议观望/轻仓；主表已按成交额降序。</div>') if bear else (
        '<div class="ok">当前大盘状态：多头（上证收盘 ≥ 20 日均线）。</div>')
    trs = [row_tr(i, x) for i, x in enumerate(rows, 1)]
    body = ''.join(trs) if trs else (
        '<tr class="empty"><td colspan="28">今日无市值 30-80 亿的入选标的。</td></tr>')

    tpl = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>全选票30-80亿 __RUN__</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
background:#f4f6fa;color:#22303f;line-height:1.5;padding:20px}
.wrap{max-width:1280px;margin:0 auto}
header{background:linear-gradient(135deg,#16233a,#243b5e);color:#fff;border-radius:14px;padding:24px 28px;margin-bottom:16px}
header h1{font-size:22px;margin-bottom:6px}header .sub{color:#b9c8de;font-size:13px}
.warn{background:#fdecec;border:1px solid #f3b9b9;color:#a12727;border-radius:10px;padding:14px 18px;font-size:14px;margin-bottom:16px}
.ok{background:#e9f6ec;border:1px solid #b6ddc0;color:#1e6b34;border-radius:10px;padding:12px 18px;font-size:14px;margin-bottom:16px}
.card{background:#fff;border-radius:14px;padding:22px;box-shadow:0 2px 12px rgba(20,40,70,.06)}
.card h2{font-size:16px;color:#1c3d63;margin-bottom:14px;display:flex;gap:8px;align-items:center}
.card h2::before{content:"";width:4px;height:18px;background:#2f6fed;border-radius:2px}
.table-scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{padding:8px 7px;text-align:center;white-space:nowrap;border-bottom:1px solid #eef1f5}
th{background:#f0f4fa;color:#4a607a;font-weight:600;font-size:11.5px}
td.name{font-weight:600;text-align:left}td.code{color:#5a6b7d;font-family:monospace}
td.idx{color:#9aa7b5}td.tl{white-space:normal;min-width:90px;text-align:left}
td.pf{white-space:normal;min-width:88px;text-align:left;vertical-align:middle}
td.env{white-space:nowrap}.ec{color:#1c3d63;font-size:12.5px}.nm{display:block;font-size:11px;color:#8a99a8}
td.w{color:#c0392b;font-weight:600}
td.dna{white-space:normal;min-width:64px;vertical-align:middle}
.dha{color:#c0392b}.dac{color:#d97a1b}.dno{color:#5a6b7d}.dcd{color:#8a99a8}
.up{color:#c0392b;font-weight:600}.down{color:#1a8754;font-weight:600}
tr.empty td{color:#9aa7b5;padding:18px}
.notes{font-size:12px;color:#5a6b7d;line-height:1.9;margin-top:16px}
.notes li{margin-left:18px;margin-bottom:6px}
footer{text-align:center;color:#a3b0bf;font-size:12px;margin:22px 0 8px}
@media(max-width:760px){body{padding:12px}}
</style></head><body><div class="wrap">
<header><h1>全选票 30-80 亿汇总 · __RUN__</h1>
<div class="sub">全部选票任务信号并集（9 模型 + ⑥反包 + 埋伏 + 放量）· 仅总市值 30-80 亿 · T+1 至 T+7 每日胜率与涨停率</div></header>
__WARN__
<div class="card"><h2>完整主表（全信号并集 __NS__ 只，市值过滤后 __NR__ 只）</h2>
<div class="table-scroll"><table>
<tr><th>#</th><th>名称</th><th>代码</th><th>所属板</th><th>命中来源</th><th>涨停画像</th><th>股性</th><th>现价</th><th>当日涨跌</th><th>🎯着重买卖点 & 参考仓位</th>
<th>成交额(亿)</th><th>市值(亿)</th><th>换手%</th>
<th>T+1胜率</th><th>T+1涨停率</th><th>T+2胜率</th><th>T+2涨停率</th>
<th>T+3胜率</th><th>T+3涨停率</th><th>T+4胜率</th><th>T+4涨停率</th>
<th>T+5胜率</th><th>T+5涨停率</th><th>T+6胜率</th><th>T+6涨停率</th>
<th>T+7胜率</th><th>T+7涨停率</th>
<th>当前环境胜率</th></tr>
__BODY__</table></div>
<ul class="notes">
<li>胜率/涨停率为该票所属<b>细分形态分组的全历史滚动统计</b>，随 daily_review 每日更新；同票命中多分组时取样本达标（n≥5）组的最高值。</li>
<li>「涨停画像」与 14:30 涨停潜力表同口径（同一份 bt_zt_profile 全历史回测），灰字为该画像历史次日涨停率与样本数；画像的多/空拆分见潜力表与 21:40 合并页。</li>
<li>「股性」＝近 130 个交易日盘中最高价触及涨停价的次数（含炸板，按日 K 现算、主板 10%/双创 20% 半舍入）；高活跃≥5 次、活跃 2-4 次、一般 1 次、冷门 0 次。股性越活跃，历史上越容易被资金反复点火，但不代表本次必然延续。</li>
<li>涨停指当日最高价触及涨停价（含炸板）；T+N 以入选日收盘为 base、T+1 起算，T+1 至 T+7 为持有到对应交易日的累计。</li>
<li>「当前环境胜率」按入选日上证收盘 vs MA20 拆多/空两套，黑体＝当前环境、灰字＝反向环境；放量-only 票无形态分组胜率，放量整体的多/空历史表现见放量页回测卡。</li>
<li>⑦平台/⑧蛰伏/⑨九转历史信号少，按模型整体组统计，样本不足显示"—"，不硬凑百分比。</li>
<li>客观技术形态统计，不构成任何买入或卖出建议；实际买入（尤其高开）成本与回测基准存在差异。</li>
</ul></div>
<footer>技术形态研究 · 滚动回测 · 客观记录</footer>
</div></body></html>"""
    return (tpl.replace('__RUN__', run_d).replace('__WARN__', warn)
            .replace('__NS__', str(n_sig)).replace('__NR__', str(len(rows)))
            .replace('__BODY__', body))


if __name__ == '__main__':
    main()
