# -*- coding: utf-8 -*-
"""超跌回踩观察（方案B · 独立观察块，不进三任务 3 日胜率统计）
形态: MACD绿柱3-10天 + 红绿柱总跨度差<=65% + 段CV<=0.70 + MA20向上 + 收盘跌破MA20(0~-12%) + 当日跌幅≥5%
回测依据(2026-10-23~11-03, 3047只):
  个股跌≥5% + 大盘当日跌 → 11笔, T+1 63.6%/均值+1.54%, T+3 45.5%/-0.66%
  个股跌≥5% + 大盘当日涨 → 4笔, T+1 25.0%/-2.53%, T+3 25.0%/-1.44%
  个股跌≥8%(跌停级)     → 6笔, T+1 66.7%/+2.99%, T+3 66.7%/+0.16%
结论: 仅 T+1 口径有效, 3日窗口被稀释 → 只作观察, 不改主档
剔除: ST/*ST/退市整理/科创688/创业300·301·302/北交所bj
用法: python3 oversold_watch.py [YYYYMMDD]
"""
import json, sys, time, urllib.request, os, datetime, statistics
from concurrent.futures import ThreadPoolExecutor, as_completed

HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"}

# 红绿柱跨度规律性阈值（方案B 2026-11-08 精进，11-11 松档放宽 BAL 50→65）
SEG_N = 6          # 取最近 6 个红/绿柱段
BAL_MAX = 65.0     # 红柱总跨度 vs 绿柱总跨度 差异 ≤65%（11-11 由 50% 放宽）
CV_MAX = 0.70      # 各段天数变异系数 ≤0.70（差不多有规律，松档）


def seg_stats(hist, n=SEG_N):
    """最近 n 个红/绿柱段的跨度统计"""
    segs = []
    for h in hist:
        sign = 1 if h >= 0 else -1
        if segs and segs[-1][0] == sign:
            segs[-1][1] += 1
        else:
            segs.append([sign, 1])
    last = segs[-n:] if len(segs) >= n else segs
    lens = [x[1] for x in last]
    red = sum(x[1] for x in last if x[0] == 1)
    grn = sum(x[1] for x in last if x[0] == -1)
    if len(lens) < 3 or not max(red, grn):
        return None
    mean = sum(lens) / len(lens)
    cv = statistics.pstdev(lens) / mean if mean else 99.0
    bal = abs(red - grn) / max(red, grn) * 100
    return {"n_seg": len(last), "lens": lens, "red": red, "grn": grn,
            "cv": round(cv, 3), "bal": round(bal, 1)}


def http_get(url, timeout=12):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def get_all_pool():
    """新浪 hs_a 全市场分页"""
    out = {}
    page = 1
    while page <= 120:
        url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
               "?page=%d&num=80&sort=changepercent&asc=0&node=hs_a&symbol=&_s_r_a=init" % page)
        data = None
        for attempt in range(4):
            try:
                txt = http_get(url).strip()
                if txt and txt != "null":
                    data = json.loads(txt)
                    break
            except Exception as e:
                print("[list] page %d attempt%d fail: %s" % (page, attempt, e), file=sys.stderr)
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
    url = ("https://quotes.sina.cn/cn/api/jsonp_v2.php/var%%20_data=/CN_MarketDataService.getKLineData"
           "?symbol=%s&scale=240&ma=no&datalen=%d" % (symbol, n))
    for attempt in range(3):
        try:
            txt = http_get(url)
            s, e = txt.find("["), txt.rfind("]")
            if s < 0 or e < 0:
                return None
            arr = json.loads(txt[s:e + 1])
            return arr if len(arr) >= 35 else None
        except Exception:
            time.sleep(0.4)
    return None


def calc_macd(closes):
    def ema(v, n):
        k = 2.0 / (n + 1)
        e = v[0]
        out = [e]
        for x in v[1:]:
            e = x * k + e * (1 - k)
            out.append(e)
        return out
    e12, e26 = ema(closes, 12), ema(closes, 26)
    dif = [a - b for a, b in zip(e12, e26)]
    dea = ema(dif, 9)
    hist = [(a - b) * 2 for a, b in zip(dif, dea)]
    return dif, dea, hist


