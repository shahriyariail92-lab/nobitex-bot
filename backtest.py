"""
Backtest Technicalist Pro v7.1 — Fixed Metrics + Improved Exit
==============================================================
- هر پوزیشن به عنوان یک معامله کامل (TP1 + خروج نهایی) ثبت می‌شود
- بعد از TP1، SL به entry + 0.3×ATR منتقل می‌شود (نه BE خالص)
- تریلینگ استاپ ۲ ATR پس از رسیدن به ۱.۵ ATR سود
- ۱۰ نماد برای نمونه آماری معنادار
"""

import time, json, requests
from collections import defaultdict

FEE_PERCENT = 0.5
RISK_PER_TRADE_PERCENT = 0.01
MAX_NOTIONAL_PERCENT = 0.20
MIN_RR_NET = 0.9
MIN_ATR_PCT = 0.5
MAX_ATR_PCT = 8.0
TIME_STOP_HOURS = 12
INITIAL_BALANCE = 51.48
RELAX_REGIME = True

SYMBOLS_TO_TEST = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT",
                   "ADAUSDT", "AVAXUSDT", "DOTUSDT", "LINKUSDT", "TRXUSDT"]
DAYS_TO_FETCH = 240
RESOLUTION = 60

FILTER_STATS = defaultdict(lambda: defaultdict(int))

# ================= داده =================
def fetch_history(symbol, resolution=60, days=240):
    end = int(time.time())
    start_all = end - days * 1440 * 60
    all_data = {"t": [], "open": [], "high": [], "low": [], "close": [], "volume": []}
    cursor_end = end
    loops = 0
    while cursor_end > start_all and loops < 60:
        cursor_start = max(start_all, cursor_end - 500 * resolution * 60)
        url = (f"https://apiv2.nobitex.ir/market/udf/history?"
               f"symbol={symbol}&resolution={resolution}&from={cursor_start}&to={cursor_end}")
        try:
            r = requests.get(url, timeout=15)
            if r.status_code != 200: break
            d = r.json()
            if d.get("s") != "ok": break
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
            time.sleep(0.25)
        except Exception:
            break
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
    for i in range(lb, len(h) - lb):
        if all(h[i] >= h[j] for j in range(i-lb, i+lb+1) if j != i): out.append((i, h[i], "H"))
        if all(l[i] <= l[j] for j in range(i-lb, i+lb+1) if j != i): out.append((i, l[i], "L"))
    return out

def structure(h, l, lb=3):
    p = pivots(h, l, lb)
    hp = [x for x in p if x[2] == "H"][-2:]
    lp = [x for x in p if x[2] == "L"][-2:]
    if len(hp) < 2 or len(lp) < 2: return "unknown"
    if hp[-1][1] > hp[-2][1] and lp[-1][1] > lp[-2][1]: return "uptrend"
    if hp[-1][1] < hp[-2][1] and lp[-1][1] < lp[-2][1]: return "downtrend"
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

