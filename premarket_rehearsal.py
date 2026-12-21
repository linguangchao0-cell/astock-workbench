# -*- coding: utf-8 -*-
"""常态化《新闻联播产业链风口 × 选票池下一交易日盘前预演》引擎（premarket_rehearsal.py）。

触发时点（全自动常态化运行，无需人工干预）：
  - 周一至周四每晚 20:42（紧随 news_chain.py 抓取当晚《新闻联播》之后）：融合当日 15:05 收盘选票池与当晚联播风口，
    生成《明日盘前催化预演》并回写升级首页《明日实战浓缩作战卡》；
  - 周五、周六、周日每晚 20:42（周末三晚滚动累加）：自动锚定周五收盘技术选票池，累计聚合「周五+周六+周日」全部已播出的
    周末《新闻联播》风口（多晚连续提及同一主题自动标「🔥多期连续催化」），定稿《下周一盘前催化预演》；
  - 下一交易日 09:25:12：输出 rehearsal_MMDD.json 直连 preopen_auction.py，凡「前日技术选票 + 晚间联播风口 + 今早09:25主力抢筹」
    三者共振的标的，自动加挂最高等级『★★★ 皇牌着重·联播风口+昨选抢筹』与价格着重号！

客观公开新闻催化与技术形态交叉统计，新闻仅作产业线索、不等于短期业绩兑现，不构成任何买卖建议。
"""
import collections
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import date_utils as DU
import battle_plan_daily as BPD
import buy_point_engine as BP
import build_sw_industry as BSW

THEME_INDUSTRY_KEYWORDS = {
    '粮食安全·种植': ('种植', '农产品', '农化', '农业', '林业', '农牧', '养殖', '饲料', '种子', '渔业', '农林牧渔'),
    '消费·进口·外贸': ('零售', '贸易', '食品', '电商', '连锁', '饮料', '乳品', '调味', '商贸', '商业百货', '物资外贸', '跨境'),
    '电力·供暖·能源保供': ('电力', '火电', '水电', '核电', '热力', '燃气', '供水供气', '煤炭', '焦炭', '公用事业'),
    '油气·油运': ('油气', '石油', '炼化', '油服', '航运', '港口', '石化'),
    '基建·交通': ('基础建设', '基建', '铁路', '公路', '水泥', '普钢', '钢铁', '专业工程', '房屋建设', '工程咨询', '轨交', '工程机械', '建筑装饰'),
    '船舶·海洋经济': ('航海装备', '船舶', '航运', '港口', '海洋'),
    '半导体·算力·AI': ('半导体', '芯片', '集成电路', 'IT服务', '通信设备', '电子化学品', '元件', '计算机', '软件', '消费电子', '光学光电子', '电子信息', '电子器件'),
    '光伏·风电·储能': ('光伏', '风电', '电池', '电网设备', '电源设备', '能源金属', '储能', '电力设备', '发电设备', '电器行业'),
    '医药·医保': ('制药', '化学制药', '中药', '医疗器械', '生物制品', '医药', '医疗服务', '生物制药'),
    '国防·航空·航天': ('航空装备', '军工', '航天装备', '地面兵装', '国防', '飞机制造'),
    '地产·城市更新': ('房地产', '装修建材', '家居', '家具', '物业', '开发区'),
    '金融·资本市场': ('银行', '证券', '保险', '多元金融', '金融'),
    '汽车·智能网联': ('乘用车', '商用车', '汽车', '摩托车'),
    '文旅·影视': ('旅游', '景区', '影视', '院线', '酒店', '餐饮', '数字媒体', '传媒', '教育', '电视广播'),
    '环保·生态·双碳': ('环境治理', '环保', '水务', '固废'),
    '科技自立·专精特新': ('半导体', '专用设备', '通用设备', '自动化设备', '机器人', '机械设备', '机械行业', '仪器仪表', '软件开发'),
    '家电·家居': ('白色家电', '黑色家电', '小家电', '厨卫电器', '家电', '家居', '照明设备'),
    '纺织·轻工出口': ('纺织', '服装', '家纺', '包装', '印刷', '造纸', '文娱用品', '轻工'),
    '有色金属·关键矿产': ('工业金属', '贵金属', '小金属', '能源金属', '金属新材料', '稀土', '有色', '冶钢', '特钢'),
    '通信·数字基础设施': ('通信设备', '通信服务', '通信', '光通信', 'IT服务', '元件'),
}


def clean_code(c):
    s = str(c or '').strip().lower()
    return s[2:] if s.startswith(('sh', 'sz', 'bj')) else s


def industry_matches_theme(ind_name, theme_name):
    if not ind_name:
        return False
    kws = THEME_INDUSTRY_KEYWORDS.get(theme_name) or ()
    return any(k in ind_name for k in kws)


