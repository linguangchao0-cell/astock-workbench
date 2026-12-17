# -*- coding: utf-8 -*-
"""任务⑨ 首板·洗盘震荡 5-10 天选股（2026-11-18 新增）。

模式：
  1) 近期第一个涨停（首板），且首板前 20 个交易日无涨停（低位首板、确认"第一个"）；
  2) 首板之后进入洗盘震荡，到当前经历 5-10 个交易日，期间无再涨停（未二次启动）；
  3) 震荡区间振幅 ≤15%，且不跌破首板最低（容差 2%，守住主力成本）；
  4) 当日量能萎缩（量比<1）、小阴小阳（|涨跌|≤3%），在洗盘末端埋伏，等第二波。
  5) 仅在"首次触发"（前一日不满足）时输出，同票洗盘期不重复。
定位：洗盘首次企稳的短线信号（回测 T+1 胜率约 64%，持有 T+3/T+5 无统计优势），
     不是趋势启动确认，不做买卖建议。

用法：python3 consolidation9_screen.py [YYYYMMDD]
产物：cons9_{MMDD}.json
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

# 阈值
WASH_MIN, WASH_MAX = 5, 10      # 洗盘震荡交易日区间
PREV_NOBAR = 20                  # 首板前无涨停回看
RANGE_MAX = 15.0                 # 洗盘区间振幅上限
LOW_TOL = 2.0                    # 跌破首板最低容差 %


def _board_rate(symbol):
    code = symbol[2:]
    return 1.2 if code.startswith(('688', '300', '301', '302')) else 1.1


def _vol_ratio(vols, j):
    p = sum(vols[max(0, j - 20):j]) / min(20, j)
    return vols[j] / p if p else 0


def _is_zt(highs, closes, rate, j):
    return closes[j] >= round(closes[j - 1] * rate + 1e-8, 2) - 1e-6


def judge(symbol, kl):
    if not kl or len(kl) < 40:
        return None
    closes = [float(k['close']) for k in kl]
    vols = [float(k['volume']) for k in kl]
    highs = [float(k['high']) for k in kl]
    lows = [float(k['low']) for k in kl]
    i = len(closes) - 1
    cur = closes[i]
    rate = _board_rate(symbol)

    zt_set = {j for j in range(1, i + 1) if _is_zt(highs, closes, rate, j)}
    if not zt_set:
        return None
    # 从最新日倒推寻找 5-10 天内的真实收盘封板首板（修复旧版取 70 日首根触板漏判近期首板的 Bug）
    t0 = None
    for cand_t in range(i - WASH_MIN, max(0, i - WASH_MAX) - 1, -1):
        if cand_t not in zt_set:
            continue
        if any(u in zt_set for u in range(max(1, cand_t - PREV_NOBAR), cand_t)):
            continue
        if any(u in zt_set for u in range(cand_t + 1, i + 1)):
            continue
        t0 = cand_t
        break
    if t0 is None:
        return None
    gap = i - t0
    # 3) 洗盘区间振幅、守首板最低
    seg = kl[t0 + 1:i + 1]
    seg_lo = min(lows[t0 + 1:i + 1])
    seg_hi = max(highs[t0 + 1:i + 1])
    if (seg_hi / seg_lo - 1) * 100 > RANGE_MAX:
        return None
    zt_low = float(kl[t0]['low'])
    if seg_lo < zt_low * (1 - LOW_TOL / 100):
        return None
    # 4) 缩量、小阴小阳
    vr = _vol_ratio(vols, i)
    if vr > 1:
        return None
    chg = (cur / closes[i - 1] - 1) * 100
    if abs(chg) > 3:
        return None

    return {
        'name': kl[i].get('name', ''), 'symbol': symbol, 'code': symbol[2:],
        'board': P.board_of(symbol), 'trade': round(cur, 2), 'chg': round(chg, 2),
        'zt_day': kl[t0]['day'], 'gap': gap, 'vr': round(vr, 2),
        'range': round((seg_hi / seg_lo - 1) * 100, 1),
        'day': kl[i]['day'],
    }


def _scan_one(args):
    sym, it = args
    if P.is_st(it.get('name', '')) or P.board_of(sym) != '主板':
        return None
    kl = P.get_kline(sym, 70)
    r = judge(sym, kl)
    if not r:
        return None
    # 只在首次触发时输出：前一日若已满足条件则跳过（避免同票洗盘期连续重复）
    if len(kl) >= 2 and judge(sym, kl[:-1]):
        return None
    r['name'] = it['name']
    r['amount_yi'] = round(float(it.get('amount', 0) or 0) / 1e8, 2)
    r['turn'] = round(float(it.get('turnoverratio', 0) or 0), 2)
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
        'wash': [WASH_MIN, WASH_MAX], 'range_max': RANGE_MAX}, 'hits': hits}
    fn = 'cons9_%s.json' % mdd
    json.dump(out, open(fn, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('[输出] %s 命中 %d 只' % (fn, len(hits)))


if __name__ == '__main__':
    main()
