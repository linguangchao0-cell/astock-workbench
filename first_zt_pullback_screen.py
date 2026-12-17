# -*- coding: utf-8 -*-
"""任务④ 首板次日回踩选股（2026-11-11 新增，当日二次放宽量比/缩量）。
形态逻辑：
  涨停日T（昨日）：首板涨停，且涨停日量比（当日量/前5日均量）1~5倍（11-11 由 2-5 再放宽下限）；
  次日T+1（今日）：20日线上行，今日量 <= 涨停日量的1.5（温和放量回踩，11-11 由 0.8 放宽；
    实测回踩票多为温和放量，真正缩量的票次日直接续涨停），
    今日跌幅 <= 8%，今日最低 > 涨停日最低，今日最高 < 涨停日最高
  —— 涨停后在涨停K线高低点区间内回踩整理，强势不破型。
剔除：ST/退市、科创688、创业300/301/302、北交所bj。
用法：python3 first_zt_pullback_screen.py [YYYYMMDD(今日,可选)]
产物：first_zt_pb_{MMDD}.json / first_zt_pb_{MMDD}.csv
"""
import json, time, urllib.request, sys, csv
from concurrent.futures import ThreadPoolExecutor, as_completed

HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"}
UT = "7eea3edcaed734bea9cbfc24409ed989"


def http_get(url, timeout=15):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def sh_days(n=10):
    # 午盘版：有当日快照时把今天补进交易日序列，避免日期判成昨天
    try:
        import json as _j
        _d = _j.load(open('today_bar.json'))
        if _d.get('date') and _d.get('bars', {}).get('sh000001'):
            _arr0 = None
    except Exception:
        _d = None
    url = ("https://quotes.sina.cn/cn/api/jsonp_v2.php/var%%20_data=/CN_MarketDataService.getKLineData"
           "?symbol=sh000001&scale=240&ma=no&datalen=%d" % n)
    txt = http_get(url)
    s, e = txt.find("["), txt.rfind("]")
    arr = json.loads(txt[s:e + 1]) if s >= 0 else []
    _days = [x["day"] for x in arr]
    if _d and _days and _days[-1] != _d['date']:
        _days.append(_d['date'])
    return _days


def board_of(code):
    if code.startswith("688"):
        return "科创板"
    if code.startswith(("300", "301", "302")):
        return "创业板"
    if code.startswith(("920", "43", "82", "83", "87", "88")):
        return "北交所"
    return "主板"


def sina_sym(code):
    return ("sh" + code) if code.startswith("6") else ("sz" + code)


def exclude(code, name):
    if "ST" in name.upper() or "退" in name or name.startswith(("N", "C")):
        return True
    return code.startswith(("688", "300", "301", "302")) or board_of(code) == "北交所"


def fetch_first_zt(zt_date_compact):
    """拉涨停日首板票（lbc=1）"""
    pool, page = [], 0
    while True:
        url = ("https://push2ex.eastmoney.com/getTopicZTPool?ut=%s&dpt=wz.ztzt"
               "&Pageindex=%d&pagesize=200&sort=fbt%%3Aasc&date=%s" % (UT, page, zt_date_compact))
        try:
            d = json.loads(http_get(url))
        except Exception as e:
            print("涨停池异常: %s" % e, file=sys.stderr)
            break
        data = d.get("data")
        if not data:
            break
        cur = data.get("pool", [])
        total = data.get("tc", 0)
        if not cur:
            break
        pool.extend(cur)
        page += 1
        if len(pool) >= total or page > 5:
            break
        time.sleep(0.3)
    out = []
    for x in pool:
        code, name = x.get("c", ""), x.get("n", "")
        if int(x.get("lbc") or 1) != 1:
            continue  # 只要首板
        if exclude(code, name):
            continue
        out.append({"code": code, "name": name,
                    "ltsz_yi": round((x.get("ltsz") or 0) / 1e8, 2),
                    "hs_zt": round(x.get("hs") or 0, 2)})
    if not out:
        import os as _os
        _fn = "daily_limitup_%s.json" % zt_date_compact[4:]
        if _os.path.exists(_fn):
            for x in json.load(open(_fn, encoding="utf-8")).get("hits", []):
                code, name = str(x.get("code", "")), str(x.get("name", ""))
                if int(x.get("lbc") or 1) != 1 or exclude(code, name):
                    continue
                out.append({"code": code, "name": name,
                            "ltsz_yi": float(x.get("ltsz_yi") or 0),
                            "hs_zt": float(x.get("hs") or 0)})
    return out


def get_kline(sym, n=30):
    url = ("https://quotes.sina.cn/cn/api/jsonp_v2.php/var%%20_data=/CN_MarketDataService.getKLineData"
           "?symbol=%s&scale=240&ma=no&datalen=%d" % (sym, n))
    for _ in range(3):
        try:
            txt = http_get(url, timeout=12)
            s, e = txt.find("["), txt.rfind("]")
            if s < 0:
                time.sleep(0.5)
                continue
            arr = json.loads(txt[s:e + 1])
            if arr and len(arr) >= 25:
                return arr
            time.sleep(0.5)
        except Exception:
            time.sleep(0.5)
    return None


