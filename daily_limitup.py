"""每日全市场涨停统计 · 按行业板块分组
用法: python3 daily_limitup.py            # 自动取最近交易日
      python3 daily_limitup.py 20261106  # 指定日期

数据源: 东方财富涨停板池(push2ex getTopicZTPool), 含行业板块/连板数/涨停统计/封板时间/封单额/炸板次数
输出: 涨停统计_{MMDD}.html + .xlsx + .csv
"""
import json, sys, time, urllib.request, collections, statistics
from concurrent.futures import ThreadPoolExecutor

UT = "7eea3edcaed734bea9cbfc24409ed989"
# 东财 hybk 部分行业名被截断为4字, 此处补全
HY_FIX = {
    "家电零部": "家电零部件", "炼化及贸": "炼化及贸易", "农产品加": "农产品加工",
    "光学光电": "光学光电子", "汽车零部": "汽车零部件", "通信服务": "通信服务",
    "装修建材": "装修建材", "其他电子": "其他电子", "影视院线": "影视院线",
    "广告营销": "广告营销", "消费电子": "消费电子", "环境治理": "环境治理",
    "农化制品": "农化制品", "一般零售": "一般零售", "专业连锁": "专业连锁",
    "照明设备": "照明设备", "厨卫电器": "厨卫电器", "休闲食品": "休闲食品",
    "纺织制造": "纺织制造", "种植业": "种植业", "工业金属": "工业金属",
    "铁路公路": "铁路公路", "贸易Ⅱ": "贸易Ⅱ", "物流": "物流",
    "出版": "出版", "电力": "电力", "光伏设备": "光伏设备",
}

def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
        "Referer": "https://quote.eastmoney.com/",
    })
    return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore")

def sh_kline():
    """上证指数日K末根日期, 用于确认最近交易日（标准jsonp接口，避免无引号JSON解析失败）"""
    url = ("https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_d=/CN_MarketDataService.getKLineData"
           "?symbol=sh000001&scale=240&ma=no&datalen=10")
    raw = http_get(url)
    s, e = raw.find("["), raw.rfind("]")
    arr = json.loads(raw[s:e + 1]) if s >= 0 else []
    return arr[-1]["day"] if arr else None

# —— 午盘注入（daily_limitup）——
try:
    import noon_inject as _ni
except Exception:
    _ni = None

_orig_sh_kline = sh_kline
def sh_kline():  # noqa: F811
    try:
        import json as _j
        _d = _j.load(open('today_bar.json')).get('date')
        if _d and _ni is not None and 'sh000001' in (_j.load(open('today_bar.json')).get('bars') or {}):
            return _d
    except Exception:
        pass
    return _orig_sh_kline()

def trade_date(want=None):
    if want:
        return want
    d = sh_kline()
    if not d:
        raise RuntimeError("无法获取上证日K确认交易日")
    return d.replace("-", "")

def fetch_pool(date):
    pool, page, total = [], 0, None
    while True:
        url = ("https://push2ex.eastmoney.com/getTopicZTPool?ut=%s&dpt=wz.ztzt"
               "&Pageindex=%d&pagesize=200&sort=fbt%%3Aasc&date=%s" % (UT, page, date))
        try:
            d = json.loads(http_get(url))
        except Exception as e:
            print("接口异常: %s" % e, file=sys.stderr)
            break
        data = d.get("data")
        if not data:
            break
        total = data.get("tc", 0)
        cur = data.get("pool", [])
        if not cur:
            break
        pool.extend(cur)
        page += 1
        if len(pool) >= total or page > 5:
            break
        time.sleep(0.35)
    return pool, total

def fmt_t(v):
    if v is None:
        return "—"
    s = "%06d" % int(v)
    return "%s:%s:%s" % (s[0:2], s[2:4], s[4:6])

def board_of(code):
    if code.startswith("688"):
        return "科创板"
    if code.startswith(("300", "301", "302")):
        return "创业板"
    if code.startswith("920") or code.startswith(("43", "82", "83", "87", "88")):
        return "北交所"
    return "主板"

