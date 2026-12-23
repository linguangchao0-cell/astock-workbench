# -*- coding: utf-8 -*-
"""Mac 冷启动一键历史回补脚本（backfill_history.py）。

用途：
  新环境没有原工作台积累的历史 *_MMDD.json 与 daily_review 胜率底座时，运行本脚本：
  1) 一次并发拉取沪深主板非 ST 全市场（约 3100 只）近 260 日 K 线并写入本地共享缓存；
  2) 在本地内存按真实历史截面回放最近 N 个交易日（默认 35 个交易日，约两个月）的：
     涨停池 + 10 大选股模型（①-⑩）+ 沪主板 1.3 倍放量 + ⑥⑦⑧⑨卡片统计基准；
  3) 自动运行 daily_review 滚动复盘、涨停潜力画像回测、高胜率埋伏七窗口，并生成最新交易日全套 HTML/XLSX 报表与 index.html 总导航。

用法：
  python3 backfill_history.py              # 默认回补最近 35 个交易日
  python3 backfill_history.py --days=50    # 指定回补天数
"""
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal, ROUND_HALF_UP

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import consolidation9_screen as C9
import daily_limitup as DLU
import date_utils as DU
import dormant_burst_screen as DB8
import greentrend_screen as G1
import oversold_watch as OS4
import platform_pullback_screen as P7
import wave_descent_daily_screen as W3

HDR = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://finance.sina.com.cn'}
KCACHE_FN = 'profile_kline_cache.json'


def fetch_ohlcv(sym, n=260):
    url = ('https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData'
           '?symbol=%s&scale=240&ma=no&datalen=%d' % (sym, n))
    for _ in range(3):
        try:
            req = urllib.request.Request(url, headers=HDR)
            raw = urllib.request.urlopen(req, timeout=15).read().decode('utf-8', 'ignore')
            arr = json.loads(raw)
            if arr and len(arr) >= 35:
                return sym, [{
                    'day': x['day'][:10],
                    'open': float(x['open']),
                    'high': float(x['high']),
                    'low': float(x['low']),
                    'close': float(x['close']),
                    'volume': float(x['volume']),
                } for x in arr]
        except Exception:
            time.sleep(0.35)
    return sym, None


