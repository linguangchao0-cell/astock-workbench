# -*- coding: utf-8 -*-
"""
V3.0 实战瘦身作战舱 · 总导航门户生成与 GitHub Pages 同步（nightly_links.py）。

页面三层清爽架构（彻底解决 19 张卡片平铺眼花缭乱痛点）：
  第一层【置顶一屏直看】：直接内嵌渲染当日《明日实战浓缩作战卡》（含大盘/情绪仓位灯 + 5~8 只核心备选股双轨清单），免点二级页；
  第二层【每日必看核心区】：仅保留早盘竞价拍板、14:30/收盘涨停潜力、30-80亿共振买点主表、涨停梯队与新闻联播风口 5 张核心大卡片；
  第三层【底部折叠归档库】：将 16 工作表 Excel、全量每日汇总、T+1 竞价回测、买点历史回溯、七窗口埋伏、逐日跟踪等 14 份底层研报
         默认收起在 `<details>` 折叠抽屉中，数据零丢失、界面极简清爽。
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
import battle_plan_daily as BPD
import holdings_monitor as HM
import incubation_tracker as INC
import battle_review_tracker as BRV
import missed_zt_attribution as MZA

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)

# 第二层：日常高频必看核心卡（按一日作息排序）
CORE_SPECS = [
    ('💼 手头持仓买入点录入 & 明日走势预警器', '持仓走势预警_%s.html', 'HTML', '已预置002197(8.636/15%) · 即填秒算止盈止损 · 直连09:25竞价报警'),
    ('★ 联播风口 × 下一交易日盘前催化预演（20:42）', '盘前催化预演_%s.html', 'HTML', '常态化融合晚间/周末联播+三锚买点+09:25三剧本'),
    ('★ 明日实战浓缩作战卡（独立打印/分享页）', '明日作战卡_%s.html', 'HTML', '海选浓缩5~8只 · 进攻/防守双轨红线'),
    ('① 09:26 全市场竞价抢筹 × 昨选重复着重榜', '竞价分析_%s.html', 'HTML', '全市场扫主力抢筹 · 昨选重复与符模型标★★着重号'),
    ('② ⚡ 盘中五档实时未板抓板台 / 涨停潜力表', '涨停潜力_%s.html', 'HTML', '每20秒实时剔除已涨停/卖一归零股 · 昨选+09:25竞价异动合流'),
    ('③ 🎯 近10日老票 & 早封硬板二波实时雷达', '蓄势孵化跟踪_%s.html', 'HTML', '含近8日30-80亿10:30前零炸硬板种子 · 盘中30秒盯断板回踩二波'),
    ('④ 30-80 亿多源共振 & 三锚买点主表', '全选票30-80亿_%s.html', 'HTML', '已剔⑨与⑦未确认噪音 · 含T+1~T+7对口胜率'),
    ('⑤ 当日涨停板块梯队统计（15:05）', '涨停统计_%s.html', 'HTML', '识别主线板块合力、最高连板与炸板率'),
    ('⑥ 新闻联播产业链风口梳理（20:40）', '新闻联播产业链_%s.html', 'HTML', '每日晚间政策催化映射行业龙头'),
    ('⑦ 📈 作战卡近 5 日 T+1 实盘复盘成绩单', '作战卡实盘复盘_%s.html', 'HTML', '严守A股T+1实盘成交 · 检验S2胜率/抓板并直连老票雷达'),
    ('⑧ 📊 全模型每日选股回测复盘明细', '选股复盘_%s.html', 'HTML', '10大底层模型逐日胜率校准底座 · 动态驱动选票过滤'),
    ('⑨ 🗓️ 历史选票逐日跟踪全景矩阵', '选票逐日跟踪_%s.html', 'HTML', '全历史老票入选后 D+1~D+N 每天涨跌与触板全记录'),
    ('⑩ 🧬 全选票涨停漏板回溯 & 作战卡进化账本', '涨停漏板回溯与作战卡进化_%s.html', 'HTML', '每天逐只解剖涨停选票为何未进作战卡 · 自动提权丰富明日选股'),
]

# 第三层：底层明细、Excel与回测归档抽屉（默认折叠收起，随查随开）
ARCHIVE_SPECS = [
    ('高胜率埋伏七窗口（多空对口双档版）', '高胜率埋伏_%s.html', 'HTML'),
    ('沪主板 1.3 倍放量（良性进攻分层版）', '沪主板放量_%s.html', 'HTML'),
    ('交叉重合与近 5 日热门板块汇总', '交叉重合汇总_%s.html', 'HTML'),
    ('高胜率总表 30-80 亿', '高胜率总表_%s.html', 'HTML'),
    ('每日选票参考买点与 5 日线·前板均价回溯', '选票买点与锚点回溯_%s.html', 'HTML'),
    ('T+1 真实进出场与 09:25 竞价套路回测', 'T1进出场与竞价套路回测_%s.html', 'HTML'),
    ('收盘每日汇总（全量总表 HTML）', '每日汇总_%s.html', 'HTML'),
    ('收盘每日汇总（16工作表完整 Excel）', '每日汇总_%s.xlsx', 'XLSX'),
    ('收盘每日汇总（核心极简表）', '核心表格_%s.html', 'HTML'),
    ('收盘每日汇总（全表平铺版）', '每日汇总_%s_全表网页版.html', 'HTML'),
    ('午盘半日总表（手动按需归档）', '午盘总表_%s.html', 'HTML'),
    ('午盘半日总表（Excel 归档）', '午盘总表_%s.xlsx', 'XLSX'),
]

FILE_SPECS = [(s[0], s[1], s[2]) for s in CORE_SPECS] + ARCHIVE_SPECS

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


def collect_split_entries(site_dir, tag):
    core_ready, arch_ready, missing = [], [], []
    for title, pat, kind, desc in CORE_SPECS:
        fn = pat % tag
        fp = os.path.join(site_dir, fn)
        if os.path.exists(fp) and os.path.getsize(fp) > 0:
            core_ready.append({'section': title, 'kind': kind, 'file': fn, 'desc': desc, 'size': os.path.getsize(fp)})
        else:
            missing.append({'section': title, 'kind': kind, 'file': fn})
    for title, pat, kind in ARCHIVE_SPECS:
        fn = pat % tag
        fp = os.path.join(site_dir, fn)
        if os.path.exists(fp) and os.path.getsize(fp) > 0:
            arch_ready.append({'section': title, 'kind': kind, 'file': fn, 'size': os.path.getsize(fp)})
    return core_ready, arch_ready, missing


def _resolve_latest_or_tag_json(prefix, tag, target_d):
    exact = os.path.join(HERE, '%s_%s.json' % (prefix, tag))
    if os.path.exists(exact):
        return exact, tag
    _d, fb_mm, fb_p = DU.latest_json(prefix, max_date=target_d, directory=HERE)
    if fb_p and os.path.exists(fb_p):
        return fb_p, (fb_mm or tag)
    return None, tag


def load_holdings_card_html(tag, target_d=None):
    hp_json, use_tag = _resolve_latest_or_tag_json('holdings_plan', tag, target_d)
    payload = {'date': '', 'mmdd': use_tag, 'holdings': []}
    if hp_json:
        try:
            payload = json.load(open(hp_json, encoding='utf-8'))
        except Exception:
            pass
    return HM.render_holdings_card_fragment(payload, use_tag)


def load_live_radar_html(tag, target_d=None):
    inc_json, use_tag = _resolve_latest_or_tag_json('incubation', tag, target_d)
    if inc_json:
        try:
            payload = json.load(open(inc_json, encoding='utf-8'))
            auc_today = os.path.join(HERE, '竞价分析_%s.json' % tag)
            if os.path.exists(auc_today):
                payload = INC.merge_morning_auction_movers(payload, auc_today, today_d=target_d)
            return INC.render_live_radar_fragment(payload, use_tag, max_default_rows=14)
        except Exception:
            pass
    return ''


def load_attribution_html(tag, target_d=None):
    mza_json, use_tag = _resolve_latest_or_tag_json('missed_zt_attr', tag, target_d)
    if mza_json:
        try:
            payload = json.load(open(mza_json, encoding='utf-8'))
            return MZA.render_attribution_fragment(payload, use_tag, max_rows=10)
        except Exception:
            pass
    return ''


def load_battle_review_html(tag, target_d=None):
    brv_json, use_tag = _resolve_latest_or_tag_json('battle_review', tag, target_d)
    if brv_json:
        try:
            payload = json.load(open(brv_json, encoding='utf-8'))
            return BRV.render_battle_review_fragment(payload, use_tag, max_rows=12)
        except Exception:
            pass
    return ''


def load_battle_card_html(tag, target_d=None):
    bp_json, _use_tag = _resolve_latest_or_tag_json('battle_plan', tag, target_d)
    if bp_json:
        try:
            payload = json.load(open(bp_json, encoding='utf-8'))
            return BPD.render_battle_card_fragment(payload)
        except Exception:
            pass
    return ''


def render_portal(target, tag, core_entries, arch_entries, missing, recent_dates, extra_news=None):
    pills = []
    for d_str, d_tag in reversed(recent_dates):
        active = ' active' if d_tag == tag else ''
        href = '今日报告导航_%s.html' % d_tag
        pills.append('<a class="dpill%s" href="%s">%s</a>' % (active, href, d_str[5:]))
    nav_bar = ('<div class="dnav"><span class="dlbl">历史日期切换：</span>%s</div>' % ''.join(pills)) if pills else ''

    weekend_pin = ''
    if extra_news:
        nd_str, n_fn, reh_fn_pin = extra_news
        target_href = reh_fn_pin or n_fn
        weekend_pin = (
            '<a class="wpin" href="%s" target="_blank">'
            '<span>📺 周末累计《新闻联播》× 下周一盘前催化预演已自动更新（最新联播：%s）</span>'
            '<b>查看政策×形态双共振与09:25三剧本 →</b></a>' % (target_href, nd_str)
        )

    battle_html = load_battle_card_html(tag, target)
    holdings_html = load_holdings_card_html(tag, target)
    radar_html = load_live_radar_html(tag, target)
    breview_html = load_battle_review_html(tag, target)
    mza_html = load_attribution_html(tag, target)

    core_cards = []
    for e in core_entries:
        kb = max(1, round(e['size'] / 1024))
        core_cards.append(
            '<a class="rcard core-card" href="%s" target="_blank">'
            '<div class="rtop"><span class="badge html">核心必看</span><span class="sz">%d KB</span></div>'
            '<div class="rtit">%s</div>'
            '<div class="rdesc">%s</div>'
            '<div class="rfn">%s</div></a>'
            % (e['file'], kb, e['section'], e.get('desc', ''), e['file'])
        )

    arch_cards = []
    for e in arch_entries:
        badge_cls = 'xlsx' if e['kind'] == 'XLSX' else 'arch'
        kb = max(1, round(e['size'] / 1024))
        arch_cards.append(
            '<a class="rcard arch-card" href="%s" target="_blank">'
            '<div class="rtop"><span class="badge %s">%s</span><span class="sz">%d KB</span></div>'
            '<div class="rtit">%s</div><div class="rfn">%s</div></a>'
            % (e['file'], badge_cls, e['kind'], kb, e['section'], e['file'])
        )

    arch_drawer = ''
    if arch_cards:
        arch_drawer = (
            '<details class="arch-drawer">'
            '<summary>📂 展开底层全量明细、16表 Excel 与专项回测归档库（已折叠收起 %d 份，日常看上方作战卡与核心表即可）</summary>'
            '<div class="grid arch-grid">%s</div>'
            '</details>' % (len(arch_cards), ''.join(arch_cards))
        )

    miss_html = ''
    if missing:
        miss_items = ''.join('<li>%s（<code>%s</code>）</li>' % (m['section'], m['file']) for m in missing)
        miss_html = ('<div class="mcard"><h3>当日尚未到点生成的核心任务（%d 项）</h3><ul>%s</ul></div>'
                     % (len(missing), miss_items))

    upd_ts = DU.bj_now().strftime('%Y-%m-%d %H:%M:%S')
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>A股实战浓缩作战舱 · %(target)s</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f1f5f9;color:#1e293b;padding:20px}
.wrap{max-width:1300px;margin:0 auto}
header{background:linear-gradient(135deg,#0f172a,#1e3a5f);color:#fff;border-radius:16px;padding:22px 26px;margin-bottom:14px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px}
header h1{font-size:22px;margin-bottom:4px}header p{color:#cbd5e1;font-size:12.5px}
.v-pill{background:rgba(56,189,248,.18);border:1px solid rgba(56,189,248,.4);color:#e0f2fe;padding:5px 12px;border-radius:20px;font-size:12px;font-weight:700}
.dnav{display:flex;align-items:center;gap:8px;flex-wrap:wrap;background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:10px 16px;margin-bottom:16px}
.dlbl{font-size:12.5px;color:#64748b;font-weight:600}
.dpill{text-decoration:none;font-size:12.5px;padding:4px 11px;border-radius:8px;background:#f1f5f9;color:#334155;font-weight:600}
.dpill:hover{background:#e2e8f0}.dpill.active{background:#1d4ed8;color:#fff}
.wpin{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;text-decoration:none;background:linear-gradient(90deg,#fff7ed,#ffedd5);border:1px solid #fed7aa;color:#9a3412;border-radius:12px;padding:13px 18px;margin-bottom:16px;font-size:14px}
.sec-hd{font-size:16px;font-weight:800;color:#0f172a;margin:8px 0 12px;display:flex;align-items:center;gap:8px}
.sec-hd::before{content:"";width:4px;height:18px;background:#2563eb;border-radius:2px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(275px,1fr));gap:14px;margin-bottom:18px}
.rcard{display:block;text-decoration:none;color:inherit;background:#fff;border:1px solid #dbe3ee;border-radius:13px;padding:16px 18px;transition:transform .12s,box-shadow .12s}
.rcard:hover{transform:translateY(-2px);box-shadow:0 8px 20px rgba(15,23,42,.08);border-color:#60a5fa}
.core-card{border-left:4px solid #2563eb}
.rtop{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}
.badge{padding:2px 8px;border-radius:6px;font-size:11px;font-weight:700}
.badge.html{background:#dbeafe;color:#1e40af}.badge.xlsx{background:#dcfce7;color:#166534}.badge.arch{background:#f1f5f9;color:#475569}
.sz{font-size:11.5px;color:#94a3b8}
.rtit{font-size:14.5px;font-weight:700;color:#0f172a;margin-bottom:5px;line-height:1.4}
.rdesc{font-size:12px;color:#475569;margin-bottom:6px;line-height:1.45}
.rfn{font-size:11.5px;color:#94a3b8;font-family:monospace}
.arch-drawer{background:#fff;border:1px solid #e2e8f0;border-radius:13px;padding:14px 18px;margin-bottom:16px}
.arch-drawer summary{cursor:pointer;font-size:13.5px;font-weight:700;color:#475569;list-style:none;display:flex;align-items:center;justify-content:space-between}
.arch-drawer summary::after{content:"点击展开 ▾";font-size:12px;color:#2563eb;font-weight:600}
.arch-drawer[open] summary{margin-bottom:14px;padding-bottom:10px;border-bottom:1px solid #eef2f6}
.arch-drawer[open] summary::after{content:"收起抽屉 ▴"}
.arch-grid{margin-bottom:4px}
.mcard{background:#fff;border:1px dashed #cbd5e1;border-radius:12px;padding:14px 18px;color:#64748b;font-size:12.5px}
.mcard h3{font-size:13.5px;color:#475569;margin-bottom:6px}.mcard li{margin-left:18px;line-height:1.75}
footer{text-align:center;color:#94a3b8;font-size:12px;margin-top:20px}
%(bp_css)s
%(hm_css)s
%(inc_css)s
%(brv_css)s
%(mza_css)s
@media(max-width:760px){body{padding:10px}header{padding:16px}}
</style></head><body><div class="wrap">
<header>
  <div>
    <h1>A股技术形态 · 实战浓缩作战舱（%(target)s）</h1>
    <p>已去芜存菁（剔⑨负期望/⑦未确认/多头期④逆势噪音）· 最近刷新：北京时间 %(upd_ts)s</p>
  </div>
  <span class="v-pill">V4.1 盘中实时净池抓板·全选票漏板自进化定型版</span>
</header>
%(nav_bar)s
%(weekend_pin)s
%(holdings_html)s
%(battle_html)s
%(radar_html)s
%(mza_html)s
%(breview_html)s
<div class="sec-hd">日常核心看盘区（按早盘 → 尾盘 → 盘后作息精简）</div>
<div class="grid">%(core_cards)s</div>
%(arch_drawer)s
%(miss)s
<footer>客观技术形态与滚动回测统计 · 不构成任何买卖建议</footer>
</div></body></html>""" % dict(
        target=target, upd_ts=upd_ts, nav_bar=nav_bar, weekend_pin=weekend_pin,
        battle_html=battle_html, core_cards=''.join(core_cards),
        arch_drawer=arch_drawer, miss=miss_html, bp_css=BPD.BATTLE_CARD_CSS, hm_css=HM.HOLDINGS_CARD_CSS, inc_css=INC.LIVE_RADAR_CSS, brv_css=BRV.BATTLE_REVIEW_CSS, mza_css=MZA.ATTRIBUTION_CSS, mza_html=mza_html,
        holdings_html=holdings_html, radar_html=radar_html, breview_html=breview_html,
    )


