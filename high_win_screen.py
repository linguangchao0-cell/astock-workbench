# -*- coding: utf-8 -*-
"""
高胜率埋伏名单（每日收盘后，T+1 ~ T+7 七窗口 · 多空环境对口与双档正期望升级版）。

升级解决旧版「震荡市/35日回补后七窗口长期 0 票」的三大死锁：
  1) 解开「多空混合 70% 一刀切 + 当前环境 50% 二次剔除」的双向夹杀：
     改为按当日真实大盘状态（多头/空头）优先取对应窗口 T+n 的同环境真实胜率（样本达标时），
     多头日不再被空头历史烂数据拖累，空头日不再用错位的 T+3 口径误杀 T+1/T+5 窗口；
  2) 自适应样本聚合兜底：当 35 日回补期内极细分组（如「①绿柱4天·稳步」）样本不足 8 笔时，
     自动回退参考其同质合并组（如「①绿柱3-5天·稳步」「③CV≤0.6」）的滚动统计，消除碎片化断粮；
  3) 双档透明分级（★核心高胜率档 + ●正期望备选档）：
     - ★核心档：T+1 对口胜率 ≥52% 且均值>0；T+2..T+7 对口胜率 ≥68%（或胜率 ≥60% 且均值 ≥+2.2% 高赔率组）；
     - ●备选档：当某窗口核心档不足 3 只时自动补位（要求正期望均值 ≥+0.8%、对口胜率 T+1≥50% / T+2..7≥56%、
       历史触板率>0 且入选以来未透支涨幅），每窗口最多补 5 只并显式标注，告别整页空白。
  4) 严守无未来函数纪律：永不纳入依赖事后涨停确认的模型⑦，剔除负期望模型⑨，纳入⑥深跌反包核心档，⑧仅限 T+1 隔日窗。
本脚本只做客观形态统计，不构成任何买卖建议。
"""
import glob
import json
import os
import sys
import time
import urllib.request

import date_utils as DU
import regime_env as RE
import buy_point_engine as BP

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)

WIN_CORE_T2_T7 = 68.0     # ★核心档 T+2~T+7 对口胜率门槛（%）
WIN_PAYOFF_T2_T7 = 60.0   # ★核心高赔率档最低胜率（需同时满足平均累计收益 >= +2.2%）
RET_PAYOFF_MIN = 2.2      # ★核心高赔率档平均收益门槛（%）
WIN_CORE_T1 = 52.0        # ★核心档 T+1 胜率门槛（%）

WIN_ALT_T2_T7 = 56.0      # ●正期望备选档 T+2~T+7 最低胜率（%）
WIN_ALT_T1 = 50.0         # ●正期望备选档 T+1 最低胜率（%）
RET_ALT_MIN = 0.80        # ●正期望备选档 T+2~T+7 最低平均收益（%）
RET_ALT_T1_MIN = 0.35     # ●正期望备选档 T+1 最低平均收益（%）

MIN_N_FINE = 8            # 细分形态最小到期样本数
MIN_N_ENV = 6             # 启用同环境专属胜率的最小环境样本数
MAX_SINCE_PCT = 6.5       # 入选以来最大允许涨幅（防追高透支）

# 严禁纳入模型⑦（依赖信号后1-3日涨停确认，有未来函数）与模型⑨（全窗口负期望）
ALLOWED_TASKS = {'T1', 'T2', 'T3', 'T4', 'T5', 'T6', 'T8', 'T10'}

TASK_NAME = {
    'T1': '①MACD绿柱', 'T2': '②长绿柱转红', 'T3': '③峰谷回落',
    'T4': '④超跌回踩', 'T5': '⑤首板回踩', 'T6': '⑥深跌反包',
    'T8': '⑧地量放量', 'T10': '⑩绿柱贴零轴',
}
HQ_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"}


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


def valid_record(r):
    tk = r.get('task')
    if tk not in ALLOWED_TASKS:
        return False
    if tk == 'T6' and r.get('tier') and r.get('tier') != '核心档':
        return False
    return True


