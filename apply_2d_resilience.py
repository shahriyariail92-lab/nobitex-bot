#!/usr/bin/env python3
"""apply_2d_resilience.py — Phase 2D-Resilience (5 safety features)"""
import os, re, shutil
from datetime import datetime

BASE = '/root/nobitex-bot'
TS = datetime.now().strftime('%Y%m%d_%H%M%S')
APP_PY = os.path.join(BASE, 'app.py')


def backup(p):
    if os.path.exists(p):
        b = f"{p}.bak_{TS}"
        shutil.copy2(p, b)
        print(f"  💾 {os.path.basename(b)}")


def read(p):
    with open(p, 'r', encoding='utf-8') as f:
        return f.read()


def write(p, c):
    with open(p, 'w', encoding='utf-8') as f:
        f.write(c)


def edit(content, old, new, name):
    if new in content:
        print(f"  ⏭️  [{name}] already applied")
        return content
    if old not in content:
        print(f"  ❌ [{name}] anchor not found")
        print(f"     first 150 chars: {old[:150]!r}")
        raise SystemExit(1)
    print(f"  ✅ [{name}]")
    return content.replace(old, new, 1)


def main():
    c = read(APP_PY)
    if "Phase 2D-Resilience END" in c:
        print("⏭️  already applied — nothing to do")
        return

    backup(APP_PY)

    # 1. Add live_prices_ts dict
    c = edit(c,
        'live_prices = {}\nlive_prices_lock = threading.Lock()',
        'live_prices = {}\nlive_prices_ts = {}  # 🆕 2D-Stale\nlive_prices_lock = threading.Lock()',
        'add live_prices_ts')

    # 2. Update on_ws_message — ping/pong + timestamps
    old_ws = '''def on_ws_message(ws, message):
    try:
        data = json.loads(message)
        if "push" in data and "pub" in data["push"]:
            pub = data["push"]["pub"]
            if "data" in pub:
                t = pub["data"]
                sym = t.get("symbol")
                p = float(t.get("lastTradePrice") or t.get("bestAskPrice") or 0)
                if sym and p > 0:
                    with live_prices_lock:
                        live_prices[normalize_symbol(sym)] = p
    except Exception:
        pass'''
    new_ws = '''def on_ws_message(ws, message):
    try:
        data = json.loads(message)
        # 🆕 2D-WS: reply to Centrifugo ping ({}) to keep WS alive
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
                        live_prices_ts[norm] = time.time()  # 🆕 2D-Stale
    except Exception:
        pass'''
    c = edit(c, old_ws, new_ws, 'on_ws_message ping+pong+ts')

    # 3. Insert 2D-Resilience helpers before Bootstrap
    HELPERS = '''\n\n# ═══════════════════════════════════════
# 🆕 Phase 2D-Resilience helpers
# ═══════════════════════════════════════

def get_price_with_staleness(symbol, max_age_sec=60):
    """Returns (price, age_sec, is_stale). Priority: WS > OHLC."""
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
    """Returns (is_paused, reason, rem_minutes) — dynamic from state."""
    state = get_state()
    if not state: return False, "", 0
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
    """0.5-1.2 based on current ATR% vs 30-day average."""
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
    """0.0-1.0 based on drawdown from peak of closed trades."""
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
    """Combined pre-entry check. Returns (allowed, reason, adjusted_size)."""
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
    c = edit(c,
        '# ================= Bootstrap =================',
        HELPERS + '# ================= Bootstrap =================',
        'insert 2D-Resilience helpers')

    # 4. bot_logic_loop pre-check
    old_bll = '''                            size = math.floor(size * 1e6) / 1e6
                            if size * cur_price >= MIN_TRADE_USDT:
                                res_order = execute_nobitex_order("buy", size, cur_price, symbol_override=current_symbol)'''
    new_bll = '''                            size = math.floor(size * 1e6) / 1e6
                            allowed_2d, reason_2d, size = _entry_pre_check(current_symbol, size)
                            if not allowed_2d:
                                if time.time() - last_log_time > 60:
                                    add_log(f"🚫 {current_symbol}: {reason_2d}")
                                    last_log_time = time.time()
                                time.sleep(10)
                                continue
                            if size * cur_price >= MIN_TRADE_USDT:
                                res_order = execute_nobitex_order("buy", size, cur_price, symbol_override=current_symbol)'''
    c = edit(c, old_bll, new_bll, 'bot_logic_loop pre-check')

    # 5. btc_swing_step pre-check
    old_bsw = '''    max_notional = balance * 0.80
    if qty * entry > max_notional:
        qty = max_notional / entry
    qty = math.floor(qty * 1e6) / 1e6
    if qty * entry < MIN_TRADE_USDT:
        return

    res_order = execute_nobitex_order("buy", qty, entry, symbol_override=symbol)'''
    new_bsw = '''    max_notional = balance * 0.80
    if qty * entry > max_notional:
        qty = max_notional / entry
    qty = math.floor(qty * 1e6) / 1e6
    allowed_2d, reason_2d, qty = _entry_pre_check("BTCUSDT", qty)
    if not allowed_2d:
        add_log(f"🚫 BTC_SWING: {reason_2d}")
        return
    if qty * entry < MIN_TRADE_USDT:
        return

    res_order = execute_nobitex_order("buy", qty, entry, symbol_override=symbol)'''
    c = edit(c, old_bsw, new_bsw, 'btc_swing pre-check')

    # 6. btc_reversal_step pre-check
    old_brev = '''    max_notional = balance * 0.60
    if qty * entry > max_notional:
        qty = max_notional / entry
    qty = math.floor(qty * 1e6) / 1e6
    if qty * entry < MIN_TRADE_USDT:
        return

    res_order = execute_nobitex_order("buy", qty, entry, symbol_override=symbol)'''
    new_brev = '''    max_notional = balance * 0.60
    if qty * entry > max_notional:
        qty = max_notional / entry
    qty = math.floor(qty * 1e6) / 1e6
    allowed_2d, reason_2d, qty = _entry_pre_check("BTCUSDT", qty)
    if not allowed_2d:
        add_log(f"🚫 BTC_REVERSAL: {reason_2d}")
        return
    if qty * entry < MIN_TRADE_USDT:
        return

    res_order = execute_nobitex_order("buy", qty, entry, symbol_override=symbol)'''
    c = edit(c, old_brev, new_brev, 'btc_reversal pre-check')

    # 7. movers pre-check
    old_mov = '''        size = math.floor(size * 1e6) / 1e6
        if size * cur_price < MIN_TRADE_USDT:
            continue
        log_signal_record(symbol=sym, signal="BUY",
                          setup_type="MOVERS", score=65.0,
                          price=cur_price, source='bot')
        res_order = execute_nobitex_order("buy", size, cur_price, symbol_override=sym)'''
    new_mov = '''        size = math.floor(size * 1e6) / 1e6
        allowed_2d, reason_2d, size = _entry_pre_check(sym, size)
        if not allowed_2d:
            add_log(f"🚫 movers {sym}: {reason_2d}")
            continue
        if size * cur_price < MIN_TRADE_USDT:
            continue
        log_signal_record(symbol=sym, signal="BUY",
                          setup_type="MOVERS", score=65.0,
                          price=cur_price, source='bot')
        res_order = execute_nobitex_order("buy", size, cur_price, symbol_override=sym)'''
    c = edit(c, old_mov, new_mov, 'movers pre-check')

    write(APP_PY, c)
    print("\n✅ DONE — 2D-Resilience applied")


if __name__ == "__main__":
    main()
