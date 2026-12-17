# -*- coding: utf-8 -*-
"""跨年安全日期解析与历史 JSON 检索工具模块（兼容 *_MMDD.json 命名约定）。

解决四位 MMDD 字符串在跨年（如 2026-12 -> 2027-01）时字典序反转与硬编码年份问题：
- 优先从 JSON 内容的 date / today / meta.date / target_day 读取真实 YYYY-MM-DD；
- 若旧文件未内嵌完整日期，则结合交易日历或参考基准日自动推断跨年年份；
- 同名 MMDD 跨满一年时支持自动归档旧年文件至 archive/<year>/，防止覆盖。
"""
import datetime
import glob
import json
import os
import re
import shutil

try:
    from zoneinfo import ZoneInfo
    _BJ_TZ = ZoneInfo('Asia/Shanghai')
except Exception:
    _BJ_TZ = datetime.timezone(datetime.timedelta(hours=8))

_TAG_PAT = re.compile(r'_(\d{4}|\d{8})\.json$')


def bj_now():
    return datetime.datetime.now(_BJ_TZ)


def bj_today_str(fmt='%Y-%m-%d'):
    return bj_now().strftime(fmt)


def normalize_date_str(val):
    """将 'YYYY-MM-DD' 或 'YYYYMMDD' 统一规范为 'YYYY-MM-DD'，其余返回 None。"""
    if not val:
        return None
    s = str(val).strip()
    if len(s) >= 10 and s[4] == '-' and s[7] == '-' and s[:4].isdigit():
        return s[:10]
    if len(s) == 8 and s.isdigit():
        return '%s-%s-%s' % (s[:4], s[4:6], s[6:8])
    return None


def mmdd_of(date_or_tag):
    s = str(date_or_tag).strip().replace('-', '')
    if len(s) == 8 and s.isdigit():
        return s[4:8]
    if len(s) == 4 and s.isdigit():
        return s
    raise ValueError('无法提取 MMDD: %r' % (date_or_tag,))


def resolve_mmdd(tag_or_date, ref_date=None, trade_days=None):
    """将 MMDD / YYYYMMDD / YYYY-MM-DD 解析为完整 YYYY-MM-DD。"""
    norm = normalize_date_str(tag_or_date)
    if norm:
        return norm
    s = str(tag_or_date or '').strip()
    if len(s) != 4 or not s.isdigit():
        raise ValueError('无效日期或 MMDD 标签: %r' % (tag_or_date,))
    mm, dd = int(s[:2]), int(s[2:])
    suffix = '-%02d-%02d' % (mm, dd)

    ref_norm = normalize_date_str(ref_date) or bj_today_str('%Y-%m-%d')
    if trade_days:
        cands = [d for d in trade_days if d.endswith(suffix) and d <= ref_norm]
        if cands:
            return cands[-1]
        cands_all = [d for d in trade_days if d.endswith(suffix)]
        if cands_all:
            return cands_all[-1]

    ry, rm, rd = int(ref_norm[:4]), int(ref_norm[5:7]), int(ref_norm[8:10])
    ref_dt = datetime.date(ry, rm, rd)
    for y in (ry, ry - 1, ry + 1):
        try:
            cand = datetime.date(y, mm, dd)
        except ValueError:
            continue
        if y == ry and (cand - ref_dt).days > 15:
            continue
        return cand.strftime('%Y-%m-%d')
    return '%04d-%02d-%02d' % (ry, mm, dd)


def extract_tag(filepath):
    m = _TAG_PAT.search(os.path.basename(filepath))
    return m.group(1) if m else None


def json_file_date(filepath, ref_date=None, trade_days=None):
    """提取数据 JSON 文件对应的真实 YYYY-MM-DD 日期。"""
    tag = extract_tag(filepath)
    if tag and len(tag) == 8:
        return normalize_date_str(tag)
    try:
        with open(filepath, encoding='utf-8') as f:
            d = json.load(f)
        if isinstance(d, dict):
            for k in ('date', 'today', 'target_day'):
                nd = normalize_date_str(d.get(k))
                if nd:
                    return nd
            meta = d.get('meta')
            if isinstance(meta, dict):
                nd = normalize_date_str(meta.get('date'))
                if nd:
                    return nd
            mkt = d.get('market')
            if isinstance(mkt, dict):
                nd = normalize_date_str(mkt.get('date'))
                if nd:
                    return nd
    except Exception:
        pass
    if tag and len(tag) == 4:
        return resolve_mmdd(tag, ref_date=ref_date, trade_days=trade_days)
    return None


def list_dated_jsons(prefix, min_date='2026-11-03', max_date=None,
                     before_date=None, directory='.', trade_days=None):
    """按真实 YYYY-MM-DD 升序返回 [(date_str, mmdd, filepath), ...]。"""
    max_norm = normalize_date_str(max_date) if max_date else None
    bef_norm = normalize_date_str(before_date) if before_date else None
    ref = max_norm or bef_norm or bj_today_str('%Y-%m-%d')

    pattern = os.path.join(directory, '%s_*.json' % prefix)
    by_date = {}
    for p in sorted(glob.glob(pattern)):
        tag = extract_tag(p)
        if not tag:
            continue
        d = json_file_date(p, ref_date=ref, trade_days=trade_days)
        if not d:
            continue
        if min_date and d < min_date:
            continue
        if max_norm and d > max_norm:
            continue
        if bef_norm and d >= bef_norm:
            continue
        by_date[d] = (d, d[5:7] + d[8:10], p)
    return [by_date[k] for k in sorted(by_date.keys())]


def latest_json(prefix, min_date='2026-11-03', max_date=None,
                before_date=None, directory='.', trade_days=None):
    """返回最新一份 (date_str, mmdd, filepath)，无匹配时返回 (None, None, None)。"""
    items = list_dated_jsons(prefix, min_date=min_date, max_date=max_date,
                             before_date=before_date, directory=directory,
                             trade_days=trade_days)
    return items[-1] if items else (None, None, None)


def latest_date_across(prefixes, min_date='2026-11-03', directory='.', trade_days=None):
    """在多个前缀中取最新真实日期 (date_str, mmdd)。"""
    best = None
    for pref in prefixes:
        d, mm, _ = latest_json(pref, min_date=min_date, directory=directory,
                               trade_days=trade_days)
        if d and (best is None or d > best[0]):
            best = (d, mm)
    return best if best else (None, None)


def archive_stale_mmdd_files(today_date, directory='.'):
    """若目录中存在上一年同 MMDD 的旧产物，自动归档至 archive/<year>/ 避免覆盖混淆。"""
    td = normalize_date_str(today_date) or bj_today_str('%Y-%m-%d')
    cur_year = td[:4]
    mmdd = td[5:7] + td[8:10]
    moved = []
    for p in glob.glob(os.path.join(directory, '*_%s.*' % mmdd)):
        if os.path.isdir(p):
            continue
        old_year = None
        if p.endswith('.json'):
            jd = json_file_date(p, ref_date=td)
            if jd and jd[:4] != cur_year:
                old_year = jd[:4]
        else:
            mtime_dt = datetime.datetime.fromtimestamp(os.path.getmtime(p), _BJ_TZ)
            if (datetime.date.fromisoformat(td) - mtime_dt.date()).days > 180:
                old_year = str(mtime_dt.year)
        if old_year:
            dst_dir = os.path.join(directory, 'archive', old_year)
            os.makedirs(dst_dir, exist_ok=True)
            dst = os.path.join(dst_dir, os.path.basename(p))
            shutil.move(p, dst)
            moved.append((p, dst))
    return moved
