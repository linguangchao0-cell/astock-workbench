# -*- coding: utf-8 -*-
"""新闻联播 → 产业链 → A股标的 每晚梳理（21:00 前交付）
数据源:
  1) 央视网《新闻联播》栏目页 https://tv.cctv.com/lm/xwlb/ 取最新一期完整版页
  2) 完整版页正文「本期节目主要内容」= 当日全部新闻要点
  3) 东方财富行情接口取全A行业标签(f100)/市值/涨跌，按主题映射出产业链标的
口径: 新闻只作产业催化线索，不等于业绩兑现；不构成买卖建议
用法: python3 news_chain.py [YYYYMMDD]
"""
import json
import re
import socket
import sys
import time
import urllib.request
import collections

# 本机 IPv6 不可用、IPv4 正常，但系统默认优先解析到 IPv6 会导致 urllib 连接失败；
# 这里强制地址解析只返回 IPv4，保证央视网/东财等所有请求走可用通道（不改变业务口径）。
_orig_getaddrinfo = socket.getaddrinfo
socket.getaddrinfo = lambda host, port, family=0, type=0, proto=0, flags=0: \
    _orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
           "Referer": "https://tv.cctv.com/lm/xwlb/"}


def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


# ---------- 主题 → 东财行业（行业名已核对为东财真实名，比对时去掉 Ⅱ/Ⅲ 后缀） ----------
THEMES = [
    ("粮食安全·种植", ["秋粮", "粮食", "夏粮", "小麦", "玉米", "水稻", "种植", "耕地", "种业", "丰收", "高标准农田", "乡村振兴", "农业", "农产品",
                  "秋冬种", "冬种", "田管", "田间管理", "春播", "畜牧", "畜牧业", "生猪", "牛羊", "饲料"],
     ["种植业", "农产品加工", "农化制品", "农业综合", "林业", "农牧饲渔", "养殖业"]),
    ("消费·进口·外贸", ["进博会", "消费", "外贸", "进出口", "免税", "跨境电商", "以旧换新", "首发经济", "服务消费", "进口农产品", "农产品进口"],
     ["一般零售", "贸易", "休闲食品", "食品加工", "互联网电商", "专业连锁", "旅游零售", "饮料乳品", "调味发酵品"]),
    ("电力·供暖·能源保供", ["降温", "寒潮", "雨雪", "供暖", "用电", "迎峰度冬", "电力", "能源保供", "电网", "发电"],
     ["电力", "燃气", "煤炭开采", "焦炭"]),
    ("油气·油运", ["原油", "石油", "油轮", "霍尔木兹", "油气", "能源安全", "天然气", "油价", "液化天然气"],
     ["油气开采", "炼化及贸易", "油服工程", "航运港口"]),
    ("基建·交通", ["高铁", "铁路", "大桥", "合龙", "通车", "开工", "基建", "高速公路", "水利", "重大工程",
                "现代化基础设施", "基础设施体系", "口岸", "轨道交通", "开通运营", "水库", "大坝",
                "隧道", "盾构"],
     ["基础建设", "铁路公路", "水泥", "普钢", "专业工程", "房屋建设", "工程咨询服务", "轨交设备", "工程机械"]),
    ("船舶·海洋经济", ["船舶", "海洋", "海岛", "造船", "科考", "南极", "港口", "航海", "邮轮"],
     ["航海装备", "航运港口"]),
    ("半导体·算力·AI", ["芯片", "半导体", "算力", "人工智能", "大模型", "集成电路", "数据中心", "智能经济", "具身智能",
                  "数据空间", "数据要素", "可信数据"],
     ["半导体", "IT服务", "通信设备", "电子化学品", "元件", "计算机设备", "软件开发", "消费电子"]),
    ("光伏·风电·储能", ["光伏", "风电", "新能源", "储能", "绿电", "沙戈荒", "新型电力系统", "氢能"],
     ["光伏设备", "风电设备", "电池", "电网设备", "其他电源设备", "能源金属"]),
    ("医药·医保", ["医保", "医药", "医疗", "疫苗", "药品", "集采", "创新药", "中医药", "基层医疗",
                  "老龄化", "老龄", "养老"],
     ["化学制药", "中药", "医疗器械", "生物制品", "医药商业", "医疗服务"]),
    ("国防·航空·航天", ["国防", "军队", "军事", "导弹", "航天", "卫星", "强军", "练兵备战", "武器装备",
                  "神舟", "载人航天", "载人飞行", "运载火箭"],
     ["航空装备", "军工电子", "航天装备", "地面兵装"]),
    ("地产·城市更新", ["房地产", "住房", "城市更新", "城中村", "保障房", "楼市", "好房子", "老旧小区"],
     ["房地产开发", "房地产服务", "装修建材", "家居用品"]),
    ("金融·资本市场", ["金融", "资本市场", "银行", "保险", "证券", "货币政策", "信贷", "普惠金融", "中长期资金",
                  "主权债券", "债券", "国债", "期货市场", "期货"],
     ["银行", "证券", "保险", "多元金融"]),
    ("汽车·智能网联", ["汽车", "新能源车", "智能网联", "自动驾驶", "整车", "充电桩"],
     ["乘用车", "商用车", "汽车零部件", "汽车服务", "摩托车及其他"]),
    ("文旅·影视", ["旅游", "文旅", "景区", "电影", "演出", "假日", "冰雪", "研学"],
     ["旅游及景区", "影视院线", "酒店餐饮", "数字媒体", "教育", "电视广播"]),
    ("环保·生态·双碳", ["生态", "环保", "绿色发展", "污染", "碳达峰", "碳中和", "绿色低碳", "减排", "长江", "黄河",
                  "污染防治", "可持续发展", "水域面积", "水源涵养", "地下水超采"],
     ["环境治理", "环保设备"]),
    ("科技自立·专精特新", ["科技创新", "专精特新", "科技自立", "攻关", "重大专项", "研发投入", "新质生产力", "未来产业",
                  "智能工厂", "专利", "领航级", "智能制造", "大科学装置", "加速器", "重离子", "大科学工程"],
     ["半导体", "专用设备", "通用设备", "软件开发", "自动化设备"]),
    ("家电·家居", ["家电", "家居", "消费补贴", "设备更新", "智能家居"],
     ["白色家电", "家电零部件", "小家电", "黑色家电", "厨卫电器", "家居用品", "其他家电"]),
    ("纺织·轻工出口", ["纺织", "服装", "轻工", "外贸订单"],
     ["纺织制造", "服装家纺", "包装印刷", "造纸", "文娱用品"]),
    ("有色金属·关键矿产", ["有色金属", "稀土", "锂矿", "铜", "铝", "关键矿产", "新材料"],
     ["工业金属", "贵金属", "小金属", "能源金属", "金属新材料", "冶钢原料", "特钢"]),
    ("通信·数字基础设施", ["5G", "6G", "通信", "光缆", "卫星互联网", "数字基础设施", "东数西算"],
     ["通信设备", "通信服务", "IT服务", "元件"]),
]

