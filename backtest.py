"""
Backtest Technicalist Pro v7.0
================================
- فقط خواندنی (read-only): به ربات زنده، دیتابیس یا پوزیشن‌ها دست نمی‌زند.
- داده تاریخی نوبیتکس را می‌گیرد و منطق استراتژی EMA + فیلترهای v7.0 را شبیه‌سازی می‌کند.
- خروجی: JSON در backtest_report.json + خلاصه در ترمینال.

⚠️ محدودیت‌ها:
  - شبیه‌سازی تقریبی است؛ اسلیپیج، عمق دفتر سفارش و نوسانات لحظه‌ای لحاظ نشده.
  - MTF (روزانه/۴ساعته) با تقریب روی همان ۱ ساعته شبیه‌سازی شده.
  - رژیم BTC از داده واقعی ۴ ساعته BTCUSDT استفاده می‌کند.
"""

import os
import sys
import time
import json
import math
import requests
from datetime import datetime, timezone

# ================= تنظیمات (باید با app.py v7.0 همخوان باشد) =================
FEE_PERCENT = 0.5
RISK_PER_TRADE_PERCENT = 0.01
MAX_NOTIONAL_PERCENT = 0.20
MIN_RR_NET = 1.5
MIN_ATR_PCT = 0.5
MAX_ATR_PCT = 8.0
MIN_LIQUIDITY_USDT = 500000
TIME_STOP_HOURS = 8
INITIAL_BALANCE = 51.48

SYMBOLS_TO_TEST = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT"]
DAYS_TO_FETCH = 60
RESOLUTION = 60  # 1H

# ================= داده تاریخی =================
def fetch_history(symbol, resolution=60, days=60):
    """دریافت OHLC نوبیتکس با صفحه‌بندی. خروجی: dict با کلیدهای t, open, high, low, close, volume به صورت صعودی."""
    end = int(time.time())
    start_all = end - days * 1440 * 60
    all_data = {"t": [], "open": [], "high": [], "low": [], "close": [], "volume": []}

    cursor_end = end
    loops = 0
    while cursor_end > start_all and loops < 50:
        cursor_start = max(start_all, cursor_end - 500 * resolution * 60)
        url = (f"https://apiv2.nobitex.ir/market/udf/history?"
               f"symbol={symbol}&resolution={resolution}&from={cursor_start}&to={cursor_end}")
        try:
            r = requests.get(url, timeout=15)
            if r.status_code != 200:
                print(f"  HTTP {r.status_code}"); break
            d = r.json()
            if d.get("s") != "ok":
                print(f"  API s={d.get('s')}"); break
            t = d.get("t", [])
            if not t:
                break
            all_data["t"] = t + all_data["t"]
            all_data["open"] = d["o"] + all_data["open"]
            all_data["high"] = d["h"] + all_data["high"]
            all_data["low"] = d["l"] + all_data["low"]
            all_data["close"] = d["c"] + all_data["close"]
            all_data["volume"] = d["v"] + all_data["volume"]
            cursor_end = t[0] - 1
            loops += 1
            time.sleep(0.3)
        except Exception as e:
            print(f"  fetch err: {e}"); break

    # حذف تکراری‌ها
    seen = set(); keep = []
    for i, ts in enumerate(all_data["t"]):
        if ts not in seen:
            seen.add(ts); keep.append(i)
    for k in list(all_data.keys()):
        all_data[k] = [all_data[k][i] for i in keep]

    # مرتب‌سازی صعودی
    order = sorted(range(len(all_data["t"])), key=lambda i: all_data["t"][i])
    for k in list(all_data.keys()):
        all_data[k] = [all_data[k][i] for i in order]
    return all_data

# ================= اندیکاتورها =================
def calculate_ema(prices, period):
    if len(prices) < period: return None
    m = 2 / (period + 1)
    ema = sum(prices[:period]) / period
    for p in prices[period:]:
        ema = (p - ema) * m + ema
    return ema

def calculate_atr(highs, lows, closes, period=14):
    if len(closes) < period + 1: return None
    tr = [max(highs[i]-lows[i], abs(highs[i]-closes[i-1]), abs(lows[i]-closes[i-1]))
          for i in range(1, len(closes))]
    return sum(tr[-period:]) / period

