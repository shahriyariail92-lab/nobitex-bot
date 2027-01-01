"""
candle_patterns.py — Professional Candlestick Pattern Library (25 patterns)
===========================================================================
Used by professional traders. Covers reversal, continuation, and indecision.
"""


def _body(o, c):
    return abs(c - o)


def _rng(h, l):
    return h - l


def _uw(o, h, c):
    return h - max(o, c)


def _lw(o, l, c):
    return min(o, c) - l


def detect_all(o, h, l, c):
    """
    Detect all patterns on the last candles.
    o, h, l, c: lists (most recent at end). Need >= 3 candles.
    Returns: {pattern_key: {confidence: 0..1, bias: 'bullish'|'bearish'|'neutral'}}
    """
    n = len(c)
    if n < 3:
        return {}

    o1, h1, l1, c1 = o[-1], h[-1], l[-1], c[-1]
    o2, h2, l2, c2 = o[-2], h[-2], l[-2], c[-2]
    o3, h3, l3, c3 = o[-3], h[-3], l[-3], c[-3]

    b1, b2, b3 = _body(o1, c1), _body(o2, c2), _body(o3, c3)
    r1, r2, r3 = _rng(h1, l1), _rng(h2, l2), _rng(h3, l3)
    u1, lw1 = _uw(o1, h1, c1), _lw(o1, l1, c1)

    if r1 <= 0 or r2 <= 0:
        return {}

    p = {}

    # ─── DOJI FAMILY ───
    if b1 / r1 < 0.1:
        p["doji"] = {"confidence": 0.5, "bias": "neutral"}
        if lw1 > r1 * 0.6 and u1 < r1 * 0.1:
            p["dragonfly_doji"] = {"confidence": 0.7, "bias": "bullish"}
        if u1 > r1 * 0.6 and lw1 < r1 * 0.1:
            p["gravestone_doji"] = {"confidence": 0.7, "bias": "bearish"}

    # ─── SINGLE CANDLE ───
    if lw1 > b1 * 2 and u1 < b1 * 0.8 and b1 / r1 < 0.4 and c1 >= o1:
        p["hammer"] = {"confidence": 0.75, "bias": "bullish"}
    if u1 > b1 * 2 and lw1 < b1 * 0.5 and b1 / r1 < 0.4 and c1 >= o1:
        p["inverted_hammer"] = {"confidence": 0.65, "bias": "bullish"}
    if lw1 > b1 * 2 and u1 < b1 * 0.8 and b1 / r1 < 0.4 and c1 < o1:
        p["hanging_man"] = {"confidence": 0.65, "bias": "bearish"}
    if u1 > b1 * 2 and lw1 < b1 * 0.5 and b1 / r1 < 0.4 and c1 <= o1:
        p["shooting_star"] = {"confidence": 0.75, "bias": "bearish"}
    if b1 / r1 > 0.9 and c1 > o1:
        p["bullish_marubozu"] = {"confidence": 0.8, "bias": "bullish"}
    if b1 / r1 > 0.9 and c1 < o1:
        p["bearish_marubozu"] = {"confidence": 0.8, "bias": "bearish"}
    if 0.1 <= b1 / r1 < 0.3 and u1 > b1 and lw1 > b1:
        p["spinning_top"] = {"confidence": 0.5, "bias": "neutral"}

    # ─── TWO CANDLE ───
    if c2 < o2 and c1 > o1 and c1 > o2 and o1 < c2 and b1 > b2:
        p["bull_eng"] = {"confidence": 0.8, "bias": "bullish"}
    if c2 > o2 and c1 < o1 and c1 < o2 and o1 > c2 and b1 > b2:
        p["bear_eng"] = {"confidence": 0.8, "bias": "bearish"}
    if c2 < o2 and c1 > o1 and o1 > c2 and c1 < o2 and b1 < b2 * 0.6:
        p["bull_harami"] = {"confidence": 0.65, "bias": "bullish"}
    if c2 > o2 and c1 < o1 and o1 < c2 and c1 > o2 and b1 < b2 * 0.6:
        p["bear_harami"] = {"confidence": 0.65, "bias": "bearish"}
    if c2 < o2 and c1 > o1 and o1 < c2 and c1 > (o2 + c2) / 2 and c1 < o2:
        p["piercing"] = {"confidence": 0.7, "bias": "bullish"}
    if c2 > o2 and c1 < o1 and o1 > c2 and c1 < (o2 + c2) / 2 and c1 > o2:
        p["dark_cloud"] = {"confidence": 0.7, "bias": "bearish"}
    if h1 < h2 and l1 > l2:
        p["inside_bar"] = {"confidence": 0.6, "bias": "neutral"}
    if abs(l1 - l2) / max(l2, 1e-9) < 0.003 and c2 < o2 and c1 > o1:
        p["tweezer_bottom"] = {"confidence": 0.65, "bias": "bullish"}
    if abs(h1 - h2) / max(h2, 1e-9) < 0.003 and c2 > o2 and c1 < o1:
        p["tweezer_top"] = {"confidence": 0.65, "bias": "bearish"}

    # ─── THREE CANDLE ───
    if c3 < o3 and b3 > r3 * 0.4 and b2 < b3 * 0.5 and c1 > o1 and b1 > r1 * 0.4 and c1 > (o3 + c3) / 2:
        p["morning_star"] = {"confidence": 0.85, "bias": "bullish"}
    if c3 > o3 and b3 > r3 * 0.4 and b2 < b3 * 0.5 and c1 < o1 and b1 > r1 * 0.4 and c1 < (o3 + c3) / 2:
        p["evening_star"] = {"confidence": 0.85, "bias": "bearish"}
    if c3 < o3 and c2 > o2 and o2 > c3 and c2 < o3 and b2 < b3 * 0.6 and c1 > o1 and c1 > c2:
        p["three_inside_up"] = {"confidence": 0.8, "bias": "bullish"}
    if c3 > o3 and c2 < o2 and o2 < c3 and c2 > o3 and b2 < b3 * 0.6 and c1 < o1 and c1 < c2:
        p["three_inside_down"] = {"confidence": 0.8, "bias": "bearish"}
    if c1 > o1 and c2 > o2 and c3 > o3 and c1 > c2 > c3 and b1 > r1 * 0.6 and b2 > r2 * 0.6 and b3 > r3 * 0.6 and o1 > o2 and o2 > o3:
        p["three_white_soldiers"] = {"confidence": 0.85, "bias": "bullish"}
    if c1 < o1 and c2 < o2 and c3 < o3 and c1 < c2 < c3 and b1 > r1 * 0.6 and b2 > r2 * 0.6 and b3 > r3 * 0.6 and o1 < o2 and o2 < o3:
        p["three_black_crows"] = {"confidence": 0.85, "bias": "bearish"}

    return p


def detect_primary(o, h, l, c):
    patterns = detect_all(o, h, l, c)
    if not patterns:
        return "none", {}
    best = max(patterns.items(), key=lambda x: x[1]["confidence"])
    return best[0], patterns
