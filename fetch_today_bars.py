# -*- coding: utf-8 -*-
"""抓取当日盘中/收盘快照，构造「今日半日/全日K」，供各选股脚本把当日bar接进日K序列。
新浪日K接口（scale=240）在盘中及收盘初段不返回当日bar，因此午盘版/14:30版/15:05收盘版均由此拼入当日bar。
输出：today_bar.json  {date, tick, n, bars:{sh600000:{o,h,l,c,v}}}
"""
import glob
import json
import time
import urllib.request

import date_utils as DU

HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"}
QT_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com"}
BASE = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
        "Market_Center.getHQNodeData?page=%d&num=80&sort=symbol&asc=1&node=hs_a")


def fetch_page(p, retries=6):
    delays = [0.6, 1.2, 2.0, 3.0, 4.0]
    for k in range(retries):
        try:
            r = json.loads(urllib.request.urlopen(
                urllib.request.Request(BASE % p, headers=HEADERS), timeout=15
            ).read().decode('utf-8', 'ignore'))
            if r:
                return r
        except Exception:
            pass
        if k < retries - 1:
            time.sleep(delays[min(k, len(delays) - 1)])
    return []


def fetch_qt_batch(syms, timeout=15, retries=3):
    url = 'https://qt.gtimg.cn/q=' + ','.join(syms)
    for _ in range(retries):
        try:
            req = urllib.request.Request(url, headers=QT_HEADERS)
            raw = urllib.request.urlopen(req, timeout=timeout).read().decode('gbk', 'ignore')
            if 'v_' in raw and '~' in raw:
                return raw
        except Exception:
            time.sleep(0.4)
    return ''


def main():
    bars, tick = {}, None
    empty_streak = 0

    p = 1
    rows = []
    for warm in range(8):
        rows = fetch_page(p)
        if rows:
            break
        print('[snap] 首页暂空，等待接口恢复（第 %d 轮）' % (warm + 1), flush=True)
        time.sleep(5)

    while p <= 95:
        if not rows:
            empty_streak += 1
            if empty_streak >= 3:
                print('[snap] 第 %d 页起连续空返回，判定末页' % p, flush=True)
                break
            p += 1
            rows = fetch_page(p)
            continue
        empty_streak = 0
        for r in rows:
            sym = r.get('symbol')
            if not sym:
                continue
            try:
                o = float(r['open']); h = float(r['high']); l = float(r['low'])
                c = float(r['trade']); v = float(r['volume'])
            except Exception:
                continue
            if c <= 0 or h <= 0:
                continue
            tick = r.get('ticktime') or tick
            bars[sym] = {'o': o, 'h': h, 'l': l, 'c': c, 'v': v}
        p += 1
        if p % 10 == 0:
            print('[snap] 已抓 %d 页 / %d 只' % (p, len(bars)), flush=True)
        rows = fetch_page(p)

    if len(bars) < 4800:
        try:
            caches = sorted(glob.glob('hq_cache_*.json'))
            if caches:
                syms = list(json.load(open(caches[-1], encoding='utf-8')).keys())
                miss = [s for s in syms if s not in bars]
                print('[snap] 新浪缺失 %d 只，改用腾讯批量补齐' % len(miss), flush=True)
                for i in range(0, len(miss), 50):
                    chunk = miss[i:i + 50]
                    raw = fetch_qt_batch(chunk, timeout=15)
                    for line in raw.split(';'):
                        if '="' not in line:
                            continue
                        sym = line.split('=')[0].strip().replace('v_', '')
                        try:
                            f = line.split('="')[1].rstrip('";\n').split('~')
                            o, c, h, l, v = (float(f[5]), float(f[3]), float(f[33]),
                                             float(f[34]), float(f[6]) * 100.0)
                            if c > 0 and h > 0 and sym not in bars:
                                bars[sym] = {'o': o, 'h': h, 'l': l, 'c': c, 'v': v}
                        except Exception:
                            continue
                    time.sleep(0.12)
                print('[snap] 补齐后 %d 只' % len(bars), flush=True)
        except Exception as e:
            print('[snap] 腾讯补齐失败 %s' % e, flush=True)

    idx_date = None
    raw_idx = fetch_qt_batch(['sh000001', 'sz399001', 'sz399006'], timeout=10)
    for line in raw_idx.split(';'):
        if '="' not in line:
            continue
        _sym = line.split('=')[0].strip().replace('v_', '')
        try:
            f = line.split('="')[1].rstrip('";\n').split('~')
            o, c, h, l, v = float(f[5]), float(f[3]), float(f[33]), float(f[34]), float(f[6]) * 100.0
            if len(f) > 30 and len(f[30]) >= 8 and f[30][:8].isdigit():
                ts = f[30][:8]
                idx_date = '%s-%s-%s' % (ts[:4], ts[4:6], ts[6:8])
            if c > 0:
                bars[_sym] = {'o': o, 'h': h, 'l': l, 'c': c, 'v': v}
        except Exception as e:
            print('[snap] 指数 %s 解析失败 %s' % (_sym, e), flush=True)

    today = idx_date or DU.bj_today_str('%Y-%m-%d')
    with open('today_bar.json', 'w', encoding='utf-8') as f:
        json.dump({'date': today, 'tick': tick, 'n': len(bars), 'bars': bars},
                  f, ensure_ascii=False)
    print('[snap] 完成 %d 只 快照时间=%s 交易日期=%s' % (len(bars), tick, today), flush=True)
    if len(bars) < 2000:
        raise SystemExit('[FATAL] 快照只拿到 %d 只，接口异常' % len(bars))


if __name__ == '__main__':
    main()
