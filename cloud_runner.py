# -*- coding: utf-8 -*-
"""GitHub Actions 云端统一编排器（cloud_runner.py）。

职责：
  1) 识别触发来源（定时 schedule cron 或手动 workflow_dispatch），全部换算为北京时间（Asia/Shanghai）；
  2) 首次空仓运行时自动执行 backfill_history.py 回补近 35 个交易日历史选票与滚动胜率底座；
  3) 自动校验 A 股真实开市日（周末与法定节假日静默跳过盘面任务，不报错发红叉邮件）；
  4) 对 09:26 集合竞价与 14:30 盘中任务提供精准读秒等待，抵消 GitHub Actions 队列抖动；
  5) 收盘任务（close_all）一次性顺序跑完 15:05~17:30 全部模型、复盘与汇总表，零 Git 冲突；
  6) 自动清理过期大体积快照，同步静态网页/Excel 到 _gh_pages 并写入 GitHub Actions 运行摘要。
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

# GitHub Actions cron 表达式 -> 确定性运行模式映射（不受排队延迟影响）
CRON_MODE_MAP = {
    '18 1 * * 1-5': 'auction',
    '32 3 * * 1-5': 'noon',
    '28 6 * * 1-5': 'intraday_zt',
    '5 7 * * 1-5':  'close_all',
    '40 12 * * *':  'news',
}


def is_a_share_trading_day(bj_dt):
    """通过腾讯实时 sh000001 行情时间戳判定今日是否真实开市（剔除周末及春节/国庆等节假日）。"""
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


def wait_until_bj_time(target_h, target_m, target_s=0, max_wait_sec=600):
    """若 GitHub Actions 提前唤醒，精准等待至目标北京时间（如 09:25:20）。"""
    waited = 0
    while waited < max_wait_sec:
        now = DU.bj_now()
        cur_sec = now.hour * 3600 + now.minute * 60 + now.second
        tgt_sec = target_h * 3600 + target_m * 60 + target_s
        diff = tgt_sec - cur_sec
        if diff <= 0 or diff > max_wait_sec:
            return
        slp = min(diff, 10)
        print('[wait] 当前北京时间 %s，等待 %ds 至 %02d:%02d:%02d...'
              % (now.strftime('%H:%M:%S'), diff, target_h, target_m, target_s), flush=True)
        time.sleep(slp)
        waited += slp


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
    """收盘流水线后预存一份当日 hq_cache_YYYYMMDD.json，供后续 4 个汇总脚本零请求秒读。"""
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
    """任务完成后移除临时盘中 today_bar.json，并只保留最近 5 份大体积滚动复盘快照以控制 Git 仓库体积。"""
    if os.path.exists('today_bar.json'):
        try:
            os.remove('today_bar.json')
        except Exception:
            pass
    for pref in ('daily_review', 'pick_daily_track'):
        items = DU.list_dated_jsons(pref, directory=HERE)
        if len(items) > 5:
            for _d, _mm, fp in items[:-5]:
                try:
                    os.remove(fp)
                    print('[prune] 清理旧快照副本（最新快照已含全量历史）:', os.path.basename(fp))
                except Exception:
                    pass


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
    if event_name == 'schedule' and cron_expr in CRON_MODE_MAP:
        mode = CRON_MODE_MAP[cron_expr]

    has_history = bool(glob.glob(os.path.join(HERE, 'daily_review_*.json')))
    if mode == 'auto':
        if not has_history:
            print('[auto] 检测到仓库尚无 daily_review 历史胜率底座，自动切换为 init_backfill 初始化回补！', flush=True)
            return 'init_backfill', site_dir, False
        # 若刚上传了今日新增的 T+1 竞价回测或买点锚点升级模块（仓库尚无对应校准库），不论几点/周末均自动跑一遍完整收盘全套报表！
        if not os.path.exists(os.path.join(HERE, 't1_auction_bt.json')) or not os.path.exists(os.path.join(HERE, 'buy_points_bt.json')):
            print('[auto] 检测到新升级的 T+1 竞价套路或买点引擎尚未生成线上报表，自动运行全套收盘刷新！', flush=True)
            return 'close_and_news', site_dir, False
        now = DU.bj_now()
        if now.weekday() >= 5:
            return 'news', site_dir, False
        hm = now.hour * 60 + now.minute
        if 9 * 60 + 15 <= hm <= 9 * 60 + 35:
            return 'auction', site_dir, False
        if 11 * 60 + 25 <= hm <= 13 * 60 + 30:
            return 'noon', site_dir, False
        if 13 * 60 + 31 <= hm <= 14 * 60 + 58:
            return 'intraday_zt', site_dir, False
        return 'close_and_news', site_dir, False

    return mode, site_dir, (event_name == 'schedule')


def main():
    mode, site_dir, is_scheduled = resolve_mode()
    now = DU.bj_now()
    print('==========================================================')
    print('  A股选股云端工作台 · 模式=%s | 北京时间=%s | 定时触发=%s'
          % (mode, now.strftime('%Y-%m-%d %H:%M:%S'), is_scheduled))
    print('==========================================================', flush=True)

    # 若仓库首次运行尚未初始化，任何盘面模式前先自动回补历史胜率底座
    if mode != 'init_backfill' and not glob.glob(os.path.join(HERE, 'daily_review_*.json')):
        print('[bootstrap] 首次运行缺少历史复盘库，先自动执行 35 日历史回补...', flush=True)
        run_py(['backfill_history.py', '--days=35'])
        run_py(['t1_auction_backtest.py'])
        run_py(['buy_point_engine.py'])
        cleanup_temp_and_prune_snapshots()
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode == 'init_backfill':
        run_py(['backfill_history.py', '--days=35'])
        run_py(['t1_auction_backtest.py'])
        run_py(['buy_point_engine.py'])
        cleanup_temp_and_prune_snapshots()
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode == 'auction':
        if is_scheduled:
            wait_until_bj_time(9, 25, 20, max_wait_sec=540)
            if not is_a_share_trading_day(DU.bj_now()):
                print('[skip] 今日为法定节假日休市，跳过 09:26 集合竞价分析。')
                return
            run_py(['preopen_auction.py'])
        else:
            hm = now.hour * 60 + now.minute
            extra = [] if (now.weekday() < 5 and 9 * 60 + 25 <= hm <= 15 * 60 + 5) else ['--allow-stale']
            run_py(['preopen_auction.py'] + extra)
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode == 'noon':
        if is_scheduled and not is_a_share_trading_day(DU.bj_now()):
            print('[skip] 今日休市，跳过 11:32 午盘流水线。')
            return
        run_py(['run_noon_pipeline.py'])
        cleanup_temp_and_prune_snapshots()
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode == 'intraday_zt':
        if is_scheduled:
            wait_until_bj_time(14, 30, 5, max_wait_sec=300)
            if not is_a_share_trading_day(DU.bj_now()):
                print('[skip] 今日休市，跳过 14:30 盘中涨停潜力表。')
                return
        run_py(['limit_up_predict.py'])
        cleanup_temp_and_prune_snapshots()
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode in ('close_all', 'close_and_news'):
        if is_scheduled and not is_a_share_trading_day(DU.bj_now()):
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
        if mode == 'close_and_news':
            run_py(['news_chain.py'])
        cleanup_temp_and_prune_snapshots()
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    if mode == 'news':
        run_py(['news_chain.py'])
        run_py(['nightly_links.py', '--site-dir=%s' % site_dir])
        return

    raise SystemExit('未知运行模式: %r' % mode)


if __name__ == '__main__':
    main()