EXCLUDE_NAME = ("ST", "退")

# 新浪行业节点分类滞后、已与公司实际主业不符的标的（仅在新浪口径下剔除）
STALE_NODE_EXCLUDE = {
    "002608",  # 江苏国信：原舜天船舶重组而来，现主业为电力/信托，仍被挂在船舶制造节点
}

# 体育赛事屏蔽：奖牌数里的「金/银/铜」不算有色金属主题（如「3金5银7铜收官」）
SPORT_HINT = ("世界杯", "世锦赛", "奥运会", "冬奥会", "亚运会", "锦标赛", "联赛", "公开赛",
              "夺冠", "四连冠", "卫冕", "奖牌", "金牌", "银牌", "铜牌", "收官", "国乒", "游泳")

INTL_HINT = ("国际联播快讯", "伊朗", "美军", "美国", "俄罗斯", "俄外交部", "以色列", "加沙",
             "西班牙", "乌克兰", "欧盟", "日本", "韩国", "朝鲜", "巴勒斯坦", "黎巴嫩",
             "叙利亚", "格鲁吉亚", "阿曼湾", "霍尔木兹",
             "俄美", "以媒", "内塔尼亚胡", "集安组织", "亚美尼亚", "换俘", "北约",
             "俄称", "乌称", "俄方", "乌方", "在乌", "欧洲代表", "外国军队",
             "也门", "胡塞", "沙特", "空袭", "利比亚")


