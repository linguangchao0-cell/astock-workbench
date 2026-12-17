# -*- coding: utf-8 -*-
"""把当日收盘/半日K 接到新浪日K序列末尾。"""
import json, os

_CACHE = {}


def _load():
    if 'd' in _CACHE:
        return _CACHE['d'], _CACHE['b']
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'today_bar.json')
    try:
        with open(path, encoding='utf-8') as f:
            d = json.load(f)
    except Exception:
        d = {'date': None, 'bars': {}}
    _CACHE['d'] = d.get('date')
    _CACHE['b'] = d.get('bars') or {}
    return _CACHE['d'], _CACHE['b']


def reload_cache():
    _CACHE.clear()
    return _load()


def _bar(sym):
    date, bars = _load()
    if not date or not bars:
        return date, None
    return date, (bars.get(sym) or bars.get(sym[2:]) or bars.get(sym.upper()))


def append(sym, arr):
    if not arr:
        return arr
    date, x = _bar(sym)
    if not date or not x:
        return arr
    last = arr[-1]
    last_day = str(last.get('day') if isinstance(last, dict) else last[0])[:10]
    if last_day >= str(date)[:10]:
        return arr
    arr = list(arr)
    arr.append({'day': date, 'open': x['o'], 'high': x['h'], 'low': x['l'],
                'close': x['c'], 'volume': x['v']})
    return arr


def append_t(sym, arr):
    if not arr:
        return arr
    date, x = _bar(sym)
    if not date or not x:
        return arr
    last = arr[-1]
    if str(last[0])[:10] >= str(date)[:10]:
        return arr
    arr = list(arr)
    arr.append((date, x['c'], x['h']))
    return arr
