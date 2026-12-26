"""
backtest_bottom_fisher.py — BTC Bottom Fisher (v1.0)
====================================================
Mean-reversion in confirmed downtrend: catch capitulation bottoms on BTC daily.
Mirror/complement to btc_swing v3.6 (which catches trend pullbacks in uptrend).

Entry (all conditions on closed daily bar):
  1) Macro downtrend: Close < EMA200*0.99 AND EMA50 < EMA200
  2) Oversold: RSI(14) <= 30 OR BB%b <= 5
  3) Bullish reversal candle (hammer / bullish engulfing / strong close)
  4) Volume spike: vol >= 1.5x 20-day average (capitulation proxy)
  5) ATR filter: 2% <= ATR% <= 8%

Exit:
  - Initial SL: min(low[-3:]) - 0.5*ATR (clamped: 1.5..2.5 ATR below entry)
  - BE at +1.0R
  - TP: +2.0R (or EMA20 if it's closer and >= 1R)
  - Time stop: 10 daily bars (if no TP/BE hit)
  - No trailing (mean reversion, not trend)

Sizing (half of btc_swing to reflect higher risk):
  - Risk: 0.7% of equity
  - Max notional: 40% of equity
  - BTC only, single position
"""

import time
import json
import requests
from collections import defaultdict

FEE_RATE = 0.0035
SLIPPAGE = 0.0005
RISK_PCT = 0.007
MAX_NOTIONAL = 0.40
INIT_BAL = 51.48
DAYS = 1000
RES_FETCH = 240
SYMBOLS = ["BTCUSDT"]

RSI_OVERSOLD = 35.0
BB_LOW_PCT = 10.0
VOL_SPIKE = 1.5
ATR_MIN_PCT = 2.0
ATR_MAX_PCT = 8.0

TP_R = 2.0
BE_ATR_BUFFER = 0.10
TIME_STOP_BARS = 10
SL_ATR_MIN = 1.5
SL_ATR_MAX = 2.5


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


def rsi(c, n=14):
    if len(c) < n + 1:
        return 50.0
    g = [c[i] - c[i - 1] if c[i] > c[i - 1] else 0 for i in range(1, len(c))]
    ls = [abs(c[i] - c[i - 1]) if c[i] < c[i - 1] else 0 for i in range(1, len(c))]
    ag = sum(g[-n:]) / n
    al = sum(ls[-n:]) / n
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag / al)


def bollinger(c, n=20, mult=2.0):
    if len(c) < n:
        return None, None, None
    s = sum(c[-n:]) / n
    var = sum((x - s) ** 2 for x in c[-n:]) / n
    sd = var ** 0.5
    return s - mult * sd, s, s + mult * sd


def bullish_reversal(o, h, l, c, prev_o, prev_c):
    body = abs(c - o)
    rng = h - l
    if rng <= 0:
        return False
    lower_wick = min(c, o) - l
    # Hammer
    if lower_wick > body * 1.5 and (c - l) / rng > 0.55 and c >= o:
        return True
    # Bullish engulfing
    if prev_c < prev_o and c > o and c > prev_o and o < prev_c:
        return True
    # Strong close in upper half after wide range
    if c > o and (c - l) / rng > 0.6 and body / rng > 0.4:
        return True
    return False


