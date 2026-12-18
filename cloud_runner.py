# -*- coding: utf-8 -*-
"""GitHub Actions 云端统一编排器（cloud_runner.py · 错峰预热与秒级卡点防延迟版）。

解决 GitHub Actions 免费定时任务（schedule cron）常见的 20~40 分钟排队延迟问题：
  1) 错峰提前预热 + 内部精准读秒：盘前竞价提前在 08:37 错峰唤醒、尾盘潜力提前在 13:47 错峰唤醒，
     容器提前就绪并在内部逐秒等待至 09:25:12 / 14:30:05 立即抓数推送；
  2) 兼容外部高优 API 秒级唤醒（如 cron-job.org 调 workflow_dispatch）：在盘前 08:30~09:25 收到 API 触发时，
     同样自动读秒至 09:25:12 抓实盘竞价，走 GitHub 实时优先队列（通常 10 秒内启动）；
  3) 防重复推送：若外部 API 与内部定时同时开启，检测到当日窗口刚跑完会自动跳过重复推送。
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
    # 新版：错峰提前预热 cron（避开 :00 / :15 / :30 全球整点拥堵）
    '37 0 * * 1-5': 'auction',      # 北京时间 08:37 预热 -> 09:25:12 秒抓集合竞价
    '12 3 * * 1-5': 'noon',         # 北京时间 11:12 预热 -> 11:31:15 跑午盘总表
    '47 5 * * 1-5': 'intraday_zt',  # 北京时间 13:47 预热 -> 14:30:05 跑盘中涨停潜力
    '43 6 * * 1-5': 'close_all',    # 北京时间 14:43 预热 -> 15:03:30 跑收盘全套流水线
    '18 12 * * *':  'news',         # 北京时间 20:18 预热 -> 20:40:00 跑新闻联播产业链
    # 兼容旧版 cron
    '18 1 * * 1-5': 'auction',
    '32 3 * * 1-5': 'noon',
    '28 6 * * 1-5': 'intraday_zt',
    '5 7 * * 1-5':  'close_all',
    '40 12 * * *':  'news',
}


def is_a_share_trading_day(bj_dt):
    """通过腾讯实时 sh000001 行情时间戳判定今日是否真实开市（剔除周末及法定节假日）。"""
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


def wait_until_bj_time(target_h, target_m, target_s=0, max_wait_sec=4500):
    """若容器提前唤醒，精准读秒等待至目标北京时间（默认最长可等 75 分钟，覆盖提前预热窗口）。"""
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


def already_ran_fresh_today(prefix, within_sec=1800):
    """防重复推送：若当日目标报告已在最近 30 分钟内由外部高优 API 生成过，定时队列到达时直接跳过。"""
    today_d = DU.bj_today_str('%Y-%m-%d')
    tag = DU.mmdd_of(today_d)
    fn = os.path.join(HERE, '%s_%s.json' % (prefix, tag))
    if not os.path.exists(fn):
        return False
    try:
        d = json.load(open(fn, encoding='utf-8'))
        if d.get('date') == today_d and (time.time() - os.path.getmtime(fn) < within_sec):
            if (d.get('n') or 0) > 0 or d.get('groups'):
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
        if os.path.exists(cache_fn) and os.path.getsize(cache_fn) > 10000:
            return
        pool = G1.get_all_pool()
        if len(pool) < 2000:
            return
        m = {}
        for sym, r in pool.items():
            m[sym] = {
                'name': r.get('name', ''),
                'trade': float(r['trade']) if r.get('trade') not in (None, '') else None,
                'chg': float(r['changepercent']) if r.get('changepercent') not in (None, '') else None,
                'amount_yi': round(float(r['amount']) / 1e8, 2) if r.get('amount') else None,
                'mktcap_yi': round(float(r['mktcap']) / 1e4, 1) if r.get('mktcap') else None,
                'turn': float(r['turnoverratio']) if r.get('turnoverratio') not in (None, '') else None,
            }
        json.dump(m, open(cache_fn, 'w', encoding='utf-8'), ensure_ascii=False)
        print('[cache] 已生成当日全市场行情缓存 %s (%d 只)' % (cache_fn, len(m)), flush=True)
    except Exception as e:
        print('[cache] 预存 hq_cache 跳过:', e, flush=True)


def cleanup_temp_and_prune_snapshots():
    if os.path.exists('today_bar.json'):
        try:
            os.remove('today_bar.json')
        except Exception:
            pass
    for pref, keep_n in (('daily_review', 5), ('pick_daily_track', 5), ('auction_snap', 10)):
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
    if 8 * 60 + 15 <= hm <= 10 * 60 + 15:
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
        if 8 * 60 + 20 <= hm <= 9 * 60 + 35:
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
    print('  A股选股云端工作台 · 模式=%s | 北京时间=%s | 定时触发=%s'
          % (mode, now.strftime('%Y-%m-%d %H:%M:%S'), is_scheduled))
    print('==========================================================', flush=True)

    if mode != 'init_backfill' and not glob.glob(os.path.join(HERE, 'daily_review_*.json')):
        run_py(['backfill_history.py', '--days=35'])
        run_py(['t1_auction_backtest.py'])
        run_py(['buy_point_engine.py'])
        run_py(['battle_plan_daily.py'])
        cleanup_temp_and_prune_snapshots()
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode == 'init_backfill':
        run_py(['backfill_history.py', '--days=35'])
        run_py(['t1_auction_backtest.py'])
        run_py(['buy_point_engine.py'])
        run_py(['battle_plan_daily.py'])
        cleanup_temp_and_prune_snapshots()
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode == 'auction':
        hm = now.hour * 60 + now.minute
        # 无论内部定时预热还是盘前 08:20~09:25 通过手动/外部 API 触发，均精准读秒至 09:25:12
        if is_scheduled or (now.weekday() < 5 and 8 * 60 + 20 <= hm <= 9 * 60 + 25):
            wait_until_bj_time(9, 25, 12, max_wait_sec=4500)
            if not is_a_share_trading_day(DU.bj_now()):
                print('[skip] 今日为法定节假日休市，跳过 09:26 集合竞价分析。')
                return
            if is_scheduled and already_ran_fresh_today('竞价分析'):
                print('[skip] 今日集合竞价已由优先通道运行完毕，跳过重复推送。')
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
            wait_until_bj_time(14, 30, 5, max_wait_sec=4500)
            if not is_a_share_trading_day(DU.bj_now()):
                print('[skip] 今日休市，跳过 14:30 盘中涨停潜力表。')
                return
            if is_scheduled and already_ran_fresh_today('涨停潜力'):
                print('[skip] 今日 14:30 涨停潜力表已由优先通道运行完毕，跳过重复推送。')
                return
        run_py(['limit_up_predict.py'])
        cleanup_temp_and_prune_snapshots()
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode in ('close_all', 'close_and_news'):
        hm = now.hour * 60 + now.minute
        if is_scheduled or (now.weekday() < 5 and 14 * 60 + 38 <= hm <= 15 * 60 + 3):
            wait_until_bj_time(15, 3, 30, max_wait_sec=3600)
            if not is_a_share_trading_day(DU.bj_now()):
                print('[skip] 今日休市，跳过 15:05 收盘全套流水线。')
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
        run_py(['battle_plan_daily.py'])
        if mode == 'close_and_news':
            run_py(['news_chain.py'])
        cleanup_temp_and_prune_snapshots()
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode == 'news':
        hm = now.hour * 60 + now.minute
        if is_scheduled or (20 * 60 <= hm <= 20 * 60 + 40):
            wait_until_bj_time(20, 40, 0, max_wait_sec=3600)
        run_py(['news_chain.py'])
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    raise SystemExit('未知运行模式: %r' % mode)


if __name__ == '__main__':
    main()
