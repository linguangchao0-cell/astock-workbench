# -*- coding: utf-8 -*-
"""每日 14:30 盘中版 / 16:45 收盘版 涨停潜力表（含完整 HTML + JSON 输出）。"""
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import bt_zt_profile as BTP
import date_utils as DU
import noon_inject as NI
import platform_pullback_screen as P
import stock_dna as DNA
import buy_point_engine as BP
import build_sw_industry as BSW

PROFILE = None
CHG_MIN, CHG_MAX = -7.0, 9.8
MC_MIN, MC_MAX = 30.0, 80.0


def get_profile(force_reload=False):
    global PROFILE
    if PROFILE is None or force_reload:
        if os.path.exists('bt_zt_profile.json'):
            try:
                PROFILE = json.load(open('bt_zt_profile.json', encoding='utf-8'))
            except Exception:
                PROFILE = dict(BTP.DEFAULT_PROFILE)
        else:
            PROFILE = dict(BTP.DEFAULT_PROFILE)
    return PROFILE


def ema(xs, n):
    xs = [float(x) for x in xs]
    a = 2.0 / (n + 1)
    e = xs[0]
    out = [e]
    for x in xs[1:]:
        e = a * x + (1 - a) * e
        out.append(e)
    return out


def ma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else None


def day_chg(closes, i):
    return (closes[i] / closes[i - 1] - 1) * 100 if i > 0 else 0.0


def elapsed_frac(bj_dt=None):
    """V3.8 A股分时累计成交 U 型分布权重 F(M)，与 10 日老票实时雷达统一（10:00=0.22, 11:30=0.55, 14:30=0.82）。"""
    dt = bj_dt or DU.bj_now()
    hm = dt.hour * 60 + dt.minute
    if hm <= 9 * 60 + 30:
        return 0.015
    if hm >= 15 * 60:
        return 1.0
    if hm <= 11 * 60 + 30:
        m = max(1, hm - (9 * 60 + 30))
    elif hm < 13 * 60:
        m = 120
    else:
        m = 120 + min(120, hm - 13 * 60)
    pts = [(0, 0.015), (15, 0.13), (30, 0.22), (60, 0.38), (90, 0.47),
           (120, 0.55), (150, 0.67), (180, 0.75), (210, 0.82), (240, 1.00)]
    for i in range(1, len(pts)):
        if m <= pts[i][0]:
            m0, f0 = pts[i - 1]
            m1, f1 = pts[i]
            return round(f0 + (f1 - f0) * (m - m0) / float(m1 - m0), 4)
    return 1.0


def classify(f):
    prof = get_profile()
    combos = prof.get('combos', BTP.DEFAULT_PROFILE['combos'])
    bands = prof.get('bands', BTP.DEFAULT_PROFILE['bands'])
    red = f['green_days'] == 0
    green_end = 1 <= f['green_days'] <= 7
    if green_end and f['zt60'] >= 3:
        c = combos.get('画像G：绿柱末期(1-7)+强基因zt60≥3', {'rate': 14.8, 'n': 0})
        return '绿柱末期·强基因', c['rate'] or 0.0, c['n']
    if red and f['zt60'] >= 1 and f['ret20'] < 0 and f['ret10'] > 0:
        c = combos.get('画像B：A + 回踩结构(20日跌/10日涨)', {'rate': 9.5, 'n': 0})
        return '回踩再启动', c['rate'] or 0.0, c['n']
    if green_end and f['zt20'] >= 1:
        c = combos.get('画像H：绿柱末期+近20日有涨停', {'rate': 6.2, 'n': 0})
        return '绿柱末期观察', c['rate'] or 0.0, c['n']
    if red and f['zt20'] >= 3:
        c = (bands.get('近20日涨停') or [{}] * 4)[3]
        return '强势加速·连板基因', c.get('rate') or 0.0, c.get('n', 0)
    if red and f['vol_vs_m5'] > 2.5:
        c = (bands.get('当日量比') or [{}] * 5)[4]
        return '强势加速·巨量', c.get('rate') or 0.0, c.get('n', 0)
    if red and f['zt20'] >= 1:
        c = combos.get('画像D：红柱+近20日涨停≥1', {'rate': 7.2, 'n': 0})
        return '强势加速', c['rate'] or 0.0, c['n']
    if red and f['zt60'] >= 1:
        c = combos.get('画像A：红柱初期+有涨停基因', {'rate': 5.6, 'n': 0})
        return '红柱观察', c['rate'] or 0.0, c['n']
    if red and f['ret20'] < 0 and f['ret10'] > 0:
        c = combos.get('画像I：红柱+回踩结构但无基因', {'rate': 0.9, 'n': 0})
        return '无基因·低概率', c['rate'] or 0.0, c['n']
    c = (bands.get('近60日涨停') or [{'rate': 0.2, 'n': 0}])[0]
    return '无基因·低概率', c.get('rate') or 0.0, c.get('n', 0)


