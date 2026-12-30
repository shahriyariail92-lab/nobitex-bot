#!/usr/bin/env python3
"""apply_2b7_and_round2.py — Combined Phase 2B-7 + Round 2 fixes (idempotent, safe)"""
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

# =============================================================================
# PART A — app.py (Phase 2B-7 + Round 2)
# =============================================================================
print("🔧 [A] app.py")
c, _ = load('app.py')

# A1) TradeHistory: note + emotion_tag columns
c = rep(c,
'''    strategy_name = db.Column(db.String(30), default="")
    is_paper = db.Column(db.Boolean, default=False)''',
'''    strategy_name = db.Column(db.String(30), default="")
    is_paper = db.Column(db.Boolean, default=False)
    note = db.Column(db.Text, default="")
    emotion_tag = db.Column(db.String(30), default="")''',
'TradeHistory: note+emotion_tag cols')

# A2) Insert EmotionLog + endpoints + Round2 helpers block before Bootstrap
PHASE_2B7_BLOCK = '''

# ═══════════════════════════════════════
# 🆕 Phase 2B-7: Emotions DB
# ═══════════════════════════════════════
VALID_EMOTIONS = {"طمع", "ترس", "انتقام", "آرامش", "صبر", "بی‌حوصلگی"}


class EmotionLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    emotion = db.Column(db.String(30), index=True)
    note = db.Column(db.Text, default="")
    timestamp = db.Column(db.Float, index=True)


@app.route('/emotions/log', methods=['POST'])
def emotions_log():
    try:
        d = request.json or {}
        emo = str(d.get("emotion", "")).strip()
        if emo not in VALID_EMOTIONS:
            return jsonify({"error": "invalid_emotion", "valid": list(VALID_EMOTIONS)}), 400
        note = str(d.get("note", ""))[:500]
        e = EmotionLog(emotion=emo, note=note, timestamp=time.time())
        db.session.add(e)
        db.session.commit()
        return jsonify({"status": "success", "id": e.id})
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500


@app.route('/emotions/stats', methods=['GET'])
def emotions_stats():
    try:
        days = request.args.get('days', 90, type=int)
        cutoff = time.time() - days * 86400
        recs = EmotionLog.query.filter(EmotionLog.timestamp >= cutoff)\\
            .order_by(EmotionLog.id.desc()).all()
        counts = {}
        for r in recs:
            counts[r.emotion] = counts.get(r.emotion, 0) + 1
        recent = [{
            "id": r.id, "emotion": r.emotion, "note": r.note,
            "date": datetime.fromtimestamp(r.timestamp, tz=timezone.utc).strftime("%Y-%m-%d %H:%M"),
        } for r in recs[:20]]
        return jsonify({
            "days": days,
            "total": len(recs),
            "counts": counts,
            "recent": recent,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/journal/update_meta/<int:tid>', methods=['POST'])
def journal_update_meta(tid):
    try:
        t = TradeHistory.query.get(tid)
        if not t:
            return jsonify({"error": "not_found"}), 404
        d = request.json or {}
        if "note" in d:
            t.note = str(d["note"])[:1000]
        if "emotion_tag" in d:
            et = str(d["emotion_tag"]).strip()
            if et and et not in VALID_EMOTIONS:
                return jsonify({"error": "invalid_emotion", "valid": list(VALID_EMOTIONS)}), 400
            t.emotion_tag = et
        db.session.commit()
        return jsonify({"status": "success", "id": t.id,
                        "note": t.note or "", "emotion_tag": t.emotion_tag or ""})
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500

# ═══════════════════════════════════════
# Phase 2B-7 END
# ═══════════════════════════════════════

'''
c = rep(c,
'# ================= Bootstrap =================',
PHASE_2B7_BLOCK + '# ================= Bootstrap =================',
'insert Phase 2B-7 block')

