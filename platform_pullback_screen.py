# -*- coding: utf-8 -*-
"""任务⑦ 平台蓄势·放量回踩选股（2026-11-18 新增）。

形态逻辑（在沈阳机床/山东矿机两只启动票上验证，可在涨停前 1-2 个交易日触发）：
  1) 平台蓄势：近 60 个交易日 (最高收盘-最低收盘)/最低收盘 <= 25%；
  2) 均线粘合：|MA5-MA20|/MA20 <= 4%（横盘末期短中期成本收敛）；
  3) 近 5 日内出现放量启动，分两型：
       长阳型：某日量比(当日量/前20日均量) >= 3 且 当日涨幅 >= 6%；
       阶梯型：连续 3 日量比 >= 1.8 且 3 日累计涨幅 >= 5%（温和放量推升）；
  4) 当日为缩量回踩：当日量 < 放量段峰值量 * 0.8、当日涨幅 < 2%（小阴小阳）、
     当日收盘未跌破近 60 日平台下沿。
  —— 地量/横盘蓄势 → 放量启动 → 缩量回踩，是涨停前的左侧埋伏点。

剔除：ST/退市、北交所 bj；创业板/科创板保留并在 board 字段标注。
用法：python3 platform_pullback_screen.py [YYYYMMDD(今日,可选)]
产物：platform_pb_{MMDD}.json
"""
import json, time, urllib.request, sys, re
from concurrent.futures import ThreadPoolExecutor, as_completed

HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"}

RNG_LIMIT = 25.0      # 近60日平台振幅上限(%)
GLUE_LIMIT = 4.0      # 均线粘合度上限(%)
LOOKBACK = 5          # 放量段回看窗口(交易日)
SHRINK_TO = 0.8       # 回踩当日量 <= 放量峰值 * 0.8


def http_get(url, timeout=12):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def board_of(symbol):
    code = symbol[2:]
    if code.startswith("688"):
        return "科创板"
    if code.startswith(("300", "301", "302")):
        return "创业板"
    if code.startswith(("920", "43", "82", "83", "87", "88")):
        return "北交所"
    return "主板"


def is_st(name):
    n = name.upper()
    return "ST" in n or "退" in n or name.startswith(("N", "C"))


def get_all_pool():
    """新浪 hs_a 全市场分页，返回 {symbol: it}。"""
    out = {}
    page = 1
    while page <= 120:
        url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
               f"?page={page}&num=80&sort=changepercent&asc=0&node=hs_a&symbol=&_s_r_a=init")
        data = None
        for attempt in range(4):
            try:
                txt = http_get(url).strip()
                if txt and txt != "null":
                    data = json.loads(txt)
                    break
            except Exception as e:
                print(f"[list] page {page} attempt{attempt} fail: {e}", file=sys.stderr)
                time.sleep(1.0 + attempt * 0.5)
        if not data:
            page += 1
            continue
        for it in data:
            out[it["symbol"]] = it
        if len(data) < 80:
            break
        page += 1
        time.sleep(0.1)
    return out


def get_kline(symbol, n=90):
    url = ("https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_data=/CN_MarketDataService.getKLineData"
           f"?symbol={symbol}&scale=240&ma=no&datalen={n}")
    for _ in range(3):
        try:
            txt = http_get(url)
            s, e = txt.find("["), txt.rfind("]")
            if s < 0:
                return None
            arr = json.loads(txt[s:e + 1])
            return arr if len(arr) >= 60 else None
        except Exception:
            time.sleep(0.4)
    try:
        import os as _os
        if _os.path.exists("profile_kline_cache.json"):
            _kc = json.load(open("profile_kline_cache.json", encoding="utf-8")).get(symbol)
            if _kc:
                return _kc[-n:]
    except Exception:
        pass
    return None


# —— 午盘注入：把当日半日K接到日K末尾（today_bar.json 存在时生效）——
try:
    import noon_inject as _ni
    _orig_get_kline = get_kline

    def get_kline(symbol, *a, **k):  # noqa: F811
        return _ni.append(symbol, _orig_get_kline(symbol, *a, **k))
except Exception:
    pass


def _ma(closes, n):
    return sum(closes[-n:]) / n


