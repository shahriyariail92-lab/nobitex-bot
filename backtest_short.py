"""
Backtest SHORT v7.3.0 — Mirror strategy for down regime
=========================================================
Fixes over v7.2.2:
- BS1: sr_support uses lookback slice (avoids O(n²) and wrong levels)
- BS2: BTC return aligned by timestamp (not array index)
- BS5: clean fee accounting (entry fee + exit fee portion + exit fee remaining)
- Guards for insufficient data and division by zero
"""

import time, json, requests
from bisect import bisect_right
from collections import defaultdict

FEE = 0.35
RISK = 0.01
MAX_NOTIONAL = 0.50
MIN_RR = 1.2
MIN_ATR, MAX_ATR = 0.5, 8.0
TIME_STOP_H = 12
INIT_BAL = 51.48
RS_LOOKBACK_DAYS = 30
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT",
           "ADAUSDT", "AVAXUSDT", "DOTUSDT", "LINKUSDT", "TRXUSDT"]
DAYS = 240
RES = 60


def fetch(sym, res=60, days=240):
    end = int(time.time())
    start_all = end - days * 86400
    d = {"t": [], "o": [], "h": [], "l": [], "c": [], "v": []}
    cur_end = end
    loops = 0
    while cur_end > start_all and loops < 60:
        cur_start = max(start_all, cur_end - 500 * res * 60)
        url = (f"https://apiv2.nobitex.ir/market/udf/history?"
               f"symbol={sym}&resolution={res}&from={cur_start}&to={cur_end}")
        try:
            r = requests.get(url, timeout=15)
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
            time.sleep(0.2)
        except Exception:
            break
    # dedupe + sort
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
    tr = [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
          for i in range(1, len(c))]
    return sum(tr[-n:]) / n


def adx(h, l, c, n=14):
    if len(c) < n * 2:
        return 0
    tr, pdm, mdm = [], [], []
    for i in range(1, len(c)):
        tr.append(max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])))
        u = h[i] - h[i - 1]
        dn = l[i - 1] - l[i]
        pdm.append(u if u > dn and u > 0 else 0)
        mdm.append(dn if dn > u and dn > 0 else 0)
    a = sum(tr[-n:]) / n
    if a == 0:
        return 0
    pdi = (sum(pdm[-n:]) / n) / a * 100
    mdi = (sum(mdm[-n:]) / n) / a * 100
    return abs(pdi - mdi) / (pdi + mdi) * 100 if pdi + mdi > 0 else 0


def supertrend_series(h, l, c, n=10, m=3):
    """Supertrend proper implementation (returns list of +1/-1, index-aligned with c)."""
    length = len(c)
    res = [None] * length
    if length < n + 1:
        return res
    tr = [0.0] * length
    for i in range(1, length):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    tr_sum = sum(tr[1:n + 1])
    atr_val = tr_sum / n
    hl2 = (h[n] + l[n]) / 2.0
    final_upper = hl2 + m * atr_val
    final_lower = hl2 - m * atr_val
    trend = 1 if c[n] >= hl2 else -1
    res[n] = trend
    for i in range(n + 1, length):
        tr_sum += tr[i] - tr[i - n]
        atr_val = tr_sum / n
        hl2 = (h[i] + l[i]) / 2.0
        basic_upper = hl2 + m * atr_val
        basic_lower = hl2 - m * atr_val
        if basic_upper < final_upper or c[i - 1] > final_upper:
            final_upper = basic_upper
        if basic_lower > final_lower or c[i - 1] < final_lower:
            final_lower = basic_lower
        if trend == 1:
            trend = 1 if c[i] >= final_lower else -1
        else:
            trend = -1 if c[i] <= final_upper else 1
        res[i] = trend
    return res


def pivots(h, l, lb=3):
    out = []
    for i in range(lb, len(h) - lb):
        if all(h[i] >= h[j] for j in range(i - lb, i + lb + 1) if j != i):
            out.append((i, h[i], "H"))
        if all(l[i] <= l[j] for j in range(i - lb, i + lb + 1) if j != i):
            out.append((i, l[i], "L"))
    return out


def sr_support(h, l, cur, lookback=100):
    """BS1 fix: compute pivots only on last lookback bars."""
    h_slice = h[-lookback:]
    l_slice = l[-lookback:]
    p = pivots(h_slice, l_slice)
    dn = sorted([x[1] for x in p if x[2] == "L" and x[1] < cur], reverse=True)
    return dn[0] if dn else None