def features(kl, board, sim_date=None, proj=1.0):
    days = [x['day'][:10] for x in kl]
    last = sim_date if (sim_date and sim_date in days) else days[-1]
    if last not in days:
        return None
    i = days.index(last)
    c = [float(x['close']) for x in kl[:i + 1]]
    v = [float(x['volume']) for x in kl[:i + 1]]
    if len(c) < 25:
        return None
    v = v[:]
    v[-1] = v[-1] / max(proj, 0.05)
    e12, e26 = ema(c, 12), ema(c, 26)
    dif = [a - b for a, b in zip(e12, e26)]
    dea = ema(dif, 9)
    hist = [2 * (d - e) for d, e in zip(dif, dea)]
    gd = 0
    for h in reversed(hist):
        if h < 0:
            gd += 1
        else:
            break
    m20, m5 = ma(c, 20), ma(c, 5)
    hi60, lo60 = max(c[-60:]), min(c[-60:])
    th = 19.8 if board == '创业板' else 9.8
    avg_v5 = sum(v[-6:-1]) / 5 if sum(v[-6:-1]) > 0 else 1.0
    return {
        'px': round(c[-1], 2),
        'dist_ma20': round((c[-1] - m20) / m20 * 100, 1) if m20 else 0.0,
        'green_days': gd,
        'hist': round(hist[-1], 3),
        'vol_vs_m5': round(v[-1] / avg_v5, 2),
        'ret10': round((c[-1] / c[-11] - 1) * 100, 1),
        'ret20': round((c[-1] / c[-21] - 1) * 100, 1),
        'pos60': round((c[-1] - lo60) / (hi60 - lo60) * 100, 1) if hi60 > lo60 else 100.0,
        'zt20': sum(1 for k in range(max(1, i - 19), i + 1) if day_chg(c, k) >= th),
        'zt60': sum(1 for k in range(max(1, i - 59), i + 1) if day_chg(c, k) >= th),
        'ma5_gt_ma20': m5 > m20,
    }


def board_of(sym):
    if sym.startswith('sh60'):
        return '沪主板'
    if sym.startswith('sz00'):
        return '深主板'
    return None


def load_hq(sim=None):
    if sim:
        date = DU.resolve_mmdd(sim)
        ymd = date.replace('-', '')
        cache_fn = 'hq_cache_%s.json' % ymd
        hq = json.load(open(cache_fn, encoding='utf-8')) if os.path.exists(cache_fn) else {}
        if not hq:
            return P.get_all_pool(), date
        out = {}
        for sym, x in hq.items():
            out[sym] = {'symbol': sym, 'name': x.get('name') or sym,
                        'changepercent': x.get('chg') or 0, 'trade': x.get('trade') or 0,
                        'mktcap': (x.get('mktcap_yi') or 0) * 1e4,
                        'amount': (x.get('amount_yi') or 0) * 1e8,
                        'turnoverratio': x.get('turn') or 0}
        return out, date
    pool = P.get_all_pool()
    mkl = P.get_kline('sh000001', 10)
    asof = mkl[-1]['day'] if mkl else DU.bj_today_str('%Y-%m-%d')
    return pool, asof


