"""
backtest_short_btc.py — BTC Daily Short (v1.0)
==============================================
Mirror of Swing v3.6 for shorting BTCUSDT on 1D timeframe.
Includes:
- Margin interest 0.04%/day on notional
- Liquidation guard (50% adverse move or equity < 10% notional)
- Equity curve tracking (unrealized + accrued interest) for realistic MaxDD
- Fees 0.35% per side + slippage 0.05%
"""

import time
import json
import requests
from collections import defaultdict

FEE_RATE = 0.0035
SLIPPAGE = 0.0005
RISK_PCT = 0.015
MAX_NOTIONAL = 0.50          # conservative for margin short
MARGIN_INTEREST_DAILY = 0.0004
LIQ_MOVE = 0.50              # 50% adverse move triggers liquidation
INIT_BAL = 51.48
DAYS = 1000
RES_FETCH = 240
SYMBOLS = ["BTCUSDT"]

TP1_R = 1.5
TP2_R = 6.0
TRAIL_ATR = 4.0
DEAD_CAPITAL_BARS = 30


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
        o, h, l, c, v = d4["o"][i], d4["h"][i], d4["l"][i], d4["c"][i], d4["v"][i]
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


def bearish(o, h, l, c):
    """Shooting star, bearish engulfing, or strong red close in lower half."""
    o1, h1, l1, c1 = o[-1], h[-1], l[-1], c[-1]
    o2, c2 = o[-2], c[-2]
    body = abs(c1 - o1)
    rng = h1 - l1
    if rng <= 0:
        return False
    uw = h1 - max(c1, o1)
    if uw > body * 1.5 and (h1 - c1) / rng > 0.55 and c1 <= o1:
        return True
    if c2 > o2 and c1 < o1 and c1 < o2 and o1 > c2:
        return True
    if c1 < o1 and c1 < (h1 + l1) / 2 and (h1 - c1) / rng > 0.55:
        return True
    return False


