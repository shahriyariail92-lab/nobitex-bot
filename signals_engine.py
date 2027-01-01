"""
signals_engine.py — Multi-Timeframe Signal Engine (v7.3.2)
==========================================================
- گیت ضدپامپ در امتیاز تجمیعی لحاظ می‌شود
- وتوی حجم مرده (< 0.3x) در دو تایم‌فریم یا بیشتر
- وتوی RSI اشباع (>= 75) در امتیاز تجمیعی
- رفع تناقض بین BUY/STRONG_BUY و BUY_WEAK
"""

import time
import requests

NOBITEX_API = "https://apiv2.nobitex.ir"
TF_MAP = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}

def ema(p, n):
    if len(p) < n: return None
    k = 2/(n+1); v = sum(p[:n])/n
    for x in p[n:]: v = (x-v)*k + v
    return v

def atr(h, l, c, n=14):
    if len(c) < n+1: return None
    tr = [max(h[i]-l[i], abs(h[i]-c[i-1]), abs(l[i]-c[i-1])) for i in range(1, len(c))]
    return sum(tr[-n:])/n

def rsi(c, n=14):
    if len(c) < n+1: return 50.0
    g = [c[i]-c[i-1] if c[i] > c[i-1] else 0 for i in range(1, len(c))]
    ls = [abs(c[i]-c[i-1]) if c[i] < c[i-1] else 0 for i in range(1, len(c))]
    ag = sum(g[-n:])/n; al = sum(ls[-n:])/n
    if al == 0: return 100.0
    return 100 - 100/(1 + ag/al)

def adx(h, l, c, n=14):
    if len(c) < n*2: return 0
    tr, pdm, mdm = [], [], []
    for i in range(1, len(c)):
        tr.append(max(h[i]-l[i], abs(h[i]-c[i-1]), abs(l[i]-c[i-1])))
        u = h[i]-h[i-1]; dn = l[i-1]-l[i]
        pdm.append(u if u > dn and u > 0 else 0)
        mdm.append(dn if dn > u and dn > 0 else 0)
    a = sum(tr[-n:])/n
    if a == 0: return 0
    pdi = (sum(pdm[-n:])/n)/a*100; mdi = (sum(mdm[-n:])/n)/a*100
    return abs(pdi-mdi)/(pdi+mdi)*100 if (pdi+mdi) > 0 else 0

def supertrend(h, l, c, n=10, m=3):
    length = len(c)
    if length < n + 1: return None
    tr = [0.0] * length
    for i in range(1, length):
        tr[i] = max(h[i]-l[i], abs(h[i]-c[i-1]), abs(l[i]-c[i-1]))
    tr_sum = sum(tr[1:n+1])
    atr_val = tr_sum / n
    hl2 = (h[n] + l[n]) / 2.0
    final_upper = hl2 + m * atr_val
    final_lower = hl2 - m * atr_val
    trend = 1 if c[n] >= hl2 else -1
    for i in range(n + 1, length):
        tr_sum += tr[i] - tr[i - n]
        atr_val = tr_sum / n
        hl2 = (h[i] + l[i]) / 2.0
        basic_upper = hl2 + m * atr_val
        basic_lower = hl2 - m * atr_val
        if basic_upper < final_upper or c[i-1] > final_upper:
            final_upper = basic_upper
        if basic_lower > final_lower or c[i-1] < final_lower:
            final_lower = basic_lower
        if trend == 1:
            trend = 1 if c[i] >= final_lower else -1
        else:
            trend = -1 if c[i] <= final_upper else 1
    return trend

def pivots(h, l, lb=3):
    out = []
    for i in range(lb, len(h)-lb):
        if all(h[i] >= h[j] for j in range(i-lb, i+lb+1) if j != i): out.append((i, h[i], "H"))
        if all(l[i] <= l[j] for j in range(i-lb, i+lb+1) if j != i): out.append((i, l[i], "L"))
    return out

def structure(h, l):
    p = pivots(h, l)
    hp = [x for x in p if x[2]=="H"][-2:]; lp = [x for x in p if x[2]=="L"][-2:]
    if len(hp) < 2 or len(lp) < 2: return "unknown"
    if hp[-1][1] > hp[-2][1] and lp[-1][1] > lp[-2][1]: return "uptrend"
    if hp[-1][1] < hp[-2][1] and lp[-1][1] < lp[-2][1]: return "downtrend"
    return "range"

