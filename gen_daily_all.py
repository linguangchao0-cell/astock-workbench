# -*- coding: utf-8 -*-
"""每日总表：当日三任务选票 + 每日复盘回测，合并为一份 HTML + 一份 XLSX。
用法: python3 gen_daily_all.py 1109
"""
import json, sys, csv, os
import rev6_card   # 任务⑥ 深跌首板·洗盘反包（卡片与 sheet）
import plat7_card  # 任务⑦ 平台蓄势·放量回踩（卡片与 sheet）
import sens_watch_card  # 任务③ 敏感性放宽档观察池（卡片与 sheet）
import dormant_card  # 任务⑧ 地量企稳·埋伏放量（卡片与 sheet）
import cons9_card  # 任务⑨ 首板洗盘·首次触发（卡片与 sheet）
import inst_hold  # 机构持仓标识（机构重仓判定，东方财富）
import regime_env as RE
import date_utils as DU
import buy_point_engine as BP  # 大盘状态（多/空）下的形态分组胜率

NOON = os.environ.get('NOON') == '1'   # 午盘版：数据截至上午收盘，复盘沿用上一交易日
_arg_mmdd = sys.argv[1] if len(sys.argv) > 1 else None
if _arg_mmdd:
    DATE = DU.resolve_mmdd(_arg_mmdd)
    MMDD = DU.mmdd_of(DATE)
else:
    _d, _mm, _ = DU.latest_json('daily_review')
    if not _d:
        _d, _mm = DU.latest_date_across(['greentrend', 'longgreen', 'wave_descent'])
    DATE = _d or DU.bj_today_str('%Y-%m-%d')
    MMDD = _mm or DATE.replace('-', '')[4:]

def _safe_load_screen(pref, mmdd):
    fn = '%s_%s.json' % (pref, mmdd)
    if os.path.exists(fn):
        return json.load(open(fn, encoding='utf-8'))
    return {'hits': [], 'market': {'state': '多头', 'sh_close': 0.0, 'ma20': 0.0}, 'sensitivity': {}}

g = _safe_load_screen('greentrend', MMDD)
lg = _safe_load_screen('longgreen', MMDD)
w = _safe_load_screen('wave_descent', MMDD)
REV_PREV = False
_empty_stat = {'n': 0, 'win_today': 0.0, 'win_since': 0.0, 'avg_today': 0.0, 'avg_since': 0.0, 'med_since': 0.0}
_all_tks = ('T1', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'T8', 'T9', 'T10')
try:
    rev = json.load(open('daily_review_%s.json' % MMDD, encoding='utf-8'))
except Exception:
    _pd, _pmm, _pfn = DU.latest_json('daily_review', before_date=DATE)
    if _pfn:
        rev = json.load(open(_pfn, encoding='utf-8'))
        REV_PREV = True
    elif NOON:
        rev = {'date': DATE, 'stat': {k: dict(_empty_stat) for k in _all_tks},
               'by_task': {k: {} for k in _all_tks}, 'perday': {}, 'records': [],
               'groups_T1': {}, 'groups_T2': {}}
        REV_PREV = True
    else:
        raise
# 首板回踩（任务④）与超跌回踩：文件缺失时安全降级为空
fzt = (json.load(open('first_zt_pb_%s.json' % MMDD))
       if os.path.exists('first_zt_pb_%s.json' % MMDD)
       else {'hits': [], 'first_zt_total': 0})
osd = (json.load(open('oversold_%s.json' % MMDD))
       if os.path.exists('oversold_%s.json' % MMDD)
       else {'items': [], 'near': [], 'n': 0, 'n_near': 0, 'market': {}})
nz = (json.load(open('near_zero_%s.json' % MMDD))
      if os.path.exists('near_zero_%s.json' % MMDD)
      else {'hits': [], 'market': {}})
m = g['market']
SENS = w['sensitivity']

# ---------- 当日选票合并 ----------
T = []
for x in g['hits']:
    extra = '强势档' if x.get('trend') == '强势' else '宽松档'
    if x.get('steady'):
        extra += ' · 稳步'
    T.append({'task': '①', 'tname': '①绿柱1-7天+上升趋势', 'name': x['name'], 'symbol': x['symbol'],
              'trade': x['trade'], 'chg': x['chg'],
              'form': '绿柱%d天' % x['days'],
              'dkey': '绿柱%d天%s' % (x['days'], '·稳步' if x.get('steady') else ''),
              'detail': '柱值%s · %s' % (x['hist'], extra),
              'amount': x['amount_yi'], 'turn': x['turn'], 'mkt': x['mktcap_yi']})
for x in lg['hits']:
    if x['state'] == '绿柱末期':
        form = '绿柱末期'
        det = '绿柱%d天 · 柱值%s' % (x['green_days'], x['hist'])
    else:
        form = '刚转红'
        det = '转红前绿柱%d天 · 红柱%d天 · 柱值%s' % (x['green_before'], x['red_days'], x['hist'])
    det += ' · 近20日%+.2f%%' % x['chg20']
    T.append({'task': '②', 'tname': '②长绿柱贴零轴转红', 'name': x['name'], 'symbol': x['symbol'],
              'trade': x['trade'], 'chg': x['chg'], 'form': form, 'dkey': form, 'detail': det,
              'amount': x['amount_yi'], 'turn': x['turn'], 'mkt': x['mktcap_yi']})
for x in w['hits']:
    T.append({'task': '③', 'tname': '③峰谷回落段一致+趋势向上', 'name': x['name'], 'symbol': x['symbol'],
              'trade': x['trade'], 'chg': x['chg'], 'form': 'CV %.2f' % x['cv_down'],
              'dkey': ('CV≤0.5' if x['cv_down'] <= 0.5 else 'CV0.5-0.6' if x['cv_down'] <= 0.6
                       else 'CV0.6-0.7' if x['cv_down'] <= 0.7 else 'CV>0.7'),
              'detail': '均回落%.1f天 · 距峰%.2f%% · 峰后%d天 · 距前谷%.2f%%' % (
                  x['mean_down'], x['retr_from_peak'], x['days_after_peak'],
                  x['dist_prev_trough'] if x['dist_prev_trough'] is not None else 0),
              'amount': x['amount_yi'], 'turn': x['turn'], 'mkt': x['mktcap_yi']})

# ④超跌回踩（今日 items）
for x in osd.get('items', []):
    T.append({'task': '④', 'tname': '④超跌回踩', 'name': x['name'], 'symbol': x['symbol'],
              'trade': x['close'], 'chg': x['chg'], 'form': '超跌', 'dkey': '超跌回踩',
              'detail': '绿柱%d天 · 柱值%s · 距MA20 %.2f%%' % (x['green_days'], x['hist'], x['dev']),
              'amount': x.get('amount_yi', 0), 'turn': x.get('turn', 0), 'mkt': x.get('mktcap_yi', 0)})
# ⑤首板回踩（今日 hits）
for x in fzt.get('hits', []):
    T.append({'task': '⑤', 'tname': '⑤首板回踩', 'name': x['name'], 'symbol': x['symbol'],
              'trade': x['trade'], 'chg': x['chg'], 'form': '首板回踩', 'dkey': '首板回踩',
              'detail': '缩量比%.2f · 涨停量比%.2f' % (x['vol_shrink'], x['zt_vol_ratio']),
              'amount': x.get('amount_yi', 0), 'turn': x.get('turn', 0), 'mkt': x.get('ltsz_yi', 0)})
# ⑩绿柱贴零轴（今日 hits）
for x in nz.get('hits', []):
    T.append({'task': '⑩', 'tname': '⑩绿柱贴零轴', 'name': x['name'], 'symbol': x['symbol'],
              'trade': x['trade'], 'chg': x['chg'], 'form': '绿柱%d天' % x['days'],
              'dkey': '绿柱%d天' % x['days'],
              'detail': '柱值%s · 近20日%+.2f%%' % (x['hist'], x['chg20']),
              'amount': x['amount_yi'], 'turn': x['turn'], 'mkt': x['mktcap_yi']})

for t in T:
    t['band'] = 1 if 10.0 <= t['trade'] <= 20.0 else 0
    t['gate'] = '正常'   # 门禁默认值，情绪/大盘判定后覆盖

n1, n2, n3 = len(g['hits']), len(lg['hits']), len(w['hits'])
tot = len(T)
uniq = len(set(t['symbol'] for t in T))
ups = sum(1 for t in T if t['chg'] > 0)
dns = sum(1 for t in T if t['chg'] < 0)
flat = tot - ups - dns
avg_chg = sum(t['chg'] for t in T) / tot if tot else 0
band_t = [t for t in T if t['band']]
band_up = sum(1 for t in band_t if t['chg'] > 0)

# ---------- 复盘数据 ----------
stat = rev['stat']
by_task = rev['by_task']
perday = rev['perday']
records = rev['records']
g1, g2 = rev['groups_T1'], rev['groups_T2']
dates = sorted(set(r['date'] for r in records) | set(by_task.get('T1', {}).keys()))

def nheld(dd, tk):
    """该批该任务已持有的交易日数（动态推导，不写死映射）"""
    d = perday.get(dd, {}).get(tk, {})
    return len(d)

def tn_label(dd, tk):
    k = nheld(dd, tk)
    if k == 0:
        return '当日'
    return 'T+%d' % k

RT_ALL = ('T1', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'T8', 'T9', 'T10')

# 3日胜率（per_day 第3个累计为正）
w3 = {}
for dd in dates:
    for tk in RT_ALL:
        rs = [r for r in records if r['date'] == dd and r['task'] == tk]
        ok = [r for r in rs if len(r.get('per_day', [])) >= 3]
        if not ok:
            w3[(dd, tk)] = None
            continue
        win = sum(1 for r in ok if r['per_day'][2]['cum'] > 0)
        avg = sum(r['per_day'][2]['cum'] for r in ok) / len(ok)
        w3[(dd, tk)] = {'n': len(ok), 'win': round(win * 100.0 / len(ok), 1), 'avg': round(avg, 2)}

def form_of(r):
    if r['task'] == 'T1':
        f = '绿柱%d天' % r.get('days', 0)
        if r.get('steady'):
            f += '·稳步'
        return f
    if r['task'] == 'T10':
        return '绿柱%d天' % r.get('days', 0)
    if r['task'] == 'T2':
        return r.get('state', '')
    if r['task'] == 'T4':
        return '超跌'
    if r['task'] == 'T5':
        return '首板回踩'
    if r['task'] == 'T6':
        return r.get('tier') or '深跌反包'
    if r['task'] == 'T7':
        return r.get('kind') or '平台回踩'
    if r['task'] == 'T8':
        return '地量放量'
    if r['task'] == 'T9':
        return '首板洗盘'
    return 'CV %.2f' % r.get('cv', 0)

maxk = max((len(r.get('per_day', [])) for r in records), default=0)

# ---------- 分任务明细胜率（T+1 / T+3，含最高胜率标记） ----------
def detail_key(r):
    if r['task'] == 'T1':
        return '绿柱%d天%s' % (r.get('days', 0), '·稳步' if r.get('steady') else '')
    if r['task'] == 'T10':
        return '绿柱%d天' % r.get('days', 0)
    if r['task'] == 'T2':
        return r.get('state', '')
    if r['task'] == 'T4':
        return '超跌回踩'
    if r['task'] == 'T5':
        return '首板回踩'
    if r['task'] == 'T6':
        return r.get('tier') or '深跌反包'
    if r['task'] == 'T7':
        return r.get('kind') or '平台回踩'
    if r['task'] == 'T8':
        return '地量放量'
    if r['task'] == 'T9':
        return '首板洗盘'
    cv = r.get('cv', 0)
    if cv <= 0.5:
        return 'CV≤0.5'
    if cv <= 0.6:
        return 'CV0.5-0.6'
    if cv <= 0.7:
        return 'CV0.6-0.7'
    return 'CV>0.7'

TASK_NAME = {'T1': '①MACD绿柱跨度小+上升趋势', 'T2': '②长绿柱贴零轴转红', 'T3': '③峰谷回落段一致+趋势向上',
             'T4': '④超跌回踩', 'T5': '⑤首板回踩', 'T6': '⑥深跌反包', 'T7': '⑦平台回踩',
             'T8': '⑧地量放量', 'T9': '⑨首板洗盘', 'T10': '⑩绿柱贴零轴'}

def win_stats(rs):
    t1 = [r for r in rs if len(r.get('per_day', [])) >= 1]
    t3 = [r for r in rs if len(r.get('per_day', [])) >= 3]
    t5 = [r for r in rs if len(r.get('per_day', [])) >= 5]
    w1 = round(sum(1 for r in t1 if r['per_day'][0]['chg'] > 0) * 100.0 / len(t1), 1) if t1 else None
    a1 = round(sum(r['per_day'][0]['chg'] for r in t1) / len(t1), 2) if t1 else None
    w3 = round(sum(1 for r in t3 if r['per_day'][2]['cum'] > 0) * 100.0 / len(t3), 1) if t3 else None
    a3 = round(sum(r['per_day'][2]['cum'] for r in t3) / len(t3), 2) if t3 else None
    w5 = round(sum(1 for r in t5 if r['per_day'][4]['cum'] > 0) * 100.0 / len(t5), 1) if t5 else None
    a5 = round(sum(r['per_day'][4]['cum'] for r in t5) / len(t5), 2) if t5 else None
    # 涨停率：有持有期数据的样本中，入选后曾盘中触及涨停（含炸板）的比例
    zt_hits = sum(1 for r in t1 if r.get('ever_zt'))
    zt_rate = round(zt_hits * 100.0 / len(t1), 1) if t1 else None
    return {'n': len(rs), 'w1': w1, 'a1': a1, 'n1': len(t1), 'w3': w3, 'a3': a3, 'n3': len(t3),
            'w5': w5, 'a5': a5, 'n5': len(t5),
            'zt_rate': zt_rate, 'zt_n': len(t1), 'has_zt': zt_hits > 0}

TASK_WIN, DETAIL_WIN = {}, {}
for tk in RT_ALL:
    rs_all = [r for r in records if r['task'] == tk]
    TASK_WIN[tk] = win_stats(rs_all)
    dg = {}
    for r in rs_all:
        dg.setdefault(detail_key(r), []).append(r)
    DETAIL_WIN[tk] = {k: win_stats(v) for k, v in dg.items()}

# 全局最高胜率（任务整体对比，用于"表现最好"标记）；加最小样本门槛，防止 T4/T5 小样本误导
def _best(key_w, key_n, min_n):
    cand = {x: TASK_WIN[x][key_w] for x in TASK_WIN
            if TASK_WIN[x][key_w] is not None and TASK_WIN[x][key_n] >= min_n}
    return max(cand, key=cand.get) if cand else None
BEST_T1 = _best('w1', 'n1', 10)
BEST_T3 = _best('w3', 'n3', 10)
BEST_T5 = _best('w5', 'n5', 10)

# ---------- 近期环境（最近6个入选日）任务级胜率：窗口每日滚动，反映当前退潮/冰点 ----------
ENV_WIN_N = 6
_env_all_dates = sorted(set(r['date'] for r in records))
ENV_DATES = _env_all_dates[-ENV_WIN_N:]
ENV_WIN = {}
for _tk in RT_ALL:
    ENV_WIN[_tk] = win_stats([r for r in records
                              if r['task'] == _tk and r['date'] in ENV_DATES])
ENV_RANGE = ('%s~%s' % (ENV_DATES[0][5:].replace('-', '/'), ENV_DATES[-1][5:].replace('-', '/'))) if ENV_DATES else '暂无'
ENV_DATES_TXT = ('、'.join(d[5:] for d in ENV_DATES)) if ENV_DATES else '暂无历史样本'
_TK_CIRCLE = {'T1': '①', 'T2': '②', 'T3': '③', 'T4': '④', 'T5': '⑤',
              'T6': '⑥', 'T7': '⑦', 'T8': '⑧', 'T9': '⑨', 'T10': '⑩'}

