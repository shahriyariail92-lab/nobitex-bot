from strategy_pro import evaluate_setup, btc_regime_from_candles, ema
if position is not None:
    p = position
    sym = p["symbol"]
    idx = sym_idx[sym].get(t)
    if idx is None:
        continue
    d = sym_data[sym]
    o_bar, h_bar, l_bar, c_bar = d["o"][idx], d["h"][idx], d["l"][idx], d["c"][idx]
    p["bars_held"] += 1
    p["highest"] = max(p["highest"], h_bar)
    closed = False
    exit_reason = None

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

    # 5) v2.1: exit only if candle closes below EMA50 (less churn)
    # 🔧 محاسبه‌ی ema50_bar به‌صورت无条件 (قبل از هر شرطی)
    d_cur = sym_data[sym]
    ema50_bar = ema(d_cur["c"][max(0, idx-210):idx+1], 50)
            
    if (not closed and not p["partial_hit"] and
            p["setup_type"] == "trend_pullback" and
            ema50_bar is not None and c_bar < ema50_bar * 0.985):
        fill = c_bar * (1 - SLIPPAGE)
        proceeds = p["remaining"] * fill * (1 - FEE_RATE)
        balance += proceeds
        p["proceeds"] += proceeds
        p["remaining"] = 0.0
        closed = True
        exit_reason = "EMA50_BREAK"

    # 6) Time stop
    if (not closed and not p["partial_hit"] and
            p["bars_held"] >= p["time_stop_bars"]):
        gain_atr = (c_bar - p["entry"]) / p["entry_atr"] if p["entry_atr"] > 0 else 0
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
        pnl_pct = pnl / p["cost"] * 100 if p["cost"] > 0 else 0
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
        dd = (peak_balance - balance) / peak_balance * 100 if peak_balance > 0 else 0
        max_dd = max(max_dd, dd)
        position = None
    continue
