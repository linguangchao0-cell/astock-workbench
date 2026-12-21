# -*- coding: utf-8 -*-
"""沪主板「昨天 → 今天放量」每日筛选（独立定时任务，通用交易日口径）。

口径（按用户澄清，固定如下）：
  1) 只看沪主板 sh60 开头，剔除科创板 sh688/689、深市、北交所、ST/退市；
  2) 当天涨停的一律剔除（涨幅≥9.8% 或收盘触及涨停价）；
  3) 只比「昨天」和「今天」两个交易日的量：今天量 / 昨天量 ≥ 1.3；
     「昨天」= 运行日 D 往前第 1 个交易日（上证交易日历 days[-2]），动态定位、不硬编码；
  4) 只保留总市值 30-80 亿的标的；
  5) 不做地量/近9涨停/回撤等额外判断，纯看量能放大。
输出：volume_surge_sh_{MMDD}.json + 沪主板放量_{MMDD}.html（纯静态、自带样式、含多空状态条）。

用法：python3 volume_surge_sh_daily.py [MMDD]
客观量能统计，放量有涨有跌，不构成买卖建议。
"""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import platform_pullback_screen as P  # noqa: E402
import buy_point_engine as BP
try:
    import noon_inject as _ni
except Exception:
    _ni = None

RATIO_MIN = 1.3
ZT_CHG = 9.8
MKTCAP_MIN = 30.0   # 仅保留总市值下限（亿元）
MKTCAP_MAX = 80.0   # 仅保留总市值上限（亿元）


def _kline(sym, n=25):
    url = ("https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_data=/CN_MarketDataService.getKLineData"
           f"?symbol={sym}&scale=240&ma=no&datalen={n}")
    for _ in range(3):
        try:
            txt = P.http_get(url)
            s, e = txt.find("["), txt.rfind("]")
            if s >= 0:
                arr = json.loads(txt[s:e + 1])
                return _ni.append(sym, arr) if _ni else arr
        except Exception:
            time.sleep(0.4)
    return None


def _market():
    fn = os.path.join(HERE, 'greentrend_%s.json' % time.strftime('%m%d'))
    if os.path.exists(fn):
        mk = json.load(open(fn, encoding='utf-8')).get('market')
        if mk and mk.get('sh_close') is not None and mk.get('ma20') is not None:
            return mk.get('state', '多头'), float(mk['sh_close']), float(mk['ma20'])
    try:
        kl = P.get_kline('sh000001', 60)
        c = [float(k['close']) for k in kl]
        return ('空头' if c[-1] < sum(c[-20:]) / 20 else '多头'), c[-1], sum(c[-20:]) / 20
    except Exception:
        return None, None, None


