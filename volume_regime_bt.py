# -*- coding: utf-8 -*-
"""沪主板放量信号 · 多/空环境回测。
读取全部 volume_surge_sh_*.json，按信号日大盘状态分组，
用日K现算 T+1/T+3 的上涨率、平均收益与涨停率，输出 volume_regime_bt.json。
运行时现算、不硬编码；无次日数据的信号（最近一日）计入 pending 不进统计。
"""
import glob
import json
import os
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

import regime_env as RE

os.chdir(os.path.dirname(os.path.abspath(__file__)))
HDR = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://finance.sina.com.cn'}
KCACHE_FN = 'volume_regime_kline.json'


def fetch(sym, n=40):
    url = ('https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData'
           '?symbol=%s&scale=240&ma=no&datalen=%d' % (sym, n))
    for _ in range(3):
        try:
            raw = urllib.request.urlopen(
                urllib.request.Request(url, headers=HDR), timeout=12).read().decode('utf-8', 'ignore')
            arr = json.loads(raw)
            if arr:
                return sym, [{'day': x['day'][:10], 'close': float(x['close'])} for x in arr]
        except Exception:
            pass
    return sym, None


def load_klines(syms):
    cache = {}
    if os.path.exists(KCACHE_FN):
        cache = json.load(open(KCACHE_FN, encoding='utf-8'))
    miss = [s for s in syms if s not in cache]
    if miss:
        with ThreadPoolExecutor(max_workers=10) as ex:
            futs = {ex.submit(fetch, s): s for s in miss}
            for f in as_completed(futs):
                sym, arr = f.result()
                if arr:
                    cache[sym] = arr
        json.dump(cache, open(KCACHE_FN, 'w', encoding='utf-8'))
    return cache


def fwd_returns(kl, date):
    days = [x['day'] for x in kl]
    if date not in days:
        return None
    i = days.index(date)
    base = kl[i]['close']
    out = {}
    for n, key in ((1, 'r1'), (3, 'r3')):
        if i + n < len(kl):
            out[key] = round((kl[i + n]['close'] / base - 1) * 100, 2)
    return out


def agg(signals):
    if not signals:
        return None
    res = {'n': len(signals)}
    for key, pre in (('r1', 't1'), ('r3', 't3')):
        xs = [s[key] for s in signals if key in s]
        if xs:
            res[pre + '_n'] = len(xs)
            res[pre + '_win'] = round(100 * sum(1 for x in xs if x > 0) / len(xs), 1)
            res[pre + '_avg'] = round(sum(xs) / len(xs), 2)
            res[pre + '_zt'] = round(100 * sum(1 for x in xs if x >= 9.8) / len(xs), 1)
    return res


def main():
    files = sorted(glob.glob('volume_surge_sh_*.json'))
    syms = set()
    raw = []
    used = []
    for fn in files:
        d = json.load(open(fn, encoding='utf-8'))
        if 'today' not in d or 'hits' not in d:
            # 旧格式诊断文件（如 1130 周日回放），口径不一致，跳过
            continue
        date = d['today']
        state = RE.state_of(date)
        for h in d['hits']:
            raw.append({'date': date, 'state': state, 'symbol': h['symbol']})
            syms.add(h['symbol'])
        used.append(fn)
    files = used
    print('放量信号 %d 条，涉及 %d 只票，拉取K线...' % (len(raw), len(syms)), flush=True)
    klines = load_klines(syms)
    print('K线缓存', len(klines), flush=True)

    signals, pending, no_k = [], 0, 0
    for s in raw:
        kl = klines.get(s['symbol'])
        if not kl:
            no_k += 1
            continue
        r = fwd_returns(kl, s['date'])
        if r is None:
            no_k += 1
            continue
        s.update(r)
        if 'r1' not in r:
            pending += 1
            continue
        signals.append(s)

    out = {
        'source_files': files,
        'signals_total': len(raw),
        'pending': pending,
        'no_kline': no_k,
        'overall': agg(signals),
        'by_state': {st: agg([s for s in signals if s['state'] == st])
                     for st in ('多头', '空头')},
    }
    json.dump(out, open('volume_regime_bt.json', 'w', encoding='utf-8'),
              ensure_ascii=False, indent=2)
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
