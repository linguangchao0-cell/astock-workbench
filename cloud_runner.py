# -*- coding: utf-8 -*-
"""GitHub Actions 云端统一编排器（cloud_runner.py · V3.5 双闹钟准点保障版）。

严格准点保障机制：
  1) 错峰双闹钟双保险 + 容器内秒级读秒卡点：
     - 09:25 竞价：08:33 首班提前 52 分钟预热 + 09:07 次班兜底 -> 精准卡点 09:25:12 抓取推送；
     - 14:30 尾盘：13:47 首班提前 43 分钟预热 + 14:11 次班兜底 -> 精准卡点 14:30:05 先抓 14:30 实时K线，再跑孵化/潜力/持仓；
     - 15:05 收盘：14:41 首班提前预热 + 15:03 次班兜底 -> 精准卡点 15:03:30 等深市收盘竞价落定后跑全套选股与作战卡；
     - 20:40 联播：20:17 首班提前预热 + 20:41 次班兜底 -> 精准卡点 20:40:00 抓联播、跑盘前预演与持仓政策共振。
  2) 跨分支实时防重锁（already_ran_fresh_today）：
     同时检测主分支最新 JSON 与刚刚克隆的 _gh_pages 站点 HTML，一旦首班已准点发布今日报表，次班兜底闹钟 1 秒静默退出，绝不重复推送。
"""
import glob
import json
import os
import subprocess
import sys
import time
import urllib.request

import date_utils as DU

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)

CRON_MODE_MAP = {
    # V3.5 双闹钟错峰预热（首班提前 22~52 分钟预热卡点 + 次班兜底防丢包）
    '48 23 * * 0-4': 'auction',     # 北京时间 07:48 洪峰前首班预热(UTC 23:48避开零点拥堵) -> 09:25:12 卡点抓竞价
    '33 0 * * 1-5': 'auction',      # 北京时间 08:33 二班备份
    '7 1 * * 1-5':  'auction',      # 北京时间 09:07 次班兜底
    '37 0 * * 1-5': 'auction',
    '12 3 * * 1-5': 'noon',
    '47 5 * * 1-5': 'intraday_zt',  # 北京时间 13:47 首班预热 -> 14:30:05 卡点跑尾盘潜力+孵化+持仓
    '11 6 * * 1-5': 'intraday_zt',  # 北京时间 14:11 次班兜底
    '41 6 * * 1-5': 'close_all',    # 北京时间 14:41 首班预热 -> 15:03:30 卡点跑收盘全套+作战卡+持仓
    '3 7 * * 1-5':  'close_all',    # 北京时间 15:03 次班兜底
    '43 6 * * 1-5': 'close_all',
    '17 12 * * *':  'news',         # 北京时间 20:17 首班预热 -> 20:40:00 卡点跑新闻联播+盘前预演+持仓
    '41 12 * * *':  'news',         # 北京时间 20:41 次班兜底
    '18 12 * * *':  'news',
    # 旧版兼容
    '18 1 * * 1-5': 'auction',
    '32 3 * * 1-5': 'noon',
    '28 6 * * 1-5': 'intraday_zt',
    '5 7 * * 1-5':  'close_all',
    '40 12 * * *':  'news',
}


def is_a_share_trading_day(bj_dt):
    if bj_dt.weekday() >= 5:
        return False
    ymd = bj_dt.strftime('%Y%m%d')
    for _ in range(3):
        try:
            req = urllib.request.Request('https://qt.gtimg.cn/q=sh000001',
                                         headers={'User-Agent': 'Mozilla/5.0'})
            raw = urllib.request.urlopen(req, timeout=10).read().decode('gbk', 'ignore')
            if '="' in raw:
                f = raw.split('="')[1].split('~')
                if len(f) > 30 and f[30][:8].isdigit():
                    if f[30][:8] == ymd:
                        return True
                    if bj_dt.hour * 60 + bj_dt.minute >= 9 * 60 + 20:
                        return False
        except Exception:
            time.sleep(1.5)
    return True