def vol_ratio(v, n=20):
    if len(v) < n:
        return 1.0
    a = sum(v[-n:]) / n
    return v[-1] / a if a > 0 else 1.0


def pattern(o, h, l, c):
    if len(c) < 2:
        return "none"
    o1, h1, l1, c1 = o[-1], h[-1], l[-1], c[-1]
    o2, c2 = o[-2], c[-2]
    b = abs(c1 - o1)
    rg = h1 - l1
    if rg == 0:
        return "none"
    lw = min(c1, o1) - l1
    uw = h1 - max(c1, o1)
    if c2 < o2 and c1 > o1 and c1 > o2 and o1 < c2:
        return "bull_eng"
    if c2 > o2 and c1 < o1 and c1 < o2 and o1 > c2:
        return "bear_eng"
    if lw > b * 2 and b / rg < 0.4:
        return "hammer"
    if uw > b * 2 and b / rg < 0.4:
        return "shooting"
    return "none"


def btc_reg_lookup(btc):
    lk = {}
    c, h, l, t = btc["c"], btc["h"], btc["l"], btc["t"]
    for i in range(55, len(c)):
        cs, hs, ls = c[:i + 1], h[:i + 1], l[:i + 1]
        e50 = ema(cs, 50)
        ax = adx(hs, ls, cs)
        reg = "range"
        if e50:
            if cs[-1] > e50 and ax > 20:
                reg = "up"
            elif cs[-1] < e50 and ax > 20:
                reg = "down"
        lk[t[i]] = reg
    return lk


def get_reg(lk, ts):
    ks = [k for k in lk if k <= ts]
    return lk[max(ks)] if ks else "unknown"


def rr_net(en, sl, tp):
    r = abs(en - sl) / en * 100
    rw = abs(tp - en) / en * 100
    return (rw - 2 * FEE) / r if r > 0 else 0


def period_return(data, end_idx, lookback_bars):
    if end_idx < lookback_bars:
        return None
    sp = data["c"][end_idx - lookback_bars]
    ep = data["c"][end_idx]
    if sp <= 0:
        return None
    return (ep - sp) / sp * 100


def btc_period_return_by_ts(btc_data, ts_end, lookback_bars, bar_seconds=3600):
    """BS2 fix: align BTC return by timestamp, not array index."""
    ts_list = btc_data["t"]
    closes = btc_data["c"]
    if not ts_list:
        return None
    idx_end = bisect_right(ts_list, ts_end) - 1
    if idx_end < 0:
        return None
    start_ts = ts_end - lookback_bars * bar_seconds
    idx_start = bisect_right(ts_list, start_ts) - 1
    if idx_start < 0:
        return None
    sp = closes[idx_start]
    ep = closes[idx_end]
    if sp <= 0:
        return None
    return (ep - sp) / sp * 100


