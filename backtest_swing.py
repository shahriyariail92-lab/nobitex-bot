"""
backtest_swing.py — BTC/ETH Daily Swing (v3.1)
==============================================
- Fetch 4H bars from Nobitex and resample to 1D
- Only BTC & ETH, wide stops, partial TP1 (50%), trailing 3 ATR, TP2 5R
- Fee 0.35% per side + slippage 0.05%
"""

import time
import json
import requests
from collections import defaultdict

FEE_RATE = 0.0035
SLIPPAGE = 0.0005
RISK_PCT = 0.015          # 1.5% risk per trade
MAX_NOTIONAL = 0.80
INIT_BAL = 51.48
DAYS = 1000
RES_FETCH = 240           # 4H bars from API (proven to work)
SYMBOLS = ["BTCUSDT", "ETHUSDT"]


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
        day_key = d4["t"][i] // 86400
        o = d4["o"][i]
        h = d4["h"][i]
        l = d4["l"][i]
        c = d4["c"][i]
        v = d4["v"][i]
        if day_key not in days:
            days[day_key] = [d4["t"][i], o, h, l, c, v]
        else:
            rec = days[day_key]
            rec[0] = d4["t"][i]
            rec[2] = max(rec[2], h)
            rec[3] = min(rec[3], l)
            rec[4] = c
            rec[5] += v

    keys = sorted(days.keys())
    out = {"t": [], "o": [], "h": [], "l": [], "c": [], "v": []}
    for k in keys:
        rec = days[k]
        out["t"].append(rec[0])
        out["o"].append(rec[1])
        out["h"].append(rec[2])
        out["l"].append(rec[3])
        out["c"].append(rec[4])
        out["v"].append(rec[5])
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
    tr = [
        max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        for i in range(1, len(c))
    ]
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


def bullish(o, h, l, c):
    o1, h1, l1, c1 = o[-1], h[-1], l[-1], c[-1]
    o2, c2 = o[-2], c[-2]
    body = abs(c1 - o1)
    rng = h1 - l1
    if rng <= 0:
        return False
    lw = min(c1, o1) - l1
    if lw > body * 1.5 and (c1 - l1) / rng > 0.55 and c1 >= o1:
        return True
    if c2 < o2 and c1 > o1 and c1 > o2 and o1 < c2:
        return True
    return False


