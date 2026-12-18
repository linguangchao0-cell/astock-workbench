# -*- coding: utf-8 -*-
"""
高胜率总表（每日收盘后，16:30）。

合并当日全部 9 个选股模型的选票，去重后只保留总市值 30-80 亿的票，并按"形态分组
全历史滚动"口径，给每只票标注所属细分形态的 T+1 / T+3 上涨胜率与涨停率；
页面 = 高胜率小卡 + 完整主表。

口径：
- 前 6 模型（T1/T2/T3/T4/T5/T10）复用最新 daily_review 的全历史 records，分组键
  detail_key 与高胜率埋伏/总表完全一致；
- 后 3 模型（T7 平台/T8 蛰伏/T9 九转）历史信号少，各自按"模型整体组"读历史 json、
  拉日 K 现算，样本不足则显式标注，不硬凑百分比；
- T+N 以入选日收盘为 base、T+1 起算；涨停=当日最高价触及涨停价（含炸板）。
客观技术形态统计，不构成任何买卖建议。
"""
import glob
import date_utils as DU
import json
import os

import regime_env as RE
import buy_point_engine as BP
try:
    import noon_inject as _ni
except Exception:
    _ni = None
import re
import time
import urllib.request
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)

MC_MIN, MC_MAX = 30.0, 80.0     # 总市值区间（亿）
MIN_N_STAT = 5                  # 主表显示百分比的最小样本
MIN_N_CARD = 10                 # 高胜率小卡的最小样本
KL_CACHE = 'extra_kline_cache.json'
HQ_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"}

# (文件前缀, 列表字段, 内部任务号)
SOURCES = [
    ('greentrend', 'hits', 'T1'),
    ('longgreen', 'hits', 'T2'),
    ('wave_descent', 'hits', 'T3'),
    ('oversold', 'items', 'T4'),
    ('first_zt_pb', 'hits', 'T5'),
    ('near_zero', 'hits', 'T10'),
    ('dormant', 'hits', 'T8'),
]
MAIN6 = {'T1', 'T2', 'T3', 'T4', 'T5', 'T10'}
TASK_LABEL = {
    'T1': '①绿柱', 'T2': '②长绿柱', 'T3': '③峰谷', 'T4': '④超跌',
    'T5': '⑤首板', 'T10': '⑩贴零轴', 'T7': '⑦平台', 'T8': '⑧蛰伏', 'T9': '⑨九转',
}


# ---------------- 基础工具 ----------------
def board_of(symbol):
    c = symbol[2:]
    if symbol.startswith('sh'):
        if c[:3] in ('688', '689'):
            return '科创板'
        return '沪主板'
    if c[:3] in ('300', '301', '302'):
        return '创业板'
    if symbol.startswith('bj'):
        return '北交所'
    return '深主板'


def limit_pct(symbol):
    c = symbol[2:]
    if symbol.startswith('sh') and c[:3] in ('688', '689'):
        return 0.20
    if symbol.startswith('sz') and c[:3] in ('300', '301', '302'):
        return 0.20
    if symbol.startswith('bj'):
        return 0.30
    return 0.10


def limit_price(prev_close, symbol):
    q = Decimal(str(prev_close * (1 + limit_pct(symbol)))).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP)
    return float(q)


def trade_days():
    import platform_pullback_screen as P
    kl = P.get_kline('sh000001', 120)
    if not kl:
        raise RuntimeError('无法获取上证交易日历')
    return [x['day'] if isinstance(x, dict) else x[0] for x in kl]


def latest_review_fn():
    _d, _mm, p = DU.latest_json('daily_review')
    if not p:
        raise RuntimeError('未找到 daily_review_*.json，需先完成每日复盘')
    return os.path.basename(p)


# ---------------- 分组键（与 high_win / 总表一致） ----------------
def detail_key(r):
    if r['task'] == 'T1':
        return '绿柱%d天%s' % (r.get('days', 0), '·稳步' if r.get('steady') else '')
    if r['task'] == 'T10':
        return '绿柱%d天' % r.get('days', 0)
    if r['task'] == 'T2':
        return r.get('state', '')
    if r['task'] == 'T4':
        return '超跌回踩'
    if r['task'] == 'T5':
        return '首板回踩'
    if r['task'] == 'T3':
        cv = r.get('cv', 0)
        if cv <= 0.5:
            return 'CV≤0.5'
        if cv <= 0.6:
            return 'CV0.5-0.6'
        if cv <= 0.7:
            return 'CV0.6-0.7'
        return 'CV>0.7'
    if r['task'] == 'T7':
        return '平台蓄势(整体)'
    if r['task'] == 'T8':
        return '蛰伏启动(整体)'
    return '九转(整体)'