def calculate_adx(highs, lows, closes, period=14):
    if len(closes) < period * 2: return 0
    tr, pdm, mdm = [], [], []
    for i in range(1, len(closes)):
        tr.append(max(highs[i]-lows[i], abs(highs[i]-closes[i-1]), abs(lows[i]-closes[i-1])))
        up = highs[i] - highs[i-1]
        down = lows[i-1] - lows[i]
        pdm.append(up if (up > down and up > 0) else 0)
        mdm.append(down if (down > up and down > 0) else 0)
    atr = sum(tr[-period:]) / period
    if atr == 0: return 0
    pdi = (sum(pdm[-period:]) / period) / atr * 100
    mdi = (sum(mdm[-period:]) / period) / atr * 100
    return abs(pdi - mdi) / (pdi + mdi) * 100 if (pdi + mdi) > 0 else 0

def calculate_rsi(closes, period=14):
    if len(closes) < period + 1: return 50.0
    gains = [closes[i]-closes[i-1] if closes[i] > closes[i-1] else 0 for i in range(1, len(closes))]
    losses = [abs(closes[i]-closes[i-1]) if closes[i] < closes[i-1] else 0 for i in range(1, len(closes))]
    ag = sum(gains[-period:]) / period
    al = sum(losses[-period:]) / period
    if al == 0: return 100.0
    return 100 - (100 / (1 + ag / al))

def calculate_supertrend(high, low, close, period=10, mult=3):
    if len(close) < period + 1: return None
    tr = [max(high[i]-low[i], abs(high[i]-close[i-1]), abs(low[i]-close[i-1]))
          for i in range(1, len(close))]
    if len(tr) < period: return None
    atr = sum(tr[-period:]) / period
    hl2 = (high[-1] + low[-1]) / 2
    return 1 if close[-1] > (hl2 - mult * atr) else -1

# ================= ساختار، S/R، الگو، حجم =================
def find_pivots(highs, lows, lookback=3):
    pivots = []
    n = len(highs)
    for i in range(lookback, n - lookback):
        if all(highs[i] >= highs[j] for j in range(i-lookback, i+lookback+1) if j != i):
            pivots.append((i, highs[i], "high"))
        if all(lows[i] <= lows[j] for j in range(i-lookback, i+lookback+1) if j != i):
            pivots.append((i, lows[i], "low"))
    return pivots

def detect_structure(highs, lows, lookback=3):
    pivots = find_pivots(highs, lows, lookback)
    hp = [p for p in pivots if p[2] == "high"][-2:]
    lp = [p for p in pivots if p[2] == "low"][-2:]
    if len(hp) < 2 or len(lp) < 2: return "unknown"
    hh = hp[-1][1] > hp[-2][1]
    hl = lp[-1][1] > lp[-2][1]
    lh = hp[-1][1] < hp[-2][1]
    ll = lp[-1][1] < lp[-2][1]
    if hh and hl: return "uptrend"
    if lh and ll: return "downtrend"
    return "range"

def find_sr(highs, lows, current_price, lookback=3):
    pivots = find_pivots(highs, lows, lookback)
    above = sorted([p[1] for p in pivots if p[2] == "high" and p[1] > current_price])
    below = sorted([p[1] for p in pivots if p[2] == "low" and p[1] < current_price], reverse=True)
    return (above[0] if above else None, below[0] if below else None)

def detect_candle_pattern(opens, highs, lows, closes):
    if len(closes) < 2: return "none"
    o1, h1, l1, c1 = opens[-1], highs[-1], lows[-1], closes[-1]
    o2, c2 = opens[-2], closes[-2]
    body1 = abs(c1 - o1)
    rng1 = h1 - l1
    if rng1 == 0: return "none"
    uw = h1 - max(c1, o1)
    lw = min(c1, o1) - l1
    if c2 < o2 and c1 > o1 and c1 > o2 and o1 < c2: return "bullish_engulfing"
    if c2 > o2 and c1 < o1 and c1 < o2 and o1 > c2: return "bearish_engulfing"
    if lw > body1 * 2 and uw < body1 * 0.5 and body1 / rng1 < 0.4: return "hammer"
    if uw > body1 * 2 and lw < body1 * 0.5 and body1 / rng1 < 0.4: return "shooting_star"
    if body1 / rng1 < 0.1: return "doji"
    return "none"