# A3) Migration for trade_history note/emotion_tag
c = rep(c,
'''                for col_name, col_type in [('strategy_name', "VARCHAR(30) DEFAULT ''"), ('is_paper', 'BOOLEAN DEFAULT 0')]:''',
'''                for col_name, col_type in [('strategy_name', "VARCHAR(30) DEFAULT ''"), ('is_paper', 'BOOLEAN DEFAULT 0'), ('note', "TEXT DEFAULT ''"), ('emotion_tag', "VARCHAR(30) DEFAULT ''")]:''',
'migration: note+emotion_tag')

# A4) /journal response — include id, note, emotion_tag
c = rep(c,
'''        "trades": [{"symbol": t.symbol, "type": t.trade_type, "entry": str(t.entry_price),
                    "exit": str(t.exit_price), "pnl": round(t.pnl_percent, 2), "date": t.date,
                    "bot_name": t.bot_name, "strategy_name": t.strategy_name or "",
                    "is_paper": t.is_paper} for t in tp.items],''',
'''        "trades": [{"id": t.id, "symbol": t.symbol, "type": t.trade_type, "entry": str(t.entry_price),
                    "exit": str(t.exit_price), "pnl": round(t.pnl_percent, 2), "date": t.date,
                    "bot_name": t.bot_name, "strategy_name": t.strategy_name or "",
                    "is_paper": t.is_paper, "note": getattr(t, 'note', '') or "",
                    "emotion_tag": getattr(t, 'emotion_tag', '') or ""} for t in tp.items],''',
'/journal: include meta fields')

# A5) Round 2: get_spread fallback 5.0 -> 0.5
c = rep(c,
'''    except Exception:
        pass
    return 5.0''',
'''    except Exception:
        pass
    return 0.5''',
'get_spread fallback 0.5')

# A6) Round 2: WS reconnect iterative (no recursion)
c = rep(c,
'''def on_ws_close(ws, *a):
    time.sleep(5)
    start_ws()''',
'''def on_ws_close(ws, *a):
    print("⚠️ WS closed, reconnecting...", flush=True)''',
'on_ws_close no recursion')

c = rep(c,
'''def start_ws():
    websocket.WebSocketApp("wss://ws.nobitex.ir/connection/websocket",
                           on_open=on_ws_open, on_message=on_ws_message, on_close=on_ws_close).run_forever()''',
'''def start_ws():
    while True:
        try:
            websocket.WebSocketApp("wss://ws.nobitex.ir/connection/websocket",
                                   on_open=on_ws_open, on_message=on_ws_message, on_close=on_ws_close).run_forever()
        except Exception as e:
            print(f"WS error: {e}", flush=True)
        time.sleep(5)''',
'start_ws loop')

# A7) Round 2: btc_swing live RR/risk re-check
c = rep(c,
'''    entry = cur_price
    sl = setup["sl"]
    if entry <= sl:
        return''',
'''    entry = cur_price
    sl = setup["sl"]
    if entry <= sl:
        return
    if setup.get("atr") and (entry - sl) > 3.0 * setup["atr"]:
        add_log(f"⏸ BTC_SWING skipped: live risk {(entry-sl):.2f} > 3 ATR {setup['atr']:.2f}")
        return
    if calculate_rr_net(entry, sl, setup["tp1"]) < MIN_RR_NET:
        add_log(f"⏸ BTC_SWING skipped: live RR < {MIN_RR_NET}")
        return''',
'btc_swing live RR/risk recheck')

# A8) Round 2: btc_reversal live risk re-check
c = rep(c,
'''    entry = cur_price
    sl = setup["sl"]
    tp = setup["tp"]
    risk = entry - sl
    if risk <= 0:
        return''',
'''    entry = cur_price
    sl = setup["sl"]
    tp = setup["tp"]
    risk = entry - sl
    if risk <= 0:
        return
    if setup.get("atr") and risk > 2.5 * setup["atr"]:
        add_log(f"⏸ BTC_REVERSAL skipped: live risk {risk:.2f} > 2.5 ATR {setup['atr']:.2f}")
        return''',
'btc_reversal live risk recheck')

