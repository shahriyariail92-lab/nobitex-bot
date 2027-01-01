#!/usr/bin/env python3
"""apply_2c2_reversal_log.py — Phase 2C-2: rate-limited reversal+swing logging"""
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


def main():
    c = read(APP_PY)
    if "Phase 2C-2 END" in c:
        print("⏭️  Phase 2C-2 already applied")
        return

    backup(APP_PY)

    # 1) Insert helpers before Bootstrap
    if "_btc_reversal_last" not in c:
        HELPER = '''

# ═══════════════════════════════════════
# 🆕 Phase 2C-2: BTC Reversal + Swing Logging
# ═══════════════════════════════════════
_btc_reversal_last = {"reason": None, "ts": 0}
_btc_swing_last = {"reason": None, "ts": 0}

_REV_REASON_FA = {
    "not_enough_bars": "داده کافی نیست",
    "no_ema": "EMA محاسبه نشد",
    "ema50_above_200": "EMA50 بالای EMA200 (رژیم نزولی نیست)",
    "not_downtrend": "قیمت بالای EMA200×0.98 (خارج از روند نزولی)",
    "not_near_low": "قیمت نزدیک کف ۶۰ روزه نیست",
    "no_capitulation": "کندل تسلیم (Capitulation) در ۴۵ روز اخیر نبوده",
    "too_soon": "پایه هنوز شکل نگرفته",
    "base_broken": "کف پایه شکسته شده",
    "close_broke_cap_low": "کلوز زیر کف تسلیم",
    "vol_not_declining": "حجم در حال کاهش نیست",
    "no_base": "پایه‌ای دیده نشد",
    "no_bos": "هنوز BOS (شکست سقف پایه) رخ نداده",
    "below_ema10": "قیمت زیر EMA10",
    "bos_vol_low": "حجم BOS کافی نیست",
    "no_atr": "ATR محاسبه نشد",
    "bad_risk": "ریسک نامعتبر",
    "sl_too_wide": "SL خیلی پهن (> 2.5 ATR)",
    "passed": "✅ عبور از فیلترها",
}

_SWING_REASON_FA = {
    "not_enough_bars": "داده کافی نیست",
    "no_ema": "EMA محاسبه نشد",
    "macro_trend": "فیلتر روند کلان (EMA50 / EMA200)",
    "no_atr": "ATR محاسبه نشد",
    "no_pullback": "پولبک به EMA20/50 رخ نداده",
    "no_confirmation": "کندل تاییدکننده نیست",
    "rsi_overbought": "RSI اشباع خرید (>72)",
    "bad_risk": "ریسک نامعتبر",
}


def _log_rev_state(key, msg, rate_secs=1800):
    now = time.time()
    changed = (key != _btc_reversal_last.get("reason"))
    stale = (now - _btc_reversal_last.get("ts", 0)) > rate_secs
    if changed or stale:
        add_log(msg)
        _btc_reversal_last["reason"] = key
        _btc_reversal_last["ts"] = now


def _log_swing_state(key, msg, rate_secs=1800):
    now = time.time()
    changed = (key != _btc_swing_last.get("reason"))
    stale = (now - _btc_swing_last.get("ts", 0)) > rate_secs
    if changed or stale:
        add_log(msg)
        _btc_swing_last["reason"] = key
        _btc_swing_last["ts"] = now

# ═══════════════════════════════════════
# Phase 2C-2 END
# ═══════════════════════════════════════

'''
        anchor = "# ================= Bootstrap ================="
        if anchor in c:
            c = c.replace(anchor, HELPER + "\n" + anchor, 1)
            print("  ✅ [insert logging helpers]")
        else:
            print("  ❌ Bootstrap anchor not found")
            raise SystemExit(1)
    else:
        print("  ⏭️  [helpers] already exist")

    # 2) Modify btc_reversal_step
    old_rev = '''    if time.time() - state.last_trade_time < 86400:
        return

    setup, reason = btc_reversal_engine.evaluate_reversal_signal(closed)
    if not setup:
        return'''

    new_rev = '''    if time.time() - state.last_trade_time < 86400:
        _rem = 86400 - (time.time() - state.last_trade_time)
        _log_rev_state("cooldown", f"⏸ BTC_REVERSAL: cooldown ({int(_rem/60)}m left)")
        return

    setup, reason = btc_reversal_engine.evaluate_reversal_signal(closed)
    if not setup:
        _fa = _REV_REASON_FA.get(reason, reason)
        _log_rev_state(reason, f"⏸ BTC_REVERSAL: {_fa} [{reason}]")
        return'''

    if new_rev in c:
        print("  ⏭️  [btc_reversal logging] already applied")
    elif old_rev in c:
        c = c.replace(old_rev, new_rev, 1)
        print("  ✅ [btc_reversal logging]")
    else:
        print("  ⚠️  [btc_reversal] anchor not found — regex")
        pat = re.compile(
            r'(    if time\.time\(\) - state\.last_trade_time < 86400:\n        return)\n\n(    setup, reason = btc_reversal_engine\.evaluate_reversal_signal\(closed\)\n    if not setup:\n        return)'
        )
        if pat.search(c):
            c = pat.sub(new_rev, c, count=1)
            print("  ✅ [btc_reversal logging] (regex)")
        else:
            print("  ❌ [btc_reversal logging] failed both paths")
            raise SystemExit(1)

    # 3) Modify btc_swing_step
    old_sw = '''    if time.time() - state.last_trade_time < 86400:
        return

    setup, reason = btc_swing_engine.evaluate_signal(closed)
    if not setup:
        return'''

    new_sw = '''    if time.time() - state.last_trade_time < 86400:
        _rem = 86400 - (time.time() - state.last_trade_time)
        _log_swing_state("cooldown", f"⏸ BTC_SWING: cooldown ({int(_rem/60)}m left)")
        return

    setup, reason = btc_swing_engine.evaluate_signal(closed)
    if not setup:
        _fa = _SWING_REASON_FA.get(reason, reason)
        _log_swing_state(reason, f"⏸ BTC_SWING: {_fa} [{reason}]")
        return'''

    if new_sw in c:
        print("  ⏭️  [btc_swing logging] already applied")
    elif old_sw in c:
        c = c.replace(old_sw, new_sw, 1)
        print("  ✅ [btc_swing logging]")
    else:
        print("  ⚠️  [btc_swing] anchor not found — regex")
        pat = re.compile(
            r'(    if time\.time\(\) - state\.last_trade_time < 86400:\n        return)\n\n(    setup, reason = btc_swing_engine\.evaluate_signal\(closed\)\n    if not setup:\n        return)'
        )
        if pat.search(c):
            c = pat.sub(new_sw, c, count=1)
            print("  ✅ [btc_swing logging] (regex)")
        else:
            print("  ⚠️  [btc_swing logging] skipped (anchor not found)")

    c += "\n# Phase 2C-2 END\n"
    write(APP_PY, c)
    print("\n✅ DONE — Phase 2C-2 applied")


if __name__ == "__main__":
    main()
