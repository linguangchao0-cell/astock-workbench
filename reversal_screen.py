# -*- coding: utf-8 -*-
"""任务⑥ 深跌首板·缩量洗盘·破位反包（2026-11-15 定型）

形态链路：
  首板 T：涨停（收盘≥前收*1.10），前 20 个交易日无涨停，首板量比 1~5 倍，
          且首板日收盘距 250 日最高 <= -30（深跌，唯一有效前置条件）
  洗盘 W：T+2 ~ T+6 内某日，当日量 <=0.8 倍首板量、最低价跌破首板最低价、且当天不是涨停
  反包 R：洗盘日之后 1~2 个交易日内涨停（不含洗盘当日）
  入场：反包日次日开盘；若次日开盘即涨停（一字）→ 不可成交，仅记录

选股池：近 9 个交易日涨停过的全部个股（首板 T → 最晚洗盘 T+6 → 再 2 日反包，跨 9 个交易日）。
状态：REVERSAL 今日反包 / WAITING 已破位待反包 / WASH 洗盘观察 / EXPIRED 失效

回测（严格同口径）：深跌档 n=21 → T+1 61.9%/+2.28%、T+3 84.2%/+8.66%、T+5 68.4%/+8.80%
剔除 002578 → T+3 83.3%/+6.58%；浅跌档 n=26 → T+3 46.2%/-0.38% 不入选
用法：python3 reversal_screen.py [YYYYMMDD]
产物：reversal_{MMDD}.json / reversal_{MMDD}.csv
"""
import json, sys, os, csv, time, urllib.request
from decimal import Decimal, ROUND_HALF_UP
from concurrent.futures import ThreadPoolExecutor, as_completed
try:
    import noon_inject as _ni
except Exception:
    _ni = None

PCT = chr(37)
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"}
EXCL = ("sh688", "sz688", "sz300", "sz301", "sz302", "bj")
POOL_DAYS = 9