def wait_until_bj_time(target_h, target_m, target_s=0, max_wait_sec=6600):
    """精准读秒等待至目标北京时间（最长覆盖 90 分钟提前预热窗口）。"""
    waited = 0
    while waited < max_wait_sec:
        now = DU.bj_now()
        cur_sec = now.hour * 3600 + now.minute * 60 + now.second
        tgt_sec = target_h * 3600 + target_m * 60 + target_s
        diff = tgt_sec - cur_sec
        if diff <= 0 or diff > max_wait_sec:
            return
        slp = min(diff, 15 if diff > 30 else 1)
        if waited == 0 or diff <= 10 or waited % 60 < 15:
            print('[wait] 当前北京时间 %s，距目标 %02d:%02d:%02d 剩 %ds...'
                  % (now.strftime('%H:%M:%S'), target_h, target_m, target_s, diff), flush=True)
        time.sleep(slp)
        waited += slp


def already_ran_fresh_today(json_prefix, html_prefix=None, site_dir=None, min_after_hm=None):
    """双闹钟防重锁：检查主分支 JSON 或实时克隆的 _gh_pages 站点中是否已在目标时点后生成过今日报表。"""
    now = DU.bj_now()
    today_d = now.strftime('%Y-%m-%d')
    tag = DU.mmdd_of(today_d)

    # 1) 检查主分支 JSON
    jfn = os.path.join(HERE, '%s_%s.json' % (json_prefix, tag))
    if os.path.exists(jfn):
        try:
            d = json.load(open(jfn, encoding='utf-8'))
            d_val = DU.normalize_date_str(d.get('date') or d.get('today'))
            if d_val == today_d and (time.time() - os.path.getmtime(jfn) < 2700):
                if (d.get('n') or 0) > 0 or d.get('groups') or d.get('picks') or d.get('themes') is not None:
                    return True
        except Exception:
            pass

    # 2) 检查 Step 2 实时克隆的 _gh_pages 静态站点（防排队期间首班刚推送到 gh-pages）
    if html_prefix and site_dir and os.path.isdir(site_dir):
        hfn = os.path.join(site_dir, '%s_%s.html' % (html_prefix, tag))
        if os.path.exists(hfn) and os.path.getsize(hfn) > 800:
            try:
                txt = open(hfn, encoding='utf-8', errors='ignore').read(4000)
                if today_d in txt or (today_d.replace('-', '') in txt):
                    if min_after_hm is None or (now.hour * 60 + now.minute >= min_after_hm):
                        # 对 14:30 vs 15:05 同名涨停潜力表不混用，仅在同窗口内判重
                        return True
            except Exception:
                pass
    return False


def run_py(cmd_args, env_extra=None, timeout=2400):
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    t0 = time.time()
    print('\n>>> [%s] 执行: python3 %s' % (DU.bj_now().strftime('%H:%M:%S'), ' '.join(cmd_args)), flush=True)
    rc = subprocess.run([sys.executable] + cmd_args, cwd=HERE, env=env, timeout=timeout)
    print('<<< [%s] 完成: %s (rc=%d, 耗时%.1fs)'
          % (DU.bj_now().strftime('%H:%M:%S'), cmd_args[0], rc.returncode, time.time() - t0), flush=True)
    return rc.returncode


