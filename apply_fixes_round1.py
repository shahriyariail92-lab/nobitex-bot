#!/usr/bin/env python3
"""apply_fixes_round1.py — safe, idempotent critical fixes"""
import os, re, shutil
from datetime import datetime

BASE = '/root/nobitex-bot'
TS = datetime.now().strftime('%Y%m%d_%H%M%S')

def load(name):
    p = os.path.join(BASE, name)
    with open(p, 'r', encoding='utf-8') as f:
        return f.read(), p

def save(name, content):
    p = os.path.join(BASE, name)
    bak = f"{p}.bak_{TS}"
    if not os.path.exists(bak):
        shutil.copy2(p, bak)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(content)
    print(f"  💾 saved {name} (backup {os.path.basename(bak)})")

def rep(content, old, new, label):
    if new in content:
        print(f"  ⏭️  {label} (already)")
        return content
    if old not in content:
        print(f"  ⚠️  {label} — anchor not found (skipped)")
        return content
    print(f"  ✅ {label}")
    return content.replace(old, new, 1)

# ========== 1) backtest_reversal_hunter.py ==========
print("🔧 [1] backtest_reversal_hunter.py")
c, _ = load('backtest_reversal_hunter.py')
c = re.sub(
    r'print\(f"🧪 Reversal Hunter v2\.4 \(BE=1\.0 default; aggressive BE=1\.2 via BT_BE_AT_R=1\.2\)\s*\n\s*print\("=" \* 70\)',
    'print(f"🧪 Reversal Hunter v2.4 (BE=1.0 default; aggressive BE=1.2 via BT_BE_AT_R=1.2)")\n    print("=" * 70)',
    c
)
if 'BT_BE_AT_R=1.2)")' not in c and 'BT_BE_AT_R=1.2)' in c and 'BT_BE_AT_R=1.2)")' not in c:
    # fallback line fix
    c = c.replace('BT_BE_AT_R=1.2)\n', 'BT_BE_AT_R=1.2)")\n', 1)
save('backtest_reversal_hunter.py', c)

# ========== 2) asset_advisor.py ==========
print("\n🔧 [2] asset_advisor.py")
c, _ = load('asset_advisor.py')
c = rep(c,
    'if cur > e200 and e50 and e50 > e200 and score >= 15 and rsi_v < 75:',
    'if e200 is not None and e50 is not None and cur > e200 and e50 > e200 and score >= 15 and rsi_v < 75:',
    'LONG None-guard')
c = rep(c,
    'if cur < e200 and e50 and e50 < e200 and score <= -15 and rsi_v > 25:',
    'if e200 is not None and e50 is not None and cur < e200 and e50 < e200 and score <= -15 and rsi_v > 25:',
    'SHORT None-guard')
save('asset_advisor.py', c)

# ========== 3) app.py ==========
print("\n🔧 [3] app.py")
c, _ = load('app.py')

# 3a ALLOW_MARGIN_SHORT
c = rep(c,
    'path = "/margin/orders/add" if is_margin else "/market/orders/add"',
    'if is_margin and not is_close and not ALLOW_MARGIN_SHORT:\n        return {"success": False, "filled": 0.0, "reason": "margin_short_disabled"}\n    path = "/margin/orders/add" if is_margin else "/market/orders/add"',
    'ALLOW_MARGIN_SHORT guard')

# 3b ArbBotState position_size column
c = rep(c,
    'stop_loss_price = db.Column(db.Float, default=0.0)\n    logs = db.Column(db.Text, default="[Arb] Ready.")',
    'stop_loss_price = db.Column(db.Float, default=0.0)\n    position_size = db.Column(db.Float, default=0.0)\n    logs = db.Column(db.Text, default="[Arb] Ready.")',
    'ArbBotState.position_size col')

# 3c migration
c = rep(c,
    'print(f"⚠️ price_alert migration: {e}", flush=True)',
    'print(f"⚠️ price_alert migration: {e}", flush=True)\n            try:\n                arb_cols = [r[1] for r in conn.execute(text("PRAGMA table_info(arb_bot_state)")).fetchall()]\n                if arb_cols and \'position_size\' not in arb_cols:\n                    conn.execute(text("ALTER TABLE arb_bot_state ADD COLUMN position_size FLOAT DEFAULT 0.0"))\n                    conn.commit()\n            except Exception as e:\n                print(f"⚠️ arb_bot_state migration: {e}", flush=True)',
    'arb position_size migration')