def detail_key(r):
    tk = r['task']
    if tk == 'T1':
        return '绿柱%d天%s' % (r.get('days', 0), '·稳步' if r.get('steady') else '')
    if tk == 'T10':
        return '绿柱%d天' % r.get('days', 0)
    if tk == 'T2':
        return r.get('state') or '贴零轴'
    if tk == 'T4':
        return '超跌回踩'
    if tk == 'T5':
        return '首板回踩'
    if tk == 'T6':
        return '深跌核心档'
    if tk == 'T8':
        return '地量放量'
    cv = r.get('cv') if r.get('cv') is not None else 0.7
    if cv <= 0.5:
        return 'CV≤0.5'
    if cv <= 0.6:
        return 'CV0.5-0.6'
    if cv <= 0.7:
        return 'CV0.6-0.7'
    return 'CV>0.7'


def coarse_key(r):
    """当 35 日回补窗口内细分键样本不足 8 笔时，回退至同质合并波段键防止优质形态断粮。"""
    tk = r['task']
    if tk == 'T1':
        d = int(r.get('days') or 0)
        st = '·稳步' if r.get('steady') else ''
        band = '1-2天' if d <= 2 else ('3-5天' if d <= 5 else '6-7天')
        return '绿柱%s%s' % (band, st)
    if tk == 'T10':
        d = int(r.get('days') or 0)
        band = '1-3天' if d <= 3 else ('4-6天' if d <= 6 else '7-10天')
        return '贴零绿柱%s' % band
    if tk == 'T3':
        cv = r.get('cv') if r.get('cv') is not None else 0.7
        return 'CV≤0.6合并' if cv <= 0.6 else 'CV≤0.7合并'
    return detail_key(r)


def win_stats(rs):
    """计算 T+1..T+7 全窗口：w=累计胜率、r=平均累计收益、z=区间触板率、rem_w=剩余2日增量胜率、n=到期样本。"""
    out = {}
    for n in range(1, 8):
        t = [r for r in rs if len(r.get('per_day', [])) >= n]
        nn = len(t)
        out['n%d' % n] = nn
        if not t:
            out['w%d' % n] = out['r%d' % n] = out['z%d' % n] = out['rem_w%d' % n] = None
            continue
        out['w%d' % n] = round(sum(1 for r in t if r['per_day'][n - 1]['cum'] > 0) * 100.0 / nn, 1)
        out['r%d' % n] = round(sum(r['per_day'][n - 1]['cum'] for r in t) / nn, 2)
        out['z%d' % n] = round(sum(1 for r in t if any(p.get('zt') for p in r['per_day'][:n])) * 100.0 / nn, 1)
        if n <= 2:
            out['rem_w%d' % n] = out['w%d' % n]
        else:
            # 剩余 2 日增量收益：对比 T+n 与 T+(n-2)（即运行日 D 收盘）的累计涨跌差
            incs = []
            for r in t:
                c_end = r['per_day'][n - 1]['cum']
                c_now = r['per_day'][n - 3]['cum']
                base_now = 100.0 + c_now
                inc = ((100.0 + c_end) / base_now - 1.0) * 100.0 if base_now > 10 else (c_end - c_now)
                incs.append(inc)
            out['rem_w%d' % n] = round(sum(1 for v in incs if v > 0) * 100.0 / len(incs), 1)
    return out


def board_of(symbol):
    code = symbol[2:]
    if symbol.startswith('sh'):
        return '科创板' if code.startswith('688') else '沪主板'
    if code.startswith(('300', '301', '302')):
        return '创业板'
    return '深主板'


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
                'name': r.get('name', ''),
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
    import platform_pullback_screen as P
    kl = P.get_kline('sh000001', 120)
    days = [x['day'] for x in kl]
    if run_d not in days:
        return False, None
    i = days.index(run_d)
    closes = [float(x['close']) for x in kl]
    ma20 = sum(closes[max(0, i - 19):i + 1]) / min(20, i + 1)
    return closes[i] < ma20, ma20