def run():
    print("=" * 70)
    print(f"🧪 Swing v3.1 | {DAYS}d (1D resampled from 4H) | ${INIT_BAL}")
    print("=" * 70)

    data = {}
    for s in SYMBOLS:
        print(f"📥 {s} (4H fetch) ...")
        d4 = fetch_4h(s, RES_FETCH, DAYS)
        d1 = resample_4h_to_1d(d4)
        print(f"   4H bars: {len(d4['c'])} -> 1D bars: {len(d1['c'])}")
        if len(d1["c"]) > 210:
            data[s] = d1

    if not data:
        print("❌ No data loaded")
        return

    balance = INIT_BAL
    pos = None
    trades = []
    peak = balance
    max_dd = 0.0
    start_i = 210
    end_i = min(len(d["t"]) for d in data.values())

    for i in range(start_i, end_i):
        if pos:
            sym = pos["sym"]
            d = data[sym]
            cur = d["c"][i]
            hi = d["h"][i]
            lo = d["l"][i]
            pos["held"] += 1
            pos["high"] = max(pos["high"], hi)
            closed = False
            reason = ""

            if lo <= pos["sl"]:
                fill = d["o"][i] if d["o"][i] < pos["sl"] else pos["sl"]
                fill *= (1 - SLIPPAGE)
                proc = pos["qty"] * fill * (1 - FEE_RATE)
                balance += proc
                pos["proc"] += proc
                closed = True
                reason = "SL"

            if not closed and not pos["tp1_hit"] and hi >= pos["tp1"]:
                fill = pos["tp1"] * (1 - SLIPPAGE)
                part = pos["qty"] * 0.5
                proc = part * fill * (1 - FEE_RATE)
                balance += proc
                pos["proc"] += proc
                pos["qty"] -= part
                pos["tp1_hit"] = True
                pos["sl"] = max(pos["sl"], pos["entry"])

            if not closed and pos["tp1_hit"]:
                pos["sl"] = max(pos["sl"], pos["high"] - 3 * pos["atr"])
                if hi >= pos["tp2"]:
                    fill = pos["tp2"] * (1 - SLIPPAGE)
                    proc = pos["qty"] * fill * (1 - FEE_RATE)
                    balance += proc
                    pos["proc"] += proc
                    closed = True
                    reason = "TP2"

            if closed:
                pnl = pos["proc"] - pos["cost"]
                pct = pnl / pos["cost"] * 100 if pos["cost"] > 0 else 0
                trades.append({
                    "sym": sym, "pnl": pnl, "pct": pct,
                    "reason": reason, "held": pos["held"]
                })
                peak = max(peak, balance)
                max_dd = max(max_dd, (peak - balance) / peak * 100 if peak > 0 else 0)
                pos = None
            continue

        best = None
        for sym, d in data.items():
            c = d["c"][:i + 1]
            h = d["h"][:i + 1]
            l = d["l"][:i + 1]
            o = d["o"][:i + 1]
            if len(c) < 200:
                continue
            e50 = ema(c, 50)
            e200 = ema(c, 200)
            e20 = ema(c, 20)
            if not (e50 and e200 and e20):
                continue
            cur = c[-1]
            if not (e50 > e200 and cur > e200):
                continue
            a = atr(h, l, c, 14)
            if not a:
                continue
            near_ema = l[-1] <= e20 + 0.5 * a or l[-1] <= e50 + 0.5 * a
            if not near_ema:
                continue
            if not (bullish(o, h, l, c) or rsi(c, 14) < 50):
                continue
            sl = min(l[-3:]) - 0.5 * a
            if cur - sl < 1.5 * a:
                sl = cur - 2.5 * a
            risk = cur - sl
            if risk <= 0:
                continue
            tp1 = cur + 2.0 * risk
            tp2 = cur + 5.0 * risk
            score = 10
            if best is None or score > best["score"]:
                best = {
                    "sym": sym, "entry": cur, "sl": sl,
                    "tp1": tp1, "tp2": tp2, "atr": a, "score": score
                }

        if best:
            entry = best["entry"] * (1 + SLIPPAGE)
            risk_unit = entry - best["sl"]
            risk_amt = balance * RISK_PCT
            qty = risk_amt / risk_unit if risk_unit > 0 else 0
            max_n = balance * MAX_NOTIONAL
            if qty * entry > max_n:
                qty = max_n / entry
            notional = qty * entry
            if notional < 5.0:
                continue
            cost = notional * (1 + FEE_RATE)
            if cost > balance:
                qty = balance * 0.98 / (entry * (1 + FEE_RATE))
                cost = qty * entry * (1 + FEE_RATE)
            balance -= cost
            pos = {
                "sym": best["sym"], "entry": entry, "sl": best["sl"],
                "tp1": best["tp1"], "tp2": best["tp2"],
                "qty": qty, "cost": cost, "proc": 0.0,
                "tp1_hit": False, "high": entry, "held": 0, "atr": best["atr"]
            }

    if pos is not None:
        sym = pos["sym"]
        d = data[sym]
        last_c = d["c"][-1]
        fill = last_c * (1 - SLIPPAGE)
        proc = pos["qty"] * fill * (1 - FEE_RATE)
        balance += proc
        pos["proc"] += proc
        pnl = pos["proc"] - pos["cost"]
        pct = pnl / pos["cost"] * 100 if pos["cost"] > 0 else 0
        trades.append({
            "sym": sym, "pnl": pnl, "pct": pct,
            "reason": "EOD", "held": pos["held"]
        })
        peak = max(peak, balance)
        max_dd = max(max_dd, (peak - balance) / peak * 100 if peak > 0 else 0)

    print("\n📊 SUMMARY")
    if not trades:
        print("⚠️ No trades")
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

    print("\nBuy & Hold same window:")
    for s, d in data.items():
        if start_i < len(d["c"]):
            bh = (d["c"][-1] - d["c"][start_i]) / d["c"][start_i] * 100
            print(f"   {s}: {bh:+.2f}%")

    print("\nExit reasons:")
    rc = defaultdict(int)
    for t in trades:
        rc[t["reason"]] += 1
    for k, v in sorted(rc.items(), key=lambda x: -x[1]):
        print(f"   {k}: {v}")

    print("\nTop 5 wins:")
    for t in sorted(trades, key=lambda x: -x["pct"])[:5]:
        print(f"  WIN  {t['sym']:8s} {t['pct']:+.2f}% ({t['reason']}) held {t['held']}d")

    print("\nTop 5 losses:")
    for t in sorted(trades, key=lambda x: x["pct"])[:5]:
        print(f"  LOSS {t['sym']:8s} {t['pct']:+.2f}% ({t['reason']}) held {t['held']}d")


if __name__ == "__main__":
    run()
