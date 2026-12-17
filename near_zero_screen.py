# -*- coding: utf-8 -*-
"""任务⑩ 绿柱贴零轴（每日午盘/收盘常驻）。
口径（2026-11-26 用户确认）：
  当前 MACD 柱为绿(h<0) 且 连续绿柱1~10天 且 当天|hist|<=0.05（贴近零轴）；
  不卡近20日绿柱均值（比任务②绿柱末期更宽，能补②因历史绿柱偏粗而漏掉的票）；
  横盘确认：近20日累计涨跌幅±10%以内；硬过滤：收盘价>MA20；
  仅沪深主板，剔除 ST/退市、科创688、创业300/301/302、北交所bj。
排序：空头/多头均按成交额降序。
输出：near_zero_MMDD.json，结构 {"market":..., "hits":[...]}，
      hits 含 days(=绿柱天数)，供 daily_review / gen_daily_all / high_win 统一消费。
本任务为客观技术形态统计，不构成买卖建议。
"""
import json
import time
from concurrent.futures import ThreadPoolExecutor
import date_utils as DU

import longgreen_screen as L   # 复用取数/MACD/票池/剔除；其模块级 noon_inject 自动生效


def main():
    t0 = time.time()
    ok = L.wait_today_kline()
    print(f"日K就绪: {ok}", flush=True)

    # 大盘
    try:
        mkl = L.get_kline("sh000001", 60)
        mcloses = [float(k["close"]) for k in mkl]
        sh_close = mcloses[-1]
        ma20m = L.sma(mcloses, 20)
        mkt_state = "多头" if sh_close >= ma20m else "空头"
        trade_day = mkl[-1]["day"]
    except Exception:
        mkt_state, sh_close, ma20m, trade_day = "未知", None, None, DU.bj_today_str("%Y-%m-%d")
    print(f"大盘: {mkt_state} 上证{sh_close} MA20{ma20m}", flush=True)

    pool = L.get_all_pool()
    pool = {s: it for s, it in pool.items()
            if not L.is_st(it["name"]) and not L.exclude_board(s)}
    print(f"主板候选池(剔ST/科创/创业/北交): {len(pool)} 只", flush=True)

    hits = []
    with ThreadPoolExecutor(max_workers=6) as _ex:
        _kl_map = dict(zip(pool.keys(), _ex.map(L.get_kline, pool.keys())))
    n = 0
    for sym, it in pool.items():
        kl = _kl_map.get(sym)
        n += 1
        if n % 300 == 0:
            print(f"已处理 {n}/{len(pool)}", flush=True)
        if not kl:
            continue
        closes = [float(k["close"]) for k in kl]
        if len(closes) < 35:
            continue
        cur = closes[-1]
        i = len(closes) - 1
        chg = float(it.get("changepercent", 0) or 0)
        dif, dea, hist = L.calc_macd(closes)
        h = hist[i]

        if h >= 0:                    # 只要当前还绿
            continue
        green_days = 0
        j = i
        while j >= 0 and hist[j] < 0:
            green_days += 1
            j -= 1
        if not (1 <= green_days <= 10):
            continue
        if abs(h) > 0.05:             # 贴零轴门槛
            continue
        chg20 = (cur / closes[-21] - 1) * 100 if len(closes) >= 21 else 999
        if abs(chg20) > 10:           # 横盘
            continue
        ma5, ma10, ma20v = L.sma(closes, 5), L.sma(closes, 10), L.sma(closes, 20)
        if cur <= ma20v:              # 收盘站上 MA20
            continue

        hits.append({
            "name": it["name"], "symbol": sym, "trade": round(cur, 2),
            "chg": round(chg, 2), "days": green_days, "hist": round(h, 3),
            "chg20": round(chg20, 2),
            "ma5": round(ma5, 2), "ma10": round(ma10, 2), "ma20": round(ma20v, 2),
            "amount_yi": round(float(it.get("amount", 0) or 0) / 1e8, 2),
            "turn": round(float(it.get("turnoverratio", 0) or 0), 2),
            "mktcap_yi": round(float(it.get("mktcap", 0) or 0) / 1e4, 1),
        })

    hits.sort(key=lambda x: -x["amount_yi"])     # 统一按成交额降序
    mdd = trade_day.replace("-", "")[4:]
    out = {"date": trade_day, "market": {"state": mkt_state, "sh_close": sh_close, "ma20": ma20m, "date": trade_day},
           "hits": hits}
    fn = f"near_zero_{mdd}.json"
    json.dump(out, open(fn, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"⑩绿柱贴零轴命中: {len(hits)} 只，耗时 {time.time()-t0:.0f}s，输出 {fn}", flush=True)
    print(json.dumps(out["market"], ensure_ascii=False))
    for h in hits:
        print(f"{h['name']}({h['symbol']}) 绿柱{h['days']}天 hist{h['hist']} "
              f"成交{h['amount_yi']}亿 涨跌{h['chg']}%")


if __name__ == "__main__":
    main()
