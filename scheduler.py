# -*- coding: utf-8 -*-
"""A股技术形态选股作战舱 V3.6 · Mac 本地常驻守护定时调度器（scheduler.py）。

与 GitHub 云端 cloud_runner.py 完全对齐的四节点全链路调度：
  1) 09:25（精准卡点 09:25:12）：全主板四通道集合竞价抢筹 + 指数竞价量比雷达 + 手头持仓实时开盘报警；
  2) 14:30（精准卡点 14:30:05）：抓取 14:30 全市场实时行情 -> 近6日孵化缩量蹲坑池 + 14:30涨停潜力表 + 持仓尾盘诊断；
  3) 15:04（深市收盘竞价落定后）：收盘全套模型 + 埋伏/沪放量/高胜率/潜力/30-80亿/逐日跟踪 + T+1回测 & 三锚买点校准
     + 交叉重合 + 近6日三踢孵化 + 明日实战浓缩作战卡 + 手头持仓明日走势预警 + 刷新总导航与推送；
  4) 20:40（每日含周末三晚累加）：央视《新闻联播》产业链 -> 下一交易日盘前催化预演 -> 持仓政策共振 -> 刷新总导航与推送。

用法：
  python3 scheduler.py                    # 启动常驻定时守护进程
  python3 scheduler.py --list             # 查看全部定时任务时间表
  python3 scheduler.py --run-now auction  # 立即手动触发某项任务 (auction / zt_intra / close / news / noon)
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

import date_utils as DU
import cloud_runner as CR

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
LOG_DIR = os.path.join(HERE, 'logs')
os.makedirs(LOG_DIR, exist_ok=True)
STATE_FN = os.path.join(LOG_DIR, 'scheduler_state.json')

# (任务ID, 触发时分 HH:MM, 精准秒数, 仅交易日?, 脚本序列, 中文说明)
JOBS = [
    ('auction', '09:25', 12, True, [
        ['preopen_auction.py'],
        ['nightly_links.py'],
    ], '09:25:12 全主板集合竞价抢筹 + 指数雷达 + 持仓实时预警'),

    ('zt_intra', '14:30', 5, True, [
        ['fetch_today_bars.py'],
        ['incubation_tracker.py'],
        ['limit_up_predict.py'],
        ['holdings_monitor.py'],
        ['nightly_links.py'],
    ], '14:30:05 尾盘缩量蹲坑孵化 + 盘中涨停潜力 + 持仓尾盘预警'),

    ('close', '15:04', 0, True, [
        ['run_close_pipeline.py'],
        ['high_win_screen.py'],
        ['volume_surge_sh_daily.py'],
        ['winner_pool_daily.py'],
        ['limit_up_predict.py'],
        ['all_picks_3080.py'],
        ['pick_daily_track.py'],
        ['t1_auction_backtest.py'],
        ['buy_point_engine.py'],
        ['cross_overlap_daily.py'],
        ['incubation_tracker.py'],
        ['missed_zt_attribution.py'],
        ['battle_plan_daily.py'],
        ['battle_review_tracker.py'],
        ['holdings_monitor.py'],
        ['nightly_links.py'],
    ], '15:04 收盘全套模型 + 6日孵化清池 + 明日浓缩作战卡 + 持仓五态预警'),

    ('news', '20:40', 0, False, [
        ['news_chain.py'],
        ['premarket_rehearsal.py'],
        ['holdings_monitor.py'],
        ['nightly_links.py'],
    ], '20:40 新闻联播产业链 × 下一交易日盘前预演(含周末三晚累加)'),

    ('noon', '11:32', 0, True, [
        ['run_noon_pipeline.py'],
        ['nightly_links.py'],
    ], '11:32 午盘半日总表（默认仅手动 --run-now noon 时调用）'),
]

AUTO_JOB_IDS = {'auction', 'zt_intra', 'close', 'news'}


def load_state():
    if os.path.exists(STATE_FN):
        try:
            return json.load(open(STATE_FN, encoding='utf-8'))
        except Exception:
            return {}
    return {}


def save_state(st):
    json.dump(st, open(STATE_FN, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def execute_job(job_id, cmds, desc):
    now_str = DU.bj_now().strftime('%Y-%m-%d %H:%M:%S')
    day_tag = DU.bj_now().strftime('%Y%m%d')
    log_path = os.path.join(LOG_DIR, '%s_%s.log' % (day_tag, job_id))
    print('[%s] >>> 启动任务 [%s] %s -> 日志 %s' % (now_str, job_id, desc, log_path), flush=True)
    with open(log_path, 'a', encoding='utf-8') as lf:
        lf.write('\n===== [%s] %s =====\n' % (now_str, desc))
        lf.flush()
        for cmd in cmds:
            t0 = time.time()
            rc = subprocess.run([sys.executable] + cmd, cwd=HERE, stdout=lf, stderr=subprocess.STDOUT)
            if cmd[0] in ('fetch_today_bars.py', 'run_close_pipeline.py'):
                CR.warm_hq_cache_from_pool()
            print('[%s]     完成 %s (rc=%d, %.1fs)'
                  % (DU.bj_now().strftime('%H:%M:%S'), ' '.join(cmd), rc.returncode, time.time() - t0),
                  flush=True)
    CR.cleanup_temp_and_prune_snapshots()


def print_jobs():
    print('=== A股实战浓缩作战舱 V3.6 · Mac 定时任务清单（北京时间 Asia/Shanghai）===')
    for jid, hhmm, sec, td_only, _cmds, desc in JOBS:
        mode_tag = ('交易日自动' if td_only else '每日自动  ') if jid in AUTO_JOB_IDS else '手动按需  '
        print('  %-10s  %s:%02d  [%s]  %s' % (jid, hhmm, sec, mode_tag, desc))


def main():
    if '--list' in sys.argv:
        print_jobs()
        return
    if '--run-now' in sys.argv:
        idx = sys.argv.index('--run-now')
        target_id = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else ''
        for jid, _hhmm, _sec, _td_only, cmds, desc in JOBS:
            if jid == target_id:
                execute_job(jid, cmds, desc)
                return
        print('未找到任务 ID: %r，可选任务见 --list' % target_id)
        sys.exit(1)

    print_jobs()
    print('\n[%s] Mac 本地守护进程已启动，正在秒级监听北京时间定时队列...' % DU.bj_now().strftime('%Y-%m-%d %H:%M:%S'), flush=True)
    state = load_state()

    while True:
        now = DU.bj_now()
        today_str = now.strftime('%Y-%m-%d')
        cur_sec = now.hour * 3600 + now.minute * 60 + now.second
        done_today = set(state.get(today_str, []))

        for jid, hhmm, sec, td_only, cmds, desc in JOBS:
            if jid not in AUTO_JOB_IDS or jid in done_today:
                continue
            jh, jm = int(hhmm[:2]), int(hhmm[3:5])
            tgt_sec = jh * 3600 + jm * 60 + sec
            if tgt_sec <= cur_sec <= tgt_sec + 720:
                if td_only and not CR.is_a_share_trading_day(now):
                    print('[%s] 今日非 A 股交易日，跳过 [%s] %s' % (now.strftime('%H:%M:%S'), jid, desc), flush=True)
                    done_today.add(jid)
                    state[today_str] = sorted(done_today)
                    save_state(state)
                    continue
                done_today.add(jid)
                state = {k: v for k, v in state.items() if k >= today_str}
                state[today_str] = sorted(done_today)
                save_state(state)
                execute_job(jid, cmds, desc)

        time.sleep(3)


if __name__ == '__main__':
    main()