def _env_wcell(w, n):
    if w is None:
        return '<td class="na">—</td>'
    return ('<td class="%s">%.1f%%<span class="tdate"> n=%d</span></td>'
            % ('up' if w >= 50 else 'down', w, n))

def _env_acell(a):
    if a is None:
        return '<td class="na">—</td>'
    return '<td class="%s">%+.2f%%</td>' % ('up' if a > 0 else 'down', a)

_env_rows = []
for _tk in RT_ALL:
    _e = ENV_WIN[_tk]
    _env_rows.append(
        '<tr><td>%s</td>%s%s%s%s%s%s</tr>' % (
            _TK_CIRCLE[_tk],
            _env_wcell(_e['w1'], _e['n1']), _env_acell(_e['a1']),
            _env_wcell(_e['w3'], _e['n3']), _env_acell(_e['a3']),
            _env_wcell(_e['w5'], _e['n5']), _env_acell(_e['a5'])))
ENV_ROWS = ''.join(_env_rows)

# ---------- 涨停统计（并入总表） ----------
LU = {}
_lu = '涨停统计_%s.xlsx' % MMDD
if os.path.exists(_lu):
    from openpyxl import load_workbook as _lw
    _wb = _lw(_lu)
    for _sn in _wb.sheetnames:
        _ws = _wb[_sn]
        LU[_sn] = [[_ws.cell(r, c).value for c in range(1, _ws.max_column + 1)]
                   for r in range(1, _ws.max_row + 1)]
LU_OV = {}
for row in LU.get('概览', [])[1:]:
    if row and row[0]:
        LU_OV[str(row[0])] = row[1]


# —— 涨停四表统一排序整理（HTML 与 XLSX 同口径；只调排序，不改任何统计值）——
def _lb_num(s):
    """连板标签转数字：'6板'→6、'首板'→1、空→0"""
    if isinstance(s, (int, float)):
        return int(s)
    s = str(s).strip()
    if s in ('首板', '', 'None'):
        return 1
    digits = ''
    for ch in s:
        if ch.isdigit():
            digits += ch
        else:
            break
    return int(digits) if digits else 0


LU_SORTED = {}
for _sn in ('概览', '板块统计', '涨停明细', '连板梯队'):
    _rows = LU.get(_sn) or []
    if not _rows:
        continue
    _head = _rows[0]
    _body = [r for r in _rows[1:] if r and r[0]]
    if _sn == '涨停明细':
        # 连板数降序 → 同连板按当日成交额降序 → 再按涨幅降序
        _body.sort(key=lambda r: (-(r[7] or 0), -(r[17] or 0), -(r[6] or 0)))
    elif _sn == '板块统计':
        # 涨停家数降序 → 最高连板降序 → 合计成交额降序
        _body.sort(key=lambda r: (-(r[1] or 0), -_lb_num(r[2]), -(r[4] or 0)))
    elif _sn == '连板梯队':
        # 板数降序：最高板在最上面，首板垫底
        _body.sort(key=lambda r: -_lb_num(r[0]))
    LU_SORTED[_sn] = [_head] + _body


# —— 涨停分档历史胜率（近一年 14,464 条涨停事件，由 zt_year_scan.py + zt_backtest_year.py 生成）——
ZT_DIV = {}
try:
    _zfj = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'zt_year_backtest.json')
    if os.path.exists(_zfj):
        ZT_DIV = json.load(open(_zfj, encoding='utf-8')).get('A', {})
except Exception as _e:
    print('[warn] 涨停档位胜率未载入: %s' % _e, file=sys.stderr)


ZTP = {}
try:
    _ztpf = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'zt_today_prob_%s.json' % MMDD)
    if os.path.exists(_ztpf):
        for _x in json.load(open(_ztpf, encoding='utf-8')):
            ZTP[str(_x.get('code'))] = _x
except Exception as _e:
    print('[warn] 逐票条件胜率未载入: %s' % _e, file=sys.stderr)


def _div_key(lbc):
    if not lbc or lbc <= 1:
        return '首板(1板)'
    if lbc == 2:
        return '2板'
    if lbc == 3:
        return '3板'
    return '4板及以上'


def _div_txt(lbc, code=None):
    """优先返回该股自身条件胜率(连板×量比×成交额×距MA20)，缺失时回退连板档基准"""
    x = ZTP.get(str(code)) if code else None
    if x and x.get('t1'):
        _p = (' · 晋级%.1f%%' % x['pz']) if x.get('pz') else ''
        return '%.1f%% / %.1f%% / %.1f%%%s' % (x['t1'], x.get('t3') or 0, x.get('t5') or 0, _p)
    s = ZT_DIV.get(_div_key(lbc)) or {}
    if not s.get('t1'):
        return '—'
    return '%.1f%% / %.1f%% / %.1f%%' % (s['t1'], s.get('t3') or 0, s.get('t5') or 0)

def cur_prog(dd, tk):
    """未满窗批次：当前进度（截至最新交易日）的累计胜率与均值"""
    d = perday.get(dd, {}).get(tk, {})
    if not d:
        return None
    last = sorted(d.keys())[-1]
    return {'held': len(d), 'date': last, 'win': d[last]['cum_win'], 'avg': d[last]['cum_avg']}

TK = {'T1': '①', 'T2': '②', 'T3': '③', 'T4': '④', 'T5': '⑤',
      'T6': '⑥', 'T7': '⑦', 'T8': '⑧', 'T9': '⑨', 'T10': '⑩'}

# ---------- HTML ----------
_TKMAP = {'①': 'T1', '②': 'T2', '③': 'T3', '④': 'T4', '⑤': 'T5', '⑩': 'T10'}

def _env_line(task, dkey, window):
    """当前大盘状态下的同一形态胜率，作为胜率单元格的第二行小字"""
    try:
        e = RE.info(task, dkey, DATE, window)
    except Exception:
        return ''
    if not e['cur']:
        return '<div class="envw">状态未定（盘中/盘前）</div>'
    lab = e.get('lab') or '今'
    if e['cur_w'] is None:
        return '<div class="envw">%s%s 样本不足 · %s %s</div>' % (
            lab, e['cur'], e['oth'], ('%.1f%%' % e['oth_w']) if e['oth_w'] is not None else '—')
    return '<div class="envw">%s%s %.1f%%（n%d）· %s %s</div>' % (
        lab, e['cur'], e['cur_w'], e['cur_n'], e['oth'],
        ('%.1f%%' % e['oth_w']) if e['oth_w'] is not None else '—')


def _win_cells(t):
    # 该票所属形态分组的历史 T+1 / T+3 / T+5 胜率、历史涨停、涨停率（来自 DETAIL_WIN）
    grp = DETAIL_WIN.get(_TKMAP[t['task']], {}).get(t['dkey'])
    if not grp:
        return ('<td class="na">—</td><td class="na">—</td><td class="na">—</td>'
                '<td class="na">—</td><td class="na">—</td>')
    w1, w3, w5 = grp['w1'], grp['w3'], grp['w5']
    c1 = '<td class="%s" title="该分组历史T+1胜率，样本n=%d">%s</td>' % (
        'up' if (w1 is not None and w1 >= 50) else 'down', grp['n1'],
        ('%.1f%%' % w1) if w1 is not None else '—')
    c1 = c1[:-5] + _env_line(_TKMAP[t['task']], t['dkey'], 't1') + '</td>'
    c3 = '<td class="%s" title="该分组历史T+3胜率，样本n=%d">%s</td>' % (
        'up' if (w3 is not None and w3 >= 50) else 'down', grp['n3'],
        ('%.1f%%' % w3) if w3 is not None else '—')
    c3 = c3[:-5] + _env_line(_TKMAP[t['task']], t['dkey'], 't3') + '</td>'
    c5 = '<td class="%s" title="该分组历史T+5胜率（第5日累计为正），样本n=%d">%s</td>' % (
        'up' if (w5 is not None and w5 >= 50) else 'down', grp['n5'],
        ('%.1f%%' % w5) if w5 is not None else '—')
    # 历史涨停（含炸板）：该分组是否出现过
    ch = ('<td class="up" title="该分组历史上出现过盘中触及涨停（含炸板）">有</td>'
          if grp['has_zt'] else '<td class="na" title="该分组历史上未出现盘中涨停">无</td>')
    zr = grp['zt_rate']
    cz = '<td class="%s" title="该分组入选后涨停率（含炸板），样本n=%d">%s</td>' % (
        'up' if (zr is not None and zr >= 50) else 'down', grp['zt_n'],
        ('%.1f%%' % zr) if zr is not None else '—')
    return c1 + c3 + c5 + ch + cz

def detail_html(t):
    """形态细节：拆成可换行的小标签，关键档位/状态着色，列宽受限时不挤成一团"""
    _HIGHLIGHT = {'强势档': 'd-strong', '稳步': 'd-steady', '绿柱末期': 'd-state', '刚转红': 'd-state'}
    tags = []
    for seg in t['detail'].split(' · '):
        cls = 'dtag' + (' ' + _HIGHLIGHT[seg] if seg in _HIGHLIGHT else '')
        tags.append('<span class="%s">%s</span>' % (cls, seg))
    return '<span class="dtags">%s</span>' % ''.join(tags)

def tr_today(t):
    cls = 'up' if t['chg'] > 0 else ('down' if t['chg'] < 0 else '')
    band = '<span class="band">10-20</span>' if t['band'] else ''
    gcls = {'可买': 'g-buy', '正常': 'g-normal', '观察': 'g-watch', '剔除': 'g-cut'}[t['gate']]
    rowcls = ' class="gate-cut"' if t['gate'] == '剔除' else ''
    return ('<tr%s><td>%s</td><td><span class="g %s">%s</span></td><td>%s%s</td><td>%s</td>%s<td>%s</td><td class="%s">%+.2f%%</td>%s'
            '<td>%s</td><td class="tl">%s</td><td>%s</td><td>%s</td><td>%s</td>%s</tr>') % (
        rowcls, t['task'], gcls, t['gate'], t['name'], band, t['symbol'].upper(),
        inst_hold.html_td(t['symbol'][-6:]),
        t['trade'], cls, t['chg'], BP.html_td(t.get('bp')),
        t['form'], detail_html(t), t['amount'], t['turn'], t['mkt'], _win_cells(t))

block = {}
for k in ('①', '②', '③', '④', '⑤'):
    items = [t for t in T if t['task'] == k]
    items.sort(key=lambda x: -x['amount'])
    block[k] = ''.join(tr_today(t) for t in items)

# ---------- 今日涨停 ∩ 形态命中 ----------
# 口径：当日涨停池（含炸板）逐只与①-⑤形态条件比对，只列出同时命中形态的涨停股。
# 筛选脚本本身不排除涨停股，此处不额外放宽任何条件，纯粹是交集视图。
def _lu_hits(dd):
    p = 'daily_limitup_%s.json' % dd
    if not os.path.exists(p):
        return []
    try:
        return json.load(open(p)).get('hits') or []
    except Exception:
        return []

LU_HITS = _lu_hits(MMDD)
LU_MAP = {}
for _h in LU_HITS:
    LU_MAP.setdefault(str(_h.get('code') or '').zfill(6), _h)

# ---------- 情绪档位门禁：涨停梯队 + 晋级率/炸板率 + 上一批 T+1 赚钱效应 ----------
def _emo_metrics():
    hits = LU_HITS
    n = len(hits)
    lb = sum(1 for x in hits if (x.get('lbc') or 0) >= 2)
    zb = sum(1 for x in hits if x.get('zbc'))
    maxlb = max((x.get('lbc') or 1) for x in hits) if hits else 0
    lu_files = [mm for _, mm, _ in DU.list_dated_jsons('daily_limitup', before_date=DATE)]
    prev_n, peak = None, n
    for dd in lu_files[-6:]:
        try:
            c = len(json.load(open('daily_limitup_%s.json' % dd)).get('hits') or [])
        except Exception:
            c = 0
        peak = max(peak, c)
        if dd == lu_files[-1]:
            prev_n = c
    jinji = (lb / prev_n * 100) if prev_n else None
    zbr = (zb / (n + zb) * 100) if (n + zb) else None
    drop = (1 - n / peak) * 100 if peak else None
    by = {}
    for r in records:
        if len(r.get('per_day', [])) > 0:
            by.setdefault(r['date'], []).append(r['per_day'][0]['chg'])
    t1, t1_day = None, None
    if by:
        t1_day = max(by)
        v = by[t1_day]
        t1 = sum(1 for z in v if z > 0) / len(v) * 100
    return dict(n=n, lb=lb, maxlb=maxlb, zb=zb, prev_n=prev_n,
                jinji=jinji, zbr=zbr, drop=drop, t1=t1, t1_day=t1_day)

EMO = _emo_metrics()

def _emo_level(e):
    flags = []
    if e['jinji'] is not None and e['jinji'] < 20:
        flags.append('晋级率<20%')
    if e['zbr'] is not None and e['zbr'] > 35:
        flags.append('炸板率>35%')
    if e['drop'] is not None and e['drop'] >= 40:
        flags.append('家数较高点回落≥40%')
    if e['n'] > 0 and e['maxlb'] <= 4:
        flags.append('最高板≤4')
    if e['t1'] is not None and e['t1'] < 40:
        flags.append('上批T+1胜率<40%')
    score = len(flags)
    if (e['n'] >= 60 and e['jinji'] is not None and e['jinji'] >= 30
            and e['zbr'] is not None and e['zbr'] < 30):
        level = '高潮'
    elif score >= 3:
        level = '冰点'
    elif score == 2:
        level = '退潮'
    else:
        level = '回暖/中性'
    return level, flags

EMO_LEVEL, EMO_FLAGS = _emo_level(EMO)
EMO_WEAK = EMO_LEVEL in ('退潮', '冰点')

# ---------- 退潮/冰点门禁：弱势环境自动降权，只留强势子集；全部票保留、状态可追溯 ----------
import statistics
GATE_ACTIVE = (m['state'] == '空头') or EMO_WEAK
# ①②各任务成交额中位数（强势子集门槛）
_amt_med = {}
for _k in ('①', '②', '⑩'):
    _amts = [t['amount'] for t in T if t['task'] == _k]
    _amt_med[_k] = statistics.median(_amts) if _amts else 0

def _gate_of(t):
    if not GATE_ACTIVE:
        return '正常'
    k = t['task']
    if EMO_LEVEL == '冰点':
        if k == '④':
            return '观察'   # ④超跌回踩主场在空头/冰点，保留观察不误剔
        if k in ('③', '⑤'):
            return '剔除'   # 冰点：回踩/左侧/接力直接过滤
        if k in ('①', '②', '⑩'):
            return '可买' if (t['chg'] >= 0 and t['amount'] >= _amt_med[k]) else '观察'
    else:  # 退潮
        if k in ('③', '④', '⑤'):
            return '观察'   # 退潮：暂停③回踩买入，④⑤接力/低吸降级
        if k in ('①', '②', '⑩'):
            return '可买' if (t['chg'] >= 0 and t['amount'] >= _amt_med[k]) else '观察'
    return '正常'

for t in T:
    t['gate'] = _gate_of(t)

GATE_ORDER = {'可买': 0, '正常': 1, '观察': 2, '剔除': 3}
GATE_COUNTS = {g: sum(1 for t in T if t['gate'] == g)
               for g in ('可买', '正常', '观察', '剔除')}

# 重建选票 block：门禁状态优先、组内成交额降序（覆盖 355 行首次构建）
def _gate_sort(t):
    return (GATE_ORDER[t['gate']], -t['amount'])
_ALL_T_BP = BP.compute_for_symbols({t['symbol']: _TKMAP.get(t['task'], 'T1') for t in T}, run_d=DATE)
for _t in T:
    _t['bp'] = _ALL_T_BP.get(_t['symbol'])
