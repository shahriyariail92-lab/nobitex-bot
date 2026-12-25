"""
btc_reversal_engine.py — Wyckoff Reversal Hunter Engine (v2.4)
==============================================================
Multi-day bottom detection: Sell Climax -> Base -> Break of Structure.
Shares daily data fetch with btc_swing_engine (no duplicate API calls).
"""

import btc_swing_engine

CAP_VOL_MULT = 1.4
CAP_MIN_BODY_PCT = 0.012
CAP_LOOKBACK = 45

BASE_MIN_BARS = 2
SPRING_TOL = 0.06
CLOSE_HOLD_TOL = 0.02

BOS_VOL_MIN = 0.7

DOWNTREND_TOL = 0.98
NEAR_LOW_PCT = 0.30

SL_BELOW_CAP_LOW = 0.02
BE_AT_R = 1.0
TRAIL_ATR_MULT = 2.5
TRAIL_R_MULT = 0.8
TP_R = 4.0
TIME_STOP_BARS = 60
MAX_RISK_ATR = 2.5


def _ema(p, n):
    return btc_swing_engine.ema(p, n)


def _atr(h, l, c, n=14):
    return btc_swing_engine.atr(h, l, c, n)


def find_capitulation(o, h, l, c, v, i, lookback=CAP_LOOKBACK):
    if i < 30:
        return None
    avg_v = sum(v[i - 30:i]) / 30
    if avg_v <= 0:
        return None
    for k in range(i, max(0, i - lookback) - 1, -1):
        body_pct = (o[k] - c[k]) / c[k] if c[k] > 0 else 0
        vol_mult = v[k] / avg_v
        if body_pct >= CAP_MIN_BODY_PCT and vol_mult >= CAP_VOL_MULT:
            return {
                "idx": k,
                "low": l[k],
                "high": h[k],
                "close": c[k],
                "vol_mult": round(vol_mult, 2),
            }
    return None


def evaluate_reversal_signal(closed_d1):
    """
    Evaluate last CLOSED daily bar for Wyckoff reversal entry.
    Returns (setup_dict, 'passed') or (None, reason).
    """
    o = closed_d1["o"]
    h = closed_d1["h"]
    l = closed_d1["l"]
    c = closed_d1["c"]
    v = closed_d1["v"]
    n = len(c)
    if n < 220:
        return None, "not_enough_bars"
    i = n - 1

    e200 = _ema(c, 200)
    e50 = _ema(c, 50)
    if not e200 or not e50:
        return None, "no_ema"
    if e50 > e200:
        return None, "ema50_above_200"
    if c[i] > e200 * DOWNTREND_TOL:
        return None, "not_downtrend"

    low60 = min(l[i - 60:i + 1])
    if c[i] > low60 * (1 + NEAR_LOW_PCT):
        return None, "not_near_low"

    cap = find_capitulation(o, h, l, c, v, i)
    if not cap:
        return None, "no_capitulation"

    bars_since = i - cap["idx"]
    if bars_since < BASE_MIN_BARS:
        return None, "too_soon"

    base_slice_l = l[cap["idx"] + 1:i + 1]
    base_slice_c = c[cap["idx"] + 1:i + 1]
    if base_slice_l:
        if min(base_slice_l) < cap["low"] * (1 - SPRING_TOL):
            return None, "base_broken"
        if min(base_slice_c) < cap["low"] * (1 - CLOSE_HOLD_TOL):
            return None, "close_broke_cap_low"

    between_slice = v[cap["idx"] + 1:i]
    if between_slice:
        avg_between = sum(between_slice) / len(between_slice)
        if avg_between > v[cap["idx"]] * 0.8:
            return None, "vol_not_declining"

    base_highs = h[cap["idx"] + 1:i]
    if not base_highs:
        return None, "no_base"
    base_high = max(base_highs)
    bos_level = min(cap["high"], base_high)
    if c[i] <= bos_level:
        return None, "no_bos"

    e10 = _ema(c, 10)
    if not e10 or c[i] <= e10:
        return None, "below_ema10"

    avg_v20 = sum(v[max(0, i - 20):i]) / min(20, i)
    if avg_v20 <= 0 or v[i] < avg_v20 * BOS_VOL_MIN:
        return None, "bos_vol_low"

    a = _atr(h, l, c, 14)
    if not a:
        return None, "no_atr"

    entry = c[i]
    sl = cap["low"] * (1 - SL_BELOW_CAP_LOW)
    if entry <= sl:
        return None, "bad_risk"
    risk = entry - sl
    if risk > MAX_RISK_ATR * a:
        return None, "sl_too_wide"

    tp = entry + TP_R * risk

    return {
        "entry": entry,
        "sl": sl,
        "tp": tp,
        "risk": risk,
        "atr": a,
        "cap_low": cap["low"],
        "cap_high": cap["high"],
        "bos_level": bos_level,
        "vol_mult": cap["vol_mult"],
    }, "passed"
