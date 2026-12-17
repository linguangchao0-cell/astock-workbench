# -*- coding: utf-8 -*-
"""集合竞价极速分析（工作日 09:26 触发，09:30 开盘前出结论）。
已移除旧 26 只写死自选股，自动提取最近一轮「交叉重合共振 + 30-80亿汇总 + 七窗口高胜率埋伏」前 30 只活跃主板标的打分。
"""
import glob
import json
import os
import re
import socket
import sys
import time
import urllib.request

import date_utils as DU

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)

_orig_ga = socket.getaddrinfo
def _ipv4_ga(host, port, family=0, type=0, proto=0, flags=0):
    return _orig_ga(host, port, socket.AF_INET, type, proto, flags)
socket.getaddrinfo = _ipv4_ga


def sym(c):
    c = str(c).strip()
    if c.startswith(('sh', 'sz', 'bj')):
        return c
    return ('sh' if c[0] == '6' else 'sz') + c


def clean_code(c):
    s = str(c).strip().lower()
    return s[2:] if s.startswith(('sh', 'sz', 'bj')) else s


def fetch_quotes(codes, today_compact, retries=4, allow_stale=False):
    if not codes:
        return {}
    q = ','.join(sym(c) for c in codes)
    url = 'https://qt.gtimg.cn/q=' + q
    last = {}
    for _ in range(retries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            raw = urllib.request.urlopen(req, timeout=15).read().decode('gbk', 'ignore')
        except Exception:
            time.sleep(2)
            continue
        data = {}
        fresh = 0
        for line in raw.strip().split(';'):
            m = re.search(r'v_(\w+)="(.*)"', line)
            if not m:
                continue
            f = m.group(2).split('~')
            if len(f) < 38:
                continue
            ts = f[30] if len(f) > 30 else ''
            is_today = ts[:8] == today_compact
            if not is_today and not allow_stale:
                continue
            if is_today:
                fresh += 1
            open_px = float(f[5] or 0) or (float(f[3] or 0) if allow_stale else 0.0)
            prev_px = float(f[4] or 0)
            gap_pct = ((open_px / prev_px - 1) * 100.0) if (open_px > 0 and prev_px > 0) else float(f[32] or 0)
            data[f[2]] = dict(
                name=f[1], open=round(open_px, 2), prev=round(prev_px, 2),
                gap=round(gap_pct, 2), vol_hand=float(f[36] or 0),
                amt_wan=float(f[37] or 0), ts=ts)
        last = data
        if fresh >= len(codes) or (allow_stale and data):
            return data
        time.sleep(4)
    return last


def gap_band(g):
    if g >= 7:
        return ('过热', -1)
    if g >= 3:
        return ('强势', 2)
    if g >= 1:
        return ('偏强', 1)
    if g > -1:
        return ('平开', 0)
    return ('低开', -2)


def amt_band(amt_yi):
    if amt_yi >= 1:
        return 2
    if amt_yi >= 0.5:
        return 1
    if amt_yi < 0.1:
        return -1
    return 0


def build_dynamic_codes(max_n=30):
    codes = []
    meta_map = {}

    def add(code_raw, name='', tasks=None):
        c = clean_code(code_raw)
        if not c or len(c) != 6 or not c.isdigit():
            return
        if c.startswith(('688', '689', '300', '301', '302', '4', '8', '9')):
            return
        if c not in codes:
            codes.append(c)
        m = meta_map.setdefault(c, {'name': name, 'tasks': set()})
        if name and not m['name']:
            m['name'] = name
        for t in (tasks or []):
            if t:
                m['tasks'].add(str(t))

    if os.path.exists('auction_watchlist.json'):
        try:
            wl = json.load(open('auction_watchlist.json', encoding='utf-8')).get('watchlist', [])
            for c in wl:
                add(c, tasks=['自选'])
        except Exception:
            pass

    _d, _mm, co_fn = DU.latest_json('cross_overlap')
    if co_fn and os.path.exists(co_fn):
        for r in json.load(open(co_fn, encoding='utf-8')).get('rows', []):
            if r.get('n_overlap', 0) >= 2 or len(codes) < max_n:
                add(r.get('code') or r.get('symbol'), r.get('name', ''), r.get('labels'))
                if len(codes) >= max_n:
                    break

    if len(codes) < max_n:
        _d, _mm, ap_fn = DU.latest_json('all_picks_3080')
        if ap_fn and os.path.exists(ap_fn):
            for r in json.load(open(ap_fn, encoding='utf-8')).get('rows', []):
                add(r.get('code') or r.get('symbol'), r.get('name', ''), r.get('labels'))
                if len(codes) >= max_n:
                    break

    if len(codes) < max_n:
        _d, _mm, hw_fn = DU.latest_json('高胜率埋伏')
        if hw_fn and os.path.exists(hw_fn):
            hw = json.load(open(hw_fn, encoding='utf-8'))
            for pi in range(7):
                for r in hw.get('part%d' % pi, []) or []:
                    add(r.get('code'), r.get('name', ''), ['埋伏T%d' % (pi + 1)])
                    if len(codes) >= max_n:
                        break

    if len(codes) < max_n:
        for pref, lbl in (('wave_descent', '③峰谷'), ('greentrend', '①绿柱'), ('longgreen', '②转红')):
            _d, _mm, fn = DU.latest_json(pref)
            if fn and os.path.exists(fn):
                for r in json.load(open(fn, encoding='utf-8')).get('hits', [])[:15]:
                    add(r.get('symbol'), r.get('name', ''), [lbl])
                    if len(codes) >= max_n:
                        break

    return codes[:max_n], meta_map


def ensure_static(tag):
    path = 'preopen_watch_%s.json' % tag
    if os.path.exists(path):
        return
    codes, meta_map = build_dynamic_codes(max_n=30)
    hq_files = sorted(glob.glob('hq_cache_*.json'))
    hq = json.load(open(hq_files[-1], encoding='utf-8')) if hq_files else {}

    zt = {}
    for _d, _mm, f in DU.list_dated_jsons('daily_limitup')[-20:]:
        for x in json.load(open(f, encoding='utf-8')).get('hits', []):
            c = str(x.get('code', ''))
            zt[c] = zt.get(c, 0) + 1

    sw = json.load(open('sw_industry_cache.json', encoding='utf-8')) if os.path.exists('sw_industry_cache.json') else {}

    rows = []
    for c in codes:
        s = sym(c)
        q = hq.get(s, {})
        zt20 = zt.get(c, 0)
        m = meta_map.get(c, {})
        rows.append(dict(
            code=c, name=m.get('name') or c, cap=q.get('mktcap_yi'),
            turn=q.get('turn') or 0.0, amt=q.get('amount_yi'),
            chg16=q.get('chg'), ind=sw.get(s, '—'),
            zt20=zt20, tasks=sorted(m.get('tasks') or [])))
    json.dump(rows, open(path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def main():
    allow_stale = '--allow-stale' in sys.argv
    today_d = DU.bj_today_str('%Y-%m-%d')
    for a in sys.argv[1:]:
        if a.startswith('--date='):
            today_d = DU.resolve_mmdd(a[len('--date='):])
    tag = DU.mmdd_of(today_d)
    today_compact = today_d.replace('-', '')

    ensure_static(tag)
    static_list = json.load(open('preopen_watch_%s.json' % tag, encoding='utf-8'))
    static = {r['code']: r for r in static_list}

    quotes = fetch_quotes(list(static), today_compact, allow_stale=allow_stale) if static else {}

    rows = []
    for code, stt in static.items():
        q = quotes.get(code)
        if not q or q['open'] <= 0:
            continue
        amt_yi = q['amt_wan'] / 10000.0
        g_lab, g_sc = gap_band(q['gap'])
        a_sc = amt_band(amt_yi)
        z_sc = 1 if stt['zt20'] >= 3 else (-1 if stt['zt20'] == 0 else 0)
        sig = g_sc + a_sc + z_sc
        verdict = '重点关注' if sig >= 3 else ('观察' if sig >= 1 else '谨慎')
        rows.append(dict(
            name=stt['name'] if stt['name'] != code else (q.get('name') or code),
            code=code, open=q['open'], gap=q['gap'],
            glab=g_lab, amt=amt_yi, zt20=stt['zt20'], turn=stt['turn'] or 0.0,
            ind=stt['ind'], tasks=','.join(stt['tasks']) or '动态选票池',
            sig=sig, verdict=verdict))
    rows.sort(key=lambda r: (-r['sig'], -r['amt']))

    out_json = '竞价分析_%s.json' % tag
    out_html = '竞价分析_%s.html' % tag
    json.dump({'date': today_d, 'date_compact': today_compact, 'n': len(rows), 'rows': rows},
              open(out_json, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

    def arrow(v):
        return ('+' if v >= 0 else '') + '%.2f' % v

    tr = []
    for r in rows:
        cls = {'重点关注': 'hi', '观察': 'mid', '谨慎': 'lo'}[r['verdict']]
        tr.append(
            '<tr class="%s"><td>%s</td><td class="mono">%s</td><td class="mono">%.2f</td>'
            '<td class="mono">%s%%<br><span class="sub">%s</span></td>'
            '<td class="mono">%.2f亿</td><td class="mono">%d</td><td class="mono">%.1f%%</td>'
            '<td>%s</td><td class="sub">%s</td><td><b>%s</b>（%+d分）</td></tr>'
            % (cls, r['name'], r['code'], r['open'], arrow(r['gap']), r['glab'],
               r['amt'], r['zt20'], r['turn'], r['ind'], r['tasks'], r['verdict'], r['sig']))
    if not tr:
        msg = '暂无历史选票池（请先运行 backfill_history.py 或收盘流水线）' if not static else '当前尚未到 09:25 竞价落定时点（非盘前时段测试可加 --allow-stale）'
        tr.append('<tr><td colspan="10" style="padding:24px;color:#8a99a8">%s</td></tr>' % msg)

    html = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>集合竞价分析_%s</title><style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f4f6fa;color:#1c2c3f;padding:24px}
.wrap{max-width:1180px;margin:0 auto;background:#fff;border-radius:14px;padding:28px;box-shadow:0 4px 20px rgba(20,40,70,.06)}
h1{font-size:26px;color:#16233a} .meta{color:#6e7d8c;margin:8px 0 20px;font-size:14px}
table{width:100%%;border-collapse:collapse;font-size:14px}
th,td{padding:11px 9px;text-align:center;border-bottom:1px solid #e8ecf1}
th{background:#16233a;color:#fff;font-weight:500;position:sticky;top:0}
.mono{font-family:"DejaVu Sans Mono",monospace} .sub{color:#8a99a8;font-size:12px}
tr.hi{background:#eaf7ef} tr.mid{background:#f4f8ff} tr.lo{color:#9aa6b2}
tr.hi b{color:#1a9e54} .note{margin-top:18px;color:#6e7d8c;font-size:13px;line-height:1.7}
</style></head><body><div class="wrap">
<h1>集合竞价极速分析 · %s</h1>
<div class="meta">09:25 集合竞价口径 · 动态跟踪上一交易日多模型共振/30-80亿/高胜率埋伏精选池（共 %d 只）· 按竞价信号排序</div>
<table><thead><tr><th>名称</th><th>代码</th><th>竞价开盘</th><th>高开幅度</th><th>竞价金额</th>
<th>近20板</th><th>前日换手</th><th>行业</th><th>入选来源</th><th>竞价结论</th></tr></thead>
<tbody>%s</tbody></table>
<div class="note">打分规则：高开幅度（≥7%% 过热 -1 / 3-7%% +2 / 1-3%% +1 / 平开 0 / 低开 -2）+ 竞价金额（≥1亿 +2 / ≥0.5亿 +1 / &lt;0.1亿 -1）+ 股性（近20日涨停≥3次 +1 / 0次 -1）；总分≥3重点关注、1~2观察、≤0谨慎。
本页为集合竞价客观数据与历史股性统计，不构成买卖建议。</div>
</div></body></html>""" % (tag, today_d, len(rows), ''.join(tr))
    open(out_html, 'w', encoding='utf-8').write(html)
    print('生成 %s / %s | 候选 %d 只 -> 有效竞价 %d 只' % (out_html, out_json, len(static), len(rows)))


if __name__ == '__main__':
    main()
