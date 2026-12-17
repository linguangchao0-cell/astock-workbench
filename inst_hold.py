# -*- coding: utf-8 -*-
"""
机构持仓数据模块（东方财富数据中心 RPT_F10_MAIN_ORGHOLD）。

口径：
- 数据为最近一期定期报告（季报/年报）披露的机构持仓，报告期由接口自动探测，不硬编码。
- "机构票"判定：机构持股占流通股比例 ≥ 30%（即东方财富"机构重仓"标签，门槛可复现）。
- 同时提供机构持股比例、机构家数，便于自行判断；本地缓存，报告期更新后自动重拉。
本模块只做客观数据标注，不构成买卖建议。
"""
import json
import os
import time
import urllib.request
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "inst_hold_cache.json")
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"}

HEAVY_RATIO = 30.0   # 机构重仓门槛（%）
_RPT = "RPT_F10_MAIN_ORGHOLD"
_BASE = ("https://datacenter-web.eastmoney.com/api/data/v1/get"
         "?sortColumns=TOTAL_SHARES_RATIO&sortTypes=-1&pageSize=500"
         "&reportName=" + _RPT + "&columns=ALL&source=WEB&client=WEB")


def _get(url, tries=3):
    last = None
    for _ in range(tries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            return json.load(urllib.request.urlopen(req, timeout=30))
        except Exception as e:  # noqa
            last = e
            time.sleep(1.2)
    raise last


def _latest_report_date():
    # 独立干净请求，只按报告期降序（避免与 _BASE 的排序参数重复）
    u = ("https://datacenter-web.eastmoney.com/api/data/v1/get"
         "?sortColumns=REPORT_DATE&sortTypes=-1&pageSize=1&pageNumber=1"
         "&reportName=" + _RPT + "&columns=REPORT_DATE&source=WEB&client=WEB")
    dd = _get(u)
    return dd["result"]["data"][0]["REPORT_DATE"][:10]


def _fetch_all(report_date):
    flt = quote("(REPORT_DATE='" + report_date + "')")
    out, page = [], 1
    while True:
        d = _get(_BASE + "&pageNumber=%d&filter=%s" % (page, flt))
        res = d["result"]
        out += res["data"]
        if page >= res["pages"]:
            break
        page += 1
        time.sleep(0.15)
    return out


def load(force=False):
    """返回 (report_date, {code: {ratio, org_num, label}})，优先读缓存；海外节点超时安全降级。"""
    if not force and os.path.exists(CACHE):
        try:
            c = json.load(open(CACHE, encoding="utf-8"))
            if c.get("map"):
                return c.get("report_date", ""), c["map"]
        except Exception:
            pass
    try:
        report_date = _latest_report_date()
        rows = _fetch_all(report_date)
        m = {}
        for r in rows:
            m[r["SECURITY_CODE"]] = {
                "ratio": round(r["TOTAL_SHARES_RATIO"] or 0.0, 2),
                "org_num": r["TOTAL_ORG_NUM"] or 0,
                "label": r["LABEL_NAME"] or "",
            }
        json.dump({"report_date": report_date, "map": m},
                  open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
        return report_date, m
    except Exception as e:
        print("[warn] 东财机构持仓接口连接受限，暂降级为空标注: %s" % e)
        if os.path.exists(CACHE):
            try:
                c = json.load(open(CACHE, encoding="utf-8"))
                return c.get("report_date", ""), c.get("map", {})
            except Exception:
                pass
        return "", {}


_MAP = None
_REPORT = None


def _ensure():
    global _MAP, _REPORT
    if _MAP is None:
        _REPORT, _MAP = load()
    return _MAP


def is_inst(code):
    """是否机构票（机构重仓：持股比例≥30%）。"""
    info = _ensure().get(str(code))
    return bool(info and info["ratio"] >= HEAVY_RATIO)


def inst_info(code):
    """返回 (是否机构票, 持股比例%, 机构家数, 报告期)；无数据返回 None。"""
    info = _ensure().get(str(code))
    if not info:
        return None
    return (info["ratio"] >= HEAVY_RATIO, info["ratio"],
            info["org_num"], _REPORT)


def html_td(code):
    """统一的机构标识 HTML 单元格，供各选票卡片复用。"""
    info = inst_info(code)
    if not info:
        return '<td class="na">—</td>'
    is_inst, ratio, org_num, report = info
    tip = "机构持股%.1f%% · %d家 · 报告期%s" % (ratio, org_num, report)
    if is_inst:
        return ('<td><span class="inst-badge" title="%s">机构</span></td>' % tip)
    return ('<td class="na" title="%s">%.0f%%</td>' % (tip, ratio))


def xlsx_fields(code):
    """统一的 xlsx 机构三字段 (是否, 持股比例%, 机构家数)；无数据返回空值。"""
    info = inst_info(code)
    if not info:
        return "", "", ""
    is_inst, ratio, org_num, _ = info
    return ("是" if is_inst else "否", ratio, org_num)


if __name__ == "__main__":
    rd, m = load(force=True)
    heavy = sum(1 for v in m.values() if v["ratio"] >= HEAVY_RATIO)
    print("报告期 %s | 覆盖 %d 只 | 机构重仓(≥30%%) %d 只" % (rd, len(m), heavy))