block = {}
for k in ('①', '②', '③', '④', '⑤', '⑩'):
    items = [t for t in T if t['task'] == k]
    items.sort(key=_gate_sort)
    block[k] = ''.join(tr_today(t) for t in items)


# ===== 今日选票去重：同一票被多个任务命中只保留一行，第一列标注命中任务 =====
def _dedup_today(src):
    agg = {}
    for t in src:
        s = t['symbol']
        if s not in agg:
            agg[s] = {'name': t['name'], 'symbol': s, 'trade': t['trade'], 'chg': t['chg'],
                      'amount': t['amount'], 'turn': t['turn'], 'mkt': t['mkt'], 'band': t['band'],
                      'members': []}
        agg[s]['members'].append(t)
    out = []
    for s, v in agg.items():
        mem = sorted(v['members'], key=lambda x: x['task'])
        tasks = [m['task'] for m in mem]
        v['tasks'] = tasks
        v['ntask'] = len(tasks)
        v['task_label'] = ''.join(tasks)
        v['gate'] = min((m['gate'] for m in mem), key=lambda g: GATE_ORDER[g])
        v['form'] = ' '.join('%s%s' % (m['task'], m['form']) for m in mem)
        v['detail'] = ' · '.join('%s:%s' % (m['task'], m['detail']) for m in mem)
        out.append(v)
    # 按门禁排列：可买→正常→观察→剔除，组内再按成交额降序
    out.sort(key=lambda x: (GATE_ORDER[x['gate']], -x['amount']))
    return out

T_DEDUP = _dedup_today(T)
_BP_DEDUP_MAP = BP.compute_for_symbols(
    {v['symbol']: _TKMAP.get(v['tasks'][0], 'T1') for v in T_DEDUP}, run_d=DATE
)
for _v in T_DEDUP:
    _v['bp'] = _BP_DEDUP_MAP.get(_v['symbol'])

def _grp_of_member(m):
    return DETAIL_WIN.get(_TKMAP[m['task']], {}).get(m['dkey'])

def _multi_td(v, key, is_pct, zh_mode=False):
    # 多任务胜率单元格：每个任务一行，单任务时普通显示
    lines = []
    for m in v['members']:
        grp = _grp_of_member(m)
        val = grp[key] if grp else None
        if zh_mode:
            has = bool(grp and grp['has_zt'])
            lines.append((m['task'], '有' if has else '无', has))
        elif val is None:
            lines.append((m['task'], '—', None))
        else:
            good = val >= 50 if is_pct else val > 0
            lines.append((m['task'], ('%.1f%%' % val) if is_pct else ('%+.2f%%' % val), good))
    if len(lines) == 1:
        tk, txt, good = lines[0]
        if zh_mode:
            cls = 'up' if good else 'na'
        elif good is None:
            cls = 'na'
        else:
            cls = 'up' if good else 'down'
        return '<td class="%s">%s</td>' % (cls, txt)
    body = '<br>'.join(
        '<span class="%s">%s%s</span>' % (
            ('up' if g else ('na' if g is None else 'down')), tk, txt)
        for tk, txt, g in lines)
    return '<td class="dtiny">%s</td>' % body

def _multi_env(v, window):
    """去重表用：把每个命中形态「当前大盘状态下的胜率」压成一行小字"""
    parts, lab = [], '今'
    for m in v['members']:
        try:
            e = RE.info(_TKMAP.get(m['task'], m['task']), m.get('dkey') or '', DATE, window)
        except Exception:
            continue
        if not e['cur'] or e['cur_w'] is None:
            continue
        lab = e.get('lab') or '今'
        parts.append('%s%s%.1f%%(n%d)' % (
            m['task'], '多' if e['cur'] == '多头' else '空', e['cur_w'], e['cur_n']))
    if not parts:
        return ''
    return '<div class="envw">%s态 %s</div>' % (lab, ' · '.join(parts))


def _inst_td(v):
    return inst_hold.html_td(v['symbol'][-6:])

def tr_dedup(v):
    cls = 'up' if v['chg'] > 0 else ('down' if v['chg'] < 0 else '')
    band = '<span class="band">10-20</span>' if v['band'] else ''
    gmap = {'可买': 'g-buy', '正常': 'g-normal', '观察': 'g-watch', '剔除': 'g-cut'}
    ttl = '命中%d个任务：%s' % (v['ntask'], '、'.join(v['tasks']))
    rowcls = ' class="gate-cut"' if v['gate'] == '剔除' else ''
    tk_cls = 'zt-badge' if v['ntask'] > 1 else ''
    taskcell = '<span class="%s" title="%s">%s</span>' % (tk_cls, ttl, v['task_label'])
    w3cell = _multi_td(v, 'w3', True)
    _mv = _multi_env(v, 't3')
    if _mv:
        w3cell = w3cell[:-5] + _mv + '</td>'
    return ('<tr%s><td>%s</td><td><span class="g %s">%s</span></td><td>%s%s</td><td>%s</td>%s'
            '<td>%s</td><td class="%s">%+.2f%%</td>%s<td class="tl">%s</td><td class="tl dtiny">%s</td>'
            '<td>%s</td><td>%s</td><td>%s</td>%s%s%s%s%s</tr>') % (
        rowcls, taskcell, gmap[v['gate']], v['gate'], v['name'], band, v['symbol'].upper(),
        _inst_td(v),
        v['trade'], cls, v['chg'], BP.html_td(v.get('bp')), v['form'], v['detail'],
        v['amount'], v['turn'], v['mkt'],
        _multi_td(v, 'w1', True), w3cell, _multi_td(v, 'w5', True),
        _multi_td(v, 'has_zt', False, zh_mode=True), _multi_td(v, 'zt_rate', True))

TODAY_DEDUP_ROWS = ''.join(tr_dedup(v) for v in T_DEDUP)


def _emo_fmt(v):
    return '—' if v is None else '%.1f%%' % v

EMO_DETAIL = ('涨停 %d · 连板 %d · 最高 %d 板 · 晋级率 %s · 炸板率 %s · 较高点回落 %s · 上批(%s)T+1 %s'
              % (EMO['n'], EMO['lb'], EMO['maxlb'], _emo_fmt(EMO['jinji']), _emo_fmt(EMO['zbr']),
                 _emo_fmt(EMO['drop']), EMO['t1_day'] or '—', _emo_fmt(EMO['t1'])))

ZT_HIT = [t for t in T if t['symbol'][-6:] in LU_MAP]
ZT_HIT.sort(key=lambda x: (x['task'], -x['amount']))

def _lu_attr(t):
    lu = LU_MAP.get(t['symbol'][-6:], {})
    try:
        lbc = int(lu.get('lbc') or 1)
    except Exception:
        lbc = 1
    try:
        zbc = int(lu.get('zbc') or 0)
    except Exception:
        zbc = 0
    return ('首板' if lbc <= 1 else '连板%d板' % lbc,
            lu.get('fbt') or '—', ('炸板%d次' % zbc) if zbc else '未炸板', lbc, zbc)

def tr_zthit(t):
    kind, fbt, ztxt, lbc, zbc = _lu_attr(t)
    cls = 'up' if t['chg'] > 0 else ('down' if t['chg'] < 0 else '')
    return ('<tr><td>%s</td><td>%s</td><td>%s</td>%s<td>%s</td><td>%s</td><td>%s</td>'
            '<td>%s</td><td class="%s">%+.2f%%</td><td>%s</td><td>%s</td>'
            '<td class="tl">%s</td>%s</tr>') % (
        t['task'], t['name'], t['symbol'].upper(),
        inst_hold.html_td(t['symbol'][-6:]),
        kind, fbt, ztxt,
        t['trade'], cls, t['chg'], t['amount'], t['form'], detail_html(t), _win_cells(t))

ZT_ROWS = ''.join(tr_zthit(t) for t in ZT_HIT)
if not ZT_ROWS:
    ZT_ROWS = ('<tr><td colspan="18" class="na">今日涨停股中没有同时命中任务①-⑤形态的票'
               '（筛选脚本本身不排除涨停股，命中数少是因为涨停当日MACD多为红柱、或已突破趋势条件）</td></tr>')
_zt_sb = sum(1 for t in ZT_HIT if _lu_attr(t)[3] <= 1)
_zt_lb = len(ZT_HIT) - _zt_sb
ZT_NOTE = ('其中首板 %d 只、连板（≥2板）%d 只；占当日涨停 %d 只的 %.0f%%。'
           % (_zt_sb, _zt_lb, len(LU_HITS), (100.0 * len(ZT_HIT) / len(LU_HITS)) if LU_HITS else 0))

def tr_rec(r):
    cls = 'up' if r['chg_today'] > 0 else ('down' if r['chg_today'] < 0 else '')
    cls2 = 'up' if r['chg_since'] > 0 else ('down' if r['chg_since'] < 0 else '')
    path = ' · '.join('%+.2f' % p['chg'] for p in r.get('per_day', [])[:4]) or '—'
    return ('<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>'
            '<td class="%s">%+.2f%%</td><td class="%s">%+.2f%%</td><td class="tl">%s</td></tr>') % (
        TK[r['task']], r['date'][5:], r['name'], r['symbol'].upper(), form_of(r),
        r['trade_in'], r['trade_today'], cls, r['chg_today'], cls2, r['chg_since'], path)

# 回测逐票明细：按入选日切换标签页；每个交易日 T+1/T+2... 各占一列并排（列头标注实际日期），末列给累计
from collections import OrderedDict
rec_by_date = OrderedDict()
for r in records:
    rec_by_date.setdefault(r['date'], []).append(r)

def _cell_cls(v):
    return 'up' if v > 0 else ('down' if v < 0 else 'na')

def _name_zt(r):
    # 回测窗口内曾涨停：名称后加红色「涨停」徽标
    return r['name'] + ('<span class="zt-badge">涨停</span>' if r.get('ever_zt') else '')

def _tn_cell(pd_, idx, use_cum):
    # T+1 用次日单日涨跌；T+3/T+5 用第 N 日累计；窗口未满标“未满”，不拿部分累计顶替
    if len(pd_) > idx:
        p = pd_[idx]
        v = p['cum'] if use_cum else p['chg']
        if p.get('zt'):
            return '<td class="zt-hit" title="%s 涨停（盘中触板，含炸板）%s%+.2f%%">%+.2f%%</td>' % (
                p['date'][5:], '累计' if use_cum else '单日', v, v)
        lab = '累计' if use_cum else '单日'
        return '<td class="%s" title="%s %s%+.2f%%">%+.2f%%</td>' % (
            _cell_cls(v), p['date'][5:], lab, v, v)
    return '<td class="na" title="持有期尚未到该时点">未满</td>'

_rec_btns, _rec_panes = [], []
for di, (d, rs) in enumerate(rec_by_date.items()):
    rs_sorted = sorted(rs, key=lambda x: (-x['chg_since'], -x['chg_today']))
    # 同一入选日内按 symbol 去重：同票跨任务命中合并，per_day 自该入选日起算完全一致
    dag = {}
    for r in rs_sorted:
        dag.setdefault(r['symbol'], []).append(r)
    dedup = []
    for sym, grp_r in dag.items():
        rep = grp_r[0]
        tasks = sorted(TK[x['task']] for x in grp_r)
        forms = ' '.join('%s%s' % (TK[x['task']], form_of(x)) for x in grp_r)
        dedup.append((rep, tasks, forms))
    ncol = max((len(x.get('per_day', [])) for x in rs_sorted), default=0)
    ref = next((x for x in rs_sorted if x.get('per_day')), None)
    th_days = ''.join(
        '<th>T+%d<br><span class="tdate">%s</span></th>' % (
            i + 1, (ref['per_day'][i]['date'][5:] if (ref and i < len(ref['per_day'])) else ''))
        for i in range(ncol))
    trows = []
    for r, tasks, forms in dedup:
        pd_ = r.get('per_day', [])
        cells = []
        for i in range(ncol):
            if i < len(pd_):
                p = pd_[i]
                if p.get('zt'):
                    cells.append('<td class="zt-hit" title="%s 涨停（盘中触板，含炸板）累计%+.2f%%">%+.2f%%</td>' % (
                        p['date'][5:], p['cum'], p['chg']))
                else:
                    cells.append('<td class="%s" title="%s 累计%+.2f%%">%+.2f%%</td>' % (
                        _cell_cls(p['chg']), p['date'][5:], p['cum'], p['chg']))
            else:
                cells.append('<td class="na">—</td>')
        task_label = ''.join(tasks)
        tcell = '<span class="%s" title="命中%d个任务：%s">%s</span>' % (
            'zt-badge' if len(tasks) > 1 else '', len(tasks), '、'.join(tasks), task_label)
        trows.append(
            '<tr><td>%s</td><td class="tl">%s</td><td>%s</td>%s<td>%s</td><td>%s</td>%s%s%s%s'
            '<td class="%s">%+.2f%%</td></tr>' % (
                tcell, _name_zt(r), r['symbol'].upper(),
                inst_hold.html_td(r['symbol'][-6:]),
                forms, r['trade_in'],
                _tn_cell(pd_, 0, False), _tn_cell(pd_, 2, True), _tn_cell(pd_, 4, True),
                ''.join(cells), _cell_cls(r['chg_since']), r['chg_since']))
    _rec_panes.append(
        '<div class="tab-pane" id="rtab-%d" style="display:%s"><div class="tblfull">'
        '<table><tr><th>命中任务</th><th>名称</th><th>代码</th><th>机构票</th><th>形态</th><th>入选价</th>'
        '<th>T+1</th><th>T+3累计</th><th>T+5累计</th>%s<th>累计</th></tr>%s</table></div></div>' % (
            di, 'block' if di == 0 else 'none', th_days, ''.join(trows)))
    _rec_btns.append(
        '<button class="rtab-btn" data-target="rtab-%d">%s<span class="rtab-n">%d只</span></button>'
        % (di, d[5:], len(dedup)))
rec_html = '<div class="rtab-wrap"><div class="rtab-btns">%s</div>%s</div>' % (
    ''.join(_rec_btns), ''.join(_rec_panes))

def tr_curp(dd):
    hp = cur_prog(dd, 'T1')
    if not hp:
        return ''
    cells = ''
    for tk in ('T1', 'T2', 'T3'):
        p = cur_prog(dd, tk)
        if not p:
            cells += '<td class="na">—</td><td class="na">—</td>'
        else:
            cells += '<td class="%s">%.1f%%</td><td class="%s">%+.2f%%</td>' % (
                'up' if p['win'] >= 50 else 'down', p['win'],
                'up' if p['avg'] > 0 else 'down', p['avg'])
    return '<tr><td>%s</td><td>T+%d</td>%s</tr>' % (dd, hp['held'], cells)

CURP = ''.join(tr_curp(dd) for dd in dates if (cur_prog(dd, 'T1') or {}).get('held', 0) < 3)

lu_bk = [r for r in (LU_SORTED.get('板块统计') or LU.get('板块统计', []))[1:] if r and r[0]][:12]
lu_lb = [r for r in (LU_SORTED.get('连板梯队') or LU.get('连板梯队', []))[1:] if r and r[0]]
lu_dt = [r for r in (LU_SORTED.get('涨停明细') or LU.get('涨停明细', []))[1:] if r and r[0]]
LU_BK = ''.join('<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class="tl">%s</td></tr>' % (
    r[0], r[1], r[2], r[3], r[4], r[5], r[6] if len(r) > 6 else '') for r in lu_bk)
LU_LB = ''.join('<tr><td>%s</td><td>%s</td><td class="tl">%s</td></tr>' % (
    r[0], r[1], r[2]) for r in lu_lb)
LU_ROW = ''.join(('<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class="up">%s</td><td>%s</td>'
                  '<td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>'
                  '<td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>') % (
    r[0], r[1], r[2], r[5], r[6], r[7], r[8], r[9], r[10], r[11], r[12], r[13],
    r[14], r[16], r[17], r[18], r[19]) for r in lu_dt)


