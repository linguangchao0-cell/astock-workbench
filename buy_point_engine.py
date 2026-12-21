# -*- coding: utf-8 -*-
"""A股选票「参考买点区间 · 5日线 × 上次涨停均价 × 过往回溯校准」引擎（buy_point_engine.py）。

功能：
  1) 历史回溯校准（过往回溯）：遍历全历史已到期选股信号，按 A 股 T+1 实盘约束（剔除次日一字板与 <-3% 深低开证伪），
     回测对比 5 类技术锚点买法（回踩5日线、回踩上次涨停均价、5日线×前板均价双锚共振、分时微回踩、盲目追高对照）的
     「盘中触及成交率」「成交后 T+1 冲高止盈胜率/均值」「T+3 胜率/均值」，并为每个选股模型自动拟合并保存历史最优日内低吸回撤带；
  2) 逐票买点计算：对当日任意入选个股，结合其所处形态模型、动态5日线（及10/20日线）、近40个交易日内最近一次涨停K线的
     四价重心均价 (开+高+低+收)/4、涨停收盘顶底位、涨停最低防守位，生成：
       - 参考买点区间 [buy_lo, buy_hi]（元）及相对收盘折溢价幅度
       - 核心锚点类型（如 ★5日线×前板均价共振 / 回踩前板均价 / 回踩5日线低吸 / 反包右侧承接 / 回踩20日线支撑）
       - 放弃追高上限 chase_max（元）与 破位防守观察位 stop_px（元）
       - 同类锚点的历史触及成交率与成交后 T+1 胜率
  3) 输出产物：
       - buy_points_bt.json              供总表、30-80亿表、高胜率表、埋伏表及次日 09:26 集合竞价脚本共享调用
       - 选票买点与锚点回溯_MMDD.html     独立可视化买点速查与历史锚点回测报告

客观技术支撑位与历史统计呈现，不构成任何买卖建议。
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
try:
    import noon_inject as NI
except Exception:
    NI = None

HDR = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://finance.sina.com.cn'}
KCACHE_FN = 'profile_kline_cache.json'
BT_JSON_FN = 'buy_points_bt.json'

SOURCES = [
    ('greentrend',      'T1',  'hits',  '①绿柱趋势',     'TREND'),
    ('longgreen',       'T2',  'hits',  '②长绿柱转红',   'TREND'),
    ('wave_descent',    'T3',  'hits',  '③峰谷回落',     'TREND'),
    ('oversold',        'T4',  'items', '④超跌回踩',     'OVER'),
    ('first_zt_pb',     'T5',  'hits',  '⑤首板回踩',     'MOMENTUM'),
    ('reversal',        'T6',  'hits',  '⑥破位反包',     'RELAY'),
    ('platform_pb',     'T7',  'hits',  '⑦平台回踩',     'TREND'),
    ('dormant',         'T8',  'hits',  '⑧地量放量',     'MOMENTUM'),
    ('cons9',           'T9',  'hits',  '⑨首板洗盘',     'TREND'),
    ('near_zero',       'T10', 'hits',  '⑩绿柱贴零轴',   'TREND'),
    ('volume_surge_sh', 'VS',  'hits',  '沪主板放量',    'MOMENTUM'),
]

ANCHOR_STRATEGIES = [
    ('DUAL_RES',   '★ 5日线 × 上次涨停均价「双锚共振」低吸'),
    ('ZT_AVG_DIP', '回踩上次涨停均价 / 前板顶底位低吸'),
    ('MA5_DIP',    '回踩动态 5 日线（MA5）低吸'),
    ('MICRO_DIP',  '通用分时微回踩挂单（昨收 -1.2% 附近）'),
    ('CHASE_HIGH', '对照：盘中/竞价追高（+3.5% 以上追入）'),
]

# 各策略族默认历史回踩参考带（当历史样本尚未满 10 笔时作稳健先验，样本达标后自动由真实回溯覆盖）
DEFAULT_BAND_PCT = {
    'TREND':    (-1.8, -0.3, 3.0),   # (买点下沿%, 买点上沿%, 追高上限%)
    'MOMENTUM': (-1.6,  0.5, 4.5),
    'RELAY':    (-1.2,  2.8, 5.5),
    'OVER':     (-2.5, -0.3, 2.0),
}

_MEM_KC = None
_MEM_BT = None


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
            time.sleep(0.3)
    return sym, None


def get_kline_map(syms, target_d=None):
    """读取并按需增量补齐 OHLCV 日K缓存；内存拼接当日快照而不污染持久缓存。"""
    global _MEM_KC
    if _MEM_KC is None:
        if os.path.exists(KCACHE_FN):
            try:
                _MEM_KC = json.load(open(KCACHE_FN, encoding='utf-8'))
            except Exception:
                _MEM_KC = {}
        else:
            _MEM_KC = {}

    # 若 today_bar.json 已就绪，允许缓存只到上一交易日，由 NI.append 在内存中拼上今日 bar
    tb_date = None
    if NI is not None:
        tb_date, _ = NI._load()

    need = []
    for s in set(syms):
        if not s or s.startswith('bj'):
            continue
        arr = _MEM_KC.get(s)
        if not arr or 'open' not in arr[-1] or len(arr) < 25:
            need.append(s)
        elif target_d and arr[-1]['day'][:10] < target_d and tb_date != target_d:
            need.append(s)

    if need:
        with ThreadPoolExecutor(max_workers=10) as ex:
            futs = {ex.submit(fetch_ohlcv, s, 260): s for s in need}
            for f in as_completed(futs):
                s, arr = f.result()
                if arr:
                    _MEM_KC[s] = arr
        try:
            json.dump(_MEM_KC, open(KCACHE_FN, 'w', encoding='utf-8'), ensure_ascii=False)
        except Exception:
            pass

    out = {}
    for s in set(syms):
        arr = _MEM_KC.get(s)
        if not arr:
            continue
        kl_copy = list(arr)
        if NI is not None:
            kl_copy = NI.append(s, kl_copy)
        out[s] = kl_copy
    return out


def extract_anchors_at(kl, idx, sym, lookback_zt=40):
    """严格截至索引 idx（选股日 D0）提取 5日线、20日线与最近一次涨停均价/低点（无未来函数）。"""
    if idx < 19 or idx >= len(kl):
        return None
    closes = [float(b['close']) for b in kl[:idx + 1]]
    c0 = closes[-1]
    prev_c = closes[-2] if len(closes) >= 2 else c0
    if c0 <= 0 or prev_c <= 0:
        return None
    chg0 = (c0 / prev_c - 1.0) * 100.0

    ma5 = sum(closes[-5:]) / 5.0
    # 次日平盘开出时的动态 5 日线位置（明日看盘软件真实的 MA5 锚点）
    ma5_next = (sum(closes[-4:]) + c0) / 5.0
    ma10 = sum(closes[-10:]) / 10.0
    ma20 = sum(closes[-20:]) / 20.0

    # 回溯最近一次涨停（优先收盘实封涨停；若无则记录盘中触板试盘）
    zt_info = None
    touch_info = None
    blown_info = None
    lo_k = max(1, idx - lookback_zt)
    for k in range(idx, lo_k - 1, -1):
        pc = float(kl[k - 1]['close'])
        if pc <= 0:
            continue
        lp = limit_price(pc, sym)
        bk = kl[k]
        ok, hk, lk, ck = float(bk['open']), float(bk['high']), float(bk['low']), float(bk['close'])
        if ck >= lp - 1e-6:
            # 涨停K线四价重心均价 (开+高+低+收)/4，近似涨停当日分时均价线筹码成本
            zt_avg = (ok + hk + lk + ck) / 4.0
            zt_mid = (ok + ck) / 2.0
            zt_info = {
                'kind': '实封', 'day': bk['day'][:10], 'gap_days': idx - k,
                'avg': round(zt_avg, 2), 'mid': round(zt_mid, 2),
                'close': round(ck, 2), 'low': round(lk, 2), 'open': round(ok, 2),
            }
            break
        elif hk >= lp - 1e-6:
            blown_drop_pct = ((hk - ck) / pc * 100.0) if pc > 0 else 0.0
            # V3.8 剥离真封板与炸板诱多：冲板回落>=3%且当前股价仍被压在炸板高点下方时，属套牢抛压区而非支撑锚
            if blown_drop_pct < 3.0 or c0 >= hk - 1e-6:
                if touch_info is None:
                    zt_avg = (ok + hk + lk + ck) / 4.0
                    touch_info = {
                        'kind': '试盘触板', 'day': bk['day'][:10], 'gap_days': idx - k,
                        'avg': round(zt_avg, 2), 'mid': round((ok + hk) / 2.0, 2),
                        'close': round(ck, 2), 'low': round(lk, 2), 'open': round(ok, 2),
                    }
            else:
                if blown_info is None:
                    blown_info = {
                        'day': bk['day'][:10], 'gap_days': idx - k,
                        'high': round(hk, 2), 'close': round(ck, 2),
                        'drop_pct': round(blown_drop_pct, 1),
                    }

    zt = zt_info or touch_info
    return {
        'c0': round(c0, 2),
        'chg0': round(chg0, 2),
        'ma5': round(ma5, 2),
        'ma5_next': round(ma5_next, 2),
        'ma10': round(ma10, 2),
        'ma20': round(ma20, 2),
        'dist_ma5_pct': round((c0 / ma5_next - 1.0) * 100.0, 2),
        'dist_ma20_pct': round((c0 / ma20 - 1.0) * 100.0, 2),
        'zt': zt,
        'blown': blown_info,
    }


def eval_t1_exit(fill_px, idx, kl, sym):
    """以实际低吸成交价 fill_px 为成本基准，计算 T+1 S2 冲高止盈收益与 D3 波段收益。"""
    b1 = kl[idx + 1]
    c0 = float(kl[idx]['close'])
    c1, h1 = float(b1['close']), float(b1['high'])
    lp1 = limit_price(c0, sym)
    d1_sealed = c1 >= lp1 - 1e-6
    d1_touch = h1 >= lp1 - 1e-6

    b2 = kl[idx + 2]
    o2, h2, c2 = float(b2['open']), float(b2['high']), float(b2['close'])

    if d1_sealed:
        # D1 封死涨停，持有至断板日开收均价
        hk = idx + 1
        while hk + 1 < len(kl):
            pck = float(kl[hk - 1]['close'])
            ck = float(kl[hk]['close'])
            if ck >= limit_price(pck, sym) - 1e-6:
                hk += 1
            else:
                break
        s2_px = (float(kl[hk]['open']) + float(kl[hk]['close'])) / 2.0 if hk > idx + 1 else o2
    else:
        if o2 <= fill_px * 0.97:
            s2_px = o2
        elif o2 >= fill_px * 1.04:
            s2_px = o2
        elif h2 >= fill_px * 1.04:
            s2_px = fill_px * 1.04
        else:
            s2_px = c2

    s2_ret = (s2_px / fill_px - 1.0) * 100.0
    d2_ret = (c2 / fill_px - 1.0) * 100.0
    d3_ret = None
    if idx + 3 < len(kl):
        c3 = float(kl[idx + 3]['close'])
        d3_px = c2 if c2 <= fill_px * 0.95 else c3
        d3_ret = (d3_px / fill_px - 1.0) * 100.0

    return {
        's2': round(s2_ret, 2),
        'd2': round(d2_ret, 2),
        'd3': round(d3_ret, 2) if d3_ret is not None else None,
        'zt1': d1_touch,
        'seal1': d1_sealed,
    }


def collect_historical_signals(max_date):
    sigs = []
    seen = set()
    for pref, tk, lkey, _tname, fam in SOURCES:
        for d_str, _mm, fp in DU.list_dated_jsons(pref, min_date='2026-11-03', max_date=max_date):
            try:
                d = json.load(open(fp, encoding='utf-8'))
            except Exception:
                continue
            for x in d.get(lkey, []) or []:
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
    return sigs


def calibrate_historical_buy_points(run_d):
    """回溯全部历史到期信号，量化各锚点买点的触及率/胜率，并拟合各模型最优日内回踩区间。"""
    sigs = collect_historical_signals(max_date=run_d)
    syms = sorted(set(s['symbol'] for s in sigs))
    kc = get_kline_map(syms, target_d=run_d) if syms else {}

    strat_records = {k: {'eligible': 0, 'fills': []} for k, _ in ANCHOR_STRATEGIES}
    # 模型网格寻优候选：(下沿%, 上沿%)
    CAND_GRIDS = [
        (-2.5, -0.8),
        (-1.8, -0.3),
        (-1.2,  0.2),
        (-0.6,  1.2),
        (-0.5,  2.8),
    ]
    task_grid = {tk: {g: {'elig': 0, 'fills': []} for g in CAND_GRIDS}
                 for _, tk, _, _, _ in SOURCES}

    matured_n = 0
    for s in sigs:
        kl = kc.get(s['symbol'])
        if not kl:
            continue
        days = [b['day'][:10] for b in kl]
        if s['date'] not in days:
            continue
        idx = days.index(s['date'])
        if idx < 20 or idx + 2 >= len(kl):
            continue

        anc = extract_anchors_at(kl, idx, s['symbol'])
        if not anc:
            continue
        c0 = anc['c0']
        lp1 = limit_price(c0, s['symbol'])
        b1 = kl[idx + 1]
        o1, h1, l1 = float(b1['open']), float(b1['high']), float(b1['low'])
        if o1 <= 0 or o1 >= lp1 - 1e-6:
            continue  # 剔除次日一字涨停不可买样本
        matured_n += 1

        # 09:25 竞价保护：若直接深低开 < -3.0% 属形态证伪，撤单不接飞刀
        open_ok = (o1 >= c0 * 0.97)
        ma5_n = anc['ma5_next']
        zt = anc['zt']

        # 1) 评估 5 类锚点策略
        # A. MA5 低吸（要求 D0 收盘在 MA5 附近或上方，且 MA5 在当日可达范围 [-5%, +0.5%]）
        if 0.95 * c0 <= ma5_n <= 1.005 * c0:
            strat_records['MA5_DIP']['eligible'] += 1
            p_lim = round(ma5_n * 1.003, 2)
            if open_ok and l1 <= p_lim:
                fp = min(o1, p_lim)
                strat_records['MA5_DIP']['fills'].append(eval_t1_exit(fp, idx, kl, s['symbol']))

        # B. 上次涨停均价/前板顶底支撑低吸
        zt_anc_px = None
        if zt and zt['gap_days'] >= 1:
            for cand_p in (zt['avg'], zt['close'], zt['low']):
                if 0.945 * c0 <= cand_p <= 1.008 * c0:
                    zt_anc_px = cand_p
                    break
        if zt_anc_px is not None:
            strat_records['ZT_AVG_DIP']['eligible'] += 1
            p_lim = round(zt_anc_px * 1.003, 2)
            if open_ok and l1 <= p_lim:
                fp = min(o1, p_lim)
                strat_records['ZT_AVG_DIP']['fills'].append(eval_t1_exit(fp, idx, kl, s['symbol']))

        # C. 5日线 × 前板均价双锚共振（两者均在可达带内且间距 <= 2.8%）
        if (zt_anc_px is not None and (0.945 * c0 <= ma5_n <= 1.020 * c0)
                and abs(ma5_n - zt_anc_px) / c0 <= 0.028):
            strat_records['DUAL_RES']['eligible'] += 1
            p_lim = round(max(ma5_n, zt_anc_px) * 1.002, 2)
            if open_ok and l1 <= p_lim:
                fp = min(o1, p_lim)
                strat_records['DUAL_RES']['fills'].append(eval_t1_exit(fp, idx, kl, s['symbol']))

        # D. 通用分时微回踩 (-1.2%)
        strat_records['MICRO_DIP']['eligible'] += 1
        p_micro = round(c0 * 0.988, 2)
        if open_ok and l1 <= p_micro:
            fp = min(o1, p_micro)
            strat_records['MICRO_DIP']['fills'].append(eval_t1_exit(fp, idx, kl, s['symbol']))

        # E. 追高对照 (+3.5% 以上追入)
        strat_records['CHASE_HIGH']['eligible'] += 1
        p_chase = round(c0 * 1.035, 2)
        if h1 >= p_chase:
            fp = max(o1, p_chase)
            strat_records['CHASE_HIGH']['fills'].append(eval_t1_exit(fp, idx, kl, s['symbol']))

        # 2) 各选股模型网格回溯寻优
        tk = s['task']
        if tk in task_grid:
            for g in CAND_GRIDS:
                lo_p, hi_p = g
                task_grid[tk][g]['elig'] += 1
                p_hi = round(c0 * (1.0 + hi_p / 100.0), 2)
                p_lo = round(c0 * (1.0 + lo_p / 100.0), 2)
                # 开盘不深跌破买点下沿超过1.5%，且日内最低触及买点上沿 p_hi
                if o1 >= min(c0 * 0.97, p_lo * 0.988) and l1 <= p_hi:
                    fp = min(o1, p_hi)
                    task_grid[tk][g]['fills'].append(eval_t1_exit(fp, idx, kl, s['symbol']))

    def _agg(elig, fills):
        nf = len(fills)
        fill_rate = round(100.0 * nf / elig, 1) if elig > 0 else 0.0
        if nf == 0:
            return {'eligible': elig, 'n_fill': 0, 'fill_rate': fill_rate,
                    's2_win': None, 's2_avg': None, 'd3_win': None, 'd3_avg': None, 'zt1_rate': None}
        d3s = [x['d3'] for x in fills if x['d3'] is not None]
        return {
            'eligible': elig,
            'n_fill': nf,
            'fill_rate': fill_rate,
            's2_win': round(100.0 * sum(1 for x in fills if x['s2'] > 0) / nf, 1),
            's2_avg': round(sum(x['s2'] for x in fills) / nf, 2),
            'd3_win': round(100.0 * sum(1 for x in d3s if x > 0) / len(d3s), 1) if d3s else None,
            'd3_avg': round(sum(d3s) / len(d3s), 2) if d3s else None,
            'zt1_rate': round(100.0 * sum(1 for x in fills if x['zt1']) / nf, 1),
        }

    anchor_summary = {}
    for k, lab in ANCHOR_STRATEGIES:
        rec = strat_records[k]
        st = _agg(rec['eligible'], rec['fills'])
        st['label'] = lab
        anchor_summary[k] = st

    task_opt = {}
    for _pref, tk, _lk, tname, fam in SOURCES:
        def_lo, def_hi, def_ch = DEFAULT_BAND_PCT[fam]
        best_g = (def_lo, def_hi)
        best_score = -999.0
        best_st = None
        for g, rec in task_grid[tk].items():
            st = _agg(rec['elig'], rec['fills'])
            # 要求成交样本 >= 8 且触及成交率 >= 30%，避免选出极端低挂买不到的档位
            if st['n_fill'] >= 8 and st['fill_rate'] >= 30.0 and st['s2_avg'] is not None:
                score = st['s2_avg'] + 0.04 * (st['s2_win'] - 50.0) + 0.01 * min(st['fill_rate'], 75.0)
                if score > best_score:
                    best_score = score
                    best_g = g
                    best_st = st
        if best_st is None:
            # 样本较少时退回最接近默认档的实测统计
            fallback_g = min(CAND_GRIDS, key=lambda x: abs(x[0] - def_lo) + abs(x[1] - def_hi))
            best_st = _agg(task_grid[tk][fallback_g]['elig'], task_grid[tk][fallback_g]['fills'])
            if best_st['n_fill'] >= 5:
                best_g = fallback_g
        task_opt[tk] = {
            'task': tk, 'name': tname, 'family': fam,
            'opt_lo_pct': best_g[0], 'opt_hi_pct': best_g[1], 'chase_max_pct': def_ch,
            'stats': best_st,
        }

    bt_out = {
        'date': run_d,
        'matured_signals': matured_n,
        'anchor_summary': anchor_summary,
        'task_opt': task_opt,
    }
    json.dump(bt_out, open(BT_JSON_FN, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    global _MEM_BT
    _MEM_BT = bt_out
    return bt_out


def load_bt_calibration():
    global _MEM_BT
    if _MEM_BT is not None:
        return _MEM_BT
    if os.path.exists(BT_JSON_FN):
        try:
            _MEM_BT = json.load(open(BT_JSON_FN, encoding='utf-8'))
            return _MEM_BT
        except Exception:
            pass
    _MEM_BT = {'date': '', 'matured_signals': 0, 'anchor_summary': {}, 'task_opt': {}}
    return _MEM_BT



_PHASE_MEM = {}


def detect_market_phase(run_d=None):
    """检测指定日或最近交易日的大盘多空与情绪仓位档，供全站表格统一计算参考总仓位与单票仓位。"""
    key = run_d or '_latest'
    if key in _PHASE_MEM:
        return _PHASE_MEM[key]

    mm = DU.mmdd_of(run_d) if run_d else None
    bp_cand = ('battle_plan_%s.json' % mm) if mm else None
    if bp_cand and os.path.exists(bp_cand):
        try:
            em = json.load(open(bp_cand, encoding='utf-8')).get('emotion') or {}
            if em.get('phase_code'):
                res = {
                    'phase_code': em['phase_code'],
                    'phase': em.get('phase', '主升/回暖进攻期'),
                    'total_pos': (em.get('pos_guide') or '50% ~ 60%').split('（')[0],
                }
                _PHASE_MEM[key] = res
                return res
        except Exception:
            pass

    is_bear = False
    checked = False
    if mm and os.path.exists('greentrend_%s.json' % mm):
        try:
            mk = json.load(open('greentrend_%s.json' % mm, encoding='utf-8')).get('market') or {}
            if mk.get('state') in ('空头', '多头'):
                is_bear = (mk['state'] == '空头')
                checked = True
        except Exception:
            pass
    if not checked:
        sh_kl = None
        if os.path.exists(KCACHE_FN):
            try:
                sh_kl = json.load(open(KCACHE_FN, encoding='utf-8')).get('sh000001')
            except Exception:
                sh_kl = None
        if not sh_kl:
            try:
                _, sh_kl = fetch_ohlcv('sh000001', 40)
            except Exception:
                sh_kl = None
        if sh_kl:
            sub = [b for b in sh_kl if (not run_d or b['day'][:10] <= run_d)]
            if len(sub) >= 20:
                cs = [float(b['close']) for b in sub]
                is_bear = (cs[-1] < sum(cs[-20:]) / 20.0)

    if is_bear:
        res = {'phase_code': 'DEFENSE', 'phase': '退潮/空头防守期', 'total_pos': '0% ~ 20%'}
    else:
        res = {'phase_code': 'ATTACK', 'phase': '多头常规进攻期', 'total_pos': '50% ~ 60%'}
    _PHASE_MEM[key] = res
    return res


def calc_trade_plan(bp, entry_px=None, phase_code=None, is_core=False, is_squat=False, actionable=True):
    """基于买点字典与实际/预期建仓价，统一计算【单票参考仓位】【S2精确止盈目标价】【D2竞价截断止损价】。"""
    if not bp:
        return None
    ph = phase_code or bp.get('phase_code') or 'ATTACK'
    if entry_px is not None and entry_px > 0:
        ref_px = round(float(entry_px), 2)
        ref_label = '按竞价%.2f' % ref_px
    else:
        ref_px = round((bp['buy_lo'] + bp['buy_hi']) / 2.0, 2)
        ref_label = '按买点中位%.2f' % ref_px

    tp_lo = round(ref_px * 1.04, 2)
    tp_hi = round(ref_px * 1.06, 2)
    d2_cut_px = round(ref_px * 0.97, 2)

    core_flag = bool(is_core or bp.get('is_resonance'))
    if not actionable:
        single_pos = '0% 观望/不追'
        pos_tier = 'MUTE'
    elif ph == 'DEFENSE':
        single_pos = '≤10% 轻仓试错'
        pos_tier = 'DEF'
    elif ph == 'SELECTIVE':
        single_pos = '15%~20%' if core_flag else '10%~15%'
        pos_tier = 'CORE' if core_flag else 'MID'
    else:
        if is_squat:
            single_pos = '15%~20% 潜伏'
            pos_tier = 'CORE' if core_flag else 'MID'
        elif core_flag:
            single_pos = '20%~25% 主仓'
            pos_tier = 'TOP'
        else:
            single_pos = '15%~20% 标配'
            pos_tier = 'MID'

    return {
        'ref_px': ref_px,
        'ref_label': ref_label,
        'tp_lo': tp_lo,
        'tp_hi': tp_hi,
        'tp_range_str': '%.2f ~ %.2f' % (tp_lo, tp_hi),
        'd2_cut_px': d2_cut_px,
        'stop_px': bp['stop_px'],
        'stop_lbl': bp['stop_lbl'],
        'single_pos': single_pos,
        'pos_tier': pos_tier,
    }


def calc_stock_buy_point(sym, kl, run_d=None, primary_task='T1'):
    """结合 5日线 + 上次涨停均价 + 模型历史回溯最优带，计算单只选票的参考买点区间与防守位。"""
    if not kl or len(kl) < 20:
        return None
    days = [b['day'][:10] for b in kl]
    if run_d and run_d in days:
        idx = days.index(run_d)
    else:
        idx = len(kl) - 1

    anc = extract_anchors_at(kl, idx, sym)
    if not anc:
        return None

    bt = load_bt_calibration()
    t_cfg = (bt.get('task_opt') or {}).get(primary_task) or {}
    fam = t_cfg.get('family') or ('RELAY' if primary_task == 'T6' else
                                  'OVER' if primary_task == 'T4' else
                                  'MOMENTUM' if primary_task in ('T5', 'T8', 'VS', 'HW') else 'TREND')
    def_lo, def_hi, def_ch = DEFAULT_BAND_PCT.get(fam, (-1.8, -0.3, 3.0))
    opt_lo = t_cfg.get('opt_lo_pct', def_lo)
    opt_hi = t_cfg.get('opt_hi_pct', def_hi)
    chase_pct = t_cfg.get('chase_max_pct', def_ch)

    c0 = anc['c0']
    ma5_n = anc['ma5_next']
    ma10 = anc['ma10']
    ma20 = anc['ma20']
    zt = anc['zt']

    # 检查当日可达技术锚点（[-5.2%, +0.8%] 区间内，确保次日日内分时可触及）
    ma5_reach = (0.948 * c0 <= ma5_n <= 1.012 * c0)
    ma5_res_reach = (0.945 * c0 <= ma5_n <= 1.020 * c0)
    zt_reach_px = None
    zt_reach_lbl = ''
    if zt and zt['gap_days'] >= 1:
        if 0.945 * c0 <= zt['avg'] <= 1.008 * c0:
            zt_reach_px, zt_reach_lbl = zt['avg'], '前板均价'
        elif 0.948 * c0 <= zt['close'] <= 1.008 * c0:
            zt_reach_px, zt_reach_lbl = zt['close'], '前板顶底位'
        elif 0.948 * c0 <= zt['low'] <= 1.002 * c0:
            zt_reach_px, zt_reach_lbl = zt['low'], '前板最低位'

    hist_lo_px = c0 * (1.0 + opt_lo / 100.0)
    hist_hi_px = c0 * (1.0 + opt_hi / 100.0)

    # 分场景融合技术锚点与历史回溯带
    strat_key = 'MICRO_DIP'
    is_resonance = False

    if (zt and zt['gap_days'] == 0) or primary_task == 'T6' or anc['chg0'] >= 9.5:
        # 场景1：当日刚封涨停/反包，次日右侧分歧承接（不追一字）
        buy_lo = c0 * (1.0 + max(-1.5, min(-0.5, opt_lo)) / 100.0)
        buy_hi = c0 * 1.028
        anchor_type = '反包/板后右侧承接'
        chase_pct = max(chase_pct, 5.5)
        strat_key = 'ZT_AVG_DIP'
    elif ma5_res_reach and zt_reach_px is not None and abs(ma5_n - zt_reach_px) / c0 <= 0.028:
        # 场景2：5日线 × 上次涨停均价（或顶底位）双锚共振！
        lo_core = min(ma5_n, zt_reach_px)
        hi_core = max(ma5_n, zt_reach_px)
        buy_lo = min(lo_core, (lo_core + hist_lo_px) / 2.0)
        buy_hi = min(c0 * 1.005, max(min(hi_core, c0 * 1.003), lo_core * 1.008))
        anchor_type = '★5日线×%s共振' % zt_reach_lbl
        strat_key = 'DUAL_RES'
        is_resonance = True
    elif zt_reach_px is not None:
        # 场景3：前次涨停均价 / 成本位支撑主导（如⑤首板回踩、⑧地量放量、⑨首板洗盘）
        buy_lo = min(zt_reach_px * 0.997, (zt_reach_px + hist_lo_px) / 2.0)
        buy_hi = min(c0 * 1.006, max(zt_reach_px * 1.008, (zt_reach_px + hist_hi_px) / 2.0))
        anchor_type = '回踩%s支撑' % zt_reach_lbl
        strat_key = 'ZT_AVG_DIP'
    elif ma5_reach:
        # 场景4：标准回踩动态 5 日线低吸（主趋势模型核心买点）
        buy_lo = min(ma5_n * 0.997, (ma5_n + hist_lo_px) / 2.0)
        buy_hi = min(c0 * 1.003, max(min(ma5_n * 1.004, c0), (ma5_n + hist_hi_px) / 2.0))
        anchor_type = '回踩5日线低吸'
        strat_key = 'MA5_DIP'
    elif ma5_n < 0.948 * c0:
        # 场景5：短期收盘远离 5 日线（乖离 > +5.5%），不追高，结合历史回溯带等分时回撤
        buy_lo = min(c0 * 0.980, max(c0 * 0.965, hist_lo_px))
        buy_hi = min(c0 * 0.995, max(buy_lo * 1.01, hist_hi_px))
        anchor_type = '乖离偏大·等回踩MA5方向'
        strat_key = 'MICRO_DIP'
    else:
        # 场景6：收盘已在 5 日线下方（如③深回落贴近 MA10/MA20，或④超跌跌破 MA20）
        if 0.95 * c0 <= ma20 <= 1.003 * c0:
            buy_lo = ma20 * 0.995
            buy_hi = max(ma20 * 1.008, min(c0, hist_hi_px))
            anchor_type = '回踩20日线支撑'
        elif 0.95 * c0 <= ma10 <= 1.003 * c0:
            buy_lo = ma10 * 0.995
            buy_hi = max(ma10 * 1.008, min(c0, hist_hi_px))
            anchor_type = '回踩10日线支撑'
        else:
            buy_lo = min(c0 * 0.976, hist_lo_px)
            buy_hi = min(c0 * 0.996, max(buy_lo * 1.008, hist_hi_px))
            anchor_type = '超跌分歧低吸'

    buy_lo = round(buy_lo, 2)
    buy_hi = round(max(buy_hi, buy_lo + max(0.02, round(c0 * 0.006, 2))), 2)
    chase_max = round(max(buy_hi + 0.03, c0 * (1.0 + chase_pct / 100.0)), 2)

    # 破位防守观察位：优先近期涨停最低价 / 今日板均价 / MA20 趋势线
    stop_px = None
    stop_lbl = ''
    if zt and zt['gap_days'] == 0:
        stop_px, stop_lbl = round(min(buy_lo * 0.985, zt['avg']), 2), '今板均价'
    elif zt and zt['gap_days'] <= 15 and (buy_lo * 0.92 <= zt['low'] < buy_lo * 0.995):
        stop_px, stop_lbl = round(zt['low'] * 0.992, 2), '前板最低'
    elif buy_lo * 0.93 <= ma20 < buy_lo * 0.995:
        stop_px, stop_lbl = round(ma20 * 0.992, 2), 'MA20破位'
    if stop_px is None or stop_px >= buy_lo:
        stop_px, stop_lbl = round(buy_lo * 0.968, 2), '买点-3.2%'

    # 匹配历史实证成交率与成交后胜率
    a_st = (bt.get('anchor_summary') or {}).get(strat_key) or {}
    t_st = (t_cfg.get('stats') or {})
    hist_win = a_st.get('s2_win') if (a_st.get('n_fill') or 0) >= 8 else t_st.get('s2_win')
    hist_fill = a_st.get('fill_rate') if (a_st.get('n_fill') or 0) >= 8 else t_st.get('fill_rate')
    hist_n = a_st.get('n_fill') if (a_st.get('n_fill') or 0) >= 8 else t_st.get('n_fill', 0)

    lo_pct = round((buy_lo / c0 - 1.0) * 100.0, 1)
    hi_pct = round((buy_hi / c0 - 1.0) * 100.0, 1)
    buy_mid = round((buy_lo + buy_hi) / 2.0, 2)
    ph_info = detect_market_phase(run_d)
    is_core_tk = bool(is_resonance or primary_task in ('T5', 'T6'))

    prev_c0 = float(kl[idx - 1]['close']) if idx >= 1 and float(kl[idx - 1]['close']) > 0 else c0
    day_chg0 = round((c0 / prev_c0 - 1.0) * 100.0, 2) if prev_c0 > 0 else 0.0
    base_obj = {
        'symbol': sym,
        'c0': c0,
        'day_chg': day_chg0,
        'buy_lo': buy_lo,
        'buy_hi': buy_hi,
        'buy_mid': buy_mid,
        'buy_range_str': '%.2f ~ %.2f' % (buy_lo, buy_hi),
        'buy_pct_str': '%+.1f%%~%+.1f%%' % (lo_pct, hi_pct),
        'anchor_type': anchor_type,
        'is_resonance': is_resonance,
        'ma5': anc['ma5'],
        'ma5_next': ma5_n,
        'ma20': ma20,
        'zt_avg': zt['avg'] if zt else None,
        'zt_close': zt['close'] if zt else None,
        'zt_low': zt['low'] if zt else None,
        'zt_day': zt['day'] if zt else None,
        'zt_gap': zt['gap_days'] if zt else None,
        'zt_kind': zt['kind'] if zt else None,
        'blown_high': (anc.get('blown') or {}).get('high'),
        'blown_day': (anc.get('blown') or {}).get('day'),
        'chase_max': chase_max,
        'chase_pct': round((chase_max / c0 - 1.0) * 100.0, 1),
        'stop_px': stop_px,
        'stop_lbl': stop_lbl,
        'hist_win': hist_win,
        'hist_fill': hist_fill,
        'hist_n': hist_n or 0,
        'phase_code': ph_info['phase_code'],
        'total_pos': ph_info['total_pos'],
    }
    plan = calc_trade_plan(base_obj, entry_px=None, phase_code=ph_info['phase_code'], is_core=is_core_tk)
    base_obj.update({
        'tp_lo': plan['tp_lo'],
        'tp_hi': plan['tp_hi'],
        'tp_range_str': plan['tp_range_str'],
        'd2_cut_px': plan['d2_cut_px'],
        'single_pos': plan['single_pos'],
        'pos_tier': plan['pos_tier'],
    })
    return base_obj


def compute_for_symbols(sym_task_map, run_d=None):
    """批量计算选票买点：sym_task_map 可为 list[sym] 或 dict{sym: primary_task}。"""
    if isinstance(sym_task_map, (list, set, tuple)):
        st_map = {s: 'T1' for s in sym_task_map}
    else:
        st_map = dict(sym_task_map)
    kc = get_kline_map(list(st_map.keys()), target_d=run_d)
    out = {}
    for sym, tk in st_map.items():
        kl = kc.get(sym)
        if not kl:
            continue
        bp = calc_stock_buy_point(sym, kl, run_d=run_d, primary_task=tk or 'T1')
        if bp:
            out[sym] = bp
    return out


def html_td(bp):
    """生成可直接嵌入全站各选股汇总 HTML 表格的【着重买点 · 卖点 · 参考仓位】高亮单元格。"""
    if not bp:
        return '<td><span style="color:#94a3b8">—</span></td>'
    tp_str = bp.get('tp_range_str') or ('%.2f ~ %.2f' % (round(bp['buy_lo'] * 1.04, 2), round(bp['buy_hi'] * 1.06, 2)))
    cut_px = bp.get('d2_cut_px') or round((bp['buy_lo'] + bp['buy_hi']) / 2.0 * 0.97, 2)
    s_pos = bp.get('single_pos') or '15%~20%'

    zt_txt = ('前板均%.2f(%d日前)' % (bp['zt_avg'], bp['zt_gap'])
              if (bp.get('zt_avg') and bp.get('zt_gap'))
              else ('今板均%.2f' % bp['zt_avg'] if bp.get('zt_avg') else '近40日无板'))
    tip_parts = [
        '【单票参考仓位】%s（环境总仓参考：%s）' % (s_pos, bp.get('total_pos', '50%~60%')),
        '【低吸买点】%s（%s ｜ %s）' % (bp['buy_range_str'], bp['buy_pct_str'], bp['anchor_type']),
        '【隔日S2分批止盈】%s（冲高+4%%~6%%先锁半仓，余仓站稳分时均线格局/封板留断板）' % tp_str,
        '【止损与追高红线】隔日竞价破 %.2f(-3%%)截断 ｜ 形态防守：%s %.2f ｜ 放弃追高 >%.2f' % (
            cut_px, bp['stop_lbl'], bp['stop_px'], bp['chase_max']),
        '【均线与前板】动态5日线 %.2f ｜ MA20 %.2f ｜ %s' % (bp['ma5_next'], bp['ma20'], zt_txt),
    ]
    if bp.get('blown_high'):
        tip_parts.append('⚠️【上方炸板抛压警示】%s 曾冲板炸板留上影（最高 %.2f），未带量反包前谨防抛压' % (bp.get('blown_day', ''), bp['blown_high']))
    if bp.get('hist_win') is not None:
        tip_parts.append('【历史回溯】触及率 %.1f%% · 成交后T+1止盈胜率 %.1f%% (n=%d)'
                         % (bp['hist_fill'] or 0, bp['hist_win'], bp['hist_n']))
    tip = '&#10;'.join(tip_parts)

    pos_bg = ('#7f1d1d' if bp.get('pos_tier') == 'DEF'
              else ('#b91c1c' if bp.get('pos_tier') == 'TOP' else '#1e3a8a'))
    res_tag = (' <span style="background:#dc2626;color:#fff;padding:1px 5px;border-radius:4px;font-size:10px;font-weight:800">★双锚</span>'
               if bp.get('is_resonance') else '')
    zt_short = ('板均%.2f' % bp['zt_avg']) if bp.get('zt_avg') else '无近板'

    return (
        '<td style="text-align:left;white-space:nowrap;line-height:1.52;background:#fffdf5;border-left:3px solid #d97706;padding:7px 9px" title="%s">'
        '<span style="background:#fef2f2;color:#b91c1c;border:1.5px solid #fca5a5;padding:1px 6px;border-radius:4px;font-weight:800;font-size:12px">【买】%s</span> '
        '<span style="background:%s;color:#fff;padding:1px 6px;border-radius:4px;font-weight:700;font-size:10.5px">● 仓位 %s ●</span>%s<br>'
        '<span style="background:#fff1f2;color:#be123c;padding:1px 5px;border-radius:4px;font-weight:700;font-size:11px">【止盈】%s (半仓锁利/余仓看均线)</span> '
        '<span style="font-size:10.5px;color:#475569">MA5 %.2f·%s</span><br>'
        '<span style="background:#ecfdf5;color:#047857;padding:1px 5px;border-radius:4px;font-weight:700;font-size:10.5px">【止损】D2&lt;%.2f(-3%%) · 防守%.2f</span> '
        '<span style="font-size:10.5px;color:#991b1b;font-weight:700">🚫不追&gt;%.2f</span>'
        '</td>'
        % (tip, bp['buy_range_str'], pos_bg, s_pos, res_tag,
           tp_str, bp['ma5_next'], zt_short,
           cut_px, bp['stop_px'], bp['chase_max'])
    )


def xlsx_fields(bp):
    """自适应兼容 V2(6列) 与 V3.5+(9列) Excel 表头，防止旧版 gen_daily_all.py 未替换时列宽错位。"""
    is_legacy_27 = False
    try:
        caller_hdrs = sys._getframe(1).f_locals.get('hdrs1')
        if isinstance(caller_hdrs, (list, tuple)) and len(caller_hdrs) == 27:
            is_legacy_27 = True
    except Exception:
        pass

    if not bp:
        return ('', '', '', '', '', '') if is_legacy_27 else ('', '', '', '', '', '', '', '', '')

    tp_str = bp.get('tp_range_str') or ('%.2f ~ %.2f' % (round(bp['buy_lo'] * 1.04, 2), round(bp['buy_hi'] * 1.06, 2)))
    cut_px = bp.get('d2_cut_px') or round((bp['buy_lo'] + bp['buy_hi']) / 2.0 * 0.97, 2)
    s_pos = bp.get('single_pos') or '15%~20%'

    if is_legacy_27:
        return (
            '%s (%s) | 仓位:%s' % (bp['buy_range_str'], bp['buy_pct_str'], s_pos),
            '%s | 止盈:%s' % (bp['anchor_type'], tp_str),
            bp['ma5_next'],
            bp['zt_avg'] if bp.get('zt_avg') is not None else '—',
            bp['chase_max'],
            '%s %.2f | D2<%.2f' % (bp['stop_lbl'], bp['stop_px'], cut_px),
        )
    return (
        s_pos,
        '%s (%s)' % (bp['buy_range_str'], bp['buy_pct_str']),
        '%s (+4%%~+6%%)' % tp_str,
        'D2<%.2f (-3%%)' % cut_px,
        '%s %.2f' % (bp['stop_lbl'], bp['stop_px']),
        bp['chase_max'],
        bp['anchor_type'],
        bp['ma5_next'],
        bp['zt_avg'] if bp.get('zt_avg') is not None else '—',
    )


def collect_today_all_picks(mmdd):
    """收集当日全部任务（10模型 + 埋伏T1~T7 + 沪主板放量）入选个股用于生成独立买点总表。"""
    picked = {}

    def _add(sym, name, label, tk_code):
        if not sym or sym.startswith('bj'):
            return
        p = picked.setdefault(sym, {'name': name, 'labels': [], 'primary_task': tk_code})
        if name and not p['name']:
            p['name'] = name
        if label not in p['labels']:
            p['labels'].append(label)

    for pref, tk, lkey, tname, _fam in SOURCES:
        fn = '%s_%s.json' % (pref, mmdd)
        if not os.path.exists(fn):
            continue
        try:
            d = json.load(open(fn, encoding='utf-8'))
        except Exception:
            continue
        for x in d.get(lkey, []) or []:
            if tk == 'T6' and x.get('tier') and x.get('tier') != '核心档':
                continue
            sym = x.get('symbol') or x.get('sym')
            if not sym and x.get('code'):
                c = str(x['code'])
                sym = ('sh' if c.startswith('6') else 'sz') + c
            _add(sym, x.get('name', ''), tname, tk)

    hw_fn = '高胜率埋伏_%s.json' % mmdd
    if os.path.exists(hw_fn):
        try:
            hd = json.load(open(hw_fn, encoding='utf-8'))
            for pi in range(7):
                for x in hd.get('part%d' % pi, []) or []:
                    c = str(x.get('code', ''))
                    if len(c) == 6:
                        sym = ('sh' if c.startswith('6') else 'sz') + c
                        _add(sym, x.get('name', ''), '埋伏T%d' % (pi + 1), x.get('task') or 'T1')
        except Exception:
            pass
    return picked


def render_standalone_html(run_d, bt_out, rows):
    n_res = sum(1 for r in rows if r['bp']['is_resonance'])
    n_zt = sum(1 for r in rows if r['bp'].get('zt_avg') is not None)
    dual_st = (bt_out.get('anchor_summary') or {}).get('DUAL_RES') or {}
    chase_st = (bt_out.get('anchor_summary') or {}).get('CHASE_HIGH') or {}

    def _f(v, s=''):
        return ('%.1f%s' % (v, s)) if v is not None else '—'

    kpis = ''.join([
        '<div class="kpi"><div class="kv">%d</div><div class="kt">今日入选标的总数</div></div>' % len(rows),
        '<div class="kpi"><div class="kv">%d</div><div class="kt">★5日线×前板均价共振票</div></div>' % n_res,
        '<div class="kpi"><div class="kv">%s</div><div class="kt">双锚共振历史T+1胜率</div></div>' % _f(dual_st.get('s2_win'), '%'),
        '<div class="kpi"><div class="kv">%s vs %s</div><div class="kt">双锚低吸均值 vs 追高均值</div></div>'
        % (('%+.2f%%' % dual_st['s2_avg']) if dual_st.get('s2_avg') is not None else '—',
           ('%+.2f%%' % chase_st['s2_avg']) if chase_st.get('s2_avg') is not None else '—'),
    ])

    # 表1：5 类买点锚点历史回溯对比表
    anc_trs = []
    for k, lab in ANCHOR_STRATEGIES:
        st = (bt_out.get('anchor_summary') or {}).get(k) or {}
        is_ch = (k == 'CHASE_HIGH')
        is_du = (k == 'DUAL_RES')
        cls = ' class="hi"' if is_du else (' class="muted"' if is_ch else '')
        s2w, s2a = st.get('s2_win'), st.get('s2_avg')
        d3w, d3a = st.get('d3_win'), st.get('d3_avg')
        anc_trs.append(
            '<tr%s><td class="tl"><b>%s</b></td><td>%d</td><td>%d (%s)</td>'
            '<td class="%s"><b>%s</b></td><td class="%s"><b>%s</b></td>'
            '<td class="%s">%s</td><td class="%s">%s</td><td class="up">%s</td></tr>'
            % (cls, lab, st.get('eligible', 0), st.get('n_fill', 0), _f(st.get('fill_rate'), '%'),
               'up' if (s2w or 0) >= 50 else 'down', _f(s2w, '%'),
               'up' if (s2a or 0) > 0 else 'down', ('%+.2f%%' % s2a) if s2a is not None else '—',
               'up' if (d3w or 0) >= 50 else 'down', _f(d3w, '%'),
               'up' if (d3a or 0) > 0 else 'down', ('%+.2f%%' % d3a) if d3a is not None else '—',
               _f(st.get('zt1_rate'), '%'))
        )

    # 表2：各模型历史最优日内回踩带校准表
    tk_trs = []
    for _pref, tk, _lk, tname, _fam in SOURCES:
        tc = (bt_out.get('task_opt') or {}).get(tk) or {}
        st = tc.get('stats') or {}
        tk_trs.append(
            '<tr><td class="tl"><b>%s</b></td><td><b>%+.1f%% ~ %+.1f%%</b></td>'
            '<td>+%0.1f%%</td><td>%d (%s)</td>'
            '<td class="%s"><b>%s</b></td><td class="%s">%s</td></tr>'
            % (tname, tc.get('opt_lo_pct', -1.5), tc.get('opt_hi_pct', 0.0),
               tc.get('chase_max_pct', 3.0), st.get('n_fill', 0), _f(st.get('fill_rate'), '%'),
               'up' if (st.get('s2_win') or 0) >= 50 else 'down', _f(st.get('s2_win'), '%'),
               'up' if (st.get('s2_avg') or 0) > 0 else 'down',
               ('%+.2f%%' % st['s2_avg']) if st.get('s2_avg') is not None else '—')
        )

    # 表3：今日逐票参考买点主表（双锚共振与多源共振排最前）
    stock_trs = []
    for idx, r in enumerate(rows, 1):
        bp = r['bp']
        b_cls = 'res-tag' if bp['is_resonance'] else 'anc-tag'
        zt_cell = ('<b>%.2f</b><span class="nm">%s · %s(%d日前)</span>'
                   % (bp['zt_avg'], bp['zt_kind'], bp['zt_day'][5:], bp['zt_gap'])) if bp.get('zt_avg') else '<span class="na">近40日无板</span>'
        hw_cell = ('<b>%.1f%%</b><span class="nm">触及%.0f%% · n=%d</span>'
                   % (bp['hist_win'], bp['hist_fill'] or 0, bp['hist_n'])) if bp.get('hist_win') is not None else '<span class="na">积累中</span>'
        mc_txt = ('%.1f' % r['mktcap_yi']) if r.get('mktcap_yi') else '—'
        stock_trs.append(
            '<tr%s><td>%d</td><td class="tl"><b>%s</b></td><td class="mono">%s</td>'
            '<td>%s</td><td class="tl">%s</td><td><b>%.2f</b></td>'
            '<td><span class="pos-pill">● %s ●</span></td>'
            '<td class="bp-col"><b>【买】%s</b><span class="nm">%s · 🚫不追&gt;%.2f</span></td>'
            '<td class="tp-col"><b class="up">【止盈】%s</b><span class="nm">+4%%~+6%%分批 / 封板留</span></td>'
            '<td class="sl-col"><b class="down">D2&lt;%.2f</b><span class="nm">防守 %.2f(%s)</span></td>'
            '<td><span class="%s">%s</span></td>'
            '<td><b>%.2f</b><span class="nm">MA20 %.2f</span></td>'
            '<td>%s</td>'
            '<td class="up">%s</td></tr>'
            % (' class="hi"' if bp['is_resonance'] else '',
               idx, r['name'], r['symbol'][2:], mc_txt, '、'.join(r['labels']), bp['c0'],
               bp.get('single_pos', '15%~20%'),
               bp['buy_range_str'], bp['buy_pct_str'], bp['chase_max'],
               bp.get('tp_range_str', '—'),
               bp.get('d2_cut_px') or bp['stop_px'], bp['stop_px'], bp['stop_lbl'],
               b_cls, bp['anchor_type'],
               bp['ma5_next'], bp['ma20'], zt_cell, hw_cell)
        )
    if not stock_trs:
        stock_trs.append('<tr><td colspan="14" class="na" style="padding:20px">今日暂无选股记录</td></tr>')

    return """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>每日选票参考买点与锚点回溯 · %(date)s</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f4f6fa;color:#1e293b;line-height:1.55;padding:20px}
