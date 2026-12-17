# -*- coding: utf-8 -*-
"""收盘流水线编排：抓收盘快照 → 并行跑全部选股/统计 → 复盘 → 生成统一收盘总表。
用法：python3 run_close_pipeline.py

说明：新浪日K接口在收盘后短时间（约 15:30 前）仍不返回当日bar，直接轮询日K会空等。
      这里改为先抓一次全市场收盘快照（hs_a 分页，ticktime≈15:00），由 noon_inject 把
      「当日收盘K」接到各脚本日K序列末尾，各脚本的等待逻辑与复盘日期判断因此立即就绪。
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
        print("[FATAL] 收盘快照失败，终止", flush=True)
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
        log = open(os.path.join(HERE, "pipeline_" + s.replace(".py", ".log")), "w")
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

    t_rv = time.time()
    rcr = subprocess.run([sys.executable, os.path.join(HERE, "daily_review.py")],
                         cwd=HERE, timeout=1800)
    print("[review] daily_review rc=%s 用时%.0fs" % (rcr.returncode, time.time() - t_rv), flush=True)

    subprocess.run([sys.executable, os.path.join(HERE, "buy_point_engine.py"), "--calibrate-only", "--date=" + snap_d], cwd=HERE, timeout=600)
    mmdd = snap_d.replace("-", "")[4:]
    rc = subprocess.run([sys.executable, os.path.join(HERE, "gen_daily_all.py"), mmdd],
                        cwd=HERE, timeout=420)
    print("[summary] gen_daily_all rc=%s" % rc.returncode, flush=True)
    print("收盘流水线结束，总耗时 %.0f 分钟" % ((time.time() - t0) / 60), flush=True)


if __name__ == "__main__":
    main()
