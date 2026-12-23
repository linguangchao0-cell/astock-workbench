# -*- coding: utf-8 -*-
"""集合竞价全市场抢筹扫描 · 模型实时核验 · 前日选票重复着重标记（工作日 09:25:12~09:26 触发）。

核心能力（全市场 ~3150 只沪深主板非 ST 并发扫描，总耗时约 4~7 秒）：
  模块一【🔥 全市场集合竞价「主力抢筹」扫描 × 模型契合度 & 昨选重复着重榜】：
    1) 全市场抢筹识别（三通道并集 + 防诱多硬门槛）：
       - 排除一字涨停（不可买）、排除绿盘低开核按钮（<+0.5%）、排除极端顶死过热（>+7.5%）；
       - 通道A（占比强攻抢筹）：09:25 单笔竞价占昨全天 4 小时总成交 ≥5.0%（昨选重复票放宽至 ≥3.8%）；
       - 通道B（昨低今爆抢筹）：昨 09:25 竞价冷清(≤800万且占昨<2.5%) → 今竞价量与额同步放大 ≥3.0 倍；
       - 通道C（高换手/托单抢筹）：竞价换手率 ≥0.42%（或 ≥0.28% 且买一未成交抢筹托单 ≥ 卖一压单 1.8 倍且托单≥200万）。
    2) 双重模型契合检验 + 三级「着重号」视觉高亮：
       - 【★★ 特级着重 · 昨选重复】：与前一交易日选股池（★明日作战卡 / ①②③⑤⑥⑧⑩ / 沪放量 / 埋伏 / 潜力池）重复命中！
         整行金红双线高亮，名称挂「★★昨选重复」着重章，竞价开盘价加红金着重框与着重圆点（●价格●）；
       - 【★ 一级着重 · 今开符模型】：昨晚未出信号，但代入今早 09:25 开盘价后实时符合本系技术模型骨架（①绿柱趋势 / ②⑩零轴突破 /
         ③峰谷拐点 / ⑤板后弱转强 / ⑦平台均线粘合 / ⑧地量后点火），挂「★今开符模型」橙红章与价格着重框；
       - 【○ 普通异动 · 未符模型】：纯资金早盘抢筹但不符合本系技术形态，排在表尾作盘口风向观察，防盲目追高无结构脉冲股。

  模块二【🎯 昨晚作战卡 & 前日精选池 30 只竞价跟踪（双轨自动判卷）】：
    - 第一顺位置顶《明日实战浓缩作战卡》5~8 只双轨核心票，自动按「进攻轨/防守轨」亮灯判卷；若同时触发今早抢筹同样加挂着重号。

客观竞价量价数据与技术形态统计，不构成任何买卖建议。
"""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, ROUND_HALF_UP
import glob
import json
import os
import re
import socket
import statistics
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

MOMENTUM_HINTS = ('⑤', '⑥', '⑧', '首板', '反包', '地量', '放量', '埋伏', '进攻轨', 'T5', 'T6', 'T8', 'VS', 'HW')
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


