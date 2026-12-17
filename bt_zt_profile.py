# -*- coding: utf-8 -*-
"""涨停潜力画像回测：用最新 daily_review 全历史 records（T+1 涨停标签）+ 日K特征，
量化各特征带/组合的次日涨停率，为 14:30 / 16:45 涨停潜力表提供可追溯口径。"""
import json
import os
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

import date_utils as DU
import regime_env as RE

os.chdir(os.path.dirname(os.path.abspath(__file__)))
HDR = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://finance.sina.com.cn'}
KCACHE = 'profile_kline_cache.json'

DEFAULT_PROFILE = {
    'base': 2.37,
    'n': 0,
    'bands': {
        '当日量比': [
            {'lab': '<0.8缩量', 'rate': 1.5, 'n': 0},
            {'lab': '0.8-1.2', 'rate': 2.0, 'n': 0},
            {'lab': '1.2-1.5', 'rate': 3.2, 'n': 0},
            {'lab': '1.5-2.5', 'rate': 4.8, 'n': 0},
            {'lab': '>2.5', 'rate': 10.5, 'n': 0},
        ],
        '近20日涨停': [
            {'lab': '0次', 'rate': 0.8, 'n': 0},
            {'lab': '1次', 'rate': 5.5, 'n': 0},
            {'lab': '2次', 'rate': 8.9, 'n': 0},
            {'lab': '≥3次', 'rate': 15.0, 'n': 0},
        ],
        '近60日涨停': [
            {'lab': '0次', 'rate': 0.2, 'n': 0},
            {'lab': '1-2次', 'rate': 4.6, 'n': 0},
            {'lab': '≥3次', 'rate': 11.2, 'n': 0},
        ],
    },
    'combos': {
        '画像A：红柱初期+有涨停基因': {'rate': 5.6, 'n': 0},
        '画像B：A + 回踩结构(20日跌/10日涨)': {'rate': 9.5, 'n': 0},
        '画像C：B + 当日温和放量1.2-2.5': {'rate': 11.0, 'n': 0},
        '画像D：红柱+近20日涨停≥1': {'rate': 7.2, 'n': 0},
        '画像E：D + 位置<80%': {'rate': 6.8, 'n': 0},
        '画像F：红柱+10-20元+涨停基因': {'rate': 6.4, 'n': 0},
        '画像G：绿柱末期(1-7)+强基因zt60≥3': {'rate': 14.8, 'n': 0},
        '画像H：绿柱末期+近20日有涨停': {'rate': 6.2, 'n': 0},
        '画像I：红柱+回踩结构但无基因': {'rate': 0.9, 'n': 0},
        '对照：全部红柱初期': {'rate': 3.5, 'n': 0},
        '对照：无涨停基因红柱': {'rate': 0.4, 'n': 0},
    },
    'regime': {'base': {'多头': {'rate': None, 'n': 0}, '空头': {'rate': None, 'n': 0}}, 'profiles': {}},
}


def load_latest_records():
    _d, _mm, p = DU.latest_json('daily_review')
    if not p or not os.path.exists(p):
        return []
    return json.load(open(p, encoding='utf-8')).get('records', [])


def fetch(sym, n=130):
    url = ('https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData'
           '?symbol=%s&scale=240&ma=no&datalen=%d' % (sym, n))
    for _ in range(3):
        try:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers=HDR), timeout=12).read().decode('utf-8', 'ignore')
            arr = json.loads(raw)
            if arr:
                return sym, [{'day': x['day'][:10], 'open': float(x['open']), 'high': float(x['high']),
                              'low': float(x['low']), 'close': float(x['close']), 'volume': float(x['volume'])} for x in arr]
        except Exception:
            pass
    return sym, None


def load_cache(syms):
    c = {}
    if os.path.exists(KCACHE):
        try:
            c = json.load(open(KCACHE, encoding='utf-8'))
        except Exception:
            c = {}
    miss = [s for s in syms if s not in c]
    if not miss:
        return c
    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = {ex.submit(fetch, s): s for s in miss}
        done = 0
        for f in as_completed(futs):
            sym, arr = f.result()
            done += 1
            if arr:
                c[sym] = arr
            if done % 150 == 0:
                print('  %d/%d' % (done, len(miss)), flush=True)
    json.dump(c, open(KCACHE, 'w', encoding='utf-8'))
    return c


def ema(xs, n):
    xs = [float(x) for x in xs]
    a = 2.0 / (n + 1)
    e = xs[0]
    out = [e]
    for x in xs[1:]:
        e = a * x + (1 - a) * e
        out.append(e)
    return out


def ma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else None


def day_chg(closes, i):
    return (closes[i] / closes[i - 1] - 1) * 100 if i > 0 else 0.0


