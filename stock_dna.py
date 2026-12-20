# -*- coding: utf-8 -*-
"""
共享「股性 / 封板质量」模块（方案 A）。

- 股性：基于 profile_kline_cache 的日 K（OHLC，约 130 日），逐日复刻涨停价，
  统计盘中最高价触及涨停价（含炸板）的次数，即「近 130 日触板次数」，并给活跃标签。
  涨停价口径复用 winner_pool_daily.limit_price（主板 10% / 创业板科创板 20%，半舍入）。
- 封板质量：从最新 daily_limitup 读取已封板票的首次封板时间、炸板次数、连板数，给质量评级。
纯本地计算，不联网（profile 缺失时由调用方决定是否补拉）。
"""
import glob
import json
import os
try:
    import noon_inject as _ni
except Exception:
    _ni = None

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILE_FN = os.path.join(HERE, 'profile_kline_cache.json')

_profile = None
_dna_cache = {}
_lu = None


def _load_profile():
    global _profile
    if _profile is None:
        _profile = json.load(open(PROFILE_FN, encoding='utf-8')) if os.path.exists(PROFILE_FN) else {}
    return _profile


def _fetch_ohlc(symbol, n=130):
    import time
    import urllib.request
    url = ('https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData'
           '?symbol=%s&scale=240&ma=no&datalen=%d' % (symbol, n))
    hdr = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"}
    for _ in range(3):
        try:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=12).read()
            arr = json.loads(raw.decode('utf-8', 'ignore'))
            if arr:
                return _ni.append(symbol, arr) if _ni else arr
        except Exception:
            time.sleep(0.4)
    return None


def ensure_fresh(symbols, run_d, max_workers=12):
    """把陈旧（末日 != run_d）的 K 线刷新到运行日，回写共享缓存；返回 (刷新数, 失败数)。"""
    kc = _load_profile()
    stale = [s for s in symbols if not kc.get(s) or kc[s][-1].get('day') != run_d]
    if not stale:
        return 0, 0
    from concurrent.futures import ThreadPoolExecutor, as_completed
    ok = 0
    fail = 0
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {ex.submit(_fetch_ohlc, s): s for s in stale}
        for f in as_completed(futs):
            s = futs[f]
            try:
                arr = f.result()
            except Exception:
                arr = None
            if arr:
                kc[s] = arr
                _dna_cache.pop(s, None)
                ok += 1
            else:
                fail += 1
    json.dump(kc, open(PROFILE_FN, 'w', encoding='utf-8'), ensure_ascii=False)
    return ok, fail


def touch_count(symbol, klines=None):
    """近 130 日盘中触板次数（含炸板）。klines 为 OHLC dict 列表，缺省读 profile。"""
    if symbol in _dna_cache:
        return _dna_cache[symbol]
    from decimal import Decimal, ROUND_HALF_UP
    def _lp(prev_c, sym):
        c = sym[2:]
        pct = 0.20 if ((sym.startswith('sh') and c[:3] in ('688', '689')) or (sym.startswith('sz') and c[:3] in ('300', '301', '302'))) else (0.30 if sym.startswith('bj') else 0.10)
        return float(Decimal(str(prev_c * (1.0 + pct))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
    if klines is None:
        klines = _load_profile().get(symbol)
    if not klines:
        _dna_cache[symbol] = None  # 无本地 K 线，调用方按缺失处理
        return None
    cnt = 0
    for i in range(1, len(klines)):
        prev = float(klines[i - 1]['close'])
        high = float(klines[i]['high'])
        zt = _lp(prev, symbol)
        if high >= zt - 1e-9:
            cnt += 1
    _dna_cache[symbol] = cnt
    return cnt


def dna_label(cnt):
    if cnt is None:
        return '无数据'
    if cnt >= 5:
        return '高活跃'
    if cnt >= 2:
        return '活跃'
    if cnt == 1:
        return '一般'
    return '冷门'


def dna_info(symbol, klines=None):
    cnt = touch_count(symbol, klines)
    return {'count': cnt, 'label': dna_label(cnt)}


def _latest_limitup():
    global _lu
    if _lu is None:
        fs = sorted(glob.glob(os.path.join(HERE, 'daily_limitup_*.json')))
        _lu = {}
        if fs:
            d = json.load(open(fs[-1], encoding='utf-8'))
            for h in d['hits']:
                _lu[h['code']] = h
            _lu['_date'] = d['date']
    return _lu


def seal_quality(code):
    """已封板票的封板质量（来自最新一期 daily_limitup）。"""
    lu = _latest_limitup()
    h = lu.get(code)
    if not h:
        return None
    t = h['fbt_raw']
    if t == 92500:
        slot = '一字/秒板'
    elif t <= 100000:
        slot = '早盘封'
    elif t <= 113000:
        slot = '上午封'
    elif t <= 143000:
        slot = '午后封'
    else:
        slot = '尾盘封'
    # 综合质量：连板高度 + 早封 + 不炸板
    score = 0
    if h['lbc'] >= 2:
        score += 2
    if t <= 100000:
        score += 2
    elif t <= 113000:
        score += 1
    if h['zbc'] == 0:
        score += 1
    grade = '强' if score >= 4 else '中' if score >= 2 else '弱'
    return {'date': lu.get('_date'), 'slot': slot, 'fbt': h['fbt'], 'zbc': h['zbc'],
            'lbc': h['lbc'], 'grade': grade}
