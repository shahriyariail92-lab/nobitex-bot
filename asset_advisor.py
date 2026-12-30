"""
asset_advisor.py — Comprehensive Held-Asset Advisor (v8.0.3)
============================================================
Fixes over v8.0.2:
- A1: neckline computed on sliced data (h[-lookback:], l[-lookback:]) in all pattern detectors
- A3: TP1 guaranteed below resistance in non-breakout mode, never contradicting breakout logic
- A5: confidence weighted by data depth (data_factor)
- A7: obv_trend fixed for negative OBV values
- A8: stoch_kd loop range fixed
- A10: fibonacci direction handled safely
"""

import time
import requests

NOBITEX_API = "https://apiv2.nobitex.ir"
TF_MAP = {"15m": 15, "1h": 60, "4h": 240, "1d": 1440}

# ═══════════════════════════════════════════
# اندیکاتورها
# ═══════════════════════════════════════════
def ema(p, n):
    if len(p) < n: return None
    k = 2/(n+1); v = sum(p[:n])/n
    for x in p[n:]: v = (x-v)*k + v
    return v

def sma(p, n):
    if len(p) < n: return None
    return sum(p[-n:])/n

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
    pdi = (sum(pdm[-n:])/n)/a*100
    mdi = (sum(mdm[-n:])/n)/a*100
    return abs(pdi-mdi)/(pdi+mdi)*100 if (pdi+mdi) > 0 else 0

def macd_line_signal(c):
    if len(c) < 26: return None, None, None
    e12 = ema(c, 12); e26 = ema(c, 26)
    if e12 is None or e26 is None: return None, None, None
    line = e12 - e26
    hist = []
    for i in range(9, len(c)):
        fe = ema(c[:i+1], 12); se = ema(c[:i+1], 26)
        if fe is not None and se is not None: hist.append(fe - se)
    sig = sum(hist[-9:])/9 if len(hist) >= 9 else line*0.9
    return line, sig, line - sig

def bollinger(c, n=20, sd_mult=2):
    if len(c) < n: return None, None, None
    s = sma(c, n)
    var = sum((x-s)**2 for x in c[-n:])/n
    sd = var**0.5
    return s - sd_mult*sd, s, s + sd_mult*sd

def stoch_kd(h, l, c, n=14, d=3):
    # A8 fix: proper start range
    if len(c) < n + d: return None, None
    ks = []
    start = max(n, len(c) - 10)
    for i in range(start, len(c)):
        low_n = min(l[i-n+1:i+1]); high_n = max(h[i-n+1:i+1])
        if high_n == low_n: continue
        k = (c[i] - low_n) / (high_n - low_n) * 100
        ks.append(k)
    if len(ks) < d: return None, None
    d_val = sum(ks[-d:])/d
    return ks[-1], d_val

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

def obv_trend(h, l, c, v, lookback=20):
    # A7 fix: safe for negative OBV
    if len(c) < lookback + 1: return "flat"
    obv_vals = [0]
    for i in range(1, len(c)):
        if c[i] > c[i-1]: obv_vals.append(obv_vals[-1] + v[i])
        elif c[i] < c[i-1]: obv_vals.append(obv_vals[-1] - v[i])
        else: obv_vals.append(obv_vals[-1])
    recent = obv_vals[-lookback:]
    diff = recent[-1] - recent[0]
    scale = max(abs(recent[0]), 1e-8)
    ratio = diff / scale
    if ratio > 0.05: return "up"
    if ratio < -0.05: return "down"
    return "flat"

# ═══════════════════════════════════════════
# ساختار، S/R، فیبوناچی
# ═══════════════════════════════════════════
def find_pivots(h, l, lb=3):
    out = []
    for i in range(lb, len(h) - lb):
        if all(h[i] >= h[j] for j in range(i-lb, i+lb+1) if j != i):
            out.append({"idx": i, "price": h[i], "type": "high"})
        if all(l[i] <= l[j] for j in range(i-lb, i+lb+1) if j != i):
            out.append({"idx": i, "price": l[i], "type": "low"})
    return out

def cluster_levels(pivots, tolerance_pct=1.0):
    if not pivots: return []
    prices = sorted([p["price"] for p in pivots])
    clusters = []
    for price in prices:
        if clusters and abs(price - clusters[-1]["center"])/clusters[-1]["center"]*100 <= tolerance_pct:
            c = clusters[-1]
            c["members"].append(price)
            c["center"] = sum(c["members"])/len(c["members"])
        else:
            clusters.append({"center": price, "members": [price]})
    return [{"level": round(c["center"], 8), "strength": len(c["members"])} for c in clusters]

def get_sr_levels(h, l, cur, lookback_bars=100):
    h_slice = h[-lookback_bars:]; l_slice = l[-lookback_bars:]
    pivots = find_pivots(h_slice, l_slice, 3)
    highs_p = [p for p in pivots if p["type"] == "high" and p["price"] > cur]
    lows_p = [p for p in pivots if p["type"] == "low" and p["price"] < cur]
    res_clusters = cluster_levels(highs_p, 1.0)
    sup_clusters = cluster_levels(lows_p, 1.0)
    res_clusters.sort(key=lambda x: x["level"])
    sup_clusters.sort(key=lambda x: x["level"], reverse=True)
    return sup_clusters[:3], res_clusters[:3]

def fibonacci_levels(high, low):
    diff = abs(high - low)
    hi, lo = max(high, low), min(high, low)
    return {
        "0.236": round(hi - diff * 0.236, 8),
        "0.382": round(hi - diff * 0.382, 8),
        "0.500": round(hi - diff * 0.500, 8),
        "0.618": round(hi - diff * 0.618, 8),
        "0.786": round(hi - diff * 0.786, 8),
    }

