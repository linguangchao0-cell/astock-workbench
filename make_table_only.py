#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从图文版 HTML 派生「纯表格版」HTML（去掉全部图表脚本，只留表格）。
好处：体积从 1MB+ 降到几十~一百多 KB，任何预览器都能秒开看到表格；
并把「总市值」列做橙色高亮，避免漏看。
用法：
    python3 make_table_only.py              # 处理工作目录全部 *.html
    python3 make_table_only.py a.html       # 只处理指定文件
"""
import sys, os, re, glob

BASE = os.path.dirname(os.path.abspath(__file__))

EXTRA_CSS = """
<style id="tblonly">
.chart{display:none!important}
canvas{display:none!important}
th.mv{background:#FFE0B2!important;color:#8A4B00!important}
td.mvv{background:#FFF8E1!important;font-weight:600!important}
.tblonly-note{background:#FFF3E0;border-left:4px solid #E8A33D;padding:10px 14px;margin:14px 0;font-size:13px;color:#6B4A1B}
</style>
"""

NOTE = ('<div class="tblonly-note">本文件为<b>纯表格版</b>（不含图表脚本，体积小、打开快）。'
        '橙色高亮列＝<b>总市值</b>。完整图文版见同名 HTML。</div>')


def conv(p):
    h = open(p, encoding='utf-8').read()
    if '<table' not in h:
        return None
    h2 = re.sub(r'<script[^>]*>.*?</script>', '', h, flags=re.S | re.I)
    h2 = re.sub(r'<div[^>]*class="chart"[^>]*>\s*</div>', '', h2, flags=re.I)
    h2 = re.sub(r'<th>([^<]*总市值[^<]*)</th>', r'<th class="mv">\1</th>', h2)
    if 'id="tblonly"' not in h2:
        h2 = h2.replace('</head>', EXTRA_CSS + '</head>', 1)
    if 'tblonly-note' not in h2:
        m = re.search(r'<body[^>]*>', h2, re.I)
        if m:
            h2 = h2[:m.end()] + NOTE + h2[m.end():]
    out = p[:-5] + '_表格版.html'
    open(out, 'w', encoding='utf-8').write(h2)
    return out, len(h), len(h2)


targets = sys.argv[1:]
if not targets:
    targets = [f for f in glob.glob(os.path.join(BASE, '*.html'))
               if not f.endswith('_表格版.html') and not f.endswith('.cdn.bak')]

for t in targets:
    p = t if os.path.isabs(t) else os.path.join(BASE, t)
    if not os.path.exists(p) or p.endswith('_表格版.html'):
        continue
    r = conv(p)
    if r:
        out, a, b = r
        print('[表格版] {} {}->{} 字节'.format(os.path.basename(out), a, b))