def build_actionable_briefing(target, tag, pages_url):
    """V3.8 四时段自适应带价实战简报（支持企业微信/飞书/钉钉锁屏5秒直看 + GitHub Actions 顶栏速览）。"""
    lines = ['【A股实战作战舱 V4.1 · %s】' % target]
    now = DU.bj_now()
    hm = now.hour * 60 + now.minute

    def _fresh(fn, mins=35):
        return os.path.exists(fn) and (os.path.getmtime(fn) > (now.timestamp() - mins * 60))

    auc_fn = os.path.join(HERE, '竞价分析_%s.json' % tag)
    bp_fn = os.path.join(HERE, 'battle_plan_%s.json' % tag)
    inc_fn = os.path.join(HERE, 'incubation_%s.json' % tag)
    hp_fn = os.path.join(HERE, 'holdings_plan_%s.json' % tag)
    reh_fn = os.path.join(HERE, 'rehearsal_%s.json' % tag)
    brv_fn = os.path.join(HERE, 'battle_review_%s.json' % tag)
    zp_fn = os.path.join(HERE, '涨停潜力_%s.json' % tag)

    try:
        if _fresh(auc_fn, 25) or (9 * 60 + 20 <= hm <= 9 * 60 + 45 and os.path.exists(auc_fn)):
            ad = json.load(open(auc_fn, encoding='utf-8'))
            ir = ad.get('index_radar') or {}
            if ir.get('badge'):
                vx = (' · 量比%.2fx' % ir['vol_ratio_x']) if ir.get('vol_ratio_x') else ''
                lines.append('📊 指数竞价: %s%s' % (ir['badge'], vx))
                lines.append('🎯 盘中仓位: %s' % ir.get('pos_mod', '按分轨执行'))
            for h in (ad.get('holding_alerts') or []):
                lines.append('💼 持仓 %s(%s)[%s·成本%s]: 开%.2f(%+.2f%%, 浮盈%+.2f%%) -> %s | 止盈%.2f~%.2f / 守%.2f'
                             % (h['name'], h['code'], h['pos_str'], h.get('cost_str', h['cost']),
                                h['open'], h['gap'], h['live_pnl'], h['act_tag'], h['tp1'], h['tp2'], h['guard_px']))
            grab = ad.get('auction_grab') or {}
            hsecs = grab.get('hot_sectors') or []
            if hsecs:
                lines.append('🔥 板块竞价合力: ' + '、'.join('%s(%d只)' % (s['industry'], s['count']) for s in hsecs[:3]))
            g_rows = [r for r in (grab.get('rows') or []) if r.get('emphasis_tier', 0) >= 1][:4]
            if g_rows:
                lines.append('⚡ 早盘着重抢筹前排:')
                for r in g_rows:
                    bpo = r.get('bp') or {}
                    trap = ' ⚠️卖一压单勿秒追' if r.get('ask_wall_trap') else ''
                    b_rng = bpo.get('buy_range_str', '—')
                    tp_s = ('%.2f~%.2f' % (round(r['open'] * 1.04, 2), round(r['open'] * 1.06, 2)))
                    cut_s = ('%.2f' % round(r['open'] * 0.97, 2))
                    lines.append(' • %s %s(%s) 开%.2f(%+.2f%%)%s | 买%s | 盈%s | 损D2<%s'
                                 % (r['emphasis_badge'][:3], r['name'], r['code'], r['open'], r['gap'], trap, b_rng, tp_s, cut_s))
        else:
            if os.path.exists(hp_fn):
                for h in (json.load(open(hp_fn, encoding='utf-8')).get('holdings') or []):
                    lines.append('💼 持仓 %s(%s)[%s·成本%s]: 现%.2f(浮盈%+.2f%%) -> %s | 动作:%s | 止盈%.2f / 守%.2f'
                                 % (h['name'], h['code'], h['pos_str'], h['buy_price'], h['cur_px'],
                                    h['pnl_pct'], h['warn_badge'], h['pos_action'], h['tp1_px'], h['guard_px']))

            if _fresh(reh_fn, 30) or (hm >= 20 * 60 + 30 and os.path.exists(reh_fn)):
                rd = json.load(open(reh_fn, encoding='utf-8'))
                ths = [t['theme'] + ('(连%d晚)' % t['ep_count'] if t.get('ep_count', 1) >= 2 else '')
                       for t in (rd.get('themes') or [])[:4]]
                if ths:
                    lines.append('📺 联播催化风口: ' + '、'.join(ths))
                for d in (rd.get('dual_resonance') or [])[:4]:
                    bpo = d.get('bp') or {}
                    lines.append(' • %s %s(%s) [%s] | 买%s(不追>%.2f) | 盈%s'
                                 % (d.get('role_tag', '★')[:3], d['name'], d['code'],
                                    '/'.join((d.get('news_themes') or [])[:1]),
                                    bpo.get('buy_range_str', '—'), bpo.get('chase_max') or 0,
                                    bpo.get('tp_range_str', '—')))
            elif (14 * 60 + 25 <= hm <= 14 * 60 + 55) and os.path.exists(inc_fn):
                inc_d = json.load(open(inc_fn, encoding='utf-8'))
                rdy = (inc_d.get('ready_ambush') or [])[:3]
                if rdy:
                    lines.append('🎯 14:30 老票蹲坑/回马枪就绪:')
                    for r in rdy:
                        bpo = r.get('bp') or {}
                        lines.append(' • %s(%s) 现%.2f(缩量%.2fx·%s) [仓位%s] | 买%s | 盈%s'
                                     % (r['name'], r['code'], r['close'], r['shrink_ratio'], r['stage_label'][:6],
                                        r.get('single_pos', '15%~20%'), bpo.get('buy_range_str', '—'), r.get('tp_range_str', '—')))
                if os.path.exists(zp_fn):
                    zpg = (json.load(open(zp_fn, encoding='utf-8')).get('groups') or {})
                    z_top = ((zpg.get('g1') or []) + (zpg.get('g2') or []))[:3]
                    if z_top:
                        lines.append('⚡ 14:30 涨停潜力前排: ' + '、'.join('%s(%s, %+.1f%%)' % (x['name'], x['code'], x['chg']) for x in z_top))
            elif os.path.exists(bp_fn):
                bpd = json.load(open(bp_fn, encoding='utf-8'))
                em = bpd.get('emotion') or {}
                lines.append('🧭 明日环境: %s | 🎯总仓红线: %s' % (em.get('phase', '—'), em.get('pos_guide', '—')))
                for p in (bpd.get('picks') or [])[:6]:
                    bpo = p.get('bp') or {}
                    trk = '进攻' if p.get('track') == 'ATTACK' else '低吸'
                    lines.append(' • [%s·%s] %s(%s) | 【买】%s(不追>%.2f) | 【盈】%s | 【损】D2<%.2f'
                                 % (trk, p.get('single_pos', '15%~20%'), p['name'], p['code'],
                                    bpo.get('buy_range_str', '—'), bpo.get('chase_max') or 0,
                                    p.get('tp_range_str') or bpo.get('tp_range_str', '—'),
                                    p.get('d2_cut_px') or bpo.get('d2_cut_px') or bpo.get('stop_px') or 0))
                if os.path.exists(brv_fn):
                    brv = json.load(open(brv_fn, encoding='utf-8'))
                    if brv.get('s2_win_rate') is not None:
                        lines.append('📈 近5日作战卡实盘复盘: S2胜率 %.1f%% (抓板 %d 只 · 避坑 %d 只)'
                                     % (brv['s2_win_rate'], brv.get('zt_count', 0), brv.get('saved_pits', 0)))
    except Exception as _be:
        print('[briefing] 摘要构建降级:', _be)

    if pages_url:
        lines.append('👉 打开一屏实时作战舱: %s' % pages_url)
    return '\n'.join(lines)