def hy_base(hy):
    return (hy or "").replace("Ⅱ", "").replace("Ⅲ", "").strip()


def hy_match(hy, targets):
    b = hy_base(hy)
    return any(b == t for t in targets)


def _expand_brief(url):
    """从「联播快讯」详情页 content_area 的 p 标签提取子条目（标题段）。
    标题段为短的名词性短语；正文段以记者/今天/机构名等开头或较长，剔除。"""
    import html as _html
    d = http_get(url)
    i = d.find('class="content_area"')
    tail = d[i:i + 8000]
    body_pat = re.compile(r"^(记者|今天|世界|也门胡塞武装控制|沙特主导|伊朗外长)")
    out = []
    for raw in re.findall(r"<p[^>]*>([\s\S]*?)</p>", tail):
        p = _html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", raw)
                                  .replace("&nbsp;", " "))).strip()
        if p in ("央视网消息（新闻联播）：", "查看更多评论"):
            continue
        if body_pat.match(p) or len(p) > 40:
            continue
        out.append(p)
    return out


def fetch_news(want=None):
    """返回 (日期, 新闻条目列表, 状态)。
    央视网现行结构：栏目页每条新闻独立成页，标题在 a 的 alt/title 属性，无整期汇总页；
    「联播快讯」进入详情页，从 content_area 展开为子条目。"""
    page = http_get("https://tv.cctv.com/lm/xwlb/")
    pat = re.compile(
        r'<a href="https://tv\.cctv\.com/(\d{4})/(\d{2})/(\d{2})/'
        r'(VIDE[a-zA-Z0-9]+)\.shtml"[^>]*?alt="([^"]+)"')
    entries = {}
    for y, m, dd, vid, title in pat.findall(page):
        if vid not in entries:
            entries[vid] = (y + m + dd, title)
    if not entries:
        return None, [], "栏目页未解析到新闻链接"

    target = want if want else next(iter(entries.values()))[0]
    items = []
    for vid, (ds, title) in entries.items():
        if ds != target:
            continue
        t = title.replace("[视频]", "").strip()
        if "联播快讯" in t:
            url = "https://tv.cctv.com/%s/%s/%s/%s.shtml" % (
                target[:4], target[4:6], target[6:8], vid)
            # 国际联播快讯子条目强制标记为国际，不参与国内产业映射
            force_intl = t.startswith("国际")
            for sub in _expand_brief(url):
                items.append((sub, force_intl))
        else:
            items.append((t, False))
    return target, items, ("ok" if items else "正文摘要未提取到")


