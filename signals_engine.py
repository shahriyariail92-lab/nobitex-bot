"""
signals_engine.py — Multi-Timeframe Signal Engine (v7.3.1)
==========================================================
- v7.3.1: گیت ضدپامپ (RSI اشباع، BB بالا، فضای کم تا مقاومت، حجم پایین)
- کاملاً مستقل و فقط‌خواندنی — هیچ تداخلی با ربات Paper Trading ندارد
"""

import time
import requests
from collections import defaultdict

NOBITEX_API = "https://apiv2.nobitex.ir"
TF_MAP = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}

# ═══════════════════════════════════════════════════════
# اندیکاتورها
# ═══════════════════════════════════════════════════════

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
    pdi = (sum(pdm[-n:])/n)/a*100
    mdi = (sum(mdm[-n:])/n)/a*100
    return abs(pdi-mdi)/(pdi+mdi)*100 if (pdi+mdi) > 0 else 0

def supertrend(h, l, c, n=10, m=3):
    if len(c) < n+1: return None
    tr = [max(h[i]-l[i], abs(h[i]-c[i-1]), abs(l[i]-c[i-1])) for i in range(1, len(c))]
    a = sum(tr[-n:])/n
    hl2 = (h[-1]+l[-1])/2
    return 1 if c[-1] > hl2 - m*a else -1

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
    if len(c) < 2: return "none"
    o1, h1, l1, c1 = o[-1], h[-1], l[-1], c[-1]
    o2, c2 = o[-2], c[-2]
    b1 = abs(c1-o1); rg = h1-l1
    if rg == 0: return "none"
    uw = h1-max(c1,o1); lw = min(c1,o1)-l1
    if c2 < o2 and c1 > o1 and c1 > o2 and o1 < c2: return "bull_engulf"
    if c2 > o2 and c1 < o1 and c1 < o2 and o1 > c2: return "bear_engulf"
    if lw > b1*2 and uw < b1*0.5 and b1/rg < 0.4: return "hammer"
    if uw > b1*2 and lw < b1*0.5 and b1/rg < 0.4: return "shooting_star"
    if b1/rg < 0.1: return "doji"
    return "none"

# ═══════════════════════════════════════════════════════
# دریافت داده
# ═══════════════════════════════════════════════════════

def fetch_ohlc(symbol, resolution, limit=250):
    end = int(time.time())
    start = end - limit * resolution * 60
    url = f"{NOBITEX_API}/market/udf/history?symbol={symbol}&resolution={resolution}&from={start}&to={end}"
    try:
        r = requests.get(url, timeout=10)
        if r.status_code == 200 and r.json().get('s') == 'ok':
            d = r.json()
            return {"open": d['o'], "high": d['h'], "low": d['l'], "close": d['c'], "volume": d['v']}
    except Exception:
        pass
    return None

# ═══════════════════════════════════════════════════════
# تحلیل سیگنال یک تایم‌فریم (v7.3.1 با گیت ضدپامپ)
# ═══════════════════════════════════════════════════════

