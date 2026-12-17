# -*- coding: utf-8 -*-
"""申万行业缓存（sw_industry_cache.json，{symbol: 申万行业名}）。
来源：新浪 F10 板块信息页（vCI_CorpOtherInfo），页面标注「此为申万行业分类」。
提供可复用的 fetch_one / ensure_industry（增量并发），也可单独运行：
    python3 build_sw_industry.py [--date=YYYY-MM-DD]
日期自适应，不写死任何 MMDD；只做数据准备，不改变任何口径。
"""
import glob
import json
import os
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
CACHE = 'sw_industry_cache.json'
PAT = None  # 延迟编译
HEADERS = {'User-Agent': 'Mozilla/5.0'}


def _pat():
    global PAT
    if PAT is None:
        import re
        PAT = re.compile(r'同行业个股.*?<td class="ct"[^>]*>([^<]+)</td>.*?申万行业分类', re.S)
    return PAT


def fetch_one(sym):
    """返回申万行业名；页面无该字段（部分次新股为空）或失败时返回 None。"""
    url = ('https://vip.stock.finance.sina.com.cn/corp/go.php/vCI_CorpOtherInfo/'
           'stockid/%s.phtml' % sym[2:])
    for _ in range(3):
        try:
            raw = urllib.request.urlopen(
                urllib.request.Request(url, headers=HEADERS), timeout=15).read()
            m = _pat().search(raw.decode('gb18030', 'ignore'))
            if m:
                val = m.group(1).strip()
                return val or None
            return None  # 结构存在但行业为空，重试无意义
        except Exception:
            continue
    return None


def load_cache():
    if os.path.exists(CACHE):
        return json.load(open(CACHE, encoding='utf-8'))
    return {}


def ensure_industry(needed, max_workers=8, verbose=True):
    """对 needed 中缓存缺失的 symbol 增量并发拉取，落盘并返回完整缓存 dict。"""
    cache = load_cache()
    todo = sorted(set(needed) - set(cache))
    if verbose:
        print('申万行业：需要 %d | 已缓存 %d | 待拉 %d' % (len(set(needed)), len(cache), len(todo)))
    if not todo:
        return cache
    done = 0
    failed = []
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {ex.submit(fetch_one, s): s for s in todo}
        for fu in as_completed(futs):
            s = futs[fu]
            ind = fu.result()
            done += 1
            if ind:
                cache[s] = ind
            else:
                failed.append(s)
            if done % 40 == 0 or done == len(todo):
                json.dump(cache, open(CACHE, 'w', encoding='utf-8'), ensure_ascii=False)
                if verbose:
                    print('  进度 %d/%d 无行业 %d' % (done, len(todo), len(failed)))
    json.dump(cache, open(CACHE, 'w', encoding='utf-8'), ensure_ascii=False)
    if verbose:
        print('  完成，新增 %d | 公开分类未覆盖 %d' % (len(todo) - len(failed), len(failed)))
    return cache


def needed_symbols(run_d, tag):
    """近 5 个交易日涨停去重 ∪ 当日交叉重合选票（若已生成）。"""
    import winner_pool_daily as W
    last5 = {d.replace('-', '') for d in W.trade_days() if d <= run_d}
    last5 = set(sorted(last5)[-5:])
    keep = set()
    for fn in sorted(glob.glob('daily_limitup_*.json')):
        d = fn.split('_')[-1].split('.')[0]
        if d not in last5:
            continue
        for h in json.load(open(fn, encoding='utf-8')).get('hits', []):
            code = str(h['code'])
            keep.add(('sh' if code[0] in ('6', '9') else 'sz') + code)
    co = 'cross_overlap_%s.json' % tag
    if os.path.exists(co):
        for r in json.load(open(co, encoding='utf-8'))['rows']:
            keep.add(r['symbol'])
    return keep


def main():
    run_d = None
    for a in sys.argv[1:]:
        if a.startswith('--date='):
            run_d = a[len('--date='):]
    import winner_pool_daily as W
    days = W.trade_days()
    if run_d is None:
        run_d = days[-1]
    tag = run_d.replace('-', '')
    needed = needed_symbols(run_d, tag)
    cache = ensure_industry(needed)
    print('缓存总数 %d' % len(cache))


if __name__ == '__main__':
    main()
