# -*- coding: utf-8 -*-
"""任务⑧ 地量→放量确认选股（2026-11-18 新增，口径按用户澄清）。

模式（沈阳机床 2026-11-17 地量、11-18 放量涨停）：
  1) 昨日地量：昨日量比(昨日量/前20日均量)≤0.70、且为近 10 日最低量；
  2) 今日明显放量：今日量/昨日量 ≥2.0（环比翻倍以上），且今日收阳；
  3) 今日距近 30 日高点仍有回撤（不追绝对高位）；
  4) 强势前置：近 9 个交易日内有涨停。
  票池：仅沪深主板（剔除 ST/退市、北交所、创业板、科创板）。
定位：在放量当天确认"地量→放量"组合，偏右侧、隔日超短信号。无偏滚动回测
  （近9涨停∩主板，n=40）：T+1 胜率 54.1%/均值 +0.91%；T+3 44.1%/-1.14%；
  T+5 38.7%/-2.85%。次日有惯性、持有越久越弱，需快进快出。不做买卖建议。

用法：python3 dormant_burst_screen.py [YYYYMMDD]
产物：dormant_{MMDD}.json
"""
import json
import sys
import os
import time
from concurrent.futures import ThreadPoolExecutor

PCT = chr(37)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import platform_pullback_screen as P
import date_utils as DU

# 阈值常量
VR_DORMANT = 0.70      # 昨日地量量比上限
EXPAND_MIN = 2.0       # 今日量/昨日量 放大倍数下限
LOOK_BURST = 30        # 主力动作回看窗口
DRAW_MIN = 3.0         # 距高点至少回撤 %（避免绝对高位）
RECENT_LIMIT_DAYS = 9  # 强势前置：近9个交易日内有涨停


def _board_rate(symbol):
    code = symbol[2:]
    return 1.2 if code.startswith(('688', '300', '301', '302')) else 1.1


def _vol_ratio(vols, j):
    p = sum(vols[max(0, j - 20):j]) / min(20, j)
    return vols[j] / p if p else 0


def _has_recent_limit(symbol, closes, i):
    """近 RECENT_LIMIT_DAYS 个交易日（含当日）是否出现过封板涨停。"""
    lim = _board_rate(symbol) - 1.0
    for j in range(max(1, i - RECENT_LIMIT_DAYS + 1), i + 1):
        if closes[j] >= closes[j - 1] * (1 + lim) * 0.999:
            return True
    return False


def judge(symbol, kl):
    if not kl or len(kl) < 62:
        return None
    closes = [float(k['close']) for k in kl]
    vols = [float(k['volume']) for k in kl]
    highs = [float(k['high']) for k in kl]
    i = len(closes) - 1
    cur = closes[i]

    # 1) 昨日地量
    if _vol_ratio(vols, i - 1) > VR_DORMANT:
        return None
    if vols[i - 1] != min(vols[max(0, i - 10):i]):
        return None
    # 2) 今日放量收阳
    expand = vols[i] / vols[i - 1]
    chg = (cur / closes[i - 1] - 1) * 100
    if expand < EXPAND_MIN or chg <= 0:
        return None
    # 3) 距高点仍有回撤（不追绝对高位）
    peak = max(closes[max(0, i - LOOK_BURST + 1):i + 1])
    drawdown = (cur / peak - 1) * 100
    if drawdown > -DRAW_MIN:
        return None
    # 4) 强势前置：近9个交易日内有涨停（无偏滚动回测 T+1 54.1%/+0.91%，全市场口径仅44%）
    if not _has_recent_limit(symbol, closes, i):
        return None

    return {
        'name': kl[i].get('name', ''), 'symbol': symbol, 'code': symbol[2:],
        'board': P.board_of(symbol), 'trade': round(cur, 2), 'chg': round(chg, 2),
        'vr_y': round(_vol_ratio(vols, i - 1), 2), 'expand': round(expand, 2),
        'drawdown': round(drawdown, 2), 'day': kl[i]['day'],
    }


def _scan_one(args):
    sym, it = args
    if P.is_st(it.get('name', '')) or P.board_of(sym) != '主板':
        return None
    kl = P.get_kline(sym, 70)
    r = judge(sym, kl)
    if not r:
        return None
    r['name'] = it['name']
    r['amount_yi'] = round(float(it.get('amount', 0) or 0) / 1e8, 2)
    r['turn'] = round(float(it.get('turnoverratio', 0) or 0), 2)
    r['mktcap_yi'] = round(float(it.get('mktcap', 0) or 0) / 1e4, 1)
    return r


def main():
    _mkl = P.get_kline('sh000001', 60)
    _def_day = _mkl[-1]['day'] if _mkl else DU.bj_today_str('%Y-%m-%d')
    _arg = [a for a in sys.argv[1:] if not a.startswith('--')]
    today_d = DU.resolve_mmdd(_arg[0], ref_date=_def_day) if _arg else _def_day
    mdd = DU.mmdd_of(today_d)
    pool = P.get_all_pool()
    items = list(pool.items())
    hits = []
    with ThreadPoolExecutor(max_workers=10) as ex:
        for n, r in enumerate(ex.map(_scan_one, items)):
            if r:
                hits.append(r)
            if n % 500 == 0:
                print('  %d/%d' % (n, len(items)), file=sys.stderr)
    hits.sort(key=lambda x: -x['amount_yi'])
    out = {'today': today_d, 'date': today_d, 'rule': {
        'vr_dormant': VR_DORMANT, 'expand_min': EXPAND_MIN, 'look': LOOK_BURST},
        'hits': hits}
    fn = 'dormant_%s.json' % mdd
    json.dump(out, open(fn, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('[输出] %s 命中 %d 只' % (fn, len(hits)))


if __name__ == '__main__':
    main()