# 3d arb close block regex
pat = r'if state\.in_position:\s*\n\s*current = next\(.*?add_log\(f"[^"]*ARB[^"]*"\)'
if re.search(pat, c, re.DOTALL):
    new_blk = '''if state.in_position:
                        current = next((x for x in arb if x["symbol"] == state.symbol), None)
                        if current:
                            n_price = current["nobitex_price"]
                            spread = current["spread"]
                            close_size = state.position_size if state.position_size > 0 else ((alloc * 0.5) / n_price)
                            sl_hit = (state.position_type == "short" and state.stop_loss_price > 0 and n_price >= state.stop_loss_price) or \\
                                     (state.position_type == "long" and state.stop_loss_price > 0 and n_price <= state.stop_loss_price)
                            profit_hit = abs(spread) <= 0.5
                            if sl_hit or profit_hit:
                                close_res = execute_nobitex_order("buy" if state.position_type == "short" else "sell",
                                                                  close_size, n_price, is_margin=True,
                                                                  symbol_override=state.symbol, is_close=True)
                                if close_res.get("success"):
                                    reason = "SL" if sl_hit else f"PROFIT @ {spread}%"
                                    state.in_position = False
                                    state.position_type = "none"
                                    state.symbol = "AUTO"
                                    state.position_size = 0.0
                                    db.session.commit()
                                    add_log(f"✅ ARB closed ({reason}) {current['symbol']}")'''
    c = re.sub(pat, new_blk, c, count=1, flags=re.DOTALL)
    print("  ✅ arb close fix (regex)")
else:
    print("  ⚠️ arb close pattern not found (maybe already fixed)")

# 3e store position_size on open
c = rep(c,
    'state.stop_loss_price = best["nobitex_price"] * 1.05\n                                db.session.commit()',
    'state.stop_loss_price = best["nobitex_price"] * 1.05\n                                state.position_size = res.get("filled", size)\n                                db.session.commit()',
    'store arb size short')
c = rep(c,
    'state.stop_loss_price = best["nobitex_price"] * 0.95\n                                db.session.commit()',
    'state.stop_loss_price = best["nobitex_price"] * 0.95\n                                state.position_size = res.get("filled", size)\n                                db.session.commit()',
    'store arb size long')

# 3f force reset
c = rep(c,
    's.in_position = False\n    s.position_type = "none"\n    s.symbol = "AUTO"\n    db.session.commit()\n    return jsonify({"status": "success", "message": "پوزیشن فانتوم پاک شد."})',
    's.in_position = False\n    s.position_type = "none"\n    s.symbol = "AUTO"\n    s.position_size = 0.0\n    db.session.commit()\n    return jsonify({"status": "success", "message": "پوزیشن فانتوم پاک شد."})',
    'force_reset clears position_size')

# 3g close_position cleanup
c = rep(c,
    '            s.buy_fee_paid = 0.0\n            s.daily_pnl_percent += total_pct\n            db.session.commit()\n            return jsonify({"status": "success", "message": f"بسته شد. PnL: {round(total_pct, 2)}%"})',
    '            s.buy_fee_paid = 0.0\n            s.position_engine = ""\n            s.entry_atr = 0.0\n            s.swing_tp1 = 0.0\n            s.swing_tp2 = 0.0\n            s.stop_loss = 0.0\n            s.take_profit = 0.0\n            s.daily_pnl_percent += total_pct\n            s.last_trade_time = time.time()\n            if total_pct < 0:\n                s.consecutive_losses += 1\n            else:\n                s.consecutive_losses = 0\n            db.session.commit()\n            return jsonify({"status": "success", "message": f"بسته شد. PnL: {round(total_pct, 2)}%"})',
    'close_position cleanup')

# 3h last_trade_time on WIN (all)
pat_lt = re.compile(r'([ \t]*)if total_pct < 0:\n\1    state\.consecutive_losses \+= 1\n\1    state\.last_trade_time = time\.time\(\)\n\1else:\n\1    state\.consecutive_losses = 0', re.DOTALL)
def repl_lt(m):
    g = m.group(1)
    return f"{g}if total_pct < 0:\n{g}    state.consecutive_losses += 1\n{g}else:\n{g}    state.consecutive_losses = 0\n{g}state.last_trade_time = time.time()"
new_c, nsub = pat_lt.subn(repl_lt, c)
if nsub > 0:
    c = new_c
    print(f"  ✅ last_trade_time on WIN fixed x{nsub}")
else:
    print("  ⏭️  last_trade_time already fixed or not found")