# 首板回踩（任务④）表格行
fzt_hits = fzt.get('hits', [])
if fzt_hits:
    FZT_BODY = ('<div class="tblfull"><table><tr><th>名称</th><th>代码</th><th>收盘</th><th>当日涨跌%</th>'
                '<th>涨停量比</th><th>今量/涨停量</th><th>MA20</th><th>成交额亿</th><th>流通市值亿</th></tr>')
    for r in fzt_hits:
        FZT_BODY += ('<tr><td>%s</td><td>%s</td><td>%s</td><td class="%s">%+.2f%%</td><td>%s</td>'
                     '<td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>') % (
            r['name'], r['symbol'].upper(), r['trade'],
            'up' if r['chg'] > 0 else 'down', r['chg'],
            r['zt_vol_ratio'], r['vol_shrink'], r['ma20'],
            r['amount_yi'], r['ltsz_yi'])
    FZT_BODY += '</table></div>'
else:
    FZT_BODY = '<div class="meta">今日无命中（首板次日回踩为小概率形态，量比/量能与高低点条件交集为空）。</div>'

# 超跌回踩表格行
osd_items = osd.get('items', [])
osd_near = osd.get('near', [])
if osd_items:
    OSD_BODY = ('<div class="tblfull"><table><tr><th>名称</th><th>代码</th><th>当日跌幅%</th>'
                '<th>绿柱天数</th><th>距MA20%</th><th>收盘</th><th>红绿段CV</th></tr>')
    for r in osd_items:
        OSD_BODY += ('<tr><td>%s</td><td>%s</td><td class="down">%+.2f%%</td><td>%s</td>'
                     '<td>%s</td><td>%s</td><td>%s</td></tr>') % (
            r['name'], r['symbol'].upper(), r['chg'], r['green_days'],
            r['dev'], r['close'], r.get('seg', {}).get('cv', '—'))
    OSD_BODY += '</table></div>'
else:
    OSD_BODY = '<div class="meta">主档今日无命中（大盘上涨、跌幅≥5%且量能规律的票不足）。</div>'
if osd_near:
    OSD_BODY += ('<div class="meta">临界观察 %d 只（骨架达标、红绿柱跨度不达标），仅展示、不计入主档与3日胜率。</div>'
                 % len(osd_near))


def tr_w3(dd):
    cells = ''
    for tk in ('T1', 'T2', 'T3'):
        v = w3.get((dd, tk))
        if v is None:
            cells += '<td class="na">—</td><td class="na">—</td><td class="na">—</td>'
        else:
            c = 'up' if v['win'] >= 50 else 'down'
            cells += '<td class="%s"><b>%.1f%%</b></td><td class="%s">%+.2f%%</td><td class="na">%d</td>' % (
                c, v['win'], 'up' if v['avg'] > 0 else 'down', v['avg'], v['n'])
    return '<tr><td>%s</td><td>%s</td>%s</tr>' % (dd, tn_label(dd, 'T1'), cells)

w3_html = ''.join(tr_w3(dd) for dd in dates)

def tr_bt(dd):
    cells = ''
    for tk in ('T1', 'T2', 'T3'):
        v = by_task[tk].get(dd, {})
        if not v:
            cells += '<td class="na">—</td><td class="na">—</td><td class="na">—</td><td class="na">—</td>'
            continue
        cells += ('<td class="%s">%.1f%%</td><td class="%s">%+.2f%%</td>'
                  '<td class="%s">%.1f%%</td><td class="%s">%+.2f%%</td>') % (
            'up' if v['win_today'] >= 50 else 'down', v['win_today'],
            'up' if v['avg_today'] > 0 else 'down', v['avg_today'],
            'up' if v['win_since'] >= 50 else 'down', v['win_since'],
            'up' if v['avg_since'] > 0 else 'down', v['avg_since'])
    return '<tr><td>%s</td><td>%s</td><td class="na">%d/%d/%d</td>%s</tr>' % (
        dd, tn_label(dd, 'T1'),
        by_task['T1'].get(dd, {}).get('n', 0), by_task['T2'].get(dd, {}).get('n', 0),
        by_task['T3'].get(dd, {}).get('n', 0), cells)

bt_html = ''.join(tr_bt(dd) for dd in dates)

def tr_stat(tk):
    v = stat[tk]
    return ('<tr><td>%s</td><td>%d</td><td class="%s">%.1f%%</td><td class="%s">%.1f%%</td>'
            '<td class="%s">%+.2f%%</td><td class="%s">%+.2f%%</td><td>%+.2f%%</td></tr>') % (
        {'T1': '①MACD绿柱跨度小+上升趋势', 'T2': '②长绿柱贴零轴转红', 'T3': '③峰谷回落段一致+趋势向上'}[tk],
        v['n'], 'up' if v['win_today'] >= 50 else 'down', v['win_today'],
        'up' if v['win_since'] >= 50 else 'down', v['win_since'],
        'up' if v['avg_today'] > 0 else 'down', v['avg_today'],
        'up' if v['avg_since'] > 0 else 'down', v['avg_since'], v['med_since'])

stat_html = ''.join(tr_stat(tk) for tk in ('T1', 'T2', 'T3'))

def tr_grp(row, k, v):
    return ('<tr><td>%s</td><td>%s</td><td>%d</td><td class="%s">%.1f%%</td><td class="%s">%.1f%%</td>'
            '<td class="%s">%+.2f%%</td><td class="%s">%+.2f%%</td></tr>') % (
        row, k, v['n'], 'up' if v['win_today'] >= 50 else 'down', v['win_today'],
        'up' if v['win_since'] >= 50 else 'down', v['win_since'],
        'up' if v['avg_today'] > 0 else 'down', v['avg_today'],
        'up' if v['avg_since'] > 0 else 'down', v['avg_since'])

g1_html = ''.join(tr_grp('①', k, v) for k, v in g1.items())
g2_html = ''.join(tr_grp('②', k, v) for k, v in g2.items())

# —— 分任务胜率卡片（整体 T+1/T+3 + 明细分组，组内/全局最高加 ★ 标记） ——
def _pct(w, bold, best):
    if w is None:
        return '<td class="na">—</td>'
    cls = 'up' if w >= 50 else 'down'
    b1, b2 = ('<b>', '</b>') if bold else ('', '')
    star = '<span class="best">★</span>' if best else ''
    return '<td class="%s">%s%.1f%%%s%s</td>' % (cls, b1, w, star, b2)

def _avg(a):
    if a is None:
        return '<td class="na">—</td>'
    cls = 'up' if a > 0 else ('down' if a < 0 else '')
    return '<td class="%s">%+.2f%%</td>' % (cls, a)

WIN_HTML = ''
WIN_HTML_T45 = ''
for tk in RT_ALL:
    tw = TASK_WIN[tk]
    d = DETAIL_WIN[tk]
    # 组内最高仅在 n>=5 的分组中评选，避免小样本（如 n=1/3）误导
    cand1 = {k: v['w1'] for k, v in d.items() if v['w1'] is not None and v['n1'] >= 5}
    cand3 = {k: v['w3'] for k, v in d.items() if v['w3'] is not None and v['n3'] >= 5}
    cand5 = {k: v['w5'] for k, v in d.items() if v['w5'] is not None and v['n5'] >= 5}
    best1 = max(cand1, key=cand1.get) if cand1 else None
    best3 = max(cand3, key=cand3.get) if cand3 else None
    best5 = max(cand5, key=cand5.get) if cand5 else None
    if tk == BEST_T1 and tk == BEST_T3:
        head_mark = '<span class="best">★三任务整体表现最优</span>'
    elif tk == BEST_T1:
        head_mark = '<span class="best">★T+1 全局最高</span>'
    elif tk == BEST_T3:
        head_mark = '<span class="best">★T+3 全局最高</span>'
    else:
        head_mark = ''
    s = ['<div class="winblk"><h3>%s %s</h3>' % (TASK_NAME[tk], head_mark)]
    s.append('<table><tr><th>范围</th><th>样本</th><th>T+1胜率</th><th>T+1均值</th>'
             '<th>T+3胜率</th><th>T+3均值</th><th>T+5胜率</th><th>T+5均值</th><th>涨停率</th></tr>')
    s.append('<tr class="totrow"><td>整体</td><td>%d</td>%s%s%s%s%s%s%s</tr>' % (
        tw['n'], _pct(tw['w1'], True, tk == BEST_T1), _avg(tw['a1']),
        _pct(tw['w3'], True, tk == BEST_T3), _avg(tw['a3']),
        _pct(tw['w5'], True, False), _avg(tw['a5']),
        _pct(tw['zt_rate'], True, False)))
    for k in sorted(d.keys()):
        v = d[k]
        s.append('<tr><td>%s</td><td>%d</td>%s%s%s%s%s%s%s</tr>' % (
            k, v['n'], _pct(v['w1'], False, k == best1), _avg(v['a1']),
            _pct(v['w3'], False, k == best3), _avg(v['a3']),
            _pct(v['w5'], False, k == best5), _avg(v['a5']),
            ('<td class="%s" title="涨停率（含炸板），样本n=%d">%.1f%%</td>' % (
                'up' if (v['zt_rate'] is not None and v['zt_rate'] >= 50) else 'down',
                v['zt_n'], v['zt_rate'])) if v['zt_rate'] is not None else '<td class="na">—</td>'))
    s.append('</table></div>')
    if tk in ('T4', 'T5'):
        WIN_HTML_T45 += ''.join(s)
    else:
        WIN_HTML += ''.join(s)

# 顶部「回测胜率概览」：主三任务（④⑤单独卡片，见下）
_ov = ['<div class="card"><h2>回测胜率概览 · 主三任务（11-03起累计，T+1=入选次日单日 / T+3=入选第3日累计 / T+5=入选第5日累计，★＝三任务最高）</h2>']
_ov.append('<div class="tblfull"><table>')
_ov.append('<tr><th>任务</th><th>样本</th><th>T+1胜率</th><th>T+1均值</th><th>T+3胜率</th><th>T+3均值</th><th>T+5胜率</th><th>T+5均值</th><th>今日涨率</th><th>自入选涨率</th></tr>')
for tk in ('T1', 'T2', 'T3'):
    tw = TASK_WIN[tk]
    stt = stat[tk]
    _ov.append('<tr><td class="tl">%s</td><td>%d</td>%s%s%s%s%s%s%s%s</tr>' % (
        TASK_NAME[tk], tw['n'],
        _pct(tw['w1'], True, tk == BEST_T1), _avg(tw['a1']),
        _pct(tw['w3'], True, tk == BEST_T3), _avg(tw['a3']),
        _pct(tw['w5'], True, False), _avg(tw['a5']),
        '<td class="%s">%.1f%%</td>' % ('up' if stt['win_today'] >= 50 else 'down', stt['win_today']),
        '<td class="%s">%.1f%%</td>' % ('up' if stt['win_since'] >= 50 else 'down', stt['win_since'])))
_ov.append('</table></div>')
_b_tk = BEST_T3 or _best('w3', 'n3', 1) or 'T3'
_bw = TASK_WIN.get(_b_tk, {'w1': None, 'w3': None, 'w5': None})
_w1txt = ('%.1f%%' % _bw['w1']) if _bw.get('w1') is not None else '—'
_w3txt = ('%.1f%%' % _bw['w3']) if _bw.get('w3') is not None else '—'
_w5txt = ('%.1f%%' % _bw['w5']) if _bw.get('w5') is not None else '—'
_ov.append('<div class="concl"><b>★ 表现最好的选票规则：%s</b>（T+1 %s / T+3 %s / T+5 %s）。今日涨率/自入选涨率＝历史名单截至今日的上涨占比；更细分组（绿柱天数、CV档、绿柱末期/刚转红）见文末「六、分任务胜率明细」。</div>' % (
    TASK_NAME[_b_tk], _w1txt, _w3txt, _w5txt))
_ov.append('</div>')

OVIEW_HTML = ''.join(_ov)

# 图数据
tlbl = ['①绿柱1-7天', '②长绿柱转红', '③峰谷回落']
t_n = [n1, n2, n3]
t_up = [sum(1 for t in T if t['task'] == k and t['chg'] > 0) for k in ('①', '②', '③')]
w3_lbl, w3_1, w3_2, w3_3 = [], [], [], []
for dd in dates:
    if w3.get((dd, 'T1')) is None:
        continue
    w3_lbl.append('%s %s' % (dd[5:], tn_label(dd, 'T1')))
    for tk, arr in (('T1', w3_1), ('T2', w3_2), ('T3', w3_3)):
        arr.append(w3[(dd, tk)]['win'] if w3.get((dd, tk)) else 0)
# 按批次累计涨幅（各任务）
cum_lbl = ['%s(%s)' % (dd[5:], tn_label(dd, 'T1')) for dd in dates]
cum_1 = [by_task['T1'].get(dd, {}).get('avg_since', 0) for dd in dates]
cum_2 = [by_task['T2'].get(dd, {}).get('avg_since', 0) for dd in dates]
cum_3 = [by_task['T3'].get(dd, {}).get('avg_since', 0) for dd in dates]

sharp = SENS.get('0.5', {}).get('count', 0), SENS.get('0.6', {}).get('count', 0), SENS.get('0.7', {}).get('count', 0), SENS.get('0.8', {}).get('count', 0), SENS.get('0.9', {}).get('count', 0)

