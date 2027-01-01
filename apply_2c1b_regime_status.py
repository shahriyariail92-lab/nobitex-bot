#!/usr/bin/env python3
"""apply_2c1b_regime_status.py — Phase 2C-1b: regime status + smart log + log buffer"""
import os, re, shutil
from datetime import datetime

BASE = '/root/nobitex-bot'
TS = datetime.now().strftime('%Y%m%d_%H%M%S')
APP_PY = os.path.join(BASE, 'app.py')
APP_JS = os.path.join(BASE, 'app.js')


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
    if "Phase 2C-1b END" in c:
        print("⏭️  Phase 2C-1b already applied")
        return

    backup(APP_PY)

    # ─────────────────────────────────────
    # 1) Increase log buffer 40 → 100
    # ─────────────────────────────────────
    n = 0
    old_buf = "'\\n'.join(([line] + (state.logs.split('\\n') if state.logs else []))[:40])"
    new_buf = "'\\n'.join(([line] + (state.logs.split('\\n') if state.logs else []))[:100])"
    if old_buf in c:
        c = c.replace(old_buf, new_buf, 1)
        n = 1
    if n == 0:
        # try alternative pattern
        c2, cnt = re.subn(
            r'state\.logs\s*=\s*.{0,80}\[:(?:40)\].{0,5}',
            lambda m: m.group(0).replace('[:40]', '[:100]'),
            c, count=1
        )
        if cnt > 0:
            c = c2
            n = 1
    if n:
        print("  ✅ [log buffer 40→100]")
    else:
        print("  ⚠️  [log buffer] pattern not found (maybe already 100)")

    # ─────────────────────────────────────
    # 2) Module-level state for regime log throttling
    # ─────────────────────────────────────
    if "_auto_regime_last" not in c:
        c, cnt = re.subn(
            r'(def auto_regime_step\(state\):)',
            '_auto_regime_last = {"regime": None, "ts": 0}\n\n\\1',
            c, count=1
        )
        if cnt:
            print("  ✅ [add _auto_regime_last]")
        else:
            print("  ❌ [add _auto_regime_last] auto_regime_step not found")
            raise SystemExit(1)
    else:
        print("  ⏭️  [_auto_regime_last] already exists")

    # ─────────────────────────────────────
    # 3) Rate-limited regime log inside auto_regime_step
    # ─────────────────────────────────────
    if "auto_regime: waiting" not in c:
        old_blk = '''    regime, _ = btc_swing_engine.get_btc_daily_regime()
    if regime == "up":
        btc_swing_step(state)
    elif regime == "down":
        btc_reversal_step(state)'''
        new_blk = '''    regime, _ = btc_swing_engine.get_btc_daily_regime()
    # 🆕 2C-1b: log regime (rate-limited to 30min or on change)
    _now = time.time()
    if (regime != _auto_regime_last.get("regime")
            or _now - _auto_regime_last.get("ts", 0) > 1800):
        if regime not in ("up", "down"):
            add_log(f"⏸ auto_regime: waiting (regime={regime})")
        else:
            add_log(f"🎯 auto_regime: active (regime={regime})")
        _auto_regime_last["regime"] = regime
        _auto_regime_last["ts"] = _now
    if regime == "up":
        btc_swing_step(state)
    elif regime == "down":
        btc_reversal_step(state)'''
        if old_blk in c:
            c = c.replace(old_blk, new_blk, 1)
            print("  ✅ [auto_regime rate-limited log]")
        else:
            print("  ❌ [auto_regime log] anchor not found")
            raise SystemExit(1)
    else:
        print("  ⏭️  [auto_regime log] already exists")

    # ─────────────────────────────────────
    # 4) Add btc_regime to /status response
    # ─────────────────────────────────────
    if '"btc_regime":' not in c:
        old_status = '''    return jsonify({
        "is_active": s.is_active, "in_position": s.in_position, "position_type": s.position_type,'''
        new_status = '''    try:
        _btc_regime, _ = btc_swing_engine.get_btc_daily_regime() if btc_swing_engine else ("unknown", {})
    except Exception:
        _btc_regime = "unknown"
    return jsonify({
        "btc_regime": _btc_regime,
        "is_active": s.is_active, "in_position": s.in_position, "position_type": s.position_type,'''
        if old_status in c:
            c = c.replace(old_status, new_status, 1)
            print("  ✅ [btc_regime in /status]")
        else:
            # try regex
            c2, cnt = re.subn(
                r'(    return jsonify\(\{\n        )"is_active": s\.is_active, "in_position": s\.in_position',
                r'''    try:
        _btc_regime, _ = btc_swing_engine.get_btc_daily_regime() if btc_swing_engine else ("unknown", {})
    except Exception:
        _btc_regime = "unknown"
\1"btc_regime": _btc_regime, "is_active": s.is_active, "in_position": s.in_position''',
                c, count=1
            )
            if cnt:
                c = c2
                print("  ✅ [btc_regime in /status] (regex)")
            else:
                print("  ❌ [btc_regime] /status anchor not found")
                raise SystemExit(1)
    else:
        print("  ⏭️  [btc_regime] already in /status")

    # Add marker
    c += "\n# Phase 2C-1b END\n"
    write(APP_PY, c)
    print("\n💾 app.py saved")

    # ─────────────────────────────────────
    # 5) JS: show regime inline near robot status badge
    # ─────────────────────────────────────
    js = read(APP_JS)
    if "robot-regime-inline" not in js:
        backup(APP_JS)
        old_js = '''        if(t && d.is_active!==t.checked) t.checked=d.is_active;
        if(b){ b.className=d.is_active?'badge online':'badge offline'; b.innerText=d.is_active?'فعال':'خاموش'; }'''
        new_js = '''        if(t && d.is_active!==t.checked) t.checked=d.is_active;
        if(b){ b.className=d.is_active?'badge online':'badge offline'; b.innerText=d.is_active?'فعال':'خاموش'; }
        // 2C-1b: show BTC regime inline
        try {
            let regimeEl = document.getElementById('robot-regime-inline');
            if (!regimeEl && b && b.parentNode) {
                regimeEl = document.createElement('span');
                regimeEl.id = 'robot-regime-inline';
                regimeEl.style.cssText = 'font-size:11px; color:#94A3B8; margin-right:6px;';
                b.parentNode.insertBefore(regimeEl, b);
            }
            if (regimeEl && d.btc_regime) {
                const map = {up:'🟢 صعودی', down:'🔴 نزولی', neutral:'🟡 خنثی', unknown:'⚪ نامشخص'};
                regimeEl.innerText = 'BTC: ' + (map[d.btc_regime] || d.btc_regime);
            }
        } catch(e) {}'''
        if old_js in js:
            js = js.replace(old_js, new_js, 1)
            write(APP_JS, js)
            print("  ✅ [regime badge in JS]")
        else:
            print("  ⚠️  [regime badge in JS] anchor not found (skipped)")
    else:
        print("  ⏭️  [regime badge in JS] already exists")

    print("\n✅ DONE — Phase 2C-1b applied")


if __name__ == "__main__":
    main()
