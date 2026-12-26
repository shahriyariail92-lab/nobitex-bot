"""
Technicalist Pro v7.2.1 — conservative multi-timeframe portfolio backtest
Educational research prototype. Not a live trading bot.

Improvements over v7.2:
- Fixed equity curve & Max Drawdown calculation (mark-to-market every 15m)
- Added margin_used tracking and total margin cap
- Updated risk_usdt after TP1/BE/trailing
- Configurable via env: BT_DAYS, BT_FEE, BT_SLIPPAGE, BT_LEVERAGE, BT_SYMBOLS
- Safer default DAYS=120 for 15m history depth on Nobitex UDF
"""

import os
import time
import json
import math
import csv
import logging
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timezone

import requests

# ------------------------- CONFIG -------------------------
SYMBOLS = [
    s.strip().upper() for s in os.environ.get(
        "BT_SYMBOLS",
        "BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT,DOGEUSDT,ADAUSDT,AVAXUSDT,DOTUSDT,LINKUSDT,TRXUSDT"
    ).split(",") if s.strip()
]
DAYS = int(os.environ.get("BT_DAYS", "300"))          # 15m depth: 120d safe, 240d may hit API limits
BASE_MINUTES = 60
INITIAL_BALANCE = 51.48

# Risk / portfolio
RISK_PER_TRADE = 0.005
MAX_MARGIN_FRACTION = 0.20       # per position margin cap
LEVERAGE = float(os.environ.get("BT_LEVERAGE", "2.0"))
MAX_OPEN_POSITIONS = 3
MAX_TOTAL_OPEN_RISK = 0.02
MAX_TOTAL_MARGIN_FRACTION = 0.60  # across all open positions
DAILY_LOSS_LIMIT = 0.03
MAX_HOLD_HOURS = int(os.environ.get("BT_MAX_HOLD_HOURS", "24"))

# Costs (override via env; Nobitex spot/margin fee is ~0.35% per side)
TAKER_FEE_RATE = float(os.environ.get("BT_FEE", "0.001"))
SLIPPAGE_RATE = float(os.environ.get("BT_SLIPPAGE", "0.0005"))
FUNDING_RATE_PER_8H = float(os.environ.get("BT_FUNDING", "0.0"))
MIN_NOTIONAL_USDT = 6.0

# Strategy
ATR_PERIOD = 14
ADX_MIN = 18.0
ATR_MIN_PCT = 0.10
ATR_MAX_PCT = 5.0
INITIAL_STOP_ATR = 1.8
TP1_R = 1.5
TP1_CLOSE_FRACTION = float(os.environ.get("BT_TP1_CLOSE", "0.5"))
BE_ATR_BUFFER = 0.10
TRAIL_ACTIVATE_R = float(os.environ.get("BT_TRAIL_ACTIVATE_R", "1.5"))
TRAIL_ATR_MULT = float(os.environ.get("BT_TRAIL_ATR", "2.0"))

# Data
API_URL = "https://apiv2.nobitex.ir/market/udf/history"
REQUEST_TIMEOUT = 20
REQUEST_PAUSE = 0.15
MAX_RETRIES = 4
WARMUP_4H_BARS = 220

OUT_JSON = "technicalist_pro_v72_report.json"
OUT_CSV = "technicalist_pro_v72_trades.csv"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%H:%M:%S"
)
log = logging.getLogger("TechnicalistPro")