def last_swing(h, l, lookback=50):
    if len(h) < lookback: return None, None
    h_slice = h[-lookback:]; l_slice = l[-lookback:]
    return float(max(h_slice)), float(min(l_slice))

# ═══════════════════════════════════════════
# تشخیص الگوها (A1 fixed: slice neckline)
# ═══════════════════════════════════════════
def detect_double_top(h, l, c, lookback=80):
    h_slice = h[-lookback:]; l_slice = l[-lookback:]
    piv = find_pivots(h_slice, l_slice, 3)
    hp = [p for p in piv if p["type"] == "high"]
    if len(hp) < 2: return None
    p1, p2 = hp[-2], hp[-1]
    if abs(p1["price"] - p2["price"])/p1["price"]*100 > 2.0: return None
    if p2["idx"] - p1["idx"] < 5: return None
    neckline = min(l_slice[p1["idx"]:p2["idx"]]) if p2["idx"] > p1["idx"] else None
    if not neckline: return None
    if (p1["price"] - neckline)/p1["price"]*100 < 1.5: return None
    confirmed = c[-1] < neckline
    return {
        "name": "Double Top", "name_fa": "سقف دوقلو",
        "type": "bearish", "confirmed": confirmed,
        "level": round((p1["price"] + p2["price"])/2, 8),
        "neckline": round(neckline, 8),
        "desc": f"سقف دوقلو ~{round((p1['price']+p2['price'])/2, 6)}؛ گردن {round(neckline,6)}"
                + (" — تأیید شده" if confirmed else " — در انتظار شکست")
    }

def detect_double_bottom(h, l, c, lookback=80):
    h_slice = h[-lookback:]; l_slice = l[-lookback:]
    piv = find_pivots(h_slice, l_slice, 3)
    lp = [p for p in piv if p["type"] == "low"]
    if len(lp) < 2: return None
    p1, p2 = lp[-2], lp[-1]
    if abs(p1["price"] - p2["price"])/p1["price"]*100 > 2.0: return None
    if p2["idx"] - p1["idx"] < 5: return None
    neckline = max(h_slice[p1["idx"]:p2["idx"]]) if p2["idx"] > p1["idx"] else None
    if not neckline: return None
    if (neckline - p1["price"])/p1["price"]*100 < 1.5: return None
    confirmed = c[-1] > neckline
    return {
        "name": "Double Bottom", "name_fa": "کف دوقلو",
        "type": "bullish", "confirmed": confirmed,
        "level": round((p1["price"] + p2["price"])/2, 8),
        "neckline": round(neckline, 8),
        "desc": f"کف دوقلو ~{round((p1['price']+p2['price'])/2, 6)}؛ گردن {round(neckline,6)}"
                + (" — تأیید شده" if confirmed else " — در انتظار شکست")
    }

def detect_hs(h, l, c, lookback=100):
    h_slice = h[-lookback:]; l_slice = l[-lookback:]
    piv = find_pivots(h_slice, l_slice, 3)
    hp = [p for p in piv if p["type"] == "high"]
    if len(hp) < 3: return None
    s1, hd, s2 = hp[-3], hp[-2], hp[-1]
    if hd["price"] <= max(s1["price"], s2["price"]) * 1.02: return None
    if abs(s1["price"] - s2["price"])/s1["price"]*100 > 3.0: return None
    if not (s1["idx"] < hd["idx"] < s2["idx"]): return None
    neckline = min(l_slice[s1["idx"]:s2["idx"]])
    confirmed = c[-1] < neckline
    return {
        "name": "Head & Shoulders", "name_fa": "سر و شانه",
        "type": "bearish", "confirmed": confirmed,
        "level": round(hd["price"], 8),
        "neckline": round(neckline, 8),
        "desc": f"سر و شانه در {round(hd['price'], 6)}؛ گردن {round(neckline,6)}"
                + (" — تأیید شده" if confirmed else " — در انتظار")
    }

def detect_inverse_hs(h, l, c, lookback=100):
    h_slice = h[-lookback:]; l_slice = l[-lookback:]
    piv = find_pivots(h_slice, l_slice, 3)
    lp = [p for p in piv if p["type"] == "low"]
    if len(lp) < 3: return None
    s1, hd, s2 = lp[-3], lp[-2], lp[-1]
    if hd["price"] >= min(s1["price"], s2["price"]) * 0.98: return None
    if abs(s1["price"] - s2["price"])/s1["price"]*100 > 3.0: return None
    if not (s1["idx"] < hd["idx"] < s2["idx"]): return None
    neckline = max(h_slice[s1["idx"]:s2["idx"]])
    confirmed = c[-1] > neckline
    return {
        "name": "Inverse Head & Shoulders", "name_fa": "سر و شانه معکوس",
        "type": "bullish", "confirmed": confirmed,
        "level": round(hd["price"], 8),
        "neckline": round(neckline, 8),
        "desc": f"سر و شانه معکوس در {round(hd['price'], 6)}؛ گردن {round(neckline,6)}"
                + (" — تأیید شده" if confirmed else " — در انتظار")
    }