# A9) Round 2: signals_stats has_data per bucket
c = rep(c,
'''        for d in (by_setup, by_signal):
            for k in d:
                t = d[k]["total"]
                d[k]["win_rate"] = round(d[k]["wins"] / t * 100, 1) if t > 0 else 0''',
'''        for d in (by_setup, by_signal):
            for k in d:
                t = d[k]["total"]
                d[k]["win_rate"] = round(d[k]["wins"] / t * 100, 1) if t > 0 else 0
                d[k]["has_data"] = t >= 5''',
'signals_stats per-bucket has_data')

# A10) Round 2: require_token accepts ?token=
c = rep(c,
'''        auth = request.headers.get('Authorization', '')
        if auth != f"Bearer {API_TOKEN}":
            return jsonify({"status": "error", "error": "unauthorized", "message": "توکن نامعتبر"}), 401''',
'''        auth = request.headers.get('Authorization', '')
        qtoken = request.args.get('token', '')
        if auth != f"Bearer {API_TOKEN}" and qtoken != API_TOKEN:
            return jsonify({"status": "error", "error": "unauthorized", "message": "توکن نامعتبر"}), 401''',
'require_token ?token= support')

# A11) Round 2: non-sqlite migration fallback
c = rep(c,
'''def ensure_db_schema():
    try:
        if not db_url_str.startswith("sqlite"):
            return''',
'''def ensure_db_schema():
    try:
        if not db_url_str.startswith("sqlite"):
            try:
                with db.engine.connect() as conn:
                    alters = [
                        ("bot_state", [("last_trade_time", "DOUBLE PRECISION DEFAULT 0"), ("position_open_time", "DOUBLE PRECISION DEFAULT 0"), ("position_size_initial", "DOUBLE PRECISION DEFAULT 0"), ("highest_price", "DOUBLE PRECISION DEFAULT 0"), ("partial_pnl_usdt", "DOUBLE PRECISION DEFAULT 0"), ("buy_fee_paid", "DOUBLE PRECISION DEFAULT 0"), ("entry_atr", "DOUBLE PRECISION DEFAULT 0"), ("swing_tp1", "DOUBLE PRECISION DEFAULT 0"), ("swing_tp2", "DOUBLE PRECISION DEFAULT 0"), ("position_engine", "VARCHAR(20) DEFAULT ''")]),
                        ("trade_history", [("strategy_name", "VARCHAR(30) DEFAULT ''"), ("is_paper", "BOOLEAN DEFAULT FALSE"), ("note", "TEXT DEFAULT ''"), ("emotion_tag", "VARCHAR(30) DEFAULT ''")]),
                        ("arb_bot_state", [("position_size", "DOUBLE PRECISION DEFAULT 0")]),
                    ]
                    for tbl, cols in alters:
                        for col, typ in cols:
                            try:
                                conn.execute(text(f"ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS {col} {typ}"))
                            except Exception:
                                pass
                    conn.commit()
            except Exception as e:
                print(f"⚠️ non-sqlite migration: {e}", flush=True)
            return''',
'non-sqlite migration fallback')

save('app.py', c)

# =============================================================================
# PART B — signals_engine.py
# =============================================================================
print("\n🔧 [B] signals_engine.py")
c, _ = load('signals_engine.py')
c = rep(c,
'''            remaining -= len(t_arr)
            if len(t_arr) < chunk * 0.9:
                break''',
'''            remaining -= len(t_arr)
            if len(t_arr) == 0:
                break''',
'fetch_ohlc pagination no early break')
save('signals_engine.py', c)

# =============================================================================
# PART C — weekly_report.py
# =============================================================================
print("\n🔧 [C] weekly_report.py")
c, _ = load('weekly_report.py')
c = rep(c,
'''                k, v = line.split('=', 1)
                os.environ.setdefault(k.strip(), v.strip())''',
'''                k, v = line.split('=', 1)
                v = v.strip().strip('"').strip("'")
                os.environ.setdefault(k.strip(), v)''',
'env quote strip')
save('weekly_report.py', c)

