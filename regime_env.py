# -*- coding: utf-8 -*-
"""大盘状态（多头/空头）条件下的形态分组胜率 —— 供各选票页面共用的「当前环境胜率」。

口径：
- 状态按**入选日**上证收盘 vs MA20 判定（收盘 < MA20 = 空头，否则多头）；
- 分组键与 daily_review 完全一致（task + detail_key）；
- 胜率＝该分组在该状态下、持有到 T+N 累计为正的占比；n 为该状态下实际到期样本；
- 数据来自最新 daily_review_MMDD.json 全历史 records，运行时现算，不硬编码。
"""
import glob
import date_utils as DU
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)

_CACHE = {}


def detail_key(r):
    """与 high_win_screen / daily_review 保持一致的分组键"""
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
    cv = r.get('cv', 0)
    if cv <= 0.5:
        return 'CV≤0.5'
    if cv <= 0.6:
        return 'CV0.5-0.6'
    if cv <= 0.7:
        return 'CV0.6-0.7'
    return 'CV>0.7'


def latest_review_fn():
    _d, _mm, p = DU.latest_json('daily_review')
    if not p:
        raise RuntimeError('未找到 daily_review_*.json，需先完成每日复盘')
    return os.path.basename(p)


def _sh_days():
    if 'sh' in _CACHE:
        return _CACHE['sh']
    import platform_pullback_screen as P
    kl = P.get_kline('sh000001', 300)
    if not kl:
        raise RuntimeError('无法获取上证日K')
    days = [x['day'] for x in kl]
    closes = [float(x['close']) for x in kl]
    _CACHE['sh'] = (days, closes)
    return _CACHE['sh']


def state_of(date):
    days, closes = _sh_days()
    if date not in days:
        return None
    i = days.index(date)
    if i < 19:
        return None
    ma20 = sum(closes[i - 19:i + 1]) / 20.0
    return '空头' if closes[i] < ma20 else '多头'


def _w(rs, idx):
    xs = [r['per_day'][idx]['cum'] for r in rs if len(r.get('per_day') or []) > idx]
    if not xs:
        return None, None, 0
    return (round(100.0 * sum(1 for x in xs if x > 0) / len(xs), 1),
            round(sum(xs) / len(xs), 2), len(xs))


def build(run_date=None):
    """返回 {state, groups: {(task,dkey): {'空头': {...}, '多头': {...}}}}"""
    key = ('build', run_date)
    if key in _CACHE:
        return _CACHE[key]
    recs = json.load(open(latest_review_fn(), encoding='utf-8'))['records']
    g = {}
    for r in recs:
        s = state_of(r['date'])
        if not s:
            continue
        cell = g.setdefault((r['task'], detail_key(r)), {'空头': [], '多头': []})
        cell[s].append(r)
    out = {}
    for k, v in g.items():
        out[k] = {}
        for s in ('空头', '多头'):
            cell = {}
            for n in range(1, 8):
                w, r, nn = _w(v[s], n - 1)
                cell['w%d' % n] = w
                cell['r%d' % n] = r
                cell['n%d' % n] = nn
            out[k][s] = cell
    state, asof = None, run_date
    if run_date:
        state = state_of(run_date)
        if state is None:
            # 盘中/盘前：当日尚无收盘价，回退到最近一个有收盘的交易日，并标注口径
            days, _c = _sh_days()
            asof = days[-1]
            state = state_of(asof)
    res = {'state': state, 'asof': asof, 'groups': out}
    _CACHE[key] = res
    return res


def info(task, dkey, run_date=None, window='t3'):
    """当前环境与反向环境下的胜率，供页面单元格直接使用"""
    b = build(run_date)
    cur = b['state']
    oth = '多头' if cur == '空头' else '空头'
    lab = '今' if (b.get('asof') or run_date) == run_date else '按%s' % (b.get('asof') or '')[-5:]
    d = b['groups'].get((task, dkey))
    if not d:
        return {'cur': cur, 'oth': oth, 'lab': lab, 'cur_w': None, 'cur_n': 0,
                'oth_w': None, 'oth_n': 0}
    c = d.get(cur) or {}
    o = d.get(oth) or {}
    return {'cur': cur, 'oth': oth, 'lab': lab,
            'cur_w': c.get('w' + window[1]), 'cur_n': c.get('n' + window[1]) or 0,
            'oth_w': o.get('w' + window[1]), 'oth_n': o.get('n' + window[1]) or 0}


def txt(v):
    return ('%.1f%%' % v) if v is not None else '—'
