# -*- coding: utf-8 -*-
"""A股 T+1 真实进出场决策 & 09:25 集合竞价价格套路回测系统。

输出：
  - t1_auction_bt.json              供 09:26 集合竞价脚本动态读取真实分档胜率、吃面率与推荐卖点
  - T1进出场与竞价套路回测_MMDD.html  纯静态可视化回测报告（对比账面vs实盘、6大竞价区间、5种T+1出场规则）

核心口径：
  1) 严格遵守 A 股 T+1 交易制度：D0 收盘选出信号 -> D1 09:25 集合竞价开盘价买入（一字涨停开盘单列为不可买对照）
     -> D1 当日不可卖出（统计日内封板率与高开低走大面率）-> 最早 D2 集合竞价/盘中/收盘或 D3~D5 离场；
  2) 零未来函数：涨停基因（近 60 日涨停次数 zt60）与大盘多空状态（上证 vs MA20）均严格截至 D0 收盘计算，
     确保与次日 09:26 实盘盘前可获知的信息完全一致；
  3) 策略分族：拆分为「趋势回踩族（①②③④⑦⑩）」与「涨停接力/量能族（⑤⑥核心档/⑧⑨/放量/埋伏）」，
     分别识别各自最优的 09:25 开盘价格区间与配套 T+1 止盈止损规则。
客观历史回测统计，不构成任何买卖建议。
"""
import json
import os
import statistics
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal, ROUND_HALF_UP

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import date_utils as DU
import regime_env as RE

HDR = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://finance.sina.com.cn'}
KCACHE_FN = 'profile_kline_cache.json'
OUT_JSON = 't1_auction_bt.json'

# (文件前缀, 任务编号, 列表字段, 策略族)
SOURCES = [
    ('greentrend',     'T1',  'hits',  'TREND'),
    ('longgreen',      'T2',  'hits',  'TREND'),
    ('wave_descent',   'T3',  'hits',  'TREND'),
    ('oversold',       'T4',  'items', 'TREND'),
    ('platform_pb',    'T7',  'hits',  'TREND'),
    ('near_zero',      'T10', 'hits',  'TREND'),
    ('first_zt_pb',    'T5',  'hits',  'MOMENTUM'),
    ('reversal',       'T6',  'hits',  'MOMENTUM'),
    ('dormant',        'T8',  'hits',  'MOMENTUM'),
    ('cons9',          'T9',  'hits',  'MOMENTUM'),
    ('volume_surge_sh','VS',  'hits',  'MOMENTUM'),
]

TASK_LABEL = {
    'T1': '①绿柱趋势', 'T2': '②长绿柱转红', 'T3': '③峰谷回落', 'T4': '④超跌回踩',
    'T5': '⑤首板回踩', 'T6': '⑥破位反包(核心)', 'T7': '⑦平台回踩', 'T8': '⑧地量放量',
    'T9': '⑨首板洗盘', 'T10': '⑩绿柱贴零轴', 'VS': '沪主板1.3倍放量', 'HW': '高胜率埋伏',
}

FAMILY_LABEL = {
    'ALL': '全部选股信号',
    'TREND': '趋势回踩族（①②③④⑦⑩）',
    'MOMENTUM': '涨停接力与放量族（⑤⑥⑧⑨+放量+埋伏）',
}

GAP_BANDS = [
    ('DEEP_LOW',  '深低开 (< -3.0%)',          -999.0, -3.0),
    ('MILD_LOW',  '微绿分歧 (-3.0% ~ -0.5%)',   -3.0,  -0.5),
    ('FLAT',      '平开蓄势 (-0.5% ~ +1.0%)',   -0.5,   1.0),
    ('MILD_HIGH', '温和偏强 (+1.0% ~ +3.0%)',    1.0,   3.0),
    ('GOLD_HIGH', '强势攻击 (+3.0% ~ +6.5%)',    3.0,   6.5),
    ('OVERHEAT',  '过热高开 (+6.5% ~ 未封板)',   6.5,  99.0),
]

EXIT_KEYS = [
    ('s1', 'S1 隔日竞价落袋（封板留断板）'),
    ('s2', 'S2 隔日冲高+4%止盈 / 低开-3%截断'),
    ('s3', 'S3 隔日收盘无条件平仓'),
    ('s4', 'S4 T+3波段持有（D2破-5%止损）'),
    ('s5', 'S5 MA5均线移动止盈（最长T+5）'),
]


def is_20pct(sym):
    return sym.startswith(('sh688', 'sh689', 'sz300', 'sz301', 'sz302'))


