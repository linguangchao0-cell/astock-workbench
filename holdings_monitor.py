# -*- coding: utf-8 -*-
"""手头持仓股「买入点录入 & 明日走势五态预警」引擎（holdings_monitor.py · V3.5 定型版）。

双通道协同：
  1) 云端常态化自动盯盘（读取 my_holdings.json，已预置 002197 / 成本 8.636 / 仓位 15%）：
     每日 14:30 尾盘、15:05 收盘、20:40 联播预演自动评估浮盈亏安全垫、均线/MACD/量能结构、前高压力与支撑位，
     输出【五态走势预警灯】【明日精确止盈压力位 & 动态保本/止损红线】与【明日 09:25 三套应对剧本】，
     并直连次日 09:25:12 preopen_auction.py 在集合竞价表最顶端实时亮灯报警！
  2) 网页端手机/电脑免改代码即填即算（内嵌于 持仓走势预警_MMDD.html）：
     打开网页自动带出 my_holdings.json 中的持仓，随时可点「刷新全部实时行情」或增删新票，1 秒重算实时预警。

全部为基于公开量价与成本规则的客观风险管理测算，不构成任何买卖建议。
"""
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
import premarket_rehearsal as PR


def clean_code(c):
    s = str(c or '').strip().lower()
    return s[2:] if s.startswith(('sh', 'sz', 'bj')) else s


def to_sym(c):
    code = clean_code(c)
    if len(code) != 6 or not code.isdigit():
        return ''
    if code.startswith(('6', '9')):
        return 'sh' + code
    if code.startswith(('4', '8')):
        return 'bj' + code
    return 'sz' + code


def fmt_cost(v):
    """若成本含第三位小数（如 8.636）完整保留 3 位显示，否则保留 2 位。"""
    s3 = '%.3f' % float(v)
    return s3[:-1] if s3.endswith('0') else s3


def calc_macd_series(closes):
    if not closes:
        return [], [], []
    a12, a26, a9 = 2.0 / 13.0, 2.0 / 27.0, 2.0 / 10.0
    e12 = e26 = closes[0]
    dea = 0.0
    difs, deas, hists = [], [], []
    for i, c in enumerate(closes):
        if i > 0:
            e12 = a12 * c + (1.0 - a12) * e12
            e26 = a26 * c + (1.0 - a26) * e26
        dif = e12 - e26
        dea = dif if i == 0 else (a9 * dif + (1.0 - a9) * dea)
        difs.append(dif)
        deas.append(dea)
        hists.append((dif - dea) * 2.0)
    return difs, deas, hists


def load_user_holdings_config():
    fn = os.path.join(HERE, 'my_holdings.json')
    if not os.path.exists(fn):
        return []
    try:
        raw = json.load(open(fn, encoding='utf-8'))
    except Exception:
        return []
    arr = raw if isinstance(raw, list) else (raw.get('holdings') or [])
    out = []
    for item in arr:
        if not isinstance(item, dict):
            continue
        code = clean_code(item.get('code') or item.get('symbol') or item.get('代码') or '')
        if len(code) != 6 or not code.isdigit():
            continue
        bp_val = (item.get('buy_price') if item.get('buy_price') is not None
                  else (item.get('cost') if item.get('cost') is not None
                        else (item.get('price') if item.get('price') is not None else item.get('买入价'))))
        try:
            cost_px = round(float(bp_val), 3)
        except Exception:
            continue
        if cost_px <= 0:
            continue
        pos_raw = str(item.get('pos_pct') or item.get('position') or item.get('仓位') or '').strip()
        pos_str = (pos_raw + ('%' if pos_raw.replace('.', '').isdigit() else '')) if pos_raw else '未填仓位'
        note = str(item.get('note') or item.get('备注') or '').strip()
        out.append({
            'code': code,
            'symbol': to_sym(code),
            'name_hint': str(item.get('name') or item.get('名称') or '').strip(),
            'buy_price': cost_px,
            'pos_str': pos_str,
            'buy_date': str(item.get('buy_date') or item.get('买入日期') or '').strip(),
            'note': note,
        })
    return out


def load_latest_news_theme_lookup(run_d):
    eps, _ = PR.load_news_episodes_since(run_d)
    agg_themes, _ = PR.aggregate_episodes(eps)
    return agg_themes