def detect_triangle(h, l, c=None, lookback=60):
    piv = find_pivots(h[-lookback:], l[-lookback:], 3)
    hp = [p for p in piv if p["type"] == "high"][-3:]
    lp = [p for p in piv if p["type"] == "low"][-3:]
    if len(hp) < 3 or len(lp) < 3: return None
    highs_dec = hp[-1]["price"] < hp[-2]["price"] < hp[-3]["price"]
    lows_inc = lp[-1]["price"] > lp[-2]["price"] > lp[-3]["price"]
    if highs_dec and lows_inc:
        return {"name": "Symmetrical Triangle", "name_fa": "مثلث متقارن",
                "type": "neutral", "confirmed": False,
                "desc": "مثلث متقارن — منتظر شکست با حجم"}
    highs_flat = abs(hp[-1]["price"] - hp[-3]["price"])/hp[-3]["price"]*100 < 1.5
    if highs_flat and lows_inc:
        return {"name": "Ascending Triangle", "name_fa": "مثلث صعودی",
                "type": "bullish", "confirmed": False,
                "desc": "مثلث صعودی — فشار خرید"}
    lows_flat = abs(lp[-1]["price"] - lp[-3]["price"])/lp[-3]["price"]*100 < 1.5
    if lows_flat and highs_dec:
        return {"name": "Descending Triangle", "name_fa": "مثلث نزولی",
                "type": "bearish", "confirmed": False,
                "desc": "مثلث نزولی — فشار فروش"}
    return None

def detect_flag(h, l, c=None, lookback=40):
    if len(c) < lookback + 15: return None
    impulse = (c[-lookback-5] - c[-lookback-15])/c[-lookback-15]*100 if len(c) > lookback+15 else 0
    consol_range = (max(h[-lookback:]) - min(l[-lookback:]))/c[-1]*100
    if abs(impulse) > 4.0 and consol_range < 2.5:
        if impulse > 0:
            return {"name": "Bull Flag", "name_fa": "پرچم صعودی",
                    "type": "bullish", "confirmed": False,
                    "desc": f"پرچم صعودی پس از حرکت +{round(impulse,1)}٪"}
        else:
            return {"name": "Bear Flag", "name_fa": "پرچم نزولی",
                    "type": "bearish", "confirmed": False,
                    "desc": f"پرچم نزولی پس از حرکت {round(impulse,1)}٪"}
    return None

def detect_breakout(h, l, c, v, lookback=20):
    if len(c) < lookback + 2: return None
    prev_high = max(h[-lookback-1:-1])
    prev_low = min(l[-lookback-1:-1])
    avg_v = sum(v[-lookback-1:-1])/lookback
    vr = v[-1]/avg_v if avg_v > 0 else 1
    if c[-1] > prev_high and vr > 1.5:
        return {"name": "Breakout", "name_fa": "شکست صعودی",
                "type": "bullish", "confirmed": True,
                "level": round(prev_high, 8),
                "desc": f"شکست سقف {round(prev_high, 6)} با حجم {round(vr,2)}x"}
    if c[-1] < prev_low and vr > 1.5:
        return {"name": "Breakdown", "name_fa": "شکست نزولی",
                "type": "bearish", "confirmed": True,
                "level": round(prev_low, 8),
                "desc": f"شکست کف {round(prev_low, 6)} با حجم {round(vr,2)}x"}
    return None

def detect_ema_cross(c):
    if len(c) < 200: return None
    e50 = ema(c[:-1], 50); e50_prev = ema(c[:-2], 50)
    e200 = ema(c[:-1], 200); e200_prev = ema(c[:-2], 200)
    if not (e50 and e200 and e50_prev and e200_prev): return None
    if e50 > e200 and e50_prev <= e200_prev:
        return {"name": "Golden Cross", "name_fa": "کراس طلایی",
                "type": "bullish", "confirmed": True,
                "desc": "EMA50 از EMA200 بالا عبور کرد — سیگنال صعودی بلندمدت"}
    if e50 < e200 and e50_prev >= e200_prev:
        return {"name": "Death Cross", "name_fa": "کراس مرگ",
                "type": "bearish", "confirmed": True,
                "desc": "EMA50 از EMA200 پایین عبور کرد — سیگنال نزولی بلندمدت"}
    return None

# ═══════════════════════════════════════════
# دریافت داده
# ═══════════════════════════════════════════
def fetch_ohlc(symbol, resolution, limit=250):
    end = int(time.time())
    start = end - limit * resolution * 60
    url = f"{NOBITEX_API}/market/udf/history?symbol={symbol}&resolution={resolution}&from={start}&to={end}"
    try:
        r = requests.get(url, timeout=10)
        if r.status_code == 200 and r.json().get("s") == "ok":
            d = r.json()
            return {"t": d["t"], "o": d["o"], "h": d["h"], "l": d["l"], "c": d["c"], "v": d["v"]}
    except Exception:
        pass
    return None

# ═══════════════════════════════════════════
# تحلیل جامع
# ═══════════════════════════════════════════