# ================= شبیه‌سازی =================
def simulate_ema(data, symbol, regime_lookup, initial_balance=INITIAL_BALANCE):
    c, h, l, o, v, ts = data["close"], data["high"], data["low"], data["open"], data["volume"], data["t"]
    n = len(c)
    if n < 100:
        return {"error": "not enough data", "symbol": symbol}

    balance = initial_balance
    trades = []
    position = None  # dict: entry, sl, sl_initial, tp1, size_initial, size_remaining, partial_hit, partial_pnl_usdt, entry_idx

    for i in range(60, n):
        ci, hi, li, oi, vi = c[:i+1], h[:i+1], l[:i+1], o[:i+1], v[:i+1]
        cur = ci[-1]
        ts_i = ts[i]
        FILTER_STATS[symbol]["total_candles"] += 1

        # ===== ورود =====
        if position is None:
            reg = get_regime(regime_lookup, ts_i)
            if reg in ("trend_down", "crash"):
                FILTER_STATS[symbol]["1_regime_blocked"] += 1
                continue

            ax = adx(hi, li, ci, 14)
            if ax < 20:
                FILTER_STATS[symbol]["2_adx_low"] += 1
                continue

            e9 = ema(ci, 9); e21 = ema(ci, 21); st = supertrend(hi, li, ci)
            if not (e9 and e21 and st):
                FILTER_STATS[symbol]["3a_nan"] += 1
                continue
            if not (e9 > e21 and st == 1):
                FILTER_STATS[symbol]["3b_no_signal"] += 1
                continue

            a = atr(hi, li, ci, 14)
            if not a:
                FILTER_STATS[symbol]["4a_atr_nan"] += 1
                continue
            atr_pct = a / cur * 100
            if atr_pct < MIN_ATR_PCT or atr_pct > MAX_ATR_PCT:
                FILTER_STATS[symbol]["4b_atr_range"] += 1
                continue

            struct = structure(hi, li)
            if struct == "downtrend":
                FILTER_STATS[symbol]["5_downtrend"] += 1
                continue

            vr = vol_ratio(vi[:-1], 20)
            if vr < 0.9:
                FILTER_STATS[symbol]["6_low_volume"] += 1
                continue

            pat = candle_pattern(oi[:-1], hi[:-1], li[:-1], ci[:-1])
            if pat in ("bearish_engulfing", "shooting_star"):
                FILTER_STATS[symbol]["7_bearish_pattern"] += 1
                continue

            sl_calc = cur - a * 1.5
            res_lvl, _ = sr(hi, li, cur)
            tp_calc = cur + (cur - sl_calc) * 1.5
            if res_lvl and res_lvl < tp_calc:
                tp_calc = res_lvl * 0.99

            if res_lvl:
                room = (res_lvl - cur) / cur * 100
                if room < 0.6:
                    FILTER_STATS[symbol]["8_no_room"] += 1
                    continue

            rr = rr_net(cur, sl_calc, tp_calc)
            if rr < MIN_RR_NET:
                FILTER_STATS[symbol]["9_rr_low"] += 1
                continue

            risk_amt = balance * RISK_PER_TRADE_PERCENT
            sld = cur - sl_calc
            if sld <= 0:
                FILTER_STATS[symbol]["10a_bad_sl"] += 1
                continue
            sz = risk_amt / sld
            max_not = balance * MAX_NOTIONAL_PERCENT
            if sz * cur > max_not: sz = max_not / cur
            if sz * cur < 6.0:
                FILTER_STATS[symbol]["10b_size_small"] += 1
                continue

            FILTER_STATS[symbol]["PASSED_ALL"] += 1
            position = {
                "entry": cur,
                "sl": sl_calc,
                "sl_initial": sl_calc,
                "tp1": tp_calc,
                "size_initial": sz,
                "size_remaining": sz,
                "partial_hit": False,
                "partial_pnl_usdt": 0.0,
                "entry_idx": i,
                "trail_activated": False,
            }
            continue

        # ===== مدیریت پوزیشن =====
        p = position
        atr_now = atr(hi, li, ci, 14) or (cur * 0.01)

        # ۱) TP1 (فروش ۵۰٪)
        if not p["partial_hit"] and cur >= p["tp1"]:
            half = p["size_initial"] / 2
            pnl_partial = half * (p["tp1"] - p["entry"]) - half * p["tp1"] * FEE_PERCENT / 100
            p["partial_pnl_usdt"] += pnl_partial
            p["size_remaining"] -= half
            p["partial_hit"] = True
            # SL به entry + 0.3 ATR (پوشش کارمزد + کمی سود)
            p["sl"] = max(p["sl"], p["entry"] + 0.3 * atr_now)

        # ۲) تریلینگ استاپ (پس از ۱.۵ ATR سود)
        if cur > p["entry"] + atr_now * 1.5:
            new_sl = cur - atr_now * 2.0
            if new_sl > p["sl"]:
                p["sl"] = new_sl
                if not p["trail_activated"]:
                    p["trail_activated"] = True

        # ۳) برخورد SL نهایی
        if cur <= p["sl"]:
            rem = p["size_remaining"]
            pnl_remaining = rem * (cur - p["entry"]) - rem * cur * FEE_PERCENT / 100
            total_pnl = p["partial_pnl_usdt"] + pnl_remaining
            total_pnl_pct = total_pnl / (p["size_initial"] * p["entry"]) * 100

            trades.append({
                "symbol": symbol,
                "entry_idx": p["entry_idx"],
                "exit_idx": i,
                "entry": round(p["entry"], 6),
                "sl_initial": round(p["sl_initial"], 6),
                "tp1": round(p["tp1"], 6),
                "tp1_hit": p["partial_hit"],
                "final_exit": round(cur, 6),
                "pnl_pct": round(total_pnl_pct, 2),
                "pnl_usdt": round(total_pnl, 4),
                "reason": "TP1+Trail" if p["partial_hit"] else "SL",
                "size_usdt_initial": round(p["size_initial"] * p["entry"], 2),
            })
            balance += total_pnl
            position = None
            continue

        # ۴) Time Stop
        if not p["partial_hit"]:
            hours = (i - p["entry_idx"]) * RESOLUTION / 60.0
            if hours >= TIME_STOP_HOURS:
                cur_gain = (cur - p["entry"]) / p["entry"] * 100
                initial_sl_pct = (p["entry"] - p["sl_initial"]) / p["entry"] * 100
                if cur_gain < initial_sl_pct * 0.5:
                    rem = p["size_remaining"]
                    pnl_remaining = rem * (cur - p["entry"]) - rem * cur * FEE_PERCENT / 100
                    total_pnl = p["partial_pnl_usdt"] + pnl_remaining
                    total_pnl_pct = total_pnl / (p["size_initial"] * p["entry"]) * 100
                    trades.append({
                        "symbol": symbol,
                        "entry_idx": p["entry_idx"],
                        "exit_idx": i,
                        "entry": round(p["entry"], 6),
                        "sl_initial": round(p["sl_initial"], 6),
                        "tp1": round(p["tp1"], 6),
                        "tp1_hit": p["partial_hit"],
                        "final_exit": round(cur, 6),
                        "pnl_pct": round(total_pnl_pct, 2),
                        "pnl_usdt": round(total_pnl, 4),
                        "reason": "TIME_STOP",
                        "size_usdt_initial": round(p["size_initial"] * p["entry"], 2),
                    })
                    balance += total_pnl
                    position = None
                    continue

    # بستن پوزیشن باز در پایان بازه (Mark-to-Market)
    if position is not None:
        p = position
        cur = c[-1]
        rem = p["size_remaining"]
        pnl_remaining = rem * (cur - p["entry"]) - rem * cur * FEE_PERCENT / 100
        total_pnl = p["partial_pnl_usdt"] + pnl_remaining
        total_pnl_pct = total_pnl / (p["size_initial"] * p["entry"]) * 100
        trades.append({
            "symbol": symbol,
            "entry_idx": p["entry_idx"],
            "exit_idx": n - 1,
            "entry": round(p["entry"], 6),
            "sl_initial": round(p["sl_initial"], 6),
            "tp1": round(p["tp1"], 6),
            "tp1_hit": p["partial_hit"],
            "final_exit": round(cur, 6),
            "pnl_pct": round(total_pnl_pct, 2),
            "pnl_usdt": round(total_pnl, 4),
            "reason": "EOD_MARK",
            "size_usdt_initial": round(p["size_initial"] * p["entry"], 2),
        })
        balance += total_pnl

    return {
        "symbol": symbol,
        "final_balance": round(balance, 2),
        "return_pct": round((balance - initial_balance) / initial_balance * 100, 2),
        "trades": trades,
        "num_trades": len(trades),
    }

