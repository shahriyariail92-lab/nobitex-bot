#!/usr/bin/env python3
"""apply_2d_resilience_v2.py — Phase 2D-Resilience (regex-safe)"""
import os, re, shutil
from datetime import datetime

BASE = '/root/nobitex-bot'
TS = datetime.now().strftime('%Y%m%d_%H%M%S')
APP_PY = os.path.join(BASE, 'app.py')


def backup(p):
    b = f"{p}.bak_{TS}"
    shutil.copy2(p, b)
    print(f"  💾 Backup: {os.path.basename(b)}")


def main():
    with open(APP_PY, 'r', encoding='utf-8') as f:
        c = f.read()

    if "Phase 2D-Resilience END" in c:
        print("⏭️  Phase 2D-Resilience already applied.")
        return

    backup(APP_PY)

    # 1) live_prices_ts
    if "live_prices_ts = {}" not in c:
        c, n = re.subn(
            r'live_prices\s*=\s*\{\}\s*\n\s*live_prices_lock\s*=\s*threading\.Lock\(\)',
            'live_prices = {}\nlive_prices_ts = {}  # 2D-Stale\nlive_prices_lock = threading.Lock()',
            c, count=1
        )
        if n == 0:
            print("❌ anchor for live_prices_lock not found")
            raise SystemExit(1)
        print("  ✅ [add live_prices_ts]")
    else:
        print("  ⏭️  [add live_prices_ts] already present")

    # 2) on_ws_message (regex replace whole function body up to get_live_price)
    new_ws = '''def on_ws_message(ws, message):
    try:
        data = json.loads(message)
        # 2D-WS: reply to Centrifugo ping ({}) to keep WS alive
        if isinstance(data, dict) and not data:
            try:
                ws.send('{}')
            except Exception:
                pass
            return
        if "push" in data and "pub" in data["push"]:
            pub = data["push"]["pub"]
            if "data" in pub:
                t = pub["data"]
                sym = t.get("symbol")
                p = float(t.get("lastTradePrice") or t.get("bestAskPrice") or 0)
                if sym and p > 0:
                    with live_prices_lock:
                        norm = normalize_symbol(sym)
                        live_prices[norm] = p
                        live_prices_ts[norm] = time.time()
    except Exception:
        pass


'''
    if "reply to Centrifugo ping" not in c:
        c, n = re.subn(
            r'def on_ws_message\(ws, message\):.*?(?=\ndef\s+get_live_price)',
            new_ws, c, count=1, flags=re.DOTALL
        )
        if n == 0:
            print("❌ anchor for on_ws_message not found")
            raise SystemExit(1)
        print("  ✅ [on_ws_message ping+pong+ts]")
    else:
        print("  ⏭️  [on_ws_message ping+pong+ts] already present")

    # 3) Helpers block before Bootstrap
    if "def _entry_pre_check" not in c:
        HELPERS = '''

# ═══════════════════════════════════════
# Phase 2D-Resilience helpers
# ═══════════════════════════════════════
def get_price_with_staleness(symbol, max_age_sec=60):
    sym = normalize_symbol(symbol)
    with live_prices_lock:
        if sym in live_prices:
            age = time.time() - live_prices_ts.get(sym, 0)
            return live_prices[sym], age, age > max_age_sec
    o = get_ohlc_data(sym, 5, 2)
    if o and o['close']:
        return o['close'][-1], 300, True
    return 0.0, 999999, True


def get_pause_status():
    state = get_state()
    if not state:
        return False, "", 0
    now = time.time()
    consec = state.consecutive_losses or 0
    last_trade = state.last_trade_time or 0
    if consec >= 3 and last_trade > 0:
        resume_at = last_trade + 86400
        if now < resume_at:
            return True, f"{consec}_losses", int((resume_at - now) / 60)
    if consec >= 2 and last_trade > 0:
        resume_at = last_trade + 1800
        if now < resume_at:
            return True, f"{consec}_losses", int((resume_at - now) / 60)
    return False, "", 0


_vol_mult_cache = {"time": 0, "data": {}}


def get_volatility_multiplier(symbol):
    now = time.time()
    if now - _vol_mult_cache["time"] > 3600:
        _vol_mult_cache["time"] = now
        _vol_mult_cache["data"] = {}
    if symbol in _vol_mult_cache["data"]:
        return _vol_mult_cache["data"][symbol]
    try:
        cur_atr = get_atr_pct(symbol, 60)
        if cur_atr <= 0:
            _vol_mult_cache["data"][symbol] = 1.0
            return 1.0
        o4h = get_ohlc_data(symbol, 240, 180)
        if not o4h or len(o4h['close']) < 30:
            _vol_mult_cache["data"][symbol] = 1.0
            return 1.0
        closes = o4h['close']; highs = o4h['high']; lows = o4h['low']
        atrs = []
        for i in range(14, len(closes)):
            a = calculate_atr(highs[i-14:i+1], lows[i-14:i+1], closes[i-14:i+1], 14)
            if a and closes[i] > 0:
                atrs.append(a / closes[i] * 100)
        if len(atrs) < 10:
            _vol_mult_cache["data"][symbol] = 1.0
            return 1.0
        avg_atr = sum(atrs) / len(atrs)
        if avg_atr <= 0:
            _vol_mult_cache["data"][symbol] = 1.0
            return 1.0
        ratio = cur_atr / avg_atr
        if ratio > 2.0:   mult = 0.5
        elif ratio > 1.5: mult = 0.7
        elif ratio < 0.7: mult = 1.2
        else:             mult = 1.0
        _vol_mult_cache["data"][symbol] = mult
        return mult
    except Exception as e:
        print(f"vol_mult err: {e}", flush=True)
        return 1.0


def get_drawdown_multiplier():
    try:
        trades = TradeHistory.query.order_by(TradeHistory.id.asc()).all()
        if not trades:
            return 1.0
        cum = 0.0; peak = 0.0
        for t in trades:
            cum += (t.pnl_percent or 0)
            if cum > peak:
                peak = cum
        if peak <= 0:
            return 1.0
        dd = peak - cum
        if dd < 2:   return 1.0
        if dd < 5:   return 0.8
        if dd < 10:  return 0.5
        if dd < 15:  return 0.25
        return 0.0
    except Exception as e:
        print(f"dd_mult err: {e}", flush=True)
        return 1.0


def _entry_pre_check(symbol, size):
    try:
        price, age, is_stale = get_price_with_staleness(symbol)
        if price <= 0:
            return False, "no_price", size
        if is_stale and age > 90:
            return False, f"price_stale_{int(age)}s", size
        paused, preason, prem = get_pause_status()
        if paused:
            return False, f"paused_{prem}m({preason})", size
        dd_mult = get_drawdown_multiplier()
        if dd_mult <= 0:
            return False, "drawdown_halt", size
        vol_mult = get_volatility_multiplier(symbol)
        adjusted = size * dd_mult * vol_mult
        return True, f"ok(dd={dd_mult:.2f},vol={vol_mult:.2f})", adjusted
    except Exception as e:
        print(f"pre_check err: {e}", flush=True)
        return True, f"err:{e}", size

# ═══════════════════════════════════════
# Phase 2D-Resilience END
# ═══════════════════════════════════════

'''
        c, n = re.subn(
            r'#\s*={3,}\s*Bootstrap\s*={3,}',
            lambda m: HELPERS + m.group(0),
            c, count=1
        )
        if n == 0:
            print("❌ anchor for Bootstrap not found")
            raise SystemExit(1)
        print("  ✅ [insert helpers before Bootstrap]")
    else:
        print("  ⏭️  [helpers] already present")

    # 4) bot_logic_loop pre-check
    if "allowed_2d, reason_2d, size = _entry_pre_check(current_symbol" not in c:
        pat_bll = re.compile(
            r'([ \t]*)size = math\.floor\(size \* 1e6\) / 1e6\s*\n\1if size \* cur_price >= MIN_TRADE_USDT:\s*\n\1    res_order = execute_nobitex_order\("buy", size, cur_price, symbol_override=current_symbol\)'
        )
        def repl_bll(m):
            ind = m.group(1)
            return (
                f"{ind}size = math.floor(size * 1e6) / 1e6\n"
                f"{ind}allowed_2d, reason_2d, size = _entry_pre_check(current_symbol, size)\n"
                f"{ind}if not allowed_2d:\n"
                f"{ind}    if time.time() - last_log_time > 60:\n"
                f"{ind}        add_log(f\"🚫 {{current_symbol}}: {{reason_2d}}\")\n"
                f"{ind}        last_log_time = time.time()\n"
                f"{ind}    time.sleep(10)\n"
                f"{ind}    continue\n"
                f"{ind}if size * cur_price >= MIN_TRADE_USDT:\n"
                f"{ind}    res_order = execute_nobitex_order(\"buy\", size, cur_price, symbol_override=current_symbol)"
            )
        c, n = pat_bll.subn(repl_bll, c, count=1)
        if n == 0:
            print("❌ anchor for bot_logic_loop pre-check not found")
            raise SystemExit(1)
        print("  ✅ [bot_logic_loop pre-check]")
    else:
        print("  ⏭️  [bot_logic_loop pre-check] already present")

    # 5) btc_swing_step + btc_reversal_step pre-check
    if "allowed_2d, reason_2d, qty" not in c:
        pat_btc = re.compile(
            r'([ \t]*)qty = math\.floor\(qty \* 1e6\) / 1e6\s*\n\1if qty \* entry < MIN_TRADE_USDT:\s*\n\1    return\s*\n\s*\n\1res_order = execute_nobitex_order\("buy", qty, entry, symbol_override=symbol\)'
        )
        counter = {"i": 0}
        def repl_btc(m):
            ind = m.group(1)
            counter["i"] += 1
            tag = "BTC_SWING" if counter["i"] == 1 else "BTC_REVERSAL"
            return (
                f"{ind}qty = math.floor(qty * 1e6) / 1e6\n"
                f"{ind}allowed_2d, reason_2d, qty = _entry_pre_check(\"BTCUSDT\", qty)\n"
                f"{ind}if not allowed_2d:\n"
                f"{ind}    add_log(f\"🚫 {tag}: {{reason_2d}}\")\n"
                f"{ind}    return\n"
                f"{ind}if qty * entry < MIN_TRADE_USDT:\n"
                f"{ind}    return\n\n"
                f"{ind}res_order = execute_nobitex_order(\"buy\", qty, entry, symbol_override=symbol)"
            )
        c, n = pat_btc.subn(repl_btc, c, count=2)
        if n < 2:
            print(f"❌ BTC pre-check anchors matched {n}, expected 2")
            raise SystemExit(1)
        print(f"  ✅ [btc_swing + btc_reversal pre-check x{n}]")
    else:
        print("  ⏭️  [BTC pre-check] already present")

    # 6) movers pre-check
    if "allowed_2d, reason_2d, size = _entry_pre_check(sym" not in c:
        pat_mov = re.compile(
            r'([ \t]*)size = math\.floor\(size \* 1e6\) / 1e6\s*\n\1if size \* cur_price < MIN_TRADE_USDT:\s*\n\1    continue'
        )
        def repl_mov(m):
            ind = m.group(1)
            return (
                f"{ind}size = math.floor(size * 1e6) / 1e6\n"
                f"{ind}allowed_2d, reason_2d, size = _entry_pre_check(sym, size)\n"
                f"{ind}if not allowed_2d:\n"
                f"{ind}    add_log(f\"🚫 movers {{sym}}: {{reason_2d}}\")\n"
                f"{ind}    continue\n"
                f"{ind}if size * cur_price < MIN_TRADE_USDT:\n"
                f"{ind}    continue"
            )
        c, n = pat_mov.subn(repl_mov, c, count=1)
        if n == 0:
            print("❌ anchor for movers pre-check not found")
            raise SystemExit(1)
        print("  ✅ [movers pre-check]")
    else:
        print("  ⏭️  [movers pre-check] already present")

    with open(APP_PY, 'w', encoding='utf-8') as f:
        f.write(c)
    print("\n✅ DONE — 2D-Resilience v2 applied safely")


if __name__ == "__main__":
    main()
