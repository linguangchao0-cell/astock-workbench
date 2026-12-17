# -*- coding: utf-8 -*-
"""
高胜率埋伏名单（每日收盘后，双回看口径）。

每个交易日 D 收盘后运行，回看历史上两个选股日，各发一批埋伏提醒：
1) T+1 埋伏：D 当日选的票中，所属细分形态分组的历史 T+1 胜率 > 70% 且样本量
   >= 10 的（窗口最短，次一交易日买入即到期，只在达标时出现）；
2) T+3 埋伏：D 往前第 1 个交易日（T0，D 即 T0 的 T+1）选的票中，所属细分
   形态分组的历史 T+3 胜率 > 70% 且样本量 >= 10 的，次一交易日买入，仍留 2 日窗口；
3) T+5 埋伏：D 往前第 3 个交易日（D 即其 T+3）选的票中，T+5 胜率 > 70% 且
   样本量 >= 10 的，次一交易日买入，仍留 2 日窗口。

口径与 gen_daily_all / daily_review 完全一致：
- 分组键 detail_key、胜率 win_stats 复用同一套定义，胜率基于 daily_review 全历史
  滚动样本，每日自动更新，不硬编码；
- T+N 以入选日收盘价为 base，T+1 起算，T+3/T+5 为持有到第 3/5 日累计收益。

模型 ⑥-⑨ 经独立回测在"埋伏可锁定"口径下均不达标（模型⑦的高胜率组是"信号后
1-3 日涨停确认"的事后分组，埋伏时无法提前区分），故不纳入。
本脚本只做客观形态统计，不构成任何买卖建议。
"""
import glob
import date_utils as DU
import json
import os
import sys
import time
import urllib.request

import regime_env as RE
import buy_point_engine as BP

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)

WIN_THRESHOLD = 70.0      # T+3 / T+5 胜率门槛（%）
WIN_THRESHOLD_T1 = 52.0   # T+1 胜率门槛（%）：70% 全历史无组可达（最高 54.2%），
                          # 52% 覆盖 4 个分组 177 个样本、合计胜率 53.1%、平均 +0.52%、涨停率 10.2%
MIN_N = 10                # 对应窗口最小样本量

TASK_NAME = {
    'T1': '①MACD绿柱', 'T2': '②长绿柱转红', 'T3': '③峰谷回落',
    'T4': '④超跌回踩', 'T5': '⑤首板回踩', 'T10': '⑩绿柱贴零轴',
}
HQ_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"}


# ---------------- 交易日历 ----------------
def trade_days():
    import platform_pullback_screen as P
    kl = P.get_kline('sh000001', 120)
    if not kl:
        raise RuntimeError('无法获取上证交易日历')
    return [x['day'] for x in kl]


def latest_review_fn():
    _d, _mm, p = DU.latest_json('daily_review')
    if not p:
        raise RuntimeError('未找到 daily_review_*.json，需先完成每日复盘')
    return os.path.basename(p)


# ---------------- 分组与胜率（与总表一致） ----------------
def detail_key(r):
    if r['task'] == 'T1':
        return '绿柱%d天%s' % (r.get('days', 0), '·稳步' if r.get('steady') else '')
    if r['task'] == 'T10':
        return '绿柱%d天' % r.get('days', 0)
    if r['task'] == 'T2':
        return r.get('state', '')
    if r['task'] == 'T4':
        return '超跌回踩'
    if r['task'] == 'T5':
        return '首板回踩'
    cv = r.get('cv', 0)
    if cv <= 0.5:
        return 'CV≤0.5'
    if cv <= 0.6:
        return 'CV0.5-0.6'
    if cv <= 0.7:
        return 'CV0.6-0.7'
    return 'CV>0.7'


