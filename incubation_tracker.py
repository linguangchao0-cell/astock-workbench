# -*- coding: utf-8 -*-
"""近 10 日往期老票全天候进场机会雷达（incubation_tracker.py · V3.7 盘中 30 秒实时盯盘 + 板后回马枪版）。

核心升级（解决“之前选的票洗几天才启动、盘中 5 小时没人盯买点”痛点）：
  1) 观察窗口扩至「过去 1~10 个交易日（两周滚动池）」：
     - 覆盖历史《明日作战卡》《全选票30-80亿》《多源交叉重合》《高胜率埋伏七窗口★核心档》《涨停潜力前排》及主力单模型（①②③⑤⑥⑩/沪良性放量）；
     - 第 1~6 天为黄金洗盘期；第 7~10 天为深度蹲坑期（强制要求收盘站稳上行 MA20 且缩量 ≤0.78 倍，自动踢掉横盘走弱僵尸股）。
  2) 「三踢一留」升级 —— 新增『🔁 板后回马枪·二波低吸机会』（SECOND_WAVE）：
     - 踢破位股（收盘跌破 stop_px 或单日跌 >5.5% 且放量 >1.25 倍）；
     - 踢连板/透支股（期内 ≥2 板或无板累计涨 >+8.0% / 单板累计涨 >+11.5%）；
     - 特留二波机会：若老票入选后仅拉出过 1 个首板（非今日刚板），板后洗盘 1~5 日未破涨停最低价(×0.992)、
       距板收盘回撤在 -6.8%~+2.5% 且较涨停日缩量 ≤0.72 倍 → 单独标为『🔁 板后回马枪·二波低吸』直送首页作战卡！
  3) 浏览器端「09:25~15:00 每 30 秒盘中实时进场雷达」：
     - 看板首页 index.html 与本专页直接内嵌 HTTPS 批量实时盘口雷达（一次请求 0.2s 拉完池内全部留存老票）；
     - 内置 A 股分时 U 型成交分布折算权重 F(M)，实时亮出 5 档盘中进场灯：
       🟢实时触达买点·左侧可进场 / 🔁板后回马枪到价·二波进场 / 🔴盘中放量点火·右侧启动 / 🟡逼近买点(差≤1%) / 🛑破防守规避。

客观历史形态跟踪与实时盘口统计，不构成任何买卖建议。
"""
from decimal import Decimal, ROUND_HALF_UP
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import date_utils as DU
import buy_point_engine as BP
import build_sw_industry as BSW
import platform_pullback_screen as P


def clean_code(c):
    s = str(c or '').strip().lower()
    return s[2:] if s.startswith(('sh', 'sz', 'bj')) else s


def to_sym(c):
    code = clean_code(c)
    if len(code) != 6 or not code.isdigit():
        return ''
    return ('sh' if code.startswith('6') else 'sz') + code


def is_valid_mainboard(sym, name=''):
    code = clean_code(sym)
    if len(code) != 6 or not code.isdigit() or not (code.startswith('60') or code.startswith('00')):
        return False
    nm = (name or '').upper()
    return not (any(k in nm for k in ('ST', '退', 'PT')) or nm.startswith(('N', 'C')))