HTML = r'''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>每日选股+回测总表 __DATE__</title>
<!-- ECharts 由页尾脚本动态加载（含失败/超时降级），避免同步阻塞与 defer 时序问题 -->
<style>
body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f5f6fa;margin:0;padding:20px;color:#222}
.wrap{max-width:1240px;margin:0 auto}
h1{font-size:22px;margin:8px 0 4px} .sub{color:#666;font-size:13px;margin-bottom:14px;line-height:1.6}
.card{background:#fff;border-radius:8px;padding:18px 22px;margin:14px 0;box-shadow:0 1px 4px rgba(0,0,0,.08)}
.card h2{font-size:16px;margin:0 0 10px;color:#0d47a1}
.card h3{font-size:14px;margin:16px 0 6px;color:#1565c0}
.chart{width:100%;height:300px}
table{border-collapse:collapse;width:100%;font-size:12px;margin-top:8px}
th{background:#0d47a1;color:#fff;padding:6px 8px;position:sticky;top:0;font-weight:600}
td{padding:5px 8px;border-bottom:1px solid #eee;text-align:center}
td.tl{text-align:left;font-weight:400;color:#555}
td:first-child,td:nth-child(2){text-align:left;font-weight:600}
tr:nth-child(even){background:#f3f7fd}
.up{color:#c00000;font-weight:600} .down{color:#007a29;font-weight:600} .na{color:#aaa}
.envw{display:block;font-size:10px;line-height:1.3;color:#8393a6;font-weight:400;margin-top:2px}
.dw{color:#1b4f8a;font-weight:600;background:#f2f7fd;white-space:nowrap;font-size:12px}
.warn{background:#fff3e0;border-left:4px solid #e65100;padding:12px 16px;border-radius:4px;margin:10px 0}
.concl{background:#e3f2fd;border-left:4px solid #1565c0;padding:12px 16px;border-radius:4px;margin:10px 0}
.meta{font-size:12px;color:#888;margin-top:8px;line-height:1.6}
.kpi{display:flex;gap:12px;flex-wrap:wrap;margin-top:6px}
.kbox{flex:1;min-width:96px;background:#f3f7fd;border:1px solid #d6e4f5;border-radius:6px;padding:10px 14px}
.kbox .v{font-size:21px;font-weight:700;color:#0d47a1}
.kbox .l{font-size:12px;color:#666}
.tblwrap{overflow-x:auto;border:1px solid #d6e4f5;border-radius:6px;max-height:680px;overflow-y:auto}
.tblfull{overflow-x:auto;border:1px solid #d6e4f5;border-radius:6px}
.band{display:inline-block;font-size:10px;font-weight:600;color:#fff;background:#e65100;border-radius:3px;padding:1px 4px;margin-left:4px;vertical-align:middle}
.g{display:inline-block;border-radius:3px;padding:1px 6px;font-size:11px;font-weight:700;white-space:nowrap}
.g-buy{color:#b71c1c;background:#fdecea;border:1px solid #f5c6c2}
.g-normal{color:#1565c0;background:#e8f1fd;border:1px solid #c3d9f7}
.g-watch{color:#e65100;background:#fff3e0;border:1px solid #ffd9a8}
.zt-badge{display:inline-block;font-size:10px;font-weight:700;color:#fff;background:#c00000;border-radius:3px;padding:1px 5px;margin-left:5px;vertical-align:middle}
.inst-badge{display:inline-block;font-size:10px;font-weight:700;color:#fff;background:#1565c0;border-radius:3px;padding:1px 5px;vertical-align:middle;cursor:default}
td.zt-hit{background:#c00000;color:#fff;font-weight:700}
.dtiny{font-size:11px;line-height:1.5}
.g-cut{color:#888;background:#f0f0f0;border:1px solid #dddddd}
tr.gate-cut{opacity:.55}
.dtags{display:flex;flex-wrap:wrap;gap:4px;min-width:120px}
.dtag{display:inline-block;font-size:11px;line-height:1.5;color:#334155;background:#eef2f7;border:1px solid #e2e8f0;border-radius:4px;padding:0 6px;white-space:nowrap}
.dtag.d-strong{color:#b71c1c;background:#fdecea;border-color:#f5c6c2}
.dtag.d-steady{color:#0d47a1;background:#e8f1fd;border-color:#c3d9f7}
.dtag.d-state{color:#1b5e20;background:#e9f7ec;border-color:#c2e6ca}
.best{display:inline-block;font-size:10px;font-weight:700;color:#b71c1c;background:#ffebee;border:1px solid #e57373;border-radius:3px;padding:0 4px;margin-left:5px;white-space:nowrap}
.winblk{margin:12 0;border:1px solid #e3e8ef;border-radius:6px;padding:10 14;background:#fafbfd}
.winblk h3{margin:0 0 8;font-size:14px;color:#0d47a1}
.winblk table tr.totrow{background:#eef4fb;font-weight:700}
.rtab-btns{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:14px}
.rtab-btn{background:#f3f7fd;border:1px solid #d6e4f5;color:#0d47a1;border-radius:6px;padding:6px 12px;font-size:13px;font-weight:600;cursor:pointer}
.rtab-btn.active{background:#0d47a1;color:#fff;border-color:#0d47a1}
.rtab-n{margin-left:5px;font-size:11px;font-weight:400}
.rtab-btn.active .rtab-n{color:#cfe0f7}
.tdate{font-size:10px;font-weight:400;color:#888}
@media print{
  body{background:#fff;padding:0}
  .card{box-shadow:none;break-inside:avoid-page}
  .tblwrap{max-height:none !important;overflow:visible !important}
  .tblfull,.tblwrap{border:none}
  th{position:static}
}
</style></head><body><div class="wrap">
<h1>每日总表 · 当日选票 + 回测复盘（__DATE__）</h1>
<div class="sub">一份表看两件事：<b>今日三任务选出的票</b> + <b>历史名单到今天为止的回测表现</b>。全市场约3051只（统一剔除ST/退市/科创688/创业300-301-302/北交所bj）逐只拉K线本地计算 · 数据截止__DATE__收盘 · 今日合计__TOT__只（去重__UNIQ__只）</div>

<div class="card"><h2>大盘环境（__DATE__）</h2>
__MKT_BAR__
__EMO_BAR__</div>

<div class="card"><h2>一、今日选票概览（三任务合计 __TOT__ 只，去重 __UNIQ__ 只）</h2>
<div class="kpi">
<div class="kbox"><div class="v">__N1__</div><div class="l">①绿柱1-7天</div></div>
<div class="kbox"><div class="v">__N2__</div><div class="l">②长绿柱转红</div></div>
<div class="kbox"><div class="v">__N3__</div><div class="l">③峰谷回落</div></div>
<div class="kbox"><div class="v">__TOT__</div><div class="l">合计(去重__UNIQ__)</div></div>
<div class="kbox"><div class="v">__UPS__/__DNS__/__FLAT__</div><div class="l">涨/跌/平</div></div>
<div class="kbox"><div class="v">__AVGCHG__%</div><div class="l">平均当日涨跌</div></div>
<div class="kbox"><div class="v">__BANDN__</div><div class="l">10-20元(涨__BANDUP__)</div></div>
</div>
<div class="concl"><b>今日 __TOT__ 只候选（去重 __UNIQ__ 只），__UPS__ 涨 / __DNS__ 跌 / __FLAT__ 平，平均 __AVGCHG__%。</b>任务③为历史回测质量最优形态（两次回测均第一），各任务命中数见上方 KPI。表中<span class="band">10-20</span>标记＝收盘落在10-20元区间的票（共__BANDN__只，当日__BANDUP__只上涨），仅为交付视图，不改变任何筛选与排序。</div>
<div class="meta">__GATE_NOTE__</div>
<div id="c1" class="chart"></div>
<h3>今日全部选票（同一只票被多个任务命中只显示一行，第一列标注命中任务与数量；<b>按门禁排列：可买 → 正常 → 观察 → 剔除，组内成交额降序</b>；<span class="inst-badge">机构</span>＝机构票（机构持股占流通股≥30%即机构重仓，悬停看持股比例/家数/报告期，非机构票显示实际持股比例）；<span class="band">10-20</span>＝收盘价 10-20 元仅标记；末尾各列＝该票各命中形态分组的历史 T+1 / T+3 / T+5 胜率、历史涨停与涨停率，多任务时分项列出，悬停看样本数）</h3>
<div class="tblfull"><table>
<tr><th>命中任务</th><th>门禁</th><th>名称</th><th>代码</th><th>机构票</th><th>最新价</th><th>当日涨跌</th><th>🎯着重买卖点 & 参考仓位</th><th>形态</th><th>形态细节</th><th>成交额亿</th><th>换手%</th><th>总市值亿</th><th>历史T+1胜率</th><th>历史T+3胜率</th><th>历史T+5胜率</th><th>历史涨停</th><th>涨停率</th></tr>
__TODAY_DEDUP__</table></div>
<div class="meta">任务①口径：绿柱1-7天+收盘&gt;MA20且MA20向上，稳步档＝贴MA20≤5%+近20日涨幅≤15%+无单日涨幅&gt;8%。任务②：绿柱末期（绿柱1-10天、当天|hist|≤0.05、近20日绿柱均值≤0.04）/ 刚转红（红柱≤5天、当天|hist|≤0.04、转红前绿柱1-10天）+收盘&gt;MA20+近20日±10%。任务③：近80日峰→谷回落段CV≤0.70（敏感性0.50/0.60/0.70/0.80/0.90＝__SENS__）+收盘&gt;MA20/MA60且均线向上、谷底抬高+距峰≥3%。任务④超跌：MACD绿柱3-10天、段CV≤0.70、MA20向上、收盘跌破MA20（偏离-12%~0）、当日跌幅≥5%。任务⑤首板：首板量比0.95-5倍＋今日量/涨停量≤1.5（温和放量回踩）、跌幅≤8%、今低&gt;涨停低、今高&lt;涨停高。</div>
</div>

<div class="card"><h2>近期环境胜率（最近6个入选日 __ENV_RANGE__ · 任务整体口径）</h2>
<div class="meta">只取最近6个入选日（__ENV_DATES_TXT__）的回测样本，按任务整体统计、不细分形态，用来反映当前退潮/冰点环境下各任务的真实表现，与票上「全样本形态分组胜率」互补。胜率＝持有期累计为正的占比，均值＝同期平均累计涨跌，n＝该持有期实际样本量，样本不足显示「—」。</div>
<div class="tblfull"><table>
<tr><th>任务</th><th>T+1胜率</th><th>T+1均值</th><th>T+3胜率</th><th>T+3均值</th><th>T+5胜率</th><th>T+5均值</th></tr>
__ENV_ROWS__</table></div>
</div>

<div class="card"><h2>超跌回踩 & 首板回踩 · 今日选票（单独列出，与主三任务分开）</h2>
<div class="meta">这两类为独立观察形态，不与任务①②③混排；末尾各列同样给出该形态历史 T+1 / T+3 / T+5 胜率、历史涨停与涨停率（炸板算），其完整分任务胜率见文末独立卡片；胜率格内第二行小字是<b>当前大盘状态（多/空）下同一形态的胜率</b>，用来看这张票是否处于「环境错配」。今日无命中的任务表内为空。</div>
<div class="tblfull"><table>
<tr><th>任务</th><th>门禁</th><th>名称</th><th>代码</th><th>机构票</th><th>最新价</th><th>当日涨跌</th><th>🎯着重买卖点 & 参考仓位</th><th>形态</th><th>形态细节</th><th>成交额亿</th><th>换手%</th><th>总市值亿</th><th>历史T+1胜率</th><th>历史T+3胜率</th><th>历史T+5胜率</th><th>历史涨停</th><th>涨停率</th></tr>
__B4____B5__</table></div>
<div class="meta">④超跌回踩：MACD绿柱3-10天、段CV≤0.70、MA20向上、收盘跌破MA20（偏离-12%~0）、当日跌幅≥5%。⑤首板回踩：首板量比0.95-5倍＋今日量/涨停量≤1.5（温和放量回踩）、跌幅≤8%、今低&gt;涨停低、今高&lt;涨停高。</div>
<div class="meta">__EMO_WEAK_NOTE__</div>
</div>

<div class="card"><h2>今日涨停 ∩ 形态命中（__ZT_N__ 只 / 当日涨停 __ZT_ALL__ 只）</h2>
<div class="meta">把当日涨停池<b>逐只</b>与任务①-⑤的形态条件比对，只列出<b>同时满足形态</b>的涨停股；涨停类型、首封时间、炸板次数取东财涨停池，形态细节与历史胜率与上方选票表同口径。__ZT_NOTE__ 筛选脚本本身不排除涨停股，此处未放宽任何条件。</div>
<div class="tblfull"><table>
<tr><th>任务</th><th>门禁</th><th>名称</th><th>代码</th><th>机构票</th><th>涨停类型</th><th>首封</th><th>炸板</th><th>收盘</th><th>当日涨幅</th><th>成交额亿</th><th>形态</th><th>形态细节</th><th>历史T+1胜率</th><th>历史T+3胜率</th><th>历史T+5胜率</th><th>历史涨停</th><th>涨停率</th></tr>
__ZT_ROWS__</table></div>
</div>

__OVIEW__<div class="card"><h2>二、逐票回测明细（原始 __RECN__ 条信号 · 已按入选日去重：同一天同票被多任务命中只显示一行并标注命中任务；同一只票在不同日期入选属独立信号、各自保留 · 点上方日期切换，每个交易日 T+1/T+2… 各占一列并排）</h2>
<div class="meta">点「11-03 / 11-04 …」按钮切换不同入选日；该日入选的票中，T+1、T+2 等每个交易日单独成一列（列头标注实际日期，单元格为当日单日涨跌，鼠标悬停可看累计），最右列为自入选累计涨跌。停牌或尚未到的交易日以「—」占位；每个入选日内按自入选累计降序。</div>
__REC__
</div>

<div class="card"><h2>五、当日涨停统计（__LU_DATE__）</h2>
<div class="kpi">
<div class="kbox"><div class="v">__LU_N__</div><div class="l">涨停家数</div></div>
<div class="kbox"><div class="v">__LU_LB__</div><div class="l">连板股数</div></div>
<div class="kbox"><div class="v">__LU_MAX__</div><div class="l">最高连板</div></div>
<div class="kbox"><div class="v">__LU_BK__</div><div class="l">涉及板块</div></div>
<div class="kbox"><div class="v">__LU_SEAL__</div><div class="l">早盘秒板</div></div>
<div class="kbox"><div class="v">__LU_AMT__</div><div class="l">合计成交额(亿)</div></div>
</div>
<h3>连板梯队</h3>
<div class="tblfull"><table>
<tr><th style="white-space:nowrap">梯队</th><th style="white-space:nowrap">家数</th><th>个股</th></tr>
__LU_LBROW__</table></div>
<h3>板块涨停统计（Top12）</h3>
<div class="tblfull"><table>
<tr><th>行业板块</th><th>涨停家数</th><th>最高连板</th><th>平均涨幅%</th><th>合计成交额亿</th><th>封单合计亿</th><th>板块龙头</th></tr>
__LU_BKROW__</table></div>
<h3>涨停明细（__LU_DN__ 只，含近20日/60日/1年涨停次数）</h3>
<div class="tblwrap"><table>
<tr><th>板块</th><th>名称</th><th>代码</th><th>收盘</th><th>涨幅%</th><th>连板</th><th>涨停统计</th><th>涨停<br>5日</th><th>10日</th><th>20日</th><th>60日</th><th>1年</th><th>首封</th><th>封单亿</th><th>成交额亿</th><th>换手%</th><th>炸板</th></tr>
__LU_ROW__</table></div>
<div class="meta">板块＝东财二级行业分类；连板＝连续涨停天数；「涨停统计」为近N天M板（含非连续涨停，东财口径），「5日/10日/20日/60日/1年」为该股本地的涨停天数（按板块涨停幅度逐日判定，含0.4个百分点容差），两者口径不同不可互换。</div>
</div>

<div class="card"><h2>六、分任务胜率明细 · 主三任务（T+1 / T+3 / T+5，★＝最高胜率）</h2>
<div class="meta">T+1＝入选后第 1 个交易日单日涨跌为正；T+3＝入选后第 3 个交易日累计涨跌为正（主验证指标）；T+5＝入选后第 5 个交易日累计涨跌为正；涨停率＝入选后盘中曾触及涨停价的比例，<b>炸板也算涨停</b>（不要求收盘封住，悬停看样本数）。各任务先给整体，再按任务明细（①绿柱天数/稳步、②绿柱末期/刚转红、③CV 档）拆分。组内 ★ 仅在样本 n≥5 的分组中评选，避免小样本误导；全局 ★ 为三任务整体对比的最高值。</div>
__WIN_HTML__
</div>

<div class="card"><h2>超跌回踩 & 首板回踩 · 胜率明细（单独统计，与主三任务分开）</h2>
<div class="meta">④⑤两类独立观察，胜率口径与主三任务完全一致（T+1 单日 / T+3 累计 / T+5 累计，涨停率含炸板）。当前样本较少，「—」为尚未满窗，不代表失败；待样本积累后再看稳定性，组内 ★ 同样仅在 n≥5 时评选。</div>
__WIN_HTML_T45__
</div>

<div class="card"><h2>七、⑥深跌首板·洗盘破位反包（新模型，独立统计）</h2>
__REV6__
</div>

<div class="card"><h2>八、⑦平台蓄势·放量回踩（新模型，观察池+涨停确认）</h2>
__PLAT7__
</div>

<div class="card"><h2>九、③峰谷回落 · 敏感性放宽档观察池（CV 0.70~0.90，非正式选票）</h2>
__SENSWATCH__
</div>

<div class="card"><h2>十、⑧地量→放量确认（新模型，昨日地量+今日放量，短线信号）</h2>
__DORMANT__
</div>

<div class="card"><h2>十一、⑨首板洗盘·首次触发（新模型，首板后洗盘5-10天，短线企稳信号）</h2>
__CONS9__
</div>

<div class="card"><h2>十二、⑩绿柱贴零轴（新任务：绿柱|hist|≤0.05 + 近20日横盘±10% + 收盘站上MA20）</h2>
<div class="meta">只看当前仍为绿柱、但柱高已贴近零轴的票（不卡近20日绿柱均值，比任务②绿柱末期更宽，能补②因历史绿柱偏粗而漏掉的标的）。末尾给出该任务历史 T+1 / T+3 / T+5 胜率；空头环境下门禁与①②同规则，按成交额降序。</div>
__NEARZERO__
</div>

<div class="sub" style="margin-top:16px">本表为技术形态筛选与事后走势统计，仅作形态研究呈现，不构成任何个股买卖建议。数据来源：新浪行情日K（__DATE__收盘），MACD/MA/峰谷/CV/胜率全部本地计算。</div>
</div>
<script>
(function(){
var el=document.getElementById('c1');
if(!el)return;
var OPT={backgroundColor:'transparent',title:{text:'今日三任务命中数 vs 当日上涨只数',left:'center',textStyle:{fontSize:15,fontWeight:600}},tooltip:{trigger:'axis',triggerOn:'click',renderMode:'richText',confine:true},
legend:{top:38,itemWidth:14,itemHeight:8,textStyle:{fontSize:11}},grid:{left:48,right:24,top:76,bottom:32,containLabel:true},
xAxis:{type:'category',data:__TLBL__,axisLabel:{fontSize:11}},yAxis:{type:'value',name:'只数',axisLabel:{fontSize:11}},
series:[{name:'命中数',type:'bar',data:__TN__,itemStyle:{color:'#42A5F5'},label:{show:true,position:'top',fontSize:11}},
{name:'当日上涨',type:'bar',data:__TUP__,itemStyle:{color:'#C00000'},label:{show:true,position:'top',fontSize:11}}]};
function draw(){if(window.echarts){var c=echarts.init(el);c.setOption(OPT);}}
if(window.echarts){draw();return;}
// 动态加载 ECharts（不依赖 defer），onload 后绘制，onerror/超时降级、数据见表格
var s=document.createElement('script');
s.src='https://cdn.staticfile.org/echarts/5.4.3/echarts.min.js';
s.onload=draw;
s.onerror=function(){el.innerHTML='<div style="padding:16px;color:#888;font-size:13px">图表库加载失败（请检查网络），完整数据见下方表格</div>';};
document.getElementsByTagName('head')[0].appendChild(s);
setTimeout(function(){if(!window.echarts){el.innerHTML='<div style="padding:16px;color:#888;font-size:13px">图表库加载超时，完整数据见下方表格</div>';}},10000);
})();
</script>
<script>
(function(){
var btns=document.querySelectorAll('.rtab-btn');
var panes=document.querySelectorAll('.tab-pane');
for(var i=0;i<btns.length;i++){
  btns[i].addEventListener('click',function(){
    var target=this.getAttribute('data-target');
    for(var j=0;j<btns.length;j++){btns[j].classList.remove('active');}
    this.classList.add('active');
    for(var k=0;k<panes.length;k++){
      panes[k].style.display=(panes[k].id===target)?'block':'none';
    }
  });
}
if(btns.length){btns[0].classList.add('active');}
})();
</script>
</body></html>'''

