# -*- coding: utf-8 -*-
"""
每日报告总导航门户生成、GitHub Pages 静态站点同步与消息推送。

支持两种运行方式：
  python3 nightly_links.py                     # 本地目录直接生成 index.html 与 今日报告导航_MMDD.html
  python3 nightly_links.py --site-dir=_gh_pages # 云端模式：将新产出的 HTML/XLSX/CSV 同步至站点目录，保留近 15 日归档切换栏
"""
import glob
import json
import os
import re
import shutil
import sys
import urllib.request

import date_utils as DU
import platform_pullback_screen as P

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)

FILE_SPECS = [
    ('09:26 集合竞价极速分析', '竞价分析_%s.html', 'HTML'),
    ('① 午盘总表（11:32 半日数据）', '午盘总表_%s.html', 'HTML'),
    ('① 午盘总表（11:32 Excel）', '午盘总表_%s.xlsx', 'XLSX'),
    ('② 收盘每日汇总（15:05 全量总表）', '每日汇总_%s.html', 'HTML'),
    ('② 收盘每日汇总（15:05 全表网页平铺版）', '每日汇总_%s_全表网页版.html', 'HTML'),
    ('② 收盘每日汇总（15:05 核心极简表）', '核心表格_%s.html', 'HTML'),
    ('② 收盘每日汇总（15:05 Excel 16工作表）', '每日汇总_%s.xlsx', 'XLSX'),
    ('② 当日涨停板块统计（15:05）', '涨停统计_%s.html', 'HTML'),
    ('② 每日选股回测复盘（15:05）', '选股复盘_%s.html', 'HTML'),
    ('③ 高胜率埋伏七窗口（15:40）', '高胜率埋伏_%s.html', 'HTML'),
    ('④ 沪主板 1.3 倍放量（15:50）', '沪主板放量_%s.html', 'HTML'),
    ('⑤ 高胜率总表 30-80 亿（16:30）', '高胜率总表_%s.html', 'HTML'),
    ('⑥ 涨停潜力画像表（14:30 盘中 / 16:45 收盘）', '涨停潜力_%s.html', 'HTML'),
    ('⑦ 全选票 30-80 亿汇总（17:00）', '全选票30-80亿_%s.html', 'HTML'),
    ('★ 每日选票参考买点与5日线·前板均价回溯', '选票买点与锚点回溯_%s.html', 'HTML'),
    ('⑧ 选票逐日跟踪（17:10）', '选票逐日跟踪_%s.html', 'HTML'),
    ('⑨ 交叉重合与热门板块汇总（17:20）', '交叉重合汇总_%s.html', 'HTML'),
    ('★ T+1真实进出场与09:25竞价套路回测', 'T1进出场与竞价套路回测_%s.html', 'HTML'),
    ('⑩ 新闻联播产业链梳理（20:40）', '新闻联播产业链_%s.html', 'HTML'),
]

_REPORT_EXTS = ('.html', '.xlsx', '.csv')
_TAG_FILE_RE = re.compile(r'_(\d{4})(?:_全表网页版|_表格版)?\.(?:html|xlsx|csv)$')


def compute_pages_url():
    env_url = (os.environ.get('PAGES_URL') or '').strip()
    if env_url:
        return env_url.rstrip('/') + '/'
    repo_full = (os.environ.get('GITHUB_REPOSITORY') or '').strip()
    if '/' in repo_full:
        owner, repo = repo_full.split('/', 1)
        owner_l = owner.lower()
        if repo.lower() == '%s.github.io' % owner_l:
            return 'https://%s/' % repo.lower()
        return 'https://%s.github.io/%s/' % (owner_l, repo)
    return ''


def sync_reports_to_site(site_dir):
    """将当前工作目录新生成的 HTML / XLSX / CSV 报告同步到站点发布目录。"""
    if os.path.abspath(site_dir) == os.path.abspath(HERE):
        return
    os.makedirs(site_dir, exist_ok=True)
    copied = 0
    for fn in os.listdir(HERE):
        if fn.endswith('.cdn.bak') or not fn.endswith(_REPORT_EXTS):
            continue
        src = os.path.join(HERE, fn)
        if os.path.isfile(src) and os.path.getsize(src) > 0:
            shutil.copy2(src, os.path.join(site_dir, fn))
            copied += 1
    print('[site] 已同步 %d 份报告文件至 %s' % (copied, site_dir), flush=True)