# =============================================================================
# PART D — backtest_short.py (entry from next_open)
# =============================================================================
print("\n🔧 [D] backtest_short.py")
c, _ = load('backtest_short.py')
c = rep(c,
'''    for i in range(60, n):
        ci, hi, li, oi, vi = c[:i + 1], h[:i + 1], l[:i + 1], o[:i + 1], v[:i + 1]
        cur = ci[-1]''',
'''    for i in range(60, n - 1):
        ci, hi, li, oi, vi = c[:i + 1], h[:i + 1], l[:i + 1], o[:i + 1], v[:i + 1]
        cur = ci[-1]
        next_open = o[i + 1] if i + 1 < len(o) else cur''',
'backtest_short next_open var')

c = rep(c,
'''            sl = cur + a * 1.5
            tp = cur - (sl - cur) * 1.5

            sup = sr_support(hi, li, cur, lookback=100)
            if sup and (cur - sup) < 1.2 * a:
                stats["9_room"] += 1
                continue

            if rr_net(cur, sl, tp) < MIN_RR:
                stats["10_rr"] += 1
                continue

            sld = sl - cur
            if sld <= 0:
                stats["11_sl"] += 1
                continue
            sz = (bal * RISK) / sld
            if sz * cur > bal * MAX_NOTIONAL:
                sz = (bal * MAX_NOTIONAL) / cur
            if sz * cur < 5.0:
                stats["12_size"] += 1
                continue

            stats["PASSED"] += 1
            entry_fee = sz * cur * FEE / 100
            pos = {
                "en": cur, "sl": sl, "sl0": sl, "tp": tp,
                "sz0": sz, "sz": sz,
                "part": False, "p_usdt": 0.0,
                "idx": i, "entry_fee": entry_fee, "lowest": cur
            }''',
'''            entry_px = next_open * (1 - SLIPPAGE / 100.0)
            sl = entry_px + a * 1.5
            tp = entry_px - (sl - entry_px) * 1.5

            sup = sr_support(hi, li, entry_px, lookback=100)
            if sup and (entry_px - sup) < 1.2 * a:
                stats["9_room"] += 1
                continue

            if rr_net(entry_px, sl, tp) < MIN_RR:
                stats["10_rr"] += 1
                continue

            sld = sl - entry_px
            if sld <= 0:
                stats["11_sl"] += 1
                continue
            sz = (bal * RISK) / sld
            if sz * entry_px > bal * MAX_NOTIONAL:
                sz = (bal * MAX_NOTIONAL) / entry_px
            if sz * entry_px < 5.0:
                stats["12_size"] += 1
                continue

            stats["PASSED"] += 1
            entry_fee = sz * entry_px * FEE / 100
            pos = {
                "en": entry_px, "sl": sl, "sl0": sl, "tp": tp,
                "sz0": sz, "sz": sz,
                "part": False, "p_usdt": 0.0,
                "idx": i, "entry_fee": entry_fee, "lowest": entry_px
            }''',
'backtest_short entry_px + next_open')
save('backtest_short.py', c)

# =============================================================================
# PART E — app.js (Round 2 auth injection + Phase 2B-7 UI)
# =============================================================================
print("\n🔧 [E] app.js")
c, _ = load('app.js')

# E1) Round 2: global auth header injection
c = rep(c,
'const API_URL = "http://81.12.51.52:5000";',
'''const API_URL = "http://81.12.51.52:5000";
// 🆕 inject Authorization header if token stored (for AUTH_ENABLED mode)
(function(){
    const _origFetch = window.fetch;
    window.fetch = function(url, opts={}) {
        if (typeof url === 'string' && url.startsWith(API_URL)) {
            const tok = localStorage.getItem('api_token');
            if (tok) {
                opts = {...opts, headers: {...(opts.headers || {}), 'Authorization': 'Bearer ' + tok}};
            }
        }
        return _origFetch(url, opts);
    };
})();''',
'app.js global auth header injection')