# ================= معیارها =================
def compute_metrics(all_trades, initial_balance):
    if not all_trades:
        return {"error": "no trades"}
    wins = [t for t in all_trades if t["pnl_pct"] > 0]
    losses = [t for t in all_trades if t["pnl_pct"] <= 0]
    total = len(all_trades)
    win_rate = len(wins) / total * 100
    gp = sum(t["pnl_pct"] for t in wins)
    gl = abs(sum(t["pnl_pct"] for t in losses))
    pf = gp / gl if gl > 0 else float('inf')
    avg_win = gp / len(wins) if wins else 0
    avg_loss = gl / len(losses) if losses else 0
    expectancy = (win_rate / 100) * avg_win - (1 - win_rate / 100) * avg_loss
    gp_usdt = sum(t["pnl_usdt"] for t in wins)
    gl_usdt = abs(sum(t["pnl_usdt"] for t in losses))
    reasons = {}
    for t in all_trades:
        reasons[t["reason"]] = reasons.get(t["reason"], 0) + 1
    tp1_hits = sum(1 for t in all_trades if t.get("tp1_hit"))
    return {
        "total_trades": total,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": round(win_rate, 2),
        "profit_factor": round(pf, 2) if pf != float('inf') else "inf",
        "avg_win_pct": round(avg_win, 2),
        "avg_loss_pct": round(avg_loss, 2),
        "expectancy_pct": round(expectancy, 2),
        "total_pnl_pct_sum": round(gp - gl, 2),
        "total_pnl_usdt": round(gp_usdt - gl_usdt, 2),
        "tp1_hits": tp1_hits,
        "exit_reasons": reasons,
    }

