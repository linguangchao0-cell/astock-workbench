# -*- coding: utf-8 -*-
"""全选票涨停回溯归因 & 作战卡自进化引擎（missed_zt_attribution.py · V4.1 核心进化大脑）。

每日 15:05 收盘自动在 battle_plan_daily.py 之前运行：
  1) 回溯全部 18 个选股源前一交易日（及滚动近 10 日）选出的所有主板股票中当日真实封死涨停的标的；
  2) 逐只解剖「为什么昨晚《明日实战浓缩作战卡》里没有它」（精确到 8 大漏斗关口 C1~C8 及合格池名次/分差，并核查 09:25 竞价是否已补捉）；
  3) 提炼漏板规律生成 battle_card_tuning.json，实时驱动今晚作战卡解锁盲区、动态提权高频出板模型并增设 1~2 只『🧬漏板回溯补位席』。
客观历史回溯统计与自适应参数校准，不构成任何买卖建议。
"""
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
import glob
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import date_utils as DU
import buy_point_engine as BP
import build_sw_industry as BSW
import incubation_tracker as INC


def limit_px_10(prev_c):
    return float(Decimal(str(float(prev_c) * 1.10)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def clean_code(c):
    s = str(c or '').strip().lower()
    return s[2:] if s.startswith(('sh', 'sz', 'bj')) else s


def to_sym(c):
    code = clean_code(c)
    if len(code) != 6 or not code.isdigit():
        return ''
    return ('sh' if code.startswith('6') else 'sz') + code


def is_mainboard(sym, name=''):
    code = clean_code(sym)
    if len(code) != 6 or not code.isdigit() or not (code.startswith('60') or code.startswith('00')):
        return False
    nm = (name or '').upper()
    return not (any(k in nm for k in ('ST', '退', 'PT')) or nm.startswith(('N', 'C')))


CAUSE_META = {
    'C1_UNLINKED_POOL':   ('源池隔离未直通', '仅命中⑧地量倍量/10日洗盘留存档/⑥观察/⑦蓄势，旧漏斗未直通初筛'),
    'C2_PREV_ALREADY_ZT': ('前日已板连板股', '前一日已封死涨停属连板接力，按纪律由09:25竞价与硬板二波池接管'),
    'C3_MKTCAP_GATE':     ('市值卡30-80亿外', '处于20~30亿小微弹性或80~130亿风口中军带，单模型被30-80亿死门槛卡出'),
    'C4_ICEBREAKER_GENE': ('首板破冰无前板', '蓄势后首次放量启动首板，因近60/130日0涨停被冷门票规则一刀切误筛'),
    'C5_ENV_WINRATE':     ('历史分组胜率<46%', '所属细分形态历史对口环境T+3胜率偏低被过滤'),
    'C6_INDUSTRY_QUOTA':  ('同行业≤2只挤出', '已进合格池但同申万行业前2名已满额，属主线爆发第3梯队龙头'),
    'C7_TRACK_QUOTA':     ('进攻轨配额挤出', '已进合格池但当日进攻轨名额已满被跳过'),
    'C8_SCORE_OUTRANKED': ('合格池总分惜败', '已过全部门槛进入合格池，但综合评分排在Top5~8名额之外'),
}


def collect_all_picks_on_date(d_prev, sw_map):
    mm = DU.mmdd_of(d_prev)
    universe = {}

    def _rec(sym_or_code, name, src_tag, fam_code=None, entered_bp_raw=True):
        s = to_sym(sym_or_code)
        if not s or not is_mainboard(s, name):
            return
        it = universe.setdefault(s, {
            'symbol': s, 'code': s[2:], 'name': name or '',
            'sources': [], 'families': set(), 'entered_bp_raw': False,
        })
        if name and not it['name']:
            it['name'] = name
        if src_tag not in it['sources']:
            it['sources'].append(src_tag)
        if fam_code:
            it['families'].add(fam_code)
        if entered_bp_raw:
            it['entered_bp_raw'] = True

    MODEL_FILES = [
        ('greentrend',      'hits',  '①绿柱趋势',     'F_T1',   True),
        ('longgreen',       'hits',  '②零轴转红',     'F_ZERO', True),
        ('wave_descent',    'hits',  '③峰谷回落',     'F_T3',   True),
        ('oversold',        'items', '④超跌回踩',     'F_T4',   False),
        ('first_zt_pb',     'hits',  '⑤首板回踩',     'F_T5',   True),
        ('platform_pb',     'hits',  '⑦平台回踩原池', None,     False),
        ('dormant',         'hits',  '⑧地量倍量',     'F_T8',   False),
        ('cons9',           'hits',  '⑨首板洗盘',     None,     False),
        ('near_zero',       'hits',  '⑩贴零轴',       'F_ZERO', True),
        ('volume_surge_sh', 'hits',  '沪1.3x放量',    'F_VS',   True),
        ('volume_surge_sz', 'hits',  '深1.3x良性放量','F_VS',   True),
    ]
    for pref, lkey, lbl, fam, in_raw in MODEL_FILES:
        fn = '%s_%s.json' % (pref, mm)
        if not os.path.exists(fn) or DU.json_file_date(fn, ref_date=d_prev) != d_prev:
            continue
        try:
            for h in (json.load(open(fn, encoding='utf-8')).get(lkey) or []):
                s = h.get('symbol') or h.get('sym') or h.get('code')
                if pref == 'volume_surge_sh' and not h.get('quality_ok', (h.get('chg') or 0) > 0):
                    _rec(s, h.get('name', ''), '沪放量(分歧档)', None, False)
                else:
                    _rec(s, h.get('name', ''), lbl, fam, in_raw)
        except Exception:
            pass

    fn6 = 'reversal_%s.json' % mm
    if os.path.exists(fn6) and DU.json_file_date(fn6, ref_date=d_prev) == d_prev:
        try:
            d6 = json.load(open(fn6, encoding='utf-8'))
            for h in (d6.get('hits') or []):
                is_core = (h.get('tier') == '核心档')
                _rec(h.get('symbol') or h.get('sym'), h.get('name', ''),
                     '⑥深跌反包核心' if is_core else '⑥深跌反包普通档',
                     'F_T6' if is_core else None, is_core)
            for w in (d6.get('watch') or [])[:25]:
                _rec(w.get('symbol') or w.get('sym'), w.get('name', ''), '⑥洗盘待反包观察', None, False)
        except Exception:
            pass

    fn_hw = '高胜率埋伏_%s.json' % mm
    if os.path.exists(fn_hw) and DU.json_file_date(fn_hw, ref_date=d_prev) == d_prev:
        try:
            hd = json.load(open(fn_hw, encoding='utf-8'))
            for pi in range(7):
                for h in (hd.get('part%d' % pi) or []):
                    _rec(h.get('code'), h.get('name', ''), '高胜率埋伏T+%d' % (pi + 1), 'F_HW', True)
        except Exception:
            pass

    fn_zp = '涨停潜力_%s.json' % mm
    if os.path.exists(fn_zp) and DU.json_file_date(fn_zp, ref_date=d_prev) == d_prev:
        try:
            for grp in (json.load(open(fn_zp, encoding='utf-8')).get('groups') or {}).values():
                for r in grp:
                    _rec(r.get('sym') or r.get('code'), r.get('name', ''), '涨停潜力池', None, False)
        except Exception:
            pass

    fn_reh = 'rehearsal_%s.json' % mm
    if os.path.exists(fn_reh):
        try:
            rd = json.load(open(fn_reh, encoding='utf-8'))
            if DU.normalize_date_str(rd.get('trade_date')) == d_prev:
                for c_k, ci in (rd.get('catalyzed_map') or {}).items():
                    if ci.get('themes'):
                        _rec(c_k, '', '📺联播风口预演', None, True)
        except Exception:
            pass

    fn_inc = 'incubation_%s.json' % mm
    if os.path.exists(fn_inc) and DU.json_file_date(fn_inc, ref_date=d_prev) == d_prev:
        try:
            inc_d = json.load(open(fn_inc, encoding='utf-8'))
            rdy_syms = {to_sym(x.get('symbol') or x.get('code')) for x in (inc_d.get('ready_ambush') or [])[:6]}
            for r in (inc_d.get('active_pool') or []):
                if r.get('stage') == 'BLOWN_CAUTION':
                    continue
                s = to_sym(r.get('symbol') or r.get('code'))
                in_top6 = (s in rdy_syms)
                lbl = ('🔁10日硬板/老票就绪' if in_top6 else ('⏳10日老票留存(%s)' % r.get('stage_label', '')[:6]))
                _rec(s, r.get('name', ''), lbl, 'F_INC' if in_top6 else None, in_top6)
        except Exception:
            pass

    for s, it in universe.items():
        it['industry'] = sw_map.get(s, '—')
    return universe


def load_actual_sealed_zts(d_cur, d_prev, kl_map, hq_latest):
    mm_cur = DU.mmdd_of(d_cur)
    lu_fn = 'daily_limitup_%s.json' % mm_cur
    zts = {}
    if os.path.exists(lu_fn):
        try:
            d = json.load(open(lu_fn, encoding='utf-8'))
            if DU.normalize_date_str(d.get('date')) == d_cur:
                for h in (d.get('hits') or []):
                    s = to_sym(h.get('code'))
                    nm = h.get('name') or ''
                    if not s or not is_mainboard(s, nm):
                        continue
                    fbt_raw = int(h.get('fbt_raw') or 0)
                    hs = float(h.get('hs') or 0.0)
                    amt = float(h.get('amount_yi') or 0.0)
                    is_dead_ow = (0 < fbt_raw <= 92505 and int(h.get('zbc') or 0) == 0 and hs < 1.0 and amt < 0.50)
                    zts[s] = {
                        'symbol': s, 'code': s[2:], 'name': nm,
                        'price': float(h.get('price') or 0),
                        'chg': float(h.get('chg') or 10.0),
                        'lbc': int(h.get('lbc') or 1),
                        'fbt': h.get('fbt') or '涨停',
                        'zbc': int(h.get('zbc') or 0),
                        'is_dead_oneword': is_dead_ow,
                    }
        except Exception:
            pass

    for s, kl in (kl_map or {}).items():
        if s in zts or not is_mainboard(s, (hq_latest.get(s) or {}).get('name', '')):
            continue
        days = [b['day'][:10] for b in kl]
        if d_cur not in days or d_prev not in days:
            continue
        ic = days.index(d_cur)
        if ic < 1:
            continue
        pc = float(kl[ic - 1]['close'])
        bc = kl[ic]
        cc, oc, lc = float(bc['close']), float(bc['open']), float(bc['low'])
        if pc > 0:
            lp = limit_px_10(pc)
            if cc >= lp - 1e-6:
                is_ow = (oc >= lp - 1e-6 and lc >= lp - 1e-6)
                zts[s] = {
                    'symbol': s, 'code': s[2:], 'name': (hq_latest.get(s) or {}).get('name') or s[2:],
                    'price': round(cc, 2), 'chg': round((cc / pc - 1.0) * 100.0, 2),
                    'lbc': 1, 'fbt': '一字封板' if is_ow else '盘中封死',
                    'zbc': 0, 'is_dead_oneword': False,
                }
    return zts


def diagnose_single_miss(sym, pick_info, zt_info, d_prev, bp_data, kl, hq_latest):
    sel_picks = bp_data.get('picks') or []
    qual_pool = bp_data.get('qualified_pool') or []
    emo = bp_data.get('emotion') or {}
    min_sel_score = min([float(x.get('score') or 0) for x in sel_picks], default=0.0)

    qual_by_sym = {x['symbol']: (idx + 1, x) for idx, x in enumerate(qual_pool)}
    sel_ind_cnt = Counter(x.get('industry') for x in sel_picks if x.get('industry') not in (None, '', '—'))
    sel_atk_cnt = sum(1 for x in sel_picks if x.get('track') == 'ATTACK')
    max_atk = 1 if emo.get('phase_code') == 'DEFENSE' else (2 if emo.get('phase_code') == 'SELECTIVE' else 4)

    if sym in qual_by_sym:
        q_rank, q_obj = qual_by_sym[sym]
        q_ind = q_obj.get('industry') or pick_info.get('industry') or '—'
        q_sc = float(q_obj.get('score') or 0.0)
        gap_sc = round(max(0.1, min_sel_score - q_sc), 1)
        if q_ind not in ('', '—', '未知') and sel_ind_cnt[q_ind] >= 2 and q_sc >= min_sel_score - 3.0:
            return ('C6_INDUSTRY_QUOTA',
                    '合格池第%d名(%.1f分)，因同行业[%s]已选满2只被配额挤出' % (q_rank, q_sc, q_ind),
                    q_rank, q_sc)
        if q_obj.get('track') == 'ATTACK' and sel_atk_cnt >= max_atk and q_sc >= min_sel_score:
            return ('C7_TRACK_QUOTA',
                    '合格池第%d名(%.1f分)，因进攻轨上限(%d只)已满被跳过' % (q_rank, q_sc, max_atk),
                    q_rank, q_sc)
        return ('C8_SCORE_OUTRANKED',
                '已进合格池第%d名(%.1f分)，距入选线(%.1f分)仅差 %.1f 分惜败' % (q_rank, q_sc, min_sel_score, gap_sc),
                q_rank, q_sc)

    days = [b['day'][:10] for b in (kl or [])]
    c_prev, chg_prev, zt60_k = None, 0.0, 0
    if kl and d_prev in days:
        ip = days.index(d_prev)
        c_prev = float(kl[ip]['close'])
        if ip >= 1 and float(kl[ip - 1]['close']) > 0:
            p_c = float(kl[ip - 1]['close'])
            chg_prev = (c_prev / p_c - 1.0) * 100.0
        for k in range(max(1, ip - 59), ip + 1):
            pck = float(kl[k - 1]['close'])
            if pck > 0 and float(kl[k]['high']) >= limit_px_10(pck) - 1e-6:
                zt60_k += 1

    if chg_prev >= 9.75 or (zt_info.get('lbc') or 1) >= 2:
        return ('C2_PREV_ALREADY_ZT',
                '前日(%s)已涨停(%+.1f%%)，今属%d连板晋级(归09:25竞价/硬板池)' % (d_prev[5:], chg_prev, max(2, zt_info.get('lbc', 2))),
                None, None)

    if not pick_info.get('entered_bp_raw'):
        return ('C1_UNLINKED_POOL',
                '命中[%s]，旧漏斗未将该通道独立直通作战卡初筛池' % ('+'.join(pick_info['sources'][:2])),
                None, None)

    q_hq = hq_latest.get(sym) or {}
    q_mc = q_hq.get('mktcap_yi')
    q_tr = q_hq.get('trade')
    est_mc = round(q_mc * (c_prev / q_tr), 1) if (q_mc and q_tr and q_tr > 0 and c_prev) else q_mc
    n_fam = len(pick_info.get('families') or [])
    if est_mc is not None and not (30.0 <= est_mc <= 80.0) and not (22.0 <= est_mc <= 120.0 and n_fam >= 2):
        return ('C3_MKTCAP_GATE',
                '市值约 %.1f 亿不在 30~80 亿核心带(且仅单策略族)，被市值闸门卡出' % est_mc,
                None, None)

    if zt60_k == 0 and n_fam < 2:
        return ('C4_ICEBREAKER_GENE',
                '单模型[%s]首板破冰(近60日0板)，被旧版无涨停基因门槛一刀切' % ('+'.join(pick_info['sources'][:2])),
                None, None)

    ap_fn = 'all_picks_3080_%s.json' % DU.mmdd_of(d_prev)
    if os.path.exists(ap_fn):
        try:
            for ar in (json.load(open(ap_fn, encoding='utf-8')).get('rows') or []):
                if ar.get('symbol') == sym:
                    ew = ar.get('env_cur_w') or ar.get('w3')
                    if ew is not None and ew < 46.0:
                        return ('C5_ENV_WINRATE', '细分形态当前环境T+3胜率 %.1f%% < 46%% 被过滤' % ew, None, None)
        except Exception:
            pass

    return ('C8_SCORE_OUTRANKED',
            '通过基础门槛但排在合格池前35名之外(命中:%s)' % ('+'.join(pick_info['sources'][:2])),
            36, None)


def ensure_historical_battle_plan(d_prev):
    mm = DU.mmdd_of(d_prev)
    bp_fn = 'battle_plan_%s.json' % mm
    if os.path.exists(bp_fn) and DU.json_file_date(bp_fn, ref_date=d_prev) == d_prev:
        return bp_fn
    if any(os.path.exists('%s_%s.json' % (p, mm)) for p in ('greentrend', 'wave_descent', 'first_zt_pb')):
        inc_fn = 'incubation_%s.json' % mm
        if not os.path.exists(inc_fn):
            subprocess.run([sys.executable, os.path.join(HERE, 'incubation_tracker.py'), '--date=' + d_prev],
                           cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run([sys.executable, os.path.join(HERE, 'battle_plan_daily.py'), '--date=' + d_prev],
                       cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return bp_fn if os.path.exists(bp_fn) else None


def derive_self_evolution_tuning(run_d, all_day_audits):
    fam_zt_total = Counter()
    fam_missed_rank = Counter()
    cause_counts = Counter()
    missed_source_combos = Counter()

    for day_obj in all_day_audits:
        for h in day_obj.get('card_hits', []):
            for f in (h.get('families') or []):
                fam_zt_total[f] += 1
        for m in day_obj.get('missed_zts', []):
            if m.get('is_dead_oneword'):
                continue
            ck = m['cause_code']
            cause_counts[ck] += 1
            if ck == 'C2_PREV_ALREADY_ZT':
                continue
            for s_lbl in (m.get('sources') or []):
                if '⑧' in s_lbl:
                    fam_zt_total['F_T8'] += 1; fam_missed_rank['F_T8'] += 1
                elif '放量' in s_lbl:
                    fam_zt_total['F_VS'] += 1; fam_missed_rank['F_VS'] += 1
                elif '②' in s_lbl or '⑩' in s_lbl:
                    fam_zt_total['F_ZERO'] += 1; fam_missed_rank['F_ZERO'] += 1
                elif '⑤' in s_lbl:
                    fam_zt_total['F_T5'] += 1; fam_missed_rank['F_T5'] += 1
                elif '⑥' in s_lbl:
                    fam_zt_total['F_T6'] += 1; fam_missed_rank['F_T6'] += 1
                elif '①' in s_lbl:
                    fam_zt_total['F_T1'] += 1; fam_missed_rank['F_T1'] += 1
                elif '③' in s_lbl:
                    fam_zt_total['F_T3'] += 1; fam_missed_rank['F_T3'] += 1
                elif '埋伏' in s_lbl:
                    fam_zt_total['F_HW'] += 1; fam_missed_rank['F_HW'] += 1
                elif '10日' in s_lbl or '老票' in s_lbl:
                    fam_zt_total['F_INC'] += 1; fam_missed_rank['F_INC'] += 1
            combo_k = ' + '.join((m.get('sources') or [])[:2])
            if combo_k:
                missed_source_combos[combo_k] += 1

    family_boosts = {}
    FAM_CN = {
        'F_T1': '①绿柱趋势', 'F_ZERO': '②⑩零轴企稳', 'F_T3': '③峰谷回落',
        'F_T5': '⑤首板回踩', 'F_T6': '⑥深跌反包', 'F_T8': '⑧地量倍量',
        'F_VS': '沪深良性放量', 'F_HW': '七窗口埋伏', 'F_INC': '10日老票/硬板二波',
    }
    for fk in FAM_CN:
        zt_n = fam_zt_total[fk]
        ms_n = fam_missed_rank[fk]
        if zt_n > 0 or ms_n > 0:
            bst = min(14.0, round(zt_n * 2.0 + ms_n * 2.5, 1))
            if bst >= 2.5:
                family_boosts[fk] = bst

    expand_cap = [22.0, 115.0]
    super_sec_cap = 3 if cause_counts['C6_INDUSTRY_QUOTA'] >= 1 else 2

    evo_notes = [
        '直通解锁：⑧地量倍量(30~80亿)独立入池 + 10日硬板断板紧贴双锚股回流',
        '破冰解锁：主线Top3风口×沪深1.3x活跃良性放量(换手3.5%~16.5%)豁免近60日0板限制',
        '弹性解锁：主线风口+双锚共振强基因票市值容忍带扩展至 %.0f~%.0f 亿' % (expand_cap[0], expand_cap[1]),
    ]
    if family_boosts:
        top_fb = sorted(family_boosts.items(), key=lambda kv: -kv[1])[:4]
        evo_notes.append('漏板动态提权：' + '、'.join('%s(+%.1f分)' % (FAM_CN[k], v) for k, v in top_fb))
    if super_sec_cap == 3:
        evo_notes.append('主线扩容：因近期同行业≤2只挤出过涨停股，Top1超级主线配额放宽至 3 只')

    tuning = {
        'updated_date': run_d,
        'window_days': len(all_day_audits),
        'unlock_standalone_t8': True,
        'unlock_icebreaker_first_zt': True,
        'unlock_tight_incubation_watch': True,
        'expand_hot_cap_band': expand_cap,
        'super_sector_cap': super_sec_cap,
        'enrichment_quota': 2,
        'family_boosts': family_boosts,
        'cause_counts_10d': dict(cause_counts),
        'top_missed_combos': [k for k, _ in missed_source_combos.most_common(5)],
        'evolution_notes': evo_notes,
    }
    json.dump(tuning, open('battle_card_tuning.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    return tuning


def main():
    run_d = None
    for a in sys.argv[1:]:
        if a.startswith('--date='):
            run_d = DU.resolve_mmdd(a.split('=', 1)[1])
        elif not a.startswith('--'):
            run_d = DU.resolve_mmdd(a)
    if not run_d:
        d_lat, _ = DU.latest_date_across(['daily_limitup', 'greentrend', 'daily_review'], directory=HERE)
        run_d = d_lat or DU.bj_today_str('%Y-%m-%d')
    mmdd = DU.mmdd_of(run_d)

    cal = INC.get_trading_calendar(run_d)
    elig_days = [d for d in cal if d <= run_d]
    if run_d not in elig_days:
        elig_days.append(run_d)
    audit_pairs = [(elig_days[i - 1], elig_days[i]) for i in range(max(1, len(elig_days) - 10), len(elig_days))]

    hq_files = sorted(glob.glob('hq_cache_*.json'))
    hq_latest = json.load(open(hq_files[-1], encoding='utf-8')) if hq_files else {}
    sw_map = BSW.load_cache()

    kc_local = {}
    if os.path.exists('profile_kline_cache.json'):
        try:
            kc_local = json.load(open('profile_kline_cache.json', encoding='utf-8'))
        except Exception:
            kc_local = {}

    all_day_audits = []
    for d_prev, d_cur in audit_pairs:
        picks_prev = collect_all_picks_on_date(d_prev, sw_map)
        if not picks_prev:
            continue
        bp_fn = ensure_historical_battle_plan(d_prev)
        bp_data = json.load(open(bp_fn, encoding='utf-8')) if (bp_fn and os.path.exists(bp_fn)) else {'picks': [], 'qualified_pool': [], 'emotion': {}}
        bp_sel_syms = {to_sym(x.get('symbol') or x.get('code')) for x in (bp_data.get('picks') or [])}

        miss_kl_syms = [s for s in picks_prev if s not in kc_local]
        if miss_kl_syms:
            fetched = BP.get_kline_map(miss_kl_syms, target_d=d_cur)
            kc_local.update(fetched)

        zts_cur = load_actual_sealed_zts(d_cur, d_prev, kc_local, hq_latest)
        if not zts_cur:
            continue

        auc_caught_codes = set()
        auc_fn = '竞价分析_%s.json' % DU.mmdd_of(d_cur)
        if os.path.exists(auc_fn):
            try:
                ad = json.load(open(auc_fn, encoding='utf-8'))
                for gr in ((ad.get('auction_grab') or {}).get('rows') or []):
                    if int(gr.get('emphasis_tier') or 0) >= 1:
                        auc_caught_codes.add(clean_code(gr.get('code')))
            except Exception:
                pass

        card_hits = []
        missed_zts = []
        for s, z_info in zts_cur.items():
            if s not in picks_prev:
                continue
            p_info = picks_prev[s]
            caught_0925 = (s[2:] in auc_caught_codes)
            if s in bp_sel_syms:
                card_hits.append({
                    'date': d_cur, 'prev_date': d_prev,
                    'symbol': s, 'code': s[2:], 'name': z_info['name'] or p_info['name'],
                    'industry': p_info.get('industry', '—'),
                    'price': z_info['price'], 'chg': z_info['chg'], 'fbt': z_info['fbt'],
                    'sources': p_info['sources'][:4],
                    'families': sorted(p_info['families']),
                    'caught_0925': caught_0925,
                })
            else:
                c_code, c_detail, q_rank, q_sc = diagnose_single_miss(
                    s, p_info, z_info, d_prev, bp_data, kc_local.get(s), hq_latest
                )
                missed_zts.append({
                    'date': d_cur, 'prev_date': d_prev,
                    'symbol': s, 'code': s[2:], 'name': z_info['name'] or p_info['name'],
                    'industry': p_info.get('industry', '—'),
                    'price': z_info['price'], 'chg': z_info['chg'], 'fbt': z_info['fbt'],
                    'lbc': z_info.get('lbc', 1),
                    'is_dead_oneword': z_info.get('is_dead_oneword', False),
                    'sources': p_info['sources'][:4],
                    'cause_code': c_code,
                    'cause_title': CAUSE_META[c_code][0],
                    'cause_detail': c_detail,
                    'qual_rank': q_rank, 'qual_score': q_sc,
                    'caught_0925': caught_0925,
                })

        all_day_audits.append({
            'date': d_cur, 'prev_date': d_prev,
            'total_market_mainboard_zt': len(zts_cur),
            'all_picks_count': len(picks_prev),
            'picks_zt_total': len(card_hits) + len(missed_zts),
            'card_hit_count': len(card_hits),
            'missed_count': len(missed_zts),
            'card_hits': card_hits,
            'missed_zts': missed_zts,
        })

    tuning = derive_self_evolution_tuning(run_d, all_day_audits)
    today_audit = (all_day_audits[-1] if (all_day_audits and all_day_audits[-1]['date'] == run_d)
                   else (all_day_audits[-1] if all_day_audits else {
                       'date': run_d, 'prev_date': '', 'total_market_mainboard_zt': 0,
                       'all_picks_count': 0, 'picks_zt_total': 0, 'card_hit_count': 0,
                       'missed_count': 0, 'card_hits': [], 'missed_zts': []
                   }))

    sum_picks_zt = sum(x['picks_zt_total'] for x in all_day_audits)
    sum_card_hit = sum(x['card_hit_count'] for x in all_day_audits)
    sum_missed = sum(x['missed_count'] for x in all_day_audits)

    payload = {
        'date': run_d, 'mmdd': mmdd,
        'window_days': len(all_day_audits),
        'sum_10d_picks_zt': sum_picks_zt,
        'sum_10d_card_hit': sum_card_hit,
        'sum_10d_missed': sum_missed,
        'today_audit': today_audit,
        'history_audits': list(reversed(all_day_audits)),
        'tuning': tuning,
    }
    json.dump(payload, open('missed_zt_attr_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    open('涨停漏板回溯与作战卡进化_%s.html' % mmdd, 'w', encoding='utf-8').write(render_standalone_html(payload))
    print('[missed-zt-evo] %s 当日全选票涨停 %d 只(作战卡直中 %d / 漏选归因 %d) | 近%d日累计选票涨停 %d 只 -> 已写入 battle_card_tuning.json'
          % (run_d, today_audit['picks_zt_total'], today_audit['card_hit_count'],
             today_audit['missed_count'], len(all_day_audits), sum_picks_zt), flush=True)


ATTRIBUTION_CSS = """
.mza-box{background:#fff;border-radius:15px;box-shadow:0 5px 20px rgba(15,23,42,.07);border:1.5px solid #ddd6fe;overflow:hidden;margin-bottom:20px}
.mza-head{background:linear-gradient(135deg,#3b0764,#5b21b6,#1e3a8a);color:#fff;padding:15px 20px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px}
.mza-head h2{font-size:17px;margin:0;font-weight:800}
.mza-evo-bar{background:#faf5ff;border-bottom:1px solid #e9d5ff;padding:10px 18px;font-size:12.5px;color:#4c1d95;line-height:1.65}
.mza-tbl{width:100%;border-collapse:collapse;font-size:12.5px}
.mza-tbl th,.mza-tbl td{padding:8px 8px;border-bottom:1px solid #eef2f6;text-align:center;vertical-align:middle}
.mza-tbl th{background:#f8fafc;color:#334155;font-weight:700;white-space:nowrap}
.mza-tbl td.tl{text-align:left}
.cz-hit{display:inline-block;background:#dc2626;color:#fff;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11px}
.cz-miss{display:inline-block;background:#fef3c7;color:#92400e;border:1px solid #f59e0b;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11px}
.cz-auc{display:inline-block;margin-top:3px;background:#fee2e2;color:#b91c1c;padding:1px 6px;border-radius:4px;font-size:10.5px;font-weight:800}
"""


def render_attribution_fragment(payload, tag, max_rows=10):
    ta = payload.get('today_audit') or {}
    tuning = payload.get('tuning') or {}
    href = '涨停漏板回溯与作战卡进化_%s.html' % tag
    hits = ta.get('card_hits') or []
    misses = ta.get('missed_zts') or []
    if not hits and not misses and not payload.get('sum_10d_picks_zt'):
        return ''

    evo_notes = ' ｜ '.join((tuning.get('evolution_notes') or [])[:3])
    rows_tr = []
    for h in hits:
        auc_b = '<br><span class="cz-auc">⚡09:25竞价亦标星共振</span>' if h.get('caught_0925') else ''
        rows_tr.append(
            '<tr style="background:#fff1f2">'
            '<td><span class="cz-hit">✅ 作战卡直中</span>%s</td>'
            '<td class="tl"><b>%s</b> <span class="c-code">%s</span> · <span class="c-sub">%s</span></td>'
            '<td><b class="up">%.2f (%+.2f%%)</b><br><span class="c-sub">%s</span></td>'
            '<td class="tl"><span class="c-sub">%s</span></td>'
            '<td class="tl"><b style="color:#be123c">昨晚《明日浓缩作战卡》已精准框定！</b></td>'
            '</tr>'
            % (auc_b, h['name'], h['code'], h['industry'], h['price'], h['chg'], h['fbt'], ' + '.join(h['sources']))
        )
    for m in misses[:max(1, max_rows - len(hits))]:
        auc_b = '<br><span class="cz-auc">⚡今早09:25竞价榜已补救抓到</span>' if m.get('caught_0925') else ''
        rows_tr.append(
            '<tr>'
            '<td><span class="cz-miss">🔍 %s</span>%s</td>'
            '<td class="tl"><b>%s</b> <span class="c-code">%s</span> · <span class="c-sub">%s</span></td>'
            '<td><b class="up">%.2f (%+.2f%%)</b><br><span class="c-sub">%s</span></td>'
            '<td class="tl"><span class="c-sub">%s</span></td>'
            '<td class="tl">%s</td>'
            '</tr>'
            % (m['cause_title'], auc_b, m['name'], m['code'], m['industry'],
               m['price'], m['chg'], m['fbt'], ' + '.join(m['sources']), m['cause_detail'])
        )
    if not rows_tr:
        rows_tr.append('<tr><td colspan="5" style="padding:16px;color:#64748b">最新交易日暂无选票池涨停漏选记录，点击右上角查看近 10 日完整漏板归因账本。</td></tr>')

    return (
        '<div class="mza-box">'
        '<div class="mza-head">'
        '<h2>🧬 全选票涨停回溯归因 & 作战卡自进化看板（%s 选票池共出 %d 板：作战卡直中 %d 板 / 漏板解剖 %d 板）</h2>'
        '<a href="%s" target="_blank" style="color:#fef08a;font-size:12.5px;font-weight:800;text-decoration:none;background:rgba(255,255,255,.16);padding:5px 11px;border-radius:7px">查看近%d日全部 %d 板漏选归因账本 →</a>'
        '</div>'
        '<div class="mza-evo-bar"><b>🛠️ 已根据漏板原因自动注入今晚《明日作战卡》的进化补丁：</b>%s</div>'
        '<div style="overflow-x:auto"><table class="mza-tbl"><thead><tr>'
        '<th>命中/漏选归因分类</th><th>今日涨停选票 / 行业</th><th>封板价 / 时间</th><th>前日命中选股源</th><th>为什么昨晚作战卡有/没有它？（精确漏斗诊断）</th>'
        '</tr></thead><tbody>%s</tbody></table></div></div>'
        % (ta.get('date', payload['date']), ta.get('picks_zt_total', 0), ta.get('card_hit_count', 0),
           ta.get('missed_count', 0), href, payload.get('window_days', 1), payload.get('sum_10d_picks_zt', 0),
           evo_notes, ''.join(rows_tr))
    )


def render_standalone_html(payload):
    tuning = payload.get('tuning') or {}
    cc = tuning.get('cause_counts_10d') or {}
    cause_pills = ' · '.join(
        '<b>%s</b>: %d只' % (CAUSE_META.get(k, (k,))[0], v)
        for k, v in sorted(cc.items(), key=lambda kv: -kv[1]) if v > 0
    ) or '暂无漏板统计'
    evo_li = ''.join('<li>%s</li>' % n for n in (tuning.get('evolution_notes') or []))

    day_cards = []
    for da in (payload.get('history_audits') or []):
        trs = []
        for h in da.get('card_hits') or []:
            trs.append(
                '<tr style="background:#fff1f2"><td><span class="cz-hit">✅ 作战卡直中</span></td>'
                '<td class="tl"><b>%s</b> (%s) · %s</td><td class="up"><b>%.2f (%+.2f%%)</b> · %s</td>'
                '<td class="tl">%s</td><td class="tl"><b style="color:#be123c">昨晚作战卡核心入选命中</b></td></tr>'
                % (h['name'], h['code'], h['industry'], h['price'], h['chg'], h['fbt'], ' + '.join(h['sources']))
            )
        for m in da.get('missed_zts') or []:
            auc_s = ' <span class="cz-auc">⚡09:25竞价已补捉</span>' if m.get('caught_0925') else ''
            trs.append(
                '<tr><td><span class="cz-miss">🔍 %s</span>%s</td>'
                '<td class="tl"><b>%s</b> (%s) · %s</td><td class="up"><b>%.2f (%+.2f%%)</b> · %s</td>'
                '<td class="tl">%s</td><td class="tl">%s</td></tr>'
                % (m['cause_title'], auc_s, m['name'], m['code'], m['industry'],
                   m['price'], m['chg'], m['fbt'], ' + '.join(m['sources']), m['cause_detail'])
            )
        if not trs:
            continue
        day_cards.append(
            '<div class="card"><h3>📅 %s 涨停回溯（对照 %s 晚全选票 %d 只 ｜ 全主板涨停 %d 只 ｜ 本系选票命中 %d 板：作战卡直中 %d / 漏选 %d）</h3>'
            '<div style="overflow-x:auto"><table class="mza-tbl"><thead><tr>'
            '<th>分类</th><th>涨停标的 / 行业</th><th>封板价 / 时间</th><th>前日命中选股源</th><th>精确漏斗解剖结论</th>'
            '</tr></thead><tbody>%s</tbody></table></div></div>'
            % (da['date'], da['prev_date'][5:], da['all_picks_count'], da['total_market_mainboard_zt'],
               da['picks_zt_total'], da['card_hit_count'], da['missed_count'], ''.join(trs))
        )

    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>全选票涨停回溯归因 & 作战卡自进化报告 · %(date)s</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f3f6fb;color:#1e293b;padding:20px;line-height:1.6}
.wrap{max-width:1320px;margin:0 auto}
header{background:linear-gradient(135deg,#3b0764,#5b21b6,#1e3a8a);color:#fff;border-radius:15px;padding:22px 26px;margin-bottom:16px}
header h1{font-size:21px;margin-bottom:6px}header p{font-size:12.5px;color:#e9d5ff}
.card{background:#fff;border-radius:14px;padding:18px 20px;box-shadow:0 3px 14px rgba(15,23,42,.06);margin-bottom:16px}
.card h3{font-size:15.5px;margin-bottom:10px;color:#1e1b4b;border-left:4px solid #7c3aed;padding-left:10px}
.c-code{font-family:monospace;color:#64748b}.c-sub{color:#64748b;font-size:11px}
.up{color:#c0392b;font-weight:700}
ul.evo{margin-left:18px;font-size:13px;color:#334155}ul.evo li{margin-bottom:5px}
%(css)s
</style></head><body><div class="wrap">
<header>
  <h1>🧬 全选票涨停回溯归因 &《明日作战卡》自进化账本 · %(date)s</h1>
  <p>近 %(win)d 个交易日全选票共命中真实主板涨停 <b>%(tot)d 板</b>（其中作战卡直中 <b>%(hit)d 板</b>、漏板解剖 <b>%(miss)d 板</b>）｜ 近10日漏板原因分布：%(causes)s</p>
</header>
<div class="card">
  <h3>🛠️ 当前已自动生效的《明日实战浓缩作战卡》自进化丰富规则（battle_card_tuning.json）</h3>
  <ul class="evo">%(evo_li)s</ul>
</div>
%(days)s
</div></body></html>""" % {
        'date': payload['date'], 'win': payload.get('window_days', 1),
        'tot': payload.get('sum_10d_picks_zt', 0), 'hit': payload.get('sum_10d_card_hit', 0),
        'miss': payload.get('sum_10d_missed', 0), 'causes': cause_pills,
        'evo_li': evo_li, 'css': ATTRIBUTION_CSS,
        'days': ''.join(day_cards) or '<div class="card">暂无历史涨停归因记录</div>',
    }


if __name__ == '__main__':
    main()
