#!/usr/bin/env python3
"""apply_2d_full.py — PWA Offline + Confluence + Downtrend Tips + Reversal Context"""
import os, shutil
from datetime import datetime

BASE = '/root/nobitex-bot'
TS = datetime.now().strftime('%Y%m%d_%H%M%S')
APP_PY = os.path.join(BASE, 'app.py')
APP_JS = os.path.join(BASE, 'app.js')
SW_JS = os.path.join(BASE, 'sw.js')


def backup(p):
    if os.path.exists(p):
        b = f"{p}.bak_{TS}"
        shutil.copy2(p, b)
        print(f"  💾 {os.path.basename(b)}")


def read(p):
    if not os.path.exists(p):
        return ""
    with open(p, 'r', encoding='utf-8') as f:
        return f.read()


def write(p, c):
    with open(p, 'w', encoding='utf-8') as f:
        f.write(c)


# ═══════════════════════════════════════════
# sw.js — Service Worker for Offline PWA
# ═══════════════════════════════════════════
SW_CONTENT = '''// sw.js — Technicalist Pro Service Worker (Phase 2D-1)
const STATIC_CACHE = 'techpro-static-v1';
const API_CACHE = 'techpro-api-v1';

const STATIC_ASSETS = ['/', '/index.html', '/app.js', '/style.css', '/chart.umd.min.js', '/manifest.json'];

self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(STATIC_CACHE).then(cache =>
      Promise.all(STATIC_ASSETS.map(url =>
        fetch(url).then(resp => resp && resp.ok ? cache.put(url, resp) : null).catch(() => null)
      ))
    )
  );
  self.skipWaiting();
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys().then(keys => Promise.all(
      keys.filter(k => k !== STATIC_CACHE && k !== API_CACHE).map(k => caches.delete(k))
    )).then(() => self.clients.claim())
  );
});

const API_PREFIXES = [
  '/status', '/dashboard', '/wallet', '/signals', '/analytics', '/journal',
  '/alerts', '/risk_', '/correlation', '/market_', '/psychology', '/emotions',
  '/learn', '/grid', '/arb_bot', '/scan_'
];

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Navigation: network-first, fallback to cached index
  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req).catch(() =>
        caches.match('/index.html').then(c => c || caches.match('/'))
      )
    );
    return;
  }

  // API: network-first, cache-fallback
  const isApi = API_PREFIXES.some(p => url.pathname.startsWith(p));
  if (isApi) {
    event.respondWith(
      fetch(req).then(resp => {
        if (resp && resp.status === 200) {
          const clone = resp.clone();
          caches.open(API_CACHE).then(cache => cache.put(req, clone));
        }
        return resp;
      }).catch(() =>
        caches.match(req).then(cached =>
          cached || new Response('{"offline":true,"cached":false}', {
            status: 200,
            headers: { 'Content-Type': 'application/json', 'X-SW-Offline': '1' }
          })
        )
      )
    );
    return;
  }

  // Static: cache-first
  event.respondWith(
    caches.match(req).then(cached => {
      if (cached) return cached;
      return fetch(req).then(resp => {
        if (resp && resp.status === 200 && resp.type === 'basic') {
          const clone = resp.clone();
          caches.open(STATIC_CACHE).then(cache => cache.put(req, clone));
        }
        return resp;
      }).catch(() => cached || new Response('Offline', { status: 503 }));
    })
  );
});
'''


