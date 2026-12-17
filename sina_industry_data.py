# -*- coding: utf-8 -*-
"""新浪行业数据源：东财 clist 限流时的替代。
遍历新浪 48 个行业节点（Market_Center.getHQNodeData），拉全部成分股，
返回 {symbol: {name, code, node(新浪行业节点), mktcap_yi, amount_yi, chg, turn}}。
口径与东财二级行业不同，使用时须在交付中显式标注。
"""
import json, time, urllib.request

HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"}

# 新浪行业节点代码 → 行业名
SINA_NODES = {
    "new_blhy": "玻璃行业", "new_cmyl": "传媒娱乐", "new_cbzz": "船舶制造",
    "new_dlhy": "电力行业", "new_dqhy": "电器行业", "new_dzqj": "电子器件",
    "new_dzxx": "电子信息", "new_fdsb": "发电设备", "new_fzjx": "纺织机械",
    "new_fzhy": "纺织行业", "new_fjzz": "飞机制造", "new_fzxl": "服装鞋类",
    "new_gthy": "钢铁行业", "new_glql": "公路桥梁", "new_gsgq": "供水供气",
    "new_hghy": "化工行业", "new_hqhy": "化纤行业", "new_hbhy": "环保行业",
    "new_jxhy": "机械行业", "new_jdhy": "家电行业", "new_jjhy": "家具行业",
    "new_jzjc": "建筑建材", "new_jtys": "交通运输", "new_jdly": "酒店旅游",
    "new_kfq": "开发区", "new_mthy": "煤炭行业", "new_mtc": "摩托车",
    "new_ljhy": "酿酒行业", "new_nlmy": "农林牧渔", "new_nyhf": "农药化肥",
    "new_qczz": "汽车制造", "new_sybh": "商业百货", "new_sphy": "食品行业",
    "new_snhy": "水泥行业", "new_slzp": "塑料制品", "new_tchy": "陶瓷行业",
    "new_wzwm": "物资外贸", "new_ylqx": "医疗器械", "new_yqyb": "仪器仪表",
    "new_ysbz": "印刷包装", "new_zzhy": "造纸行业", "new_syhy": "石油行业",
    "new_zhhy": "综合行业", "new_jrhy": "金融行业", "new_fdc": "房地产",
    "new_qtxy": "其它行业", "new_swzz": "生物制药",
}

# 主题名 → 新浪行业节点（与 news_chain THEMES 顺序对应）
THEME_SINA = {
    "粮食安全·种植": ["new_nlmy", "new_nyhf"],
    "消费·进口·外贸": ["new_sybh", "new_wzwm", "new_sphy", "new_ljhy"],
    "电力·供暖·能源保供": ["new_dlhy", "new_gsgq", "new_mthy"],
    "油气·油运": ["new_syhy", "new_jtys"],
    "基建·交通": ["new_jzjc", "new_glql", "new_snhy"],
    "船舶·海洋经济": ["new_cbzz"],
    "半导体·算力·AI": ["new_dzqj", "new_dzxx", "new_yqyb"],
    "光伏·风电·储能": ["new_fdsb", "new_dqhy"],
    "医药·医保": ["new_ylqx", "new_swzz"],
    "国防·航空·航天": ["new_fjzz"],
    "地产·城市更新": ["new_fdc", "new_kfq", "new_jjhy"],
    "金融·资本市场": ["new_jrhy"],
    "汽车·智能网联": ["new_qczz", "new_mtc"],
    "文旅·影视": ["new_jdly", "new_cmyl"],
    "环保·生态·双碳": ["new_hbhy"],
    "科技自立·专精特新": ["new_dzqj", "new_jxhy", "new_yqyb"],
    "家电·家居": ["new_jdhy", "new_jjhy"],
    "纺织·轻工出口": ["new_fzhy", "new_fzxl", "new_ysbz", "new_zzhy"],
    "有色金属·关键矿产": ["new_gthy", "new_hghy"],
    "通信·数字基础设施": ["new_dzxx"],
}


def http_get(url, timeout=15):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def fetch_node(node, max_pages=20):
    """拉单个新浪行业节点全部成分股（按市值降序分页）"""
    out = []
    for page in range(1, max_pages + 1):
        url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
               "Market_Center.getHQNodeData?page=%d&num=80&sort=mktcap&asc=0"
               "&node=%s&symbol=&_s_r_a=init" % (page, node))
        data = None
        for _ in range(3):
            try:
                txt = http_get(url).strip()
                if txt and txt != "null":
                    data = json.loads(txt)
                    break
            except Exception:
                time.sleep(0.5)
        if not data:
            break
        out.extend(data)
        if len(data) < 80:
            break
        time.sleep(0.12)
    return out


def fetch_sina_stocks(verbose=True):
    """返回 {symbol: {name, code, node(行业名), mktcap_yi, amount_yi, chg, turn}}"""
    result = {}
    for node, nm in SINA_NODES.items():
        rows = fetch_node(node)
        for x in rows:
            sym = x.get("symbol")
            if not sym:
                continue
            try:
                mktcap_yi = float(x.get("mktcap") or 0) / 1e4  # 万元 → 亿元
                amount_yi = float(x.get("amount") or 0) / 1e8   # 元 → 亿元
                chg = float(x.get("changepercent") or 0)
                turn = float(x.get("turnoverratio") or 0)
            except Exception:
                continue
            result[sym] = {"name": x.get("name"), "code": x.get("code"),
                           "node": nm, "mktcap_yi": round(mktcap_yi, 2),
                           "amount_yi": round(amount_yi, 2), "chg": round(chg, 2),
                           "turn": round(turn, 2)}
        if verbose:
            print("[sina] %s %s %d 只" % (node, nm, len(rows)), flush=True)
    return result