def http_get(url, timeout=15):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def lp(prev):
    return float(Decimal(str(prev * 1.10)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def kline(sym, n=250):
    url = ("https://quotes.sina.cn/cn/api/jsonp_v2.php/var" + PCT + "20_data=/CN_MarketDataService.getKLineData"
           "?symbol=" + sym + "&scale=240&ma=no&datalen=" + str(n))
    for _ in range(3):
        try:
            txt = http_get(url)
            s, e = txt.find("["), txt.rfind("]")
            if s < 0:
                return None
            arr = json.loads(txt[s:e + 1])
            return (_ni.append(sym, arr) if _ni else arr) if arr else None
        except Exception:
            time.sleep(0.4)
    return None


def recent_days(n):
    kl = kline("sh000001", n + 2)
    if not kl:
        return []
    return [k["day"].replace("-", "") for k in kl[-n:]]


def latest_day():
    kl = kline("sh000001", 5)
    if kl:
        return kl[-1]["day"].replace("-", "")
    return time.strftime("%Y%m%d")


def load_pool(target):
    days = recent_days(POOL_DAYS)
    if target not in days:
        days = days[-(POOL_DAYS - 1):] + [target] if days else [target]
    pool, covered, missing = {}, [], []
    for d in days[-POOL_DAYS:]:
        mm = d[-4:]
        f = os.path.join(BASE, "daily_limitup_" + mm + ".json")
        if not os.path.exists(f):
            missing.append(mm)
            continue
        covered.append(mm)
        for x in json.load(open(f)).get("hits", []):
            pool[x["code"]] = x["name"]
    f = os.path.join(BASE, "daily_limitup_" + target[-4:] + ".json")
    if os.path.exists(f):
        for x in json.load(open(f)).get("hits", []):
            pool[x["code"]] = x["name"]
    return pool, covered, missing


def analyze(code, name, target):
    sym = ("sh" if code[0] == "6" else "sz") + code
    if sym.startswith(EXCL) or ("ST" in name.upper()) or ("退" in name):
        return None
    kl = kline(sym, 250)
    if not kl or len(kl) < 60:
        return None
    days = [k["day"] for k in kl]
    o = [float(k["open"]) for k in kl]; h = [float(k["high"]) for k in kl]
    l = [float(k["low"]) for k in kl]; c = [float(k["close"]) for k in kl]
    v = [float(k.get("volume") or 0) for k in kl]
    tgt = target[:4] + "-" + target[4:6] + "-" + target[6:] if len(target) == 8 else target
    if tgt not in days:
        return None
    n = days.index(tgt) + 1
    o, h, l, c, v = o[:n], h[:n], l[:n], c[:n], v[:n]
    if n < 40:
        return None
    up = [False] * n
    for x in range(1, n):
        up[x] = c[x] >= lp(c[x - 1]) - 1e-9
    i = n - 1

    for j in range(i, max(i - POOL_DAYS, 20) - 1, -1):
        if not up[j]:
            continue
        if any(up[x] for x in range(j - 20, j)):
            continue
        base = sum(v[j - 5:j]) / 5
        if not base:
            continue
        vr = v[j] / base
        if not (1.0 <= vr <= 5.0):
            continue
        pos250_zt = (c[j] / max(h[:j + 1]) - 1) * 100
        tier = "核心档" if pos250_zt <= -30 else "观察档"

        wash = None
        for d in range(j + 2, min(j + 6, i) + 1):
            if v[d] > 0.8 * v[j] or l[d] >= l[j]:
                continue
            if c[d] >= lp(c[d - 1]) - 1e-9:
                continue
            if any(up[x] for x in range(j + 1, d)):
                continue
            wash = d
            break

        if wash is None:
            if i <= j + 6:
                return {"code": code, "name": name, "sym": sym, "symbol": sym, "tier": tier, "status": "WASH",
                        "zt_day": days[j], "zt_close": round(c[j], 2), "zt_low": round(l[j], 2),
                        "zt_vr": round(vr, 2), "pos250": round(pos250_zt, 1),
                        "wash_day": "", "wash_vr": None, "wash_chg": None, "sig_day": "",
                        "sig_vr": None, "close": round(c[i], 2), "left": None,
                        "note": "首板后 T+" + str(i - j) + "，尚未缩量破位"}
            continue

        # 只把“今日”当作反包日：窗口内若已被前一日涨停占用（连板），今天不算新信号
        rev = None
        if (wash + 1 <= i <= wash + 2 and up[i]
                and not any(up[x] for x in range(wash + 1, i))):
            rev = i
        if rev is not None:
            return {"code": code, "name": name, "sym": sym, "symbol": sym, "tier": tier, "status": "REVERSAL",
                    "zt_day": days[j], "zt_close": round(c[j], 2), "zt_low": round(l[j], 2),
                    "zt_vr": round(vr, 2),
                    "pos250": round((c[rev] / max(h[:rev + 1]) - 1) * 100, 1),
                    "wash_day": days[wash], "wash_vr": round(v[wash] / v[j], 2),
                    "wash_chg": round((c[wash] / c[wash - 1] - 1) * 100, 2),
                    "sig_day": days[rev], "sig_vr": round(v[rev] / v[j], 2),
                    "close": round(c[rev], 2), "left": 0,
                    "gap": rev - wash, "wash_gap": wash - j,
                    "pos250_zt": round(pos250_zt, 1),
                    "note": "次日开盘买；若一字开盘放弃"}
        if i < wash + 2:
            return {"code": code, "name": name, "sym": sym, "symbol": sym, "tier": tier, "status": "WAITING",
                    "zt_day": days[j], "zt_close": round(c[j], 2), "zt_low": round(l[j], 2),
                    "zt_vr": round(vr, 2), "pos250": round(pos250_zt, 1),
                    "wash_day": days[wash], "wash_vr": round(v[wash] / v[j], 2),
                    "wash_chg": round((c[wash] / c[wash - 1] - 1) * 100, 2),
                    "sig_day": "", "sig_vr": None, "close": round(c[i], 2),
                    "left": wash + 2 - i,
                    "note": "反包窗口剩 " + str(wash + 2 - i) + " 个交易日"}
        return {"code": code, "name": name, "sym": sym, "symbol": sym, "tier": tier, "status": "EXPIRED",
                "zt_day": days[j], "zt_close": round(c[j], 2), "zt_low": round(l[j], 2),
                "zt_vr": round(vr, 2), "pos250": round(pos250_zt, 1),
                "wash_day": days[wash], "wash_vr": round(v[wash] / v[j], 2),
                "wash_chg": round((c[wash] / c[wash - 1] - 1) * 100, 2),
                "sig_day": "", "sig_vr": None, "close": round(c[i], 2), "left": 0,
                "note": "反包窗口已过，形态失效"}
    return None


def scan_one(code, name, target):
    r = analyze(code, name, target)
    return r if r and r["status"] == "REVERSAL" else None


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else latest_day()
    mmdd = target[-4:] if len(target) >= 6 else target
    pool, covered, missing = load_pool(target)
    print("近" + str(POOL_DAYS) + "日涨停池 " + str(len(pool)) + " 只（覆盖 " + ",".join(covered) +
          ("；缺文件 " + ",".join(missing) if missing else "") + "）", file=sys.stderr)
    t0 = time.time()
    res = []
    with ThreadPoolExecutor(max_workers=12) as ex:
        fu = [ex.submit(analyze, c, nm, target) for c, nm in pool.items()]
        for fo in as_completed(fu):
            r = fo.result()
            if r:
                res.append(r)
    hits = [r for r in res if r["status"] == "REVERSAL" and r.get("tier") == "核心档"]
    watch = [r for r in res if r["status"] in ("WAITING", "WASH") or (r["status"] == "REVERSAL" and r.get("tier") != "核心档")]
    hits.sort(key=lambda r: (r["tier"], r["pos250"]))
    watch.sort(key=lambda r: (0 if r["status"] == "WAITING" else 1, r["tier"],
                              -(r.get("left") or 0)))
    json.dump({"date": target, "pool_n": len(pool), "pool_days": covered,
               "pool_missing": missing, "hits": hits, "watch": watch},
              open(os.path.join(BASE, "reversal_" + mmdd + ".json"), "w"), ensure_ascii=False, indent=1)
    rows = hits + watch
    with open(os.path.join(BASE, "reversal_" + mmdd + ".csv"), "w", newline="", encoding="utf-8-sig") as fh:
        if rows:
            keys = ["status", "tier", "name", "code", "zt_day", "zt_close", "zt_low", "zt_vr",
                    "wash_day", "wash_vr", "wash_chg", "sig_day", "sig_vr", "pos250", "close",
                    "left", "note"]
            w = csv.DictWriter(fh, fieldnames=keys, extrasaction="ignore")
            w.writeheader(); w.writerows(rows)
    core = [r for r in hits if r["tier"] == "核心档"]
    wait = [r for r in watch if r["status"] == "WAITING"]
    nwash = [r for r in watch if r["status"] == "WASH"]
    print("[⑥深跌首板反包] " + target + " 池 " + str(len(pool)) + " 只 -> 今日反包 " + str(len(hits)) +
          " 只（核心 " + str(len(core)) + "）｜待反包 " + str(len(wait)) + " 只｜洗盘观察 " +
          str(len(nwash)) + " 只  用时 " + str(int(time.time() - t0)) + "s")
    for r in hits + watch:
        print("   " + r["status"] + " " + r["tier"] + " " + r["name"] + " " + r["code"] +
              " 首板" + r["zt_day"] + (" 洗盘" + r["wash_day"] if r["wash_day"] else "") +
              (" 反包" + r["sig_day"] if r["sig_day"] else "") +
              " 距250高" + str(r["pos250"]) + PCT + " " + r["note"])


if __name__ == "__main__":
    main()