def _classify_setup(score, adx_v, atr_pct, cur, e50, e200, rsi_v):
    """
    Classify market setup: LONG / SHORT / RANGE / WAIT
    Returns (type, label_fa, color, reason, confidence_0_100, direction)
    """
    # 1) RANGE: no clear trend OR dead market
    if adx_v < 20 or atr_pct < 0.8:
        reasons = []
        if adx_v < 20: reasons.append(f"ADX {adx_v:.1f} < 20")
        if atr_pct < 0.8: reasons.append(f"ATR {atr_pct:.2f}% < 0.8%")
        return ("RANGE", "🔵 بازار رِنج - بدون جهت", "#F59E0B",
                " · ".join(reasons), 60, "range")

    # 2) LONG setup
    if e200 is not None and e50 is not None and cur > e200 and e50 > e200 and score >= 15 and rsi_v < 75:
        conf = min(100, 50 + abs(int(score)) + (10 if adx_v >= 30 else 5))
        return ("LONG", "🟢 ستاپ لانگ - ورود خرید", "#10B981",
                f"قیمت>EMA200 · EMA50>EMA200 · امتیاز {score:+.0f} · ADX {adx_v:.1f}",
                conf, "long")

    # 3) SHORT setup
    if e200 is not None and e50 is not None and cur < e200 and e50 < e200 and score <= -15 and rsi_v > 25:
        conf = min(100, 50 + abs(int(score)) + (10 if adx_v >= 30 else 5))
        return ("SHORT", "🔴 ستاپ شورت - ورود فروش", "#EF4444",
                f"قیمت<EMA200 · EMA50<EMA200 · امتیاز {score:+.0f} · ADX {adx_v:.1f}",
                conf, "short")

    # 4) WAIT
    return ("WAIT", "⏸ منتظر سیگنال بهتر", "#64748B",
            f"شرایط کافی نیست (امتیاز {score:+.0f}, ADX {adx_v:.1f})",
            30, "wait")


