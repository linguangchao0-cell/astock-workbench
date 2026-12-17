# -*- coding: utf-8 -*-
"""定时任务③: 全市场每日 '峰→谷回落段时长几乎一致 + 整体向上 + 当前正处于回落过程中' 选股 (2026-11-03建)
用户口径(多轮收敛):
  1) 上一个波峰到波谷的时间段几乎一致: 近80日每个峰→谷回落段天数变异系数 CV<=0.60(放宽档, 原0.50)
  2) 整体向上: MA20向上(今日MA20>5日前MA20) 且 收盘>MA20 且 MA60向上 且 收盘>MA60 且 近80日谷底序列后一半均值>前一半(谷底逐步抬高)
  3) 当前正处于峰→谷回落过程中: 最近确认关键点为波峰(峰后未见新谷) 且 已从该峰回落>=3%
     ★ 不要求贴近谷底/最低: 回落段中段、接近谷底、刚过谷底企稳前的回落阶段均算'正处于过程中'
  4) 大卷小卷均可(峰谷间距无幅度限制) + 有规律(回落段时间CV)
大盘过滤: 上证收盘 vs 20日线(多头正常/空头显著提示观望)
剔除: ST/退市/科创688/创业300/301/302
输出: wave_descent_{MMDD}.json + wave_descent_result_{MMDD}.csv + 敏感性多档(CV 0.40/0.50/0.60/0.70/0.80)
"""
import json, os, time, urllib.request, sys
from concurrent.futures import ThreadPoolExecutor
import date_utils as DU, statistics

HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"}

def http_get(url, timeout=12):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")

