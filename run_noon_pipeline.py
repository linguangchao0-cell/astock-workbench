# -*- coding: utf-8 -*-
"""午盘流水线：抓当日半日快照 → 并行跑全部选股/统计 → 生成午盘总表。
用法：python3 run_noon_pipeline.py
说明：新浪日K接口盘中不返回当日bar，所以先用 fetch_today_bars.py 抓盘中快照，
      再由 noon_inject 把「今日半日K」接到各脚本日K序列末尾（各脚本的等待逻辑因此立即就绪）。
      复盘（daily_review）不在午盘跑，沿用上一交易日收盘口径。
"""
import subprocess, sys, os, time, json
import date_utils as DU

HERE = os.path.dirname(os.path.abspath(__file__))
HEAVY = ["greentrend_screen.py", "longgreen_screen.py",
         "wave_descent_daily_screen.py", "oversold_watch.py",
         "platform_pullback_screen.py",
         "dormant_burst_screen.py", "consolidation9_screen.py",
         "near_zero_screen.py"]
LIGHT = ["daily_limitup.py", "first_zt_pullback_screen.py"]


def snapshot():
    t = time.time()
    rc = subprocess.run([sys.executable, os.path.join(HERE, "fetch_today_bars.py")],
                        cwd=HERE, timeout=300)
    print("[snap] rc=%s 用时%.0fs" % (rc.returncode, time.time() - t), flush=True)
    if rc.returncode != 0:
        print("[FATAL] 半日快照失败，终止", flush=True)
        sys.exit(1)
    d = json.load(open(os.path.join(HERE, "today_bar.json"), encoding="utf-8"))
    bj_today = DU.bj_today_str('%Y-%m-%d')
    is_sched = (os.environ.get('GITHUB_EVENT_NAME') == 'schedule') and ('--allow-latest' not in sys.argv)
    if d.get('date') != bj_today:
        if is_sched:
            print("[SKIP] 定时触发但快照日期(%s)非今日(%s)，判定休市退出" % (d.get('date'), bj_today), flush=True)
            sys.exit(0)
        print("[INFO] 当前为非开盘时段/节假日，自动采用最近已收盘交易日快照: %s" % d.get('date'), flush=True)
    print("[snap] 就绪 %d 只 快照时间 %s" % (d.get('n', 0), d.get('tick')), flush=True)


def main():
    t0 = time.time()
    snapshot()
    snap_d = json.load(open(os.path.join(HERE, "today_bar.json"), encoding="utf-8"))["date"]
    DU.archive_stale_mmdd_files(snap_d, directory=HERE)

    procs = {}
    for s in HEAVY + LIGHT:
        log = open(os.path.join(HERE, "noon_" + s.replace(".py", ".log")), "w")
        p = subprocess.Popen([sys.executable, os.path.join(HERE, s)],
                             cwd=HERE, stdout=log, stderr=subprocess.STDOUT)
        procs[s] = p
        print("[start] %s pid=%s" % (s, p.pid), flush=True)

    failed = []
    for s, p in procs.items():
        rc = p.wait()
        if rc != 0:
            failed.append(s)
        print("[done] %s rc=%s 累计%.0fs" % (s, rc, time.time() - t0), flush=True)
    if failed:
        print("[WARN] 失败任务: %s（总表仍生成）" % failed, flush=True)

    t6 = time.time()
    r6 = subprocess.run([sys.executable, os.path.join(HERE, "reversal_screen.py"),
                         snap_d.replace("-", "")], cwd=HERE, timeout=240)
    print(f"[rev6] reversal_screen rc={r6.returncode} 用时{time.time() - t6:.0f}s", flush=True)

    mmdd = snap_d.replace("-", "")[4:]
    env = dict(os.environ, NOON="1")
    rc = subprocess.run([sys.executable, os.path.join(HERE, "gen_daily_all.py"), mmdd],
                        cwd=HERE, env=env, timeout=300)
    print("[summary] 午盘总表 rc=%s" % rc.returncode, flush=True)
    print("午盘流水线结束，总耗时 %.0f 秒" % (time.time() - t0), flush=True)


if __name__ == "__main__":
    main()