def fetch_stocks():
    """全A(沪深, 不含北交所) 代码/名称/行业/涨跌/市值/成交额"""
    out = []
    fail = 0
    fails = []
    consec_fail = 0
    for pn in range(1, 62):
        url = ("https://push2.eastmoney.com/api/qt/clist/get?pn=%d&pz=100&po=1&np=1&fltt=2&invt=2"
               "&fid=f3&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
               "&fields=f12,f14,f100,f3,f20,f6" % pn)
        d = None
        for _ in range(3):
            try:
                d = json.loads(http_get(url, 15))
                break
            except Exception:
                time.sleep(0.55)
        if d is None:
            fail += 1
            fails.append(pn)
            consec_fail += 1
            if consec_fail >= 5:  # 熔断：连续失败判定限流，快速返回触发上层回退
                print("[stocks] 连续 %d 页失败，判定限流，提前中止" % consec_fail, file=sys.stderr)
            if consec_fail >= 5:
                return []
            continue
        consec_fail = 0
        diff = ((d.get("data") or {}).get("diff") or [])
        if not diff:
            break
        out.extend(diff)
        time.sleep(0.1)
    if not out:
        return []
    # 失败页补抓一轮
    for pn in fails:
        url = ("https://push2.eastmoney.com/api/qt/clist/get?pn=%d&pz=100&po=1&np=1&fltt=2&invt=2"
               "&fid=f3&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
               "&fields=f12,f14,f100,f3,f20,f6" % pn)
        for _ in range(3):
            try:
                d = json.loads(http_get(url, 15))
                diff = ((d.get("data") or {}).get("diff") or [])
                if diff:
                    out.extend(diff)
                break
            except Exception:
                time.sleep(0.8)
    print("[stocks] 全A %d 只（首轮失败页 %d，已补抓）" % (len(out), fail), file=sys.stderr)
    return out


def board_of(code):
    if code.startswith("688"):
        return "科创"
    if code.startswith(("300", "301", "302")):
        return "创业"
    if code.startswith(("8", "4")) and len(code) == 6:
        return "北交"
    return "主板"