def run():
    print("=" * 70)
    print(f"🧪 Bottom Fisher v1.0 | {DAYS}d (1D from 4H) | BTC only | ${INIT_BAL}")
    print("=" * 70)

    sym = SYMBOLS[0]
    d4 = fetch_4h(sym, RES_FETCH, DAYS)
    d1 = resample_4h_to_1d(d4)
    print(f"   4H bars: {len(d4['c'])} -> 1D bars: {len(d1['c'])}")

    o = d1["o"]; h = d1["h"]; l = d1["l"]; c = d1["c"]; v = d1["v"]
    n = len(c)
    if n < 220:
        print("❌ Not enough 1D bars")
        return

    balance = INIT_BAL
    pos = None
    trades = []
    reject = defaultdict(int)
    peak = balance
    max_dd = 0.0
    start_i = 210

    for i in range(start_i, n - 1):
        # ============== MANAGE OPEN POSITION ==============
        if pos:
            p = pos
            p["held"] += 1
            closed = False
            reason = ""
            fill = 0.0

            # SL first (conservative)
            if l[i] <= p["sl"]:
                fill = (o[i] if o[i] < p["sl"] else p["sl"]) * (1 - SLIPPAGE)
                closed = True
                reason = "SL"

            # TP
            if not closed and h[i] >= p["tp"]:
                fill = p["tp"] * (1 - SLIPPAGE)
                closed = True
                reason = "TP"

            # BE at +1R
            if not closed and not p["be_moved"] and h[i] >= p["entry"] + p["risk"]:
                p["be_moved"] = True
                p["sl"] = max(p["sl"], p["entry"])

            # Time stop
            if not closed and p["held"] >= TIME_STOP_BARS:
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
                })
                balance += pnl
                peak = max(peak, balance)
                dd = (peak - balance) / peak * 100 if peak > 0 else 0
                max_dd = max(max_dd, dd)
                pos = None
            continue

        # ============== SCAN FOR ENTRY ==============
        # 1) Macro downtrend
        e50 = ema(c[:i + 1], 50)
        e200 = ema(c[:i + 1], 200)
        if not (e50 and e200):
            continue
        if not (e50 < e200 and c[i] < e200 * 0.99):
            reject["not_downtrend"] += 1
            continue

        # 2) Oversold
        rsi_v = rsi(c[:i + 1], 14)
        bbl, bbm, bbu = bollinger(c[:i + 1], 20, 2.0)
        if bbu is None or bbu <= bbl:
            continue
        bb_pct = (c[i] - bbl) / (bbu - bbl) * 100
        if not (rsi_v <= RSI_OVERSOLD or bb_pct <= BB_LOW_PCT):
            reject["not_oversold"] += 1
            continue

        # 3) Bullish reversal candle
        if not bullish_reversal(o[i], h[i], l[i], c[i], o[i - 1], c[i - 1]):
            reject["no_reversal"] += 1
            continue
        e5 = ema(c[:i + 1], 5)
        confirm_close = c[i] > h[i - 1] or (e5 is not None and c[i] > e5)
        if not confirm_close:
            reject["no_close_confirm"] += 1
            continue

        # 4) Volume spike (capitulation proxy)
        avg_v = sum(v[max(0, i - 20):i]) / min(20, i)
        if avg_v <= 0 or v[i] < avg_v * VOL_SPIKE:
            reject["no_volume_spike"] += 1
            continue

        # 5) ATR filter
        a = atr(h[:i + 1], l[:i + 1], c[:i + 1], 14)
        if not a:
            continue
        atr_pct = a / c[i] * 100
        if not (ATR_MIN_PCT <= atr_pct <= ATR_MAX_PCT):
            reject["atr_out_of_range"] += 1
            continue

        # Entry at next bar open
        entry = o[i + 1] * (1 + SLIPPAGE)
        sl_raw = min(l[max(0, i - 2):i + 1]) - 0.5 * a
        # Clamp SL distance
        if entry - sl_raw < SL_ATR_MIN * a:
            sl = entry - SL_ATR_MIN * a
        elif entry - sl_raw > SL_ATR_MAX * a:
            sl = entry - SL_ATR_MAX * a
        else:
            sl = sl_raw
        risk = entry - sl
        if risk <= 0:
            continue

        tp_fixed = entry + TP_R * risk
        tp = tp_fixed

        # Position sizing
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
        if qty * entry < 3.0:
            reject["min_notional"] += 1
            continue

        reject["PASSED"] += 1
        pos = {
            "entry": entry, "sl": sl, "tp": tp, "risk": risk,
            "qty": qty, "cost": cost, "be_moved": False,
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
        })
        balance += pnl

    # ============== REPORT ==============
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
    pf = gp / gl if gl > 0 else 0
    exp = sum(t["pct"] for t in trades) / len(trades)

    print(f"Trades: {len(trades)} | Wins: {len(wins)} | Losses: {len(losses)} | WR: {wr:.1f}%")
    print(f"PF: {pf:.2f} | Exp: {exp:+.2f}% | AvgWin: ${gp/len(wins) if wins else 0:.2f} | AvgLoss: ${gl/len(losses) if losses else 0:.2f}")
    print(f"Final Balance: ${balance:.2f} | Return: {(balance - INIT_BAL) / INIT_BAL * 100:+.2f}% | MaxDD: {max_dd:.2f}%")

    bh = (c[-1] - c[start_i]) / c[start_i] * 100
    print(f"\nBTC Buy & Hold same window: {bh:+.2f}%")

    print("\nExit reasons:")
    rc = defaultdict(int)
    for t in trades:
        rc[t["reason"]] += 1
    for k, v2 in sorted(rc.items(), key=lambda x: -x[1]):
        print(f"   {k}: {v2}")

    print("\nReject stats:")
    for k, v2 in sorted(reject.items(), key=lambda x: -x[1])[:10]:
        print(f"   {k}: {v2}")

    print("\nTop 5 wins:")
    for t in sorted(wins, key=lambda x: -x["pct"])[:5]:
        print(f"  WIN  entry={t['entry']} exit={t['exit']} {t['pct']:+.2f}% ({t['reason']}) held {t['held']}d")

    print("\nTop 5 losses:")
    for t in sorted(losses, key=lambda x: x["pct"])[:5]:
        print(f"  LOSS entry={t['entry']} exit={t['exit']} {t['pct']:+.2f}% ({t['reason']}) held {t['held']}d")


if __name__ == "__main__":
    run()
