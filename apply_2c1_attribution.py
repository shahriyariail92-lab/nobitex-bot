#!/usr/bin/env python3
"""apply_2c1_attribution.py — Phase 2C-1: Trade Attribution + Resilience Status"""
import os, re, shutil
from datetime import datetime

BASE = '/root/nobitex-bot'
TS = datetime.now().strftime('%Y%m%d_%H%M%S')
APP_PY = os.path.join(BASE, 'app.py')
INDEX_HTML = os.path.join(BASE, 'index.html')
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
    # ================== 1) app.py ==================
    print("🔧 [1] app.py — TradeAnalytics + Attribution + Resilience Status")
    app_py = read(APP_PY)

    if "Phase 2C-1 END" in app_py:
        print("  ⏭️  Phase 2C-1 already applied in app.py")
    else:
        backup(APP_PY)

        BLOCK = '''

# ═══════════════════════════════════════
# 🆕 Phase 2C-1: Trade Attribution & Resilience Status
# ═══════════════════════════════════════
class TradeAnalytics(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    trade_id = db.Column(db.Integer, db.ForeignKey('trade_history.id'), index=True)
    symbol = db.Column(db.String(20))
    strategy = db.Column(db.String(30))
    entry_price = db.Column(db.Float)
    exit_price = db.Column(db.Float)
    pnl_percent = db.Column(db.Float)
    hour_utc = db.Column(db.Integer)
    day_of_week = db.Column(db.Integer)
    outcome = db.Column(db.String(10))  # WIN / LOSS


def _backfill_trade_analytics():
    try:
        existing = set(r[0] for r in db.session.query(TradeAnalytics.trade_id).all())
        rows = TradeHistory.query.order_by(TradeHistory.id.asc()).all()
        added = 0
        for t in rows:
            if t.id in existing:
                continue
            hour_utc = None
            dow = None
            try:
                dt = datetime.strptime((t.date or "")[:16], "%Y-%m-%d %H:%M")
                hour_utc = dt.hour
                dow = dt.weekday()
            except Exception:
                pass
            pnl = t.pnl_percent or 0.0
            db.session.add(TradeAnalytics(
                trade_id=t.id,
                symbol=t.symbol,
                strategy=(t.strategy_name or t.bot_name or "EMA").lower(),
                entry_price=t.entry_price,
                exit_price=t.exit_price,
                pnl_percent=pnl,
                hour_utc=hour_utc,
                day_of_week=dow,
                outcome="WIN" if pnl > 0 else "LOSS",
            ))
            added += 1
        if added:
            db.session.commit()
            print(f"[2C-1] backfilled {added} trade analytics", flush=True)
    except Exception as e:
        print(f"[2C-1] backfill err: {e}", flush=True)
        try:
            db.session.rollback()
        except Exception:
            pass


@app.route('/analytics/attribution', methods=['GET'])
def analytics_attribution():
    try:
        _backfill_trade_analytics()
        days = request.args.get('days', 90, type=int)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
        trades = TradeHistory.query.filter(TradeHistory.date >= cutoff)\\
            .order_by(TradeHistory.id.asc()).all()
        if not trades:
            return jsonify({"has_data": False, "days": days, "total_trades": 0})

        by_hour = {}
        by_dow = {}
        by_symbol = {}
        by_strategy = {}

        dow_names = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"]

        def add_bucket(d, key, pnl):
            if key is None:
                return
            b = d.setdefault(key, {"trades": 0, "wins": 0, "pnl": 0.0})
            b["trades"] += 1
            b["pnl"] += pnl
            if pnl > 0:
                b["wins"] += 1

        for t in trades:
            pnl = t.pnl_percent or 0.0
            h = None
            dw = None
            try:
                dt = datetime.strptime((t.date or "")[:16], "%Y-%m-%d %H:%M")
                h = dt.hour
                dw = dt.weekday()
            except Exception:
                pass
            add_bucket(by_hour, f"{h:02d}:00" if h is not None else None, pnl)
            add_bucket(by_dow, dow_names[dw] if dw is not None and dw < len(dow_names) else None, pnl)
            add_bucket(by_symbol, t.symbol, pnl)
            add_bucket(by_strategy, (t.strategy_name or t.bot_name or "EMA").lower(), pnl)

        def finalize(d):
            out = {}
            for k, v in d.items():
                t_cnt = v["trades"]
                out[k] = {
                    "trades": t_cnt,
                    "wins": v["wins"],
                    "losses": t_cnt - v["wins"],
                    "win_rate": round(v["wins"] / t_cnt * 100, 1) if t_cnt else 0,
                    "pnl": round(v["pnl"], 2),
                    "avg_pnl": round(v["pnl"] / t_cnt, 2) if t_cnt else 0,
                }
            return out

        # Streaks
        max_win = max_loss = cur = 0
        for t in trades:
            pnl = t.pnl_percent or 0.0
            if pnl > 0:
                cur = cur + 1 if cur > 0 else 1
                max_win = max(max_win, cur)
            else:
                cur = cur - 1 if cur < 0 else -1
                max_loss = max(max_loss, abs(cur))

        best = max(trades, key=lambda x: x.pnl_percent or 0)
        worst = min(trades, key=lambda x: x.pnl_percent or 0)

        # Resilience snapshot
        res_status = {}
        try:
            price, age, stale = get_price_with_staleness("BTCUSDT")
            paused, preason, prem = get_pause_status()
            res_status = {
                "btc_price": price,
                "price_age_sec": round(age, 1),
                "price_is_stale": stale,
                "paused": paused,
                "pause_reason": preason,
                "pause_remain_min": prem,
                "dd_multiplier": get_drawdown_multiplier(),
                "vol_multiplier_btc": get_volatility_multiplier("BTCUSDT"),
            }
        except Exception as e:
            res_status = {"error": str(e)}

        return jsonify({
            "has_data": True,
            "days": days,
            "total_trades": len(trades),
            "total_pnl": round(sum(t.pnl_percent or 0 for t in trades), 2),
            "by_hour": finalize(by_hour),
            "by_dow": finalize(by_dow),
            "by_symbol": finalize(by_symbol),
            "by_strategy": finalize(by_strategy),
            "streaks": {"max_win": max_win, "max_loss": max_loss, "current": cur},
            "best_trade": {"symbol": best.symbol, "pnl": round(best.pnl_percent or 0, 2), "date": best.date},
            "worst_trade": {"symbol": worst.symbol, "pnl": round(worst.pnl_percent or 0, 2), "date": worst.date},
            "resilience": res_status,
        })
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500

# ═══════════════════════════════════════
# Phase 2C-1 END
# ═══════════════════════════════════════

'''
        anchor_boot = "# ================= Bootstrap ================="
        if anchor_boot in app_py:
            app_py = app_py.replace(anchor_boot, BLOCK + "\n" + anchor_boot, 1)
        else:
            app_py = app_py + BLOCK
        write(APP_PY, app_py)
        print("  ✅ app.py updated")

    # ================== 2) index.html ==================
    print("\n🔧 [2] index.html — کارت کالبدشکافی معاملات")
    html = read(INDEX_HTML)
    if 'id="attribution-card"' in html:
        print("  ⏭️  card already exists")
    else:
        backup(INDEX_HTML)
        CARD_HTML = '''    <!-- 🆕 Phase 2C-1: Trade Attribution -->
    <div class="glass-card" id="attribution-card" style="border-right: 3px solid #F59E0B;">
      <h4 style="font-size:14px; color:#F59E0B; margin-bottom:12px;">🔬 کالبدشکافی معاملات + وضعیت لایه ایمنی</h4>
      <div id="attribution-body">
        <p style="color:#94A3B8; text-align:center; font-size:12px;">در حال دریافت...</p>
      </div>
    </div>
'''
        if 'id="performance-card"' in html:
            # insert after performance card
            idx = html.find('id="performance-card"')
            end_div = html.find('</div>\n', html.find('id="performance-body"', idx))
            # simpler: insert before correlation-card
        if 'id="correlation-card"' in html:
            html = html.replace('<!-- 🆕 Correlation Matrix -->', CARD_HTML + '\n    <!-- 🆕 Correlation Matrix -->', 1)
            write(INDEX_HTML, html)
            print("  ✅ card inserted before correlation-card")
        else:
            print("  ⚠️  correlation-card not found, card not inserted")

    # ================== 3) app.js ==================
    print("\n🔧 [3] app.js — fetchAttribution()")
    js = read(APP_JS)
    if "// === PHASE 2C-1 ATTRIBUTION ===" in js:
        print("  ⏭️  JS already present")
    else:
        backup(APP_JS)
        JS_CODE = '''

// === PHASE 2C-1 ATTRIBUTION ===
async function fetchAttribution() {
  const c = document.getElementById('attribution-body');
  if (!c) return;
  try {
    const r = await safeFetch(`${API_URL}/analytics/attribution?days=90`, {}, 12000);
    const d = await r.json();
    if (d.error) { c.innerHTML = `<p style="color:#EF4444; font-size:12px;">خطا: ${d.error}</p>`; return; }

    let html = '';

    // Resilience widget
    if (d.resilience && !d.resilience.error) {
      const rs = d.resilience;
      const pColor = rs.price_is_stale ? '#EF4444' : '#10B981';
      const pLabel = rs.price_is_stale ? 'کهنه' : 'تازه';
      html += `<div style="background:rgba(255,255,255,0.03); border-radius:8px; padding:10px; margin-bottom:10px; font-size:11px; line-height:1.8;">
        <div style="color:#06B6D4; font-weight:bold; margin-bottom:4px;">🛡 وضعیت لایه ایمنی</div>
        <div>قیمت BTC: <b>$${Number(rs.btc_price || 0).toLocaleString()}</b> · سن داده: <b style="color:${pColor};">${rs.price_age_sec}s (${pLabel})</b></div>
        <div>وقف معاملات: <b style="color:${rs.paused ? '#F59E0B' : '#10B981'};">${rs.paused ? 'فعال (' + rs.pause_remain_min + ' دقیقه)' : 'غیرفعال'}</b></div>
        <div>ضریب افت سرمایه (DD): <b>${rs.dd_multiplier}</b> · ضریب نوسان (Vol): <b>${rs.vol_multiplier_btc}</b></div>
      </div>`;
    }

    if (!d.has_data) {
      html += `<p style="color:#94A3B8; text-align:center; font-size:12px;">هنوز معامله‌ای در ${d.days} روز گذشته ثبت نشده است.</p>`;
      c.innerHTML = html;
      return;
    }

    const renderBuckets = (title, obj, color) => {
      if (!obj || !Object.keys(obj).length) return '';
      let s = `<div style="margin-bottom:10px;"><div style="font-size:12px; color:${color}; font-weight:bold; margin-bottom:6px;">${title}</div>`;
      Object.entries(obj).forEach(([k, v]) => {
        const pc = v.pnl >= 0 ? '#10B981' : '#EF4444';
        s += `<div style="display:flex; justify-content:space-between; font-size:11px; padding:4px 0; border-bottom:1px solid rgba(255,255,255,0.04);">
          <span style="color:#CBD5E1;"><b>${k}</b> (${v.trades} معامله)</span>
          <span style="color:#94A3B8;">WR ${v.win_rate}%</span>
          <span style="color:${pc}; font-weight:bold;">${v.pnl >= 0 ? '+' : ''}${v.pnl}%</span>
        </div>`;
      });
      s += `</div>`;
      return s;
    };

    html += `<div style="display:flex; justify-content:space-between; font-size:12px; margin-bottom:10px; background:rgba(255,255,255,0.03); padding:8px; border-radius:8px;">
      <span>کل معاملات (${d.days} روز): <b>${d.total_trades}</b></span>
      <span>مجموع PnL: <b style="color:${d.total_pnl >= 0 ? '#10B981' : '#EF4444'};">${d.total_pnl >= 0 ? '+' : ''}${d.total_pnl}%</b></span>
    </div>`;

    html += renderBuckets('📊 بر اساس استراتژی', d.by_strategy, '#06B6D4');
    html += renderBuckets('🪙 بر اساس نماد', d.by_symbol, '#8B5CF6');
    html += renderBuckets('🕒 بر اساس ساعت (UTC)', d.by_hour, '#F59E0B');
    html += renderBuckets('📅 بر اساس روز هفته', d.by_dow, '#10B981');

    c.innerHTML = html;
  } catch (e) {
    c.innerHTML = `<p style="color:#EF4444; font-size:12px;">خطا در دریافت کالبدشکافی</p>`;
  }
}
// === END PHASE 2C-1 ATTRIBUTION ===
'''
        js = js + JS_CODE
        write(APP_JS, js)
        print("  ✅ JS appended")

        # hook into fetchDashboardStats
        js2 = read(APP_JS)
        if "fetchAttribution();" not in js2:
            if "fetchPerformanceAnalytics();" in js2:
                js2 = js2.replace("fetchPerformanceAnalytics();", "fetchPerformanceAnalytics();\n        fetchAttribution();", 1)
                write(APP_JS, js2)
                print("  ✅ hooked into fetchDashboardStats")

    print("\n✅ DONE — Phase 2C-1 applied safely")


if __name__ == "__main__":
    main()