def warm_hq_cache_from_pool():
    try:
        import greentrend_screen as G1
        if not os.path.exists('today_bar.json'):
            return
        tb = json.load(open('today_bar.json', encoding='utf-8'))
        d_str = tb.get('date')
        if not d_str:
            return
        cache_fn = 'hq_cache_%s.json' % d_str.replace('-', '')
        pool = G1.get_all_pool()
        if len(pool) < 2000:
            return
        m = {}
        for sym, r in pool.items():
            m[sym] = {
                'name': r.get('name', ''),
                'trade': float(r['trade']) if r.get('trade') not in (None, '') else None,
                'prev': float(r['settlement']) if r.get('settlement') not in (None, '') else None,
                'open': float(r['open']) if r.get('open') not in (None, '') else None,
                'high': float(r['high']) if r.get('high') not in (None, '') else None,
                'low': float(r['low']) if r.get('low') not in (None, '') else None,
                'chg': float(r['changepercent']) if r.get('changepercent') not in (None, '') else None,
                'amount_yi': round(float(r['amount']) / 1e8, 2) if r.get('amount') else None,
                'mktcap_yi': round(float(r['mktcap']) / 1e4, 1) if r.get('mktcap') else None,
                'turn': float(r['turnoverratio']) if r.get('turnoverratio') not in (None, '') else None,
            }
        json.dump(m, open(cache_fn, 'w', encoding='utf-8'), ensure_ascii=False)
        print('[cache] 已刷新当日全市场行情缓存 %s (%d 只)' % (cache_fn, len(m)), flush=True)
    except Exception as e:
        print('[cache] 预存 hq_cache 跳过:', e, flush=True)


def cleanup_temp_and_prune_snapshots():
    if os.path.exists('today_bar.json'):
        try:
            os.remove('today_bar.json')
        except Exception:
            pass
    for pref, keep_n in (('daily_review', 5), ('pick_daily_track', 5), ('auction_snap', 10), ('incubation', 12), ('holdings_plan', 6), ('battle_review', 6), ('volume_surge_sz', 15), ('missed_zt_attr', 8)):
        items = DU.list_dated_jsons(pref, directory=HERE)
        if len(items) > keep_n:
            for _d, _mm, fp in items[:-keep_n]:
                try:
                    os.remove(fp)
                    print('[prune] 清理旧快照副本:', os.path.basename(fp))
                except Exception:
                    pass


def infer_mode_by_clock(now_dt):
    if now_dt.weekday() >= 5:
        return 'news'
    hm = now_dt.hour * 60 + now_dt.minute
    if 7 * 60 + 35 <= hm <= 10 * 60 + 15:
        return 'auction'
    if 10 * 60 + 45 <= hm <= 13 * 60 + 15:
        return 'noon'
    if 13 * 60 + 30 <= hm <= 14 * 60 + 38:
        return 'intraday_zt'
    if 14 * 60 + 39 <= hm <= 18 * 60 + 30:
        return 'close_all'
    return 'news'


def resolve_mode():
    mode = 'auto'
    site_dir = HERE
    for a in sys.argv[1:]:
        if a.startswith('--mode='):
            mode = a.split('=', 1)[1].strip()
        elif a.startswith('--site-dir='):
            site_dir = a.split('=', 1)[1].strip()

    event_name = os.environ.get('GITHUB_EVENT_NAME', '')
    cron_expr = (os.environ.get('GITHUB_CRON') or '').strip()
    if event_name == 'schedule':
        mode = CRON_MODE_MAP.get(cron_expr) or infer_mode_by_clock(DU.bj_now())
        return mode, site_dir, True

    has_history = bool(glob.glob(os.path.join(HERE, 'daily_review_*.json')))
    if mode == 'auto':
        if not has_history:
            print('[auto] 检测到仓库尚无 daily_review 历史胜率底座，自动切换为 init_backfill！', flush=True)
            return 'init_backfill', site_dir, False
        if not os.path.exists(os.path.join(HERE, 't1_auction_bt.json')) or not os.path.exists(os.path.join(HERE, 'buy_points_bt.json')):
            return 'close_and_news', site_dir, False
        now = DU.bj_now()
        if now.weekday() >= 5:
            return 'news', site_dir, False
        hm = now.hour * 60 + now.minute
        if 7 * 60 + 35 <= hm <= 9 * 60 + 35:
            return 'auction', site_dir, False
        if 10 * 60 + 50 <= hm <= 13 * 60 + 15:
            return 'noon', site_dir, False
        if 13 * 60 + 30 <= hm <= 14 * 60 + 38:
            return 'intraday_zt', site_dir, False
        return 'close_and_news', site_dir, False

    return mode, site_dir, False