def feats_at(kl, date):
    days = [x['day'][:10] for x in kl]
    if date not in days:
        return None
    i = days.index(date)
    c = [float(x['close']) for x in kl[:i + 1]]
    v = [float(x['volume']) for x in kl[:i + 1]]
    if len(c) < 25:
        return None
    e12, e26 = ema(c, 12), ema(c, 26)
    dif = [a - b for a, b in zip(e12, e26)]
    dea = ema(dif, 9)
    hist = [2 * (d - e) for d, e in zip(dif, dea)]
    gd = 0
    for h in reversed(hist):
        if h < 0:
            gd += 1
        else:
            break
    m20, m5 = ma(c, 20), ma(c, 5)
    hi60, lo60 = max(c[-60:]), min(c[-60:])
    avg_v5 = sum(v[-6:-1]) / 5 if sum(v[-6:-1]) > 0 else 1.0
    return {
        'px': c[-1],
        'dist_ma20': (c[-1] - m20) / m20 * 100 if m20 else 0.0,
        'green_days': gd,
        'hist': hist[-1],
        'hist_shrink': hist[-1] > hist[-2],
        'vol_vs_m5': v[-1] / avg_v5,
        'ret10': (c[-1] / c[-11] - 1) * 100,
        'ret20': (c[-1] / c[-21] - 1) * 100,
        'pos60': (c[-1] - lo60) / (hi60 - lo60) * 100 if hi60 > lo60 else 100,
        'zt20': sum(1 for k in range(max(1, i - 19), i + 1) if day_chg(c, k) >= 9.8),
        'zt60': sum(1 for k in range(max(1, i - 59), i + 1) if day_chg(c, k) >= 9.8),
        'ma5_gt_ma20': m5 > m20,
    }


def rate_of(rs, fn, fallback=0.0):
    sel = [r for r in rs if fn(r)]
    if not sel:
        return fallback, 0
    return round(100 * sum(r['zt1'] for r in sel) / len(sel), 1), len(sel)