def hit_fields(task, hit):
    """从当日源 hit 构造 detail_key 所需字段。"""
    if task == 'T1':
        return {'task': task, 'days': hit.get('days'), 'steady': hit.get('steady', False)}
    if task == 'T2':
        return {'task': task, 'state': hit.get('state')}
    if task == 'T3':
        return {'task': task, 'cv': hit.get('cv_down')}
    if task == 'T10':
        return {'task': task, 'days': hit.get('days')}
    return {'task': task}


# ---------------- 日 K（持久缓存） ----------------
_KL = None


def _load_kl_cache():
    global _KL
    if _KL is None:
        try:
            _KL = json.load(open(KL_CACHE))
        except Exception:
            _KL = {}
    return _KL


_LATEST_DAY = None


def latest_day():
    global _LATEST_DAY
    if _LATEST_DAY is None:
        _LATEST_DAY = trade_days()[-1]
    return _LATEST_DAY


def get_kl(symbol, n=130):
    cache = _load_kl_cache()
    # 缓存命中需同时满足：长度足够 + 尾部已到最新交易日（否则视为过时，强制刷新）
    if (symbol in cache and len(cache[symbol]) >= 60
            and cache[symbol][-1][0] >= latest_day()):
        res = [tuple(x) for x in cache[symbol]]
        return _ni.append_t(symbol, res) if _ni else res
    url = ('https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.'
           'getKLineData?symbol=%s&scale=240&ma=no&datalen=%d' % (symbol, n))
    try:
        raw = urllib.request.urlopen(
            urllib.request.Request(url, headers=HQ_HEADERS), timeout=12).read().decode(
            'utf-8', 'ignore')
        data = json.loads(raw)
        kl = [[x['day'][:10], float(x['close']), float(x['high'])] for x in data]
        res = _ni.append_t(symbol, [tuple(x) for x in kl]) if _ni else [tuple(x) for x in kl]
        cache[symbol] = [list(x) for x in res]
        return res
    except Exception:
        old = cache.get(symbol)
        return [tuple(x) for x in old] if old else []


def save_kl_cache():
    if _KL is not None:
        json.dump(_KL, open(KL_CACHE, 'w'))


# ---------------- 前 6 模型分组统计（daily_review records） ----------------
def main6_group_stats(records):
    g = defaultdict(list)
    for r in records:
        if r['task'] in MAIN6:
            g[(r['task'], detail_key(r))].append(r)
    out = {}
    for k, rs in g.items():
        cell = {}
        for n in range(1, 8):
            t = [r for r in rs if len(r.get('per_day', [])) >= n]
            cell['n%d' % n] = len(t)
            cell['w%d' % n] = (round(sum(1 for r in t if r['per_day'][n - 1]['cum'] > 0) * 100 / len(t), 1)
                               if t else None)
            cell['z%d' % n] = (round(sum(1 for r in t if r['per_day'][n - 1]['zt']) * 100 / len(t), 1)
                               if t else None)
        out[k] = cell
    return out


# ---------------- 后 3 模型分组统计（历史 json + 拉日 K） ----------------
def extra789_stats():
    out = {}
    for pref, listkey, task in [
        ('platform_pb', 'hits', 'T7'),
        ('dormant', 'hits', 'T8'),
        ('cons9', 'hits', 'T9'),
    ]:
        seen = set()
        signals = []
        for d0, mm, p in DU.list_dated_jsons(pref):
            d = json.load(open(p, encoding='utf-8'))
            for h in d.get(listkey, []):
                sym = h['symbol']
                if sym.startswith('bj'):
                    continue
                key = (d0, sym)
                if key in seen:
                    continue
                seen.add(key)
                signals.append((d0, sym, h.get('name', '')))
        wins = {n: [] for n in range(1, 8)}
        zts = {n: [] for n in range(1, 8)}
        for d0, sym, nm in signals:
            kl = get_kl(sym)
            days = [x[0] for x in kl]
            if d0 not in days:
                continue
            i = days.index(d0)
            base = kl[i][1]
            for n in range(1, 8):
                if i + n < len(kl):
                    bar = kl[i + n]
                    wins[n].append((bar[1] / base - 1) > 0)
                    prev_c = kl[i + n - 1][1]
                    zts[n].append(bar[2] >= limit_price(prev_c, sym) - 1e-9)

        def rate(lst):
            return round(sum(1 for x in lst if x) * 100 / len(lst), 1) if lst else None

        k = (task, detail_key({'task': task}))
        cell = {}
        for n in range(1, 8):
            cell['n%d' % n] = len(wins[n])
            cell['w%d' % n] = rate(wins[n])
            cell['z%d' % n] = rate(zts[n])
        out[k] = cell
    return out