def sr_levels(h, l, cur):
    p = pivots(h, l)
    up = sorted([x[1] for x in p if x[2]=="H" and x[1] > cur])
    dn = sorted([x[1] for x in p if x[2]=="L" and x[1] < cur], reverse=True)
    return (dn[0] if dn else None, up[0] if up else None)

def candle_pattern(o, h, l, c):
    """2C-4b: accurate detection — doji first, color-aware for hammer/star family."""
    if len(c) < 2: return "none"
    o1, h1, l1, c1 = o[-1], h[-1], l[-1], c[-1]
    o2, c2 = o[-2], c[-2]
    b1 = abs(c1-o1); rg = h1-l1
    if rg == 0: return "none"
    uw = h1-max(c1,o1); lw = min(c1,o1)-l1
    # 1) Doji FIRST — small body wins over other classifications
    if b1/rg < 0.1:
        if lw > rg*0.6 and uw < rg*0.1: return "dragonfly_doji"   # bullish
        if uw > rg*0.6 and lw < rg*0.1: return "gravestone_doji"  # bearish
        return "doji"
    # 2) Two-candle engulfing
    if c2 < o2 and c1 > o1 and c1 > o2 and o1 < c2: return "bull_engulf"
    if c2 > o2 and c1 < o1 and c1 < o2 and o1 > c2: return "bear_engulf"
    # 3) Hammer / Hanging man — long LOWER wick (color decides direction)
    if lw > b1*2 and uw < b1*0.5 and b1/rg < 0.4:
        return "hammer" if c1 >= o1 else "hanging_man"
    # 4) Shooting star / Inverted hammer — long UPPER wick (color decides direction)
    if uw > b1*2 and lw < b1*0.5 and b1/rg < 0.4:
        return "inverted_hammer" if c1 >= o1 else "shooting_star"
    return "none"

def fetch_ohlc(symbol, resolution, limit=250):
    """Fetch OHLC with pagination. Nobitex caps ~500 candles per request."""
    all_d = {"t": [], "open": [], "high": [], "low": [], "close": [], "volume": []}
    end = int(time.time())
    remaining = limit
    while remaining > 0:
        chunk = min(remaining, 500)
        start = end - chunk * resolution * 60
        url = f"{NOBITEX_API}/market/udf/history?symbol={symbol}&resolution={resolution}&from={start}&to={end}"
        try:
            r = requests.get(url, timeout=10)
            if r.status_code != 200:
                break
            d = r.json()
            if d.get("s") != "ok":
                break
            t_arr = d.get("t", [])
            if not t_arr:
                break
            all_d["t"] = t_arr + all_d["t"]
            all_d["open"] = d["o"] + all_d["open"]
            all_d["high"] = d["h"] + all_d["high"]
            all_d["low"] = d["l"] + all_d["low"]
            all_d["close"] = d["c"] + all_d["close"]
            all_d["volume"] = d["v"] + all_d["volume"]
            oldest = t_arr[0]
            if oldest >= end - 1:
                break
            end = oldest - 1
            remaining -= len(t_arr)
            if len(t_arr) == 0:
                break
            time.sleep(0.1)
        except Exception:
            break
    if not all_d["t"]:
        return None
    return all_d



def _resample_4h_to_1d(o4):
    """Resample 4H OHLC to 1D buckets."""
    days = {}
    for i in range(len(o4["t"])):
        dk = o4["t"][i] // 86400
        op = o4["open"][i]; hi = o4["high"][i]; lo = o4["low"][i]
        cl = o4["close"][i]; vol = o4["volume"][i]
        if dk not in days:
            days[dk] = [op, hi, lo, cl, vol]
        else:
            r = days[dk]
            r[1] = max(r[1], hi)
            r[2] = min(r[2], lo)
            r[3] = cl
            r[4] += vol
    keys = sorted(days.keys())
    out = {"open": [], "high": [], "low": [], "close": [], "volume": []}
    for k in keys:
        r = days[k]
        out["open"].append(r[0])
        out["high"].append(r[1])
        out["low"].append(r[2])
        out["close"].append(r[3])
        out["volume"].append(r[4])
    return out


def fetch_ohlc_smart(symbol, resolution, limit=250):
    """Try direct fetch; if insufficient and target is 1D+, resample from 4H."""
    o = fetch_ohlc(symbol, resolution, limit)
    if o and len(o["close"]) >= 60:
        return o
    if resolution >= 1440:  # 1D or higher
        o4 = fetch_ohlc(symbol, 240, 1500)  # ~250 days of 4H
        if o4 and len(o4["close"]) > 100:
            d1 = _resample_4h_to_1d(o4)
            if len(d1["close"]) >= 60:
                return d1
    return o