.wrap{max-width:1300px;margin:0 auto}
header{background:linear-gradient(135deg,#0f172a,#1e3a5f);color:#fff;border-radius:14px;padding:24px 28px;margin-bottom:16px}
header h1{font-size:22px;margin-bottom:6px}header .sub{color:#cbd5e1;font-size:13px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:18px}
.kpi{background:#fff;border-radius:12px;padding:16px;text-align:center;box-shadow:0 2px 10px rgba(15,23,42,.06)}
.kpi .kv{font-size:24px;font-weight:800;color:#1e3a5f}.kpi .kt{font-size:12px;color:#64748b;margin-top:4px}
.card{background:#fff;border-radius:14px;padding:22px;box-shadow:0 2px 12px rgba(15,23,42,.06);margin-bottom:18px}
.card h2{font-size:16px;color:#0f172a;margin-bottom:10px;display:flex;gap:8px;align-items:center}
.card h2::before{content:"";width:4px;height:18px;background:#2563eb;border-radius:2px}
.meta{font-size:12.5px;color:#64748b;margin-bottom:12px;line-height:1.75}
.table-scroll{overflow-x:auto}
table{width:100%%;border-collapse:collapse;font-size:12.5px}
th,td{padding:9px 7px;text-align:center;white-space:nowrap;border-bottom:1px solid #eef2f6}
th{background:#f1f5f9;color:#334155;font-weight:600;font-size:11.5px}
td.tl{text-align:left;white-space:normal;min-width:110px}
.mono{font-family:monospace;color:#475569}
.nm{display:block;font-size:10.5px;color:#8a99a8;font-weight:400}
.bp-col{background:#fffbeb;color:#92400e;font-size:13px;border-left:2px solid #f59e0b}
.tp-col{background:#fff1f2;font-size:12.5px}.sl-col{background:#ecfdf5;font-size:12.5px}
.pos-pill{display:inline-block;background:#1e3a8a;color:#fff;padding:2px 7px;border-radius:6px;font-weight:800;font-size:11px}
tr.hi{background:#fef2f2}tr.muted{background:#f8fafc;color:#64748b}
.res-tag{background:#fee2e2;color:#b91c1c;padding:2px 7px;border-radius:6px;font-weight:700;font-size:11px}
.anc-tag{background:#eff6ff;color:#1d4ed8;padding:2px 7px;border-radius:6px;font-weight:600;font-size:11px}
.up{color:#c0392b;font-weight:600}.down{color:#15803d;font-weight:600}.na{color:#94a3b8}
.notes{font-size:12px;color:#64748b;line-height:1.9;margin-top:12px}.notes li{margin-left:18px;margin-bottom:5px}
footer{text-align:center;color:#94a3b8;font-size:12px;margin:20px 0 8px}
@media(max-width:760px){body{padding:12px}.kpis{grid-template-columns:repeat(2,1fr)}}
</style></head><body><div class="wrap">
<header><h1>每日选票参考买点区间 · 5日线 × 上次涨停均价 × 过往回溯校准（%(date)s）</h1>
<div class="sub">融合「动态 5 日均线 + 近 40 日前次涨停四价重心均价 + 各模型历史回溯最优回踩幅度」· 自动给出每只选票的低吸挂单参考区、追高警戒线与破位防守位</div></header>
<div class="kpis">%(kpis)s</div>

<div class="card"><h2>一、今日全部选票 · 逐只参考买点区间速查表（★双锚共振与多模型共振优先）</h2>
<div class="meta">读法：<b>参考买点区间</b>为次一交易日（09:25 确认未出现 &lt;-3%% 深低开破位的前提下）盘中分时回踩的理想低吸观察带；当<b>动态 5 日线</b>与<b>上次涨停均价/顶底位</b>间距在 2.8%% 以内重合时标红为<b>「★双锚共振」</b>（技术均线与前板主力成本双重支撑）。若早盘直接冲过「放弃追高线」则宁可放弃不追高。</div>
<div class="table-scroll"><table>
<tr><th>#</th><th>名称</th><th>代码</th><th>市值(亿)</th><th>命中任务来源</th><th>今日收盘</th>
<th>★单票参考仓位</th><th>🎯着重买点区间</th><th>💰着重S2止盈卖点</th><th>🛡️着重截断/防守位</th>
<th>买点锚点依据</th><th>动态5日线</th><th>上次涨停均价</th><th>同锚点历史胜率</th></tr>
%(stock_trs)s</table></div></div>

<div class="card"><h2>二、过往历史回溯实证：5 类技术锚点买点 vs 追高对照（共 %(mat_n)d 笔到期信号）</h2>
<div class="meta">为什么不追高、要等回踩 5 日线与前板均价？下表用本系统全历史选股信号按真实 T+1 成本回测（以实际低吸成交价为基准计算次日 S2 冲高止盈与 T+3 净收益，自动剔除一字涨停及 09:25 深低开 &lt;-3%% 撤单样本）：</div>
<div class="table-scroll"><table>
<tr><th>买点锚点策略</th><th>符合条件样本</th><th>盘中触及成交数(触及率)</th>
<th>成交后T+1止盈胜率</th><th>成交后T+1平均收益</th><th>T+3波段胜率</th><th>T+3平均收益</th><th>买入当日触板率</th></tr>
%(anc_trs)s</table></div></div>

<div class="card"><h2>三、各选股模型历史回溯校准的「最优日内低吸回撤带」</h2>
<div class="table-scroll"><table>
<tr><th>选股模型</th><th>历史最优买点区间(相对昨收)</th><th>放弃追高上限</th>
<th>历史成交样本(触及率)</th><th>区间内买入T+1胜率</th><th>区间内买入T+1均值</th></tr>
%(tk_trs)s</table></div>
<ul class="notes">
<li><b>上次涨停均价口径</b>：取近 40 个交易日内最近一次涨停 K 线的四价重心均价 <code>(开盘 + 最高 + 最低 + 收盘) / 4</code>，近似涨停当日分时均价线筹码密集区；若前板距今涨幅已大、均价不在明日日内可达范围内（偏离超 5.5%%），系统会自动切换为上方动态 5 日线作为主支撑锚点，绝不输出脱离现价的无效挂单价。</li>
<li><b>动态 5 日线口径</b>：<code>(近 4 日收盘之和 + 今日收盘) / 5</code>，即明日平盘开出时软件上真实的 MA5 点位，消除静态昨收 MA5 在趋势上行时的滞后误差。</li>
<li>全部买点区间、追高上限与防守位均为客观技术支撑与历史统计推算，实盘需结合大盘环境与盘口承接独立判断，不构成任何买卖建议。</li>
</ul></div>
<footer>技术形态研究 · 买点锚点回溯校准 · 客观记录</footer>
</div></body></html>""" % dict(
        date=run_d, kpis=kpis, stock_trs=''.join(stock_trs),
        mat_n=bt_out.get('matured_signals', 0),
        anc_trs=''.join(anc_trs), tk_trs=''.join(tk_trs)
    )


def main():
    cal_only = '--calibrate-only' in sys.argv
    run_d = None
    for a in sys.argv[1:]:
        if a.startswith('--date='):
            run_d = DU.resolve_mmdd(a.split('=', 1)[1])
        elif not a.startswith('--'):
            run_d = DU.resolve_mmdd(a)

    if not run_d:
        d_lat, _ = DU.latest_date_across(['greentrend', 'daily_review', 'wave_descent'])
        run_d = d_lat or DU.bj_today_str('%Y-%m-%d')
    mmdd = DU.mmdd_of(run_d)

    t0 = time.time()
    bt_out = calibrate_historical_buy_points(run_d)
    print('[buy-point] 历史回溯校准完成 (%d 笔到期信号, 耗时 %.1fs)' % (bt_out['matured_signals'], time.time() - t0), flush=True)
    if cal_only:
        return

    picked = collect_today_all_picks(mmdd)
    bp_map = compute_for_symbols({s: info['primary_task'] for s, info in picked.items()}, run_d=run_d)

    # 读取市值缓存辅助展示
    hq_fn = 'hq_cache_%s.json' % run_d.replace('-', '')
    hq = json.load(open(hq_fn, encoding='utf-8')) if os.path.exists(hq_fn) else {}

    rows = []
    for sym, info in picked.items():
        bp = bp_map.get(sym)
        if not bp:
            continue
        mc = (hq.get(sym) or {}).get('mktcap_yi')
        in_3080 = (mc is not None and 30.0 <= mc <= 80.0)
        rows.append({
            'symbol': sym, 'name': info['name'], 'labels': info['labels'],
            'n_src': len(info['labels']), 'mktcap_yi': mc, 'in_3080': in_3080,
            'bp': bp,
        })

    # 排序：5日线×前板均价双锚共振优先 -> 30-80亿核心池优先 -> 多来源共振数降序 -> 历史锚点胜率降序
    rows.sort(key=lambda r: (
        0 if r['bp']['is_resonance'] else 1,
        0 if r['in_3080'] else 1,
        -r['n_src'],
        -(r['bp'].get('hist_win') or 0),
    ))

    hfn = '选票买点与锚点回溯_%s.html' % mmdd
    open(hfn, 'w', encoding='utf-8').write(render_standalone_html(run_d, bt_out, rows))
    json.dump({'date': run_d, 'n': len(rows),
               'rows': [{'symbol': r['symbol'], 'name': r['name'], 'labels': r['labels'],
                         'mktcap_yi': r['mktcap_yi'], **r['bp']} for r in rows]},
              open('选票买点_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('[buy-point] 生成 %s | 今日选票 %d 只 (双锚共振 %d 只)'
          % (hfn, len(rows), sum(1 for r in rows if r['bp']['is_resonance'])), flush=True)


if __name__ == '__main__':
    main()