def _sh_chg():
    """上证当日涨跌%：优先读 oversold json，其次拉 sh000001 最近2日K线现算"""
    for f in ('oversold_%s.json' % MMDD,):
        if os.path.exists(f):
            try:
                d = json.load(open(f))
                if d.get('market', {}).get('chg') is not None:
                    return float(d['market']['chg'])
            except Exception:
                pass
    try:
        import urllib.request
        u = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
             'CN_MarketData.getKLineData?symbol=sh000001&scale=240&ma=no&datalen=2')
        raw = urllib.request.urlopen(u, timeout=8).read().decode('utf-8', 'ignore')
        arr = json.loads(raw)
        if len(arr) >= 2:
            a, b = float(arr[-2]['close']), float(arr[-1]['close'])
            return round((b / a - 1) * 100, 2)
    except Exception:
        return None

shchg = _sh_chg()
_shchg_str = ('%+.2f%%' % shchg) if shchg is not None else '—'
_sess_lbl = '上午半日收盘' if NOON else '收盘'
if m['state'] == '空头':
    mkt_bar = ('<div class="warn"><b>⚠️ 大盘空头：上证%s%s %s &lt; 20日均线 %s</b>'
               '（%s%s）。今日候选仅作形态参考，建议观望/轻仓，排序降级为成交额降序。</div>') % (
        DATE, _sess_lbl, '%.2f' % m['sh_close'], '%.2f' % m['ma20'],
        '上午' if NOON else '当日', _shchg_str)
else:
    mkt_bar = ('<div class="concl"><b>✅ 大盘多头：上证%s%s %s ≥ 20日均线 %s</b>'
               '（%s%s），站上20日线，正常执行选股、按形态优先级排序。</div>') % (
        DATE, _sess_lbl, '%.2f' % m['sh_close'], '%.2f' % m['ma20'],
        '上午' if NOON else '当日', _shchg_str)

# 情绪档位提示条
if EMO_LEVEL == '冰点':
    emo_bar_cls, emo_txt = 'warn', ('⚠️ <b>情绪冰点：</b>梯队多项指标走弱（%s）。⑤首板回踩、⑥反包等右侧接力信号今日仅作观察、不进可买；'
                                    '名单按成交额降级，高位连板跟风与炸板回落票不参与，等涨停家数回升、晋级率回到25%%以上、炸板率降到30%%以下再恢复。') % '、'.join(EMO_FLAGS)
elif EMO_LEVEL == '退潮':
    emo_bar_cls, emo_txt = 'warn', ('⚠️ <b>情绪退潮：</b>已触发 %s（%s）。⑤首板回踩、⑥反包信号降级为观察；主三任务只留成交额靠前、贴近MA20的强势子集，高位跟风与炸板回落票剔除。') % (
        '、'.join(EMO_FLAGS), EMO_DETAIL)
elif EMO_LEVEL == '高潮':
    emo_bar_cls, emo_txt = 'concl', ('🔥 <b>情绪高潮：</b>%s。梯队与晋级共振，但高潮次日易分歧分化，接力票注意节奏，不追一字与高位连板。') % EMO_DETAIL
else:
    emo_bar_cls, emo_txt = 'meta', ('<b>情绪回暖/中性：</b>%s，梯队指标未触发退潮条件，按形态优先级选股。') % EMO_DETAIL
emo_bar = ('<div class="%s">%s</div>' % (emo_bar_cls, emo_txt))
REP = {
    '__MKT_BAR__': mkt_bar,
    '__EMO_BAR__': emo_bar,
    '__EMO_WEAK_NOTE__': ('⚠️ 当前情绪%s，⑤首板回踩为右侧接力形态，今日命中仅作观察、不进可买，待情绪回暖（晋级率≥25%%、炸板率≤30%%）再恢复。' % EMO_LEVEL) if EMO_WEAK else '情绪未触发退潮条件，⑤按正常观察形态呈现。',
    '__DATE__': DATE, '__SH__': '%.2f' % m['sh_close'], '__MA20__': '%.2f' % m['ma20'],
    '__SHCHG__': ('%+.2f%%' % shchg) if shchg is not None else '—',
    '__N1__': str(n1), '__N2__': str(n2), '__N3__': str(n3), '__TOT__': str(tot), '__UNIQ__': str(uniq),
    '__UPS__': str(ups), '__DNS__': str(dns), '__FLAT__': str(flat), '__AVGCHG__': '%.2f' % avg_chg,
    '__BANDN__': str(len(band_t)), '__BANDUP__': str(band_up),
    '__GATE_NOTE__': (
        '门禁已激活（大盘%s、情绪%s）：<b>可买 %d 只 · 观察 %d 只 · 剔除 %d 只</b>。'
        '可买＝①②中当日收阳且成交额≥该任务中位数的强势子集；③④⑤在冰点剔除、退潮降级观察。'
        '全部选票保留、状态可追溯，未删除原始结果，也不构成买卖建议。'
        % (m['state'], EMO_LEVEL, GATE_COUNTS['可买'], GATE_COUNTS['观察'], GATE_COUNTS['剔除'])
    ) if GATE_ACTIVE else (
        '门禁未激活（大盘多头、情绪未触发退潮），全部 %d 只候选按正常形态优先级呈现。' % tot),
    '__B1__': block['①'], '__B2__': block['②'], '__B3__': block['③'],
    '__B4__': block['④'], '__B5__': block['⑤'],
    '__TODAY_DEDUP__': TODAY_DEDUP_ROWS,
    '__ENV_RANGE__': ENV_RANGE, '__ENV_DATES_TXT__': ENV_DATES_TXT, '__ENV_ROWS__': ENV_ROWS,
    '__STAT__': stat_html, '__W3__': w3_html, '__BT__': bt_html,
    '__G1__': g1_html, '__G2__': g2_html, '__REC__': rec_html, '__RECN__': str(len(records)),
    '__H1__': str(nheld('2026-11-03', 'T1')), '__H2__': str(nheld('2026-11-04', 'T1')),
    '__H3__': str(nheld('2026-11-05', 'T1')), '__H4__': str(nheld('2026-11-06', 'T1')),
    '__SENS__': '/'.join(str(s) for s in sharp),
    '__TLBL__': json.dumps(tlbl, ensure_ascii=False), '__TN__': json.dumps(t_n), '__TUP__': json.dumps(t_up),
    '__W3LBL__': json.dumps(w3_lbl, ensure_ascii=False),
    '__W3_FULL__': '、'.join(w3_lbl) if w3_lbl else '暂无',
    '__W31__': json.dumps(w3_1), '__W32__': json.dumps(w3_2), '__W33__': json.dumps(w3_3),
    '__CUMLBL__': json.dumps(cum_lbl, ensure_ascii=False),
    '__CUM1__': json.dumps(cum_1), '__CUM2__': json.dumps(cum_2), '__CUM3__': json.dumps(cum_3),
    '__CURP__': CURP,
    '__LU_DATE__': str(LU_OV.get('交易日', DATE)),
    '__LU_N__': str(LU_OV.get('涨停家数', '—')),
    '__LU_LB__': str(LU_OV.get('连板股(≥2板)', '—')),
    '__LU_MAX__': str(LU_OV.get('最高连板', '—')),
    '__LU_BK__': str(LU_OV.get('涉及行业板块', '—')),
    '__LU_SEAL__': str(LU_OV.get('早盘一字/秒板', '—')),
    '__LU_AMT__': str(LU_OV.get('涨停合计成交额(亿)', '—')),
    '__LU_BKROW__': LU_BK, '__LU_LBROW__': LU_LB, '__LU_ROW__': LU_ROW,
    '__LU_DN__': str(len(lu_dt)),
    '__FZT_N__': str(len(fzt_hits)), '__FZT_TOT__': str(fzt.get('first_zt_total', 0)),
    '__FZT_BODY__': FZT_BODY,
    '__OSD_N__': str(osd.get('n', len(osd_items))),
    '__OSD_NEAR__': str(osd.get('n_near', len(osd_near))),
    '__OSD_BODY__': OSD_BODY,
    '__WIN_HTML__': WIN_HTML,
    '__WIN_HTML_T45__': WIN_HTML_T45,
    '__REV6__': rev6_card.build(MMDD, DATE, EMO_LEVEL, EMO_FLAGS),
    '__PLAT7__': plat7_card.build(MMDD, DATE, EMO_LEVEL, EMO_FLAGS),
    '__SENSWATCH__': sens_watch_card.build(MMDD, DATE, EMO_LEVEL, EMO_FLAGS),
    '__DORMANT__': dormant_card.build(MMDD, DATE),
    '__CONS9__': cons9_card.build(MMDD, DATE),
    '__NEARZERO__': (
        '<div class="tblfull"><table>'
        '<tr><th>命中任务</th><th>门禁</th><th>名称</th><th>代码</th><th>机构票</th><th>最新价</th>'
        '<th>当日涨跌</th><th>🎯着重买卖点 & 参考仓位</th><th>形态</th><th>形态细节</th><th>成交额亿</th><th>换手%</th><th>总市值亿</th>'
        '<th>历史T+1胜率</th><th>历史T+3胜率</th><th>历史T+5胜率</th><th>历史涨停</th><th>涨停率</th></tr>'
        + (block['⑩'] if block['⑩']
           else '<tr><td colspan="18" class="na">今日无绿柱贴零轴标的</td></tr>')
        + '</table></div>'),
    '__OVIEW__': OVIEW_HTML,
    '__ZT_N__': str(len(ZT_HIT)), '__ZT_ALL__': str(len(LU_HITS)),
    '__ZT_ROWS__': ZT_ROWS, '__ZT_NOTE__': ZT_NOTE,
    '__ZT_SAMPLE__': '{:,}'.format(sum((ZT_DIV.get(k) or {}).get('n', 0) for k in
                                      ('首板(1板)', '2板', '3板', '4板及以上'))) if ZT_DIV else '0',
}
for k, v in REP.items():
    HTML = HTML.replace(k, v)
PREFIX = '午盘总表' if NOON else '每日汇总'
out_html = '%s_%s.html' % (PREFIX, MMDD)
if NOON:
    HTML = HTML.replace('每日选股+回测总表', '午盘选股总表')
    HTML = HTML.replace('每日总表 · 当日选票 + 回测复盘', '午盘总表 · 上午收盘选票 + 上一交易日复盘')
    HTML = HTML.replace('数据截止%s收盘' % DATE, '数据截止 %s 11:30（上午收盘）' % DATE)
    _banner = ('<div class="card" style="background:#fff8e6;border:1px solid #f2dfae">'
              '<h2 style="border-left-color:#d99b00">午盘版说明</h2>'
              '<div class="meta">本表为<b>午盘版</b>：全部选股/涨停统计用的是 09:30-11:30 的<b>上午半日数据</b>，'
              '形态判定与量比、振幅等指标都只反映半天，<b>与收盘版不可直接比较</b>。'
              '复盘部分沿用<b>上一交易日收盘口径</b>，不含今日盘中。收盘后仍以收盘总表为准。</div></div>')
    HTML = HTML.replace('<div class="card"><h2>大盘环境', _banner + '<div class="card"><h2>大盘环境', 1)
open(out_html, 'w', encoding='utf-8').write(HTML)
print('HTML:', out_html, len(HTML), '字节')

# ---------- XLSX ----------
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

wb = Workbook()
hf = PatternFill('solid', fgColor='0D47A1')
hf3 = PatternFill('solid', fgColor='1565C0')
hd = Font(bold=True, color='FFFFFF')

def style_head(ws, hdrs, fill=None):
    for c, hh in enumerate(hdrs, 1):
        cell = ws.cell(1, c, hh)
        cell.fill = fill or hf
        cell.font = hd
        cell.alignment = Alignment(horizontal='center', vertical='center')

def widths(ws, arr):
    for c, w0 in enumerate(arr, 1):
        ws.column_dimensions[get_column_letter(c)].width = w0

# 1 概览
ws0 = wb.active
ws0.title = '概览'
style_head(ws0, ['字段', '值', '分区 / 说明'])
_mat_dates = [d for d in dates if any(w3.get((d, t)) for t in ('T1', 'T2', 'T3'))]
_d_ref1 = _mat_dates[-2] if len(_mat_dates) >= 2 else (_mat_dates[-1] if _mat_dates else '—')
_d_ref2 = _mat_dates[-1] if len(_mat_dates) >= 2 else '—'
w3_sum = {}
for d in (_d_ref1, _d_ref2):
    if d == '—':
        w3_sum[d] = '—'
    else:
        w3_sum[d] = '/'.join(('%.1f%%' % w3[(d, t)]['win']) if w3.get((d, t)) else '—' for t in ('T1', 'T2', 'T3'))
