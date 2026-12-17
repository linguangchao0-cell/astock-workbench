import json, csv, collections, os, sys, datetime
import date_utils as DU

BASE = os.path.dirname(os.path.abspath(__file__)) + os.sep
DATE_CN = DU.resolve_mmdd(sys.argv[1]) if len(sys.argv) > 1 else DU.bj_today_str('%Y-%m-%d')
DATE = DU.mmdd_of(DATE_CN)

# ---------- 1) 选票 ----------
rows = []
SRC = [('greentrend_{}.json'.format(DATE), '①'),
       ('longgreen_{}.json'.format(DATE), '②'),
       ('wave_descent_{}.json'.format(DATE), '③')]

for f, tag in SRC:
    p = BASE + f
    if not os.path.exists(p):
        print('[core] 缺少 {}，跳过'.format(f))
        continue
    d = json.load(open(p, encoding='utf-8'))
    for h in d['hits']:
        if tag == '①':
            shape = '绿柱{}天'.format(h['days'])
            detail = '{} · {}'.format(h['trend'], '稳步' if h.get('steady') else '—')
        elif tag == '②':
            shape = h['state']
            detail = ('绿柱{}天'.format(h['green_days']) if h['state'] == '绿柱末期'
                      else '红柱{}天·转红前{}天'.format(h['red_days'], h['green_before']))
        else:
            shape = 'CV {:.2f}'.format(h['cv_down'])
            detail = '峰后{}天 · 回撤{:.1f}%'.format(h['days_after_peak'], h['retr_from_peak'])
        rows.append(dict(task=tag, name=h['name'], sym=h['symbol'].upper(), trade=h['trade'],
                         chg=h['chg'], shape=shape, detail=detail,
                         amt=h['amount_yi'], turn=h['turn'], mktcap=h['mktcap_yi']))

order = {'①': 0, '②': 1, '③': 2}
rows.sort(key=lambda r: (order[r['task']], -r['amt']))

# ---------- 2) 涨停 ----------
lu = []
p_lu = BASE + '涨停统计_{}.csv'.format(DATE)
if os.path.exists(p_lu):
    lu = list(csv.DictReader(open(p_lu, encoding='utf-8-sig')))
sec = collections.Counter(r['行业板块'] for r in lu)


def lbnum(v):
    s = str(v).replace('板', '')
    return int(s) if s.isdigit() else 1


lb = collections.Counter(lbnum(r['连板']) for r in lu)

nt = {t: sum(1 for r in rows if r['task'] == t) for t in ('①', '②', '③')}
ups = sum(1 for r in rows if r['chg'] > 0)
dns = sum(1 for r in rows if r['chg'] < 0)
flats = len(rows) - ups - dns
avg = (sum(r['chg'] for r in rows) / len(rows)) if rows else 0


def tr(r):
    cls = 'up' if r['chg'] > 0 else ('dn' if r['chg'] < 0 else '')
    return ('<tr><td>{task}</td><td class="nm">{name}</td><td>{sym}</td><td>{trade:.2f}</td>'
            '<td class="{cls}">{chg:+.2f}%</td><td>{shape}</td><td class="tl">{detail}</td>'
            '<td>{amt:.2f}</td><td>{turn:.2f}</td><td class="mv">{mktcap:.1f}</td></tr>').format(cls=cls, **r)


rows_html = ''.join(tr(r) for r in rows)
sec_html = ''.join('<tr><td class="nm">{}</td><td class="mv2">{}</td></tr>'.format(k, v) for k, v in sec.most_common(15))
lb_html = ''.join('<tr><td class="nm">{}板</td><td class="mv2">{}</td></tr>'.format(k, lb[k]) for k in sorted(lb, reverse=True))