def build_group_tables(records):
    """同时构建细分形态与合并波段的全历史 & 多/空分环境滚动胜率表（精确对齐每个 T+n 窗口）。"""
    fine_all, coarse_all = {}, {}
    fine_env, coarse_env = {}, {}

    state_cache = {}
    for r in records:
        if not valid_record(r):
            continue
        d0 = r['date']
        if d0 not in state_cache:
            try:
                state_cache[d0] = RE.state_of(d0)
            except Exception:
                state_cache[d0] = None
        st = state_cache[d0]
        fk = (r['task'], detail_key(r))
        ck = (r['task'], coarse_key(r))
        fine_all.setdefault(fk, []).append(r)
        coarse_all.setdefault(ck, []).append(r)
        if st in ('多头', '空头'):
            fine_env.setdefault(fk, {'多头': [], '空头': []})[st].append(r)
            coarse_env.setdefault(ck, {'多头': [], '空头': []})[st].append(r)

    gw_fine = {k: win_stats(v) for k, v in fine_all.items()}
    gw_coarse = {k: win_stats(v) for k, v in coarse_all.items()}
    ew_fine = {k: {'多头': win_stats(v['多头']), '空头': win_stats(v['空头'])} for k, v in fine_env.items()}
    ew_coarse = {k: {'多头': win_stats(v['多头']), '空头': win_stats(v['空头'])} for k, v in coarse_env.items()}
    return gw_fine, gw_coarse, ew_fine, ew_coarse