def discover_site_dates(site_dir, cal_days):
    """扫描 site_dir 中已有报告对应的全部完整日期 YYYY-MM-DD（跨年安全排序）。"""
    mmdd_set = set()
    for fn in os.listdir(site_dir):
        if fn.startswith('今日报告导航_'):
            continue
        m = _TAG_FILE_RE.search(fn)
        if m:
            mmdd_set.add(m.group(1))
    ref_today = DU.bj_today_str('%Y-%m-%d')
    resolved = {}
    for tag in mmdd_set:
        full_d = DU.resolve_mmdd(tag, ref_date=ref_today, trade_days=cal_days)
        resolved[full_d] = tag
    return [(d, resolved[d]) for d in sorted(resolved.keys())]


def prune_old_site_reports(site_dir, keep_tags):
    """仅保留最近 15 个日期的静态报表，防止 gh-pages 体积无限膨胀。"""
    removed = 0
    for fn in os.listdir(site_dir):
        m = _TAG_FILE_RE.search(fn)
        if m and m.group(1) not in keep_tags:
            try:
                os.remove(os.path.join(site_dir, fn))
                removed += 1
            except Exception:
                pass
    if removed:
        print('[site] 已清理过期历史静态报表 %d 个' % removed, flush=True)


def collect_entries_for_tag(site_dir, tag):
    entries, missing = [], []
    for section, pat, kind in FILE_SPECS:
        fn = pat % tag
        fp = os.path.join(site_dir, fn)
        if os.path.exists(fp) and os.path.getsize(fp) > 0:
            entries.append({
                'section': section, 'kind': kind, 'file': fn,
                'size': os.path.getsize(fp),
            })
        else:
            missing.append({'section': section, 'kind': kind, 'file': fn})
    return entries, missing


def market_banner_info(tag):
    fn = os.path.join(HERE, 'greentrend_%s.json' % tag)
    if os.path.exists(fn):
        try:
            mk = json.load(open(fn, encoding='utf-8')).get('market') or {}
            if mk.get('sh_close') and mk.get('ma20'):
                return mk.get('state', ''), float(mk['sh_close']), float(mk['ma20'])
        except Exception:
            pass
    return '', None, None