def write_github_step_summary(target, tag, entries, pages_url):
    summary_path = os.environ.get('GITHUB_STEP_SUMMARY')
    if not summary_path:
        return
    brief = build_actionable_briefing(target, tag, pages_url)
    lines = ['## 🎯 A股实战浓缩作战舱 V4.1 · 云端运行完成（%s）' % target, '']
    if pages_url:
        lines.append('> 🔗 **永久固定作战舱网址**：[%s](%s)' % (pages_url, pages_url))
        lines.append('')
    lines.extend(['```text', brief, '```', ''])
    lines.append('| 类别 | 报告名称 | 文件名 | 大小 |')
    lines.append('|---|---|---|---|')
    for e in entries:
        link = ('[%s](%s%s)' % (e['file'], pages_url, e['file'])) if pages_url else ('`%s`' % e['file'])
        lines.append('| %s | %s | %s | %d KB |' % (e['kind'], e['section'], link, max(1, round(e['size'] / 1024))))
    with open(summary_path, 'a', encoding='utf-8') as sf:
        sf.write('\n'.join(lines) + '\n')


def maybe_push_webhook(target, tag, core_entries, pages_url):
    url = (os.environ.get('WEBHOOK_URL') or '').strip()
    if not url and os.path.exists(os.path.join(HERE, 'config.json')):
        try:
            url = (json.load(open(os.path.join(HERE, 'config.json'), encoding='utf-8')).get('webhook_url') or '').strip()
        except Exception:
            url = ''
    if not url:
        return
    text = build_actionable_briefing(target, tag, pages_url)
    payload = ({'msg_type': 'text', 'content': {'text': text}}
               if ('feishu.cn' in url or 'larksuite.com' in url)
               else {'msgtype': 'text', 'text': {'content': text}})
    try:
        req = urllib.request.Request(
            url, data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
            headers={'Content-Type': 'application/json'})
        urllib.request.urlopen(req, timeout=10).read()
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

    primary_day, primary_tag = None, None
    for d_str, d_tag in reversed(recent_dates):
        if any(os.path.exists(os.path.join(site_dir, p % d_tag))
               for p in ('明日作战卡_%s.html', '每日汇总_%s.html', '竞价分析_%s.html')):
            primary_day, primary_tag = d_str, d_tag
            break
    if not primary_day:
        if recent_dates:
            primary_day, primary_tag = recent_dates[-1]
        else:
            primary_day = DU.bj_today_str('%Y-%m-%d')
            primary_tag = DU.mmdd_of(primary_day)
            recent_dates = [(primary_day, primary_tag)]

    extra_news = None
    if recent_dates and recent_dates[-1][0] > primary_day:
        nd_str, nd_tag = recent_dates[-1]
        n_fn = '新闻联播产业链_%s.html' % nd_tag
        r_fn = ('盘前催化预演_%s.html' % primary_tag) if os.path.exists(os.path.join(site_dir, '盘前催化预演_%s.html' % primary_tag)) else ('盘前催化预演_%s.html' % nd_tag)
        if os.path.exists(os.path.join(site_dir, n_fn)):
            extra_news = (nd_str, n_fn, r_fn if os.path.exists(os.path.join(site_dir, r_fn)) else None)

    p_core, p_arch, p_miss = [], [], []
    for d_str, d_tag in recent_dates:
        c_ents, a_ents, miss = collect_split_entries(site_dir, d_tag)
        pin = extra_news if d_tag == primary_tag else None
        html = render_portal(d_str, d_tag, c_ents, a_ents, miss, recent_dates, extra_news=pin)
        open(os.path.join(site_dir, '今日报告导航_%s.html' % d_tag), 'w', encoding='utf-8').write(html)
        if d_tag == primary_tag:
            p_core, p_arch, p_miss = c_ents, a_ents, miss

    shutil.copy2(os.path.join(site_dir, '今日报告导航_%s.html' % primary_tag),
                 os.path.join(site_dir, 'index.html'))
    open(os.path.join(site_dir, '.nojekyll'), 'w', encoding='utf-8').write('')

    all_ready = p_core + p_arch
    json.dump({
        'date': primary_day, 'target_day': primary_day, 'mmdd': primary_tag,
        'run_time_env': DU.bj_now().strftime('%Y-%m-%d %H:%M:%S'),
        'core_entries': p_core, 'archive_entries': p_arch, 'entries': all_ready, 'missing': p_miss,
    }, open(os.path.join(HERE, 'nightly_links_%s.json' % primary_tag), 'w', encoding='utf-8'),
       ensure_ascii=False, indent=2)

    pages_url = compute_pages_url()
    print('V3作战舱导航日: %s | 核心卡 %d 份 + 折叠归档 %d 份' % (primary_day, len(p_core), len(p_arch)))
    write_github_step_summary(primary_day, primary_tag, all_ready, pages_url)
    if not no_push:
        maybe_push_webhook(primary_day, primary_tag, p_core, pages_url)


if __name__ == '__main__':
    main()