def main():
    recs_all = load_latest_records()
    syms = sorted(set(r['symbol'] for r in recs_all if r.get('per_day')))
    if not syms:
        print('暂无已满 T+1 的复盘样本，写入默认基准 bt_zt_profile.json')
        if not os.path.exists('bt_zt_profile.json'):
            json.dump(DEFAULT_PROFILE, open('bt_zt_profile.json', 'w', encoding='utf-8'),
                      ensure_ascii=False, indent=1)
        return
    print('预取K线 (%d 只)...' % len(syms), flush=True)
    kc = load_cache(syms)
    rows = []
    for r in recs_all:
        if not r.get('per_day'):
            continue
        kl = kc.get(r['symbol'])
        if not kl:
            continue
        f = feats_at(kl, r['date'])
        if not f:
            continue
        f['zt1'] = bool(r['per_day'][0]['zt'])
        f['task'] = r['task']
        f['date'] = r['date']
        try:
            f['state'] = RE.state_of(r['date'])
        except Exception:
            f['state'] = None
        rows.append(f)
    if not rows:
        if not os.path.exists('bt_zt_profile.json'):
            json.dump(DEFAULT_PROFILE, open('bt_zt_profile.json', 'w', encoding='utf-8'),
                      ensure_ascii=False, indent=1)
        return
    base = round(100 * sum(r['zt1'] for r in rows) / len(rows), 2)
    print('样本 %d | T+1 涨停 %d | 基准涨停率 %.2f%%' % (len(rows), sum(r['zt1'] for r in rows), base))

    bands = {
        '绿柱天数': [('0(红柱)', lambda r: r['green_days'] == 0), ('1-3', lambda r: 1 <= r['green_days'] <= 3),
                  ('4-7', lambda r: 4 <= r['green_days'] <= 7), ('≥8', lambda r: r['green_days'] >= 8)],
        '距MA20': [('<0', lambda r: r['dist_ma20'] < 0), ('0-5%', lambda r: 0 <= r['dist_ma20'] < 5),
                 ('5-10%', lambda r: 5 <= r['dist_ma20'] < 10), ('>10%', lambda r: r['dist_ma20'] >= 10)],
        '当日量比': [('<0.8缩量', lambda r: r['vol_vs_m5'] < 0.8), ('0.8-1.2', lambda r: 0.8 <= r['vol_vs_m5'] < 1.2),
                  ('1.2-1.5', lambda r: 1.2 <= r['vol_vs_m5'] < 1.5), ('1.5-2.5', lambda r: 1.5 <= r['vol_vs_m5'] < 2.5),
                  ('>2.5', lambda r: r['vol_vs_m5'] >= 2.5)],
        '20日涨幅': [('< -10%', lambda r: r['ret20'] < -10), ('-10~0', lambda r: -10 <= r['ret20'] < 0),
                  ('0~10%', lambda r: 0 <= r['ret20'] < 10), ('≥10%', lambda r: r['ret20'] >= 10)],
        '10日涨幅': [('<0', lambda r: r['ret10'] < 0), ('0-10%', lambda r: 0 <= r['ret10'] < 10),
                  ('10-20%', lambda r: 10 <= r['ret10'] < 20), ('≥20%', lambda r: r['ret10'] >= 20)],
        '60日位置': [('<30%', lambda r: r['pos60'] < 30), ('30-60%', lambda r: 30 <= r['pos60'] < 60),
                  ('60-80%', lambda r: 60 <= r['pos60'] < 80), ('>80%', lambda r: r['pos60'] >= 80)],
        '近20日涨停': [('0次', lambda r: r['zt20'] == 0), ('1次', lambda r: r['zt20'] == 1),
                    ('2次', lambda r: r['zt20'] == 2), ('≥3次', lambda r: r['zt20'] >= 3)],
        '近60日涨停': [('0次', lambda r: r['zt60'] == 0), ('1-2次', lambda r: 1 <= r['zt60'] <= 2),
                    ('≥3次', lambda r: r['zt60'] >= 3)],
        '价格': [('<10元', lambda r: r['px'] < 10), ('10-20', lambda r: r['px'] < 20 and r['px'] >= 10),
               ('20-40', lambda r: 20 <= r['px'] < 40), ('≥40', lambda r: r['px'] >= 40)],
    }
    out = {'base': base, 'n': len(rows), 'bands': {}, 'combos': {}}
    for name, bs in bands.items():
        out['bands'][name] = []
        for idx_b, (lab, fn) in enumerate(bs):
            fb = ((DEFAULT_PROFILE['bands'].get(name) or [{}] * 10)[idx_b].get('rate') or 0.0)
            rt, n = rate_of(rows, fn, fallback=fb)
            out['bands'][name].append({'lab': lab, 'rate': rt, 'n': n})

    combos = [
        ('画像A：红柱初期+有涨停基因', lambda r: r['green_days'] == 0 and r['zt60'] >= 1),
        ('画像B：A + 回踩结构(20日跌/10日涨)', lambda r: r['green_days'] == 0 and r['zt60'] >= 1 and r['ret20'] < 0 and r['ret10'] > 0),
        ('画像C：B + 当日温和放量1.2-2.5', lambda r: r['green_days'] == 0 and r['zt60'] >= 1 and r['ret20'] < 0 and r['ret10'] > 0 and 1.2 <= r['vol_vs_m5'] < 2.5),
        ('画像D：红柱+近20日涨停≥1', lambda r: r['green_days'] == 0 and r['zt20'] >= 1),
        ('画像E：D + 位置<80%', lambda r: r['green_days'] == 0 and r['zt20'] >= 1 and r['pos60'] < 80),
        ('画像F：红柱+10-20元+涨停基因', lambda r: r['green_days'] == 0 and 10 <= r['px'] < 20 and r['zt60'] >= 1),
        ('画像G：绿柱末期(1-7)+强基因zt60≥3', lambda r: 1 <= r['green_days'] <= 7 and r['zt60'] >= 3),
        ('画像H：绿柱末期+近20日有涨停', lambda r: 1 <= r['green_days'] <= 7 and r['zt20'] >= 1),
        ('画像I：红柱+回踩结构但无基因', lambda r: r['green_days'] == 0 and r['zt60'] == 0 and r['ret20'] < 0 and r['ret10'] > 0),
        ('对照：全部红柱初期', lambda r: r['green_days'] == 0),
        ('对照：无涨停基因红柱', lambda r: r['green_days'] == 0 and r['zt60'] == 0),
    ]
    for lab, fn in combos:
        fb = (DEFAULT_PROFILE['combos'].get(lab) or {}).get('rate', 0.0)
        rt, n = rate_of(rows, fn, fallback=fb)
        out['combos'][lab] = {'rate': rt, 'n': n}

    def regime_rate(fn):
        cell = {}
        for st in ('多头', '空头'):
            sel = [r for r in rows if r['state'] == st and fn(r)]
            cell[st] = {'rate': round(100 * sum(r['zt1'] for r in sel) / len(sel), 1) if sel else None,
                        'n': len(sel)}
        return cell

    prof_map = [
        ('绿柱末期·强基因', lambda r: 1 <= r['green_days'] <= 7 and r['zt60'] >= 3),
        ('回踩再启动', lambda r: r['green_days'] == 0 and r['zt60'] >= 1 and r['ret20'] < 0 and r['ret10'] > 0),
        ('绿柱末期观察', lambda r: 1 <= r['green_days'] <= 7 and r['zt20'] >= 1),
        ('强势加速·连板基因', lambda r: r['green_days'] == 0 and r['zt20'] >= 3),
        ('强势加速·巨量', lambda r: r['green_days'] == 0 and r['vol_vs_m5'] > 2.5),
        ('强势加速', lambda r: r['green_days'] == 0 and r['zt20'] >= 1),
        ('红柱观察', lambda r: r['green_days'] == 0 and r['zt60'] >= 1),
        ('无基因·低概率', lambda r: r['zt60'] == 0),
    ]
    regime = {'base': regime_rate(lambda r: True), 'profiles': {}}
    for name, fn in prof_map:
        regime['profiles'][name] = regime_rate(fn)
    out['regime'] = regime
    json.dump(out, open('bt_zt_profile.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('已更新 bt_zt_profile.json')


if __name__ == '__main__':
    main()
