# -*- coding: utf-8 -*-
"""近一年涨停事件全市场扫描（为「涨停分档回测 A」与「涨停接力形态 B」提供事件样本）

口径：
  - 涨停＝当日收盘封在涨停价（主板10%，四舍五入到分），且当日涨幅落在 9.5%~10.5%
  - 连板数＝该日往前连续封板涨停的天数
  - 前向收益：T+1/T+3/T+5 = 后续第1/3/5个交易日收盘 / 涨停日收盘 - 1（与每日汇总口径一致，入选价=涨停日收盘）
  - 次日涨停率（含炸板）：次日最高价 >= 涨停日收盘价的涨停价
  - 剔除 ST/退市、科创688、创业300/301/302、北交所
输出：zt_year_events.json
"""
import json, os, sys, time, statistics
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal, ROUND_HALF_UP

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import greentrend_screen as G
import longgreen_screen as L

OUT = 'zt_year_events.json'


def sma(v, n):
    return sum(v[-n:]) / n if len(v) >= n else None


def limit_price(prev):
    return float(Decimal(str(prev * 1.1)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def features(cl):
    """在给定收盘序列上算 MACD 相关指标（返回 hist 数组）"""
    return G.calc_macd(cl)


def rsi14(c, i, p=14):
    if i < p + 1:
        return None
    ups = downs = 0.0
    for k in range(i - p + 1, i + 1):
        d = c[k] - c[k - 1]
        if d > 0:
            ups += d
        else:
            downs -= d
    if downs == 0:
        return 100.0
    return 100 - 100 / (1 + ups / downs)


def scan_one(sym, name):
    kl = G.get_kline(sym, 260)
    if not kl or len(kl) < 60:
        return []
    dates = [k['day'][:10] for k in kl]
    cl = [float(k['close']) for k in kl]
    hi = [float(k['high']) for k in kl]
    lo = [float(k['low']) for k in kl]
    op = [float(k['open']) for k in kl]
    vo = [float(k['volume']) for k in kl]
    dif, dea, hist = G.calc_macd(cl)
    n = len(cl)
    ev = []
    for i in range(20, n):          # 前20根用于MA20/MACD热身
        prev = cl[i - 1]
        if prev <= 0:
            continue
        chg = (cl[i] / prev - 1) * 100
        limp = limit_price(prev)
        if not (9.5 <= chg <= 10.5 and cl[i] >= limp - 1e-6):
            continue
        # 连板数
        lbc = 1
        j = i - 1
        while j >= 1:
            p2 = cl[j - 1]
            if p2 > 0 and 9.5 <= (cl[j] / p2 - 1) * 100 <= 10.5 and cl[j] >= limit_price(p2) - 1e-6:
                lbc += 1
                j -= 1
            else:
                break
        # MACD / 均线
        h = hist[i]
        red = 0
        jj = i
        while jj >= 0 and hist[jj] > 0:
            red += 1
            jj -= 1
        ma5, ma10, ma20, ma60 = sma(cl[:i + 1], 5), sma(cl[:i + 1], 10), sma(cl[:i + 1], 20), sma(cl[:i + 1], 60)
        ma20_5 = sma(cl[:i - 4], 20) if i >= 24 else None
        dev = (cl[i] / ma20 - 1) * 100 if ma20 else None
        chg20 = (cl[i] / cl[i - 20] - 1) * 100 if i >= 20 else None
        v5 = statistics.mean(vo[i - 5:i]) if i >= 5 else None
        vr = (vo[i] / v5) if v5 else None
        # —— 增强因子 ——
        opn = (op[i] / prev - 1) * 100
        open_limit = op[i] >= limp - 1e-6
        lowoff = (limp - lo[i]) / limp * 100
        base_i = i - lbc
        cum = (cl[i] / cl[base_i] - 1) * 100 if base_i >= 0 else None
        w250 = cl[max(0, i - 250):i]
        hi250 = max(w250) if w250 else cl[i]
        newhigh = cl[i] >= hi250 - 1e-6
        dhi = (cl[i] / hi250 - 1) * 100 if hi250 else None
        dev5 = (cl[i] / ma5 - 1) * 100 if ma5 else None
        dev10 = (cl[i] / ma10 - 1) * 100 if ma10 else None
        _rsi = rsi14(cl, i)
        _bstd = statistics.pstdev(cl[i - 19:i + 1]) if i >= 19 else None
        bup = (ma20 + 2 * _bstd) if (ma20 and _bstd) else None
        bollpos = (cl[i] / bup - 1) * 100 if bup else None
        amp20 = statistics.mean([(hi[k] - lo[k]) / cl[k - 1] * 100 for k in range(i - 20, i)]) if i >= 21 else None
        rng20 = (max(cl[i - 20:i]) / min(cl[i - 20:i]) - 1) * 100 if i >= 20 else None
        # 前向收益
        r1 = (cl[i + 1] / cl[i] - 1) * 100 if i + 1 < n else None
        r3 = (cl[i + 3] / cl[i] - 1) * 100 if i + 3 < n else None
        r5 = (cl[i + 5] / cl[i] - 1) * 100 if i + 5 < n else None
        # 次日/3日内是否触及涨停（含炸板）：以涨停日收盘价为基准算涨停价
        zt1 = None
        if i + 1 < n:
            zt1 = hi[i + 1] >= limit_price(cl[i]) - 1e-6
        # 次日是否收盘封板（真正的「晋级下一板」）
        ztc1 = None
        if i + 1 < n:
            ztc1 = cl[i + 1] >= limit_price(cl[i]) - 1e-6
        zt3 = None
        if i + 3 < n:
            zt3 = any(hi[i + k] >= limit_price(cl[i]) - 1e-6 for k in (1, 2, 3))
        amt = round(vo[i] * cl[i] / 1e8, 2)
        # 振幅：刻画「一字板 vs 分歧转一致」，amp=(high-low)/前收
        amp = round((hi[i] - lo[i]) / prev * 100, 2)
        # 可执行口径：次日开盘价买入（一字板当日买不到，按次日开盘算）
        gap = ro1 = ro3 = ro5 = None
        if i + 1 < n and op[i + 1] > 0:
            gap = round((op[i + 1] / cl[i] - 1) * 100, 2)
            ro1 = round((cl[i + 1] / op[i + 1] - 1) * 100, 2)
        if i + 3 < n and op[i + 1] > 0:
            ro3 = round((cl[i + 3] / op[i + 1] - 1) * 100, 2)
        if i + 5 < n and op[i + 1] > 0:
            ro5 = round((cl[i + 5] / op[i + 1] - 1) * 100, 2)
        ev.append({
            'code': sym[-6:], 'sym': sym, 'name': name, 'day': dates[i], 'lbc': lbc,
            'chg': round(chg, 2), 'close': round(cl[i], 2), 'amt': amt, 'amp': amp,
            'gap': gap, 'ro1': ro1, 'ro3': ro3, 'ro5': ro5,
            'hist': round(h, 3), 'red': red,
            'ma20': round(ma20, 2) if ma20 else None, 'dev': round(dev, 2) if dev is not None else None,
            'ma20up': (ma20 > ma20_5) if (ma20 and ma20_5) else None,
            'ma60': round(ma60, 2) if ma60 else None,
            'above60': (cl[i] > ma60) if ma60 else None,
            'chg20': round(chg20, 1) if chg20 is not None else None,
            'vr': round(vr, 2) if vr else None,
            'opn': round(opn, 2), 'open_limit': open_limit, 'lowoff': round(lowoff, 2),
            'cum': round(cum, 1) if cum is not None else None, 'newhigh': newhigh,
            'dhi': round(dhi, 1) if dhi is not None else None,
            'dev5': round(dev5, 1) if dev5 is not None else None,
            'dev10': round(dev10, 1) if dev10 is not None else None,
            'rsi': round(_rsi, 1) if _rsi is not None else None,
            'bollpos': round(bollpos, 1) if bollpos is not None else None,
            'amp20': round(amp20, 2) if amp20 is not None else None,
            'rng20': round(rng20, 1) if rng20 is not None else None,
            'r1': round(r1, 2) if r1 is not None else None,
            'r3': round(r3, 2) if r3 is not None else None,
            'r5': round(r5, 2) if r5 is not None else None,
            'zt1': zt1, 'zt3': zt3, 'ztc1': ztc1,
        })
    return ev


def main():
    pool = G.get_all_pool()
    syms = [(s, it['name']) for s, it in pool.items()
            if not G.is_st(it['name']) and not G.exclude_board(s)]
    print('[scan] 待扫 %d 只' % len(syms), file=sys.stderr)
    all_ev = []
    done = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(scan_one, s, nm): s for s, nm in syms}
        for f in as_completed(futs):
            done += 1
            try:
                all_ev.extend(f.result() or [])
            except Exception as e:
                print('[scan] %s 失败 %s' % (futs[f], e), file=sys.stderr)
            if done % 200 == 0:
                el = time.time() - t0
                print('[scan] %d/%d  事件%d  用时%.0fs' % (done, len(syms), len(all_ev), el), file=sys.stderr)
                json.dump({'events': all_ev, 'partial': True}, open(OUT, 'w'), ensure_ascii=False)
    all_ev.sort(key=lambda x: (x['day'], x['code']))
    json.dump({'events': all_ev, 'n_stock': len(syms),
               'span': [all_ev[0]['day'], all_ev[-1]['day']] if all_ev else [],
               'n_event': len(all_ev)}, open(OUT, 'w'), ensure_ascii=False)
    print('[scan] 完成 事件 %d 条 覆盖 %s~%s 用时%.0fs' % (
        len(all_ev), all_ev[0]['day'] if all_ev else '-', all_ev[-1]['day'] if all_ev else '-',
        time.time() - t0), file=sys.stderr)


if __name__ == '__main__':
    main()