# ------------------------- DATA -------------------------
def fetch_history(symbol, resolution=15, days=120):
    end = int(time.time())
    start_all = end - days * 86400
    rows = {}
    cursor_end = end
    chunk_seconds = 500 * resolution * 60
    session = requests.Session()
    loops = 0

    while cursor_end > start_all and loops < 200:
        cursor_start = max(start_all, cursor_end - chunk_seconds)
        params = {
            "symbol": symbol,
            "resolution": str(resolution),
            "from": cursor_start,
            "to": cursor_end,
        }
        payload = None
        for attempt in range(MAX_RETRIES):
            try:
                response = session.get(API_URL, params=params, timeout=REQUEST_TIMEOUT)
                if response.status_code == 429 or response.status_code >= 500:
                    time.sleep((attempt + 1) * 1.5)
                    continue
                response.raise_for_status()
                payload = response.json()
                break
            except Exception as exc:
                if attempt == MAX_RETRIES - 1:
                    log.warning("%s fetch failed: %s", symbol, exc)
                time.sleep((attempt + 1) * 1.0)

        if not payload or payload.get("s") != "ok":
            break

        ts = payload.get("t", [])
        if not ts:
            break

        keys = ("o", "h", "l", "c", "v")
        if any(len(payload.get(k, [])) != len(ts) for k in keys):
            log.warning("%s returned mismatched OHLCV arrays; stopping chunk fetch", symbol)
            break

        for j, stamp in enumerate(ts):
            try:
                row = (
                    float(payload["o"][j]), float(payload["h"][j]),
                    float(payload["l"][j]), float(payload["c"][j]),
                    float(payload["v"][j])
                )
                if all(math.isfinite(x) for x in row) and row[1] >= row[2]:
                    rows[int(stamp)] = row
            except (TypeError, ValueError):
                continue

        oldest = min(int(x) for x in ts)
        if oldest >= cursor_end:
            break
        cursor_end = oldest - 1
        loops += 1
        time.sleep(REQUEST_PAUSE)

    stamps = sorted(rows)
    if not stamps:
        return {"t": [], "open": [], "high": [], "low": [], "close": [], "volume": []}

    step = resolution * 60
    now = int(time.time())
    stamps = [s for s in stamps if s + step <= now]
    out = {"t": stamps, "open": [], "high": [], "low": [], "close": [], "volume": []}
    for s in stamps:
        o, h, l, c, v = rows[s]
        out["open"].append(o)
        out["high"].append(h)
        out["low"].append(l)
        out["close"].append(c)
        out["volume"].append(v)

    gaps = sum(1 for a, b in zip(stamps, stamps[1:]) if b - a != step)
    if gaps:
        log.warning("%s has %d missing/non-contiguous candle intervals", symbol, gaps)
    return out


