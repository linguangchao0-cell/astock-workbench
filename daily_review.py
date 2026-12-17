# -*- coding: utf-8 -*-
"""每日选股回测复盘（按入选日×任务×逐日展开·美化版）：汇总11-03起三任务历史名单，
按入选日分块、块内T1/T2/T3分开，每只票从入选日到今天逐日（第1日/第2日…）表现全部回测。
用法: python3 daily_review.py [MMDD] [--reuse]
  --reuse: 复用已生成的 daily_review_{MMDD}.json 直接重建 HTML/xlsx（不重拉K线）
输出: daily_review_{MMDD}.json / daily_review_{MMDD}.csv / 选股复盘_{MMDD}.html / 选股复盘_{MMDD}.xlsx
"""
import json, time, urllib.request, sys, glob, os, re, csv
from concurrent.futures import ThreadPoolExecutor, as_completed
import date_utils as DU
from decimal import Decimal, ROUND_HALF_UP
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)

def limit_pct(symbol):
    c = symbol[2:]
    if symbol.startswith('sh') and c[:3] in ('688', '689'):
        return 0.20
    if symbol.startswith('sz') and c[:3] in ('300', '301', '302'):
        return 0.20
    if symbol.startswith('bj'):
        return 0.30
    return 0.10


def limit_price(prev_close, symbol):
    """涨停价＝前收×(1+涨跌幅)，四舍五入到分；按板块区分主板10%/双创20%/北交所30%。"""
    return float(Decimal(str(prev_close * (1 + limit_pct(symbol)))).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP))

_KC = {}


def _kcache():
    if _KC:
        return _KC.get('d', {})
    try:
        _mm = MMDD if 'MMDD' in globals() else time.strftime('%m%d')
        _KC['d'] = json.load(open('kline_cache_%s.json' % _mm))
    except Exception:
        _KC['d'] = {}
    return _KC['d']


_MEM_KL = {}
def get_kline(symbol, n=130):
    if symbol in _MEM_KL:
        return list(_MEM_KL[symbol])
    _c = _kcache().get(symbol)
    if _c:
        _MEM_KL[symbol] = list(_c)
        return list(_MEM_KL[symbol])

    url=f'https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData?symbol={symbol}&scale=240&ma=no&datalen={n}'
    req=urllib.request.Request(url, headers={'User-Agent':'Mozilla/5.0','Referer':'https://finance.sina.com.cn'})
    raw=urllib.request.urlopen(req, timeout=12).read().decode('utf-8',errors='ignore')
    data=json.loads(raw)
    _MEM_KL[symbol] = [(x['day'][:10], float(x['close']), float(x['high'])) for x in data]
    return list(_MEM_KL[symbol])

try:
    import noon_inject as _ni
    _orig_get_kline = get_kline
    def get_kline(symbol, *a, **k):  # noqa: F811
        return _ni.append_t(symbol, _orig_get_kline(symbol, *a, **k))
except Exception:
    pass


def get_realtime(symbol):
    url=f'https://hq.sinajs.cn/list={symbol}'
    req=urllib.request.Request(url, headers={'User-Agent':'Mozilla/5.0','Referer':'https://finance.sina.com.cn'})
    raw=urllib.request.urlopen(req, timeout=10).read().decode('gbk',errors='ignore')
    s=raw.split('="')[1].split('"')[0].split(',')
    if len(s)<34: return None
    date=s[30]; prev=float(s[2]); price=float(s[3])
    if price<=0 or prev<=0: return None
    return date, round(prev,2), round(price,2)

def latest_date_pair():
    d, mm = DU.latest_date_across(['greentrend', 'longgreen', 'wave_descent'], min_date='2026-11-03')
    if d:
        return d, mm
    td = DU.bj_today_str('%Y-%m-%d')
    return td, td.replace('-', '')[4:]

ARGS=[a for a in sys.argv[1:] if not a.startswith('--')]
FLAGS=set(a for a in sys.argv[1:] if a.startswith('--'))
if ARGS:
    DATE = DU.resolve_mmdd(ARGS[0])
    MMDD = DU.mmdd_of(DATE)
else:
    DATE, MMDD = latest_date_pair()
print(f'复盘日: {DATE} (MMDD={MMDD})')

if '--reuse' in FLAGS:
    res=json.load(open(f'daily_review_{MMDD}.json'))
    out=res['records']
    print(f'复用数据 {len(out)} 只')
