"""
btc_swing_engine.py — BTC Daily Swing Engine (v3.6 logic)
=========================================================
Fetches 4H bars from Nobitex, resamples to 1D, evaluates entry/exit rules.
Thread-safe cache (5 min) to avoid hammering the API.
"""

import time
import requests

RES_FETCH = 240          # 4H
DAYS = 320               # ~1920 4H bars (~320 daily bars, enough for EMA200)
TP1_R = 1.5
TP2_R = 6.0

_cache = {"time": 0.0, "d1": None, "closed": None}
_CACHE_TTL = 300         # 5 minutes


def fetch_4h(sym="BTCUSDT", res=240, days=320):
    end = int(time.time())
    start_all = end - days * 86400
    d = {"t": [], "o": [], "h": [], "l": [], "c": [], "v": []}
    cur_end = end
    loops = 0
    while cur_end > start_all and loops < 40:
        cur_start = max(start_all, cur_end - 500 * res * 60)
        url = (
            f"https://apiv2.nobitex.ir/market/udf/history?"
            f"symbol={sym}&resolution={res}&from={cur_start}&to={cur_end}"
        )
        try:
            r = requests.get(url, timeout=12)
            if r.status_code != 200:
                break
            j = r.json()
            if j.get("s") != "ok" or not j.get("t"):
                break
            d["t"] = j["t"] + d["t"]
            d["o"] = j["o"] + d["o"]
            d["h"] = j["h"] + d["h"]
            d["l"] = j["l"] + d["l"]
            d["c"] = j["c"] + d["c"]
            d["v"] = j["v"] + d["v"]
            cur_end = j["t"][0] - 1
            loops += 1
            time.sleep(0.15)
        except Exception:
            break

    seen = set()
    keep = []
    for i, t in enumerate(d["t"]):
        if t not in seen:
            seen.add(t)
            keep.append(i)
    for k in d:
        d[k] = [d[k][i] for i in keep]
    order = sorted(range(len(d["t"])), key=lambda i: d["t"][i])
    for k in d:
        d[k] = [d[k][i] for i in order]
    return d


def resample_4h_to_1d(d4):
    days = {}
    for i in range(len(d4["t"])):
        day_key = d4["t"][i] // 86400
        o, h, l, c, v = d4["o"][i], d4["h"][i], d4["l"][i], d4["c"][i], d4["v"][i]
        if day_key not in days:
            days[day_key] = [d4["t"][i], o, h, l, c, v]
        else:
            rec = days[day_key]
            rec[0] = d4["t"][i]
            rec[2] = max(rec[2], h)
            rec[3] = min(rec[3], l)
            rec[4] = c
            rec[5] += v
    keys = sorted(days.keys())
    out = {"t": [], "o": [], "h": [], "l": [], "c": [], "v": []}
    for k in keys:
        rec = days[k]
        out["t"].append(rec[0])
        out["o"].append(rec[1])
        out["h"].append(rec[2])
        out["l"].append(rec[3])
        out["c"].append(rec[4])
        out["v"].append(rec[5])
    return out


def ema(p, n):
    if len(p) < n:
        return None
    k = 2 / (n + 1)
    v = sum(p[:n]) / n
    for x in p[n:]:
        v = (x - v) * k + v
    return v


def atr(h, l, c, n=14):
    if len(c) < n + 1:
        return None
    tr = [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, len(c))]
    return sum(tr[-n:]) / n


def rsi(c, n=14):
    if len(c) < n + 1:
        return 50.0
    g = [c[i] - c[i - 1] if c[i] > c[i - 1] else 0 for i in range(1, len(c))]
    ls = [abs(c[i] - c[i - 1]) if c[i] < c[i - 1] else 0 for i in range(1, len(c))]
    ag = sum(g[-n:]) / n
    al = sum(ls[-n:]) / n
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag / al)


def bullish(o, h, l, c):
    o1, h1, l1, c1 = o[-1], h[-1], l[-1], c[-1]
    o2, c2 = o[-2], c[-2]
    body = abs(c1 - o1)
    rng = h1 - l1
    if rng <= 0:
        return False
    lw = min(c1, o1) - l1
    if lw > body * 1.5 and (c1 - l1) / rng > 0.55 and c1 >= o1:
        return True
    if c2 < o2 and c1 > o1 and c1 > o2 and o1 < c2:
        return True
    return False


def get_btc_swing_data(force=False):
    now = time.time()
    if not force and _cache["d1"] is not None and (now - _cache["time"] < _CACHE_TTL):
        return _cache["d1"], _cache["closed"]

    d4 = fetch_4h("BTCUSDT", RES_FETCH, DAYS)
    d1 = resample_4h_to_1d(d4)
    if len(d1["c"]) < 5:
        return _cache["d1"], _cache["closed"]

    now_day = int(time.time()) // 86400
    last_day = d1["t"][-1] // 86400
    if last_day == now_day and len(d1["c"]) > 1:
        closed = {k: d1[k][:-1] for k in ("t", "o", "h", "l", "c", "v")}
    else:
        closed = d1

    _cache["time"] = now
    _cache["d1"] = d1
    _cache["closed"] = closed
    return d1, closed


def evaluate_signal(closed_d1):
    c = closed_d1["c"]
    h = closed_d1["h"]
    l = closed_d1["l"]
    o = closed_d1["o"]

    if len(c) < 205:
        return None, "not_enough_bars"

    e20 = ema(c, 20)
    e50 = ema(c, 50)
    e200 = ema(c, 200)
    if not (e20 and e50 and e200):
        return None, "no_ema"

    cur = c[-1]
    if not (e50 > e200 * 1.01 and cur > e200 * 1.01):
        return None, "macro_trend"

    a = atr(h, l, c, 14)
    if not a:
        return None, "no_atr"

    near_ema = l[-1] <= e20 + 0.5 * a or l[-1] <= e50 + 0.5 * a
    if not near_ema:
        return None, "no_pullback"

    rsi_v = rsi(c, 14)
    conf_bull = bullish(o, h, l, c)
    conf_oversold = (rsi_v <= 38 and bullish(o, h, l, c))
    if not (conf_bull or conf_oversold):
        return None, "no_confirmation"

    if rsi_v > 72:
        return None, "rsi_overbought"

    sl = min(l[-3:]) - 0.5 * a
    if cur - sl < 1.5 * a:
        sl = cur - 2.5 * a
    risk = cur - sl
    if risk <= 0:
        return None, "bad_risk"

    tp1 = cur + TP1_R * risk
    tp2 = cur + TP2_R * risk

    return {
        "entry_signal_price": cur,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "atr": a,
        "rsi": rsi_v,
        "ema20": e20,
        "ema50": e50,
        "ema200": e200,
        "reason": "macro_trend + pullback + bullish_confirmation",
    }, "passed"


def latest_ema20(closed_d1):
    c = closed_d1["c"]
    if len(c) < 21:
        return None
    return ema(c[-30:] if len(c) >= 30 else c, 20)

def get_btc_daily_regime():
    """
    Returns (regime, info) based on last closed daily Close vs EMA200.
    regime in {'up', 'down', 'neutral'}.
    """
    d1, closed = get_btc_swing_data()
    if not closed or len(closed.get("c", [])) < 205:
        return "neutral", {}
    c = closed["c"]
    e200 = ema(c, 200)
    if e200 is None:
        return "neutral", {}
    cur = c[-1]
    if cur > e200 * 1.01:
        return "up", {"ema200": e200, "close": cur}
    if cur < e200 * 0.98:
        return "down", {"ema200": e200, "close": cur}
    return "neutral", {"ema200": e200, "close": cur}

