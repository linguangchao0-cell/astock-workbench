# -*- coding: utf-8 -*-
"""A股技术形态选股工作台 · Mac 本地守护定时调度器（scheduler.py）。

特性：
  1) 强制使用北京时间（Asia/Shanghai），不受系统时区漂移影响；
  2) 盘面任务（09:26 ~ 17:30）仅在真实 A 股交易日触发（周一至周五 + 实时校验腾讯指数日期剔除法定节假日）；
  3) 20:40 新闻联播产业链梳理每日（含周末）准时触发，并在完成后自动刷新 index.html 总导航；
  4) 所有任务日志写入 logs/ 目录，防止重复触发，支持手动列出状态或立即试跑任意任务。

用法：
  python3 scheduler.py                    # 启动常驻定时守护进程
  python3 scheduler.py --list             # 查看全部定时任务时间表
  python3 scheduler.py --run-now close    # 立即手动触发某项任务
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

import date_utils as DU

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
LOG_DIR = os.path.join(HERE, 'logs')
os.makedirs(LOG_DIR, exist_ok=True)
STATE_FN = os.path.join(LOG_DIR, 'scheduler_state.json')

# (任务ID, 触发时分 HH:MM, 仅交易日?, 脚本与参数列表, 中文说明)
JOBS = [
    ('auction',   '09:26', True,  [['preopen_auction.py']],                          '09:26 集合竞价极速分析'),
    ('noon',      '11:32', True,  [['run_noon_pipeline.py'], ['nightly_links.py']],  '11:32 午盘总表流水线（半日口径）'),
    ('zt_intra',  '14:30', True,  [['limit_up_predict.py'], ['nightly_links.py']],   '14:30 涨停潜力表（盘中尾盘版）'),
    ('close',     '15:05', True,  [['run_close_pipeline.py'], ['nightly_links.py']], '15:05 每日收盘总表统一流水线'),
    ('ambush',    '15:40', True,  [['high_win_screen.py']],                          '15:40 高胜率埋伏名单（七窗口）'),
    ('vol_sh',    '15:50', True,  [['volume_surge_sh_daily.py']],                    '15:50 沪主板 1.3 倍放量（30-80亿）'),
    ('win_pool',  '16:30', True,  [['winner_pool_daily.py']],                        '16:30 高胜率总表（30-80亿）'),
    ('zt_close',  '16:45', True,  [['limit_up_predict.py']],                         '16:45 涨停潜力表（收盘定型版）'),
    ('all_3080',  '17:00', True,  [['all_picks_3080.py'], ['buy_point_engine.py'], ['t1_auction_backtest.py']],                           '17:00 全选票 30-80 亿汇总'),
    ('track',     '17:10', True,  [['pick_daily_track.py']],                         '17:10 选票逐日跟踪'),
    ('overlap',   '17:20', True,  [['cross_overlap_daily.py']],                      '17:20 交叉重合与热门板块汇总'),
    ('portal',    '17:30', True,  [['nightly_links.py']],                            '17:30 晚间报告总导航刷新与推送'),
    ('news',      '20:40', False, [['news_chain.py'], ['premarket_rehearsal.py'], ['holdings_monitor.py'], ['nightly_links.py']],         '20:40 新闻联播产业链梳理（含周末）'),
]

_TRADE_DAY_CACHE = {}


def is_a_share_trading_day(bj_dt):
    """周一至周五通过腾讯实时上证指数时间戳确认今日是否开市（自动过滤春节/国庆等休市日）。"""
    if bj_dt.weekday() >= 5:
        return False
    ymd = bj_dt.strftime('%Y%m%d')
    if _TRADE_DAY_CACHE.get(ymd) is True:
        return True
    try:
        req = urllib.request.Request('https://qt.gtimg.cn/q=sh000001',
                                     headers={'User-Agent': 'Mozilla/5.0'})
        raw = urllib.request.urlopen(req, timeout=10).read().decode('gbk', 'ignore')
        if '="' in raw:
            f = raw.split('="')[1].split('~')
            if len(f) > 30 and f[30][:8] == ymd:
                _TRADE_DAY_CACHE[ymd] = True
                return True
            if len(f) > 30 and f[30][:8].isdigit() and f[30][:8] != ymd:
                # 09:15 集合竞价启动后仍为旧日期，说明今日为法定节假日休市
                if bj_dt.hour * 60 + bj_dt.minute >= 9 * 60 + 20:
                    return False
    except Exception:
        pass
    # 网络瞬断时工作日默认放行，交由具体脚本校验快照日期
    return True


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
            print('[%s]     完成 %s (rc=%d, %.1fs)'
                  % (DU.bj_now().strftime('%H:%M:%S'), ' '.join(cmd), rc.returncode, time.time() - t0),
                  flush=True)


def print_jobs():
    print('=== A股选股工作台 · 定时任务清单（北京时间 Asia/Shanghai）===')
    for jid, hhmm, td_only, cmds, desc in JOBS:
        scope = '交易日' if td_only else '每日  '
        print('  %-10s  %s  [%s]  %s' % (jid, hhmm, scope, desc))


def main():
    if '--list' in sys.argv:
        print_jobs()
        return
    if '--run-now' in sys.argv:
        idx = sys.argv.index('--run-now')
        target_id = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else ''
        for jid, hhmm, td_only, cmds, desc in JOBS:
            if jid == target_id:
                execute_job(jid, cmds, desc)
                return
        print('未找到任务 ID: %r，可选任务见 --list' % target_id)
        sys.exit(1)

    print_jobs()
    print('\n[%s] 守护进程已启动，正在监听北京时间定时队列...' % DU.bj_now().strftime('%Y-%m-%d %H:%M:%S'), flush=True)
    state = load_state()

    while True:
        now = DU.bj_now()
        today_str = now.strftime('%Y-%m-%d')
        cur_mins = now.hour * 60 + now.minute
        done_today = set(state.get(today_str, []))

        for jid, hhmm, td_only, cmds, desc in JOBS:
            if jid in done_today:
                continue
            jh, jm = int(hhmm[:2]), int(hhmm[3:5])
            j_mins = jh * 60 + jm
            # 允许在触发点后 12 分钟窗口内触发（防止电脑短暂合盖唤醒后漏跑当点任务）
            if j_mins <= cur_mins <= j_mins + 12:
                if td_only and not is_a_share_trading_day(now):
                    print('[%s] 今日非 A 股交易日，跳过 [%s] %s' % (now.strftime('%H:%M:%S'), jid, desc), flush=True)
                    done_today.add(jid)
                    state[today_str] = sorted(done_today)
                    save_state(state)
                    continue
                done_today.add(jid)
                # 只保留最近 7 天状态记录
                state = {k: v for k, v in state.items() if k >= today_str}
                state[today_str] = sorted(done_today)
                save_state(state)
                execute_job(jid, cmds, desc)

        time.sleep(20)


if __name__ == '__main__':
    main()
