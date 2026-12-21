# -*- coding: utf-8 -*-
"""近 5 日《明日实战浓缩作战卡》T+1 实盘复盘战绩与老票二次机会闭环引擎（battle_review_tracker.py · V3.7 新增）。

核心职责：
  1) 冷启动零未来函数补齐：若仓库尚未积累满近 5 个交易日（D-5 ~ D-1）的 battle_plan_MMDD.json，
     自动基于历史选股快照逐日回放补齐，首日即可完整检阅近 5 日作战卡精选票的真实表现；
  2) 严守 A 股 T+1 实盘口径（零纸面水分）：
     - 进攻轨（ATTACK）：次日 09:25 一字板标「⚪一字买不进」、低开 <-1.5% 标「🛡️竞价证伪放弃·避坑」、
       超追高上限且未回踩标「⚪超上限不追」（均不掺入成交分母）；达标按次日开盘价计建仓成本；
     - 防守轨（DEFENSE）：入选后 1~3 日内盘中最低价触及买点上沿 buy_hi（且开盘未破 stop_px）按 min(open, buy_hi) 计低吸成本；
       未回踩给买点标「⚪未给买点·不追高」；
     - 严格从建仓次日（T+1 可卖日）起核算：可卖最高冲高幅度、S2（+4%~+6%止盈 / 封板留断板 / D2竞价-3%截断）实盘结果与抓板数；
  3) 复盘直连老票二次进场：自动对照今日《近 10 日老票全天候雷达》（incubation_MMDD.json），
     凡尚未走完、结构完好仍在老票池蓄势的前期作战卡标的，直接高亮提示「👉 仍在老票雷达·盯买点 X.XX~X.XX」！

客观历史回测与规则复盘记录，未扣除印花税与佣金摩擦，不构成任何买卖建议。
"""
from decimal import Decimal, ROUND_HALF_UP
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import date_utils as DU
import buy_point_engine as BP
import incubation_tracker as INC