def win_stats(rs):
    """T+1..T+7 全窗口：w=累计胜率、r=平均累计、n=成熟样本数。"""
    out = {}
    for n in range(1, 8):
        t = [r for r in rs if len(r.get('per_day', [])) >= n]
        out['w%d' % n] = (round(sum(1 for r in t if r['per_day'][n - 1]['cum'] > 0) * 100.0 / len(t), 1)
                          if t else None)
        out['r%d' % n] = (round(sum(r['per_day'][n - 1]['cum'] for r in t) / len(t), 2)
                          if t else None)
        out['n%d' % n] = len(t)
    return out


def board_of(symbol):
    code = symbol[2:]
    if symbol.startswith('sh'):
        return '科创板' if code.startswith('688') else '沪主板'
    if code.startswith(('300', '301', '302')):
        return '创业板'
    return '深主板'


# ---------------- 当日全市场行情（新浪，按日缓存） ----------------
def _hq_page(p):
    u = ('https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/'
         'Market_Center.getHQNodeData?page=%d&num=80&sort=symbol&asc=1&node=hs_a' % p)
    for _ in range(3):
        try:
            raw = urllib.request.urlopen(
                urllib.request.Request(u, headers=HQ_HEADERS), timeout=15).read().decode('utf-8', 'ignore')
            return json.loads(raw)
        except Exception:
            time.sleep(0.5)
    return []


def load_hq(run_d):
    cache = 'hq_cache_%s.json' % run_d.replace('-', '')
    if os.path.exists(cache):
        return json.load(open(cache, encoding='utf-8'))
    m = {}
    p = 1
    while p <= 90:
        rows = _hq_page(p)
        if not rows:
            break
        for r in rows:
            sym = r.get('symbol')
            if not sym:
                continue
            m[sym] = {
                'trade': float(r['trade']) if r.get('trade') not in (None, '') else None,
                'chg': float(r['changepercent']) if r.get('changepercent') not in (None, '') else None,
                'amount_yi': round(float(r['amount']) / 1e8, 2) if r.get('amount') else None,
                'mktcap_yi': round(float(r['mktcap']) / 1e4, 1) if r.get('mktcap') else None,
                'turn': float(r['turnoverratio']) if r.get('turnoverratio') not in (None, '') else None,
            }
        p += 1
    json.dump(m, open(cache, 'w', encoding='utf-8'), ensure_ascii=False)
    return m


def is_bear_market(run_d):
    """运行日上证收盘是否低于 20 日线。"""
    import platform_pullback_screen as P
    kl = P.get_kline('sh000001', 120)
    days = [x['day'] for x in kl]
    if run_d not in days:
        return None, None
    i = days.index(run_d)
    closes = [float(x['close']) for x in kl]
    ma20 = sum(closes[i - 19:i + 1]) / 20
    return closes[i] < ma20, ma20