def volume_ratio(vols, period=20):
    if len(vols) < period: return 1.0
    avg = sum(vols[-period:]) / period
    return vols[-1] / avg if avg > 0 else 1.0

def calculate_rr_net(entry, sl, tp1):
    risk = abs(entry - sl) / entry * 100
    reward = abs(tp1 - entry) / entry * 100
    net_reward = reward - FEE_PERCENT * 2
    return net_reward / risk if risk > 0 else 0

# ================= رژیم BTC با داده تاریخی =================
def compute_btc_regime_lookup(btc_4h):
    """برای هر timestamp، رژیم BTC را برمی‌گرداند (lookup dictionary)."""
    lookup = {}
    closes = btc_4h["close"]
    highs = btc_4h["high"]
    lows = btc_4h["low"]
    ts = btc_4h["t"]
    for i in range(55, len(closes)):
        c_slice = closes[:i+1]
        h_slice = highs[:i+1]
        l_slice = lows[:i+1]
        price = c_slice[-1]
        ema50 = calculate_ema(c_slice, 50)
        adx = calculate_adx(h_slice, l_slice, c_slice, 14)
        regime = "range"
        if ema50 is not None:
            if price > ema50 and adx > 20: regime = "trend_up"
            elif price < ema50 and adx > 20: regime = "trend_down"
        lookup[ts[i]] = regime
    return lookup

def get_regime_at(regime_lookup, timestamp):
    """آخرین رژیم شناخته‌شده قبل از timestamp."""
    # چون lookup بر اساس ts صعودی ساخته شده، بزرگترین کلید ≤ timestamp
    keys = [k for k in regime_lookup.keys() if k <= timestamp]
    if not keys: return "unknown"
    return regime_lookup[max(keys)]