lu_d = str(LU_OV.get('交易日') or DATE)
_note = '空头+情绪%s，候选仅形态参考、排序降级为成交额' % EMO_LEVEL if (m['state'] == '空头' or EMO_WEAK) else '多头/情绪中性，按形态优先级排序'
_tname = {'T1': '①绿柱1-7天', 'T2': '②长绿柱转红', 'T3': '③峰谷回落', 'T4': '④超跌回踩', 'T5': '⑤首板回踩',
          'T6': '⑥深跌反包', 'T7': '⑦平台回踩', 'T8': '⑧地量放量', 'T9': '⑨首板洗盘', 'T10': '⑩绿柱贴零轴'}
win_rows = [('—— 分任务当前口径胜率（全样本 · T+1=入选次日单日涨跌 / T+3=入选第3日累计涨跌）——', '', '★＝该口径任务最高；主验证指标为T+3')]
for _tk in RT_ALL:
    _tw = TASK_WIN[_tk]
    win_rows.append((
        '%s T+1胜率 %s' % (_tname[_tk], '★' if _tk == BEST_T1 else ''),
        ('%.1f%%' % _tw['w1']) if _tw['w1'] is not None else '—',
        '样本%d · 均值%+.2f%%' % (_tw['n1'], _tw['a1'] if _tw['a1'] is not None else 0)))
    win_rows.append((
        '%s T+3胜率 %s' % (_tname[_tk], '★' if _tk == BEST_T3 else ''),
        ('%.1f%%' % _tw['w3']) if _tw['w3'] is not None else '—',
        '样本%d · 均值%+.2f%%' % (_tw['n3'], _tw['a3'] if _tw['a3'] is not None else 0)))
_xb_tk = BEST_T3 or _best('w3', 'n3', 1) or 'T3'
_xb_w = TASK_WIN.get(_xb_tk, {})
win_rows.append(('★ 表现最好的选票规则', _tname[_xb_tk],
                 'T+1 %s / T+3 %s' % (('%.1f%%' % _xb_w['w1']) if _xb_w.get('w1') is not None else '—',
                                      ('%.1f%%' % _xb_w['w3']) if _xb_w.get('w3') is not None else '—')))
rows0 = [('复盘日期', DATE, '数据基准，今日回测截止日'),
         ('涨停统计交易日', lu_d, '涨停池实际日期，可能与复盘日不同'),
         ('大盘状态', m['state'], '上证收盘 vs 20日线'),
         ('情绪档位', EMO_LEVEL, EMO_DETAIL + ('；触发：' + '、'.join(EMO_FLAGS) if EMO_FLAGS else '')),
         ('上证收盘', round(m['sh_close'], 2), '点'),
         ('MA20', round(m['ma20'], 2), '点'),
         ('上证当日涨跌%', shchg if shchg is not None else '—', '指数当日涨跌'),
         ('今日①命中（绿柱1-7天）', n1, '任务① 绿柱跨度小+上升趋势'),
         ('今日②命中（长绿柱转红）', n2, '任务② 绿柱末期1-12天 / 刚转红5-10天'),
         ('今日③命中（峰谷回落）', n3, '任务③ 回落段CV≤0.70+趋势向上'),
         ('今日合计（去重）', '%d（%d）' % (tot, uniq), '括号内为跨任务去重只数'),
         ('今日涨/跌/平', '%d/%d/%d' % (ups, dns, flat), '当日三任务命中票'),
         ('今日平均涨跌%', round(avg_chg, 2), '当日命中票均值'),
         ('10-20元区间只数（当日上涨）', '%d（%d）' % (len(band_t), band_up), '交付视图，不改筛选条件'),
         ('回测样本（11-03起累计）', len(records), '逐票回测记录条数'),
         ('①累计：今日涨率/自入选涨率', '%.1f%% / %.1f%%' % (stat['T1']['win_today'], stat['T1']['win_since']), '累计口径'),
         ('②累计：今日涨率/自入选涨率', '%.1f%% / %.1f%%' % (stat['T2']['win_today'], stat['T2']['win_since']), '累计口径'),
         ('③累计：今日涨率/自入选涨率', '%.1f%% / %.1f%%' % (stat['T3']['win_today'], stat['T3']['win_since']), '累计口径'),
         ('3日胜率（%s ①/②/③）' % _d_ref1[-5:], w3_sum.get(_d_ref1, '—'), '最近已满窗批次'),
         ('3日胜率（%s ①/②/③）' % _d_ref2[-5:], w3_sum.get(_d_ref2, '—'), '最新已满窗批次'),
         *win_rows,
         ('涨停家数（%s）' % lu_d, LU_OV.get('涨停家数', '—'), '涨停统计交易日'),
         ('连板股数（≥2板）', LU_OV.get('连板股(≥2板)', '—'), '涨停统计交易日'),
         ('最高连板', LU_OV.get('最高连板', '—'), '涨停统计交易日'),
         ('涨停涉及板块数', LU_OV.get('涉及行业板块', '—'), '东财二级行业'),
         ('涨停合计成交额(亿)', LU_OV.get('涨停合计成交额(亿)', '—'), '涨停统计交易日'),
         ('门禁状态', ('可买%d·观察%d·剔除%d' % (GATE_COUNTS['可买'], GATE_COUNTS['观察'], GATE_COUNTS['剔除'])) if GATE_ACTIVE else '未激活', '①②强势子集，③④⑤降级'),
         ('备注', _note, ''),
         ('[排序] 回测逐票明细', '入选日升序分块 → 块内自入选累计涨幅降序', 'Sheet：明细-1103 ~ 明细-1109'),
         ('[排序] 涨停明细', '连板数降序 → 同连板按成交额降序 → 涨幅降序', 'Sheet：涨停明细'),
         ('[排序] 板块涨停统计', '涨停家数降序 → 最高连板降序 → 合计成交额降序', 'Sheet：板块涨停统计'),
         ('[排序] 连板梯队', '板数降序（最高板在最上、首板垫底）', 'Sheet：连板梯队'),
         ('[排序] 今日全部选票', '任务①②③分组，组内成交额降序', 'Sheet：今日全部选票'),
         ('[排序] 涨停概览', '按指标固定顺序（交易日→家数→梯队→成交额）', 'Sheet：涨停概览')]
for r, (k, v, note) in enumerate(rows0, 2):
    ws0.cell(r, 1, k).alignment = Alignment(horizontal='left')
    ws0.cell(r, 2, v).alignment = Alignment(horizontal='left')
    ws0.cell(r, 3, note).alignment = Alignment(horizontal='left')
widths(ws0, [30, 42, 44])

# 2 今日全部选票
ws1 = wb.create_sheet('今日全部选票')
hdrs1 = ['命中任务', '门禁', '名称', '代码', '机构票', '机构持股%', '机构家数', '最新价', '当日涨跌%', '形态', '形态细节', '10-20元', '成交额(亿)', '换手率%', '总市值(亿)', '历史T+1胜率%', '历史T+3胜率%', '历史T+5胜率%', '历史涨停', '涨停率%', '当前环境T+3胜率', '单票参考仓位', '着重买点区间', '隔日S2止盈卖点', '隔日竞价截断线', '破位防守位', '放弃追高线', '买点锚点依据', '动态5日线', '上次涨停均价']
style_head(ws1, hdrs1)

def _env_xlsx(v):
    """当前大盘状态下的 T+3 胜率（沿用该票主形态分组）"""
    try:
        m = v['members'][0]
        task = _TKMAP.get(m['task'], m['task'])
        dk = m.get('dkey') or ''
        e = RE.info(task, dk, DATE, 't3')
    except Exception:
        return '—'
    if not e['cur']:
        return '状态未定'
    lab = e.get('lab') or '今'
    if e['cur_w'] is None:
        return '%s%s 样本不足' % (lab, e['cur'])
    return '%s%s %.1f%%(n%d) / %s %s' % (
        lab, e['cur'], e['cur_w'], e['cur_n'], e['oth'],
        ('%.1f%%' % e['oth_w']) if e['oth_w'] is not None else '—')


def _xlsx_multi(v, key, pct=True, zh=False):
    parts = []
    any_zh = False
    for m in v['members']:
        grp = _grp_of_member(m)
        if zh:
            ok = bool(grp and grp['has_zt'])
            any_zh = any_zh or ok
            parts.append('%s%s' % (m['task'], '有' if ok else '无'))
        elif not grp or grp.get(key) is None:
            parts.append('%s—' % m['task'])
        else:
            val = grp[key]
            parts.append(('%s%.1f%%' % (m['task'], val)) if pct else ('%s%+.2f%%' % (m['task'], val)))
    if zh:
        return '有' if any_zh else '无'
    return parts[0][1:] if len(parts) == 1 else '\n'.join(parts)

ri = 2
for v in T_DEDUP:
    ii = inst_hold.inst_info(v['symbol'][-6:])
    if ii:
        is_i, ratio, onum, _rep = ii
        i_cell = '是' if is_i else '否'
    else:
        i_cell, ratio, onum = '', '', ''
    vals = [v['task_label'], v['gate'], v['name'], v['symbol'].upper(), i_cell, ratio, onum,
            v['trade'], v['chg'], v['form'], v['detail'], '✅' if v['band'] else '',
            v['amount'], v['turn'], v['mkt'],
            _xlsx_multi(v, 'w1'), _xlsx_multi(v, 'w3'), _xlsx_multi(v, 'w5'),
            _xlsx_multi(v, 'has_zt', zh=True), _xlsx_multi(v, 'zt_rate'),
            _env_xlsx(v), *BP.xlsx_fields(v.get('bp'))]
    for c, x in enumerate(vals, 1):
        cell = ws1.cell(ri, c)
        wrap = isinstance(x, str) and '\n' in x
        cell.value = x
        cell.alignment = Alignment(horizontal='left' if c in (10, 11) else 'center',
                                   vertical='center', wrap_text=wrap)
        if c == 2:
            cell.font = Font(color={'可买': 'B71C1C', '正常': '1565C0', '观察': 'E65100', '剔除': '888888'}[v['gate']], bold=True)
        if c == 5 and x == '是':
            cell.font = Font(color='1565C0', bold=True)
        if c == 9 and isinstance(x, (int, float)):
            cell.font = Font(color='C00000') if x > 0 else Font(color='007A29')
        if c in (16, 17, 18, 20) and isinstance(x, (int, float)):
            cell.font = Font(color='C00000') if x >= 50 else Font(color='007A29')
        if c == 19 and x == '有':
            cell.font = Font(color='C00000')
    ri += 1
widths(ws1, [7, 7, 12, 13, 8, 10, 9, 9, 11, 11, 46, 9, 11, 10, 12, 12, 12, 12, 9, 10, 22, 16, 22, 22, 18, 15, 12, 18, 11, 12])
ws1.freeze_panes = 'A2'
ws1.auto_filter.ref = 'A1:%s%d' % (get_column_letter(len(hdrs1)), max(1, ri - 1))

# 2.5 近期环境胜率（最近6个入选日，任务整体口径）
wse = wb.create_sheet('近期环境胜率')
style_head(wse, ['任务', 'T+1样本', 'T+1胜率%', 'T+1均值%', 'T+3样本', 'T+3胜率%', 'T+3均值%',
                 'T+5样本', 'T+5胜率%', 'T+5均值%'])
ri = 2
for tk in RT_ALL:
    e = ENV_WIN[tk]
    vals = [_TK_CIRCLE[tk], e['n1'], e['w1'], e['a1'], e['n3'], e['w3'], e['a3'],
            e['n5'], e['w5'], e['a5']]
    for c, v in enumerate(vals, 1):
        cell = wse.cell(ri, c, v if v is not None else '')
        cell.alignment = Alignment(horizontal='center')
        if c in (3, 6, 9) and isinstance(v, (int, float)):
            cell.font = Font(color='C00000') if v >= 50 else Font(color='007A29')
        if c in (4, 7, 10) and isinstance(v, (int, float)):
            cell.font = Font(color='C00000') if v > 0 else Font(color='007A29')
    ri += 1
widths(wse, [7, 9, 10, 10, 9, 10, 10, 9, 10, 10])
wse.freeze_panes = 'A2'

# 3 10-20元区间
ws2 = wb.create_sheet('10-20元区间')
style_head(ws2, ['任务', '名称', '代码', '收盘价', '当日涨跌%', '形态', '成交额(亿)', '换手率%', '总市值(亿)'])
ri = 2
for t in sorted(band_t, key=lambda x: -x['amount']):
    vals = [t['task'], t['name'], t['symbol'].upper(), t['trade'], t['chg'], t['form'], t['amount'], t['turn'], t['mkt']]
    for c, v in enumerate(vals, 1):
        cell = ws2.cell(ri, c, v)
        cell.alignment = Alignment(horizontal='center')
        if c == 5:
            cell.font = Font(color='C00000') if v > 0 else Font(color='007A29')
    ri += 1
widths(ws2, [7, 12, 13, 10, 11, 12, 11, 10, 12])
ws2.freeze_panes = 'A2'

# 4 回测-按任务
ws3 = wb.create_sheet('回测-按任务')
style_head(ws3, ['任务', '样本', '今日上涨率%', '自入选上涨率%', '今日均值%', '自入选均值%', '自入选中位%'])
ri = 2
for tk in RT_ALL:
    v = stat[tk]
    vals = [TK[tk], v['n'], v['win_today'], v['win_since'], v['avg_today'], v['avg_since'], v['med_since']]
    for c, x in enumerate(vals, 1):
        ws3.cell(ri, c, x).alignment = Alignment(horizontal='center')
    ri += 1
widths(ws3, [8, 9, 13, 15, 12, 13, 13])

# 5 回测-按入选日×T+N
ws4 = wb.create_sheet('回测-按入选日T+N')
hdrs4 = ['入选日', 'T+N', '样本①/②/③']
for pre in ('①绿柱1-7天', '②长绿柱转红', '③峰谷回落'):
    hdrs4 += [pre + '今日涨率%', pre + '自入选均值%']
hdrs4 += ['①3日胜率%', '①3日均值%', '②3日胜率%', '②3日均值%', '③3日胜率%', '③3日均值%']
style_head(ws4, hdrs4)
ri = 2
for dd in dates:
    row = [dd, tn_label(dd, 'T1'),
           '%d/%d/%d' % (by_task['T1'].get(dd, {}).get('n', 0), by_task['T2'].get(dd, {}).get('n', 0), by_task['T3'].get(dd, {}).get('n', 0))]
    for tk in ('T1', 'T2', 'T3'):
        v = by_task[tk].get(dd, {})
        row += [v.get('win_today', ''), v.get('avg_since', '')]
    for tk in ('T1', 'T2', 'T3'):
        v = w3.get((dd, tk))
        row += [v['win'] if v else '未满窗', v['avg'] if v else '未满窗']
    for c, x in enumerate(row, 1):
        ws4.cell(ri, c, x).alignment = Alignment(horizontal='center')
    ri += 1
# 末尾补三列：当前进度累计胜率（未满窗批次也能看到已有结果）
ws4.cell(1, len(hdrs4) + 1, '①当前累计胜率%').fill = hf
ws4.cell(1, len(hdrs4) + 1).font = hd
ws4.cell(1, len(hdrs4) + 1).alignment = Alignment(horizontal='center')
ws4.cell(1, len(hdrs4) + 2, '②当前累计胜率%').fill = hf
ws4.cell(1, len(hdrs4) + 2).font = hd
ws4.cell(1, len(hdrs4) + 2).alignment = Alignment(horizontal='center')
ws4.cell(1, len(hdrs4) + 3, '③当前累计胜率%').fill = hf
ws4.cell(1, len(hdrs4) + 3).font = hd
ws4.cell(1, len(hdrs4) + 3).alignment = Alignment(horizontal='center')
ws4.cell(1, len(hdrs4) + 4, '口径说明').fill = hf
ws4.cell(1, len(hdrs4) + 4).font = hd
ws4.cell(1, len(hdrs4) + 4).alignment = Alignment(horizontal='center')
for r, dd in enumerate(dates, 2):
    for k, tk in enumerate(('T1', 'T2', 'T3')):
        p = cur_prog(dd, tk)
        ws4.cell(r, len(hdrs4) + 1 + k, p['win'] if p else '—').alignment = Alignment(horizontal='center')
    hp = cur_prog(dd, 'T1')
    note = ('3日窗口已满' if (hp and hp['held'] >= 3) else
            ('未满窗，当前已走到 T+%d' % hp['held'] if hp else '当日入选，尚无后续交易日'))
    ws4.cell(r, len(hdrs4) + 4, note).alignment = Alignment(horizontal='left')
