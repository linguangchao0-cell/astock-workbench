# -*- coding: utf-8 -*-
"""集合竞价极速分析 & 集合竞价隔日爆量异动选股（工作日 09:25:15~09:26 触发，09:30 开盘前出结论）。

同页输出两张核心表（全市场并发扫描总耗时约 3~6 秒）：
  1. 🔥 集合竞价「昨低今爆」异动选票：全市场沪深主板非 ST 扫描，存盘每日 09:25 纯竞价量库 auction_snap_MMDD.json，
     筛选「昨日竞价冷清(≤800万且占昨全天<2.5%) → 今日竞价放量≥3倍 + 今竞额≥800万(30-80亿)/1200万 + 涨幅0%~+6.8%」标的；
  2. 🎯 前日策略精选池 30 只竞价跟踪：优先多模型共振(30-80亿优先)+30-80亿汇总+高胜率埋伏，联动 T+1 实证胜率与买点区间对位。
客观竞价数据与历史统计，不构成任何买卖建议。
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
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
QT_HEADERS = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://gu.qq.com'}


def sym(c):
    c = str(c).strip().lower()
    return c if c.startswith(('sh', 'sz', 'bj')) else (('sh' if c[0] == '6' else 'sz') + c)


def clean_code(c):
    s = str(c).strip().lower()
    return s[2:] if s.startswith(('sh', 'sz', 'bj')) else s


def is_valid_mainboard(code, name=''):
    c = clean_code(code)
    if len(c) != 6 or not c.isdigit() or not (c.startswith('60') or c.startswith('00')):
        return False
    nm = (name or '').upper()
    return not (any(k in nm for k in ('ST', '退', 'PT')) or nm.startswith(('N', 'C')))


def parse_qt_raw(raw, today_compact, allow_stale=False):
    out, fresh_cnt, pure_auc_cnt = {}, 0, 0
    for line in raw.strip().split(';'):
        m = re.search(r'v_(\w+)="(.*)"', line)
        if not m:
            continue
        f = m.group(2).split('~')
        if len(f) < 38:
            continue
        code = f[2].strip()
        ts = f[30].strip() if len(f) > 30 else ''
        is_today = (ts[:8] == today_compact)
        if not is_today and not allow_stale:
            continue
        if is_today:
            fresh_cnt += 1
            if len(ts) >= 14 and ('092500' <= ts[8:14] < '093000'):
                pure_auc_cnt += 1
        open_px = float(f[5] or 0) or (float(f[3] or 0) if allow_stale else 0.0)
        prev_px = float(f[4] or 0)
        vol_hand = float(f[36] or f[6] or 0)
        amt_wan = float(f[37] or 0)
        if amt_wan <= 0 and open_px > 0 and vol_hand > 0:
            amt_wan = round(open_px * vol_hand * 100.0 / 10000.0, 2)
        mc_yi = None
        if len(f) > 45 and f[45]:
            try:
                mc_yi = round(float(f[45]), 1)
            except Exception:
                mc_yi = None
        gap_pct = ((open_px / prev_px - 1.0) * 100.0) if (open_px > 0 and prev_px > 0) else float(f[32] or 0)
        out[code] = dict(
            name=f[1], code=code, open=round(open_px, 2), prev=round(prev_px, 2),
            gap=round(gap_pct, 2), vol_hand=round(vol_hand, 1),
            amt_wan=round(amt_wan, 2), mktcap_yi=mc_yi, ts=ts,
        )
    return out, fresh_cnt, pure_auc_cnt


def fetch_quotes_batch(codes, today_compact, allow_stale=False, chunk_size=70, max_workers=10):
    if not codes:
        return {}, 0, 0
    uniq = list(dict.fromkeys(clean_code(c) for c in codes if clean_code(c)))
    chunks = [uniq[i:i + chunk_size] for i in range(0, len(uniq), chunk_size)]

    def _pull(ch):
        url = 'https://qt.gtimg.cn/q=' + ','.join(sym(c) for c in ch)
        for _ in range(3):
            try:
                req = urllib.request.Request(url, headers=QT_HEADERS)
                raw = urllib.request.urlopen(req, timeout=10).read().decode('gbk', 'ignore')
                if 'v_' in raw and '~' in raw:
                    return parse_qt_raw(raw, today_compact, allow_stale=allow_stale)
            except Exception:
                time.sleep(0.35)
        return {}, 0, 0

    merged, total_fresh, total_pure = {}, 0, 0
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        for d, fr, pu in ex.map(_pull, chunks):
            merged.update(d)
            total_fresh += fr
            total_pure += pu
    return merged, total_fresh, total_pure


def load_mainboard_universe():
    hq_files = sorted(glob.glob('hq_cache_*.json'))
    universe = {}
    if hq_files:
        try:
            hq = json.load(open(hq_files[-1], encoding='utf-8'))
            for s, q in hq.items():
                c, nm = clean_code(s), q.get('name', '')
                if is_valid_mainboard(c, nm):
                    universe[c] = {'name': nm, 'mktcap_yi': q.get('mktcap_yi'),
                                   'prev_amt_yi': q.get('amount_yi'), 'prev_turn': q.get('turn') or 0.0}
        except Exception:
            pass
    if len(universe) < 1500:
        try:
            import greentrend_screen as G1
            for s, r in G1.get_all_pool().items():
                c, nm = clean_code(s), r.get('name', '')
                if is_valid_mainboard(c, nm):
                    universe[c] = {
                        'name': nm,
                        'mktcap_yi': round(float(r['mktcap']) / 1e4, 1) if r.get('mktcap') else None,
                        'prev_amt_yi': round(float(r['amount']) / 1e8, 2) if r.get('amount') else None,
                        'prev_turn': float(r['turnoverratio']) if r.get('turnoverratio') not in (None, '') else 0.0,
                    }
        except Exception:
            pass
    return universe


def load_yesterday_model_tags():
    tags_map = {}
    _d, _mm, co_fn = DU.latest_json('cross_overlap')
    if co_fn and os.path.exists(co_fn):
        try:
            for r in json.load(open(co_fn, encoding='utf-8')).get('rows', []):
                c = clean_code(r.get('code') or r.get('symbol') or '')
                if c:
                    tags_map[c] = r.get('labels') or []
        except Exception:
            pass
    return tags_map


def save_today_pure_auction_snap(today_d, tag, quotes):
    """仅在 09:25~09:29 真实竞价时段保存全市场纯竞价快照，防止盘中/收盘累计成交量污染。"""
    snap_fn = 'auction_snap_%s.json' % tag
    compact = {code: [q['open'], q['gap'], q['vol_hand'], q['amt_wan'], q.get('mktcap_yi')]
               for code, q in quotes.items() if q['open'] > 0 and q['vol_hand'] >= 0}
    json.dump({
        'date': today_d, 'date_compact': today_d.replace('-', ''),
        'pure_auction': True, 'saved_at': DU.bj_now().strftime('%H:%M:%S'),
        'n': len(compact), 'data': compact,
    }, open(snap_fn, 'w', encoding='utf-8'), ensure_ascii=False)


def load_saved_today_snap(today_d, tag):
    snap_fn = 'auction_snap_%s.json' % tag
    if not os.path.exists(snap_fn):
        return None
    try:
        d = json.load(open(snap_fn, encoding='utf-8'))
        if d.get('date') == today_d and d.get('pure_auction') and len(d.get('data') or {}) >= 300:
            out = {}
            for code, arr in d['data'].items():
                open_px, gap, vol_h, amt_w = arr[0], arr[1], arr[2], arr[3]
                mc = arr[4] if len(arr) > 4 else None
                prev_px = round(open_px / (1.0 + gap / 100.0), 2) if (1.0 + gap / 100.0) > 0 else open_px
                out[code] = dict(name='', code=code, open=open_px, prev=prev_px, gap=gap,
                                 vol_hand=vol_h, amt_wan=amt_w, mktcap_yi=mc, ts=today_d.replace('-', '') + '092530')
            return out
    except Exception:
        pass
    return None


def load_prev_pure_auction_snap(today_d):
    for d_str, _mm, fp in reversed(DU.list_dated_jsons('auction_snap', max_date=today_d)):
        if d_str >= today_d:
            continue
        try:
            obj = json.load(open(fp, encoding='utf-8'))
            if obj.get('pure_auction') and len(obj.get('data') or {}) >= 300:
                return d_str, obj['data']
        except Exception:
            continue
    return None, None


def screen_auction_volume_surge(today_d, quotes, is_pure_today_auc, universe, model_tags, sw_map, zt20_map, max_out=25):
    prev_d, prev_data = load_prev_pure_auction_snap(today_d)
    if not is_pure_today_auc:
        return {
            'mode': 'WAIT_NEXT_PREOPEN', 'prev_date': prev_d, 'rows': [],
            'note': '当前非 09:25~09:29 盘前竞价时段（且今早未存纯竞价快照），下一交易日 09:25 将自动抓取全市场纯竞价量并筛选隔日爆量票。',
        }
    cands = []
    if prev_data:
        mode = 'EXACT_2DAY'
        note = ('精确双日 09:25 竞价对比（今日 %s vs 昨竞 %s）：昨竞额≤800万且占昨全天<2.5%% → '
                '今竞放量≥3.0倍、今竞额≥800万(30-80亿)/1200万、占昨全天≥3%%、涨幅 0%%~+6.8%%' % (today_d, prev_d))
        for code, q in quotes.items():
            u = universe.get(code)
            p_arr = prev_data.get(code)
            if (not u and not is_valid_mainboard(code, q.get('name', ''))) or not p_arr:
                continue
            open_px, prev_px, gap = q['open'], q['prev'], q['gap']
            if open_px <= 0 or prev_px <= 0 or open_px >= round(prev_px * 1.10 + 1e-8, 2) - 1e-6 or not (0.0 <= gap <= 6.8):
                continue
            y_vol, y_amt_wan = float(p_arr[2] or 0), float(p_arr[3] or 0)
            t_vol, t_amt_wan = float(q['vol_hand'] or 0), float(q['amt_wan'] or 0)
            mc = q.get('mktcap_yi') or (u or {}).get('mktcap_yi')
            in_3080 = (mc is not None and 30.0 <= mc <= 80.0)
            prev_day_amt_yi = (u or {}).get('prev_amt_yi')
            if y_amt_wan > 800.0:
                continue
            if prev_day_amt_yi and prev_day_amt_yi > 0 and ((y_amt_wan / 10000.0) / prev_day_amt_yi * 100.0 >= 2.5):
                continue
            if t_amt_wan < (800.0 if in_3080 else 1200.0):
                continue
            auc_day_ratio = ((t_amt_wan / 10000.0) / prev_day_amt_yi * 100.0) if (prev_day_amt_yi and prev_day_amt_yi > 0) else None
            if auc_day_ratio is not None and auc_day_ratio < 3.0:
                continue
            vol_x = t_vol / max(y_vol, 100.0)
            amt_x = t_amt_wan / max(y_amt_wan, 15.0)
            if vol_x < 3.0 or amt_x < 3.0:
                continue
            cands.append({
                'code': code, 'name': (u or {}).get('name') or q.get('name') or code,
                'open': open_px, 'gap': gap, 'yest_amt_wan': round(y_amt_wan, 1),
                'today_amt_wan': round(t_amt_wan, 1), 'vol_surge_x': round(vol_x, 1),
                'auc_day_ratio': round(auc_day_ratio, 1) if auc_day_ratio is not None else None,
                'mktcap_yi': mc, 'in_3080': in_3080, 'zt20': zt20_map.get(code, 0),
                'ind': sw_map.get(sym(code), '—'), 'model_tags': model_tags.get(code) or [],
            })
    else:
        mode = 'COLD_START_PROXY'
        note = ('首日冷启动折算基准（今日已自动建立全市场 09:25 竞价库，下一交易日起切换双日真实竞价 1 对 1 对比）：'
                '昨全天成交温和(0.25~3.5亿且换手<6%%) → 今 09:25 单笔竞价达昨全天≥5%%(约常态竞价 5 倍+) 且竞价额≥800万')
        for code, q in quotes.items():
            u = universe.get(code)
            if not u:
                continue
            open_px, prev_px, gap = q['open'], q['prev'], q['gap']
            if open_px <= 0 or prev_px <= 0 or open_px >= round(prev_px * 1.10 + 1e-8, 2) - 1e-6 or not (0.0 <= gap <= 6.8):
                continue
            prev_day_amt_yi, prev_turn = u.get('prev_amt_yi') or 0, u.get('prev_turn') or 0
            if not (0.25 <= prev_day_amt_yi <= 3.5) or prev_turn >= 6.0:
                continue
            mc = q.get('mktcap_yi') or u.get('mktcap_yi')
            in_3080 = (mc is not None and 30.0 <= mc <= 80.0)
            t_amt_wan = float(q['amt_wan'] or 0)
            if t_amt_wan < (800.0 if in_3080 else 1200.0):
                continue
            auc_day_ratio = (t_amt_wan / 10000.0) / prev_day_amt_yi * 100.0
            if auc_day_ratio < 5.0:
                continue
            cands.append({
                'code': code, 'name': u.get('name') or q.get('name') or code,
                'open': open_px, 'gap': gap, 'yest_amt_wan': round(prev_day_amt_yi * 100.0, 1),
                'today_amt_wan': round(t_amt_wan, 1), 'vol_surge_x': round(auc_day_ratio, 1),
                'auc_day_ratio': round(auc_day_ratio, 1), 'mktcap_yi': mc, 'in_3080': in_3080,
                'zt20': zt20_map.get(code, 0), 'ind': sw_map.get(sym(code), '—'),
                'model_tags': model_tags.get(code) or [],
            })

    cands.sort(key=lambda r: (0 if r['model_tags'] else 1, 0 if r['in_3080'] else 1,
                              0 if 1.0 <= r['gap'] <= 5.5 else 1, -r['vol_surge_x'], -r['today_amt_wan']))
    top_rows = cands[:max_out]
    if top_rows:
        bp_map = BP.compute_for_symbols({sym(r['code']): 'MOMENTUM' for r in top_rows})
        for r in top_rows:
            bp = bp_map.get(sym(r['code']))
            r['bp'] = bp
            r['bp_status'] = ('🎯落入买点区' if (bp and bp['buy_lo'] <= r['open'] <= bp['buy_hi'])
                              else ('⚡竞价突破可跟' if (bp and r['open'] <= bp['chase_max'])
                                    else ('⚠️超追高上限' if bp else '—')))
    return {'mode': mode, 'prev_date': prev_d, 'note': note, 'total_hit': len(cands), 'rows': top_rows}


def gap_band_info(g, open_px, prev_px):
    if prev_px > 0 and open_px >= round(prev_px * 1.10 + 1e-8, 2) - 1e-6:
        return ('一字开盘', -2, 'ONEWORD')
    if g >= 6.5: return ('过热高开', -1, 'OVERHEAT')
    if g >= 3.0: return ('强势攻击', 2, 'GOLD_HIGH')
    if g >= 1.0: return ('温和偏强', 1, 'MILD_HIGH')
    if g >= -0.5: return ('平开蓄势', 0, 'FLAT')
    if g >= -3.0: return ('微绿分歧', 0, 'MILD_LOW')
    return ('深低开证伪', -2, 'DEEP_LOW')


def amt_score_dual(amt_yi, prev_amt_yi):
    ratio_pct = (amt_yi / prev_amt_yi * 100.0) if (prev_amt_yi and prev_amt_yi > 0) else None
    if amt_yi >= 1.0 or (ratio_pct is not None and ratio_pct >= 8.0 and amt_yi >= 0.15): return 2, ratio_pct
    if amt_yi >= 0.45 or (ratio_pct is not None and ratio_pct >= 4.0 and amt_yi >= 0.08): return 1, ratio_pct
    if amt_yi < 0.05 and (ratio_pct is None or ratio_pct < 1.5): return -1, ratio_pct
    return 0, ratio_pct


def infer_family(tasks_list):
    return 'MOMENTUM' if any(h in ' '.join(tasks_list or []) for h in MOMENTUM_HINTS) else 'TREND'


def load_t1_bt():
    if os.path.exists('t1_auction_bt.json'):
        try:
            return json.load(open('t1_auction_bt.json', encoding='utf-8'))
        except Exception:
            return {}
    return {}


def lookup_bt_hint(bt_data, family, band_id, zt20):
    if band_id == 'ONEWORD':
        return {'win': None, 'trap': None, 'exit': '一字排单放弃', 'warn': '防炸板大面'}
    rules = (bt_data.get('decision_rules') or {})
    cell = (rules.get(family) or rules.get('ALL') or {}).get(band_id) or (rules.get('ALL') or {}).get(band_id) or {}
    sub = cell.get('with_gene' if zt20 >= 1 else 'no_gene') or {}
    if (sub.get('n') or 0) < 5:
        sub = cell.get('all') or {}
    trap = sub.get('trap_rate')
    warn = ('高吃面率%.0f%%' % trap) if (trap is not None and trap >= 35.0) else ('无基因过热防诱多' if (band_id == 'OVERHEAT' and zt20 == 0) else '')
    return {'win': sub.get('s2_win'), 'avg': sub.get('s2_avg'), 'trap': trap, 'n': sub.get('n', 0),
            'exit': (sub.get('best_exit_name') or 'S2 隔日冲高+4%止盈').split('（')[0], 'warn': warn}


def build_dynamic_codes(max_n=30):
    codes, meta_map = [], {}

    def add(code_raw, name='', tasks=None):
        c = clean_code(code_raw)
        if not is_valid_mainboard(c, name):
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
            for c in json.load(open('auction_watchlist.json', encoding='utf-8')).get('watchlist', []):
                add(c, tasks=['自选'])
        except Exception:
            pass

    _d, _mm, co_fn = DU.latest_json('cross_overlap')
    if co_fn and os.path.exists(co_fn):
        co_rows = [r for r in json.load(open(co_fn, encoding='utf-8')).get('rows', []) if r.get('n_overlap', 0) >= 2]
        co_rows.sort(key=lambda r: (0 if (r.get('mktcap_yi') is not None and 30.0 <= r['mktcap_yi'] <= 80.0) else 1,
                                    -(r.get('n_overlap') or 0), -(r.get('amount_yi') or 0)))
        for r in co_rows:
            add(r.get('code') or r.get('symbol'), r.get('name', ''), r.get('labels'))
            if len(codes) >= max_n: break

    if len(codes) < max_n:
        _d, _mm, ap_fn = DU.latest_json('all_picks_3080')
        if ap_fn and os.path.exists(ap_fn):
            for r in json.load(open(ap_fn, encoding='utf-8')).get('rows', []):
                add(r.get('code') or r.get('symbol'), r.get('name', ''), r.get('labels'))
                if len(codes) >= max_n: break

    if len(codes) < max_n:
        _d, _mm, hw_fn = DU.latest_json('高胜率埋伏')
        if hw_fn and os.path.exists(hw_fn):
            hw = json.load(open(hw_fn, encoding='utf-8'))
            for pi in range(7):
                for r in hw.get('part%d' % pi, []) or []:
                    add(r.get('code'), r.get('name', ''), ['埋伏T%d' % (pi + 1)])
                    if len(codes) >= max_n: break

    if len(codes) < max_n:
        for pref, lbl in (('wave_descent', '③峰谷'), ('greentrend', '①绿柱'), ('longgreen', '②转红')):
            _d, _mm, fn = DU.latest_json(pref)
            if fn and os.path.exists(fn):
                hits = sorted(json.load(open(fn, encoding='utf-8')).get('hits', []),
                              key=lambda r: (0 if 30.0 <= (r.get('mktcap_yi') or 0) <= 80.0 else 1, -(r.get('amount_yi') or 0)))
                for r in hits[:15]:
                    add(r.get('symbol'), r.get('name', ''), [lbl])
                    if len(codes) >= max_n: break
    return codes[:max_n], meta_map


def build_zt20_and_sw():
    zt = {}
    for _d, _mm, f in DU.list_dated_jsons('daily_limitup')[-20:]:
        try:
            for x in json.load(open(f, encoding='utf-8')).get('hits', []):
                c = str(x.get('code', ''))
                zt[c] = zt.get(c, 0) + 1
        except Exception:
            pass
    sw = json.load(open('sw_industry_cache.json', encoding='utf-8')) if os.path.exists('sw_industry_cache.json') else {}
    return zt, sw


def ensure_static(tag, zt_map, sw_map):
    path = 'preopen_watch_%s.json' % tag
    if os.path.exists(path):
        return json.load(open(path, encoding='utf-8'))
    codes, meta_map = build_dynamic_codes(max_n=30)
    hq_files = sorted(glob.glob('hq_cache_*.json'))
    hq = json.load(open(hq_files[-1], encoding='utf-8')) if hq_files else {}
    bp_map = BP.compute_for_symbols({sym(c): ('MOMENTUM' if infer_family(meta_map.get(c, {}).get('tasks')) == 'MOMENTUM' else 'T1') for c in codes})
    rows = []
    for c in codes:
        s, q, m = sym(c), hq.get(sym(c), {}), meta_map.get(c, {})
        rows.append(dict(code=c, name=m.get('name') or q.get('name') or c, cap=q.get('mktcap_yi'),
                         turn=q.get('turn') or 0.0, amt=q.get('amount_yi'), chg16=q.get('chg'),
                         ind=sw_map.get(s, '—'), zt20=zt_map.get(c, 0),
                         tasks=sorted(m.get('tasks') or []), bp=bp_map.get(s)))
    json.dump(rows, open(path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    return rows


def main():
    t_start = time.time()
    allow_stale = '--allow-stale' in sys.argv
    today_d = DU.bj_today_str('%Y-%m-%d')
    for a in sys.argv[1:]:
        if a.startswith('--date='):
            today_d = DU.resolve_mmdd(a[len('--date='):])
    tag, today_compact = DU.mmdd_of(today_d), today_d.replace('-', '')

    zt_map, sw_map = build_zt20_and_sw()
    static_list = ensure_static(tag, zt_map, sw_map)
    static = {r['code']: r for r in static_list}
    bt_data = load_t1_bt()
    universe = load_mainboard_universe()
    all_pull_codes = list(dict.fromkeys(list(static.keys()) + list(universe.keys())))

    saved_today = load_saved_today_snap(today_d, tag)
    bj_now = DU.bj_now()
    in_preopen_window = (9 * 60 + 25 <= bj_now.hour * 60 + bj_now.minute < 9 * 60 + 30)

    is_pure_today_auc, quotes = False, {}
    if saved_today and not in_preopen_window:
        quotes, is_pure_today_auc = saved_today, True
    else:
        for attempt in range(3):
            quotes, fresh_n, pure_n = fetch_quotes_batch(all_pull_codes, today_compact, allow_stale=allow_stale)
            if fresh_n >= max(10, int(len(all_pull_codes) * 0.5)) or (allow_stale and quotes):
                is_pure_today_auc = (pure_n >= max(10, int(fresh_n * 0.5))) if fresh_n > 0 else False
                break
            if attempt < 2 and in_preopen_window:
                time.sleep(2.5)
        if is_pure_today_auc and len(quotes) >= 300:
            save_today_pure_auction_snap(today_d, tag, quotes)

    surge_res = screen_auction_volume_surge(today_d, quotes, is_pure_today_auc, universe, load_yesterday_model_tags(), sw_map, zt_map)
    _pd, prev_snap_data = load_prev_pure_auction_snap(today_d)

    rows = []
    for code, stt in static.items():
        q = quotes.get(code)
        if not q or q['open'] <= 0:
            continue
        amt_yi = q['amt_wan'] / 10000.0
        g_lab, g_sc, band_id = gap_band_info(q['gap'], q['open'], q['prev'])
        a_sc, auc_ratio = amt_score_dual(amt_yi, stt.get('amt'))
        z_sc = 1 if stt['zt20'] >= 3 else (-1 if stt['zt20'] == 0 else 0)
        bt_hint = lookup_bt_hint(bt_data, infer_family(stt.get('tasks')), band_id, stt['zt20'])

        y_auc_wan = round(float(prev_snap_data[code][3] or 0), 1) if (is_pure_today_auc and prev_snap_data and code in prev_snap_data) else None
        auc_vol_x = round(q['vol_hand'] / max(float(prev_snap_data[code][2] or 0), 100.0), 1) if y_auc_wan is not None else None

        bp = stt.get('bp') or BP.compute_for_symbols({sym(code): 'T1'}).get(sym(code))
        bp_status, bp_adj = '—', 0
        if bp:
            if bp['buy_lo'] <= q['open'] <= bp['buy_hi']: bp_status, bp_adj = '🎯落入买点区', 1
            elif q['open'] > bp['chase_max']: bp_status, bp_adj = '⚠️超追高上限', -1
            elif q['open'] < bp['stop_px']: bp_status, bp_adj = '🛑破防守位', -2
            elif q['open'] > bp['buy_hi']: bp_status = '⚡高于买点·等回踩'
            else: bp_status = '👀低于买点·看承接'

        emp_adj = bp_adj - (1 if bt_hint.get('warn') else 0) + (1 if ((bt_hint.get('win') or 0) >= 58.0 and (bt_hint.get('n') or 0) >= 8) else 0)
        if auc_vol_x is not None and auc_vol_x >= 3.0 and (y_auc_wan or 0) <= 800 and 0.0 <= q['gap'] <= 6.8:
            emp_adj += 1

        sig = g_sc + a_sc + z_sc + emp_adj
        verdict = '放弃/谨慎' if band_id in ('ONEWORD', 'DEEP_LOW') else ('重点关注' if sig >= 3 else ('观察' if sig >= 1 else '谨慎'))
        rows.append(dict(
            name=stt['name'] if stt['name'] != code else (q.get('name') or code),
            code=code, open=q['open'], gap=q['gap'], glab=g_lab, band_id=band_id,
            amt=amt_yi, auc_vol_x=auc_vol_x, auc_ratio=round(auc_ratio, 1) if auc_ratio is not None else None,
            zt20=stt['zt20'], turn=stt['turn'] or 0.0, ind=stt['ind'], tasks=','.join(stt['tasks']) or '动态选票池',
            bt_win=bt_hint.get('win'), bt_n=bt_hint.get('n', 0), bt_exit=bt_hint.get('exit'),
            bt_warn=bt_hint.get('warn', ''), bp=bp, bp_status=bp_status, sig=sig, verdict=verdict))
    rows.sort(key=lambda r: (-r['sig'], -r['amt']))

    json.dump({'date': today_d, 'date_compact': today_compact, 'pure_auction': is_pure_today_auc,
               'n': len(rows), 'rows': rows, 'auction_surge': surge_res},
              open('竞价分析_%s.json' % tag, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

    arrow = lambda v: ('+' if v >= 0 else '') + '%.2f' % v
    is_proxy = (surge_res.get('mode') == 'COLD_START_PROXY')
    s_tr = []
    for idx, r in enumerate(surge_res.get('rows') or [], 1):
        bp_obj = r.get('bp')
        bp_td = ('<b>%s</b><br><span class="sub">%s · MA5 %.2f</span>' % (r['bp_status'], bp_obj['buy_range_str'], bp_obj['ma5_next'])) if bp_obj else '—'
        mc_txt = ('<b>%.1f亿</b> <span class="cap-tag">30-80亿</span>' % r['mktcap_yi']) if r['in_3080'] else (('%.1f亿' % r['mktcap_yi']) if r['mktcap_yi'] else '—')
        x_cls = 'surge-fire' if r['vol_surge_x'] >= 5.0 else 'surge-up'
        x_lbl = (('🔥%.1f倍' if r['vol_surge_x'] >= 5.0 else '⚡%.1f倍') % r['vol_surge_x']) + ('(折算)' if is_proxy else '')
        m_txt = ('<span class="res-tag">共振: %s</span>' % ','.join(r['model_tags'])) if r['model_tags'] else '<span class="sub">纯竞价异动</span>'
        day_r = ('<br><span class="sub">占昨全天%.1f%%</span>' % r['auc_day_ratio']) if r.get('auc_day_ratio') is not None else ''
        s_tr.append('<tr class="%s"><td>%d</td><td><b>%s</b></td><td class="mono">%s</td><td class="mono">%.2f</td>'
                    '<td class="mono">%s%%</td><td class="mono sub">%s%.0f万</td><td class="mono"><b>%.0f万</b>%s</td>'
                    '<td><span class="%s">%s</span></td><td>%s</td><td>%s</td><td>%d</td><td>%s</td></tr>'
                    % ('hi' if (r['model_tags'] or r['in_3080']) else 'mid', idx, r['name'], r['code'], r['open'],
                       arrow(r['gap']), '约' if is_proxy else '', r['yest_amt_wan'], r['today_amt_wan'], day_r,
                       x_cls, x_lbl, mc_txt, bp_td, r['zt20'], m_txt))
    if not s_tr:
        s_tr.append('<tr><td colspan="12" style="padding:20px;color:#6e7d8c">%s</td></tr>' % surge_res.get('note', '今日无符合条件的竞价隔日爆量标的'))

    tr = []
    for r in rows:
        cls = 'hi' if r['verdict'] == '重点关注' else ('mid' if r['verdict'] == '观察' else 'lo')
        ratio_txt = ('<br><span class="sub">占昨%.1f%%</span>' % r['auc_ratio']) if r['auc_ratio'] is not None else ''
        if r.get('auc_vol_x') is not None:
            ratio_txt += '<br><span class="sub">较昨竞%.1f倍</span>' % r['auc_vol_x']
        bt_txt = (('<b>%.1f%%</b> <span class="sub">(n=%d)</span>' % (r['bt_win'], r['bt_n'])) if r['bt_win'] is not None else '<span class="sub">积累中</span>')
        if r['bt_warn']:
            bt_txt += '<br><span class="warn-tag">%s</span>' % r['bt_warn']
        bp_obj = r.get('bp')
        bp_td = ('<b>%s</b><br><span class="sub">%s · MA5 %.2f</span>' % (r['bp_status'], bp_obj['buy_range_str'], bp_obj['ma5_next'])) if bp_obj else '—'
        tr.append('<tr class="%s"><td>%s</td><td class="mono">%s</td><td class="mono">%.2f</td><td class="mono">%s%%<br><span class="sub">%s</span></td>'
                  '<td class="mono">%.2f亿%s</td><td class="mono">%d</td><td>%s</td><td>%s</td><td class="sub">%s</td>'
                  '<td>%s</td><td class="sub">%s</td><td><b>%s</b>（%+d分）</td></tr>'
                  % (cls, r['name'], r['code'], r['open'], arrow(r['gap']), r['glab'], r['amt'], ratio_txt,
                     r['zt20'], bp_td, r['ind'], r['tasks'], bt_txt, r['bt_exit'], r['verdict'], r['sig']))
    if not tr:
        tr.append('<tr><td colspan="12" style="padding:24px;color:#8a99a8">当前尚未到 09:25 竞价落定时点（非盘前测试可加 --allow-stale）</td></tr>')

    html = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>集合竞价极速分析与隔日爆量选票_%s</title><style>
*{box-sizing:border-box;margin:0;padding:0}body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f4f6fa;color:#1c2c3f;padding:20px}
.wrap{max-width:1300px;margin:0 auto}.card{background:#fff;border-radius:14px;padding:24px;box-shadow:0 4px 20px rgba(20,40,70,.06);margin-bottom:18px}
h1{font-size:22px;color:#16233a}h2{font-size:16.5px;color:#16233a;margin-bottom:6px}.meta{color:#5a6b7c;margin:6px 0 14px;font-size:12.5px;line-height:1.65}
.table-scroll{overflow-x:auto}table{width:100%%;border-collapse:collapse;font-size:12.5px}
th,td{padding:9px 7px;text-align:center;border-bottom:1px solid #e8ecf1;white-space:nowrap}th{background:#16233a;color:#fff;font-weight:500}
.mono{font-family:monospace}.sub{color:#8a99a8;font-size:11px}
.warn-tag{display:inline-block;background:#fee2e2;color:#991b1b;font-size:10.5px;padding:1px 5px;border-radius:4px;font-weight:600}
.cap-tag{display:inline-block;background:#dbeafe;color:#1d4ed8;font-size:10.5px;padding:1px 5px;border-radius:4px;font-weight:700}
.res-tag{display:inline-block;background:#fef3c7;color:#92400e;font-size:11px;padding:2px 6px;border-radius:5px;font-weight:700}
.surge-fire{display:inline-block;background:#fee2e2;color:#b91c1c;padding:2px 7px;border-radius:6px;font-weight:700}
.surge-up{display:inline-block;background:#ffedd5;color:#c2410c;padding:2px 7px;border-radius:6px;font-weight:700}
tr.hi{background:#eaf7ef}tr.mid{background:#f8fbff}tr.lo{color:#9aa6b2}tr.hi b{color:#15803d}
</style></head><body><div class="wrap">
<div class="card"><h1>集合竞价极速分析 & 隔日爆量异动选票 · %s（耗时 %.1fs）</h1>
<div class="meta">09:25 全市场主板非 ST 竞价扫描 %d 只 · 客观竞价数据与历史统计，不构成买卖建议</div>
<h2>一、🔥 集合竞价「昨低今爆」异动选票（昨竞低量潜伏 → 今竞明显放量点火）</h2><div class="meta">%s</div>
<div class="table-scroll"><table><thead><tr><th>#</th><th>名称</th><th>代码</th><th>竞价开盘</th><th>高开幅度</th>
<th>昨日09:25竞价额</th><th>今日09:25竞价额</th><th>竞价放量倍数</th><th>总市值</th><th>买点区间对位</th><th>近20板</th><th>前日模型共振</th>
</tr></thead><tbody>%s</tbody></table></div></div>
<div class="card"><h2>二、🎯 前日策略精选池竞价跟踪（多源共振 + 30-80亿 + 高胜率埋伏，共 %d 只）</h2>
<div class="table-scroll"><table><thead><tr><th>名称</th><th>代码</th><th>竞价开盘</th><th>高开幅度</th><th>竞价额(占昨/较昨竞)</th>
<th>近20板</th><th>买点区间对位</th><th>行业</th><th>入选来源</th><th>同档T+1实证胜率</th><th>推荐T+1卖点</th><th>竞价结论</th></tr></thead>
<tbody>%s</tbody></table></div></div></div></body></html>""" % (
        tag, today_d, time.time() - t_start, len(quotes), surge_res.get('note', ''), ''.join(s_tr), len(rows), ''.join(tr))
    open('竞价分析_%s.html' % tag, 'w', encoding='utf-8').write(html)
    print('生成 竞价分析_%s.html | 竞价隔日爆量 %d 只 | 精选池跟踪 %d 只' % (tag, len(surge_res.get('rows') or []), len(rows)))


if __name__ == '__main__':
    main()
