#!/usr/bin/env python3
"""apply_2c4c_fix.py — Filter zero-range candles + defensive string"""
import os, shutil
from datetime import datetime

BASE = '/root/nobitex-bot'
TS = datetime.now().strftime('%Y%m%d_%H%M%S')
APP_PY = f'{BASE}/app.py'


def backup(p):
    if os.path.exists(p):
        b = f"{p}.bak_{TS}"
        shutil.copy2(p, b)
        print(f"  💾 {os.path.basename(b)}")


def main():
    with open(APP_PY, 'r', encoding='utf-8') as f:
        py = f.read()

    if '_clean_candles' in py:
        print("⏭️  already applied")
        return

    backup(APP_PY)

    # Filter zero-range candles BEFORE pattern detection
    old_block = '''        # 2C-4: full pattern library on 15m
        _2024_patterns_all = {}
        _2024_primary = "none"
        try:
            from candle_patterns import detect_all as _detect_2024
            _co = [x["o"] for x in _candles]
            _ch = [x["h"] for x in _candles]
            _cl = [x["l"] for x in _candles]
            _cc = [x["c"] for x in _candles]
            _2024_patterns_all = _detect_2024(_co, _ch, _cl, _cc)
            if _2024_patterns_all:
                _2024_primary = max(_2024_patterns_all.items(), key=lambda x: x[1]["confidence"])[0]
        except Exception as _e:
            print(f"2c4 patterns err: {_e}", flush=True)'''

    new_block = '''        # 2C-4c: filter zero-range (placeholder) candles before detection
        _clean_candles = [x for x in _candles if (x.get("h", 0) > x.get("l", 0))]
        _2024_patterns_all = {}
        _2024_primary = "none"
        try:
            from candle_patterns import detect_all as _detect_2024
            if len(_clean_candles) >= 3:
                _co = [x["o"] for x in _clean_candles]
                _ch = [x["h"] for x in _clean_candles]
                _cl = [x["l"] for x in _clean_candles]
                _cc = [x["c"] for x in _clean_candles]
                _2024_patterns_all = _detect_2024(_co, _ch, _cl, _cc)
                if _2024_patterns_all:
                    _2024_primary = max(_2024_patterns_all.items(), key=lambda x: x[1]["confidence"])[0]
        except Exception as _e:
            print(f"2c4 patterns err: {_e}", flush=True)
            _2024_patterns_all = {}
            _2024_primary = "none"
        # defensive: ensure string, never None
        if not isinstance(_2024_primary, str):
            _2024_primary = "none"'''

    if old_block not in py:
        print("❌ anchor not found")
        return

    py = py.replace(old_block, new_block, 1)

    # Also clean up _candles sent to chart (drop zero-range from END only,
    # keep earlier ones for chart history)
    old_chart = '''        return jsonify({
            "candles_15m": _candles,'''
    new_chart = '''        # 2C-4c: drop trailing zero-range candles from chart too
        while _candles and _candles[-1].get("h", 0) <= _candles[-1].get("l", 0):
            _candles.pop()
        return jsonify({
            "candles_15m": _candles,'''

    if old_chart in py and 'while _candles and' not in py:
        py = py.replace(old_chart, new_chart, 1)
        print("  ✅ trailing zero-range candles dropped from chart")
    else:
        print("  ⚠️  chart cleanup already present or anchor missing")

    with open(APP_PY, 'w', encoding='utf-8') as f:
        f.write(py)
    print("\n✅ DONE — Phase 2C-4c applied")


if __name__ == "__main__":
    main()