# ---------------- 行情缓存 ----------------
def load_hq(run_d):
    cache = 'hq_cache_%s.json' % run_d.replace('-', '')
    if os.path.exists(cache):
        return json.load(open(cache))
    m = {}
    p = 1
    while p <= 90:
        u = ('https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/'
             'Market_Center.getHQNodeData?page=%d&num=80&sort=symbol&asc=1&node=hs_a' % p)
        try:
            raw = urllib.request.urlopen(
                urllib.request.Request(u, headers=HQ_HEADERS), timeout=15).read().decode(
                'utf-8', 'ignore')
            page = json.loads(raw)
        except Exception:
            break
        if not page:
            break
        for r in page:
            sym = r.get('symbol')
            if not sym:
                continue
            m[sym] = {
                'trade': float(r['trade']) if r.get('trade') not in (None, '') else None,
                'chg': float(r['changepercent']) if r.get('changepercent') not in (None, '') else None,
                'amount_yi': round(float(r['amount']) / 1e8, 2) if r.get('amount') else None,
                'mktcap_yi': round(float(r['mktcap']) / 1e4, 1) if r.get('mktcap') else None,
                'turn': float(r['turnoverratio']) if r.get('turnoverratio') not in (None, '') else None,
            }
        p += 1
    json.dump(m, open(cache, 'w'), ensure_ascii=False)
    return m


def pick_best(stat_list):
    """同一票命中多个分组：取样本达标组里各指标的最高值，记录来源。"""
    res = {}
    for n in range(1, 8):
        res.update({'n%d' % n: None, 'w%d' % n: None, 'z%d' % n: None,
                    'src%d' % n: '', 'k%d' % n: None})
    for st, label, k in stat_list:
        for n in range(1, 8):
            if st['n%d' % n] >= MIN_N_STAT:
                if st['w%d' % n] is not None and (res['w%d' % n] is None or st['w%d' % n] > res['w%d' % n]):
                    res['w%d' % n] = st['w%d' % n]
                    res['n%d' % n] = st['n%d' % n]
                    res['src%d' % n] = label
                    res['k%d' % n] = k
                if st['z%d' % n] is not None and (res['z%d' % n] is None or st['z%d' % n] > res['z%d' % n]):
                    res['z%d' % n] = st['z%d' % n]
    return res