def analyze_signal(symbol, tf_key="1h"):
    tf = TF_MAP.get(tf_key, 60)
    o = fetch_ohlc_smart(symbol, tf, 250)
    if not o or len(o["close"]) < 60:
        return None

    c, h, l, op, v = o["close"], o["high"], o["low"], o["open"], o["volume"]
    cur = c[-1]
    if cur <= 0: return None
    a = atr(h, l, c, 14)
    if not a: return None

    e9 = ema(c, 9); e21 = ema(c, 21); e50 = ema(c, 50); e200 = ema(c, 200)
    rsi_v = rsi(c); adx_v = adx(h, l, c); st = supertrend(h, l, c)

    macd_line = 0; macd_signal = 0
    if len(c) >= 26:
        e12 = ema(c, 12); e26 = ema(c, 26)
        if e12 and e26:
            macd_line = e12 - e26
            macd_hist = []
            for i in range(9, len(c)):
                fe = ema(c[:i+1], 12); se = ema(c[:i+1], 26)
                if fe and se: macd_hist.append(fe - se)
            macd_signal = sum(macd_hist[-9:])/9 if len(macd_hist) >= 9 else macd_line*0.9

    sma20 = sum(c[-20:])/20
    sd = (sum((x-sma20)**2 for x in c[-20:])/20) ** 0.5
    bb_upper = sma20 + 2*sd; bb_lower = sma20 - 2*sd
    bb_pct = (cur - bb_lower)/(bb_upper - bb_lower)*100 if (bb_upper - bb_lower) > 0 else 50

    avg_v = sum(v[-20:])/20 if sum(v[-20:]) > 0 else 1
    vr = v[-1]/avg_v if avg_v > 0 else 1

    struct = structure(h, l)
    sup, res = sr_levels(h, l, cur)
    pat = candle_pattern(op[:-1], h[:-1], l[:-1], c[:-1])

    bull = 0; bear = 0
    tech_bull = tech_bear = 0
    mom_bull = mom_bear = 0
    vol_bull = vol_bear = 0
    pat_bull = pat_bear = 0
    rb = []; rr = []

    if e9 and e21 and e50:
        if cur > e9 > e21 > e50: bull += 25; tech_bull += 25; rb.append("EMA کامل صعودی")
        elif cur < e9 < e21 < e50: bear += 25; tech_bear += 25; rr.append("EMA کامل نزولی")
        elif e9 > e21 > e50: bull += 18; tech_bull += 18; rb.append("EMA9>21>50")
        elif e9 < e21 < e50: bear += 18; tech_bear += 18; rr.append("EMA9<21<50")
        elif e9 > e21: bull += 10; tech_bull += 10; rb.append("EMA9>21")
        elif e9 < e21: bear += 10; tech_bear += 10; rr.append("EMA9<21")

    if e200:
        if cur > e200 * 1.02: bull += 15; tech_bull += 15; rb.append("قیمت بالای EMA200")
        elif cur < e200 * 0.98: bear += 15; tech_bear += 15; rr.append("قیمت زیر EMA200")
        else: bull += 5; tech_bull += 5; rb.append("نزدیک EMA200")

    if rsi_v >= 80: bear += 40; mom_bear += 40; rr.append(f"RSI اشباع خرید شدید ({rsi_v:.1f})")
    elif rsi_v >= 70: bear += 20; mom_bear += 20; rr.append(f"RSI اشباع خرید ({rsi_v:.1f})")
    elif rsi_v <= 20: bull += 30; mom_bull += 30; rb.append(f"RSI اشباع فروش شدید ({rsi_v:.1f})")
    elif rsi_v <= 30: bull += 15; mom_bull += 15; rb.append(f"RSI اشباع فروش ({rsi_v:.1f})")
    elif rsi_v < 40: bull += 10; mom_bull += 10; rb.append(f"RSI پایین ({rsi_v:.1f})")
    elif rsi_v > 60: bear += 10; mom_bear += 10; rr.append(f"RSI بالا ({rsi_v:.1f})")
    else:
        if rsi_v > 50: bull += 5; mom_bull += 5; rb.append(f"RSI بالای 50 ({rsi_v:.1f})")
        else: bear += 5; mom_bear += 5; rr.append(f"RSI زیر 50 ({rsi_v:.1f})")

    if len(c) >= 26 and (macd_line != 0 or macd_signal != 0):
        if macd_line > macd_signal and macd_line > 0: bull += 15; mom_bull += 15; rb.append("MACD صعودی و مثبت")
        elif macd_line > macd_signal: bull += 8; mom_bull += 8; rb.append("کراس MACD صعودی")
        elif macd_line < macd_signal and macd_line < 0: bear += 15; mom_bear += 15; rr.append("MACD نزولی و منفی")
        else: bear += 8; mom_bear += 8; rr.append("کراس MACD نزولی")

    if st == 1: bull += 15; mom_bull += 15; rb.append("Supertrend صعودی")
    elif st == -1: bear += 15; mom_bear += 15; rr.append("Supertrend نزولی")

    if adx_v > 30:
        if bull > bear: bull += 10; tech_bull += 10; rb.append(f"روند قوی (ADX {adx_v:.1f})")
        else: bear += 10; tech_bear += 10; rr.append(f"روند قوی نزولی (ADX {adx_v:.1f})")
    elif adx_v > 20:
        if bull > bear: bull += 5; tech_bull += 5; rb.append(f"روند متوسط (ADX {adx_v:.1f})")
        else: bear += 5; tech_bear += 5; rr.append(f"روند نزولی متوسط (ADX {adx_v:.1f})")

    if vr > 2.0:
        if c[-1] > c[-2]: bull += 10; vol_bull += 10; rb.append(f"حجم انفجاری خرید ({vr:.1f}x)")
        else: bear += 10; vol_bear += 10; rr.append(f"حجم انفجاری فروش ({vr:.1f}x)")
    elif vr > 1.3:
        if c[-1] > c[-2]: bull += 5; vol_bull += 5; rb.append(f"حجم بالا خرید ({vr:.1f}x)")
        else: bear += 5; vol_bear += 5; rr.append(f"حجم بالا فروش ({vr:.1f}x)")

    if struct == "uptrend": bull += 10; pat_bull += 10; rb.append("ساختار HH/HL")
    elif struct == "downtrend": bear += 10; pat_bear += 10; rr.append("ساختار LH/LL")

    _BULL_PATS = ("bull_engulf", "hammer", "inverted_hammer", "dragonfly_doji")
    _BEAR_PATS = ("bear_engulf", "shooting_star", "hanging_man", "gravestone_doji")
    if pat in _BULL_PATS: bull += 5; pat_bull += 5; rb.append(f"الگوی {pat}")
    elif pat in _BEAR_PATS: bear += 5; pat_bear += 5; rr.append(f"الگوی {pat}")

    if bb_pct > 95: bear += 25; mom_bear += 25; rr.append("بالای باند بالای BB (خطر پامپ)")
    elif bb_pct > 85: bear += 10; mom_bear += 10; rr.append("نزدیک باند بالا BB")
    elif bb_pct < 5: bull += 25; mom_bull += 25; rb.append("زیر باند پایین BB (فرصت برگشت)")
    elif bb_pct < 15: bull += 10; mom_bull += 10; rb.append("نزدیک باند پایین BB")

    if vr < 0.5 and bull > bear:
        bear += 15; vol_bear += 15; rr.append(f"حجم بسیار پایین ({vr:.2f}x) - عدم تایید حرکت")

    net = bull - bear

    breakdown = {
        "technical": {"bull": tech_bull, "bear": tech_bear, "net": tech_bull - tech_bear},
        "momentum": {"bull": mom_bull, "bear": mom_bear, "net": mom_bull - mom_bear},
        "volume": {"bull": vol_bull, "bear": vol_bear, "net": vol_bull - vol_bear},
        "patterns": {"bull": pat_bull, "bear": pat_bear, "net": pat_bull - pat_bear},
    }

    # گیت ضدپامپ
    near_res_pct = ((res - cur) / cur * 100) if res else None
    anti_pump = []
    if rsi_v >= 78: anti_pump.append(f"RSI {rsi_v:.1f} ≥ 78")
    if bb_pct >= 90: anti_pump.append(f"BB {bb_pct:.1f}% ≥ 90")
    if near_res_pct is not None and near_res_pct < 1.5 and net > 0:
        anti_pump.append(f"مقاومت {near_res_pct:.2f}% < 1.5%")
    if anti_pump:
        rr.append("⚠️ گیت ضدپامپ: " + " · ".join(anti_pump))
        if net >= 60: net = 45
        elif net >= 40: net = 25
        elif net >= 20: net = 0

    if net >= 60: sig, label = "BUY_STRONG", "خرید قوی"
    elif net >= 40: sig, label = "BUY", "خرید"
    elif net >= 20: sig, label = "BUY_WEAK", "خرید ضعیف"
    elif net <= -60: sig, label = "SELL_STRONG", "فروش قوی"
    elif net <= -40: sig, label = "SELL", "فروش"
    elif net <= -20: sig, label = "SELL_WEAK", "فروش ضعیف"
    else: sig, label = "NEUTRAL", "خنثی"

    if sig.startswith("BUY"):
        sl = cur - a * 1.5
        tp1 = cur + (cur - sl) * 1.5
        tp2 = cur + (cur - sl) * 2.5
    elif sig.startswith("SELL"):
        sl = cur + a * 1.5
        tp1 = cur - (sl - cur) * 1.5
        tp2 = cur - (sl - cur) * 2.5
    else:
        sl = tp1 = tp2 = 0

    rr_ratio = abs(tp1-cur)/abs(sl-cur) if (sl and sl != cur) else 0

    return {
        "symbol": symbol, "timeframe": tf_key, "price": cur,
        "signal": sig, "label": label, "strength": abs(net),
        "breakdown": breakdown,
        "net_score": net, "bull": bull, "bear": bear,
        "anti_pump_active": len(anti_pump) > 0,
        "anti_pump_reasons": anti_pump,
        "reasons_bull": rb, "reasons_bear": rr,
        "suggested_sl": round(sl, 8) if sl > 0 else 0,
        "suggested_tp1": round(tp1, 8) if tp1 > 0 else 0,
        "suggested_tp2": round(tp2, 8) if tp2 > 0 else 0,
        "risk_reward": round(rr_ratio, 2) if rr_ratio > 0 else 0,
        "indicators": {
            "ema9": round(e9, 6) if e9 else None, "ema21": round(e21, 6) if e21 else None,
            "ema50": round(e50, 6) if e50 else None, "ema200": round(e200, 6) if e200 else None,
            "rsi": round(rsi_v, 1), "adx": round(adx_v, 1), "supertrend": st,
            "macd_line": round(macd_line, 6), "macd_signal": round(macd_signal, 6),
            "bb_upper": round(bb_upper, 6), "bb_lower": round(bb_lower, 6),
            "bb_position": round(bb_pct, 1), "atr": round(a, 6), "atr_pct": round(a/cur*100, 2),
            "vol_ratio": round(vr, 2), "structure": struct, "candle_pattern": pat,
        },
        "levels": {
            "support": round(sup, 6) if sup else None,
            "resistance": round(res, 6) if res else None,
            "to_resistance_pct": round((res-cur)/cur*100, 2) if res else None,
            "to_support_pct": round((cur-sup)/cur*100, 2) if sup else None,
        }
    }

