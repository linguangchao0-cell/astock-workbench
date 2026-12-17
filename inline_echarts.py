#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把工作目录下 HTML 里的外部 ECharts CDN 引用替换为本地内联副本。
用法：
    python3 inline_echarts.py            # 处理工作目录下全部 *.html
    python3 inline_echarts.py a.html b.html   # 只处理指定文件
说明：海外 CDN（jsdelivr/unpkg）在国内经常超时，同步 <script> 会阻塞整页渲染，
导致用户看到空白页/一直加载。内联后完全离线可用。
"""
import sys, os, re, glob, shutil

BASE = os.path.dirname(os.path.abspath(__file__))
LIB_PATH = os.path.join(BASE, 'echarts.min.js')
PAT = re.compile(r'<script[^>]*\bsrc="[^"]*echarts[^"]*"[^>]*>\s*</script>', re.I)
BAD_HOSTS = ('cdn.jsdelivr.net', 'unpkg.com', 'cdn.staticfile.org',
             'cdn.bootcdn.net', 'cdnjs.cloudflare.com')

if not os.path.exists(LIB_PATH):
    print('[inline] 缺少本地 echarts.min.js，跳过')
    sys.exit(0)

LIB = None


def fix(p):
    global LIB
    h = open(p, encoding='utf-8').read()
    if not any(x in h for x in BAD_HOSTS):
        return 'skip'
    if LIB is None:
        LIB = open(LIB_PATH, encoding='utf-8').read()
    new, n = PAT.subn(lambda m: '<script>' + LIB + '</script>', h, count=1)
    if n == 0:
        m = re.search(r'<script[^>]*src="[^"]*echarts[^"]*"[^>]*>', h, re.I)
        if not m:
            return 'fail'
        end = h.find('</script>', m.start())
        if end < 0:
            return 'fail'
        new = h[:m.start()] + '<script>' + LIB + '</script>' + h[end + 9:]
    shutil.copy(p, p + '.cdn.bak')
    open(p, 'w', encoding='utf-8').write(new)
    return 'fixed {}->{}'.format(len(h), len(new))


targets = sys.argv[1:]
if not targets:
    targets = [f for f in glob.glob(os.path.join(BASE, '*.html'))
               if not f.endswith('.cdn.bak')]

for t in targets:
    p = t if os.path.isabs(t) else os.path.join(BASE, t)
    if not os.path.exists(p):
        continue
    r = fix(p)
    if r != 'skip':
        print('[inline] {} {}'.format(os.path.basename(p), r))