def main():
    run_d = None
    for a in __import__('sys').argv[1:]:
        if a.startswith('--date='):
            run_d = a[len('--date='):]
    days = trade_days()
    if run_d is None:
        run_d = days[-1]
    if run_d not in days:
        raise RuntimeError('运行日 %s 不在交易日历' % run_d)

    # 大盘多空
    bear = None
    try:
        gt = json.load(open('greentrend_%s.json' % run_d.replace('-', '')[4:]))
        bear = gt.get('market', {}).get('state') == '空头'
    except Exception:
        bear = False

    # 分组统计
    review = json.load(open(latest_review_fn()))
    gstats = main6_group_stats(review['records'])
    gstats.update(extra789_stats())
    save_kl_cache()

    # 当日 9 源并集
    picked = {}
    for pref, listkey, task in SOURCES:
        if task == 'T4' and not bear:
            continue  # V3瘦身：大盘多头期自动静默隐藏④逆势超跌，防接高位补跌飞刀
        fn = '%s_%s.json' % (pref, run_d.replace('-', '')[4:])
        if not os.path.exists(fn):
            continue
        d = json.load(open(fn))
        for h in d.get(listkey, []):
            sym = h['symbol']
            p = picked.setdefault(sym, {'name': h.get('name', ''), 'hits': []})
            p['hits'].append((task, h))

    hq = load_hq(run_d)
    rows = []
    for sym, p in picked.items():
        q = hq.get(sym, {})
        mc = q.get('mktcap_yi')
        if mc is None or not (MC_MIN <= mc <= MC_MAX):
            continue
        # 各命中分组的统计
        cand = []
        tasks = []
        for task, h in p['hits']:
            tasks.append(task)
            if task in MAIN6:
                k = (task, detail_key(hit_fields(task, h)))
            else:
                k = (task, detail_key({'task': task}))
            if k in gstats:
                cand.append((gstats[k], TASK_LABEL[task], k))
        best = pick_best(cand)
        row = {
            'name': p['name'], 'symbol': sym, 'code': sym[2:],
            'board': board_of(sym), 'tasks': sorted(set(tasks)),
            'task_labels': [TASK_LABEL[t] for t in sorted(set(tasks))],
            'cur': q.get('trade'), 'chg': q.get('chg'),
            'amount_yi': q.get('amount_yi'), 'mktcap_yi': mc, 'turn': q.get('turn'),
        }
        for n in range(1, 8):
            row['w%d' % n] = best['w%d' % n]
            row['z%d' % n] = best['z%d' % n]
            row['n%d' % n] = best['n%d' % n]
        rows.append(row)
        kk = best['k3'] or best['k5'] or best['k7'] or best['k1'] or (cand[0][2] if cand else None)
        e = RE.info(kk[0], kk[1], run_d) if kk else {'cur': None, 'oth': None,
                                                     'cur_w': None, 'cur_n': 0, 'oth_w': None, 'oth_n': 0}
        rows[-1].update({'env_cur': e['cur'], 'env_cur_w': e['cur_w'], 'env_cur_n': e['cur_n'],
                         'env_oth': e['oth'], 'env_oth_w': e['oth_w']})

    # 排序
    if bear:
        rows.sort(key=lambda x: -(x['amount_yi'] or 0))
    else:
        rows.sort(key=lambda x: (-(x['w3'] or -1), -(x['w1'] or -1), -(x['amount_yi'] or 0)))

    # 股性（近130日触板，惰性导入避免循环依赖）
    import stock_dna as DNA
    DNA.ensure_fresh([x['symbol'] for x in rows], run_d)
    _bp_map = BP.compute_for_symbols({x['symbol']: (x['tasks'][0] if x.get('tasks') else 'T1') for x in rows}, run_d=run_d)
    for x in rows:
        x['dna'] = DNA.dna_info(x['symbol'])
        x['bp'] = _bp_map.get(x['symbol'])

    cards = build_cards(rows)
    html = render(run_d, bear, rows, cards, len(picked))
    mmdd = run_d.replace('-', '')[4:]
    open('高胜率总表_%s.html' % mmdd, 'w', encoding='utf-8').write(html)
    json.dump({
        'date': run_d, 'bear': bear, 'n_picked': len(picked),
        'mktcap_range': [MC_MIN, MC_MAX], 'n_rows': len(rows),
        'cards': cards, 'rows': rows,
    }, open('winner_pool_%s.json' % mmdd, 'w'), ensure_ascii=False, indent=1)
    print('生成 高胜率总表_%s.html | 9源并集 %d 只 | 市值30-80亿 %d 只 | 大盘%s'
          % (mmdd, len(picked), len(rows), '空头' if bear else '非空头'))


def build_cards(rows):
    specs = []
    for n in (1, 3, 5, 7):
        specs.append(('T+%d 胜率最高' % n, 'w%d' % n, 'n%d' % n))
    for n in (1, 3, 5, 7):
        specs.append(('T+%d 涨停率最高' % n, 'z%d' % n, 'n%d' % n))
    cards = []
    for title, vk, nk in specs:
        cand = [x for x in rows if x[vk] is not None and x[nk] is not None and x[nk] >= MIN_N_CARD]
        if cand:
            top = max(cand, key=lambda x: x[vk])
            cards.append({'title': title, 'name': top['name'], 'code': top['code'],
                          'value': top[vk], 'n': top[nk]})
        else:
            cards.append({'title': title, 'name': None, 'code': None, 'value': None, 'n': None})
    return cards


_DNA_CLS = {'高活跃': 'dha', '活跃': 'dac', '一般': 'dno', '冷门': 'dcd'}


def _dna_cell(x):
    d = x.get('dna') or {}
    if d.get('count') is None:
        return '<span class="n">—</span>'
    return ('<b class="%s">%s</b><span class="n">触板 %d 次</span>'
            % (_DNA_CLS.get(d['label'], 'dno'), d['label'], d['count']))