def simulate_short(d, sym, lk, btc_data, stats, bal0=INIT_BAL):
    c, h, l, o, v, ts = d["c"], d["h"], d["l"], d["o"], d["v"], d["t"]
    n = len(c)
    bal = bal0
    trades = []
    pos = None
    rs_lookback = RS_LOOKBACK_DAYS * 24
    st_series = supertrend_series(h, l, c, 10, 3)
    for i in range(60, n):
        ci, hi, li, oi, vi = c[:i + 1], h[:i + 1], l[:i + 1], o[:i + 1], v[:i + 1]
        cur = ci[-1]

        if pos is None:
            stats["total"] += 1

            # 1. Regime: ONLY down
            if get_reg(lk, ts[i]) != "down":
                stats["1_regime"] += 1
                continue

            # 2. RS mirror by timestamp
            sym_ret = period_return(d, i, rs_lookback)
            btc_ret = btc_period_return_by_ts(btc_data, ts[i], rs_lookback, bar_seconds=3600)
            if sym_ret is None or btc_ret is None:
                stats["2_rs"] += 1
                continue
            if sym_ret >= btc_ret * 1.05:
                stats["2_rs"] += 1
                continue

            # 3. Price < EMA200*1.02
            e200 = ema(ci, 200)
            if not e200 or cur > e200 * 1.02:
                stats["2b_ema200"] += 1
                continue

            # 4. ADX > 20
            if adx(hi, li, ci) < 20:
                stats["3_adx"] += 1
                continue

            # 5. EMA9 < EMA21 and Supertrend = -1
            e9, e21 = ema(ci, 9), ema(ci, 21)
            st = st_series[i]
            if not (e9 and e21 and st) or not (e9 < e21 and st == -1):
                stats["4_signal"] += 1
                continue

            # 6. Pullback
            if not (e9 * 0.97 <= cur <= e21):
                stats["5_pullback"] += 1
                continue

            # 7. ATR range
            a = atr(hi, li, ci)
            if not a or not (MIN_ATR <= a / cur * 100 <= MAX_ATR):
                stats["6_atr"] += 1
                continue

            # 8. Volume > 1.2
            if vol_ratio(vi[:-1]) < 1.2:
                stats["7_volume"] += 1
                continue

            # 9. Candle
            last_bear = ci[-2] < oi[-2]
            pat = pattern(oi[:-1], hi[:-1], li[:-1], ci[:-1])
            if not (last_bear or pat in ("bear_eng", "shooting")):
                stats["8_candle"] += 1
                continue

            # 10. SL/TP
            sl = cur + a * 1.5
            tp = cur - (sl - cur) * 1.5

            # 11. Support room
            sup = sr_support(hi, li, cur, lookback=100)
            if sup and (cur - sup) < 1.2 * a:
                stats["9_room"] += 1
                continue

            # 12. R:R
            if rr_net(cur, sl, tp) < MIN_RR:
                stats["10_rr"] += 1
                continue

            # 13. Sizing
            sld = sl - cur
            if sld <= 0:
                stats["11_sl"] += 1
                continue
            sz = (bal * RISK) / sld
            if sz * cur > bal * MAX_NOTIONAL:
                sz = (bal * MAX_NOTIONAL) / cur
            if sz * cur < 5.0:
                stats["12_size"] += 1
                continue

            stats["PASSED"] += 1
            # BS5: explicit entry fee
            entry_fee = sz * cur * FEE / 100
            pos = {
                "en": cur, "sl": sl, "sl0": sl, "tp": tp,
                "sz0": sz, "sz": sz,
                "part": False, "p_usdt": 0.0,
                "idx": i, "entry_fee": entry_fee, "lowest": cur
            }
            continue

        p = pos
        an = atr(hi, li, ci) or cur * 0.01
        if cur < p["lowest"]:
            p["lowest"] = cur

        # TP1 hit
        if not p["part"] and cur <= p["tp"]:
            portion = p["sz0"] * 0.3
            exit_fee_part = portion * p["tp"] * FEE / 100
            pp = portion * (p["en"] - p["tp"]) - exit_fee_part
            p["p_usdt"] += pp
            p["sz"] -= portion
            p["part"] = True
            p["sl"] = min(p["sl"], p["en"] - 0.5 * an)

        # Trailing after TP1
        if p["part"]:
            trail_sl = p["lowest"] + an * 2.5
            be_sl = p["en"] - an * 0.5
            new_sl = min(trail_sl, be_sl)
            if new_sl < p["sl"]:
                p["sl"] = new_sl

        # SL hit
        if cur >= p["sl"]:
            rem = p["sz"]
            exit_fee_rem = rem * cur * FEE / 100
            rp = rem * (p["en"] - cur) - exit_fee_rem
            total = p["p_usdt"] + rp - p["entry_fee"]
            pct = total / (p["sz0"] * p["en"]) * 100 if p["sz0"] * p["en"] > 0 else 0
            trades.append({
                "sym": sym, "en": round(p["en"], 6), "ex": round(cur, 6),
                "pct": round(pct, 2), "usdt": round(total, 4),
                "r": "TP1+Trail" if p["part"] else "SL"
            })
            bal += total
            pos = None
            continue

        # Time Stop
        if not p["part"] and (i - p["idx"]) * RES / 60 >= TIME_STOP_H:
            cur_gain = (p["en"] - cur) / p["en"] * 100
            init_sl_pct = (p["sl0"] - p["en"]) / p["en"] * 100
            if cur_gain < init_sl_pct * 0.5:
                rem = p["sz"]
                exit_fee_rem = rem * cur * FEE / 100
                rp = rem * (p["en"] - cur) - exit_fee_rem
                total = p["p_usdt"] + rp - p["entry_fee"]
                pct = total / (p["sz0"] * p["en"]) * 100 if p["sz0"] * p["en"] > 0 else 0
                trades.append({
                    "sym": sym, "en": round(p["en"], 6), "ex": round(cur, 6),
                    "pct": round(pct, 2), "usdt": round(total, 4),
                    "r": "TIME_STOP"
                })
                bal += total
                pos = None
                continue

    # End of data open position
    if pos:
        p = pos
        cur = c[-1]
        rem = p["sz"]
        exit_fee_rem = rem * cur * FEE / 100
        rp = rem * (p["en"] - cur) - exit_fee_rem
        total = p["p_usdt"] + rp - p["entry_fee"]
        pct = total / (p["sz0"] * p["en"]) * 100 if p["sz0"] * p["en"] > 0 else 0
        trades.append({
            "sym": sym, "en": round(p["en"], 6), "ex": round(cur, 6),
            "pct": round(pct, 2), "usdt": round(total, 4),
            "r": "EOD"
        })
        bal += total

    return {"final": round(bal, 2), "ret": round((bal - bal0) / bal0 * 100, 2), "trades": trades}