def analyze_signal(symbol, tf_key="1h"):
    tf = TF_MAP.get(tf_key, 60)
    o = fetch_ohlc(symbol, tf, 250)
    if not o or len(o['close']) < 60:
        return None

    c, h, l, op, v = o['close'], o['high'], o['low'], o['open'], o['volume']
    cur = c[-1]
    if cur <= 0:
        return None

    a = atr(h, l, c, 14)
    if not a:
        return None

    e9 = ema(c, 9); e21 = ema(c, 21); e50 = ema(c, 50); e200 = ema(c, 200)
    rsi_v = rsi(c)
    adx_v = adx(h, l, c)
    st = supertrend(h, l, c)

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
    bb_upper = sma20 + 2*sd
    bb_lower = sma20 - 2*sd
    bb_pct = (cur - bb_lower)/(bb_upper - bb_lower)*100 if (bb_upper - bb_lower) > 0 else 50

    avg_v = sum(v[-20:])/20 if sum(v[-20:]) > 0 else 1
    vr = v[-1]/avg_v if avg_v > 0 else 1

    struct = structure(h, l)
    sup, res = sr_levels(h, l, cur)
    pat = candle_pattern(op[:-1], h[:-1], l[:-1], c[:-1])

    bull = 0; bear = 0
    rb = []; rr = []

    # ۱. EMA alignment (max 25)
    if e9 and e21 and e50:
        if cur > e9 > e21 > e50:
            bull += 25; rb.append("EMA کامل صعودی")
        elif cur < e9 < e21 < e50:
            bear += 25; rr.append("EMA کامل نزولی")
        elif e9 > e21 > e50:
            bull += 18; rb.append("EMA9>21>50")
        elif e9 < e21 < e50:
            bear += 18; rr.append("EMA9<21<50")
        elif e9 > e21:
            bull += 10; rb.append("EMA9>21")
        elif e9 < e21:
            bear += 10; rr.append("EMA9<21")

    # ۲. EMA200 (max 15)
    if e200:
        if cur > e200 * 1.02:
            bull += 15; rb.append("قیمت بالای EMA200")
        elif cur < e200 * 0.98:
            bear += 15; rr.append("قیمت زیر EMA200")
        else:
            bull += 5; rb.append("نزدیک EMA200")

    # ۳. 🆕 RSI سخت‌گیرانه‌تر (محافظت از پامپ)
    if rsi_v >= 80:
        bear += 40; rr.append(f"RSI اشباع خرید شدید ({rsi_v:.1f}) - خطر ریزش")
    elif rsi_v >= 70:
        bear += 20; rr.append(f"RSI اشباع خرید ({rsi_v:.1f})")
    elif rsi_v <= 20:
        bull += 30; rb.append(f"RSI اشباع فروش شدید ({rsi_v:.1f})")
    elif rsi_v <= 30:
        bull += 15; rb.append(f"RSI اشباع فروش ({rsi_v:.1f})")
    elif rsi_v < 40:
        bull += 10; rb.append(f"RSI پایین ({rsi_v:.1f})")
    elif rsi_v > 60:
        bear += 10; rr.append(f"RSI بالا ({rsi_v:.1f})")
    else:
        if rsi_v > 50: bull += 5; rb.append(f"RSI بالای 50 ({rsi_v:.1f})")
        else: bear += 5; rr.append(f"RSI زیر 50 ({rsi_v:.1f})")

    # ۴. MACD (max 15)
    if macd_line > macd_signal and macd_line > 0:
        bull += 15; rb.append("MACD صعودی و مثبت")
    elif macd_line > macd_signal:
        bull += 8; rb.append("کراس MACD صعودی")
    elif macd_line < macd_signal and macd_line < 0:
        bear += 15; rr.append("MACD نزولی و منفی")
    else:
        bear += 8; rr.append("کراس MACD نزولی")

    # ۵. Supertrend (max 15)
    if st == 1:
        bull += 15; rb.append("Supertrend صعودی")
    elif st == -1:
        bear += 15; rr.append("Supertrend نزولی")

    # ۶. ADX (max 10)
    if adx_v > 30:
        if bull > bear: bull += 10; rb.append(f"روند قوی (ADX {adx_v:.1f})")
        else: bear += 10; rr.append(f"روند قوی نزولی (ADX {adx_v:.1f})")
    elif adx_v > 20:
        if bull > bear: bull += 5; rb.append(f"روند متوسط (ADX {adx_v:.1f})")
        else: bear += 5; rr.append(f"روند نزولی متوسط (ADX {adx_v:.1f})")

    # ۷. حجم (max 10)
    if vr > 2.0:
        if c[-1] > c[-2]: bull += 10; rb.append(f"حجم انفجاری خرید ({vr:.1f}x)")
        else: bear += 10; rr.append(f"حجم انفجاری فروش ({vr:.1f}x)")
    elif vr > 1.3:
        if c[-1] > c[-2]: bull += 5; rb.append(f"حجم بالا خرید ({vr:.1f}x)")
        else: bear += 5; rr.append(f"حجم بالا فروش ({vr:.1f}x)")

    # ۸. ساختار (max 10)
    if struct == "uptrend": bull += 10; rb.append("ساختار HH/HL")
    elif struct == "downtrend": bear += 10; rr.append("ساختار LH/LL")

    # ۹. الگو کندلی (max 5)
    if pat in ("bull_engulf", "hammer"): bull += 5; rb.append(f"الگوی {pat}")
    elif pat in ("bear_engulf", "shooting_star"): bear += 5; rr.append(f"الگوی {pat}")

    # ۱۰. 🆕 Bollinger سخت‌گیرانه‌تر
    if bb_pct > 95:
        bear += 25; rr.append("بالای باند بالای BB (خطر پامپ)")
    elif bb_pct > 85:
        bear += 10; rr.append("نزدیک باند بالا BB")
    elif bb_pct < 5:
        bull += 25; rb.append("زیر باند پایین BB (فرصت برگشت)")
    elif bb_pct < 15:
        bull += 10; rb.append("نزدیک باند پایین BB")

    # ۱۱. 🆕 جریمه حجم پایین در روند صعودی
    if vr < 0.5 and bull > bear:
        bear += 15; rr.append(f"حجم بسیار پایین ({vr:.2f}x) - عدم تایید حرکت")

    net = bull - bear

    # 🆕 ۱۲. گیت ضدپامپ
    near_res_pct = ((res - cur) / cur * 100) if res else None
    anti_pump = []
    if rsi_v >= 78:
        anti_pump.append(f"RSI {rsi_v:.1f} ≥ 78")
    if bb_pct >= 90:
        anti_pump.append(f"BB {bb_pct:.1f}% ≥ 90")
    if near_res_pct is not None and near_res_pct < 1.5 and net > 0:
        anti_pump.append(f"مقاومت {near_res_pct:.2f}% < 1.5%")
    if anti_pump:
        rr.append("⚠️ گیت ضدپامپ: " + " · ".join(anti_pump))
        if net >= 60: net = 45      # BUY_STRONG → BUY
        elif net >= 40: net = 25    # BUY → BUY_WEAK
        elif net >= 20: net = 0     # BUY_WEAK → NEUTRAL

    # طبقه‌بندی نهایی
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
        "net_score": net, "bull": bull, "bear": bear,
        "reasons_bull": rb, "reasons_bear": rr,
        "suggested_sl": round(sl, 8) if sl > 0 else 0,
        "suggested_tp1": round(tp1, 8) if tp1 > 0 else 0,
        "suggested_tp2": round(tp2, 8) if tp2 > 0 else 0,
        "risk_reward": round(rr_ratio, 2) if rr_ratio > 0 else 0,
        "indicators": {
            "ema9": round(e9, 6) if e9 else None,
            "ema21": round(e21, 6) if e21 else None,
            "ema50": round(e50, 6) if e50 else None,
            "ema200": round(e200, 6) if e200 else None,
            "rsi": round(rsi_v, 1), "adx": round(adx_v, 1),
            "supertrend": st,
            "macd_line": round(macd_line, 6),
            "macd_signal": round(macd_signal, 6),
            "bb_upper": round(bb_upper, 6),
            "bb_lower": round(bb_lower, 6),
            "bb_position": round(bb_pct, 1),
            "atr": round(a, 6),
            "atr_pct": round(a/cur*100, 2),
            "vol_ratio": round(vr, 2),
            "structure": struct, "candle_pattern": pat,
        },
        "levels": {
            "support": round(sup, 6) if sup else None,
            "resistance": round(res, 6) if res else None,
            "to_resistance_pct": round((res-cur)/cur*100, 2) if res else None,
            "to_support_pct": round((cur-sup)/cur*100, 2) if sup else None,
        }
    }