def analyze_asset(symbol, entry_price=None, tf_key="1h"):
    tf = TF_MAP.get(tf_key, 60)
    o = fetch_ohlc(symbol, tf, 250)
    if not o or len(o["c"]) < 100:
        return {"error": "داده کافی برای تحلیل وجود ندارد", "symbol": symbol}

    c, h, l, v = o["c"], o["h"], o["l"], o["v"]
    cur = c[-1]
    a = atr(h, l, c, 14)
    if not a:
        return {"error": "ATR محاسبه نشد", "symbol": symbol}

    e9 = ema(c, 9); e21 = ema(c, 21); e50 = ema(c, 50); e200 = ema(c, 200)
    rsi_v = rsi(c)
    adx_v = adx(h, l, c)
    ml, ms, mh = macd_line_signal(c)
    bbl, bbm, bbu = bollinger(c)
    k, d = stoch_kd(h, l, c)
    st = supertrend(h, l, c)
    avg_v = sum(v[-20:])/20 if sum(v[-20:]) > 0 else 1
    vr = v[-1]/avg_v if avg_v > 0 else 1
    obv_t = obv_trend(h, l, c, v)
    atr_pct = a / cur * 100 if cur > 0 else 0

    sup_clusters, res_clusters = get_sr_levels(h, l, cur, 100)
    near_sup = sup_clusters[0]["level"] if sup_clusters else None
    near_res = res_clusters[0]["level"] if res_clusters else None

    swing_high, swing_low = last_swing(h, l, 50)
    fibs = fibonacci_levels(swing_high, swing_low) if swing_high and swing_low else None

    # الگوها
    patterns = []
    for detector in (detect_double_top, detect_double_bottom, detect_hs, detect_inverse_hs,
                     detect_triangle, detect_flag):
        r = detector(h, l, c)
        if r: patterns.append(r)
    r_brk = detect_breakout(h, l, c, v)
    if r_brk: patterns.append(r_brk)
    r_cross = detect_ema_cross(c)
    if r_cross: patterns.append(r_cross)

    # رفع تناقض سقف/کف دوقلو
    has_dt = any("double_top" in p["name"].lower().replace(" ", "_") for p in patterns)
    has_db = any("double_bottom" in p["name"].lower().replace(" ", "_") for p in patterns)
    if has_dt and has_db:
        confirmed_pat = [p for p in patterns if p.get("confirmed")]
        if confirmed_pat:
            patterns = confirmed_pat
        else:
            def distance_to_neck(p):
                nl = p.get("neckline")
                return abs(cur - nl) if nl else 999
            pattern_dt = next((p for p in patterns if "double_top" in p["name"].lower().replace(" ", "_")), None)
            pattern_db = next((p for p in patterns if "double_bottom" in p["name"].lower().replace(" ", "_")), None)
            if pattern_dt and pattern_db:
                if distance_to_neck(pattern_dt) < distance_to_neck(pattern_db):
                    patterns = [p for p in patterns if p is not pattern_db]
                else:
                    patterns = [p for p in patterns if p is not pattern_dt]

    # امتیازدهی
    bull = 0; bear = 0
    reasons = []

    if e9 and e21 and e50:
        if cur > e9 > e21 > e50: bull += 25; reasons.append({"type": "bull", "text": "EMA کامل صعودی (قیمت>9>21>50)"})
        elif cur < e9 < e21 < e50: bear += 25; reasons.append({"type": "bear", "text": "EMA کامل نزولی (قیمت<9<21<50)"})
        elif e9 > e21 > e50: bull += 15; reasons.append({"type": "bull", "text": "EMA9>21>50"})
        elif e9 < e21 < e50: bear += 15; reasons.append({"type": "bear", "text": "EMA9<21<50"})

    if e200:
        if cur > e200 * 1.02: bull += 15; reasons.append({"type": "bull", "text": "قیمت بالای EMA200"})
        elif cur < e200 * 0.98: bear += 15; reasons.append({"type": "bear", "text": "قیمت زیر EMA200"})

    if rsi_v >= 80: bear += 30; reasons.append({"type": "bear", "text": f"RSI اشباع خرید شدید ({rsi_v:.1f}) — خطر ریزش"})
    elif rsi_v >= 70: bear += 15; reasons.append({"type": "bear", "text": f"RSI اشباع خرید ({rsi_v:.1f})"})
    elif rsi_v <= 20: bull += 25; reasons.append({"type": "bull", "text": f"RSI اشباع فروش شدید ({rsi_v:.1f}) — فرصت"})
    elif rsi_v <= 30: bull += 15; reasons.append({"type": "bull", "text": f"RSI اشباع فروش ({rsi_v:.1f})"})
    elif rsi_v > 55: bull += 8; reasons.append({"type": "bull", "text": f"RSI بالای 55 ({rsi_v:.1f})"})
    elif rsi_v < 45: bear += 8; reasons.append({"type": "bear", "text": f"RSI زیر 45 ({rsi_v:.1f})"})

    if ml is not None and ms is not None:
        if ml > ms and ml > 0: bull += 15; reasons.append({"type": "bull", "text": "MACD صعودی و مثبت"})
        elif ml > ms: bull += 8; reasons.append({"type": "bull", "text": "کراس صعودی MACD"})
        elif ml < ms and ml < 0: bear += 15; reasons.append({"type": "bear", "text": "MACD نزولی و منفی"})
        elif ml < ms: bear += 8; reasons.append({"type": "bear", "text": "کراس نزولی MACD"})

    if st == 1: bull += 15; reasons.append({"type": "bull", "text": "Supertrend صعودی"})
    elif st == -1: bear += 15; reasons.append({"type": "bear", "text": "Supertrend نزولی"})

    if adx_v > 30:
        if bull > bear: bull += 10; reasons.append({"type": "bull", "text": f"روند قوی (ADX {adx_v:.1f})"})
        else: bear += 10; reasons.append({"type": "bear", "text": f"روند نزولی قوی (ADX {adx_v:.1f})"})
    elif adx_v < 20:
        reasons.append({"type": "neutral", "text": f"بازار بی‌روند (ADX {adx_v:.1f})"})

    piv = find_pivots(h[-100:], l[-100:], 3)
    hp = [p for p in piv if p["type"] == "high"][-2:]
    lp = [p for p in piv if p["type"] == "low"][-2:]
    if len(hp) == 2 and len(lp) == 2:
        if hp[-1]["price"] > hp[-2]["price"] and lp[-1]["price"] > lp[-2]["price"]:
            bull += 15; reasons.append({"type": "bull", "text": "ساختار HH/HL (روند صعودی)"})
        elif hp[-1]["price"] < hp[-2]["price"] and lp[-1]["price"] < lp[-2]["price"]:
            bear += 15; reasons.append({"type": "bear", "text": "ساختار LH/LL (روند نزولی)"})

    for p in patterns:
        if p["type"] == "bullish":
            w = 20 if p.get("confirmed") else 10
            bull += w
            reasons.append({"type": "bull", "text": f"الگوی {p['name_fa']} ({p['desc']})"})
        elif p["type"] == "bearish":
            w = 20 if p.get("confirmed") else 10
            bear += w
            reasons.append({"type": "bear", "text": f"الگوی {p['name_fa']} ({p['desc']})"})

    if vr > 2.0:
        if c[-1] > c[-2]: bull += 10; reasons.append({"type": "bull", "text": f"حجم انفجاری خرید ({vr:.1f}x)"})
        else: bear += 10; reasons.append({"type": "bear", "text": f"حجم انفجاری فروش ({vr:.1f}x)"})
    if vr < 0.3:
        reasons.append({"type": "bear", "text": f"⚠️ حجم بسیار پایین ({vr:.2f}x) — بازار مرده"})
        bear += 20
    if obv_t == "up": bull += 5
    elif obv_t == "down": bear += 5

    if bbu and bbl and bbu > bbl:
        bb_pct = (cur - bbl)/(bbu - bbl)*100
        if bb_pct > 90: bear += 15; reasons.append({"type": "bear", "text": f"چسبیده به باند بالای BB ({bb_pct:.0f}%)"})
        elif bb_pct < 10: bull += 15; reasons.append({"type": "bull", "text": f"چسبیده به باند پایین BB ({bb_pct:.0f}%)"})

    if near_res and near_sup:
        room_up = (near_res - cur)/cur*100
        room_dn = (cur - near_sup)/cur*100
        if room_up < 1.5: bear += 15; reasons.append({"type": "bear", "text": f"مقاومت نزدیک ({room_up:.1f}%)"})
        if room_dn < 1.5: bull += 10; reasons.append({"type": "bull", "text": f"حمایت نزدیک ({room_dn:.1f}%)"})

    if fibs:
        near_fib = None
        for k_, lvl in fibs.items():
            if abs(cur - lvl)/cur*100 < 1.0:
                near_fib = k_; break
        if near_fib in ("0.382", "0.500", "0.618"):
            bull += 8; reasons.append({"type": "bull", "text": f"روی حمایت فیبوناچی {near_fib}"})

    total = bull + bear
    net = bull - bear
    score = round(net / max(total, 1) * 100, 1) if total > 0 else 0

    # 🆕 تشخیص ستاپ بازار (LONG / SHORT / RANGE / WAIT)
    setup_type, setup_label, setup_color, setup_reason, setup_conf, direction = _classify_setup(
        score, adx_v, atr_pct, cur, e50, e200, rsi_v
    )
    range_bounds = None
    if setup_type == "RANGE" and near_sup and near_res and near_res > near_sup:
        range_bounds = {
            "support": round(near_sup, 8),
            "resistance": round(near_res, 8),
            "mid": round((near_sup + near_res) / 2, 8),
            "width_pct": round((near_res - near_sup) / cur * 100, 2) if cur > 0 else 0,
        }


    # گیت ضد رِنج
    range_veto = []
    if adx_v < 20:
        range_veto.append(f"ADX {adx_v:.1f} < 20")
    if atr_pct < 0.8:
        range_veto.append(f"ATR {atr_pct:.2f}% < 0.8%")
    if range_veto:
        reasons.append({"type": "bear", "text": "⚠️ گیت ضد رِنج: " + " · ".join(range_veto)})
        if score > 15:
            score = 15.0

    # حالت Breakout
    breakout_mode = False
    if near_res and a > 0 and direction != "short":
        res_room_atr = (near_res - cur) / a
        if res_room_atr < 1.5:
            breakout_mode = True
            reasons.append({"type": "bull", "text": f"🎯 حالت Breakout: مقاومت {round(near_res, 6)} فقط {round(res_room_atr, 1)} ATR بالاتر"})

    # 🆕 breakdown_mode for SHORT (mirror)
    breakdown_mode = False
    if direction == "short" and near_sup and a > 0:
        sup_room_atr = (cur - near_sup) / a
        if sup_room_atr < 1.5:
            breakdown_mode = True
            reasons.append({"type": "bear", "text": f"🎯 حالت Breakdown: حمایت {round(near_sup, 6)} فقط {round(sup_room_atr, 1)} ATR پایین‌تر"})

    # محاسبه SL/TP بر اساس direction (long / short / range)
    if direction == "short":
        sl = cur + a * 1.8
        if near_res and near_res > cur and (near_res - cur) > a * 0.5:
            sl = min(sl, near_res + a * 0.3)
        tp1 = cur - a * 1.5
        if near_sup and near_sup < cur:
            sup_room_atr = (cur - near_sup) / a
            if sup_room_atr >= 1.5:
                pass
            elif sup_room_atr >= 0.8:
                tp1 = max(near_sup + a * 0.2, cur - a * 1.5)
            else:
                tp1 = cur - a * 0.8
        tp2 = cur - a * 3.0
        tp3 = cur - a * 5.0
        max_tp1 = cur - a * 0.8
        if tp1 > max_tp1:
            tp1 = max_tp1
    elif direction == "range":
        sl = 0
        tp1 = 0
        tp2 = 0
        tp3 = 0
    else:
        if breakout_mode:
            sl = cur - a * 1.5
            if near_sup and near_sup < cur and (cur - near_sup) > a * 0.5:
                sl = max(sl, near_sup - a * 0.3)
            measured_move = (near_res - swing_low) if (swing_low and near_res and near_res > swing_low) else a * 2.0
            tp1 = near_res + measured_move * 0.5
            tp2 = near_res + measured_move * 1.0
            tp3 = near_res + measured_move * 1.5
        else:
            sl = cur - a * 1.8
            if near_sup and near_sup < cur and (cur - near_sup) > a * 0.5:
                sl = max(sl, near_sup - a * 0.3)
            tp1_base = cur + a * 1.5
            if near_res and near_res > cur:
                res_room_atr = (near_res - cur) / a
                if res_room_atr >= 1.2:
                    tp1 = min(tp1_base, near_res - a * 0.2)
                else:
                    tp1 = max(tp1_base, cur + a * 1.2)
            else:
                tp1 = tp1_base
            tp2 = cur + a * 3.0
            tp3 = cur + a * 5.0
        min_tp1 = cur + a * 0.8
        if tp1 < min_tp1:
            candidate = cur + a * 1.2
            if near_res and near_res > cur and not breakout_mode:
                tp1 = min(candidate, near_res - a * 0.1)
                if tp1 < min_tp1:
                    tp1 = min_tp1
            else:
                tp1 = candidate
    
    if direction in ("long", "short") and sl > 0 and tp1 > 0:
        risk_dist = abs(cur - sl)
        reward_dist = abs(tp1 - cur)
        rr_raw = (reward_dist / risk_dist) if risk_dist > 0 else 0
        rr_net = ((reward_dist - cur * 0.007) / risk_dist) if risk_dist > 0 else 0
    else:
        rr_raw = 0
        rr_net = 0

    if direction == "short":
        if rr_net >= 1.2:
            rec, rec_label, rec_color = "SHORT", "🔴 ستاپ شورت — ورود فروش", "#EF4444"
        elif breakdown_mode:
            rec, rec_label, rec_color = "WAIT", "⏸ منتظر شکست حمایت بمانید", "#F59E0B"
        else:
            rec, rec_label, rec_color = "WAIT", "⏸ R:R ضعیف — ورود توصیه نمی‌شود", "#F59E0B"
    elif breakout_mode:
        rec, rec_label, rec_color = "BREAKOUT_WATCH", "🎯 آماده شکست — منتظر تایید بمانید", "#06B6D4"
    elif rr_net < 1.0 and score > 0:
        rec, rec_label, rec_color = "HOLD", "⏸ R:R ضعیف — ورود توصیه نمی‌شود", "#F59E0B"
    elif score >= 50:
        rec, rec_label, rec_color = "STRONG_BUY", "🚀 خرید قوی — فرصت مناسب", "#10B981"
    elif score >= 30:
        rec, rec_label, rec_color = "BUY", "✅ خرید/افزودن", "#34D399"
    elif score >= -20:
        rec, rec_label, rec_color = "HOLD", "⏸ نگهداری و انتظار", "#F59E0B"
    elif score >= -50:
        rec, rec_label, rec_color = "REDUCE", "⚠️ کاهش تدریجی / بخشی بفروش", "#F97316"
    else:
        rec, rec_label, rec_color = "SELL", "🔻 فروش — خروج توصیه می‌شود", "#EF4444"


    # 🆕 RANGE/WAIT: recommendation must be WAIT (no new entry)
    if setup_type == "RANGE":
        rec = "WAIT"
        rec_label = "⏸ بازار رِنج — منتظر شکست معتبر بمانید"
        rec_color = "#F59E0B"
    elif setup_type == "WAIT":
        rec = "WAIT"
        rec_label = "⏸ منتظر سیگنال بهتر بمانید"
        rec_color = "#64748B"
    # 🆕 تشخیص تضاد الگو و سیگنال (تأییدشده و در انتظار)
    conflict_warning = None
    bull_all = [p for p in patterns if p.get("type") == "bullish"]
    bear_all = [p for p in patterns if p.get("type") == "bearish"]
    if rec in ("STRONG_BUY", "BUY") and bear_all:
        p0 = bear_all[0]
        st_fa = "تأییدشده" if p0.get("confirmed") else "در انتظار"
        conflict_warning = f"⚠️ تضاد: الگوی نزولی {st_fa} ({p0['name_fa']}) در برابر سیگنال خرید — احتیاط"
    elif rec in ("SELL", "REDUCE") and bull_all:
        p0 = bull_all[0]
        st_fa = "تأییدشده" if p0.get("confirmed") else "در انتظار شکست"
        conflict_warning = f"⚠️ تضاد: الگوی صعودی {st_fa} ({p0['name_fa']}) در برابر سیگنال نزولی — این سیگنال فقط برای کاهش/خروج اسپات است، نه شورت"

    # A5: confidence weighted by data depth
    data_factor = min(1.0, len(c) / 200.0)
    confidence = round(min(100, abs(score) * data_factor), 1)

    pnl_pct = None
    if entry_price and entry_price > 0:
        pnl_pct = round((cur - entry_price)/entry_price*100, 2)

    if entry_price and entry_price > 0:
        if pnl_pct >= 15 and rsi_v > 70:
            action = "TAKE_PARTIAL_PROFIT"
            action_label = "💰 بخشی از سود را نقد کنید (RSI اشباع + سود بالا)"
            action_color = "#10B981"
        elif pnl_pct <= -8 and score < -30:
            action = "STOP_LOSS"
            action_label = "🛑 حد ضرر فعال کنید — ساختار شکسته"
            action_color = "#EF4444"
        elif score <= -50:
            action = "SELL"
            action_label = "🔻 بفروشید — تحلیل نزولی قوی"
            action_color = "#EF4444"
        elif score >= 40:
            action = "HOLD_OR_ADD"
            action_label = "✅ نگه دارید یا بیفزایید — تحلیل صعودی"
            action_color = "#10B981"
        else:
            action = "HOLD"
            action_label = "⏸ نگه دارید و منتظر باشید"
            action_color = "#F59E0B"
    else:
        if direction == "short":
            if rr_net >= 1.2:
                action = "SHORT_ENTRY"
                action_label = f"🔴 ورود شورت ~${round(cur, 6)} | SL ${round(sl, 6)} | TP1 ${round(tp1, 6)}"
                action_color = "#EF4444"
            elif breakdown_mode and near_sup:
                action = "WAIT_BREAKDOWN"
                action_label = f"⏸ منتظر شکست حمایت ${round(near_sup, 6)} با حجم ۲x بمانید"
                action_color = "#06B6D4"
            else:
                action = "WAIT_RR"
                action_label = "⏸ R:R ضعیف — منتظر پولبک/شرایط بهتر بمانید"
                action_color = "#F59E0B"
        elif breakout_mode:
            action = "WAIT_BREAKOUT"
            action_label = f"⏸ منتظر کلوز بالای ${round(near_res, 6)} با حجم ۲x بمانید"
            action_color = "#06B6D4"
        elif rr_net < 1.0 and score > 0:
            action = "WAIT_RR"
            action_label = "⏸ R:R ضعیف — منتظر پولبک بهتر بمانید"
            action_color = "#F59E0B"
        elif score >= 30:
            action = "CONSIDER_BUY"
            action_label = "🟢 ورود/خرید قابل بررسی است"
            action_color = "#10B981"
        elif score <= -40:
            action = "AVOID"
            action_label = "🔴 ورود توصیه نمی‌شود — روند نزولی"
            action_color = "#EF4444"
        else:
            action = "WAIT"
            action_label = "⏸ منتظر سیگنال بهتر بمانید"
            action_color = "#F59E0B"

    retest_plan = None
    if breakout_mode and near_res and direction != "short":
        retest_plan = {
            "trigger": f"کلوز بالای ${round(near_res, 6)} با حجم > 2x",
            "entry_zone": f"${round(near_res, 6)} - ${round(near_res + a*0.3, 6)}",
            "sl_after_breakout": round(near_res - a * 0.5, 8),
            "tp_after_breakout": round(near_res + a * 3.0, 8),
            "note": "پس از شکست، منتظر پولبک به مقاومت قبلی و تایید کندل برگشتی بمانید"
        }

    trailing_guide = None
    if entry_price and pnl_pct is not None and pnl_pct > 3:
        trailing_sl = cur - a * 2.0
        if trailing_sl > entry_price:
            trailing_guide = {
                "current_sl": round(sl, 8),
                "suggested_trailing": round(trailing_sl, 8),
                "breakeven": round(entry_price, 8),
                "note": f"با حرکت قیمت، SL را به {round(trailing_sl, 6)} بکشید (۲ ATR پایین‌تر)"
            }

    trend_desc = "صعودی" if score > 20 else "نزولی" if score < -20 else "خنثی"
    summary = (
        f"دارایی در روند {trend_desc} است (امتیاز {score:+.0f}). "
        f"RSI {rsi_v:.1f}، ADX {adx_v:.1f}، ATR {atr_pct:.1f}%. "
        f"{'فشار خرید غالب است.' if bull > bear else 'فشار فروش غالب است.' if bear > bull else 'تعادل بین خریدار و فروشنده.'}"
    )
    if breakout_mode:
        summary = f"🎯 در آستانه شکست مقاومت {round(near_res, 6)} — منتظر تایید حجم بمانید. " + summary

    chart_n = min(120, len(c))
    return {
        "symbol": symbol, "timeframe": tf_key, "current_price": cur,
        "advisor_mode": "full_analysis",
        "setup_type": setup_type,
        "setup_label_fa": setup_label,
        "setup_color": setup_color,
        "setup_reason": setup_reason,
        "setup_confidence": setup_conf,
        "direction": direction,
        "range_bounds": range_bounds,
        "conflict_warning": conflict_warning,
        "is_short_signal": False,
        "range_veto_active": bool(range_veto),
        "range_veto_reasons": range_veto,
        "indicator_conflict": True if (ml is not None and ml > ms and cur < e50 if e50 else False) else False,
        "entry_price": entry_price, "pnl_percent": pnl_pct,
        "score": score, "confidence": confidence,
        "recommendation": rec, "recommendation_label": rec_label, "recommendation_color": rec_color,
        "position_action": action, "position_action_label": action_label, "position_action_color": action_color,
        "summary": summary, "reasons": reasons, "patterns": patterns,
        "breakout_mode": breakout_mode,
        "breakout_resistance": round(near_res, 8) if near_res else None,
        "retest_plan": retest_plan,
        "trailing_guide": trailing_guide,
        "indicators": {
            "ema9": round(e9, 8) if e9 else None, "ema21": round(e21, 8) if e21 else None,
            "ema50": round(e50, 8) if e50 else None, "ema200": round(e200, 8) if e200 else None,
            "rsi": round(rsi_v, 1), "macd": round(ml, 8) if ml else None,
            "macd_signal": round(ms, 8) if ms else None, "macd_hist": round(mh, 8) if mh else None,
            "adx": round(adx_v, 1), "atr": round(a, 8), "atr_pct": round(atr_pct, 2),
            "bb_lower": round(bbl, 8) if bbl else None, "bb_middle": round(bbm, 8) if bbm else None,
            "bb_upper": round(bbu, 8) if bbu else None,
            "stoch_k": round(k, 1) if k else None, "stoch_d": round(d, 1) if d else None,
            "supertrend": st, "volume_ratio": round(vr, 2), "obv_trend": obv_t,
        },
        "levels": {
            "sl": round(sl, 8) if sl > 0 else 0, "tp1": round(tp1, 8) if tp1 > 0 else 0, "tp2": round(tp2, 8) if tp2 > 0 else 0, "tp3": round(tp3, 8) if tp3 > 0 else 0,
            "direction": direction,
            "risk_reward_raw": round(rr_raw, 2), "risk_reward_net": round(rr_net, 2),
            "support_levels": sup_clusters, "resistance_levels": res_clusters,
            "fibonacci": fibs, "swing_high": round(swing_high, 8) if swing_high else None,
            "swing_low": round(swing_low, 8) if swing_low else None,
        },
        "chart": {"times": o["t"][-chart_n:], "opens": o["o"][-chart_n:],
                  "highs": o["h"][-chart_n:], "lows": o["l"][-chart_n:], "closes": o["c"][-chart_n:]}
    }