def evaluate_record_for_window(r, n, cur_state, gw_fine, gw_coarse, ew_fine, ew_coarse):
    """返回 None 或达标字典（含 tier='A' 核心档 / 'B' 正期望备选档，以及对口窗口真实环境胜率）。"""
    tk = r['task']
    # 模型⑧地量放量属隔日超短，仅允许参选 T+1 窗口
    if tk == 'T8' and n > 1:
        return None

    fk = (tk, detail_key(r))
    ck = (tk, coarse_key(r))
    st_all = gw_fine.get(fk) or {}
    env_pair = ew_fine.get(fk) or {}
    used_coarse = False

    nn_all = st_all.get('n%d' % n) or 0
    if nn_all < MIN_N_FINE:
        c_st = gw_coarse.get(ck) or {}
        if (c_st.get('n%d' % n) or 0) >= MIN_N_FINE:
            st_all = c_st
            env_pair = ew_coarse.get(ck) or {}
            nn_all = st_all.get('n%d' % n) or 0
            used_coarse = True
        elif tk == 'T6' and nn_all >= 3:
            # ⑥深跌反包核心档属低频高赔率，允许 >=3 笔近期到期样本结合严苛正均值参选
            pass
        else:
            return None

    w_all = st_all.get('w%d' % n)
    r_all = st_all.get('r%d' % n)
    z_all = st_all.get('z%d' % n) or 0.0
    rem_w = st_all.get('rem_w%d' % n)
    if w_all is None or r_all is None:
        return None

    oth_state = '多头' if cur_state == '空头' else '空头'
    cur_cell = (env_pair.get(cur_state) or {})
    oth_cell = (env_pair.get(oth_state) or {})
    cur_w = cur_cell.get('w%d' % n)
    cur_r = cur_cell.get('r%d' % n)
    cur_n = cur_cell.get('n%d' % n) or 0
    oth_w = oth_cell.get('w%d' % n)
    oth_n = oth_cell.get('n%d' % n) or 0

    # 防多空环境错配（精确对齐当前窗口 T+n，修复旧版固定查 T+3 的错位 Bug）：
    # 若该形态在当前多/空环境下的 T+n 样本 >= 6 且胜率 < 48%（或均值为负），直接剔除！
    if cur_n >= MIN_N_ENV:
        if (cur_w is not None and cur_w < 48.0) or (cur_r is not None and cur_r <= -0.2):
            return None
        # 对口有效胜率：当前环境样本充足时，直接采用当前环境真实胜率与均值！
        eff_w = cur_w
        eff_r = cur_r if cur_r is not None else r_all
        eff_n = cur_n
    else:
        eff_w = w_all
        eff_r = r_all
        eff_n = nn_all

    # 剩余窗口增量胜率保护：避免前几天涨完、最后 2 天历史胜率已跌破 48% 的强弩之末分组
    if n >= 3 and rem_w is not None and rem_w < 48.0:
        return None

    tier = None
    if n == 1:
        if eff_w >= WIN_CORE_T1 and eff_r > 0:
            tier = 'A'
        elif eff_w >= WIN_ALT_T1 and eff_r >= RET_ALT_T1_MIN and z_all > 0:
            tier = 'B'
    else:
        if (eff_w >= WIN_CORE_T2_T7 and eff_r > 0) or (eff_w >= WIN_PAYOFF_T2_T7 and eff_r >= RET_PAYOFF_MIN):
            tier = 'A'
        elif eff_w >= WIN_ALT_T2_T7 and eff_r >= RET_ALT_MIN and z_all > 0:
            tier = 'B'

    if not tier:
        return None

    return {
        'record': r,
        'tier': tier,
        'win': eff_w,
        'ret_avg': eff_r,
        'zt_rate': z_all,
        'rem_w': rem_w,
        'n': eff_n,
        'w_all': w_all,
        'n_all': nn_all,
        'used_coarse': used_coarse,
        'env_cur': cur_state,
        'env_cur_w': cur_w,
        'env_cur_n': cur_n,
        'env_oth': oth_state,
        'env_oth_w': oth_w,
        'env_oth_n': oth_n,
    }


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

    bear, ma20 = is_bear_market(run_d)
    cur_state = '空头' if bear else '多头'

    # T+1 回看当日选票；T+N（N>=2）回看 D-(N-2) 选票，次日买入留 2 个交易日兑现窗口
    t0s = [days[max(0, di - max(0, n - 2))] for n in range(1, 8)]

    records = json.load(open(latest_review_fn(), encoding='utf-8')).get('records', [])
    gw_fine, gw_coarse, ew_fine, ew_coarse = build_group_tables(records)

    hq = load_hq(run_d)
    import inst_hold
    import stock_dna as DNA

    def build_window_rows(t0, n):
        cands_a, cands_b = [], []
        seen_syms = set()
        # 同日同一只股票命中多个模型时，优先取对口胜率最高的一条记录去重
        day_recs = [r for r in records if r.get('date') == t0 and valid_record(r)]
        evals = []
        for r in day_recs:
            ev = evaluate_record_for_window(r, n, cur_state, gw_fine, gw_coarse, ew_fine, ew_coarse)
            if ev:
                evals.append(ev)
        evals.sort(key=lambda x: (0 if x['tier'] == 'A' else 1, -x['win'], -x['ret_avg']))

        for ev in evals:
            r = ev['record']
            sym = r['symbol']
            if sym in seen_syms:
                continue
            q = hq.get(sym, {})
            cur = q.get('trade')
            base_in = r.get('trade_in')
            since = round((cur / base_in - 1) * 100, 2) if (cur and base_in) else None
            # 过滤短线已大幅透支标的（核心档限 +6.5%，备选档从严限 +4.5%）
            lim_since = MAX_SINCE_PCT if ev['tier'] == 'A' else 4.5
            if n >= 2 and since is not None and since > lim_since:
                continue

            seen_syms.add(sym)
            code = sym[2:]
            ii = inst_hold.inst_info(code)
            det_lbl = detail_key(r) + ('(合并样本)' if ev['used_coarse'] else '')
            item = {
                'name': r['name'], 'code': code, 'board': board_of(sym),
                'task': r['task'], 'detail': det_lbl,
                'amb_tier': ev['tier'],
                'win': ev['win'], 'n': ev['n'],
                'ret_avg': ev['ret_avg'], 'zt_rate': ev['zt_rate'], 'rem_w': ev['rem_w'],
                'w_all': ev['w_all'], 'n_all': ev['n_all'],
                'cur': cur, 'chg': q.get('chg'), 'since': since,
                'amount_yi': q.get('amount_yi'), 'mktcap_yi': q.get('mktcap_yi'),
                'is_inst': bool(ii and ii[0]),
                'env_cur': ev['env_cur'], 'env_cur_w': ev['env_cur_w'], 'env_cur_n': ev['env_cur_n'],
                'env_oth': ev['env_oth'], 'env_oth_w': ev['env_oth_w'], 'env_oth_n': ev['env_oth_n'],
            }
            if ev['tier'] == 'A':
                cands_a.append(item)
            else:
                cands_b.append(item)

        # 若 ★核心高胜率档充足（>=3 只），只输出纯核心档；若震荡市核心档不足 3 只，按正期望补入最多 5 只 ●备选档（优先 30-80 亿核心市值）
        if len(cands_a) >= 3:
            return cands_a
        cands_b.sort(key=lambda x: (
            0 if (x.get('mktcap_yi') is not None and 30.0 <= x['mktcap_yi'] <= 80.0) else 1,
            -x['ret_avg'], -x['win'], -(x.get('amount_yi') or 0)
        ))
        need_b = min(len(cands_b), max(0, 5 - len(cands_a)))
        return cands_a + cands_b[:need_b]

    all_rows = [build_window_rows(t0s[k], k + 1) for k in range(7)]

    def _sym_of(x):
        return ('sh' if x['code'].startswith('6') else 'sz') + x['code']

    all_syms = list({_sym_of(x) for rs in all_rows for x in rs})
    if all_syms:
        DNA.ensure_fresh(all_syms, run_d)
        _bp_map = BP.compute_for_symbols({_sym_of(x): x.get('task', 'T1') for rs in all_rows for x in rs}, run_d=run_d)
    else:
        _bp_map = {}

    for rs in all_rows:
        for x in rs:
            x['dna'] = DNA.dna_info(_sym_of(x))
            x['bp'] = _bp_map.get(_sym_of(x))
        if bear:
            rs.sort(key=lambda x: (0 if x.get('amb_tier') == 'A' else 1, -(x['amount_yi'] or 0)))
        else:
            rs.sort(key=lambda x: (
                0 if x.get('amb_tier') == 'A' else 1,
                0 if (x.get('bp') or {}).get('is_resonance') else 1,
                -x['win'], -(x['amount_yi'] or 0)
            ))

    html = render(run_d, t0s, all_rows, bear, ma20)
    mmdd = run_d.replace('-', '')[4:]
    out_html = '高胜率埋伏_%s.html' % mmdd
    open(out_html, 'w', encoding='utf-8').write(html)
    payload = {
        'date': run_d, 'bear': bear,
        'thresholds': {'t1_core': WIN_CORE_T1, 't2_t7_core': WIN_CORE_T2_T7, 't2_t7_alt': WIN_ALT_T2_T7},
        't0s': t0s,
    }
    for k in range(7):
        payload['t0_t%d' % (k + 1)] = t0s[k]
        payload['part%d' % k] = all_rows[k]
    json.dump(payload, open('高胜率埋伏_%s.json' % mmdd, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    counts = ' | '.join('T+%d %d只(A:%d/B:%d)' % (
        k + 1, len(all_rows[k]),
        sum(1 for x in all_rows[k] if x.get('amb_tier') == 'A'),
        sum(1 for x in all_rows[k] if x.get('amb_tier') == 'B'),
    ) for k in range(7))
    print('生成 %s | %s | 大盘%s' % (out_html, counts, cur_state))


def _fmt(v, nd=2, suf=''):
    return ('%.' + str(nd) + 'f' + suf) % v if v is not None else '—'


def env_cell(x):
    cur, oth = x.get('env_cur'), x.get('env_oth')
    w, n = x.get('env_cur_w'), x.get('env_cur_n') or 0
    ow = x.get('env_oth_w')
    if w is None:
        return ('<b class="envcur">%s —</b><span class="n">全历史 %.1f%%(n=%d) · %s %s</span>'
                % (cur or '', x.get('w_all') or 0, x.get('n_all') or 0,
                   oth or '', ('%.1f%%' % ow) if ow is not None else '—'))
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
        tier_badge = ('<span class="tier-a">★核心</span>' if x.get('amb_tier') == 'A'
                      else '<span class="tier-b">●备选</span>')
        ret_txt = ('均值 %+.2f%%' % x['ret_avg']) if x.get('ret_avg') is not None else ''
        trs.append(
            '<tr><td class="idx">%d</td><td class="name">%s %s</td><td class="code">%s</td>'
            '<td>%s</td><td>%s</td><td class="detail">%s</td><td class="dnacell">%s</td>'
            '<td><b class="hot-win">%.1f%%</b><span class="n">n=%d · %s</span></td>'
            '<td class="envcell">%s</td><td>%s</td><td class="%s">%s</td>'
            '<td class="%s">%s</td>%s<td>%s</td><td>%s</td><td>%s</td></tr>'
            % (i, x['name'], tier_badge, x['code'].upper(), x['board'], TASK_NAME.get(x['task'], x['task']),
               x['detail'], dna_cell(x), x['win'], x['n'], ret_txt,
               env_cell(x), _fmt(x['cur']), chg_cls, ('%+.2f%%' % chg) if chg is not None else '—',
               since_cls, ('%+.2f%%' % since) if since is not None else '—', BP.html_td(x.get('bp')),
               _fmt(x['amount_yi']), _fmt(x['mktcap_yi'], 1), inst))
    return ''.join(trs)


def render(run_d, t0s, all_rows, bear, ma20):
    counts = [len(rs) for rs in all_rows]
    n_core = sum(1 for rs in all_rows for x in rs if x.get('amb_tier') == 'A')
    n_inst = sum(1 for rs in all_rows for x in rs if x['is_inst'])
    bear_bar = ''
    if bear and ma20:
        bear_bar = (
            '<div class="warn"><b>⚠️ 大盘空头：上证收盘低于 20 日均线（MA20 %.2f）。</b>'
            '已自动切换按「空头环境真实对口胜率」严选抗跌/逆势正期望分组，建议轻仓并严守参考买点低吸。</div>' % ma20)

    def block(n, t0, rows):
        body = table_rows(rows) if rows else (
            '<tr class="empty"><td colspan="16">本窗口暂无满足当前大盘环境正期望门槛的标的（宁缺毋滥，规避负期望环境错配）。</td></tr>')
        if n == 1:
            title = '○ T+1 埋伏提醒（回看 %s 当日选票 ｜ 次日参考买点低吸、隔日兑现）' % t0
        else:
            title = ('%s T+%d 埋伏提醒（回看 %s 选票 ｜ 次日买入（T+%d）、T+%d 兑现，剩余 2 日窗口）'
                     % ('○●◆★▲▽'[n - 2], n, t0, n - 1, n))
        return (
            '<div class="card"><h2>%s</h2><div class="table-scroll"><table>'
            '<tr><th>#</th><th>名称 / 档位</th><th>代码</th><th>所属板</th><th>模型</th><th>细分形态</th><th>股性</th>'
            '<th>对口胜率/期望</th><th>多空环境拆分(同窗口)</th><th>现价</th><th>当日涨跌</th><th>入选以来</th>'
            '<th>参考买点 / 5日线·前板均价</th><th>成交额(亿)</th><th>市值(亿)</th><th>机构</th></tr>%s</table></div></div>'
            % (title, body))

    blocks = [block(k + 1, t0s[k], all_rows[k]) for k in range(7)]

    kpi_cards = []
    for k in range(7):
        kpi_cards.append('<div class="kpi"><div class="v">%d</div><div class="l">T+%d 埋伏（只）</div></div>'
                         % (counts[k], k + 1))
    kpi_cards.append('<div class="kpi"><div class="v">%d / %d</div><div class="l">★核心档 / 机构票</div></div>' % (n_core, n_inst))

    return """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>高胜率埋伏名单 · %(run_d)s</title>
<style>
  * { box-sizing: border-box; }
  body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
         margin: 0; padding: 20px 14px 44px; background: #f4f6fa; color: #1d2733; }
  .wrap { max-width: 1280px; margin: 0 auto; }
  header { background: linear-gradient(135deg, #1b3a6b, #2a5298); color: #fff;
           padding: 20px 24px; border-radius: 12px; margin-bottom: 16px;
           box-shadow: 0 4px 14px rgba(27,58,107,0.16); }
  header h1 { margin: 0 0 6px; font-size: 20px; font-weight: 700; }
  header .sub { font-size: 13px; opacity: 0.88; line-height: 1.6; }
  .warn { background: #fff4e5; border-left: 4px solid #e67e22; color: #7a4100;
          padding: 12px 16px; border-radius: 8px; margin-bottom: 16px; font-size: 13.5px; }
  .kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 16px; }
  .kpi { background: #fff; border-radius: 10px; padding: 14px 16px;
         box-shadow: 0 1px 4px rgba(0,0,0,0.05); text-align: center; }
  .kpi .v { font-size: 24px; font-weight: 700; color: #1b3a6b; }
  .kpi .l { font-size: 12.5px; color: #6b7785; margin-top: 4px; }
  .card { background: #fff; border-radius: 12px; padding: 16px 18px 18px;
          margin-bottom: 16px; box-shadow: 0 1px 6px rgba(0,0,0,0.05); }
  .card h2 { margin: 0 0 12px; font-size: 15.5px; color: #1b3a6b;
             border-left: 4px solid #2a5298; padding-left: 10px; }
  .table-scroll { overflow-x: auto; }
  table { width: 100%%; border-collapse: collapse; font-size: 13px; }
  th, td { padding: 9px 8px; text-align: right; border-bottom: 1px solid #eef1f6; white-space: nowrap; }
  th { background: #f7f9fc; color: #4c5968; font-weight: 600; font-size: 12px; }
  th:nth-child(-n+7), td:nth-child(-n+7) { text-align: left; }
  td.idx, th:first-child { text-align: center; color: #8b96a5; width: 32px; }
  td.name { font-weight: 600; color: #1a2533; }
  td.code { font-family: "SF Mono", Menlo, monospace; color: #556270; }
  td.detail { color: #3a4a5c; }
  tr:hover td { background: #f9fbff; }
  tr.empty td { text-align: center; color: #8b96a5; padding: 24px 8px; }
  .tier-a { display: inline-block; padding: 1px 6px; border-radius: 5px; font-size: 11px;
            font-weight: 700; background: #fee2e2; color: #b91c1c; margin-left: 4px; }
  .tier-b { display: inline-block; padding: 1px 6px; border-radius: 5px; font-size: 11px;
            font-weight: 600; background: #eff6ff; color: #1d4ed8; margin-left: 4px; }
  .hot-win { color: #c0392b; font-size: 13.5px; }
  .n { display: block; font-size: 11px; color: #8b96a5; font-weight: 400; }
  .up { color: #d13b3b; font-weight: 600; }
  .down { color: #1e9e58; font-weight: 600; }
  .inst-badge { display: inline-block; padding: 2px 8px; border-radius: 10px;
                background: #e8f0fe; color: #1a56db; font-size: 11.5px; font-weight: 600; }
  .non-inst { display: inline-block; padding: 2px 8px; border-radius: 10px;
              background: #f1f3f7; color: #7a8694; font-size: 11.5px; }
  .envcell { line-height: 1.3; }
  .envcur { color: #1b3a6b; font-size: 13px; }
  .dnacell { line-height: 1.3; }
  .dha { color: #c0392b; font-size: 13px; }
  .dac { color: #d97706; font-size: 13px; }
  .dno { color: #4c5968; font-size: 13px; }
  .dcd { color: #95a1af; font-size: 13px; font-weight: 500; }
  footer { font-size: 12px; color: #7a8694; line-height: 1.8; padding: 6px 4px 0; }
  @media (max-width: 720px) {
    .kpis { grid-template-columns: repeat(2, 1fr); }
    header h1 { font-size: 17px; }
    table { font-size: 12px; }
    th, td { padding: 7px 6px; }
  }
</style></head><body><div class="wrap">
<header>
  <h1>高胜率埋伏名单 · %(run_d)s（多空对口 × 双档正期望升级版）</h1>
  <div class="sub">按当前大盘状态匹配同窗口(T+n)真实环境胜率 · 自适应样本聚合防碎片断粮 · ★核心档(胜率≥68%%或高赔率) + ●备选档(正期望补位)</div>
</header>
%(bear_bar)s
<div class="kpis">%(kpis)s</div>
%(blocks)s
<footer>
  • 口径说明：同窗口多空对口胜率优先（当前环境样本 n≥6 时直接采用当前环境真实胜率，消除多空混合失真与旧版固定查 T+3 错位）；细分形态样本 &lt;8 笔时自动回退同质合并波段统计。<br>
  • 分档标准：<b>★核心</b>＝T+1 对口胜率 ≥52%% 且均值&gt;0，T+2..T+7 对口胜率 ≥68%%（或 ≥60%% 且均值 ≥+2.2%%）；<b>●备选</b>＝核心档不足 3 只时补位展示的正期望有涨停基因标的（30-80 亿市值优先）。<br>
  • 客观历史形态回测统计，不构成任何买卖建议。
</footer>
</div></body></html>
""" % {'run_d': run_d, 'bear_bar': bear_bar, 'kpis': ''.join(kpi_cards),
       'blocks': '\n'.join(blocks)}


if __name__ == '__main__':
    main()