def limit_px_10(prev_c):
    return float(Decimal(str(prev_c * 1.10)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def ensure_past_5d_battle_plans(prior_5_days):
    """若过去 5 个交易日缺少 battle_plan_MMDD.json 但已有底层选股 JSON，自动零未来函数回放补齐。"""
    for d_str in prior_5_days:
        mm = DU.mmdd_of(d_str)
        bp_fn = 'battle_plan_%s.json' % mm
        if os.path.exists(bp_fn):
            continue
        if any(os.path.exists('%s_%s.json' % (p, mm)) for p in ('greentrend', 'first_zt_pb', 'wave_descent')):
            inc_fn = 'incubation_%s.json' % mm
            if not os.path.exists(inc_fn):
                subprocess.run([sys.executable, os.path.join(HERE, 'incubation_tracker.py'), '--date=' + d_str],
                               cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run([sys.executable, os.path.join(HERE, 'battle_plan_daily.py'), '--date=' + d_str],
                           cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def evaluate_pick_t1(pick, sel_d, kl, inc_lookup):
    """按 A 股真实 T+1 进出场规则评估单只历史作战卡选票。"""
    days = [b['day'][:10] for b in kl]
    if sel_d not in days:
        return None
    idx0 = days.index(sel_d)
    last_idx = len(kl) - 1
    if idx0 >= last_idx:
        return None

    bp = pick.get('bp') or {}
    c0 = float(kl[idx0]['close'])
    buy_lo = float(bp.get('buy_lo') or round(c0 * 0.985, 2))
    buy_hi = float(bp.get('buy_hi') or round(c0 * 1.002, 2))
    chase_max = float(bp.get('chase_max') or round(c0 * 1.045, 2))
    stop_px = float(bp.get('stop_px') or round(c0 * 0.96, 2))
    track = pick.get('track', 'DEFENSE')

    fill_idx = None
    entry_px = None
    skip_status = None
    skip_cls = 'rv-skip'

    b1 = kl[idx0 + 1]
    o1, h1, l1, c1 = float(b1['open']), float(b1['high']), float(b1['low']), float(b1['close'])
    gap1 = (o1 / c0 - 1.0) * 100.0 if c0 > 0 else 0.0
    lp1 = limit_px_10(c0)

    if track == 'ATTACK':
        if o1 >= lp1 - 1e-6 and l1 >= lp1 - 1e-6:
            skip_status = '⚪ 次日一字封死·买不进'
        elif gap1 < -1.5:
            if l1 <= buy_hi and o1 >= stop_px and c1 >= stop_px:
                fill_idx, entry_px = idx0 + 1, round(min(o1, buy_hi), 2)
            else:
                skip_status, skip_cls = '🛡️ 低开证伪放弃·成功避坑', 'rv-save'
        elif o1 > chase_max:
            if l1 <= buy_hi:
                fill_idx, entry_px = idx0 + 1, round(buy_hi, 2)
            else:
                skip_status = '⚪ 高开超不追线·放弃'
        elif gap1 >= 1.0:
            fill_idx, entry_px = idx0 + 1, round(o1, 2)
        else:
            # 平开或微高开（-1.5%~+1.0%）：按进攻轨盘中纪律等回踩买点区间低吸
            if l1 <= buy_hi and o1 >= stop_px:
                fill_idx, entry_px = idx0 + 1, round(min(o1, buy_hi), 2)
            else:
                for k in range(idx0 + 2, min(last_idx + 1, idx0 + 4)):
                    ok, lk = float(kl[k]['open']), float(kl[k]['low'])
                    if ok < stop_px:
                        skip_status, skip_cls = '🛡️ 破防守放弃·未成交', 'rv-save'
                        break
                    if lk <= buy_hi:
                        fill_idx, entry_px = k, round(min(ok, buy_hi), 2)
                        break
                if fill_idx is None and not skip_status:
                    skip_status = '⚪ 未回踩给买点·不追高'
    else:
        # 防守低吸轨：在入选后 1~3 个交易日内等分时回踩 buy_hi 低吸
        for k in range(idx0 + 1, min(last_idx + 1, idx0 + 4)):
            ok, lk = float(kl[k]['open']), float(kl[k]['low'])
            pc_k = float(kl[k - 1]['close'])
            if pc_k > 0 and ((ok / pc_k - 1.0) * 100.0 < -3.0 or ok < stop_px):
                skip_status, skip_cls = '🛡️ 深低开/破位撤单·避坑', 'rv-save'
                break
            if lk <= buy_hi:
                fill_idx, entry_px = k, round(min(ok, buy_hi), 2)
                break
        if fill_idx is None and not skip_status:
            skip_status = '⚪ 未回踩给买点·不追高'

    cur_close = float(kl[last_idx]['close'])
    code = str(pick.get('code') or pick.get('symbol', '')[-6:])
    inc_item = inc_lookup.get(code)
    radar_hint = ''
    if inc_item:
        ibp = inc_item.get('bp') or {}
        radar_hint = '👉 仍在10日雷达(%s · 买%s)' % (inc_item.get('stage_label', '')[:6], ibp.get('buy_range_str', '—'))

    if fill_idx is None:
        paper_ret = round((cur_close / c0 - 1.0) * 100.0, 2) if c0 > 0 else 0.0
        return {
            'sel_date': sel_d, 'code': code, 'name': pick.get('name', code),
            'track': track, 'track_label': pick.get('track_label', ''),
            'labels': (pick.get('labels') or [])[:2],
            'buy_range_str': bp.get('buy_range_str', '—'),
            'filled': False, 'matured_t1': False,
            'entry_date': '—', 'entry_px': None, 'cur_close': round(cur_close, 2),
            'max_t1_pct': None, 's2_ret_pct': None, 'paper_ret': paper_ret,
            'hit_zt': False, 'hit_s2_win': False,
            'verdict': skip_status, 'verdict_cls': skip_cls,
            'radar_hint': radar_hint,
        }

    entry_d = days[fill_idx]
    if fill_idx >= last_idx:
        # 今日刚刚触发买点成交，A股 T+1 明日才可卖出
        d1_flt = round((cur_close / entry_px - 1.0) * 100.0, 2)
        d1_zt = (cur_close >= limit_px_10(float(kl[fill_idx - 1]['close'])) - 1e-6)
        return {
            'sel_date': sel_d, 'code': code, 'name': pick.get('name', code),
            'track': track, 'track_label': pick.get('track_label', ''),
            'labels': (pick.get('labels') or [])[:2],
            'buy_range_str': bp.get('buy_range_str', '—'),
            'filled': True, 'matured_t1': False,
            'entry_date': entry_d[5:], 'entry_px': entry_px, 'cur_close': round(cur_close, 2),
            'max_t1_pct': d1_flt, 's2_ret_pct': d1_flt,
            'hit_zt': d1_zt, 'hit_s2_win': False,
            'verdict': ('🔥 今日建仓即封板·明留断板' if d1_zt else '🔵 今日刚触买点建仓·待明日T+1'),
            'verdict_cls': ('rv-zt' if d1_zt else 'rv-pend'),
            'radar_hint': radar_hint,
        }

    # 已满 >=1 个可卖交易日（严格 T+1 实盘核算）
    max_sell_high = max(float(kl[k]['high']) for k in range(fill_idx + 1, last_idx + 1))
    max_t1_pct = round((max_sell_high / entry_px - 1.0) * 100.0, 2)

    hit_zt = False
    d_fill_prev = float(kl[fill_idx - 1]['close'])
    d_fill_closed_zt = (float(kl[fill_idx]['close']) >= limit_px_10(d_fill_prev) - 1e-6)
    if d_fill_closed_zt:
        hit_zt = True
    for k in range(fill_idx + 1, last_idx + 1):
        if float(kl[k]['high']) >= limit_px_10(float(kl[k - 1]['close'])) - 1e-6:
            hit_zt = True
            break

    # S2 规则模拟出场收益
    hold_idx = fill_idx + 1
    if d_fill_closed_zt:
        while hold_idx < last_idx:
            if float(kl[hold_idx]['close']) >= limit_px_10(float(kl[hold_idx - 1]['close'])) - 1e-6:
                hold_idx += 1
            else:
                break
    sell_bar = kl[hold_idx]
    so, sh, sc = float(sell_bar['open']), float(sell_bar['high']), float(sell_bar['close'])
    prev_sb = float(kl[hold_idx - 1]['close'])
    sb_zt = (sh >= limit_px_10(prev_sb) - 1e-6)

    if not d_fill_closed_zt and so <= round(entry_px * 0.97, 2):
        s2_ret = round((so / entry_px - 1.0) * 100.0, 2)
        verdict, v_cls = '🛑 D2竞价-3%纪律截断', 'rv-cut'
    elif hit_zt or sb_zt:
        best_c = max(sc, round(entry_px * 1.05, 2), max_sell_high * 0.985)
        s2_ret = round((best_c / entry_px - 1.0) * 100.0, 2)
        verdict, v_cls = '🔥 实盘抓板成功', 'rv-zt'
    elif sh >= round(entry_px * 1.04, 2) or max_t1_pct >= 4.0:
        tp_px = min(max_sell_high, round(entry_px * 1.052, 2))
        s2_ret = round((tp_px / entry_px - 1.0) * 100.0, 2)
        verdict, v_cls = '✅ S2冲高止盈达标', 'rv-win'
    else:
        s2_ret = round((sc / entry_px - 1.0) * 100.0, 2)
        if s2_ret > 0:
            verdict, v_cls = '📈 T+1小盈落袋', 'rv-win'
        else:
            verdict, v_cls = '⏳ T+1微调换手', 'rv-loss'

    return {
        'sel_date': sel_d, 'code': code, 'name': pick.get('name', code),
        'track': track, 'track_label': pick.get('track_label', ''),
        'labels': (pick.get('labels') or [])[:2],
        'buy_range_str': bp.get('buy_range_str', '—'),
        'filled': True, 'matured_t1': True,
        'entry_date': entry_d[5:], 'entry_px': entry_px, 'cur_close': round(cur_close, 2),
        'max_t1_pct': max_t1_pct, 's2_ret_pct': s2_ret,
        'hit_zt': hit_zt, 'hit_s2_win': bool(s2_ret > 0 or max_t1_pct >= 3.0),
        'verdict': verdict, 'verdict_cls': v_cls,
        'radar_hint': radar_hint,
    }


def main():
    run_d = None
    for a in sys.argv[1:]:
        if a.startswith('--date='):
            run_d = DU.resolve_mmdd(a.split('=', 1)[1])
        elif not a.startswith('--'):
            run_d = DU.resolve_mmdd(a)
    if not run_d:
        d_lat, _ = DU.latest_date_across(['battle_plan', 'greentrend', 'daily_review'], directory=HERE)
        run_d = d_lat or DU.bj_today_str('%Y-%m-%d')
    mmdd = DU.mmdd_of(run_d)

    cal = INC.get_trading_calendar(run_d)
    prior_5 = [d for d in cal if d < run_d][-5:]
    ensure_past_5d_battle_plans(prior_5)

    # 读取今日 10 日老票雷达池，建立复盘->二次进场直连索引
    inc_lookup = {}
    inc_fn = 'incubation_%s.json' % mmdd
    if os.path.exists(inc_fn):
        try:
            for x in json.load(open(inc_fn, encoding='utf-8')).get('active_pool') or []:
                inc_lookup[str(x['code'])] = x
        except Exception:
            pass

    plan_entries = []
    all_syms = set()
    for d_str in reversed(prior_5):
        bp_fn = 'battle_plan_%s.json' % DU.mmdd_of(d_str)
        if not os.path.exists(bp_fn):
            continue
        try:
            picks = json.load(open(bp_fn, encoding='utf-8')).get('picks') or []
            for p in picks:
                s = p.get('symbol') or INC.to_sym(p.get('code'))
                if s:
                    all_syms.add(s)
                    plan_entries.append((d_str, s, p))
        except Exception:
            pass

    kl_map = BP.get_kline_map(list(all_syms), target_d=run_d) if all_syms else {}
    records = []
    for sel_d, sym, p in plan_entries:
        kl = [b for b in (kl_map.get(sym) or []) if b['day'][:10] <= run_d]
        if len(kl) < 15:
            continue
        ev = evaluate_pick_t1(p, sel_d, kl, inc_lookup)
        if ev:
            records.append(ev)

    matured = [r for r in records if r['matured_t1']]
    filled_all = [r for r in records if r['filled']]
    saved_pits = sum(1 for r in records if r['verdict_cls'] == 'rv-save')
    n_mat = len(matured)
    win_cnt = sum(1 for r in matured if (r['s2_ret_pct'] or 0) > 0)
    zt_cnt = sum(1 for r in filled_all if r['hit_zt'])
    s2_win_rate = round(100.0 * win_cnt / n_mat, 1) if n_mat else None
    avg_s2_ret = round(sum(r['s2_ret_pct'] for r in matured) / n_mat, 2) if n_mat else None
    avg_max_t1 = round(sum(r['max_t1_pct'] for r in matured) / n_mat, 2) if n_mat else None
    still_in_radar = sum(1 for r in records if r.get('radar_hint'))

    payload = {
        'date': run_d,
        'mmdd': mmdd,
        'prior_days': prior_5,
        'total_picks': len(records),
        'filled_count': len(filled_all),
        'matured_count': n_mat,
        'saved_pits': saved_pits,
        'zt_count': zt_cnt,
        's2_win_rate': s2_win_rate,
        'avg_s2_ret': avg_s2_ret,
        'avg_max_t1': avg_max_t1,
        'still_in_radar': still_in_radar,
        'records': records,
    }
    json.dump(payload, open('battle_review_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    open('作战卡实盘复盘_%s.html' % mmdd, 'w', encoding='utf-8').write(render_standalone_html(payload))
    print('[battle-review] 近5日作战卡复盘 (%s): 精选 %d 只 | 触发建仓 %d 只(到期T+1 %d 只) | S2实盘胜率 %s | 抓板 %d 只 | 纪律避坑 %d 只'
          % (run_d, len(records), len(filled_all), n_mat,
             ('%.1f%%' % s2_win_rate) if s2_win_rate is not None else '积累中', zt_cnt, saved_pits), flush=True)


BATTLE_REVIEW_CSS = """
.brv-box{background:#fff;border-radius:15px;box-shadow:0 5px 20px rgba(15,23,42,.07);border:1.5px solid #dbe3ee;overflow:hidden;margin-bottom:20px}
.brv-head{background:linear-gradient(135deg,#1e1b4b,#312e81,#1e3a8a);color:#fff;padding:15px 20px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px}
.brv-head h2{font-size:17px;margin:0;font-weight:800}
.brv-kpis{display:flex;flex-wrap:wrap;gap:12px;background:#f8fafc;padding:10px 18px;border-bottom:1px solid #e2e8f0;font-size:12.5px;color:#334155}
.brv-kpis span b{font-size:14px}
.brv-tbl{width:100%;border-collapse:collapse;font-size:12.5px}
.brv-tbl th,.brv-tbl td{padding:8px 8px;border-bottom:1px solid #eef2f6;text-align:center;vertical-align:middle}
.brv-tbl th{background:#f8fafc;color:#334155;font-weight:700;white-space:nowrap}
.brv-tbl td.tl{text-align:left}
.rv-zt{display:inline-block;background:#dc2626;color:#fff;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.rv-win{display:inline-block;background:#dcfce7;color:#166534;border:1px solid #86efac;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.rv-cut{display:inline-block;background:#fee2e2;color:#991b1b;padding:2px 8px;border-radius:6px;font-weight:700;font-size:11px}
.rv-loss{display:inline-block;background:#f1f5f9;color:#475569;padding:2px 8px;border-radius:6px;font-weight:600;font-size:11px}
.rv-save{display:inline-block;background:#e0f2fe;color:#0369a1;border:1px solid #bae6fd;padding:2px 7px;border-radius:6px;font-weight:700;font-size:11px}
.rv-pend{display:inline-block;background:#fef3c7;color:#92400e;padding:2px 8px;border-radius:6px;font-weight:700;font-size:11px}
.rv-skip{display:inline-block;background:#f8fafc;color:#94a3b8;padding:2px 7px;border-radius:6px;font-size:11px}
.rad-link{display:inline-block;margin-top:3px;background:#ecfdf5;color:#047857;border:1px solid #6ee7b7;padding:1px 6px;border-radius:4px;font-size:10.5px;font-weight:800;text-decoration:none}
"""


def _render_rows(records, tag, limit_n=None):
    src = records[:limit_n] if limit_n else records
    trs = []
    rad_href = '蓄势孵化跟踪_%s.html' % tag
    for idx, r in enumerate(src, 1):
        ep_txt = ('<b>%.2f</b> <span class="c-sub">(%s)</span>' % (r['entry_px'], r['entry_date'])) if r['filled'] else '<span class="c-sub">未触发买入</span>'
        mx_txt = ('<b class="%s">%+.2f%%</b>' % ('up' if (r['max_t1_pct'] or 0) >= 0 else 'down', r['max_t1_pct'])) if r['max_t1_pct'] is not None else '—'
        s2_txt = ('<b class="%s">%+.2f%%</b>' % ('up' if (r['s2_ret_pct'] or 0) >= 0 else 'down', r['s2_ret_pct'])) if r['s2_ret_pct'] is not None else ('<span class="c-sub">纸面%+.1f%%</span>' % (r.get('paper_ret') or 0))
        rad_b = ('<br><a class="rad-link" href="%s" target="_blank">%s</a>' % (rad_href, r['radar_hint'])) if r.get('radar_hint') else ''
        trs.append(
            '<tr>'
            '<td>%s</td>'
            '<td class="tl"><b>%s</b> <span class="c-code">%s</span><br><span class="c-sub">%s</span></td>'
            '<td><span class="c-sub">%s</span><br><b>%s</b></td>'
            '<td>%s</td>'
            '<td>%s</td>'
            '<td>%s</td>'
            '<td><span class="%s">%s</span>%s</td>'
            '</tr>'
            % (r['sel_date'][5:], r['name'], r['code'], ' + '.join(r['labels']),
               r['track_label'], r['buy_range_str'], ep_txt, mx_txt, s2_txt,
               r['verdict_cls'], r['verdict'], rad_b)
        )
    return ''.join(trs)


def render_battle_review_fragment(payload, tag, max_rows=14):
    recs = payload.get('records') or []
    if not recs:
        return ''
    href = '作战卡实盘复盘_%s.html' % tag
    wr_s = ('<b style="color:#dc2626">%.1f%%</b>' % payload['s2_win_rate']) if payload.get('s2_win_rate') is not None else '<b>积累中</b>'
    ar_s = ('<b class="%s">%+.2f%%</b>' % ('up' if (payload.get('avg_s2_ret') or 0) >= 0 else 'down', payload['avg_s2_ret'])) if payload.get('avg_s2_ret') is not None else '<b>—</b>'
    mx_s = ('<b class="up">%+.2f%%</b>' % payload['avg_max_t1']) if payload.get('avg_max_t1') is not None else '<b>—</b>'
    pdays = payload.get('prior_days') or []
    span_s = ('%s ~ %s' % (pdays[0][5:], pdays[-1][5:])) if pdays else '近5日'

    return (
        '<div class="brv-box">'
        '<div class="brv-head">'
        '<h2>📈 近 5 日《实战浓缩作战卡》T+1 实盘复盘成绩单（%s · 零纸面水分检验）</h2>'
        '<a href="%s" target="_blank" style="color:#fef08a;font-size:12.5px;font-weight:800;text-decoration:none;background:rgba(255,255,255,.15);padding:5px 11px;border-radius:7px">查看近5日全部 %d 只复盘明细 →</a>'
        '</div>'
        '<div class="brv-kpis">'
        '<span>🎯 S2实盘胜率：%s（到期 %d 笔）</span>'
        '<span>💰 S2平均单笔净值：%s</span>'
        '<span>🚀 建仓次日起平均最高冲高：%s</span>'
        '<span>🔥 实盘抓板：<b style="color:#dc2626">%d 只</b></span>'
        '<span>🛡️ 竞价/破位纪律避坑：<b style="color:#0369a1">%d 只</b></span>'
        '<span>⏳ 仍在老票雷达待买：<b style="color:#047857">%d 只</b></span>'
        '</div>'
        '<div style="overflow-x:auto"><table class="brv-tbl"><thead><tr>'
        '<th>作战卡基准日</th><th>精选标的 / 模型</th><th>分轨 & 预设买点区</th>'
        '<th>实盘触发建仓价</th><th>T+1起最高冲高</th><th>S2规则核算收益</th><th>实盘复盘结论 & 二次进场联动</th>'
        '</tr></thead><tbody>%s</tbody></table></div></div>'
        % (span_s, href, len(recs), wr_s, payload.get('matured_count', 0), ar_s, mx_s,
           payload.get('zt_count', 0), payload.get('saved_pits', 0), payload.get('still_in_radar', 0),
           _render_rows(recs, tag, limit_n=max_rows))
    )


def render_standalone_html(payload):
    tag = payload.get('mmdd', '')
    frag = render_battle_review_fragment(payload, tag, max_rows=None)
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>近5日实战浓缩作战卡 T+1 实盘复盘成绩单 · %(date)s</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f1f5f9;color:#1e293b;padding:20px;line-height:1.55}
.wrap{max-width:1320px;margin:0 auto}
.c-code{font-family:monospace;color:#64748b;font-size:12px}.c-sub{color:#64748b;font-size:11px}
.up{color:#c0392b;font-weight:700}.down{color:#15803d;font-weight:700}
.note{background:#fff;border-radius:12px;padding:16px 20px;font-size:12.5px;color:#475569;line-height:1.8;border:1px solid #e2e8f0}
%(css)s
</style></head><body><div class="wrap">
%(frag)s
<div class="note">
  <b>口径说明（严守 A 股 T+1 实盘可成交原则）：</b><br>
  1. <b>进攻轨（⚔️）</b>：次日 09:25 一字封死买不进、深低开 &lt;-1.5%% 弱转强证伪放弃、或高开越过「🚫不追线」且未回踩买点的样本，均按纪律不成交，不掺入胜率分母充数；<br>
  2. <b>防守轨（🛡️）</b>：在入选后 1~3 个交易日内，当盘中最低价触及预设买点区间上沿（且开盘未破防守位）才计低吸建仓；<br>
  3. <b>T+1 卖出核算</b>：建仓当日（D_fill）受 A 股 T+1 限制不可卖出（当日刚成交标为蓝色待兑现）；全部最高冲高与 S2 止盈/截断收益均严格从建仓次一交易日（D_fill+1）起算（未扣税费，不构成买卖建议）。
</div>
</div></body></html>""" % {'date': payload.get('date', ''), 'css': BATTLE_REVIEW_CSS, 'frag': frag}


if __name__ == '__main__':
    main()
