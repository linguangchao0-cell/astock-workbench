# -*- coding: utf-8 -*-
"""近 6 日选票动态蓄势孵化与「缩量蹲坑」起爆前夕跟踪器（incubation_tracker.py · V3.3 核心闭环）。

解决核心实战痛点：
  技术形态选出的股票往往在入选后经历 2~5 个交易日缩量洗盘才真正启动拉板。
  本模块自动回溯过去 1~6 个交易日（D-6 ~ D-1）入选的核心标的，每日执行「三踢清池 + 两类起爆前夕识别」：
    1) 三踢清池（防死扛破位票、防追高已透支票）：
       - 踢破位：入选后任一日收盘跌破三锚防守位 stop_px（前板最低或 MA20），或出现放量大阴线(跌>5.5%且量>入选日1.25倍)；
       - 踢已兑现/透支：入选后盘中已触及过涨停板（鱼身已兑现），或距首次入选收盘累计涨幅 > +8.0%；
       - 踢超时/非主板核心：超过 6 个交易日自动出池，限定沪深主板非 ST。
    2) 留存活票分三档识别：
       - 【🎯 缩量蹲坑·潜伏就绪】(READY_AMBUSH)：孵化 1~6 日，累计涨跌在 -4.8%~+4.2%，现价贴近三锚买点区间(偏离≤2.2%)，
         当日成交量萎缩至入选日(或近5日峰值量) ≤0.68 倍，且K线收探底回升/小阳企稳(或MACD绿柱缩短) —— 自动直送首页作战卡！
       - 【⚡ 跨日复选·蓄势转强】(CROSS_RESONANCE)：6 日内被选股系统跨日 ≥2 次选中，缩量不破位且今日温和收阳(<+6.0%)；
       - 【👀 留存洗盘·待竞价点火】(HOLD_WATCH)：结构完好留池观察，自动送入次日 09:25 preopen_auction.py 监控早盘抢筹点火！

输出：
  - incubation_MMDD.json        供 battle_plan_daily.py（尾盘/收盘潜伏入卡）与 preopen_auction.py（09:25 跨日点火标★★着重号）读取
  - 蓄势孵化跟踪_MMDD.html      可视化孵化漏斗与蹲坑潜伏看板

客观历史形态跟踪统计，不构成任何买卖建议。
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
        kl = P.get_kline('sh000001', 90)
        if kl:
            days = sorted({x['day'][:10] for x in kl if x['day'][:10] <= run_d})
            if run_d not in days:
                days.append(run_d)
            return days
    except Exception:
        pass
    # 离线缓存回退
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


def collect_past_6d_seeds(window_days, run_d):
    """收集过去 1~6 个交易日（不含今日 run_d）入选过的核心种子股。"""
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
                _add(r.get('symbol') or r.get('code'), r.get('name', ''), d_str, '★曾入作战卡', 'T5', 3)
        except Exception:
            pass

    # 2) 历史《全选票 30-80 亿》与《多源交叉重合(>=2)》
    for d_str, _mm, fp in DU.list_dated_jsons('all_picks_3080', min_date=min_d, before_date=run_d, directory=HERE):
        if d_str not in win_set:
            continue
        try:
            for r in (json.load(open(fp, encoding='utf-8')).get('rows') or [])[:30]:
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

    # 3) 核心单模型精选（⑤首板回踩、⑥深跌反包核心档、①绿柱3-6天稳步、③峰谷CV<=0.62、沪良性放量）
    SINGLE_SPECS = [
        ('first_zt_pb', '⑤首板回踩', 'T5'),
        ('reversal', '⑥深跌反包', 'T6'),
        ('greentrend', '①绿柱稳步', 'T1'),
        ('wave_descent', '③峰谷规律', 'T3'),
        ('volume_surge_sh', '沪1.3x良性放量', 'VS'),
    ]
    for pref, lbl, tk in SINGLE_SPECS:
        for d_str, _mm, fp in DU.list_dated_jsons(pref, min_date=min_d, before_date=run_d, directory=HERE):
            if d_str not in win_set:
                continue
            try:
                hits = json.load(open(fp, encoding='utf-8')).get('hits') or []
                for h in hits[:25]:
                    if pref == 'reversal' and h.get('tier') and h.get('tier') != '核心档':
                        continue
                    if pref == 'greentrend' and not (h.get('steady') or 3 <= (h.get('days') or 0) <= 6):
                        continue
                    if pref == 'wave_descent' and (h.get('cv_down') or 1.0) > 0.62:
                        continue
                    if pref == 'volume_surge_sh' and not h.get('quality_ok', (h.get('chg') or 0) > 0):
                        continue
                    _add(h.get('symbol') or h.get('sym') or h.get('code'), h.get('name', ''), d_str, lbl, tk, 1)
            except Exception:
                pass

    # 同时检查今日是否再次被主模型复选（用于识别跨日复选共振）
    mm_today = DU.mmdd_of(run_d)
    for pref, lbl, _tk in SINGLE_SPECS + [('near_zero', '⑩贴零轴', 'T10'), ('longgreen', '②零轴转红', 'T2')]:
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

    cal = get_trading_calendar(run_d)
    prior_days = [d for d in cal if d < run_d][-6:]
    seeds = collect_past_6d_seeds(prior_days, run_d)

    hq_files = sorted(glob.glob('hq_cache_*.json'))
    hq = json.load(open(hq_files[-1], encoding='utf-8')) if hq_files else {}
    sw_map = BSW.load_cache()

    sym_list = list(seeds.keys())
    kl_map = BP.get_kline_map(sym_list, target_d=run_d) if sym_list else {}

    active_pool = []
    ready_ambush = []
    kicked_stats = {'broken': 0, 'graduated_zt': 0, 'overextended': 0, 'cap_out': 0}

    for s, seed in seeds.items():
        q = hq.get(s) or {}
        mc = q.get('mktcap_yi')
        in_3080 = (mc is not None and 30.0 <= mc <= 80.0)
        # 市值约束：锁定 25~110 亿弹性带（优先 30~80 亿）
        if mc is not None and not (25.0 <= mc <= 110.0):
            kicked_stats['cap_out'] += 1
            continue

        kl_raw = kl_map.get(s) or []
        kl = [b for b in kl_raw if b['day'][:10] <= run_d]
        if len(kl) < 22:
            continue

        days_kl = [b['day'][:10] for b in kl]
        if seed['first_date'] not in days_kl:
            continue
        idx0 = days_kl.index(seed['first_date'])
        age_days = (len(kl) - 1) - idx0
        if age_days < 1 or age_days > 6:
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
        day_chg = (cur_c / prev_c - 1.0) * 100.0 if prev_c > 0 else 0.0
        cum_ret = (cur_c / c0 - 1.0) * 100.0 if c0 > 0 else 0.0

        # --- 三踢清池检验 ---
        # 1) 观察期内是否已触板兑现
        ever_zt = False
        broken_post = False
        for k in range(idx0 + 1, len(kl)):
            pc = float(kl[k - 1]['close'])
            hc = float(kl[k]['high'])
            cc = float(kl[k]['close'])
            vc = float(kl[k]['volume'])
            if hc >= limit_px_10(pc) - 1e-6:
                ever_zt = True
                break
            # 放量大阴破位检验
            if pc > 0 and ((cc / pc - 1.0) * 100.0 < -5.5) and (vc > v0 * 1.25):
                broken_post = True
                break
        if ever_zt:
            kicked_stats['graduated_zt'] += 1
            continue
        if broken_post or cur_c < bp['stop_px']:
            kicked_stats['broken'] += 1
            continue
        if cum_ret > 8.0 or cum_ret < -7.5:
            kicked_stats['overextended'] += 1
            continue

        # --- 量价蓄势与蹲坑起爆前夕指标计算 ---
        peak_v = max([float(b['volume']) for b in kl[max(0, len(kl) - 6):]] + [v0])
        shrink_vs_entry = round(cur_v / v0, 2) if v0 > 0 else 1.0
        shrink_vs_peak = round(cur_v / peak_v, 2) if peak_v > 0 else 1.0
        best_shrink = min(shrink_vs_entry, shrink_vs_peak)

        # 距离三锚参考买点区间的贴近度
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

        if is_squat_ready:
            stage = 'READY_AMBUSH'
            stage_label = '🎯 缩量蹲坑·潜伏就绪'
        elif is_cross_strong:
            stage = 'CROSS_RESONANCE'
            stage_label = '⚡ 跨日复选·蓄势转强'
        else:
            stage = 'HOLD_WATCH'
            stage_label = '👀 留存洗盘·待竞价点火'

        # 孵化评分
        inc_score = (
            (30.0 if stage == 'READY_AMBUSH' else (20.0 if stage == 'CROSS_RESONANCE' else 8.0))
            + (12.0 if in_3080 else 0.0)
            + (12.0 if bp.get('is_resonance') else 0.0)
            + min(n_pick_days, 4) * 5.0
            + max(0.0, (0.85 - best_shrink) * 20.0)
            + max(0.0, (2.5 - anchor_dist_pct) * 4.0)
        )

        item = {
            'symbol': s, 'code': seed['code'], 'name': seed['name'] or q.get('name') or seed['code'],
            'industry': sw_map.get(s, '—'),
            'mktcap_yi': mc, 'in_3080': in_3080,
            'amount_yi': q.get('amount_yi') or 0.0,
            'first_date': seed['first_date'],
            'age_days': age_days,
            'n_pick_days': n_pick_days,
            'seed_tags': seed['tags'][:4],
            'entry_close': round(c0, 2),
            'close': round(cur_c, 2),
            'chg': round(day_chg, 2),
            'cum_ret': round(cum_ret, 2),
            'shrink_ratio': round(best_shrink, 2),
            'anchor_dist_pct': anchor_dist_pct,
            'macd_turn_up': macd_turn_up,
            'stage': stage,
            'stage_label': stage_label,
            'bp': bp,
            'score': round(inc_score, 1),
        }
        active_pool.append(item)
        if stage in ('READY_AMBUSH', 'CROSS_RESONANCE'):
            ready_ambush.append(item)

    active_pool.sort(key=lambda x: (-x['score'], 0 if x['in_3080'] else 1, x['anchor_dist_pct']))
    ready_ambush.sort(key=lambda x: (-x['score'], 0 if x['in_3080'] else 1, x['anchor_dist_pct']))

    payload = {
        'date': run_d,
        'mmdd': mmdd,
        'window_days': prior_days,
        'total_seeds': len(seeds),
        'kicked_stats': kicked_stats,
        'n_active': len(active_pool),
        'n_ready': len(ready_ambush),
        'ready_ambush': ready_ambush[:12],
        'active_pool': active_pool[:30],
    }
    json.dump(payload, open('incubation_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    open('蓄势孵化跟踪_%s.html' % mmdd, 'w', encoding='utf-8').write(render_html(payload))
    print('[incubation] 近6日种子 %d 只 -> 三踢淘汰(破位%d/已板%d/超幅%d) -> 留存活票 %d 只(🎯潜伏就绪 %d 只)'
          % (len(seeds), kicked_stats['broken'], kicked_stats['graduated_zt'],
             kicked_stats['overextended'], len(active_pool), len(ready_ambush)), flush=True)


def render_html(payload):
    ks = payload['kicked_stats']
    win_span = ('%s ~ %s' % (payload['window_days'][0][5:], payload['window_days'][-1][5:])
                if payload['window_days'] else '近6日')

    def _rows(lst):
        out = []
        for idx, r in enumerate(lst, 1):
            bp = r['bp']
            st_cls = ('st-ready' if r['stage'] == 'READY_AMBUSH'
                      else ('st-cross' if r['stage'] == 'CROSS_RESONANCE' else 'st-watch'))
            cap_b = ('<b>%.1f亿</b> <span class="cap-b">30-80亿</span>' % r['mktcap_yi']
                     if r['in_3080'] else ('%.1f亿' % (r['mktcap_yi'] or 0)))
            res_b = '<span class="res-b">★双锚共振</span> ' if bp.get('is_resonance') else ''
            zt_s = ('前板均%.2f' % bp['zt_avg']) if bp.get('zt_avg') else '无近期板'
            is_rdy = (r['stage'] in ('READY_AMBUSH', 'CROSS_RESONANCE'))
            tplan = BP.calc_trade_plan(bp, entry_px=None, is_core=bp.get('is_resonance'), is_squat=True, actionable=is_rdy)
            pos_txt = ('● %s ●' % tplan['single_pos']) if is_rdy else '待09:25点火上仓'
            pos_cls = 'pos-rdy' if is_rdy else 'pos-wait'
            out.append(
                '<tr>'
                '<td>%d</td>'
                '<td><span class="%s">%s</span><br><span class="%s">%s</span></td>'
                '<td class="tl"><b>%s</b> <span class="mono">%s</span><br><span class="sub">%s · %s</span></td>'
                '<td><b>第 %d 天</b><br><span class="sub">首入 %s · 命中%d次</span></td>'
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
                    r['age_days'], r['first_date'][5:], r['n_pick_days'],
                    ' + '.join(r['seed_tags']),
                    r['close'], 'up' if r['chg'] >= 0 else 'down', r['chg'], r['cum_ret'],
                    r['shrink_ratio'], '地量衰竭' if r['shrink_ratio'] <= 0.65 else '温和换手',
                    res_b, bp['buy_range_str'], r['anchor_dist_pct'], bp['chase_max'],
                    tplan['tp_range_str'], bp['ma5_next'], zt_s,
                    tplan['d2_cut_px'], bp['stop_px'], bp['stop_lbl'],
                )
            )
        return ''.join(out)

    ready_trs = _rows(payload['ready_ambush']) or (
        '<tr><td colspan="8" style="padding:20px;color:#64748b">今日暂无同时满足「缩量≤0.68倍 + 贴近三锚买点≤2.2%」的极值蹲坑标的，重点关注下方留存池次日 09:25 竞价点火。</td></tr>'
    )
    watch_only = [x for x in payload['active_pool'] if x['stage'] == 'HOLD_WATCH']
    watch_trs = _rows(watch_only) or (
        '<tr><td colspan="8" style="padding:18px;color:#64748b">当前留存活票已全部列于上方就绪池。</td></tr>'
    )

    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>近6日选票蓄势孵化与缩量蹲坑跟踪 · %(date)s</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f3f6fb;color:#1e293b;padding:20px;line-height:1.55}
.wrap{max-width:1320px;margin:0 auto}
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
td.tl{text-align:left}.bp-td{background:#fffbeb;white-space:nowrap;border-left:3px solid #f59e0b}
.pos-rdy{display:inline-block;margin-top:4px;background:#0f766e;color:#fff;padding:2px 7px;border-radius:5px;font-weight:800;font-size:11px}
.pos-wait{display:inline-block;margin-top:4px;background:#e2e8f0;color:#475569;padding:1px 6px;border-radius:5px;font-weight:600;font-size:10.5px}
.buy-b{display:inline-block;background:#fef2f2;color:#b91c1c;border:1.5px solid #ef4444;padding:1px 6px;border-radius:4px;font-weight:900;font-size:12px}
.tp-b{display:inline-block;background:#fff1f2;color:#be123c;border:1px solid #fda4af;padding:1px 6px;border-radius:4px;font-weight:800;font-size:11.5px}
.sl-b{display:inline-block;background:#ecfdf5;color:#047857;border:1px solid #6ee7b7;padding:1px 6px;border-radius:4px;font-weight:800;font-size:11px}
.mono{font-family:monospace;color:#64748b}.sub{color:#64748b;font-size:11px}
.st-ready{display:inline-block;background:#dcfce7;color:#166534;border:1px solid #86efac;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.st-cross{display:inline-block;background:#fef3c7;color:#92400e;border:1px solid #fde68a;padding:2px 8px;border-radius:6px;font-weight:700;font-size:11.5px}
.st-watch{display:inline-block;background:#f1f5f9;color:#475569;padding:2px 8px;border-radius:6px;font-size:11.5px}
.cap-b{background:#dbeafe;color:#1d4ed8;padding:1px 5px;border-radius:4px;font-size:10.5px;font-weight:700}
.res-b{background:#dc2626;color:#fff;padding:1px 5px;border-radius:4px;font-size:10.5px;font-weight:700}
.up{color:#c0392b;font-weight:700}.down{color:#15803d;font-weight:700}
footer{text-align:center;color:#94a3b8;font-size:12px;margin-top:14px}
@media(max-width:760px){body{padding:10px}.kpis{grid-template-columns:repeat(2,1fr)}}
</style></head><body><div class="wrap">
<header>
  <h1>⏳ 近 6 日选票动态蓄势孵化 &「缩量蹲坑」潜伏池 · %(date)s</h1>
  <p>回溯窗口：%(span)s ｜ 自动执行「三踢清池」（踢破防守位 %(brk)d 只 · 踢已涨停兑现 %(zt)d 只 · 踢超幅透支 %(ov)d 只）｜ 直连首页作战卡与次日 09:25 竞价抢筹着重榜</p>
</header>
<div class="kpis">
  <div class="kpi"><div class="v">%(seeds)d 只</div><div class="l">近6日核心种子股</div></div>
  <div class="kpi"><div class="v" style="color:#16a34a">%(ready)d 只</div><div class="l">🎯缩量蹲坑·潜伏就绪</div></div>
  <div class="kpi"><div class="v" style="color:#2563eb">%(act)d 只</div><div class="l">留存活票(明日09:25监控)</div></div>
  <div class="kpi"><div class="v" style="color:#dc2626">%(zt)d 只</div><div class="l">近6日池内已涨停毕业</div></div>
</div>
<div class="card">
  <h2>一、🎯 左侧尾盘潜伏池：洗盘 1~6 日「缩量蹲坑守双锚」&「跨日复选转强」（前排自动并入首页作战卡）</h2>
  <div class="meta">触发标准：入选后未破前板最低/MA20 防守位、成交量萎缩至 ≤0.68 倍抛压衰竭、且现价回踩贴近「动态5日线×前板均价」≤2.2%%（或跨日二次复选收阳）。适合 14:35~14:50 尾盘或次日早盘分时回踩低吸拿先手。</div>
  <div class="table-scroll"><table><thead><tr>
    <th>#</th><th>蓄势状态 & ★参考仓位</th><th>标的 / 市值·行业</th><th>孵化天数</th><th>历史入选基因</th>
    <th>现价 / 较首入</th><th>缩量比</th><th>🎯 着重买卖点 (买区 / S2止盈价 / 止损防守线)</th>
  </tr></thead><tbody>%(ready_trs)s</tbody></table></div>
</div>
<div class="card">
  <h2>二、👀 右侧点火待命池：结构完好留存活票（次日 09:25 竞价若抢筹自动标 ★★孵化点火着重号）</h2>
  <div class="meta">以下标的尚未缩到极致地量或距买点略远，不必提前死扛占仓；系统已将其自动注入明日 09:25 全主板竞价监控名单，一旦早盘放量抢筹将自动置顶标红。</div>
  <div class="table-scroll"><table><thead><tr>
    <th>#</th><th>蓄势状态 & ★参考仓位</th><th>标的 / 市值·行业</th><th>孵化天数</th><th>历史入选基因</th>
    <th>现价 / 较首入</th><th>缩量比</th><th>🎯 着重买卖点 (买区 / S2止盈价 / 止损防守线)</th>
  </tr></thead><tbody>%(watch_trs)s</tbody></table></div>
</div>
<footer>客观历史选票跨日跟踪统计 · 不构成任何买卖建议</footer>
</div></body></html>""" % dict(
        date=payload['date'], span=win_span, brk=ks['broken'], zt=ks['graduated_zt'], ov=ks['overextended'],
        seeds=payload['total_seeds'], ready=payload['n_ready'], act=payload['n_active'],
        ready_trs=ready_trs, watch_trs=watch_trs,
    )


if __name__ == '__main__':
    main()
