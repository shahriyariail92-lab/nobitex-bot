"""
backtest_pro.py — Portfolio-level multi-regime backtest (v2.1)
==============================================================
- Uses strategy_pro.evaluate_setup (v2.1)
- 4H timeframe, 400 days, fee + slippage aware
- Single open position at a time, scanner picks highest score setup
- Clean exits: SL first, partial TP1, final TP2, trailing, EMA50 break, time stop, max hold
"""

import time
import json
import requests
from collections import defaultdict
from strategy_pro import evaluate_setup, btc_regime_from_candles, ema

FEE_RATE = 0.0035
SLIPPAGE = 0.0005
RISK_PCT = 0.01
MAX_NOTIONAL_PCT = 0.50
MIN_TRADE_USDT = 5.0
INITIAL_BALANCE = 51.48
RES = 240          # 4H
DAYS = 400
SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT",
    "ADAUSDT", "AVAXUSDT", "DOTUSDT", "LINKUSDT", "TRXUSDT"
]


def fetch(sym, res=240, days=400):
    end = int(time.time())
    start_all = end - days * 86400
    d = {"t": [], "o": [], "h": [], "l": [], "c": [], "v": []}
    cur_end = end
    loops = 0
    while cur_end > start_all and loops < 80:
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


def slice_candles(data, end_idx, max_len=300):
    start = max(0, end_idx - max_len + 1)
    return {
        "t": data["t"][start:end_idx + 1],
        "o": data["o"][start:end_idx + 1],
        "h": data["h"][start:end_idx + 1],
        "l": data["l"][start:end_idx + 1],
        "c": data["c"][start:end_idx + 1],
        "v": data["v"][start:end_idx + 1],
    }


