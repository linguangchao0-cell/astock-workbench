# -*- coding: utf-8 -*-
"""集合竞价极速分析（工作日 09:26 触发，09:30 开盘前出结论）。

升级特性（T+1 竞价套路实证联动版）：
1. 动态跟踪上一交易日「交叉重合共振 + 30-80 亿汇总 + 七窗口高胜率埋伏」前 30 只活跃主板标的；
2. 竞价量能升级为「竞价占昨日全天成交额比 + 绝对金额」双轨打分，精准适配 30-80 亿中小市值弹性票；
3. 自动读取 t1_auction_bt.json（由 t1_auction_backtest.py 生成），按每只票所属「策略族 × 09:25 开盘区间 × 涨停基因」
   动态匹配历史实盘可执行胜率、D1 大面风险提示与推荐 T+1 卖出规则。
用法:
  python3 preopen_auction.py                  # 工作日 09:26 实盘竞价
  python3 preopen_auction.py --allow-stale    # 非盘前/周末用最近快照测试生成页面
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
import buy_point_engine as BP

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)

_orig_ga = socket.getaddrinfo
def _ipv4_ga(host, port, family=0, type=0, proto=0, flags=0):
    return _orig_ga(host, port, socket.AF_INET, type, proto, flags)
socket.getaddrinfo = _ipv4_ga

MOMENTUM_HINTS = ('⑤', '⑥', '⑧', '⑨', '首板', '反包', '地量', '放量', '埋伏', 'T5', 'T6', 'T8', 'T9', 'VS', 'HW')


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


def gap_band_info(g, open_px, prev_px):
    if prev_px > 0 and open_px >= round(prev_px * 1.10 + 1e-8, 2) - 1e-6:
        return ('一字开盘', -2, 'ONEWORD')
    if g >= 6.5:
        return ('过热高开', -1, 'OVERHEAT')
    if g >= 3.0:
        return ('强势攻击', 2, 'GOLD_HIGH')
    if g >= 1.0:
        return ('温和偏强', 1, 'MILD_HIGH')
    if g >= -0.5:
        return ('平开蓄势', 0, 'FLAT')
    if g >= -3.0:
        return ('微绿分歧', 0, 'MILD_LOW')
    return ('深低开证伪', -2, 'DEEP_LOW')


def amt_score_dual(amt_yi, prev_amt_yi):
    """双轨竞价量能打分：兼顾绝对金额与占昨成交额比例（适配 30-80 亿市值池）。"""
    ratio_pct = (amt_yi / prev_amt_yi * 100.0) if (prev_amt_yi and prev_amt_yi > 0) else None
    if amt_yi >= 1.0 or (ratio_pct is not None and ratio_pct >= 8.0 and amt_yi >= 0.15):
        return 2, ratio_pct
    if amt_yi >= 0.45 or (ratio_pct is not None and ratio_pct >= 4.0 and amt_yi >= 0.08):
        return 1, ratio_pct
    if amt_yi < 0.05 and (ratio_pct is None or ratio_pct < 1.5):
        return -1, ratio_pct
    return 0, ratio_pct


def infer_family(tasks_list):
    joined = ' '.join(tasks_list or [])
    if any(h in joined for h in MOMENTUM_HINTS):
        return 'MOMENTUM'
    return 'TREND'


def load_t1_bt():
    if os.path.exists('t1_auction_bt.json'):
        try:
            return json.load(open('t1_auction_bt.json', encoding='utf-8'))
        except Exception:
            return {}
    return {}


def lookup_bt_hint(bt_data, family, band_id, zt20):
    """查询 t1_auction_bt.json 实证胜率、大面率与推荐 T+1 出场规则。"""
    if band_id == 'ONEWORD':
        return {'win': None, 'trap': None, 'exit': '一字排单放弃', 'warn': '防炸板大面'}
    rules = (bt_data.get('decision_rules') or {})
    f_rules = rules.get(family) or rules.get('ALL') or {}
    cell = f_rules.get(band_id) or (rules.get('ALL') or {}).get(band_id) or {}
    sub = cell.get('with_gene' if zt20 >= 1 else 'no_gene') or {}
    if (sub.get('n') or 0) < 5:
        sub = cell.get('all') or {}
    win = sub.get('s2_win')
    avg = sub.get('s2_avg')
    trap = sub.get('trap_rate')
    best_ex = (sub.get('best_exit_name') or 'S2 隔日冲高+4%止盈').split('（')[0]
    warn = ''
    if trap is not None and trap >= 35.0:
        warn = '高吃面率%.0f%%' % trap
    elif band_id == 'OVERHEAT' and zt20 == 0:
        warn = '无基因过热防诱多'
    return {'win': win, 'avg': avg, 'trap': trap, 'n': sub.get('n', 0), 'exit': best_ex, 'warn': warn}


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

    bp_map = BP.compute_for_symbols({sym(c): ('MOMENTUM' if infer_family(meta_map.get(c, {}).get('tasks')) == 'MOMENTUM' else 'T1') for c in codes})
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
            zt20=zt20, tasks=sorted(m.get('tasks') or []), bp=bp_map.get(s)))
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
    bt_data = load_t1_bt()

    quotes = fetch_quotes(list(static), today_compact, allow_stale=allow_stale) if static else {}

    rows = []
    for code, stt in static.items():
        q = quotes.get(code)
        if not q or q['open'] <= 0:
            continue
        amt_yi = q['amt_wan'] / 10000.0
        g_lab, g_sc, band_id = gap_band_info(q['gap'], q['open'], q['prev'])
        a_sc, auc_ratio = amt_score_dual(amt_yi, stt.get('amt'))
        z_sc = 1 if stt['zt20'] >= 3 else (-1 if stt['zt20'] == 0 else 0)
        family = infer_family(stt.get('tasks'))
        bt_hint = lookup_bt_hint(bt_data, family, band_id, stt['zt20'])

        bp = stt.get('bp')
        if not bp:
            bp = BP.compute_for_symbols({sym(code): 'T1'}).get(sym(code))
        bp_status = '—'
        bp_adj = 0
        if bp:
            if bp['buy_lo'] <= q['open'] <= bp['buy_hi']:
                bp_status = '🎯落入买点区'
                bp_adj = 1
            elif q['open'] > bp['chase_max']:
                bp_status = '⚠️超追高上限'
                bp_adj = -1
            elif q['open'] < bp['stop_px']:
                bp_status = '🛑破防守位'
                bp_adj = -2
            elif q['open'] > bp['buy_hi']:
                bp_status = '⚡高于买点·等回踩'
            else:
                bp_status = '👀低于买点·看承接'

        # 若历史 T+1 回测显示该档位+无基因吃面率高或均值为负，自动减 1 分防追高吃面
        emp_adj = bp_adj
        if bt_hint.get('warn'):
            emp_adj = -1
        elif (bt_hint.get('win') or 0) >= 58.0 and (bt_hint.get('n') or 0) >= 8:
            emp_adj = 1

        sig = g_sc + a_sc + z_sc + emp_adj
        if band_id in ('ONEWORD', 'DEEP_LOW'):
            verdict = '放弃/谨慎'
        elif sig >= 3:
            verdict = '重点关注'
        elif sig >= 1:
            verdict = '观察'
        else:
            verdict = '谨慎'

        rows.append(dict(
            name=stt['name'] if stt['name'] != code else (q.get('name') or code),
            code=code, open=q['open'], gap=q['gap'], glab=g_lab, band_id=band_id,
            amt=amt_yi, auc_ratio=round(auc_ratio, 1) if auc_ratio is not None else None,
            zt20=stt['zt20'], turn=stt['turn'] or 0.0, ind=stt['ind'],
            tasks=','.join(stt['tasks']) or '动态选票池',
            bt_win=bt_hint.get('win'), bt_n=bt_hint.get('n', 0),
            bt_exit=bt_hint.get('exit'), bt_warn=bt_hint.get('warn', ''), bp=bp, bp_status=bp_status,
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
        cls = 'hi' if r['verdict'] == '重点关注' else ('mid' if r['verdict'] == '观察' else 'lo')
        ratio_txt = ('<br><span class="sub">占昨%.1f%%</span>' % r['auc_ratio']) if r['auc_ratio'] is not None else ''
        bt_txt = (('<b>%.1f%%</b> <span class="sub">(n=%d)</span>' % (r['bt_win'], r['bt_n']))
                  if r['bt_win'] is not None else '<span class="sub">样本积累中</span>')
        if r['bt_warn']:
            bt_txt += '<br><span class="warn-tag">%s</span>' % r['bt_warn']
        bp_obj = r.get('bp')
        if bp_obj:
            zt_s = ('板均%.2f' % bp_obj['zt_avg']) if bp_obj.get('zt_avg') else '无近期板'
            bp_td = ('<b>%s</b><br><span class="sub">%s · MA5 %.2f · %s</span>'
                     % (r['bp_status'], bp_obj['buy_range_str'], bp_obj['ma5_next'], zt_s))
        else:
            bp_td = '—'
        tr.append(
            '<tr class="%s"><td>%s</td><td class="mono">%s</td><td class="mono">%.2f</td>'
            '<td class="mono">%s%%<br><span class="sub">%s</span></td>'
            '<td class="mono">%.2f亿%s</td><td class="mono">%d</td>'
            '<td>%s</td>'
            '<td>%s</td><td class="sub">%s</td>'
            '<td>%s</td><td class="sub">%s</td>'
            '<td><b>%s</b>（%+d分）</td></tr>'
            % (cls, r['name'], r['code'], r['open'], arrow(r['gap']), r['glab'],
               r['amt'], ratio_txt, r['zt20'], bp_td, r['ind'], r['tasks'],
               bt_txt, r['bt_exit'], r['verdict'], r['sig']))
    if not tr:
        msg = '暂无历史选票池（请先运行 backfill_history.py 或收盘流水线）' if not static else '当前尚未到 09:25 竞价落定时点（非盘前时段测试可加 --allow-stale）'
        tr.append('<tr><td colspan="12" style="padding:24px;color:#8a99a8">%s</td></tr>' % msg)

    html = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>集合竞价分析_%s</title><style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f4f6fa;color:#1c2c3f;padding:22px}
.wrap{max-width:1260px;margin:0 auto;background:#fff;border-radius:14px;padding:26px;box-shadow:0 4px 20px rgba(20,40,70,.06)}
h1{font-size:24px;color:#16233a} .meta{color:#6e7d8c;margin:8px 0 18px;font-size:13.5px}
.table-scroll{overflow-x:auto}
table{width:100%%;border-collapse:collapse;font-size:13px}
th,td{padding:10px 8px;text-align:center;border-bottom:1px solid #e8ecf1;white-space:nowrap}
th{background:#16233a;color:#fff;font-weight:500;position:sticky;top:0}
.mono{font-family:"DejaVu Sans Mono",monospace} .sub{color:#8a99a8;font-size:11.5px}
.warn-tag{display:inline-block;background:#fee2e2;color:#991b1b;font-size:10.5px;padding:1px 5px;border-radius:4px;font-weight:600}
tr.hi{background:#eaf7ef} tr.mid{background:#f4f8ff} tr.lo{color:#9aa6b2}
tr.hi b{color:#1a9e54} .note{margin-top:18px;color:#6e7d8c;font-size:12.5px;line-height:1.75}
</style></head><body><div class="wrap">
<h1>集合竞价极速分析 · %s（联动 T+1 竞价套路实证库）</h1>
<div class="meta">09:25 集合竞价口径 · 动态跟踪前日多源共振/30-80亿/高胜率埋伏精选池（共 %d 只）· 自动匹配该开盘区间的历史 T+1 实盘胜率与推荐卖点</div>
<div class="table-scroll"><table><thead><tr><th>名称</th><th>代码</th><th>竞价开盘</th><th>高开幅度</th><th>竞价额(占昨比)</th>
<th>近20板</th><th>买点区间对位</th><th>行业</th><th>入选来源</th><th>同档T+1实证胜率</th><th>推荐T+1卖点</th><th>竞价结论</th></tr></thead>
<tbody>%s</tbody></table></div>
<div class="note">打分规则：开盘区间（3~6.5%% +2 / 1~3%% +1 / 平开或微绿 0 / ≥6.5%%过热 -1 / &lt;-3%%或一字 -2）+ 双轨量能（竞价≥1亿或占昨成交≥8%% +2；≥0.45亿或占昨≥4%% +1；无量 -1）+ 股性（近20板≥3 +1 / 0板 -1）+ T+1实证套路修正（同档高胜率+1 / 高吃面率-1）。
本页为集合竞价客观数据与历史统计，不构成买卖建议。</div>
</div></body></html>""" % (tag, today_d, len(rows), ''.join(tr))
    open(out_html, 'w', encoding='utf-8').write(html)
    print('生成 %s / %s | 候选 %d 只 -> 有效竞价 %d 只' % (out_html, out_json, len(static), len(rows)))


if __name__ == '__main__':
    main()