SIGNAL_SOURCES = [
    ('①', 'greentrend', 'hits'), ('②', 'longgreen', 'hits'), ('③', 'wave_descent', 'hits'),
    ('④', 'oversold', 'items'), ('⑤', 'first_zt_pb', 'hits'), ('⑥', 'reversal', 'hits'),
    ('⑧', 'dormant', 'hits'),
    ('⑩', 'near_zero', 'hits'), ('放量', 'volume_surge_sh', 'hits'), ('深放量', 'volume_surge_sz', 'hits'),
]


def _sym(x):
    s = x.get('symbol') or x.get('sym') or ''
    if s:
        return s
    c = str(x.get('code', ''))
    return ('sh' if c.startswith('6') else 'sz') + c


def load_signals(mmdd, state='多头'):
    out = {}
    for lab, prefix, key in SIGNAL_SOURCES:
        if lab == '④' and state == '多头':
            continue
        fn = '%s_%s.json' % (prefix, mmdd)
        if not os.path.exists(fn):
            continue
        d = json.load(open(fn, encoding='utf-8'))
        for x in d.get(key, []) or []:
            try:
                out.setdefault(_sym(x), set()).add(lab)
            except Exception:
                pass
    hw_fn = '高胜率埋伏_%s.json' % mmdd
    if not os.path.exists(hw_fn):
        _hd, _hmm, _hp = DU.latest_json('高胜率埋伏')
        if _hp:
            hw_fn = _hp
    if os.path.exists(hw_fn):
        d = json.load(open(hw_fn, encoding='utf-8'))
        for pi in range(7):
            for x in d.get('part%d' % pi, []) or []:
                try:
                    out.setdefault(_sym(x), set()).add('埋伏T%d' % (pi + 1))
                except Exception:
                    pass
    return out


def market_state(asof, sim=None):
    kl = P.get_kline('sh000001', 60)
    if not kl:
        return '未知', 0.0, 0.0
    days = [x['day'] for x in kl]
    if sim and asof in days:
        i = days.index(asof)
        kl = kl[:i + 1]
    c = [float(x['close']) for x in kl]
    m20 = sum(c[-20:]) / min(20, len(c))
    return ('空头' if c[-1] < m20 else '多头'), round(c[-1], 2), round(m20, 2)


def maybe_refresh_intraday_snapshot(bj_dt):
    if not (9 <= bj_dt.hour < 15) or bj_dt.weekday() >= 5:
        return
    need_refresh = True
    if os.path.exists('today_bar.json'):
        try:
            age = time.time() - os.path.getmtime('today_bar.json')
            tb = json.load(open('today_bar.json', encoding='utf-8'))
            if tb.get('date') == bj_dt.strftime('%Y-%m-%d') and age < 1200:
                need_refresh = False
        except Exception:
            need_refresh = True
    if need_refresh:
        print('[14:30盘中] 刷新实时快照 fetch_today_bars.py...', flush=True)
        rc = subprocess.run([sys.executable, os.path.join(HERE, 'fetch_today_bars.py')],
                            cwd=HERE, timeout=300)
        if rc.returncode == 0:
            NI.reload_cache()



def get_hot3_sectors(asof_d):
    """统计近 5 个交易日涨停最火的前三申万行业，用于潜力表风口共振加权。"""
    from collections import defaultdict
    sw = BSW.load_cache()
    cnt = defaultdict(int)
    for _d, _mm, fp in DU.list_dated_jsons('daily_limitup', max_date=asof_d)[-5:]:
        try:
            for h in json.load(open(fp, encoding='utf-8')).get('hits', []):
                c = str(h.get('code', ''))
                if not c:
                    continue
                s = ('sh' if c[0] in ('6', '9') else 'sz') + c
                ind = sw.get(s)
                if ind:
                    cnt[ind] += 1
        except Exception:
            pass
    top3 = [k for k, _ in sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))[:3]]
    return top3, sw

_DNA_CLS = {'高活跃': 'dha', '活跃': 'dac', '一般': 'dno', '冷门': 'dcd'}


