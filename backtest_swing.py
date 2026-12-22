"""
backtest_swing.py — BTC Daily Swing (v3.6)
==========================================
Changes over v3.5:
- Dead-Capital Exit: close position if not BE_moved after 30 daily bars
- Stricter macro trend filter: e50 > e200*1.01 and close > e200*1.01
- Keeps BTC-only, BE at 1.5R, trail 4 ATR / EMA20 break, TP2 6R
"""

import time
import json
import requests
from collections import defaultdict

FEE_RATE = 0.0035
SLIPPAGE = 0.0005
RISK_PCT = 0.015
MAX_NOTIONAL = 0.80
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
    print(f"🧪 Swing v3.6 | {DAYS}d (1D from 4H) | Symbols: {SYMBOLS} | ${INIT_BAL}")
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
    reject = defaultdict(int)
    start_i = 210
    end_i = min(len(d["t"]) for d in data.values())

    for i in range(start_i, end_i):
        if pos:
            sym = pos["sym"]
            d = data[sym]
            cur, hi, lo = d["c"][i], d["h"][i], d["l"][i]
            pos["held"] += 1
            pos["high"] = max(pos["high"], hi)
            closed = False
            reason = ""

            # 1) SL / trailing SL hit
            if lo <= pos["sl"]:
                fill = (d["o"][i] if d["o"][i] < pos["sl"] else pos["sl"]) * (1 - SLIPPAGE)
                proc = pos["qty"] * fill * (1 - FEE_RATE)
                balance += proc
                pos["proc"] += proc
                closed = True
                reason = "TRAIL_SL" if pos["be_moved"] else "INITIAL_SL"

            # 2) Move SL to BE at 1.5R
            if not closed and not pos["be_moved"] and hi >= pos["tp1"]:
                pos["be_moved"] = True
                pos["sl"] = max(pos["sl"], pos["entry"])

            # 3) Trail or hit TP2
            if not closed and pos["be_moved"]:
                pos["sl"] = max(pos["sl"], pos["high"] - TRAIL_ATR * pos["atr"])
                if hi >= pos["tp2"]:
                    fill = pos["tp2"] * (1 - SLIPPAGE)
                    proc = pos["qty"] * fill * (1 - FEE_RATE)
                    balance += proc
                    pos["proc"] += proc
                    closed = True
                    reason = "TP2"

            # 4) EMA20 break after BE
            if not closed and pos["be_moved"]:
                e20_now = ema(d["c"][max(0, i - 30):i + 1], 20)
                if e20_now is not None and cur < e20_now * 0.985:
                    fill = cur * (1 - SLIPPAGE)
                    proc = pos["qty"] * fill * (1 - FEE_RATE)
                    balance += proc
                    pos["proc"] += proc
                    closed = True
                    reason = "EMA20_BREAK"

            # 5) Dead-capital exit (if not BE_moved after 30 bars)
            if not closed and not pos["be_moved"] and pos["held"] >= DEAD_CAPITAL_BARS:
                fill = cur * (1 - SLIPPAGE)
                proc = pos["qty"] * fill * (1 - FEE_RATE)
                balance += proc
                pos["proc"] += proc
                closed = True
                reason = "DEAD_CAPITAL"

            if closed:
                pnl = pos["proc"] - pos["cost"]
                pct = pnl / pos["cost"] * 100 if pos["cost"] > 0 else 0
                trades.append({
                    "sym": sym, "pnl": pnl, "pct": pct,
                    "reason": reason, "held": pos["held"],
                    "entry_i": pos["entry_i"], "exit_i": i
                })
                peak = max(peak, balance)
                max_dd = max(max_dd, (peak - balance) / peak * 100 if peak > 0 else 0)
                pos = None
            continue

        # Entry scan
        best = None
        for sym, d in data.items():
            c, h, l, o = d["c"][:i + 1], d["h"][:i + 1], d["l"][:i + 1], d["o"][:i + 1]
            if len(c) < 205:
                continue
            e20, e50, e200 = ema(c, 20), ema(c, 50), ema(c, 200)
            if not (e20 and e50 and e200):
                continue
            cur = c[-1]
            if not (e50 > e200 * 1.01 and cur > e200 * 1.01):
                reject["macro_trend"] += 1
                continue
            a = atr(h, l, c, 14)
            if not a:
                continue
            near_ema = l[-1] <= e20 + 0.5 * a or l[-1] <= e50 + 0.5 * a
            if not near_ema:
                reject["no_pullback"] += 1
                continue
            rsi_v = rsi(c, 14)
            conf_bull = bullish(o, h, l, c)
            conf_oversold = (rsi_v <= 38 and bullish(o, h, l, c))
            if not (conf_bull or conf_oversold):
                reject["no_confirmation"] += 1
                continue
            if rsi_v > 72:
                reject["rsi_overbought"] += 1
                continue

            sl = min(l[-3:]) - 0.5 * a
            if cur - sl < 1.5 * a:
                sl = cur - 2.5 * a
            risk = cur - sl
            if risk <= 0:
                continue
            tp1 = cur + TP1_R * risk
            tp2 = cur + TP2_R * risk

            score = 10 + (rsi_v / 10)
            if best is None or score > best["score"]:
                best = {
                    "sym": sym, "entry": cur, "sl": sl, "tp1": tp1,
                    "tp2": tp2, "atr": a, "score": score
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
                "be_moved": False, "high": entry, "held": 0,
                "atr": best["atr"], "entry_i": i
            }

    if pos is not None:
        sym = pos["sym"]
        d = data[sym]
        fill = d["c"][-1] * (1 - SLIPPAGE)
        proc = pos["qty"] * fill * (1 - FEE_RATE)
        balance += proc
        pos["proc"] += proc
        pnl = pos["proc"] - pos["cost"]
        pct = pnl / pos["cost"] * 100 if pos["cost"] > 0 else 0
        trades.append({
            "sym": sym, "pnl": pnl, "pct": pct,
            "reason": "EOD", "held": pos["held"],
            "entry_i": pos["entry_i"], "exit_i": end_i - 1
        })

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
        return {
            "n": len(tlist), "w": len(w), "l": len(ls), "wr": wr,
            "pf": pf, "exp": exp, "gp": gp, "gl": gl
        }

    s_all = stats(trades)
    print(f"Trades: {s_all['n']} | Wins: {s_all['w']} | Losses: {s_all['l']} | WR: {s_all['wr']:.1f}%")
    print(f"PF: {s_all['pf']:.2f} | Exp: {s_all['exp']:+.2f}% | AvgWin: ${s_all['gp']/s_all['w'] if s_all['w'] else 0:.2f} | AvgLoss: ${s_all['gl']/s_all['l'] if s_all['l'] else 0:.2f}")
    print(f"Final Balance: ${balance:.2f} | Return: {(balance - INIT_BAL) / INIT_BAL * 100:+.2f}% | MaxDD: {max_dd:.2f}%")

    mid_i = start_i + (end_i - start_i) // 2
    t1 = [t for t in trades if t["exit_i"] <= mid_i]
    t2 = [t for t in trades if t["exit_i"] > mid_i]
    s1, s2 = stats(t1), stats(t2)
    if s1 and s2:
        print(f"\nFirst half : n={s1['n']} WR={s1['wr']:.1f}% PF={s1['pf']:.2f} Exp={s1['exp']:+.2f}%")
        print(f"Second half: n={s2['n']} WR={s2['wr']:.1f}% PF={s2['pf']:.2f} Exp={s2['exp']:+.2f}%")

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

    print("\nReject stats:")
    for k, v in sorted(reject.items(), key=lambda x: -x[1])[:10]:
        print(f"   {k}: {v}")

    print("\nTop wins:")
    for t in sorted([t for t in trades if t["pnl"] > 0], key=lambda x: -x["pct"])[:5]:
        print(f"  WIN  {t['sym']:8s} {t['pct']:+.2f}% ({t['reason']}) held {t['held']}d")

    print("\nTop losses:")
    for t in sorted([t for t in trades if t["pnl"] <= 0], key=lambda x: x["pct"])[:5]:
        print(f"  LOSS {t['sym']:8s} {t['pct']:+.2f}% ({t['reason']}) held {t['held']}d")


if __name__ == "__main__":
    run()
