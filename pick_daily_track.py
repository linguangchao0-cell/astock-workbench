# -*- coding: utf-8 -*-
"""选票逐日跟踪（全 10 模型 · 入选后每个交易日的完整情况）。

从 2026-11-03 起，汇总每个交易日全部选股模型选出的票，按上证交易日历逐只展开
入选之后「第1日、第2日…」每一天的：当日收盘、当日涨跌、相对入选日累计、是否盘中触板；
入选日停牌（无当日K线）时用名单记录的入选价作基准，停牌日显式标注，不丢票、不硬凑。

用法:
  python3 pick_daily_track.py            # 默认到最近一个有选票的交易日
  python3 pick_daily_track.py 1211       # 指定复盘 MMDD
输出:
  pick_daily_track_MMDD.json             # 完整结构化数据
  选票逐日跟踪_MMDD.html                 # 纯静态、自带样式、无外部依赖
"""
import json, time, urllib.request, sys, glob, os, re
from concurrent.futures import ThreadPoolExecutor
import date_utils as DU
try:
    import noon_inject as _ni
except Exception:
    _ni = None
from decimal import Decimal, ROUND_HALF_UP

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)
START = '2026-11-03'

# (文件前缀, 任务编号, 列表字段, 入选价字段, 代码字段)
SRC = [
    ('greentrend', 'T1', 'hits', 'trade', 'symbol'),
    ('longgreen', 'T2', 'hits', 'trade', 'symbol'),
    ('wave_descent', 'T3', 'hits', 'trade', 'symbol'),
    ('oversold', 'T4', 'items', 'close', 'symbol'),
    ('first_zt_pb', 'T5', 'hits', 'trade', 'symbol'),
    ('reversal', 'T6', 'hits', 'close', 'sym'),
    ('platform_pb', 'T7', 'hits', 'trade', 'symbol'),
    ('dormant', 'T8', 'hits', 'trade', 'symbol'),
    ('cons9', 'T9', 'hits', 'trade', 'symbol'),
    ('near_zero', 'T10', 'hits', 'trade', 'symbol'),
]
TASK_ORDER = [t for _, t, _, _, _ in SRC] + ['HW', 'VS']
TASK_NAME = {
    'T1': '① 绿柱趋势', 'T2': '② 长绿柱转红', 'T3': '③ 峰谷回落',
    'T4': '④ 超跌观察', 'T5': '⑤ 首板回踩', 'T6': '⑥ 反包确认',
    'T7': '⑦ 平台回踩', 'T8': '⑧ 蛰伏爆发', 'T9': '⑨ 九转序列', 'T10': '⑩ 贴零轴',
    'HW': '◈ 高胜率埋伏', 'VS': '◈ 沪主板放量',
}


if len(sys.argv) > 1:
    DATE = DU.resolve_mmdd(sys.argv[1])
    MMDD = DU.mmdd_of(DATE)
else:
    _d, _mm = DU.latest_date_across(['greentrend', 'longgreen', 'wave_descent'], min_date=START)
    DATE = _d or DU.bj_today_str('%Y-%m-%d')
    MMDD = _mm or DATE.replace('-', '')[4:]
print('跟踪截止日:', DATE, 'MMDD:', MMDD)


def http_get(url, timeout=15, encoding='utf-8'):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0',
                                               'Referer': 'https://finance.sina.com.cn'})
    raw = urllib.request.urlopen(req, timeout=timeout).read()
    return raw.decode(encoding, errors='ignore')


def is_20pct(sym):
    return sym.startswith(('sz300', 'sz301', 'sh688', 'sh689'))


def limit_price(prev_close, sym):
    factor = 1.2 if is_20pct(sym) else 1.1
    return float(Decimal(str(prev_close * factor)).quantize(Decimal('0.01'),
                                                            rounding=ROUND_HALF_UP))


# ---------- 交易日历（上证） ----------
def trading_calendar():
    url = ('https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData'
           '?symbol=sh000001&scale=240&ma=no&datalen=260')
    d = json.loads(http_get(url))
    if _ni:
        d = _ni.append("sh000001", d)
    dates = [x['day'][:10] for x in d]
    cal = [c for c in dates if START <= c <= DATE]
    if DATE not in cal:
        raise RuntimeError('截止日 %s 不在上证交易日历中' % DATE)
    return cal


CAL = trading_calendar()
print('交易日历 %d 个交易日: %s ~ %s' % (len(CAL), CAL[0], CAL[-1]))