def locate_latest_trade_day():
    d_tr, mm_tr = DU.latest_date_across(
        ['battle_plan', 'greentrend', 'all_picks_3080', 'daily_review'], directory=HERE
    )
    if d_tr:
        return d_tr, mm_tr
    td = DU.bj_today_str('%Y-%m-%d')
    return td, DU.mmdd_of(td)


def load_news_episodes_since(trade_d, max_d=None):
    all_nc = DU.list_dated_jsons('news_chain', min_date='2026-11-03', max_date=max_d, directory=HERE)
    eps = []
    for d_str, mm, fp in all_nc:
        if d_str >= trade_d:
            try:
                obj = json.load(open(fp, encoding='utf-8'))
                obj['_date_norm'] = d_str
                obj['_mmdd'] = mm
                eps.append(obj)
            except Exception:
                pass
    is_fallback = False
    if not eps and all_nc:
        d_str, mm, fp = all_nc[-1]
        try:
            obj = json.load(open(fp, encoding='utf-8'))
            obj['_date_norm'] = d_str
            obj['_mmdd'] = mm
            eps.append(obj)
            is_fallback = True
        except Exception:
            pass
    return eps, is_fallback


def aggregate_episodes(episodes):
    themes_agg = collections.OrderedDict()
    timeline_news = []

    for ep in episodes:
        ep_d = ep.get('_date_norm') or DU.normalize_date_str(ep.get('date')) or ''
        news_by_no = {int(n['no']): n for n in (ep.get('news') or []) if n.get('no') is not None}

        for r in (ep.get('news') or []):
            if r.get('themes') and not r.get('intl'):
                timeline_news.append({
                    'date': ep_d, 'no': r.get('no'),
                    'text': r.get('text', ''), 'themes': r.get('themes') or [],
                })

        for th in (ep.get('themes') or []):
            tname = th.get('theme')
            if not tname:
                continue
            slot = themes_agg.setdefault(tname, {
                'theme': tname, 'ep_dates': [], 'headlines': [],
                'industries': set(), 'leaders_map': collections.OrderedDict(),
                'member_codes': set(),
            })
            if ep_d and ep_d not in slot['ep_dates']:
                slot['ep_dates'].append(ep_d)
            for ind in (th.get('industries') or []):
                slot['industries'].add(ind)
            for no in (th.get('news_no') or []):
                n_item = news_by_no.get(int(no))
                if n_item:
                    hl = '[%s #%d] %s' % (ep_d[5:] if len(ep_d) >= 10 else ep_d, int(no), n_item.get('text', ''))
                    if hl not in slot['headlines']:
                        slot['headlines'].append(hl)
            for s in (th.get('top') or []):
                c = clean_code(s.get('code'))
                if c:
                    slot['member_codes'].add(c)
                    if c not in slot['leaders_map']:
                        slot['leaders_map'][c] = {
                            'code': c, 'name': s.get('name', c),
                            'board': s.get('board', '主板'), 'hy': s.get('hy', ''),
                            'chg': s.get('chg'), 'mktcap_yi': s.get('mktcap_yi'),
                            'amt_yi': s.get('amt_yi'),
                        }
            for s in (th.get('elastic_3080') or []):
                c = clean_code(s.get('code'))
                if c:
                    slot['member_codes'].add(c)
            for c_raw in (th.get('mainboard_codes') or []):
                c = clean_code(c_raw)
                if c:
                    slot['member_codes'].add(c)

    out_themes = []
    for tname, info in sorted(
        themes_agg.items(),
        key=lambda kv: (-len(kv[1]['ep_dates']), -len(kv[1]['headlines']))
    ):
        leaders = sorted(info['leaders_map'].values(), key=lambda x: -(x.get('mktcap_yi') or 0))
        mb_leaders = [x for x in leaders if x.get('board') == '主板']
        top_leaders = (mb_leaders + [x for x in leaders if x.get('board') != '主板'])[:3]
        out_themes.append({
            'theme': tname, 'ep_dates': info['ep_dates'], 'ep_count': len(info['ep_dates']),
            'headlines': info['headlines'], 'industries': sorted(info['industries'])[:6],
            'leaders': top_leaders, 'member_codes': info['member_codes'],
        })
    return out_themes, timeline_news


def ensure_battle_plan_loaded(trade_d, trade_mmdd):
    bp_fn = 'battle_plan_%s.json' % trade_mmdd
    if not os.path.exists(bp_fn):
        subprocess.run([sys.executable, os.path.join(HERE, 'battle_plan_daily.py'), '--date=' + trade_d], cwd=HERE)
    if os.path.exists(bp_fn):
        return json.load(open(bp_fn, encoding='utf-8'))
    return None


