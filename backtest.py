"""
Backtest Technicalist Pro v7.0 — Diagnostic Edition
- تشخیص دقیق دلایل رد شدن فیلترها
- اختیاری RELAX_REGIME برای تست در بازار رِنج
"""

import time, json, requests
from collections import defaultdict

FEE_PERCENT = 0.5
RISK_PER_TRADE_PERCENT = 0.01
MAX_NOTIONAL_PERCENT = 0.20
MIN_RR_NET = 1.5
MIN_ATR_PCT = 0.5
MAX_ATR_PCT = 8.0
MIN_LIQUIDITY_USDT = 500000
TIME_STOP_HOURS = 8
INITIAL_BALANCE = 51.48

SYMBOLS_TO_TEST = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT"]
DAYS_TO_FETCH = 60
RESOLUTION = 60

# 🆕 اگر True باشد، در بازار رِنج هم اجازه معامله می‌دهد (فقط برای تست)
RELAX_REGIME = False

FILTER_STATS = defaultdict(lambda: defaultdict(int))

# ================= داده =================
def fetch_history(symbol, resolution=60, days=60):
    end = int(time.time())
    start_all = end - days * 1440 * 60
    all_data = {"t": [], "open": [], "high": [], "low": [], "close": [], "volume": []}
    cursor_end = end
    loops = 0
    while cursor_end > start_all and loops < 50:
        cursor_start = max(start_all, cursor_end - 500 * resolution * 60)
        url = (f"https://apiv2.nobitex.ir/market/udf/history?"
               f"symbol={symbol}&resolution={resolution}&from={cursor_start}&to={cursor_end}")
        try:
            r = requests.get(url, timeout=15)
            if r.status_code != 200:
                break
            d = r.json()
            if d.get("s") != "ok":
                break
            t = d.get("t", [])
            if not t: break
            all_data["t"] = t + all_data["t"]
            all_data["open"] = d["o"] + all_data["open"]
            all_data["high"] = d["h"] + all_data["high"]
            all_data["low"] = d["l"] + all_data["low"]
            all_data["close"] = d["c"] + all_data["close"]
            all_data["volume"] = d["v"] + all_data["volume"]
            cursor_end = t[0] - 1
            loops += 1
            time.sleep(0.3)
        except Exception as e:
            print(f"  fetch err: {e}"); break
    seen = set(); keep = []
    for i, ts in enumerate(all_data["t"]):
        if ts not in seen: seen.add(ts); keep.append(i)
    for k in list(all_data.keys()):
        all_data[k] = [all_data[k][i] for i in keep]
    order = sorted(range(len(all_data["t"])), key=lambda i: all_data["t"][i])
    for k in list(all_data.keys()):
        all_data[k] = [all_data[k][i] for i in order]
    return all_data

# ================= اندیکاتورها =================
def ema(prices, p):
    if len(prices) < p: return None
    m = 2 / (p + 1); v = sum(prices[:p]) / p
    for x in prices[p:]: v = (x - v) * m + v
    return v

def atr(h, l, c, p=14):
    if len(c) < p + 1: return None
    tr = [max(h[i]-l[i], abs(h[i]-c[i-1]), abs(l[i]-c[i-1])) for i in range(1, len(c))]
    return sum(tr[-p:]) / p

def adx(h, l, c, p=14):
    if len(c) < p * 2: return 0
    tr, pdm, mdm = [], [], []
    for i in range(1, len(c)):
        tr.append(max(h[i]-l[i], abs(h[i]-c[i-1]), abs(l[i]-c[i-1])))
        u = h[i]-h[i-1]; d = l[i-1]-l[i]
        pdm.append(u if (u > d and u > 0) else 0)
        mdm.append(d if (d > u and d > 0) else 0)
    a = sum(tr[-p:]) / p
    if a == 0: return 0
    pdi = (sum(pdm[-p:]) / p) / a * 100
    mdi = (sum(mdm[-p:]) / p) / a * 100
    return abs(pdi - mdi) / (pdi + mdi) * 100 if (pdi + mdi) > 0 else 0

def supertrend(h, l, c, p=10, mult=3):
    if len(c) < p + 1: return None
    tr = [max(h[i]-l[i], abs(h[i]-c[i-1]), abs(l[i]-c[i-1])) for i in range(1, len(c))]
    if len(tr) < p: return None
    a = sum(tr[-p:]) / p
    hl2 = (h[-1] + l[-1]) / 2
    return 1 if c[-1] > (hl2 - mult * a) else -1