events = []
for prefix, tk, listkey, pricefield, symfield in SRC:
    for sel_d, mm, p in DU.list_dated_jsons(prefix, min_date=START, max_date=DATE):
        d = json.load(open(p, encoding='utf-8'))
        for x in d.get(listkey, []):
            sym = x.get(symfield) or x.get('symbol') or x.get('sym')
            if not sym or sym.startswith('bj'):
                continue
            events.append({
                'task': tk,
                'sel_date': sel_d,
                'name': x['name'],
                'symbol': sym,
                'trade_in': round(float(x[pricefield]), 2),
            })

for sel_d, mm, p in DU.list_dated_jsons('高胜率埋伏', min_date=START, max_date=DATE):
    d = json.load(open(p, encoding='utf-8'))
    seen = set()
    for part in ('part0', 'part1', 'part2', 'part3', 'part4', 'part5', 'part6'):
        for x in d.get(part, []) or []:
            code = str(x['code'])
            sym = ('sh' if code.startswith('6') else 'sz') + code
            if sym in seen or sym.startswith('bj') or x.get('cur') is None:
                continue
            seen.add(sym)
            events.append({
                'task': 'HW',
                'sel_date': sel_d,
                'name': x['name'],
                'symbol': sym,
                'trade_in': round(float(x['cur']), 2),
            })

for sel_d, mm, p in DU.list_dated_jsons('volume_surge_sh', min_date=START, max_date=DATE):
    d = json.load(open(p, encoding='utf-8'))
    for x in d.get('hits', []) or []:
        events.append({
            'task': 'VS',
            'sel_date': sel_d,
            'name': x['name'],
            'symbol': x['symbol'],
            'trade_in': round(float(x['trade']), 2),
        })
print('选票事件合计:', len(events))

# ---------- K线（带本地缓存，截止日已在缓存则复用） ----------
CACHE_FILE = 'pdt_kline_cache.json'
try:
    KL_CACHE = json.load(open(CACHE_FILE, encoding='utf-8'))
except Exception:
    KL_CACHE = {}


def fetch_bars(sym):
    cached = KL_CACHE.get(sym)
    if cached and cached[-1][0] == DATE:
        return [(a, float(b), float(h)) for a, b, h in cached]
    url = ('https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData'
           '?symbol=%s&scale=240&ma=no&datalen=250' % sym)
    last_err = None
    for _ in range(2):
        try:
            d = json.loads(http_get(url))
            bars = [(x['day'][:10], float(x['close']), float(x['high'])) for x in d]
            if _ni:
                bars = _ni.append_t(sym, bars)
            KL_CACHE[sym] = bars
            return bars
        except Exception as e:  # 重试一次
            last_err = e
            time.sleep(0.6)
    raise RuntimeError('K线获取失败 %s: %s' % (sym, last_err))


uniq_syms = sorted(set(e['symbol'] for e in events))
print('覆盖个股:', len(uniq_syms), '只，开始拉取/复用K线…')
BARS = {}
_miss_syms = [s for s in uniq_syms if not (KL_CACHE.get(s) and KL_CACHE[s][-1][0] >= DATE)]
if _miss_syms:
    print('  需联网更新K线 %d 只...' % len(_miss_syms), flush=True)
    def _safe_fb(s):
        try:
            return s, fetch_bars(s)
        except Exception as _e:
            print('  [warn] K线失败 %s: %s' % (s, _e))
            return s, [(a, float(b), float(h)) for a, b, h in (KL_CACHE.get(s) or [])]
    with ThreadPoolExecutor(max_workers=10) as _ex:
        for _s, _b in _ex.map(_safe_fb, _miss_syms):
            BARS[_s] = _b
for s in uniq_syms:
    if s not in BARS:
        BARS[s] = [(a, float(b), float(h)) for a, b, h in (KL_CACHE.get(s) or [])]
json.dump(KL_CACHE, open(CACHE_FILE, 'w', encoding='utf-8'))
print('K线缓存已保存')

