# -*- coding: utf-8 -*-
"""涨停分档回测(A) + 涨停接力形态(B) 漏斗与回测"""
import json, statistics, sys

D = json.load(open('zt_year_events.json'))
EV = D['events']


def stats(rows):
    n = len(rows)
    if not n:
        return dict(n=0)
    def wr(key):
        v = [r[key] for r in rows if r[key] is not None]
        return (sum(1 for x in v if x > 0) / len(v) * 100, statistics.mean(v), len(v)) if v else (None, None, 0)
    def rate(key):
        v = [r[key] for r in rows if r[key] is not None]
        return (sum(1 for x in v if x) / len(v) * 100, len(v)) if v else (None, 0)
    t1 = wr('r1'); t3 = wr('r3'); t5 = wr('r5')
    z1 = rate('zt1'); z3 = rate('zt3')
    return dict(n=n,
                t1=t1[0], t1m=t1[1], t1n=t1[2],
                t3=t3[0], t3m=t3[1], t3n=t3[2],
                t5=t5[0], t5m=t5[1], t5n=t5[2],
                z1=z1[0], z1n=z1[1], z3=z3[0], z3n=z3[1])


def bucket(r):
    if r['lbc'] <= 1: return '首板(1板)'
    if r['lbc'] == 2: return '2板'
    if r['lbc'] == 3: return '3板'
    return '4板及以上'


result = {}
print('=== A. 涨停分档回测（样本 %d 条 / %s~%s）===' % (len(EV), D['span'][0], D['span'][1]))
order = ['首板(1板)', '2板', '3板', '4板及以上']
A = {}
for b in order:
    rows = [r for r in EV if bucket(r) == b]
    s = stats(rows); A[b] = s
    print('%-10s n=%5d  T+1 %5.1f%% (n=%4d,均值%+.2f%%)  T+3 %5.1f%% (n=%4d,%+.2f%%)  T+5 %5.1f%% (n=%4d,%+.2f%%)  次日涨停 %4.1f%%  3日内 %4.1f%%' % (
        b, s['n'], s['t1'] or 0, s['t1n'], s['t1m'] or 0, s['t3'] or 0, s['t3n'], s['t3m'] or 0,
        s['t5'] or 0, s['t5n'], s['t5m'] or 0, s['z1'] or 0, s['z3'] or 0))
s = stats(EV)
A['全部'] = s
print('%-10s n=%5d  T+1 %5.1f%%  T+3 %5.1f%%  T+5 %5.1f%%  次日涨停 %4.1f%%  3日内 %4.1f%%' % (
    '全部', s['n'], s['t1'], s['t3'], s['t5'], s['z1'], s['z3']))
result['A'] = A

# 2板及以上细分 + 按距MA20分档(全样本)
print('\n--- A2. 按距MA20分档（全部涨停事件）---')
A2 = {}
for lo, hi, lab in [(-999, 0, '低于MA20'), (0, 5, '0~5%'), (5, 10, '5~10%'), (10, 15, '10~15%'),
                    (15, 25, '15~25%'), (25, 999, '25%以上')]:
    rows = [r for r in EV if r['dev'] is not None and lo < r['dev'] <= hi]
    s = stats(rows); A2[lab] = s
    print('%-10s n=%5d  T+1 %5.1f%%  T+3 %5.1f%%  T+5 %5.1f%%（T+1均值%+.2f%%）' % (lab, s['n'], s['t1'] or 0, s['t3'] or 0, s['t5'] or 0, s['t1m'] or 0))
result['A2'] = A2

print('\n=== B. 任务⑥「涨停接力型」漏斗 ===')
funnel = []
def step(lab, rows):
    s = stats(rows); funnel.append({'label': lab, **s})
    print('%-42s n=%5d  T+1 %5.1f%% (%+.2f%%)  T+3 %5.1f%%  T+5 %5.1f%%  次日涨停 %4.1f%%' % (
        lab, s['n'], s['t1'] or 0, s['t1m'] or 0, s['t3'] or 0, s['t5'] or 0, s['z1'] or 0))
    return s

step('0 全部涨停事件', EV)
r1 = [r for r in EV if r['lbc'] <= 2]; step('1 连板≤2（首板+2板）', r1)
r2 = [r for r in r1 if r['hist'] is not None and r['hist'] > 0]; step('2 +MACD红柱', r2)
r3 = [r for r in r2 if r['ma20up']]; step('3 +MA20向上', r3)
r4 = [r for r in r3 if r['above60']]; step('4 +站上MA60', r4)
for th in (10, 15, 20):
    rr = [r for r in r4 if r['dev'] is not None and r['dev'] <= th]; step('5 +距MA20≤%d%%' % th, rr)
for th in (30, 50):
    rr = [r for r in r4 if r['chg20'] is not None and r['chg20'] <= th]; step('  (对照) +20日涨幅≤%d%%' % th, rr)
for lo, hi in ((1, 3), (2, 5), (5, 999)):
    rr = [r for r in r4 if r['vr'] is not None and lo <= r['vr'] < hi]; step('  (量能) 量比 %.0f~%s 倍' % (lo, '∞' if hi == 999 else str(hi)), rr)
result['B_funnel'] = funnel

print('\n--- B2. 入选后按连板档/距MA20细分 ---')
B_MAIN = [r for r in EV if r['lbc'] <= 2 and r['hist'] and r['hist'] > 0 and r['ma20up'] and r['above60']
          and r['dev'] is not None and r['dev'] <= 15]
B2 = {}
for lab, rows in [('首板', [r for r in B_MAIN if r['lbc'] == 1]), ('2板', [r for r in B_MAIN if r['lbc'] == 2]),
                  ('距MA20≤5%', [r for r in B_MAIN if r['dev'] <= 5]), ('5~10%', [r for r in B_MAIN if 5 < r['dev'] <= 10]),
                  ('10~15%', [r for r in B_MAIN if 10 < r['dev'] <= 15]),
                  ('量比≥2', [r for r in B_MAIN if r['vr'] and r['vr'] >= 2]), ('量比<2', [r for r in B_MAIN if r['vr'] and r['vr'] < 2])]:
    s = stats(rows); B2[lab] = s
    print('%-12s n=%5d  T+1 %5.1f%% (%+.2f%%)  T+3 %5.1f%%  T+5 %5.1f%%  次日涨停 %4.1f%%' % (
        lab, s['n'], s['t1'] or 0, s['t1m'] or 0, s['t3'] or 0, s['t5'] or 0, s['z1'] or 0))
sB = stats(B_MAIN); B2['合计'] = sB
result['B_main'] = sB
result['B2'] = B2

json.dump(result, open('zt_year_backtest.json', 'w'), ensure_ascii=False, indent=1)
print('\n已写 zt_year_backtest.json')