def pivots(h, l, lb=3):
    out = []
    for i in range(lb, len(h) - lb):
        if all(h[i] >= h[j] for j in range(i-lb, i+lb+1) if j != i): out.append((i, h[i], "H"))
        if all(l[i] <= l[j] for j in range(i-lb, i+lb+1) if j != i): out.append((i, l[i], "L"))
    return out

def structure(h, l, lb=3):
    p = pivots(h, l, lb)
    hp = [x for x in p if x[2] == "H"][-2:]
    lp = [x for x in p if x[2] == "L"][-2:]
    if len(hp) < 2 or len(lp) < 2: return "unknown"
    hh, hl = hp[-1][1] > hp[-2][1], lp[-1][1] > lp[-2][1]
    lh, ll = hp[-1][1] < hp[-2][1], lp[-1][1] < lp[-2][1]
    if hh and hl: return "uptrend"
    if lh and ll: return "downtrend"
    return "range"

def sr(h, l, cur, lb=3):
    p = pivots(h, l, lb)
    above = sorted([x[1] for x in p if x[2] == "H" and x[1] > cur])
    below = sorted([x[1] for x in p if x[2] == "L" and x[1] < cur], reverse=True)
    return (above[0] if above else None, below[0] if below else None)

def candle_pattern(o, h, l, c):
    if len(c) < 2: return "none"
    o1, h1, l1, c1 = o[-1], h[-1], l[-1], c[-1]
    o2, c2 = o[-2], c[-2]
    b1 = abs(c1 - o1); r1 = h1 - l1
    if r1 == 0: return "none"
    uw = h1 - max(c1, o1); lw = min(c1, o1) - l1
    if c2 < o2 and c1 > o1 and c1 > o2 and o1 < c2: return "bullish_engulfing"
    if c2 > o2 and c1 < o1 and c1 < o2 and o1 > c2: return "bearish_engulfing"
    if lw > b1 * 2 and uw < b1 * 0.5 and b1 / r1 < 0.4: return "hammer"
    if uw > b1 * 2 and lw < b1 * 0.5 and b1 / r1 < 0.4: return "shooting_star"
    return "none"

def vol_ratio(v, p=20):
    if len(v) < p: return 1.0
    avg = sum(v[-p:]) / p
    return v[-1] / avg if avg > 0 else 1.0

def rr_net(entry, sl, tp1):
    risk = abs(entry - sl) / entry * 100
    rew = abs(tp1 - entry) / entry * 100
    return (rew - FEE_PERCENT * 2) / risk if risk > 0 else 0

def btc_regime_lookup(btc_4h):
    lk = {}
    c, h, l, ts = btc_4h["close"], btc_4h["high"], btc_4h["low"], btc_4h["t"]
    for i in range(55, len(c)):
        cs, hs, ls = c[:i+1], h[:i+1], l[:i+1]
        price = cs[-1]
        e50 = ema(cs, 50)
        ax = adx(hs, ls, cs, 14)
        reg = "range"
        if e50:
            if price > e50 and ax > 20: reg = "trend_up"
            elif price < e50 and ax > 20: reg = "trend_down"
        lk[ts[i]] = reg
    return lk

def get_regime(lk, ts):
    keys = [k for k in lk.keys() if k <= ts]
    if not keys: return "unknown"
    return lk[max(keys)]

