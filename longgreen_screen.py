# -*- coding: utf-8 -*-
"""定时任务脚本: MACD绿柱矮柱贴零轴 / 转小红柱(横盘蓄势)
形态(量化口径, 2026-11-11精进):
  横盘确认: 近20日累计涨跌幅在±10%以内(不是持续阴跌/急拉)
  绿柱末期: 连续绿柱1~10天 且 当天|hist|<=0.05 且 近20日绿柱平均绝对值<=0.04(持续矮柱守质量)
  刚转红: 连续红柱<=5天 且 当天|hist|<=0.04 且 转红前连续绿柱1~10天
  共同硬过滤: 收盘价>MA20
大盘过滤: 上证收盘 vs 20日线(多头正常/空头提示观望)
剔除: ST/退市/科创688/创业300/301/302/北交所bj
回测(10-23~11-03, 3047只): 绿柱末期178笔 T+1 43.8%/T+3 54.5%; 刚转红192笔 T+1 51.6%/T+3 53.1%
"""
import json, os, time, urllib.request, sys
from concurrent.futures import ThreadPoolExecutor
import date_utils as DU

HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"}

def http_get(url, timeout=12):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")

def get_all_pool():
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

def get_kline(symbol, n=130):
    url = (f"https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_data=/CN_MarketDataService.getKLineData"
           f"?symbol={symbol}&scale=240&ma=no&datalen={n}")
    for attempt in range(3):
        try:
            txt = http_get(url)
            s, e = txt.find("["), txt.rfind("]")
            if s < 0 or e < 0:
                return None
            arr = json.loads(txt[s:e+1])
            if len(arr) >= 35:
                return arr
            return None
        except Exception:
            time.sleep(0.4)
    return None

def calc_macd(closes):
    def ema(v, n):
        k = 2/(n+1); e = v[0]; out = [e]
        for x in v[1:]:
            e = x*k + e*(1-k); out.append(e)
        return out
    e12, e26 = ema(closes, 12), ema(closes, 26)
    dif = [a-b for a, b in zip(e12, e26)]
    dea = ema(dif, 9)
    hist = [(a-b)*2 for a, b in zip(dif, dea)]
    return dif, dea, hist

def sma(v, n):
    return sum(v[-n:]) / n

def is_st(name):
    n = name.upper()
    return "ST" in n or "退" in n or name.startswith("N") or name.startswith("C")

def exclude_board(sym):
    return sym.startswith(("sh688", "sz300", "sz301", "sz302", "bj"))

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
        mkl = get_kline("sh000001", 60)
        mcloses = [float(k["close"]) for k in mkl]
        sh_close = mcloses[-1]
        ma20 = sma(mcloses, 20)
        mkt_state = "多头" if sh_close >= ma20 else "空头"
        trade_day = mkl[-1]["day"]
    except Exception:
        mkt_state, sh_close, ma20, trade_day = "未知", None, None, DU.bj_today_str("%Y-%m-%d")
    print(f"大盘: {mkt_state} 上证{sh_close} MA20{ma20}", file=sys.stderr)

    pool = get_all_pool()
    pool = {s: it for s, it in pool.items() if not is_st(it["name"]) and not exclude_board(s)}
    print(f"全市场(剔除ST/科创/创业): {len(pool)} 只", file=sys.stderr)

    hits = []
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
        i = len(closes) - 1
        cur = closes[-1]
        chg = float(it.get("changepercent", 0) or 0)
        dif, dea, hist = calc_macd(closes)
        d, e, h = dif[i], dea[i], hist[i]

        # 连续绿柱天数 / 连续红柱天数
        green_days = 0
        j = i
        while j >= 0 and hist[j] < 0:
            green_days += 1
            j -= 1
        red_days = 0
        j = i
        while j >= 0 and hist[j] > 0:
            red_days += 1
            j -= 1
        # 转红前绿柱跨度: 从红柱开始往前数绿柱
        green_before = 0
        if red_days > 0:
            j = i - red_days
            while j >= 0 and hist[j] < 0:
                green_before += 1
                j -= 1

        # 近20日绿柱平均绝对值(只统计负柱)
        neg20 = [abs(x) for x in hist[-21:-1] if x < 0] if len(hist) >= 21 else []
        avg_neg20 = (sum(neg20)/len(neg20)) if neg20 else 0

        # 横盘确认: 近20日累计涨跌幅在±10%以内
        chg20 = (cur / closes[-21] - 1) * 100 if len(closes) >= 21 else 999
        if abs(chg20) > 10:
            continue

        state = None
        # 绿柱态: 跨度5-10天 + 矮高度
        if h < 0 and 1 <= green_days <= 10 and abs(h) <= 0.05 and avg_neg20 <= 0.04:   # 11-11精进: 跨度1-12->1-10, 当天|hist|0.04->0.05(近20日均值仍守0.04); 回测178笔 T+1 43.8% T+3 54.5% 均值+0.64
            state = "绿柱末期"
        # 转红态: 红柱短小 + 转红前绿柱跨度5-10天
        elif h > 0 and red_days <= 5 and abs(h) <= 0.04 and 1 <= green_before <= 10:  # 11-11用户指定: 转红前绿柱5-10->1-10; 红柱3->5
            state = "刚转红"
        if not state:
            continue

        ma5, ma10, ma20v = sma(closes,5), sma(closes,10), sma(closes,20)
        # 精进: 叠加收盘>MA20过滤
        if cur <= ma20v:
            continue
        hits.append({
            "name": it["name"], "symbol": sym, "trade": round(cur,2),
            "chg": round(chg,2), "state": state,
            "green_days": green_days, "red_days": red_days, "hist": round(h,3),
            "green_before": green_before,
            "avg_neg20": round(avg_neg20,3), "chg20": round(chg20,2),
            "ma5": round(ma5,2), "ma10": round(ma10,2), "ma20": round(ma20v,2),
            "amount_yi": round(float(it.get("amount",0) or 0)/1e8,2),
            "turn": round(float(it.get("turnoverratio",0) or 0),2),
            "mktcap_yi": round(float(it.get("mktcap",0) or 0)/1e4,1),
        })

    # 排序(精进版): 绿柱末期优先于刚转红(埋伏贴零轴); 空头仅观察按成交额降序
    if mkt_state == "空头":
        hits.sort(key=lambda x: -x["amount_yi"])
    else:
        hits.sort(key=lambda x: (0 if x["state"]=="绿柱末期" else 1, -x["amount_yi"]))
    print(f"长绿柱贴零轴+转红命中: {len(hits)} 只", file=sys.stderr)

    mdd = trade_day.replace("-", "")[4:]
    out = {"date": trade_day, "market": {"state": mkt_state, "sh_close": sh_close, "ma20": ma20, "date": trade_day}, "hits": hits}
    json.dump(out, open(f"longgreen_{mdd}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("=== 大盘 ===")
    print(json.dumps(out["market"], ensure_ascii=False))
    print("=== 结果 ===")
    print(json.dumps(hits, ensure_ascii=False))

if __name__ == "__main__":
    main()
