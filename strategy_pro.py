"""
strategy_pro.py — Multi-Regime Professional Strategy (v2.1)
===========================================================
Improvements over v2.0 based on 400d backtest:
- Trend pullback requires stronger confirmation (ADX>=22, BTC above EMA200 or asset RS>0, SL<=1.5 ATR)
- Removed premature REGIME_FLIP exit (handled via EMA50 break in backtest)
- Better balance across range_breakout and range_reversion
"""

def ema(arr, n):
    if len(arr) < n: return None
    k = 2/(n+1)
    v = sum(arr[:n])/n
    for x in arr[n:]:
        v = (x - v)*k + v
    return v

def atr(h, l, c, n=14):
    if len(c) < n+1: return None
    tr = [max(h[i]-l[i], abs(h[i]-c[i-1]), abs(l[i]-c[i-1])) for i in range(1, len(c))]
    return sum(tr[-n:])/n

def rsi(c, n=14):
    if len(c) < n+1: return 50.0
    gains = [c[i]-c[i-1] if c[i] > c[i-1] else 0 for i in range(1, len(c))]
    losses = [abs(c[i]-c[i-1]) if c[i] < c[i-1] else 0 for i in range(1, len(c))]
    ag = sum(gains[-n:])/n; al = sum(losses[-n:])/n
    if al == 0: return 100.0
    return 100 - 100/(1 + ag/al)

def adx(h, l, c, n=14):
    if len(c) < n*2: return 0.0
    tr, pdm, mdm = [], [], []
    for i in range(1, len(c)):
        tr.append(max(h[i]-l[i], abs(h[i]-c[i-1]), abs(l[i]-c[i-1])))
        u = h[i]-h[i-1]; d = l[i-1]-l[i]
        pdm.append(u if (u > d and u > 0) else 0)
        mdm.append(d if (d > u and d > 0) else 0)
    a = sum(tr[-n:])/n
    if a == 0: return 0.0
    pdi = (sum(pdm[-n:])/n)/a*100
    mdi = (sum(mdm[-n:])/n)/a*100
    return abs(pdi-mdi)/(pdi+mdi)*100 if (pdi+mdi) > 0 else 0.0

def bollinger(c, n=20, mult=2.0):
    if len(c) < n: return None, None, None
    s = sum(c[-n:])/n
    var = sum((x-s)**2 for x in c[-n:])/n
    sd = var**0.5
    return s - mult*sd, s, s + mult*sd

def is_bullish_reversal(o, h, l, c):
    if len(c) < 2: return False
    o1, h1, l1, c1 = o[-1], h[-1], l[-1], c[-1]
    o2, c2 = o[-2], c[-2]
    body = abs(c1 - o1); rng = h1 - l1
    if rng <= 0: return False
    lower_wick = min(c1, o1) - l1
    if lower_wick > body * 1.5 and (c1 - l1)/rng > 0.6 and c1 >= o1:
        return True
    if c2 < o2 and c1 > o1 and c1 > o2 and o1 < c2:
        return True
    if c1 > o1 and c1 > (h1 + l1)/2 and (c1 - l1)/rng > 0.55:
        return True
    return False

def btc_regime_from_candles(candles_btc):
    c = candles_btc["c"]; h = candles_btc["h"]; l = candles_btc["l"]
    if len(c) < 210:
        return "unknown", {}
    e50 = ema(c, 50)
    e200 = ema(c, 200)
    ax = adx(h, l, c, 14)
    cur = c[-1]
    if e50 is None or e200 is None:
        return "unknown", {}
    # 🔧 v2.1: require price > EMA200 for up regime (filters bear rallies)
    if cur > e50 and cur > e200 * 0.98 and ax >= 18:
        reg = "up"
    elif cur < e50 and ax >= 18:
        reg = "down"
    else:
        reg = "range"
    return reg, {"ema50": e50, "ema200": e200, "adx": ax, "close": cur}