def mtf_summary(symbol):
    r15 = analyze_signal(symbol, "15m")
    r1h = analyze_signal(symbol, "1h")
    r4h = analyze_signal(symbol, "4h")
    r1d = analyze_signal(symbol, "1d")   # 🆕 macro TF

    weights = {"15m": 0.15, "1h": 0.25, "4h": 0.35, "1d": 0.25}
    total = 0
    total_w = 0
    for tf_key, res in [("15m", r15), ("1h", r1h), ("4h", r4h), ("1d", r1d)]:
        if res:
            w = weights[tf_key]
            total += res["net_score"] * w
            total_w += w
    if total_w > 0:
        total = total / total_w

    tfs_list = [r15, r1h, r4h, r1d]
    tfs_valid = [s for s in tfs_list if s]
    signals = [s["signal"] for s in tfs_valid]
    buy_count = sum(1 for s in signals if s.startswith("BUY"))
    sell_count = sum(1 for s in signals if s.startswith("SELL"))
    n_valid = len(signals)
    all_buy = n_valid >= 3 and buy_count == n_valid
    all_sell = n_valid >= 3 and sell_count == n_valid

    dead_vol_count = sum(1 for tf in tfs_list if tf and tf["indicators"]["vol_ratio"] < 0.3)
    dead_market = dead_vol_count >= 2

    gates_active = sum(1 for tf in tfs_list if tf and tf.get("anti_pump_active"))

    rsi_overbought = sum(1 for tf in tfs_list
                         if tf and tf["indicators"]["rsi"] >= 75)

    if dead_market:
        overall, label = "NEUTRAL", "⏸ بازار مرده — حجم بسیار پایین"
    elif all_buy and total >= 40 and gates_active == 0:
        overall, label = "BUY_STRONG", "🚀 خرید قوی — هم‌سویی اکثریت تایم‌فریم‌ها (3+)"
    elif all_sell and total <= -40 and gates_active == 0:
        overall, label = "SELL_STRONG", "🔻 فروش قوی — هم‌سویی اکثریت تایم‌فریم‌ها (3+)"
    elif total >= 30 and gates_active <= 1 and rsi_overbought == 0:
        overall, label = "BUY", "خرید"
    elif total <= -30:
        overall, label = "SELL", "فروش"
    elif total >= 15:
        overall, label = "BUY_WEAK", "خرید ضعیف"
    elif total <= -15:
        overall, label = "SELL_WEAK", "فروش ضعیف"
    else:
        overall, label = "NEUTRAL", "خنثی — منتظر بمانید"

    # اگر گیت ضدپامپ فعال بود، برچسب تنزل پیدا کند
    if gates_active >= 2 and overall in ("BUY_STRONG", "BUY"):
        overall = "BUY_WEAK" if overall == "BUY" else "NEUTRAL"
        label = "⚠️ " + label + " (محدودشده با گیت)"

    # اگر RSI اشباع در ≥۲ تایم‌فریم
    if rsi_overbought >= 2 and overall in ("BUY_STRONG", "BUY"):
        overall = "NEUTRAL"
        label = "⏸ RSI اشباع در چند تایم‌فریم — منتظر اصلاح"

    return {
        "symbol": symbol, "overall": overall, "label": label,
        "total_score": round(total, 1), "confidence": round(min(100, abs(total)), 1),
        "alignment": {
            "all_aligned": all_buy or all_sell,
            "bull_count": sum(1 for s in signals if s.startswith("BUY")),
            "bear_count": sum(1 for s in signals if s.startswith("SELL")),
        },
        "gates_active": gates_active,
        "dead_market": dead_market,
        "rsi_overbought_tfs": rsi_overbought,
        "timeframes": {"short_15m": r15, "medium_1h": r1h, "long_4h": r4h, "macro_1d": r1d}
    }