TEMPLATE = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>核心表格 __DATE__</title>
<style>
body{font-family:-apple-system,"PingFang SC","Helvetica Neue",Arial,sans-serif;margin:0;padding:18px 22px;background:#f7f8fa;color:#1a1b1c;font-size:14px;line-height:1.6}
h1{font-size:21px;margin:0 0 4px}
.sub{color:#6b7280;font-size:12.5px;margin-bottom:16px}
h2{font-size:16px;margin:26px 0 8px;padding-left:9px;border-left:4px solid #2f6fb5}
.wrap{background:#fff;border:1px solid #e3e6eb;border-radius:8px;padding:14px 16px;margin-bottom:6px;overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13px}
th{background:#2f6fb5;color:#fff;padding:7px 9px;text-align:center;white-space:nowrap;font-weight:600}
td{padding:6px 9px;text-align:center;border-bottom:1px solid #eef0f3;white-space:nowrap}
td.nm{text-align:left;font-weight:600}
td.tl{text-align:left;color:#5b6472;font-size:12px}
tr:nth-child(even) td{background:#fafbfc}
.up{color:#d2452f;font-weight:600}
.dn{color:#1a8a4a;font-weight:600}
.mv{background:#fff3e0;font-weight:700;color:#8a4b00}
.mv2{background:#fff3e0;font-weight:700;color:#8a4b00}
.kpi{display:flex;flex-wrap:wrap;gap:10px;margin-bottom:8px}
.card{background:#fff;border:1px solid #e3e6eb;border-radius:8px;padding:10px 16px;min-width:98px}
.card b{display:block;font-size:20px;color:#1b4f8a}
.card span{font-size:11.5px;color:#6b7280}
.note{background:#fff3e0;border-left:4px solid #e8a33d;padding:10px 14px;border-radius:4px;font-size:12.5px;color:#6b4a1b;margin:12px 0 2px}
</style></head><body>
<h1>核心表格 · __DATE__ 收盘</h1>
<div class="sub">三任务选票 __NROW__ 只 ＋ 当日涨停 __NLU__ 只 · 纯表格、无需任何脚本 · 橙色列为总市值</div>

<div class="kpi">
<div class="card"><b>__N1__</b><span>① 绿柱1-7天</span></div>
<div class="card"><b>__N2__</b><span>② 长绿柱转红</span></div>
<div class="card"><b>__N3__</b><span>③ 峰谷回落</span></div>
<div class="card"><b>__NROW__</b><span>合计选票</span></div>
<div class="card"><b>__UPDN__</b><span>涨/跌/平</span></div>
<div class="card"><b>__AVG__</b><span>平均当日涨跌</span></div>
</div>

<h2>一、当日选票（按任务分组，组内成交额降序）</h2>
<div class="wrap"><table>
<tr><th>任务</th><th>名称</th><th>代码</th><th>收盘</th><th>当日涨跌</th><th>形态</th><th>形态细节</th><th>成交额亿</th><th>换手%</th><th>总市值亿</th></tr>
__ROWS__
</table></div>

<h2>二、板块涨停家数排行（Top15 / 共 __NBLK__ 个板块）</h2>
<div class="wrap"><table>
<tr><th>行业板块</th><th>涨停家数</th></tr>
__SEC__
</table></div>

<h2>三、连板梯队分布</h2>
<div class="wrap"><table>
<tr><th>连板档位</th><th>只数</th></tr>
__LB__
</table></div>

<div class="note">口径：三任务已剔除 ST/*ST/退市整理、科创 688、创业 300/301/302、北交所 bj。涨停统计含全A各板。本表为盘面客观记录，<b>不构成任何买卖建议</b>。</div>
</body></html>"""

HTML = (TEMPLATE.replace('__DATE__', DATE_CN)
        .replace('__NROW__', str(len(rows)))
        .replace('__NLU__', str(len(lu)))
        .replace('__N1__', str(nt['①'])).replace('__N2__', str(nt['②'])).replace('__N3__', str(nt['③']))
        .replace('__UPDN__', '{}/{}/{}'.format(ups, dns, flats))
        .replace('__AVG__', '{:+.2f}%'.format(avg))
        .replace('__NBLK__', str(len(sec)))
        .replace('__ROWS__', rows_html)
        .replace('__SEC__', sec_html)
        .replace('__LB__', lb_html))

out = BASE + '核心表格_{}.html'.format(DATE)
open(out, 'w', encoding='utf-8').write(HTML)
print('[core] {} {} 字节 | 选票 {} 只 | 涨停 {} 只 | 板块 {} 个'.format(
    os.path.basename(out), len(HTML), len(rows), len(lu), len(sec)))