if __name__ == "__main__":
    print("=" * 60)
    print(f"🔬 Backtest SHORT v7.3.0 — Mirror | {DAYS}d | {RES}m | ${INIT_BAL}")
    print("=" * 60)

    btc_4h = fetch("BTCUSDT", 240, DAYS + 30)
    lk = btc_reg_lookup(btc_4h)

    btc_1h = fetch("BTCUSDT", RES, DAYS)
    reg_dist = defaultdict(int)
    for r in lk.values():
        reg_dist[r] += 1
    print(f"BTC Regime: {dict(reg_dist)}")

    all_t = []
    total_stats = defaultdict(int)

    for sym in SYMBOLS:
        d = fetch(sym, RES, DAYS)
        if len(d["c"]) < 100:
            continue
        stats = defaultdict(int)
        res = simulate_short(d, sym, lk, btc_1h, stats)
        for k, val in stats.items():
            total_stats[k] += val
        all_t.extend(res["trades"])
        print(f"  {sym:8s} | trades={len(res['trades']):2d} | ret={res['ret']:+.2f}% | final=${res['final']} | PASSED={stats.get('PASSED',0)}")

    print("=" * 60)
    print("📊 مجموع آمار فیلترها:")
    for k in sorted(total_stats.keys()):
        print(f"  {k}: {total_stats[k]}")

    print("=" * 60)
    if all_t:
        wins = [t for t in all_t if t["pct"] > 0]
        loss = [t for t in all_t if t["pct"] <= 0]
        wr = len(wins) / len(all_t) * 100
        gp = sum(t["pct"] for t in wins)
        gl = abs(sum(t["pct"] for t in loss))
        pf = gp / gl if gl > 0 else 0
        aw = gp / len(wins) if wins else 0
        al = gl / len(loss) if loss else 0
        exp = wr / 100 * aw - (1 - wr / 100) * al
        tp1_n = sum(1 for t in all_t if "TP1" in t["r"])
        print(f"TOTAL: {len(all_t)} trades | TP1_HITS: {tp1_n} ({tp1_n/len(all_t)*100:.0f}%)")
        print(f"WinRate: {wr:.1f}% | PF: {pf:.2f}")
        print(f"AvgWin: {aw:.2f}% | AvgLoss: {al:.2f}% | Expectancy: {exp:.2f}%")
        print(f"Sum PnL%: {sum(t['pct'] for t in all_t):+.2f}% | Sum USDT: {sum(t['usdt'] for t in all_t):+.2f}$")

        print("\nTop 5 wins:")
        for t in sorted(all_t, key=lambda x: x["pct"], reverse=True)[:5]:
            print(f"  {t['sym']:8s} {t['en']:>10} -> {t['ex']:>10} | {t['pct']:+.2f}% | {t['r']}")

        print("\nTop 5 losses:")
        for t in sorted(all_t, key=lambda x: x["pct"])[:5]:
            print(f"  {t['sym']:8s} {t['en']:>10} -> {t['ex']:>10} | {t['pct']:+.2f}% | {t['r']}")

        with open("backtest_short_report.json", "w", encoding="utf-8") as f:
            json.dump({"trades": all_t, "filter_stats": dict(total_stats)}, f, indent=2, default=str)
        print("\nSaved: backtest_short_report.json")
    else:
        print("⚠️ No trades — جدول فیلترها را ببینید")