def build_three_scenarios(pick, leader_names):
    bp = pick.get('bp') or {}
    buy_rng = bp.get('buy_range_str', '参考5日线')
    chase_px = bp.get('chase_max')
    stop_px = bp.get('stop_px')
    ldr_str = ' / '.join(leader_names[:2]) if leader_names else '同板块前排中军'
    is_atk = (pick.get('track') == 'ATTACK')

    if is_atk:
        s_strong = ('09:25 高开 +1.2%%~+5.8%% 且竞价额占昨≥3.8%%(或倍量)，同时中军【%s】红盘不跳水 → 属「联播催化+资金抢筹共振」，看分时均线承接参与' % ldr_str)
    else:
        s_strong = ('09:25 温和开在 +0.5%%~+3.0%% 且中军【%s】红盘护航 → 不必追高急拉，观察早盘回踩 %s 企稳低吸' % (ldr_str, buy_rng))

    s_flat = ('09:25 平开或微绿分歧(-1.5%%~+0.8%%)且未破防守位 %s → 利好未透支高开溢价，挂三锚买点【%s】等分时下探低吸'
              % (('%.2f' % stop_px) if stop_px else 'MA20', buy_rng))

    s_abort = ('09:25 直接低开 <-2.0%%(利好不涨反跌＝潜伏盘兑现出货) 或 顶超追高红线 %s / 一字封死 → 放弃排单/撤单观望，防高开低走大面'
               % (('>%.2f' % chase_px) if chase_px else '>+6.5%'))

    return {'strong': s_strong, 'flat': s_flat, 'abort': s_abort}


def load_fallback_3080_candidates(trade_d, trade_mmdd, existing_syms, sw_cache):
    ap_fn = 'all_picks_3080_%s.json' % trade_mmdd
    if not os.path.exists(ap_fn):
        return []
    rows = json.load(open(ap_fn, encoding='utf-8')).get('rows') or []
    need_bp = [r['symbol'] for r in rows if r['symbol'] not in existing_syms and not r.get('bp')]
    bp_extra = BP.compute_for_symbols(need_bp, run_d=trade_d) if need_bp else {}
    out = []
    for r in rows:
        s = r['symbol']
        if s in existing_syms or (r.get('chg') or 0) >= 9.75:
            continue
        bpo = r.get('bp') or bp_extra.get(s)
        if not bpo:
            continue
        is_atk = any(k in ' '.join(r.get('labels') or []) for k in ('⑤', '⑥', '放量'))
        out.append({
            'symbol': s, 'code': s[2:], 'name': r['name'],
            'mktcap_yi': r.get('mktcap_yi'), 'in_3080': True, 'amount_yi': r.get('amount_yi') or 0.0,
            'close': r.get('cur') or bpo['c0'], 'chg': r.get('chg') or 0.0,
            'industry': sw_cache.get(s) or '—', 'hot_rank': 1,
            'n_families': len(r.get('labels') or []), 'labels': r.get('labels') or [],
            'track': 'ATTACK' if is_atk else 'DEFENSE',
            'track_label': '⚔️ 早盘竞价进攻轨' if is_atk else '🛡️ 三锚低吸防守轨',
            'auc_rule': ('09:25高开 +1.0%%~+5.5%% 且竞价占昨≥4%%参与；低开<-1.5%%放弃' if is_atk
                         else ('09:25不破防守位 %.2f 即有效；高开>+3.0%%不追' % bpo['stop_px'])),
            'intra_rule': '盘中依托 %s 低吸承接' % bpo['buy_range_str'],
            'env_w3': r.get('env_cur_w') or r.get('w3'), 'zt_rate_hist': r.get('z1'),
            'touch_130': ((r.get('dna') or {}).get('count')) or 1,
            'bp': bpo, 'score': 82.0,
        })
    return out