_scan_cache = {"time": 0, "data": []}
_SCAN_TTL = 300

def scan_all_coins(force=False):
    global _scan_cache
    now = time.time()
    if not force and now - _scan_cache["time"] < _SCAN_TTL:
        return _scan_cache["data"]
    try:
        stats = requests.get(f"{NOBITEX_API}/market/stats", timeout=10).json().get('stats', {})
    except Exception:
        return []
    pairs = []
    for sym, info in stats.items():
        if not sym.endswith('-usdt'): continue
        try:
            vol = float(info.get('volumeDst') or 0)
            if vol < 100000: continue
            latest = float(info.get('latest') or 0)
            if latest <= 0: continue
            pairs.append({"symbol": sym.replace('-usdt','').upper() + "USDT", "price": latest,
                          "change_24h": float(info.get('dayChange') or 0), "volume": vol})
        except Exception: continue
    pairs.sort(key=lambda x: x['volume'], reverse=True)
    pairs = pairs[:25]
    results = []
    for p in pairs:
        try:
            m = mtf_summary(p["symbol"])
            m["price"] = p["price"]; m["change_24h"] = p["change_24h"]; m["volume"] = p["volume"]
            results.append(m)
        except Exception: continue
    results.sort(key=lambda x: x["confidence"], reverse=True)
    _scan_cache = {"time": now, "data": results}
    return results

def list_tradable_coins():
    try:
        stats = requests.get(f"{NOBITEX_API}/market/stats", timeout=10).json().get('stats', {})
    except Exception:
        return []
    coins = []
    for sym, info in stats.items():
        if not sym.endswith('-usdt'):
            continue
        try:
            vol = float(info.get('volumeDst') or 0)
            if vol < 1000:  # 🆕 relaxed from 50000 (includes low-vol coins like JASMY)
                continue
            latest = float(info.get('latest') or 0)
            if latest <= 0:
                continue
            coins.append({
                "symbol": sym.replace('-usdt', '').upper() + "USDT",
                "name": sym.replace('-usdt', '').upper(),
                "price": latest,
                "change_24h": float(info.get('dayChange') or 0),
                "volume_usdt": vol,
            })
        except Exception:
            continue
    coins.sort(key=lambda x: x['volume_usdt'], reverse=True)
    # 🆕 return all coins (was [:60])
    return coins