def get_all_pool():
    """新浪hs_a全市场分页, 返回 {sym: it}"""
    out = {}
    page = 1
    while page <= 120:
        url = (f"https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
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
        time.sleep(0.12)
    return out

def get_kline(symbol, n=250):
    url = (f"https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_data=/CN_MarketDataService.getKLineData"
           f"?symbol={symbol}&scale=240&ma=no&datalen={n}")
    for attempt in range(3):
        try:
            txt = http_get(url)
            s, e = txt.find("["), txt.rfind("]")
            if s < 0 or e < 0:
                return None
            arr = json.loads(txt[s:e+1])
            if len(arr) >= 90:
                return arr
            return None
        except Exception:
            time.sleep(0.4)
    return None

def sma(v, n):
    return sum(v[-n:]) / n

def is_st(name):
    n = name.upper()
    return "ST" in n or "退" in n or name.startswith("N") or name.startswith("C")

def exclude_board(sym):
    return sym.startswith(("sh688", "sz300", "sz301", "sz302", "bj"))

def wave_features(closes, win=80):
    """近win日局部峰谷(前后各2日), 返回 (峰idx,谷idx) 相对win起点"""
    w = closes[-win:]
    peaks, troughs = [], []
    for i in range(2, len(w)-2):
        if w[i] > w[i-1] and w[i] > w[i-2] and w[i] > w[i+1] and w[i] > w[i+2]:
            peaks.append(i)
        if w[i] < w[i-1] and w[i] < w[i-2] and w[i] < w[i+1] and w[i] < w[i+2]:
            troughs.append(i)
    return peaks, troughs

def seg_stats(seq):
    if len(seq) < 2:
        return None, None
    m = statistics.mean(seq)
    sd = statistics.stdev(seq) if len(seq) > 1 else 0
    return (sd/m if m > 0 else 99), round(m, 1)

def wait_today_kline(max_wait=600, step=15):
    today = DU.bj_today_str("%Y-%m-%d")
    _now_bj = DU.bj_now()
    if "--no-wait" in sys.argv or _now_bj.weekday() >= 5 or _now_bj.hour < 9:
        return True
    try:
        if os.path.exists("today_bar.json") and json.load(open("today_bar.json", encoding="utf-8")).get("date") != today:
            return True
    except Exception:
        pass
    waited = 0
    n_req = 250 if "wave_descent" in __file__ else 60
    while waited <= max_wait:
        try:
            kl = get_kline("sh000001", n_req)
            if kl and kl[-1]["day"] == today:
                if waited:
                    print(f"[wait] 当日K线已就绪,等待{waited}s", file=sys.stderr)
                return True
        except Exception:
            pass
        print(f"[wait] {today} 日K未就绪,已等{waited}s", file=sys.stderr)
        time.sleep(step)
        waited += step
    return False

# —— 午盘注入：把当日半日K接到日K末尾（today_bar.json 存在时生效；收盘版无此文件则自动跳过）——
try:
    import noon_inject as _ni
    _orig_get_kline = get_kline

    def get_kline(symbol, *a, **k):  # noqa: F811
        return _ni.append(symbol, _orig_get_kline(symbol, *a, **k))
except Exception:
    pass


def main():
    ok = wait_today_kline()
    print(f"日K就绪: {ok}", file=sys.stderr)
    # 大盘
    try:
        mkl = get_kline("sh000001", 250)
        mcloses = [float(k["close"]) for k in mkl]
        sh_close = mcloses[-1]
        ma20 = sma(mcloses, 20)
        mkt_state = "多头" if sh_close >= ma20 else "空头"
        trade_day = mkl[-1]["day"]
    except Exception:
        mkt_state, sh_close, ma20, trade_day = "未知", None, None, DU.bj_today_str("%Y-%m-%d")
    print(f"大盘: {mkt_state} 上证{sh_close} MA20{ma20}", file=sys.stderr)

    print("拉取全市场列表...", file=sys.stderr)
    pool = get_all_pool()
    pool = {s: it for s, it in pool.items() if not is_st(it["name"]) and not exclude_board(s)}
    print(f"全市场(剔除ST/退/科创/创业): {len(pool)} 只", file=sys.stderr)

    hits = []
    pool_all_descent = []   # 全部"整体向上+正处于回落过程"的股票(含cv_down), 用于多档敏感性
    with ThreadPoolExecutor(max_workers=6) as _ex:
        _kl_map = dict(zip(pool.keys(), _ex.map(get_kline, pool.keys())))
    n = 0
    for sym, it in pool.items():
        kl = _kl_map.get(sym)
        n += 1
        if n % 300 == 0:
            print(f"已处理 {n}/{len(pool)}", file=sys.stderr)
        if not kl:
            continue
        closes = [float(k["close"]) for k in kl]
        cur = closes[-1]
        if len(closes) < 90:
            continue
        chg = float(it.get("changepercent", 0) or 0)

        # 整体向上: MA20↑ 收盘>MA20 MA60↑ 收盘>MA60
        ma20v = sma(closes, 20)
        ma60v = sma(closes, 60)
        ma20_5ago = sma(closes[:-5], 20)
        ma60_5ago = sma(closes[:-5], 60)
        if not (cur > ma20v and ma20v > ma20_5ago and cur > ma60v and ma60v > ma60_5ago):
            continue

        peaks, troughs = wave_features(closes)
        if len(peaks) < 3 or len(troughs) < 3:
            continue

        # 1) 峰→谷回落段时长序列
        down_days = []
        for p in peaks:
            aft = [t for t in troughs if t > p]
            if aft:
                down_days.append(min(aft) - p)
        if len(down_days) < 2:
            continue
        cv_down, mean_down = seg_stats(down_days)
        if cv_down is None:
            continue

        # 2) 谷底抬升: 近80日谷底序列 后一半均值>前一半均值
        tr_prices = [closes[-80+i] for i in troughs]
        if len(tr_prices) >= 3:
            h = len(tr_prices) // 2
            if statistics.mean(tr_prices[h:]) <= statistics.mean(tr_prices[:h]):
                continue
        elif tr_prices[-1] <= tr_prices[0]:
            continue

        # 3) 当前正处于峰→谷回落过程: 最近关键点为峰(峰后未见新谷) 且 已从该峰回落>=3%
        last_p = max(peaks); last_t = max(troughs)
        if not (last_p > last_t):
            continue
        p_price = closes[-80+last_p]
        retr = (cur / p_price - 1) * 100
        if retr > -3.0:
            continue
        seg_elapsed = 79 - last_p  # 已回落天数
        prev_t = [t for t in troughs if t < last_p]
        dist_trough = None
        if prev_t:
            t_price = closes[-80+prev_t[-1]]
            dist_trough = (cur / t_price - 1) * 100

        rec = {
            "name": it["name"], "symbol": sym, "trade": round(cur, 2),
            "chg": round(chg, 2),
            "chg20": round((cur/closes[-21] - 1)*100, 2) if len(closes) >= 21 else None,
            "cv_down": round(cv_down, 2), "cv_raw": cv_down, "mean_down": mean_down,
            "retr_from_peak": round(retr, 1), "days_after_peak": seg_elapsed,
            "dist_prev_trough": round(dist_trough, 1) if dist_trough is not None else None,
            "peaks": len(peaks), "troughs": len(troughs),
            "ma20": round(ma20v, 2), "ma60": round(ma60v, 2),
            "amount_yi": round(float(it.get("amount", 0) or 0)/1e8, 2),
            "turn": round(float(it.get("turnoverratio", 0) or 0), 2),
            "mktcap_yi": round(float(it.get("mktcap", 0) or 0)/1e4, 1),
        }
        pool_all_descent.append(rec)
        if cv_down <= 0.70:   # 精进: 主阈值放宽到0.70 扩大样本
            hits.append(rec)

    # 多档敏感性
    sens = {}
    for lim in (0.50, 0.60, 0.70, 0.80, 0.90):
        sel = [r for r in pool_all_descent if r.get("cv_raw", r["cv_down"]) <= lim]
        sel.sort(key=lambda x: -x["amount_yi"])
        sens[lim] = {"count": len(sel),
                     "names": [f"{r['name']}({r['symbol']},CV{r['cv_down']})" for r in sel[:25]]}

    # 优先排序回落时间进度已达历史平均回落周期 60% 以上（接近波谷企稳窗）的标的，再按成交额降序
    hits.sort(key=lambda x: (0 if (x.get("mean_down") and x["days_after_peak"] >= 0.6 * x["mean_down"]) else 1, -x["amount_yi"]))
    print(f"峰→谷回落过程中(规律CV<=0.70+向上): {len(hits)} 只", file=sys.stderr)

    mdd = trade_day.replace("-", "")[4:]
    out = {"market": {"state": mkt_state, "sh_close": sh_close, "ma20": ma20, "date": trade_day},
           "date": trade_day,
           "cv_limit": 0.70, "sensitivity": sens, "hits": hits}
    json.dump(out, open(f"wave_descent_{mdd}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    import csv as _csv
    with open(f"wave_descent_result_{mdd}.csv", "w", newline="", encoding="utf-8-sig") as _f:
        _w = _csv.writer(_f)
        _w.writerow(["名称","代码","最新价","当日涨跌%","峰谷回落段CV","平均回落天数","距波峰回撤%","峰后天数","距前谷%","峰数","谷数","MA20","MA60","成交额(亿)","换手率%","总市值(亿)"])
        for _x in hits:
            _w.writerow([_x["name"], _x["symbol"], _x["trade"], _x["chg"], _x["cv_down"], _x["mean_down"],
                         _x["retr_from_peak"], _x["days_after_peak"], _x["dist_prev_trough"],
                         _x["peaks"], _x["troughs"], _x["ma20"], _x["ma60"], _x["amount_yi"], _x["turn"], _x["mktcap_yi"]])
    print("=== 大盘 ===")
    print(json.dumps(out["market"], ensure_ascii=False))
    print("=== 敏感性(CV阈值: 命中数) ===")
    for lim, v in sens.items():
        print(f"CV<={lim}: {v['count']}只 | " + "、".join(v["names"]))
    print("=== 结果 ===")
    print(json.dumps(hits, ensure_ascii=False))

if __name__ == "__main__":
    main()