# ---------- 逐只展开入选后每一天 ----------
n_dayrows = 0
n_base_est = 0
for ev in events:
    bars = BARS[ev['symbol']]
    bmap = {a: (b, h) for a, b, h in bars}
    sel = ev['sel_date']
    if sel in bmap:
        base_close = round(bmap[sel][0], 2)
        base_est = False
    else:
        base_close = ev['trade_in']          # 入选日停牌：用名单记录价
        base_est = True
        n_base_est += 1
    ev['base_close'] = base_close
    ev['base_est'] = base_est
    future = [c for c in CAL if c > sel]
    prev_close = base_close
    rows = []
    real_cum = None
    ever_zt = False
    halt_n = 0
    for n, dte in enumerate(future, 1):
        if dte in bmap:
            close, high = bmap[dte]
            chg = round((close / prev_close - 1) * 100, 2)
            cum = round((close / base_close - 1) * 100, 2)
            zt = high >= limit_price(prev_close, ev['symbol']) - 1e-9
            rows.append({'n': n, 'date': dte, 'halt': False, 'close': round(close, 2),
                         'chg': chg, 'cum': cum, 'zt': zt})
            prev_close = close
            real_cum = cum
            ever_zt = ever_zt or zt
        else:
            rows.append({'n': n, 'date': dte, 'halt': True})
            halt_n += 1
    ev['daily'] = rows
    ev['last_cum'] = real_cum
    ev['ever_zt'] = ever_zt
    ev['halt_days'] = halt_n
    n_dayrows += len(rows)

# ---------- 持有第N日全样本统计（仅真实交易日） ----------
agg = {}
for ev in events:
    for r in ev['daily']:
        if r['halt']:
            continue
        a = agg.setdefault(r['n'], {'chg': [], 'cum': [], 'zt': 0})
        a['chg'].append(r['chg'])
        a['cum'].append(r['cum'])
        a['zt'] += 1 if r['zt'] else 0
by_holding = []
for n in sorted(agg):
    a = agg[n]
    nn = len(a['chg'])
    by_holding.append({
        'n': n, 'sample': nn,
        'win': round(sum(1 for v in a['chg'] if v > 0) / nn * 100, 1),
        'avg_chg': round(sum(a['chg']) / nn, 2),
        'cum_win': round(sum(1 for v in a['cum'] if v > 0) / nn * 100, 1),
        'avg_cum': round(sum(a['cum']) / nn, 2),
        'zt_rate': round(a['zt'] / nn * 100, 1),
    })

# ---------- 按入选日汇总 ----------
by_date = []
sel_dates = sorted(set(e['sel_date'] for e in events), reverse=True)
for sd in sel_dates:
    lst = [e for e in events if e['sel_date'] == sd]
    cums = [e['last_cum'] for e in lst if e['last_cum'] is not None]
    by_date.append({
        'sel_date': sd, 'events': len(lst),
        'zt_events': sum(1 for e in lst if e['ever_zt']),
        'avg_last_cum': round(sum(cums) / len(cums), 2) if cums else None,
    })

meta = {
    'start': START, 'date': DATE, 'n_events': len(events),
    'n_symbols': len(uniq_syms), 'n_dayrows': n_dayrows,
    'n_sel_dates': len(sel_dates), 'n_base_est': n_base_est,
    'calendar': CAL,
}
out_json = {'meta': meta, 'by_holding': by_holding, 'by_date': by_date, 'events': events}
json.dump(out_json, open('pick_daily_track_%s.json' % MMDD, 'w', encoding='utf-8'),
          ensure_ascii=False, indent=1)
print('JSON 已保存: 事件 %d / 逐日 %d / 基准估算 %d' % (len(events), n_dayrows, n_base_est))

# ---------- 大盘环境（取截止日 greentrend market） ----------
mkt = {}
try:
    mkt = json.load(open('greentrend_%s.json' % MMDD, encoding='utf-8')).get('market', {}) or {}
except Exception:
    mkt = {}


def esc(s):
    return (str(s).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))


# ---------- HTML ----------
def bar(pct, color='#d84b2a'):
    p = max(0, min(100, pct))
    return ('<div class="bar"><i style="width:%d%%;background:%s"></i><b>%.1f%%</b></div>'
            % (p, color, pct))


# 持有第N日统计表
bh_rows = ''
for a in by_holding:
    bh_rows += (
        '<tr><td class="nb">第%d日</td><td>%d</td><td>%s</td><td class="%s">%+.2f%%</td>'
        '<td>%s</td><td class="%s">%+.2f%%</td><td>%s</td></tr>' % (
            a['n'], a['sample'], bar(a['win']),
            'up' if a['avg_chg'] > 0 else 'down', a['avg_chg'],
            bar(a['cum_win'], '#2e7d32'),
            'up' if a['avg_cum'] > 0 else 'down', a['avg_cum'],
            bar(a['zt_rate'], '#8e44ad')))