def main():
    print("=" * 70)
    print(f"🧪 Backtest PRO v2.1 | {DAYS}d | 4H | ${INITIAL_BALANCE}")
    print("=" * 70)

    print("📥 Fetching BTC 4H ...")
    btc = fetch("BTCUSDT", RES, DAYS)
    print(f"   BTC bars: {len(btc['c'])}")
    if len(btc["c"]) < 220:
        print("❌ Not enough BTC bars")
        return

    btc_regimes = ["unknown"] * len(btc["c"])
    for i in range(210, len(btc["c"])):
        sl = slice_candles(btc, i, 300)
        reg, _ = btc_regime_from_candles(sl)
        btc_regimes[i] = reg

    sym_data = {}
    sym_idx = {}
    for s in SYMBOLS:
        if s == "BTCUSDT":
            d = btc
        else:
            print(f"📥 Fetching {s} ...")
            d = fetch(s, RES, DAYS)
        if len(d["c"]) < 210:
            print(f"   ⚠️ {s}: not enough bars ({len(d['c'])})")
            continue
        sym_data[s] = d
        sym_idx[s] = {t: i for i, t in enumerate(d["t"])}

    balance = INITIAL_BALANCE
    position = None
    trades = []
    reject_stats = defaultdict(int)
    peak_balance = INITIAL_BALANCE
    max_dd = 0.0

    start_i = 210
    end_i = len(btc["t"])
    print(f"🔁 Simulating from bar {start_i} to {end_i} ...")

    for i in range(start_i, end_i):
        t = btc["t"][i]
        reg_now = btc_regimes[i]

        # ================= MANAGE OPEN POSITION =================
        if position is not None:
            p = position
            sym = p["symbol"]
            idx = sym_idx[sym].get(t)
            if idx is None:
                continue

            d = sym_data[sym]
            o_bar = d["o"][idx]
            h_bar = d["h"][idx]
            l_bar = d["l"][idx]
            c_bar = d["c"][idx]

            p["bars_held"] += 1
            p["highest"] = max(p["highest"], h_bar)
            closed = False
            exit_reason = "UNKNOWN"

            # 1) SL first (conservative)
            if l_bar <= p["sl"]:
                fill_base = o_bar if o_bar < p["sl"] else p["sl"]
                fill = fill_base * (1 - SLIPPAGE)
                proceeds = p["remaining"] * fill * (1 - FEE_RATE)
                balance += proceeds
                p["proceeds"] += proceeds
                p["remaining"] = 0.0
                closed = True
                exit_reason = "SL"

            # 2) Partial TP1
            if not closed and not p["partial_hit"] and h_bar >= p["tp1"]:
                fill = p["tp1"] * (1 - SLIPPAGE)
                portion = p["remaining"] * p["partial_pct"]
                proceeds = portion * fill * (1 - FEE_RATE)
                balance += proceeds
                p["proceeds"] += proceeds
                p["remaining"] -= portion
                p["partial_hit"] = True
                p["sl"] = max(p["sl"], p["entry"] + 0.2 * p["entry_atr"])

            # 3) Final TP2
            if not closed and p["partial_hit"] and p["remaining"] > 1e-12 and h_bar >= p["tp2"]:
                fill = p["tp2"] * (1 - SLIPPAGE)
                proceeds = p["remaining"] * fill * (1 - FEE_RATE)
                balance += proceeds
                p["proceeds"] += proceeds
                p["remaining"] = 0.0
                closed = True
                exit_reason = "TP2"

            # 4) Trailing after partial
            if not closed and p["partial_hit"]:
                trail_sl = p["highest"] - p["trail_atr"] * p["entry_atr"]
                p["sl"] = max(p["sl"], trail_sl)

            # 5) EMA50 break exit for trend_pullback (unconditional calc to avoid UnboundLocalError)
            c_slice = d["c"][max(0, idx - 200):idx + 1]
            ema50_val = ema(c_slice, 50) if len(c_slice) >= 50 else None
            if (
                not closed
                and not p["partial_hit"]
                and p["setup_type"] == "trend_pullback"
                and ema50_val is not None
                and c_bar < ema50_val * 0.985
            ):
                fill = c_bar * (1 - SLIPPAGE)
                proceeds = p["remaining"] * fill * (1 - FEE_RATE)
                balance += proceeds
                p["proceeds"] += proceeds
                p["remaining"] = 0.0
                closed = True
                exit_reason = "EMA50_BREAK"

            # 6) Time stop
            if (
                not closed
                and not p["partial_hit"]
                and p["bars_held"] >= p["time_stop_bars"]
            ):
                gain_atr = (c_bar - p["entry"]) / p["entry_atr"] if p["entry_atr"] > 0 else 0.0
                if gain_atr < 0.5:
                    fill = c_bar * (1 - SLIPPAGE)
                    proceeds = p["remaining"] * fill * (1 - FEE_RATE)
                    balance += proceeds
                    p["proceeds"] += proceeds
                    p["remaining"] = 0.0
                    closed = True
                    exit_reason = "TIME_STOP"

            # 7) Max hold
            if not closed and p["bars_held"] >= 60:
                fill = c_bar * (1 - SLIPPAGE)
                proceeds = p["remaining"] * fill * (1 - FEE_RATE)
                balance += proceeds
                p["proceeds"] += proceeds
                p["remaining"] = 0.0
                closed = True
                exit_reason = "MAX_HOLD"

            if closed:
                pnl = p["proceeds"] - p["cost"]
                pnl_pct = pnl / p["cost"] * 100 if p["cost"] > 0 else 0.0
                trades.append({
                    "symbol": sym,
                    "setup_type": p["setup_type"],
                    "entry_time": p["entry_t"],
                    "exit_time": t,
                    "entry": round(p["entry"], 6),
                    "sl": round(p["sl_initial"], 6),
                    "tp1": round(p["tp1"], 6),
                    "tp2": round(p["tp2"], 6),
                    "pnl_usdt": round(pnl, 4),
                    "pnl_pct": round(pnl_pct, 2),
                    "bars_held": p["bars_held"],
                    "partial_hit": p["partial_hit"],
                    "exit_reason": exit_reason,
                    "regime_at_entry": p["regime"],
                    "entry_atr": round(p["entry_atr"], 6),
                })
                peak_balance = max(peak_balance, balance)
                dd = (peak_balance - balance) / peak_balance * 100 if peak_balance > 0 else 0.0
                max_dd = max(max_dd, dd)
                position = None
            continue

        # ================= SCAN FOR NEW SETUP =================
        best = None
        for s, d in sym_data.items():
            idx = sym_idx[s].get(t)
            if idx is None or idx < 210:
                continue
            candles = slice_candles(d, idx, 300)
            setup, reason = evaluate_setup(s, candles, reg_now)
            if setup is None:
                reject_stats[reason] += 1
            else:
                if best is None or setup["score"] > best["score"]:
                    best = setup

        if best is None:
            continue

        entry = best["entry"] * (1 + SLIPPAGE)
        sl = best["sl"]
        if entry <= sl:
            continue

        risk_per_unit = entry - sl
        risk_amt = balance * RISK_PCT
        qty = risk_amt / risk_per_unit if risk_per_unit > 0 else 0.0
        max_notional = balance * MAX_NOTIONAL_PCT
        if qty * entry > max_notional:
            qty = max_notional / entry

        notional = qty * entry
        if notional < MIN_TRADE_USDT:
            reject_stats["min_notional"] += 1
            continue

        entry_fee = notional * FEE_RATE
        cost = notional + entry_fee
        if cost > balance:
            qty = (balance * 0.98) / (entry * (1 + FEE_RATE))
            notional = qty * entry
            if notional < MIN_TRADE_USDT:
                reject_stats["min_notional"] += 1
                continue
            entry_fee = notional * FEE_RATE
            cost = notional + entry_fee

        balance -= cost
        position = {
            "symbol": best["symbol"],
            "setup_type": best["setup_type"],
            "entry": entry,
            "sl": best["sl"],
            "sl_initial": best["sl"],
            "tp1": best["tp1"],
            "tp2": best["tp2"],
            "entry_atr": best["atr"],
            "partial_pct": best["partial_pct"],
            "time_stop_bars": best["time_stop_bars"],
            "trail_atr": best["trail_atr"],
            "remaining": qty,
            "cost": cost,
            "proceeds": 0.0,
            "partial_hit": False,
            "highest": entry,
            "entry_t": t,
            "bars_held": 0,
            "regime": best["regime"],
        }

    # Force close any open position at last bar
    if position is not None:
        p = position
        sym = p["symbol"]
        d = sym_data[sym]
        last_close = d["c"][-1]
        fill = last_close * (1 - SLIPPAGE)
        proceeds = p["remaining"] * fill * (1 - FEE_RATE)
        balance += proceeds
        p["proceeds"] += proceeds
        pnl = p["proceeds"] - p["cost"]
        pnl_pct = pnl / p["cost"] * 100 if p["cost"] > 0 else 0.0
        trades.append({
            "symbol": sym,
            "setup_type": p["setup_type"],
            "entry_time": p["entry_t"],
            "exit_time": btc["t"][-1],
            "entry": round(p["entry"], 6),
            "sl": round(p["sl_initial"], 6),
            "tp1": round(p["tp1"], 6),
            "tp2": round(p["tp2"], 6),
            "pnl_usdt": round(pnl, 4),
            "pnl_pct": round(pnl_pct, 2),
            "bars_held": p["bars_held"],
            "partial_hit": p["partial_hit"],
            "exit_reason": "EOD",
            "regime_at_entry": p["regime"],
            "entry_atr": round(p["entry_atr"], 6),
        })

    # ================= METRICS =================
    print("\n" + "=" * 70)
    print("📊 SUMMARY")
    print("=" * 70)

    if not trades:
        print("⚠️ No trades. Reject stats:")
        for k, v in sorted(reject_stats.items(), key=lambda x: -x[1])[:20]:
            print(f"   {k}: {v}")
        return

    wins = [t for t in trades if t["pnl_usdt"] > 0]
    losses = [t for t in trades if t["pnl_usdt"] <= 0]
    wr = len(wins) / len(trades) * 100
    gp = sum(t["pnl_usdt"] for t in wins)
    gl = abs(sum(t["pnl_usdt"] for t in losses))
    pf = gp / gl if gl > 0 else 0.0
    aw = (gp / len(wins)) if wins else 0.0
    al = (gl / len(losses)) if losses else 0.0
    exp_pct = sum(t["pnl_pct"] for t in trades) / len(trades)
    total_pnl = balance - INITIAL_BALANCE
    ret_pct = total_pnl / INITIAL_BALANCE * 100

    btc_start = btc["c"][start_i]
    btc_end = btc["c"][-1]
    btc_bh = (btc_end - btc_start) / btc_start * 100 if btc_start > 0 else 0.0

    print(f"Trades: {len(trades)} | Wins: {len(wins)} | Losses: {len(losses)} | WR: {wr:.1f}%")
    print(f"Profit Factor: {pf:.2f} | AvgWin: ${aw:.2f} | AvgLoss: ${al:.2f}")
    print(f"Expectancy: {exp_pct:+.2f}% per trade")
    print(f"Final Balance: ${balance:.2f} | Total PnL: ${total_pnl:+.2f} ({ret_pct:+.2f}%)")
    print(f"Max Drawdown (trade-close): {max_dd:.2f}%")
    print(f"BTC Buy&Hold same window: {btc_bh:+.2f}%")

    print("\nExit reasons:")
    rc = defaultdict(int)
    for t in trades:
        rc[t["exit_reason"]] += 1
    for k, v in sorted(rc.items(), key=lambda x: -x[1]):
        print(f"   {k}: {v}")

    print("\nSetup types:")
    sc = defaultdict(int)
    for t in trades:
        sc[t["setup_type"]] += 1
    for k, v in sorted(sc.items(), key=lambda x: -x[1]):
        print(f"   {k}: {v}")

    print("\nReject stats (top 15):")
    for k, v in sorted(reject_stats.items(), key=lambda x: -x[1])[:15]:
        print(f"   {k}: {v}")

    print("\nPer-symbol:")
    ps = defaultdict(lambda: {"trades": 0, "pnl": 0.0})
    for t in trades:
        ps[t["symbol"]]["trades"] += 1
        ps[t["symbol"]]["pnl"] += t["pnl_usdt"]
    for s, v in sorted(ps.items(), key=lambda x: -x[1]["pnl"]):
        print(f"   {s:10s} trades={v['trades']:3d} pnl=${v['pnl']:+.2f}")

    print("\nTop 5 wins:")
    for t in sorted(trades, key=lambda x: x["pnl_pct"], reverse=True)[:5]:
        print(f"   {t['symbol']:10s} {t['setup_type']:16s} {t['pnl_pct']:+.2f}% ({t['exit_reason']})")

    print("\nTop 5 losses:")
    for t in sorted(trades, key=lambda x: x["pnl_pct"])[:5]:
        print(f"   {t['symbol']:10s} {t['setup_type']:16s} {t['pnl_pct']:+.2f}% ({t['exit_reason']})")

    with open("backtest_pro_report.json", "w", encoding="utf-8") as f:
        json.dump({
            "config": {
                "days": DAYS,
                "res": RES,
                "fee": FEE_RATE,
                "risk_pct": RISK_PCT,
                "max_notional_pct": MAX_NOTIONAL_PCT,
            },
            "metrics": {
                "trades": len(trades),
                "wr": wr,
                "pf": pf,
                "expectancy_pct": exp_pct,
                "final_balance": balance,
                "ret_pct": ret_pct,
                "max_dd": max_dd,
                "btc_buy_hold_pct": btc_bh,
            },
            "reject_stats": dict(reject_stats),
            "trades": trades,
        }, f, indent=2, default=str)
    print("\nSaved: backtest_pro_report.json")


if __name__ == "__main__":
    main()