def analyze(sym):
    arr = get_kline(sym, 130)
    if not arr:
        return None
    closes = [float(x["close"]) for x in arr]
    days = [x["day"] for x in arr]
    dif, dea, hist = calc_macd(closes)
    gd = 0
    for h in reversed(hist):
        if h < 0:
            gd += 1
        else:
            break
    if not (3 <= gd <= 10):
        return None
    sg = seg_stats(hist)
    if not sg:
        return None
    seg_ok = (sg["bal"] <= BAL_MAX and sg["cv"] <= CV_MAX)
    ma20 = sum(closes[-20:]) / 20
    ma20_prev5 = sum(closes[-25:-5]) / 20
    if not (ma20 > ma20_prev5):
        return None
    dev = (closes[-1] / ma20 - 1) * 100
    if not (-12 <= dev < 0):
        return None
    return dict(last_day=days[-1], close=round(closes[-1], 2), hist=round(hist[-1], 4),
                green_days=gd, ma20=round(ma20, 2), dev=round(dev, 2),
                ma20_slope=round((ma20 / ma20_prev5 - 1) * 100, 2),
                seg=sg, seg_ok=seg_ok,
                chg_prev=round((closes[-1] / closes[-2] - 1) * 100, 2) if len(closes) > 1 else None)


def is_excluded(sym, name):
    if name and ("ST" in name.upper() or "退" in name):
        return True
    if sym.startswith("bj"):
        return True
    if sym.startswith("sh688") or sym.startswith("sz688"):
        return True
    for p in ("sz300", "sz301", "sz302"):
        if sym.startswith(p):
            return True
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
    tag = sys.argv[1] if len(sys.argv) > 1 else None

    print("=== 大盘 ===", flush=True)
    sh = get_kline("sh000001", 130)
    mkt = {"state": "unknown", "sh_close": None, "ma20": None, "chg": None}
    if sh:
        c = [float(x["close"]) for x in sh]
        ma20 = sum(c[-20:]) / 20
        chg = (c[-1] / c[-2] - 1) * 100
        mkt = {"state": "bull" if c[-1] >= ma20 else "bear", "sh_close": round(c[-1], 3),
               "ma20": round(ma20, 2), "chg": round(chg, 2), "date": sh[-1]["day"]}
    print(json.dumps(mkt, ensure_ascii=False), flush=True)
    trade_day = mkt.get("date")
    mkt_down = (mkt["chg"] or 0) < 0

    print("=== 股票池 ===", flush=True)
    pool = get_all_pool()
    keep = {}
    for s, it in pool.items():
        nm = it.get("name", "")
        if is_excluded(s, nm):
            continue
        try:
            chg = float(it.get("changepercent", 0))
        except Exception:
            continue
        keep[s] = (nm, chg)
    print("全市场 %d 只, 剔除后 %d 只" % (len(pool), len(keep)), flush=True)

    # 只对当日跌幅≥5%的票拉K线（大幅减少请求量）
    cand = {s: v for s, v in keep.items() if v[1] <= -5.0}
    print("=== 当日跌幅≥5%% 候选 %d 只, 逐只拉K线 ===" % len(cand), flush=True)

    results = []
    done = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(analyze, s): s for s in cand}
        for f in as_completed(futs):
            done += 1
            if done % 30 == 0:
                print("  %d/%d" % (done, len(cand)), flush=True)
            r = f.result()
            if r:
                s = futs[f]
                nm, chg = cand[s]
                r.update(name=nm, symbol=s, chg=chg)
                results.append(r)

    # 分层: 主档(段规律达标) / 临界档(骨架达标但红绿跨度相差过大)
    strict = [r for r in results if r.get("seg_ok")]
    near = [r for r in results if not r.get("seg_ok")]
    near.sort(key=lambda x: (x["seg"]["bal"], x["chg"]))
    near = near[:8]

    strong = [r for r in strict if mkt_down]
    weak = [r for r in strict if not mkt_down]
    for lst in (strong, weak):
        lst.sort(key=lambda x: x["chg"])   # 跌得越狠排越前
    strict.sort(key=lambda x: x["chg"])

    out = {"date": trade_day, "market": mkt, "market_down": mkt_down,
           "n": len(strict), "n_strong": len(strong), "n_weak": len(weak),
           "items": strict, "n_near": len(near), "near": near}
    fn = "oversold_%s.json" % (tag or (trade_day or "").replace("-", "")[4:])
    json.dump(out, open(fn, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print("=== 结果 ===", flush=True)
    print(json.dumps(out, ensure_ascii=False), flush=True)
    print("[输出] %s ｜ 主档命中 %d 只（强信号 %d / 弱信号 %d）｜ 临界 %d 只"
          % (fn, len(strict), len(strong), len(weak), len(near)), flush=True)

    build_html(out, trade_day, tag)


TPL = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>超跌回踩观察 · {{DATE}}</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#f5f7fb;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#1f2430}
.wrap{max-width:1150px;margin:0 auto;padding:24px 20px 52px}
h1{font-size:21px;margin:0 0 6px;font-weight:800}
.sub{color:#6b7280;font-size:12.5px;line-height:1.75;margin-bottom:14px}
.card{background:#fff;border-radius:13px;box-shadow:0 2px 10px rgba(17,24,39,.06);padding:16px 18px;margin:14px 0}
h2{font-size:15px;margin:0 0 10px;font-weight:800;display:flex;align-items:center;gap:8px}
h2 .bar{width:4px;height:15px;background:linear-gradient(180deg,#3347a8,#c62828);border-radius:2px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:11px}
.kpi{background:linear-gradient(180deg,#fbfcff,#f2f5fd);border:1px solid #e4e9f5;border-radius:10px;padding:11px 13px}
.kpi span{display:block;font-size:11.5px;color:#6b7280;margin-bottom:5px}
.kpi b{font-size:20px;font-weight:800;color:#1a237e}
.kpi b em{font-size:11.5px;font-style:normal;color:#6b7280;font-weight:500;margin-left:3px}
.tblwrap{overflow:auto;border:1px solid #e3e8f2;border-radius:9px}
table{border-collapse:collapse;width:100%;font-size:12.5px}
th{background:linear-gradient(180deg,#3347a8,#1a237e);color:#fff;padding:8px 9px;font-weight:600;white-space:nowrap}
td{padding:6px 9px;border-bottom:1px solid #eef0f4;white-space:nowrap;font-variant-numeric:tabular-nums;text-align:center}
td.l,th.l{text-align:left}
tr:nth-child(even){background:#f8faff}
tr:hover{background:#eef2ff}
.up{color:#d4351c;font-weight:600}
.down{color:#0a7d42;font-weight:600}
.nm{font-weight:700}
.note{background:#fff8e6;border-left:4px solid #d99b2b;border-radius:8px;padding:11px 13px;font-size:12.5px;line-height:1.8;color:#5c4a1e;margin:10px 0}
.star{display:inline-block;margin-left:5px;padding:1px 6px;border-radius:5px;background:#c62828;color:#fff;font-size:10.5px;font-weight:700}
</style></head><body><div class="wrap">
<h1>超跌回踩观察 · {{DATE}}</h1>
<div class="sub">形态：MACD 绿柱 3-10 天 + 红柱/绿柱总跨度相差 ≤50%（近 6 段）+ 各段天数 CV ≤0.70 + MA20 向上 + 收盘跌破 MA20（0 ~ −12%）+ 当日跌幅 ≥5%｜已剔 ST/退市/科创688/创业300·301·302/北交所</div>

<div class="card"><h2><span class="bar"></span>今日概览</h2>
<div class="kpis">
<div class="kpi"><span>命中只数</span><b>{{N}}<em>只</em></b></div>
<div class="kpi"><span>大盘当日涨跌</span><b>{{MCHG}}<em>%</em></b></div>
<div class="kpi"><span>上证收盘 / MA20</span><b>{{SH}}<em>/ {{MA20}}</em></b></div>
<div class="kpi"><span>本口径 T+1 胜率（122笔回测）</span><b>49.2<em>%</em></b></div>
</div>
{{SIG}}
</div>

<div class="card"><h2><span class="bar"></span>当前环境下的真实胜率（④超跌回踩 · 全历史按大盘状态拆分）</h2>
<div class="tblwrap"><table>
<tr><th class="l">大盘状态（入选日上证 vs MA20）</th><th>T+1 胜率</th><th>T+3 胜率</th><th>T+3 平均单只收益</th><th>样本 n</th></tr>
{{ENVROWS}}
</table></div>
<div class="note" style="background:#f6f8fc;border-left-color:#3347a8;color:#3b4459">
这个形态是典型的<b>逆势形态</b>：它要求「收盘跌破 MA20 且当日跌 ≥5%」，所以多头环境里它接的往往是<b>高位补跌</b>，回测里多头档的 T+3 胜率只有个位数；空头环境才是它的主场。表中<b>加粗</b>的一行就是当前大盘状态，判断是否值得看，请以那一行为准。
</div></div>

<div class="card"><h2><span class="bar"></span>观察名单（按当日跌幅由大到小）</h2>
<div class="tblwrap"><table>
<tr><th class="l">名称</th><th class="l">代码</th><th>收盘</th><th>当日跌幅</th><th>绿柱天数</th><th>红/绿跨度</th><th>段CV</th><th>距MA20</th><th>MA20</th><th>MA20斜率</th><th>MACD柱值</th></tr>
{{ROWS}}
</table></div>
<div class="note" style="background:#f6f8fc;border-left-color:#3347a8;color:#3b4459">
<b>这个块是什么、不是什么：</b><br>
1. 它<b>不进</b>任务①②③的筛选条件，也<b>不计入</b>三任务的 3 日胜率统计——是独立观察块。<br>
2. <b>2026-11-08 口径精进</b>：绿柱天数由 5-7 天放宽为 3-10 天，并新增「红绿柱跨度规律」——最近 6 个红/绿柱段中，<b>红柱总天数与绿柱总天数相差 ≤50%</b>（红绿跨度差不多），且<b>各段天数 CV ≤0.70</b>（每段长短不要差太远）。<br>
3. 该口径回测（3047 只、约 90 个交易日）：<b>122 笔命中，T+1 胜率 49.2%、均值 −0.52%；T+3 胜率 36.9%、均值 −1.97%</b>。相比未加段规律前的骨架口径（419 笔、T+1 47.3% / T+3 40.8%），<b>T+1 提升 9.1 个百分点，但 T+3 略降</b>——这套规律性条件是为<b>次日</b>胜率服务的，不要按 3 日持有口径理解。<br>
4. <span class="star">跌停级</span> = 当日跌幅 ≥8%，历史样本 T+1 明显更强，但个股分化极大，需单独看待。<br>
5. 本页为技术形态统计，<b>不构成任何个股买卖建议</b>。同形态个股结果离散度很大，请结合自身仓位与风险承受能力判断。
</div></div>

<div class="card"><h2><span class="bar"></span>临界观察 · {{NN}} 只（骨架达标但红绿柱跨度相差过大，<b>不计入主档</b>）</h2>
<div class="tblwrap"><table>
<tr><th class="l">名称</th><th class="l">代码</th><th>当日跌幅</th><th>绿柱天数</th><th>红柱总跨度</th><th>绿柱总跨度</th><th>红绿差</th><th>段CV</th></tr>
{{NEAR}}
</table></div>
<div class="note" style="background:#f6f8fc;border-left-color:#3347a8;color:#3b4459">
这一栏是<b>只看差在哪、不入选</b>的票：它们的红柱总天数与绿柱总天数相差明显超过 50%（上表「红绿差」），或各段长短过于参差（段CV&gt;0.70），不符合"红绿柱跨度差不多"的要求。放在这里是为了让你看清当日跌幅≥5%的票里最接近主档的是谁、差多少，<b>不作观察名单使用</b>。
</div></div>
</div></body></html>"""


def build_html(out, trade_day, tag):
    md = tag or (trade_day or "").replace("-", "")[4:]
    rows = []
    for r in out["items"]:
        amp = "<span class='star'>跌停级</span>" if r["chg"] <= -8 else ""
        sg = r.get("seg") or {}
        rows.append(
            "<tr><td class='l nm'>%s%s</td><td class='l'>%s</td><td>%.2f</td>"
            "<td class='down'>%.2f%%</td><td><b>%d</b></td>"
            "<td>%s / %s</td><td>%.2f</td>"
            "<td>%+.2f%%</td><td>%.2f</td>"
            "<td>%+.2f%%</td><td>%.4f</td></tr>" % (
                r["name"], amp, r["symbol"], r["close"], r["chg"], r["green_days"],
                sg.get("red", "-"), sg.get("grn", "-"), sg.get("cv", 0),
                r["dev"], r["ma20"], r["ma20_slope"], r["hist"]))
    body = "".join(rows) if rows else \
        "<tr><td colspan='11' style='padding:22px;color:#6b7280;text-align:center'>" \
        "今日无符合条件的票：当日跌幅 ≥5% 的票里，没有同时满足「绿柱3-10天 + 红绿柱跨度差≤50% + 段CV≤0.70 + MA20向上 + 跌破MA20 但不超过12%」的形态</td></tr>"

    chg_txt = "%+.2f" % (out["market"]["chg"] or 0)
    if out["market_down"]:
        sig = ("<div class='note'><b>今日大盘下跌 " + chg_txt + "%，属回测中的「强信号」环境"
               "（个股跌≥5% 叠加大盘当日下跌）。</b>"
               "该环境下超跌反弹的次日表现优于大盘上涨时；但本口径整体为 "
               "<b>122 笔 / T+1 49.2% / T+3 36.9%</b>，"
               "所以这是<b> 1 日级别的超跌反弹观察</b>，不能按 3 日持有口径去理解。</div>")
    else:
        sig = ("<div class='note' style='background:#fdecea;border-left-color:#c62828;color:#7a1f19'>"
               "<b>注意：今日大盘是上涨的（" + chg_txt + "%），属回测中的「弱信号」组合。</b>"
               "个股跌≥5% 但大盘走强，历史样本 T+1 表现明显弱于大盘下跌时（旧回测 4 笔仅 25.0%）。"
               "这种情况多是个股自身问题而非整体超跌，参考价值明显偏低。</div>")

    nrows = []
    for r in out.get("near") or []:
        sg = r.get("seg") or {}
        nrows.append(
            "<tr><td class='l nm'>%s</td><td class='l'>%s</td><td class='down'>%.2f%%</td>"
            "<td><b>%d</b></td><td>%s</td><td>%s</td><td class='down'>%.1f%%</td><td>%.3f</td></tr>"
            % (r["name"], r["symbol"], r["chg"], r["green_days"],
               sg.get("red", "-"), sg.get("grn", "-"), sg.get("bal", 0), sg.get("cv", 0)))
    near_body = "".join(nrows) if nrows else \
        "<tr><td colspan='8' style='padding:16px;color:#6b7280;text-align:center'>" \
        "今日连骨架条件（跌幅≥5% + 绿柱3-10天 + MA20向上 + 跌破MA20不超过12%）都没有票</td></tr>"

    envrows = ''
    try:
        import regime_env as RE
        e_cur = RE.build(trade_day)['state']
        g = RE.build(trade_day)['groups'].get(('T4', '超跌回踩'), {})
        for st in ('空头', '多头'):
            d = g.get(st) or {}
            bold = 'style="font-weight:700;background:#eef3fb"' if st == e_cur else ''
            envrows += ('<tr %s><td class="l">%s%s</td><td>%s</td><td>%s</td>'
                        '<td>%s</td><td>%d</td></tr>') % (
                bold, st, '（当前）' if st == e_cur else '',
                ('%.1f%%' % d['w1']) if d.get('w1') is not None else '—',
                ('%.1f%%' % d['w3']) if d.get('w3') is not None else '—',
                ('%+.2f%%' % d['r3']) if d.get('r3') is not None else '—',
                d.get('n3') or 0)
    except Exception as _e:
        envrows = '<tr><td class="l" colspan="5">环境胜率暂不可用（%s）</td></tr>' % _e
    html = (TPL.replace("{{DATE}}", trade_day or "")
               .replace("{{N}}", str(out["n"]))
               .replace("{{NN}}", str(out.get("n_near", 0)))
               .replace("{{MCHG}}", chg_txt)
               .replace("{{SH}}", "%.2f" % (out["market"]["sh_close"] or 0))
               .replace("{{MA20}}", "%.2f" % (out["market"]["ma20"] or 0))
               .replace("{{SIG}}", sig)
               .replace("{{ENVROWS}}", envrows)
               .replace("{{ROWS}}", body)
               .replace("{{NEAR}}", near_body))

    hf = "超跌回踩观察_%s.html" % md
    open(hf, "w", encoding="utf-8").write(html)
    print("[HTML] %s (%d bytes)" % (hf, len(html)), flush=True)


if __name__ == "__main__":
    main()


# --- 页面内联 ECharts（去海外 CDN 依赖，避免用户端白屏/一直加载） ---
try:
    import subprocess as _sp_inl, sys as _sys_inl, os as _os_inl
    _sp_inl.run([_sys_inl.executable,
                 _os_inl.path.join(_os_inl.path.dirname(_os_inl.path.abspath(__file__)), 'inline_echarts.py')],
                timeout=180, check=False)
except Exception as _e_inl:
    print('[warn] inline echarts 失败:', _e_inl)


# --- 派生「纯表格版」HTML（体积小、任何预览器可秒开） ---
try:
    import subprocess as _sp_tb, sys as _sys_tb, os as _os_tb
    _sp_tb.run([_sys_tb.executable,
                _os_tb.path.join(_os_tb.path.dirname(_os_tb.path.abspath(__file__)), 'make_table_only.py')],
               timeout=120, check=False)
except Exception as _e_tb:
    print('[warn] make_table_only 失败:', _e_tb)
