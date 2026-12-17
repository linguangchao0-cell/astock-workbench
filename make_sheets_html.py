import openpyxl, os, sys, html, datetime

BASE = os.path.dirname(os.path.abspath(__file__)) + os.sep
DATE = sys.argv[1] if len(sys.argv) > 1 else datetime.date.today().strftime('%m%d')
SRC = BASE + '每日汇总_{}.xlsx'.format(DATE)

wb = openpyxl.load_workbook(SRC, read_only=True, data_only=True)

secs = []
nav = []
for i, sn in enumerate(wb.sheetnames):
    ws = wb[sn]
    rows = list(ws.iter_rows(values_only=True))
    # 去掉末尾全空行
    while rows and all(v is None or str(v).strip() == '' for v in rows[-1]):
        rows.pop()
    ncol = max((len([v for v in r if v is not None]) for r in rows), default=0)
    if not rows:
        continue
    auc = 's{}'.format(i)
    nav.append((auc, sn, len(rows) - 1))
    body = []
    hdr = rows[0]
    body.append('<tr>' + ''.join('<th>{}</th>'.format(html.escape(str(h)) if h is not None else '') for h in hdr) + '</tr>')
    for r in rows[1:]:
        tds = []
        for k in range(len(hdr)):
            v = r[k] if k < len(r) else None
            if v is None:
                tds.append('<td></td>')
                continue
            if isinstance(v, (int, float)):
                if isinstance(v, float):
                    s = '{:.2f}'.format(v)
                else:
                    s = str(v)
                cls = ' class="num"'
            else:
                s = str(v)
                cls = ''
            tds.append('<td{}>{}</td>'.format(cls, html.escape(s)))
        body.append('<tr>' + ''.join(tds) + '</tr>')
    secs.append('<div id="{}" class="sec"><h2>{}<span class="cnt">（{} 行）</span></h2>'
                '<div class="wrap"><table>{}</table></div></div>'.format(auc, html.escape(sn), len(rows) - 1, ''.join(body)))

wb.close()

nav_html = ' · '.join('<a href="#{0}">{1}<sub>{2}</sub></a>'.format(a, html.escape(n), c) for a, n, c in nav)

TEMPLATE = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>每日汇总 __DATE__ 全表网页版</title>
<style>
body{font-family:-apple-system,"PingFang SC","Helvetica Neue",Arial,sans-serif;margin:0;padding:16px 20px;background:#f7f8fa;color:#1a1b1c;font-size:13px;line-height:1.5}
h1{font-size:20px;margin:0 0 6px}
.sub{color:#6b7280;font-size:12px;margin-bottom:12px}
nav{background:#fff;border:1px solid #e3e6eb;border-radius:8px;padding:11px 14px;margin-bottom:16px;font-size:12.5px;line-height:2}
nav a{color:#2f6fb5;text-decoration:none;margin-right:3px}
nav sub{color:#9aa3af;font-size:10px;margin-left:1px}
h2{font-size:15px;margin:24px 0 8px;padding-left:9px;border-left:4px solid #2f6fb5}
.cnt{color:#9aa3af;font-size:11.5px;font-weight:400;margin-left:6px}
.wrap{background:#fff;border:1px solid #e3e6eb;border-radius:8px;padding:10px 12px;overflow-x:auto}
table{border-collapse:collapse;font-size:12px;width:100%}
th{background:#2f6fb5;color:#fff;padding:6px 8px;text-align:center;white-space:nowrap;font-weight:600;position:sticky;top:0}
td{padding:5px 8px;text-align:center;border-bottom:1px solid #f0f2f5;white-space:nowrap}
tr:nth-child(even) td{background:#fafbfc}
td.num{font-variant-numeric:tabular-nums}
</style></head><body>
<h1>每日汇总 · __DATE__ · 全表网页版</h1>
<div class="sub">__NSHEET__ 个工作表全部平铺为网页，无需 Excel/Numbers，浏览器直接看。点下方目录跳到对应表。</div>
<nav>__NAV__</nav>
__SECS__
</body></html>"""

HTML = (TEMPLATE.replace('__DATE__', DATE)
        .replace('__NSHEET__', str(len(nav)))
        .replace('__NAV__', nav_html)
        .replace('__SECS__', ''.join(secs)))

out = BASE + '每日汇总_{}_全表网页版.html'.format(DATE)
open(out, 'w', encoding='utf-8').write(HTML)
print('[sheets-html] {} {} 字节 | {} 个sheet | 合计 {} 行'.format(
    os.path.basename(out), len(HTML), len(nav), sum(c for _, _, c in nav)))
