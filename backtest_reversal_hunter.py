"""
backtest_reversal_hunter.py — BTC Reversal Hunter (v2.0)
========================================================
Wyckoff accumulation + Market Structure Shift, relaxed & bug-fixed.

Fixes over v1.0:
- Volume-decline bug fixed (was checking BOS bar itself)
- Capitulation lookback 15 -> 45 days
- BOS trigger uses base-range high (not panic wick)
- Spring allowed: wick up to 6% below cap_low, but close must hold
- Relaxed thresholds (vol 1.4x, body 1.2%, near-low 30%, EMA200 tol 10%)
- Min notional $3 (paper-friendly)
- Trailing stop after 1.5R to let winners run (TP2 = 4R)
- Cooldown 5 bars after each trade
"""

import os
import time
import json
import requests
from collections import defaultdict

FEE_RATE = 0.0035
SLIPPAGE = 0.0005
RISK_PCT = 0.010
MAX_NOTIONAL = 0.60
INIT_BAL = 51.48
DAYS = 1000
RES_FETCH = 240
SYMBOLS = ["BTCUSDT"]

# Environment-configurable parameters
BE_AT_R = float(os.environ.get("BT_BE_AT_R", "1.0"))
TRAIL_ATR_MULT = float(os.environ.get("BT_TRAIL_ATR", "2.5"))
TRAIL_R_MULT = float(os.environ.get("BT_TRAIL_R", "0.8"))
TP2_R = float(os.environ.get("BT_TP2_R", "4.0"))
TIME_STOP_BARS = int(os.environ.get("BT_TIME_STOP", "60"))
MAX_RISK_ATR = float(os.environ.get("BT_MAX_RISK_ATR", "2.5"))


DOWNTREND_TOL = 0.98
NEAR_LOW_PCT = 0.30

CAP_VOL_MULT = 1.4
CAP_MIN_BODY_PCT = 0.012
CAP_LOOKBACK = 45

BASE_MIN_BARS = 2
SPRING_TOL = 0.06
CLOSE_HOLD_TOL = 0.02

BOS_VOL_MIN = 0.7

SL_BELOW_CAP_LOW = 0.02
TRAIL_ACTIVATE_R = 1.5
TRAIL_ATR = 2.5
COOLDOWN_BARS = 5
MIN_NOTIONAL = 3.0


def fetch_4h(sym, res=240, days=1000):
    end = int(time.time())
    start_all = end - days * 86400
    d = {"t": [], "o": [], "h": [], "l": [], "c": [], "v": []}
    cur_end = end
    loops = 0
    while cur_end > start_all and loops < 60:
        cur_start = max(start_all, cur_end - 500 * res * 60)
        url = (
            f"https://apiv2.nobitex.ir/market/udf/history?"
            f"symbol={sym}&resolution={res}&from={cur_start}&to={cur_end}"
        )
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
        dk = d4["t"][i] // 86400
        o, h, l, c, v = d4["o"][i], d4["h"][i], d4["l"][i], d4["c"][i], d4["v"][i]
        if dk not in days:
            days[dk] = [d4["t"][i], o, h, l, c, v]
        else:
            rec = days[dk]
            rec[0] = d4["t"][i]
            rec[2] = max(rec[2], h)
            rec[3] = min(rec[3], l)
            rec[4] = c
            rec[5] += v
    keys = sorted(days.keys())
    out = {"t": [], "o": [], "h": [], "l": [], "c": [], "v": []}
    for k in keys:
        r = days[k]
        out["t"].append(r[0])
        out["o"].append(r[1])
        out["h"].append(r[2])
        out["l"].append(r[3])
        out["c"].append(r[4])
        out["v"].append(r[5])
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