def main():
    arg_d = None
    for a in sys.argv[1:]:
        if a.startswith('--date='):
            arg_d = DU.resolve_mmdd(a.split('=', 1)[1])
        elif not a.startswith('--'):
            arg_d = DU.resolve_mmdd(a)

    trade_d, trade_mmdd = locate_latest_trade_day()
    bp_payload = ensure_battle_plan_loaded(trade_d, trade_mmdd)
    if not bp_payload:
        print('[rehearsal] 尚未找到基准收盘选票数据，跳过盘前预演。', flush=True)
        return

    episodes, is_fallback = load_news_episodes_since(trade_d, max_d=arg_d)
    agg_themes, timeline_news = aggregate_episodes(episodes)

    ep_dates = sorted({ep.get('_date_norm') for ep in episodes if ep.get('_date_norm')})
    latest_news_d = ep_dates[-1] if ep_dates else trade_d
    latest_news_mmdd = DU.mmdd_of(latest_news_d)
    is_weekend_multi = (len(ep_dates) >= 2) or (latest_news_d > trade_d)
    next_session_lbl = '下周一' if is_weekend_multi else '明日'
    ep_span = ('%s ~ %s' % (ep_dates[0][5:], ep_dates[-1][5:])) if len(ep_dates) >= 2 else (ep_dates[0] if ep_dates else '待播报')

    sw_cache = BSW.load_cache()
    if 'base_picks' not in bp_payload:
        bp_payload['base_picks'] = [dict(x) for x in (bp_payload.get('picks') or []) if not x.get('promoted_by_news')]
    base_picks = [dict(x) for x in (bp_payload.get('base_picks') or [])]
    base_sym_set = {x['symbol'] for x in base_picks}
    qual_pool = [dict(x) for x in (bp_payload.get('qualified_pool') or [])]
    if not qual_pool:
        qual_pool = load_fallback_3080_candidates(trade_d, trade_mmdd, base_sym_set, sw_cache)

    # V3.7 晚间联播唤醒近 10 日留存老票：若前期洗盘老票恰逢当晚《新闻联播》催化，允许提拔回流进明日作战卡！
    inc_fn = 'incubation_%s.json' % trade_mmdd
    if os.path.exists(inc_fn):
        try:
            q_seen = {x['symbol'] for x in qual_pool} | set(base_sym_set)
            for ir in (json.load(open(inc_fn, encoding='utf-8')).get('active_pool') or []):
                if ir['symbol'] in q_seen or not ir.get('bp'):
                    continue
                q_seen.add(ir['symbol'])
                ibp = ir['bp']
                qual_pool.append({
                    'symbol': ir['symbol'], 'code': ir['code'], 'name': ir['name'],
                    'mktcap_yi': ir.get('mktcap_yi'), 'in_3080': ir.get('in_3080', True),
                    'amount_yi': ir.get('amount_yi') or 0.0,
                    'close': ir['close'], 'chg': ir['chg'],
                    'industry': ir.get('industry') or sw_cache.get(ir['symbol'], '—'),
                    'hot_rank': 1, 'n_families': 2,
                    'labels': ['📺老票%d日迎联播唤醒' % ir['age_days']] + (ir.get('seed_tags') or [])[:2],
                    'track': 'DEFENSE', 'track_label': '🛡️ 三锚低吸防守轨',
                    'auc_rule': '09:25不破防守位 %.2f 即有效；看同主题中军风向，高开>+3.5%%不追' % ibp['stop_px'],
                    'intra_rule': '老票迎晚间催化，盘中依托 %s 低吸承接' % ibp['buy_range_str'],
                    'env_w3': None, 'zt_rate_hist': None, 'touch_130': 2,
                    'bp': ibp, 'score': round(float(ir.get('score') or 78.0), 1),
                    'awakened_old_pick': True,
                })
        except Exception:
            pass

    for x in base_picks + qual_pool:
        x.pop('news_themes', None)
        x.pop('promoted_by_news', None)

    def match_stock_themes(item):
        code = clean_code(item.get('code') or item.get('symbol'))
        ind = item.get('industry') or sw_cache.get(item.get('symbol', '')) or ''
        return [th['theme'] for th in agg_themes
                if code in th['member_codes'] or industry_matches_theme(ind, th['theme'])]

    theme_leaders_lookup = {
        th['theme']: [('%s(%s)' % (l['name'], l['code'])) for l in th['leaders'][:2]]
        for th in agg_themes
    }
    theme_ep_cnt = {th['theme']: th['ep_count'] for th in agg_themes}

    upgraded_picks = []
    dual_resonance_list = []

    for p in base_picks:
        m_themes = match_stock_themes(p)
        if m_themes:
            p['news_themes'] = m_themes
            p['promoted_by_news'] = False
            ldrs = []
            for mt in m_themes:
                for l_nm in theme_leaders_lookup.get(mt, []):
                    if l_nm not in ldrs:
                        ldrs.append(l_nm)
            scens = build_three_scenarios(p, ldrs)
            dual_resonance_list.append({**p, 'role_tag': '★★★ 作战卡×联播双共振', 'guard_leaders': ldrs, 'scenarios': scens})
        upgraded_picks.append(p)

    emo = bp_payload.get('emotion') or {}
    promo_quota = 1 if emo.get('phase_code') == 'DEFENSE' else 3
    promoted_cnt = 0
    ind_promo_cnt = collections.Counter(x.get('industry') for x in upgraded_picks if x.get('industry') not in (None, '', '—'))
    seen_all = set(base_sym_set)
    for cand in qual_pool:
        if cand['symbol'] in seen_all:
            continue
        m_themes = match_stock_themes(cand)
        if not m_themes:
            continue
        seen_all.add(cand['symbol'])
        cand['news_themes'] = m_themes
        cand['promoted_by_news'] = True
        ldrs = []
        for mt in m_themes:
            for l_nm in theme_leaders_lookup.get(mt, []):
                if l_nm not in ldrs:
                    ldrs.append(l_nm)
        scens = build_three_scenarios(cand, ldrs)
        c_ind = cand.get('industry') or ''
        can_promo = (promoted_cnt < promo_quota) and (c_ind in ('', '—') or ind_promo_cnt[c_ind] < 2)
        dual_item = {
            **cand,
            'role_tag': ('★★ 晚间联播提拔进卡' if can_promo else '★ 选票池联播共振观察'),
            'guard_leaders': ldrs,
            'scenarios': scens,
        }
        dual_resonance_list.append(dual_item)
        if can_promo:
            upgraded_picks.append(cand)
            if c_ind not in ('', '—'):
                ind_promo_cnt[c_ind] += 1
            promoted_cnt += 1

    upgraded_picks.sort(key=lambda r: (
        0 if r.get('news_themes') else 1,
        -max([theme_ep_cnt.get(t, 1) for t in (r.get('news_themes') or [''])], default=0),
        0 if not r.get('promoted_by_news') else 1,
        -(r.get('score') or 0),
    ))

    for th in agg_themes:
        th['matched_pioneers'] = [x for x in dual_resonance_list if th['theme'] in (x.get('news_themes') or [])]

    rehearsal_html_fn = '盘前催化预演_%s.html' % trade_mmdd
    reh_meta = {
        'updated_at': DU.bj_now().strftime('%Y-%m-%d %H:%M'),
        'trade_date': trade_d,
        'latest_news_date': latest_news_d,
        'ep_dates': ep_dates,
        'ep_span': ep_span + ('（暂借上期预演）' if is_fallback else ''),
        'n_episodes': len(ep_dates),
        'n_themes': len(agg_themes),
        'n_dual_resonance': len(dual_resonance_list),
        'n_promoted': promoted_cnt,
        'next_session_lbl': next_session_lbl,
        'rehearsal_html': rehearsal_html_fn,
    }
    bp_payload['picks'] = upgraded_picks
    bp_payload['selected_count'] = len(upgraded_picks)
    bp_payload['rehearsal_meta'] = reh_meta
    json.dump(bp_payload, open('battle_plan_%s.json' % trade_mmdd, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    open('明日作战卡_%s.html' % trade_mmdd, 'w', encoding='utf-8').write(BPD.render_standalone_html(bp_payload))

    catalyzed_code_map = {
        clean_code(x['code']): {
            'name': x['name'],
            'themes': x.get('news_themes') or [],
            'role_tag': x['role_tag'],
            'guard_leaders': x.get('guard_leaders') or [],
        }
        for x in dual_resonance_list
    }
    reh_json_payload = {
        'date': trade_d,
        'latest_news_date': latest_news_d,
        'meta': reh_meta,
        'catalyzed_map': catalyzed_code_map,
        'dual_resonance': dual_resonance_list,
        'themes': [{k: v for k, v in th.items() if k != 'member_codes'} for th in agg_themes],
        'timeline_news': timeline_news,
    }
    json.dump(reh_json_payload, open('rehearsal_%s.json' % trade_mmdd, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

    html_content = render_rehearsal_html(bp_payload, reh_meta, dual_resonance_list, agg_themes, is_fallback)
    open(rehearsal_html_fn, 'w', encoding='utf-8').write(html_content)
    if latest_news_mmdd and latest_news_mmdd != trade_mmdd:
        open('盘前催化预演_%s.html' % latest_news_mmdd, 'w', encoding='utf-8').write(html_content)
        json.dump(reh_json_payload, open('rehearsal_%s.json' % latest_news_mmdd, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

    print('[rehearsal] 已生成 %s | 聚合联播 %d 期(%s) | 催化主题 %d 个 | 政策×形态双共振 %d 只(提拔进卡 %d 只)'
          % (rehearsal_html_fn, len(ep_dates), ep_span, len(agg_themes), len(dual_resonance_list), promoted_cnt), flush=True)


def render_rehearsal_html(bp_payload, meta, dual_list, agg_themes, is_fallback):
    emo = bp_payload.get('emotion') or {}
    nxt = meta['next_session_lbl']
    fb_warn = (
        '<div class="fb-note">💡 提示：当晚 19:00《新闻联播》尚未发布，当前暂按最近一期已入库联播做盘前沙盘推演；每晚北京时间 20:40 云端将自动拉取最新一期并覆盖刷新本页。</div>'
        if is_fallback else ''
    )

    kpis = ''.join([
        '<div class="kpi"><div class="kv">%d 期</div><div class="kt">聚合《新闻联播》(%s)</div></div>' % (meta['n_episodes'], meta['ep_span']),
        '<div class="kpi"><div class="kv">%d 个</div><div class="kt">命中国内产业链风口</div></div>' % meta['n_themes'],
        '<div class="kpi"><div class="kv" style="color:#b91c1c">%d 只</div><div class="kt">📺政策×技术形态双共振</div></div>' % meta['n_dual_resonance'],
        '<div class="kpi"><div class="kv">%s</div><div class="kt">%s参考总仓位(%s)</div></div>'
        % (emo.get('pos_guide', '—').split('（')[0], nxt, emo.get('phase', '')),
    ])

    d_rows = []
    for idx, r in enumerate(dual_list, 1):
        bp = r.get('bp') or {}
        sc = r.get('scenarios') or {}
        trk_cls = 'trk-atk' if r.get('track') == 'ATTACK' else 'trk-def'
        role_cls = 'role-top' if '★★★' in r['role_tag'] else ('role-prom' if '★★' in r['role_tag'] else 'role-obs')
        th_badges = ' '.join('<span class="th-chip">📺%s</span>' % t for t in (r.get('news_themes') or []))
        ldr_txt = '、'.join(r.get('guard_leaders') or []) or '看同行业大票风向'
        zt_s = ('前板均 %.2f' % bp['zt_avg']) if bp.get('zt_avg') else '无近期板'
        res_b = '<span class="res-anc">★双锚共振</span> ' if bp.get('is_resonance') else ''

        ph_c = emo.get('phase_code', 'ATTACK')
        tplan = BP.calc_trade_plan(bp, entry_px=None, phase_code=ph_c, is_core=True) if bp else None
        s_pos = (tplan or {}).get('single_pos') or ('≤10% 轻仓' if ph_c == 'DEFENSE' else '20%~25% 主仓')
        tp_rng = (tplan or {}).get('tp_range_str') or '—'
        cut_d2 = (tplan or {}).get('d2_cut_px') or (bp.get('stop_px') or 0)

        d_rows.append(
            '<tr>'
            '<td><b>%d</b></td>'
            '<td class="tl"><span class="%s">%s</span><br>'
            '<b>%s</b> <span class="mono">%s</span> · <b>%.1f亿</b> (%s)</td>'
            '<td class="tl">%s<br><span class="sub">护航中军：%s</span></td>'
            '<td><span class="%s">%s</span><br><span class="pos-emp">● 单票 %s ●</span><br><span class="sub">%s</span></td>'
            '<td class="bp-cell tl">'
            '<div style="margin-bottom:4px">%s<span class="buy-box">【买】%s</span> <span class="sub">(%s)</span> · <span class="nc-box">🚫不追&gt;%.2f</span></div>'
            '<div style="margin-bottom:4px"><span class="tp-box">【止盈】%s (+4%%~6%%/封板留)</span></div>'
            '<div><span class="sl-box">【止损】D2&lt;%.2f(-3%%) · 防守%.2f</span> <span class="sub">MA5 %.2f·%s</span></div>'
            '</td>'
            '<td class="tl scen-cell">'
            '<div class="sc-a"><b>🟢 竞价强抢：</b>%s</div>'
            '<div class="sc-b"><b>🔵 平开/分歧：</b>%s</div>'
            '<div class="sc-c"><b>🔴 证伪/放弃：</b>%s</div>'
            '</td></tr>'
            % (
                idx, role_cls, r['role_tag'],
                r['name'], r['code'], r.get('mktcap_yi') or 0, r.get('industry', '—'),
                th_badges, ldr_txt,
                trk_cls, r.get('track_label', ''), s_pos, ' + '.join((r.get('labels') or [])[:3]),
                res_b, bp.get('buy_range_str', '—'), bp.get('buy_pct_str', ''), bp.get('chase_max') or 0,
                tp_rng, cut_d2, bp.get('stop_px') or 0, bp.get('ma5_next') or 0, zt_s,
                sc.get('strong', ''), sc.get('flat', ''), sc.get('abort', ''),
            )
        )
    if not d_rows:
        d_rows.append(
            '<tr><td colspan="6" style="padding:22px;color:#64748b;text-align:center">'
            '本期《新闻联播》催化的产业链方向中，本系收盘技术选票池暂无形态同步达标的 30-80 亿个股（不强行凑票；可重点观察下方模块二的行业容量中军早盘风向，或按首页纯技术作战卡低吸执行）。</td></tr>'
        )

    th_cards = []
    for th in agg_themes:
        multi_tag = (' <span class="multi-ep">🔥连续 %d 晚联播提及</span>' % th['ep_count']) if th['ep_count'] >= 2 else ''
        hls = ''.join('<li>%s</li>' % h for h in th['headlines'][:4])
        ldrs = ''.join(
            '<span class="ldr-pill">🏛️ <b>%s</b>(%s) · %.0f亿 · <em class="%s">%s</em></span>'
            % (l['name'], l['code'], l.get('mktcap_yi') or 0,
               'up' if (l.get('chg') or 0) > 0 else 'down',
               ('%+.2f%%' % l['chg']) if isinstance(l.get('chg'), (int, float)) else '—')
            for l in th['leaders']
        ) or '<span class="sub">暂无公开市值龙头</span>'

        pios = th.get('matched_pioneers') or []
        if pios:
            pio_html = ''.join(
                '<div class="pio-row">🎯 <b>%s</b>(%s · %.1f亿) ｜ 形态：%s ｜ 买点：<b>%s</b>（不追&gt;%.2f）</div>'
                % (p['name'], p['code'], p.get('mktcap_yi') or 0,
                   '+'.join((p.get('labels') or [])[:2]),
                   (p.get('bp') or {}).get('buy_range_str', '—'),
                   (p.get('bp') or {}).get('chase_max') or 0)
                for p in pios
            )
        else:
            pio_html = '<div class="pio-empty">○ 本系收盘技术池在该主题暂无形态达标股（次日 09:25 若该板块出现「★今开实时符模型」抢筹股，早盘竞价榜将自动捕获）</div>'

        th_cards.append(
            '<div class="th-box">'
            '<div class="th-hd"><div><b>📺 %s</b>%s</div><span class="sub">映射细分：%s</span></div>'
            '<ul class="th-hl">%s</ul>'
            '<div class="th-split">'
            '<div class="th-col"><div class="col-tit">1. 板块容量中军（09:25 看它定风向，不做追高标的）</div>%s</div>'
            '<div class="th-col"><div class="col-tit">2. 本系技术池命中的 30-80 亿弹性先锋（作战主看）</div>%s</div>'
            '</div></div>'
            % (th['theme'], multi_tag, '、'.join(th['industries']) or '综合', hls, ldrs, pio_html)
        )
    if not th_cards:
        th_cards.append('<div class="pio-empty" style="padding:18px">本期《新闻联播》以宏观外事或常规会议为主，未识别到直接对应的 A 股二级行业催化主题。</div>')

    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>新闻联播风口 × %(nxt)s盘前催化预演 · 基准日 %(tdate)s</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f3f6fb;color:#1e293b;padding:20px;line-height:1.55}
.wrap{max-width:1340px;margin:0 auto}
header{background:linear-gradient(135deg,#1e1b4b,#312e81,#4c1d95);color:#fff;border-radius:16px;padding:24px 28px;margin-bottom:16px}
header h1{font-size:22px;margin-bottom:6px}header .sub{color:#ddd6fe;font-size:13px}
.fb-note{background:#fffbeb;border:1px solid #fde68a;color:#92400e;padding:11px 16px;border-radius:10px;margin-bottom:14px;font-size:12.5px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:18px}
.kpi{background:#fff;border-radius:12px;padding:15px;text-align:center;box-shadow:0 2px 10px rgba(15,23,42,.05)}
.kpi .kv{font-size:22px;font-weight:800;color:#312e81}.kpi .kt{font-size:12px;color:#64748b;margin-top:4px}
.card{background:#fff;border-radius:14px;padding:22px;box-shadow:0 3px 14px rgba(15,23,42,.06);margin-bottom:18px}
.card h2{font-size:16.5px;color:#0f172a;margin-bottom:8px;display:flex;align-items:center;gap:8px}
.card h2::before{content:"";width:4px;height:18px;background:#6d28d9;border-radius:2px}
.meta{font-size:12.5px;color:#64748b;margin-bottom:14px}
.table-scroll{overflow-x:auto}
table{width:100%%;border-collapse:collapse;font-size:12.5px}
th,td{padding:10px 9px;border-bottom:1px solid #eef2f6;text-align:center;vertical-align:middle}
th{background:#f8fafc;color:#334155;font-weight:700;white-space:nowrap}
td.tl{text-align:left}
.bp-cell{background:#fffbeb;white-space:nowrap;border-left:3px solid #f59e0b}
.pos-emp{display:inline-block;margin:3px 0;background:linear-gradient(135deg,#dc2626,#991b1b);color:#fff;padding:2px 7px;border-radius:5px;font-weight:800;font-size:11px}
.buy-box{display:inline-block;background:#fef2f2;color:#b91c1c;border:1.5px solid #ef4444;padding:1px 6px;border-radius:4px;font-weight:900;font-size:12px}
.nc-box{display:inline-block;background:#fee2e2;color:#991b1b;padding:1px 5px;border-radius:4px;font-weight:700;font-size:10.5px}
.tp-box{display:inline-block;background:#fff1f2;color:#be123c;border:1px solid #fda4af;padding:1px 6px;border-radius:4px;font-weight:800;font-size:11.5px}
.sl-box{display:inline-block;background:#ecfdf5;color:#047857;border:1px solid #6ee7b7;padding:1px 6px;border-radius:4px;font-weight:800;font-size:11px}
.scen-cell{min-width:340px;font-size:12px;line-height:1.55}
.sc-a{color:#166534;margin-bottom:3px}.sc-b{color:#1e40af;margin-bottom:3px}.sc-c{color:#991b1b}
.mono{font-family:monospace;color:#64748b}.sub{color:#64748b;font-size:11px}
.role-top{display:inline-block;background:#dc2626;color:#fff;padding:2px 7px;border-radius:5px;font-size:11px;font-weight:800;margin-bottom:3px}
.role-prom{display:inline-block;background:#7c3aed;color:#fff;padding:2px 7px;border-radius:5px;font-size:11px;font-weight:700;margin-bottom:3px}
.role-obs{display:inline-block;background:#e0e7ff;color:#3730a3;padding:2px 7px;border-radius:5px;font-size:11px;font-weight:600;margin-bottom:3px}
.th-chip{display:inline-block;background:#fef3c7;color:#92400e;border:1px solid #fde68a;padding:2px 7px;border-radius:5px;font-size:11.5px;font-weight:700;margin:1px 2px}
.trk-atk{display:inline-block;background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;padding:2px 7px;border-radius:5px;font-weight:700;font-size:11px}
.trk-def{display:inline-block;background:#eff6ff;color:#1d4ed8;border:1px solid #bfdbfe;padding:2px 7px;border-radius:5px;font-weight:700;font-size:11px}
.res-anc{background:#dc2626;color:#fff;padding:1px 5px;border-radius:4px;font-size:10.5px;font-weight:700}
.th-box{border:1px solid #e2e8f0;border-radius:12px;padding:15px 18px;margin-bottom:14px;background:#fafcff}
.th-hd{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:8px;font-size:14.5px;color:#1e1b4b}
.multi-ep{background:#fee2e2;color:#b91c1c;font-size:11px;padding:2px 7px;border-radius:6px;font-weight:700;margin-left:6px}
.th-hl{margin:0 0 10px 18px;font-size:12.5px;color:#334155}
.th-split{display:grid;grid-template-columns:1fr 1.35fr;gap:14px}
.th-col{background:#fff;border:1px solid #eef2f6;border-radius:9px;padding:10px 13px}
.col-tit{font-size:11.5px;font-weight:700;color:#64748b;margin-bottom:6px}
.ldr-pill{display:inline-block;background:#f8fafc;border:1px solid #e2e8f0;padding:3px 8px;border-radius:6px;font-size:12px;margin:2px 4px 2px 0}
.ldr-pill em{font-style:normal;font-weight:700}
.pio-row{font-size:12.5px;padding:4px 0;border-bottom:1px dashed #f1f5f9;color:#0f172a}
.pio-row:last-child{border-bottom:0}
.pio-empty{font-size:12px;color:#94a3b8}
.up{color:#c0392b;font-weight:700}.down{color:#15803d;font-weight:700}
footer{text-align:center;color:#94a3b8;font-size:12px;margin-top:16px}
@media(max-width:820px){body{padding:10px}.kpis{grid-template-columns:repeat(2,1fr)}.th-split{grid-template-columns:1fr}}
</style></head><body><div class="wrap">
<header>
  <h1>📺《新闻联播》产业链风口 × %(nxt)s盘前催化预演（技术基准日 %(tdate)s）</h1>
  <div class="sub">常态化每日/周末 20:42 自动运行 · 交叉比对「晚间政策风口 + 收盘净化技术选票 + 三锚买点 + 次日 09:25 集合竞价三剧本」· 直连次日 09:25 抢筹着重榜</div>
</header>
%(fb_warn)s
<div class="kpis">%(kpis)s</div>

<div class="card">
  <h2>一、政策风口 × 技术形态「双共振」%(nxt)s重点预演清单（附 09:25 三剧本推演）</h2>
  <div class="meta">筛选纪律：绝不单凭一条新闻盲目买无技术结构的冷门股——下表仅收录<b>「既通过本系技术形态/涨停基因漏斗、又恰逢今晚（或本周末）《新闻联播》产业催化」</b>的双共振标的；其中前排 1~3 只晚间催化股已自动提拔同步进首页第一屏《实战浓缩作战卡》。</div>
  <div class="table-scroll"><table>
    <thead><tr>
      <th>#</th><th>双共振等级 / 标的</th><th>命中联播风口 & 护航中军</th><th>分轨 & ★着重仓位</th>
      <th>🎯 着重买卖点 (买区 / S2止盈价 / 止损价)</th><th>%(nxt)s 09:25 集合竞价三套推演剧本</th>
    </tr></thead>
    <tbody>%(d_rows)s</tbody>
  </table></div>
</div>

<div class="card">
  <h2>二、本期/本周末《新闻联播》催化主题全景沙盘（🏛️容量中军定风向 vs 🎯30-80亿形态先锋做弹性）</h2>
  <div class="meta">实战用法：%(nxt)s早盘 09:25~09:35 先瞄左列「容量中军」是否红盘放量护航（确认资金认不认该条新闻），一旦中军表态向好，重点从右列已带三锚买点的「30-80 亿技术先锋」中按纪律出手。</div>
  %(th_cards)s
</div>

<footer>客观公开新闻催化与技术形态交叉统计 · 新闻传导至业绩存在周期，盘前预演不构成任何个股买卖建议</footer>
</div></body></html>""" % dict(
        nxt=nxt, tdate=meta['trade_date'], fb_warn=fb_warn, kpis=kpis,
        d_rows=''.join(d_rows), th_cards=''.join(th_cards),
    )


if __name__ == '__main__':
    main()