def limit_px_10(prev_c):
    return float(Decimal(str(prev_c * 1.10)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def calc_macd_hist(closes):
    if not closes:
        return []
    a12, a26, a9 = 2.0 / 13.0, 2.0 / 27.0, 2.0 / 10.0
    e12 = e26 = closes[0]
    dea = 0.0
    hists = []
    for idx, c in enumerate(closes):
        if idx > 0:
            e12 = a12 * c + (1.0 - a12) * e12
            e26 = a26 * c + (1.0 - a26) * e26
        dif = e12 - e26
        dea = dif if idx == 0 else (a9 * dif + (1.0 - a9) * dea)
        hists.append((dif - dea) * 2.0)
    return hists


def get_trading_calendar(run_d):
    try:
        kl = P.get_kline('sh000001', 110)
        if kl:
            days = sorted({x['day'][:10] for x in kl if x['day'][:10] <= run_d})
            if run_d not in days:
                days.append(run_d)
            return days
    except Exception:
        pass
    if os.path.exists('profile_kline_cache.json'):
        try:
            kc = json.load(open('profile_kline_cache.json', encoding='utf-8'))
            sh = kc.get('sh000001') or next(iter(kc.values()), [])
            days = sorted({x['day'][:10] for x in sh if x['day'][:10] <= run_d})
            if run_d not in days:
                days.append(run_d)
            return days
        except Exception:
            pass
    return [run_d]


def collect_past_10d_seeds(window_days, run_d, hq_map=None):
    """收集过去 1~10 个交易日（不含今日 run_d）入选过的全部核心种子股。"""
    win_set = set(window_days)
    seeds = {}

    def _add(sym_or_code, name, d_str, tag, primary_tk='T1', priority=1):
        if d_str not in win_set:
            return
        s = to_sym(sym_or_code)
        if not s or not is_valid_mainboard(s, name):
            return
        rec = seeds.setdefault(s, {
            'symbol': s, 'code': s[2:], 'name': name or '',
            'first_date': d_str, 'last_pick_date': d_str,
            'pick_dates': set(), 'tags': [], 'primary_tk': primary_tk, 'max_prio': priority,
            'ever_in_battle': False,
            'is_hard_zt_seed': False,
            'hard_zt_lbc': 0,
        })
        if name and not rec['name']:
            rec['name'] = name
        if d_str < rec['first_date']:
            rec['first_date'] = d_str
        if d_str > rec['last_pick_date']:
            rec['last_pick_date'] = d_str
        rec['pick_dates'].add(d_str)
        if tag and tag not in rec['tags']:
            rec['tags'].append(tag)
        if '作战卡' in (tag or ''):
            rec['ever_in_battle'] = True
        if priority > rec['max_prio']:
            rec['max_prio'] = priority
            rec['primary_tk'] = primary_tk

    min_d = min(win_set) if win_set else run_d

    # 1) 历史《明日实战浓缩作战卡》核心票（最高优先级）
    for d_str, _mm, fp in DU.list_dated_jsons('battle_plan', min_date=min_d, before_date=run_d, directory=HERE):
        if d_str not in win_set:
            continue
        try:
            for r in json.load(open(fp, encoding='utf-8')).get('picks') or []:
                _add(r.get('symbol') or r.get('code'), r.get('name', ''), d_str, '★曾入作战卡', 'T5', 4)
        except Exception:
            pass

    # 2) 历史《全选票 30-80 亿》与《多源交叉重合(>=2)》
    for d_str, _mm, fp in DU.list_dated_jsons('all_picks_3080', min_date=min_d, before_date=run_d, directory=HERE):
        if d_str not in win_set:
            continue
        try:
            for r in (json.load(open(fp, encoding='utf-8')).get('rows') or [])[:32]:
                lbls = r.get('labels') or []
                _add(r.get('symbol') or r.get('code'), r.get('name', ''), d_str,
                     (lbls[0] if lbls else '30-80亿池'), 'T1', 2)
        except Exception:
            pass

    for d_str, _mm, fp in DU.list_dated_jsons('cross_overlap', min_date=min_d, before_date=run_d, directory=HERE):
        if d_str not in win_set:
            continue
        try:
            for r in json.load(open(fp, encoding='utf-8')).get('rows') or []:
                if (r.get('n_overlap') or 0) >= 2:
                    _add(r.get('symbol') or r.get('code'), r.get('name', ''), d_str,
                         '多模共振×%d' % r['n_overlap'], 'T1', 3)
        except Exception:
            pass

    # 3) 历史《高胜率埋伏七窗口 ★核心档》与《涨停潜力前排》
    for d_str, _mm, fp in DU.list_dated_jsons('高胜率埋伏', min_date=min_d, before_date=run_d, directory=HERE):
        if d_str not in win_set:
            continue
        try:
            hd = json.load(open(fp, encoding='utf-8'))
            for pi in range(7):
                for h in (hd.get('part%d' % pi) or [])[:10]:
                    if h.get('amb_tier') != 'B':
                        _add(h.get('code'), h.get('name', ''), d_str, '埋伏T+%d★' % (pi + 1), h.get('task', 'T1'), 2)
        except Exception:
            pass

    for d_str, _mm, fp in DU.list_dated_jsons('涨停潜力', min_date=min_d, before_date=run_d, directory=HERE):
        if d_str not in win_set:
            continue
        try:
            zp = json.load(open(fp, encoding='utf-8'))
            for g_k in ('g1', 'g2'):
                for r in ((zp.get('groups') or {}).get(g_k) or [])[:10]:
                    _add(r.get('sym') or r.get('code'), r.get('name', ''), d_str, '强基因潜力', 'T5', 2)
        except Exception:
            pass

    # 4) 核心单模型精选（⑤首板回踩、⑥深跌反包核心档、①绿柱稳步、③峰谷规律、沪良性放量、②⑩零轴企稳）
    SINGLE_SPECS = [
        ('first_zt_pb', '⑤首板回踩', 'T5'),
        ('reversal', '⑥深跌反包', 'T6'),
        ('greentrend', '①绿柱稳步', 'T1'),
        ('wave_descent', '③峰谷规律', 'T3'),
        ('volume_surge_sh', '沪1.3x良性放量', 'VS'),
        ('volume_surge_sz', '深1.3x良性放量', 'VS'),
        ('longgreen', '②零轴转红', 'T2'),
        ('near_zero', '⑩贴零轴', 'T10'),
    ]
    for pref, lbl, tk in SINGLE_SPECS:
        for d_str, _mm, fp in DU.list_dated_jsons(pref, min_date=min_d, before_date=run_d, directory=HERE):
            if d_str not in win_set:
                continue
            try:
                hits = json.load(open(fp, encoding='utf-8')).get('hits') or []
                cap_n = 15 if pref in ('longgreen', 'near_zero') else 25
                for h in hits[:cap_n]:
                    if pref == 'reversal' and h.get('tier') and h.get('tier') != '核心档':
                        continue
                    if pref == 'greentrend' and not (h.get('steady') or 3 <= (h.get('days') or 0) <= 6):
                        continue
                    if pref == 'wave_descent' and (h.get('cv_down') or 1.0) > 0.62:
                        continue
                    if pref in ('volume_surge_sh', 'volume_surge_sz') and not h.get('quality_ok', (h.get('chg') or 0) > 0):
                        continue
                    _add(h.get('symbol') or h.get('sym') or h.get('code'), h.get('name', ''), d_str, lbl, tk, 1)
            except Exception:
                pass

    # 5) V3.9 新增：近 8 个交易日《每日涨停榜》30~80 亿主板「10:30前硬封零炸板」首板/二板种子
    #    专门补齐涨停次日冲高破前高（未命中⑤严格孕线）、随后缩量回踩 5 日线 × 板均价的强势二波回马枪机会！
    zt_seed_win = set(window_days[-8:])
    for d_str, _mm, fp in DU.list_dated_jsons('daily_limitup', min_date=min_d, before_date=run_d, directory=HERE):
        if d_str not in zt_seed_win:
            continue
        try:
            lu_hits = json.load(open(fp, encoding='utf-8')).get('hits') or []
            for h in lu_hits:
                code = clean_code(h.get('code') or '')
                name = h.get('name') or ''
                s = to_sym(code)
                if not s or not is_valid_mainboard(s, name):
                    continue
                lbc = int(h.get('lbc') or 1)
                if lbc not in (1, 2):
                    continue  # 严格限定首板/二板，规避三板以上高位退潮A杀
                if int(h.get('zbc') or 0) != 0:
                    continue  # 必须全天零炸板硬封锁筹

                fbt_raw = int(h.get('fbt_raw') or 0)
                fbt_str = str(h.get('fbt') or '')
                is_synth = (fbt_raw == 140000 and h.get('hy') == '主板' and fbt_str == '14:00:00')
                hs_val = float(h.get('hs') or 0.0)
                amt_val = float(h.get('amount_yi') or 0.0)

                if not is_synth:
                    if not (0 < fbt_raw <= 103000):
                        continue  # 仅取早盘 10:30:00 前硬封板
                    if fbt_raw <= 92505 and hs_val < 1.2 and amt_val < 0.60:
                        continue  # 剔除无换手纯死一字板（板上无筹码交换支撑）
                else:
                    if amt_val < 1.0:
                        continue

                mc_lu = (float(h.get('tshare_yi') or 0.0)
                         or float(((hq_map or {}).get(s) or {}).get('mktcap_yi') or 0.0)
                         or float(h.get('ltsz_yi') or 0.0))
                if mc_lu > 0 and not (30.0 <= mc_lu <= 80.0):
                    continue

                b_lbl = '二板' if lbc == 2 else '首板'
                tag_zt = ('🔥涨停%s种子' % b_lbl) if is_synth else ('🔥硬%s(%s零炸)' % (b_lbl, fbt_str[:5] or '早封'))
                _add(s, name, d_str, tag_zt, 'T5', 3)
                if s in seeds:
                    seeds[s]['is_hard_zt_seed'] = True
                    seeds[s]['hard_zt_lbc'] = max(seeds[s].get('hard_zt_lbc', 0), lbc)
        except Exception:
            pass

    # 检查今日是否再次被主模型复选（跨日复选共振）
    mm_today = DU.mmdd_of(run_d)
    for pref, lbl, _tk in SINGLE_SPECS:
        fp = '%s_%s.json' % (pref, mm_today)
        if os.path.exists(fp):
            try:
                for h in json.load(open(fp, encoding='utf-8')).get('hits') or []:
                    s = to_sym(h.get('symbol') or h.get('sym') or h.get('code'))
                    if s in seeds:
                        seeds[s]['pick_dates'].add(run_d)
                        if ('今复选:' + lbl) not in seeds[s]['tags']:
                            seeds[s]['tags'].append('今复选:' + lbl)
            except Exception:
                pass

    return seeds


def _to_hand(vol_raw):
    """兼容新浪日K股数（>1e5）与手数口径，统一折算为『手』（100股=1手）供腾讯实时盘口手数直接对比。"""
    v = float(vol_raw or 0.0)
    return round(v / 100.0, 1) if v >= 500000.0 else round(v, 1)



def merge_morning_auction_movers(payload, auc_fn, today_d=None):
    """V4.0 将当日 09:25 集合竞价选出的抢筹异动股（★★★/★★重复抢筹 & ★今开实时符模型，非一字/非卖一压单）
    无缝合流注入 10 日盘中 30 秒实时进场雷达，打通 09:25 竞价异动 -> 全天分时盯盘抓买点！"""
    if not payload or not auc_fn or not os.path.exists(auc_fn):
        return payload
    try:
        ad = json.load(open(auc_fn, encoding='utf-8'))
    except Exception:
        return payload
    auc_d = DU.normalize_date_str(ad.get('date')) or today_d or payload.get('date')
    if today_d and auc_d and auc_d != today_d:
        return payload

    pool = list(payload.get('active_pool') or [])
    by_code = {str(x.get('code')): x for x in pool}
    phase_info = BP.detect_market_phase(auc_d)
    added_n = 0

    for gr in ((ad.get('auction_grab') or {}).get('rows') or []):
        tier = int(gr.get('emphasis_tier') or 0)
        if tier < 1 or gr.get('ask_wall_trap'):
            continue
        code = clean_code(gr.get('code') or '')
        s = to_sym(code)
        nm = gr.get('name') or code
        if not s or not is_valid_mainboard(s, nm):
            continue
        open_px = float(gr.get('open') or 0)
        prev_px = float(gr.get('prev') or 0)
        gap = float(gr.get('gap') or 0)
        if open_px <= 0 or (prev_px > 0 and open_px >= limit_px_10(prev_px) - 1e-6):
            continue  # 一字涨停开盘买不进，直接跳过

        auc_tag = '⚡今早09:25抢筹(%+.1f%%)' % gap
        if code in by_code:
            ex = by_code[code]
            ex['auc_open'] = round(open_px, 2)
            ex['auc_gap'] = round(gap, 2)
            if not any('今早09:25' in tg for tg in (ex.get('seed_tags') or [])):
                ex['seed_tags'] = [auc_tag] + (ex.get('seed_tags') or [])[:3]
            if ex.get('stage') != 'BLOWN_CAUTION':
                ex['score'] = round(float(ex.get('score') or 20.0) + 10.0, 1)
            added_n += 1
            continue

        mc = gr.get('mktcap_yi')
        if mc is not None and not (24.0 <= float(mc) <= 115.0):
            continue
        bpo = gr.get('bp')
        if not bpo:
            continue
        tplan = BP.calc_trade_plan(bpo, entry_px=open_px, phase_code=phase_info['phase_code'],
                                   is_core=(tier == 2), is_squat=False, actionable=(open_px <= bpo['chase_max']))
        live_m = (gr.get('live_models') or [])[:2]
        y_tgs = (gr.get('yest_tags') or [])[:2]
        pool.append({
            'symbol': s, 'code': code, 'name': nm,
            'industry': gr.get('ind') or '—',
            'mktcap_yi': mc, 'in_3080': bool(gr.get('in_3080')),
            'amount_yi': round(float(gr.get('today_amt_wan') or 0) / 10000.0, 2),
            'first_date': auc_d or payload.get('date', ''),
            'age_days': 0, 'days_since_zt': 0, 'n_consec_zt': 0,
            'is_hard_zt_seed': False, 'n_pick_days': 1,
            'ever_in_battle': bool(gr.get('in_battle')),
            'seed_tags': [auc_tag] + (y_tgs if y_tgs else live_m),
            'entry_close': round(prev_px or open_px, 2),
            'close': round(open_px, 2), 'chg': round(gap, 2), 'cum_ret': round(gap, 2),
            'shrink_ratio': 1.0, 'anchor_dist_pct': 0.0, 'macd_turn_up': True,
            'ref_vol_hand': 5000.0, 'prev_vol_hand': 5000.0, 'zt_vol_hand': 5000.0,
            'zt_avg_post': bpo.get('zt_avg'), 'blown_high': bpo.get('blown_high'),
            'auc_open': round(open_px, 2), 'auc_gap': round(gap, 2),
            'single_pos': tplan['single_pos'],
            'tp_range_str': tplan['tp_range_str'],
            'd2_cut_px': tplan['d2_cut_px'],
            'stage': 'AUCTION_MOVER',
            'stage_label': '⚡ 今早09:25竞价异动·盯承接',
            'bp': bpo,
            'score': round(32.0 + (12.0 if gr.get('in_3080') else 0.0) + (8.0 if tier == 2 else 0.0), 1),
        })
        by_code[code] = pool[-1]
        added_n += 1

    if added_n > 0:
        pool.sort(key=lambda x: (-float(x.get('score') or 0), 0 if x.get('in_3080') else 1, float(x.get('anchor_dist_pct') or 0)))
        payload = dict(payload)
        payload['active_pool'] = pool[:48]
        payload['n_active'] = len(payload['active_pool'])
        payload['n_auc_movers'] = added_n
    return payload


def main():
    run_d = None
    for a in sys.argv[1:]:
        if a.startswith('--date='):
            run_d = DU.resolve_mmdd(a.split('=', 1)[1])
        elif not a.startswith('--'):
            run_d = DU.resolve_mmdd(a)
    if not run_d:
        d_lat, _ = DU.latest_date_across(['greentrend', 'daily_review', 'wave_descent'], directory=HERE)
        run_d = d_lat or DU.bj_today_str('%Y-%m-%d')
    mmdd = DU.mmdd_of(run_d)

    hq_files = sorted(glob.glob('hq_cache_*.json'))
    hq = json.load(open(hq_files[-1], encoding='utf-8')) if hq_files else {}

    cal = get_trading_calendar(run_d)
    prior_days = [d for d in cal if d < run_d][-10:]
    seeds = collect_past_10d_seeds(prior_days, run_d, hq_map=hq)
    n_hard_zt_seeds = sum(1 for v in seeds.values() if v.get('is_hard_zt_seed'))
    sw_map = BSW.load_cache()
    phase_info = BP.detect_market_phase(run_d)

    sym_list = list(seeds.keys())
    kl_map = BP.get_kline_map(sym_list, target_d=run_d) if sym_list else {}

    active_pool = []
    ready_ambush = []
    today_zt_grads = []
    today_blown_warns = []
    kicked_stats = {'broken': 0, 'graduated_zt': 0, 'overextended': 0, 'cap_out': 0, 'stale_7_10': 0, 'blown_trap': 0}

    for s, seed in seeds.items():
        q = hq.get(s) or {}
        mc = q.get('mktcap_yi')
        in_3080 = (mc is not None and 30.0 <= mc <= 80.0)
        if mc is not None and not (24.0 <= mc <= 115.0):
            kicked_stats['cap_out'] += 1
            continue

        kl_raw = kl_map.get(s) or []
        kl = [b for b in kl_raw if b['day'][:10] <= run_d]
        if len(kl) < 25:
            continue

        days_kl = [b['day'][:10] for b in kl]
        if seed['first_date'] not in days_kl:
            continue
        idx0 = days_kl.index(seed['first_date'])
        age_days = (len(kl) - 1) - idx0
        if age_days < 1 or age_days > 10:
            continue

        bp = BP.calc_stock_buy_point(s, kl, run_d=run_d, primary_task=seed['primary_tk'])
        if not bp:
            continue

        c0 = float(kl[idx0]['close'])
        v0 = float(kl[idx0]['volume']) or 1.0
        cur_bar = kl[-1]
        cur_c = float(cur_bar['close'])
        cur_h = float(cur_bar['high'])
        cur_l = float(cur_bar['low'])
        cur_v = float(cur_bar['volume'])
        prev_c = float(kl[-2]['close'])
        prev_v = float(kl[-2]['volume']) or v0
        day_chg = (cur_c / prev_c - 1.0) * 100.0 if prev_c > 0 else 0.0
        cum_ret = (cur_c / c0 - 1.0) * 100.0 if c0 > 0 else 0.0

        ma20_now = sum(float(b['close']) for b in kl[-20:]) / 20.0
        ma20_5ago = sum(float(b['close']) for b in kl[-25:-5]) / 20.0 if len(kl) >= 25 else ma20_now
        ma20_rising = (ma20_now >= ma20_5ago)

        # --- V3.9 兼容「选票后出首板」与「涨停榜早封硬首板/二板直入种子」的统一真板/炸板追踪 ---
        entry_is_zt = (idx0 >= 1 and float(kl[idx0 - 1]['close']) > 0
                       and c0 >= limit_px_10(float(kl[idx0 - 1]['close'])) - 1e-6)
        prev_before_idx0_zt = (entry_is_zt and idx0 >= 2 and float(kl[idx0 - 2]['close']) > 0
                               and float(kl[idx0 - 1]['close']) >= limit_px_10(float(kl[idx0 - 2]['close'])) - 1e-6)

        window_sealed_zts = ([idx0 - 1, idx0] if prev_before_idx0_zt else ([idx0] if entry_is_zt else []))
        post_sealed_zts = []
        toxic_blown_indices = []
        broken_post = False
        for k in range(idx0 + 1, len(kl)):
            pc = float(kl[k - 1]['close'])
            hc = float(kl[k]['high'])
            cc = float(kl[k]['close'])
            vc = float(kl[k]['volume'])
            if pc > 0:
                lp_k = limit_px_10(pc)
                if hc >= lp_k - 1e-6:
                    if cc >= lp_k - 1e-6:
                        window_sealed_zts.append(k)
                        post_sealed_zts.append(k)
                    elif ((hc - cc) / pc * 100.0) >= 3.0:
                        toxic_blown_indices.append(k)
                if ((cc / pc - 1.0) * 100.0 < -5.5) and (vc > v0 * 1.25):
                    broken_post = True
                    break

        if broken_post or cur_c < bp['stop_px']:
            kicked_stats['broken'] += 1
            continue

        unreclaimed_blown_high = None
        if toxic_blown_indices:
            mx_bh = max(float(kl[bi]['high']) for bi in toxic_blown_indices)
            if cur_c < mx_bh - 1e-6:
                unreclaimed_blown_high = round(mx_bh, 2)
                if (len(kl) - 1) in toxic_blown_indices:
                    today_blown_warns.append({
                        'code': seed['code'], 'name': seed['name'] or q.get('name') or seed['code'],
                        'age_days': age_days, 'blown_high': unreclaimed_blown_high,
                        'close': round(cur_c, 2), 'cum_ret': round(cum_ret, 2),
                    })

        is_second_wave = False
        is_zt_wash_watch = False
        n_consec_zt = 0
        days_since_zt = 0
        zt_vol_post = v0
        zt_avg_post = bp.get('zt_avg')

        # 1) 三板及以上高位妖股（或已走出 N 字二波第二板）：鱼身兑现完毕，直接踢出防高位接刀
        if len(window_sealed_zts) >= 3:
            kicked_stats['graduated_zt'] += 1
            continue
        elif len(window_sealed_zts) == 2 and (window_sealed_zts[1] - window_sealed_zts[0] > 1):
            # 非连板的「首板 -> 洗盘 -> 二波板」：今日若刚封二波板记入喜报，否则已毕业出池
            if window_sealed_zts[1] == len(kl) - 1:
                today_zt_grads.append({
                    'code': seed['code'], 'name': seed['name'] or q.get('name') or seed['code'],
                    'first_date': seed['first_date'], 'age_days': age_days,
                    'cum_ret': round(cum_ret, 2), 'tags': seed['tags'][:3],
                })
            kicked_stats['graduated_zt'] += 1
            continue
        elif len(window_sealed_zts) in (1, 2):
            n_consec_zt = len(window_sealed_zts)
            z_first, z_last = window_sealed_zts[0], window_sealed_zts[-1]
            if z_last == len(kl) - 1:
                # 今日正在封板：若是潜伏老票今日首板（或断板后再板）记入毕业喜报；若昨首板今连二板则明起按二板种子跟踪断板回踩
                kicked_stats['graduated_zt'] += 1
                if (not entry_is_zt) or (z_last > idx0 + 1):
                    today_zt_grads.append({
                        'code': seed['code'], 'name': seed['name'] or q.get('name') or seed['code'],
                        'first_date': seed['first_date'], 'age_days': age_days,
                        'cum_ret': round(cum_ret, 2), 'tags': seed['tags'][:3],
                    })
                continue

            days_since_zt = (len(kl) - 1) - z_last
            zb = kl[z_last]
            zc_post = float(zb['close'])
            zl_post = float(zb['low'])
            zt_vol_post = max(float(kl[zi]['volume']) for zi in window_sealed_zts) or v0
            zt_avg_post = round((float(zb['open']) + float(zb['high']) + zl_post + zc_post) / 4.0, 2)
            floor_px = (min(zl_post, float(kl[z_first]['close'])) if n_consec_zt == 2 else zl_post) * 0.992
            pb_from_zt = (cur_c / zc_post - 1.0) * 100.0 if zc_post > 0 else 0.0
            shrink_vs_zt = (cur_v / zt_vol_post) if zt_vol_post > 0 else 1.0
            max_wash_d = 5 if n_consec_zt == 2 else 6
            min_pb_pct = -8.5 if n_consec_zt == 2 else -7.5

            if cur_c < floor_px or cur_c < ma20_now * 0.995:
                kicked_stats['broken'] += 1
                continue
            if days_since_zt < 1 or days_since_zt > max_wash_d or pb_from_zt < min_pb_pct or pb_from_zt > 5.5:
                kicked_stats['graduated_zt'] += 1
                continue

            near_zt_anchor = (
                (bp['buy_lo'] * 0.99 <= cur_c <= bp['buy_hi'] * 1.028)
                or (zt_avg_post > 0 and abs(cur_c / zt_avg_post - 1.0) * 100.0 <= 2.8)
            )
            if (unreclaimed_blown_high is None
                    and ma20_rising
                    and pb_from_zt <= 2.5
                    and shrink_vs_zt <= 0.75
                    and near_zt_anchor):
                is_second_wave = True
            elif unreclaimed_blown_high is None and shrink_vs_zt <= 1.45:
                # 断板初期（如 T+1 冲高换手消化、尚未缩至 <=0.75x 或尚未回踩到锚点）：保留在实时雷达与次日竞价池盯盘！
                is_zt_wash_watch = True
            else:
                kicked_stats['graduated_zt'] += 1
                continue
        else:
            if cum_ret > 8.0 or cum_ret < -7.5:
                kicked_stats['overextended'] += 1
                continue

        # 量能萎缩比计算
        peak_v = max([float(b['volume']) for b in kl[max(0, len(kl) - 6):]] + [v0])
        shrink_vs_entry = round(cur_v / v0, 2) if v0 > 0 else 1.0
        shrink_vs_peak = round(cur_v / peak_v, 2) if peak_v > 0 else 1.0
        best_shrink = min(shrink_vs_entry, shrink_vs_peak)
        if is_second_wave and zt_vol_post > 0:
            best_shrink = round(min(best_shrink, cur_v / zt_vol_post), 2)

        # 第 7~10 天深度蹲坑期严格准入：必须站稳上行 MA20 且缩量 <=0.78 倍（除非是板后回马枪）
        if age_days >= 7 and not is_second_wave:
            if not (cur_c >= ma20_now and ma20_rising and best_shrink <= 0.78):
                kicked_stats['stale_7_10'] += 1
                continue

        if bp['buy_lo'] <= cur_c <= bp['buy_hi']:
            anchor_dist_pct = 0.0
        elif cur_c > bp['buy_hi']:
            anchor_dist_pct = round((cur_c / bp['buy_hi'] - 1.0) * 100.0, 2)
        else:
            anchor_dist_pct = round((bp['buy_lo'] / cur_c - 1.0) * 100.0, 2)

        candle_pos = ((cur_c - cur_l) / (cur_h - cur_l)) if (cur_h > cur_l) else 0.5
        hists = calc_macd_hist([float(b['close']) for b in kl[-35:]])
        macd_turn_up = (len(hists) >= 2 and hists[-1] > hists[-2])

        n_pick_days = len(seed['pick_dates'])
        is_squat_ready = (
            (-4.8 <= cum_ret <= 4.2)
            and (anchor_dist_pct <= 2.2)
            and (best_shrink <= 0.68)
            and (candle_pos >= 0.42 or day_chg >= -1.8 or macd_turn_up)
            and (day_chg < 5.5)
        )
        is_cross_strong = (
            n_pick_days >= 2
            and (-3.5 <= cum_ret <= 5.5)
            and (anchor_dist_pct <= 3.0)
            and (0.0 <= day_chg <= 5.8)
        )

        b_kind_lbl = ('硬二板' if n_consec_zt == 2 else ('硬首板' if seed.get('is_hard_zt_seed') else '真封板'))
        if unreclaimed_blown_high is not None:
            kicked_stats['blown_trap'] += 1
            stage = 'BLOWN_CAUTION'
            stage_label = '⚠️ 曾炸板长上影·禁左侧接刀(等反包%.2f)' % unreclaimed_blown_high
        elif is_second_wave:
            stage = 'SECOND_WAVE'
            stage_label = '🔁 %s断板%d日回马枪·二波低吸' % (b_kind_lbl, days_since_zt)
        elif is_squat_ready:
            stage = 'READY_AMBUSH'
            stage_label = '🎯 缩量蹲坑·潜伏就绪'
        elif is_cross_strong:
            stage = 'CROSS_RESONANCE'
            stage_label = '⚡ 跨日复选·蓄势转强'
        elif is_zt_wash_watch:
            stage = 'ZT_WASH_WATCH'
            stage_label = '👀 %s断板%d日·盯缩量回踩' % (b_kind_lbl, days_since_zt)
        else:
            stage = 'HOLD_WATCH'
            stage_label = '👀 留存洗盘·实时盯买点'

        inc_score = (
            (-10.0 if stage == 'BLOWN_CAUTION'
             else (36.0 if (stage == 'SECOND_WAVE' and seed.get('is_hard_zt_seed'))
                   else (34.0 if stage == 'SECOND_WAVE'
                         else (30.0 if stage == 'READY_AMBUSH'
                               else (20.0 if stage == 'CROSS_RESONANCE'
                                     else (16.0 if stage == 'ZT_WASH_WATCH' else 8.0))))))
            + (12.0 if in_3080 else 0.0)
            + (12.0 if bp.get('is_resonance') else 0.0)
            + (8.0 if seed.get('ever_in_battle') else 0.0)
            + min(n_pick_days, 4) * 5.0
            + max(0.0, (0.85 - best_shrink) * 20.0)
            + max(0.0, (2.5 - anchor_dist_pct) * 4.0)
        )

        is_action_ready = stage in ('SECOND_WAVE', 'READY_AMBUSH', 'CROSS_RESONANCE')
        tplan = BP.calc_trade_plan(bp, entry_px=None, phase_code=phase_info['phase_code'],
                                   is_core=(bp.get('is_resonance') or stage == 'SECOND_WAVE'),
                                   is_squat=True, actionable=True)

        item = {
            'symbol': s, 'code': seed['code'], 'name': seed['name'] or q.get('name') or seed['code'],
            'industry': sw_map.get(s, '—'),
            'mktcap_yi': mc, 'in_3080': in_3080,
            'amount_yi': q.get('amount_yi') or 0.0,
            'first_date': seed['first_date'],
            'age_days': age_days,
            'days_since_zt': days_since_zt,
            'n_consec_zt': n_consec_zt,
            'is_hard_zt_seed': bool(seed.get('is_hard_zt_seed')),
            'n_pick_days': n_pick_days,
            'ever_in_battle': seed.get('ever_in_battle', False),
            'seed_tags': seed['tags'][:4],
            'entry_close': round(c0, 2),
            'close': round(cur_c, 2),
            'chg': round(day_chg, 2),
            'cum_ret': round(cum_ret, 2),
            'shrink_ratio': round(best_shrink, 2),
            'anchor_dist_pct': anchor_dist_pct,
            'macd_turn_up': macd_turn_up,
            'ref_vol_hand': max(100.0, _to_hand(v0)),
            'prev_vol_hand': max(100.0, _to_hand(prev_v)),
            'zt_vol_hand': max(100.0, _to_hand(zt_vol_post)),
            'zt_avg_post': zt_avg_post,
            'blown_high': unreclaimed_blown_high,
            'single_pos': tplan['single_pos'],
            'tp_range_str': tplan['tp_range_str'],
            'd2_cut_px': tplan['d2_cut_px'],
            'stage': stage,
            'stage_label': stage_label,
            'bp': bp,
            'score': round(inc_score, 1),
        }
        active_pool.append(item)
        if is_action_ready:
            ready_ambush.append(item)

    active_pool.sort(key=lambda x: (-x['score'], 0 if x['in_3080'] else 1, x['anchor_dist_pct']))
    ready_ambush.sort(key=lambda x: (-x['score'], 0 if x['in_3080'] else 1, x['anchor_dist_pct']))

    payload = {
        'date': run_d,
        'mmdd': mmdd,
        'window_days': prior_days,
        'total_seeds': len(seeds),
        'hard_zt_seeds': n_hard_zt_seeds,
        'kicked_stats': kicked_stats,
        'today_zt_grads': today_zt_grads,
        'today_blown_warns': today_blown_warns,
        'n_active': len(active_pool),
        'n_ready': len(ready_ambush),
        'ready_ambush': ready_ambush[:15],
        'active_pool': active_pool[:45],
    }
    auc_today_fn = '竞价分析_%s.json' % mmdd
    if os.path.exists(auc_today_fn):
        payload = merge_morning_auction_movers(payload, auc_today_fn, today_d=run_d)
    json.dump(payload, open('incubation_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    open('蓄势孵化跟踪_%s.html' % mmdd, 'w', encoding='utf-8').write(render_html(payload))
    print('[incubation-v39] 近10日种子 %d 只(含涨停早封硬板%d只) -> 淘汰(破位%d/已板毕业%d[今日板%d]/超幅%d/超时弱势%d) -> 留存活票 %d 只(🎯进场就绪 %d 只)'
          % (len(seeds), n_hard_zt_seeds, kicked_stats['broken'], kicked_stats['graduated_zt'], len(today_zt_grads),
             kicked_stats['overextended'], kicked_stats['stale_7_10'], len(active_pool), len(ready_ambush)), flush=True)


LIVE_RADAR_CSS = """
.olr-box{background:#fff;border-radius:15px;box-shadow:0 5px 22px rgba(15,23,42,.07);border:1.5px solid #cbd5e1;overflow:hidden;margin-bottom:18px}
.olr-head{background:linear-gradient(135deg,#0f172a,#1e3a5f,#0f766e);color:#fff;padding:15px 20px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px}
.olr-head h2{font-size:17px;margin:0;font-weight:800}
.olr-sub{font-size:12px;color:#ccfbf1;margin-top:3px}
.olr-ctrl{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.olr-btn{cursor:pointer;border:0;border-radius:8px;padding:6px 12px;font-size:12px;font-weight:800;background:#fef08a;color:#713f12}
.olr-btn.sec{background:rgba(255,255,255,.16);color:#fff;border:1px solid rgba(255,255,255,.35)}
.olr-btn.on{background:#22c55e;color:#fff;border-color:#16a34a}
.olr-grad-bar{background:#fff1f2;border-bottom:1px solid #fecdd3;padding:8px 18px;font-size:12px;color:#9f1239}
.olr-tbl{width:100%;border-collapse:collapse;font-size:12.5px}
.olr-tbl th,.olr-tbl td{padding:9px 8px;border-bottom:1px solid #eef2f6;text-align:center;vertical-align:middle}
.olr-tbl th{background:#f8fafc;color:#334155;font-weight:700;white-space:nowrap}
.olr-tbl td.tl{text-align:left}
.sig-buy{display:inline-block;background:#16a34a;color:#fff;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.sig-2nd{display:inline-block;background:#7c3aed;color:#fff;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.sig-fire{display:inline-block;background:#dc2626;color:#fff;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.sig-near{display:inline-block;background:#fef3c7;color:#92400e;border:1px solid #f59e0b;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.sig-brk{display:inline-block;background:#e2e8f0;color:#64748b;padding:2px 7px;border-radius:6px;font-weight:700;font-size:11px;text-decoration:line-through}
.sig-wait{display:inline-block;background:#eff6ff;color:#1d4ed8;padding:2px 7px;border-radius:6px;font-weight:700;font-size:11px}
"""


def _build_radar_js_items(pool_items):
    out = []
    for r in pool_items:
        bp = r.get('bp') or {}
        out.append({
            'sym': r['symbol'], 'code': r['code'], 'name': r['name'],
            'ind': r.get('industry', '—'), 'mc': r.get('mktcap_yi') or 0,
            'in3080': bool(r.get('in_3080')),
            'age': r['age_days'], 'fdate': r['first_date'][5:],
            'npick': r.get('n_pick_days', 1),
            'tags': ' + '.join((r.get('seed_tags') or [])[:3]),
            'stage': r['stage'], 'st_lbl': r['stage_label'],
            'c0': r['entry_close'], 'close': r['close'], 'chg': r['chg'],
            'cum': r['cum_ret'], 'shrink': r['shrink_ratio'],
            'ref_vh': r.get('ref_vol_hand', 1000.0),
            'prev_vh': r.get('prev_vol_hand', 1000.0),
            'zt_vh': r.get('zt_vol_hand', 1000.0),
            'buy_lo': bp.get('buy_lo', 0), 'buy_hi': bp.get('buy_hi', 0),
            'buy_str': bp.get('buy_range_str', '—'),
            'chase': bp.get('chase_max', 999), 'stop': bp.get('stop_px', 0),
            'stop_lbl': bp.get('stop_lbl', '防守'),
            'ma5': bp.get('ma5_next', 0),
            'zt_avg': r.get('zt_avg_post') or bp.get('zt_avg') or 0,
            'blown_hi': r.get('blown_high') or 0,
            'auc_open': r.get('auc_open') or 0,
            'auc_gap': r.get('auc_gap') or 0,
            'is_res': bool(bp.get('is_resonance')),
            'pos': r.get('single_pos', '15%~20%'),
            'tp_str': r.get('tp_range_str', '—'),
            'cut_d2': r.get('d2_cut_px', 0),
        })
    return out


def render_live_radar_fragment(payload, tag, max_default_rows=14):
    """生成可直接嵌入首页 index.html 的《🎯 近10日往期老票盘中实时进场雷达》交互组件。"""
    pool_items = payload.get('active_pool') or []
    href = '蓄势孵化跟踪_%s.html' % tag
    if not pool_items:
        return ''
    js_data = json.dumps(_build_radar_js_items(pool_items), ensure_ascii=False)
    grads = payload.get('today_zt_grads') or []
    bwarns = payload.get('today_blown_warns') or []
    grad_parts = []
    if grads:
        g_chips = ' 、 '.join(
            '<b>%s(%s)</b>[潜伏%d日今日真封板毕业, 较首入%+.1f%%]' % (g['name'], g['code'], g['age_days'], g['cum_ret'])
            for g in grads[:6]
        )
        grad_parts.append('<div class="olr-grad-bar">🔥 <b>往期老票今日「真封板收盘」毕业喜报（共 %d 只）：</b>%s</div>' % (len(grads), g_chips))
    if bwarns:
        bw_chips = ' 、 '.join(
            '<b>%s(%s)</b>[冲板%.2f炸板回落至%.2f, 禁左侧低吸]' % (w['name'], w['code'], w['blown_high'], w['close'])
            for w in bwarns[:4]
        )
        grad_parts.append('<div class="olr-grad-bar" style="background:#fffbeb;border-bottom-color:#fde68a;color:#92400e">⚠️ <b>冲板炸板长上影排雷（已剥离出喜报与左侧低吸池，共 %d 只）：</b>%s</div>' % (len(bwarns), bw_chips))
    grad_html = ''.join(grad_parts)

    span_txt = ('%s ~ %s' % (payload['window_days'][0][5:], payload['window_days'][-1][5:])
                if payload.get('window_days') else '近10日')

    tpl = """<div class="olr-box">
  <div class="olr-head">
    <div>
      <h2>🎯 往期老票（近 10 日 __SPAN__）全天候进场机会雷达 · 留存活票 __N_ACT__ 只（就绪 __N_RDY__ 只）</h2>
      <div class="olr-sub">已纳近8日「🔥30~80亿早盘10:30前硬封首板/二板」种子 · 剥离炸板诱多 · 特盯断板缩量回踩双锚二波· 交易时段每 30 秒实时对比盘口价格与 U 型动态量比抓买点</div>
    </div>
    <div class="olr-ctrl">
      <span id="olr_ts" style="font-size:11.5px;color:#fef08a;font-weight:700">准备拉取实时盘口...</span>
      <button class="olr-btn" onclick="window.olrRefreshNow()">⚡ 立即刷新实时买点</button>
      <button class="olr-btn sec on" id="olr_auto_btn" onclick="window.olrToggleAuto()">⏱️ 30秒盯盘: 开</button>
      <button class="olr-btn sec" id="olr_flt_btn" onclick="window.olrToggleFilter()">仅看已触发机会: 关</button>
      <a href="__HREF__" target="_blank" style="color:#fff;font-size:12px;font-weight:700;text-decoration:underline">全池明细 →</a>
    </div>
  </div>
  __GRAD_HTML__
  <div style="overflow-x:auto">
    <table class="olr-tbl">
      <thead><tr>
        <th>#</th><th>盘中实时进场信号 & 仓位</th><th>往期老票 / 市值·行业</th><th>观察第N天 / 基因</th>
        <th>实时价 (当日/较首入)</th><th>动态预计量比</th><th>🎯 着重买卖点 (实时买区 / S2止盈价 / 止损线)</th>
      </tr></thead>
      <tbody id="olr_tbody"></tbody>
    </table>
  </div>
</div>
<script>
(function(){
  const OLR_ITEMS = __JS_DATA__;
  const MAX_DEF = __MAX_DEF__;
  let olrOnlyTrig = false;
  let olrAutoOn = true;
  let olrTimer = null;

  function loadQt(url) {
    return new Promise((res) => {
      const s = document.createElement('script');
      s.src = url; s.charset = 'gbk';
      s.onload = () => { s.remove(); res(true); };
      s.onerror = () => { s.remove(); res(false); };
      document.head.appendChild(s);
    });
  }

  // A股分时累计成交量 U 型经验权重 F(M)，避免早盘前30分钟天然密集量被线性误判为全天爆量
  function uCurveFactor(ts) {
    if (!ts || ts.length < 14) return 1.0;
    const hh = parseInt(ts.slice(8, 10), 10), mm = parseInt(ts.slice(10, 12), 10);
    const hm = hh * 60 + mm;
    if (hm < 9 * 60 + 30) return 0.015;
    if (hm >= 15 * 60) return 1.0;
    let m = 0;
    if (hm <= 11 * 60 + 30) m = Math.max(1, hm - (9 * 60 + 30));
    else if (hm < 13 * 60) m = 120;
    else m = 120 + Math.min(120, hm - 13 * 60);
    const pts = [[0,0.01],[15,0.13],[30,0.22],[60,0.38],[90,0.47],[120,0.55],[150,0.67],[180,0.75],[210,0.82],[240,1.0]];
    for (let i = 1; i < pts.length; i++) {
      if (m <= pts[i][0]) {
        const [m0, f0] = pts[i-1], [m1, f1] = pts[i];
        return f0 + (f1 - f0) * (m - m0) / (m1 - m0);
      }
    }
    return 1.0;
  }

  function evalLiveRow(it) {
    const raw = window['v_' + it.sym] || '';
    let px = it.close, prev = it.close / (1 + it.chg/100 || 1), openPx = px, high = px, low = px, chg = it.chg, vh = 0, ts = '';
    let bid1 = 100, ask1 = 100, hasLive = false;
    if (raw && raw.indexOf('~') > 0) {
      const f = raw.split('~');
      const lp = parseFloat(f[3] || 0);
      if (lp > 0) {
        hasLive = true;
        px = lp;
        prev = parseFloat(f[4] || prev);
        openPx = parseFloat(f[5] || px) || px;
        bid1 = parseFloat(f[10] || 0);
        ask1 = parseFloat(f[20] || 0);
        high = parseFloat(f[33] || px) || px;
        low = parseFloat(f[34] || px) || px;
        chg = parseFloat(f[32] || 0);
        vh = parseFloat(f[36] || f[6] || 0);
        ts = String(f[30] || '');
      }
    }
    const limPx = prev > 0 ? (Math.round((prev * 1.10 + 1e-8) * 100) / 100) : (px * 1.10);
    const isOneword = (prev > 0 && openPx >= limPx - 0.008 && low >= limPx - 0.008 && px >= limPx - 0.008);
    const isSealed = (prev > 0 && px >= limPx - 0.008) || (hasLive && ask1 === 0 && bid1 > 0 && chg >= 9.4) || (chg >= 9.82);
    const isBlownToday = (prev > 0 && high >= limPx - 0.005 && px < limPx - 0.005);

    const cum = it.c0 > 0 ? ((px / it.c0 - 1) * 100) : it.cum;
    const uf = hasLive ? uCurveFactor(ts) : 1.0;
    const projVh = (hasLive && vh > 0) ? (vh / Math.max(0.015, uf)) : 0;
    const vrEntry = projVh > 0 ? (projVh / Math.max(100, it.ref_vh)) : it.shrink;
    const vrPrev = projVh > 0 ? (projVh / Math.max(100, it.prev_vh)) : it.shrink;
    const vrZt = projVh > 0 ? (projVh / Math.max(100, it.zt_vh)) : it.shrink;
    const candlePos = (high > low) ? ((px - low) / (high - low)) : 0.5;

    let prio = 5, sigCls = 'sig-wait', sigTxt = it.st_lbl, actTriggered = false;
    if (isOneword) {
      prio = 9; sigCls = 'sig-brk'; sigTxt = '⚪ 一字涨停(不可买)';
    } else if (isSealed) {
      prio = 8; sigCls = 'sig-brk'; sigTxt = '⚪ 已封死涨停(不可买)';
    } else if (isBlownToday) {
      prio = 8; sigCls = 'sig-near'; sigTxt = '⚠️ 今日冲板炸开·禁追';
    } else if (px < it.stop || (chg <= -5.0 && vrPrev >= 1.25)) {
      prio = 9; sigCls = 'sig-brk'; sigTxt = '🛑 破防守线·规避';
    } else if (it.auc_open > 0 && px < it.auc_open * 0.965 && chg < -1.5) {
      prio = 8; sigCls = 'sig-brk'; sigTxt = '🛑 早盘抢筹砸破证伪';
    } else if (it.blown_hi > 0 && px < it.blown_hi) {
      prio = 8; sigCls = 'sig-near'; sigTxt = '⚠️ 曾炸板压制(需放量反包' + it.blown_hi.toFixed(2) + ')';
    } else if (it.blown_hi > 0 && px >= it.blown_hi && vrPrev >= 1.30 && px <= it.chase) {
      prio = 2; sigCls = 'sig-fire'; sigTxt = '🔴 放量反包前炸板顶·转强'; actTriggered = true;
    } else if ((it.stage === 'SECOND_WAVE' || it.stage === 'ZT_WASH_WATCH') && ((px >= it.buy_lo && px <= it.buy_hi * 1.012) || (it.zt_avg > 0 && Math.abs(px / it.zt_avg - 1) <= 0.016)) && vrZt <= 0.78) {
      prio = 1; sigCls = 'sig-2nd'; sigTxt = '🔁 回马枪到价·二波可吸'; actTriggered = true;
    } else if (it.auc_open > 0 && px >= it.auc_open * 0.988 && px <= Math.max(it.buy_hi * 1.012, it.auc_open * 1.010) && px <= it.chase && chg >= 0.0 && chg <= 5.8) {
      prio = 1; sigCls = 'sig-buy'; sigTxt = '🟢 早盘抢筹回踩承接·可吸'; actTriggered = true;
    } else if (((px >= it.buy_lo && px <= it.buy_hi) || (low <= it.buy_hi && px >= low * 1.004 && px <= it.buy_hi * 1.008)) && vrEntry <= 0.92 && chg > -4.8) {
      prio = 1; sigCls = 'sig-buy'; sigTxt = '🟢 触达买点·左侧可进场'; actTriggered = true;
    } else if (it.auc_open > 0 && chg >= 1.8 && chg <= 6.8 && px > it.auc_open * 1.008 && px <= it.chase && candlePos >= 0.62) {
      prio = 2; sigCls = 'sig-fire'; sigTxt = '🔴 早盘抢筹二次拉升·转强'; actTriggered = true;
    } else if (chg >= 1.5 && chg <= 5.8 && px <= it.chase && vrPrev >= 1.35 && candlePos >= 0.60) {
      prio = 2; sigCls = 'sig-fire'; sigTxt = '🔴 盘中放量点火·右侧启动'; actTriggered = true;
    } else if (px > it.buy_hi && px <= it.buy_hi * 1.010 && vrEntry <= 0.95) {
      prio = 3; sigCls = 'sig-near'; sigTxt = '🟡 逼近买点(差' + ((px/it.buy_hi - 1)*100).toFixed(1) + '%)'; actTriggered = true;
    } else if (it.stage === 'SECOND_WAVE' || it.stage === 'READY_AMBUSH' || it.stage === 'CROSS_RESONANCE' || it.stage === 'AUCTION_MOVER') {
      prio = 4; sigCls = (it.stage === 'SECOND_WAVE' ? 'sig-2nd' : 'sig-wait'); sigTxt = it.st_lbl;
    }

    const refBuy = actTriggered ? px : ((it.buy_lo + it.buy_hi) / 2);
    const tpStr = (refBuy * 1.04).toFixed(2) + ' ~ ' + (refBuy * 1.06).toFixed(2);
    const cutPx = (refBuy * 0.97).toFixed(2);
    return { it, px, chg, cum, vrEntry, vrPrev, ts, prio, sigCls, sigTxt, actTriggered, tpStr, cutPx };
  }

  async function refreshRadar() {
    if (!OLR_ITEMS.length) return;
    const syms = OLR_ITEMS.map(x => x.sym);
    for (let i = 0; i < syms.length; i += 40) {
      await loadQt('https://qt.gtimg.cn/q=' + syms.slice(i, i + 40).join(','));
    }
    let allRows = OLR_ITEMS.map(evalLiveRow);
    const hiddenZtCnt = allRows.filter(x => x.sigTxt.indexOf('涨停(不可买)') >= 0).length;
    let rows = allRows.filter(x => x.sigTxt.indexOf('涨停(不可买)') < 0);
    rows.sort((a, b) => (a.prio - b.prio) || ((a.it.in3080 ? 0 : 1) - (b.it.in3080 ? 0 : 1)));
    const trigCnt = rows.filter(x => x.actTriggered).length;
    let disp = olrOnlyTrig ? rows.filter(x => x.actTriggered) : rows.slice(0, MAX_DEF);

    const tb = document.getElementById('olr_tbody');
    if (!disp.length) {
      tb.innerHTML = '<tr><td colspan="7" style="padding:18px;color:#64748b">当前盘口暂无老票落入实时触发区（可点右上角关闭「仅看已触发」查看全部留存蓄势老票）。</td></tr>';
    } else {
      tb.innerHTML = disp.map((r, idx) => {
        const it = r.it;
        const cCls = r.chg >= 0 ? 'up' : 'down';
        const resB = it.is_res ? '<span class="res-anc" style="margin-right:3px">★双锚</span>' : '';
        const posB = r.prio >= 8 ? '<span class="c-sub">0% 不可买/禁追</span>' : ('<span class="pos-emp-mid">● 单票 ' + it.pos + ' ●</span>');
        const bgStyle = r.prio <= 2 ? ' style="background:#f0fdf4"' : (r.prio === 3 ? ' style="background:#fffbeb"' : '');
        return '<tr' + bgStyle + '>' +
          '<td><b>' + (idx + 1) + '</b></td>' +
          '<td><span class="' + r.sigCls + '">' + r.sigTxt + '</span><br>' + posB + '</td>' +
          '<td class="tl"><b>' + it.name + '</b> <span class="c-code">' + it.code + '</span><br><span class="c-sub">' + (it.mc ? it.mc.toFixed(1)+'亿' : '—') + ' · ' + it.ind + '</span></td>' +
          '<td>' + (it.age === 0 ? '<b style="color:#c2410c">今早竞价</b>' : ('<b>第 ' + it.age + ' 天</b>')) + '<br><span class="c-sub">首入' + it.fdate + ' · ' + it.tags + '</span></td>' +
          '<td><b>' + r.px.toFixed(2) + '</b> (<span class="' + cCls + '">' + (r.chg>=0?'+':'') + r.chg.toFixed(2) + '%</span>)<br><span class="c-sub">较首入 ' + (r.cum>=0?'+':'') + r.cum.toFixed(1) + '%</span></td>' +
          '<td><b>' + r.vrEntry.toFixed(2) + 'x</b><br><span class="c-sub">较昨 ' + r.vrPrev.toFixed(2) + 'x</span></td>' +
          '<td class="c-bp">' + resB + '<span class="buy-emp-box">【买】' + it.buy_str + '</span> <span class="nochase-pill">🚫不追&gt;' + it.chase.toFixed(2) + '</span><br>' +
          '<span class="tp-emp-box" style="margin-top:3px">【止盈】' + r.tpStr + '</span> · <span class="sl-emp-box">【截断】D2&lt;' + r.cutPx + ' / 防' + it.stop.toFixed(2) + '</span></td>' +
          '</tr>';
      }).join('');
    }
    const sampleTs = (rows.find(x => x.ts && x.ts.length >= 14) || {}).ts || '';
    const tsFmt = sampleTs ? (sampleTs.slice(8,10)+':'+sampleTs.slice(10,12)+':'+sampleTs.slice(12,14)) : '静态收盘快照';
    document.getElementById('olr_ts').textContent = '可买信号 ' + trigCnt + ' 只' + (hiddenZtCnt > 0 ? (' · 已自动净池剔除已涨停 ' + hiddenZtCnt + ' 只') : '') + ' · 盘口 ' + tsFmt;
  }

  window.olrRefreshNow = refreshRadar;
  window.olrToggleFilter = function() {
    olrOnlyTrig = !olrOnlyTrig;
    const b = document.getElementById('olr_flt_btn');
    b.textContent = '仅看已触发机会: ' + (olrOnlyTrig ? '开' : '关');
    b.classList.toggle('on', olrOnlyTrig);
    refreshRadar();
  };
  window.olrToggleAuto = function() {
    olrAutoOn = !olrAutoOn;
    const b = document.getElementById('olr_auto_btn');
    b.textContent = '⏱️ 30秒盯盘: ' + (olrAutoOn ? '开' : '关');
    b.classList.toggle('on', olrAutoOn);
  };

  window.addEventListener('DOMContentLoaded', () => {
    refreshRadar();
    olrTimer = setInterval(() => {
      if (!olrAutoOn) return;
      const d = new Date();
      const bjH = (d.getUTCHours() + 8) % 24, bjM = d.getUTCMinutes();
      const hm = bjH * 60 + bjM;
      if ((hm >= 9*60+24 && hm <= 11*60+32) || (hm >= 12*60+59 && hm <= 15*60+3)) {
        refreshRadar();
      }
    }, 30000);
  });
})();
</script>"""
    return (tpl.replace('__SPAN__', span_txt)
               .replace('__N_ACT__', str(payload.get('n_active', len(pool_items))))
               .replace('__N_RDY__', str(payload.get('n_ready', 0)))
               .replace('__HREF__', href)
               .replace('__GRAD_HTML__', grad_html)
               .replace('__JS_DATA__', js_data)
               .replace('__MAX_DEF__', str(max_default_rows)))


def render_html(payload):
    ks = payload['kicked_stats']
    win_span = ('%s ~ %s' % (payload['window_days'][0][5:], payload['window_days'][-1][5:])
                if payload['window_days'] else '近10日')
    live_frag = render_live_radar_fragment(payload, payload.get('mmdd', ''), max_default_rows=36)

    def _rows(lst):
        out = []
        for idx, r in enumerate(lst, 1):
            bp = r['bp']
            st_cls = ('st-2nd' if r['stage'] in ('SECOND_WAVE', 'ZT_WASH_WATCH')
                      else ('st-ready' if r['stage'] == 'READY_AMBUSH'
                            else ('st-cross' if r['stage'] == 'CROSS_RESONANCE' else 'st-watch')))
            cap_b = ('<b>%.1f亿</b> <span class="cap-b">30-80亿</span>' % r['mktcap_yi']
                     if r['in_3080'] else ('%.1f亿' % (r['mktcap_yi'] or 0)))
            res_b = '<span class="res-b">★双锚共振</span> ' if bp.get('is_resonance') else ''
            zt_v = r.get('zt_avg_post') or bp.get('zt_avg')
            zt_s = ('前板均%.2f' % zt_v) if zt_v else '无近期板'
            is_rdy = (r['stage'] in ('SECOND_WAVE', 'READY_AMBUSH', 'CROSS_RESONANCE'))
            pos_txt = ('● %s ●' % r.get('single_pos', '15%~20%')) if is_rdy else '盘中触买点/点火上仓'
            pos_cls = 'pos-rdy' if is_rdy else 'pos-wait'
            out.append(
                '<tr>'
                '<td>%d</td>'
                '<td><span class="%s">%s</span><br><span class="%s">%s</span></td>'
                '<td class="tl"><b>%s</b> <span class="mono">%s</span><br><span class="sub">%s · %s</span></td>'
                '<td><b>%s</b><br><span class="sub">首入 %s · 命中%d次</span></td>'
                '<td class="tl"><span class="sub">%s</span></td>'
                '<td><b>%.2f</b> (<span class="%s">%+.2f%%</span>)<br><span class="sub">较首入 %+.2f%%</span></td>'
                '<td><b>%.2f 倍</b><br><span class="sub">%s</span></td>'
                '<td class="bp-td tl">'
                '<div style="margin-bottom:3px">%s<span class="buy-b">【买】%s</span> <span class="sub">(距买点%.1f%% · 🚫不追&gt;%.2f)</span></div>'
                '<div style="margin-bottom:3px"><span class="tp-b">【止盈】%s (+4%%~6%%/封板留)</span> <span class="sub">MA5 %.2f·%s</span></div>'
                '<div><span class="sl-b">【止损】D2&lt;%.2f(-3%%) · 防守%.2f(%s)</span></div>'
                '</td>'
                '</tr>'
                % (
                    idx, st_cls, r['stage_label'], pos_cls, pos_txt,
                    r['name'], r['code'], cap_b, r['industry'],
                    ('今早竞价' if r['age_days'] == 0 else ('第 %d 天' % r['age_days'])), r['first_date'][5:], r['n_pick_days'],
                    ' + '.join(r['seed_tags']),
                    r['close'], 'up' if r['chg'] >= 0 else 'down', r['chg'], r['cum_ret'],
                    r['shrink_ratio'], '地量衰竭' if r['shrink_ratio'] <= 0.65 else '温和换手',
                    res_b, bp['buy_range_str'], r['anchor_dist_pct'], bp['chase_max'],
                    r.get('tp_range_str', '—'), bp['ma5_next'], zt_s,
                    r.get('d2_cut_px') or bp['stop_px'], bp['stop_px'], bp['stop_lbl'],
                )
            )
        return ''.join(out)

    ready_trs = _rows(payload['ready_ambush']) or (
        '<tr><td colspan="8" style="padding:20px;color:#64748b">收盘静态截面暂无同时满足极值蹲坑/回马枪条件标的，交易时段上方实时雷达将每 30 秒自动捕捉盘中回踩到价机会。</td></tr>'
    )
    watch_only = [x for x in payload['active_pool'] if x['stage'] in ('AUCTION_MOVER', 'ZT_WASH_WATCH', 'HOLD_WATCH', 'BLOWN_CAUTION')]
    watch_trs = _rows(watch_only) or (
        '<tr><td colspan="8" style="padding:18px;color:#64748b">当前留存活票已全部列于上方就绪池。</td></tr>'
    )

    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>近10日往期老票全天候进场雷达 & 缩量蹲坑池 · %(date)s</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f3f6fb;color:#1e293b;padding:20px;line-height:1.55}
.wrap{max-width:1340px;margin:0 auto}
header{background:linear-gradient(135deg,#0f172a,#1e3a5f,#0f766e);color:#fff;border-radius:15px;padding:22px 26px;margin-bottom:16px}
header h1{font-size:21px;margin-bottom:6px}header p{font-size:12.5px;color:#ccfbf1}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:16px}
.kpi{background:#fff;border-radius:12px;padding:14px;text-align:center;box-shadow:0 2px 10px rgba(15,23,42,.05)}
.kpi .v{font-size:22px;font-weight:800;color:#0f172a}.kpi .l{font-size:12px;color:#64748b;margin-top:4px}
.card{background:#fff;border-radius:14px;padding:20px;box-shadow:0 3px 14px rgba(15,23,42,.06);margin-bottom:16px}
.card h2{font-size:16px;margin-bottom:8px;color:#0f172a;border-left:4px solid #0d9488;padding-left:10px}
.meta{font-size:12.5px;color:#64748b;margin-bottom:12px}
.table-scroll{overflow-x:auto}table{width:100%%;border-collapse:collapse;font-size:12.5px}
th,td{padding:9px 8px;border-bottom:1px solid #eef2f6;text-align:center;vertical-align:middle}
th{background:#f8fafc;color:#334155;font-weight:700;white-space:nowrap}
td.tl{text-align:left}.bp-td,.c-bp{background:#fffbeb;white-space:nowrap;border-left:3px solid #f59e0b;text-align:left}
.pos-rdy,.pos-emp-mid{display:inline-block;margin-top:4px;background:#0f766e;color:#fff;padding:2px 7px;border-radius:5px;font-weight:800;font-size:11px}
.pos-wait{display:inline-block;margin-top:4px;background:#e2e8f0;color:#475569;padding:1px 6px;border-radius:5px;font-weight:600;font-size:10.5px}
.buy-b,.buy-emp-box{display:inline-block;background:#fef2f2;color:#b91c1c;border:1.5px solid #ef4444;padding:1px 6px;border-radius:4px;font-weight:900;font-size:12px}
.nochase-pill{display:inline-block;background:#fee2e2;color:#991b1b;padding:1px 5px;border-radius:4px;font-weight:700;font-size:10.5px}
.tp-b,.tp-emp-box{display:inline-block;background:#fff1f2;color:#be123c;border:1px solid #fda4af;padding:1px 6px;border-radius:4px;font-weight:800;font-size:11.5px}
.sl-b,.sl-emp-box{display:inline-block;background:#ecfdf5;color:#047857;border:1px solid #6ee7b7;padding:1px 6px;border-radius:4px;font-weight:800;font-size:11px}
.mono,.c-code{font-family:monospace;color:#64748b}.sub,.c-sub{color:#64748b;font-size:11px}
.st-2nd{display:inline-block;background:#ede9fe;color:#6d28d9;border:1px solid #c4b5fd;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.st-ready{display:inline-block;background:#dcfce7;color:#166534;border:1px solid #86efac;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.st-cross{display:inline-block;background:#fef3c7;color:#92400e;border:1px solid #fde68a;padding:2px 8px;border-radius:6px;font-weight:700;font-size:11.5px}
.st-watch{display:inline-block;background:#f1f5f9;color:#475569;padding:2px 8px;border-radius:6px;font-size:11.5px}
.cap-b{background:#dbeafe;color:#1d4ed8;padding:1px 5px;border-radius:4px;font-size:10.5px;font-weight:700}
.res-b,.res-anc{background:#dc2626;color:#fff;padding:1px 5px;border-radius:4px;font-size:10.5px;font-weight:700}
.up{color:#c0392b;font-weight:700}.down{color:#15803d;font-weight:700}
footer{text-align:center;color:#94a3b8;font-size:12px;margin-top:14px}
%(live_css)s
@media(max-width:760px){body{padding:10px}.kpis{grid-template-columns:repeat(2,1fr)}}
</style></head><body><div class="wrap">
<header>
  <h1>🎯 近 10 日往期老票全天候进场雷达 &「板后回马枪 / 缩量蹲坑」池 · %(date)s</h1>
  <p>回溯窗口：%(span)s ｜ 三踢一留清池（踢破位 %(brk)d 只 · 已连板/毕业 %(zt)d 只 · 踢透支 %(ov)d 只 · 踢7~10日横盘弱势 %(st7)d 只）｜ 直连首页盘中 30 秒盯盘、晚间联播唤醒与次日 09:25 竞价点火</p>
</header>
<div class="kpis">
  <div class="kpi"><div class="v">%(seeds)d 只</div><div class="l">近10日核心种子老票</div></div>
  <div class="kpi"><div class="v" style="color:#16a34a">%(ready)d 只</div><div class="l">🎯蹲坑/🔁回马枪就绪</div></div>
  <div class="kpi"><div class="v" style="color:#2563eb">%(act)d 只</div><div class="l">全天候实时监控活票</div></div>
  <div class="kpi"><div class="v" style="color:#dc2626">%(zt)d 只</div><div class="l">近10日池内已涨停毕业</div></div>
</div>
%(live_frag)s
<div class="card">
  <h2>一、收盘静态就绪池：「🔁首板后回马枪二波」+「🎯缩量蹲坑守双锚」+「⚡跨日复选转强」（前排自动回流明日作战卡）</h2>
  <div class="meta">触发标准：①首板后缩量 ≤0.75 倍洗盘 1~5 日守住首板最低价；或 ②未板老票成交量萎缩至 ≤0.68 倍且现价贴近「动态5日线×前板均价」≤2.2%%；或 ③跨日二次复选收阳。</div>
  <div class="table-scroll"><table><thead><tr>
    <th>#</th><th>蓄势状态 & ★参考仓位</th><th>标的 / 市值·行业</th><th>观察天数</th><th>历史入选基因</th>
    <th>收盘价 / 较首入</th><th>缩量比</th><th>🎯 着重买卖点 (买区 / S2止盈价 / 止损防守线)</th>
  </tr></thead><tbody>%(ready_trs)s</tbody></table></div>
</div>
<div class="card">
  <h2>二、留存洗盘待命池：结构完好活票（盘中由上方 30 秒雷达盯低吸，次日 09:25 若抢筹自动标 ★★老票点火着重号）</h2>
  <div class="table-scroll"><table><thead><tr>
    <th>#</th><th>蓄势状态 & ★参考仓位</th><th>标的 / 市值·行业</th><th>观察天数</th><th>历史入选基因</th>
    <th>收盘价 / 较首入</th><th>缩量比</th><th>🎯 着重买卖点 (买区 / S2止盈价 / 止损防守线)</th>
  </tr></thead><tbody>%(watch_trs)s</tbody></table></div>
</div>
<footer>客观历史选票跨日跟踪与盘口实时统计 · 不构成任何买卖建议</footer>
</div></body></html>""" % dict(
        date=payload['date'], span=win_span, brk=ks['broken'], zt=ks['graduated_zt'],
        ov=ks['overextended'], st7=ks.get('stale_7_10', 0),
        seeds=payload['total_seeds'], ready=payload['n_ready'], act=payload['n_active'],
        live_css=LIVE_RADAR_CSS, live_frag=live_frag,
        ready_trs=ready_trs, watch_trs=watch_trs,
    )


if __name__ == '__main__':
    main()