def run():
    print("=" * 70)
    print(f"🧪 Reversal Hunter v2.4 (BE=1.0 default; aggressive BE=1.2 via BT_BE_AT_R=1.2)")
    print("=" * 70)
    print("Wyckoff Sell Climax -> Base/Spring -> BOS (range breakout)")
    print(f"Risk={RISK_PCT*100:.1f}% | MaxNotional={MAX_NOTIONAL*100:.0f}% | Fee={FEE_RATE*100:.2f}%")
    print("=" * 70)

    sym = SYMBOLS[0]
    d4 = fetch_4h(sym, RES_FETCH, DAYS)
    d1 = resample_4h_to_1d(d4)
    print(f"   4H bars: {len(d4['c'])} -> 1D bars: {len(d1['c'])}")

    o = d1["o"]; h = d1["h"]; l = d1["l"]; c = d1["c"]; v = d1["v"]
    n = len(c)
    if n < 220:
        print("❌ Not enough bars")
        return

    balance = INIT_BAL
    pos = None
    trades = []
    reject = defaultdict(int)
    peak = balance
    max_dd = 0.0
    start_i = 210
    used_caps = set()
    cooldown_until = 0

    for i in range(start_i, n - 1):
        if i < cooldown_until and pos is None:
            continue

        if pos:
            p = pos
            p["held"] += 1
            if h[i] > p["high"]:
                p["high"] = h[i]
            closed = False
            reason = ""
            fill = 0.0

            if l[i] <= p["sl"]:
                fill = (o[i] if o[i] < p["sl"] else p["sl"]) * (1 - SLIPPAGE)
                closed = True
                reason = "TRAIL_SL" if p["be_moved"] else "SL"

            if not closed and h[i] >= p["tp"]:
                fill = p["tp"] * (1 - SLIPPAGE)
                closed = True
                reason = "TP"

            if not closed and not p["be_moved"] and h[i] >= p["entry"] + BE_AT_R * p["risk"]:
                p["be_moved"] = True
                p["sl"] = max(p["sl"], p["entry"])

            if not closed and p["be_moved"]:
                trail_dist = max(TRAIL_ATR_MULT * p["atr_entry"], TRAIL_R_MULT * p["risk"])
                trail_sl = p["high"] - trail_dist
                if trail_sl > p["sl"]:
                    p["sl"] = trail_sl

            if not closed and not p["be_moved"] and p["held"] >= TIME_STOP_BARS:
                fill = c[i] * (1 - SLIPPAGE)
                closed = True
                reason = "TIME_STOP"

            if closed:
                proc = p["qty"] * fill * (1 - FEE_RATE)
                pnl = proc - p["cost"]
                pct = pnl / p["cost"] * 100 if p["cost"] > 0 else 0
                trades.append({
                    "entry_i": p["entry_i"], "exit_i": i,
                    "entry": round(p["entry"], 2),
                    "exit": round(fill, 2),
                    "pnl": round(pnl, 4),
                    "pct": round(pct, 2),
                    "reason": reason,
                    "held": p["held"],
                    "r_multiple": round((fill - p["entry"]) / p["risk"], 2) if p["risk"] > 0 else 0,
                })
                balance += pnl
                peak = max(peak, balance)
                dd = (peak - balance) / peak * 100 if peak > 0 else 0
                max_dd = max(max_dd, dd)
                cooldown_until = i + COOLDOWN_BARS
                pos = None
            continue

        e200 = ema(c[:i + 1], 200)
        e50 = ema(c[:i + 1], 50)
        if not e200 or not e50:
            continue
        if e50 > e200:
            reject["ema50_above_200"] += 1
            continue
        if c[i] > e200 * DOWNTREND_TOL:
            reject["not_downtrend"] += 1
            continue
        if i < 60:
            continue
        low60 = min(l[i - 60:i + 1])
        if c[i] > low60 * (1 + NEAR_LOW_PCT):
            reject["not_near_low"] += 1
            continue

        cap = find_capitulation(o, h, l, c, v, i)
        if not cap:
            reject["no_capitulation"] += 1
            continue
        if cap["idx"] in used_caps:
            reject["cap_already_used"] += 1
            continue

        bars_since = i - cap["idx"]
        if bars_since < BASE_MIN_BARS:
            reject["too_soon"] += 1
            continue

        base_slice_l = l[cap["idx"] + 1:i + 1]
        base_slice_c = c[cap["idx"] + 1:i + 1]
        if base_slice_l:
            if min(base_slice_l) < cap["low"] * (1 - SPRING_TOL):
                reject["base_broken"] += 1
                continue
            if min(base_slice_c) < cap["low"] * (1 - CLOSE_HOLD_TOL):
                reject["close_broke_cap_low"] += 1
                continue

        # FIX: volume decline check on bars BEFORE BOS bar (excludes i)
        between_slice = v[cap["idx"] + 1:i]
        if between_slice:
            avg_between = sum(between_slice) / len(between_slice)
            if avg_between > v[cap["idx"]] * 0.8:
                reject["vol_not_declining"] += 1
                continue

        # BOS on base-range high (not panic wick)
        base_highs = h[cap["idx"] + 1:i]
        if not base_highs:
            continue
        base_high = max(base_highs)
        bos_level = min(cap["high"], base_high)
        if c[i] <= bos_level:
            reject["no_bos"] += 1
            continue

        e10 = ema(c[:i + 1], 10)
        if not e10 or c[i] <= e10:
            reject["below_ema10"] += 1
            continue

        avg_v20 = sum(v[max(0, i - 20):i]) / min(20, i)
        if avg_v20 <= 0 or v[i] < avg_v20 * BOS_VOL_MIN:
            reject["bos_vol_low"] += 1
            continue

        entry = o[i + 1] * (1 + SLIPPAGE)
        sl = cap["low"] * (1 - SL_BELOW_CAP_LOW)
        if entry <= sl:
            continue
        risk = entry - sl

        a = atr(h[:i + 1], l[:i + 1], c[:i + 1], 14)
        if a and risk > MAX_RISK_ATR * a:
            reject["sl_too_wide"] += 1
            continue

        tp = entry + TP2_R * risk
        reward = tp - entry
        if reward < 1.2 * risk:
            reject["rr_low"] += 1
            continue

        risk_amt = balance * RISK_PCT
        qty = risk_amt / risk
        max_n = balance * MAX_NOTIONAL
        if qty * entry > max_n:
            qty = max_n / entry
        notional = qty * entry
        cost = notional * (1 + FEE_RATE)
        if cost > balance:
            qty = balance * 0.98 / (entry * (1 + FEE_RATE))
            cost = qty * entry * (1 + FEE_RATE)
        if qty * entry < MIN_NOTIONAL:
            reject["min_notional"] += 1
            continue

        reject["PASSED"] += 1
        used_caps.add(cap["idx"])
        pos = {
            "entry": entry, "sl": sl, "tp": tp, "risk": risk,
            "qty": qty, "cost": cost, "be_moved": False,
            "high": entry, "atr_entry": a if a else entry * 0.02,
            "held": 0, "entry_i": i,
        }

    if pos:
        fill = c[-1] * (1 - SLIPPAGE)
        proc = pos["qty"] * fill * (1 - FEE_RATE)
        pnl = proc - pos["cost"]
        pct = pnl / pos["cost"] * 100 if pos["cost"] > 0 else 0
        trades.append({
            "entry_i": pos["entry_i"], "exit_i": n - 1,
            "entry": round(pos["entry"], 2),
            "exit": round(fill, 2),
            "pnl": round(pnl, 4),
            "pct": round(pct, 2),
            "reason": "EOD",
            "held": pos["held"],
            "r_multiple": round((fill - pos["entry"]) / pos["risk"], 2) if pos["risk"] > 0 else 0,
        })
        balance += pnl

    print("\n📊 SUMMARY")
    if not trades:
        print("⚠️ No trades")
        for k, v2 in sorted(reject.items(), key=lambda x: -x[1]):
            print(f"   reject {k}: {v2}")
        return

    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    wr = len(wins) / len(trades) * 100
    gp = sum(t["pnl"] for t in wins)
    gl = abs(sum(t["pnl"] for t in losses))
    pf = gp / gl if gl > 0 else (float("inf") if gp > 0 else 0)
    exp = sum(t["pct"] for t in trades) / len(trades)

    print(f"Trades: {len(trades)} | Wins: {len(wins)} | Losses: {len(losses)} | WR: {wr:.1f}%")
    pf_str = f"{pf:.2f}" if pf != float("inf") else "inf"
    print(f"PF: {pf_str} | Exp: {exp:+.2f}% | AvgWin: ${gp/len(wins) if wins else 0:.2f} | AvgLoss: ${gl/len(losses) if losses else 0:.2f}")
    print(f"Final Balance: ${balance:.2f} | Return: {(balance - INIT_BAL) / INIT_BAL * 100:+.2f}% | MaxDD: {max_dd:.2f}%")

    bh = (c[-1] - c[start_i]) / c[start_i] * 100
    print(f"\nBTC Buy & Hold same window: {bh:+.2f}%")

    print("\nExit reasons:")
    rc = defaultdict(int)
    for t in trades:
        rc[t["reason"]] += 1
    for k, v2 in sorted(rc.items(), key=lambda x: -x[1]):
        print(f"   {k}: {v2}")

    print("\nR-multiple distribution:")
    r_mult = [t["r_multiple"] for t in trades]
    print(f"   avg R: {sum(r_mult)/len(r_mult):.2f}")
    print(f"   max R: {max(r_mult):.2f}")
    print(f"   min R: {min(r_mult):.2f}")
    print(f"   R>0 count: {sum(1 for r in r_mult if r > 0)}/{len(r_mult)}")

    print("\nReject stats:")
    for k, v2 in sorted(reject.items(), key=lambda x: -x[1])[:12]:
        print(f"   {k}: {v2}")

    print("\nTop 5 wins:")
    for t in sorted(wins, key=lambda x: -x["pct"])[:5]:
        print(f"  WIN  entry={t['entry']} exit={t['exit']} {t['pct']:+.2f}% ({t['r_multiple']:+.2f}R) {t['reason']} held {t['held']}d")

    print("\nTop 5 losses:")
    for t in sorted(losses, key=lambda x: x["pct"])[:5]:
        print(f"  LOSS entry={t['entry']} exit={t['exit']} {t['pct']:+.2f}% ({t['r_multiple']:+.2f}R) {t['reason']} held {t['held']}d")


if __name__ == "__main__":
    run()