# ================= شبیه‌سازی EMA + فیلترها =================
def simulate_ema(data, symbol, regime_lookup, initial_balance=INITIAL_BALANCE):
    closes = data["close"]; highs = data["high"]; lows = data["low"]
    opens = data["open"]; vols = data["volume"]; ts = data["t"]
    n = len(closes)
    if n < 100:
        return {"error": "not enough data", "symbol": symbol}

    balance = initial_balance
    trades = []
    in_position = False
    entry = sl = tp1 = size = 0.0
    partial_hit = False
    entry_idx = 0
    initial_sl_dist_pct = 0.0

    # شروع از جایی که اندیکاتورها آماده‌اند
    for i in range(60, n):
        c_i = closes[:i+1]
        h_i = highs[:i+1]
        l_i = lows[:i+1]
        o_i = opens[:i+1]
        v_i = vols[:i+1]
        cur = c_i[-1]
        ts_i = ts[i]

        if not in_position:
            # فیلتر رژیم BTC
            regime = get_regime_at(regime_lookup, ts_i)
            if regime in ("trend_down", "crash", "range"):
                continue

            adx = calculate_adx(h_i, l_i, c_i, 14)
            if adx < 20:
                continue

            e9 = calculate_ema(c_i, 9)
            e21 = calculate_ema(c_i, 21)
            st = calculate_supertrend(h_i, l_i, c_i)
            if not (e9 and e21 and st):
                continue

            signal = None
            if e9 > e21 and st == 1:
                signal = "long"
            if signal != "long":
                continue

            atr = calculate_atr(h_i, l_i, c_i, 14)
            if not atr: continue
            atr_pct = atr / cur * 100
            if atr_pct < MIN_ATR_PCT or atr_pct > MAX_ATR_PCT:
                continue

            # ساختار
            struct = detect_structure(h_i, l_i)
            if struct == "downtrend":
                continue

            # حجم تأییدی
            vr = volume_ratio(v_i[:-1], 20)
            if vr < 1.2:
                continue

            # الگوی کندلی: نباید bearish باشد
            pat = detect_candle_pattern(o_i[:-1], h_i[:-1], l_i[:-1], c_i[:-1])
            if pat in ("bearish_engulfing", "shooting_star"):
                continue

            # SL/TP
            recent_low = min(l_i[-10:])
            sl_calc = min(recent_low - atr * 0.5, cur - atr * 2.0)
            if sl_calc >= cur:
                sl_calc = cur - atr * 2.0

            res_level, _ = find_sr(h_i, l_i, cur)
            tp_calc = cur + (cur - sl_calc) * 1.5
            if res_level and res_level < tp_calc:
                tp_calc = res_level * 0.99

            # فضای سود
            if res_level:
                room = (res_level - cur) / cur * 100
                if room < 1.5:
                    continue

            # R:R
            rr = calculate_rr_net(cur, sl_calc, tp_calc)
            if rr < MIN_RR_NET:
                continue

            # محاسبه حجم
            risk_amount = balance * RISK_PER_TRADE_PERCENT
            sl_dist = cur - sl_calc
            if sl_dist <= 0: continue
            size_calc = risk_amount / sl_dist
            max_notional = balance * MAX_NOTIONAL_PERCENT
            if size_calc * cur > max_notional:
                size_calc = max_notional / cur
            if size_calc * cur < 6.0:
                continue

            # ورود
            in_position = True
            entry = cur
            sl = sl_calc
            tp1 = tp_calc
            size = size_calc
            partial_hit = False
            entry_idx = i
            initial_sl_dist_pct = (cur - sl_calc) / cur * 100
            continue

        # مدیریت پوزیشن
        # TP1
        if cur >= tp1 and not partial_hit:
            half = size / 2
            cost = half * cur * FEE_PERCENT / 100
            pnl_usdt_half = half * (cur - entry) - cost
            balance += pnl_usdt_half
            size -= half
            sl = entry  # breakeven
            partial_hit = True
            # ثبت موقت (به‌عنوان یک رویداد)
            trades.append({
                "event": "partial_tp1",
                "entry_idx": entry_idx, "exit_idx": i,
                "entry_price": round(entry, 6), "exit_price": round(cur, 6),
                "pnl_pct": round((cur - entry) / entry * 100 - FEE_PERCENT, 2),
                "reason": "TP1"
            })
            continue

        # Trailing
        atr_now = calculate_atr(h_i, l_i, c_i, 14) or (cur * 0.01)
        if cur > entry + atr_now * 1.5:
            new_sl = cur - atr_now * 2.0
            if new_sl > sl:
                sl = new_sl

        # SL hit
        if cur <= sl:
            cost = size * cur * FEE_PERCENT / 100
            pnl_usdt = size * (cur - entry) - cost
            balance += pnl_usdt
            raw_pct = (cur - entry) / entry * 100
            pnl_net = raw_pct - FEE_PERCENT
            trades.append({
                "event": "close",
                "entry_idx": entry_idx, "exit_idx": i,
                "entry_price": round(entry, 6), "exit_price": round(cur, 6),
                "pnl_pct": round(pnl_net, 2),
                "reason": "TP1+BE" if partial_hit else "SL",
                "size_usdt": round(size * entry, 2)
            })
            in_position = False
            partial_hit = False
            continue

        # Time Stop
        hours = (i - entry_idx) * RESOLUTION / 60.0
        if hours >= TIME_STOP_HOURS:
            raw_pct = (cur - entry) / entry * 100
            if raw_pct < initial_sl_dist_pct * 0.5:
                cost = size * cur * FEE_PERCENT / 100
                pnl_usdt = size * (cur - entry) - cost
                balance += pnl_usdt
                trades.append({
                    "event": "close",
                    "entry_idx": entry_idx, "exit_idx": i,
                    "entry_price": round(entry, 6), "exit_price": round(cur, 6),
                    "pnl_pct": round(raw_pct - FEE_PERCENT, 2),
                    "reason": "TIME_STOP",
                    "size_usdt": round(size * entry, 2)
                })
                in_position = False
                partial_hit = False

    return {
        "symbol": symbol,
        "initial_balance": initial_balance,
        "final_balance": round(balance, 2),
        "return_pct": round((balance - initial_balance) / initial_balance * 100, 2),
        "events": trades
    }