# E2) Phase 2B-7: safe renderTrades with note + emotion + edit button
c = rep(c,
'''        return `<div class="glass-card" style="display:flex;justify-content:space-between;border-right:3px solid ${color};margin-bottom:8px;padding:10px;">
            <div><div style="font-weight:bold;font-size:13px;">${t.symbol}${paperTag} <span style="font-size:10px;color:#94A3B8;border:1px solid #334155;padding:2px 5px;border-radius:4px;">${bot}</span></div>
            <div style="font-size:10px;color:#94A3B8;">${type} | ${t.date}</div></div>
            <div style="text-align:left;"><div style="color:#CBD5E1;font-size:11px;">ورود: $${Number(t.entry).toLocaleString()} | خروج: $${Number(t.exit).toLocaleString()}</div>
            <div style="color:${color};font-size:14px;font-weight:bold;">${pos?'+':''}${t.pnl}%</div></div></div>`;''',
'''        const emoTag = t.emotion_tag ? `<span style="font-size:10px; background:rgba(139,92,246,0.2); color:#A78BFA; padding:2px 6px; border-radius:4px; margin-right:4px;">${t.emotion_tag}</span>` : '';
        const noteHtml = t.note ? `<div style="font-size:11px; color:#94A3B8; margin-top:4px; font-style:italic;">📝 ${t.note}</div>` : '';
        const editBtn = t.id ? `<button data-tid="${t.id}" data-note="${encodeURIComponent(t.note||'')}" data-emo="${encodeURIComponent(t.emotion_tag||'')}" onclick="editTradeMetaFromBtn(this)" style="margin-top:6px; font-size:10px; padding:4px 8px; border-radius:6px; border:1px solid #8B5CF6; background:rgba(139,92,246,0.15); color:#8B5CF6; font-family:Tahoma; cursor:pointer;">📝 یادداشت / احساس</button>` : '';
        return `<div class="glass-card" style="display:flex;justify-content:space-between;border-right:3px solid ${color};margin-bottom:8px;padding:10px;">
            <div style="flex:1;"><div style="font-weight:bold;font-size:13px;">${t.symbol}${paperTag} <span style="font-size:10px;color:#94A3B8;border:1px solid #334155;padding:2px 5px;border-radius:4px;">${bot}</span> ${emoTag}</div>
            <div style="font-size:10px;color:#94A3B8;">${type} | ${t.date}</div>${noteHtml}
            ${editBtn}
            </div>
            <div style="text-align:left;"><div style="color:#CBD5E1;font-size:11px;">ورود: $${Number(t.entry).toLocaleString()} | خروج: $${Number(t.exit).toLocaleString()}</div>
            <div style="color:${color};font-size:14px;font-weight:bold;">${pos?'+':''}${t.pnl}%</div></div></div>`;''',
'renderTrades: meta + safe edit button')

# E3) Phase 2B-7: replace emotions block with DB-backed + add editTradeMetaFromBtn
old_emotions = '''let emotionChartInstance=null;
function getEmotions(){ return JSON.parse(localStorage.getItem('myEmotions')||'[]'); }
function logEmotion(name){ const e=getEmotions(); e.unshift({emotion:name,date:new Date().toLocaleString('fa-IR')}); localStorage.setItem('myEmotions',JSON.stringify(e)); renderEmotions(); alert(`احساس "${name}" ثبت شد.`); }
function renderEmotions(){
    const e=getEmotions(), c=document.getElementById('emotion-history');
    if(c){ c.innerHTML = !e.length ? '<p style="color:#94A3B8;text-align:center;">هنوز احساسی ثبت نکرده‌اید.</p>' :
        e.slice(0,5).map(x=>`<div class="emotion-log-item"><span>${x.emotion}</span><span style="color:#94A3B8;font-size:11px;">${x.date}</span></div>`).join(''); }
    const cv=document.getElementById('emotionChart'); if(!cv) return;
    const counts={}; e.forEach(x=>counts[x.emotion]=(counts[x.emotion]||0)+1);
    const hasEmoData = Object.keys(counts).length > 0;
    if(emotionChartInstance) emotionChartInstance.destroy();
    emotionChartInstance = new Chart(cv.getContext('2d'), { type:'doughnut',
        data:{labels:hasEmoData?Object.keys(counts):['داده‌ای نیست'],
              datasets:[{data:hasEmoData?Object.values(counts):[1],
              backgroundColor:hasEmoData?['#EF4444','#F59E0B','#8B5CF6','#10B981','#3B82F6','#64748B']:['#334155'],borderWidth:0}]},
        options:{plugins:{legend:{position:'bottom',labels:{color:'#CBD5E1',font:{family:'Tahoma'}}}},cutout:'70%'} });
}'''