# ═══════════════════════════════════════════════════════
# سیگنال تجمیعی ۳ تایم‌فریم
# ═══════════════════════════════════════════════════════

def mtf_summary(symbol):
    r15 = analyze_signal(symbol, "15m")
    r1h = analyze_signal(symbol, "1h")
    r4h = analyze_signal(symbol, "4h")

    weights = {"15m": 0.25, "1h": 0.35, "4h": 0.40}
    total = 0
    if r15: total += r15["net_score"] * weights["15m"]
    if r1h: total += r1h["net_score"] * weights["1h"]
    if r4h: total += r4h["net_score"] * weights["4h"]

    signals = [s["signal"] for s in (r15, r1h, r4h) if s]
    all_buy = len(signals) == 3 and all(s.startswith("BUY") for s in signals)
    all_sell = len(signals) == 3 and all(s.startswith("SELL") for s in signals)

    if all_buy and total >= 40:
        overall, label = "BUY_STRONG", "🚀 خرید قوی — هم‌سویی ۳ تایم‌فریم"
    elif all_sell and total <= -40:
        overall, label = "SELL_STRONG", "🔻 فروش قوی — هم‌سویی ۳ تایم‌فریم"
    elif total >= 30: overall, label = "BUY", "خرید"
    elif total <= -30: overall, label = "SELL", "فروش"
    elif total >= 15: overall, label = "BUY_WEAK", "خرید ضعیف"
    elif total <= -15: overall, label = "SELL_WEAK", "فروش ضعیف"
    else: overall, label = "NEUTRAL", "خنثی — منتظر بمانید"

    return {
        "symbol": symbol, "overall": overall, "label": label,
        "total_score": round(total, 1),
        "confidence": round(min(100, abs(total)), 1),
        "alignment": {
            "all_aligned": all_buy or all_sell,
            "bull_count": sum(1 for s in signals if s.startswith("BUY")),
            "bear_count": sum(1 for s in signals if s.startswith("SELL")),
        },
        "timeframes": {"short_15m": r15, "medium_1h": r1h, "long_4h": r4h}
    }

# ═══════════════════════════════════════════════════════
# اسکن کل بازار
# ═══════════════════════════════════════════════════════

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
            pairs.append({
                "symbol": sym.replace('-usdt','').upper() + "USDT",
                "price": latest,
                "change_24h": float(info.get('dayChange') or 0),
                "volume": vol,
            })
        except Exception:
            continue

    pairs.sort(key=lambda x: x['volume'], reverse=True)
    pairs = pairs[:25]

    results = []
    for p in pairs:
        try:
            m = mtf_summary(p["symbol"])
            m["price"] = p["price"]
            m["change_24h"] = p["change_24h"]
            m["volume"] = p["volume"]
            results.append(m)
        except Exception:
            continue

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
        if not sym.endswith('-usdt'): continue
        try:
            vol = float(info.get('volumeDst') or 0)
            if vol < 50000: continue
            coins.append({
                "symbol": sym.replace('-usdt','').upper() + "USDT",
                "name": sym.replace('-usdt','').upper(),
                "price": float(info.get('latest') or 0),
                "change_24h": float(info.get('dayChange') or 0),
                "volume_usdt": vol,
            })
        except Exception:
            continue
    coins.sort(key=lambda x: x['volume_usdt'], reverse=True)
    return coins[:60]