# ================= معیارها =================
def compute_metrics(all_events, initial_balance):
    closes = [e for e in all_events if e.get("event") == "close"]
    partials = [e for e in all_events if e.get("event") == "partial_tp1"]
    if not closes:
        return {"error": "no closed trades"}

    wins = [t for t in closes if t["pnl_pct"] > 0]
    losses = [t for t in closes if t["pnl_pct"] <= 0]
    total = len(closes)
    win_rate = len(wins) / total * 100

    gp = sum(t["pnl_pct"] for t in wins)
    gl = abs(sum(t["pnl_pct"] for t in losses))
    pf = gp / gl if gl > 0 else float('inf')
    avg_win = gp / len(wins) if wins else 0
    avg_loss = gl / len(losses) if losses else 0
    expectancy = (win_rate / 100) * avg_win - (1 - win_rate / 100) * avg_loss

    # Max Drawdown (تقریبی)
    peak = initial_balance
    equity = initial_balance
    max_dd = 0
    for t in closes:
        risk_cap = equity * MAX_NOTIONAL_PERCENT
        equity += risk_cap * t["pnl_pct"] / 100
        if equity > peak: peak = equity
        dd = (peak - equity) / peak * 100
        if dd > max_dd: max_dd = dd

    reasons = {}
    for t in closes:
        r = t["reason"]
        reasons[r] = reasons.get(r, 0) + 1

    return {
        "total_closed": total,
        "partials_tp1": len(partials),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": round(win_rate, 2),
        "profit_factor": round(pf, 2) if pf != float('inf') else "inf",
        "avg_win_pct": round(avg_win, 2),
        "avg_loss_pct": round(avg_loss, 2),
        "expectancy_pct": round(expectancy, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "final_equity_est": round(equity, 2),
        "return_est_pct": round((equity - initial_balance) / initial_balance * 100, 2),
        "exit_reasons": reasons
    }

# ================= اجرای اصلی =================
def main():
    print("=" * 65)
    print(f"🔬 Backtest Technicalist Pro v7.0")
    print(f"📅 {DAYS_TO_FETCH} روز | ⏱ Resolution={RESOLUTION}m | 💰 سرمایه: ${INITIAL_BALANCE}")
    print(f"📊 نمادها: {', '.join(SYMBOLS_TO_TEST)}")
    print("=" * 65)

    print("\n📥 دریافت داده BTC 4H برای رژیم بازار ...")
    btc_4h = fetch_history("BTCUSDT", 240, DAYS_TO_FETCH + 30)
    print(f"   ✅ {len(btc_4h['close'])} کندل BTC 4H")
    regime_lookup = compute_btc_regime_lookup(btc_4h)
    print(f"   ✅ {len(regime_lookup)} رژیم محاسبه شد")

    all_events = []
    per_symbol = {}

    for sym in SYMBOLS_TO_TEST:
        print(f"\n📈 {sym} ...")
        data = fetch_history(sym, RESOLUTION, DAYS_TO_FETCH)
        n = len(data["close"])
        print(f"   📥 {n} کندل دریافت شد")
        if n < 100:
            print("   ⚠️ داده کافی نیست")
            continue

        result = simulate_ema(data, sym, regime_lookup)
        if "error" in result:
            print(f"   ❌ {result['error']}")
            continue

        print(f"   ✅ بازده: {result['return_pct']}% | موجودی: ${result['final_balance']} | رویدادها: {len(result['events'])}")
        per_symbol[sym] = result
        all_events.extend(result["events"])

    print("\n" + "=" * 65)
    print("📊 خلاصه کلی:")
    print("=" * 65)

    metrics = compute_metrics(all_events, INITIAL_BALANCE)
    if "error" in metrics:
        print(f"   ⚠️ {metrics['error']}")
    else:
        for k, v in metrics.items():
            print(f"   {k}: {v}")

    # ذخیره گزارش
    report = {
        "config": {
            "days": DAYS_TO_FETCH,
            "resolution": RESOLUTION,
            "risk_pct": RISK_PER_TRADE_PERCENT,
            "min_rr": MIN_RR_NET,
            "initial_balance": INITIAL_BALANCE,
            "symbols": SYMBOLS_TO_TEST
        },
        "overall_metrics": metrics,
        "per_symbol": {
            sym: {
                "return_pct": r["return_pct"],
                "final_balance": r["final_balance"],
                "num_events": len(r["events"])
            } for sym, r in per_symbol.items()
        },
        "all_events": all_events
    }
    with open("backtest_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, default=str)
    print("\n📁 گزارش کامل در backtest_report.json ذخیره شد")
    print("=" * 65)


if __name__ == "__main__":
    main()