# ================= شبیه‌سازی با شمارنده فیلتر =================
def simulate_ema(data, symbol, regime_lookup, initial_balance=INITIAL_BALANCE):
    c, h, l, o, v, ts = data["close"], data["high"], data["low"], data["open"], data["volume"], data["t"]
    n = len(c)
    if n < 100: return {"error": "not enough data"}
    balance = initial_balance
    trades = []
    in_pos = False
    entry = sl = tp1 = size = 0.0
    partial = False
    entry_idx = 0
    initial_sl_pct = 0.0

    for i in range(60, n):
        ci, hi, li, oi, vi = c[:i+1], h[:i+1], l[:i+1], o[:i+1], v[:i+1]
        cur = ci[-1]; ts_i = ts[i]
        FILTER_STATS[symbol]["total_candles"] += 1

        if not in_pos:
            # فیلتر ۱: رژیم BTC
            reg = get_regime(regime_lookup, ts_i)
            FILTER_STATS[symbol][f"regime_{reg}"] += 1
            if not RELAX_REGIME:
                if reg in ("trend_down", "crash", "range"):
                    FILTER_STATS[symbol]["1_regime_blocked"] += 1
                    continue
            else:
                if reg in ("trend_down", "crash"):
                    FILTER_STATS[symbol]["1_regime_blocked"] += 1
                    continue

            # فیلتر ۲: ADX
            ax = adx(hi, li, ci, 14)
            if ax < 20:
                FILTER_STATS[symbol]["2_adx_low"] += 1
                continue

            # فیلتر ۳: سیگنال EMA + Supertrend
            e9 = ema(ci, 9); e21 = ema(ci, 21); st = supertrend(hi, li, ci)
            if not (e9 and e21 and st):
                FILTER_STATS[symbol]["3a_indicator_nan"] += 1
                continue
            if not (e9 > e21 and st == 1):
                FILTER_STATS[symbol]["3b_no_signal"] += 1
                continue

            # فیلتر ۴: ATR
            a = atr(hi, li, ci, 14)
            if not a:
                FILTER_STATS[symbol]["4a_atr_nan"] += 1
                continue
            atr_pct = a / cur * 100
            if atr_pct < MIN_ATR_PCT or atr_pct > MAX_ATR_PCT:
                FILTER_STATS[symbol]["4b_atr_range"] += 1
                continue

            # فیلتر ۵: ساختار
            struct = structure(hi, li)
            FILTER_STATS[symbol][f"structure_{struct}"] += 1
            if struct == "downtrend":
                FILTER_STATS[symbol]["5_downtrend"] += 1
                continue

            # فیلتر ۶: حجم
            vr = vol_ratio(vi[:-1], 20)
            if vr < 1.2:
                FILTER_STATS[symbol]["6_low_volume"] += 1
                continue

            # فیلتر ۷: الگوی کندلی
            pat = candle_pattern(oi[:-1], hi[:-1], li[:-1], ci[:-1])
            if pat in ("bearish_engulfing", "shooting_star"):
                FILTER_STATS[symbol]["7_bearish_pattern"] += 1
                continue

            # SL/TP
            rlow = min(li[-10:])
            slc = min(rlow - a * 0.5, cur - a * 2.0)
            if slc >= cur: slc = cur - a * 2.0
            res_lvl, _ = sr(hi, li, cur)
            tpc = cur + (cur - slc) * 1.5
            if res_lvl and res_lvl < tpc: tpc = res_lvl * 0.99

            # فیلتر ۸: فضای سود
            if res_lvl:
                room = (res_lvl - cur) / cur * 100
                if room < 1.5:
                    FILTER_STATS[symbol]["8_no_room"] += 1
                    continue

            # فیلتر ۹: R:R
            rrv = rr_net(cur, slc, tpc)
            if rrv < MIN_RR_NET:
                FILTER_STATS[symbol]["9_rr_low"] += 1
                continue

            # فیلتر ۱۰: حجم نوشنال
            risk_amt = balance * RISK_PER_TRADE_PERCENT
            sld = cur - slc
            if sld <= 0: continue
            sz = risk_amt / sld
            max_not = balance * MAX_NOTIONAL_PERCENT
            if sz * cur > max_not: sz = max_not / cur
            if sz * cur < 6.0:
                FILTER_STATS[symbol]["10_size_small"] += 1
                continue

            # ✅ ورود
            FILTER_STATS[symbol]["✅ PASSED_ALL"] += 1
            in_pos = True; entry = cur; sl = slc; tp1 = tpc; size = sz
            partial = False; entry_idx = i
            initial_sl_pct = (cur - slc) / cur * 100
            continue

        # مدیریت پوزیشن (بدون شمارنده)
        if cur >= tp1 and not partial:
            half = size / 2
            cost = half * cur * FEE_PERCENT / 100
            balance += half * (cur - entry) - cost
            size -= half; sl = entry; partial = True
            trades.append({"event": "tp1", "entry": round(entry, 6), "exit": round(cur, 6),
                           "pnl_pct": round((cur - entry) / entry * 100 - FEE_PERCENT, 2), "reason": "TP1"})
            continue

        a_now = atr(hi, li, ci, 14) or (cur * 0.01)
        if cur > entry + a_now * 1.5:
            new_sl = cur - a_now * 2.0
            if new_sl > sl: sl = new_sl

        if cur <= sl:
            cost = size * cur * FEE_PERCENT / 100
            balance += size * (cur - entry) - cost
            pnl_pct = round((cur - entry) / entry * 100 - FEE_PERCENT, 2)
            trades.append({"event": "close", "entry": round(entry, 6), "exit": round(cur, 6),
                           "pnl_pct": pnl_pct, "reason": "TP1+BE" if partial else "SL"})
            in_pos = False; partial = False
            continue

        hours = (i - entry_idx) * RESOLUTION / 60.0
        if hours >= TIME_STOP_HOURS:
            raw_pct = (cur - entry) / entry * 100
            if raw_pct < initial_sl_pct * 0.5:
                cost = size * cur * FEE_PERCENT / 100
                balance += size * (cur - entry) - cost
                trades.append({"event": "close", "entry": round(entry, 6), "exit": round(cur, 6),
                               "pnl_pct": round(raw_pct - FEE_PERCENT, 2), "reason": "TIME_STOP"})
                in_pos = False; partial = False

    return {"symbol": symbol, "final_balance": round(balance, 2),
            "return_pct": round((balance - initial_balance) / initial_balance * 100, 2),
            "events": trades}