else:
    # ===== 汇总名单（全部 10 个选股模型）=====
    # (文件前缀, 任务编号, 列表字段, 入选价字段, 代码字段)
    SRC = [
        ('greentrend', 'T1', 'hits', 'trade', 'symbol'),
        ('longgreen', 'T2', 'hits', 'trade', 'symbol'),
        ('wave_descent', 'T3', 'hits', 'trade', 'symbol'),
        ('oversold', 'T4', 'items', 'close', 'symbol'),
        ('first_zt_pb', 'T5', 'hits', 'trade', 'symbol'),
        ('reversal', 'T6', 'hits', 'close', 'sym'),
        ('platform_pb', 'T7', 'hits', 'trade', 'symbol'),
        ('dormant', 'T8', 'hits', 'trade', 'symbol'),
        ('cons9', 'T9', 'hits', 'trade', 'symbol'),
        ('near_zero', 'T10', 'hits', 'trade', 'symbol'),
    ]
    ALL_TASKS = [tk for _, tk, _, _, _ in SRC]
    records = []
    for prefix, tk, listkey, pricefield, symfield in SRC:
        for rec_date, m, p in DU.list_dated_jsons(prefix, min_date='2026-11-03', max_date=DATE):
            d = json.load(open(p, encoding='utf-8'))
            for x in d.get(listkey, []):
                sym = x.get(symfield) or x.get('symbol') or x.get('sym')
                if not sym or sym.startswith('bj'): continue
                rec = {'task': tk, 'date': rec_date, 'name': x['name'], 'symbol': sym,
                       'trade_in': x[pricefield]}
                if tk == 'T1':
                    rec.update({'days': x.get('days'), 'steady': x.get('steady', False)})
                elif tk == 'T2':
                    rec.update({'state': x.get('state')})
                elif tk == 'T3':
                    rec.update({'cv': x.get('cv_down')})
                elif tk == 'T4':
                    rec.update({'grn': x.get('green_days'), 'dev': x.get('dev')})
                elif tk == 'T10':
                    rec.update({'days': x.get('days')})
                elif tk == 'T6':
                    rec.update({'tier': x.get('tier'), 'status': x.get('status')})
                elif tk == 'T7':
                    rec.update({'kind': x.get('kind'), 'shrink': x.get('vol_shrink')})
                elif tk == 'T8':
                    rec.update({'day': x.get('day')})
                elif tk == 'T9':
                    rec.update({'gap': x.get('gap')})
                records.append(rec)
    print(f'名单合计: {len(records)} 只')

    _uniq_syms = sorted(set(r['symbol'] for r in records))
    _need_syms = [s for s in _uniq_syms if s not in _kcache()]
    if _need_syms:
        print(f'并发预取 {len(_need_syms)} 只K线...', flush=True)
        def _warm(s):
            try:
                return s, get_kline(s, 250)
            except Exception:
                return s, None
        with ThreadPoolExecutor(max_workers=10) as _ex:
            for _s, _kl in _ex.map(_warm, _need_syms):
                if _kl:
                    _kcache()[_s] = _kl
        try:
            json.dump(_kcache(), open(f'kline_cache_{MMDD}.json', 'w', encoding='utf-8'))
        except Exception:
            pass
    # ===== 逐只验证（含逐日序列）=====
    out=[]; miss=0
    for r in records:
        got=None
        try:
            kl=get_kline(r['symbol'], 130)
            if kl and kl[-1][0]==DATE and len(kl)>=2:
                dates=[x[0] for x in kl]; closes=[x[1] for x in kl]; highs=[x[2] for x in kl]
                try:
                    idx_in = dates.index(r['date'])
                except ValueError:
                    idx_in = None
                base = closes[idx_in] if idx_in is not None else r['trade_in']
                r['trade_in']=round(base,2)
                r['trade_prev']=round(closes[-2],2)
                r['trade_today']=round(closes[-1],2)
                r['chg_today']=round((closes[-1]/closes[-2]-1)*100,2)
                r['chg_since']=round((closes[-1]/base-1)*100,2)
                if idx_in is not None:
                    per_day=[]
                    for k in range(idx_in+1, len(dates)):
                        prev_c = closes[k-1]
                        # 盘中最高价触及涨停价即算（含炸板，不要求收盘封住）
                        zt = highs[k] >= limit_price(prev_c, r['symbol']) - 1e-9
                        per_day.append({'date':dates[k], 'chg':round((closes[k]/prev_c-1)*100,2),
                                        'cum':round((closes[k]/base-1)*100,2), 'zt':zt})
                    r['per_day']=per_day
                    r['ever_zt']=any(p['zt'] for p in per_day)
                else:
                    r['per_day']=[]
                    r['ever_zt']=False
                r['src']='kline'
                got=r
        except Exception: pass
        if got is None:
            try:
                rt=get_realtime(r['symbol'])
                if rt and rt[0]==DATE:
                    r['trade_prev']=rt[1]; r['trade_today']=rt[2]
                    r['chg_today']=round((rt[2]/rt[1]-1)*100,2)
                    r['chg_since']=round((rt[2]/r['trade_in']-1)*100,2)
                    r['per_day']=[]
                    r['ever_zt']=False
                    r['src']='rt'
                    got=r
            except Exception: pass
        if got is None:
            miss+=1; time.sleep(0.2); continue
        out.append(r)
    print(f'验证成功 {len(out)} / 缺失 {miss}')