def render_portal(target, tag, entries, missing, recent_dates, extra_news=None):
    st, sh_c, ma20 = market_banner_info(tag)
    if st == '空头' and sh_c and ma20:
        mkt_bar = ('<div class="mbar bear">⚠️ <b>大盘空头（%s）：</b>上证 %.2f &lt; MA20 %.2f · 候选仅作形态研究参考，建议观望/轻仓</div>'
                   % (target, sh_c, ma20))
    elif st == '多头' and sh_c and ma20:
        mkt_bar = ('<div class="mbar bull">✅ <b>大盘多头（%s）：</b>上证 %.2f ≥ MA20 %.2f · 按形态与历史胜率优先级呈现</div>'
                   % (target, sh_c, ma20))
    else:
        mkt_bar = ''

    # 顶部历史日期归档切换栏
    pills = []
    for d_str, d_tag in reversed(recent_dates):
        active = ' active' if d_tag == tag else ''
        href = '今日报告导航_%s.html' % d_tag
        pills.append('<a class="dpill%s" href="%s">%s</a>' % (active, href, d_str[5:]))
    nav_bar = ('<div class="dnav"><span class="dlbl">历史报告切换：</span>%s</div>' % ''.join(pills)) if pills else ''

    # 若周末产生了最新《新闻联播产业链》而主盘面仍是周五，顶部置顶醒目入口
    weekend_pin = ''
    if extra_news:
        nd_str, n_fn = extra_news
        weekend_pin = (
            '<a class="wpin" href="%s" target="_blank">'
            '<span>📺 最新周末《新闻联播》产业链梳理已更新（%s）</span>'
            '<b>点击直接查看 →</b></a>' % (n_fn, nd_str)
        )

    cards = []
    for e in entries:
        badge_cls = 'xlsx' if e['kind'] == 'XLSX' else 'html'
        kb = max(1, round(e['size'] / 1024))
        cards.append(
            '<a class="rcard" href="%s" target="_blank">'
            '<div class="rtop"><span class="badge %s">%s</span><span class="sz">%d KB</span></div>'
            '<div class="rtit">%s</div><div class="rfn">%s</div></a>'
            % (e['file'], badge_cls, e['kind'], kb, e['section'], e['file'])
        )
    miss_html = ''
    if missing:
        miss_items = ''.join('<li>%s（<code>%s</code>）</li>' % (m['section'], m['file']) for m in missing)
        miss_html = ('<div class="mcard"><h3>当日尚未到点或待生成（%d 项）</h3><ul>%s</ul></div>'
                     % (len(missing), miss_items))

    upd_ts = DU.bj_now().strftime('%Y-%m-%d %H:%M:%S')
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>A股选股工作台 · 报告总导航 %(target)s</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f3f6fb;color:#1e293b;padding:22px}
.wrap{max-width:1200px;margin:0 auto}
header{background:linear-gradient(135deg,#0f172a,#1e3a5f);color:#fff;border-radius:16px;padding:24px 28px;margin-bottom:16px}
header h1{font-size:23px;margin-bottom:6px}header p{color:#cbd5e1;font-size:13px;line-height:1.6}
.dnav{display:flex;align-items:center;gap:8px;flex-wrap:wrap;background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:11px 16px;margin-bottom:14px}
.dlbl{font-size:12.5px;color:#64748b;font-weight:600}
.dpill{text-decoration:none;font-size:12.5px;padding:4px 11px;border-radius:8px;background:#f1f5f9;color:#334155;font-weight:600}
.dpill:hover{background:#e2e8f0}
.dpill.active{background:#1d4ed8;color:#fff}
.mbar{border-radius:11px;padding:12px 16px;font-size:13.5px;margin-bottom:14px}
.mbar.bear{background:#fef2f2;border:1px solid #fecaca;color:#991b1b}
.mbar.bull{background:#f0fdf4;border:1px solid #bbf7d0;color:#166534}
.wpin{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;text-decoration:none;background:linear-gradient(90deg,#fff7ed,#ffedd5);border:1px solid #fed7aa;color:#9a3412;border-radius:12px;padding:13px 18px;margin-bottom:16px;font-size:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(265px,1fr));gap:14px;margin-bottom:20px}
.rcard{display:block;text-decoration:none;color:inherit;background:#fff;border:1px solid #e2e8f0;border-radius:13px;padding:16px 18px;transition:transform .12s,box-shadow .12s}
.rcard:hover{transform:translateY(-2px);box-shadow:0 8px 20px rgba(15,23,42,.08);border-color:#93c5fd}
.rtop{display:flex;justify-content:space-between;align-items:center;margin-bottom:10px}
.badge{padding:2px 8px;border-radius:6px;font-size:11px;font-weight:700}
.badge.html{background:#eff6ff;color:#1d4ed8}.badge.xlsx{background:#ecfdf5;color:#047857}
.sz{font-size:11.5px;color:#94a3b8}
.rtit{font-size:14.5px;font-weight:700;color:#0f172a;margin-bottom:6px;line-height:1.4}
.rfn{font-size:12px;color:#64748b;font-family:monospace;word-break:break-all}
.mcard{background:#fff;border:1px dashed #cbd5e1;border-radius:12px;padding:16px 20px;color:#64748b;font-size:13px}
.mcard h3{font-size:14px;color:#475569;margin-bottom:8px}
.mcard li{margin-left:18px;line-height:1.8}
footer{text-align:center;color:#94a3b8;font-size:12px;margin-top:22px}
@media(max-width:760px){body{padding:12px}header{padding:18px}}
</style></head><body><div class="wrap">
<header><h1>A股技术形态选股工作台 · 报告总导航（%(target)s）</h1>
<p>云端自动更新 · 已就绪 %(ok_n)d 份报告 · 最近刷新：北京时间 %(upd_ts)s · 手机/电脑直接点击卡片查看</p></header>
%(nav_bar)s
%(mkt_bar)s
%(weekend_pin)s
<div class="grid">%(cards)s</div>
%(miss)s
<footer>客观技术形态与滚动回测统计 · 不构成任何买卖建议</footer>
</div></body></html>""" % dict(
        target=target, ok_n=len(entries), upd_ts=upd_ts,
        nav_bar=nav_bar, mkt_bar=mkt_bar, weekend_pin=weekend_pin,
        cards=''.join(cards), miss=miss_html
    )


def write_github_step_summary(target, entries, pages_url):
    summary_path = os.environ.get('GITHUB_STEP_SUMMARY')
    if not summary_path:
        return
    lines = [
        '## 📈 A股技术形态选股工作台 · 云端运行完成（%s）' % target,
        '',
    ]
    if pages_url:
        lines.append('> 🔗 **永久固定查看网址（GitHub Pages）**：[%s](%s)' % (pages_url, pages_url))
        lines.append('')
    lines.append('| 类别 | 报告名称 | 文件名 | 大小 |')
    lines.append('|---|---|---|---|')
    for e in entries:
        link = ('[%s](%s%s)' % (e['file'], pages_url, e['file'])) if pages_url else ('`%s`' % e['file'])
        lines.append('| %s | %s | %s | %d KB |' % (e['kind'], e['section'], link, max(1, round(e['size'] / 1024))))
    with open(summary_path, 'a', encoding='utf-8') as sf:
        sf.write('\n'.join(lines) + '\n')


def maybe_push_webhook(target, entries, pages_url):
    url = (os.environ.get('WEBHOOK_URL') or '').strip()
    if not url and os.path.exists(os.path.join(HERE, 'config.json')):
        try:
            url = (json.load(open(os.path.join(HERE, 'config.json'), encoding='utf-8')).get('webhook_url') or '').strip()
        except Exception:
            url = ''
    if not url:
        return
    lines = ['【A股选股云端工作台 · %s 报告已更新】' % target]
    if pages_url:
        lines.append('👉 直接点击查看总表: %s' % pages_url)
    for e in entries:
        if e['kind'] == 'HTML':
            lines.append('• %s' % e['section'])
    text = '\n'.join(lines)
    if 'feishu.cn' in url or 'larksuite.com' in url:
        payload = {'msg_type': 'text', 'content': {'text': text}}
    else:
        payload = {'msgtype': 'text', 'text': {'content': text}}
    try:
        req = urllib.request.Request(
            url, data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
            headers={'Content-Type': 'application/json'})
        urllib.request.urlopen(req, timeout=10).read()
        print('[webhook] 消息推送成功')
    except Exception as e:
        print('[webhook] 消息推送失败:', e)


def main():
    site_dir = HERE
    no_push = '--no-push' in sys.argv
    for a in sys.argv[1:]:
        if a.startswith('--site-dir='):
            site_dir = os.path.abspath(a.split('=', 1)[1])

    sync_reports_to_site(site_dir)

    try:
        kl = P.get_kline('sh000001', 80)
        cal_days = [x['day'] for x in kl] if kl else []
    except Exception:
        cal_days = []

    all_dates = discover_site_dates(site_dir, cal_days)
    recent_dates = all_dates[-15:]
    keep_tags = {t for _, t in recent_dates}
    if keep_tags and os.path.abspath(site_dir) != os.path.abspath(HERE):
        prune_old_site_reports(site_dir, keep_tags)

    # 选择主展示日期：优先最近一个拥有盘面选股表（每日汇总/午盘总表/竞价分析）的交易日
    primary_day, primary_tag = None, None
    for d_str, d_tag in reversed(recent_dates):
        if any(os.path.exists(os.path.join(site_dir, p % d_tag))
               for p in ('每日汇总_%s.html', '午盘总表_%s.html', '竞价分析_%s.html')):
            primary_day, primary_tag = d_str, d_tag
            break
    if not primary_day:
        if recent_dates:
            primary_day, primary_tag = recent_dates[-1]
        else:
            primary_day = DU.bj_today_str('%Y-%m-%d')
            primary_tag = DU.mmdd_of(primary_day)
            recent_dates = [(primary_day, primary_tag)]

    # 检测是否有周末新出的《新闻联播产业链》晚于主交易日
    extra_news = None
    if recent_dates and recent_dates[-1][0] > primary_day:
        nd_str, nd_tag = recent_dates[-1]
        n_fn = '新闻联播产业链_%s.html' % nd_tag
        if os.path.exists(os.path.join(site_dir, n_fn)):
            extra_news = (nd_str, n_fn)

    # 为每个保留日期重建导航页（确保顶部历史日期切换栏完整同步）
    primary_entries, primary_missing = [], []
    for d_str, d_tag in recent_dates:
        ents, miss = collect_entries_for_tag(site_dir, d_tag)
        pin = extra_news if d_tag == primary_tag else None
        html = render_portal(d_str, d_tag, ents, miss, recent_dates, extra_news=pin)
        open(os.path.join(site_dir, '今日报告导航_%s.html' % d_tag), 'w', encoding='utf-8').write(html)
        if d_tag == primary_tag:
            primary_entries, primary_missing = ents, miss

    # 主入口 index.html + 防 Jekyll 过滤的 .nojekyll
    shutil.copy2(os.path.join(site_dir, '今日报告导航_%s.html' % primary_tag),
                 os.path.join(site_dir, 'index.html'))
    open(os.path.join(site_dir, '.nojekyll'), 'w', encoding='utf-8').write('')

    manifest = {
        'date': primary_day, 'target_day': primary_day, 'mmdd': primary_tag,
        'run_time_env': DU.bj_now().strftime('%Y-%m-%d %H:%M:%S'),
        'entries': primary_entries, 'missing': primary_missing,
    }
    json.dump(manifest, open(os.path.join(HERE, 'nightly_links_%s.json' % primary_tag), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=2)

    pages_url = compute_pages_url()
    print('主导航交易日: %s | 已就绪报告: %d 份 | 站点目录: %s' % (primary_day, len(primary_entries), site_dir))
    if pages_url:
        print('GitHub Pages 固定网址:', pages_url)
    write_github_step_summary(primary_day, primary_entries, pages_url)
    if not no_push:
        maybe_push_webhook(primary_day, primary_entries, pages_url)


if __name__ == '__main__':
    main()