# ================= اجرای اصلی =================
def main():
    print("=" * 65)
    print(f"🔬 Backtest Diagnostic | {DAYS_TO_FETCH}d | {RESOLUTION}m | ${INITIAL_BALANCE}")
    print(f"⚙️  RELAX_REGIME = {RELAX_REGIME}")
    print("=" * 65)

    print("\n📥 دریافت BTC 4H ...")
    btc_4h = fetch_history("BTCUSDT", 240, DAYS_TO_FETCH + 30)
    print(f"   ✅ {len(btc_4h['close'])} کندل BTC 4H")
    regime_lk = btc_regime_lookup(btc_4h)
    print(f"   ✅ {len(regime_lk)} رژیم محاسبه شد")

    # توزیع رژیم‌ها
    reg_dist = defaultdict(int)
    for r in regime_lk.values(): reg_dist[r] += 1
    print(f"   📊 توزیع رژیم BTC: {dict(reg_dist)}")

    all_events = []
    per_symbol = {}

    for sym in SYMBOLS_TO_TEST:
        print(f"\n📈 {sym} ...")
        data = fetch_history(sym, RESOLUTION, DAYS_TO_FETCH)
        print(f"   📥 {len(data['close'])} کندل")
        if len(data["close"]) < 100:
            print("   ⚠️ داده کم"); continue
        result = simulate_ema(data, sym, regime_lk)
        per_symbol[sym] = result
        all_events.extend(result["events"])
        print(f"   ✅ بازده: {result['return_pct']}% | موجودی: ${result['final_balance']} | رویداد: {len(result['events'])}")

    print("\n" + "=" * 65)
    print("📊 تشخیص دلایل رد شدن فیلترها (per symbol):")
    print("=" * 65)
    for sym, stats in FILTER_STATS.items():
        print(f"\n  {sym} (کل: {stats.get('total_candles', 0)} کندل):")
        for k in sorted(stats.keys()):
            if k.startswith(("1_", "2_", "3", "4", "5_", "6_", "7_", "8_", "9_", "10_", "✅")):
                print(f"    {k}: {stats[k]}")

    print("\n" + "=" * 65)
    print("📊 توزیع رژیم BTC در طول بازه:")
    for k, v in reg_dist.items():
        print(f"    {k}: {v}")

    # نتیجه کلی
    closed = [e for e in all_events if e["event"] == "close"]
    print("\n" + "=" * 65)
    print(f"📊 کل معاملات بسته شده: {len(closed)}")
    if closed:
        wins = [t for t in closed if t["pnl_pct"] > 0]
        losses = [t for t in closed if t["pnl_pct"] <= 0]
        wr = len(wins) / len(closed) * 100
        gp = sum(t["pnl_pct"] for t in wins)
        gl = abs(sum(t["pnl_pct"] for t in losses))
        print(f"   Win Rate: {wr:.1f}% | Profit Factor: {gp/gl if gl > 0 else 0:.2f}")
        print(f"   Avg Win: {gp/len(wins) if wins else 0:.2f}% | Avg Loss: {gl/len(losses) if losses else 0:.2f}%")
    else:
        print("   ⚠️ هیچ معامله‌ای باز نشد — فیلترها بسیار سخت‌گیرانه هستند")

    with open("backtest_report.json", "w", encoding="utf-8") as f:
        json.dump({"config": {"relax": RELAX_REGIME, "days": DAYS_TO_FETCH},
                   "per_symbol": {k: {"return_pct": v["return_pct"], "events": len(v["events"])}
                                  for k, v in per_symbol.items()},
                   "filter_stats": {sym: dict(stats) for sym, stats in FILTER_STATS.items()},
                   "regime_dist": dict(reg_dist),
                   "all_events": all_events}, f, indent=2, default=str)
    print("\n📁 گزارش در backtest_report.json")


if __name__ == "__main__":
    main()