def clean(pool):
    recs = []
    for x in pool:
        c = x.get("c", "")
        rec = {
            "code": c,
            "name": x.get("n", ""),
            "mk": "北" if board_of(c) == "北交所" else ("沪" if x.get("m") == 1 else "深"),
            "board": board_of(c),
            "price": round((x.get("p") or 0) / 1000.0, 2),
            "chg": round(x.get("zdp") or 0, 2),
            "hy": HY_FIX.get(x.get("hybk", ""), x.get("hybk", "")),
            "lbc": int(x.get("lbc") or 1),
            "zbc": int(x.get("zbc") or 0),
            "fbt": fmt_t(x.get("fbt")),
            "lbt": fmt_t(x.get("lbt")),
            "fbt_raw": int(x.get("fbt") or 0),
            "fund_yi": round((x.get("fund") or 0) / 1e8, 2),
            "amount_yi": round((x.get("amount") or 0) / 1e8, 2),
            "hs": round(x.get("hs") or 0, 2),
            "ltsz_yi": round((x.get("ltsz") or 0) / 1e8, 2),
            "tshare_yi": round((x.get("tshare") or 0) / 1e8, 2),
        }
        z = x.get("zttj") or {}
        rec["stat_days"] = int(z.get("days") or 0)
        rec["stat_ct"] = int(z.get("ct") or 0)
        rec["zt_stat"] = ("%d天%d板" % (rec["stat_days"], rec["stat_ct"])) if rec["stat_ct"] >= 2 else "首板"
        recs.append(rec)
    recs.sort(key=lambda r: (-r["lbc"], -r["fund_yi"], r["fbt_raw"]))
    return recs

def kline_sina(sym, n=250):
    """新浪日K（午盘版自动接当日半日K）"""
    url = ("https://quotes.sina.cn/cn/api/jsonp_v2.php/var%%20_data=/CN_MarketDataService.getKLineData"
           "?symbol=%s&scale=240&ma=no&datalen=%d" % (sym, n))
    for _ in range(3):
        try:
            txt = http_get(url, timeout=12)
            a, b = txt.find("["), txt.rfind("]")
            if a < 0 or b < 0:
                return None
            arr = json.loads(txt[a:b + 1])
            if not arr or len(arr) < 3:
                return None
            return _ni.append(sym, arr) if _ni else arr
        except Exception:
            time.sleep(0.4)
    return None

def sina_sym(code, board):
    if board == "北交所":
        return "bj" + code
    return ("sh" + code) if code.startswith("6") else ("sz" + code)

def limit_ratio(board, name):
    if "ST" in name.upper():
        return 0.05
    if board == "北交所":
        return 0.30
    if board in ("创业板", "科创板"):
        return 0.20
    return 0.10

def zt_counts(sym, ratio):
    """返回 (近5日, 近10日, 近20日, 近60日, 近250日) 涨停天数"""
    arr = kline_sina(sym, 250)
    if not arr:
        return None
    closes = [float(a["close"]) for a in arr]
    flags = []
    for i in range(1, len(closes)):
        flags.append(1 if (closes[i] / closes[i - 1] - 1) >= ratio - 0.004 else 0)
    return (sum(flags[-5:]), sum(flags[-10:]), sum(flags[-20:]), sum(flags[-60:]),
            sum(flags), len(flags))

def enrich_limit_counts(recs):
    """为每只涨停股补历史涨停次数(20日/60日/一年)"""
    def one(r):
        out = None
        for _a in (0, 1, 2):
            try:
                out = zt_counts(sina_sym(r["code"], r["board"]), limit_ratio(r["board"], r["name"]))
            except Exception:
                out = None
            if out:
                break
            time.sleep(0.5)
        if out and len(out) >= 6:
            r["zt5"], r["zt10"], r["zt20"], r["zt60"], r["zt250"], r["zt_avail"] = out
            r["zt_short"] = r["zt_avail"] < 240
        else:
            r["zt5"] = r["zt10"] = r["zt20"] = r["zt60"] = r["zt250"] = None
            r["zt_avail"] = 0
            r["zt_short"] = False
        return r
    with ThreadPoolExecutor(max_workers=6) as ex:
        list(ex.map(one, recs))
    return recs

def fmt_ct(v, star=False):
    if v is None:
        return "<span class='nz'>—</span>"
    s = ("<b class='hot'>%d</b>" % v) if v >= 5 else str(v)
    return s + ("<sup>*</sup>" if star else "")