def _env_cell(x):
    cur, oth = x.get('env_cur'), x.get('env_oth')
    w, n = x.get('env_cur_w'), x.get('env_cur_n') or 0
    ow = x.get('env_oth_w')
    if w is None:
        return '<b class="envcur">%s —</b><span class="n">%s %s</span>' % (
            cur or '', oth or '', ('%.1f%%' % ow) if ow is not None else '—')
    return '<b class="envcur">%s %.1f%%</b><span class="n">n=%d · %s %s</span>' % (
        cur, w, n, oth, ('%.1f%%' % ow) if ow is not None else '—')


def _f(v, nd=1, suf=''):
    return ('%.' + str(nd) + 'f' + suf) % v if v is not None else '—'


def render(run_d, bear, rows, cards, n_picked):
    warn = ''
    if bear:
        warn = ('<div class="warn"><b>⚠️ 大盘空头：上证收盘低于 20 日均线。</b>'
                '名单仅作形态研究，建议观望/轻仓；主表已按成交额降序。</div>')

    card_html = ''.join(
        '<div class="mini"><div class="mt">%s</div>'
        '<div class="mv">%s</div><div class="mc">%s</div><div class="mn">%s</div></div>'
        % (c['title'],
           ('%.1f%%' % c['value']) if c['value'] is not None else '—',
           ('%s %s' % (c['name'], c['code'])) if c['name'] else '暂无达标样本',
           ('n=%d' % c['n']) if c['n'] else '样本不足')
        for c in cards)

    trs = []
    for i, x in enumerate(rows, 1):
        chg = x['chg']
        cc = 'up' if (chg or 0) > 0 else 'down' if (chg or 0) < 0 else ''
        stat_tds = []
        for n in range(1, 8):
            stat_tds.append('<td class="w">%s</td>' % _f(x['w%d' % n]))
            stat_tds.append('<td>%s</td>' % (_f(x['z%d' % n]) if x['z%d' % n] is not None else '—'))
        trs.append(
            '<tr><td class="idx">%d</td><td class="name">%s</td><td class="code">%s</td>'
            '<td>%s</td><td class="tl">%s</td><td class="dnacell">%s</td><td>%s</td><td class="%s">%s</td>%s'
            '<td>%s</td><td>%s</td>'
            '%s'
            '<td class="envcell">%s</td></tr>'
            % (i, x['name'], x['code'], x['board'], '、'.join(x['task_labels']),
               _dna_cell(x), _f(x['cur'], 2), cc, ('%+.2f%%' % chg) if chg is not None else '—', BP.html_td(x.get('bp')),
               _f(x['amount_yi'], 2), _f(x['mktcap_yi'], 1),
               ''.join(stat_tds), _env_cell(x)))
    body = ''.join(trs) if trs else (
        '<tr class="empty"><td colspan="26">今日无市值 30-80 亿的入选标的。</td></tr>')

    tpl = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>高胜率总表 __RUN__</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