# 入选日明细（折叠）
def day_cell(r):
    if r is None:
        return '<td class="na">—</td>'
    if r['halt']:
        return '<td class="halt">停</td>'
    cls = 'up' if r['chg'] > 0 else ('down' if r['chg'] < 0 else 'flat')
    zb = '<span class="zb">板</span>' if r['zt'] else ''
    return ('<td class="cell"><div class="chg %s">%+.2f%s</div><div class="cum">%+.2f</div></td>'
            % (cls, r['chg'], zb, r['cum']))


date_blocks = ''
for idx, sd in enumerate(sel_dates):
    day_evs = [e for e in events if e['sel_date'] == sd]
    future = [c for c in CAL if c > sd]
    task_html = ''
    for tk in TASK_ORDER:
        tev = [e for e in day_evs if e['task'] == tk]
        if not tev:
            continue
        tev.sort(key=lambda e: (e['last_cum'] is None, -(e['last_cum'] or 0)))
        head = ''.join('<th>%s<br><i>第%d日</i></th>' % (c[5:], n)
                       for n, c in enumerate(future, 1))
        trows = ''
        for e in tev:
            dmap = {r['date']: r for r in e['daily']}
            cells = ''.join(day_cell(dmap.get(c)) for c in future)
            base_tag = ' *' if e['base_est'] else ''
            trows += ('<tr><td class="nm">%s</td><td class="code">%s</td><td>%.2f%s</td>%s</tr>'
                      % (esc(e['name']), e['symbol'][2:], e['base_close'], base_tag, cells))
        task_html += (
            '<div class="task"><div class="tname">%s<span>%d 只</span></div>'
            '<div class="tw"><table><tr><th>名称</th><th>代码</th><th>入选收</th>%s</tr>%s</table></div></div>'
            % (TASK_NAME[tk], len(tev), head, trows))
    bd = next(b for b in by_date if b['sel_date'] == sd)
    summ = ('入选 %d 只 · 期间曾触板 %d 只' % (bd['events'], bd['zt_events'])
            + (' · 最新累计均值 %+.2f%%' % bd['avg_last_cum'] if bd['avg_last_cum'] is not None
               else ' · 当日新票，次日起可跟踪'))
    open_attr = ' open' if idx == 0 else ''
    date_blocks += ('<details%s class="dblock"><summary>%s<span>%s</span></summary>%s</details>'
                    % (open_attr, sd, summ, task_html))

if mkt.get('sh_close') and mkt.get('ma20'):
    bear = mkt['sh_close'] < mkt['ma20']
    gap = round((mkt['sh_close'] / mkt['ma20'] - 1) * 100, 2)
    mkt_html = (
        '<div class="card mkt %s"><b>%s</b>'
        '<span>上证收盘 %.2f</span><span>MA20 %.2f</span><span>偏离 %+.2f%%</span></div>'
        % ('bear' if bear else 'bull', '⚠️ 大盘空头，建议观望/轻仓' if bear else '✅ 大盘多头',
           mkt['sh_close'], mkt['ma20'], gap))
else:
    mkt_html = ''

