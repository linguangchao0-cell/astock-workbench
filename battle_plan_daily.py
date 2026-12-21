# -*- coding: utf-8 -*-
"""明日实战浓缩作战卡生成器（battle_plan_daily.py · V3.0 实战瘦身核心大脑）。

职责：
  1) 将每日全市场 80~120 只海选技术信号，通过「四层实战漏斗」浓缩为 5~8 只（退潮/空头期自动收紧为 0~3 只）核心备选股：
     - 第一层（噪音剔除）：剔除⑨首板洗盘负期望池、剔除⑦未涨停确认原始池、多头期自动静默隐藏④逆势超跌池、剔除已封死涨停不可买股；
     - 第二层（基因与市值聚焦）：优先锁定 30~80 亿黄金弹性市值（兼容 25~120 亿强共振风口龙头），强制要求具备涨停基因（近60日有板或130日触板≥1）或 ≥2 个独立主模型强共振；
     - 第三层（对口环境正期望）：校验当前大盘多/空状态下的历史分组胜率与 T+1 实盘期望，剔除环境错配负期望信号；
     - 第四层（风口与双锚共振加权）：优先近 5 日申万涨停前三热门风口行业、优先「动态5日线×前板均价」双锚共振标的。
  2) 自动将入选标的拆分为「⚔️早盘竞价进攻轨」与「🛡️三锚低吸防守轨」，给出次日 09:25 竞价红线、盘中买点区间、追高上限、防守位与 T+1 S2 卖出规则。
  3) 输出：
     - battle_plan_MMDD.json        供首页 index.html 第一屏直接内嵌展示，并供次日 09:26 preopen_auction.py 置顶按轨判卷
     - 明日作战卡_MMDD.html         独立极简实战作战卡页面

全部为客观历史形态统计与规则化条件推演，不构成任何买卖建议。
"""
from collections import defaultdict
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import date_utils as DU
import buy_point_engine as BP
import regime_env as RE
import stock_dna as DNA
import build_sw_industry as BSW
import plat7_card as P7C


def calc_emotion_and_regime(mmdd, run_d):
    """综合上证 vs MA20 + 当日涨停梯队晋级率/炸板率 + 上批 T+1 胜率，输出作战环境与参考仓位档。"""
    mkt_state, sh_c, ma20 = '多头', None, None
    gt_fn = 'greentrend_%s.json' % mmdd
    if os.path.exists(gt_fn):
        try:
            mk = json.load(open(gt_fn, encoding='utf-8')).get('market') or {}
            mkt_state = mk.get('state') or '多头'
            sh_c = float(mk['sh_close']) if mk.get('sh_close') else None
            ma20 = float(mk['ma20']) if mk.get('ma20') else None
        except Exception:
            pass
    if sh_c is None:
        try:
            st_r = RE.state_of(run_d)
            if st_r:
                mkt_state = st_r
        except Exception:
            pass

    lu_fn = 'daily_limitup_%s.json' % mmdd
    lu_hits = []
    if os.path.exists(lu_fn):
        try:
            lu_hits = json.load(open(lu_fn, encoding='utf-8')).get('hits') or []
        except Exception:
            lu_hits = []
    n_zt = len(lu_hits)
    n_lb = sum(1 for x in lu_hits if (x.get('lbc') or 0) >= 2)
    n_zb = sum(1 for x in lu_hits if x.get('zbc'))
    max_lb = max([(x.get('lbc') or 1) for x in lu_hits], default=0)

    prev_lu = DU.list_dated_jsons('daily_limitup', before_date=run_d)[-6:]
    prev_n = None
    peak_n = n_zt
    for _d, _m, fp in prev_lu:
        try:
            c = len(json.load(open(fp, encoding='utf-8')).get('hits') or [])
            peak_n = max(peak_n, c)
            prev_n = c
        except Exception:
            pass

    jinji = round(n_lb / prev_n * 100.0, 1) if prev_n else None
    zbr = round(n_zb / n_zt * 100.0, 1) if n_zt else None
    drop_pct = round((1.0 - n_zt / peak_n) * 100.0, 1) if peak_n > 0 else 0.0

    # 上一批选票 T+1 上涨率
    last_t1_win = None
    _rd, _rm, rev_fp = DU.latest_json('daily_review', max_date=run_d)
    if rev_fp and os.path.exists(rev_fp):
        try:
            recs = json.load(open(rev_fp, encoding='utf-8')).get('records') or []
            by_d = defaultdict(list)
            for r in recs:
                if r.get('per_day'):
                    by_d[r['date']].append(r['per_day'][0]['chg'])
            if by_d:
                ld = max(by_d.keys())
                arr = by_d[ld]
                last_t1_win = round(100.0 * sum(1 for v in arr if v > 0) / len(arr), 1)
        except Exception:
            pass

    flags = []
    if jinji is not None and jinji < 20.0:
        flags.append('连板晋级率%.1f%%<20%%' % jinji)
    if zbr is not None and zbr > 35.0:
        flags.append('开板率%.1f%%>35%%' % zbr)
    if drop_pct >= 45.0 and n_zt < 45:
        flags.append('涨停家数较近峰回落%.0f%%' % drop_pct)
    if n_zt > 0 and max_lb <= 3:
        flags.append('最高连板仅%d板' % max_lb)
    if last_t1_win is not None and last_t1_win < 42.0:
        flags.append('上批T+1胜率%.1f%%偏弱' % last_t1_win)

    is_bear = (mkt_state == '空头')
    if is_bear or len(flags) >= 3:
        phase = '退潮/空头防守期'
        phase_code = 'DEFENSE'
        pos_guide = '0% ~ 20%（轻仓试错或空仓观望）'
        track_rule = '暂停早盘追涨进攻轨，仅观察跌回三锚支撑位的极值低吸防守轨'
        max_picks = 4
    elif len(flags) == 2:
        phase = '分化震荡精选期'
        phase_code = 'SELECTIVE'
        pos_guide = '20% ~ 40%（单票上限 ≤20%，严控追高）'
        track_rule = '防守低吸轨为主，进攻轨仅留热门风口+强基因前排1~2只'
        max_picks = 6
    else:
        phase = '主升/回暖进攻期'
        phase_code = 'ATTACK'
        pos_guide = '50% ~ 60%（单票上限 ≤25%~30%）'
        track_rule = '早盘竞价进攻轨 + 5日线/前板均价低吸防守轨双轨开启'
        max_picks = 8

    return {
        'mkt_state': mkt_state, 'is_bear': is_bear,
        'sh_close': sh_c, 'sh_ma20': ma20,
        'n_zt': n_zt, 'max_lb': max_lb, 'jinji': jinji, 'zbr': zbr,
        'last_t1_win': last_t1_win, 'flags': flags,
        'phase': phase, 'phase_code': phase_code,
        'pos_guide': pos_guide, 'track_rule': track_rule,
        'max_picks': max_picks,
    }