def diagnose_single_holding(h, kl, q_hq, ind_name, agg_themes, phase_info):
    sym = h['symbol']
    cost = h['buy_price']
    disp_name = q_hq.get('name') or h['name_hint'] or h['code']
    is_st = ('ST' in disp_name.upper())
    lim_trig = 4.85 if is_st else (19.6 if sym.startswith(('sh688', 'sh689', 'sz300', 'sz301', 'sz302')) else 9.75)

    closes = [float(b['close']) for b in kl]
    highs = [float(b['high']) for b in kl]
    lows = [float(b['low']) for b in kl]
    vols = [float(b['volume']) for b in kl]

    cur_px = float(q_hq.get('trade') or closes[-1])
    prev_px = closes[-2] if len(closes) >= 2 else cur_px
    day_chg = float(q_hq.get('chg')) if q_hq.get('chg') is not None else ((cur_px / prev_px - 1.0) * 100.0 if prev_px > 0 else 0.0)
    pnl_pct = round((cur_px / cost - 1.0) * 100.0, 2)

    ma5_next = round((sum(closes[-4:]) + cur_px) / 5.0, 2) if len(closes) >= 4 else round(cur_px, 2)
    ma10 = round(sum(closes[-10:]) / 10.0, 2) if len(closes) >= 10 else ma5_next
    ma20 = round(sum(closes[-20:]) / 20.0, 2) if len(closes) >= 20 else ma10
    ma20_prev5 = round(sum(closes[-25:-5]) / 20.0, 2) if len(closes) >= 25 else ma20
    ma20_up = (ma20 >= ma20_prev5)

    _, _, hists = calc_macd_series(closes[-45:])
    h_cur = hists[-1] if hists else 0.0
    h_prev = hists[-2] if len(hists) >= 2 else h_cur
    macd_improving = (h_cur >= h_prev)

    v5_avg = (sum(vols[-6:-1]) / 5.0) if len(vols) >= 6 and sum(vols[-6:-1]) > 0 else (vols[-1] or 1.0)
    vol_ratio = round(vols[-1] / v5_avg, 2) if v5_avg > 0 else 1.0

    res20 = round(max(highs[-20:]), 2) if len(highs) >= 5 else round(cur_px * 1.05, 2)
    sup10 = round(min(lows[-10:]), 2) if len(lows) >= 5 else round(cur_px * 0.95, 2)

    bp_ref = BP.calc_stock_buy_point(sym, kl, run_d=None, primary_task='T1')
    struct_stop = bp_ref['stop_px'] if bp_ref else round(ma20 * 0.988, 2)
    struct_stop_lbl = bp_ref['stop_lbl'] if bp_ref else 'MA20下方'
    zt_avg = bp_ref.get('zt_avg') if bp_ref else None

    hit_themes = [th['theme'] for th in agg_themes
                  if h['code'] in th['member_codes'] or PR.industry_matches_theme(ind_name, th['theme'])]

    cost_cut_px = round(cost * 0.965, 2)  # 成本 -3.5% 风控线
    if pnl_pct >= 5.0:
        guard_px = round(max(cost * 1.01, min(cur_px * 0.972, ma5_next * 0.992)), 2)
        guard_lbl = '上移保本锁利线'
    elif pnl_pct >= 2.5:
        guard_px = round(max(cost * 1.002, struct_stop), 2)
        guard_lbl = '微盈保本线'
    else:
        guard_px = round(max(cost * 0.95, min(cost_cut_px, struct_stop) if struct_stop < cur_px else cost_cut_px), 2)
        guard_lbl = struct_stop_lbl if abs(guard_px - struct_stop) < 0.03 else '成本风控线'

    tp1_px = round(max(cur_px * 1.04, cost * 1.045, min(res20, cur_px * 1.07)), 2)
    tp2_px = round(max(tp1_px * 1.025, cur_px * 1.08), 2)

    is_zt_today = (day_chg >= lim_trig)
    upper_shadow = ((highs[-1] - cur_px) / cur_px * 100.0) if cur_px > 0 else 0.0

    if (cur_px < struct_stop and pnl_pct < 0) or pnl_pct <= -4.5 or (day_chg <= -5.0 and vol_ratio >= 1.3):
        warn_code = 'ALERT_CUT'
        warn_badge = '🚨 破位/触损警报·纪律截断'
        pos_action = '明日逢反抽减至 0%（禁补仓摊平）'
        summary = '收盘已跌破关键技术防守位（或浮亏触及风控线/放量大阴），首要任务是截断回撤保护本金。'
    elif cur_px < ma5_next and (not macd_improving or day_chg <= -2.0):
        warn_code = 'WARN_TRIM'
        warn_badge = '⚠️ 动能转弱预警·逢反抽减仓'
        pos_action = '反抽不过 %.2f 减半仓' % ma5_next
        summary = '股价跌落动态5日线（%.2f）下方且MACD走弱，明日重点看能否快速放量收复5日线。' % ma5_next
    elif pnl_pct >= 4.5 and not is_zt_today:
        warn_code = 'PROFIT_LOCK'
        warn_badge = '🎯 浮盈达标预警·分批锁利移保本'
        pos_action = '冲高 %.2f 锁利半仓 · 底仓守 %.2f' % (tp1_px, guard_px)
        summary = '当前浮盈 %+.2f%% 已具安全垫，防守线已自动上移至保本位 %.2f 元，杜绝坐过山车由盈转亏。' % (pnl_pct, guard_px)
    elif is_zt_today or (cur_px >= ma5_next and cur_px >= ma20 and macd_improving and day_chg >= 1.5):
        warn_code = 'STRONG_HOLD'
        warn_badge = '🚀 主升强势·沿5日线让利润奔跑'
        pos_action = '站稳 %.2f 续持 · 冲 %.2f 分批兑现' % (ma5_next, tp1_px)
        summary = '站稳动态5日线与20日线多头通道且量价配合良好，以动态5日线或断板作为移动止盈标尺。'
    else:
        warn_code = 'HOLD_PATIENT'
        warn_badge = '⏳ 缩量蓄势观察·守锚待变盘'
        pos_action = '未破 %.2f 持股待涨（勿盲目加仓）' % guard_px
        summary = '处于成本与均线附近蓄势（量比 %.2fx%s），上方第一压力看 %.2f，下方死守 %.2f 防守线。' % (
            vol_ratio, '·带长上影防抛压' if upper_shadow >= 3.2 else '', tp1_px, guard_px)

    if warn_code == 'ALERT_CUT':
        sc_up = '若明日 09:25 高开或早盘反抽至 %.2f~%.2f（动态5日线附近）量能不足，趁反抽果断减仓/离场换股' % (round(cur_px * 1.015, 2), ma5_next)
        sc_flat = '平开震荡反抽无力站回 %.2f 上方时择机出局，严禁在弱势破位趋势中补仓摊大仓位' % struct_stop
        sc_down = '09:25 若继续低开跌破 %.2f，开盘初段直接执行纪律截断，腾出资金等主线新机会' % round(min(cur_px * 0.985, guard_px), 2)
    elif warn_code == 'PROFIT_LOCK':
        sc_up = '09:25 高开或盘中冲高触及 【%.2f ~ %.2f】 压力带若未封板、分时跌破均价线，先止盈 1/2 锁定利润' % (tp1_px, tp2_px)
        sc_flat = '平开或微绿回踩动态5日线 %.2f 不破可留底仓观察，一旦反抽乏力择机落袋' % ma5_next
        sc_down = '任何时刻跌破上移后的保本锁利线 【%.2f 元】 全数止盈离场，确保本笔交易落袋赚钱' % guard_px
    else:
        sc_up = '09:25 高开 +1%%~+4%% 且放量：冲高观察 【%.2f】 压力位，带量封板则留仓，冲高回落破分时均线锁利半仓' % tp1_px
        sc_flat = '平开/微绿（-1.5%%~+1%%）：只要盘中回踩守住动态5日线 %.2f%s 则安心持股待放量' % (
            ma5_next, (' / 前板均价 %.2f' % zt_avg) if zt_avg else '')
        sc_down = '09:25 深低开或盘中有效跌破 【%.2f 元（%s）】 防守红线，按纪律止损/减仓截断回撤' % (guard_px, guard_lbl)

    return {
        'code': h['code'], 'symbol': sym, 'name': disp_name,
        'industry': ind_name or '—',
        'buy_price': cost, 'pos_str': h['pos_str'],
        'buy_date': h['buy_date'], 'note': h['note'],
        'cur_px': round(cur_px, 2), 'day_chg': round(day_chg, 2),
        'pnl_pct': pnl_pct, 'vol_ratio': vol_ratio,
        'ma5_next': ma5_next, 'ma10': ma10, 'ma20': ma20, 'ma20_up': ma20_up,
        'zt_avg': zt_avg, 'res20': res20, 'sup10': sup10,
        'tp1_px': tp1_px, 'tp2_px': tp2_px,
        'guard_px': guard_px, 'guard_lbl': guard_lbl,
        'warn_code': warn_code, 'warn_badge': warn_badge,
        'pos_action': pos_action, 'summary': summary,
        'news_themes': hit_themes,
        'scenarios': {'up': sc_up, 'flat': sc_flat, 'down': sc_down},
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

    holdings_cfg = load_user_holdings_config()
    phase_info = BP.detect_market_phase(run_d)

    hq_files = sorted(glob.glob('hq_cache_*.json'))
    hq = json.load(open(hq_files[-1], encoding='utf-8')) if hq_files else {}

    diagnosed = []
    if holdings_cfg:
        syms = [h['symbol'] for h in holdings_cfg]
        BSW.ensure_industry([s for s in syms if not s.startswith('bj')])
        sw_map = BSW.load_cache()
        kl_map = BP.get_kline_map(syms, target_d=run_d)
        agg_themes = load_latest_news_theme_lookup(run_d)

        for h in holdings_cfg:
            kl = [b for b in (kl_map.get(h['symbol']) or []) if b['day'][:10] <= run_d]
            if len(kl) < 10:
                continue
            item = diagnose_single_holding(
                h, kl, hq.get(h['symbol']) or {}, sw_map.get(h['symbol'], '—'), agg_themes, phase_info
            )
            diagnosed.append(item)

        order_map = {'ALERT_CUT': 0, 'WARN_TRIM': 1, 'PROFIT_LOCK': 2, 'STRONG_HOLD': 3, 'HOLD_PATIENT': 4}
        diagnosed.sort(key=lambda x: (order_map.get(x['warn_code'], 9), -abs(x['pnl_pct'])))

    payload = {
        'date': run_d,
        'mmdd': mmdd,
        'phase': phase_info,
        'seed_config': [{'code': x['code'], 'buy_price': x['buy_price'], 'pos_pct': x['pos_str'], 'note': x['note']} for x in holdings_cfg],
        'n_holdings': len(diagnosed),
        'holdings': diagnosed,
    }
    json.dump(payload, open('holdings_plan_%s.json' % mmdd, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    open('持仓走势预警_%s.html' % mmdd, 'w', encoding='utf-8').write(render_standalone_html(payload))
    print('[holdings] 持仓诊断完成 (%s) | 配置持仓 %d 只 -> 成功生成明日走势预警 %d 只'
          % (run_d, len(holdings_cfg), len(diagnosed)), flush=True)


HOLDINGS_CARD_CSS = """
.hd-entry-bar{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;background:linear-gradient(90deg,#f0fdf4,#ecfeff);border:1px solid #99f6e4;border-radius:12px;padding:12px 18px;margin-bottom:16px;font-size:13px;color:#0f172a}
.hd-entry-bar a{text-decoration:none;background:#0f766e;color:#fff;padding:6px 14px;border-radius:8px;font-weight:700;font-size:12.5px}
.hd-box{background:#fff;border-radius:15px;box-shadow:0 5px 20px rgba(15,23,42,.07);border:1.5px solid #99f6e4;overflow:hidden;margin-bottom:18px}
.hd-head{background:linear-gradient(135deg,#134e4a,#0f766e);color:#fff;padding:15px 20px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px}
.hd-head h2{font-size:17px;margin:0}.hd-head a{color:#fef08a;font-size:12.5px;font-weight:700;text-decoration:none;background:rgba(255,255,255,.15);padding:5px 11px;border-radius:7px}
.hd-tbl{width:100%;border-collapse:collapse;font-size:12.5px}
.hd-tbl th,.hd-tbl td{padding:9px 8px;border-bottom:1px solid #eef2f6;text-align:center;vertical-align:middle}
.hd-tbl th{background:#f8fafc;color:#334155;font-weight:700;white-space:nowrap}
.hd-tbl td.tl{text-align:left}
.wb-cut{display:inline-block;background:#dc2626;color:#fff;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.wb-trim{display:inline-block;background:#ffedd5;color:#c2410c;border:1px solid #fdba74;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.wb-lock{display:inline-block;background:#fef3c7;color:#92400e;border:1px solid #fde68a;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.wb-strong{display:inline-block;background:#fee2e2;color:#b91c1c;border:1px solid #fca5a5;padding:2px 8px;border-radius:6px;font-weight:800;font-size:11.5px}
.wb-hold{display:inline-block;background:#eff6ff;color:#1d4ed8;border:1px solid #bfdbfe;padding:2px 8px;border-radius:6px;font-weight:700;font-size:11.5px}
"""


def render_holdings_card_fragment(payload, tag):
    href = '持仓走势预警_%s.html' % tag
    items = payload.get('holdings') or []
    if not items:
        return (
            '<div class="hd-entry-bar">'
            '<span>💼 <b>手头持仓明日走势 & 买卖点预警器</b>：随时输入股票代码与买入成本价，1 秒测算明日压力止盈位、保本止损线与 09:25 三套走势剧本（亦可在仓库 <code>my_holdings.json</code> 填入代码开启每日竞价自动报警）</span>'
            '<a href="%s" target="_blank">打开持仓走势实时诊断器 →</a>'
            '</div>' % href
        )

    cls_map = {'ALERT_CUT': 'wb-cut', 'WARN_TRIM': 'wb-trim', 'PROFIT_LOCK': 'wb-lock',
               'STRONG_HOLD': 'wb-strong', 'HOLD_PATIENT': 'wb-hold'}
    trs = []
    for i, r in enumerate(items, 1):
        p_cls = 'up' if r['pnl_pct'] >= 0 else 'down'
        c_cls = 'up' if r['day_chg'] >= 0 else 'down'
        n_tag = (' <span class="news-ind">📺联播:%s</span>' % '/'.join(r['news_themes'][:2])) if r.get('news_themes') else ''
        sc = r['scenarios']
        trs.append(
            '<tr>'
            '<td><b>%d</b></td>'
            '<td class="tl"><b>%s</b> <span class="c-code">%s</span>%s<br><span class="c-sub">%s · ● 持仓 <b>%s</b> ●</span></td>'
            '<td>成本 <b>%s</b> → 现 <b>%.2f</b> (<span class="%s">%+.2f%%</span>)<br>'
            '浮盈亏：<b class="%s" style="font-size:13px">%+.2f%%</b></td>'
            '<td><span class="%s">%s</span><br><b style="font-size:11.5px;color:#0f172a">%s</b></td>'
            '<td class="c-sell">'
            '<div class="tp-line"><span class="tp-emp-box">【止盈/压力】%.2f ~ %.2f</span></div>'
            '<div class="sl-line"><span class="sl-emp-box">【%s】%.2f</span> <span class="c-sub">MA5 %.2f · MA20 %.2f</span></div>'
            '</td>'
            '<td class="tl" style="font-size:11.5px;line-height:1.5">'
            '<div style="color:#166534"><b>🟢冲高：</b>%s</div>'
            '<div style="color:#1e40af"><b>🔵平震：</b>%s</div>'
            '<div style="color:#991b1b"><b>🔴低破：</b>%s</div></td>'
            '</tr>'
            % (i, r['name'], r['code'], n_tag, r['industry'], r['pos_str'],
               fmt_cost(r['buy_price']), r['cur_px'], c_cls, r['day_chg'], p_cls, r['pnl_pct'],
               cls_map.get(r['warn_code'], 'wb-hold'), r['warn_badge'], r['pos_action'],
               r['tp1_px'], r['tp2_px'], r['guard_lbl'], r['guard_px'], r['ma5_next'], r['ma20'],
               sc['up'], sc['flat'], sc['down'])
        )

    return (
        '<div class="hd-box">'
        '<div class="hd-head"><h2>💼 我的持仓明日走势 & 止盈止损着重预警卡（共 %d 只 · 基准日 %s）</h2>'
        '<a href="%s" target="_blank">增删持仓 / 盘中实时重算 →</a></div>'
        '<div style="overflow-x:auto"><table class="hd-tbl"><thead><tr>'
        '<th>#</th><th>持仓标的 / 仓位</th><th>买入成本 vs 现价(浮盈亏)</th><th>明日五态预警 & 仓位动作</th>'
        '<th>💰 着重止盈压力 / 防守底线</th><th>明日 09:25 竞价 & 盘中三套走势应对预案</th>'
        '</tr></thead><tbody>%s</tbody></table></div></div>'
        % (len(items), payload.get('date', ''), href, ''.join(trs))
    )


def render_standalone_html(payload):
    tag = payload.get('mmdd', '')
    cloud_block = render_holdings_card_fragment(payload, tag) if payload.get('holdings') else ''
    seed_js = json.dumps(payload.get('seed_config') or [], ensure_ascii=False)

    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>手头持仓买入点录入 & 明日走势五态预警工作台 · __DATE__</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f1f5f9;color:#1e293b;padding:20px;line-height:1.55}
.wrap{max-width:1340px;margin:0 auto}
header{background:linear-gradient(135deg,#134e4a,#0f766e,#1e3a8a);color:#fff;border-radius:16px;padding:22px 26px;margin-bottom:16px}
header h1{font-size:21px;margin-bottom:6px}header p{font-size:12.5px;color:#ccfbf1}
.card{background:#fff;border-radius:14px;padding:20px 22px;box-shadow:0 4px 16px rgba(15,23,42,.06);margin-bottom:18px}
.card h2{font-size:16px;color:#0f172a;margin-bottom:10px;border-left:4px solid #0f766e;padding-left:10px}
.form-row{display:flex;flex-wrap:wrap;gap:10px;align-items:flex-end;background:#f8fafc;padding:14px 16px;border-radius:11px;border:1px solid #e2e8f0;margin-bottom:14px}
.fg{display:flex;flex-direction:column;gap:4px}
.fg label{font-size:12px;font-weight:700;color:#475569}
.fg input{padding:8px 11px;border:1px solid #cbd5e1;border-radius:8px;font-size:13.5px;width:155px;font-family:monospace}
.btn{cursor:pointer;border:0;border-radius:8px;padding:9px 16px;font-size:13px;font-weight:700;color:#fff;background:#0f766e}
.btn:hover{background:#115e59}
.btn.sec{background:#1d4ed8}.btn.sec:hover{background:#1e40af}
.btn.gray{background:#64748b}
.json-out{display:none;margin-top:12px;background:#0f172a;color:#e2e8f0;padding:14px;border-radius:10px;font-family:monospace;font-size:12px;white-space:pre-wrap}
.up{color:#c0392b;font-weight:700}.down{color:#15803d;font-weight:700}
.c-code{font-family:monospace;color:#64748b}.c-sub{color:#64748b;font-size:11px}
.c-sell{background:#fff9fa;text-align:left;white-space:nowrap;border-left:3px solid #e11d48}
.tp-line{margin-bottom:4px}
.tp-emp-box{display:inline-block;background:#fff1f2;color:#be123c;border:1px solid #fda4af;padding:1px 7px;border-radius:5px;font-weight:900;font-size:12px}
.sl-emp-box{display:inline-block;background:#ecfdf5;color:#047857;border:1px solid #6ee7b7;padding:1px 6px;border-radius:5px;font-weight:800;font-size:11px}
.news-ind{background:#fef3c7;color:#92400e;border:1px solid #fde68a;padding:1px 6px;border-radius:4px;font-size:11px;font-weight:700}
.del-btn{cursor:pointer;border:1px solid #fecaca;background:#fef2f2;color:#b91c1c;padding:2px 8px;border-radius:5px;font-size:11px;font-weight:700}
footer{text-align:center;color:#94a3b8;font-size:12px;margin-top:16px}
__CSS__
</style></head><body><div class="wrap">
<header>
  <h1>💼 手头持仓买入点录入 & 明日走势五态预警工作台（基准日 __DATE__）</h1>
  <p>输入你手上的股票代码 + 买入成本价 + 持仓仓位% → 实时拉取最新日K与盘口，自动测算【明日精确止盈压力位】【上移保本/止损红线】与【09:25三套走势预案】</p>
</header>

__CLOUD_BLOCK__

<div class="card">
  <h2>⚡ 网页实时持仓走势诊断器（手机/电脑免改代码即填即算 · 已自动同步预置持仓）</h2>
  <div class="form-row">
    <div class="fg"><label>股票代码（6位）</label><input id="in_code" placeholder="如 002197" maxlength="8"></div>
    <div class="fg"><label>你的买入成本价（元）</label><input id="in_cost" type="number" step="0.001" placeholder="如 8.636"></div>
    <div class="fg"><label>当前单票仓位（可选）</label><input id="in_pos" placeholder="如 15%" style="width:115px"></div>
    <div class="fg"><label>备注（可选）</label><input id="in_note" placeholder="如 底仓" style="width:130px"></div>
    <button class="btn" onclick="addAndDiagnose()">➕ 添加/更新并测算预警</button>
    <button class="btn sec" onclick="refreshAllHoldings()">🔄 刷新全部实时行情</button>
    <button class="btn gray" onclick="exportCloudJson()">📋 生成云端 my_holdings.json 配置</button>
  </div>
  <div id="status_msg" style="font-size:12.5px;color:#0f766e;margin-bottom:10px"></div>
  <div style="overflow-x:auto">
    <table class="hd-tbl">
      <thead><tr>
        <th>持仓标的 / 仓位</th><th>买入成本 vs 最新价(浮盈亏)</th><th>明日五态走势预警 & 仓位动作</th>
        <th>💰 着重止盈压力 / 保本止损线</th><th>明日 09:25 竞价 & 盘中三套应对剧本</th><th>操作</th>
      </tr></thead>
      <tbody id="live_tbody">
        <tr><td colspan="6" style="padding:22px;color:#64748b">正在加载预置持仓与实时行情...</td></tr>
      </tbody>
    </table>
  </div>
  <pre id="json_box" class="json-out"></pre>
</div>

<footer>客观量价结构与成本风险管理推演 · 不构成任何买卖建议</footer>
</div>

<script>
const LS_KEY = 'astock_v35_user_holdings';
const CLOUD_SEED = __SEED_JS__;
function getSaved() {
  try {
    let arr = JSON.parse(localStorage.getItem(LS_KEY) || '[]');
    if (!arr.length && CLOUD_SEED.length) {
      localStorage.setItem(LS_KEY, JSON.stringify(CLOUD_SEED));
      return CLOUD_SEED;
    }
    return arr;
  } catch(e) { return CLOUD_SEED || []; }
}
function saveList(arr) { localStorage.setItem(LS_KEY, JSON.stringify(arr)); }
function fmtCost(v) { let s = Number(v).toFixed(3); return s.endsWith('0') ? s.slice(0, -1) : s; }

function toSym(code) {
  let c = String(code || '').trim().toLowerCase().replace(/^(sh|sz|bj)/, '');
  if (!/^\d{6}$/.test(c)) return null;
  return ((c[0] === '6' || c[0] === '9') ? 'sh' : ((c[0] === '4' || c[0] === '8') ? 'bj' : 'sz')) + c;
}

function loadScript(url) {
  return new Promise((resolve) => {
    const s = document.createElement('script');
    s.src = url;
    s.charset = 'gbk';
    s.onload = () => { s.remove(); resolve(true); };
    s.onerror = () => { s.remove(); resolve(false); };
    document.head.appendChild(s);
  });
}

async function fetchStockData(sym) {
  const varName = '_kl_' + sym + '_' + Math.floor(Math.random()*100000);
  const klUrl = 'https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20' + varName + '=/CN_MarketDataService.getKLineData?symbol=' + sym + '&scale=240&ma=no&datalen=75';
  const qtUrl = 'https://qt.gtimg.cn/q=' + sym;
  await Promise.all([loadScript(klUrl), loadScript(qtUrl)]);
  const kl = window[varName] || [];
  delete window[varName];
  const qtRaw = window['v_' + sym] || '';
  let name = sym, livePx = 0, prevPx = 0, chg = 0;
  if (qtRaw && qtRaw.indexOf('~') > 0) {
    const f = qtRaw.split('~');
    name = f[1] || sym;
    livePx = parseFloat(f[3] || 0);
    prevPx = parseFloat(f[4] || 0);
    chg = parseFloat(f[32] || 0);
  }
  return { kl, name, livePx, prevPx, chg };
}

function calcMacdHist(closes) {
  if (!closes.length) return [];
  const a12 = 2/13, a26 = 2/27, a9 = 2/10;
  let e12 = closes[0], e26 = closes[0], dea = 0, out = [];
  for (let i = 0; i < closes.length; i++) {
    if (i > 0) { e12 = a12*closes[i] + (1-a12)*e12; e26 = a26*closes[i] + (1-a26)*e26; }
    const dif = e12 - e26;
    dea = (i === 0) ? dif : (a9*dif + (1-a9)*dea);
    out.push((dif - dea) * 2);
  }
  return out;
}

function diagnoseJS(item, data) {
  const kl = data.kl || [];
  if (kl.length < 10) return null;
  let closes = kl.map(x => parseFloat(x.close));
  let highs = kl.map(x => parseFloat(x.high));
  let lows = kl.map(x => parseFloat(x.low));
  let vols = kl.map(x => parseFloat(x.volume));
  const curPx = data.livePx > 0 ? data.livePx : closes[closes.length - 1];
  const dayChg = data.livePx > 0 ? data.chg : ((curPx / closes[closes.length - 2] - 1) * 100);
  if (data.livePx > 0 && Math.abs(curPx - closes[closes.length - 1]) / curPx > 0.002) {
    closes[closes.length - 1] = curPx;
    if (curPx > highs[highs.length - 1]) highs[highs.length - 1] = curPx;
    if (curPx < lows[lows.length - 1]) lows[lows.length - 1] = curPx;
  }
  const cost = parseFloat(item.buy_price);
  const pnl = ((curPx / cost - 1) * 100);
  const ma5n = (closes.slice(-4).reduce((a,b)=>a+b, 0) + curPx) / 5;
  const ma20 = closes.slice(-20).reduce((a,b)=>a+b, 0) / Math.min(20, closes.length);
  const res20 = Math.max(...highs.slice(-20));
  const hists = calcMacdHist(closes.slice(-45));
  const macdUp = hists.length >= 2 ? (hists[hists.length-1] >= hists[hists.length-2]) : true;
  const v5 = vols.slice(-6, -1).reduce((a,b)=>a+b, 0) / 5 || 1;
  const vr = vols[vols.length-1] / v5;
  const isSt = String(data.name || '').toUpperCase().indexOf('ST') >= 0;
  const limMult = isSt ? 105 : ((/^(300|301|688|689)/.test(item.code)) ? 120 : 110);

  let ztAvg = null, ztLow = null;
  for (let i = closes.length - 1; i >= Math.max(1, closes.length - 40); i--) {
    const lp = Math.round(closes[i-1] * limMult) / 100;
    if (closes[i] >= lp - 0.01) {
      ztAvg = (parseFloat(kl[i].open) + highs[i] + lows[i] + closes[i]) / 4;
      ztLow = lows[i];
      break;
    }
  }
  let structStop = (ztLow && ztLow < curPx && ztLow >= curPx * 0.90) ? (ztLow * 0.992) : (ma20 * 0.99);
  if (structStop >= curPx) structStop = curPx * 0.965;

  let guardPx, guardLbl;
  if (pnl >= 5.0) {
    guardPx = Math.max(cost * 1.01, Math.min(curPx * 0.972, ma5n * 0.992));
    guardLbl = '上移保本锁利线';
  } else if (pnl >= 2.5) {
    guardPx = Math.max(cost * 1.002, structStop);
    guardLbl = '微盈保本线';
  } else {
    guardPx = Math.max(cost * 0.95, Math.min(cost * 0.965, structStop));
    guardLbl = '风控止损底线';
  }
  const tp1 = Math.max(curPx * 1.04, cost * 1.045, Math.min(res20, curPx * 1.07));
  const tp2 = Math.max(tp1 * 1.025, curPx * 1.08);
  const limTrig = isSt ? 4.85 : (limMult === 120 ? 19.6 : 9.75);

  let badge, bCls, action, scUp, scFlat, scDown;
  if ((curPx < structStop && pnl < 0) || pnl <= -4.5 || (dayChg <= -5.0 && vr >= 1.3)) {
    badge = '🚨 破位/触损警报·纪律截断'; bCls = 'wb-cut';
    action = '明日逢反抽减至 0%（禁盲目补仓）';
    scUp = '早盘若反抽至 ' + (curPx*1.015).toFixed(2) + '~' + ma5n.toFixed(2) + ' 无量，趁反抽果断减仓/离场';
    scFlat = '平开反抽无力站回 ' + structStop.toFixed(2) + ' 上方择机截断，不摊平亏损';
    scDown = '09:25 若继续低开跌破 ' + Math.min(curPx*0.985, guardPx).toFixed(2) + '，开盘初段直接止损保护本金';
  } else if (curPx < ma5n && (!macdUp || dayChg <= -2.0)) {
    badge = '⚠️ 动能转弱预警·逢反抽减仓'; bCls = 'wb-trim';
    action = '反抽不过 ' + ma5n.toFixed(2) + ' 先减半仓';
    scUp = '明日反抽动态5日线 ' + ma5n.toFixed(2) + ' 若量能不足先减 1/2 仓位降风险';
    scFlat = '窄幅震荡重点盯 MA20(' + ma20.toFixed(2) + ') 与防守线 ' + guardPx.toFixed(2);
    scDown = '跌破防守底线 ' + guardPx.toFixed(2) + ' 清仓换股';
  } else if (pnl >= 4.5 && dayChg < limTrig) {
    badge = '🎯 浮盈达标预警·锁利移保本'; bCls = 'wb-lock';
    action = '冲高 ' + tp1.toFixed(2) + ' 锁利半仓 · 底仓守 ' + guardPx.toFixed(2);
    scUp = '冲高 【' + tp1.toFixed(2) + '~' + tp2.toFixed(2) + '】 未封板且破分时均线时止盈半仓锁利';
    scFlat = '回踩动态5日线 ' + ma5n.toFixed(2) + ' 不破留底仓让利润奔跑';
    scDown = '跌破上移后的保本线 【' + guardPx.toFixed(2) + '】 全数止盈，确保本单必赚不亏';
  } else if (dayChg >= limTrig || (curPx >= ma5n && curPx >= ma20 && macdUp && dayChg >= 1.5)) {
    badge = '🚀 主升强势·沿5日线格局'; bCls = 'wb-strong';
    action = '站稳 ' + ma5n.toFixed(2) + ' 续持 · 冲 ' + tp1.toFixed(2) + ' 分批锁利';
    scUp = '09:25 高开看 【' + tp1.toFixed(2) + '】 突破力度，封板续留，炸板不回封兑现半仓';
    scFlat = '回踩动态5日线 ' + ma5n.toFixed(2) + ' 承接有力继续格局持有';
    scDown = '放量跌破 ' + guardPx.toFixed(2) + ' 止盈/止损离场';
  } else {
    badge = '⏳ 缩量蓄势观察·守锚待涨'; bCls = 'wb-hold';
    action = '未破 ' + guardPx.toFixed(2) + ' 耐心持股';
    scUp = '早盘放量高开突破 【' + tp1.toFixed(2) + '】 转入主升，无量冲高可做日内差价';
    scFlat = '平开微绿守住动态5日线 ' + ma5n.toFixed(2) + (ztAvg ? (' / 前板均 ' + ztAvg.toFixed(2)) : '') + ' 安心待涨';
    scDown = '有效跌破 【' + guardPx.toFixed(2) + '】 按纪律止损截断';
  }
  return {
    code: item.code, name: data.name, pos: item.pos_pct || '未填', note: item.note || '',
    cost, curPx, dayChg, pnl, ma5n, ma20, tp1, tp2, guardPx, guardLbl,
    badge, bCls, action, scUp, scFlat, scDown
  };
}

async function refreshAllHoldings() {
  const list = getSaved();
  const tbody = document.getElementById('live_tbody');
  const msg = document.getElementById('status_msg');
  if (!list.length) {
    tbody.innerHTML = '<tr><td colspan="6" style="padding:22px;color:#64748b">当前暂无持仓记录，请在上方输入代码与买入成本价添加。</td></tr>';
    msg.textContent = '';
    return;
  }
  msg.textContent = '⏳ 正在实时拉取 ' + list.length + ' 只持仓股的最新日K线与盘口测算明日剧本...';
  let rowsHtml = [];
  for (let i = 0; i < list.length; i++) {
    const it = list[i];
    const sym = toSym(it.code);
    if (!sym) continue;
    const data = await fetchStockData(sym);
    const r = diagnoseJS(it, data);
    if (!r) {
      rowsHtml.push('<tr><td><b>' + it.code + '</b></td><td colspan="4">暂未获取到有效K线，请核对6位A股代码</td><td><button class="del-btn" onclick="removeHolding(' + i + ')">删除</button></td></tr>');
      continue;
    }
    const pCls = r.pnl >= 0 ? 'up' : 'down';
    const cCls = r.dayChg >= 0 ? 'up' : 'down';
    rowsHtml.push(
      '<tr>' +
      '<td class="tl"><b>' + r.name + '</b> <span class="c-code">' + r.code + '</span><br><span class="c-sub">● 仓位 <b>' + r.pos + '</b> ●' + (r.note ? (' · ' + r.note) : '') + '</span></td>' +
      '<td>成本 <b>' + fmtCost(r.cost) + '</b> → 现 <b>' + r.curPx.toFixed(2) + '</b> (<span class="' + cCls + '">' + (r.dayChg>=0?'+':'') + r.dayChg.toFixed(2) + '%</span>)<br>浮盈亏：<b class="' + pCls + '" style="font-size:13px">' + (r.pnl>=0?'+':'') + r.pnl.toFixed(2) + '%</b></td>' +
      '<td><span class="' + r.bCls + '">' + r.badge + '</span><br><b style="font-size:11.5px">' + r.action + '</b></td>' +
      '<td class="c-sell"><div class="tp-line"><span class="tp-emp-box">【止盈/压力】' + r.tp1.toFixed(2) + ' ~ ' + r.tp2.toFixed(2) + '</span></div>' +
      '<div><span class="sl-emp-box">【' + r.guardLbl + '】' + r.guardPx.toFixed(2) + '</span> <span class="c-sub">MA5 ' + r.ma5n.toFixed(2) + ' · MA20 ' + r.ma20.toFixed(2) + '</span></div></td>' +
      '<td class="tl" style="font-size:11.5px;line-height:1.5">' +
      '<div style="color:#166534"><b>🟢冲高：</b>' + r.scUp + '</div>' +
      '<div style="color:#1e40af"><b>🔵平震：</b>' + r.scFlat + '</div>' +
      '<div style="color:#991b1b"><b>🔴低破：</b>' + r.scDown + '</div></td>' +
      '<td><button class="del-btn" onclick="removeHolding(' + i + ')">移除</button></td></tr>'
    );
  }
  tbody.innerHTML = rowsHtml.join('');
  msg.textContent = '✅ 已基于最新实时行情完成 ' + list.length + ' 只持仓股的明日走势与止盈止损推演。';
}

function addAndDiagnose() {
  const cRaw = document.getElementById('in_code').value.trim().replace(/^(sh|sz|bj)/i, '');
  const costVal = parseFloat(document.getElementById('in_cost').value);
  const posVal = document.getElementById('in_pos').value.trim();
  const noteVal = document.getElementById('in_note').value.trim();
  if (!/^\d{6}$/.test(cRaw) || !(costVal > 0)) {
    alert('请输入正确的 6 位股票代码（如 002197）与大于 0 的买入成本价！');
    return;
  }
  let list = getSaved().filter(x => x.code !== cRaw);
  list.unshift({ code: cRaw, buy_price: costVal, pos_pct: posVal || '15%', note: noteVal });
  saveList(list);
  document.getElementById('in_code').value = '';
  document.getElementById('in_cost').value = '';
  refreshAllHoldings();
}

function removeHolding(idx) {
  let list = getSaved();
  list.splice(idx, 1);
  saveList(list);
  refreshAllHoldings();
}

function exportCloudJson() {
  const list = getSaved();
  const box = document.getElementById('json_box');
  const txt = JSON.stringify({ holdings: list }, null, 2);
  box.style.display = 'block';
  box.textContent = '// 复制以下全部内容粘贴到你 GitHub 仓库根目录的 my_holdings.json 保存，即可同步更新云端每日 09:25 竞价自动报警名单：\n' + txt;
  if (navigator.clipboard) navigator.clipboard.writeText(txt);
}

window.addEventListener('DOMContentLoaded', () => {
  refreshAllHoldings();
});
</script>
</body></html>""".replace('__DATE__', str(payload.get('date', ''))).replace('__CLOUD_BLOCK__', cloud_block).replace('__CSS__', HOLDINGS_CARD_CSS).replace('__SEED_JS__', seed_js)


if __name__ == '__main__':
    main()