def judge(symbol, it, kl):
    """返回命中 dict 或 None。当日 = kl 最后一根。"""
    if len(kl) < 60:
        return None
    closes = [float(x["close"]) for x in kl]
    vols = [float(x["volume"]) for x in kl]
    j = len(closes) - 1
    cur = closes[j]
    chg = (cur / closes[j - 1] - 1) * 100

    # 1) 平台振幅
    win = closes[j - 59:j + 1]
    wmin, wmax = min(win), max(win)
    rng60 = (wmax - wmin) / wmin * 100
    if rng60 > RNG_LIMIT:
        return None

    # 2) 均线粘合
    ma5, ma20 = _ma(closes, 5), _ma(closes, 20)
    glue = abs(ma5 - ma20) / ma20 * 100
    if glue > GLUE_LIMIT:
        return None

    def vol_ratio(t):
        base = sum(vols[t - 20:t]) / 20
        return vols[t] / base if base else 0

    # 3) 近5日内放量段
    kind = None
    burst_day = None
    burst_vr = None
    peak_vol = 0
    lo = max(20, j - LOOKBACK + 1)
    # 长阳型
    for t in range(lo, j + 1):
        d_t = (closes[t] / closes[t - 1] - 1) * 100
        vr_t = vol_ratio(t)
        if vr_t >= 3 and d_t >= 6:
            kind = "长阳型"
            burst_day = kl[t]["day"]
            burst_vr = round(vr_t, 2)
            peak_vol = max(peak_vol, vols[t])
    # 阶梯型
    if kind is None:
        for t in range(lo, j - 1):
            if all(vol_ratio(u) >= 1.8 for u in range(t, t + 3)):
                cum = (closes[t + 2] / closes[t - 1] - 1) * 100
                if cum >= 5:
                    kind = "阶梯型"
                    burst_day = kl[t + 2]["day"]
                    burst_vr = round(max(vol_ratio(u) for u in range(t, t + 3)), 2)
                    peak_vol = max(peak_vol, max(vols[t:t + 3]))
    if kind is None or peak_vol <= 0:
        return None

    # 4) 当日缩量回踩
    vol_shrink = vols[j] / peak_vol
    if not (vol_shrink < SHRINK_TO and chg < 2 and cur >= wmin):
        return None

    pos60 = (cur - wmin) / (wmax - wmin) * 100 if wmax > wmin else 0
    amount_yi = float(it.get("amount", 0) or 0) / 1e8
    return {
        "name": it["name"], "symbol": symbol, "code": symbol[2:],
        "board": board_of(symbol), "trade": round(cur, 2), "chg": round(chg, 2),
        "kind": kind, "burst_day": burst_day, "burst_vr": burst_vr,
        "vol_shrink": round(vol_shrink, 3), "glue": round(glue, 2),
        "rng60": round(rng60, 2), "pos60": round(pos60, 1),
        "ma5": round(ma5, 2), "ma20": round(ma20, 2),
        "amount_yi": round(amount_yi, 2),
        "turn": round(float(it.get("turnoverratio", 0) or 0), 2),
        "mktcap_yi": round(float(it.get("mktcap", 0) or 0) / 1e4, 1),
    }


def sh_days(n=10):
    arr = get_kline("sh000001", max(65, n))
    if not arr:
        return []
    return [x["day"] for x in arr[-n:]]


def main():
    want = sys.argv[1] if len(sys.argv) > 1 else None
    # 优先用系统当天；午盘靠 noon_inject 注入半日K，收盘靠当日日K
    today = time.strftime("%Y-%m-%d")
    mkl = get_kline("sh000001", 60)
    if not (mkl and mkl[-1]["day"] == today):
        # 当日K未就绪（收盘延迟/非交易日），回退到接口最新交易日
        days = sh_days(10)
        if days and days[-1] != today:
            print(f"警告: 当日K未就绪，回退最新交易日 {days[-1]}", file=sys.stderr)
            today = days[-1]
    if want:
        w = f"{want[0:4]}-{want[4:6]}-{want[6:8]}"
        if w != today:
            print(f"警告: 指定日 {w} 与最新交易日 {today} 不一致，按最新交易日执行", file=sys.stderr)
    mmdd = today.replace("-", "")[4:]
    print("今日(回踩判定日):", today, file=sys.stderr)

    pool = get_all_pool()
    pool = {s: it for s, it in pool.items()
            if not is_st(it["name"]) and board_of(s) == "主板"}
    print(f"仅沪深主板(剔除ST/退市/北交所/创业板/科创板): {len(pool)} 只", file=sys.stderr)

    hits, done = [], 0

    def work(sym, it):
        return judge(sym, it, get_kline(sym))

    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(work, s, it): s for s, it in pool.items()}
        for fu in as_completed(futs):
            done += 1
            if done % 500 == 0:
                print(f"已处理 {done}/{len(pool)}", file=sys.stderr)
            try:
                r = fu.result()
            except Exception:
                r = None
            if r:
                hits.append(r)

    hits.sort(key=lambda x: -x["amount_yi"])
    print("=" * 70, file=sys.stderr)
    print(f"任务⑦ 平台蓄势·放量回踩 命中 {len(hits)} 只", file=sys.stderr)
    print("=" * 70, file=sys.stderr)
    for r in hits:
        print("%-8s %-9s %s 收%6.2f %+6.2f%% 放量%s 缩量%.2f 粘合%.1f%% 振幅%.1f%%" % (
            r["name"], r["symbol"], r["board"], r["trade"], r["chg"],
            r["kind"], r["vol_shrink"], r["glue"], r["rng60"]))

    out = {"today": today, "hits": hits, "pool_total": len(pool),
           "rule": {"rng60": RNG_LIMIT, "glue": GLUE_LIMIT, "shrink_to": SHRINK_TO}}
    json.dump(out, open(f"platform_pb_{mmdd}.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"\n[输出] platform_pb_{mmdd}.json", file=sys.stderr)


if __name__ == "__main__":
    main()