def stat(recs):
    if not recs: return {'n':0,'win_today':0.0,'win_since':0.0,'avg_today':0.0,'avg_since':0.0,'med_since':0.0}
    n=len(recs)
    w_today=sum(1 for x in recs if x['chg_today']>0)/n*100
    w_since=sum(1 for x in recs if x['chg_since']>0)/n*100
    a_today=sum(x['chg_today'] for x in recs)/n
    a_since=sum(x['chg_since'] for x in recs)/n
    med_since=sorted(x['chg_since'] for x in recs)[n//2]
    return {'n':n,'win_today':round(w_today,1),'win_since':round(w_since,1),
            'avg_today':round(a_today,2),'avg_since':round(a_since,2),'med_since':round(med_since,2)}

ALL_TASKS=['T1','T2','T3','T4','T5','T6','T7','T8','T9','T10']
res={'date':DATE,'stat':{},'by_task':{},'by_date':{},'records':out}
for tk in ALL_TASKS:
    lst=[x for x in out if x['task']==tk]
    res['stat'][tk]=stat(lst)
    res['by_task'][tk]={}
    for dd in sorted(set(x['date'] for x in lst)):
        res['by_task'][tk][dd]=stat([x for x in lst if x['date']==dd])
res['by_date']={}
for dd in sorted(set(x['date'] for x in out)):
    res['by_date'][dd]=stat([x for x in out if x['date']==dd])
res['by_date_task']={}
for dd in sorted(set(x['date'] for x in out)):
    res['by_date_task'][dd]={}
    for tk in ALL_TASKS:
        res['by_date_task'][dd][tk]=stat([x for x in out if x['date']==dd and x['task']==tk])

def perday_stat(lst):
    agg={}
    for x in lst:
        for pd in x.get('per_day',[]):
            dte=pd['date']
            a=agg.setdefault(dte,{'chgs':[],'cums':[]})
            a['chgs'].append(pd['chg']); a['cums'].append(pd['cum'])
    outd={}
    for dte,a in agg.items():
        n=len(a['chgs'])
        outd[dte]={'n':n,
                   'win':round(sum(1 for v in a['chgs'] if v>0)/n*100,1),
                   'avg':round(sum(a['chgs'])/n,2),
                   'cum_win':round(sum(1 for v in a['cums'] if v>0)/n*100,1),
                   'cum_avg':round(sum(a['cums'])/n,2)}
    return outd
res['perday']={}
for dd in sorted(set(x['date'] for x in out)):
    res['perday'][dd]={}
    for tk in ALL_TASKS:
        lst=[x for x in out if x['date']==dd and x['task']==tk]
        if lst: res['perday'][dd][tk]=perday_stat(lst)

g={}
for x in out:
    if x['task']=='T1':
        g.setdefault(f"绿柱{x['days']}天",[]).append(x)
        g.setdefault('稳步档' if x['steady'] else '非稳步档',[]).append(x)
res['groups_T1']={k:stat(v) for k,v in g.items()}
g={}
for x in out:
    if x['task']=='T2': g.setdefault(x['state'],[]).append(x)
res['groups_T2']={k:stat(v) for k,v in g.items()}
g={}
for x in out:
    if x['task']=='T10': g.setdefault('绿柱%d天'%x.get('days',0),[]).append(x)
res['groups_T10']={k:stat(v) for k,v in g.items()}

with open(f'daily_review_{MMDD}.csv','w',newline='',encoding='utf-8-sig') as f:
    w=csv.writer(f)
    hdr=['任务','入选日','名称','代码','入选日收','今日收','今日涨跌%','自入选累计%']
    maxk=max((len(x.get('per_day',[])) for x in out), default=0)
    for k in range(1,maxk+1): hdr+=['第%d日日期'%k,'第%d日涨跌%%'%k,'第%d日累计%%'%k]
    hdr+=['绿柱天数','档位/状态']
    w.writerow(hdr)
    for x in sorted(out,key=lambda z:(z['date'],z['task'])):
        row=[x['task'],x['date'],x['name'],x['symbol'].upper(),x['trade_in'],x['trade_today'],
             round(x['chg_today'],2),round(x['chg_since'],2)]
        pd=x.get('per_day',[])
        for k in range(1,maxk+1):
            if k<=len(pd):
                row+=[pd[k-1]['date'],round(pd[k-1]['chg'],2),round(pd[k-1]['cum'],2)]
            else: row+=['','','']
        extra = str(x.get('days','')) if x['task']=='T1' else x.get('state','')
        row+=[extra,'✅' if x.get('steady') else ('—' if x['task']=='T1' else '')]
        w.writerow(row)

if '--reuse' not in FLAGS:
    json.dump(res, open(f'daily_review_{MMDD}.json','w'), ensure_ascii=False, indent=1)
print('=== 总览 ===')
print(json.dumps(res['stat'], ensure_ascii=False))
print('=== 逐日(入选日→任务→交易日) ===')
for dd,pd in sorted(res['perday'].items()):
    for tk,days in pd.items():
        for dte,a in sorted(days.items()):
            print(f"{dd} {tk} {dte}: n={a['n']} 当日涨率={a['win']}% 均值={a['avg']}% 累计均值={a['cum_avg']}%")
print('saved daily_review_'+MMDD+'.json / .csv')

# =====================================================================
# HTML（美化版：渐变表头 + 胜率进度条 + 胜率热力矩阵）
# =====================================================================
def fmt_pct(v, sign=True):
    return ('%+.2f%%'%v) if sign else ('%.2f%%'%v)

def bar_html(pct, width=100):
    """胜率进度条：pct=上涨率(%)，红色填充表示上涨（A股红涨）"""
    p=max(0,min(100,pct))
    return '<div class="wbar" style="width:%d%%"><div class="wfill red" style="width:%d%%"></div><b>%.1f%%</b></div>'%(width,p,pct)

def bar_cell(pct):
    p=max(0,min(100,pct))
    return '<div class="bcwrap"><div class="btrack"><div class="bfill" style="width:%.0f%%"></div></div><b>%.1f%%</b></div>'%(p,pct)

def row_tbl(x, all_dates):
    pdmap={p['date']:p for p in x.get('per_day',[])}
    cells=[]
    for d in all_dates:
        p=pdmap.get(d)
        if p is None:
            cells.append('<td class="na">—</td><td class="na">—</td>')
        else:
            chg_cls='up' if p['chg']>0 else ('down' if p['chg']<0 else 'flat')
            cum_cls='up' if p['cum']>0 else ('down' if p['cum']<0 else 'flat')
            cells.append('<td class="%s">%s</td><td class="%s">%s</td>'%(chg_cls,fmt_pct(p['chg']),cum_cls,fmt_pct(p['cum'])))
    extra=''
    if x['task']=='T1': extra=('✅' if x.get('steady') else '—')+' / 绿'+str(x.get('days'))+'天'
    elif x['task']=='T2': extra=str(x.get('state',''))
    else: extra='CV%.2f'%x.get('cv',0)
    tcls='up' if x['chg_today']>0 else ('down' if x['chg_today']<0 else 'flat')
    return '<tr><td class="nm">%s</td><td class="code">%s</td><td>%.2f</td><td>%.2f</td>%s<td class="%s bold">%s</td><td class="grp">%s</td></tr>'%(
        x['name'],x['symbol'].upper(),x['trade_in'],x['trade_today'],''.join(cells),
        tcls,fmt_pct(x['chg_today']),extra)

def perday_rows(dd, tk):
    """逐日胜率进度条卡片组（更直观）"""
    pd=res['perday'][dd].get(tk,{})
    if not pd:
        return '<div class="empty">该批'+tk+'暂无后续持有日（入选当日批次，明日收盘后可回测第1日）</div>'
    rows=''
    for k,(dte,a) in enumerate(sorted(pd.items()),1):
        rows+='<div class="dayrow"><div class="dlbl">第%d日<em>%s</em></div><div class="dwin">%s</div><div class="dmeta"><span>样本 %d 只</span><span>当日均值 <b class="%s">%s</b></span><span>累计上涨率 %s</span><span>累计均值 <b class="%s">%s</b></span></div></div>'%(
            k,dte,bar_html(a['win']),a['n'],
            'up' if a['avg']>0 else ('down' if a['avg']<0 else 'flat'),fmt_pct(a['avg']),
            bar_html(a['cum_win'],80),
            'up' if a['cum_avg']>0 else ('down' if a['cum_avg']<0 else 'flat'),fmt_pct(a['cum_avg']))
    return '<div class="dayrows">%s</div>'%rows

def hold_days(dd):
    mx=0
    for tk in ['T1','T2','T3']:
        pd=res['perday'].get(dd,{}).get(tk,{})
        if pd: mx=max(mx,len(pd))
    return mx

def day_block(dd):
    lst=[x for x in out if x['date']==dd]
    s=res['by_date'][dd]
    _h=hold_days(dd)
    off=('入选当日（明日收盘后可回测第1日）' if _h==0 else '已持有%d日'%_h)
    blocks=''
    for tk,tt,tc in [('T1','任务① 绿柱3-5天+上升趋势','#c62828'),('T2','任务② 长绿柱贴零轴转红','#1565c0'),('T3','任务③ 峰谷回落段一致','#2e7d32')]:
        stt=res['by_date_task'][dd].get(tk)
        if not stt or stt['n']==0: continue
        lst_tk=sorted([x for x in lst if x['task']==tk],key=lambda z:-z['chg_since'])
        all_dates=[]
        for x in lst_tk:
            for p in x.get('per_day',[]):
                if p['date'] not in all_dates: all_dates.append(p['date'])
        all_dates.sort()
        pd_hdr=''.join('<th class="pdh"><i>%s</i>当日涨跌</th><th class="pdh"><i>%s</i>累计</th>'%(d[5:],d[5:]) for d in all_dates)
        top=''.join(row_tbl(x, all_dates) for x in lst_tk)
        blocks+=f'''
<div class="tblock" style="border-left-color:{tc}">
<div class="thead">
  <div class="ttl" style="color:{tc}">◆ {tt}</div>
  <div class="tkpis">
    <div class="tkpi"><span>样本</span><b>{stt['n']}</b></div>
    <div class="tkpi"><span>今日上涨率</span>{bar_html(stt['win_today'])}</div>
    <div class="tkpi"><span>自入选上涨率</span>{bar_html(stt['win_since'],80)}</div>
    <div class="tkpi"><span>今日均值</span><b class="{'up' if stt['avg_today']>0 else 'down'}">{fmt_pct(stt['avg_today'])}</b></div>
    <div class="tkpi"><span>自入选均值</span><b class="{'up' if stt['avg_since']>0 else 'down'}">{fmt_pct(stt['avg_since'])}</b></div>
  </div>
</div>
{perday_rows(dd, tk)}
<div class="tblwrap" style="margin-top:10px;max-height:420px"><table class="detail">
<tr><th>名称</th><th>代码</th><th>入选收</th><th>今日收</th>{pd_hdr}<th>今日涨跌</th><th>分组</th></tr>{top}</table></div>
</div>'''
    return f'''
<div class="card">
<h2>📅 {dd} 入选批次 <span class="pill">{off}</span> <span class="pill2">共 {len(lst)} 只 · 今日上涨率 {s['win_today']}% · 自入选均值 {s['avg_since']:+.2f}%</span></h2>
<div class="dt">块内按任务①/②/③分块：每块上方为胜率进度条与关键指标，中间为逐日（第1日/第2日…）胜率与均值，下方为个股明细（当日涨跌/相对入选累计）。</div>
{blocks}
</div>'''

days_sorted=sorted(set(x['date'] for x in out),reverse=True)
day_blocks=''.join(day_block(dd) for dd in days_sorted)

# ---- 顶部三任务KPI卡（带胜率条）----
def card(tk,title,tc):
    s=res['stat'][tk]
    return f'''<div class="tcard" style="border-top-color:{tc}">
<div class="tname" style="color:{tc}">{title}</div>
<div class="big">{s['win_today']:.1f}%</div><div class="lbl">今日上涨率</div>
{bar_html(s['win_today'])}
<div class="kvrow"><span>自入选上涨率</span><b>{s['win_since']:.1f}%</b></div>
<div class="kvrow"><span>今日均值</span><b class="{'up' if s['avg_today']>0 else 'down'}">{fmt_pct(s['avg_today'])}</b></div>
<div class="kvrow"><span>自入选均值</span><b class="{'up' if s['avg_since']>0 else 'down'}">{fmt_pct(s['avg_since'])}</b></div>
<div class="kvrow"><span>自入选中位</span><b class="{'up' if s['med_since']>0 else 'down'}">{fmt_pct(s['med_since'])}</b></div>
<div class="kvrow"><span>样本</span><b>{s['n']}</b></div>
</div>'''
def row_k(tk,title,tc):
    s=res['stat'][tk]
    return ('<tr><td class="nm" style="color:%s;font-weight:700">%s</td><td>%d</td>'
            '<td style="min-width:150px">%s</td><td style="min-width:150px">%s</td>'
            '<td class="%s bold">%s</td><td class="%s bold">%s</td><td class="%s">%s</td></tr>')%(
            tc,title,s['n'],
            bar_cell(s['win_today']),bar_cell(s['win_since']),
            'up' if s['avg_today']>0 else 'down',fmt_pct(s['avg_today']),
            'up' if s['avg_since']>0 else 'down',fmt_pct(s['avg_since']),
            'up' if s['med_since']>0 else 'down',fmt_pct(s['med_since']))

cards=('<div class="card"><h2>📋 三任务总览（今日上涨率 vs 自入选上涨率）</h2>'
 '<div class="meta">今日上涨率＝今日收盘涨跌为正的只数占比；自入选上涨率＝相对入选日收盘累计为正的占比（各批窗口不同：11-03批=3日、11-04批=2日、11-05批=1日、11-06批=当日）。红条=A股习惯的上涨。</div>'
 '<div class="tblwrap"><table class="stat"><tr><th>任务</th><th>样本</th><th>今日上涨率</th><th>自入选上涨率</th><th>今日均值</th><th>自入选均值</th><th>自入选中位</th></tr>'
 +row_k('T1','任务① 绿柱3-5天+上升趋势','#c62828')
 +row_k('T2','任务② 长绿柱贴零轴转红','#1565c0')
 +row_k('T3','任务③ 峰谷回落段一致','#2e7d32')
 +'</table></div>'
 '<div class="meta" style="color:#0d47a1;font-weight:600;margin-top:8px">今日大盘空头（上证3649.18 &lt; MA20 3693.30，偏离-1.19%），三任务今日上涨率全部低于50%：任务①39.6%相对最强、任务②28.3%、任务③28.6%。自入选口径任务①45.8%、任务②34.6%、任务③28.6%。</div>'
 '</div>')

# ---- 胜率热力矩阵（入选日×任务 今日上涨率）----
def heat(pct):
    """按上涨率给背景色：>=70%深红, 60-70中红, 50-60浅红, <50%灰蓝"""
    if pct>=70: return '#b71c1c', '#fff'
    if pct>=60: return '#e05a3c', '#fff'
    if pct>=50: return '#f6c8b8', '#7f1d1d'
    return '#e8eaf0', '#444'
mrows=''
for dd in sorted(set(x['date'] for x in out),reverse=True):
    cells=''
    for tk in ['T1','T2','T3']:
        v=res['by_date_task'][dd].get(tk)
        if v and v['n']>0:
            p=v['win_today']; bg,fg=heat(p)
            cells+='<td style="background:%s;color:%s"><b>%.1f%%</b><em>%d只</em></td>'%(bg,fg,p,v['n'])
        else:
            cells+='<td class="na">—</td>'
    s=res['by_date'][dd]; bg,fg=heat(s['win_today'])
    cells+='<td style="background:%s;color:%s"><b>%.1f%%</b><em>%d只</em></td>'%(bg,fg,s['win_today'],s['n'])
    mrows+='<tr><th>%s</th>%s</tr>'%(dd,cells)
matrix_html=f'''<div class="card"><h2>📊 胜率热力矩阵（入选日 × 任务 · 今日上涨率）</h2>
<div class="tblwrap"><table class="matrix"><tr><th>入选日</th><th>任务① 绿柱3-5天</th><th>任务② 长绿柱贴零轴</th><th>任务③ 峰谷回落</th><th>整批</th></tr>{mrows}</table></div>
<div class="meta">单元格颜色越深红代表今日上涨率越高：≥70% 深红 / 60-70% 中红 / 50-60% 浅红 / <50% 灰；数值为该日上涨率，小字为样本数。</div>
</div>'''

# ---- 分组统计（带进度条）----
def group_rows(groups,prefix):
    rows=''
    for k,v in sorted(groups.items(),key=lambda kv:-kv[1]['n']):
        rows+='<tr><td class="nm">%s</td><td>%d</td><td>%s</td><td>%s</td><td class="%s">%s</td><td class="%s">%s</td><td class="%s">%s</td></tr>'%(
            k,v['n'],bar_html(v['win_today']),bar_html(v['win_since'],80),
            'up' if v['avg_today']>0 else 'down',fmt_pct(v['avg_today']),
            'up' if v['avg_since']>0 else 'down',fmt_pct(v['avg_since']),
            'up' if v['med_since']>0 else 'down',fmt_pct(v['med_since']))
    return '<table class="stat"><tr><th>分组</th><th>样本</th><th>今日上涨率</th><th>自入选上涨率</th><th>今日均值</th><th>自入选均值</th><th>自入选中位</th></tr>%s</table>'%rows

# ---- 汇总图表数据 ----
tk_l=['T1','T2','T3']
win_t=[res['stat'][k]['win_today'] for k in tk_l]; win_s=[res['stat'][k]['win_since'] for k in tk_l]
n_dates=sorted(res['by_date'].keys()); byd_win=[res['by_date'][k]['win_today'] for k in n_dates]; byd_avg=[res['by_date'][k]['avg_today'] for k in n_dates]
curves={}
for dd in sorted(res['perday'].keys()):
    curves[dd]={}
    for tk in ['T1','T2','T3']:
        pd=res['perday'][dd].get(tk)
        if pd:
            curves[dd][tk]=[ (k,a['cum_avg']) for k,(dte,a) in enumerate(sorted(pd.items()),1) ]
# 动态确定最大持有天数（11-03 入选票到 11-11 已 7 个交易日，旧写死 5 会越界）
maxpts=5
for dd in sorted(curves.keys()):
    for tk in ['T1','T2','T3']:
        if tk in curves[dd] and curves[dd][tk]:
            maxpts=max(maxpts, max(k for k,_ in curves[dd][tk]))
curve_x=['第%d日'%i for i in range(1,maxpts+1)]
curve_series=[]
for dd in sorted(curves.keys()):
    for tk in ['T1','T2','T3']:
        if tk in curves[dd]:
            pts=curves[dd][tk]
            data=[None]*maxpts
            for k,v in pts:
                if 1<=k<=maxpts: data[k-1]=v
            curve_series.append({'name':dd+' '+tk,'type':'line','data':data,'connectNulls':True})

html='''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>每日选股复盘（按入选日×任务×逐日）· __DATE__</title>
<script src="https://cdn.jsdelivr.net/npm/echarts@5/dist/echarts.min.js"></script>
<style>
*{box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:linear-gradient(180deg,#eef1f7,#f7f8fb);margin:0;padding:22px;color:#1f2937}
.wrap{max-width:1240px;margin:0 auto}
h1{font-size:23px;margin:6px 0 6px;color:#111827;letter-spacing:.5px}
.sub{color:#6b7280;font-size:13px;margin-bottom:16px;line-height:1.7}
.card{background:#fff;border-radius:14px;padding:20px 24px;margin:16px 0;box-shadow:0 2px 14px rgba(17,24,39,.07);border:1px solid #e9edf4}
.card h2{font-size:16px;margin:0 0 12px;color:#1f2937;display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.pill{background:#eef2ff;color:#3730a3;border:1px solid #c7d2fe;border-radius:20px;padding:2px 10px;font-size:12px;font-weight:600}
.pill2{background:#f0fdf4;color:#166534;border:1px solid #bbf7d0;border-radius:20px;padding:2px 10px;font-size:12px;font-weight:600}
.dt{color:#6b7280;font-size:13px;margin:0 0 4px}
.chart{width:100%;height:300px;margin-top:6px}
/* ===== 顶部KPI卡 ===== */
.tcards{display:flex;gap:14px;flex-wrap:wrap;margin-top:6px}
.tcard{flex:1;min-width:225px;background:#fff;border-radius:14px;padding:16px 18px;box-shadow:0 2px 14px rgba(17,24,39,.07);border:1px solid #e9edf4;border-top:4px solid #c62828}
.tname{font-weight:700;font-size:14px;margin-bottom:8px}
.big{font-size:30px;font-weight:800;color:#111827;letter-spacing:-.5px}
.lbl{font-size:12px;color:#6b7280;margin:2px 0 10px}
.kvrow{display:flex;justify-content:space-between;font-size:12.5px;padding:4px 0;border-bottom:1px dashed #eef0f4}
.kvrow:last-child{border-bottom:none}
.kvrow span{color:#6b7280}.kvrow b{font-size:13px}
/* ===== 胜率进度条 ===== */
.wbar{position:relative;height:18px;background:#eef0f4;border-radius:9px;overflow:hidden;text-align:center}
.wfill{position:absolute;left:0;top:0;bottom:0;border-radius:9px}
.wfill.red{background:linear-gradient(90deg,#f59e6d,#d84b2a)}
.wbar b{position:relative;z-index:2;font-size:11.5px;color:#333;line-height:18px;text-shadow:0 0 3px #fff}
/* ===== 任务分块 ===== */
.tblock{border-left:4px solid #c62828;background:#fafbff;border-radius:10px;padding:14px 16px;margin:14px 0}
.thead{display:flex;justify-content:space-between;align-items:flex-start;gap:14px;flex-wrap:wrap}
.ttl{font-size:15px;font-weight:800;margin-bottom:8px}
.bcwrap{display:flex;align-items:center;gap:8px}
.btrack{flex:1;min-width:74px;height:10px;background:#eceff4;border-radius:5px;overflow:hidden}
.bfill{height:100%;background:linear-gradient(90deg,#ef7951,#c62828);border-radius:5px}
.bcwrap b{min-width:48px;text-align:right;font-size:12.5px;color:#374151}
.tkpis{display:flex;gap:18px;flex-wrap:wrap;align-items:flex-end}
.tkpi{min-width:88px}
.tkpi span{display:block;font-size:11px;color:#6b7280;margin-bottom:3px}
.tkpi b{font-size:14px}
/* ===== 逐日胜率行 ===== */
.dayrows{display:flex;flex-direction:column;gap:8px;margin:12px 0 4px}
.dayrow{display:flex;align-items:center;gap:16px;background:#fff;border:1px solid #e9edf4;border-radius:10px;padding:9px 14px}
.dlbl{width:120px;font-size:13px;font-weight:700;color:#374151}
.dlbl em{display:block;font-weight:400;font-size:11.5px;color:#9ca3af;font-style:normal}
.dwin{flex:0 0 200px}
.dmeta{display:flex;gap:16px;flex-wrap:wrap;font-size:12px;color:#6b7280}
.dmeta b{font-size:12.5px}
.empty{background:#f3f4f6;border:1px dashed #d1d5db;border-radius:8px;padding:12px 16px;font-size:13px;color:#6b7280;margin:12px 0}
/* ===== 表格 ===== */
.tblwrap{overflow:auto;border:1px solid #e3e8f2;border-radius:10px;background:#fff}
table{border-collapse:collapse;width:100%;font-size:12.5px}
th{background:linear-gradient(180deg,#3347a8,#1a237e);color:#fff;padding:8px 10px;position:sticky;top:0;z-index:3;white-space:nowrap;font-weight:600;letter-spacing:.3px}
th.pdh i{display:block;font-style:normal;font-size:10.5px;opacity:.75;font-weight:400}
td{padding:6px 10px;border-bottom:1px solid #eef0f4;text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
td:first-child,td:nth-child(2){text-align:left}
tr:nth-child(even){background:#f8faff}
tr:hover{background:#eef2ff}
td.nm{font-weight:600;color:#111827}
td.code{color:#6b7280;font-size:11.5px}
td.grp{color:#374151;font-size:11.5px}
.bold{font-weight:800}
.up{color:#d4351c}.down{color:#0a7d42}.flat{color:#6b7280}.na{color:#c4c9d3}
/* ===== 矩阵表 ===== */
table.matrix th{background:linear-gradient(180deg,#3347a8,#1a237e)}
table.matrix td{text-align:center;padding:12px 10px;font-size:13px}
table.matrix td b{font-size:16px;display:block}
table.matrix td em{font-style:normal;font-size:10.5px;opacity:.8}
table.stat th{background:linear-gradient(180deg,#3347a8,#1a237e)}
table.stat td{text-align:center;padding:7px 10px}
table.stat td.nm{text-align:left}
.meta{font-size:12px;color:#8a93a6;margin-top:10px;line-height:1.7}
.note{background:#fff7ed;border-left:4px solid #ea580c;padding:12px 16px;border-radius:8px;margin:14px 0;font-size:13px;color:#9a3412;line-height:1.8}
</style></head><body><div class="wrap">
<h1>📈 每日选股复盘 · __DATE__（按入选日 × 任务 × 逐日展开）</h1>
<div class="sub">口径：11-03起三任务历史名单（剔除北交所bj），逐批逐日验证至__DATE__收盘；每批内任务①/②/③分块，每只票给出入选后第1日、第2日…的当日涨跌与累计表现；停牌日无K线以「—」占位。红=上涨，绿=下跌（A股习惯）。</div>

__CARDS__

<div class="card"><h2>📉 逐日累计均值曲线（按入选批次 × 任务）</h2><div id="c0" class="chart"></div>
<div class="meta">x=持有第N日，y=相对入选日收盘的累计均值%；每批每个任务一条线——如11-03批T3第1日+4.00%、第2日累计+8.26%，一眼看出"哪一天兑现"。</div></div>

__MATRIX__

__DAYBLOCKS__

<div class="card"><h2>📊 汇总图表</h2>
<div class="chart" id="c1"></div><div class="meta">三任务 今日/自入选 上涨率对比</div>
<div class="chart" id="c2"></div><div class="meta">按入选日：今日上涨率（柱）与今日均值（线）</div></div>

<div class="card"><h2>🗂️ 分组胜率统计</h2>
<h3 style="font-size:14px;margin:12px 0 8px;color:#0d47a1">任务①分组（绿柱天数 / 稳步档）</h3>
<div class="tblwrap">__GT1__</div>
<h3 style="font-size:14px;margin:16px 0 8px;color:#0d47a1">任务②分组（绿柱末期 / 刚转红）</h3>
<div class="tblwrap">__GT2__</div>
</div>

<div class="note">⏱ 时间边界说明：当前为 __DATE__ 收盘后复盘。当日新入选批（__DATE__）仅有入选当日(T+0)表现，「第1日」需下一交易日收盘后补入；每日 16:40 定时任务将自动滚动追加。</div>
<div class="sub" style="margin-top:6px">本报告为技术形态回测复盘统计，仅作策略研究呈现，不构成任何个股买卖建议。数据来源：新浪行情日K。</div>
</div>
<script>
(function(){
function mk(id,opt){var el=document.getElementById(id);if(window.echarts){var c=echarts.init(el);c.setOption(opt);}else{el.innerHTML='<div style="padding:20px;color:#888">图表库未加载（需联网），数据见上方表格</div>';}}
mk('c0',{backgroundColor:'transparent',title:{text:'逐日累计均值（入选批×任务）',left:'center',textStyle:{fontSize:15,fontWeight:600}},tooltip:{trigger:'axis',triggerOn:'click',renderMode:'richText',confine:true},
legend:{top:34,type:'scroll',itemWidth:14,itemHeight:8,textStyle:{fontSize:10}},
grid:{left:52,right:20,top:92,bottom:32,containLabel:true},
xAxis:{type:'category',data:__CX__,axisLabel:{fontSize:11}},
yAxis:{type:'value',name:'累计均值%',axisLabel:{fontSize:11}},
series:__CSERIES__});
mk('c1',{backgroundColor:'transparent',title:{text:'三任务 今日/自入选 上涨率对比',left:'center',textStyle:{fontSize:15,fontWeight:600}},tooltip:{trigger:'axis',triggerOn:'click',renderMode:'richText',confine:true},
legend:{top:34,itemWidth:14,itemHeight:8,textStyle:{fontSize:11}},
grid:{left:48,right:20,top:78,bottom:32,containLabel:true},
xAxis:{type:'category',data:['任务①','任务②','任务③'],axisLabel:{fontSize:11}},
yAxis:{type:'value',name:'%',axisLabel:{fontSize:11}},
series:[{name:'今日上涨率',type:'bar',data:__WT__,itemStyle:{color:'#d84b2a'},label:{show:true,position:'top',fontSize:10,fontWeight:'bold'}},
{name:'自入选上涨率',type:'bar',data:__WS__,itemStyle:{color:'#2e7d32'},label:{show:true,position:'top',fontSize:10,fontWeight:'bold'}}]});
mk('c2',{backgroundColor:'transparent',title:{text:'按入选日：今日上涨率/均值',left:'center',textStyle:{fontSize:15,fontWeight:600}},tooltip:{trigger:'axis',triggerOn:'click',renderMode:'richText',confine:true},
legend:{top:34,itemWidth:14,itemHeight:8,textStyle:{fontSize:11}},
grid:{left:48,right:52,top:78,bottom:32,containLabel:true},
xAxis:{type:'category',data:__ND__,axisLabel:{fontSize:11}},
yAxis:[{type:'value',name:'上涨率%',axisLabel:{fontSize:11}},{type:'value',name:'均值%',axisLabel:{fontSize:11}}],
series:[{name:'今日上涨率',type:'bar',data:__BW__,itemStyle:{color:'#d84b2a'},label:{show:true,position:'top',fontSize:10,fontWeight:'bold'}},
{name:'今日均值',type:'line',yAxisIndex:1,data:__BA__,itemStyle:{color:'#1565c0'},label:{show:true,position:'top',fontSize:10,fontWeight:'bold'}}]});
})();
</script>
</body></html>'''

# ---- 大盘环境卡 ----
mkt={}
try:
    import glob as _g2
    for _p in _g2.glob('greentrend_%s.json'%MMDD):
        mkt=json.load(open(_p,encoding='utf-8')).get('market',{}) or {}
except Exception: mkt={}
if not mkt.get('sh_close'):
    try:
        for _p in _g2.glob('wave_descent_%s.json'%MMDD):
            mkt=json.load(open(_p,encoding='utf-8')).get('market',{}) or {}
    except Exception: pass
_sh=mkt.get('sh_close'); _ma=mkt.get('ma20'); _st=mkt.get('state','')
if _sh and _ma:
    _gap=round((_sh/_ma-1)*100,2)
    _is_bear=_sh<_ma
    mkt_card='<div class="card" style="border-left:5px solid %s"><h2>%s 大盘环境（%s 收盘）</h2><div style="display:flex;gap:26px;flex-wrap:wrap;align-items:center;font-size:14px">'%(
        '#e65100' if _is_bear else '#2e7d32','⚠️ 大盘空头' if _is_bear else '✅ 大盘多头',DATE)
    mkt_card+='<span>上证收盘 <b style="font-size:19px;color:%s">%.2f</b></span>'%('#c62828' if _is_bear else '#1b5e20',_sh)
    mkt_card+='<span>MA20 <b style="font-size:19px">%.2f</b></span>'%_ma
    mkt_card+='<span>偏离 <b style="color:%s">%+.2f%%</b></span>'%('#c62828' if _is_bear else '#1b5e20',_gap)
    mkt_card+='<span>状态 <b>%s</b></span></div>'%('空头' if _is_bear else '多头')
    if _is_bear:
        mkt_card+='<div style="margin-top:10px;color:#9a3412;font-size:13px;line-height:1.8">收盘位于20日均线下方，属空头环境：入选名单仅作形态参考，实盘宜观望/轻仓。本复盘是「T日入选→T+N实际走势」的事后统计，不含任何仓位建议。</div>'
    mkt_card+='</div>'
else:
    mkt_card=''

# ---- 3日胜率（主验证指标） ----
w3_rows=''
w3_key=[]
for dd in sorted(res['perday'].keys()):
    for tk in ['T1','T2','T3']:
        pd=res['perday'][dd].get(tk)
        if not pd: continue
        ds=sorted(pd.items())
        if len(ds)>=3:
            a=ds[2][1]
            w3_key.append((dd,tk,a['cum_win'],a['cum_avg'],a['n']))
            w3_rows+='<tr><td>%s</td><td>%s</td><td style="color:#1b5e20;font-weight:700">已满3日</td><td><b style="font-size:15px;color:%s">%.1f%%</b></td><td class="%s">%+.2f%%</td><td>%d</td></tr>'%(
                dd,tk,'#c62828' if a['cum_win']>=50 else '#6b7280',a['cum_win'],'up' if a['cum_avg']>0 else 'down',a['cum_avg'],a['n'])
        else:
            b=ds[-1][1]
            w3_rows+='<tr><td>%s</td><td>%s</td><td style="color:#8a93a6">待满窗（已%d日）</td><td style="color:#aaa">—</td><td class="%s">%+.2f%%（T+%d）</td><td>%d</td></tr>'%(
                dd,tk,len(ds),'up' if b['cum_avg']>0 else 'down',b['cum_avg'],len(ds),b['n'])
w3_card='''<div class="card"><h2>🎯 3日胜率（主验证指标 · 3日窗口统计优于次日与5日）</h2>
<div class="meta">口径：入选日收盘 → 第3个交易日收盘的累计涨幅为正即计为胜；仅「已满3日」的批次可计算，未满窗批次列出当前T+N累计均值作参考。</div>
<div class="tblwrap"><table class="stat"><tr><th>入选日</th><th>任务</th><th>窗口状态</th><th>3日胜率</th><th>3日累计均值</th><th>样本</th></tr>%s</table></div>
%s</div>'''%(
    w3_rows,
    ('<div class="meta" style="color:#0d47a1;font-weight:600">已满3日窗口的关键结论：%s</div>'%('｜'.join('%s %s 3日胜率 %.1f%%（累计 %+.2f%%，%d只）'%(dd,tk,w,a,n) for dd,tk,w,a,n in w3_key)) if w3_key else '<div class="meta">暂无满3日窗口批次，明日收盘后 11-03 批将首次可算。</div>'))

html=html.replace('__DATE__',DATE).replace('__CARDS__',mkt_card+w3_card+cards).replace('__MATRIX__',matrix_html).replace('__DAYBLOCKS__',day_blocks)
html=html.replace('__GT1__',group_rows(res['groups_T1'],'T1')).replace('__GT2__',group_rows(res['groups_T2'],'T2'))
html=html.replace('__CX__',json.dumps(curve_x)).replace('__CSERIES__',json.dumps(curve_series))
html=html.replace('__WT__',json.dumps(win_t)).replace('__WS__',json.dumps(win_s))
html=html.replace('__ND__',json.dumps(n_dates)).replace('__BW__',json.dumps(byd_win)).replace('__BA__',json.dumps(byd_avg))
open(f'选股复盘_{MMDD}.html','w',encoding='utf-8').write(html)
print('HTML saved',len(html))

# ===== xlsx（每块顺排） =====
wb=Workbook(); hf=PatternFill('solid',fgColor='1A237E'); hd=Font(bold=True,color='FFFFFF')
def mk_sheet(ws,headers,rows,start_row=1,widths=None):
    for c,hh in enumerate(headers,1):
        cell=ws.cell(start_row,c,hh); cell.fill=hf; cell.font=hd; cell.alignment=Alignment(horizontal='center')
    for ri,row in enumerate(rows,start_row+1):
        for c,v in enumerate(row,1):
            cell=ws.cell(ri,c,v); cell.alignment=Alignment(horizontal='center')
            if isinstance(v,str) and v.startswith('+'): cell.font=Font(color='C00000')
            elif isinstance(v,str) and v.startswith('-'): cell.font=Font(color='007A29')
    if widths:
        for c in range(1,len(headers)+1):
            ws.column_dimensions[get_column_letter(c)].width=widths[c-1]
    ws.freeze_panes='A2'

ws0=wb.active; ws0.title='总览'
mk_sheet(ws0,['任务','样本','今日上涨率%','自入选上涨率%','今日均值%','自入选均值%','自入选中位%'],
    [[k,res['stat'][k]['n'],res['stat'][k]['win_today'],res['stat'][k]['win_since'],res['stat'][k]['avg_today'],res['stat'][k]['avg_since'],res['stat'][k]['med_since']] for k in ['T1','T2','T3']],widths=[12,7,13,14,11,12,12])

def day_xlsx(ws, dd):
    hdr=['任务/持有日','日期','样本','当日上涨率%','当日均值%','累计上涨率%','累计均值%']
    rows=[]
    for tk in ['T1','T2','T3']:
        pd=res['perday'][dd].get(tk,{})
        for k,(dte,a) in enumerate(sorted(pd.items()),1):
            rows.append(['%s·第%d日'%(tk,k),dte,a['n'],a['win'],a['avg'],a['cum_win'],a['cum_avg']])
    ws.cell(1,1,'【%s 批次 · 三任务逐日统计】'%dd).font=Font(bold=True,size=12)
    mk_sheet(ws,hdr,rows,start_row=2,widths=[14,12,7,13,11,13,11])
    r=ws.max_row+2
    for tk,tt in [('T1','任务①绿柱3-5天'),('T2','任务②长绿柱贴零轴转红'),('T3','任务③峰谷回落')]:
        lst=[x for x in out if x['date']==dd and x['task']==tk]
        if not lst: continue
        maxk=max(len(x.get('per_day',[])) for x in lst)
        hdr=['任务','名称','代码','入选收','今日收','今日涨跌%','自入选%']
        for k in range(1,maxk+1): hdr+=['第%d日日期'%k,'第%d日涨跌%%'%k,'第%d日累计%%'%k]
        hdr+=['分组']
        rows=[]
        for x in sorted(lst,key=lambda z:-z['chg_since']):
            pd=x.get('per_day',[])
            row=[x['task'],x['name'],x['symbol'].upper(),x['trade_in'],x['trade_today'],
                 ('%+.2f'%x['chg_today']),('%+.2f'%x['chg_since'])]
            for k in range(1,maxk+1):
                if k<=len(pd): row+=[pd[k-1]['date'],('%+.2f'%pd[k-1]['chg']),('%+.2f'%pd[k-1]['cum'])]
                else: row+=['','','']
            row+=[('✅/绿%d天'%x['days']) if x['task']=='T1' else (x.get('state','') if x['task']=='T2' else 'CV%.2f'%x.get('cv',0))]
            rows.append(row)
        ws.cell(r,1,'◆ %s（%d只）'%(tt,len(lst))).font=Font(bold=True,color='0D47A1')
        mk_sheet(ws,hdr,rows,start_row=r+1,widths=[7,11,13,10,10,11,11]+[10,11,11]*maxk+[14])
        r=ws.max_row+2

for dd in sorted(set(x['date'] for x in out),reverse=True):
    ws=wb.create_sheet('入选'+dd[5:].replace('-','')[:6])
    day_xlsx(ws, dd)
ws2=wb.create_sheet('分组统计')
rows2=[]
for k,v in res['groups_T1'].items(): rows2.append(['任务①',k,v['n'],v['win_today'],v['win_since'],v['avg_today'],v['avg_since'],v['med_since']])
for k,v in res['groups_T2'].items(): rows2.append(['任务②',k,v['n'],v['win_today'],v['win_since'],v['avg_today'],v['avg_since'],v['med_since']])
mk_sheet(ws2,['任务','分组','样本','今日上涨率%','自入选上涨率%','今日均值%','自入选均值%','自入选中位%'],rows2,widths=[8,14,7,13,14,11,12,12])
wb.save(f'选股复盘_{MMDD}.xlsx')
print('xlsx saved')

# —— 追加：生成「每日总表」（已改由 run_close_pipeline 统一调用 gen_close_summary，
#    本脚本不再单独生成旧版总表；如需回退，将 RUN_GEN_DAILY_ALL 置 True）——
RUN_GEN_DAILY_ALL = False
if RUN_GEN_DAILY_ALL:
    try:
        import subprocess
        _r = subprocess.run([sys.executable, 'gen_daily_all.py', MMDD], timeout=300,
                            capture_output=True, text=True)
        print(_r.stdout.strip()[-400:] if _r.stdout else '')
        if _r.returncode != 0:
            print('[warn] 每日总表生成失败 rc=%s' % _r.returncode, (_r.stderr or '')[-300:])
    except Exception as _e:
        print('[warn] 每日总表生成异常:', _e)


# --- 页面内联 ECharts（去海外 CDN 依赖，避免用户端白屏/一直加载） ---
try:
    import subprocess as _sp_inl, sys as _sys_inl, os as _os_inl
    _sp_inl.run([_sys_inl.executable,
                 _os_inl.path.join(_os_inl.path.dirname(_os_inl.path.abspath(__file__)), 'inline_echarts.py')],
                timeout=180, check=False)
except Exception as _e_inl:
    print('[warn] inline echarts 失败:', _e_inl)


# --- 派生「纯表格版」HTML（体积小、任何预览器可秒开） ---
try:
    import subprocess as _sp_tb, sys as _sys_tb, os as _os_tb
    _sp_tb.run([_sys_tb.executable,
                _os_tb.path.join(_os_tb.path.dirname(_os_tb.path.abspath(__file__)), 'make_table_only.py')],
               timeout=120, check=False)
except Exception as _e_tb:
    print('[warn] make_table_only 失败:', _e_tb)
