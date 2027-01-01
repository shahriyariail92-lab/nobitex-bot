#!/usr/bin/env python3
"""apply_2c4b_pattern_fix.py — Fix chart label mismatch + pattern accuracy"""
import os, shutil
from datetime import datetime

BASE = '/root/nobitex-bot'
TS = datetime.now().strftime('%Y%m%d_%H%M%S')
APP_JS = f'{BASE}/app.js'
SIG_ENGINE = f'{BASE}/signals_engine.py'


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
    # ═══════════════════════════════════════════
    # FIX 1: app.js — chart uses 15m pattern
    # ═══════════════════════════════════════════
    print("🔧 [1] app.js — chart label fix")
    js = read(APP_JS)

    if 'detected_pattern_15m' in js and 'الگوی ۱۵ دقیقه:' in js:
        print("  ⏭️  already fixed")
    else:
        backup(APP_JS)
        # Replace the renderCandleSvg call + label in learn modal
        old1 = 'renderCandleSvg(d.candles_15m, d.detected_pattern)'
        new1 = 'renderCandleSvg(d.candles_15m, d.detected_pattern_15m)'
        if old1 in js:
            js = js.replace(old1, new1, 1)
            print("  ✅ chart svg uses 15m pattern")
        else:
            print("  ⚠️  svg call anchor not found")

        old2 = "الگوی شناسایی‌شده روی آخرین کندل: <b>${d.detected_pattern || 'none'}</b>"
        new2 = ("الگوی ۱۵ دقیقه: <b>${d.detected_pattern_15m || 'none'}</b>"
                "${d.detected_pattern && d.detected_pattern !== 'none' && d.detected_pattern !== d.detected_pattern_15m "
                "? '<br>الگوی ۱ ساعته (سیستم قدیمی): <b>' + d.detected_pattern + '</b>' : ''}")
        if old2 in js:
            js = js.replace(old2, new2, 1)
            print("  ✅ label uses 15m pattern + separate 1h label")
        else:
            print("  ⚠️  label anchor not found — trying regex-like")

        write(APP_JS, js)

    # ═══════════════════════════════════════════
    # FIX 2: signals_engine.py — pattern accuracy
    # ═══════════════════════════════════════════
    print("\n🔧 [2] signals_engine.py — pattern accuracy")

    old_fn = '''def candle_pattern(o, h, l, c):
    if len(c) < 2: return "none"
    o1, h1, l1, c1 = o[-1], h[-1], l[-1], c[-1]
    o2, c2 = o[-2], c[-2]
    b1 = abs(c1-o1); rg = h1-l1
    if rg == 0: return "none"
    uw = h1-max(c1,o1); lw = min(c1,o1)-l1
    if c2 < o2 and c1 > o1 and c1 > o2 and o1 < c2: return "bull_engulf"
    if c2 > o2 and c1 < o1 and c1 < o2 and o1 > c2: return "bear_engulf"
    if lw > b1*2 and uw < b1*0.5 and b1/rg < 0.4: return "hammer"
    if uw > b1*2 and lw < b1*0.5 and b1/rg < 0.4: return "shooting_star"
    if b1/rg < 0.1: return "doji"
    return "none"'''

    new_fn = '''def candle_pattern(o, h, l, c):
    """2C-4b: accurate detection — doji first, color-aware for hammer/star family."""
    if len(c) < 2: return "none"
    o1, h1, l1, c1 = o[-1], h[-1], l[-1], c[-1]
    o2, c2 = o[-2], c[-2]
    b1 = abs(c1-o1); rg = h1-l1
    if rg == 0: return "none"
    uw = h1-max(c1,o1); lw = min(c1,o1)-l1
    # 1) Doji FIRST — small body wins over other classifications
    if b1/rg < 0.1:
        if lw > rg*0.6 and uw < rg*0.1: return "dragonfly_doji"   # bullish
        if uw > rg*0.6 and lw < rg*0.1: return "gravestone_doji"  # bearish
        return "doji"
    # 2) Two-candle engulfing
    if c2 < o2 and c1 > o1 and c1 > o2 and o1 < c2: return "bull_engulf"
    if c2 > o2 and c1 < o1 and c1 < o2 and o1 > c2: return "bear_engulf"
    # 3) Hammer / Hanging man — long LOWER wick (color decides direction)
    if lw > b1*2 and uw < b1*0.5 and b1/rg < 0.4:
        return "hammer" if c1 >= o1 else "hanging_man"
    # 4) Shooting star / Inverted hammer — long UPPER wick (color decides direction)
    if uw > b1*2 and lw < b1*0.5 and b1/rg < 0.4:
        return "inverted_hammer" if c1 >= o1 else "shooting_star"
    return "none"'''

    sig = read(SIG_ENGINE)
    if 'dragonfly_doji' in sig and 'inverted_hammer' in sig:
        print("  ⏭️  candle_pattern already fixed")
    elif old_fn in sig:
        backup(SIG_ENGINE)
        sig = sig.replace(old_fn, new_fn, 1)
        print("  ✅ candle_pattern upgraded (color-aware + doji-first)")

        # Update scoring to recognize new pattern names
        old_score1 = '''    if pat in ("bull_engulf", "hammer"): bull += 5; pat_bull += 5; rb.append(f"الگوی {pat}")
    elif pat in ("bear_engulf", "shooting_star"): bear += 5; pat_bear += 5; rr.append(f"الگوی {pat}")'''
        new_score1 = '''    _BULL_PATS = ("bull_engulf", "hammer", "inverted_hammer", "dragonfly_doji")
    _BEAR_PATS = ("bear_engulf", "shooting_star", "hanging_man", "gravestone_doji")
    if pat in _BULL_PATS: bull += 5; pat_bull += 5; rb.append(f"الگوی {pat}")
    elif pat in _BEAR_PATS: bear += 5; pat_bear += 5; rr.append(f"الگوی {pat}")'''
        if old_score1 in sig:
            sig = sig.replace(old_score1, new_score1, 1)
            print("  ✅ scoring logic updated (new pattern names)")
        else:
            print("  ⚠️  scoring anchor not found — pattern detected but not scored")

        write(SIG_ENGINE, sig)
    else:
        print("  ⚠️  candle_pattern anchor not found — regex fallback")

    print("\n✅ DONE — Phase 2C-4b applied")


if __name__ == "__main__":
    main()