def judge(meta, kl, today, zt_day):
    if not kl or len(kl) < 25:
        return None
    if kl[-1]["day"] != today or kl[-2]["day"] != zt_day:
        return None
    zt, td = kl[-2], kl[-1]
    closes = [float(x["close"]) for x in kl]
    vols = [float(x["volume"]) for x in kl]
    # 1) MA20 上行
    ma20 = sum(closes[-20:]) / 20
    ma20_5 = sum(closes[-25:-5]) / 20
    ma20_up = ma20 > ma20_5
    # 2) 涨停日量比 0.95-5（下限 1 加 0.05 边界容差，避免 0.999 这类四舍五入票被误杀）
    prev5 = sum(vols[-7:-2]) / 5
    zt_vol_ratio = vols[-2] / prev5 if prev5 else 0
    vol_cond = 0.95 <= zt_vol_ratio <= 5
    # 3) 今日量/涨停量 <= 1.5（11-11 由 0.8 放宽：回踩多为温和放量，1.5 倍以内算健康换手，不爆量）
    vol_shrink = vols[-1] / vols[-2] if vols[-2] else 1
    chg = (float(td["close"]) / float(zt["close"]) - 1) * 100
    zt_mid = (float(zt["open"]) + float(zt["close"])) / 2.0
    # 阴阳分层量比：收红或微调(>=-1.5%)允许<=1.4倍良性换手；收阴回踩(<-1.5%)必须缩量(<=1.0倍)且收盘守住首板实体中位
    shrink_cond = (vol_shrink <= 1.4) if chg >= -1.5 else (vol_shrink <= 1.0 and float(td["close"]) >= zt_mid * 0.99)
    chg_cond = chg >= -7.0
    # 5) 6) 高低点
    low_cond = float(td["low"]) > float(zt["low"])
    high_cond = float(td["high"]) < float(zt["high"])
    ok = ma20_up and vol_cond and shrink_cond and chg_cond and low_cond and high_cond
    amount_yi = float(td["close"]) * vols[-1] / 1e8
    return dict(ok=ok, name=meta["name"], code=meta["code"], symbol=sina_sym(meta["code"]),
                trade=round(float(td["close"]), 2), chg=round(chg, 2),
                ma20=round(ma20, 2), ma20_up=ma20_up,
                zt_vol_ratio=round(zt_vol_ratio, 2), vol_shrink=round(vol_shrink, 3),
                zt_low=round(float(zt["low"]), 2), td_low=round(float(td["low"]), 2),
                zt_high=round(float(zt["high"]), 2), td_high=round(float(td["high"]), 2),
                amount_yi=round(amount_yi, 2), ltsz_yi=meta["ltsz_yi"], hs_zt=meta["hs_zt"])


# —— 午盘注入：把当日半日K接到日K末尾（today_bar.json 存在时生效；收盘版无此文件则自动跳过）——
try:
    import noon_inject as _ni
    _orig_get_kline = get_kline

    def get_kline(symbol, *a, **k):  # noqa: F811
        return _ni.append(symbol, _orig_get_kline(symbol, *a, **k))
except Exception:
    pass


def main():
    want = sys.argv[1] if len(sys.argv) > 1 else None
    days = sh_days(10)
    today = days[-1]
    zt_day = days[-2]
    if want:  # 允许指定今日，校验一致性
        w = "%s-%s-%s" % (want[0:4], want[4:6], want[6:8])
        if w != today:
            print("警告: 指定日 %s 与最新交易日 %s 不一致，按最新交易日执行" % (w, today))
    zt_compact = zt_day.replace("-", "")
    mmdd = today.replace("-", "")[4:]
    print("今日(T+1): %s | 涨停日(T): %s" % (today, zt_day))

    cands = fetch_first_zt(zt_compact)
    print("涨停日首板（剔除后）待判: %d 只" % len(cands))

    hits, allres = [], []

    def work(meta):
        try:
            return meta, judge(meta, get_kline(sina_sym(meta["code"]), 30), today, zt_day)
        except Exception as e:
            print("[skip] %s %s" % (meta.get("code"), e))
            return meta, None

    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(work, m) for m in cands]
        for fu in as_completed(futs):
            meta, r = fu.result()
            if not r:
                continue
            allres.append(r)
            if r["ok"]:
                hits.append(r)

    hits.sort(key=lambda x: -x["amount_yi"])
    print("=" * 70)
    print("任务④ 首板次日缩量回踩 命中 %d 只" % len(hits))
    print("=" * 70)
    for r in hits:
        print("%-8s %-9s 收%7.2f 涨跌%+6.2f%% 涨停量比%.2f 今量比%.2f 缩量%s 低%s 高%s" % (
            r["name"], r["symbol"], r["trade"], r["chg"], r["zt_vol_ratio"], r["vol_shrink"],
            "✓" if r["vol_shrink"] <= 1.5 else "✗",
            "✓" if r["td_low"] > r["zt_low"] else "✗",
            "✓" if r["td_high"] < r["zt_high"] else "✗"))

    json.dump({"today": today, "zt_day": zt_day, "hits": hits,
               "first_zt_total": len(cands)},
              open("first_zt_pb_%s.json" % mmdd, "w", encoding="utf-8"), ensure_ascii=False)
    with open("first_zt_pb_%s.csv" % mmdd, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["名称", "代码", "新浪码", "今收", "今日涨跌%", "MA20", "MA20上行",
                    "涨停量比", "今量/涨停量", "涨停最低", "今最低", "涨停最高", "今最高",
                    "成交额亿", "流通市值亿", "涨停日换手"])
        for r in hits:
            w.writerow([r["name"], r["code"], r["symbol"], r["trade"], r["chg"], r["ma20"],
                        r["ma20_up"], r["zt_vol_ratio"], r["vol_shrink"], r["zt_low"], r["td_low"],
                        r["zt_high"], r["td_high"], r["amount_yi"], r["ltsz_yi"], r["hs_zt"]])
    print("\n[输出] first_zt_pb_%s.json/.csv" % mmdd)


if __name__ == "__main__":
    main()