new_emotions = '''let emotionChartInstance=null;
function getEmotions(){ return JSON.parse(localStorage.getItem('myEmotions')||'[]'); }

async function editTradeMetaFromBtn(btn){
    const id = parseInt(btn.dataset.tid, 10);
    let currentNote = '', currentEmotion = '';
    try { currentNote = decodeURIComponent(btn.dataset.note || ''); } catch(e) {}
    try { currentEmotion = decodeURIComponent(btn.dataset.emo || ''); } catch(e) {}
    const note = prompt("یادداشت معامله:", currentNote);
    if (note === null) return;
    const emo = prompt("برچسب احساس (خالی یا یکی از: طمع، ترس، انتقام، آرامش، صبر، بی‌حوصلگی)", currentEmotion);
    if (emo === null) return;
    try {
        const r = await fetch(`${API_URL}/journal/update_meta/${id}`, {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({note, emotion_tag: emo})
        });
        const d = await r.json();
        if (d.error) { alert('خطا: ' + d.error); return; }
        alert('✅ ذخیره شد');
        fetchBotTrades(currentJournalPage, currentJournalBot);
    } catch (e) { alert('خطا در ارتباط با سرور'); }
}

async function logEmotion(name){
    try {
        const r = await fetch(`${API_URL}/emotions/log`, {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({emotion: name})
        });
        const d = await r.json();
        if (d.error) { alert('خطا: ' + d.error); return; }
        renderEmotions();
        alert(`احساس "${name}" ثبت شد.`);
    } catch (e) {
        const e2=getEmotions(); e2.unshift({emotion:name,date:new Date().toLocaleString('fa-IR')}); localStorage.setItem('myEmotions',JSON.stringify(e2)); renderEmotions(); alert(`احساس "${name}" ثبت شد (محلی).`);
    }
}

async function renderEmotions(){
    const c=document.getElementById('emotion-history');
    let recs = [], counts = {};
    try {
        const r = await safeFetch(`${API_URL}/emotions/stats?days=90`, {}, 6000);
        const d = await r.json();
        if (!d.error) { recs = d.recent || []; counts = d.counts || {}; }
    } catch (e) {
        const e2=getEmotions(); recs = e2.slice(0,20); recs.forEach(x=>counts[x.emotion]=(counts[x.emotion]||0)+1);
    }
    if(c){ c.innerHTML = !recs.length ? '<p style="color:#94A3B8;text-align:center;">هنوز احساسی ثبت نکرده‌اید.</p>' :
        recs.slice(0,5).map(x=>`<div class="emotion-log-item"><span>${x.emotion}</span><span style="color:#94A3B8;font-size:11px;">${x.date}</span></div>`).join(''); }
    const cv=document.getElementById('emotionChart'); if(!cv) return;
    const hasEmoData = Object.keys(counts).length > 0;
    if(emotionChartInstance) emotionChartInstance.destroy();
    emotionChartInstance = new Chart(cv.getContext('2d'), { type:'doughnut',
        data:{labels:hasEmoData?Object.keys(counts):['داده‌ای نیست'],
              datasets:[{data:hasEmoData?Object.values(counts):[1],
              backgroundColor:hasEmoData?['#EF4444','#F59E0B','#8B5CF6','#10B981','#3B82F6','#64748B']:['#334155'],borderWidth:0}]},
        options:{plugins:{legend:{position:'bottom',labels:{color:'#CBD5E1',font:{family:'Tahoma'}}}},cutout:'70%'} });
}'''

if new_emotions in c:
    print("  ⏭️  emotions block (already DB-backed)")
elif old_emotions in c:
    c = c.replace(old_emotions, new_emotions, 1)
    print("  ✅ emotions block → DB-backed")
else:
    print("  ⚠️  emotions block anchor not found (state mismatch)")

save('app.js', c)

print("\n✅ DONE — 2B-7 + Round 2 applied (idempotent)")