def load_hot_sectors(run_d):
    cnt = defaultdict(int)
    sw = BSW.load_cache()
    for _d, _m, fp in DU.list_dated_jsons('daily_limitup', max_date=run_d)[-5:]:
        try:
            for h in json.load(open(fp, encoding='utf-8')).get('hits') or []:
                c = str(h.get('code') or '').zfill(6)
                s = ('sh' if c.startswith('6') else 'sz') + c
                ind = sw.get(s)
                if ind:
                    cnt[ind] += 1
        except Exception:
            pass
    ranked = sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))
    top3 = [k for k, _ in ranked[:3]]
    top5 = [k for k, _ in ranked[:5]]
    return top3, top5, dict(ranked), sw


def load_confirmed_plat7(mmdd, run_d):
    """仅提取模型⑦中已在信号后1-3日出现涨停右侧确认（CONFIRM）的标的，剔除左侧未确认噪音池。"""
    out = []
    try:
        cands = P7C._load_candidates(mmdd, ref_date=run_d)
        for h in cands:
            st = P7C._state_of(h, run_d)
            if st and st.get('st') == 'CONFIRM' and st.get('confirm_day') == run_d:
                out.append(h)
    except Exception:
        pass
    return out


def main():
    run_d = None
    for a in sys.argv[1:]:
        if a.startswith('--date='):
            run_d = DU.resolve_mmdd(a.split('=', 1)[1])
        elif not a.startswith('--'):
            run_d = DU.resolve_mmdd(a)
    if not run_d:
        d_lat, _ = DU.latest_date_across(['greentrend', 'daily_review', 'wave_descent'])
        run_d = d_lat or DU.bj_today_str('%Y-%m-%d')
    mmdd = DU.mmdd_of(run_d)

    emo = calc_emotion_and_regime(mmdd, run_d)
    is_bear = emo['is_bear']
    top3_sec, top5_sec, sec_counts, sw_map = load_hot_sectors(run_d)

    hq_fn = 'hq_cache_%s.json' % run_d.replace('-', '')
    hq_exact = os.path.exists(hq_fn)
    if hq_exact:
        hq = json.load(open(hq_fn, encoding='utf-8'))
    else:
        hq_all = sorted(glob.glob('hq_cache_*.json'))
        hq = json.load(open(hq_all[-1], encoding='utf-8')) if hq_all else {}

    # 读取涨停潜力画像信息（含 zt20 / zt60 / profile / hist_rate）
    zt_pred_map = {}
    zp_fn = '涨停潜力_%s.json' % mmdd
    if os.path.exists(zp_fn):
        try:
            zp = json.load(open(zp_fn, encoding='utf-8'))
            for grp_rows in (zp.get('groups') or {}).values():
                for r in grp_rows:
                    zt_pred_map[r['sym']] = r
        except Exception:
            pass

    # 读取 30-80 亿胜率表辅助提取历史分组胜率
    ap_map = {}
    ap_fn = 'all_picks_3080_%s.json' % mmdd
    if os.path.exists(ap_fn):
        try:
            for r in json.load(open(ap_fn, encoding='utf-8')).get('rows') or []:
                ap_map[r['symbol']] = r
        except Exception:
            pass

    # 收集精简净化后的核心信号源（剔除⑨负期望、剔除⑦未确认原始池、多头期隐藏④超跌）
    raw_total = 0
    pool = {}

    def add_hit(sym, name, label, fam_key, track_hint, primary_tk, extra_score=0.0):
        nonlocal raw_total
        raw_total += 1
        if not sym or sym.startswith(('bj', 'sh688', 'sh689', 'sz300', 'sz301', 'sz302')):
            return
        if 'ST' in (name or '').upper() or '退' in (name or ''):
            return
        p = pool.setdefault(sym, {
            'symbol': sym, 'code': sym[2:], 'name': name,
            'labels': [], 'families': set(),
            'attack_votes': 0, 'defense_votes': 0,
            'primary_tk': primary_tk, 'bonus': 0.0,
        })
        if name and not p['name']:
            p['name'] = name
        if label not in p['labels']:
            p['labels'].append(label)
        p['families'].add(fam_key)
        if track_hint == 'ATTACK':
            p['attack_votes'] += 1
        else:
            p['defense_votes'] += 1
        p['bonus'] += extra_score

    # 1) ①绿柱趋势（优选3-6天稳步/绿柱缩短）
    fn1 = 'greentrend_%s.json' % mmdd
    if os.path.exists(fn1):
        for h in json.load(open(fn1, encoding='utf-8')).get('hits') or []:
            d = h.get('days', 0)
            sc = (8.0 if h.get('steady') else 0.0) + (6.0 if 3 <= d <= 5 else 0.0) + (4.0 if h.get('hist_shrink') else 0.0)
            add_hit(h['symbol'], h.get('name', ''), '①绿柱%d天%s' % (d, '·稳步' if h.get('steady') else ''),
                    'F_T1', 'DEFENSE', 'T1', sc)

    # 2) ②+⑩ 合并为「零轴企稳族 F_ZERO」
    for pref, lbl in (('longgreen', '②零轴转红'), ('near_zero', '⑩贴零轴')):
        fnz = '%s_%s.json' % (pref, mmdd)
        if os.path.exists(fnz):
            for h in json.load(open(fnz, encoding='utf-8')).get('hits') or []:
                add_hit(h['symbol'], h.get('name', ''), lbl, 'F_ZERO', 'DEFENSE', 'T2', 4.0)

    # 3) ③峰谷回落 CV（CV<=0.6 高优）
    fn3 = 'wave_descent_%s.json' % mmdd
    if os.path.exists(fn3):
        for h in json.load(open(fn3, encoding='utf-8')).get('hits') or []:
            cv = h.get('cv_down', 0.7)
            in_time = bool(h.get('mean_down') and h.get('days_after_peak', 0) >= 0.6 * h['mean_down'])
            sc = (10.0 if cv <= 0.55 else 5.0) + (5.0 if in_time else 0.0)
            add_hit(h['symbol'], h.get('name', ''), '③峰谷CV%.2f' % cv, 'F_T3', 'DEFENSE', 'T3', sc)

    # 4) ④超跌回踩（仅在大盘空头或退潮防守期启用！）
    fn4 = 'oversold_%s.json' % mmdd
    if (is_bear or emo['phase_code'] == 'DEFENSE') and os.path.exists(fn4):
        for h in json.load(open(fn4, encoding='utf-8')).get('items') or []:
            add_hit(h['symbol'], h.get('name', ''), '④空头超跌', 'F_T4', 'DEFENSE', 'T4', 8.0)

    # 5) ⑤首板缩量回踩（进攻轨主力）
    fn5 = 'first_zt_pb_%s.json' % mmdd
    if os.path.exists(fn5):
        for h in json.load(open(fn5, encoding='utf-8')).get('hits') or []:
            add_hit(h['symbol'], h.get('name', ''), '⑤首板回踩', 'F_T5', 'ATTACK', 'T5', 14.0)

    # 6) ⑥深跌破位反包·核心档（进攻轨高赔率王牌）
    fn6 = 'reversal_%s.json' % mmdd
    if os.path.exists(fn6):
        for h in json.load(open(fn6, encoding='utf-8')).get('hits') or []:
            if h.get('tier') == '核心档':
                sym = h.get('symbol') or h.get('sym')
                add_hit(sym, h.get('name', ''), '⑥深跌反包核心', 'F_T6', 'ATTACK', 'T6', 22.0)

    # 7) ⑦平台回踩（仅限今日已涨停右侧确认 CONFIRM 分支！）
    for h in load_confirmed_plat7(mmdd, run_d):
        add_hit(h['symbol'], h.get('name', ''), '⑦平台涨停确认', 'F_T7C', 'ATTACK', 'T6', 18.0)

    # 8) 沪深全主板 1.3 倍良性放量（叠加 3%~18% 活跃换手率过滤，补齐深市 000/002 活跃票）
    fn_vs = 'volume_surge_sh_%s.json' % mmdd
    if os.path.exists(fn_vs):
        for h in json.load(open(fn_vs, encoding='utf-8')).get('hits') or []:
            if h.get('quality_ok', h.get('chg', 0) > 0):
                tn = float(h.get('turn') or (hq.get(h['symbol']) or {}).get('turn') or 0.0)
                if tn > 0 and (tn < 1.5 or tn > 22.0):
                    continue
                sc_vs = 10.0 + (4.0 if 3.0 <= tn <= 18.0 else 0.0)
                add_hit(h['symbol'], h.get('name', ''), '沪1.3x良性放量', 'F_VS', 'ATTACK', 'VS', sc_vs)

    fn_vsz = 'volume_surge_sz_%s.json' % mmdd
    if os.path.exists(fn_vsz):
        for h in json.load(open(fn_vsz, encoding='utf-8')).get('hits') or []:
            if h.get('quality_ok', True):
                tn = float(h.get('turn') or (hq.get(h['symbol']) or {}).get('turn') or 0.0)
                if tn > 0 and not (3.0 <= tn <= 18.0):
                    continue
                add_hit(h['symbol'], h.get('name', ''), '深1.3x良性放量', 'F_VS', 'ATTACK', 'VS', 14.0)
    elif os.path.exists('profile_kline_cache.json') and hq:
        try:
            _kc_loc = json.load(open('profile_kline_cache.json', encoding='utf-8'))
            for _s, _q in hq.items():
                if not _s.startswith('sz00') or 'ST' in (_q.get('name') or '').upper():
                    continue
                _mc, _chg, _tn = _q.get('mktcap_yi'), _q.get('chg') or 0.0, _q.get('turn') or 0.0
                if not (_mc and 30.0 <= _mc <= 80.0 and 0.0 < _chg < 9.75 and 3.0 <= _tn <= 18.0):
                    continue
                _arr = [b for b in (_kc_loc.get(_s) or []) if b['day'][:10] <= run_d]
                if len(_arr) >= 20 and _arr[-1]['day'][:10] == run_d and float(_arr[-2]['volume']) > 0:
                    _vr = float(_arr[-1]['volume']) / float(_arr[-2]['volume'])
                    _c, _o, _h, _l = float(_arr[-1]['close']), float(_arr[-1]['open']), float(_arr[-1]['high']), float(_arr[-1]['low'])
                    _m20 = sum(float(x['close']) for x in _arr[-20:]) / 20.0
                    _wk = ((_c - _l) / (_h - _l) >= 0.55) if _h > _l else True
                    if 1.3 <= _vr <= 3.8 and _c >= _o and _c >= _m20 and _wk:
                        add_hit(_s, _q.get('name', ''), '深1.3x良性放量', 'F_VS', 'ATTACK', 'VS', 14.0)
        except Exception:
            pass

    # 9) ⑧地量放量（仅作辅助共振加分，不单独刷主位）
    fn8 = 'dormant_%s.json' % mmdd
    if os.path.exists(fn8):
        for h in json.load(open(fn8, encoding='utf-8')).get('hits') or []:
            if h['symbol'] in pool:
                add_hit(h['symbol'], h.get('name', ''), '⑧地量倍量(辅)', 'F_T8_AUX', 'ATTACK', 'T8', 5.0)

    # 10) 七窗口高胜率埋伏（★核心档高权重，●备选档次之）
    fn_hw = '高胜率埋伏_%s.json' % mmdd
    if os.path.exists(fn_hw):
        hd = json.load(open(fn_hw, encoding='utf-8'))
        for pi in range(7):
            for h in hd.get('part%d' % pi) or []:
                c = str(h.get('code') or '').zfill(6)
                sym = ('sh' if c.startswith('6') else 'sz') + c
                is_core = (h.get('amb_tier') != 'B')
                lbl = '埋伏T+%d%s' % (pi + 1, '★' if is_core else '●')
                add_hit(sym, h.get('name', ''), lbl, 'F_HW', 'DEFENSE', h.get('task', 'T1'),
                        12.0 if is_core else 5.0)

    # 11) V3.7 近 10 日老票全天候雷达「板后回马枪 / 缩量蹲坑 / 跨日复选」回流注入
    fn_inc = 'incubation_%s.json' % mmdd
    if os.path.exists(fn_inc):
        try:
            inc_d = json.load(open(fn_inc, encoding='utf-8'))
            for r in (inc_d.get('ready_ambush') or [])[:6]:
                stg = r.get('stage', '')
                if stg == 'SECOND_WAVE':
                    lbl = '🔁老票板后%d日回马枪(缩量%.2fx)' % (r.get('days_since_zt', r['age_days']), r['shrink_ratio'])
                    b_sc = 18.0
                elif stg == 'READY_AMBUSH':
                    lbl = '🎯老票%d日蹲坑(缩量%.2fx)' % (r['age_days'], r['shrink_ratio'])
                    b_sc = 16.0
                else:
                    lbl = '⚡老票%d日跨日复选' % r['age_days']
                    b_sc = 11.5
                add_hit(r['symbol'], r.get('name', ''), lbl, 'F_INC', 'DEFENSE', 'T1', b_sc)
        except Exception:
            pass

    # 补齐行业、股性 DNA 与三锚参考买点
    cand_syms = list(pool.keys())
    if cand_syms:
        BSW.ensure_industry(cand_syms)
        sw_map = BSW.load_cache()
        DNA.ensure_fresh(cand_syms, run_d)
        bp_map = BP.compute_for_symbols({s: pool[s]['primary_tk'] for s in cand_syms}, run_d=run_d)
    else:
        bp_map = {}

    qualified = []
    for sym, p in pool.items():
        q = hq.get(sym) or {}
        bp = bp_map.get(sym)
        if not bp:
            continue
        if hq_exact:
            cur = q.get('trade') if q.get('trade') is not None else bp['c0']
            chg = q.get('chg') if q.get('chg') is not None else 0.0
            mc = q.get('mktcap_yi')
        else:
            cur = bp['c0']
            chg = bp.get('day_chg', 0.0)
            q_tr = q.get('trade')
            q_mc = q.get('mktcap_yi')
            mc = round(q_mc * (cur / q_tr), 1) if (q_mc and q_tr and q_tr > 0) else q_mc
        amt = q.get('amount_yi') or 0.0

        # 剔除当日已封死涨停（非⑥/⑦板后承接模型时，已涨停今日买不进、次日溢价不确定，单列在潜力表）
        if chg >= 9.75 and 'F_T6' not in p['families'] and 'F_T7C' not in p['families']:
            continue

        # 市值漏斗：核心锁定 30~80 亿；仅当 >=2 个独立策略族强共振时放宽容忍至 22~120 亿
        n_fam = len([f for f in p['families'] if f != 'F_T8_AUX'])
        in_3080 = (mc is not None and 30.0 <= mc <= 80.0)
        in_wide = (mc is not None and 22.0 <= mc <= 120.0)
        if mc is not None:
            if not in_3080 and not (in_wide and n_fam >= 2):
                continue

        dna_obj = DNA.dna_info(sym) or {}
        touch_130 = dna_obj.get('count') or 0
        zp_info = zt_pred_map.get(sym) or {}
        zt60 = ((zp_info.get('f') or {}).get('zt60')) or (1 if bp.get('zt_avg') else 0)

        # 基因与共振硬门槛：杜绝「单模型 + 无涨停基因」的死鱼冷门票混入浓缩池！
        if zt60 == 0 and touch_130 == 0 and n_fam < 2:
            continue

        # 确定执行轨道：退潮/空头防守期自动关闭追涨进攻轨（除非是⑥深跌反包核心档且仅作分歧观察）
        is_attack = (p['attack_votes'] > p['defense_votes']) or ('F_T6' in p['families']) or ('F_T5' in p['families'])
        if emo['phase_code'] == 'DEFENSE' and is_attack and ('F_T6' not in p['families']):
            # 退潮期将普通追涨票自动转为等回踩5日线/前板均价防守低吸，不追高开
            is_attack = False

        track = 'ATTACK' if is_attack else 'DEFENSE'
        track_label = '⚔️ 早盘竞价进攻轨' if is_attack else '🛡️ 三锚低吸防守轨'

        ind = sw_map.get(sym) or '—'
        hot_rank = (top3_sec.index(ind) + 1) if ind in top3_sec else (4 if ind in top5_sec else 0)

        ap_row = ap_map.get(sym) or {}
        env_w3 = ap_row.get('env_cur_w') or ap_row.get('w3')
        zt_rate_hist = zp_info.get('hist_rate') or ap_row.get('z1')
        prof_name = zp_info.get('profile') or ('活跃股性' if touch_130 >= 2 else '形态共振')

        # 综合实战优先级评分（用于从 20~30 只合格票里优中选优挑出 Top 5~8）
        score = p['bonus']
        score += n_fam * 16.0
        if in_3080:
            score += 18.0
        if hot_rank in (1, 2, 3):
            score += 16.0
        elif hot_rank == 4:
            score += 8.0
        if bp.get('is_resonance'):
            score += 15.0
        score += min(touch_130, 5) * 3.5
        if env_w3 is not None:
            if env_w3 < 46.0:
                continue  # 剔除当前环境明显负期望标的
            score += max(0.0, (env_w3 - 50.0) * 0.6)
        if zt_rate_hist is not None:
            score += min(zt_rate_hist, 15.0) * 0.8

        if track == 'ATTACK':
            auc_rule = '09:25高开 +1.0%~+5.5% 且竞价占昨≥4%(或较昨竞≥3倍)参与；低开<-1.5%或一字放弃'
            intra_rule = '竞价达标看分时均线承接；若平开则等回踩 %s 低吸' % bp['buy_range_str']
        else:
            auc_rule = '09:25不深低开(>-3%%)且不破防守位 %.2f 即有效；高开>+3.0%%不追' % bp['stop_px']
            intra_rule = '盘中挂 %s（%s）等分时下探低吸，不到不追' % (bp['buy_range_str'], bp['anchor_type'])

        is_core_pick = bool(n_fam >= 2 or bp.get('is_resonance') or hot_rank in (1, 2, 3))
        is_squat_pick = ('F_INC' in p['families'] and n_fam == 1)
        tplan = BP.calc_trade_plan(
            bp, entry_px=None, phase_code=emo['phase_code'],
            is_core=is_core_pick, is_squat=is_squat_pick, actionable=True
        )
        bp = dict(bp, single_pos=tplan['single_pos'], pos_tier=tplan['pos_tier'],
                  tp_lo=tplan['tp_lo'], tp_hi=tplan['tp_hi'],
                  tp_range_str=tplan['tp_range_str'], d2_cut_px=tplan['d2_cut_px'],
                  total_pos=emo['pos_guide'].split('（')[0])

        qualified.append({
            'symbol': sym, 'code': sym[2:], 'name': p['name'],
            'mktcap_yi': mc, 'in_3080': in_3080, 'amount_yi': round(amt, 2),
            'close': cur, 'chg': round(chg, 2),
            'industry': ind, 'hot_rank': hot_rank,
            'n_families': n_fam, 'labels': p['labels'],
            'track': track, 'track_label': track_label,
            'single_pos': tplan['single_pos'], 'pos_tier': tplan['pos_tier'],
            'tp_range_str': tplan['tp_range_str'], 'd2_cut_px': tplan['d2_cut_px'],
            'auc_rule': auc_rule, 'intra_rule': intra_rule,
            'exit_rule': '止盈 %s (+4%%~+6%%) / D2破 %.2f (-3%%)截断' % (tplan['tp_range_str'], tplan['d2_cut_px']),
            'env_w3': env_w3, 'zt_rate_hist': zt_rate_hist,
            'profile': prof_name, 'touch_130': touch_130,
            'bp': bp, 'score': round(score, 1),
        })

    qualified.sort(key=lambda r: (-r['score'], -r['n_families'], -r['amount_yi']))

    # 控制进攻轨/防守轨均衡配比 + V3.8 单行业集中度上限（同一申万行业最多入选 2 只，防单一板块退潮集中回撤）
    MAX_PER_IND = 2
    max_n = emo['max_picks']
    max_atk = 1 if emo['phase_code'] == 'DEFENSE' else (2 if emo['phase_code'] == 'SELECTIVE' else 4)
    selected = []
    atk_cnt = 0
    ind_cnt = defaultdict(int)
    for r in qualified:
        if len(selected) >= max_n:
            break
        ind_k = r.get('industry') or ''
        if ind_k not in ('', '—', '未知') and ind_cnt[ind_k] >= MAX_PER_IND:
            continue
        if r['track'] == 'ATTACK':
            if atk_cnt >= max_atk:
                continue
            atk_cnt += 1
        selected.append(r)
        if ind_k not in ('', '—', '未知'):
            ind_cnt[ind_k] += 1

    if len(selected) < max_n:
        sel_syms = {x['symbol'] for x in selected}
        for r in qualified:
            if len(selected) >= max_n:
                break
            ind_k = r.get('industry') or ''
            if ind_k not in ('', '—', '未知') and ind_cnt[ind_k] >= MAX_PER_IND:
                continue
            if r['symbol'] not in sel_syms and r['track'] == 'DEFENSE':
                selected.append(r)
                if ind_k not in ('', '—', '未知'):
                    ind_cnt[ind_k] += 1

    payload = {
        'date': run_d,
        'mmdd': mmdd,
        'raw_signal_count': raw_total,
        'unique_clean_pool': len(pool),
        'qualified_count': len(qualified),
        'selected_count': len(selected),
        'emotion': emo,
        'top3_sectors': top3_sec,
        'picks': selected,
        'base_picks': selected,
        'qualified_pool': qualified[:35],
    }
    json.dump(payload, open('battle_plan_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    open('明日作战卡_%s.html' % mmdd, 'w', encoding='utf-8').write(render_standalone_html(payload))
    print('[battle-plan] 海选 %d 条 -> 净化池 %d 只 -> 达标 %d 只 -> 明日浓缩作战卡 %d 只 (%s)'
          % (raw_total, len(pool), len(qualified), len(selected), emo['phase']), flush=True)


def render_battle_card_fragment(payload):
    """生成可直接嵌入 index.html 第一屏的《明日实战浓缩作战卡》HTML 组件。"""
    emo = payload['emotion']
    picks = payload['picks']
    top3 = '、'.join(payload.get('top3_sectors') or []) or '暂无明显抱团'

    ph_cls = ('bp-def' if emo['phase_code'] == 'DEFENSE'
              else ('bp-sel' if emo['phase_code'] == 'SELECTIVE' else 'bp-atk'))
    ph_icon = '🔴' if emo['phase_code'] == 'DEFENSE' else ('🟡' if emo['phase_code'] == 'SELECTIVE' else '🟢')

    sh_txt = ('上证 %.2f vs MA20 %.2f（%s）' % (emo['sh_close'], emo['sh_ma20'], emo['mkt_state'])
              if (emo.get('sh_close') and emo.get('sh_ma20')) else ('大盘%s' % emo['mkt_state']))
    jj_txt = ('%.1f%%' % emo['jinji']) if emo.get('jinji') is not None else '—'
    zb_txt = ('%.1f%%' % emo['zbr']) if emo.get('zbr') is not None else '—'

    rows_html = []
    for i, r in enumerate(picks, 1):
        bp = r['bp']
        trk_cls = 'trk-atk' if r['track'] == 'ATTACK' else 'trk-def'
        hot_badge = (' <span class="hot-ind">🔥%s</span>' % r['industry']) if r['hot_rank'] in (1, 2, 3) else (' <span class="norm-ind">%s</span>' % r['industry'])
        if r.get('news_themes'):
            hot_badge += ' <span class="news-ind">📺联播:%s</span>' % ('/'.join(r['news_themes'][:2]))
        if r.get('promoted_by_news'):
            hot_badge += ' <span class="prom-ind">★晚间提拔</span>'
        cap_badge = ('<b>%.1f亿</b>' % r['mktcap_yi']) if r['in_3080'] else ('%.1f亿' % (r['mktcap_yi'] or 0))
        res_badge = '<span class="res-anc">★双锚共振</span> ' if bp.get('is_resonance') else ''
        zt_s = ('前板均%.2f' % bp['zt_avg']) if bp.get('zt_avg') else '无近期板'
        w_txt = ('对口T3胜率 <b>%.1f%%</b>' % r['env_w3']) if r.get('env_w3') is not None else ('130日触板 <b>%d次</b>' % r['touch_130'])
        z_txt = (' · 画像涨停率 <b>%.1f%%</b>' % r['zt_rate_hist']) if r.get('zt_rate_hist') else ''
        chg_cls = 'up' if r['chg'] >= 0 else 'down'

        s_pos = r.get('single_pos') or bp.get('single_pos') or ('≤10% 轻仓' if emo['phase_code'] == 'DEFENSE' else '15%~20%')
        if r.get('news_themes') and emo['phase_code'] == 'ATTACK' and '20%~25%' not in s_pos:
            s_pos = '20%~25% 主仓'
        tp_rng = r.get('tp_range_str') or bp.get('tp_range_str') or ('%.2f ~ %.2f' % (round(bp['buy_lo'] * 1.04, 2), round(bp['buy_hi'] * 1.06, 2)))
        cut_d2 = r.get('d2_cut_px') or bp.get('d2_cut_px') or round((bp['buy_lo'] + bp['buy_hi']) / 2.0 * 0.97, 2)
        pos_cls = 'pos-emp-def' if emo['phase_code'] == 'DEFENSE' else ('pos-emp-top' if '20%~25%' in s_pos else 'pos-emp-mid')

        rows_html.append(
            '<tr>'
            '<td class="c-idx">%d</td>'
            '<td class="c-tl"><b>%s</b> <span class="c-code">%s</span><br>%s · %s</td>'
            '<td><span class="%s">%s</span><br><span class="%s">● 单票 %s ●</span></td>'
            '<td class="c-tl"><span class="src-chip">%s</span><br><span class="c-sub">%s%s</span></td>'
            '<td><b>%.2f</b><br><span class="%s">%+.2f%%</span></td>'
            '<td class="c-bp">%s<span class="buy-emp-box">【买】%s</span> <span class="c-sub">(%s)</span><br>'
            '<span class="nochase-pill">🚫不追 &gt; %.2f</span> <span class="c-sub">%s · MA5 %.2f · %s</span></td>'
            '<td class="c-sell">'
            '<div class="tp-line"><span class="tp-emp-box">【止盈】%s</span> <span class="c-sub">(半仓锁利·余仓破均线出/封板留)</span></div>'
            '<div class="sl-line"><span class="sl-emp-box">【截断】D2&lt;%.2f</span> <span class="c-sub">(-3%%)</span> · '
            '<span class="stop-pill">破 %.2f 防守(%s)</span></div></td>'
            '<td class="c-tl"><div class="rule-line"><b>竞价：</b>%s</div>'
            '<div class="rule-line"><b>盘中：</b>%s</div></td>'
            '</tr>'
            % (
                i, r['name'], r['code'], cap_badge, hot_badge,
                trk_cls, r['track_label'], pos_cls, s_pos,
                ' + '.join(r['labels'][:3]), w_txt, z_txt,
                r['close'], chg_cls, r['chg'],
                res_badge, bp['buy_range_str'], bp['buy_pct_str'],
                bp['chase_max'], bp['anchor_type'], bp['ma5_next'], zt_s,
                tp_rng, cut_d2, bp['stop_px'], bp['stop_lbl'],
                r['auc_rule'], r['intra_rule'],
            )
        )

    if not rows_html:
        rows_html.append(
            '<tr><td colspan="8" style="padding:22px;text-align:center;color:#64748b">'
            '今日处于极弱退潮/空头过滤态，四层漏斗未筛出符合正期望标准的标的（空仓休息本身就是高胜率策略的一部分）。</td></tr>'
        )

    reh = payload.get('rehearsal_meta')
    reh_bar = ''
    if reh:
        reh_bar = (
            '<div class="cp-rehearsal">'
            '<span>📺 <b>晚间《新闻联播》盘前预演已融合</b>：覆盖 <b>%s</b>（%d 期联播 · 催化 %d 个主题）｜ '
            '政策×形态双共振 <b>%d 只</b>（其中晚间提拔补位 %d 只）</span>'
            '<a href="%s" target="_blank">查看完整 09:25 三剧本盘前预演沙盘 →</a>'
            '</div>'
            % (reh.get('ep_span', ''), reh.get('n_episodes', 1), reh.get('n_themes', 0),
               reh.get('n_dual_resonance', 0), reh.get('n_promoted', 0),
               reh.get('rehearsal_html', '盘前催化预演_%s.html' % payload.get('mmdd', '')))
        )

    return """<div class="cockpit-box">
  <div class="cp-head %(ph_cls)s">
    <div class="cp-title">%(ph_icon)s 明日实战浓缩作战卡 · %(phase)s（基准日 %(date)s）</div>
    <div class="cp-metrics">
      <span>📊 %(sh_txt)s</span>
      <span>🔥 近5日主线风口：<b>%(top3)s</b></span>
      <span>⚡ 涨停 %(n_zt)d 家 / 最高 %(max_lb)d 板 / 晋级率 %(jj_txt)s / 开板率 %(zb_txt)s</span>
    </div>
    <div class="cp-bar">
      <span class="tot-pos-banner">🎯 <b>参考总仓位红线：%(pos)s</b></span>
      <span><b>执行总纲：</b>%(tr_rule)s</span>
      <span><b>漏斗浓缩：</b>海选 %(raw_n)d 条 → <b>精选 %(sel_n)d 只（同行业限≤2只防集中回撤）</b></span>
    </div>
    %(reh_bar)s
  </div>
  <div class="cp-tbl-wrap">
    <table class="cp-tbl">
      <thead><tr>
        <th>#</th><th>标的 / 市值·风口</th><th>分轨 & ★着重单票仓位</th><th>共振来源 & 历史底牌</th>
        <th>今收</th><th>🎯 着重买点区间 & 不追线</th><th>💰 着重卖点 (S2止盈价 / 止损价)</th><th>次日 09:25 竞价 & 盘中纪律</th>
      </tr></thead>
      <tbody>%(rows)s</tbody>
    </table>
  </div>
  <div class="cp-foot">
    <b>隔日 T+1 标准出场纪律（S2）：</b>买入当日(D1)若封死涨停则留至断板日；未封板标的，次日(D2) 09:25 竞价若低开触及成本 <b>-3.0%%</b> 直接截断止损，平开/高开冲至 <b>+4.0%%~+6.0%%</b> 建议先止盈 <b>1/2 半仓</b>（勿提前死挂全仓限价单卖飞主升板），余下半仓站稳黄色分时均价线继续格局、有效跌破均价线或炸板不回封再清，收盘不强腾出资金。全部为客观规则推演，不构成买卖建议。
  </div>
</div>""" % dict(
        ph_cls=ph_cls, ph_icon=ph_icon, phase=emo['phase'], date=payload['date'],
        sh_txt=sh_txt, top3=top3, n_zt=emo['n_zt'], max_lb=emo['max_lb'],
        jj_txt=jj_txt, zb_txt=zb_txt, pos=emo['pos_guide'], tr_rule=emo['track_rule'],
        raw_n=payload['raw_signal_count'], sel_n=len(picks), reh_bar=reh_bar,
        rows=''.join(rows_html),
    )


BATTLE_CARD_CSS = """
.cockpit-box{background:#fff;border-radius:15px;box-shadow:0 6px 24px rgba(15,23,42,.08);border:1px solid #cbd5e1;overflow:hidden;margin-bottom:20px}
.cp-head{padding:18px 22px;color:#fff}
.cp-head.bp-atk{background:linear-gradient(135deg,#065f46,#047857)}
.cp-head.bp-sel{background:linear-gradient(135deg,#1e3a8a,#1d4ed8)}
.cp-head.bp-def{background:linear-gradient(135deg,#7f1d1d,#991b1b)}
.cp-title{font-size:19px;font-weight:800;margin-bottom:8px}
.cp-metrics{display:flex;flex-wrap:wrap;gap:16px;font-size:12.5px;opacity:.95;margin-bottom:8px}
.cp-bar{display:flex;flex-wrap:wrap;gap:16px;background:rgba(255,255,255,.14);padding:8px 12px;border-radius:8px;font-size:12.5px}
.cp-tbl-wrap{overflow-x:auto}
.cp-tbl{width:100%;border-collapse:collapse;font-size:12.5px}
.cp-tbl th,.cp-tbl td{padding:10px 9px;border-bottom:1px solid #eef2f6;text-align:center;vertical-align:middle}
.cp-tbl th{background:#f8fafc;color:#334155;font-weight:700;font-size:11.5px;white-space:nowrap}
.cp-tbl td.c-tl{text-align:left;min-width:150px}
.cp-tbl td.c-idx{color:#64748b;font-weight:700;width:32px}
.cp-tbl td.c-bp{background:#fffbeb;text-align:left;white-space:nowrap;border-left:3px solid #f59e0b}
.cp-tbl td.c-sell{background:#fff9fa;text-align:left;white-space:nowrap;border-left:3px solid #e11d48}
.tot-pos-banner{background:#fef08a;color:#713f12;padding:3px 10px;border-radius:6px;font-weight:800;box-shadow:0 1px 4px rgba(0,0,0,.12)}
.pos-emp-top{display:inline-block;margin-top:4px;background:linear-gradient(135deg,#dc2626,#991b1b);color:#fff;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11px;box-shadow:0 2px 5px rgba(220,38,38,.22)}
.pos-emp-mid{display:inline-block;margin-top:4px;background:#1e3a8a;color:#fff;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11px}
.pos-emp-def{display:inline-block;margin-top:4px;background:#78350f;color:#fef3c7;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11px}
.buy-emp-box{display:inline-block;background:#fef2f2;color:#b91c1c;border:1.5px solid #ef4444;padding:1px 7px;border-radius:5px;font-weight:900;font-size:12.5px}
.nochase-pill{display:inline-block;margin-top:3px;background:#fee2e2;color:#991b1b;padding:1px 6px;border-radius:4px;font-weight:700;font-size:10.5px}
.tp-line{margin-bottom:4px}
.tp-emp-box{display:inline-block;background:#fff1f2;color:#be123c;border:1px solid #fda4af;padding:1px 7px;border-radius:5px;font-weight:900;font-size:12px}
.sl-emp-box{display:inline-block;background:#ecfdf5;color:#047857;border:1px solid #6ee7b7;padding:1px 6px;border-radius:5px;font-weight:800;font-size:11px}
.stop-pill{display:inline-block;background:#f1f5f9;color:#334155;padding:1px 5px;border-radius:4px;font-weight:700;font-size:10.5px}
.c-code{font-family:monospace;color:#64748b;font-size:12px}
.c-sub{color:#64748b;font-size:11px}
.hot-ind{background:#fee2e2;color:#b91c1c;padding:1px 6px;border-radius:4px;font-size:11px;font-weight:700}
.norm-ind{background:#f1f5f9;color:#475569;padding:1px 6px;border-radius:4px;font-size:11px}
.news-ind{background:#fef3c7;color:#92400e;border:1px solid #fde68a;padding:1px 6px;border-radius:4px;font-size:11px;font-weight:700}
.prom-ind{background:#ede9fe;color:#6d28d9;padding:1px 5px;border-radius:4px;font-size:10.5px;font-weight:700}
.cp-rehearsal{margin-top:8px;background:rgba(254,243,199,.96);color:#78350f;padding:8px 12px;border-radius:8px;font-size:12.5px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px}
.cp-rehearsal a{color:#9a3412;font-weight:800;text-decoration:none;background:#ffedd5;padding:3px 10px;border-radius:6px;border:1px solid #fdba74}
.trk-atk{display:inline-block;background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;padding:3px 8px;border-radius:6px;font-weight:700;font-size:11.5px;white-space:nowrap}
.trk-def{display:inline-block;background:#eff6ff;color:#1d4ed8;border:1px solid #bfdbfe;padding:3px 8px;border-radius:6px;font-weight:700;font-size:11.5px;white-space:nowrap}
.res-anc{background:#dc2626;color:#fff;padding:1px 5px;border-radius:4px;font-size:10.5px;font-weight:700}
.rule-line{font-size:11.5px;line-height:1.5;color:#334155}
.up{color:#c0392b;font-weight:700}.down{color:#15803d;font-weight:700}
.cp-foot{background:#f8fafc;padding:11px 18px;font-size:12px;color:#475569;line-height:1.65;border-top:1px solid #e2e8f0}
"""


def render_standalone_html(payload):
    frag = render_battle_card_fragment(payload)
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>明日实战浓缩作战卡 · %(date)s</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f3f6fb;color:#1e293b;padding:20px}
.wrap{max-width:1320px;margin:0 auto}
%(css)s
</style></head><body><div class="wrap">
%(frag)s
</div></body></html>""" % {'date': payload['date'], 'css': BATTLE_CARD_CSS, 'frag': frag}


if __name__ == '__main__':
    main()
