# -*- coding: utf-8 -*-
"""每日 14:30 尾盘抓板先手版 / 15:05 收盘定型版 涨停潜力表（limit_up_predict.py · V4.0 昨选+早盘竞价异动合流 & 废板四重剔除版）。

V4.0 核心实战升级：
  1) 母池三源无缝合流（彻底打通早盘 09:25 竞价异动 -> 下午 14:30 尾盘抓板）：
     - 源A（昨日/当日核心选票）：14:30 尾盘运行时自动承接上一交易日全套净化选票（★昨晚作战卡、📺联播预演、昨日①②③⑤⑥⑧⑩、沪深良性放量、七窗口高胜率埋伏）；15:05 收盘运行时采用今日新出炉全套信号并保留昨晚作战卡未破位蓄势票；
     - 源B（近 10 日老票 & 早封硬板二波蓄势池）：读取最新 incubation_MMDD.json 留存活票（自动排除曾炸板长上影诱多股）；
     - 源C（今早 09:25 集合竞价抢筹异动股）：直连今日 竞价分析_MMDD.json，纳入早盘 ★★★/★★ 重复抢筹、★今开实时符模型及进攻轨达标股（剔除卖一巨单压顶股与午后跌破竞价开盘价 -3.5% 的诱多证伪股），对全天分时强承接标的加挂『🔥今早竞价抢筹·强承接』置顶！
  2) 四重「无意义废板 / 高危诱多板」精准硬剔除（绝不把买不进的一字板、封死板或烂板混入可买池）：
     - ① 一字涨停板（open >= 精确涨停价 且 low >= 精确涨停价）-> 单列底部不可买归档；一字开盘炸板直接排雷剔除；
     - ② 已封死涨停板（按 Decimal 四舍五入到分计算精确涨停价 limit_px，现价 >= limit_px 或实时盘口卖一量 ask1==0 封死）-> 精准拦截低价股 <9.8% 封板漏网，单列底部不可买；
     - ③ 当日盘中冲板炸板股（今日最高价曾触及 limit_px 但现价回落未封）-> 抛压沉重易隔日闷杀，移入底部排雷观察栏；
     - ④ 14:30 尾盘高位悬空 / 破位股（14:30 盘中版涨幅已超 +7.2% 迟迟未封板、或大跌 <-4.5% / 跌破防守线 stop_px）-> 尾盘追高性价比低，移入排雷栏，主表严锁 -4.5% ~ +7.2% 黄金可买蓄势带！

客观技术形态与历史涨停基因统计，不构成任何买卖建议。
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal, ROUND_HALF_UP
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request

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
CHG_MIN_CLOSE = -7.0
INTRADAY_CHG_MIN, INTRADAY_CHG_MAX = -4.5, 7.2
MC_MIN, MC_MAX = 30.0, 80.0
QT_HEADERS = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://gu.qq.com'}
INTRADAY_CHG_MAX = 7.0
_orig_ga = socket.getaddrinfo
def _ipv4_ga(host, port, family=0, type=0, proto=0, flags=0):
    return _orig_ga(host, port, socket.AF_INET, type, proto, flags)
socket.getaddrinfo = _ipv4_ga


def limit_px_10(prev_c):
    return float(Decimal(str(float(prev_c) * 1.10)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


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
    """A股分时累计成交 U 型分布权重 F(M)，与 10 日老票实时雷达统一（10:00=0.22, 11:30=0.55, 14:30=0.82）。"""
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
    avg_v5 = sum(v[-6:-1]) / 5 if sum(v[-6:-1]) > 0 else 1.0

    # 用精确四舍五入涨停价统计 zt20 / zt60，避免低价股 <9.8% 封板漏计
    def _is_sealed_k(idx_k):
        if idx_k < 1 or c[idx_k - 1] <= 0:
            return False
        return c[idx_k] >= limit_px_10(c[idx_k - 1]) - 1e-6

    return {
        'px': round(c[-1], 2),
        'prev_px': round(c[-2], 2),
        'open_px': round(float(kl[i].get('open') or c[-1]), 2),
        'high_px': round(float(kl[i].get('high') or c[-1]), 2),
        'low_px': round(float(kl[i].get('low') or c[-1]), 2),
        'dist_ma20': round((c[-1] - m20) / m20 * 100, 1) if m20 else 0.0,
        'green_days': gd,
        'hist': round(hist[-1], 3),
        'vol_vs_m5': round(v[-1] / avg_v5, 2),
        'ret10': round((c[-1] / c[-11] - 1) * 100, 1),
        'ret20': round((c[-1] / c[-21] - 1) * 100, 1),
        'pos60': round((c[-1] - lo60) / (hi60 - lo60) * 100, 1) if hi60 > lo60 else 100.0,
        'zt20': sum(1 for k in range(max(1, i - 19), i + 1) if _is_sealed_k(k)),
        'zt60': sum(1 for k in range(max(1, i - 59), i + 1) if _is_sealed_k(k)),
        'ma5_gt_ma20': m5 > m20,
    }


def board_of(sym):
    if sym.startswith('sh60'):
        return '沪主板'
    if sym.startswith('sz00'):
        return '深主板'
    return None


def _hq_dict_from_cache(hq_raw):
    out = {}
    for sym, x in hq_raw.items():
        out[sym] = {
            'symbol': sym, 'name': x.get('name') or sym,
            'changepercent': x.get('chg') or 0, 'trade': x.get('trade') or 0,
            'settlement': x.get('prev') or x.get('settlement') or 0,
            'open': x.get('open') or 0, 'high': x.get('high') or 0, 'low': x.get('low') or 0,
            'mktcap': (x.get('mktcap_yi') or 0) * 1e4,
            'amount': (x.get('amount_yi') or 0) * 1e8,
            'turnoverratio': x.get('turn') or 0,
        }
    return out


def _detect_live_trading_date(fallback_d):
    try:
        req = urllib.request.Request('https://qt.gtimg.cn/q=sh000001', headers=QT_HEADERS)
        raw = urllib.request.urlopen(req, timeout=6).read().decode('gbk', 'ignore')
        if '="' in raw:
            f = raw.split('="')[1].split('~')
            if len(f) > 30 and len(f[30]) >= 8 and f[30][:8].isdigit():
                ts = f[30][:8]
                return '%s-%s-%s' % (ts[:4], ts[4:6], ts[6:8])
    except Exception:
        pass
    if os.path.exists('today_bar.json'):
        try:
            td = json.load(open('today_bar.json', encoding='utf-8')).get('date')
            if td:
                return td[:10]
        except Exception:
            pass
    return fallback_d


def load_hq(sim=None):
    if sim:
        date = DU.resolve_mmdd(sim)
        ymd = date.replace('-', '')
        cache_fn = 'hq_cache_%s.json' % ymd
        hq = json.load(open(cache_fn, encoding='utf-8')) if os.path.exists(cache_fn) else {}
        if not hq:
            return P.get_all_pool(), date
        return _hq_dict_from_cache(hq), date

    mkl = P.get_kline('sh000001', 10)
    kl_last = mkl[-1]['day'][:10] if mkl else DU.bj_today_str('%Y-%m-%d')
    asof = _detect_live_trading_date(kl_last)
    cache_fn = 'hq_cache_%s.json' % asof.replace('-', '')
    if os.path.exists(cache_fn) and (time.time() - os.path.getmtime(cache_fn) < 900):
        try:
            hq = json.load(open(cache_fn, encoding='utf-8'))
            if len(hq) >= 1000:
                return _hq_dict_from_cache(hq), asof
        except Exception:
            pass
    pool = P.get_all_pool()
    return pool, asof


def fetch_live_orderbook_map(syms, asof_d):
    """批量拉取腾讯实时五档盘口，精确核验卖一是否归零封死（ask1_vol==0）、一字开盘及盘中最高触板炸板。"""
    if not syms:
        return {}
    valid_ymds = {asof_d.replace('-', ''), DU.bj_today_str('%Y%m%d')}
    uniq = list(dict.fromkeys(syms))
    out = {}
    for idx in range(0, len(uniq), 60):
        chunk = uniq[idx:idx + 60]
        url = 'https://qt.gtimg.cn/q=' + ','.join(chunk)
        try:
            req = urllib.request.Request(url, headers=QT_HEADERS)
            raw = urllib.request.urlopen(req, timeout=8).read().decode('gbk', 'ignore')
            for line in raw.strip().split(';'):
                m = re.search(r'v_(\w+)="(.*)"', line)
                if not m:
                    continue
                s_k = m.group(1).strip().lower()
                f = m.group(2).split('~')
                if len(f) < 38:
                    continue
                ts = f[30].strip() if len(f) > 30 else ''
                if ts[:8] not in valid_ymds:
                    continue
                out[s_k] = {
                    'cur': float(f[3] or 0),
                    'prev': float(f[4] or 0),
                    'open': float(f[5] or 0),
                    'bid1_vol': float(f[10] or 0),
                    'ask1_vol': float(f[20] or 0),
                    'high': float(f[33] or 0),
                    'low': float(f[34] or 0),
                    'chg': float(f[32] or 0),
                }
        except Exception:
            break
    return out


SIGNAL_SOURCES = [
    ('①', 'greentrend', 'hits'), ('②', 'longgreen', 'hits'), ('③', 'wave_descent', 'hits'),
    ('④', 'oversold', 'items'), ('⑤', 'first_zt_pb', 'hits'), ('⑥', 'reversal', 'hits'),
    ('⑧', 'dormant', 'hits'), ('⑩', 'near_zero', 'hits'),
    ('放量', 'volume_surge_sh', 'hits'), ('深放量', 'volume_surge_sz', 'hits'),
]


def _sym(x):
    s = str(x.get('symbol') or x.get('sym') or '').strip().lower()
    if s.startswith(('sh', 'sz', 'bj')):
        return s
    c = str(x.get('code') or s).strip()
    if len(c) == 6 and c.isdigit():
        return ('sh' if c.startswith('6') else 'sz') + c
    return ''


def load_signals(mmdd, asof_d, state='多头'):
    """V4.0 三源合流母池：
      1) 当日模型信号（收盘版）或昨日全套净化选票（14:30 尾盘版自动无缝回退承接，含昨晚作战卡与联播预演）；
      2) 近 10 日老票 & 早封硬板二波蓄势池（incubation_MMDD.json，剔除炸板上影股）；
      3) 今早 09:25 集合竞价选出的抢筹异动股（竞价分析_MMDD.json 中 ★★★/★★ 重复抢筹与 ★今开符模型，剔除卖一压单股）。
    返回: (signals_dict {sym: set(tags)}, auc_meta {sym: dict}, source_summary_dict)
    """
    out = {}
    auc_meta = {}
    src_stat = {'today_model_n': 0, 'yest_carry_n': 0, 'inc_pool_n': 0, 'morning_auc_n': 0, 'used_yest_fallback': False}

    def _add_tag(s, tag):
        if s and board_of(s):
            out.setdefault(s, set()).add(tag)

    # --- 1A. 检查今日新模型 JSON 是否已生成（15:05 收盘版有今日文件；14:30 尾盘版尚未跑收盘模型则自动承接昨日选票！） ---
    has_today_models = False
    for lab, prefix, key in SIGNAL_SOURCES:
        if lab == '④' and state == '多头':
            continue
        fn = '%s_%s.json' % (prefix, mmdd)
        if not os.path.exists(fn):
            continue
        f_date = DU.json_file_date(fn, ref_date=asof_d)
        if f_date and f_date != asof_d:
            continue
        has_today_models = True
        try:
            d = json.load(open(fn, encoding='utf-8'))
            for x in d.get(key, []) or []:
                if prefix == 'reversal' and x.get('tier') and x.get('tier') != '核心档':
                    continue
                if prefix in ('volume_surge_sh', 'volume_surge_sz') and not x.get('quality_ok', (x.get('chg') or 0) > 0):
                    continue
                s = _sym(x)
                if s:
                    _add_tag(s, lab)
                    src_stat['today_model_n'] += 1
        except Exception:
            pass

    # --- 1B. 昨晚《明日实战浓缩作战卡》&《联播盘前催化预演》承接（14:30 尾盘必读，15:05 收盘亦保留跟踪） ---
    _bd, _bm, bp_prev_fn = DU.latest_json('battle_plan', before_date=asof_d)
    if bp_prev_fn and os.path.exists(bp_prev_fn):
        try:
            for r in json.load(open(bp_prev_fn, encoding='utf-8')).get('picks') or []:
                s = _sym(r)
                if s:
                    _add_tag(s, '★昨作战卡')
                    src_stat['yest_carry_n'] += 1
        except Exception:
            pass

    _rd, _rm, reh_prev_fn = DU.latest_json('rehearsal', before_date=asof_d)
    if reh_prev_fn and os.path.exists(reh_prev_fn):
        try:
            cmap = json.load(open(reh_prev_fn, encoding='utf-8')).get('catalyzed_map') or {}
            for c_k, c_info in cmap.items():
                if c_info.get('themes'):
                    s = _sym({'code': str(c_k).zfill(6)})
                    if s:
                        _add_tag(s, '📺昨联播风口')
        except Exception:
            pass

    # 若当前为 14:30 盘中尾盘（今日日线模型尚未生成），自动承接上一交易日全套净化单模型选票！
    if not has_today_models:
        src_stat['used_yest_fallback'] = True
        anchor_yest_d, _ = DU.latest_date_across(['greentrend', 'wave_descent', 'first_zt_pb'], directory=HERE)
        if anchor_yest_d and anchor_yest_d >= asof_d:
            anchor_yest_d = DU.latest_json('greentrend', before_date=asof_d)[0]
        for lab, prefix, key in SIGNAL_SOURCES:
            if lab == '④' and state == '多头':
                continue
            yd, _ymm, yfn = DU.latest_json(prefix, before_date=asof_d)
            if not yfn or not os.path.exists(yfn):
                continue
            if anchor_yest_d and yd != anchor_yest_d:
                continue
            try:
                for x in (json.load(open(yfn, encoding='utf-8')).get(key, []) or [])[:30]:
                    if prefix == 'reversal' and x.get('tier') and x.get('tier') != '核心档':
                        continue
                    if prefix in ('volume_surge_sh', 'volume_surge_sz') and not x.get('quality_ok', (x.get('chg') or 0) > 0):
                        continue
                    s = _sym(x)
                    if s:
                        _add_tag(s, '昨' + lab)
                        src_stat['yest_carry_n'] += 1
            except Exception:
                pass

    # --- 1C. 七窗口高胜率埋伏（当日或上一交易日最新一期） ---
    hw_fn = '高胜率埋伏_%s.json' % mmdd
    if not os.path.exists(hw_fn) or DU.json_file_date(hw_fn, ref_date=asof_d) != asof_d:
        _hd, _hmm, _hp = DU.latest_json('高胜率埋伏', max_date=asof_d)
        hw_fn = _hp or ''
    if hw_fn and os.path.exists(hw_fn):
        try:
            d = json.load(open(hw_fn, encoding='utf-8'))
            for pi in range(7):
                for x in d.get('part%d' % pi, []) or []:
                    s = _sym(x)
                    if s:
                        _add_tag(s, '埋伏T%d' % (pi + 1))
        except Exception:
            pass

    # --- 2. 近 10 日老票 & 早盘硬封板二波蓄势池（incubation_MMDD.json） ---
    inc_fn = 'incubation_%s.json' % mmdd
    if not os.path.exists(inc_fn) or DU.json_file_date(inc_fn, ref_date=asof_d) != asof_d:
        _id, _imm, _ip = DU.latest_json('incubation', max_date=asof_d)
        inc_fn = _ip or ''
    if inc_fn and os.path.exists(inc_fn):
        try:
            inc_d = json.load(open(inc_fn, encoding='utf-8'))
            for r in (inc_d.get('active_pool') or []):
                stg = r.get('stage', '')
                if stg == 'BLOWN_CAUTION':
                    continue
                s = _sym(r)
                if not s:
                    continue
                if stg == 'SECOND_WAVE':
                    _add_tag(s, '🔁硬板二波' if r.get('is_hard_zt_seed') else '🔁老票回马枪')
                elif stg == 'READY_AMBUSH':
                    _add_tag(s, '🎯老票蹲坑')
                elif stg == 'ZT_WASH_WATCH':
                    _add_tag(s, '🔥硬板断板蓄势')
                elif stg == 'CROSS_RESONANCE':
                    _add_tag(s, '⚡跨日复选')
                else:
                    _add_tag(s, '⏳老票蓄势')
                src_stat['inc_pool_n'] += 1
        except Exception:
            pass

    # --- 3. 今早 09:25 集合竞价选出的抢筹异动股（竞价分析_MMDD.json 直通合流！） ---
    auc_fn = '竞价分析_%s.json' % mmdd
    if os.path.exists(auc_fn):
        try:
            ad = json.load(open(auc_fn, encoding='utf-8'))
            if DU.normalize_date_str(ad.get('date')) == asof_d:
                grab_rows = ((ad.get('auction_grab') or {}).get('rows') or [])
                for gr in grab_rows:
                    tier = int(gr.get('emphasis_tier') or 0)
                    if tier < 1 or gr.get('ask_wall_trap'):
                        continue
                    s = _sym(gr)
                    if not s or not board_of(s):
                        continue
                    lbl = '⚡今早竞价抢筹★★' if tier == 2 else '⚡今早竞价符模★'
                    _add_tag(s, lbl)
                    auc_meta[s] = {
                        'open': float(gr.get('open') or 0),
                        'gap': float(gr.get('gap') or 0),
                        'amt_wan': float(gr.get('today_amt_wan') or 0),
                        'tier': tier,
                        'badge': gr.get('emphasis_badge', ''),
                        'sector_tag': gr.get('sector_tag', ''),
                    }
                    src_stat['morning_auc_n'] += 1

                for wr in (ad.get('rows') or []):
                    v_str = str(wr.get('verdict') or '')
                    if ('✅' in v_str or wr.get('in_grab')) and not wr.get('ask_trap'):
                        s = _sym(wr)
                        if s and board_of(s):
                            _add_tag(s, '⚡早盘进攻达标')
                            if s not in auc_meta:
                                auc_meta[s] = {
                                    'open': float(wr.get('open') or 0),
                                    'gap': float(wr.get('gap') or 0),
                                    'amt_wan': float((wr.get('amt') or 0) * 10000.0),
                                    'tier': 2 if wr.get('in_grab') else 1,
                                    'badge': v_str,
                                    'sector_tag': '',
                                }
                                src_stat['morning_auc_n'] += 1
        except Exception:
            pass

    return out, auc_meta, src_stat


def market_state(asof, sim=None):
    kl = P.get_kline('sh000001', 60)
    if not kl:
        return '未知', 0.0, 0.0
    days = [x['day'][:10] for x in kl]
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
    ss = out.get('source_stat') or {}
    edition = (
        '14:30 尾盘抓板先手版（昨选 + 10日老票 + 今早09:25竞价异动 %d 只合流 ｜ U型量比权重 %.0f%% ｜ 已剔一字/已封板/炸板与 >+7.2%% 悬空股）'
        % (ss.get('morning_auc_n', 0), out['proj'] * 100)
        if is_intraday
        else '15:05 收盘定型版（全信号 + 今早09:25竞价异动承接 %d 只合流 ｜ 已剔一字/已封板与今日冲板炸板股）'
        % ss.get('morning_auc_n', 0)
    )

    if out['state'] == '空头':
        warn = ('<div class="warn"><b>⚠️ 大盘空头：上证 %.2f &lt; MA20 %.2f。</b>'
                '候选仅作涨停基因与技术形态观察，建议观望/轻仓；组内按竞价承接与成交额优先。</div>'
                % (out['sh_close'], out['sh_ma20']))
    else:
        warn = ('<div class="ok">✅ 当前大盘状态：<b>%s</b>（上证 %.2f / MA20 %.2f）· %s</div>'
                % (out['state'], out['sh_close'], out['sh_ma20'], edition))

    n_auc_hit = sum(1 for grp in out['groups'].values() for r in grp if r.get('auc_strong'))
    kpis = ''.join([
        '<div class="kpi"><div class="kv">%d</div><div class="kt">30-80亿可买潜力候选</div></div>' % out['n'],
        '<div class="kpi"><div class="kv" style="color:#dc2626">%d</div><div class="kt">⚡今早竞价异动·强承接</div></div>' % n_auc_hit,
        '<div class="kpi"><div class="kv" style="color:#64748b">%d</div><div class="kt">已剔封板/一字(不可买)</div></div>' % out['n_sealed'],
        '<div class="kpi"><div class="kv" style="color:#d97706">%d</div><div class="kt">已排雷炸板/尾盘悬空</div></div>' % len(out.get('traps_filtered') or []),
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
            if r.get('auc_hold_badge'):
                hot_b += ' <span style="background:#fef3c7;color:#92400e;border:1px solid #f59e0b;padding:1px 5px;border-radius:4px;font-size:10.5px;font-weight:800">%s</span>' % r['auc_hold_badge']
            sq = r.get('seal_q')
            if sq:
                dna_td += '<span class="nm">前板:%s(%s)</span>' % (sq['slot'], sq['grade'])
            bpo = r.get('bp') or {}
            row_hl = ' style="background:#fffdf5"' if r.get('auc_strong') else ''
            trs.append(
                '<tr class="zt-cand-row" data-sym="%s" data-blo="%.2f" data-bhi="%.2f" data-chase="%.2f" data-stop="%.2f"%s>'
                '<td class="idx">%d</td><td class="name">%s%s<span class="live-tag-slot"></span></td><td class="code">%s</td>'
                '<td>%s</td><td class="tl">%s</td><td>%s</td><td class="live-px-td"><b>%.2f</b></td>'
                '<td class="live-chg-td %s">%+.2f%%</td>%s<td>%.2f</td><td>%.1f</td><td>%.2f%%</td>'
                '<td>%d天</td><td>%.2f</td><td>%+0.1f%%</td><td>%d / %d</td></tr>'
                % (r['sym'], bpo.get('buy_lo') or 0, bpo.get('buy_hi') or 0, bpo.get('chase_max') or 999, bpo.get('stop_px') or 0,
                   row_hl, idx, r['name'], hot_b, r['code'], r['board'], '、'.join(r['src']), dna_td,
                   r['px'], cc, r['chg'], BP.html_td(bpo), r['amt'], r['mc'], r['turn'],
                   f['green_days'], f['vol_vs_m5'], f['dist_ma20'], f['zt20'], f['zt60'])
            )
        blocks.append(
            '<div class="card"><h2>%s <span class="pmeta">全历史次日涨停率 <b>%.1f%%</b> (n=%d) ｜ %s</span></h2>'
            '<div class="table-scroll"><table>'
            '<tr><th>#</th><th>名称 / 风口·早盘承接</th><th>代码</th><th>所属板</th><th>合流命中来源</th><th>股性(130日)</th>'
            '<th>现价</th><th>当日涨跌</th><th>🎯着重买卖点 & 参考仓位</th><th>成交额(亿)</th><th>市值(亿)</th><th>换手</th>'
            '<th>绿柱天数</th><th>量比(5日)</th><th>距MA20</th><th>真封板(20/60日)</th></tr>'
            '%s</table></div></div>'
            % (pname, hr, hn, reg_badge, ''.join(trs))
        )

    if not blocks:
        blocks.append('<div class="card"><div class="empty">当前无符合 30-80 亿主板且未封板/未炸板的可买涨停潜力候选。</div></div>')

    fold_parts = []
    if out.get('traps_filtered'):
        fold_parts.append('排雷剔除(冲板炸开/高位悬空): ' + '、'.join('%s(%s %+.1f%%·%s)' % (t['name'], t['sym'][2:], t['chg'], t['reason']) for t in out['traps_filtered']))
    if out.get('sealed'):
        fold_parts.append('已涨停封死/一字剔除(买不进无意义): ' + '、'.join('%s(%s %+.1f%%)' % (s['name'], s['sym'][2:], s['chg']) for s in out['sealed']))
    if fold_parts:
        blocks.append(
            '<details style="background:#fff;border:1px dashed #cbd5e1;border-radius:12px;padding:12px 18px;margin-bottom:16px;font-size:12px;color:#64748b">'
            '<summary style="cursor:pointer;font-weight:700;color:#475569">🛡️ 已自动净池屏蔽「当日已涨停封死 %d 只 + 炸板/高位悬空 %d 只」（无盘中买入意义，默认隐藏，点击可核查）</summary>'
            '<div style="margin-top:10px;line-height:1.8">%s</div></details>'
            % (len(out.get('sealed') or []), len(out.get('traps_filtered') or []), '<br>'.join(fold_parts))
        )

    return """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>涨停潜力抓板表 %(date)s</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f4f6fa;color:#22303f;line-height:1.5;padding:20px}