# ================= اجرا =================
def main():
    print("=" * 65)
    print(f"🔬 Backtest v7.1 — Fixed Metrics | {DAYS_TO_FETCH}d | {RESOLUTION}m | ${INITIAL_BALANCE}")
    print(f"⚙️ RELAX_REGIME = {RELAX_REGIME}")
    print(f"📊 نمادها ({len(SYMBOLS_TO_TEST)}): {', '.join(SYMBOLS_TO_TEST)}")
    print("=" * 65)

    print("\n📥 دریافت BTC 4H ...")
    btc_4h = fetch_history("BTCUSDT", 240, DAYS_TO_FETCH + 30)
    print(f"   ✅ {len(btc_4h['close'])} کندل BTC 4H")
    regime_lk = btc_regime_lookup(btc_4h)
    reg_dist = defaultdict(int)
    for r in regime_lk.values(): reg_dist[r] += 1
    print(f"   📊 توزیع رژیم BTC: {dict(reg_dist)}")

    all_trades = []
    per_symbol = {}

    for sym in SYMBOLS_TO_TEST:
        print(f"\n📈 {sym} ...")
        data = fetch_history(sym, RESOLUTION, DAYS_TO_FETCH)
        n = len(data["close"])
        print(f"   📥 {n} کندل")
        if n < 100:
            print("   ⚠️ داده کم")
            continue
        result = simulate_ema(data, sym, regime_lk)
        if "error" in result:
            print(f"   ❌ {result['error']}")
            continue
        per_symbol[sym] = result
        all_trades.extend(result["trades"])
        print(f"   ✅ معاملات: {result['num_trades']} | بازده: {result['return_pct']}% | موجودی: ${result['final_balance']}")

    print("\n" + "=" * 65)
    print("📊 تشخیص فیلترها:")
    for sym, stats in FILTER_STATS.items():
        passed = stats.get("PASSED_ALL", 0)
        total = stats.get("total_candles", 0)
        if passed > 0 or total > 0:
            print(f"\n  {sym} (کل {total} کندل | PASSED: {passed}):")
            for k in sorted(stats.keys()):
                if k.startswith(("1_", "2_", "3", "4", "5_", "6_", "7_", "8_", "9_", "10", "PASSED")):
                    print(f"    {k}: {stats[k]}")

    print("\n" + "=" * 65)
    print("📊 خلاصه نهایی:")
    print("=" * 65)
    metrics = compute_metrics(all_trades, INITIAL_BALANCE)
    if "error" in metrics:
        print(f"   ⚠️ {metrics['error']}")
    else:
        for k, v in metrics.items():
            print(f"   {k}: {v}")

    # نمایش ۵ معامله برتر و بدتر برای درک بهتر
    if all_trades:
        print("\n" + "=" * 65)
        print("🏆 ۵ معامله با بیشترین سود:")
        best = sorted(all_trades, key=lambda t: t["pnl_pct"], reverse=True)[:5]
        for t in best:
            print(f"   {t['symbol']:10s} | entry={t['entry']:>10} | exit={t['final_exit']:>10} | pnl={t['pnl_pct']:>6}% | {t['reason']}")

        print("\n💀 ۵ معامله با بیشترین ضرر:")
        worst = sorted(all_trades, key=lambda t: t["pnl_pct"])[:5]
        for t in worst:
            print(f"   {t['symbol']:10s} | entry={t['entry']:>10} | exit={t['final_exit']:>10} | pnl={t['pnl_pct']:>6}% | {t['reason']}")

    # ذخیره گزارش
    with open("backtest_report_v71.json", "w", encoding="utf-8") as f:
        json.dump({
            "config": {"days": DAYS_TO_FETCH, "resolution": RESOLUTION, "relax": RELAX_REGIME, "symbols": SYMBOLS_TO_TEST},
            "metrics": metrics,
            "per_symbol": {k: {"num_trades": v["num_trades"], "return_pct": v["return_pct"], "final_balance": v["final_balance"]} for k, v in per_symbol.items()},
            "all_trades": all_trades,
        }, f, indent=2, default=str)
    print("\n📁 گزارش در backtest_report_v71.json ذخیره شد")
    print("=" * 65)


if __name__ == "__main__":
    main()