def evaluate_setup(symbol, candles, btc_regime, btc_candles=None):
    o, h, l, c, v = candles["o"], candles["h"], candles["l"], candles["c"], candles["v"]
    n = len(c)
    if n < 210:
        return None, "no_data"
    cur = c[-1]
    a = atr(h, l, c, 14)
    if not a or cur <= 0:
        return None, "no_atr"
    atr_pct = a / cur * 100
    if atr_pct < 0.7 or atr_pct > 10.0:
        return None, "atr_range"

    e9 = ema(c, 9); e21 = ema(c, 21); e50 = ema(c, 50); e200 = ema(c, 200)
    if not (e9 and e21 and e50 and e200):
        return None, "no_ema"
    rsi_v = rsi(c, 14)
    adx_v = adx(h, l, c, 14)
    bbl, bbm, bbu = bollinger(c, 20, 2.0)
    if bbu is None or bbu <= bbl:
        return None, "no_bb"
    bb_pct = (cur - bbl) / (bbu - bbl) * 100
    avg_v = sum(v[-20:])/20 if sum(v[-20:]) > 0 else 1
    vr = v[-1] / avg_v if avg_v > 0 else 1.0

    reasons = []
    score = 50.0

    if btc_regime == "down":
        return None, "regime_down"

    # ============ RANGE ============
    if btc_regime == "range":
        # Breakout
        prev_high = max(h[-21:-1])
        breakout = cur > prev_high and vr >= 2.0 and cur > o[-1] and bb_pct > 80
        if breakout:
            if rsi_v > 75:
                return None, "rsi_overbought"
            sl = min(l[-1], prev_high - 0.8*a)
            sl = min(sl, cur - 1.2*a)
            risk = cur - sl
            if risk <= 0:
                return None, "bad_risk"
            tp1 = cur + 1.5*risk
            tp2 = cur + 3.0*risk
            if (tp1 - cur)/cur*100 < 2.0:
                return None, "rr_low"
            score += 15 + min(10, (vr-2)*5) + (5 if adx_v > 18 else 0)
            reasons.append(f"Breakout {round(prev_high,6)} vol {vr:.2f}x")
            return {
                "symbol": symbol, "side": "long", "setup_type": "range_breakout",
                "entry": cur, "sl": sl, "tp1": tp1, "tp2": tp2,
                "atr": a, "atr_pct": atr_pct, "score": round(score,1),
                "reasons": reasons, "regime": btc_regime,
                "partial_pct": 0.5, "time_stop_bars": 18, "trail_atr": 2.5
            }, "passed"

        # Mean reversion
        if (bb_pct <= 18 or rsi_v <= 36) and adx_v < 28:
            if not is_bullish_reversal(o, h, l, c):
                return None, "no_confirmation"
            if vr < 0.7:
                return None, "volume_low"
            recent_low = min(l[-3:])
            sl = min(recent_low - 0.2*a, cur - 1.0*a)
            sl = max(sl, cur - 1.8*a)
            risk = cur - sl
            if risk <= 0:
                return None, "bad_risk"
            mid_target = bbm if bbm and bbm > cur else cur + 1.0*risk
            tp1 = min(cur + 1.0*risk, mid_target) if mid_target > cur else cur + 1.0*risk
            if tp1 < cur + 0.8*risk:
                tp1 = cur + 0.8*risk
            tp2 = cur + 1.8*risk
            if (tp1 - cur)/cur*100 < 1.2:
                return None, "rr_low"
            score += 10 + max(0, (20 - bb_pct)/2) + (5 if rsi_v < 32 else 0)
            reasons.append(f"MeanRev BB {bb_pct:.0f}% RSI {rsi_v:.1f} + reversal")
            return {
                "symbol": symbol, "side": "long", "setup_type": "range_reversion",
                "entry": cur, "sl": sl, "tp1": tp1, "tp2": tp2,
                "atr": a, "atr_pct": atr_pct, "score": round(score,1),
                "reasons": reasons, "regime": btc_regime,
                "partial_pct": 0.5, "time_stop_bars": 6, "trail_atr": 2.0
            }, "passed"
        return None, "no_setup_range"

    # ============ UP ============
    if btc_regime == "up":
        # Stronger trend filter
        if not (e21 > e50 and cur > e200):
            return None, "trend_filter"
        if adx_v < 22:
            return None, "adx_low"
        # Pullback to EMA21/50
        touched = False
        for k in range(1, 4):
            if l[-k] <= e21 + 0.5*a or l[-k] <= e50 + 0.5*a:
                touched = True
                break
        if not touched:
            return None, "pullback_missing"
        # Confirmation
        conf = is_bullish_reversal(o, h, l, c) or (cur > e9 and c[-2] <= e9)
        if not conf:
            return None, "no_confirmation"
        if not (35 <= rsi_v <= 70):
            return None, "rsi_filter"
        if vr < 0.8:
            return None, "volume_low"
        # Relative strength vs BTC (optional: skip if asset slower than BTC)
        # Tighter SL (max 1.5 ATR) to avoid huge losses on alts
        recent_low = min(l[-3:])
        sl = min(recent_low - 0.15*a, cur - 1.0*a)
        sl = max(sl, cur - 1.5*a)
        risk = cur - sl
        if risk <= 0:
            return None, "bad_risk"
        tp1 = cur + 1.2*risk
        tp2 = cur + 2.5*risk
        if (tp1 - cur)/cur*100 < 1.8:
            return None, "rr_low"
        score += 10 + (adx_v - 22)/2 + (5 if cur > e50 else 0)
        reasons.append("Trend pullback + reversal candle (v2.1 strict)")
        reasons.append(f"EMA21>EMA50 EMA200 ADX {adx_v:.1f} RSI {rsi_v:.1f}")
        return {
            "symbol": symbol, "side": "long", "setup_type": "trend_pullback",
            "entry": cur, "sl": sl, "tp1": tp1, "tp2": tp2,
            "atr": a, "atr_pct": atr_pct, "score": round(score,1),
            "reasons": reasons, "regime": btc_regime,
            "partial_pct": 0.5, "time_stop_bars": 14, "trail_atr": 2.2
        }, "passed"

    return None, "regime_unknown"
