# -*- coding: utf-8 -*-
"""定时任务脚本: 当天收盘 MACD绿柱横向跨度1-6天 + 整体上升趋势
条件:
  1) MACD绿柱横向跨度小: 今天往前数绿柱连续出现天数在1~6天之间(DIF在DEA下方)
  2) 整体上升趋势(宽松档): 今日收盘价 > MA20 且 MA20向上(今日MA20 > 5日前MA20)
  3) 强势档标记: MA5>MA10>MA20多头排列且收盘价>MA20(强势档是宽松档子集)
  4) 稳步上升档标记: 收盘贴MA20(偏离<=5%) + 近20日累计涨幅<=15% + 近20日单日最大涨幅<=8%
     (参考天地科技/华能国际/莱克电气/秦港股份形态: 温和上行、无暴涨、贴着20日线)
大盘环境: 上证收盘 vs 20日线, 空头显著提示观望
剔除: ST/退市/科创688/创业300/301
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
    """新浪hs_a全市场分页, 返回 {sym: it} (失败重试4次, 继续下一页)"""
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
            print(f"[list] page {page} 重试后仍失败, 跳过", file=sys.stderr)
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
    # 大盘: 上证指数 sh000001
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

    print("拉取全市场列表...", file=sys.stderr)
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

        # 绿柱横向跨度: 连续绿柱天数(仅DIF<DEA)
        if d >= e:
            continue
        days = 0
        j = i
        while j >= 0 and hist[j] < 0:
            days += 1
            j -= 1
        if not (1 <= days <= 7):   # 11-09 二次放宽: 3-6 -> 1-7 天(用户指定; 回测日均38.5->81.2只, T+1 44.6->43.0%, T+3 42.2->41.6%)
            continue
        # 整体上升趋势
        ma5, ma10, ma20v = sma(closes,5), sma(closes,10), sma(closes,20)
        ma20_5ago = sma(closes[:-5], 20) if len(closes) >= 25 else None
        loose_trend = cur > ma20v and ma20_5ago is not None and ma20v > ma20_5ago
        if not loose_trend:
            continue
        strong_trend = ma5 > ma10 > ma20v and cur > ma20v
        # 稳步上升档: 收盘贴MA20(偏离<=5%) + 近20日累计涨幅<=15% + 近20日单日最大涨幅<=8%
        vols = [float(k.get("volume", 0) or 0) for k in kl]
        vol_shrink5 = (vols[-1] < sum(vols[-6:-1]) / 5.0) if len(vols) >= 6 and sum(vols[-6:-1]) > 0 else False
        hist_shrink = (i >= 1 and hist[i] > hist[i - 1])
        steady = False
        chg20 = None
        if len(closes) >= 21:
            chg20 = (cur / closes[-21] - 1) * 100
            dailies = [(closes[i]/closes[i-1]-1)*100 for i in range(len(closes)-19, len(closes))]
            max_d = max(dailies) if dailies else 0
            dev20 = (cur / ma20v - 1) * 100
            steady = (abs(dev20) <= 5) and (chg20 <= 15) and (max_d <= 8)
        # 1-2天初段绿柱噪声大：要求必须满足强势多头排列，或稳步贴线+缩量回踩
        if days in (1, 2) and not (strong_trend or (steady and vol_shrink5)):
            continue
        hits.append({
            "name": it["name"], "symbol": sym, "trade": round(cur,2),
            "hist_shrink": hist_shrink, "vol_shrink5": vol_shrink5,
            "chg": round(chg,2), "days": days, "hist": round(h,3),
            "trend": "强势" if strong_trend else "宽松",
            "steady": steady,
            "chg20": round(chg20, 2) if chg20 is not None else None,
            "ma5": round(ma5,2), "ma10": round(ma10,2), "ma20": round(ma20v,2),
            "amount_yi": round(float(it.get("amount",0) or 0)/1e8,2),
            "turn": round(float(it.get("turnoverratio",0) or 0),2),
            "mktcap_yi": round(float(it.get("mktcap",0) or 0)/1e4,1),
        })

    # 排序(精进版): 多头按回测胜率序 4天优先->3天->5天->6天->7天->2天->1天, 同天数稳步档优先, 再成交额降序; 空头仅观察按成交额降序
    if mkt_state == "空头":
        hits.sort(key=lambda x: -x["amount_yi"])
    else:
        def day_rank(d):
            # 11-09 口径放宽至 1-7 天：按历史回测胜率排序，4天档最优、1-2天档最弱
            order = {4: 0, 3: 1, 5: 2, 6: 3, 7: 4, 2: 5, 1: 6}
            return order.get(d, 9)
        hits.sort(key=lambda x: (day_rank(x["days"]), 0 if x["steady"] else 1, 0 if x.get("hist_shrink") else 1, -x["amount_yi"]))
    print(f"绿柱1-7天+趋势命中: {len(hits)} 只", file=sys.stderr)

    mdd = trade_day.replace("-", "")[4:]
    out = {"date": trade_day, "market": {"state": mkt_state, "sh_close": sh_close, "ma20": ma20, "date": trade_day}, "hits": hits}
    json.dump(out, open(f"greentrend_{mdd}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("=== 大盘 ===")
    print(json.dumps(out["market"], ensure_ascii=False))
    print("=== 结果 ===")
    print(json.dumps(hits, ensure_ascii=False))

if __name__ == "__main__":
    main()