def limit_price(prev_c, sym):
    mult = 1.20 if is_20pct(sym) else 1.10
    return float(Decimal(str(prev_c * mult)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def fetch_ohlcv(sym, n=260):
    url = ('https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData'
           '?symbol=%s&scale=240&ma=no&datalen=%d' % (sym, n))
    for _ in range(3):
        try:
            req = urllib.request.Request(url, headers=HDR)
            raw = urllib.request.urlopen(req, timeout=15).read().decode('utf-8', 'ignore')
            arr = json.loads(raw)
            if arr and len(arr) >= 25:
                return sym, [{
                    'day': x['day'][:10],
                    'open': float(x['open']),
                    'high': float(x['high']),
                    'low': float(x['low']),
                    'close': float(x['close']),
                    'volume': float(x['volume']),
                } for x in arr]
        except Exception:
            time.sleep(0.35)
    return sym, None


def ensure_klines(syms, latest_d):
    kc = {}
    if os.path.exists(KCACHE_FN):
        try:
            kc = json.load(open(KCACHE_FN, encoding='utf-8'))
        except Exception:
            kc = {}
    need = [s for s in syms if s not in kc or not kc[s]
            or 'open' not in kc[s][-1] or kc[s][-1]['day'][:10] < latest_d]
    if need:
        print('[t1-bt] 并发补齐 %d 只个股 OHLC 日K...' % len(need), flush=True)
        done = 0
        with ThreadPoolExecutor(max_workers=10) as ex:
            futs = {ex.submit(fetch_ohlcv, s, 260): s for s in need}
            for f in as_completed(futs):
                s, arr = f.result()
                done += 1
                if arr:
                    kc[s] = arr
                if done % 200 == 0 or done == len(need):
                    print('  进度 %d/%d' % (done, len(need)), flush=True)
        json.dump(kc, open(KCACHE_FN, 'w', encoding='utf-8'), ensure_ascii=False)
    return kc


def collect_signals(max_date):
    sigs = []
    seen = set()
    for pref, tk, lkey, fam in SOURCES:
        for d_str, _mm, fp in DU.list_dated_jsons(pref, min_date='2026-11-03', max_date=max_date):
            try:
                d = json.load(open(fp, encoding='utf-8'))
            except Exception:
                continue
            for x in d.get(lkey, []) or []:
                # 模型⑥仅纳入深跌核心档（剔除回测已证伪的浅跌观察档）
                if tk == 'T6' and x.get('tier') and x.get('tier') != '核心档':
                    continue
                sym = x.get('symbol') or x.get('sym')
                if not sym:
                    c = str(x.get('code', ''))
                    if len(c) == 6 and c.isdigit():
                        sym = ('sh' if c.startswith('6') else 'sz') + c
                if not sym or sym.startswith('bj'):
                    continue
                key = (d_str, tk, sym)
                if key in seen:
                    continue
                seen.add(key)
                sigs.append({'date': d_str, 'task': tk, 'family': fam,
                             'symbol': sym, 'name': x.get('name', sym)})

    for d_str, _mm, fp in DU.list_dated_jsons('高胜率埋伏', min_date='2026-11-03', max_date=max_date):
        try:
            d = json.load(open(fp, encoding='utf-8'))
        except Exception:
            continue
        for pi in range(7):
            for x in d.get('part%d' % pi, []) or []:
                c = str(x.get('code', ''))
                if len(c) != 6 or not c.isdigit():
                    continue
                sym = ('sh' if c.startswith('6') else 'sz') + c
                key = (d_str, 'HW', sym)
                if key in seen or sym.startswith('bj'):
                    continue
                seen.add(key)
                sigs.append({'date': d_str, 'task': 'HW', 'family': 'MOMENTUM',
                             'symbol': sym, 'name': x.get('name', sym)})
    return sigs


def classify_gap_band(gap, is_oneword):
    if is_oneword:
        return 'ONEWORD', '一字涨停开盘 (不可买对照)'
    for b_id, b_lab, lo, hi in GAP_BANDS:
        if lo <= gap < hi:
            return b_id, b_lab
    return 'OVERHEAT', '过热高开 (+6.5% ~ 未封板)'


def simulate_trade(sig, kl, mkt_state):
    days = [b['day'][:10] for b in kl]
    d0 = sig['date']
    if d0 not in days:
        return None
    i = days.index(d0)
    # 至少需要 D1（买入日）与 D2（首个可卖出日）两根后续 K 线才能评估真实 T+1 进出场
    if i + 2 >= len(kl) or i < 5:
        return None

    c0 = float(kl[i]['close'])
    if c0 <= 0:
        return None

    b1 = kl[i + 1]
    o1, h1, l1, c1 = float(b1['open']), float(b1['high']), float(b1['low']), float(b1['close'])
    if o1 <= 0:
        return None

    sym = sig['symbol']
    lp1 = limit_price(c0, sym)
    gap = (o1 / c0 - 1.0) * 100.0
    is_oneword = o1 >= lp1 - 1e-6
    band_id, band_lab = classify_gap_band(gap, is_oneword)

    # 严格截至 D0 的近 60 日涨停基因（零未来函数）
    th = 19.6 if is_20pct(sym) else 9.8
    zt60 = 0
    for k in range(max(1, i - 59), i + 1):
        pc = float(kl[k - 1]['close'])
        if pc > 0 and (float(kl[k]['close']) / pc - 1.0) * 100.0 >= th:
            zt60 += 1
    gene = '强基因(≥3板)' if zt60 >= 3 else ('有基因(1-2板)' if zt60 >= 1 else '无基因(0板)')

    # 账面收益（D0 收盘基准，用于量化与实盘的偏差）
    paper_d1 = (c1 / c0 - 1.0) * 100.0
    paper_d2 = (float(kl[i + 2]['close']) / c0 - 1.0) * 100.0
    paper_d3 = (float(kl[i + 3]['close']) / c0 - 1.0) * 100.0 if (i + 3 < len(kl)) else None

    # D1 日内表现（T+1 当天无法卖出，衡量追高吃面风险与当日封板率）
    d1_intra = (c1 / o1 - 1.0) * 100.0
    d1_sealed = c1 >= lp1 - 1e-6
    d1_touch_zt = h1 >= lp1 - 1e-6
    d1_trap = (d1_intra <= -4.0) or (gap >= 3.0 and c1 < c0)

    # 连板晋级链定位：若 D1 封死涨停，持有至断板日
    hold_k = i + 1
    while hold_k + 1 < len(kl):
        prev_ck = float(kl[hold_k - 1]['close'])
        ck = float(kl[hold_k]['close'])
        if ck >= limit_price(prev_ck, sym) - 1e-6:
            hold_k += 1
        else:
            break

    # S1: 隔日竞价落袋（D1 封板则留到断板次日开盘，未封板则 D2 09:25 开盘卖）
    s1_idx = min(hold_k, len(kl) - 1) if hold_k > i + 1 else (i + 2)
    s1_px = float(kl[s1_idx]['open']) if hold_k > i + 1 else float(kl[i + 2]['open'])
    # 若 hold_k 推进到了断板当日（该日收盘未封板），实际应在断板日盘中或次日卖出；
    # 实盘标准「断板日竞价不封即走 / 炸板走」用断板日开盘与收盘均值近似，未封板直接取 D2 开盘
    if hold_k > i + 1:
        s1_px = (float(kl[s1_idx]['open']) + float(kl[s1_idx]['close'])) / 2.0
    s1_ret = (s1_px / o1 - 1.0) * 100.0

    # S2: 隔日冲高 +4% 挂单止盈 / D2 低开 -3% 竞价截断
    b2 = kl[i + 2]
    o2, h2, c2 = float(b2['open']), float(b2['high']), float(b2['close'])
    if d1_sealed:
        s2_ret = s1_ret
    else:
        if o2 <= o1 * 0.97:
            s2_px = o2
        elif o2 >= o1 * 1.04:
            s2_px = o2
        elif h2 >= o1 * 1.04:
            s2_px = o1 * 1.04
        else:
            s2_px = c2
        s2_ret = (s2_px / o1 - 1.0) * 100.0

    # S3: 隔日收盘无条件平仓
    s3_ret = (c2 / o1 - 1.0) * 100.0

    # S4: T+3 波段持有（D2 收盘跌超 -5% 保护止损，否则拿满 D3 收盘）
    s4_ret = None
    if i + 3 < len(kl):
        c3 = float(kl[i + 3]['close'])
        s4_px = c2 if c2 <= o1 * 0.95 else c3
        s4_ret = (s4_px / o1 - 1.0) * 100.0

    # S5: MA5 趋势移动止盈（D2 起跌破 MA5 且未封板即收盘离场，最长拿到 D5）
    s5_px = c2
    max_m = min(i + 5, len(kl) - 1)
    for m in range(i + 2, max_m + 1):
        cm = float(kl[m]['close'])
        pcm = float(kl[m - 1]['close'])
        if cm >= limit_price(pcm, sym) - 1e-6:
            s5_px = cm
            continue
        ma5_m = sum(float(kl[x]['close']) for x in range(m - 4, m + 1)) / 5.0
        s5_px = cm
        if cm < ma5_m:
            break
    s5_ret = (s5_px / o1 - 1.0) * 100.0

    return {
        'date': d0, 'task': sig['task'], 'family': sig['family'],
        'symbol': sym, 'name': sig['name'], 'state': mkt_state or '未知',
        'zt60': zt60, 'gene': gene,
        'gap': round(gap, 2), 'band_id': band_id, 'band_lab': band_lab,
        'tradable': not is_oneword,
        'paper_d1': round(paper_d1, 2), 'paper_d2': round(paper_d2, 2),
        'paper_d3': round(paper_d3, 2) if paper_d3 is not None else None,
        'd1_intra': round(d1_intra, 2), 'd1_sealed': d1_sealed,
        'd1_touch_zt': d1_touch_zt, 'd1_trap': d1_trap,
        's1': round(s1_ret, 2), 's2': round(s2_ret, 2), 's3': round(s3_ret, 2),
        's4': round(s4_ret, 2) if s4_ret is not None else None,
        's5': round(s5_ret, 2),
    }


def summarize_bucket(rows):
    n = len(rows)
    if n == 0:
        return {'n': 0}
    out = {
        'n': n,
        'avg_gap': round(sum(r['gap'] for r in rows) / n, 2),
        'seal_rate': round(100.0 * sum(1 for r in rows if r['d1_sealed']) / n, 1),
        'touch_rate': round(100.0 * sum(1 for r in rows if r['d1_touch_zt']) / n, 1),
        'trap_rate': round(100.0 * sum(1 for r in rows if r['d1_trap']) / n, 1),
        'd1_intra_avg': round(sum(r['d1_intra'] for r in rows) / n, 2),
    }
    best_k, best_avg = 's2', -999.0
    for ek, elab in EXIT_KEYS:
        vals = [r[ek] for r in rows if r.get(ek) is not None]
        if vals:
            w = round(100.0 * sum(1 for v in vals if v > 0) / len(vals), 1)
            av = round(sum(vals) / len(vals), 2)
            md = round(statistics.median(vals), 2)
            out[ek + '_n'] = len(vals)
            out[ek + '_win'] = w
            out[ek + '_avg'] = av
            out[ek + '_med'] = md
            if len(vals) >= 5 and av > best_avg:
                best_avg = av
                best_k = ek
        else:
            out[ek + '_n'] = 0
            out[ek + '_win'] = None
            out[ek + '_avg'] = None
            out[ek + '_med'] = None
    out['best_exit_key'] = best_k
    out['best_exit_name'] = dict(EXIT_KEYS)[best_k]
    out['best_win'] = out.get(best_k + '_win')
    out['best_avg'] = out.get(best_k + '_avg')
    return out


def build_decision_rules(tradable_rows):
    """为 09:26 preopen_auction.py 生成每个（策略族 × 竞价档位 × 有无涨停基因）的实证决策查表。"""
    rules = {}
    for fam in ('ALL', 'TREND', 'MOMENTUM'):
        f_rows = tradable_rows if fam == 'ALL' else [r for r in tradable_rows if r['family'] == fam]
        rules[fam] = {}
        for b_id, b_lab, _, _ in GAP_BANDS:
            b_rows = [r for r in f_rows if r['band_id'] == b_id]
            st_all = summarize_bucket(b_rows)
            st_gene = summarize_bucket([r for r in b_rows if r['zt60'] >= 1])
            st_nogene = summarize_bucket([r for r in b_rows if r['zt60'] == 0])

            # 实证动作判定
            av = st_all.get('s2_avg')
            wn = st_all.get('s2_win')
            trap = st_all.get('trap_rate') or 0
            if st_all.get('n', 0) < 5:
                action = '样本积累中'
            elif (av is not None and av <= -0.5) or (trap >= 38.0 and (wn or 0) < 48.0):
                action = '放弃/防诱多吃面'
            elif (wn or 0) >= 55.0 and (av or 0) >= 0.6:
                action = '重点参与'
            elif (av or 0) > 0:
                action = '择强观察'
            else:
                action = '谨慎轻仓'

            rules[fam][b_id] = {
                'band_label': b_lab,
                'action': action,
                'all': st_all,
                'with_gene': st_gene,
                'no_gene': st_nogene,
            }
    return rules


def _fmt(v, suf='', plus=False):
    if v is None:
        return '—'
    fmt = ('%+.2f' if plus else '%.1f') if isinstance(v, float) else '%s'
    return (fmt % v) + suf


def render_html(run_d, total_sigs, tradable, oneword, summary_data):
    ov = summary_data['overall_tradable']
    ow = summary_data['oneword_control']
    paper = summary_data['paper_vs_real']

    kpis = ''.join([
        '<div class="kpi"><div class="kv">%d</div><div class="kt">已到期T+1回测样本</div></div>' % len(tradable),
        '<div class="kpi"><div class="kv">%s</div><div class="kt">S2实盘冲高止盈胜率</div></div>' % _fmt(ov.get('s2_win'), '%'),
        '<div class="kpi"><div class="kv">%s</div><div class="kt">S2单笔平均净收益</div></div>' % _fmt(ov.get('s2_avg'), '%', True),
        '<div class="kpi"><div class="kv">%s</div><div class="kt">D1当日封板率 / 大面率</div></div>'
        % ('%s / %s' % (_fmt(ov.get('seal_rate'), '%'), _fmt(ov.get('trap_rate'), '%'))),
    ])

    # 表1：账面回测 vs T+1 实盘开盘买入对比
    p_html = (
        '<table><tr><th>对比口径</th><th>样本数</th><th>持有至D2收盘胜率</th><th>D2平均收益</th>'
        '<th>持有至D3收盘胜率</th><th>D3平均收益</th><th>口径差异本质</th></tr>'
        '<tr><td class="tl"><b>旧账面口径</b>（按 D0 收盘价买入，含一字板）</td><td>%d</td>'
        '<td>%s</td><td class="%s">%s</td><td>%s</td><td class="%s">%s</td>'
        '<td class="tl">包含次日跳空高开溢价与买不进的一字板，高估真实收益</td></tr>'
        '<tr class="hi"><td class="tl"><b>实盘可执行口径</b>（D1 09:25 竞价开盘买，剔一字）</td><td>%d</td>'
        '<td><b>%s</b></td><td class="%s"><b>%s</b></td><td><b>%s</b></td><td class="%s"><b>%s</b></td>'
        '<td class="tl">扣除次日竞价高开成本、严格受 T+1 当日锁仓约束的真实基准</td></tr>'
        '<tr><td class="tl"><b>叠加S2竞价优选后</b>（剔深低开与无基因过热高开 + S2止盈）</td><td>%d</td>'
        '<td class="up"><b>%s</b></td><td class="up"><b>%s</b></td><td>—</td><td>—</td>'
        '<td class="tl">用 09:25 竞价过滤证伪票 + D2 挂单冲高止盈后的策略净表现</td></tr></table>'
        % (
            paper['all_n'],
            _fmt(paper['paper_d2_win'], '%'), 'up' if (paper['paper_d2_avg'] or 0) > 0 else 'down', _fmt(paper['paper_d2_avg'], '%', True),
            _fmt(paper['paper_d3_win'], '%'), 'up' if (paper['paper_d3_avg'] or 0) > 0 else 'down', _fmt(paper['paper_d3_avg'], '%', True),
            len(tradable),
            _fmt(ov.get('s3_win'), '%'), 'up' if (ov.get('s3_avg') or 0) > 0 else 'down', _fmt(ov.get('s3_avg'), '%', True),
            _fmt(ov.get('s4_win'), '%'), 'up' if (ov.get('s4_avg') or 0) > 0 else 'down', _fmt(ov.get('s4_avg'), '%', True),
            paper['filtered_n'], _fmt(paper['filtered_s2_win'], '%'), _fmt(paper['filtered_s2_avg'], '%', True),
        )
    )

    # 表2：5 种 T+1 卖出规则横向对比
    exit_trs = []
    for ek, elab in EXIT_KEYS:
        av = ov.get(ek + '_avg')
        wn = ov.get(ek + '_win')
        md = ov.get(ek + '_med')
        is_best = (ek == ov.get('best_exit_key'))
        exit_trs.append(
            '<tr%s><td class="tl"><b>%s</b>%s</td><td>%d</td><td class="%s"><b>%s</b></td>'
            '<td class="%s"><b>%s</b></td><td>%s</td></tr>'
            % (' class="hi"' if is_best else '', elab,
               ' <span class="tag-best">全样本最优</span>' if is_best else '',
               ov.get(ek + '_n', 0),
               'up' if (wn or 0) >= 50 else 'down', _fmt(wn, '%'),
               'up' if (av or 0) > 0 else 'down', _fmt(av, '%', True),
               _fmt(md, '%', True))
        )

    # 表3：09:25 集合竞价 6 大开盘价格区间套路表（分策略族）
    fam_blocks = []
    for fam in ('ALL', 'TREND', 'MOMENTUM'):
        f_rules = summary_data['decision_rules'][fam]
        trs = []
        for b_id, b_lab, _, _ in GAP_BANDS:
            info = f_rules[b_id]
            st = info['all']
            sg = info['with_gene']
            sng = info['no_gene']
            if st.get('n', 0) == 0:
                trs.append('<tr><td class="tl">%s</td><td>0</td><td colspan="8" class="na">暂无历史样本</td></tr>' % b_lab)
                continue
            act = info['action']
            act_cls = 'act-ok' if act == '重点参与' else ('act-no' if '放弃' in act else 'act-mid')
            trs.append(
                '<tr><td class="tl"><b>%s</b></td><td>%d</td>'
                '<td><span class="%s">%s</span></td>'
                '<td class="up">%s</td><td class="down">%s</td>'
                '<td class="%s"><b>%s</b> (%s)</td>'
                '<td class="%s">%s (%s)</td>'
                '<td>%s (n=%d)</td><td>%s (n=%d)</td>'
                '<td class="tl">%s</td></tr>'
                % (
                    b_lab, st['n'], act_cls, act,
                    _fmt(st.get('seal_rate'), '%'), _fmt(st.get('trap_rate'), '%'),
                    'up' if (st.get('s2_win') or 0) >= 50 else 'down', _fmt(st.get('s2_win'), '%'), _fmt(st.get('s2_avg'), '%', True),
                    'up' if (st.get('s4_win') or 0) >= 50 else 'down', _fmt(st.get('s4_win'), '%'), _fmt(st.get('s4_avg'), '%', True),
                    _fmt(sg.get('s2_win'), '%'), sg.get('n', 0),
                    _fmt(sng.get('s2_win'), '%'), sng.get('n', 0),
                    st.get('best_exit_name', '—').split(' ')[0] + ' ' + st.get('best_exit_name', '—').split(' ')[1]
                )
            )
        if fam == 'ALL' and ow.get('n', 0) > 0:
            trs.append(
                '<tr class="muted"><td class="tl">一字涨停开盘 (对照·不可买)</td><td>%d</td>'
                '<td><span class="act-no">放弃排单</span></td>'
                '<td>%s</td><td class="down">%s</td>'
                '<td colspan="5" class="tl">其中 %s 盘中炸板（凡能排单买进者全部成交在炸板日，S3次日平均 %s）</td></tr>'
                % (ow['n'], _fmt(ow.get('seal_rate'), '%'), _fmt(ow.get('trap_rate'), '%'),
                   _fmt(100.0 - (ow.get('seal_rate') or 0), '%'), _fmt(ow.get('broken_s3_avg'), '%', True))
            )
        fam_blocks.append(
            '<div class="subblk"><h3>◆ %s</h3><div class="table-scroll"><table>'
            '<tr><th>09:25 竞价开盘区间</th><th>样本</th><th>竞价实证结论</th><th>D1封板率</th><th>D1大面率</th>'
            '<th>S2冲高止盈胜率(均值)</th><th>S4 T+3波段胜率(均值)</th>'
            '<th>有涨停基因S2胜率</th><th>无基因冷门S2胜率</th><th>推荐T+1卖法</th></tr>'
            '%s</table></div></div>' % (FAMILY_LABEL[fam], ''.join(trs))
        )

    # 表4：各模型独立 T+1 实盘表现排行
    tk_trs = []
    for tk, st in sorted(summary_data['by_task'].items(), key=lambda kv: -(kv[1].get('s2_avg') or -99)):
        if st.get('n', 0) == 0:
            continue
        tk_trs.append(
            '<tr><td class="tl"><b>%s</b></td><td>%d</td>'
            '<td class="%s"><b>%s</b></td><td class="%s">%s</td>'
            '<td class="%s">%s</td><td class="%s">%s</td>'
            '<td class="up">%s</td><td class="down">%s</td>'
            '<td class="tl">%s</td></tr>'
            % (
                TASK_LABEL.get(tk, tk), st['n'],
                'up' if (st.get('s2_win') or 0) >= 50 else 'down', _fmt(st.get('s2_win'), '%'),
                'up' if (st.get('s2_avg') or 0) > 0 else 'down', _fmt(st.get('s2_avg'), '%', True),
                'up' if (st.get('s4_win') or 0) >= 50 else 'down', _fmt(st.get('s4_win'), '%'),
                'up' if (st.get('s4_avg') or 0) > 0 else 'down', _fmt(st.get('s4_avg'), '%', True),
                _fmt(st.get('seal_rate'), '%'), _fmt(st.get('trap_rate'), '%'),
                st.get('best_exit_name', '—')
            )
        )

    return """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>A股 T+1 真实进出场与 09:25 竞价套路回测 · %(date)s</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f4f6fa;color:#1e293b;line-height:1.55;padding:20px}
.wrap{max-width:1280px;margin:0 auto}
header{background:linear-gradient(135deg,#0f172a,#1e3a5f);color:#fff;border-radius:14px;padding:24px 28px;margin-bottom:16px}
header h1{font-size:22px;margin-bottom:6px}header .sub{color:#cbd5e1;font-size:13px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:18px}
.kpi{background:#fff;border-radius:12px;padding:16px;text-align:center;box-shadow:0 2px 10px rgba(15,23,42,.06)}
.kpi .kv{font-size:25px;font-weight:800;color:#1e3a5f}.kpi .kt{font-size:12px;color:#64748b;margin-top:4px}
.card{background:#fff;border-radius:14px;padding:22px;box-shadow:0 2px 12px rgba(15,23,42,.06);margin-bottom:18px}
.card h2{font-size:16px;color:#0f172a;margin-bottom:12px;display:flex;gap:8px;align-items:center}
.card h2::before{content:"";width:4px;height:18px;background:#2563eb;border-radius:2px}
.subblk{margin-top:16px}.subblk h3{font-size:14px;color:#1e3a5f;margin-bottom:8px}
.meta{font-size:12.5px;color:#64748b;margin-bottom:12px;line-height:1.75}
.table-scroll{overflow-x:auto}
table{width:100%%;border-collapse:collapse;font-size:12.5px}
th,td{padding:9px 8px;text-align:center;white-space:nowrap;border-bottom:1px solid #eef2f6}
th{background:#f1f5f9;color:#334155;font-weight:600;font-size:11.5px}
td.tl{text-align:left;white-space:normal;min-width:140px}
tr.hi{background:#f0f9ff}tr.muted{background:#f8fafc;color:#64748b}
.up{color:#c0392b;font-weight:600}.down{color:#15803d;font-weight:600}.na{color:#94a3b8}
.tag-best{background:#dbeafe;color:#1d4ed8;font-size:11px;padding:2px 6px;border-radius:5px;margin-left:4px}
.act-ok{background:#dcfce7;color:#166534;padding:2px 8px;border-radius:6px;font-weight:700;font-size:11.5px}
.act-mid{background:#fef9c3;color:#854d0e;padding:2px 8px;border-radius:6px;font-weight:600;font-size:11.5px}
.act-no{background:#fee2e2;color:#991b1b;padding:2px 8px;border-radius:6px;font-weight:700;font-size:11.5px}
.notes{font-size:12px;color:#64748b;line-height:1.9;margin-top:10px}.notes li{margin-left:18px;margin-bottom:5px}
footer{text-align:center;color:#94a3b8;font-size:12px;margin:20px 0 8px}
@media(max-width:760px){body{padding:12px}.kpis{grid-template-columns:repeat(2,1fr)}}
</style></head><body><div class="wrap">
<header><h1>A股 T+1 真实进出场决策 & 09:25 集合竞价价格套路回测 · %(date)s</h1>
<div class="sub">以入选次日(D1) 09:25 竞价开盘价为真实买入基准 · 严守 D1 锁仓不可卖约束 · 联动赋能每日 09:26 集合竞价极速分析</div></header>
<div class="kpis">%(kpis)s</div>

<div class="card"><h2>一、账面回测（D0收盘基准）vs 实盘可执行回测（D1竞价买入基准）对比</h2>
<div class="meta">传统复盘按选股当日(D0)收盘价计算收益，包含了次日早盘跳空高开甚至一字涨停无法买入的虚高溢价；下表还原了「次日 09:25 真实开盘买入 + T+1 隔日才能卖出」的可执行胜率，并验证叠加竞价区间过滤与冲高止盈后的净改善。</div>
<div class="table-scroll">%(p_html)s</div></div>

<div class="card"><h2>二、A股 T+1 锁仓约束下的 5 套卖出（出场）规则实证对比</h2>
<div class="meta">同一批 D1 09:25 可买入信号（共 %(n_tr)d 笔），对比 5 种明确机械化卖点规则的胜率、均值与中位数（大面率＝D1买入当日收盘较开盘浮亏 ≥4%% 或高开 ≥3%% 后翻绿收阴）：</div>
<div class="table-scroll"><table>
<tr><th>T+1 卖出（出场）规则</th><th>有效样本</th><th>实盘胜率</th><th>单笔平均收益</th><th>中位数收益</th></tr>
%(exit_trs)s</table></div></div>

<div class="card"><h2>三、09:25 集合竞价 6 大开盘价格套路拆解（策略分族 × 涨停基因联动）</h2>
<div class="meta">趋势回踩票高开过多易变成短线兑现点，而涨停接力票低开往往代表弱转强证伪；同时对比同一开盘区间下「有涨停基因（近60日有过涨停）」与「无基因冷门票」的真实胜率分野。本表生成的 <code>t1_auction_bt.json</code> 已直连每日 09:26 集合竞价打分器。</div>
%(fam_blocks)s</div>

<div class="card"><h2>四、各选股模型 T+1 实盘可执行胜率与推荐卖点排行</h2>
<div class="table-scroll"><table>
<tr><th>选股模型 / 来源</th><th>到期可买样本</th><th>S2隔日冲高胜率</th><th>S2平均收益</th>
<th>S4 T+3波段胜率</th><th>S4平均收益</th><th>D1封板率</th><th>D1大面率</th><th>历史最优卖点规则</th></tr>
%(tk_trs)s</table></div>
<ul class="notes">
<li>无未来函数保证：所有分组使用的「涨停基因 zt60」与「大盘多空状态」均严格截至选股日(D0)收盘，次日 09:25 集合竞价决策时 100%% 已知。</li>
<li>S2 规则细节：D1 若封死涨停则留至断板；未封板时，D2 若低开触及买入价 -3%% 则 09:25 竞价直接截断亏损，否则盘中挂 +4%% 自动止盈，未触及则 D2 收盘离场。</li>
<li>客观历史行情统计，未扣除券商佣金与印花税（单边约万五至千一），不构成任何买卖建议。</li>
</ul></div>
<footer>技术形态研究 · T+1 实盘微观结构回测 · 客观记录</footer>
</div></body></html>""" % dict(
        date=run_d, kpis=kpis, p_html=p_html, n_tr=len(tradable),
        exit_trs=''.join(exit_trs), fam_blocks=''.join(fam_blocks),
        tk_trs=''.join(tk_trs)
    )


def main():
    run_d = None
    for a in sys.argv[1:]:
        if a.startswith('--date='):
            run_d = DU.resolve_mmdd(a.split('=', 1)[1])
        elif not a.startswith('--'):
            run_d = DU.resolve_mmdd(a)

    _, sh_kl = fetch_ohlcv('sh000001', 260)
    if not sh_kl and os.path.exists(KCACHE_FN):
        try:
            sh_kl = json.load(open(KCACHE_FN, encoding='utf-8')).get('sh000001')
        except Exception:
            sh_kl = None
    cal = [b['day'] for b in sh_kl] if sh_kl else []
    if not run_d:
        d_lat, _ = DU.latest_date_across(['daily_review', 'greentrend', 'wave_descent'])
        run_d = d_lat or (cal[-1] if cal else DU.bj_today_str('%Y-%m-%d'))
    mmdd = DU.mmdd_of(run_d)

    sigs = collect_signals(max_date=run_d)
    uniq_syms = sorted(set(s['symbol'] for s in sigs))
    print('[t1-bt] 截止日 %s | 历史信号 %d 条 | 涉及 %d 只个股' % (run_d, len(sigs), len(uniq_syms)), flush=True)

    kc = ensure_klines(uniq_syms, run_d) if uniq_syms else {}

    # 预计算各日期大盘多空状态
    state_map = {}
    if sh_kl:
        sh_days = [b['day'] for b in sh_kl]
        sh_c = [b['close'] for b in sh_kl]
        for idx_s, ds in enumerate(sh_days):
            if idx_s >= 19:
                m20 = sum(sh_c[idx_s - 19:idx_s + 1]) / 20.0
                state_map[ds] = '空头' if sh_c[idx_s] < m20 else '多头'

    sim_all = []
    for s in sigs:
        kl = kc.get(s['symbol'])
        if not kl:
            continue
        st_d0 = state_map.get(s['date'])
        if st_d0 is None:
            try:
                st_d0 = RE.state_of(s['date'])
            except Exception:
                st_d0 = '未知'
        r = simulate_trade(s, kl, st_d0)
        if r:
            sim_all.append(r)

    tradable = [r for r in sim_all if r['tradable']]
    oneword = [r for r in sim_all if not r['tradable']]
    broken_ow = [r for r in oneword if not r['d1_sealed']]

    ov_tradable = summarize_bucket(tradable)
    ow_ctrl = summarize_bucket(oneword)
    ow_ctrl['broken_s3_avg'] = round(sum(r['s3'] for r in broken_ow) / len(broken_ow), 2) if broken_ow else None

    # 账面 vs 实盘 + 竞价优选子集（剔除深低开 <-3% 以及 无基因的过热高开 >=6.5%）
    p_d3_rows = [r for r in sim_all if r['paper_d3'] is not None]
    filtered_rows = [r for r in tradable
                     if r['band_id'] != 'DEEP_LOW'
                     and not (r['band_id'] == 'OVERHEAT' and r['zt60'] == 0)]
    st_filt = summarize_bucket(filtered_rows)
    paper_vs_real = {
        'all_n': len(sim_all),
        'paper_d2_win': round(100.0 * sum(1 for r in sim_all if r['paper_d2'] > 0) / len(sim_all), 1) if sim_all else None,
        'paper_d2_avg': round(sum(r['paper_d2'] for r in sim_all) / len(sim_all), 2) if sim_all else None,
        'paper_d3_win': round(100.0 * sum(1 for r in p_d3_rows if r['paper_d3'] > 0) / len(p_d3_rows), 1) if p_d3_rows else None,
        'paper_d3_avg': round(sum(r['paper_d3'] for r in p_d3_rows) / len(p_d3_rows), 2) if p_d3_rows else None,
        'filtered_n': len(filtered_rows),
        'filtered_s2_win': st_filt.get('s2_win'),
        'filtered_s2_avg': st_filt.get('s2_avg'),
    }

    by_task = {}
    for tk in TASK_LABEL:
        t_rows = [r for r in tradable if r['task'] == tk]
        if t_rows:
            by_task[tk] = summarize_bucket(t_rows)

    by_regime = {
        st: summarize_bucket([r for r in tradable if r['state'] == st])
        for st in ('多头', '空头')
    }

    decision_rules = build_decision_rules(tradable)

    payload = {
        'date': run_d,
        'mmdd': mmdd,
        'n_signals_raw': len(sigs),
        'n_matured_all': len(sim_all),
        'n_tradable': len(tradable),
        'n_oneword': len(oneword),
        'paper_vs_real': paper_vs_real,
        'overall_tradable': ov_tradable,
        'oneword_control': ow_ctrl,
        'by_regime': by_regime,
        'by_task': by_task,
        'decision_rules': decision_rules,
    }
    json.dump(payload, open(OUT_JSON, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

    hfn = 'T1进出场与竞价套路回测_%s.html' % mmdd
    open(hfn, 'w', encoding='utf-8').write(render_html(run_d, len(sigs), tradable, oneword, payload))
    print('[t1-bt] 已生成 %s 与 %s | 可买到期样本 %d 笔 | S2胜率 %s%% 均值 %s%%'
          % (OUT_JSON, hfn, len(tradable), ov_tradable.get('s2_win'), ov_tradable.get('s2_avg')), flush=True)


if __name__ == '__main__':
    main()