def render_html(out):
    prof = get_profile()
    reg_profiles = (prof.get('regime') or {}).get('profiles') or {}
    cur_st = out['state'] if out['state'] in ('多头', '空头') else '多头'
    oth_st = '空头' if cur_st == '多头' else '多头'
    is_intraday = out['proj'] < 0.999
    edition = ('盘中尾盘版（成交量按 %.0f%% 交易时长投影全天）' % (out['proj'] * 100)) if is_intraday else '收盘定型版（全天完整量能）'

    if out['state'] == '空头':
        warn = ('<div class="warn"><b>⚠️ 大盘空头：上证 %.2f &lt; MA20 %.2f。</b>'
                '候选仅作涨停基因与技术形态观察，建议观望/轻仓；组内按成交额降序。</div>'
                % (out['sh_close'], out['sh_ma20']))
    else:
        warn = ('<div class="ok">✅ 当前大盘状态：<b>%s</b>（上证 %.2f / MA20 %.2f）· %s</div>'
                % (out['state'], out['sh_close'], out['sh_ma20'], edition))

    kpis = ''.join([
        '<div class="kpi"><div class="kv">%d</div><div class="kt">30-80亿潜力候选</div></div>' % out['n'],
        '<div class="kpi"><div class="kv">%d</div><div class="kt">当日已封板(不可买)</div></div>' % out['n_sealed'],
        '<div class="kpi"><div class="kv">%.2f%%</div><div class="kt">全样本基准次日涨停率</div></div>' % (out['base_rate'] or 2.37),
        '<div class="kpi"><div class="kv">%d</div><div class="kt">命中画像分组数</div></div>' % len(out['groups']),
    ])

    blocks = []
    for pname, items in out['groups'].items():
        if not items:
            continue
        hr = items[0]['hist_rate']
        hn = items[0]['hist_n']
        rp = reg_profiles.get(pname) or {}
        cur_r = (rp.get(cur_st) or {}).get('rate')
        cur_n = (rp.get(cur_st) or {}).get('n') or 0
        oth_r = (rp.get(oth_st) or {}).get('rate')
        reg_badge = ('当前%s次日涨停率 <b>%s</b>(n=%d) · %s %s'
                     % (cur_st, ('%.1f%%' % cur_r) if cur_r is not None else '—', cur_n,
                        oth_st, ('%.1f%%' % oth_r) if oth_r is not None else '—'))
        trs = []
        for idx, r in enumerate(items, 1):
            f = r['f']
            cc = 'up' if r['chg'] > 0 else ('down' if r['chg'] < 0 else '')
            d = r.get('dna') or {}
            dna_td = ('<b class="%s">%s</b><span class="nm">触板%s次</span>'
                      % (_DNA_CLS.get(d.get('label'), 'dno'), d.get('label', '—'),
                         d.get('count') if d.get('count') is not None else '—'))
            hot_b = (' <span style="background:#fee2e2;color:#b91c1c;padding:1px 5px;border-radius:4px;font-size:10.5px;font-weight:700">🔥%s</span>' % r['industry']) if r.get('is_hot') else ('<span class="nm">%s</span>' % r.get('industry', ''))
            sq = r.get('seal_q')
            if sq:
                dna_td += '<span class="nm">前板:%s(%s)</span>' % (sq['slot'], sq['grade'])
            trs.append(
                '<tr><td class="idx">%d</td><td class="name">%s%s</td><td class="code">%s</td>'
                '<td>%s</td><td class="tl">%s</td><td>%s</td><td>%.2f</td>'
                '<td class="%s">%+.2f%%</td>%s<td>%.2f</td><td>%.1f</td><td>%.2f%%</td>'
                '<td>%d天</td><td>%.2f</td><td>%+0.1f%%</td><td>%d / %d</td></tr>'
                % (idx, r['name'], hot_b, r['code'], r['board'], '、'.join(r['src']), dna_td,
                   r['px'], cc, r['chg'], BP.html_td(r.get('bp')), r['amt'], r['mc'], r['turn'],
                   f['green_days'], f['vol_vs_m5'], f['dist_ma20'], f['zt20'], f['zt60'])
            )
        blocks.append(
            '<div class="card"><h2>%s <span class="pmeta">全历史次日涨停率 <b>%.1f%%</b> (n=%d) ｜ %s</span></h2>'
            '<div class="table-scroll"><table>'
            '<tr><th>#</th><th>名称</th><th>代码</th><th>所属板</th><th>命中来源</th><th>股性(130日)</th>'
            '<th>现价</th><th>当日涨跌</th><th>🎯着重买卖点 & 参考仓位</th><th>成交额(亿)</th><th>市值(亿)</th><th>换手</th>'
            '<th>绿柱天数</th><th>量比(5日)</th><th>距MA20</th><th>涨停(20/60日)</th></tr>'
            '%s</table></div></div>'
            % (pname, hr, hn, reg_badge, ''.join(trs))
        )

    if not blocks:
        blocks.append('<div class="card"><div class="empty">今日无符合 30-80 亿主板条件的未封板涨停潜力候选。</div></div>')

    if out['sealed']:
        strs = ''.join(
            '<tr><td>%d</td><td class="name">%s</td><td class="code">%s</td>'
            '<td class="up">%+.2f%%</td><td>%.1f</td><td class="tl">%s</td></tr>'
            % (i, s['name'], s['sym'][2:], s['chg'], s['mc'], '、'.join(s['src']))
            for i, s in enumerate(out['sealed'], 1)
        )
        blocks.append(
            '<div class="card"><h2>当日已封板 · 单列观察（不可买，共 %d 只）</h2>'
            '<div class="table-scroll"><table>'
            '<tr><th>#</th><th>名称</th><th>代码</th><th>当日涨幅</th><th>市值(亿)</th><th>命中来源</th></tr>'
            '%s</table></div></div>' % (len(out['sealed']), strs)
        )

    return """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>涨停潜力表 %(date)s</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f4f6fa;color:#22303f;line-height:1.5;padding:20px}
.wrap{max-width:1260px;margin:0 auto}
header{background:linear-gradient(135deg,#16233a,#243b5e);color:#fff;border-radius:14px;padding:24px 28px;margin-bottom:16px}
header h1{font-size:22px;margin-bottom:6px}header .sub{color:#b9c8de;font-size:13px}
.warn{background:#fdecec;border:1px solid #f3b9b9;color:#a12727;border-radius:10px;padding:14px 18px;font-size:14px;margin-bottom:16px}
.ok{background:#e9f6ec;border:1px solid #b6ddc0;color:#1e6b34;border-radius:10px;padding:12px 18px;font-size:14px;margin-bottom:16px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:18px}
.kpi{background:#fff;border-radius:12px;padding:16px;text-align:center;box-shadow:0 2px 10px rgba(20,40,70,.06)}
.kpi .kv{font-size:26px;font-weight:700;color:#1c3d63}.kpi .kt{font-size:12px;color:#7c8da0;margin-top:4px}
.card{background:#fff;border-radius:14px;padding:22px;box-shadow:0 2px 12px rgba(20,40,70,.06);margin-bottom:18px}
.card h2{font-size:16px;color:#1c3d63;margin-bottom:14px;display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}
.card h2::before{content:"";width:4px;height:18px;background:#c0392b;border-radius:2px;align-self:center}
.pmeta{font-size:12.5px;font-weight:400;color:#5a6b7d}.pmeta b{color:#c0392b}
.table-scroll{overflow-x:auto}
table{width:100%%;border-collapse:collapse;font-size:12.5px}
th,td{padding:8px 7px;text-align:center;white-space:nowrap;border-bottom:1px solid #eef1f5}
th{background:#f0f4fa;color:#4a607a;font-weight:600;font-size:11.5px}
td.name{font-weight:600;text-align:left}td.code{color:#5a6b7d;font-family:monospace}
td.idx{color:#9aa7b5}td.tl{white-space:normal;min-width:90px;text-align:left}
.nm{display:block;font-size:11px;color:#8a99a8}
.dha{color:#c0392b}.dac{color:#d97a1b}.dno{color:#5a6b7d}.dcd{color:#8a99a8}
.up{color:#c0392b;font-weight:600}.down{color:#1a8754;font-weight:600}
.empty{color:#9aa7b5;padding:18px;text-align:center}
.notes{font-size:12px;color:#5a6b7d;line-height:1.9}
.notes li{margin-left:18px;margin-bottom:5px}
footer{text-align:center;color:#a3b0bf;font-size:12px;margin:20px 0 8px}
@media(max-width:760px){body{padding:12px}.kpis{grid-template-columns:repeat(2,1fr)}}
</style></head><body><div class="wrap">
<header><h1>涨停潜力表 · %(date)s</h1>
<div class="sub">全选票信号并集（10 模型 + T+1~T+7 埋伏 + 放量）· 仅沪深主板 30-80 亿 · %(edition)s</div></header>
%(warn)s
<div class="kpis">%(kpis)s</div>
%(blocks)s
<div class="card"><h2>口径说明</h2><ul class="notes">
<li>候选范围：当日全部选股模型 + 高胜率埋伏七窗口 + 沪主板放量信号并集，限定沪深主板、非 ST、总市值 30-80 亿元；当日涨幅 ≥9.8%% 的已封板个股单列「不可买」。</li>
<li>画像率口径：基于 bt_zt_profile 全历史样本滚动回测（基准次日涨停率 %(base).2f%%），同时拆分大盘多头/空头两套环境下的真实历史次日涨停率。</li>
<li>客观技术形态与历史涨停基因统计，涨停属小概率事件，不构成任何买入或卖出建议。</li>
</ul></div>
<footer>技术形态研究 · 涨停基因画像 · 客观记录</footer>
</div></body></html>""" % dict(
        date=out['date'], edition=edition, warn=warn, kpis=kpis,
        blocks=''.join(blocks), base=out['base_rate'] or 2.37
    )