def main():
    want = sys.argv[1] if len(sys.argv) > 1 else None
    ds, items, status = fetch_news(want)
    print("[news] 日期=%s 条目=%d 状态=%s" % (ds, len(items), status), file=sys.stderr)
    if not items:
        print("❌ 未取到新闻联播内容", file=sys.stderr)
        sys.exit(1)

    # 先试东财；若被限流（返回过少）则回退新浪行业口径
    data_source = "东财"
    stocks = fetch_stocks()
    sina_stocks = None
    if len(stocks) < 1000:
        print("[fallback] 东财返回 %d 只、疑似限流，改用新浪行业口径" % len(stocks), file=sys.stderr)
        import sina_industry_data as sid
        sina_stocks = sid.fetch_sina_stocks()
        data_source = "新浪行业(东财clist限流)"
        print("[fallback] 新浪行业股票 %d 只" % len(sina_stocks), file=sys.stderr)

    news_rows = []
    theme_hits = collections.defaultdict(list)
    for idx, (it, force_intl) in enumerate(items, 1):
        hit = []
        intl = force_intl or any(k in it for k in INTL_HINT)
        if not intl:
            # 屏蔽新闻奖项专有名词，避免“长江韬奋奖”里的“长江”误触发环保·生态主题
            scan_text = it.replace("长江韬奋", "韬奋")
            # 隧道类新闻里的“长江”是地理名称（如崇太长江隧道），不能当作“长江大保护”
            scan_text = scan_text.replace("长江隧道", "隧道").replace("穿江隧道", "隧道")
            # 体育赛事条目清空扫描文本，避免奖牌金属名词误触发产业主题
            if any(_s in scan_text for _s in SPORT_HINT):
                scan_text = ""
            for name, kws, hys in THEMES:
                if any(k in scan_text for k in kws):
                    hit.append(name)
                    theme_hits[name].append(idx)
        news_rows.append({"no": idx, "text": it, "themes": hit, "intl": intl})

    tpl = []
    for name, kws, hys in THEMES:
        if name not in theme_hits:
            continue
        pool = []
        if sina_stocks is not None:
            # 新浪口径：按主题对应的新浪行业节点匹配
            node_names = {sid.SINA_NODES[c] for c in sid.THEME_SINA.get(name, [])}
            for sym, x in sina_stocks.items():
                nm = str(x.get("name") or "")
                if any(e in nm.upper() for e in EXCLUDE_NAME):
                    continue
                code = str(x.get("code") or "")
                if board_of(code) == "北交":
                    continue
                # 停牌/无成交记录（成交额为 0）剔除：市值多为历史残留，不代表当日标的
                if not x.get("amount_yi") or x.get("amount_yi") <= 0:
                    continue
                # 新浪行业节点分类滞后导致的已知错分标的剔除
                if code in STALE_NODE_EXCLUDE:
                    continue
                if x.get("node") in node_names:
                    pool.append({"code": code, "name": nm, "hy": x.get("node"),
                                 "board": board_of(code), "chg": x.get("chg"),
                                 "mktcap_yi": x.get("mktcap_yi"),
                                 "amt_yi": x.get("amount_yi")})
        else:
            for x in stocks:
                code = str(x.get("f12") or "")
                nm = str(x.get("f14") or "")
                hy = str(x.get("f100") or "")
                if not code or not hy:
                    continue
                if any(e in nm.upper() for e in EXCLUDE_NAME):
                    continue
                if board_of(code) == "北交":
                    continue
                if hy_match(hy, hys):
                    pool.append({"code": code, "name": nm, "hy": hy_base(hy), "board": board_of(code),
                                 "chg": x.get("f3"),
                                 "mktcap_yi": round((x.get("f20") or 0) / 1e8, 1),
                                 "amt_yi": round((x.get("f6") or 0) / 1e8, 2)})
        pool.sort(key=lambda s: -(s["mktcap_yi"] or 0))
        if not pool:
            continue
        elastic_3080 = [s for s in pool if s.get("board") == "主板" and s.get("mktcap_yi") and 30.0 <= s["mktcap_yi"] <= 80.0][:15]
        mb_codes = [s["code"] for s in pool if s.get("board") == "主板"][:180]
        tpl.append({"theme": name, "news_no": theme_hits[name],
                    "industries": sorted({s["hy"] for s in pool})[:6],
                    "n": len(pool), "top": pool[:5],
                    "elastic_3080": elastic_3080,
                    "mainboard_codes": mb_codes})

    out = {"date": ds, "status": status, "data_source": data_source,
           "news": news_rows, "themes": tpl,
           "n_news": len(items), "n_theme": len(tpl),
           "n_stocks": len(sina_stocks) if sina_stocks is not None else len(stocks)}
    mmdd = (ds or "")[4:8]
    json.dump(out, open("news_chain_%s.json" % mmdd, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    open("新闻联播产业链_%s.html" % mmdd, "w", encoding="utf-8").write(build_html(out, ds, mmdd))

    print("=== RESULT ===")
    print(json.dumps({"date": ds, "n_news": len(items), "n_theme": len(tpl),
                      "themes": [[t["theme"], t["n"], t["top"][0]["name"] if t["top"] else ""] for t in tpl]},
                     ensure_ascii=False))


def build_html(out, ds, mmdd):
    dshow = "%s-%s-%s" % (ds[0:4], ds[4:6], ds[6:8]) if ds else "—"

    # 政策/会议类识别词：命中的无主题国内条目归为政策会议类，其余归为非产业类快讯
    POLICY_HINT = ("大会", "会议", "讲话", "宣讲", "主持", "出席", "仪式", "周年",
                   "全会", "峰会", "学习", "党建", "座谈", "会见", "批示", "指示")

    news_html = []
    n_policy = n_other = n_intl = 0
    for r in out["news"]:
        chips = "".join("<span class='chip'>%s</span>" % t for t in r.get("themes") or [])
        if r.get("intl"):
            tag = "<span class='chip gray'>国际新闻 · 不参与国内产业映射</span>"
            n_intl += 1
        elif chips:
            tag = chips
        elif any(k in r["text"] for k in POLICY_HINT):
            tag = "<span class='chip gray'>政策/会议类 · 无直接产业映射</span>"
            n_policy += 1
        else:
            tag = "<span class='chip gray'>非产业类快讯 · 无直接产业映射</span>"
            n_other += 1
        news_html.append("<li><span class='no'>%d</span><span class='tx'>%s</span>%s</li>"
                         % (r["no"], r["text"], tag))

    excl = ("本次共 %d 条：参与产业映射 %d 条；排除 %d 条——政策/会议类 %d 条、"
            "国际新闻 %d 条、非产业类快讯 %d 条，排除项均不产生主题与标的。"
            % (out["n_news"], out["n_news"] - n_policy - n_other - n_intl,
               n_policy + n_other + n_intl, n_policy, n_intl, n_other))

    blocks = []
    for t in out["themes"]:
        rows = []
        for s in t["top"]:
            chg = s["chg"]
            cls = "up" if isinstance(chg, (int, float)) and chg > 0 else (
                "down" if isinstance(chg, (int, float)) and chg < 0 else "")
            chgt = "%+.2f%%" % chg if isinstance(chg, (int, float)) else "—"
            rows.append("<tr><td class='l nm'>%s</td><td class='l'>%s</td><td>%s</td>"
                        "<td class='l hyc'>%s</td><td class='%s'>%s</td><td>%.1f</td><td>%.2f</td></tr>"
                        % (s["name"], s["code"], s["board"], s["hy"], cls, chgt,
                           s["mktcap_yi"], s["amt_yi"]))
        blocks.append("""<div class="tblock">
<div class="thead"><span class="tname">%s</span><span class="tmeta">命中新闻 %s · 相关个股 %d 只 · 板块：%s</span></div>
<div class="tblwrap"><table>
<tr><th class="l">名称</th><th class="l">代码</th><th>所属板</th><th class="l">细分行业</th><th>当日涨跌</th><th>总市值(亿)</th><th>成交额(亿)</th></tr>
%s</table></div></div>""" % (t["theme"], "、".join(str(x) for x in t["news_no"]),
                             t["n"], "、".join(t["industries"]), "".join(rows)))

    try:
        import regime_env as RE
        _st = RE.build(dshow if dshow != '—' else None)['state'] or '未知'
        envnote = ('本页不做形态分组 T+N 回测，故<b>不设环境胜率列</b>；当前大盘状态 <b>%s</b>。'
                   '新闻催化的传导通常在数周至数月，与短线胜率不是同一口径，多/空环境下题材兑现节奏差别很大。'
                   % _st)
    except Exception:
        envnote = '本页不做形态分组 T+N 回测，故不设环境胜率列。'
    return (TPL.replace("{{DATE}}", dshow)
               .replace("{{MMDD}}", mmdd or "")
               .replace("{{N_NEWS}}", str(out["n_news"]))
               .replace("{{N_THEME}}", str(out["n_theme"]))
               .replace("{{N_STOCK}}", str(out.get("n_stocks", 0)))
               .replace("{{STATUS}}", out["status"])
               .replace("{{DATASOURCE}}", out.get("data_source", "东财"))
               .replace("{{ENVNOTE}}", envnote)
               .replace("{{EXCL}}", excl)
               .replace("{{NEWS}}", "".join(news_html))
               .replace("{{BLOCKS}}", "".join(blocks) if blocks else
                        "<div class='empty'>本期新闻未识别到明确的产业链映射</div>"))


TPL = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>新闻联播产业链梳理 · {{DATE}}</title>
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
ul.news{list-style:none;margin:0;padding:0}
ul.news li{display:flex;align-items:flex-start;gap:9px;padding:9px 2px;border-bottom:1px dashed #eaeef6;font-size:13px;line-height:1.7}
ul.news li:last-child{border-bottom:0}
.no{flex:0 0 22px;height:22px;line-height:22px;text-align:center;border-radius:6px;background:#eef2ff;color:#3347a8;font-size:11.5px;font-weight:700}
.tx{flex:1;min-width:0}
.chip{display:inline-block;margin-left:8px;padding:1px 7px;border-radius:5px;background:#e8f3ea;color:#0a7d42;font-size:11px;font-weight:600;white-space:nowrap}
.chip.gray{background:#f0f2f6;color:#8a94a6;font-weight:500}
.tblock{margin:16px 0 4px;border:1px solid #e3e8f2;border-radius:10px;overflow:hidden}
.thead{background:linear-gradient(180deg,#f4f7ff,#eef2fd);padding:10px 13px;display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.tname{font-size:13.5px;font-weight:800;color:#1a237e}
.tmeta{font-size:11.5px;color:#6b7280}
.tblwrap{overflow:auto}
table{border-collapse:collapse;width:100%;font-size:12.5px}
th{background:linear-gradient(180deg,#3347a8,#1a237e);color:#fff;padding:8px 9px;font-weight:600;white-space:nowrap}
td{padding:6px 9px;border-bottom:1px solid #eef0f4;white-space:nowrap;font-variant-numeric:tabular-nums;text-align:center}
td.l,th.l{text-align:left}
tr:nth-child(even){background:#f8faff}
.up{color:#d4351c;font-weight:600}
.down{color:#0a7d42;font-weight:600}
.nm{font-weight:700}
.hyc{color:#6b7280}
.note{background:#fff8e6;border-left:4px solid #d99b2b;border-radius:8px;padding:11px 13px;font-size:12.5px;line-height:1.85;color:#5c4a1e;margin:10px 0}
.empty{padding:18px;color:#6b7280;font-size:13px}
</style></head><body><div class="wrap">
<h1>新闻联播 · 产业链映射 · {{DATE}}</h1>
<div class="sub">数据源：央视网《新闻联播》栏目页当日全部新闻条目（含联播快讯展开）＋ 行业/标的来源：{{DATASOURCE}}（覆盖 {{N_STOCK}} 只）｜抓取状态：{{STATUS}}</div>

<div class="card"><h2><span class="bar"></span>今日概览</h2>
<div class="kpis">
<div class="kpi"><span>新闻条目</span><b>{{N_NEWS}}<em>条</em></b></div>
<div class="kpi"><span>识别出产业主题</span><b>{{N_THEME}}<em>个</em></b></div>
<div class="kpi"><span>板块候选口径</span><b>市值<em>前5</em></b></div>
<div class="kpi"><span>交付时点</span><b>21:00<em>前</em></b></div>
</div>
<div class="note">只看标题级要点做产业映射；<b>新闻是催化线索，不是业绩兑现</b>。同一条新闻往往对应多个板块，板块映射越直接，关联度越高。</div></div>

<div class="card"><h2><span class="bar"></span>今日新闻联播要点</h2>
<div class="note" style="background:#f6f8fc;border-left-color:#3347a8;color:#3b4459">{{EXCL}}</div>
<ul class="news">{{NEWS}}</ul></div>

<div class="card"><h2><span class="bar"></span>产业链映射与相关标的</h2>
{{BLOCKS}}
<div class="note" style="background:#f6f8fc;border-left-color:#3347a8;color:#3b4459">
<b>口径：</b><br>
1. 标的是按「新闻主题 → 行业标签」筛出的行业成分股（本次行业口径：{{DATASOURCE}}），按<b>总市值降序取前 5</b>，代表板块内主要标的，不代表最优选择。<br>
2. 已剔除 ST／退市、北交所、当日无成交（停牌）记录；创业板、科创板保留并标注所属板。行业分类为粗分类口径，个别标的可能跨主题。<br>
3. 新闻联播以政策方向、行业动态为主，<b>落到个股业绩通常还有较长传导链条</b>；建议结合财报、订单与股价位置自行判断。<br>
4. 本页仅为公开信息整理与行业映射，<b>不构成任何个股买卖建议</b>。<br>
5. {{ENVNOTE}}
</div></div>
</div></body></html>"""

if __name__ == "__main__":
    main()