.wrap{max-width:1280px;margin:0 auto}
header{background:linear-gradient(135deg,#16233a,#243b5e);color:#fff;border-radius:14px;padding:24px 28px;margin-bottom:16px}
header h1{font-size:22px;margin-bottom:6px}header .sub{color:#b9c8de;font-size:13px}
.warn{background:#fdecec;border:1px solid #f3b9b9;color:#a12727;border-radius:10px;padding:14px 18px;font-size:14px;margin-bottom:16px}
.ok{background:#e9f6ec;border:1px solid #b6ddc0;color:#1e6b34;border-radius:10px;padding:12px 18px;font-size:13.5px;margin-bottom:16px}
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
td.idx{color:#9aa7b5}td.tl{white-space:normal;min-width:110px;text-align:left}
.nm{display:block;font-size:11px;color:#8a99a8}
.dha{color:#c0392b}.dac{color:#d97a1b}.dno{color:#5a6b7d}.dcd{color:#8a99a8}
.up{color:#c0392b;font-weight:600}.down{color:#1a8754;font-weight:600}
.empty{color:#9aa7b5;padding:18px;text-align:center}
.notes{font-size:12px;color:#5a6b7d;line-height:1.9}
.notes li{margin-left:18px;margin-bottom:5px}
footer{text-align:center;color:#a3b0bf;font-size:12px;margin:20px 0 8px}
@media(max-width:760px){body{padding:12px}.kpis{grid-template-columns:repeat(2,1fr)}}
</style></head><body><div class="wrap">
<header><h1>涨停潜力抓板表（昨选 + 早盘竞价异动合流版）· %(date)s</h1>
<div class="sub">三源合流（昨日/今日选票 + 近10日蓄势老票 + 今早09:25竞价抢筹异动）· 沪深主板 30-80 亿 · %(edition)s</div></header>
%(warn)s
<div class="card" style="background:linear-gradient(135deg,#0f172a,#1e3a5f);color:#fff;padding:15px 20px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px">
  <div>
    <div style="font-size:15.5px;font-weight:800">⚡ 盘中五档实时净池抓板台（每 20 秒自动剔除此刻已涨停 / 卖一归零 / 冲板炸开股）</div>
    <div id="zt_live_stat" style="font-size:12px;color:#fef08a;margin-top:3px">正在连接腾讯五档实时盘口校验卖一可买状态...</div>
  </div>
  <div style="display:flex;gap:8px;flex-wrap:wrap">
    <button onclick="window.ztRefreshLive()" style="cursor:pointer;border:0;border-radius:8px;padding:6px 12px;font-size:12px;font-weight:800;background:#fef08a;color:#713f12">⚡ 立即刷新剔除已涨停</button>
    <button id="zt_only_act_btn" onclick="window.ztToggleActionOnly()" style="cursor:pointer;border:1px solid rgba(255,255,255,.4);border-radius:8px;padding:6px 12px;font-size:12px;font-weight:800;background:rgba(255,255,255,.15);color:#fff">🔥 仅看盘中起爆/到买点: 关</button>
  </div>
</div>
<script>
(function(){
  let ztOnlyAct = false;
  function loadQtScript(url) {
    return new Promise((res) => {
      const s = document.createElement('script');
      s.src = url; s.charset = 'gbk';
      s.onload = () => { s.remove(); res(true); };
      s.onerror = () => { s.remove(); res(false); };
      document.head.appendChild(s);
    });
  }
  async function refreshZtLive() {
    const trs = Array.from(document.querySelectorAll('tr.zt-cand-row'));
    if (!trs.length) return;
    const syms = Array.from(new Set(trs.map(tr => tr.dataset.sym).filter(Boolean)));
    for (let i = 0; i < syms.length; i += 45) {
      await loadQtScript('https://qt.gtimg.cn/q=' + syms.slice(i, i + 45).join(','));
    }
    let purgedZt = 0, purgedTrap = 0, liveAct = 0, kept = 0, sampleTs = '';
    trs.forEach(tr => {
      const sym = tr.dataset.sym;
      const raw = window['v_' + sym] || '';
      if (!raw || raw.indexOf('~') < 0) { kept++; return; }
      const f = raw.split('~');
      const px = parseFloat(f[3] || 0), prev = parseFloat(f[4] || 0);
      const bid1 = parseFloat(f[10] || 0), ask1 = parseFloat(f[20] || 0);
      const high = parseFloat(f[33] || px) || px, low = parseFloat(f[34] || px) || px;
      const chg = parseFloat(f[32] || 0);
      const ts = String(f[30] || '');
      if (ts.length >= 14 && !sampleTs) sampleTs = ts.slice(8,10)+':'+ts.slice(10,12)+':'+ts.slice(12,14);
      if (px <= 0 || prev <= 0) { kept++; return; }

      const limPx = Math.round((prev * 1.10 + 1e-8) * 100) / 100;
      const blo = parseFloat(tr.dataset.blo || 0), bhi = parseFloat(tr.dataset.bhi || 0);
      const chase = parseFloat(tr.dataset.chase || 999), stop = parseFloat(tr.dataset.stop || 0);

      if (px >= limPx - 0.008 || (ask1 === 0 && bid1 > 0) || chg >= 9.4) {
        tr.style.display = 'none'; purgedZt++; return;
      }
      if ((high >= limPx - 0.008 && px < limPx - 0.008) || chg > 7.6 || (stop > 0 && px < stop)) {
        tr.style.display = 'none'; purgedTrap++; return;
      }

      const roomToZt = ((limPx / px - 1) * 100).toFixed(1);
      const cPos = (high > low) ? ((px - low) / (high - low)) : 0.5;
      let badge = '', isAct = false;
      if (chg >= 2.0 && chg <= 6.8 && px <= chase * 1.005 && cPos >= 0.62 && ask1 > 0) {
        badge = ' <span style="background:#dc2626;color:#fff;padding:1px 6px;border-radius:4px;font-size:10.5px;font-weight:800">🔥未板强攻·距板+' + roomToZt + '%%(卖一' + Math.round(ask1) + '手可买)</span>';
        isAct = true;
      } else if (blo > 0 && px >= blo * 0.996 && px <= bhi * 1.008 && chg > -4.2 && ask1 > 0) {
        badge = ' <span style="background:#16a34a;color:#fff;padding:1px 6px;border-radius:4px;font-size:10.5px;font-weight:800">🟢回踩买点·距板+' + roomToZt + '%%</span>';
        isAct = true;
      } else {
        badge = ' <span style="background:#f1f5f9;color:#475569;padding:1px 5px;border-radius:4px;font-size:10px">未板·距板+' + roomToZt + '%%</span>';
      }

      if (ztOnlyAct && !isAct) { tr.style.display = 'none'; return; }
      tr.style.display = '';
      if (isAct) liveAct++;
      kept++;
      const pxTd = tr.querySelector('.live-px-td');
      const chgTd = tr.querySelector('.live-chg-td');
      const slot = tr.querySelector('.live-tag-slot');
      if (pxTd) pxTd.innerHTML = '<b>' + px.toFixed(2) + '</b>';
      if (chgTd) {
        chgTd.className = 'live-chg-td ' + (chg >= 0 ? 'up' : 'down');
        chgTd.textContent = (chg >= 0 ? '+' : '') + chg.toFixed(2) + '%%';
      }
      if (slot) slot.innerHTML = badge;
    });
    const stEl = document.getElementById('zt_live_stat');
    if (stEl) {
      stEl.textContent = '盘口时间 ' + (sampleTs || '最新收盘') + ' ｜ 当前真正可买未板 ' + kept + ' 只（实时起爆/到买点 ' + liveAct + ' 只）｜ 已实时剔除刚涨停 ' + purgedZt + ' 只、炸板/超幅 ' + purgedTrap + ' 只';
    }
  }
  window.ztRefreshLive = refreshZtLive;
  window.ztToggleActionOnly = function() {
    ztOnlyAct = !ztOnlyAct;
    const b = document.getElementById('zt_only_act_btn');
    b.textContent = '🔥 仅看盘中起爆/到买点: ' + (ztOnlyAct ? '开' : '关');
    b.style.background = ztOnlyAct ? '#16a34a' : 'rgba(255,255,255,.15)';
    refreshZtLive();
  };
  window.addEventListener('DOMContentLoaded', () => {
    refreshZtLive();
    setInterval(() => {
      const d = new Date();
      const bjH = (d.getUTCHours() + 8) %% 24, bjM = d.getUTCMinutes();
      const hm = bjH * 60 + bjM;
      if ((hm >= 9*60+25 && hm <= 11*60+32) || (hm >= 12*60+59 && hm <= 15*60+3)) refreshZtLive();
    }, 20000);
  });
})();
</script>
<div class="kpis">%(kpis)s</div>
%(blocks)s
<div class="card"><h2>V4.0 实战抓板过滤口径说明</h2><ul class="notes">
<li><b>母池三源合流</b>：自动打通「昨日/今日核心技术选票 + 近 10 日老票二波池 + 今早 09:25 集合竞价抢筹异动股」，对早盘主力抢筹后全天未封死、分时承接稳健的标的加挂 <code>🔥早盘抢筹·强承接</code> 置顶。</li>
<li><b>四重废板/诱多硬剔除</b>：① <b>一字涨停板</b>与 ② <b>精确涨停价已封死板</b>（含卖一挂单归零封死，精准覆盖低价股 &lt;9.8%% 涨停）买不进无尾盘扫描意义，统一移至表尾归档；③ <b>当日盘中曾触板炸板股</b>与 ④ <b>14:30 尾盘已涨超 +7.2%% 迟迟未封的高位悬空股</b>（及跌破防守位破位股）统一移入排雷栏，主表仅保留真正可买、盈亏比合理的蓄势活票。</li>
<li>客观技术形态与历史涨停基因统计（基准次日涨停率 %(base).2f%%），不构成任何买卖建议。</li>
</ul></div>
<footer>技术形态研究 · 早盘竞价异动×尾盘抓板合流 · 客观记录</footer>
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
    force_intraday = '--intraday' in sys.argv
    if '--date' in sys.argv:
        sim = sys.argv[sys.argv.index('--date') + 1]
    elif len(sys.argv) > 1 and not sys.argv[1].startswith('--'):
        sim = sys.argv[1]

    bj_dt = DU.bj_now()
    if sim and not force_intraday:
        proj = 1.0
    elif force_intraday:
        proj = 0.82
    else:
        maybe_refresh_intraday_snapshot(bj_dt)
        proj = 1.0 if bj_dt.hour >= 15 else elapsed_frac(bj_dt)

    is_intraday = (proj < 0.999)
    hq, asof = load_hq(sim)
    mmdd = DU.mmdd_of(asof)
    state, sh_close, sh_ma20 = market_state(asof, sim)
    signals, auc_meta, src_stat = load_signals(mmdd, asof, state=state)
    print('[三源信号合流] 合计 %d 只 (日期=%s, 今模=%d/昨承接=%d/10日老票=%d/今早09:25竞价异动=%d)'
          % (len(signals), asof, src_stat['today_model_n'], src_stat['yest_carry_n'],
             src_stat['inc_pool_n'], src_stat['morning_auc_n']), flush=True)

    # 先按 30-80 亿主板初筛，再拉实时五档盘口与日K做精确四重废板/炸板剔除
    pre_cand, excluded = [], []
    for sym, src in signals.items():
        it = hq.get(sym)
        if not it:
            continue
        b = board_of(sym)
        if not b or P.is_st(it.get('name', '')):
            continue
        mc = float(it.get('mktcap', 0) or 0) / 1e4
        if not (MC_MIN <= mc <= MC_MAX):
            excluded.append({'name': it.get('name'), 'mc': round(mc, 1), 'reason': '市值不在30-80'})
            continue
        pre_cand.append((sym, b, it, src, round(mc, 1)))

    live_ob = {} if (sim and not force_intraday) else fetch_live_orderbook_map([t[0] for t in pre_cand], asof)
    sim_date_full = DU.resolve_mmdd(sim) if sim else None

    def work(t):
        sym, b, it, src, mc = t
        kl = P.get_kline(sym, 130)
        if not kl:
            return sym, None, None
        return sym, features(kl, b, sim_date=sim_date_full, proj=proj), kl

    top3_sectors, sw_map = get_hot3_sectors(asof)
    rows, sealed, traps_filtered, failed, cold_filtered = [], [], [], [], []
    cand_map = {t[0]: (t[1], t[2], t[3], t[4]) for t in pre_cand}

    with ThreadPoolExecutor(max_workers=12) as ex:
        for f in as_completed([ex.submit(work, t) for t in pre_cand]):
            sym, ft, kl = f.result()
            b, it, src_set, mc = cand_map[sym]
            if not ft:
                failed.append(sym)
                continue

            ob = live_ob.get(sym) or {}
            target_d = sim_date_full or asof
            kl_has_today = (bool(kl) and kl[-1]['day'][:10] == target_d)
            kl_true_prev = ft['prev_px'] if kl_has_today else ft['px']

            prev_px = float(ob.get('prev') or it.get('settlement') or kl_true_prev or 0.0)
            cur_px = float(ob.get('cur') or it.get('trade') or (ft['px'] if kl_has_today else 0.0) or prev_px)
            open_px = float(ob.get('open') or it.get('open') or (ft['open_px'] if kl_has_today else cur_px) or cur_px)
            high_px = max(cur_px, float(ob.get('high') or it.get('high') or (ft['high_px'] if kl_has_today else cur_px) or cur_px))
            raw_low = float(ob.get('low') or it.get('low') or (ft['low_px'] if kl_has_today else cur_px) or cur_px)
            low_px = min(cur_px, raw_low) if raw_low > 0 else cur_px

            hq_chg = float(it.get('changepercent') or 0.0)
            real_chg = round((cur_px / prev_px - 1.0) * 100.0, 2) if prev_px > 0 else round(hq_chg, 2)
            lim_px = limit_px_10(prev_px) if prev_px > 0 else round(cur_px * 1.10, 2)

            # --- V4.1 零容忍净池：彻底剔除一字板、已封死涨停、卖一归零板、准涨停(>=9.55%)及冲板炸板股 ---
            is_oneword_sealed = (prev_px > 0 and open_px >= lim_px - 0.008 and low_px >= lim_px - 0.008 and cur_px >= lim_px - 0.008)
            is_ask_zero_sealed = bool(ob and ob.get('ask1_vol', 1) == 0 and ob.get('bid1_vol', 0) > 0)
            is_sealed_now = ((prev_px > 0 and cur_px >= lim_px - 0.008)
                             or is_ask_zero_sealed
                             or real_chg >= 9.55
                             or (not sim and hq_chg >= 9.65))

            if is_oneword_sealed:
                sealed.append({'sym': sym, 'name': it.get('name'), 'chg': real_chg,
                               'mc': mc, 'seal_type': '一字涨停·买不进', 'src': sorted(src_set)})
                continue
            if is_sealed_now:
                sealed.append({'sym': sym, 'name': it.get('name'), 'chg': real_chg,
                               'mc': mc, 'seal_type': '已封死涨停·买不进', 'src': sorted(src_set)})
                continue

            # 一字开盘炸板 或 盘中曾触及涨停炸开未回封
            if prev_px > 0 and open_px >= lim_px - 1e-6 and cur_px < lim_px - 1e-6:
                traps_filtered.append({'sym': sym, 'name': it.get('name'), 'px': cur_px, 'chg': real_chg,
                                       'mc': mc, 'reason': '⚠️一字开盘炸板·高危闷杀', 'src': sorted(src_set)})
                continue
            if prev_px > 0 and high_px >= lim_px - 1e-6 and cur_px < lim_px - 1e-6:
                traps_filtered.append({'sym': sym, 'name': it.get('name'), 'px': cur_px, 'chg': real_chg,
                                       'mc': mc, 'reason': '⚠️今日冲板%.2f炸开·防隔日核按钮' % high_px, 'src': sorted(src_set)})
                continue

            # 14:30 盘中尾盘版：剔除 >+7.2% 迟迟不封板的高位悬空股，以及大跌 <-4.5% 弱势股
            if is_intraday:
                if real_chg > INTRADAY_CHG_MAX:
                    traps_filtered.append({'sym': sym, 'name': it.get('name'), 'px': cur_px, 'chg': real_chg,
                                           'mc': mc, 'reason': '⚠️14:30高位悬空(>+7.2%未封)·盈亏比差', 'src': sorted(src_set)})
                    continue
                if real_chg < INTRADAY_CHG_MIN:
                    continue
            else:
                if real_chg < CHG_MIN_CLOSE:
                    continue

            # 检验今早 09:25 集合竞价抢筹异动股的盘中分时承接度
            am = auc_meta.get(sym)
            auc_strong = False
            auc_hold_badge = ''
            if am and am.get('open', 0) > 0:
                ao = am['open']
                # 若仅靠早盘竞价入选但盘中跌破竞价开盘价 -3.5% 且翻绿 -> 抢筹诱多证伪，直接淘汰！
                non_auc_tags = [tg for tg in src_set if not tg.startswith('⚡')]
                if cur_px < ao * 0.965 and real_chg < -1.5:
                    if not non_auc_tags:
                        traps_filtered.append({'sym': sym, 'name': it.get('name'), 'px': cur_px, 'chg': real_chg,
                                               'mc': mc, 'reason': '⚠️早盘抢筹后砸破开盘-3.5%·诱多证伪', 'src': sorted(src_set)})
                        continue
                elif cur_px >= ao * 0.992 and real_chg >= -0.5:
                    auc_strong = True
                    auc_hold_badge = '⚡早盘抢筹·强承接(开%.2f)' % ao
                else:
                    auc_hold_badge = '⚡早盘竞价异动(开%.2f)' % ao

            bp_obj = BP.calc_stock_buy_point(sym, kl, run_d=(sim_date_full or asof), primary_task='T5')
            # 14:30 尾盘若股价已跌破结构防守位 stop_px，直接剔除不接破位飞刀
            if is_intraday and bp_obj and cur_px < bp_obj['stop_px']:
                continue

            dna_obj = DNA.dna_info(sym, klines=kl)
            if ft['zt60'] == 0 and (dna_obj.get('count') or 0) == 0 and not auc_strong:
                cold_filtered.append({'sym': sym, 'name': it.get('name'), 'mc': mc})
                continue

            cl = classify(ft)
            amt_raw = float(it.get('amount', 0) or 0)
            amt_yi = round(amt_raw / 1e8, 2) if amt_raw > 1e5 else round(amt_raw / 1e4, 2)
            ind = sw_map.get(sym) or '—'
            is_hot = (ind in top3_sectors)
            sq = DNA.seal_quality(sym[2:])
            ft['px'] = round(cur_px, 2)

            rows.append({
                'sym': sym, 'code': sym[2:], 'name': it.get('name'),
                'board': b, 'industry': ind, 'is_hot': is_hot,
                'auc_strong': auc_strong, 'auc_hold_badge': auc_hold_badge,
                'in_yest_bp': ('★昨作战卡' in src_set),
                'seal_q': sq, 'bp': bp_obj, 'src': sorted(src_set),
                'chg': real_chg, 'px': round(cur_px, 2), 'amt': amt_yi,
                'mc': mc, 'turn': round(float(it.get('turnoverratio', 0) or 0), 2),
                'dna': dna_obj, 'f': ft,
                'profile': cl[0], 'hist_rate': cl[1], 'hist_n': cl[2],
            })

    groups = {}
    for r in rows:
        groups.setdefault(r['profile'], []).append(r)
    order = sorted(groups.keys(), key=lambda k: -max((x['hist_rate'] or 0) for x in groups[k]))
    # V4.0 组内排序：今早 09:25 竞价抢筹强承接置顶 -> 昨晚作战卡蓄势优先 -> 前三热门风口 -> 触板股性降序 -> 成交额降序
    groups = {
        k: sorted(
            groups[k],
            key=lambda x: (
                0 if x.get('auc_strong') else 1,
                0 if x.get('in_yest_bp') else 1,
                0 if x.get('is_hot') else 1,
                -((x.get('dna') or {}).get('count') or 0),
                -x['amt'],
            )
        )
        for k in order
    }
    sealed.sort(key=lambda x: -x['mc'])
    traps_filtered.sort(key=lambda x: -x['chg'])

    prof = get_profile()
    out = {
        'date': asof, 'mmdd': mmdd, 'sim': bool(sim), 'state': state,
        'sh_close': sh_close, 'sh_ma20': sh_ma20, 'proj': round(proj, 3),
        'source_stat': src_stat,
        'base_rate': prof.get('base', 2.37),
        'n': len(rows), 'n_sealed': len(sealed),
        'n_traps': len(traps_filtered),
        'n_excluded': len(excluded), 'n_cold_filtered': len(cold_filtered),
        'top3_sectors': top3_sectors,
        'groups': groups, 'sealed': sealed, 'traps_filtered': traps_filtered,
        'excluded': excluded, 'failed': failed,
    }
    jfn = '涨停潜力_%s.json' % mmdd
    hfn = '涨停潜力_%s.html' % mmdd
    json.dump(out, open(jfn, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    open(hfn, 'w', encoding='utf-8').write(render_html(out))
    print('[输出] %s + %s | 可买候选 %d(早盘抢筹强承接 %d) | 已剔封板/一字 %d | 已排雷炸板/悬空 %d'
          % (hfn, jfn, len(rows), sum(1 for r in rows if r.get('auc_strong')),
             len(sealed), len(traps_filtered)), flush=True)
    return out


if __name__ == '__main__':
    main()