def main():
    # ═══════════════════════════════════════════
    # PART 1: sw.js
    # ═══════════════════════════════════════════
    print("🔧 [1] PWA — create sw.js")
    if os.path.exists(SW_JS) and 'techpro-static-v1' in read(SW_JS):
        print("  ⏭️  sw.js already exists")
    else:
        backup(SW_JS)
        write(SW_JS, SW_CONTENT)
        print("  ✅ sw.js created")

    # ═══════════════════════════════════════════
    # PART 2: Offline banner in app.js
    # ═══════════════════════════════════════════
    print("\n🔧 [2] app.js — offline banner")
    js = read(APP_JS)
    if 'offline-banner' in js:
        print("  ⏭️  offline banner already present")
    else:
        backup(APP_JS)
        BANNER_CODE = '''

// === OFFLINE BANNER (Phase 2D-1) ===
(function(){
    function updateBanner(){
        let banner = document.getElementById('offline-banner');
        if (!navigator.onLine) {
            if (!banner) {
                banner = document.createElement('div');
                banner.id = 'offline-banner';
                banner.style.cssText = 'position:fixed;top:0;left:0;right:0;background:#F59E0B;color:#000;padding:8px;text-align:center;font-size:12px;font-weight:bold;z-index:99999;direction:rtl;box-shadow:0 2px 8px rgba(0,0,0,0.4);';
                banner.innerText = '⚠️ آفلاین — نمایش آخرین داده‌های ذخیره شده';
                if (document.body) document.body.appendChild(banner);
            }
            banner.style.display = 'block';
        } else if (banner) {
            banner.style.display = 'none';
        }
    }
    window.addEventListener('online', updateBanner);
    window.addEventListener('offline', updateBanner);
    window.addEventListener('pageshow', updateBanner);
    if (document.readyState !== 'loading') updateBanner();
    else document.addEventListener('DOMContentLoaded', updateBanner);
})();
// === END OFFLINE BANNER ===
'''
        js = js + BANNER_CODE
        write(APP_JS, js)
        print("  ✅ offline banner added")

    # ═══════════════════════════════════════════
    # PART 3: app.py — confluence + regime in /learn/analyze
    # ═══════════════════════════════════════════
    print("\n🔧 [3] app.py — confluence_score + btc_regime in /learn/analyze")
    py = read(APP_PY)

    if "_compute_confluence" not in py:
        backup(APP_PY)
        HELPER = '''

def _compute_confluence(mtf_data):
    """Phase 2D-2: weighted alignment of 4 timeframes 0-100."""
    try:
        weights = {'short_15m': 0.15, 'medium_1h': 0.25, 'long_4h': 0.35, 'macro_1d': 0.25}
        tfs = mtf_data.get('timeframes', {}) if isinstance(mtf_data, dict) else {}
        dirs = []
        for key, w in weights.items():
            tf = tfs.get(key)
            if not tf:
                continue
            sig = tf.get('signal', '') or ''
            if not sig:
                continue
            d = 1 if sig.startswith('BUY') else (-1 if sig.startswith('SELL') else 0)
            net = tf.get('net_score', 0) or 0
            strength = min(1.0, abs(net) / 60.0)
            dirs.append((d, w, strength))
        if not dirs:
            return 0
        total_w = sum(w for _, w, _ in dirs)
        wsum = sum(d * w * s for d, w, s in dirs)
        return int(abs(wsum) / total_w * 100) if total_w > 0 else 0
    except Exception as e:
        print(f"confluence err: {e}", flush=True)
        return 0

'''
        if "def learn_analyze" in py:
            py = py.replace("def learn_analyze(", HELPER + "\ndef learn_analyze(", 1)
            print("  ✅ _compute_confluence helper added")
        else:
            print("  ⚠️  learn_analyze not found — appending helper")
            py = py + HELPER

    if '"confluence_score"' not in py:
        old_ret = '''        return jsonify({
            "symbol": sym,
            "current_price": cur,'''
        new_ret = '''        try:
            _conf = _compute_confluence(mtf)
        except Exception:
            _conf = 0
        try:
            _btc_reg, _ = btc_swing_engine.get_btc_daily_regime() if btc_swing_engine else ("unknown", {})
        except Exception:
            _btc_reg = "unknown"
        return jsonify({
            "confluence_score": _conf,
            "btc_regime": _btc_reg,
            "symbol": sym,
            "current_price": cur,'''
        if old_ret in py:
            py = py.replace(old_ret, new_ret, 1)
            print("  ✅ confluence_score + btc_regime in response")
        else:
            print("  ⚠️  return anchor not found — skipped")

    # Also add btc_regime to attribution resilience block
    if '"btc_regime": _attr_regime' not in py and '"vol_multiplier_btc": get_volatility_multiplier("BTCUSDT")' in py:
        old_res = '"vol_multiplier_btc": get_volatility_multiplier("BTCUSDT"),'
        new_res = '''"vol_multiplier_btc": get_volatility_multiplier("BTCUSDT"),
                "btc_regime": _attr_regime,'''
        py = py.replace(old_res, new_res, 1)
        # add regime calculation before resilience
        if '_attr_regime' not in py.replace('"btc_regime": _attr_regime,', ''):
            old_rz = '        # Resilience snapshot\n        res_status = {}'
            new_rz = '''        # Resilience snapshot
        try:
            _attr_regime, _ = btc_swing_engine.get_btc_daily_regime() if btc_swing_engine else ("unknown", {})
        except Exception:
            _attr_regime = "unknown"
        res_status = {}'''
            if old_rz in py:
                py = py.replace(old_rz, new_rz, 1)
                print("  ✅ btc_regime added to attribution resilience")
            else:
                print("  ⚠️  attribution resilience anchor not found")
        else:
            print("  ✅ btc_regime var already in attribution")

    write(APP_PY, py)

    # ═══════════════════════════════════════════
    # PART 4: app.js — Learn modal improvements
    # ═══════════════════════════════════════════
    print("\n🔧 [4] app.js — Learn modal confluence + downtrend tips")
    js = read(APP_JS)
    if 'confluence-badge' in js and 'downtrend-tips' in js:
        print("  ⏭️  Learn modal improvements already present")
    else:
        backup(APP_JS)
        old_end = '''    `;
}
// === END LEARN ACADEMY ==='''
        new_end = '''    `;
    
    // 🆕 2D-2: Confluence Score badge + Downtrend Tips
    try {
        if (d.confluence_score !== undefined && !container.querySelector('.confluence-badge')) {
            const cs = d.confluence_score;
            const cColor = cs >= 75 ? '#10B981' : cs >= 50 ? '#F59E0B' : '#EF4444';
            const cLabel = cs >= 75 ? 'اجماع قوی' : cs >= 50 ? 'اجماع متوسط' : 'اجماع ضعیف';
            const badge = document.createElement('div');
            badge.className = 'confluence-badge glass-card';
            badge.style.cssText = `border-right:3px solid ${cColor}; margin-bottom:10px; text-align:center;`;
            badge.innerHTML = `<div style="font-size:11px; color:#94A3B8;">🎯 هم‌سویی ۴ تایم‌فریم (Confluence)</div>
                <div style="font-size:22px; font-weight:bold; color:${cColor}; margin:4px 0;">${cs}%</div>
                <div style="font-size:10px; color:${cColor};">${cLabel}</div>`;
            container.insertBefore(badge, container.firstChild);
        }
        if (d.btc_regime === 'down' && !container.querySelector('.downtrend-tips')) {
            const tips = document.createElement('div');
            tips.className = 'downtrend-tips glass-card';
            tips.style.cssText = 'border-right:3px solid #EF4444; background:rgba(239,68,68,0.06); margin-bottom:10px;';
            tips.innerHTML = `<div style="font-weight:bold; color:#EF4444; margin-bottom:8px;">🐻 نکات معامله در رژیم نزولی</div>
                <div style="font-size:12px; color:#CBD5E1; line-height:1.9;">
                    <div>• شکار کف (Wyckoff) نیاز به <b>تسلیم + پایه + BOS</b> دارد</div>
                    <div>• بدون تسلیم کامل، هر خرید خطرناک است</div>
                    <div>• در اسپات فقط با حجم کوچک و SL نزدیک</div>
                    <div>• شورت فقط با تایید قوی و R:R بالا</div>
                    <div>• <b>صبر</b> = بهترین ابزار در این رژیم</div>
                </div>`;
            container.appendChild(tips);
        }
    } catch(e) { console.warn('learn modal extras:', e); }
}
// === END LEARN ACADEMY ==='''
        if old_end in js:
            js = js.replace(old_end, new_end, 1)
            write(APP_JS, js)
            print("  ✅ Learn modal improvements added")
        else:
            print("  ⚠️  Learn modal end anchor not found — skipped")

    # ═══════════════════════════════════════════
    # PART 5: app.py — reversal log price context
    # ═══════════════════════════════════════════
    print("\n🔧 [5] app.py — reversal log price context")
    py = read(APP_PY)
    old_rev = '_log_rev_state(reason, f"⏸ BTC_REVERSAL: {_fa} [{reason}]")'
    new_rev = '_log_rev_state(reason, f"⏸ BTC_REVERSAL: {_fa} [{reason}] @ ${round(cur_price, 0) if cur_price else 0}")'
    if new_rev in py:
        print("  ⏭️  already present")
    elif old_rev in py:
        py = py.replace(old_rev, new_rev, 1)
        write(APP_PY, py)
        print("  ✅ price context added to reversal logs")
    else:
        print("  ⚠️  reversal log anchor not found — skipped")

    print("\n✅ DONE — Phase 2D-Full applied")


if __name__ == "__main__":
    main()