widths(ws4, [12, 8, 12] + [16] * 6 + [12] * 6 + [16, 16, 16, 30])

# 6 回测-逐票明细：按入选日拆成独立 sheet（方便逐日查看）
hdrs5 = ['命中任务', '入选日', 'T+N', '名称', '代码', '机构票', '机构持股%', '机构家数',
         '形态', '入选价', '现价', '今日涨跌%', '自入选累计%']
for k in range(1, maxk + 1):
    hdrs5 += ['T+%d日期' % k, 'T+%d单日%%' % k, 'T+%d累计%%' % k]
hdrs5 += ['已持有日数', '数据源']
for dd in dates:
    # 每个入选日 sheet 内按「自入选累计涨幅」由高到低排序（同值再按当日涨跌）
    dt = sorted([r for r in records if r['date'] == dd],
                key=lambda x: (-x['chg_since'], -x['chg_today']))
    if not dt:
        continue
    ws5 = wb.create_sheet('明细-%s' % dd[5:].replace('-', ''))
    style_head(ws5, hdrs5)
    ri = 2
    ztfill = PatternFill('solid', fgColor='C00000')
    # 同入选日内按 symbol 去重，合并命中任务（per_day 自该入选日起算一致）
    dag5 = {}
    for r in dt:
        dag5.setdefault(r['symbol'], []).append(r)
    ddt = []
    for sym, grp_r in dag5.items():
        rep = grp_r[0]
        tlabel = ''.join(sorted(TK[x['task']] for x in grp_r))
        forms = ' '.join('%s%s' % (TK[x['task']], form_of(x)) for x in grp_r)
        ddt.append((rep, tlabel, forms))
    for r, tlabel, forms in ddt:
        pd_ = r.get('per_day', [])
        nm = r['name'] + ('（涨停）' if r.get('ever_zt') else '')
        i3 = inst_hold.xlsx_fields(r['symbol'][-6:])
        row = [tlabel, r['date'], tn_label(r['date'], r['task']), nm,
               r['symbol'].upper(), i3[0], i3[1], i3[2],
               forms, r['trade_in'], r['trade_today'],
               r['chg_today'], r['chg_since']]
        for k in range(maxk):
            if k < len(pd_):
                row += [pd_[k]['date'], pd_[k]['chg'], pd_[k]['cum']]
            else:
                row += ['', '', '']
        row += [len(pd_), r.get('src', '')]
        for c, x in enumerate(row, 1):
            cell = ws5.cell(ri, c, x)
            cell.alignment = Alignment(horizontal='left' if c in (4, 9) else 'center')
            if c in (12, 13) and isinstance(x, (int, float)):
                cell.font = Font(color='C00000') if x > 0 else Font(color='007A29')
            if c == 4 and r.get('ever_zt'):
                cell.font = Font(color='C00000', bold=True)
            if c == 1 and len(tlabel) > 1:
                cell.font = Font(color='C00000', bold=True)
            # 单日%列：基础13列后，每组[日期,单日%,累计%]，单日%列号=15+3*k
            if c >= 15 and (c - 15) % 3 == 0:
                k = (c - 15) // 3
                if k < len(pd_) and pd_[k].get('zt'):
                    cell.fill = ztfill
                    cell.font = Font(color='FFFFFF', bold=True)
        ri += 1
    widths(ws5, [6, 11, 8, 11, 12, 8, 10, 9, 12, 9, 9, 11, 12] + [11, 10, 11] * maxk + [10, 9])
    ws5.freeze_panes = 'C2'
    ws5.auto_filter.ref = 'A1:%s%d' % (get_column_letter(len(hdrs5)), ri - 1)

# 7 分组统计
ws6 = wb.create_sheet('分组统计')
style_head(ws6, ['任务', '分组', '样本', '今日涨率%', '自入选涨率%', '今日均值%', '自入选均值%', '自入选中位%'])
ri = 2
for k, v in g1.items():
    vals = ['①', k, v['n'], v['win_today'], v['win_since'], v['avg_today'], v['avg_since'], v['med_since']]
    for c, x in enumerate(vals, 1):
        ws6.cell(ri, c, x).alignment = Alignment(horizontal='center')
    ri += 1
for k, v in g2.items():
    vals = ['②', k, v['n'], v['win_today'], v['win_since'], v['avg_today'], v['avg_since'], v['med_since']]
    for c, x in enumerate(vals, 1):
        ws6.cell(ri, c, x).alignment = Alignment(horizontal='center')
    ri += 1
widths(ws6, [7, 14, 8, 12, 14, 12, 13, 13])

# 8 当日涨停统计（并入同一份总表）
for sn, ttl in (('概览', '涨停概览'), ('板块统计', '板块涨停统计'),
                ('涨停明细', '涨停明细'), ('连板梯队', '连板梯队')):
    rows = LU_SORTED.get(sn) or LU.get(sn)
    if not rows:
        continue
    wsl = wb.create_sheet(ttl)
    for r, row in enumerate(rows, 1):
        for c, v in enumerate(row, 1):
            cell = wsl.cell(r, c, v)
            if r == 1:
                cell.fill = hf
                cell.font = hd
                cell.alignment = Alignment(horizontal='center')
            elif isinstance(v, (int, float)) and c >= 4:
                cell.alignment = Alignment(horizontal='center')
    ncol = max(len(x) for x in rows)
    widths(wsl, [18 if sn == '涨停明细' else 14] + [10] * (ncol - 1))
    if sn == '涨停明细':
        wsl.freeze_panes = 'C2'

# 9 首板回踩（任务④）
wsf = wb.create_sheet('首板回踩')
_tw5 = TASK_WIN['T5']
style_head(wsf, ['名称', '代码', '收盘', '当日涨跌%', '涨停量比', '今量/涨停量',
                 'MA20', '成交额亿', '流通市值亿',
                 '历史T+1胜率%', '历史T+3胜率%', '历史T+5胜率%', '涨停率%'])
ri = 2
for r in fzt_hits:
    vals = [r['name'], r['symbol'].upper(), r['trade'], r['chg'], r['zt_vol_ratio'],
            r['vol_shrink'], r['ma20'], r['amount_yi'], r['ltsz_yi'],
            _tw5['w1'], _tw5['w3'], _tw5['w5'], _tw5['zt_rate']]
    for c, v in enumerate(vals, 1):
        wsf.cell(ri, c, v).alignment = Alignment(horizontal='center')
    ri += 1
widths(wsf, [12, 12, 10, 11, 11, 12, 10, 11, 12, 13, 13, 13, 10])
wsf.freeze_panes = 'A2'

# 10 超跌回踩（主档+临界）
wso = wb.create_sheet('超跌回踩')
_tw4 = TASK_WIN['T4']
style_head(wso, ['名称', '代码', '当日跌幅%', '绿柱天数', '距MA20%',
                 '收盘', '红绿段CV', '类型',
                 '历史T+1胜率%', '历史T+3胜率%', '历史T+5胜率%', '涨停率%'])
ri = 2
for r in osd_items:
    vals = [r['name'], r['symbol'].upper(), r['chg'], r['green_days'], r['dev'],
            r['close'], r.get('seg', {}).get('cv', '—'), '主档',
            _tw4['w1'], _tw4['w3'], _tw4['w5'], _tw4['zt_rate']]
    for c, v in enumerate(vals, 1):
        wso.cell(ri, c, v).alignment = Alignment(horizontal='center')
    ri += 1
for r in osd_near:
    vals = [r['name'], r['symbol'].upper(), r['chg'], r['green_days'], r['dev'],
            r['close'], r.get('seg', {}).get('cv', '—'), '临界',
            _tw4['w1'], _tw4['w3'], _tw4['w5'], _tw4['zt_rate']]
    for c, v in enumerate(vals, 1):
        wso.cell(ri, c, v).alignment = Alignment(horizontal='center')
    ri += 1
widths(wso, [12, 12, 11, 11, 11, 10, 11, 8, 13, 13, 13, 10])
wso.freeze_panes = 'A2'

# 11 涨停 ∩ 形态命中（当日涨停股中同时满足①-⑤形态的票）
wsz = wb.create_sheet('涨停命中')
style_head(wsz, ['任务', '名称', '代码', '涨停类型', '首封', '炸板', '收盘', '当日涨幅%',
                 '成交额亿', '形态', '形态细节',
                 '历史T+1胜率%', '历史T+3胜率%', '历史T+5胜率%', '历史涨停', '涨停率%'])
ri = 2
for t in ZT_HIT:
    kind, fbt, ztxt, _lbc, _zbc = _lu_attr(t)
    grp = DETAIL_WIN.get(_TKMAP[t['task']], {}).get(t['dkey']) or {}
    vals = [t['task'], t['name'], t['symbol'].upper(), kind, fbt, ztxt, t['trade'], t['chg'],
            t['amount'], t['form'], t['detail'],
            grp.get('w1'), grp.get('w3'), grp.get('w5'),
            ('有' if grp.get('has_zt') else '无'), grp.get('zt_rate')]
    for c, v in enumerate(vals, 1):
        cell = wsz.cell(ri, c, v)
        cell.alignment = Alignment(horizontal='left' if c in (2, 10, 11) else 'center')
        if c in (8,) and isinstance(v, (int, float)):
            cell.font = Font(color='C00000') if v > 0 else Font(color='007A29')
    ri += 1
if ri == 2:
    wsz.cell(2, 1, '今日涨停股中没有同时命中任务①-⑤形态的票').alignment = Alignment(horizontal='left')
widths(wsz, [6, 12, 12, 11, 10, 10, 10, 11, 10, 12, 26, 13, 13, 13, 10, 10])
wsz.freeze_panes = 'C2'

wzd = wb.create_sheet('涨停档位胜率')
style_head(wzd, ['连板档位', '样本数', 'T+1胜率%', 'T+1均值%', 'T+3胜率%', 'T+3均值%',
                 'T+5胜率%', 'T+5均值%', '次日再涨停率%', '3日内涨停率%', '说明'])
_r = 2
for _k in ('首板(1板)', '2板', '3板', '4板及以上'):
    _s = ZT_DIV.get(_k) or {}
    if not _s:
        continue
    _vals = [_k, _s.get('n'), round(_s.get('t1') or 0, 1), round(_s.get('t1m') or 0, 2),
             round(_s.get('t3') or 0, 1), round(_s.get('t3m') or 0, 2),
             round(_s.get('t5') or 0, 1), round(_s.get('t5m') or 0, 2),
             round(_s.get('z1') or 0, 1), round(_s.get('z3') or 0, 1),
             '该连板档基准（近一年 2025-11-04~2026-11-12）']
    for _c, _v in enumerate(_vals, 1):
        wzd.cell(_r, _c, _v).alignment = Alignment(horizontal='center' if _c > 1 else 'left')
    _r += 1
widths(wzd, [14, 12, 11, 11, 11, 14, 11, 11, 11, 12, 9])
wzd.freeze_panes = 'A2'

rev6_card.write_sheet(wb, MMDD, style_head, widths, Alignment)
plat7_card.write_sheet(wb, MMDD, style_head, widths, Alignment)
sens_watch_card.write_sheet(wb, MMDD, style_head, widths, Alignment)
dormant_card.write_sheet(wb, MMDD, style_head, widths, Alignment)
cons9_card.write_sheet(wb, MMDD, style_head, widths, Alignment)

# 任务⑩ 绿柱贴零轴（独立 sheet）
wsn = wb.create_sheet('绿柱贴零轴')
_tw10 = TASK_WIN['T10']
style_head(wsn, ['名称', '代码', '收盘', '当日涨跌%', '绿柱天数', '柱值hist',
                 '近20日涨跌%', 'MA20', '成交额亿', '总市值亿',
                 '历史T+1胜率%', '历史T+3胜率%', '历史T+5胜率%', '涨停率%'])
ri = 2
for r in nz.get('hits', []):
    vals = [r['name'], r['symbol'].upper(), r['trade'], r['chg'], r['days'], r['hist'],
            r['chg20'], r['ma20'], r['amount_yi'], r['mktcap_yi'],
            _tw10['w1'], _tw10['w3'], _tw10['w5'], _tw10['zt_rate']]
    for c, v in enumerate(vals, 1):
        wsn.cell(ri, c, v).alignment = Alignment(horizontal='center')
    ri += 1
if ri == 2:
    wsn.cell(2, 1, '今日无绿柱贴零轴标的').alignment = Alignment(horizontal='left')
widths(wsn, [12, 12, 10, 11, 10, 10, 11, 10, 10, 11, 13, 13, 13, 10])
wsn.freeze_panes = 'A2'

out_x = '%s_%s.xlsx' % (PREFIX, MMDD)
wb.save(out_x)
print('XLSX:', out_x, [ws.title for ws in wb.worksheets])
print('校验: 今日 %d(去重%d) 涨%d跌%d平%d 区间%d 记录%d 3日胜率批次%d 持有日 11-03=%d 11-04=%d 11-05=%d 11-06=%d' % (
    tot, uniq, ups, dns, flat, len(band_t), len(records), len(w3_lbl),
    nheld('2026-11-03', 'T1'), nheld('2026-11-04', 'T1'), nheld('2026-11-05', 'T1'), nheld('2026-11-06', 'T1')))


# --- ECharts 改用国内 staticfile CDN（defer 异步加载 + 超时降级），不再内联，避免 1MB 单文件导致苹果端打不开 ---
# （如需完全离线，可手动运行 python3 inline_echarts.py 每日汇总_%s.html）


# --- 派生「纯表格版」HTML（体积小、任何预览器可秒开） ---
try:
    import subprocess as _sp_tb, sys as _sys_tb, os as _os_tb
    _sp_tb.run([_sys_tb.executable,
                _os_tb.path.join(_os_tb.path.dirname(_os_tb.path.abspath(__file__)), 'make_table_only.py')],
               timeout=120, check=False)
except Exception as _e_tb:
    print('[warn] make_table_only 失败:', _e_tb)


# --- 生成「核心表格」极简版 HTML（<20KB，无脚本，苹果端可秒开） ---
try:
    import subprocess as _sp_c, sys as _sys_c, os as _os_c
    _cmd_c = [_sys_c.executable,
              _os_c.path.join(_os_c.path.dirname(_os_c.path.abspath(__file__)), 'make_core_table.py')]
    if len(_sys_c.argv) > 1:
        _cmd_c.append(_sys_c.argv[1])
    if not NOON:
        _sp_c.run(_cmd_c, timeout=120, check=False)
except Exception as _e_c:
    print('[warn] make_core_table 失败:', _e_c)

# --- 生成「全表网页版」HTML（16 个 sheet 平铺成网页，免 Excel 直接看） ---
try:
    import subprocess as _sp_sh, sys as _sys_sh, os as _os_sh
    _cmd_sh = [_sys_sh.executable,
               _os_sh.path.join(_os_sh.path.dirname(_os_sh.path.abspath(__file__)), 'make_sheets_html.py')]
    if len(_sys_sh.argv) > 1:
        _cmd_sh.append(_sys_sh.argv[1])
    if not NOON:
        _sp_sh.run(_cmd_sh, timeout=120, check=False)
except Exception as _e_sh:
    print('[warn] make_sheets_html 失败:', _e_sh)