def run():
    print("=" * 70)
    print(f"🧪 Short BTC v1.0 | {DAYS}d (1D from 4H) | Interest 0.04%/d | ${INIT_BAL}")
    print("=" * 70)

    sym = SYMBOLS[0]
    print(f"📥 {sym} (4H fetch) ...")
    d4 = fetch_4h(sym, RES_FETCH, DAYS)
    d1 = resample_4h_to_1d(d4)
    print(f"   4H bars: {len(d4['c'])} -> 1D bars: {len(d1['c'])}")
    if len(d1["c"]) < 215:
        print("❌ Not enough bars")
        return

    c, h, l, o = d1["c"], d1["h"], d1["l"], d1["o"]
    n = len(c)
    start_i = 210
    end_i = n

    balance = INIT_BAL          # free cash (includes short-sale credit while in position)
    pos = None
    trades = []
    reject = defaultdict(int)
    peak_equity = INIT_BAL
    max_dd = 0.0
    equity_curve = []

    for i in range(start_i, end_i):
        cur, hi, lo = c[i], h[i], l[i]

        # ================= MANAGE OPEN SHORT =================
        if pos is not None:
            pos["held"] += 1
            pos["low"] = min(pos["low"], lo)

            # Accrue daily margin interest
            daily_interest = pos["notional"] * MARGIN_INTEREST_DAILY
            balance -= daily_interest
            pos["interest"] += daily_interest

            equity_now = balance - pos["owe"] * cur
            peak_equity = max(peak_equity, equity_now)
            dd_now = (peak_equity - equity_now) / peak_equity * 100 if peak_equity > 0 else 0
            max_dd = max(max_dd, dd_now)
            equity_curve.append(equity_now)

            closed = False
            reason = ""
            fill = 0.0

            # 1) Liquidation guard
            if hi >= pos["entry"] * (1 + LIQ_MOVE) or equity_now <= pos["notional"] * 0.10:
                fill = max(hi if hi > pos["sl"] else pos["sl"], pos["entry"] * (1 + LIQ_MOVE) if hi >= pos["entry"] * (1 + LIQ_MOVE) else hi)
                fill *= (1 + SLIPPAGE)
                closed = True
                reason = "LIQUIDATION"

            # 2) Stop loss / trailing stop (price rises to SL)
            if not closed and hi >= pos["sl"]:
                fill_base = o[i] if o[i] > pos["sl"] else pos["sl"]
                fill = fill_base * (1 + SLIPPAGE)
                closed = True
                reason = "TRAIL_SL" if pos["be_moved"] else "INITIAL_SL"

            # 3) Move SL to BE at 1.5R (price drops to tp1)
            if not closed and not pos["be_moved"] and lo <= pos["tp1"]:
                pos["be_moved"] = True
                pos["sl"] = min(pos["sl"], pos["entry"])

            # 4) Trail / TP2
            if not closed and pos["be_moved"]:
                trail_sl = pos["low"] + TRAIL_ATR * pos["atr"]
                pos["sl"] = min(pos["sl"], trail_sl)
                if lo <= pos["tp2"]:
                    fill = pos["tp2"] * (1 + SLIPPAGE)
                    closed = True
                    reason = "TP2"

            # 5) EMA20 break upward after BE
            if not closed and pos["be_moved"]:
                e20_now = ema(c[max(0, i - 30):i + 1], 20)
                if e20_now is not None and cur > e20_now * 1.015:
                    fill = cur * (1 + SLIPPAGE)
                    closed = True
                    reason = "EMA20_BREAK"

            # 6) Dead capital exit
            if not closed and not pos["be_moved"] and pos["held"] >= DEAD_CAPITAL_BARS:
                fill = cur * (1 + SLIPPAGE)
                closed = True
                reason = "DEAD_CAPITAL"

            if closed:
                buy_cost = pos["owe"] * fill * (1 + FEE_RATE)
                balance -= buy_cost
                entry_credit = pos["notional"] * (1 - FEE_RATE)
                pnl = entry_credit - buy_cost - pos["interest"]
                pct = pnl / pos["notional"] * 100 if pos["notional"] > 0 else 0.0
                trades.append({
                    "sym": sym, "pnl": pnl, "pct": pct,
                    "reason": reason, "held": pos["held"],
                    "entry_i": pos["entry_i"], "exit_i": i,
                    "interest": round(pos["interest"], 4)
                })
                pos = None
            continue

        # ================= SCAN FOR SHORT ENTRY =================
        cc = c[:i + 1]
        hh = h[:i + 1]
        ll = l[:i + 1]
        oo = o[:i + 1]
        if len(cc) < 205:
            continue

        e20 = ema(cc, 20)
        e50 = ema(cc, 50)
        e200 = ema(cc, 200)
        if not (e20 and e50 and e200):
            continue

        if not (e50 < e200 * 0.99 and cur < e200 * 0.99):
            reject["macro_downtrend"] += 1
            continue

        a = atr(hh, ll, cc, 14)
        if not a:
            continue

        near_ema = hh[-1] >= e20 - 0.5 * a or hh[-1] >= e50 - 0.5 * a
        if not near_ema:
            reject["no_pullback"] += 1
            continue

        rsi_v = rsi(cc, 14)
        if not bearish(oo, hh, ll, cc):
            reject["no_confirmation"] += 1
            continue
        if rsi_v < 28:
            reject["rsi_oversold"] += 1
            continue

        sl = max(hh[-3:]) + 0.5 * a
        if sl - cur < 1.5 * a:
            sl = cur + 2.5 * a
        risk = sl - cur
        if risk <= 0:
            continue

        tp1 = cur - TP1_R * risk
        tp2 = cur - TP2_R * risk
        if tp1 <= 0 or tp2 <= 0:
            continue

        entry = cur * (1 - SLIPPAGE)
        equity_now = balance
        risk_amt = equity_now * RISK_PCT
        qty = risk_amt / risk if risk > 0 else 0
        max_n = equity_now * MAX_NOTIONAL
        if qty * entry > max_n:
            qty = max_n / entry
        notional = qty * entry
        if notional < 5.0:
            reject["min_notional"] += 1
            continue

        # credit short-sale proceeds to balance
        balance += notional * (1 - FEE_RATE)
        pos = {
            "sym": sym, "entry": entry, "sl": sl, "tp1": tp1, "tp2": tp2,
            "owe": qty, "notional": notional, "be_moved": False,
            "low": entry, "held": 0, "atr": a, "entry_i": i,
            "interest": 0.0
        }

    # Force close at EOD
    if pos is not None:
        i = end_i - 1
        fill = c[-1] * (1 + SLIPPAGE)
        buy_cost = pos["owe"] * fill * (1 + FEE_RATE)
        balance -= buy_cost
        entry_credit = pos["notional"] * (1 - FEE_RATE)
        pnl = entry_credit - buy_cost - pos["interest"]
        pct = pnl / pos["notional"] * 100 if pos["notional"] > 0 else 0.0
        trades.append({
            "sym": sym, "pnl": pnl, "pct": pct,
            "reason": "EOD", "held": pos["held"],
            "entry_i": pos["entry_i"], "exit_i": i,
            "interest": round(pos["interest"], 4)
        })
        pos = None

    # ================= SUMMARY =================
    print("\n📊 SUMMARY (Full period)")
    if not trades:
        print("⚠️ No trades")
        for k, v in sorted(reject.items(), key=lambda x: -x[1])[:10]:
            print(f"   reject {k}: {v}")
        return

    def stats(tlist):
        if not tlist:
            return None
        w = [t for t in tlist if t["pnl"] > 0]
        ls = [t for t in tlist if t["pnl"] <= 0]
        wr = len(w) / len(tlist) * 100
        gp = sum(t["pnl"] for t in w)
        gl = abs(sum(t["pnl"] for t in ls))
        pf = gp / gl if gl > 0 else 0
        exp = sum(t["pct"] for t in tlist) / len(tlist)
        return {"n": len(tlist), "w": len(w), "l": len(ls), "wr": wr,
                "pf": pf, "exp": exp, "gp": gp, "gl": gl}

    s_all = stats(trades)
    total_interest = sum(t.get("interest", 0) for t in trades)
    print(f"Trades: {s_all['n']} | Wins: {s_all['w']} | Losses: {s_all['l']} | WR: {s_all['wr']:.1f}%")
    print(f"PF: {s_all['pf']:.2f} | Exp: {s_all['exp']:+.2f}% | AvgWin: ${s_all['gp']/s_all['w'] if s_all['w'] else 0:.2f} | AvgLoss: ${s_all['gl']/s_all['l'] if s_all['l'] else 0:.2f}")
    print(f"Total Margin Interest Paid: ${total_interest:.2f}")
    print(f"Final Balance: ${balance:.2f} | Return: {(balance - INIT_BAL) / INIT_BAL * 100:+.2f}% | MaxDD: {max_dd:.2f}%")

    mid_i = start_i + (end_i - start_i) // 2
    t1 = [t for t in trades if t["exit_i"] <= mid_i]
    t2 = [t for t in trades if t["exit_i"] > mid_i]
    s1, s2 = stats(t1), stats(t2)
    if s1 and s2:
        print(f"\nFirst half : n={s1['n']} WR={s1['wr']:.1f}% PF={s1['pf']:.2f} Exp={s1['exp']:+.2f}%")
        print(f"Second half: n={s2['n']} WR={s2['wr']:.1f}% PF={s2['pf']:.2f} Exp={s2['exp']:+.2f}%")

    print("\nBuy & Hold same window:")
    bh = (c[-1] - c[start_i]) / c[start_i] * 100
    print(f"   {sym}: {bh:+.2f}%  (negative means market fell, good for short)")

    print("\nExit reasons:")
    rc = defaultdict(int)
    for t in trades:
        rc[t["reason"]] += 1
    for k, v in sorted(rc.items(), key=lambda x: -x[1]):
        print(f"   {k}: {v}")

    print("\nReject stats:")
    for k, v in sorted(reject.items(), key=lambda x: -x[1])[:10]:
        print(f"   {k}: {v}")

    print("\nTop wins:")
    for t in sorted([t for t in trades if t["pnl"] > 0], key=lambda x: -x["pct"])[:5]:
        print(f"  WIN  {t['sym']:8s} {t['pct']:+.2f}% ({t['reason']}) held {t['held']}d int=${t['interest']}")

    print("\nTop losses:")
    for t in sorted([t for t in trades if t["pnl"] <= 0], key=lambda x: x["pct"])[:5]:
        print(f"  LOSS {t['sym']:8s} {t['pct']:+.2f}% ({t['reason']}) held {t['held']}d int=${t['interest']}")


if __name__ == "__main__":
    run()