# 3i PWA routes
c = rep(c,
    "@app.route('/chart.umd.min.js')\ndef serve_chartjs():\n    return send_from_directory('/root/nobitex-bot', 'chart.umd.min.js')",
    "@app.route('/chart.umd.min.js')\ndef serve_chartjs():\n    return send_from_directory('/root/nobitex-bot', 'chart.umd.min.js')\n\n@app.route('/manifest.json')\ndef serve_manifest():\n    return send_from_directory('/root/nobitex-bot', 'manifest.json', mimetype='application/manifest+json')\n\n@app.route('/sw.js')\ndef serve_sw():\n    return send_from_directory('/root/nobitex-bot', 'sw.js', mimetype='application/javascript')",
    'PWA routes')

# 3j /files auth
c = rep(c,
    "@app.route('/files/<filename>')\ndef files_download(filename):",
    "@app.route('/files/<filename>')\n@require_token\ndef files_download(filename):",
    '/files auth')

# 3k alerts always run
c = rep(c,
    'st = get_state()\n                if st and st.is_active:\n                    check_alerts(st)\n                    check_alerts_smart(st)\n                    print(f"[alert_loop] cycle checked at {time.strftime(\'%H:%M:%S\')}", flush=True)\n                else:\n                    print(f"[alert_loop] state inactive or missing", flush=True)',
    'st = get_state()\n                if st is not None:\n                    check_alerts(st)\n                    check_alerts_smart(st)\n                    print(f"[alert_loop] cycle checked at {time.strftime(\'%H:%M:%S\')}", flush=True)\n                else:\n                    print(f"[alert_loop] state missing", flush=True)',
    'alerts independent')

# 3l auto_regime orphan
c = rep(c,
    'if engine == "btc_swing":\n            btc_swing_step(state)\n        elif engine == "btc_reversal":\n            btc_reversal_step(state)\n        return',
    'if engine == "btc_swing":\n            btc_swing_step(state)\n        elif engine == "btc_reversal":\n            btc_reversal_step(state)\n        else:\n            add_log(f"⚠️ auto_regime: orphan position (engine={engine!r}) - not managed")\n        return',
    'auto_regime orphan guard')

save('app.py', c)

# ========== 4) backtest_short.py ==========
print("\n🔧 [4] backtest_short.py")
c, _ = load('backtest_short.py')
c = rep(c,
    'if not e200 or cur > e200 * 1.02:\n                stats["2b_ema200"] += 1\n                continue',
    'if not e200 or cur >= e200 * 0.98:\n                stats["2b_ema200"] += 1\n                continue',
    'EMA200 filter')
c = rep(c,
    'FEE = 0.35\nRISK = 0.01',
    'FEE = 0.35\nSLIPPAGE = 0.05\nRISK = 0.01',
    'SLIPPAGE const')
save('backtest_short.py', c)

# ========== 5) index.html ==========
print("\n🔧 [5] index.html")
c, _ = load('index.html')
c = rep(c,
    '<option value="macd">استراتژی MACD</option>',
    '<!-- macd removed (not implemented) -->',
    'remove macd option')
save('index.html', c)

# ========== 6) app.js ==========
print("\n🔧 [6] app.js")
c, _ = load('app.js')
c = rep(c,
    '''<button onclick="editTradeMeta(${t.id}, '${(t.note||'').replace(/'/g,"\\\\'")}', '${t.emotion_tag||''}')" style="margin-top:6px; font-size:10px; padding:4px 8px; border-radius:6px; border:1px solid #8B5CF6; background:rgba(139,92,246,0.15); color:#8B5CF6; font-family:Tahoma; cursor:pointer;">📝 یادداشت / احساس</button>''',
    '''<button data-tid="${t.id}" data-note="${encodeURIComponent(t.note||'')}" data-emo="${encodeURIComponent(t.emotion_tag||'')}" onclick="editTradeMetaFromBtn(this)" style="margin-top:6px; font-size:10px; padding:4px 8px; border-radius:6px; border:1px solid #8B5CF6; background:rgba(139,92,246,0.15); color:#8B5CF6; font-family:Tahoma; cursor:pointer;">📝 یادداشت / احساس</button>''',
    'safe note button')
c = rep(c,
    '''async function editTradeMeta(id, currentNote, currentEmotion){\n    const note = prompt("یادداشت معامله:", currentNote || "");''',
    '''async function editTradeMetaFromBtn(btn){\n    const id = parseInt(btn.dataset.tid, 10);\n    let currentNote = '', currentEmotion = '';\n    try { currentNote = decodeURIComponent(btn.dataset.note || ''); } catch(e) {}\n    try { currentEmotion = decodeURIComponent(btn.dataset.emo || ''); } catch(e) {}\n    const note = prompt("یادداشت معامله:", currentNote);''',
    'editTradeMetaFromBtn')
save('app.js', c)

print("\n✅ DONE — All fixes applied (idempotent)")