def group_by_hy(recs):
    g = collections.defaultdict(list)
    for r in recs:
        g[r["hy"]].append(r)
    rows = []
    for hy, items in g.items():
        lead = sorted(items, key=lambda r: (-r["lbc"], -r["fund_yi"]))[0]
        rows.append({
            "hy": hy, "n": len(items),
            "max_lbc": max(r["lbc"] for r in items),
            "avg_chg": round(statistics.mean(r["chg"] for r in items), 2),
            "sum_amount": round(sum(r["amount_yi"] for r in items), 2),
            "sum_fund": round(sum(r["fund_yi"] for r in items), 2),
            "lead": "%s(%d板)" % (lead["name"], lead["lbc"]),
            "items": sorted(items, key=lambda r: (-r["lbc"], -r["fund_yi"], r["fbt_raw"])),
        })
    rows.sort(key=lambda x: (-x["n"], -x["max_lbc"], -x["sum_amount"]))
    return rows

def ladder(recs):
    g = collections.defaultdict(list)
    for r in recs:
        g[r["lbc"]].append(r)
    out = []
    for k in sorted(g.keys(), reverse=True):
        out.append({"lbc": k, "n": len(g[k]),
                    "label": ("%d板" % k) if k >= 2 else "首板",
                    "names": sorted(g[k], key=lambda r: -r["fund_yi"])})
    return out

def fmt_pct(v):
    return "%+.2f%%" % v

def cls_pct(v):
    return "up" if v > 0 else "down" if v < 0 else "flat"

CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f5f7fb;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#1f2430}
.wrap{max-width:1280px;margin:0 auto;padding:26px 22px 60px}
h1{font-size:24px;margin:0 0 6px;font-weight:800;color:#111827}
.sub{color:#6b7280;font-size:13px;line-height:1.7;margin-bottom:18px}
.card{background:#fff;border-radius:14px;box-shadow:0 2px 10px rgba(17,24,39,.06);padding:18px 20px;margin:16px 0}
h2{font-size:16px;margin:0 0 4px;font-weight:800;color:#111827;display:flex;align-items:center;gap:8px}
h2 .bar{width:4px;height:17px;background:linear-gradient(180deg,#3347a8,#c62828);border-radius:2px}
.meta{color:#6b7280;font-size:12.5px;line-height:1.7;margin:6px 0 12px}
.kpis{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin:4px 0 6px}
.kpi{background:linear-gradient(180deg,#fbfcff,#f2f5fd);border:1px solid #e4e9f5;border-radius:11px;padding:12px 14px}
.kpi span{display:block;font-size:12px;color:#6b7280;margin-bottom:6px}
.kpi b{font-size:24px;font-weight:800;color:#1a237e}
.kpi b em{font-size:12px;font-style:normal;color:#6b7280;font-weight:500;margin-left:3px}
.tblwrap{overflow:auto;border:1px solid #e3e8f2;border-radius:10px;background:#fff}
table{border-collapse:collapse;width:100%;font-size:12.5px}
th{background:linear-gradient(180deg,#3347a8,#1a237e);color:#fff;padding:9px 10px;font-weight:600;
   letter-spacing:.3px;white-space:nowrap;position:sticky;top:0;z-index:2}
td{padding:7px 10px;border-bottom:1px solid #eef0f4;white-space:nowrap;font-variant-numeric:tabular-nums}
td.l{text-align:left}th.l{text-align:left}
tr:nth-child(even){background:#f8faff}
tr:hover{background:#eef2ff}
.up{color:#d4351c;font-weight:600}.down{color:#0a7d42}.flat{color:#6b7280}
.nm{font-weight:700;color:#111827}
.tag{display:inline-block;padding:1px 7px;border-radius:6px;font-size:11.5px;font-weight:600}
.tag.one{background:#fff1e6;color:#c2410c}
.tag.two{background:#fdeaea;color:#b91c1c}
.tag.three{background:#fbe3e3;color:#991b1b}
.tag.hi{background:#f9d6d6;color:#7f1d1d}
.tag.n{background:#eef2f7;color:#475569}
.hyblock{border:1px solid #e8ecf4;border-radius:11px;margin:12px 0;overflow:hidden}
.hyhead{display:flex;align-items:center;justify-content:space-between;gap:12px;
        padding:10px 14px;background:linear-gradient(90deg,#f7f9ff,#fff);border-bottom:1px solid #eef1f7}
.hyname{font-weight:800;font-size:14px;color:#1a237e}
.hyinfo{font-size:12.5px;color:#6b7280}
.chart{width:100%;height:420px}
.wrapcell{white-space:normal;word-break:break-all;line-height:1.7;text-align:left}
"""

def build_html(date, recs, total, hy_rows, lad):
    dshow = "%s-%s-%s" % (date[0:4], date[4:6], date[6:8])
    n_lian = sum(1 for r in recs if r["lbc"] >= 2)
    max_lbc = max((r["lbc"] for r in recs), default=0)
    n_one = sum(1 for r in recs if r["fbt_raw"] <= 93000 and r["zbc"] == 0)
    n_hy = len(hy_rows)
    top_hy = hy_rows[0] if hy_rows else None
    sum_amt = round(sum(r["amount_yi"] for r in recs), 2)

    # 板块排行表
    rank_rows = "".join(
        "<tr><td class='l nm'>%s</td><td>%d</td><td>%s</td><td>%s</td><td>%.2f亿</td><td class='l'>%s</td></tr>"
        % (h["hy"], h["n"], ("%d板" % h["max_lbc"]) if h["max_lbc"] >= 2 else "首板",
           fmt_pct(h["avg_chg"]), h["sum_amount"], h["lead"])
        for h in hy_rows)

    # 板块明细
    blocks = []
    for h in hy_rows:
        rows = []
        for r in h["items"]:
            tag = ("<span class='tag hi'>%d板</span>" % r["lbc"]) if r["lbc"] >= 5 else \
                  ("<span class='tag three'>%d板</span>" % r["lbc"]) if r["lbc"] == 4 else \
                  ("<span class='tag two'>%d板</span>" % r["lbc"]) if r["lbc"] == 3 else \
                  ("<span class='tag one'>%d板</span>" % r["lbc"]) if r["lbc"] == 2 else \
                  "<span class='tag n'>首板</span>"
            rows.append(
                "<tr><td class='l nm'>%s</td><td class='l'>%s %s</td><td>%.2f</td>"
                "<td class='%s'>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
                "<td>%s</td><td>%s</td><td>%s</td>"
                "<td>%s</td><td>%.2f亿</td><td>%.2f亿</td><td>%.2f%%</td><td>%d</td></tr>"
                % (r["name"], r["code"], r["mk"], r["price"], cls_pct(r["chg"]), fmt_pct(r["chg"]),
                   tag, r["zt_stat"], fmt_ct(r["zt5"]), fmt_ct(r["zt10"]),
                   fmt_ct(r["zt20"]), fmt_ct(r["zt60"]), fmt_ct(r["zt250"], r.get("zt_short", False)),
                   r["fbt"], r["fund_yi"], r["amount_yi"], r["hs"], r["zbc"]))
        blocks.append("""<div class="hyblock">
<div class="hyhead"><span class="hyname">%s</span>
<span class="hyinfo">涨停 %d 只 · 最高 %s · 平均 %s · 合计成交 %.2f 亿 · 封单合计 %.2f 亿</span></div>
<div class="tblwrap" style="border:0;border-radius:0"><table>
<tr><th class="l">名称</th><th class="l">代码 市场</th><th>收盘</th><th>涨幅</th><th>连板</th>
<th>涨停统计</th><th>涨停次数<br>5日</th><th>10日</th><th>20日</th><th>60日</th><th>1年</th><th>首封时间</th><th>封单额</th><th>成交额</th><th>换手</th><th>炸板</th></tr>
%s</table></div></div>""" % (h["hy"], h["n"],
                                ("%d板" % h["max_lbc"]) if h["max_lbc"] >= 2 else "首板",
                                fmt_pct(h["avg_chg"]), h["sum_amount"], h["sum_fund"],
                                "".join(rows)))

    # 连板梯队
    lad_rows = "".join(
        "<tr><td class='l nm'>%s</td><td>%d</td><td class='wrapcell'>%s</td></tr>"
        % (x["label"], x["n"], "、".join("%s(%s)" % (r["name"], r["hy"]) for r in x["names"]))
        for x in lad)

    chart_hy = json.dumps([{"name": h["hy"], "value": h["n"]} for h in hy_rows[:18]], ensure_ascii=False)
    chart_lad = json.dumps([{"name": x["label"], "value": x["n"]} for x in reversed(lad)], ensure_ascii=False)

    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>每日涨停统计（按板块）· %(dshow)s</title>
<style>%(css)s.nz{color:#a8b0bf}
.hot{color:#c62828}
</style></head><body><div class="wrap">
<h1>📈 每日涨停统计 · 按行业板块分组</h1>
<div class="sub">交易日 <b>%(dshow)s</b> 收盘 · 全市场 A 股涨停 %(n)d 只（含主板／创业板／科创板／北交所）· 数据源：东方财富涨停板池（含行业板块、连板数、涨停统计、封板时间、封单额、炸板次数）</div>

<div class="card">
<h2><span class="bar"></span>今日概览</h2>
<div class="kpis">
<div class="kpi"><span>涨停家数</span><b>%(n)d<em>只</em></b></div>
<div class="kpi"><span>连板股（≥2板）</span><b>%(n_lian)d<em>只</em></b></div>
<div class="kpi"><span>最高连板</span><b>%(max_lbc)d<em>板</em></b></div>
<div class="kpi"><span>涉及行业板块</span><b>%(n_hy)d<em>个</em></b></div>
<div class="kpi"><span>早盘一字/秒板</span><b>%(n_one)d<em>只</em></b></div>
</div>
<div class="meta">涨停合计成交额 %(sum_amt).2f 亿元 · 最集中板块：%(top_hy)s（%(top_n)d 只）· 早盘一字/秒板口径：首封时间 ≤09:30 且全天未炸板</div>
</div>

<div class="card">
<h2><span class="bar"></span>板块涨停排行（按涨停家数）</h2>
<div class="meta">同一板块内多只涨停＝资金在该板块形成合力；最高连板反映板块内龙头高度。</div>
<div class="tblwrap"><table>
<tr><th class="l">行业板块</th><th>涨停家数</th><th>最高连板</th><th>平均涨幅</th><th>合计成交额</th><th class="l">板块龙头</th></tr>
%(rank_rows)s
</table></div></div>

<div class="card">
<h2><span class="bar"></span>板块涨停家数排行（图）</h2>
<div id="c1" class="chart"></div></div>

<div class="card">
<h2><span class="bar"></span>连板梯队</h2>
<div class="tblwrap"><table>
<tr><th class="l">梯队</th><th>家数</th><th class="l">个股（行业板块）</th></tr>
%(lad_rows)s
</table></div>
<div id="c2" class="chart" style="height:300px;margin-top:14px"></div></div>

<div class="card">
<h2><span class="bar"></span>各板块涨停个股明细</h2>
<div class="meta">按板块分组，组内按「连板数→封单额→首封时间」排序。</div>
%(blocks)s
</div>

<div class="card">
<h2><span class="bar"></span>口径说明</h2>
<div class="meta">
1. 涨停口径：东方财富涨停板池收录的当日收盘封板个股；创业板/科创板 20cm 票同池收录。
2. 行业板块：东财二级行业分类（部分名称被截断已补全），非概念题材板块。
3. 连板数＝连续涨停天数；「涨停统计」为近 N 天 M 板（含非连续涨停）。
4. 封单额＝收盘时未成交的封单金额；炸板次数＝当日封板后打开的次数。
5. <b>涨停次数</b>＝该股在过去 5 / 10 / 20 / 60 / 250 个交易日（含当日）中，收盘涨幅触及所属板块涨停幅度的天数；判定阈值按板块区分：主板 10%%、创业板/科创板 20%%、北交所 30%%、ST 股 5%%（含 0.4 个百分点容差）；标注 * 者为上市不足 250 个交易日的新股，1年口径实际为上市以来全部交易日。该口径为本地按日 K 逐日统计，与东财「涨停统计」（N天M板，指含连续涨停的区间口径）不是同一概念。<br>6. 本统计为客观盘面记录，不构成任何个股买卖建议。
</div></div>

<script src="https://cdn.jsdelivr.net/npm/echarts@5.4.3/dist/echarts.min.js"></script>
<script>
(function(){
  try{
    var c1=echarts.init(document.getElementById('c1'));
    var hy=%(chart_hy)s;
    c1.setOption({backgroundColor:'transparent',
      title:{text:'板块涨停家数（Top 18）',left:'center',textStyle:{fontSize:14,color:'#1a237e'}},
      tooltip:{trigger:'axis',triggerOn:'click',renderMode:'richText',confine:true,textStyle:{fontSize:11}},
      grid:{left:110,right:40,top:52,bottom:20,containLabel:true},
      xAxis:{type:'value',axisLabel:{color:'#555',fontSize:11},splitLine:{lineStyle:{color:'#eef1f7'}}},
      yAxis:{type:'category',data:hy.map(function(d){return d.name;}).reverse(),
             axisLabel:{color:'#374151',fontSize:11.5},axisLine:{lineStyle:{color:'#d8dee9'}}},
      series:[{type:'bar',data:hy.map(function(d){return d.value;}).reverse(),
        itemStyle:{color:'#c62828',borderRadius:[0,4,4,0]},
        label:{show:true,position:'right',fontSize:11,color:'#374151'}}]});
    var c2=echarts.init(document.getElementById('c2'));
    var ld=%(chart_lad)s;
    c2.setOption({backgroundColor:'transparent',
      title:{text:'连板梯队分布',left:'center',textStyle:{fontSize:14,color:'#1a237e'}},
      tooltip:{trigger:'axis',triggerOn:'click',renderMode:'richText',confine:true,textStyle:{fontSize:11}},
      grid:{left:44,right:24,top:52,bottom:34,containLabel:true},
      xAxis:{type:'category',data:ld.map(function(d){return d.name;}),axisLabel:{color:'#555',fontSize:11}},
      yAxis:{type:'value',axisLabel:{color:'#555',fontSize:11},splitLine:{lineStyle:{color:'#eef1f7'}}},
      series:[{type:'bar',data:ld.map(function(d){return d.value;}),
        itemStyle:{color:'#3347a8',borderRadius:[4,4,0,0]},
        label:{show:true,position:'top',fontSize:11,color:'#374151'}}]});
    window.addEventListener('resize',function(){c1.resize();c2.resize();});
  }catch(e){}
})();
</script>
</div></body></html>""" % dict(css=CSS, dshow=dshow, n=len(recs), n_lian=n_lian, max_lbc=max_lbc,
                                n_hy=n_hy, n_one=n_one, sum_amt=sum_amt,
                                top_hy=top_hy["hy"] if top_hy else "—", top_n=top_hy["n"] if top_hy else 0,
                                rank_rows=rank_rows, lad_rows=lad_rows, blocks="".join(blocks),
                                chart_hy=chart_hy, chart_lad=chart_lad)

def build_xlsx(path, recs, hy_rows, lad, date):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    HDR_FILL = PatternFill("solid", fgColor="1A237E")
    HDR_FONT = Font(color="FFFFFF", bold=True, size=11)
    THIN = Side(style="thin", color="DDE3EF")
    BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

    def head(ws, cols, row=1):
        for i, c in enumerate(cols, 1):
            cell = ws.cell(row=row, column=i, value=c)
            cell.fill = HDR_FILL; cell.font = HDR_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = BORDER
        ws.row_dimensions[row].height = 28

    def widths(ws, ws_widths):
        for i, w in enumerate(ws_widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w

    # sheet1 板块统计
    ws = wb.active
    ws.title = "板块统计"
    head(ws, ["行业板块", "涨停家数", "最高连板", "平均涨幅%", "合计成交额(亿)", "封单合计(亿)", "板块龙头"])
    for r, h in enumerate(hy_rows, 2):
        vals = [h["hy"], h["n"], ("%d板" % h["max_lbc"]) if h["max_lbc"] >= 2 else "首板",
                h["avg_chg"], h["sum_amount"], h["sum_fund"], h["lead"]]
        for c, v in enumerate(vals, 1):
            cell = ws.cell(row=r, column=c, value=v)
            cell.border = BORDER
            if c > 1 and c <= 6:
                cell.alignment = Alignment(horizontal="center")
    widths(ws, [16, 10, 10, 12, 15, 14, 20])
    ws.freeze_panes = "A2"

    # sheet2 涨停明细
    ws2 = wb.create_sheet("涨停明细")
    head(ws2, ["行业板块", "名称", "代码", "市场", "所属板", "收盘", "涨幅%", "连板", "涨停统计",
               "涨停5日", "涨停10日", "涨停20日", "涨停60日", "涨停1年",
               "首封时间", "最后封板", "封单额(亿)", "成交额(亿)", "换手%", "炸板次数", "流通市值(亿)"])
    for r, x in enumerate(recs, 2):
        vals = [x["hy"], x["name"], x["code"], x["mk"], x["board"], x["price"], x["chg"], x["lbc"],
                x["zt_stat"], x.get("zt5"), x.get("zt10"), x.get("zt20"), x.get("zt60"), x.get("zt250"),
                x["fbt"], x["lbt"], x["fund_yi"], x["amount_yi"], x["hs"], x["zbc"],
                x["ltsz_yi"]]
        for c, v in enumerate(vals, 1):
            cell = ws2.cell(row=r, column=c, value=v)
            cell.border = BORDER
            if c not in (2, 3):
                cell.alignment = Alignment(horizontal="center")
    widths(ws2, [14, 12, 10, 7, 9, 9, 9, 7, 11, 8, 8, 9, 9, 9, 11, 11, 12, 12, 9, 10, 13])
    ws2.freeze_panes = "A2"

    # sheet3 连板梯队
    ws3 = wb.create_sheet("连板梯队")
    head(ws3, ["梯队", "家数", "个股"])
    for r, x in enumerate(lad, 2):
        ws3.cell(row=r, column=1, value=x["label"]).border = BORDER
        ws3.cell(row=r, column=2, value=x["n"]).border = BORDER
        c = ws3.cell(row=r, column=3,
                     value="、".join("%s(%s)" % (y["name"], y["hy"]) for y in x["names"]))
        c.border = BORDER
        c.alignment = Alignment(wrap_text=True, vertical="center")
        ws3.row_dimensions[r].height = max(18, 16 * (1 + len(x["names"]) // 6))
    widths(ws3, [10, 10, 90])

    # sheet4 概览
    ws4 = wb.create_sheet("概览", 0)
    head(ws4, ["指标", "数值", "说明"])
    n_lian = sum(1 for r in recs if r["lbc"] >= 2)
    n_one = sum(1 for r in recs if r["fbt_raw"] <= 93000 and r["zbc"] == 0)
    info = [
        ("交易日", "%s-%s-%s" % (date[0:4], date[4:6], date[6:8]), "最近收盘交易日"),
        ("涨停家数", len(recs), "全市场A股收盘封板数"),
        ("连板股(≥2板)", n_lian, "连续涨停天数≥2"),
        ("最高连板", max((r["lbc"] for r in recs), default=0), "当日最高连板高度"),
        ("涉及行业板块", len(hy_rows), "东财二级行业"),
        ("早盘一字/秒板", n_one, "首封≤09:30且未炸板"),
        ("涨停合计成交额(亿)", round(sum(r["amount_yi"] for r in recs), 2), "—"),
        ("数据源", "东方财富涨停板池", "push2ex getTopicZTPool"),
    ]
    for r, (a, b, c) in enumerate(info, 2):
        ws4.cell(row=r, column=1, value=a).border = BORDER
        ws4.cell(row=r, column=2, value=b).border = BORDER
        ws4.cell(row=r, column=3, value=c).border = BORDER
    widths(ws4, [22, 20, 34])
    wb.save(path)


def fallback_sina_zt_pool(date_ymd):
    """当东财 push2ex 在海外云节点受限时，自动基于新浪全市场行情 + 日K + 申万行业缓存合成涨停池。"""
    from decimal import Decimal, ROUND_HALF_UP
    import platform_pullback_screen as _P
    import build_sw_industry as _BSW
    d_dash = "%s-%s-%s" % (date_ymd[:4], date_ymd[4:6], date_ymd[6:8])
    print("[fallback] 东财涨停池接口未返回，自动切换新浪行情+日K合成涨停池 (%s)..." % d_dash, file=sys.stderr)
    all_hq = _P.get_all_pool()
    cands = []
    for sym, it in all_hq.items():
        chg = float(it.get("changepercent") or 0)
        if chg < 4.7:
            continue
        cands.append((sym, it))
    sw = _BSW.load_cache()
    out_pool = []

    def _chk(args):
        sym, it = args
        code = sym[2:]
        name = it.get("name", code)
        bd = board_of(code)
        ratio = limit_ratio(bd, name)
        arr = kline_sina(sym, 40)
        if not arr or len(arr) < 2:
            return None
        days = [x["day"][:10] for x in arr]
        idx = days.index(d_dash) if d_dash in days else (len(days) - 1)
        if idx < 1:
            return None
        c1, c0 = float(arr[idx]["close"]), float(arr[idx - 1]["close"])
        if c0 <= 0:
            return None
        lp = float(Decimal(str(c0 * (1 + ratio))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        if c1 < lp - 1e-6:
            return None
        lbc = 1
        k = idx - 1
        while k >= 1:
            p0, p1 = float(arr[k - 1]["close"]), float(arr[k]["close"])
            lp_k = float(Decimal(str(p0 * (1 + ratio))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if p0 > 0 else 9e9
            if p0 > 0 and p1 >= lp_k - 1e-6:
                lbc += 1
                k -= 1
            else:
                break
        return {
            "c": code, "n": name, "m": 1 if sym.startswith("sh") else 0,
            "p": int(round(c1 * 1000)), "zdp": round((c1 / c0 - 1) * 100, 2),
            "hybk": sw.get(sym) or bd, "lbc": lbc, "zbc": 0,
            "fbt": 143000, "lbt": 143000, "fund": 0,
            "amount": float(it.get("amount") or (c1 * float(arr[idx].get("volume") or 0))),
            "hs": float(it.get("turnoverratio") or 0),
            "ltsz": float(it.get("nmc") or it.get("mktcap") or 0) * 1e4,
            "tshare": float(it.get("mktcap") or 0) * 1e4,
            "zttj": {"days": lbc, "ct": lbc},
        }

    with ThreadPoolExecutor(max_workers=10) as ex:
        for r in ex.map(_chk, cands):
            if r:
                out_pool.append(r)
    if out_pool:
        need_sw = [sina_sym(x["c"], board_of(x["c"])) for x in out_pool]
        try:
            sw2 = _BSW.ensure_industry(need_sw, max_workers=6, verbose=False)
            for x in out_pool:
                s = sina_sym(x["c"], board_of(x["c"]))
                if sw2.get(s):
                    x["hybk"] = sw2[s]
        except Exception:
            pass
    return out_pool, len(out_pool)

def main():
    want = sys.argv[1] if len(sys.argv) > 1 else None
    date = trade_date(want)
    print("目标交易日: %s" % date, file=sys.stderr)
    pool, total = fetch_pool(date)
    if not pool:
        pool, total = fallback_sina_zt_pool(date)
    if not pool:
        print("❌ 未获取到涨停数据（接口返回空，可能非交易日或数据未更新）", file=sys.stderr)
        sys.exit(1)
    recs = clean(pool)
    enrich_limit_counts(recs)
    hy_rows = group_by_hy(recs)
    lad = ladder(recs)
    mmdd = date[4:8]
    json.dump({"date": date, "total": total, "hits": recs,
               "by_hy": [{k: v for k, v in h.items() if k != "items"} for h in hy_rows],
               "ladder": [{"label": x["label"], "n": x["n"],
                           "names": [y["name"] for y in x["names"]]} for x in lad]},
              open("daily_limitup_%s.json" % mmdd, "w"), ensure_ascii=False, indent=1)
    html = build_html(date, recs, total, hy_rows, lad)
    open("涨停统计_%s.html" % mmdd, "w", encoding="utf-8").write(html)
    build_xlsx("涨停统计_%s.xlsx" % mmdd, recs, hy_rows, lad, date)
    import csv
    with open("涨停统计_%s.csv" % mmdd, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["行业板块", "名称", "代码", "市场", "所属板", "收盘", "涨幅%", "连板", "涨停统计",
                    "涨停5日", "涨停10日", "涨停20日", "涨停60日", "涨停1年",
                    "首封时间", "最后封板", "封单额亿", "成交额亿", "换手%", "炸板", "流通市值亿"])
        for x in recs:
            w.writerow([x["hy"], x["name"], x["code"], x["mk"], x["board"], x["price"], x["chg"],
                        x["lbc"], x["zt_stat"], x.get("zt5"), x.get("zt10"),
                        x.get("zt20"), x.get("zt60"), x.get("zt250"),
                        x["fbt"], x["lbt"], x["fund_yi"], x["amount_yi"],
                        x["hs"], x["zbc"], x["ltsz_yi"]])
    print("=== RESULT ===")
    print(json.dumps({"date": date, "n": len(recs), "total": total, "n_hy": len(hy_rows),
                      "max_lbc": max((r["lbc"] for r in recs), default=0),
                      "top_hy": [[h["hy"], h["n"]] for h in hy_rows[:6]],
                      "ladder": [[x["label"], x["n"]] for x in lad]}, ensure_ascii=False))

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