def limit_up_px_10(prev_c):
    return float(Decimal(str(prev_c * 1.10)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def _safe_float(arr, idx, default=0.0):
    if idx < len(arr) and arr[idx] not in ('', None):
        try:
            return float(arr[idx])
        except Exception:
            return default
    return default


def parse_qt_raw(raw, today_compact, allow_stale=False):
    """解析腾讯批量实时接口，提取 09:25 竞价开盘价、竞价额、竞价换手率及买一/卖一未成交托压单。"""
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
        open_px = _safe_float(f, 5, 0.0) or (_safe_float(f, 3, 0.0) if allow_stale else 0.0)
        prev_px = _safe_float(f, 4, 0.0)
        vol_hand = _safe_float(f, 36, 0.0) or _safe_float(f, 6, 0.0)
        amt_wan = _safe_float(f, 37, 0.0)
        if amt_wan <= 0 and open_px > 0 and vol_hand > 0:
            amt_wan = round(open_px * vol_hand * 100.0 / 10000.0, 2)
        auc_turn = _safe_float(f, 38, 0.0)
        bid1_px = _safe_float(f, 9, 0.0)
        bid1_vol = _safe_float(f, 10, 0.0)
        ask1_vol = _safe_float(f, 20, 0.0)
        mc_yi = _safe_float(f, 45, 0.0) or None
        if mc_yi is not None:
            mc_yi = round(mc_yi, 1)
        gap_pct = ((open_px / prev_px - 1.0) * 100.0) if (open_px > 0 and prev_px > 0) else _safe_float(f, 32, 0.0)
        out[code] = dict(
            name=f[1].strip(), code=code, open=round(open_px, 2), prev=round(prev_px, 2),
            gap=round(gap_pct, 2), vol_hand=round(vol_hand, 1), amt_wan=round(amt_wan, 2),
            auc_turn=round(auc_turn, 3), bid1_px=bid1_px, bid1_vol=round(bid1_vol, 1),
            ask1_vol=round(ask1_vol, 1), mktcap_yi=mc_yi, ts=ts,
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


def load_all_yesterday_picks(today_d):
    """严格读取上一交易日（before_date=today_d）全套选股结果，零未来函数识别『前日重复票』。

    返回: dict { code6: {'in_battle': bool, 'battle_track': str, 'tags': [str, ...]} }
    """
    yest_map = {}

    def _rec(code_or_sym, tag_label, in_battle=False, b_track=''):
        c = clean_code(code_or_sym or '')
        if not c or len(c) != 6 or not c.isdigit():
            return
        entry = yest_map.setdefault(c, {'in_battle': False, 'has_news': False, 'inc_days': 0, 'inc_2nd': False, 'inc_hard_zt': False, 'news_themes': [], 'battle_track': '', 'tags': []})
        if in_battle:
            entry['in_battle'] = True
            entry['battle_track'] = b_track
        if tag_label and tag_label not in entry['tags']:
            entry['tags'].append(tag_label)

    # 1) 昨晚《明日实战浓缩作战卡》最高优核心池
    _bd, _bm, bp_fn = DU.latest_json('battle_plan', before_date=today_d)
    if bp_fn and os.path.exists(bp_fn):
        try:
            for r in json.load(open(bp_fn, encoding='utf-8')).get('picks') or []:
                trk = '进攻轨' if r.get('track') == 'ATTACK' else '防守轨'
                _rec(r.get('code') or r.get('symbol'), '★作战卡(%s)' % trk, in_battle=True, b_track=trk)
        except Exception:
            pass

    # 2) 前一交易日各净化单模型选股池（不含⑨负期望与⑦未确认原始池）
    MODEL_SPECS = [
        ('first_zt_pb',     'hits',  '⑤首板回踩'),
        ('reversal',        'hits',  '⑥深跌反包'),
        ('greentrend',      'hits',  '①绿柱趋势'),
        ('wave_descent',    'hits',  '③峰谷回落'),
        ('longgreen',       'hits',  '②零轴转红'),
        ('near_zero',       'hits',  '⑩贴零轴'),
        ('volume_surge_sh', 'hits',  '沪1.3x放量'),
        ('volume_surge_sz', 'hits',  '深1.3x放量'),
        ('dormant',         'hits',  '⑧地量放量'),
        ('oversold',        'items', '④超跌回踩'),
    ]
    # 定位基准上一交易日日期（确保只读最新那一天的选票，不把半个月前的旧票误算作“前一天重复”）
    anchor_prev_d, _ = DU.latest_date_across(['greentrend', 'wave_descent', 'daily_review'], directory=HERE)
    if anchor_prev_d and anchor_prev_d >= today_d:
        _pd_item = DU.latest_json('greentrend', before_date=today_d)
        anchor_prev_d = _pd_item[0]

    for pref, lkey, lbl in MODEL_SPECS:
        d_str, _mm, fn = DU.latest_json(pref, before_date=today_d)
        if not fn or not os.path.exists(fn):
            continue
        if anchor_prev_d and d_str != anchor_prev_d:
            continue
        try:
            items = json.load(open(fn, encoding='utf-8')).get(lkey) or []
            for h in items:
                if pref == 'reversal' and h.get('tier') and h.get('tier') != '核心档':
                    continue
                if pref in ('volume_surge_sh', 'volume_surge_sz') and not h.get('quality_ok', (h.get('chg') or 0) > 0):
                    continue
                _rec(h.get('symbol') or h.get('sym') or h.get('code'), lbl)
        except Exception:
            pass

    # 3) 前一交易日七窗口高胜率埋伏 & 涨停潜力池
    hd_str, _hmm, hw_fn = DU.latest_json('高胜率埋伏', before_date=today_d)
    if hw_fn and os.path.exists(hw_fn) and (not anchor_prev_d or hd_str == anchor_prev_d):
        try:
            hd = json.load(open(hw_fn, encoding='utf-8'))
            for pi in range(7):
                for h in hd.get('part%d' % pi) or []:
                    _rec(h.get('code'), '埋伏T+%d' % (pi + 1))
        except Exception:
            pass

    zd_str, _zmm, zp_fn = DU.latest_json('涨停潜力', before_date=today_d)
    if zp_fn and os.path.exists(zp_fn) and (not anchor_prev_d or zd_str == anchor_prev_d):
        try:
            zp = json.load(open(zp_fn, encoding='utf-8'))
            for grp_rows in (zp.get('groups') or {}).values():
                for r in grp_rows:
                    _rec(r.get('code') or r.get('sym'), '涨停潜力池')
        except Exception:
            pass

    # 4) 晚间/周末常态化《新闻联播×盘前催化预演》双共振库
    _rd, _rmm, reh_fn = DU.latest_json('rehearsal', before_date=today_d)
    if reh_fn and os.path.exists(reh_fn):
        try:
            cmap = json.load(open(reh_fn, encoding='utf-8')).get('catalyzed_map') or {}
            for c_k, c_info in cmap.items():
                ths = c_info.get('themes') or []
                if ths:
                    _rec(c_k, '📺联播:' + '/'.join(ths[:2]))
                    yest_map[clean_code(c_k)]['has_news'] = True
                    yest_map[clean_code(c_k)]['news_themes'] = ths
        except Exception:
            pass

    # 5) V3.3 近 6 日动态蓄势孵化留存活票池（捕捉选出后洗盘 2~6 天、今早 09:25 突然放量抢筹点火的跨日牛股！）
    _id, _imm, inc_fn = DU.latest_json('incubation', before_date=today_d)
    if inc_fn and os.path.exists(inc_fn):
        try:
            for r in json.load(open(inc_fn, encoding='utf-8')).get('active_pool') or []:
                c_k = clean_code(r.get('code') or r.get('symbol'))
                if c_k and r.get('stage') != 'BLOWN_CAUTION':
                    age_n = int(r.get('age_days') or 1) + 1
                    is_2w = (r.get('stage') in ('SECOND_WAVE', 'ZT_WASH_WATCH'))
                    is_hzt = bool(r.get('is_hard_zt_seed'))
                    _lbl_inc = ('🔥硬板断板回马枪蓄势' if (is_2w and is_hzt)
                                else ('🔁老票板后二波蓄势' if is_2w else ('⏳老票孵化第%d日' % age_n)))
                    _rec(c_k, _lbl_inc)
                    yest_map[c_k]['inc_days'] = max(yest_map[c_k].get('inc_days', 0), age_n)
                    if is_2w:
                        yest_map[c_k]['inc_2nd'] = True
                    if is_hzt:
                        yest_map[c_k]['inc_hard_zt'] = True
        except Exception:
            pass

    return yest_map


# ---------------- 09:25 实时模型契合度即时核验引擎 ----------------
def _calc_macd(closes):
    if not closes:
        return [], [], []
    a12, a26, a9 = 2.0 / 13.0, 2.0 / 27.0, 2.0 / 10.0
    e12 = e26 = closes[0]
    difs, deas, hists = [], [], []
    dea = 0.0
    for idx, c in enumerate(closes):
        if idx > 0:
            e12 = a12 * c + (1.0 - a12) * e12
            e26 = a26 * c + (1.0 - a26) * e26
        dif = e12 - e26
        dea = dif if idx == 0 else (a9 * dif + (1.0 - a9) * dea)
        difs.append(dif)
        deas.append(dea)
        hists.append((dif - dea) * 2.0)
    return difs, deas, hists


def check_live_models_at_open(kl, open_px, today_d):
    """代入截至昨收的真实日K序列 + 今早 09:25 竞价开盘价 open_px，核验是否实时符合本系技术模型。"""
    if not kl or open_px <= 0:
        return []
    hist_kl = [b for b in kl if b['day'][:10] < today_d]
    if len(hist_kl) < 25:
        return []

    closes_y = [float(b['close']) for b in hist_kl]
    highs_y = [float(b['high']) for b in hist_kl]
    lows_y = [float(b['low']) for b in hist_kl]
    vols_y = [float(b['volume']) for b in hist_kl]
    closes_now = closes_y + [float(open_px)]

    ma20_y = sum(closes_y[-20:]) / 20.0
    ma20_5ago = sum(closes_y[-25:-5]) / 20.0
    ma20_now = sum(closes_now[-20:]) / 20.0
    ma5_y = sum(closes_y[-5:]) / 5.0
    ma20_up = (ma20_now > ma20_5ago) and (open_px > ma20_now)

    _, _, h_y = _calc_macd(closes_y)
    _, _, h_now = _calc_macd(closes_now)

    gd_y = 0
    for v in reversed(h_y):
        if v < 0:
            gd_y += 1
        else:
            break

    matched = []

    # ① 绿柱 1-7 天上升趋势 + 今开拐头启动
    chg20_y = (closes_y[-1] / closes_y[-21] - 1.0) * 100.0 if len(closes_y) >= 21 else 0.0
    if 1 <= gd_y <= 7 and ma20_up and chg20_y <= 18.0 and (h_now[-1] > h_y[-1]):
        matched.append('①绿柱趋势启动')

    # ②/⑩ 横盘贴零轴今开突破
    if abs(chg20_y) <= 10.5 and open_px > ma20_now and ma20_now >= ma20_5ago * 0.998:
        if abs(h_y[-1]) <= 0.055 and (gd_y <= 10 or abs(h_now[-1]) <= 0.055):
            matched.append('②/⑩零轴突破')

    # ③ 近80日峰谷回落规律 CV<=0.70 企稳拐点
    if len(closes_y) >= 80 and ma20_up:
        ma60_now = sum(closes_now[-60:]) / 60.0
        ma60_5ago = sum(closes_y[-65:-5]) / 60.0
        if open_px > ma60_now and ma60_now > ma60_5ago:
            w = closes_y[-80:]
            pks, trs = [], []
            for i in range(2, len(w) - 2):
                if w[i] > w[i - 1] and w[i] > w[i - 2] and w[i] > w[i + 1] and w[i] > w[i + 2]:
                    pks.append(i)
                if w[i] < w[i - 1] and w[i] < w[i - 2] and w[i] < w[i + 1] and w[i] < w[i + 2]:
                    trs.append(i)
            if len(pks) >= 3 and len(trs) >= 3 and max(pks) > max(trs):
                segs = [min(t for t in trs if t > p) - p for p in pks if any(t > p for t in trs)]
                if len(segs) >= 2:
                    m_s = statistics.mean(segs)
                    cv = (statistics.stdev(segs) / m_s) if m_s > 0 else 99.0
                    tr_px = [w[t] for t in trs]
                    hh = len(tr_px) // 2
                    last_pk_px = w[max(pks)]
                    if cv <= 0.70 and statistics.mean(tr_px[hh:]) > statistics.mean(tr_px[:hh]):
                        if (closes_y[-1] / last_pk_px - 1.0) * 100.0 <= -3.0:
                            matched.append('③峰谷CV%.2f拐点' % cv)

    # ⑤ 首板后 1~2 日回踩不破底 + 今开抢筹弱转强
    n_y = len(closes_y)
    if n_y >= 25 and ma20_up:
        is_zt = [False] * n_y
        for k in range(1, n_y):
            is_zt[k] = closes_y[k] >= limit_up_px_10(closes_y[k - 1]) - 1e-6
        for back in (2, 3):  # n_y-2 (前日首板,昨日回踩) 或 n_y-3 (大前日首板,洗2日)
            z_idx = n_y - back
            if z_idx >= 20 and is_zt[z_idx] and not any(is_zt[z_idx - 20:z_idx]) and not any(is_zt[z_idx + 1:]):
                if min(lows_y[z_idx + 1:]) >= lows_y[z_idx] * 0.99:
                    matched.append('⑤首板回踩转强')
                    break

    # ⑦ 近60日均线粘合平台今开突破
    if len(closes_y) >= 60:
        c60 = closes_y[-60:]
        rng60 = (max(c60) - min(c60)) / min(c60) * 100.0 if min(c60) > 0 else 999.0
        glue = abs(ma5_y - ma20_y) / ma20_y * 100.0 if ma20_y > 0 else 99.0
        if rng60 <= 25.0 and glue <= 4.0 and open_px >= max(closes_y[-5:]):
            matched.append('⑦平台粘合突破')

    # ⑧ 昨日10日地量 + 近10日有板 + 今竞点火
    if len(vols_y) >= 22 and vols_y[-1] <= min(vols_y[-10:]):
        v20_avg = sum(vols_y[-21:-1]) / 20.0
        has_recent_zt = any(closes_y[k] >= limit_up_px_10(closes_y[k - 1]) - 1e-6 for k in range(max(1, n_y - 10), n_y))
        if v20_avg > 0 and (vols_y[-1] / v20_avg <= 0.75) and has_recent_zt:
            matched.append('⑧地量后点火')

    return matched



# ---------------- V3.5 新增：09:25 大盘指数 & 全主板竞价量能对比预警雷达 + 手头持仓实时预警 ----------------
INDEX_LIST = [
    ('sh000001', '上证指数'),
    ('sz399001', '深证成指'),
    ('sz399006', '创业板指'),
]


def fetch_indices_auction(today_compact, allow_stale=False):
    """拉取三大核心指数 09:25 竞价点位、跳空涨跌幅与竞价成交额（亿元）。"""
    url = 'https://qt.gtimg.cn/q=' + ','.join(s for s, _ in INDEX_LIST)
    out = {}
    for _ in range(3):
        try:
            req = urllib.request.Request(url, headers=QT_HEADERS)
            raw = urllib.request.urlopen(req, timeout=8).read().decode('gbk', 'ignore')
            if 'v_' in raw and '~' in raw:
                for line in raw.strip().split(';'):
                    m = re.search(r'v_(\w+)="(.*)"', line)
                    if not m:
                        continue
                    s_key = m.group(1).strip().lower()
                    f = m.group(2).split('~')
                    if len(f) < 38:
                        continue
                    ts = f[30].strip() if len(f) > 30 else ''
                    if ts[:8] != today_compact and not allow_stale:
                        continue
                    open_pt = _safe_float(f, 5, 0.0) or _safe_float(f, 3, 0.0)
                    prev_pt = _safe_float(f, 4, 0.0)
                    gap_pct = ((open_pt / prev_pt - 1.0) * 100.0) if (open_pt > 0 and prev_pt > 0) else _safe_float(f, 32, 0.0)
                    amt_yi = round(_safe_float(f, 37, 0.0) / 10000.0, 2)
                    out[s_key] = {
                        'symbol': s_key, 'name': f[1].strip(),
                        'open': round(open_pt, 2), 'prev': round(prev_pt, 2),
                        'gap': round(gap_pct, 2), 'amt_yi': amt_yi, 'ts': ts,
                    }
                break
        except Exception:
            time.sleep(0.3)
    return out


def load_prev_index_snap(today_d):
    for d_str, _mm, fp in reversed(DU.list_dated_jsons('auction_snap', max_date=today_d)):
        if d_str >= today_d:
            continue
        try:
            obj = json.load(open(fp, encoding='utf-8'))
            if obj.get('pure_auction') and len(obj.get('data') or {}) >= 300:
                idx_s = obj.get('index_snap') or {}
                prev_mb_yi = idx_s.get('mb_auc_yi')
                if not prev_mb_yi:
                    prev_mb_yi = round(sum(float(arr[3] or 0.0) for arr in (obj.get('data') or {}).values()) / 10000.0, 2)
                return d_str, idx_s, prev_mb_yi
        except Exception:
            continue
    return None, {}, None


def analyze_index_auction_radar(today_d, tag, quotes, is_pure_today_auc, universe, today_compact, allow_stale=False):
    """汇总三大指数与全沪深主板 09:25 集合竞价总成交额，对比昨日竞价量与昨全天成交基数，输出五态预警与仓位修正建议。"""
    snap_fn = 'auction_snap_%s.json' % tag
    saved_idx = {}
    if os.path.exists(snap_fn):
        try:
            sd = json.load(open(snap_fn, encoding='utf-8'))
            if sd.get('date') == today_d:
                saved_idx = sd.get('index_snap') or {}
        except Exception:
            pass

    bj_now = DU.bj_now()
    in_preopen = (9 * 60 + 25 <= bj_now.hour * 60 + bj_now.minute < 9 * 60 + 30)
    idx_quotes = saved_idx.get('indices') or {}
    if in_preopen or not idx_quotes:
        live_idx = fetch_indices_auction(today_compact, allow_stale=allow_stale)
        if live_idx:
            idx_quotes = live_idx

    active_qs = [q for q in quotes.values() if q.get('open', 0) > 0]
    mb_auc_yi = round(sum(float(q.get('amt_wan') or 0.0) for q in active_qs) / 10000.0, 2)
    mb_prev_day_yi = round(sum(float((u or {}).get('prev_amt_yi') or 0.0) for u in universe.values()), 1)

    up_cnt = sum(1 for q in active_qs if q['gap'] > 0.05)
    down_cnt = sum(1 for q in active_qs if q['gap'] < -0.05)
    flat_cnt = max(0, len(active_qs) - up_cnt - down_cnt)
    red_ratio = round(up_cnt * 100.0 / len(active_qs), 1) if active_qs else 50.0
    lu_open_cnt = sum(1 for q in active_qs if q['prev'] > 0 and q['open'] >= limit_up_px_10(q['prev']) - 1e-6)
    deep_drop_cnt = sum(1 for q in active_qs if q['gap'] <= -5.0)
    avg_mb_gap = round(sum(q['gap'] for q in active_qs) / len(active_qs), 2) if active_qs else 0.0

    sh_q = idx_quotes.get('sh000001') or {}
    sz_q = idx_quotes.get('sz399001') or {}
    ab_auc_yi = round((sh_q.get('amt_yi') or 0.0) + (sz_q.get('amt_yi') or 0.0), 2)

    prev_d, prev_idx_snap, prev_mb_yi = load_prev_index_snap(today_d)
    prev_ab_yi = prev_idx_snap.get('ab_auc_yi')

    vol_ratio_x = None
    vol_cmp_label = '待09:25盘前采样'
    auc_share_pct = round(mb_auc_yi / mb_prev_day_yi * 100.0, 2) if mb_prev_day_yi > 50 else None

    if is_pure_today_auc:
        if ab_auc_yi > 1.0 and prev_ab_yi and prev_ab_yi > 1.0:
            vol_ratio_x = round(ab_auc_yi / prev_ab_yi, 2)
            vol_cmp_label = '两市竞价较昨(%s %.1f亿) %.2f 倍' % (prev_d[5:], prev_ab_yi, vol_ratio_x)
        elif mb_auc_yi > 0.2 and prev_mb_yi and prev_mb_yi > 0.2:
            vol_ratio_x = round(mb_auc_yi / prev_mb_yi, 2)
            vol_cmp_label = '主板竞价较昨(%s %.2f亿) %.2f 倍' % (prev_d[5:], prev_mb_yi, vol_ratio_x)
        elif auc_share_pct is not None:
            vol_ratio_x = round(auc_share_pct / 0.85, 2)
            vol_cmp_label = '占昨主板全天成交 %.2f%%（常态约0.85%%，折算约 %.2f 倍）' % (auc_share_pct, vol_ratio_x)

    ref_gap = sh_q.get('gap') if sh_q.get('open') else avg_mb_gap

    if not is_pure_today_auc:
        level, badge = 'IDLE', '🕒 非 09:25~09:29 纯竞价采样时段'
        pos_mod = '维持昨晚作战卡基准总仓位，下一交易日 09:25:12 自动输出大盘竞价量比预警'
        advice = '当前展示最近一次快照或收盘静态对照；实盘交易日 09:25 撮合落定后将实时对比两市/主板竞价放缩量并给出早盘追涨或避险指令。'
    else:
        vx = vol_ratio_x if vol_ratio_x is not None else 1.0
        if ref_gap <= -0.30 and (vx >= 1.15 or deep_drop_cnt >= 15 or red_ratio <= 32.0):
            level = 'DANGER'
            badge = '🔴 放量低开·早盘恐慌分歧警报'
            pos_mod = '⚠️ 临时下调总仓位 1 档（早盘 09:30~09:45 暂停追涨买单）'
            advice = ('指数低开 %+.2f%% 且竞价量能放大（%s，红盘率仅 %.1f%%，深水≤-5%%核按钮 %d 家）：隔夜抛压集中涌出，'
                      '切忌开盘秒追高开票防补跌炸板；耐心等 09:45 首波恐慌宣泄企稳后，仅看逆势红盘抗跌龙头或三锚下沿极值低吸。'
                      % (ref_gap, vol_cmp_label, red_ratio, deep_drop_cnt))
        elif ref_gap >= 0.25 and vx >= 1.18 and red_ratio >= 56.0:
            if ref_gap >= 1.35 and vx >= 1.80:
                level = 'OVERHEAT'
                badge = '🟠 巨量大幅高开·防高开兑现冲高回落'
                pos_mod = '维持总仓上限 · 严禁追高超上限票（防量化高开砸盘）'
                advice = ('指数大幅高开 %+.2f%% 且竞价爆量（%s，红盘率 %.1f%%）：情绪一致偏热，A股大幅高开常伴随潜伏盘借利好兑现，'
                          '只做 09:25 已卡位前排的 ★★★ 着重核心票，凡开盘越过「🚫不追线」的后排跟风一律等分时回踩。'
                          % (ref_gap, vol_cmp_label, red_ratio))
            else:
                level = 'BULL_RESONANCE'
                badge = '🟢 放量高开·指数与情绪做多共振'
                pos_mod = '✅ 按作战卡计划正常上仓（主仓可配 20%~25%）'
                advice = ('指数温和放量高开 %+.2f%%（%s，主板红盘率 %.1f%%，涨停开盘 %d 家）：增量资金早盘进场积极，'
                          '重点聚焦下方表一置顶的 ★★★/★★ 着重抢筹股与进攻轨达标标的。'
                          % (ref_gap, vol_cmp_label, red_ratio, lu_open_cnt))
        elif ref_gap >= 0.25 and vx < 0.86:
            level = 'FAKE_GAP'
            badge = '⚠️ 缩量高开·防无量诱多冲高回落'
            pos_mod = '收紧追涨仓位（单票降 5% · 剔除无独立放量的后排股）'
            advice = ('指数虽高开 %+.2f%% 但竞价量能萎缩（%s）：缺乏增量买盘配合的指数高开易走“冲高回落”，'
                      '严禁盲目追涨普通跟风股，仅参与自身竞价独立倍量抢筹的前排核心或等回踩三锚买点低吸。'
                      % (ref_gap, vol_cmp_label))
        elif vx < 0.82:
            level = 'SHRINK_CHOP'
            badge = '🟡 竞价显著缩量·存量博弈电风扇轮动'
            pos_mod = '关闭普通突破追涨 · 仅留三锚双共振防守低吸（单票 ≤15%）'
            advice = ('今早竞价明显缩量（%s，指数 %+.2f%%，红盘率 %.1f%%）：场外资金观望浓厚，盘中易呈现快速轮动冲高回落，'
                      '减少早盘追高出手次数，优先在动态 5 日线 × 前板均价支撑带埋伏低吸。'
                      % (vol_cmp_label, ref_gap, red_ratio))
        else:
            level = 'NORMAL'
            badge = '🔵 平量常态开盘·轻指数重个股结构'
            pos_mod = '维持作战卡既定仓位红线 · 按分轨纪律正常执行'
            advice = ('指数窄幅开盘 %+.2f%%、竞价量能处于常态区间（%s，主板红盘率 %.1f%%）：大盘无系统性急跌风险亦无普涨推力，'
                      '赚钱效应集中于主线风口抱团，严格按下方个股着重等级与着重买卖点执行即可。'
                      % (ref_gap, vol_cmp_label, red_ratio))

    radar = {
        'is_pure_auction': is_pure_today_auc,
        'indices': idx_quotes,
        'ab_auc_yi': ab_auc_yi, 'mb_auc_yi': mb_auc_yi,
        'mb_prev_day_yi': mb_prev_day_yi, 'auc_share_pct': auc_share_pct,
        'prev_date': prev_d, 'prev_mb_yi': prev_mb_yi, 'prev_ab_yi': prev_ab_yi,
        'vol_ratio_x': vol_ratio_x, 'vol_cmp_label': vol_cmp_label,
        'red_ratio': red_ratio, 'up_cnt': up_cnt, 'down_cnt': down_cnt, 'flat_cnt': flat_cnt,
        'lu_open_cnt': lu_open_cnt, 'deep_drop_cnt': deep_drop_cnt,
        'avg_mb_gap': avg_mb_gap, 'level': level, 'badge': badge,
        'pos_mod': pos_mod, 'advice': advice,
    }

    if is_pure_today_auc and os.path.exists(snap_fn):
        try:
            sd = json.load(open(snap_fn, encoding='utf-8'))
            sd['index_snap'] = {
                'indices': idx_quotes, 'ab_auc_yi': ab_auc_yi, 'mb_auc_yi': mb_auc_yi,
                'red_ratio': red_ratio, 'lu_open_cnt': lu_open_cnt, 'deep_drop_cnt': deep_drop_cnt,
            }
            json.dump(sd, open(snap_fn, 'w', encoding='utf-8'), ensure_ascii=False)
        except Exception:
            pass

    return radar


def evaluate_holdings_at_auction(today_d, quotes, grab_code_set, prev_snap_data, is_pure_today_auc):
    """读取 my_holdings.json（如 002197 成本 8.636 仓位 15%），在 09:25 第一时间对比持仓止盈位与防守线输出实时开盘预警！"""
    try:
        import holdings_monitor as HM
    except Exception:
        return []
    cfg = HM.load_user_holdings_config()
    if not cfg:
        return []

    _hd, _hmm, hp_fn = DU.latest_json('holdings_plan', before_date=today_d)
    plan_by_code = {}
    if hp_fn and os.path.exists(hp_fn):
        try:
            for r in json.load(open(hp_fn, encoding='utf-8')).get('holdings') or []:
                plan_by_code[clean_code(r['code'])] = r
        except Exception:
            pass

    missing_syms = [h['symbol'] for h in cfg if h['code'] not in plan_by_code]
    if missing_syms:
        kl_map = BP.get_kline_map(missing_syms, target_d=None)
        ph_i = BP.detect_market_phase(today_d)
        for h in cfg:
            if h['code'] in plan_by_code:
                continue
            hist_kl = [b for b in (kl_map.get(h['symbol']) or []) if b['day'][:10] < today_d]
            if len(hist_kl) >= 10:
                plan_by_code[h['code']] = HM.diagnose_single_holding(h, hist_kl, {}, '—', [], ph_i)

    alerts = []
    for h in cfg:
        c = h['code']
        q = quotes.get(c)
        base = plan_by_code.get(c)
        if not q or q.get('open', 0) <= 0 or not base:
            continue
        open_px = q['open']
        gap = q['gap']
        cost = h['buy_price']
        live_pnl = round((open_px / cost - 1.0) * 100.0, 2)
        tp1, tp2 = base['tp1_px'], base['tp2_px']
        guard_px, guard_lbl = base['guard_px'], base['guard_lbl']
        ma5_n = base['ma5_next']
        in_grab = (c in grab_code_set)
        vol_x = None
        if is_pure_today_auc and prev_snap_data and c in prev_snap_data:
            vol_x = round(float(q['vol_hand'] or 0) / max(float(prev_snap_data[c][2] or 0), 100.0), 1)

        disp_nm = q.get('name') or base.get('name') or c
        l_factor = 1.05 if ('ST' in disp_nm.upper()) else (1.20 if c.startswith(('300', '301', '688', '689')) else 1.10)
        lim_px = float(Decimal(str((q['prev'] or open_px) * l_factor)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
        is_oneword_up = (q['prev'] > 0 and open_px >= lim_px - 1e-6)

        if is_oneword_up:
            act_cls, act_tag = 'ha-top', '🚀 一字涨停开盘·锁仓看封单'
            act_tip = '竞价封死涨停（浮盈 %+.2f%%），安心持有，仅在盘中巨量炸板无法回封时兑现。' % live_pnl
        elif open_px < guard_px:
            act_cls, act_tag = 'ha-cut', '🚨 竞价跌破防守线·警惕截断'
            act_tip = '今开 %.2f 已跌破预设【%s %.2f】（实时浮盈亏 %+.2f%%），开盘初段若5分钟内无法快速收回 %.2f 上方，按纪律执行止损/止盈截断！' % (
                open_px, guard_lbl, guard_px, live_pnl, guard_px)
        elif open_px >= tp1:
            act_cls, act_tag = 'ha-tp', '💰 竞价触达止盈区·分批锁利'
            act_tip = '今开 %.2f 已直接进入【止盈压力带 %.2f~%.2f】（浮盈 %+.2f%%），若早盘冲高不封板且破分时均线可先兑现 1/2 锁利！' % (
                open_px, tp1, tp2, live_pnl)
        elif in_grab or (gap >= 1.5 and (vol_x or 0) >= 2.5):
            act_cls, act_tag = 'ha-fire', '🔥 持仓股早盘抢筹·上移防守待冲高'
            act_tip = '今早竞价高开 %+.2f%% 获资金抢筹，上方第一压力/止盈看 【%.2f】，日内防守上移至动态5日线 %.2f。' % (
                gap, tp1, ma5_n)
        else:
            act_cls, act_tag = 'ha-norm', '⏳ 常态开盘·守线盯盘'
            act_tip = '今开 %.2f（%+.2f%%，浮盈亏 %+.2f%%），盘中冲高 【%.2f】 看承接锁利，下方严守 【%s %.2f】。' % (
                open_px, gap, live_pnl, tp1, guard_lbl, guard_px)

        alerts.append({
            'code': c, 'name': disp_nm,
            'pos_str': h['pos_str'], 'cost': cost, 'cost_str': HM.fmt_cost(cost),
            'open': open_px, 'gap': gap, 'live_pnl': live_pnl,
            'amt_wan': q.get('amt_wan', 0), 'vol_x': vol_x,
            'tp1': tp1, 'tp2': tp2, 'guard_px': guard_px, 'guard_lbl': guard_lbl,
            'ma5_next': ma5_n, 'act_cls': act_cls, 'act_tag': act_tag, 'act_tip': act_tip,
        })
    return alerts


def save_today_pure_auction_snap(today_d, tag, quotes):
    snap_fn = 'auction_snap_%s.json' % tag
    compact = {
        code: [q['open'], q['gap'], q['vol_hand'], q['amt_wan'], q.get('mktcap_yi'),
               q.get('auc_turn', 0.0), q.get('bid1_vol', 0.0), q.get('ask1_vol', 0.0)]
        for code, q in quotes.items() if q['open'] > 0 and q['vol_hand'] >= 0
    }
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
                aturn = arr[5] if len(arr) > 5 else 0.0
                b1v = arr[6] if len(arr) > 6 else 0.0
                a1v = arr[7] if len(arr) > 7 else 0.0
                prev_px = round(open_px / (1.0 + gap / 100.0), 2) if (1.0 + gap / 100.0) > 0 else open_px
                out[code] = dict(name='', code=code, open=open_px, prev=prev_px, gap=gap,
                                 vol_hand=vol_h, amt_wan=amt_w, auc_turn=aturn,
                                 bid1_px=open_px, bid1_vol=b1v, ask1_vol=a1v,
                                 mktcap_yi=mc, ts=today_d.replace('-', '') + '092530')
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


def screen_full_market_auction_grab(today_d, quotes, is_pure_today_auc, universe, yest_picks, sw_map, zt20_map, max_out=35):
    """全市场主板 09:25 集合竞价『抢筹』扫描 + 昨选重复着重标记 + 实时模型核验。"""
    prev_d, prev_data = load_prev_pure_auction_snap(today_d)
    if not is_pure_today_auc:
        return {
            'mode': 'WAIT_NEXT_PREOPEN', 'prev_date': prev_d, 'rows': [],
            'n_repeat': 0, 'n_live_model': 0, 'total_hit': 0,
            'note': '当前非 09:25~09:29 盘前竞价窗口（且今早尚未落盘纯竞价快照），为防止盘中累计成交量冒充竞价抢筹，下一交易日 09:25:12 将自动扫描全市场抢筹并标出着重号。',
        }

    raw_cands = []
    for code, q in quotes.items():
        u = universe.get(code)
        nm = (u or {}).get('name') or q.get('name') or ''
        if not is_valid_mainboard(code, nm):
            continue
        open_px, prev_px, gap = q['open'], q['prev'], q['gap']
        if open_px <= 0 or prev_px <= 0:
            continue
        # 1) 硬风控剔除：一字涨停排单买不进；绿盘低开(<+0.5%)属抛压核按钮；极端高开(>+7.5%)易高开低走大面
        if open_px >= limit_up_px_10(prev_px) - 1e-6:
            continue
        if not (0.5 <= gap <= 7.5):
            continue

        mc = q.get('mktcap_yi') or (u or {}).get('mktcap_yi')
        in_3080 = (mc is not None and 30.0 <= mc <= 80.0)
        is_leader_cap = (mc is not None and mc >= 100.0)
        prev_day_amt_yi = (u or {}).get('prev_amt_yi') or 0.0
        t_vol = float(q['vol_hand'] or 0.0)
        t_amt_wan = float(q['amt_wan'] or 0.0)
        auc_turn = float(q.get('auc_turn') or 0.0)
        bid1_vol = float(q.get('bid1_vol') or 0.0)
        ask1_vol = float(q.get('ask1_vol') or 0.0)

        yp = yest_picks.get(code)
        is_repeat = bool(yp and yp.get('tags'))

        # 最低真金白银竞价额门槛：昨选重复票 ≥500万，30-80亿弹性票 ≥750万，其余 ≥1100万
        min_amt_wan = 500.0 if is_repeat else (750.0 if in_3080 else 1100.0)
        if t_amt_wan < min_amt_wan:
            continue

        auc_day_ratio = ((t_amt_wan / 10000.0) / prev_day_amt_yi * 100.0) if prev_day_amt_yi > 0.05 else None

        # 对比昨日 09:25 竞价快照（若有）
        y_amt_wan, vol_surge_x, amt_surge_x = None, None, None
        if prev_data and code in prev_data:
            p_arr = prev_data[code]
            y_vol = float(p_arr[2] or 0.0)
            y_amt_wan = round(float(p_arr[3] or 0.0), 1)
            vol_surge_x = round(t_vol / max(y_vol, 100.0), 1)
            amt_surge_x = round(t_amt_wan / max(y_amt_wan, 15.0), 1)

        # 买一未成交抢筹托单强度 vs V3.8 卖一巨单压顶排雷（竞价净托压比 <0.35 且卖一压单 ≥300万）
        bid_unfilled_wan = round(open_px * bid1_vol * 100.0 / 10000.0, 1) if bid1_vol > 0 else 0.0
        ask_unfilled_wan = round(open_px * ask1_vol * 100.0 / 10000.0, 1) if ask1_vol > 0 else 0.0
        net_bid_ask_ratio = round(bid1_vol / (ask1_vol + 1.0), 2)
        strong_bid_wall = (bid1_vol >= max(ask1_vol * 1.8, 500.0) and bid_unfilled_wan >= 200.0)
        ask_wall_trap = bool(is_pure_today_auc and ask_unfilled_wan >= 300.0 and net_bid_ask_ratio < 0.35)

        # 三大抢筹触发通道核验
        grab_reasons = []
        # 通道A：高占昨比强攻抢筹（单笔竞价打出昨日全天4小时成交的 5%+；昨选重复票 3.8%+）
        ch_a_th = 3.8 if is_repeat else 5.0
        if auc_day_ratio is not None and auc_day_ratio >= ch_a_th and gap >= 0.8:
            grab_reasons.append('占昨%.1f%%强抢' % auc_day_ratio)

        # 通道B：昨低今爆隔日倍量抢筹
        if y_amt_wan is not None and y_amt_wan <= 800.0 and (vol_surge_x or 0) >= 3.0 and (amt_surge_x or 0) >= 3.0:
            if prev_day_amt_yi <= 0 or ((y_amt_wan / 10000.0) / prev_day_amt_yi * 100.0 < 2.5):
                if auc_day_ratio is None or auc_day_ratio >= 2.8:
                    grab_reasons.append('较昨竞%.1f倍爆量' % vol_surge_x)

        # 通道C：高竞价换手 / 买一强托单抢筹
        if (auc_turn >= 0.42 or (auc_turn >= 0.25 and strong_bid_wall)) and gap >= 1.0:
            if auc_day_ratio is None or auc_day_ratio >= 3.0:
                grab_reasons.append(('买一托单%.0f万' % bid_unfilled_wan) if strong_bid_wall else ('竞价高换手%.2f%%' % auc_turn))

        # 通道D：百亿容量中军大额抢筹（市值≥100亿大票全天成交基数大，单笔竞价≥5000万且占昨≥2.0%或较昨竞≥2.2倍即属机构/大游资点火风向）
        if is_leader_cap and t_amt_wan >= 5000.0 and 1.0 <= gap <= 6.8:
            if (auc_day_ratio is None or auc_day_ratio >= 2.0) or ((vol_surge_x or 0) >= 2.2):
                grab_reasons.append('中军巨额%.2f亿抢筹' % (t_amt_wan / 10000.0))

        if not grab_reasons:
            continue

        # 计算纯抢筹资金强度分（触发卖一巨单压顶时自动扣分降权）
        grab_power = (
            min(auc_day_ratio or 3.0, 20.0) * 1.5
            + min(vol_surge_x or 1.0, 15.0) * 1.2
            + (6.0 if strong_bid_wall else 0.0)
            + (6.0 if 1.2 <= gap <= 5.8 else 0.0)
            + (5.0 if in_3080 else 0.0)
            - (12.0 if ask_wall_trap else 0.0)
        )
        raw_cands.append({
            'code': code,
            'name': nm or code,
            'open': open_px,
            'prev': prev_px,
            'gap': gap,
            'today_amt_wan': round(t_amt_wan, 1),
            'yest_amt_wan': y_amt_wan,
            'vol_surge_x': vol_surge_x,
            'auc_day_ratio': round(auc_day_ratio, 1) if auc_day_ratio is not None else None,
            'auc_turn': round(auc_turn, 2),
            'bid_unfilled_wan': bid_unfilled_wan,
            'ask_unfilled_wan': ask_unfilled_wan,
            'net_bid_ask_ratio': net_bid_ask_ratio,
            'strong_bid_wall': strong_bid_wall,
            'ask_wall_trap': ask_wall_trap,
            'grab_reasons': grab_reasons,
            'mktcap_yi': mc,
            'in_3080': in_3080,
            'is_leader_cap': is_leader_cap,
            'zt20': zt20_map.get(code, 0),
            'ind': sw_map.get(sym(code), '—'),
            'is_repeat': is_repeat,
            'in_battle': bool(yp and yp.get('in_battle')),
            'has_news': bool(yp and yp.get('has_news')),
            'inc_days': int((yp or {}).get('inc_days') or 0),
            'inc_2nd': bool(yp and yp.get('inc_2nd')),
            'inc_hard_zt': bool(yp and yp.get('inc_hard_zt')),
            'yest_tags': (yp or {}).get('tags') or [],
            'grab_power': round(grab_power, 2),
        })

    # V3.8 统计今早 09:25 板块竞价联动合力（同一申万二级行业 >=2 只主板股票同步抢筹）
    from collections import defaultdict as _dd
    sec_stats = _dd(lambda: {'cnt': 0, 'amt_wan': 0.0, 'has_leader': False, 'names': []})
    for r in raw_cands:
        ind_v = r.get('ind') or ''
        if ind_v and ind_v not in ('—', '未知'):
            st_slot = sec_stats[ind_v]
            st_slot['cnt'] += 1
            st_slot['amt_wan'] += float(r.get('today_amt_wan') or 0.0)
            if r.get('is_leader_cap'):
                st_slot['has_leader'] = True
            if len(st_slot['names']) < 3:
                st_slot['names'].append(r['name'])

    hot_sectors = []
    for ind_k, st_v in sorted(sec_stats.items(), key=lambda kv: (-kv[1]['cnt'], -kv[1]['amt_wan'])):
        if st_v['cnt'] >= 2:
            hot_sectors.append({
                'industry': ind_k, 'count': st_v['cnt'],
                'amt_yi': round(st_v['amt_wan'] / 10000.0, 2),
                'has_leader': st_v['has_leader'], 'sample_names': st_v['names'],
            })

    for r in raw_cands:
        st_v = sec_stats.get(r.get('ind') or '')
        if st_v and st_v['cnt'] >= 2:
            r['sector_resonance'] = st_v['cnt']
            r['sector_has_leader'] = st_v['has_leader']
            r['sector_tag'] = '🔥板块合力:%s×%d只%s' % (
                r['ind'], st_v['cnt'], '·含中军' if st_v['has_leader'] else '')
            r['grab_power'] = round(
                r['grab_power'] + (15.0 if st_v['has_leader'] else 10.0) + min(st_v['cnt'] - 2, 4) * 2.0, 2)
        else:
            r['sector_resonance'] = 0
            r['sector_has_leader'] = False
            r['sector_tag'] = ''

    raw_cands.sort(key=lambda r: (0 if r['is_repeat'] else 1, 0 if not r.get('ask_wall_trap') else 1, 0 if r['in_3080'] else 1, -r['grab_power']))
    inspect_pool = raw_cands[:75]

    if inspect_pool:
        sym_list = [sym(r['code']) for r in inspect_pool]
        kl_map = BP.get_kline_map(sym_list, target_d=None)
        for r in inspect_pool:
            s = sym(r['code'])
            kl = kl_map.get(s)
            # 核验截至昨收日K + 今早09:25开盘价是否符合本系技术模型
            live_m = check_live_models_at_open(kl, r['open'], today_d) if kl else []
            r['live_models'] = live_m

            # 严格以截至昨收的历史K线计算参考买点区间（剔除若存在今日bar的干扰）
            hist_kl = [b for b in (kl or []) if b['day'][:10] < today_d]
            bp = BP.calc_stock_buy_point(s, hist_kl, run_d=None, primary_task='T5') if len(hist_kl) >= 20 else None
            r['bp'] = bp
            if bp:
                if bp['buy_lo'] <= r['open'] <= bp['buy_hi']:
                    r['bp_status'] = '🎯落入三锚买点区'
                elif r['open'] <= bp['chase_max']:
                    r['bp_status'] = '⚡突破承接带(未超上限)'
                else:
                    r['bp_status'] = '⚠️略超追高线·看换手'
            else:
                r['bp_status'] = '—'

            # 确定三级「着重号」等级：2=★★特级着重(昨选重复+今竞抢筹)，1=★一级着重(今开实时符模型)，0=○纯资金抢筹
            if r['is_repeat']:
                r['emphasis_tier'] = 2
                if r.get('has_news'):
                    r['emphasis_badge'] = '★★★ 皇牌着重·联播风口+昨选抢筹'
                elif r.get('in_battle'):
                    r['emphasis_badge'] = '★★★ 王牌着重·作战卡重复'
                elif r.get('inc_2nd') and r.get('inc_hard_zt'):
                    r['emphasis_badge'] = '★★ 特级着重·硬板回马枪点火'
                elif r.get('inc_2nd'):
                    r['emphasis_badge'] = '★★ 特级着重·老票板后二波点火'
                elif (r.get('inc_days') or 0) >= 2:
                    r['emphasis_badge'] = '★★ 特级着重·老票孵化%d日点火' % r['inc_days']
                else:
                    r['emphasis_badge'] = '★★ 特级着重·昨选重复'
            elif live_m:
                r['emphasis_tier'] = 1
                r['emphasis_badge'] = '★ 一级着重·今开符模型'
            else:
                r['emphasis_tier'] = 0
                r['emphasis_badge'] = '○ 纯抢筹·未符模型'

    # 最终排序：作战卡重复 -> 前日模型重复(★★) -> 今开实时符模型(★) -> 30-80亿核心市值 -> 抢筹资金强度分
    inspect_pool.sort(key=lambda r: (
        -r.get('emphasis_tier', 0),
        0 if not r.get('ask_wall_trap') else 1,
        0 if r.get('has_news') else 1,
        0 if r.get('in_battle') else 1,
        0 if (r.get('sector_resonance') or 0) >= 2 else 1,
        0 if r['in_3080'] else 1,
        -r['grab_power'],
        -r['today_amt_wan'],
    ))
    top_rows = []
    pure_leader_cnt = 0
    for r in inspect_pool:
        if r.get('is_leader_cap') and r.get('emphasis_tier', 0) == 0:
            if pure_leader_cnt >= 4:
                continue
            pure_leader_cnt += 1
        top_rows.append(r)
        if len(top_rows) >= max_out:
            break
    n_rep = sum(1 for r in inspect_pool if r.get('emphasis_tier') == 2)
    n_live = sum(1 for r in inspect_pool if r.get('emphasis_tier') == 1)

    mode = 'EXACT_2DAY_GRAB' if prev_data else 'FIRST_DAY_GRAB'
    sec_banner = ''
    if hot_sectors:
        s_chips = ' 、 '.join(
            '<b style="color:#b91c1c">%s(%d只%s·%.2f亿)</b>'
            % (hs['industry'], hs['count'], '含中军' if hs['has_leader'] else '抢筹', hs['amt_yi'])
            for hs in hot_sectors[:4]
        )
        sec_banner = '<br>🔥 <b>今早 09:25 板块竞价合力主线：</b>' + s_chips
    n_traps = sum(1 for r in top_rows if r.get('ask_wall_trap'))
    trap_txt = (' ｜ ⚠️ 已标出卖一巨单压顶隐患 <b>%d</b> 只' % n_traps) if n_traps else ''
    note = (
        '全市场主板共扫出 <b>%d</b> 只早盘真金白银抢筹股 ｜ 其中 <b style="color:#b91c1c">★★前日选票重复着重 %d 只</b>、'
        '<b style="color:#c2410c">★今开实时符模型 %d 只</b>%s（表内展示前 %d 只；红底金边 + <code>●价格●</code> 圆点着重号＝本系策略与主力早盘抢筹双重确认）%s'
        % (len(raw_cands), n_rep, n_live, trap_txt, len(top_rows), sec_banner)
    )
    return {
        'mode': mode, 'prev_date': prev_d, 'note': note,
        'total_hit': len(raw_cands), 'n_repeat': n_rep, 'n_live_model': n_live,
        'hot_sectors': hot_sectors,
        'rows': top_rows,
    }


def gap_band_info(g, open_px, prev_px):
    if prev_px > 0 and open_px >= limit_up_px_10(prev_px) - 1e-6:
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


def build_dynamic_codes(today_d, max_n=30):
    """构建前日策略精选跟踪池（严格使用 before_date=today_d 防跨日串数）。"""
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

    # 第一顺位：昨晚《明日实战浓缩作战卡》双轨核心票
    _bd, _bmm, bp_fn = DU.latest_json('battle_plan', before_date=today_d)
    if bp_fn and os.path.exists(bp_fn):
        try:
            for r in json.load(open(bp_fn, encoding='utf-8')).get('picks') or []:
                tk_tag = '★作战卡·进攻轨' if r.get('track') == 'ATTACK' else '★作战卡·防守轨'
                add(r.get('code') or r.get('symbol'), r.get('name', ''), [tk_tag] + (r.get('labels') or [])[:2])
        except Exception:
            pass

    # 第二顺位：前日多模型共振（n_overlap >= 2，30-80亿优先）
    _d, _mm, co_fn = DU.latest_json('cross_overlap', before_date=today_d)
    if co_fn and os.path.exists(co_fn):
        co_rows = [r for r in json.load(open(co_fn, encoding='utf-8')).get('rows', []) if r.get('n_overlap', 0) >= 2]
        co_rows.sort(key=lambda r: (0 if (r.get('mktcap_yi') is not None and 30.0 <= r['mktcap_yi'] <= 80.0) else 1,
                                    -(r.get('n_overlap') or 0), -(r.get('amount_yi') or 0)))
        for r in co_rows:
            add(r.get('code') or r.get('symbol'), r.get('name', ''), r.get('labels'))
            if len(codes) >= max_n: break

    # 第三顺位：全选票 30-80 亿汇总
    if len(codes) < max_n:
        _d, _mm, ap_fn = DU.latest_json('all_picks_3080', before_date=today_d)
        if ap_fn and os.path.exists(ap_fn):
            for r in json.load(open(ap_fn, encoding='utf-8')).get('rows', []):
                add(r.get('code') or r.get('symbol'), r.get('name', ''), r.get('labels'))
                if len(codes) >= max_n: break

    # 第四顺位：七窗口高胜率埋伏
    if len(codes) < max_n:
        _d, _mm, hw_fn = DU.latest_json('高胜率埋伏', before_date=today_d)
        if hw_fn and os.path.exists(hw_fn):
            hw = json.load(open(hw_fn, encoding='utf-8'))
            for pi in range(7):
                for r in hw.get('part%d' % pi, []) or []:
                    add(r.get('code'), r.get('name', ''), ['埋伏T%d' % (pi + 1)])
                    if len(codes) >= max_n: break

    # 第五顺位：主模型 30-80 亿兜底
    if len(codes) < max_n:
        for pref, lbl in (('wave_descent', '③峰谷'), ('greentrend', '①绿柱'), ('longgreen', '②转红')):
            _d, _mm, fn = DU.latest_json(pref, before_date=today_d)
            if fn and os.path.exists(fn):
                hits = sorted(json.load(open(fn, encoding='utf-8')).get('hits', []),
                              key=lambda r: (0 if 30.0 <= (r.get('mktcap_yi') or 0) <= 80.0 else 1, -(r.get('amount_yi') or 0)))
                for r in hits[:15]:
                    add(r.get('symbol'), r.get('name', ''), [lbl])
                    if len(codes) >= max_n: break
    return codes[:max_n], meta_map


def build_zt20_and_sw(today_d):
    zt = {}
    for _d, _mm, f in DU.list_dated_jsons('daily_limitup', before_date=today_d)[-20:]:
        try:
            for x in json.load(open(f, encoding='utf-8')).get('hits', []):
                c = str(x.get('code', ''))
                zt[c] = zt.get(c, 0) + 1
        except Exception:
            pass
    sw = json.load(open('sw_industry_cache.json', encoding='utf-8')) if os.path.exists('sw_industry_cache.json') else {}
    return zt, sw


def ensure_static(today_d, tag, zt_map, sw_map):
    path = 'preopen_watch_%s.json' % tag
    codes, meta_map = build_dynamic_codes(today_d, max_n=30)
    hq_files = sorted(glob.glob('hq_cache_*.json'))
    hq = json.load(open(hq_files[-1], encoding='utf-8')) if hq_files else {}

    kl_map = BP.get_kline_map([sym(c) for c in codes], target_d=None) if codes else {}
    rows = []
    for c in codes:
        s, q, m = sym(c), hq.get(sym(c), {}), meta_map.get(c, {})
        hist_kl = [b for b in (kl_map.get(s) or []) if b['day'][:10] < today_d]
        pk = 'T5' if infer_family(m.get('tasks')) == 'MOMENTUM' else 'T1'
        bp = BP.calc_stock_buy_point(s, hist_kl, run_d=None, primary_task=pk) if len(hist_kl) >= 20 else None
        rows.append(dict(code=c, name=m.get('name') or q.get('name') or c, cap=q.get('mktcap_yi'),
                         turn=q.get('turn') or 0.0, amt=q.get('amount_yi'), chg16=q.get('chg'),
                         ind=sw_map.get(s, '—'), zt20=zt_map.get(c, 0),
                         tasks=sorted(m.get('tasks') or []), bp=bp))
    json.dump(rows, open(path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    return rows


def fmt_emphasis_price(px, tier):
    """对昨选重复(tier=2)或今开实时符模型(tier=1)的抢筹股价格加挂醒目『着重号』样式。"""
    if tier == 2:
        return '<span class="px-emp-top" title="特级着重价格：昨选重复+今早主力竞价抢筹">● %.2f ●</span>' % px
    if tier == 1:
        return '<span class="px-emp-mid" title="一级着重价格：今早竞价抢筹且实时符合模型">• %.2f •</span>' % px
    return '<span class="mono">%.2f</span>' % px


def main():
    t_start = time.time()
    allow_stale = '--allow-stale' in sys.argv
    today_d = DU.bj_today_str('%Y-%m-%d')
    for a in sys.argv[1:]:
        if a.startswith('--date='):
            today_d = DU.resolve_mmdd(a[len('--date='):])
    tag, today_compact = DU.mmdd_of(today_d), today_d.replace('-', '')

    zt_map, sw_map = build_zt20_and_sw(today_d)
    static_list = ensure_static(today_d, tag, zt_map, sw_map)
    static = {r['code']: r for r in static_list}
    bt_data = load_t1_bt()
    universe = load_mainboard_universe()
    yest_picks = load_all_yesterday_picks(today_d)
    held_codes_extra = []
    try:
        import holdings_monitor as _HM
        held_codes_extra = [h['code'] for h in _HM.load_user_holdings_config()]
    except Exception:
        pass
    all_pull_codes = list(dict.fromkeys(held_codes_extra + list(static.keys()) + list(universe.keys())))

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

    # 模块一：全市场主板「主力抢筹」扫描 + 模型契合核验 + 前日重复着重标记
    grab_res = screen_full_market_auction_grab(
        today_d, quotes, is_pure_today_auc, universe, yest_picks, sw_map, zt_map, max_out=35
    )
    grab_code_set = {r['code'] for r in (grab_res.get('rows') or [])}
    hot_sec_map = {hs['industry']: hs['count'] for hs in (grab_res.get('hot_sectors') or [])}
    _pd, prev_snap_data = load_prev_pure_auction_snap(today_d)
    index_radar = analyze_index_auction_radar(
        today_d, tag, quotes, is_pure_today_auc, universe, today_compact, allow_stale=allow_stale
    )
    holding_alerts = evaluate_holdings_at_auction(
        today_d, quotes, grab_code_set, prev_snap_data, is_pure_today_auc
    )
    mkt_phase = BP.detect_market_phase(today_d)
    eff_phase_code = ('DEFENSE' if index_radar.get('level') == 'DANGER' else mkt_phase['phase_code'])

    # 模块二：昨晚作战卡 & 前日策略精选池 30 只竞价跟踪
    rows = []
    for code, stt in static.items():
        q = quotes.get(code)
        if not q or q['open'] <= 0:
            continue
        amt_yi = q['amt_wan'] / 10000.0
        g_lab, g_sc, band_id = gap_band_info(q['gap'], q['open'], q['prev'])
        a_sc, auc_ratio = amt_score_dual(amt_yi, stt.get('amt')) if is_pure_today_auc else (0, None)
        z_sc = 1 if stt['zt20'] >= 3 else (-1 if stt['zt20'] == 0 else 0)
        bt_hint = lookup_bt_hint(bt_data, infer_family(stt.get('tasks')), band_id, stt['zt20'])

        y_auc_wan = round(float(prev_snap_data[code][3] or 0), 1) if (is_pure_today_auc and prev_snap_data and code in prev_snap_data) else None
        auc_vol_x = round(q['vol_hand'] / max(float(prev_snap_data[code][2] or 0), 100.0), 1) if y_auc_wan is not None else None
        in_grab = (code in grab_code_set)

        bp = stt.get('bp')
        bp_status, bp_adj = '—', 0
        if bp:
            if bp['buy_lo'] <= q['open'] <= bp['buy_hi']: bp_status, bp_adj = '🎯落入买点区', 1
            elif q['open'] > bp['chase_max']: bp_status, bp_adj = '⚠️超追高上限', -1
            elif q['open'] < bp['stop_px']: bp_status, bp_adj = '🛑破防守位', -2
            elif q['open'] > bp['buy_hi']: bp_status = '⚡高于买点·等回踩'
            else: bp_status = '👀低于买点·看承接'

        ask_w_wan2 = round(q['open'] * float(q.get('ask1_vol') or 0) * 100.0 / 10000.0, 1)
        net_ba2 = round(float(q.get('bid1_vol') or 0) / (float(q.get('ask1_vol') or 0) + 1.0), 2)
        ask_trap2 = bool(is_pure_today_auc and ask_w_wan2 >= 300.0 and net_ba2 < 0.35)
        sec_res_n2 = hot_sec_map.get(stt['ind'], 0)

        emp_adj = bp_adj - (1 if bt_hint.get('warn') else 0) + (1 if ((bt_hint.get('win') or 0) >= 58.0 and (bt_hint.get('n') or 0) >= 8) else 0)
        if in_grab or (auc_vol_x is not None and auc_vol_x >= 3.0 and (y_auc_wan or 0) <= 800 and 0.5 <= q['gap'] <= 7.2):
            emp_adj += 1
        if sec_res_n2 >= 2:
            emp_adj += 1
        if ask_trap2:
            emp_adj -= 2

        tasks_str = ','.join(stt['tasks'])
        is_bp_atk = ('作战卡·进攻轨' in tasks_str)
        is_bp_def = ('作战卡·防守轨' in tasks_str)
        if is_bp_atk:
            emp_adj += 1
        sig = g_sc + a_sc + z_sc + emp_adj
        if band_id in ('ONEWORD', 'DEEP_LOW'):
            verdict = '放弃/证伪'
        elif ask_trap2:
            verdict = '⚠️卖一压单%.0f万·勿秒追' % ask_w_wan2
        elif is_bp_atk:
            if 1.0 <= q['gap'] <= 6.0 and (a_sc >= 1 or in_grab or (auc_vol_x or 0) >= 3.0):
                verdict = '✅进攻轨抢筹达标' if in_grab else '✅进攻轨达标'
            elif q['gap'] < -1.5:
                verdict = '❌弱转强证伪'
            else:
                verdict = '⚡进攻看分时'
        elif is_bp_def:
            if bp and q['open'] < bp['stop_px']:
                verdict = '🛑破位放弃'
            elif q['gap'] > 3.0:
                verdict = '⚠️高开不追·等回踩'
            else:
                verdict = '🎯防守挂低吸'
        else:
            verdict = '重点关注' if sig >= 3 else ('观察' if sig >= 1 else '谨慎')

        rows.append(dict(
            name=stt['name'] if stt['name'] != code else (q.get('name') or code),
            code=code, open=q['open'], gap=q['gap'], glab=g_lab, band_id=band_id,
            amt=amt_yi, auc_vol_x=auc_vol_x, auc_ratio=round(auc_ratio, 1) if auc_ratio is not None else None,
            in_grab=in_grab, zt20=stt['zt20'], turn=stt['turn'] or 0.0, ind=stt['ind'],
            tasks=tasks_str or '动态选票池',
            bt_win=bt_hint.get('win'), bt_n=bt_hint.get('n', 0), bt_exit=bt_hint.get('exit'),
            bt_warn=bt_hint.get('warn', ''), ask_trap=ask_trap2, ask_wan=ask_w_wan2, sec_res=sec_res_n2, bp=bp, bp_status=bp_status, sig=sig, verdict=verdict))
    rows.sort(key=lambda r: (0 if r['in_grab'] else 1, -r['sig'], -r['amt']))

    json.dump({
        'date': today_d, 'date_compact': today_compact, 'pure_auction': is_pure_today_auc,
        'index_radar': index_radar,
        'holding_alerts': holding_alerts,
        'n': len(rows), 'rows': rows,
        'auction_grab': grab_res,
        'auction_surge': grab_res,
    }, open('竞价分析_%s.json' % tag, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

    arrow = lambda v: ('+' if v >= 0 else '') + '%.2f' % v

    # 渲染表一：全市场集合竞价「主力抢筹」× 模型契合度 & 昨选重复着重榜
    g_tr = []
    for idx, r in enumerate(grab_res.get('rows') or [], 1):
        tier = r.get('emphasis_tier', 0)
        row_cls = 'emp-top' if tier == 2 else ('emp-mid' if tier == 1 else 'mid')
        badge_cls = 'b-top' if tier == 2 else ('b-mid' if tier == 1 else 'b-plain')

        px_html = fmt_emphasis_price(r['open'], tier)
        nm_html = ('<b class="nm-emp">%s</b>' % r['name']) if tier >= 1 else ('<b>%s</b>' % r['name'])
        if r['in_3080']:
            nm_html += ' <span class="cap-tag">30-80亿</span>'
        elif r.get('is_leader_cap'):
            nm_html += ' <span class="leader-tag">🏛️容量中军</span>'

        # 抢筹特征列 + 板块竞价合力 + 卖一巨单压顶排雷
        g_tags = ' · '.join(r.get('grab_reasons') or [])
        y_sub = ('昨竞%.0f万 → ' % r['yest_amt_wan']) if r.get('yest_amt_wan') is not None else ''
        extra_chips = ''
        if r.get('sector_tag'):
            extra_chips += '<br><span class="sec-res-chip">%s</span>' % r['sector_tag']
        if r.get('ask_wall_trap'):
            extra_chips += '<br><span class="warn-tag">⚠️卖一压单%.0f万未清(托压比%.2f)·勿秒追</span>' % (
                r.get('ask_unfilled_wan', 0), r.get('net_bid_ask_ratio', 0))
        amt_html = '<b>%.0f万</b><br><span class="sub">%s%s</span>%s' % (r['today_amt_wan'], y_sub, g_tags, extra_chips)

        # 模型契合 & 昨选重复明细列
        m_parts = []
        if r.get('yest_tags'):
            m_parts.append('<span class="rep-chip">昨选重复: %s</span>' % ' + '.join(r['yest_tags'][:3]))
        if r.get('live_models'):
            m_parts.append('<span class="live-chip">今开实时符: %s</span>' % ' + '.join(r['live_models'][:2]))
        if not m_parts:
            m_parts.append('<span class="sub">无本系模型支撑（仅观察）</span>')
        model_td = '<br>'.join(m_parts)

        bp_obj = r.get('bp')
        if bp_obj:
            can_act = (tier >= 1) and (r['open'] <= bp_obj['chase_max']) and (not r.get('ask_wall_trap'))
            tplan = BP.calc_trade_plan(bp_obj, entry_px=r['open'], phase_code=eff_phase_code,
                                       is_core=(tier == 2), actionable=can_act)
            pos_lbl = tplan['single_pos'] if can_act else ('0%~10% 等卖一压单消化' if (tier >= 1 and r.get('ask_wall_trap')) else ('0% 超上限勿追' if tier >= 1 else '0% 仅观风向'))
            pos_c = 'pos-live-ok' if can_act else 'pos-live-no'
            bp_td = (
                '<b>%s</b> <span class="%s">● 仓位 %s ●</span><br>'
                '<span class="buy-live">【买】%s (🚫不追&gt;%.2f)</span><br>'
                '<span class="tp-live">【止盈】%s</span> · <span class="sl-live">【止损】D2&lt;%.2f / 防%.2f</span>'
                % (r['bp_status'], pos_c, pos_lbl, bp_obj['buy_range_str'], bp_obj['chase_max'],
                   tplan['tp_range_str'], tplan['d2_cut_px'], bp_obj['stop_px'])
            )
        else:
            bp_td = '<span class="sub">—</span>'

        mc_txt = ('<b>%.1f亿</b>' % r['mktcap_yi']) if r['in_3080'] else (('%.1f亿' % r['mktcap_yi']) if r['mktcap_yi'] else '—')
        g_tr.append(
            '<tr class="%s"><td>%d</td>'
            '<td><span class="%s">%s</span></td>'
            '<td class="tl">%s<br><span class="mono sub">%s · %s</span></td>'
            '<td>%s<br><span class="mono %s">%s%%</span></td>'
            '<td class="tl">%s</td>'
            '<td class="tl">%s</td>'
            '<td class="tl">%s</td>'
            '<td>%s<br><span class="sub">近20板:%d</span></td></tr>'
            % (row_cls, idx, badge_cls, r['emphasis_badge'],
               nm_html, r['code'], r['ind'],
               px_html, 'up' if r['gap'] > 0 else '', arrow(r['gap']),
               amt_html, model_td, bp_td, mc_txt, r['zt20'])
        )
    if not g_tr:
        g_tr.append('<tr><td colspan="8" style="padding:20px;color:#6e7d8c">%s</td></tr>' % grab_res.get('note', '今日无符合条件的竞价抢筹标的'))

    # 渲染表二：昨晚作战卡 & 前日策略精选池 30 只竞价跟踪
    tr = []
    for r in rows:
        cls = 'emp-top' if r['in_grab'] else ('hi' if ('重点关注' in r['verdict'] or '✅' in r['verdict'] or '🎯' in r['verdict'])
               else ('lo' if ('放弃' in r['verdict'] or '❌' in r['verdict'] or '🛑' in r['verdict']) else 'mid'))
        ratio_txt = ('<br><span class="sub">占昨%.1f%%</span>' % r['auc_ratio']) if r['auc_ratio'] is not None else ''
        if r.get('auc_vol_x') is not None:
            ratio_txt += '<br><span class="sub">较昨竞%.1f倍</span>' % r['auc_vol_x']
        bt_txt = (('<b>%.1f%%</b> <span class="sub">(n=%d)</span>' % (r['bt_win'], r['bt_n'])) if r['bt_win'] is not None else '<span class="sub">积累中</span>')
        if r['bt_warn']:
            bt_txt += '<br><span class="warn-tag">%s</span>' % r['bt_warn']
        bp_obj = r.get('bp')
        if bp_obj:
            can_act2 = ('放弃' not in r['verdict'] and '❌' not in r['verdict'] and '🛑' not in r['verdict'] and r['open'] <= bp_obj['chase_max'])
            ref_entry = r['open'] if ('进攻' in r['verdict'] or r['in_grab']) else None
            tplan2 = BP.calc_trade_plan(bp_obj, entry_px=ref_entry, phase_code=eff_phase_code,
                                        is_core=('作战卡' in r['tasks']), actionable=can_act2)
            pos_c2 = 'pos-live-ok' if can_act2 else 'pos-live-no'
            bp_td = (
                '<b>%s</b> <span class="%s">● %s ●</span><br>'
                '<span class="buy-live">【买】%s (不追&gt;%.2f)</span><br>'
                '<span class="tp-live">【盈】%s</span> · <span class="sl-live">【损】D2&lt;%.2f</span>'
                % (r['bp_status'], pos_c2, tplan2['single_pos'], bp_obj['buy_range_str'], bp_obj['chase_max'],
                   tplan2['tp_range_str'], tplan2['d2_cut_px'])
            )
        else:
            bp_td = '—'
        nm_disp = ('<span class="b-top" style="margin-right:4px">★★今早抢筹</span><b>%s</b>' % r['name']) if r['in_grab'] else r['name']
        px_disp = fmt_emphasis_price(r['open'], 2 if r['in_grab'] else 0)
        tr.append('<tr class="%s"><td class="tl">%s</td><td class="mono">%s</td><td>%s</td><td class="mono">%s%%<br><span class="sub">%s</span></td>'
                  '<td class="mono">%.2f亿%s</td><td class="mono">%d</td><td class="tl">%s</td><td>%s</td><td class="sub tl">%s</td>'
                  '<td>%s</td><td class="sub">%s</td><td><b>%s</b>（%+d分）</td></tr>'
                  % (cls, nm_disp, r['code'], px_disp, arrow(r['gap']), r['glab'], r['amt'], ratio_txt,
                     r['zt20'], bp_td, r['ind'], r['tasks'], bt_txt, r['bt_exit'], r['verdict'], r['sig']))
    if not tr:
        tr.append('<tr><td colspan="12" style="padding:24px;color:#8a99a8">当前尚未到 09:25 竞价落定时点（非盘前测试可加 --allow-stale）</td></tr>')

    ir = index_radar
    ir_cls_map = {
        'BULL_RESONANCE': 'ir-bull', 'DANGER': 'ir-danger',
        'OVERHEAT': 'ir-warn', 'FAKE_GAP': 'ir-warn',
        'SHRINK_CHOP': 'ir-chop', 'NORMAL': 'ir-norm', 'IDLE': 'ir-idle',
    }
    ir_cls = ir_cls_map.get(ir.get('level'), 'ir-norm')
    idx_pills = []
    for s_code, s_label in INDEX_LIST:
        iq = (ir.get('indices') or {}).get(s_code)
        if iq and iq.get('open'):
            g_c = 'up' if iq['gap'] >= 0 else 'down'
            idx_pills.append(
                '<div class="idx-box"><div class="idx-nm">%s</div>'
                '<div class="idx-pt"><b>%.2f</b> <span class="%s">%s%%</span></div>'
                '<div class="sub">%s <b>%.2f亿</b></div></div>'
                % (s_label, iq['open'], g_c, arrow(iq['gap']), ('09:25竞价额' if is_pure_today_auc else '当前累计额'), iq.get('amt_yi') or 0.0)
            )
    vx_txt = ('<b>%.2f 倍</b>' % ir['vol_ratio_x']) if ir.get('vol_ratio_x') is not None else '—'
    idx_pills.append(
        '<div class="idx-box"><div class="idx-nm">全主板竞价总成交 & 量比</div>'
        '<div class="idx-pt"><b>%.2f 亿</b> · 环比 %s</div>'
        '<div class="sub">%s</div></div>'
        % (ir.get('mb_auc_yi') or 0.0, vx_txt, ir.get('vol_cmp_label', ''))
    )
    idx_pills.append(
        '<div class="idx-box"><div class="idx-nm">全主板 09:25 情绪广度</div>'
        '<div class="idx-pt">红盘率 <b>%.1f%%</b> <span class="sub">(%d红/%d绿)</span></div>'
        '<div class="sub">涨停开盘 <b>%d</b> 家 · 深水(≤-5%%) <b>%d</b> 家</div></div>'
        % (ir.get('red_ratio') or 0.0, ir.get('up_cnt', 0), ir.get('down_cnt', 0),
           ir.get('lu_open_cnt', 0), ir.get('deep_drop_cnt', 0))
    )
    radar_html = (
        '<div class="card ir-card %s">'
        '<div class="ir-top"><span class="ir-badge">%s</span>'
        '<span class="ir-pos">🎯 当日盘中仓位动态指引：%s</span></div>'
        '<div class="idx-grid">%s</div>'
        '<div class="ir-adv"><b>📊 指数竞价量价研判：</b>%s</div>'
        '</div>'
        % (ir_cls, ir.get('badge', ''), ir.get('pos_mod', ''), ''.join(idx_pills), ir.get('advice', ''))
    )

    holdings_auc_html = ''
    if holding_alerts:
        h_trs = []
        for h in holding_alerts:
            p_c = 'up' if h['live_pnl'] >= 0 else 'down'
            g_c = 'up' if h['gap'] >= 0 else 'down'
            vx_s = (' · 较昨竞%.1f倍' % h['vol_x']) if h.get('vol_x') is not None else ''
            h_trs.append(
                '<tr>'
                '<td class="tl"><b>%s</b> <span class="mono sub">%s</span><br><span class="sub">● 持仓 <b>%s</b> ● · 成本 %s</span></td>'
                '<td><b>%.2f</b> (<span class="%s">%s%%</span>)<br><span class="sub">%s %.0f万%s</span></td>'
                '<td><b class="%s" style="font-size:13.5px">%+.2f%%</b></td>'
                '<td><span class="%s">%s</span></td>'
                '<td class="tl"><span class="tp-live">【止盈压力】%.2f ~ %.2f</span><br>'
                '<span class="sl-live">【%s】%.2f</span> <span class="sub">(MA5 %.2f)</span></td>'
                '<td class="tl" style="font-size:12px">%s</td>'
                '</tr>'
                % (h['name'], h['code'], h['pos_str'], h['cost_str'],
                   h['open'], g_c, arrow(h['gap']), ('竞价' if is_pure_today_auc else '当前额'), h['amt_wan'], vx_s,
                   p_c, h['live_pnl'], h['act_cls'], h['act_tag'],
                   h['tp1'], h['tp2'], h['guard_lbl'], h['guard_px'], h['ma5_next'], h['act_tip'])
            )
        holdings_auc_html = (
            '<div class="card" style="border:2px solid #0d9488">'
            '<h2>💼 零、我的手头持仓股 09:25 集合竞价实时开盘预警（共 %d 只）</h2>'
            '<div class="meta">对照你录入的买入成本价与动态止盈/防守红线，在 09:30 连续竞价开盘前第一时间给出持仓去留信号：</div>'
            '<div class="table-scroll"><table><thead><tr>'
            '<th>持仓标的 / 成本</th><th>09:25 开盘价 & 竞价量</th><th>实时浮盈亏</th>'
            '<th>09:25 持仓预警信号</th><th>💰 着重止盈区 / 防守红线</th><th>早盘应对要点</th>'
            '</tr></thead><tbody>%s</tbody></table></div></div>'
            % (len(holding_alerts), ''.join(h_trs))
        )

    html = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>09:25 全市场集合竞价抢筹 × 模型契合着重榜_%s</title><style>
*{box-sizing:border-box;margin:0;padding:0}body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f4f6fa;color:#1c2c3f;padding:18px}
.wrap{max-width:1340px;margin:0 auto}.card{background:#fff;border-radius:14px;padding:22px;box-shadow:0 4px 20px rgba(20,40,70,.06);margin-bottom:18px}
h1{font-size:22px;color:#16233a}h2{font-size:16.5px;color:#16233a;margin-bottom:6px}.meta{color:#5a6b7c;margin:6px 0 14px;font-size:12.5px;line-height:1.65}
.table-scroll{overflow-x:auto}table{width:100%%;border-collapse:collapse;font-size:12.5px}
th,td{padding:9px 8px;text-align:center;border-bottom:1px solid #e8ecf1;white-space:nowrap;vertical-align:middle}
th{background:#16233a;color:#fff;font-weight:600}
td.tl{text-align:left;white-space:normal;min-width:145px}
.mono{font-family:"SF Mono",Menlo,monospace}.sub{color:#7b8a9a;font-size:11px}
.up{color:#c0392b;font-weight:700}
/* 着重号三级高亮样式 */
tr.emp-top{background:linear-gradient(90deg,#fff1f2,#fffbeb);border-left:5px solid #dc2626}
tr.emp-mid{background:#fffaf0;border-left:4px solid #ea580c}
tr.hi{background:#eaf7ef}tr.mid{background:#ffffff}tr.lo{color:#9aa6b2;background:#f8fafc}
.b-top{display:inline-block;background:linear-gradient(135deg,#dc2626,#b91c1c);color:#fff;font-size:11.5px;font-weight:800;padding:3px 8px;border-radius:6px;box-shadow:0 2px 6px rgba(220,38,38,.25)}
.b-mid{display:inline-block;background:#ffedd5;color:#c2410c;border:1px solid #fdba74;font-size:11.5px;font-weight:700;padding:2px 8px;border-radius:6px}
.b-plain{display:inline-block;background:#f1f5f9;color:#64748b;font-size:11px;padding:2px 7px;border-radius:6px}
.nm-emp{color:#991b1b;font-size:13.5px;text-emphasis:filled dot #dc2626;-webkit-text-emphasis:filled dot #dc2626;text-emphasis-position:under}
.px-emp-top{display:inline-block;background:#fef2f2;color:#b91c1c;border:1.5px solid #dc2626;font-family:"SF Mono",Menlo,monospace;font-weight:900;font-size:13px;padding:2px 7px;border-radius:6px}
.px-emp-mid{display:inline-block;background:#fff7ed;color:#c2410c;border:1px solid #fb923c;font-family:"SF Mono",Menlo,monospace;font-weight:800;font-size:12.5px;padding:1px 6px;border-radius:6px}
.rep-chip{display:inline-block;background:#fee2e2;color:#991b1b;font-size:11px;font-weight:700;padding:2px 6px;border-radius:4px;margin:1px 0}
.live-chip{display:inline-block;background:#fef3c7;color:#92400e;font-size:11px;font-weight:700;padding:2px 6px;border-radius:4px;margin:1px 0}
.warn-tag{display:inline-block;background:#fee2e2;color:#991b1b;border:1px solid #fca5a5;font-size:10.5px;padding:1px 5px;border-radius:4px;font-weight:700;margin-top:2px}
.sec-res-chip{display:inline-block;background:#ffedd5;color:#9a3412;border:1px solid #fdba74;font-size:10.5px;padding:1px 6px;border-radius:4px;font-weight:800;margin-top:2px}
.cap-tag{display:inline-block;background:#dbeafe;color:#1d4ed8;font-size:10.5px;padding:1px 5px;border-radius:4px;font-weight:700}
.leader-tag{display:inline-block;background:#ede9fe;color:#6d28d9;border:1px solid #ddd6fe;font-size:10.5px;padding:1px 5px;border-radius:4px;font-weight:700}
.down{color:#15803d;font-weight:700}
.pos-live-ok{display:inline-block;background:#1e3a8a;color:#fff;font-size:10.5px;font-weight:800;padding:1px 6px;border-radius:4px}
.pos-live-no{display:inline-block;background:#f1f5f9;color:#64748b;font-size:10.5px;font-weight:700;padding:1px 6px;border-radius:4px}
.buy-live{display:inline-block;margin:2px 0;background:#fef2f2;color:#b91c1c;border:1px solid #fca5a5;padding:1px 5px;border-radius:4px;font-weight:800;font-size:11px}
.tp-live{display:inline-block;background:#fff1f2;color:#be123c;padding:1px 5px;border-radius:4px;font-weight:800;font-size:11px}
.sl-live{display:inline-block;background:#ecfdf5;color:#047857;padding:1px 5px;border-radius:4px;font-weight:800;font-size:10.5px}
.ir-card{border-left:6px solid #2563eb}
.ir-bull{border-left-color:#16a34a;background:linear-gradient(90deg,#f0fdf4,#ffffff)}
.ir-danger{border-left-color:#dc2626;background:linear-gradient(90deg,#fef2f2,#ffffff)}
.ir-warn{border-left-color:#ea580c;background:linear-gradient(90deg,#fff7ed,#ffffff)}
.ir-chop{border-left-color:#ca8a04;background:linear-gradient(90deg,#fefce8,#ffffff)}
.ir-top{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:12px}
.ir-badge{font-size:15.5px;font-weight:900;color:#0f172a}
.ir-pos{background:#fef08a;color:#713f12;padding:4px 11px;border-radius:7px;font-size:12.5px;font-weight:800}
.idx-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px;margin-bottom:12px}
.idx-box{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:10px 13px;text-align:left}
.idx-nm{font-size:11.5px;color:#64748b;font-weight:700;margin-bottom:3px}
.idx-pt{font-size:15px;color:#0f172a;margin-bottom:2px}
.ir-adv{font-size:12.5px;color:#334155;line-height:1.6;background:rgba(248,250,252,.9);padding:9px 12px;border-radius:8px;border:1px solid #e2e8f0}
.ha-cut{background:#dc2626;color:#fff;padding:3px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.ha-tp{background:#fef3c7;color:#92400e;border:1px solid #f59e0b;padding:3px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.ha-fire{background:#fee2e2;color:#b91c1c;border:1px solid #fca5a5;padding:3px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.ha-top{background:#7c3aed;color:#fff;padding:3px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.ha-norm{background:#eff6ff;color:#1d4ed8;padding:3px 8px;border-radius:6px;font-weight:700;font-size:11.5px}
</style></head><body><div class="wrap">
%s
%s
<div class="card"><h1>09:25 全市场集合竞价抢筹扫描 × 模型契合与昨选重复着重榜 · %s（耗时 %.1fs）</h1>
<div class="meta">全市场沪深主板非 ST 实时扫描 %d 只 · 自动识别早盘主力抢筹并对『前日选票重复 / 今开实时符模型』标红加着重号 · 客观统计，不构成买卖建议</div>
<h2>一、🔥 全市场 09:25 集合竞价「主力抢筹」榜（★★昨选重复 & ★今开符模型 置顶着重高亮）</h2><div class="meta">%s</div>
<div class="table-scroll"><table><thead><tr><th>#</th><th>着重等级</th><th>名称 / 代码·行业</th><th>竞价价格(着重号)</th>
<th>今早 09:25 抢筹资金特征</th><th>本系模型契合 & 前日重复核验</th><th>🎯着重买卖点 & 实时仓位</th><th>总市值 / 股性</th>
</tr></thead><tbody>%s</tbody></table></div></div>
<div class="card"><h2>二、🎯 昨晚作战卡 & 前日策略精选池竞价跟踪（双轨判卷，共 %d 只）</h2>
<div class="meta">包含未触发全市场激进抢筹、但处于平开/微绿低吸防守轨的昨晚核心选票；若同时触发今早抢筹同样置顶加挂 <code>★★今早抢筹</code> 与价格着重框。</div>
<div class="table-scroll"><table><thead><tr><th>名称</th><th>代码</th><th>竞价价格</th><th>高开幅度</th><th>竞价额(占昨/较昨竞)</th>
<th>近20板</th><th>🎯着重买卖点 & 实时仓位</th><th>行业</th><th>入选来源</th><th>同档T+1实证胜率</th><th>推荐T+1卖点</th><th>竞价结论</th></tr></thead>
<tbody>%s</tbody></table></div></div></div></body></html>""" % (
        tag, radar_html, holdings_auc_html, today_d, time.time() - t_start, len(quotes), grab_res.get('note', ''), ''.join(g_tr), len(rows), ''.join(tr))
    open('竞价分析_%s.html' % tag, 'w', encoding='utf-8').write(html)
    print('生成 竞价分析_%s.html | 全市场抢筹 %d 只(★★昨选重复 %d / ★今开符模型 %d) | 精选跟踪 %d 只'
          % (tag, grab_res.get('total_hit', 0), grab_res.get('n_repeat', 0), grab_res.get('n_live_model', 0), len(rows)))


if __name__ == '__main__':
    main()