def main():
    try:
        r = subprocess.run([sys.executable, 'bt_zt_profile.py'], timeout=240,
                           capture_output=True, text=True)
        if r.returncode == 0:
            get_profile(force_reload=True)
            print('[画像已刷新]', flush=True)
    except Exception as e:
        print('[画像刷新跳过]', e, flush=True)

    sim = None
    if '--date' in sys.argv:
        sim = sys.argv[sys.argv.index('--date') + 1]
    elif len(sys.argv) > 1 and not sys.argv[1].startswith('--'):
        sim = sys.argv[1]

    bj_dt = DU.bj_now()
    if sim:
        proj = 1.0
    else:
        maybe_refresh_intraday_snapshot(bj_dt)
        proj = 1.0 if bj_dt.hour >= 15 else elapsed_frac(bj_dt)

    hq, asof = load_hq(sim)
    mmdd = DU.mmdd_of(asof)
    state, sh_close, sh_ma20 = market_state(asof, sim)
    signals = load_signals(mmdd, state=state)
    print('[信号并集] %d 只 (日期=%s, MMDD=%s)' % (len(signals), asof, mmdd), flush=True)

    cand, sealed, excluded = [], [], []
    for sym, src in signals.items():
        it = hq.get(sym)
        if not it:
            continue
        b = board_of(sym)
        if not b or P.is_st(it.get('name', '')):
            continue
        mc = float(it.get('mktcap', 0) or 0) / 1e4
        chg = float(it.get('changepercent', 0) or 0)
        if not (MC_MIN <= mc <= MC_MAX):
            excluded.append({'name': it.get('name'), 'mc': round(mc, 1), 'reason': '市值不在30-80'})
            continue
        if chg >= CHG_MAX:
            sealed.append({'sym': sym, 'name': it.get('name'), 'chg': round(chg, 2),
                           'mc': round(mc, 1), 'src': sorted(src)})
            continue
        cand.append((sym, b, it, src))
    print('[候选] %d 只 | 已封板 %d | 市值外剔除 %d | 量投影 %.2f' % (
        len(cand), len(sealed), len(excluded), proj), flush=True)

    sim_date_full = DU.resolve_mmdd(sim) if sim else None

    def work(t):
        sym, b, it, src = t
        kl = P.get_kline(sym, 130)
        if not kl:
            return sym, None, None
        return sym, features(kl, b, sim_date=sim_date_full, proj=proj), kl

    top3_sectors, sw_map = get_hot3_sectors(asof)
    rows, failed, cold_filtered = [], [], []
    cand_map = {t[0]: (t[2], t[3]) for t in cand}
    with ThreadPoolExecutor(max_workers=12) as ex:
        for f in as_completed([ex.submit(work, t) for t in cand]):
            sym, ft, kl = f.result()
            it, src_set = cand_map[sym]
            if not ft:
                failed.append(sym)
                continue
            dna_obj = DNA.dna_info(sym, klines=kl)
            # P2提纯：硬剔除近60日0涨停且近130日0触板的无涨停基因冷门票（历史次日涨停率仅0.2%）
            if ft['zt60'] == 0 and (dna_obj.get('count') or 0) == 0:
                cold_filtered.append({'sym': sym, 'name': it.get('name'), 'mc': round(float(it.get('mktcap', 0) or 0) / 1e4, 1)})
                continue
            cl = classify(ft)
            amt_raw = float(it.get('amount', 0) or 0)
            amt_yi = round(amt_raw / 1e8, 2) if amt_raw > 1e5 else round(amt_raw / 1e4, 2)
            ind = sw_map.get(sym) or '—'
            is_hot = (ind in top3_sectors)
            sq = DNA.seal_quality(sym[2:])
            bp_obj = BP.calc_stock_buy_point(sym, kl, run_d=(sim_date_full or asof), primary_task='T5')
            rows.append({'sym': sym, 'code': sym[2:], 'name': it.get('name'),
                         'board': board_of(sym), 'industry': ind, 'is_hot': is_hot,
                         'seal_q': sq, 'bp': bp_obj, 'src': sorted(src_set),
                         'chg': round(float(it.get('changepercent', 0) or 0), 2),
                         'px': ft['px'], 'amt': amt_yi,
                         'mc': round(float(it.get('mktcap', 0) or 0) / 1e4, 1),
                         'turn': round(float(it.get('turnoverratio', 0) or 0), 2),
                         'dna': dna_obj,
                         'f': ft, 'profile': cl[0], 'hist_rate': cl[1], 'hist_n': cl[2]})
    groups = {}
    for r in rows:
        groups.setdefault(r['profile'], []).append(r)
    order = sorted(groups.keys(), key=lambda k: -max((x['hist_rate'] or 0) for x in groups[k]))
    # P2风口与封板基因优先排序：热门前三风口板块优先 -> 触板活跃次数降序 -> 成交额降序
    groups = {k: sorted(groups[k], key=lambda x: (0 if x.get('is_hot') else 1, -((x.get('dna') or {}).get('count') or 0), -x['amt'])) for k in order}
    sealed.sort(key=lambda x: -x['mc'])

    prof = get_profile()
    out = {'date': asof, 'mmdd': mmdd, 'sim': bool(sim), 'state': state,
           'sh_close': sh_close, 'sh_ma20': sh_ma20, 'proj': round(proj, 3),
           'base_rate': prof.get('base', 2.37), 'n': len(rows), 'n_sealed': len(sealed),
           'n_excluded': len(excluded), 'n_cold_filtered': len(cold_filtered), 'top3_sectors': top3_sectors, 'groups': groups, 'sealed': sealed,
           'excluded': excluded, 'failed': failed}
    jfn = '涨停潜力_%s.json' % mmdd
    hfn = '涨停潜力_%s.html' % mmdd
    json.dump(out, open(jfn, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    open(hfn, 'w', encoding='utf-8').write(render_html(out))
    print('[输出] %s + %s | 入选 %d | 分组 %s | 已封板 %d' % (
        hfn, jfn, len(rows), {k: len(v) for k, v in groups.items()}, len(sealed)), flush=True)
    return out


if __name__ == '__main__':
    main()