background:#f4f6fa;color:#22303f;line-height:1.5;padding:20px}
.wrap{max-width:1200px;margin:0 auto}
header{background:linear-gradient(135deg,#16233a,#243b5e);color:#fff;border-radius:14px;
padding:24px 28px;margin-bottom:16px}
header h1{font-size:22px;margin-bottom:6px}
header .sub{color:#b9c8de;font-size:13px}
.warn{background:#fdecec;border:1px solid #f3b9b9;color:#a12727;border-radius:10px;
padding:14px 18px;font-size:14px;margin-bottom:16px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:18px}
.mini{background:#fff;border-radius:12px;padding:16px;box-shadow:0 2px 10px rgba(20,40,70,.06)}
.mini .mt{font-size:12px;color:#7c8da0;margin-bottom:8px}
.mini .mv{font-size:24px;font-weight:700;color:#c0392b}
.mini .mc{font-size:13px;font-weight:600;color:#1c3d63;margin-top:6px}
.mini .mn{font-size:11px;color:#9aa7b5;margin-top:3px}
.card{background:#fff;border-radius:14px;padding:22px;box-shadow:0 2px 12px rgba(20,40,70,.06)}
.card h2{font-size:16px;color:#1c3d63;margin-bottom:14px;display:flex;gap:8px;align-items:center}
.card h2::before{content:"";width:4px;height:18px;background:#2f6fed;border-radius:2px}
.table-scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th,td{padding:9px 8px;text-align:center;white-space:nowrap;border-bottom:1px solid #eef1f5}
th{background:#f0f4fa;color:#4a607a;font-weight:600;font-size:12px}
td.name{font-weight:600;text-align:left}td.code{color:#5a6b7d;font-family:monospace}
td.idx{color:#9aa7b5}td.tl{white-space:normal;min-width:80px;text-align:left}
td.envcell{white-space:nowrap}.envcur{color:#1c3d63;font-size:13px}
.nmine{display:block;font-size:11px;color:#8a99a8}
td.dnacell{white-space:normal;min-width:64px;vertical-align:middle}
.dha{color:#c0392b}.dac{color:#d97a1b}.dno{color:#5a6b7d}.dcd{color:#8a99a8}
td.w{color:#c0392b;font-weight:600}
.up{color:#c0392b;font-weight:600}.down{color:#1a8754;font-weight:600}
tr.empty td{color:#9aa7b5;padding:18px}
.notes{font-size:12.5px;color:#5a6b7d;line-height:1.9;margin-top:16px}
.notes li{margin-left:18px;margin-bottom:6px}
footer{text-align:center;color:#a3b0bf;font-size:12px;margin:22px 0 8px}
@media(max-width:760px){body{padding:12px}.kpis{grid-template-columns:repeat(2,1fr)}}
</style></head><body><div class="wrap">
<header><h1>高胜率总表 · __RUN__</h1>
<div class="sub">9 大模型选票并集 · 仅总市值 30-80 亿 · 形态分组 T+1 至 T+7 每日胜率与涨停率</div></header>
__WARN__
<div class="kpis">__CARDS__</div>
<div class="card"><h2>完整主表（9 源并集 __NP__ 只，市值过滤后 __NR__ 只）</h2>
<div class="table-scroll"><table>
<tr><th>#</th><th>名称</th><th>代码</th><th>所属板</th><th>命中模型</th><th>股性</th><th>现价</th><th>当日涨跌</th><th>参考买点 / 5日线·前板均价</th>
<th>成交额(亿)</th><th>市值(亿)</th>
<th>T+1胜率</th><th>T+1涨停率</th><th>T+2胜率</th><th>T+2涨停率</th>
<th>T+3胜率</th><th>T+3涨停率</th><th>T+4胜率</th><th>T+4涨停率</th>
<th>T+5胜率</th><th>T+5涨停率</th><th>T+6胜率</th><th>T+6涨停率</th>
<th>T+7胜率</th><th>T+7涨停率</th><th>当前环境T+3胜率</th></tr>
__BODY__</table></div>
<ul class="notes">
<li>胜率/涨停率为该票所属<b>细分形态分组的全历史滚动统计</b>，每日随 daily_review 自动更新；同票命中多模型时取样本达标组的最高值，样本量 n 见小卡。</li>
<li>涨停指当日<b>最高价触及涨停价（含炸板）</b>，非收盘封板；T+N 以入选日收盘为基准、T+1 起算，T+1 至 T+7 为持有到对应交易日的累计。</li>
<li>「股性」＝近 130 个交易日盘中最高价触及涨停价的次数（含炸板，按日 K 现算）；高活跃≥5、活跃 2-4、一般 1、冷门 0。可用于次日高开时对照：高活跃票历史上更易被反复点火，冷门票高开更需谨慎，均不构成必然延续。</li>
<li><b>「当前环境T+3胜率」</b>：把同一形态的历史样本按<b>入选日上证收盘 vs MA20</b> 分成多头/空头两套，黑体＝当前环境、灰字＝反向环境。同一形态在两个环境里可能差 20 个百分点以上（如 ①绿柱2天·稳步 多头 74.0%、空头 46.0%），用它对照右列的「全历史胜率」判断是否环境错配。</li>
<li>⑦平台/⑧蛰伏/⑨九转历史信号少，按模型整体组统计，样本不足处显示"—"，不硬凑百分比。</li>
<li>客观技术形态统计，不构成任何买入或卖出建议；实际买入（尤其高开）成本与回测基准存在差异。</li>
</ul></div>
<footer>技术形态研究 · 滚动回测 · 客观记录</footer>
</div></body></html>"""
    return (tpl.replace('__RUN__', run_d).replace('__WARN__', warn)
            .replace('__CARDS__', card_html).replace('__NP__', str(n_picked))
            .replace('__NR__', str(len(rows))).replace('__BODY__', body))


if __name__ == '__main__':
    main()