def resample_ohlcv(data, minutes):
    step = minutes * 60
    buckets = {}
    for i, stamp in enumerate(data["t"]):
        bucket = (stamp // step) * step
        row = buckets.get(bucket)
        if row is None:
            buckets[bucket] = [
                stamp, data["open"][i], data["high"][i], data["low"][i],
                data["close"][i], data["volume"][i], 1
            ]
        else:
            row[2] = max(row[2], data["high"][i])
            row[3] = min(row[3], data["low"][i])
            row[4] = data["close"][i]
            row[5] += data["volume"][i]
            row[6] += 1

    result = {"t": [], "open": [], "high": [], "low": [], "close": [], "volume": []}
    expected = minutes // BASE_MINUTES
    for bucket in sorted(buckets):
        r = buckets[bucket]
        if r[6] != expected:
            continue
        result["t"].append(bucket + step)
        result["open"].append(r[1])
        result["high"].append(r[2])
        result["low"].append(r[3])
        result["close"].append(r[4])
        result["volume"].append(r[5])
    return result


# ------------------------- INDICATORS -------------------------
def ema_series(values, period):
    out = [None] * len(values)
    if len(values) < period:
        return out
    alpha = 2.0 / (period + 1.0)
    value = sum(values[:period]) / period
    out[period - 1] = value
    for i in range(period, len(values)):
        value += alpha * (values[i] - value)
        out[i] = value
    return out


def rma_series(values, period):
    out = [None] * len(values)
    if len(values) < period:
        return out
    value = sum(values[:period]) / period
    out[period - 1] = value
    alpha = 1.0 / period
    for i in range(period, len(values)):
        value = value * (1.0 - alpha) + values[i] * alpha
        out[i] = value
    return out


def atr_series(high, low, close, period=14):
    tr = [None] * len(close)
    for i in range(len(close)):
        if i == 0:
            tr[i] = high[i] - low[i]
        else:
            tr[i] = max(
                high[i] - low[i],
                abs(high[i] - close[i - 1]),
                abs(low[i] - close[i - 1])
            )
    return rma_series(tr, period)


def adx_series(high, low, close, period=14):
    n = len(close)
    tr, plus_dm, minus_dm = [0.0] * n, [0.0] * n, [0.0] * n
    for i in range(1, n):
        up = high[i] - high[i - 1]
        down = low[i - 1] - low[i]
        plus_dm[i] = up if up > down and up > 0 else 0.0
        minus_dm[i] = down if down > up and down > 0 else 0.0
        tr[i] = max(
            high[i] - low[i],
            abs(high[i] - close[i - 1]),
            abs(low[i] - close[i - 1])
        )

    atr = rma_series(tr, period)
    psm = rma_series(plus_dm, period)
    msm = rma_series(minus_dm, period)
    dx = [None] * n
    for i in range(n):
        if atr[i] is None or atr[i] <= 0 or psm[i] is None or msm[i] is None:
            continue
        pdi = 100.0 * psm[i] / atr[i]
        mdi = 100.0 * msm[i] / atr[i]
        denom = pdi + mdi
        dx[i] = 100.0 * abs(pdi - mdi) / denom if denom > 0 else 0.0

    valid = [x for x in dx if x is not None]
    if len(valid) < period:
        return [None] * n

    out = [None] * n
    first_indices = [i for i, x in enumerate(dx) if x is not None]
    seed_indices = first_indices[:period]
    seed = sum(dx[i] for i in seed_indices) / period
    last = seed
    out[seed_indices[-1]] = last
    for i in range(seed_indices[-1] + 1, n):
        if dx[i] is not None:
            last = (last * (period - 1) + dx[i]) / period
            out[i] = last
    return out


def add_features(data):
    c, h, l = data["close"], data["high"], data["low"]
    return {
        "ema20": ema_series(c, 20),
        "ema50": ema_series(c, 50),
        "ema200": ema_series(c, 200),
        "ema9": ema_series(c, 9),
        "ema21": ema_series(c, 21),
        "atr": atr_series(h, l, c, ATR_PERIOD),
        "adx": adx_series(h, l, c, 14),
    }


# ------------------------- SIGNALS -------------------------
def latest_index(close_times, timestamp):
    return bisect_right(close_times, timestamp) - 1


def get_signal(i, base, f15, h1, f1, h4, f4, close_times_1h, close_times_4h):
    close_time = base["t"][i] + BASE_MINUTES * 60
    j1 = latest_index(close_times_1h, close_time)
    j4 = latest_index(close_times_4h, close_time)
    if i < 2 or j1 < 1 or j4 < 1:
        return None

    c15 = base["close"][i]
    e9, e21, atr = f15["ema9"][i], f15["ema21"][i], f15["atr"][i]
    if e9 is None or e21 is None or atr is None or atr <= 0:
        return None
    if not (ATR_MIN_PCT <= atr / c15 * 100.0 <= ATR_MAX_PCT):
        return None

    c1 = h1["close"][j1]
    e20_1, e50_1, adx = f1["ema20"][j1], f1["ema50"][j1], f1["adx"][j1]
    c4 = h4["close"][j4]
    e50_4, e200_4 = f4["ema50"][j4], f4["ema200"][j4]
    if None in (e20_1, e50_1, adx, e50_4, e200_4):
        return None
    if adx < ADX_MIN:
        return None

    prev_close = base["close"][i - 1]
    prev_e9 = f15["ema9"][i - 1]
    if prev_e9 is None:
        return None

    long_trend = c4 > e50_4 > e200_4 and c1 > e20_1 > e50_1
    short_trend = c4 < e50_4 < e200_4 and c1 < e20_1 < e50_1

    if long_trend and e9 > e21 and prev_close <= prev_e9 and c15 > e9:
        return {"side": "LONG", "atr": atr, "signal_close": c15}
    if short_trend and e9 < e21 and prev_close >= prev_e9 and c15 < e9:
        return {"side": "SHORT", "atr": atr, "signal_close": c15}
    return None


# ------------------------- EXECUTION / ACCOUNTING -------------------------
def adverse_price(price, side, action):
    if action == "BUY":
        return price * (1.0 + SLIPPAGE_RATE)
    return price * (1.0 - SLIPPAGE_RATE)


def fee(notional):
    return abs(notional) * TAKER_FEE_RATE


def trade_pnl(side, qty, entry, exit_price):
    gross = qty * (exit_price - entry) if side == "LONG" else qty * (entry - exit_price)
    return gross - fee(qty * entry) - fee(qty * exit_price)


def close_piece(position, qty, raw_price, reason):
    side = position["side"]
    action = "SELL" if side == "LONG" else "BUY"
    fill = adverse_price(raw_price, side, action)
    pnl = trade_pnl(side, qty, position["entry_fill"], fill)
    position["realized_pnl"] += pnl
    position["qty_remaining"] -= qty
    position["exit_fills"].append({"price": fill, "qty": qty, "reason": reason, "pnl": pnl})
    return pnl


def stop_hit(side, low, high, stop):
    return low <= stop if side == "LONG" else high >= stop


def target_hit(side, low, high, target):
    return high >= target if side == "LONG" else low <= target


def mark_to_market(position, close_price):
    qty = position["qty_remaining"]
    if qty <= 0:
        return 0.0
    return qty * (close_price - position["entry_fill"]) if position["side"] == "LONG" else qty * (position["entry_fill"] - close_price)


def update_remaining_risk(p):
    if p["side"] == "LONG":
        p["risk_usdt"] = max(0.0, (p["entry_fill"] - p["stop"]) * p["qty_remaining"])
    else:
        p["risk_usdt"] = max(0.0, (p["stop"] - p["entry_fill"]) * p["qty_remaining"])


# ------------------------- BACKTEST -------------------------
def prepare_symbol(symbol):
    log.info("Downloading %s (1H base, %dd)...", symbol, DAYS)
    base = fetch_history(symbol, BASE_MINUTES, DAYS)
    if len(base["t"]) < 300:
        log.warning("%s insufficient 1H candles: %d", symbol, len(base["t"]))
        return None

    # Resample 1H base to 4H (mid TF) and 1D (macro TF)
    h1 = resample_ohlcv(base, 240)
    h4 = resample_ohlcv(base, 1440)

    if len(h4["close"]) < WARMUP_4H_BARS:
        log.warning("%s insufficient 1D warmup bars: %d (need %d)", symbol, len(h4["close"]), WARMUP_4H_BARS)
        return None

    if len(h1["close"]) < 60:
        log.warning("%s insufficient 4H bars: %d", symbol, len(h1["close"]))
        return None

    # Convert OPEN -> CLOSE timestamps for higher TFs
    ct1 = [x + 240 * 60 for x in h1["t"]]
    ct4 = [x + 1440 * 60 for x in h4["t"]]

    return {
        "base": base, "f15": add_features(base),
        "h1": h1, "f1": add_features(h1),
        "h4": h4, "f4": add_features(h4),
        "ct1": ct1, "ct4": ct4,
    }



def run_backtest():
    print("\n" + "=" * 72)
    print("TECHNICALIST PRO v7.2.1 | CONSERVATIVE MULTI-TF PORTFOLIO BACKTEST")
    print("=" * 72)
    print(f"Balance=${INITIAL_BALANCE:.2f} | Risk={RISK_PER_TRADE*100:.2f}% | Leverage={LEVERAGE}x | Fee/side={TAKER_FEE_RATE*100:.3f}%")
    print(f"Symbols={len(SYMBOLS)} | Days={DAYS} | Base TF={BASE_MINUTES}m")
    print("WARNING: funding/liquidation not modeled; fee/slippage must be set realistically for Nobitex.")
    print("=" * 72)

    datasets = {}
    for symbol in SYMBOLS:
        try:
            item = prepare_symbol(symbol)
            if item:
                datasets[symbol] = item
        except Exception as exc:
            log.exception("Failed preparing %s: %s", symbol, exc)

    if not datasets:
        raise RuntimeError("No usable market data. Try smaller BT_DAYS (e.g. 60) or fewer symbols.")

    events = []
    for symbol, d in datasets.items():
        events.extend((stamp, symbol, i) for i, stamp in enumerate(d["base"]["t"]))
    events.sort()

    balance = INITIAL_BALANCE
    peak_equity = INITIAL_BALANCE
    max_dd = 0.0
    positions = {}
    trades = []
    daily_realized = defaultdict(float)
    rejected = defaultdict(int)
    equity_curve = []
    last_close = {}
    margin_used = 0.0
    prev_stamp = None

    def open_risk_total():
        return sum(p["risk_usdt"] for p in positions.values())

    def snapshot_equity(stamp):
        nonlocal peak_equity, max_dd
        unrealized = 0.0
        for sym, p in positions.items():
            px = last_close.get(sym, p["entry_fill"])
            unrealized += mark_to_market(p, px)
        equity_now = balance + unrealized
        peak_equity = max(peak_equity, equity_now)
        if peak_equity > 0:
            dd = (peak_equity - equity_now) / peak_equity
            max_dd = max(max_dd, dd)
        equity_curve.append({"timestamp": stamp, "equity": round(equity_now, 6)})

    for stamp, symbol, i in events:
        # snapshot at the start of each new 15m timestamp (after all symbols of prev stamp processed)
        if prev_stamp is not None and stamp != prev_stamp:
            snapshot_equity(prev_stamp)
        prev_stamp = stamp

        d = datasets[symbol]
        base = d["base"]
        o, hi, lo, cl = base["open"][i], base["high"][i], base["low"][i], base["close"][i]
        last_close[symbol] = cl
        day_key = datetime.fromtimestamp(stamp, tz=timezone.utc).strftime("%Y-%m-%d")

        # Manage existing position
        if symbol in positions:
            p = positions[symbol]
            p["bars_held"] += 1

            exit_raw = None
            reason = None
            if p["side"] == "LONG":
                if o <= p["stop"]:
                    exit_raw, reason = o, "STOP_GAP"
                elif lo <= p["stop"]:
                    exit_raw, reason = p["stop"], "STOP"
            else:
                if o >= p["stop"]:
                    exit_raw, reason = o, "STOP_GAP"
                elif hi >= p["stop"]:
                    exit_raw, reason = p["stop"], "STOP"

            if exit_raw is not None:
                close_piece(p, p["qty_remaining"], exit_raw, reason)
                net = p["realized_pnl"]
                balance += net
                trades.append(finalize_trade(p, stamp, reason, net))
                margin_used = max(0.0, margin_used - p["margin"])
                del positions[symbol]
                daily_realized[day_key] += net
                continue

            # TP1
            if not p["tp1_done"] and target_hit(p["side"], lo, hi, p["tp1"]):
                if TP1_CLOSE_FRACTION > 0:
                    qty_part = min(p["qty_initial"] * TP1_CLOSE_FRACTION, p["qty_remaining"])
                    if qty_part > 0:
                        close_piece(p, qty_part, p["tp1"], "TP1")
                p["tp1_done"] = True
                if p["side"] == "LONG":
                    p["stop"] = max(p["stop"], p["entry_fill"] + BE_ATR_BUFFER * p["atr_entry"])
                else:
                    p["stop"] = min(p["stop"], p["entry_fill"] - BE_ATR_BUFFER * p["atr_entry"])
                update_remaining_risk(p)

                if stop_hit(p["side"], lo, hi, p["stop"]):
                    close_piece(p, p["qty_remaining"], p["stop"], "POST_TP1_STOP_SAME_BAR")
                    net = p["realized_pnl"]
                    balance += net
                    trades.append(finalize_trade(p, stamp, "POST_TP1_STOP_SAME_BAR", net))
                    margin_used = max(0.0, margin_used - p["margin"])
                    del positions[symbol]
                    daily_realized[day_key] += net
                    continue

            # Trailing stop update after bar evaluation
            favorable = (hi - p["entry_fill"]) if p["side"] == "LONG" else (p["entry_fill"] - lo)
            if favorable >= TRAIL_ACTIVATE_R * p["risk_distance"]:
                candidate = cl - p["atr_entry"] * TRAIL_ATR_MULT if p["side"] == "LONG" else cl + p["atr_entry"] * TRAIL_ATR_MULT
                if p["side"] == "LONG":
                    p["stop"] = max(p["stop"], candidate)
                else:
                    p["stop"] = min(p["stop"], candidate)
                update_remaining_risk(p)

            # Time stop
            hours_held = p["bars_held"] * BASE_MINUTES / 60.0
            if hours_held >= MAX_HOLD_HOURS:
                close_piece(p, p["qty_remaining"], cl, "TIME_STOP")
                net = p["realized_pnl"]
                balance += net
                trades.append(finalize_trade(p, stamp, "TIME_STOP", net))
                margin_used = max(0.0, margin_used - p["margin"])
                del positions[symbol]
                daily_realized[day_key] += net
                continue

        if symbol in positions:
            continue
        if daily_realized[day_key] <= -INITIAL_BALANCE * DAILY_LOSS_LIMIT:
            rejected["daily_loss_limit"] += 1
            continue
        if len(positions) >= MAX_OPEN_POSITIONS:
            rejected["max_positions"] += 1
            continue

        signal = get_signal(i, base, d["f15"], d["h1"], d["f1"], d["h4"], d["f4"], d["ct1"], d["ct4"])
        if not signal:
            continue

        if i + 1 >= len(base["t"]):
            continue
        next_stamp = base["t"][i + 1]
        if next_stamp - base["t"][i] != BASE_MINUTES * 60:
            rejected["entry_after_gap"] += 1
            continue
        entry_raw = base["open"][i + 1]
        side = signal["side"]
        entry_action = "BUY" if side == "LONG" else "SELL"
        entry_fill = adverse_price(entry_raw, side, entry_action)
        atr_entry = signal["atr"]
        stop = entry_fill - INITIAL_STOP_ATR * atr_entry if side == "LONG" else entry_fill + INITIAL_STOP_ATR * atr_entry
        risk_distance = abs(entry_fill - stop)
        if risk_distance <= 0:
            rejected["bad_stop"] += 1
            continue

        equity = balance
        risk_budget = equity * RISK_PER_TRADE
        unit_cost = risk_distance + entry_fill * (2 * TAKER_FEE_RATE + 2 * SLIPPAGE_RATE)
        qty = risk_budget / unit_cost
        max_notional = equity * MAX_MARGIN_FRACTION * LEVERAGE
        qty = min(qty, max_notional / entry_fill)
        notional = qty * entry_fill
        margin = notional / LEVERAGE

        if notional < MIN_NOTIONAL_USDT:
            rejected["below_min_notional"] += 1
            continue
        if open_risk_total() + risk_budget > equity * MAX_TOTAL_OPEN_RISK:
            rejected["portfolio_risk_cap"] += 1
            continue
        if margin > equity * MAX_MARGIN_FRACTION:
            rejected["margin_cap"] += 1
            continue
        if margin_used + margin > equity * MAX_TOTAL_MARGIN_FRACTION:
            rejected["total_margin_cap"] += 1
            continue

        entry_fee = fee(qty * entry_fill)
        target = entry_fill + TP1_R * risk_distance if side == "LONG" else entry_fill - TP1_R * risk_distance
        positions[symbol] = {
            "symbol": symbol, "side": side, "entry_time": next_stamp,
            "entry_fill": entry_fill, "entry_raw": entry_raw,
            "qty_initial": qty, "qty_remaining": qty,
            "stop": stop, "initial_stop": stop, "tp1": target,
            "tp1_done": False, "atr_entry": atr_entry,
            "risk_distance": risk_distance, "risk_usdt": risk_budget,
            "bars_held": 0, "realized_pnl": 0.0,
            "entry_fee": entry_fee, "exit_fills": [],
            "entry_signal_close": signal["signal_close"],
            "margin": margin,
        }
        margin_used += margin

    if prev_stamp is not None:
        snapshot_equity(prev_stamp)

    # Close remaining positions
    for symbol, p in list(positions.items()):
        price = last_close.get(symbol, p["entry_fill"])
        close_piece(p, p["qty_remaining"], price, "END_OF_DATA")
        net = p["realized_pnl"]
        balance += net
        trades.append(finalize_trade(p, int(time.time()), "END_OF_DATA", net))
        margin_used = max(0.0, margin_used - p["margin"])
        del positions[symbol]

    return build_report(trades, balance, max_dd, rejected, equity_curve, datasets)


def finalize_trade(p, exit_time, reason, net):
    initial_notional = p["qty_initial"] * p["entry_fill"]
    return {
        "symbol": p["symbol"],
        "side": p["side"],
        "entry_time_utc": datetime.fromtimestamp(p["entry_time"], timezone.utc).isoformat(),
        "exit_time_utc": datetime.fromtimestamp(exit_time, timezone.utc).isoformat(),
        "entry": round(p["entry_fill"], 10),
        "initial_stop": round(p["initial_stop"], 10),
        "tp1": round(p["tp1"], 10),
        "tp1_hit": p["tp1_done"],
        "final_stop": round(p["stop"], 10),
        "qty_initial": round(p["qty_initial"], 10),
        "initial_notional_usdt": round(initial_notional, 4),
        "net_pnl_usdt": round(net, 6),
        "net_return_on_notional_pct": round(net / initial_notional * 100.0, 4) if initial_notional else 0.0,
        "bars_held": p["bars_held"],
        "exit_reason": reason,
        "exit_fills": p["exit_fills"],
    }


def build_report(trades, final_balance, max_dd, rejected, equity_curve, datasets):
    wins = [t for t in trades if t["net_pnl_usdt"] > 0]
    losses = [t for t in trades if t["net_pnl_usdt"] <= 0]
    gross_profit = sum(t["net_pnl_usdt"] for t in wins)
    gross_loss = abs(sum(t["net_pnl_usdt"] for t in losses))
    pf = gross_profit / gross_loss if gross_loss > 0 else (float("inf") if gross_profit > 0 else 0.0)
    total = len(trades)
    net = final_balance - INITIAL_BALANCE
    avg_win = gross_profit / len(wins) if wins else 0.0
    avg_loss = gross_loss / len(losses) if losses else 0.0
    expectancy = sum(t["net_pnl_usdt"] for t in trades) / total if total else 0.0
    reasons = defaultdict(int)
    by_symbol = defaultdict(lambda: {"trades": 0, "net_pnl_usdt": 0.0, "wins": 0})
    for t in trades:
        reasons[t["exit_reason"]] += 1
        s = by_symbol[t["symbol"]]
        s["trades"] += 1
        s["net_pnl_usdt"] += t["net_pnl_usdt"]
        s["wins"] += int(t["net_pnl_usdt"] > 0)

    closed_equity = INITIAL_BALANCE
    closed_peak = INITIAL_BALANCE
    closed_dd = 0.0
    for trade in trades:
        closed_equity += trade["net_pnl_usdt"]
        closed_peak = max(closed_peak, closed_equity)
        if closed_peak > 0:
            closed_dd = max(closed_dd, (closed_peak - closed_equity) / closed_peak)

    report = {
        "version": "7.2.1",
        "warning": "Research backtest only. Funding, exchange liquidation, contract specs and order-book fills are not modeled.",
        "config": {
            "symbols": SYMBOLS, "days": DAYS, "base_minutes": BASE_MINUTES,
            "initial_balance_usdt": INITIAL_BALANCE, "risk_per_trade": RISK_PER_TRADE,
            "leverage_assumption": LEVERAGE, "max_margin_fraction": MAX_MARGIN_FRACTION,
            "max_open_positions": MAX_OPEN_POSITIONS, "max_total_open_risk": MAX_TOTAL_OPEN_RISK,
            "taker_fee_rate_per_side": TAKER_FEE_RATE, "slippage_rate_per_side": SLIPPAGE_RATE,
            "funding_rate_per_8h": FUNDING_RATE_PER_8H,
        },
        "metrics": {
            "total_trades": total, "wins": len(wins), "losses": len(losses),
            "win_rate_pct": round(len(wins) / total * 100.0, 2) if total else 0.0,
            "profit_factor": round(pf, 4) if math.isfinite(pf) else "inf",
            "gross_profit_usdt": round(gross_profit, 6),
            "gross_loss_usdt": round(gross_loss, 6),
            "net_pnl_usdt": round(net, 6),
            "return_pct": round(net / INITIAL_BALANCE * 100.0, 4),
            "final_balance_usdt": round(final_balance, 6),
            "expectancy_usdt_per_trade": round(expectancy, 6),
            "average_win_usdt": round(avg_win, 6),
            "average_loss_usdt": round(avg_loss, 6),
            "max_mark_to_market_drawdown_pct": round(max_dd * 100.0, 4),
            "max_closed_trade_drawdown_pct": round(closed_dd * 100.0, 4),
            "exit_reasons": dict(reasons),
            "rejected_entries": dict(rejected),
        },
        "per_symbol": {
            s: {
                "trades": v["trades"],
                "net_pnl_usdt": round(v["net_pnl_usdt"], 6),
                "win_rate_pct": round(v["wins"] / v["trades"] * 100.0, 2) if v["trades"] else 0.0
            } for s, v in by_symbol.items()
        },
        "trades": trades,
        "equity_curve": equity_curve,
        "data_candles": {s: len(d["base"]["t"]) for s, d in datasets.items()},
        "resampled_bars": {s: {"h1": len(d["h1"]["t"]), "h4": len(d["h4"]["t"])} for s, d in datasets.items()},
    }
    return report


def save_outputs(report):
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2, allow_nan=False)

    fields = [
        "symbol", "side", "entry_time_utc", "exit_time_utc", "entry",
        "initial_stop", "tp1", "tp1_hit", "final_stop", "qty_initial",
        "initial_notional_usdt", "net_pnl_usdt", "net_return_on_notional_pct",
        "bars_held", "exit_reason"
    ]
    with open(OUT_CSV, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for trade in report["trades"]:
            writer.writerow({k: trade.get(k) for k in fields})


def main():
    report = run_backtest()
    save_outputs(report)
    print("\n" + "=" * 72)
    print("BACKTEST RESULTS")
    print("=" * 72)
    for key, value in report["metrics"].items():
        print(f"{key:34s}: {value}")
    print("\nPer-symbol:")
    for symbol, stats in report["per_symbol"].items():
        print(f"{symbol:10s} | trades={stats['trades']:4d} | "
              f"win={stats['win_rate_pct']:6.2f}% | pnl=${stats['net_pnl_usdt']:.4f}")
    print(f"\nSaved: {OUT_JSON}")
    print(f"Saved: {OUT_CSV}")
    print("\n1H base + 4H/1D higher TF. Verify fee schedule (BT_FEE=0.0035 for realistic Nobitex).")


if __name__ == "__main__":
    main()