def main():
    days = P.sh_days(10)
    if len(days) < 2:
        print('[FATAL] 交易日历不足，无法定位昨天')
        sys.exit(1)
    d_today, d_yest = days[-1], days[-2]
    mmdd = d_today.replace('-', '')[4:]

    pool = P.get_all_pool()
    sh = {s: it for s, it in pool.items()
          if s.startswith('sh60') and not P.is_st(it.get('name', ''))}
    print('[sh] 沪主板池 %d 只 | 今天 %s 昨天 %s，拉日K...' % (len(sh), d_today, d_yest), flush=True)

    def work(sym):
        arr = _kline(sym)
        if not arr:
            return sym, None
        vol = {x['day'][:10]: float(x['volume']) for x in arr}
        close = {x['day'][:10]: float(x['close']) for x in arr}
        bar_map = {x['day'][:10]: x for x in arr}
        closes_seq = [float(x['close']) for x in arr]
        ma20_v = (sum(closes_seq[-20:]) / 20.0) if len(closes_seq) >= 20 else None
        return sym, (vol, close, bar_map, ma20_v)

    raw = {}
    with ThreadPoolExecutor(max_workers=16) as ex:
        for f in as_completed([ex.submit(work, s) for s in sh]):
            s, r = f.result()
            if r:
                raw[s] = r
    print('[sh] 有效K %d，计算命中...' % len(raw), flush=True)

    hits = []
    for sym, (vol, close, bar_map, ma20_v) in raw.items():
        if d_today not in vol or d_yest not in vol or vol[d_yest] <= 0:
            continue
        it = sh[sym]
        chg = float(it.get('changepercent', 0) or 0)
        # 剔除当天涨停
        if chg >= ZT_CHG:
            continue
        if d_yest in close and d_today in close and close[d_today] >= round(close[d_yest] * 1.1, 2) - 0.001:
            continue
        ratio = vol[d_today] / vol[d_yest]
        if ratio < RATIO_MIN:
            continue
        mktcap_yi = round(float(it.get('mktcap', 0) or 0) / 1e4, 1)
        # 只保留市值 30-80 亿
        if mktcap_yi < MKTCAP_MIN or mktcap_yi > MKTCAP_MAX:
            continue
        b_td = bar_map.get(d_today) or {}
        o_p = float(b_td.get('open') or close[d_today])
        h_p = float(b_td.get('high') or close[d_today])
        l_p = float(b_td.get('low') or close[d_today])
        c_p = close[d_today]
        upper_wick_ok = ((c_p - l_p) / (h_p - l_p) >= 0.55) if h_p > l_p else True
        above_ma20 = (ma20_v is None) or (c_p >= ma20_v)
        # K线质量分层：收阳 + 站上MA20 + 无长上影 + 温和放量(<=3.8倍) 归为「良性放量进攻」，其余标为「分歧观察」
        q_ok = (chg > 0 and c_p >= o_p and above_ma20 and upper_wick_ok and ratio <= 3.8)
        q_tag = '良性进攻' if q_ok else ('放量收阴·防派发' if chg <= 0 else '长上影/巨量分歧')
        hits.append({
            'quality_ok': q_ok, 'quality_tag': q_tag,
            'name': it.get('name', ''), 'symbol': sym, 'code': sym[2:],
            'trade': float(it.get('trade', 0) or 0), 'chg': round(chg, 2),
            'ratio': round(ratio, 2),
            'amount_yi': round(float(it.get('amount', 0) or 0) / 1e8, 2),
            'mktcap_yi': mktcap_yi,
            'turn': round(float(it.get('turnoverratio', 0) or 0), 2),
        })
    hits.sort(key=lambda x: (0 if x.get('quality_ok') else 1, -x['ratio'], -x['amount_yi']))
    _bp_map = BP.compute_for_symbols({h['symbol']: 'VS' for h in hits}, run_d=d_today)
    for h in hits:
        h['bp'] = _bp_map.get(h['symbol'])

    jout = {'today': d_today, 'yest_day': d_yest, 'ratio_min': RATIO_MIN,
            'mktcap_range': [MKTCAP_MIN, MKTCAP_MAX],
            'pool': len(sh), 'hits': hits}
    jfn = os.path.join(HERE, 'volume_surge_sh_%s.json' % mmdd)
    json.dump(jout, open(jfn, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

    # 刷新多/空环境回测（含当日新信号），失败不阻断、沿用旧 json
    try:
        import subprocess
        r = subprocess.run([sys.executable, 'volume_regime_bt.py'], timeout=240,
                           capture_output=True, text=True)
        if r.returncode != 0:
            print('[环境回测刷新失败，沿用旧 json]', r.stderr[-200:], flush=True)
        else:
            print('[环境回测已刷新]', flush=True)
    except Exception as e:
        print('[环境回测刷新跳过]', e, flush=True)

    state, shc, ma20 = _market()
    html = _render(mmdd, d_today, d_yest, hits, state, shc, ma20)
    hfn = os.path.join(HERE, '沪主板放量_%s.html' % mmdd)
    open(hfn, 'w', encoding='utf-8').write(html)
    print('[输出] %s / %s | 命中 %d 只 | 大盘%s' % (jfn, hfn, len(hits), state or '未知'))
    try:
        _build_sz_benign_surge(pool, d_today, d_yest, mmdd, work)
    except Exception as _sze:
        print('[sz-companion] 跳过:', _sze, flush=True)



def _build_sz_benign_surge(pool, d_today, d_yest, mmdd, work_fn):
    """V3.8 后台共振伴侣：在不改变独立《沪主板放量》sh60 原表口径的前提下，
    同步扫描深市主板（sz00：000/001/002/003 非ST）30~80亿 + 3%~18%活跃换手 + 1.3~3.8倍阳线良性放量，
    输出 volume_surge_sz_MMDD.json 供作战卡、涨停潜力表、30-80亿主表与10日老票雷达消除沪深偏科。"""
    sz_cands = {}
    for s, it in pool.items():
        if not s.startswith('sz00') or P.is_st(it.get('name', '')):
            continue
        mc = round(float(it.get('mktcap', 0) or 0) / 1e4, 1)
        chg = float(it.get('changepercent', 0) or 0)
        turn = float(it.get('turnoverratio', 0) or 0)
        if not (MKTCAP_MIN <= mc <= MKTCAP_MAX):
            continue
        if not (0.0 < chg < ZT_CHG):
            continue
        if not (3.0 <= turn <= 18.0):
            continue
        sz_cands[s] = it

    sz_hits = []
    if sz_cands:
        raw_sz = {}
        with ThreadPoolExecutor(max_workers=16) as ex:
            for f in as_completed([ex.submit(work_fn, s) for s in sz_cands]):
                s, r = f.result()
                if r:
                    raw_sz[s] = r
        for sym, (vol, close, bar_map, ma20_v) in raw_sz.items():
            if d_today not in vol or d_yest not in vol or vol[d_yest] <= 0:
                continue
            if d_yest in close and d_today in close and close[d_today] >= round(close[d_yest] * 1.1, 2) - 0.001:
                continue
            ratio = vol[d_today] / vol[d_yest]
            if not (RATIO_MIN <= ratio <= 3.8):
                continue
            it = sz_cands[sym]
            b_td = bar_map.get(d_today) or {}
            o_p = float(b_td.get('open') or close[d_today])
            h_p = float(b_td.get('high') or close[d_today])
            l_p = float(b_td.get('low') or close[d_today])
            c_p = close[d_today]
            wick_ok = ((c_p - l_p) / (h_p - l_p) >= 0.55) if h_p > l_p else True
            above_ma20 = (ma20_v is None) or (c_p >= ma20_v)
            if not (c_p >= o_p and above_ma20 and wick_ok):
                continue
            sz_hits.append({
                'quality_ok': True, 'quality_tag': '良性进攻(深活跃换手)',
                'name': it.get('name', ''), 'symbol': sym, 'code': sym[2:],
                'trade': float(it.get('trade', 0) or 0),
                'chg': round(float(it.get('changepercent', 0) or 0), 2),
                'ratio': round(ratio, 2),
                'amount_yi': round(float(it.get('amount', 0) or 0) / 1e8, 2),
                'mktcap_yi': round(float(it.get('mktcap', 0) or 0) / 1e4, 1),
                'turn': round(float(it.get('turnoverratio', 0) or 0), 2),
            })
        sz_hits.sort(key=lambda x: (-x['ratio'], -x['amount_yi']))

    sz_fn = os.path.join(HERE, 'volume_surge_sz_%s.json' % mmdd)
    json.dump({
        'date': d_today, 'today': d_today, 'yest_day': d_yest,
        'ratio_min': RATIO_MIN, 'turn_range': [3.0, 18.0],
        'mktcap_range': [MKTCAP_MIN, MKTCAP_MAX],
        'pool': len(sz_cands), 'hits': sz_hits,
    }, open(sz_fn, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('[sz-companion] 输出 %s | 深主板良性活跃放量 %d 只' % (sz_fn, len(sz_hits)), flush=True)

CSS = """
*{box-sizing:border-box;}body{margin:0;padding:24px;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;background:#f5f6f8;color:#1f2329;line-height:1.6;}
.wrap{max-width:1100px;margin:0 auto;}h1{font-size:22px;margin:0 0 4px;}.sub{color:#8a8f99;font-size:13px;margin-bottom:18px;}
.card{background:#fff;border-radius:10px;padding:18px 20px;margin-bottom:16px;box-shadow:0 1px 3px rgba(0,0,0,.05);}
.meta{background:#f7f8fa;border-radius:8px;padding:10px 14px;font-size:13px;color:#4e5969;margin:8px 0;}
.warn{background:#fff1f0;border:1px solid #ffccc7;color:#cf1322;border-radius:8px;padding:12px 16px;font-size:14px;margin-bottom:16px;}
.concl{background:#f6ffed;border:1px solid #b7eb8f;color:#237804;border-radius:8px;padding:12px 16px;font-size:14px;margin-bottom:16px;}
.tblwrap{overflow-x:auto;margin-top:10px;}table{width:100%;border-collapse:collapse;font-size:13px;white-space:nowrap;}
th,td{border:1px solid #ebedf0;padding:8px 10px;text-align:center;}th{background:#f2f3f5;font-weight:600;}.tl{text-align:left;}
.up{color:#cf1322;font-weight:600;}.dn{color:#237804;font-weight:600;}.disc{font-size:12px;color:#8a8f99;margin-top:14px;}
"""


def _regime_card():
    """读取 volume_regime_bt.json，渲染多/空环境回测卡；文件缺失则不显示。"""
    fn = os.path.join(HERE, 'volume_regime_bt.json')
    if not os.path.exists(fn):
        return ''
    bt = json.load(open(fn, encoding='utf-8'))

    def line(lab, a):
        if not a:
            return ''
        return ("<tr><td>%s</td><td>%s</td><td>%s</td><td>%+.2f%%</td><td>%s</td>"
                "<td>%s</td><td>%+.2f%%</td><td>%s</td></tr>"
                ) % (lab, a.get('t1_n', a.get('n')),
                     '%.1f%%' % a['t1_win'] if a.get('t1_win') is not None else '—',
                     a.get('t1_avg', 0),
                     '%.1f%%' % a['t1_zt'] if a.get('t1_zt') is not None else '—',
                     '%.1f%%' % a['t3_win'] if a.get('t3_win') is not None else '—',
                     a.get('t3_avg', 0),
                     '%.1f%%' % a['t3_zt'] if a.get('t3_zt') is not None else '—')

    rows = line('全部', bt.get('overall'))
    bs = bt.get('by_state', {})
    rows += line('多头', bs.get('多头')) + line('空头', bs.get('空头'))
    src = '、'.join(x[len('volume_surge_sh_'):-len('.json')]
                    for x in bt.get('source_files', []))
    note = ("<div class='meta' style='margin-top:10px;'>口径：T+1/T+3 以信号日收盘为 base、次日起算；"
            "回测信号来自 %s 历史文件，共 %d 条已到期（另有 %d 条待到期）。"
            "空头样本目前仅来自 12-07 单日 52 条（当日超跌反弹），不能代表所有空头时段，"
            "样本积累后本卡自动更新。</div>") % (
        src, bt['overall']['n'], bt.get('pending', 0))
    return ("<div class='card'><h3 style='margin:0 0 10px;font-size:15px;'>"
            "放量信号 · 多/空环境历史回测</h3>"
            "<div class='tblwrap'><table><tr>"
            "<th>环境</th><th>信号数</th><th>T+1上涨率</th><th>T+1平均</th><th>T+1涨停率</th>"
            "<th>T+3上涨率</th><th>T+3平均</th><th>T+3涨停率</th></tr>"
            "%s</table></div>%s</div>") % (rows, note)


def _render(mmdd, today, yest, hits, state, shc, ma20):
    if state == '空头':
        bar = ('<div class="warn"><b>⚠️ 大盘空头，建议观望/轻仓：</b>上证收盘 %.2f &lt; 20日线 %.2f，候选仅作量能参考。</div>') % (shc, ma20)
    elif state == '多头':
        bar = ('<div class="concl"><b>✅ 大盘多头：</b>上证收盘 %.2f ≥ 20日线 %.2f。</div>') % (shc, ma20)
    else:
        bar = '<div class="meta">大盘多空数据缺失，候选仅作量能参考。</div>'

    rows = ''
    for i, h in enumerate(hits, 1):
        cls = 'up' if h['chg'] >= 0 else 'dn'
        q_badge = ("<span style='background:#dcfce7;color:#166534;padding:2px 6px;border-radius:5px;font-size:11px;font-weight:700'>%s</span>" % h.get('quality_tag', '良性进攻')
                   if h.get('quality_ok', True) else
                   "<span style='background:#fef2f2;color:#991b1b;padding:2px 6px;border-radius:5px;font-size:11px'>%s</span>" % h.get('quality_tag', '观察'))
        rows += ("<tr><td>%d</td><td class='tl'><b>%s</b></td><td>%s</td><td>%s</td><td>%.2f</td>"
                 "<td class='%s'>%+.2f%%</td>%s<td>%.2f 倍</td><td>%.2f</td><td>%.1f</td><td>%.2f%%</td></tr>"
                 ) % (i, h['name'], h['code'], q_badge, h['trade'], cls, h['chg'],
                      BP.html_td(h.get('bp')), h['ratio'],
                      h['amount_yi'], h['mktcap_yi'], h['turn'])
    if not hits:
        rows = "<tr><td colspan='11'>今日无符合条件（今天量/昨天量≥1.3 且市值 30-80 亿）的沪主板标的。</td></tr>"

    return ("<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>沪主板放量_%s</title><style>%s</style></head><body><div class='wrap'>"
            "<h1>沪主板放量名单（%s）</h1>"
            "<div class='sub'>只看沪主板 sh60 · 剔除当天涨停 · 今天量/昨天（%s）量 ≥ 1.3 · 市值 30-80 亿 · 客观量能统计</div>"
            "%s<div class='card'><div class='meta'>口径：仅沪主板，剔除 ST/退市、科创板、深市、北交所；当天涨停剔除；"
            "只比 %s 与 %s 两个交易日的成交量，阈值 1.3 倍，且总市值限定 30-80 亿，按放量倍数、再成交额降序。</div>"
            "<div class='tblwrap'><table><tr><th>#</th><th>名称</th><th>代码</th><th>量价质量</th><th>现价</th>"
            "<th>当日涨跌</th><th>🎯着重买卖点 & 参考仓位</th><th>放量倍数</th><th>成交额(亿)</th><th>市值(亿)</th><th>换手</th></tr>"
            "%s</table></div></div>"
            "%s"
            "<div class='disc'>放量只代表成交活跃，方向有涨有跌，需结合股价位置与资金方向判断。"
            "本页为客观量能统计，不构成任何买卖建议。<br>"
            "当前大盘状态：<b>%s</b>。放量名单是纯量能口径、不设逐票「环境胜率」列，"
            "同一放量信号在多/空环境下的历史表现以上方<b>回测卡</b>为准：当前样本期内多头放量次日"
            "以上涨消化为主、平均小跌；空头样本仅 12-07 单日、不作稳定结论，后续样本积累自动更新。"
            "</div></div></body></html>"
            ) % (mmdd, CSS, today, yest, bar, yest, today, rows,
                 _regime_card(), state or '未知')


if __name__ == '__main__':
    main()