def calc_position_sizing(entry, sl, equity, risk_pct=1.0, fee_pct=0.35, max_notional_pct=95.0):
    """Calculate position size, margin, fees, and expected outcome.
    Capped at max_notional_pct of equity (spot-safe by default).
    """
    if not entry or not sl or entry <= 0 or equity <= 0:
        return None
    sl_dist = abs(entry - sl)
    if sl_dist <= 0:
        return None
    risk_amount = equity * (risk_pct / 100.0)
    qty_raw = risk_amount / sl_dist
    notional_raw = qty_raw * entry

    # Cap at spot-safe maximum
    max_notional = equity * (max_notional_pct / 100.0)
    capped = notional_raw > max_notional
    if capped:
        qty = max_notional / entry
        notional = max_notional
        actual_risk = qty * sl_dist
        warn = f"SL بسیار نزدیک است ({round(sl_dist/entry*100,2)}%): حجم به سقف اسپات ({max_notional_pct}%) محدود شد"
    else:
        qty = qty_raw
        notional = notional_raw
        actual_risk = risk_amount
        warn = None

    fee_entry = notional * fee_pct / 100.0
    fee_exit = notional * fee_pct / 100.0
    return {
        "equity": round(equity, 2),
        "risk_pct": risk_pct,
        "risk_amount_target": round(risk_amount, 4),
        "risk_amount_actual": round(actual_risk, 4),
        "capped_by_spot": capped,
        "warning": warn,
        "sl_distance_pct": round(sl_dist / entry * 100, 2),
        "qty": round(qty, 8),
        "notional": round(notional, 2),
        "notional_pct_of_equity": round(notional / equity * 100, 1),
        "margin_spot_1x": round(notional, 2),
        "margin_2x": round(notional / 2, 2),
        "margin_5x": round(notional / 5, 2),
        "fee_entry": round(fee_entry, 4),
        "fee_exit": round(fee_exit, 4),
        "total_fees_rt": round(fee_entry + fee_exit, 4),
    }