def main():
    run_d = None
    for a in sys.argv[1:]:
        if a.startswith('--date='):
            run_d = a[len('--date='):]
    days = trade_days()
    if run_d is None:
        run_d = days[-1]
    if run_d not in days:
        raise RuntimeError('运行日 %s 不在交易日历中' % run_d)
    di = days.index(run_d)

    # 每个 T+N 埋伏段的回看选股日：
    #   T+1 回看当日选票（次日买入即 T+1 兑现）；
    #   T+N（N>=2）回看 D-(N-2) 选票，次日买入即 T+(N-1)、T+N 兑现，持有 2 个交易日。
    t0s = []
    for n in range(1, 8):
        t0s.append(days[max(0, di - max(0, n - 2))])

    records = json.load(open(latest_review_fn(), encoding='utf-8'))['records']
    groups = {}
    for r in records:
        groups.setdefault((r['task'], detail_key(r)), []).append(r)
    gw = {k: win_stats(v) for k, v in groups.items()}

    def qualify(t0, n):
        out = []
        for r in records:
            if r['date'] != t0:
                continue
            st = gw[(r['task'], detail_key(r))]
            w, nn = st['w%d' % n], st['n%d' % n]
            if w is None or nn < MIN_N:
                continue
            if n == 1:
                if w >= WIN_THRESHOLD_T1 and (st['r1'] or 0) > 0:
                    out.append((r, w, nn))
            elif w > WIN_THRESHOLD:
                out.append((r, w, nn))
        return out

    parts = [qualify(t0s[k], k + 1) for k in range(7)]

    hq = load_hq(run_d)
    import inst_hold

    def enrich(part, n):
        rows = []
        for r, win, nn in part:
            q = hq.get(r['symbol'], {})
            cur = q.get('trade')
            base_in = r.get('trade_in')
            since = round((cur / base_in - 1) * 100, 2) if (cur and base_in) else None
            # P1提纯1：入选以来已大涨超 +6.5% 的标的短线空间已透支，不再追高埋伏
            if n >= 2 and since is not None and since > 6.5:
                continue
            e_chk = RE.info(r['task'], detail_key(r), run_d)
            # P1提纯2：防多空环境错配（若当前多/空环境下样本>=6且真实胜率<50%，直接剔除）
            if (e_chk.get('cur_n') or 0) >= 6 and (e_chk.get('cur_w') is not None) and e_chk['cur_w'] < 50.0:
                continue
            code = r['symbol'][2:]
            ii = inst_hold.inst_info(code)
            rows.append({
                'name': r['name'], 'code': code, 'board': board_of(r['symbol']),
                'task': r['task'], 'detail': detail_key(r),
                'win': win, 'n': nn,
                'cur': cur, 'chg': q.get('chg'), 'since': since,
                'amount_yi': q.get('amount_yi'), 'mktcap_yi': q.get('mktcap_yi'),
                'is_inst': bool(ii and ii[0]),
            })
            e = RE.info(r['task'], detail_key(r), run_d)
            rows[-1].update({'env_cur': e['cur'], 'env_cur_w': e['cur_w'], 'env_cur_n': e['cur_n'],
                             'env_oth': e['oth'], 'env_oth_w': e['oth_w'], 'env_oth_n': e['oth_n']})
        return rows

    all_rows = [enrich(parts[k], k + 1) for k in range(7)]

    # 股性（近130日触板，惰性导入避免循环依赖）
    import stock_dna as DNA

    def _sym_of(x):
        return ('sh' if x['code'].startswith('6') else 'sz') + x['code']

    DNA.ensure_fresh([_sym_of(x) for rs in all_rows for x in rs], run_d)
    _bp_map = BP.compute_for_symbols({_sym_of(x): x.get('task', 'T1') for rs in all_rows for x in rs}, run_d=run_d)
    for rs in all_rows:
        for x in rs:
            x['dna'] = DNA.dna_info(_sym_of(x))
            x['bp'] = _bp_map.get(_sym_of(x))

    bear, ma20 = is_bear_market(run_d)
    for rs in all_rows:
        if bear:
            rs.sort(key=lambda x: -(x['amount_yi'] or 0))
        else:
            rs.sort(key=lambda x: (-x['win'], -(x['amount_yi'] or 0)))

    html = render(run_d, t0s, all_rows, bear, ma20)
    mmdd = run_d.replace('-', '')[4:]
    out_html = '高胜率埋伏_%s.html' % mmdd
    open(out_html, 'w', encoding='utf-8').write(html)
    payload = {'date': run_d, 'bear': bear, 'thresholds': {'t1': WIN_THRESHOLD_T1,
                                                           't2_t7': WIN_THRESHOLD},
               't0s': t0s}
    for k in range(7):
        payload['t0_t%d' % (k + 1)] = t0s[k]
        payload['part%d' % k] = all_rows[k]
    json.dump(payload, open('高胜率埋伏_%s.json' % mmdd, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    counts = ' | '.join('T+%d %d（回看%s）' % (k + 1, len(all_rows[k]), t0s[k]) for k in range(7))
    print('生成 %s | %s | 大盘%s' % (out_html, counts, '空头' if bear else '非空头'))


def _fmt(v, nd=2, suf=''):
    return ('%.' + str(nd) + 'f' + suf) % v if v is not None else '—'


def env_cell(x):
    """当前环境胜率：本状态高亮 + 反向状态灰显，便于一眼判断是否「环境错配」"""
    cur, oth = x.get('env_cur'), x.get('env_oth')
    w, n = x.get('env_cur_w'), x.get('env_cur_n') or 0
    ow, on = x.get('env_oth_w'), x.get('env_oth_n') or 0
    if w is None:
        return ('<b class="envcur">%s —</b><span class="n">%s %s</span>'
                % (cur or '', oth or '', ('%.1f%%' % ow) if ow is not None else '—'))
    return ('<b class="envcur">%s %.1f%%</b><span class="n">n=%d · %s %s</span>'
            % (cur, w, n, oth, ('%.1f%%' % ow) if ow is not None else '—'))


_DNA_CLS = {'高活跃': 'dha', '活跃': 'dac', '一般': 'dno', '冷门': 'dcd'}


def dna_cell(x):
    d = x.get('dna') or {}
    if d.get('count') is None:
        return '<span class="n">—</span>'
    return ('<b class="%s">%s</b><span class="n">触板 %d 次</span>'
            % (_DNA_CLS.get(d['label'], 'dno'), d['label'], d['count']))


def table_rows(rows):
    trs = []
    for i, x in enumerate(rows, 1):
        chg = x['chg']
        chg_cls = 'up' if (chg or 0) > 0 else 'down' if (chg or 0) < 0 else ''
        since = x['since']
        since_cls = 'up' if (since or 0) > 0 else 'down' if (since or 0) < 0 else ''
        inst = ('<span class="inst-badge">机构</span>' if x['is_inst']
                else '<span class="non-inst">非机构</span>')
        trs.append(
            '<tr><td class="idx">%d</td><td class="name">%s</td><td class="code">%s</td>'
            '<td>%s</td><td>%s</td><td class="detail">%s</td><td class="dnacell">%s</td>'
            '<td><b class="hot-win">%.1f%%</b><span class="n">n=%d</span></td>'
            '<td class="envcell">%s</td><td>%s</td><td class="%s">%s</td>'
            '<td class="%s">%s</td>%s<td>%s</td><td>%s</td><td>%s</td></tr>'
            % (i, x['name'], x['code'].upper(), x['board'], TASK_NAME.get(x['task'], x['task']),
               x['detail'], dna_cell(x), x['win'], x['n'],
               env_cell(x), _fmt(x['cur']), chg_cls, ('%+.2f%%' % chg) if chg is not None else '—',
               since_cls, ('%+.2f%%' % since) if since is not None else '—', BP.html_td(x.get('bp')),
               _fmt(x['amount_yi']), _fmt(x['mktcap_yi'], 1), inst))
    return ''.join(trs)


def render(run_d, t0s, all_rows, bear, ma20):
    counts = [len(rs) for rs in all_rows]
    n_inst = sum(1 for rs in all_rows for x in rs if x['is_inst'])
    bear_bar = ''
    if bear:
        bear_bar = (
            '<div class="warn"><b>⚠️ 大盘空头：上证收盘低于 20 日均线（MA20 %.2f）。</b>'
            '名单仅作形态研究参考，建议观望/轻仓；各表均已按成交额降序排列。</div>' % ma20)

    def block(n, t0, rows):
        body = table_rows(rows) if rows else (
            '<tr class="empty"><td colspan="16">本窗口无符合条件的标的（分组胜率未达门槛或样本不足）。</td></tr>')
        if n == 1:
            title = '○ T+1 埋伏提醒（回看 %s 当日选票 ｜ 次一交易日买入、当日 T+1 兑现，窗口最短）' % t0
        else:
            title = ('%s T+%d 埋伏提醒（回看 %s 选票 ｜ 次一交易日买入（T+%d）、T+%d 兑现，持有 2 个交易日）'
                     % ('○●◆★▲▽'[n - 2], n, t0, n - 1, n))
        return (
            '<div class="card"><h2>%s</h2><div class="table-scroll"><table>'
            '<tr><th>#</th><th>名称</th><th>代码</th><th>所属板</th><th>模型</th><th>细分形态</th><th>股性</th>'
            '<th>埋伏胜率/样本</th><th>当前环境胜率</th><th>现价</th><th>当日涨跌</th><th>入选以来</th><th>参考买点 / 5日线·前板均价</th>'
            '<th>成交额(亿)</th><th>市值(亿)</th><th>机构</th></tr>%s</table></div></div>'
            % (title, body))

    blocks = [block(k + 1, t0s[k], all_rows[k]) for k in range(7)]

    kpi_cards = []
    for k in range(7):
        kpi_cards.append('<div class="kpi"><div class="v">%d</div><div class="l">T+%d 埋伏（只）</div></div>'
                         % (counts[k], k + 1))
    kpi_cards.append('<div class="kpi"><div class="v">%d</div><div class="l">其中机构票（只）</div></div>' % n_inst)

    tpl = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>高胜率埋伏名单 __RUN__</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
background:#f4f6fa;color:#22303f;line-height:1.5;padding:20px}
.wrap{max-width:1180px;margin:0 auto}
header{background:linear-gradient(135deg,#16233a,#243b5e);color:#fff;border-radius:14px;
padding:24px 28px;margin-bottom:18px}
header h1{font-size:23px;font-weight:700;margin-bottom:6px}
header .sub{color:#b9c8de;font-size:13px}
.usage{background:#eef3fb;border:1px solid #d6e2f3;border-radius:10px;padding:14px 18px;
font-size:13px;color:#33506e;margin-bottom:16px}
.warn{background:#fdecec;border:1px solid #f3b9b9;color:#a12727;border-radius:10px;
padding:14px 18px;font-size:14px;margin-bottom:16px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-bottom:20px}
.kpi{background:#fff;border-radius:12px;padding:18px;box-shadow:0 2px 10px rgba(20,40,70,.06)}
.kpi .v{font-size:26px;font-weight:700;color:#1c3d63}
.kpi .l{font-size:12px;color:#7c8da0;margin-top:4px}
.card{background:#fff;border-radius:14px;padding:22px;box-shadow:0 2px 12px rgba(20,40,70,.06);
margin-bottom:20px}
.card h2{font-size:16px;font-weight:700;margin-bottom:14px;color:#1c3d63;
display:flex;align-items:center;gap:8px}
.card h2::before{content:"";width:4px;height:18px;background:#2f6fed;border-radius:2px}
table{width:100%;border-collapse:collapse;font-size:13px}
.table-scroll{overflow-x:auto}
th,td{padding:10px 9px;text-align:center;white-space:nowrap;border-bottom:1px solid #eef1f5}
th{background:#f0f4fa;color:#4a607a;font-weight:600;font-size:12px}
td.name{font-weight:600;text-align:left}td.code{color:#5a6b7d;font-family:monospace}
td.idx{color:#9aa7b5}td.detail{white-space:normal;min-width:96px}
td.dnacell{white-space:normal;min-width:64px;vertical-align:middle}
.dha{color:#c0392b}.dac{color:#d97a1b}.dno{color:#5a6b7d}.dcd{color:#8a99a8}
td.envcell{white-space:nowrap}.envcur{color:#1c3d63;font-size:13px}
.note-env{display:block;font-size:11px;color:#8a99a8}
.hot-win{color:#c0392b;font-size:14px}.n{display:block;font-size:11px;color:#8a99a8}
.up{color:#c0392b;font-weight:600}.down{color:#1a8754;font-weight:600}
.inst-badge{display:inline-block;background:#e8f0fe;color:#1a56c9;border:1px solid #b9d2f7;
border-radius:6px;padding:2px 9px;font-size:12px;font-weight:600}
.non-inst{display:inline-block;color:#9aa7b5;font-size:12px}
tr.empty td{color:#9aa7b5;padding:18px}
.notes{font-size:12.5px;color:#5a6b7d;line-height:1.9}
.notes li{margin-bottom:6px;margin-left:18px}
footer{text-align:center;color:#a3b0bf;font-size:12px;margin:22px 0 8px}
@media(max-width:760px){body{padding:12px}.kpis{grid-template-columns:repeat(2,1fr)}
header{padding:18px}header h1{font-size:19px}}
</style></head>
<body><div class="wrap">
<header><h1>高胜率埋伏名单 · __RUN__</h1>
<div class="sub">收盘后 T+1 至 T+7 七窗口回看 ｜ 次一交易日买入、对应窗口兑现 ｜ 滚动回测胜率</div></header>
<div class="usage">本名单每个交易日收盘后回看 <b>7 个窗口（T+1、T+2、T+3、T+4、T+5、T+6、T+7）</b>：
T+1 回看当日选票、按 T+1 胜率门槛 52%（样本≥10）且分组平均收益为正筛选，次日买入即当日兑现；
T+2 至 T+7 各回看对应选股日的选票、按该窗口胜率 &gt; 70%（样本≥10）筛选，次日买入、再持有到对应窗口兑现。
胜率为同形态历史信号的滚动统计，非个股承诺；空窗口表示当前无分组达标，不硬凑。</div>
__BEAR__
<div class="kpis">__KPIS__</div>
__BLOCKS__
<div class="card"><h2>重要口径说明</h2><ul class="notes">
<li>T+N 以<b>入选日（T0）收盘价</b>为基准、T+1 起算；T+1 至 T+7 为持有到对应交易日的累计收益胜率。实际买入（尤其高开）成本与回测基准存在差异，会影响真实收益。</li>
<li>"入选以来"为运行日现价相对入选日收盘的累计涨跌，便于判断当前位置；胜率基于同形态历史信号滚动统计，每日随 daily_review 自动更新，仅反映历史规律，不代表未来表现。</li>
<li>「股性」＝近 130 个交易日盘中最高价触及涨停价的次数（含炸板，按日 K 现算）；高活跃≥5、活跃 2-4、一般 1、冷门 0。次一交易日若高开，可对照股性判断：高活跃票历史上更易被资金反复点火，冷门票高开追入的容错更低，均不构成必然延续。</li>
<li><b>「当前环境胜率」列</b>：按<b>入选日上证收盘 vs MA20</b> 把历史样本分成多头/空头两套算同一形态的胜率，黑体＝当前环境、灰字＝反向环境。同一形态在两个环境里可能差 20 个百分点以上，用它对照「埋伏胜率」判断是否环境错配。</li>
<li>T+1 窗口回看<b>当日选票</b>、次日买入即当日到期，是七个窗口里最短的一个，门槛按历史胜率现实下调为 <b>52% + 分组平均收益为正（样本≥10）</b>：全历史各细分分组 T+1 胜率最高仅 54.2%，70% 无组可达。该段胜率天然低于中长窗口，看的是小幅正期望而非高胜率，仓位与止损应更严。</li>
<li>T+2 至 T+7 统一严守 <b>70% 胜率 + 样本≥10</b>。中长窗口全历史达标的分组本就稀少，部分窗口可能为 0；是否对长期窗口差异化下调门槛，需另行评估，不在此自动放宽。</li>
<li>模型 ⑥-⑨ 经独立回测在"埋伏可锁定"口径下均不达标（最高约 56%）。模型⑦虽有一组高胜率，但该组定义为"信号后 1-3 日盘中涨停确认"，属事后分组、埋伏时无法提前区分，故不纳入。</li>
<li>本名单为客观技术形态统计，不构成任何买入或卖出建议；形态信号是催化线索，不是业绩兑现，请结合自身风险承受能力独立决策。</li>
</ul></div>
<footer>技术形态研究 · 滚动回测 · 客观记录</footer>
</div></body></html>"""
    return (tpl.replace('__RUN__', run_d).replace('__BEAR__', bear_bar)
            .replace('__KPIS__', ''.join(kpi_cards))
            .replace('__BLOCKS__', ''.join(blocks)))


if __name__ == '__main__':
    main()