def main():
    mode, site_dir, is_scheduled = resolve_mode()
    now = DU.bj_now()
    print('==========================================================')
    print('  A股选股云端作战舱 V4.1 · 模式=%s | 北京时间=%s | 定时=%s'
          % (mode, now.strftime('%Y-%m-%d %H:%M:%S'), is_scheduled))
    print('==========================================================', flush=True)

    if mode != 'init_backfill' and not glob.glob(os.path.join(HERE, 'daily_review_*.json')):
        run_py(['backfill_history.py', '--days=35'])
        run_py(['t1_auction_backtest.py'])
        run_py(['buy_point_engine.py'])
        run_py(['incubation_tracker.py'])
        run_py(['missed_zt_attribution.py'])
        run_py(['battle_plan_daily.py'])
        run_py(['battle_review_tracker.py'])
        if glob.glob(os.path.join(HERE, 'news_chain_*.json')):
            run_py(['premarket_rehearsal.py'])
        run_py(['holdings_monitor.py'])
        cleanup_temp_and_prune_snapshots()
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode == 'init_backfill':
        run_py(['backfill_history.py', '--days=35'])
        run_py(['t1_auction_backtest.py'])
        run_py(['buy_point_engine.py'])
        run_py(['incubation_tracker.py'])
        run_py(['missed_zt_attribution.py'])
        run_py(['battle_plan_daily.py'])
        run_py(['battle_review_tracker.py'])
        if glob.glob(os.path.join(HERE, 'news_chain_*.json')):
            run_py(['premarket_rehearsal.py'])
        run_py(['holdings_monitor.py'])
        cleanup_temp_and_prune_snapshots()
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode == 'auction':
        hm = now.hour * 60 + now.minute
        if is_scheduled or (now.weekday() < 5 and 7 * 60 + 35 <= hm <= 9 * 60 + 25):
            if is_scheduled and already_ran_fresh_today('竞价分析', '竞价分析', site_dir, 9 * 60 + 25):
                print('[skip] 今日 09:25 集合竞价已由首班预热通道准点完成，次班兜底自动跳过。')
                return
            wait_until_bj_time(9, 25, 12, max_wait_sec=6600)
            if not is_a_share_trading_day(DU.bj_now()):
                print('[skip] 今日为法定节假日休市，跳过 09:26 集合竞价分析。')
                return
            if is_scheduled and already_ran_fresh_today('竞价分析', '竞价分析', site_dir, 9 * 60 + 25):
                print('[skip] 今日 09:25 集合竞价已由首班通道完成，跳过重复推送。')
                return
            run_py(['preopen_auction.py'])
        else:
            extra = [] if (now.weekday() < 5 and 9 * 60 + 25 <= hm <= 15 * 60 + 5) else ['--allow-stale']
            run_py(['preopen_auction.py'] + extra)
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode == 'noon':
        hm = now.hour * 60 + now.minute
        if is_scheduled or (now.weekday() < 5 and 10 * 60 + 50 <= hm <= 11 * 60 + 31):
            wait_until_bj_time(11, 31, 15, max_wait_sec=3600)
            if not is_a_share_trading_day(DU.bj_now()):
                print('[skip] 今日休市，跳过 11:32 午盘流水线。')
                return
        run_py(['run_noon_pipeline.py'])
        cleanup_temp_and_prune_snapshots()
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode == 'intraday_zt':
        hm = now.hour * 60 + now.minute
        if is_scheduled or (now.weekday() < 5 and 13 * 60 + 35 <= hm <= 14 * 60 + 30):
            if is_scheduled and already_ran_fresh_today('涨停潜力', '涨停潜力', site_dir, 14 * 60 + 30):
                print('[skip] 今日 14:30 尾盘任务已由首班预热通道完成，次班兜底自动跳过。')
                return
            wait_until_bj_time(14, 30, 5, max_wait_sec=5400)
            if not is_a_share_trading_day(DU.bj_now()):
                print('[skip] 今日休市，跳过 14:30 尾盘任务。')
                return
            if is_scheduled and already_ran_fresh_today('涨停潜力', '涨停潜力', site_dir, 14 * 60 + 30):
                print('[skip] 今日 14:30 尾盘任务已由首班通道完成，跳过重复推送。')
                return
        # 先统一抓取 14:30 全市场实时行情快照，确保孵化池、潜力表与持仓诊断全部使用最新 14:30 价格！
        run_py(['fetch_today_bars.py'])
        warm_hq_cache_from_pool()
        run_py(['incubation_tracker.py'])
        run_py(['limit_up_predict.py'])
        run_py(['holdings_monitor.py'])
        cleanup_temp_and_prune_snapshots()
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode in ('close_all', 'close_and_news'):
        hm = now.hour * 60 + now.minute
        if is_scheduled or (now.weekday() < 5 and 14 * 60 + 38 <= hm <= 15 * 60 + 3):
            if is_scheduled and already_ran_fresh_today('battle_plan', '明日作战卡', site_dir, 15 * 60 + 3):
                print('[skip] 今日 15:05 收盘全套流水线已由首班通道完成，次班兜底自动跳过。')
                return
            wait_until_bj_time(15, 3, 30, max_wait_sec=4500)
            if not is_a_share_trading_day(DU.bj_now()):
                print('[skip] 今日休市，跳过 15:05 收盘全套流水线。')
                return
            if is_scheduled and already_ran_fresh_today('battle_plan', '明日作战卡', site_dir, 15 * 60 + 3):
                print('[skip] 今日 15:05 收盘全套流水线已由首班通道完成，跳过重复推送。')
                return
        run_py(['run_close_pipeline.py'])
        warm_hq_cache_from_pool()
        run_py(['high_win_screen.py'])
        run_py(['volume_surge_sh_daily.py'])
        run_py(['winner_pool_daily.py'])
        run_py(['limit_up_predict.py'])
        run_py(['all_picks_3080.py'])
        run_py(['pick_daily_track.py'])
        run_py(['t1_auction_backtest.py'])
        run_py(['buy_point_engine.py'])
        run_py(['cross_overlap_daily.py'])
        run_py(['incubation_tracker.py'])
        run_py(['missed_zt_attribution.py'])
        run_py(['battle_plan_daily.py'])
        run_py(['battle_review_tracker.py'])
        if mode == 'close_and_news':
            run_py(['news_chain.py'])
            run_py(['premarket_rehearsal.py'])
        elif glob.glob(os.path.join(HERE, 'news_chain_*.json')):
            run_py(['premarket_rehearsal.py'])
        run_py(['holdings_monitor.py'])
        cleanup_temp_and_prune_snapshots()
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode in ('news', 'rehearsal'):
        hm = now.hour * 60 + now.minute
        if is_scheduled and (20 * 60 <= hm <= 20 * 60 + 40):
            wait_until_bj_time(20, 40, 0, max_wait_sec=3600)
        if is_scheduled and already_ran_fresh_today('news_chain', '新闻联播产业链', site_dir, 20 * 60 + 39):
            print('[skip] 今晚 20:40 新闻联播与盘前预演已由首班通道完成，次班兜底自动跳过。')
            return
        run_py(['news_chain.py'])
        run_py(['premarket_rehearsal.py'])
        run_py(['holdings_monitor.py'])
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    raise SystemExit('未知运行模式: %r' % mode)


if __name__ == '__main__':
    main()