html = '''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>选票逐日跟踪 · __DATE__</title><style>
*{box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f4f6fa;margin:0;padding:20px;color:#1f2937}
.wrap{max-width:1280px;margin:0 auto}
h1{font-size:22px;margin:4px 0 4px}
.sub{color:#6b7280;font-size:13px;line-height:1.7;margin-bottom:14px}
.card{background:#fff;border-radius:12px;padding:18px 22px;margin:14px 0;box-shadow:0 2px 10px rgba(17,24,39,.06);border:1px solid #e9edf4}
.kpis{display:flex;gap:12px;flex-wrap:wrap}
.kpi{flex:1;min-width:130px;background:#f8faff;border:1px solid #e6ebf5;border-radius:10px;padding:12px 14px}
.kpi b{display:block;font-size:24px;color:#1a237e;margin-top:2px}
.kpi span{font-size:12px;color:#6b7280}
.mkt{display:flex;gap:24px;flex-wrap:wrap;align-items:center;font-size:14px;border-left:5px solid #2e7d32}
.mkt.bear{border-left-color:#e65100}
.mkt b{font-size:15px}
table{border-collapse:collapse;width:100%;font-size:12px}
th{background:#1a237e;color:#fff;padding:7px 8px;white-space:nowrap;font-weight:600}
th i{font-style:normal;font-weight:400;opacity:.75;font-size:10px}
td{padding:6px 8px;border-bottom:1px solid #eef0f4;text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
td.nm,td:first-child{text-align:left;font-weight:600}
td.code{color:#6b7280;text-align:left}
tr:nth-child(even){background:#f8faff}
.up{color:#d4351c}.down{color:#0a7d42}.flat{color:#6b7280}.na{color:#c4c9d3}.halt{color:#e65100}
.bar{position:relative;display:inline-block;min-width:96px;height:15px;background:#eef0f4;border-radius:7px;vertical-align:middle;overflow:hidden}
.bar i{position:absolute;left:0;top:0;bottom:0;border-radius:7px}
.bar b{position:relative;z-index:2;font-size:10.5px;line-height:15px;padding-left:6px;color:#333}
details.dblock{background:#fff;border:1px solid #e9edf4;border-radius:12px;margin:12px 0;box-shadow:0 2px 10px rgba(17,24,39,.05)}
details.dblock summary{cursor:pointer;padding:14px 18px;font-weight:700;font-size:15px;display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap}
details.dblock summary span{font-weight:400;font-size:12.5px;color:#6b7280}
.task{padding:6px 18px 16px}
.tname{font-weight:700;color:#1a237e;margin:10px 0 8px;display:flex;gap:10px;align-items:center}
.tname span{font-weight:400;font-size:12px;color:#6b7280;background:#eef2ff;border-radius:10px;padding:2px 9px}
.tw{overflow:auto;border:1px solid #e3e8f2;border-radius:10px}
.cell .chg{font-weight:700}.cell .cum{font-size:10.5px;color:#8a93a6;margin-top:1px}
.zb{display:inline-block;background:#8e44ad;color:#fff;font-size:9.5px;border-radius:4px;padding:0 4px;margin-left:2px;font-weight:600}
.note{font-size:12px;color:#8a93a6;line-height:1.8;margin-top:10px}
.legend{font-size:12px;color:#6b7280;margin:8px 0 0;line-height:1.8}
</style></head><body><div class="wrap">
<h1>📈 选票逐日跟踪（入选后每个交易日的完整情况）</h1>
<div class="sub">口径：自 __START__ 起全部 10 个选股模型 + 高胜率埋伏 + 沪主板放量选出的票，按上证交易日历逐只展开入选后第1日、第2日…的当日涨跌、相对入选日累计与盘中触板情况，截止 __DATE__ 收盘。红涨绿跌；「板」＝当日盘中最高价触及涨停价（含炸板）；「停」＝当日停牌无K线；入选价带 * 表示入选日停牌、以名单记录价为基准。</div>
<div class="card"><div class="kpis">
<div class="kpi"><span>选票事件</span><b>__NE__</b></div>
<div class="kpi"><span>覆盖个股</span><b>__NS__</b></div>
<div class="kpi"><span>逐日记录</span><b>__ND__</b></div>
<div class="kpi"><span>入选交易日</span><b>__NDT__</b></div>
<div class="kpi"><span>基准估算票</span><b>__NBE__</b></div>
</div></div>
__MKT__
<div class="card"><h3 style="margin:2px 0 12px">🎯 持有第 N 日 · 全样本统计</h3>
<div class="tw" style="overflow:auto"><table><tr><th>持有日</th><th>样本</th><th>当日上涨率</th><th>当日均值</th><th>累计上涨率</th><th>累计均值</th><th>盘中触板率</th></tr>__BH__</table></div>
<div class="legend">读法：横向看「第几日」整体兑现情况——当日上涨率＝该日收盘较前一交易日上涨的占比；累计均值＝相对入选日收盘的平均累计涨幅；触板率＝盘中曾摸到涨停价的比例（不要求封住）。</div></div>
<div class="card"><h3 style="margin:2px 0 4px">🗂 个股逐日明细（按入选日折叠，最新交易日默认展开）</h3>__DBLOCKS__</div>
<div class="note">说明：本页为客观技术形态与历史行情的统计呈现，仅用于策略研究，不构成任何个股买卖建议；涨停/触板为小概率事件，历史统计不代表未来结果。数据来源：新浪行情日 K。停牌日已显式标注，未做任何价格插补。</div>
</div></body></html>'''

html = (html.replace('__DATE__', DATE).replace('__START__', START)
        .replace('__NE__', str(meta['n_events'])).replace('__NS__', str(meta['n_symbols']))
        .replace('__ND__', str(meta['n_dayrows'])).replace('__NDT__', str(meta['n_sel_dates']))
        .replace('__NBE__', str(meta['n_base_est'])).replace('__MKT__', mkt_html)
        .replace('__BH__', bh_rows).replace('__DBLOCKS__', date_blocks))
open('选票逐日跟踪_%s.html' % MMDD, 'w', encoding='utf-8').write(html)
print('HTML 已保存，字节数', len(html.encode('utf-8')))