def limit_px_10(prev_c):
    return float(Decimal(str(prev_c * 1.10)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def build_kline_universe(pool, latest_day):
    kc = {}
    if os.path.exists(KCACHE_FN):
        try:
            kc = json.load(open(KCACHE_FN, encoding='utf-8'))
        except Exception:
            kc = {}
    todo = [s for s in pool if s not in kc or not kc[s] or kc[s][-1]['day'] < latest_day or len(kc[s]) < 140]
    print('[1/5] 全市场主板候选 %d 只 | 已缓存 %d | 待拉取260日K线 %d 只...'
          % (len(pool), len(pool) - len(todo), len(todo)), flush=True)
    if todo:
        done = 0
        with ThreadPoolExecutor(max_workers=12) as ex:
            futs = {ex.submit(fetch_ohlcv, s, 260): s for s in todo}
            for f in as_completed(futs):
                s, arr = f.result()
                done += 1
                if arr:
                    kc[s] = arr
                if done % 250 == 0 or done == len(todo):
                    print('  K线进度 %d/%d (有效 %d)' % (done, len(todo), len(kc)), flush=True)
        json.dump(kc, open(KCACHE_FN, 'w', encoding='utf-8'), ensure_ascii=False)
    return kc


def replay_day(d_str, prev_d_str, sh_kl, pool, kc, lu_by_day):
    mmdd = DU.mmdd_of(d_str)
    # 大盘多空状态
    sh_slice = [b for b in sh_kl if b['day'] <= d_str]
    sh_closes = [b['close'] for b in sh_slice]
    sh_c = sh_closes[-1]
    sh_prev = sh_closes[-2] if len(sh_closes) >= 2 else sh_c
    sh_ma20 = sum(sh_closes[-20:]) / min(20, len(sh_closes))
    sh_chg = round((sh_c / sh_prev - 1) * 100, 2) if sh_prev else 0.0
    mkt_cn = '多头' if sh_c >= sh_ma20 else '空头'
    mkt_obj = {'state': mkt_cn, 'sh_close': round(sh_c, 2), 'ma20': round(sh_ma20, 2), 'date': d_str}

    h_t1, h_t2, h_t3_all, h_t4_strict, h_t4_near = [], [], [], [], []
    h_t5, h_t6_rev, h_t6_watch, h_t7, h_t8, h_t9, h_t10, h_vs = [], [], [], [], [], [], [], []

    prev_lu_codes = {x['code'] for x in lu_by_day.get(prev_d_str, []) if int(x.get('lbc') or 1) == 1}

    for sym, it in pool.items():
        kl_full = kc.get(sym)
        if not kl_full:
            continue
        # 定位当日索引
        kl = [b for b in kl_full if b['day'] <= d_str]
        if len(kl) < 35 or kl[-1]['day'] != d_str:
            continue
        closes = [b['close'] for b in kl]
        vols = [b['volume'] for b in kl]
        highs = [b['high'] for b in kl]
        lows = [b['low'] for b in kl]
        cur = closes[-1]
        prev_c = closes[-2]
        if prev_c <= 0 or cur <= 0:
            continue
        chg = round((cur / prev_c - 1) * 100, 2)
        amt_yi = round(cur * vols[-1] / 1e8, 2)
        # 市值按当日价格相对最新价比例折算，贴近历史真实截面
        cur_latest = float(it.get('trade') or cur) or cur
        mc_latest = float(it.get('mktcap', 0) or 0) / 1e4
        mc_yi = round(mc_latest * (cur / cur_latest), 1) if mc_latest else 0.0
        turn = round(float(it.get('turnoverratio', 0) or 0), 2)
        name = it.get('name', sym)
        code = sym[2:]

        dif, dea, hist = G1.calc_macd(closes)
        i = len(closes) - 1
        d_val, e_val, h_val = dif[i], dea[i], hist[i]
        ma5 = sum(closes[-5:]) / 5
        ma10 = sum(closes[-10:]) / 10
        ma20 = sum(closes[-20:]) / 20
        ma20_5ago = sum(closes[-25:-5]) / 20 if len(closes) >= 25 else None

        # 连续绿柱/红柱天数
        gd = 0
        j = i
        while j >= 0 and hist[j] < 0:
            gd += 1
            j -= 1
        rd = 0
        j = i
        while j >= 0 and hist[j] > 0:
            rd += 1
            j -= 1

        # ① 绿柱 1-7 天 + 上升趋势（1-2天初段严档过滤 + 绿柱缩短拐点）
        if d_val < e_val and 1 <= gd <= 7 and ma20_5ago is not None and cur > ma20 and ma20 > ma20_5ago:
            strong = ma5 > ma10 > ma20 and cur > ma20
            vol_sh5 = (vols[-1] < sum(vols[-6:-1]) / 5.0) if len(vols) >= 6 and sum(vols[-6:-1]) > 0 else False
            h_shrk = (i >= 1 and hist[i] > hist[i - 1])
            chg20 = (cur / closes[-21] - 1) * 100 if len(closes) >= 21 else 0.0
            dailies = [(closes[k] / closes[k - 1] - 1) * 100 for k in range(max(1, len(closes) - 19), len(closes))]
            steady = (abs((cur / ma20 - 1) * 100) <= 5) and (chg20 <= 15) and ((max(dailies) if dailies else 0) <= 8)
            if not (gd in (1, 2) and not (strong or (steady and vol_sh5))):
                h_t1.append({
                    'name': name, 'symbol': sym, 'trade': round(cur, 2), 'chg': chg,
                    'hist_shrink': h_shrk, 'vol_shrink5': vol_sh5,
                    'days': gd, 'hist': round(h_val, 3), 'trend': '强势' if strong else '宽松',
                    'steady': steady, 'chg20': round(chg20, 2),
                    'ma5': round(ma5, 2), 'ma10': round(ma10, 2), 'ma20': round(ma20, 2),
                    'amount_yi': amt_yi, 'turn': turn, 'mktcap_yi': mc_yi,
                })

        # ② 长绿柱贴零轴转红 & ⑩ 绿柱贴零轴
        chg20_2 = (cur / closes[-21] - 1) * 100 if len(closes) >= 21 else 999.0
        if abs(chg20_2) <= 10 and cur > ma20:
            gb = 0
            if rd > 0:
                jj = i - rd
                while jj >= 0 and hist[jj] < 0:
                    gb += 1
                    jj -= 1
            neg20 = [abs(x) for x in hist[-21:-1] if x < 0] if len(hist) >= 21 else []
            avg_neg20 = (sum(neg20) / len(neg20)) if neg20 else 0.0
            st2 = None
            if h_val < 0 and 1 <= gd <= 10 and abs(h_val) <= 0.05 and avg_neg20 <= 0.04:
                st2 = '绿柱末期'
            elif h_val > 0 and rd <= 5 and abs(h_val) <= 0.04 and 1 <= gb <= 10:
                st2 = '刚转红'
            if st2:
                h_t2.append({
                    'name': name, 'symbol': sym, 'trade': round(cur, 2), 'chg': chg,
                    'state': st2, 'green_days': gd, 'red_days': rd, 'hist': round(h_val, 3),
                    'green_before': gb, 'avg_neg20': round(avg_neg20, 3), 'chg20': round(chg20_2, 2),
                    'ma5': round(ma5, 2), 'ma10': round(ma10, 2), 'ma20': round(ma20, 2),
                    'amount_yi': amt_yi, 'turn': turn, 'mktcap_yi': mc_yi,
                })
            if h_val < 0 and 1 <= gd <= 10 and abs(h_val) <= 0.05:
                h_t10.append({
                    'name': name, 'symbol': sym, 'trade': round(cur, 2), 'chg': chg,
                    'days': gd, 'hist': round(h_val, 3), 'chg20': round(chg20_2, 2),
                    'ma5': round(ma5, 2), 'ma10': round(ma10, 2), 'ma20': round(ma20, 2),
                    'amount_yi': amt_yi, 'turn': turn, 'mktcap_yi': mc_yi,
                })

        # ③ 峰谷回落
        if len(closes) >= 90:
            ma60 = sum(closes[-60:]) / 60
            ma60_5ago = sum(closes[-65:-5]) / 60
            if ma20_5ago and cur > ma20 and ma20 > ma20_5ago and cur > ma60 and ma60 > ma60_5ago:
                peaks, troughs = W3.wave_features(closes)
                if len(peaks) >= 3 and len(troughs) >= 3:
                    down_days = [min(t for t in troughs if t > p) - p for p in peaks if any(t > p for t in troughs)]
                    if len(down_days) >= 2:
                        cv_down, mean_down = W3.seg_stats(down_days)
                        tr_prices = [closes[-80 + t] for t in troughs]
                        hh = len(tr_prices) // 2
                        if cv_down is not None and statistics.mean(tr_prices[hh:]) > statistics.mean(tr_prices[:hh]):
                            lp_i, lt_i = max(peaks), max(troughs)
                            if lp_i > lt_i:
                                p_px = closes[-80 + lp_i]
                                retr = (cur / p_px - 1) * 100
                                if retr <= -3.0:
                                    prev_t = [t for t in troughs if t < lp_i]
                                    dt_tr = round((cur / closes[-80 + prev_t[-1]] - 1) * 100, 1) if prev_t else None
                                    h_t3_all.append({
                                        'name': name, 'symbol': sym, 'trade': round(cur, 2), 'chg': chg,
                                        'chg20': round(chg20_2, 2), 'cv_down': round(cv_down, 2),
                                        'cv_raw': cv_down, 'mean_down': mean_down,
                                        'retr_from_peak': round(retr, 1), 'days_after_peak': 79 - lp_i,
                                        'dist_prev_trough': dt_tr, 'peaks': len(peaks), 'troughs': len(troughs),
                                        'ma20': round(ma20, 2), 'ma60': round(ma60, 2),
                                        'amount_yi': amt_yi, 'turn': turn, 'mktcap_yi': mc_yi,
                                    })

        # ④ 超跌回踩
        if chg <= -5.0 and 3 <= gd <= 10 and ma20_5ago and ma20 > ma20_5ago:
            dev = (cur / ma20 - 1) * 100
            if -12.0 <= dev < 0:
                sg = OS4.seg_stats(hist)
                if sg:
                    seg_ok = sg['bal'] <= OS4.BAL_MAX and sg['cv'] <= OS4.CV_MAX
                    rec4 = {
                        'name': name, 'symbol': sym, 'last_day': d_str, 'close': round(cur, 2),
                        'chg': chg, 'hist': round(h_val, 4), 'green_days': gd, 'ma20': round(ma20, 2),
                        'dev': round(dev, 2), 'ma20_slope': round((ma20 / ma20_5ago - 1) * 100, 2),
                        'seg': sg, 'seg_ok': seg_ok, 'chg_prev': chg,
                        'amount_yi': amt_yi, 'turn': turn, 'mktcap_yi': mc_yi,
                    }
                    if seg_ok:
                        h_t4_strict.append(rec4)
                    else:
                        h_t4_near.append(rec4)

        # ⑤ 首板次日回踩（阴阳分层量比与首板实体中位防守）
        if code in prev_lu_codes and len(kl) >= 25 and kl[-2]['day'] == prev_d_str:
            prev5_v = sum(vols[-7:-2]) / 5
            zt_vr = vols[-2] / prev5_v if prev5_v else 0
            v_sh = vols[-1] / vols[-2] if vols[-2] else 9
            zt_mid = (kl[-2]['open'] + kl[-2]['close']) / 2.0
            sh_ok = (v_sh <= 1.4) if chg >= -1.5 else (v_sh <= 1.0 and cur >= zt_mid * 0.99)
            if (ma20_5ago and ma20 > ma20_5ago and 0.95 <= zt_vr <= 5.0
                    and sh_ok and chg >= -7.0 and lows[-1] > lows[-2] and highs[-1] < highs[-2]):
                h_t5.append({
                    'ok': True, 'name': name, 'code': code, 'symbol': sym,
                    'trade': round(cur, 2), 'chg': chg, 'ma20': round(ma20, 2), 'ma20_up': True,
                    'zt_vol_ratio': round(zt_vr, 2), 'vol_shrink': round(v_sh, 3),
                    'zt_low': round(lows[-2], 2), 'td_low': round(lows[-1], 2),
                    'zt_high': round(highs[-2], 2), 'td_high': round(highs[-1], 2),
                    'amount_yi': amt_yi, 'ltsz_yi': mc_yi, 'hs_zt': turn,
                })

        # ⑥ 深跌首板破位反包
        if len(kl) >= 60:
            n_k = len(kl)
            up = [False] * n_k
            for x_i in range(1, n_k):
                up[x_i] = closes[x_i] >= limit_px_10(closes[x_i - 1]) - 1e-9
            if any(up[max(1, i - 9):i + 1]):
                for j_z in range(i, max(i - 9, 20) - 1, -1):
                    if not up[j_z] or any(up[x_i] for x_i in range(j_z - 20, j_z)):
                        continue
                    b_v = sum(vols[j_z - 5:j_z]) / 5
                    if not b_v or not (1.0 <= vols[j_z] / b_v <= 5.0):
                        continue
                    pos250 = (closes[j_z] / max(highs[:j_z + 1]) - 1) * 100
                    tier = '核心档' if pos250 <= -30 else '观察档'
                    wash = None
                    for d_w in range(j_z + 2, min(j_z + 6, i) + 1):
                        if (vols[d_w] <= 0.8 * vols[j_z] and lows[d_w] < lows[j_z]
                                and not up[d_w] and not any(up[x_i] for x_i in range(j_z + 1, d_w))):
                            wash = d_w
                            break
                    if wash is not None and wash + 1 <= i <= wash + 2 and up[i] and not any(up[x_i] for x_i in range(wash + 1, i)):
                        (h_t6_rev if tier == '核心档' else h_t6_watch).append({
                            'code': code, 'name': name, 'sym': sym, 'symbol': sym, 'tier': tier, 'status': 'REVERSAL',
                            'zt_day': kl[j_z]['day'], 'zt_close': round(closes[j_z], 2), 'zt_low': round(lows[j_z], 2),
                            'zt_vr': round(vols[j_z] / b_v, 2), 'pos250': round((closes[i] / max(highs) - 1) * 100, 1),
                            'wash_day': kl[wash]['day'], 'wash_vr': round(vols[wash] / vols[j_z], 2),
                            'wash_chg': round((closes[wash] / closes[wash - 1] - 1) * 100, 2),
                            'sig_day': d_str, 'sig_vr': round(vols[i] / vols[j_z], 2), 'close': round(cur, 2),
                            'left': 0, 'note': '次日开盘买；若一字开盘放弃'
                        })
                    elif wash is not None and i < wash + 2:
                        h_t6_watch.append({
                            'code': code, 'name': name, 'sym': sym, 'symbol': sym, 'tier': tier, 'status': 'WAITING',
                            'zt_day': kl[j_z]['day'], 'zt_close': round(closes[j_z], 2), 'zt_low': round(lows[j_z], 2),
                            'zt_vr': round(vols[j_z] / b_v, 2), 'pos250': round(pos250, 1),
                            'wash_day': kl[wash]['day'], 'wash_vr': round(vols[wash] / vols[j_z], 2),
                            'wash_chg': round((closes[wash] / closes[wash - 1] - 1) * 100, 2),
                            'sig_day': '', 'sig_vr': None, 'close': round(cur, 2),
                            'left': wash + 2 - i, 'note': '反包窗口剩 %d 个交易日' % (wash + 2 - i)
                        })
                    break

        # ⑦ 平台回踩
        if len(kl) >= 60:
            it_sim = dict(it, amount=amt_yi * 1e8, mktcap=mc_yi * 1e4)
            r7 = P7.judge(sym, it_sim, kl[-90:])
            if r7:
                h_t7.append(r7)

        # ⑧ 地量→放量
        if len(kl) >= 62:
            r8 = DB8.judge(sym, kl[-70:])
            if r8:
                r8.update({'name': name, 'amount_yi': amt_yi, 'turn': turn, 'mktcap_yi': mc_yi})
                h_t8.append(r8)

        # ⑨ 首板洗盘 5-10 天（首次触发）
        if len(kl) >= 42:
            kl70 = kl[-70:]
            r9 = C9.judge(sym, kl70)
            if r9 and not C9.judge(sym, kl70[:-1]):
                r9.update({'name': name, 'amount_yi': amt_yi, 'turn': turn})
                h_t9.append(r9)

        # 沪主板 1.3 倍放量 (sh60 独立报表原口径) + V3.8 深主板 (sz00 + 3%~18%换手) 1.3 倍良性放量伴侣
        if (sym.startswith('sh60') or sym.startswith('sz00')) and kl[-2]['day'] == prev_d_str and vols[-2] > 0:
            if chg < 9.8 and cur < limit_px_10(prev_c) - 0.001:
                v_ratio = vols[-1] / vols[-2]
                if v_ratio >= 1.3 and 30.0 <= mc_yi <= 80.0:
                    o_last, h_last, l_last = kl[-1]['open'], highs[-1], lows[-1]
                    wick_ok = ((cur - l_last) / (h_last - l_last) >= 0.55) if h_last > l_last else True
                    q_ok = (chg > 0 and cur >= o_last and cur >= ma20 and wick_ok and v_ratio <= 3.8)
                    q_tag = '良性进攻' if q_ok else ('放量收阴·防派发' if chg <= 0 else '长上影/巨量分歧')
                    item_vs = {
                        'quality_ok': q_ok, 'quality_tag': q_tag,
                        'name': name, 'symbol': sym, 'code': code, 'trade': round(cur, 2),
                        'chg': chg, 'ratio': round(v_ratio, 2), 'amount_yi': amt_yi,
                        'mktcap_yi': mc_yi, 'turn': turn,
                    }
                    if sym.startswith('sh60'):
                        h_vs.append(item_vs)
                    elif q_ok and (turn <= 0 or 3.0 <= turn <= 18.0):
                        h_vs_sz.append(dict(item_vs, quality_tag='良性进攻(深活跃换手)'))

    # 排序并落盘各模型 JSON
    if mkt_cn == '空头':
        h_t1.sort(key=lambda x: -x['amount_yi'])
        h_t2.sort(key=lambda x: -x['amount_yi'])
    else:
        _ord = {4: 0, 3: 1, 5: 2, 6: 3, 7: 4, 2: 5, 1: 6}
        h_t1.sort(key=lambda x: (_ord.get(x['days'], 9), 0 if x['steady'] else 1, 0 if x.get('hist_shrink') else 1, -x['amount_yi']))
        h_t2.sort(key=lambda x: (0 if x['state'] == '绿柱末期' else 1, -x['amount_yi']))

    h_t3 = [r for r in h_t3_all if r['cv_down'] <= 0.70]
    h_t3.sort(key=lambda x: (0 if (x.get('mean_down') and x['days_after_peak'] >= 0.6 * x['mean_down']) else 1, -x['amount_yi']))
    sens = {}
    for lim in ('0.5', '0.6', '0.7', '0.8', '0.9'):
        lf = float(lim)
        sel = sorted([r for r in h_t3_all if r['cv_raw'] <= lf], key=lambda x: -x['amount_yi'])
        sens[lim] = {'count': len(sel), 'names': ['%s(%s,CV%.2f)' % (r['name'], r['symbol'], r['cv_down']) for r in sel[:25]]}

    h_t4_strict.sort(key=lambda x: x['chg'])
    h_t4_near.sort(key=lambda x: (x['seg']['bal'], x['chg']))
    for arr in (h_t5, h_t7, h_t8, h_t9, h_t10):
        arr.sort(key=lambda x: -x['amount_yi'])
    h_vs.sort(key=lambda x: (0 if x.get('quality_ok') else 1, -x['ratio'], -x['amount_yi']))
    h_vs_sz.sort(key=lambda x: (-x['ratio'], -x['amount_yi']))

    json.dump({'date': d_str, 'market': mkt_obj, 'hits': h_t1}, open('greentrend_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False)
    json.dump({'date': d_str, 'market': mkt_obj, 'hits': h_t2}, open('longgreen_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False)
    json.dump({'date': d_str, 'market': mkt_obj, 'cv_limit': 0.70, 'sensitivity': sens, 'hits': h_t3}, open('wave_descent_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False)
    json.dump({'date': d_str, 'market': {'state': 'bull' if mkt_cn == '多头' else 'bear', 'sh_close': sh_c, 'ma20': round(sh_ma20, 2), 'chg': sh_chg, 'date': d_str},
               'market_down': sh_chg < 0, 'n': len(h_t4_strict), 'items': h_t4_strict, 'n_near': len(h_t4_near[:8]), 'near': h_t4_near[:8]},
              open('oversold_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False)
    json.dump({'date': d_str, 'today': d_str, 'zt_day': prev_d_str, 'hits': h_t5, 'first_zt_total': len(prev_lu_codes)}, open('first_zt_pb_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False)
    json.dump({'date': d_str, 'pool_n': len(prev_lu_codes), 'pool_days': [], 'pool_missing': [], 'hits': h_t6_rev, 'watch': h_t6_watch}, open('reversal_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False)
    json.dump({'date': d_str, 'today': d_str, 'hits': h_t7, 'pool_total': len(pool)}, open('platform_pb_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False)
    json.dump({'date': d_str, 'today': d_str, 'hits': h_t8}, open('dormant_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False)
    json.dump({'date': d_str, 'today': d_str, 'hits': h_t9}, open('cons9_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False)
    json.dump({'date': d_str, 'market': mkt_obj, 'hits': h_t10}, open('near_zero_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False)
    json.dump({'date': d_str, 'today': d_str, 'yest_day': prev_d_str, 'ratio_min': 1.3, 'mktcap_range': [30.0, 80.0], 'pool': len(pool), 'hits': h_vs},
              open('volume_surge_sh_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False)
    json.dump({'date': d_str, 'today': d_str, 'yest_day': prev_d_str, 'ratio_min': 1.3, 'turn_range': [3.0, 18.0], 'mktcap_range': [30.0, 80.0], 'pool': len(pool), 'hits': h_vs_sz},
              open('volume_surge_sz_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False)


def build_limitup_history(replay_days, pool, kc):
    """构建回放窗口内的 daily_limitup_MMDD.json（优先东财涨停池，缺失自动用本地日K合成）。"""
    lu_by_day = {}
    print('[2/5] 构建近 %d 个交易日涨停池记录...' % len(replay_days), flush=True)
    for d_str in replay_days:
        mmdd = DU.mmdd_of(d_str)
        fn = 'daily_limitup_%s.json' % mmdd
        if os.path.exists(fn):
            try:
                recs = json.load(open(fn, encoding='utf-8')).get('hits', [])
                if recs:
                    lu_by_day[d_str] = recs
                    continue
            except Exception:
                pass
        ymd = d_str.replace('-', '')
        raw_pool, total = DLU.fetch_pool(ymd)
        if raw_pool:
            recs = DLU.clean(raw_pool)
        else:
            # 本地日K合成涨停池兜底
            recs = []
            for sym, it in pool.items():
                kl = kc.get(sym)
                if not kl:
                    continue
                days = [b['day'] for b in kl]
                if d_str not in days:
                    continue
                idx = days.index(d_str)
                if idx < 1:
                    continue
                c0, c1 = kl[idx - 1]['close'], kl[idx]['close']
                if c0 > 0 and c1 >= limit_px_10(c0) - 1e-6:
                    lbc = 1
                    k = idx - 1
                    while k >= 1 and kl[k - 1]['close'] > 0 and kl[k]['close'] >= limit_px_10(kl[k - 1]['close']) - 1e-6:
                        lbc += 1
                        k -= 1
                    recs.append({
                        'code': sym[2:], 'name': it.get('name', sym), 'mk': '沪' if sym.startswith('sh') else '深',
                        'board': '主板', 'price': round(c1, 2), 'chg': round((c1 / c0 - 1) * 100, 2),
                        'hy': '主板', 'lbc': lbc, 'zbc': 0, 'fbt': '14:00:00', 'lbt': '14:00:00',
                        'fbt_raw': 140000, 'fund_yi': 0.5, 'amount_yi': round(c1 * kl[idx]['volume'] / 1e8, 2),
                        'hs': round(float(it.get('turnoverratio', 0) or 0), 2),
                        'ltsz_yi': round(float(it.get('mktcap', 0) or 0) / 1e4, 2), 'tshare_yi': 0.0,
                        'stat_days': lbc, 'stat_ct': lbc, 'zt_stat': ('%d天%d板' % (lbc, lbc)) if lbc >= 2 else '首板',
                    })
        lu_by_day[d_str] = recs
        json.dump({'date': ymd, 'total': len(recs), 'hits': recs, 'by_hy': [], 'ladder': []},
                  open(fn, 'w', encoding='utf-8'), ensure_ascii=False)
    return lu_by_day


def write_shared_kline_caches(kc, latest_mmdd):
    """将 260 日 K 线同步写入 daily_review 与 pick_daily_track 缓存，避免重复请求。"""
    tuple_cache = {s: [[b['day'], b['close'], b['high']] for b in kl] for s, kl in kc.items() if kl}
    json.dump(tuple_cache, open('kline_cache_%s.json' % latest_mmdd, 'w', encoding='utf-8'))
    json.dump(tuple_cache, open('pdt_kline_cache.json', 'w', encoding='utf-8'))
    json.dump(tuple_cache, open('extra_kline_cache.json', 'w', encoding='utf-8'))


def run_step(desc, cmd):
    print('  -> %s: %s' % (desc, ' '.join(cmd)), flush=True)
    r = subprocess.run([sys.executable] + cmd, cwd=HERE)
    if r.returncode != 0:
        print('  [warn] %s 返回码 %d' % (desc, r.returncode), flush=True)


def main():
    n_days = 35
    for a in sys.argv[1:]:
        if a.startswith('--days='):
            n_days = max(10, min(120, int(a.split('=')[1])))

    t0 = time.time()
    _, sh_kl = fetch_ohlcv('sh000001', 260)
    if not sh_kl:
        raise SystemExit('[FATAL] 无法拉取上证指数 sh000001 日K，请检查网络')
    cal = [b['day'] for b in sh_kl]
    latest_d = cal[-1]
    latest_mmdd = DU.mmdd_of(latest_d)
    replay_days = cal[-(n_days + 1):]  # 多取前 1 日供首板回踩与放量环比使用
    print('=== A股选股工作台 · Mac 冷启动历史回补 ===')
    print('最新已收盘交易日: %s | 回补区间: %s ~ %s (%d 个交易日)'
          % (latest_d, replay_days[1], latest_d, len(replay_days) - 1), flush=True)

    raw_all = G1.get_all_pool()
    # 保存最新全市场行情缓存
    hq_map = {}
    for sym, r in raw_all.items():
        hq_map[sym] = {
            'name': r.get('name', ''),
            'trade': float(r['trade']) if r.get('trade') not in (None, '') else None,
            'prev': float(r['settlement']) if r.get('settlement') not in (None, '') else None,
            'open': float(r['open']) if r.get('open') not in (None, '') else None,
            'high': float(r['high']) if r.get('high') not in (None, '') else None,
            'low': float(r['low']) if r.get('low') not in (None, '') else None,
            'chg': float(r['changepercent']) if r.get('changepercent') not in (None, '') else None,
            'amount_yi': round(float(r['amount']) / 1e8, 2) if r.get('amount') else None,
            'mktcap_yi': round(float(r['mktcap']) / 1e4, 1) if r.get('mktcap') else None,
            'turn': float(r['turnoverratio']) if r.get('turnoverratio') not in (None, '') else None,
        }
    json.dump(hq_map, open('hq_cache_%s.json' % latest_d.replace('-', ''), 'w', encoding='utf-8'), ensure_ascii=False)

    pool = {s: it for s, it in raw_all.items()
            if not G1.is_st(it.get('name', '')) and not G1.exclude_board(s)}
    kc = build_kline_universe(pool, latest_d)
    kc['sh000001'] = sh_kl
    write_shared_kline_caches(kc, latest_mmdd)

    lu_by_day = build_limitup_history(replay_days, pool, kc)

    print('[3/5] 本地逐日回放 10 大选股模型与沪主板放量 (%d 天)...' % (len(replay_days) - 1), flush=True)
    for idx in range(1, len(replay_days)):
        d_cur, d_prev = replay_days[idx], replay_days[idx - 1]
        replay_day(d_cur, d_prev, sh_kl, pool, kc, lu_by_day)
        if idx % 5 == 0 or idx == len(replay_days) - 1:
            print('  已回放 %d/%d -> %s' % (idx, len(replay_days) - 1, d_cur), flush=True)

    print('[4/5] 生成滚动回测复盘底座与涨停画像...', flush=True)
    run_step('每日选股复盘', ['daily_review.py', latest_mmdd])
    run_step('涨停潜力画像回测', ['bt_zt_profile.py'])
    run_step('沪主板放量环境回测', ['volume_regime_bt.py'])
    run_step('买点锚点历史回溯校准', ['buy_point_engine.py', '--calibrate-only', '--date=%s' % latest_d])

    # 回补最近 5 个交易日的高胜率埋伏 JSON，供逐日跟踪与交叉重合完整联动
    for d_hw in replay_days[-5:]:
        run_step('高胜率埋伏(%s)' % d_hw, ['high_win_screen.py', '--date=%s' % d_hw])

    print('[5/5] 生成最新交易日 (%s) 全套 HTML / XLSX 交付报表与 index.html 总导航...' % latest_d, flush=True)
    run_step('当日涨停板块明细', ['daily_limitup.py', latest_d.replace('-', '')])
    run_step('收盘每日总表(HTML+16表XLSX)', ['gen_daily_all.py', latest_mmdd])
    run_step('沪主板1.3倍放量页', ['volume_surge_sh_daily.py'])
    run_step('高胜率总表(30-80亿)', ['winner_pool_daily.py', '--date=%s' % latest_d])
    run_step('涨停潜力画像表', ['limit_up_predict.py', '--date', latest_mmdd])
    run_step('全选票30-80亿汇总', ['all_picks_3080.py', '--date=%s' % latest_d])
    run_step('T+1真实进出场与09:25竞价套路回测', ['t1_auction_backtest.py', '--date=%s' % latest_d])
    run_step('选票参考买点与锚点回溯表', ['buy_point_engine.py', '--date=%s' % latest_d])
    run_step('选票逐日跟踪', ['pick_daily_track.py', latest_mmdd])
    run_step('交叉重合与申万热门板块', ['cross_overlap_daily.py', '--date=%s' % latest_d])
    run_step('近6日选票蓄势孵化跟踪', ['incubation_tracker.py', '--date=%s' % latest_d])
    # 先回补近5日作战卡与老票雷达底座，确保首日即有完整 5 日实盘复盘成绩单
    for _d5 in replay_days[-7:-1]:
        run_step('老票雷达(%s)' % _d5, ['incubation_tracker.py', '--date=%s' % _d5])
        run_step('实战作战卡(%s)' % _d5, ['battle_plan_daily.py', '--date=%s' % _d5])
    run_step('老票雷达(%s)' % latest_d, ['incubation_tracker.py', '--date=%s' % latest_d])
    run_step('全选票涨停漏板回溯与作战卡自进化', ['missed_zt_attribution.py', '--date=%s' % latest_d])
    run_step('明日实战浓缩作战卡(进化版)', ['battle_plan_daily.py', '--date=%s' % latest_d])
    run_step('近5日作战卡T+1实盘复盘成绩单', ['battle_review_tracker.py', '--date=%s' % latest_d])
    run_step('新闻联播产业链梳理', ['news_chain.py'])
    run_step('联播风口×下一交易日盘前预演', ['premarket_rehearsal.py'])
    run_step('手头持仓明日走势五态预警', ['holdings_monitor.py', '--date=%s' % latest_d])
    run_step('总导航门户 index.html', ['nightly_links.py'])

    print('\n=== 历史回补与全套初始化全部完成（总耗时 %.1f 分钟）===' % ((time.time() - t0) / 60.0))
    print('请直接在 Finder 双击打开 index.html 查看全部报表！')


if __name__ == '__main__':
    main()
