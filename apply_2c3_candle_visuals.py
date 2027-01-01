#!/usr/bin/env python3
"""apply_2c3_candle_visuals.py — Add real candle SVG chart + visual pattern guide to Learn Academy"""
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
    # ── 1) app.py: improve detect_candle_pattern + add candles to /learn/analyze ──
    print("🔧 [1] app.py — complete pattern detector + last candles")
    py = read(APP_PY)
    if "Phase 2C-3 END" in py:
        print("  ⏭️  already applied")
        return

    backup(APP_PY)

    old_det = '''def detect_candle_pattern(symbol, resolution=15):
    o = get_ohlc_data(symbol, resolution, 5)
    if not o or len(o['close']) < 3:
        return "none"
    opens, highs, lows, closes = o['open'][:-1], o['high'][:-1], o['low'][:-1], o['close'][:-1]
    if len(closes) < 2:
        return "none"
    o1, h1, l1, c1 = opens[-1], highs[-1], lows[-1], closes[-1]
    o2, c2 = opens[-2], closes[-2]
    body1 = abs(c1 - o1)
    rng1 = h1 - l1
    if rng1 == 0:
        return "none"
    lw = min(c1, o1) - l1
    if c2 < o2 and c1 > o1 and c1 > o2 and o1 < c2:
        return "bull_eng"
    if lw > body1 * 2 and body1 / rng1 < 0.4:
        return "hammer"
    if c2 > o2 and c1 < o1 and c1 < o2 and o1 > c2:
        return "bear_eng"
    return "none"'''

    new_det = '''def detect_candle_pattern(symbol, resolution=15):
    o = get_ohlc_data(symbol, resolution, 5)
    if not o or len(o['close']) < 3:
        return "none"
    opens, highs, lows, closes = o['open'][:-1], o['high'][:-1], o['low'][:-1], o['close'][:-1]
    if len(closes) < 2:
        return "none"
    o1, h1, l1, c1 = opens[-1], highs[-1], lows[-1], closes[-1]
    o2, c2 = opens[-2], closes[-2]
    body1 = abs(c1 - o1)
    rng1 = h1 - l1
    if rng1 == 0:
        return "none"
    lw = min(c1, o1) - l1
    uw = h1 - max(c1, o1)
    # پوشای صعودی
    if c2 < o2 and c1 > o1 and c1 > o2 and o1 < c2:
        return "bull_eng"
    # پوشای نزولی
    if c2 > o2 and c1 < o1 and c1 < o2 and o1 > c2:
        return "bear_eng"
    # چکش: بدنه کوچک، سایه پایین بلند، سایه بالا کوچک، ترجیحاً سبز
    if lw > body1 * 2 and uw < body1 * 0.8 and body1 / rng1 < 0.4 and c1 >= o1:
        return "hammer"
    # ستاره ثاقب
    if uw > body1 * 2 and lw < body1 * 0.5 and body1 / rng1 < 0.4 and c1 <= o1:
        return "shooting_star"
    # دوجی
    if body1 / rng1 < 0.1:
        return "doji"
    return "none"'''

    if old_det in py:
        py = py.replace(old_det, new_det, 1)
        print("  ✅ detect_candle_pattern upgraded")
    else:
        print("  ⚠️ detect_candle_pattern anchor not found")

    # add last candles to learn_analyze response
    if '"candles":' not in py:
        old_ret = '''        return jsonify({
            "confluence_score": _conf,
            "btc_regime": _btc_reg,'''
        new_ret = '''        try:
            _o15 = get_ohlc_data(sym, 15, 30)
            _candles = []
            if _o15 and _o15.get("close"):
                for _i in range(max(0, len(_o15["close"]) - 15), len(_o15["close"])):
                    _candles.append({
                        "t": _o15.get("t", [0]*len(_o15["close"]))[_i] if _o15.get("t") else 0,
                        "o": round(_o15["open"][_i], 8),
                        "h": round(_o15["high"][_i], 8),
                        "l": round(_o15["low"][_i], 8),
                        "c": round(_o15["close"][_i], 8),
                    })
        except Exception:
            _candles = []
        return jsonify({
            "candles_15m": _candles,
            "detected_pattern": ind.get("candle_pattern", "none"),
            "confluence_score": _conf,
            "btc_regime": _btc_reg,'''
        if old_ret in py:
            py = py.replace(old_ret, new_ret, 1)
            print("  ✅ candles_15m + detected_pattern added")
        else:
            print("  ⚠️ learn return anchor not found")

    py += "\n# Phase 2C-3 END\n"
    write(APP_PY, py)

    # ── 2) app.js: render SVG candle chart + visual guide in Learn modal ──
    print("\n🔧 [2] app.js — SVG mini chart + pattern guide")
    js = read(APP_JS)
    if "// === CANDLE VISUALS ===" in js:
        print("  ⏭️  already present")
    else:
        backup(APP_JS)
        extra = '''

// === CANDLE VISUALS ===
function renderCandleSvg(candles, detected) {
    if (!candles || !candles.length) return '';
    const W = 360, H = 150, pad = 12;
    const highs = candles.map(c => c.h);
    const lows = candles.map(c => c.l);
    const maxP = Math.max(...highs), minP = Math.min(...lows);
    const range = (maxP - minP) || 1;
    const step = (W - 2 * pad) / candles.length;
    const cw = Math.max(4, step * 0.6);

    const y = p => pad + (maxP - p) / range * (H - 2 * pad);
    let parts = [];
    candles.forEach((c, i) => {
        const cx = pad + i * step + step / 2;
        const up = c.c >= c.o;
        const col = up ? '#10B981' : '#EF4444';
        const bodyTop = y(Math.max(c.o, c.c));
        const bodyBot = y(Math.min(c.o, c.c));
        const bodyH = Math.max(1.5, bodyBot - bodyTop);
        const isLast = i === candles.length - 1;
        parts.push(`<line x1="${cx}" y1="${y(c.h)}" x2="${cx}" y2="${y(c.l)}" stroke="${col}" stroke-width="1"/>`);
        parts.push(`<rect x="${cx - cw/2}" y="${bodyTop}" width="${cw}" height="${bodyH}" fill="${col}" opacity="${isLast ? 1 : 0.85}"/>`);
        if (isLast && detected && detected !== 'none') {
            parts.push(`<circle cx="${cx}" cy="${y(c.h) - 6}" r="3" fill="#A78BFA"/>`);
        }
    });
    return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;background:rgba(15,23,42,0.6);border-radius:10px;">${parts.join('')}</svg>`;
}

function patternGuideHtml(detected) {
    const patterns = [
        { key:'hammer', title:'🔨 چکش (Hammer)', bias:'صعودی', color:'#10B981',
          svg:'<path d="M50 15 v25" stroke="#CBD5E1"/><rect x="42" y="25" width="16" height="14" fill="#10B981"/><path d="M50 39 v30" stroke="#10B981" stroke-width="2"/>',
          desc:'سایه پایین بلند ≥ ۲× بدنه؛ در حمایت = احتمال برگشت صعودی. SL زیر سایه پایین.' },
        { key:'bull_eng', title:'🟢 پوشای صعودی (Bullish Engulfing)', bias:'صعودی', color:'#10B981',
          svg:'<rect x="28" y="35" width="16" height="30" fill="#EF4444"/><rect x="54" y="25" width="18" height="55" fill="#10B981"/>',
          desc:'کندل سبز دوم کل بدنه کندل قرمز اول را بلعید. ورود: شکست سقف کندل دوم.' },
        { key:'bear_eng', title:'🔴 پوشای نزولی (Bearish Engulfing)', bias:'نزولی', color:'#EF4444',
          svg:'<rect x="28" y="25" width="16" height="30" fill="#10B981"/><rect x="54" y="30" width="18" height="55" fill="#EF4444"/>',
          desc:'کندل قرمز دوم بدنه سبز اول را بلعید؛ در مقاومت = هشدار ریزش/خروج.' },
        { key:'shooting_star', title:'⭐ ستاره ثاقب (Shooting Star)', bias:'نزولی', color:'#EF4444',
          svg:'<path d="M50 15 v30" stroke="#EF4444" stroke-width="2"/><rect x="42" y="45" width="16" height="10" fill="#EF4444"/><path d="M50 55 v8" stroke="#CBD5E1"/>',
          desc:'سایه بالای بلند ≥ ۲× بدنه؛ در مقاومت = رد شدن قیمت و احتمال نزول.' },
        { key:'doji', title:'❓ دوجی (Doji)', bias:'خنثی', color:'#F59E0B',
          svg:'<path d="M50 15 v70" stroke="#CBD5E1"/><line x1="35" y1="50" x2="65" y2="50" stroke="#F59E0B" stroke-width="2"/>',
          desc:'بدنه تقریباً صفر؛ بی‌تصمیمی. فقط با تأیید کندل بعدی معامله شود.' }
    ];
    let cards = patterns.map(p => {
        const active = detected === p.key;
        return `<div style="flex:1;min-width:150px;padding:10px;border-radius:10px;border:1.5px solid ${active ? p.color : '#334155'};background:${active ? p.color + '18' : 'rgba(15,23,42,0.5)'};">
            <div style="font-size:12px;font-weight:bold;color:${p.color};">${p.title} ${active ? ' ✅ شناسایی شد' : ''}</div>
            <svg viewBox="0 0 100 100" style="width:100%;max-width:110px;height:100px;display:block;margin:6px auto;">${p.svg}</svg>
            <div style="font-size:10px;color:#CBD5E1;line-height:1.7;">${p.desc}</div>
        </div>`;
    }).join('');
    return `<div class="glass-card" style="border-right:3px solid #F59E0B;">
        <div style="font-size:13px;font-weight:bold;color:#F59E0B;margin-bottom:8px;">🕯 راهنمای بصری الگوهای کندلی (تایم‌فریم ۱۵ دقیقه)</div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">${cards}</div>
    </div>`;
}
// === END CANDLE VISUALS ===
'''
        js += extra
        write(APP_JS, js)
        print("  ✅ JS appended")

        # hook into renderLearnAnalysis: insert candle chart + guide after summary
        js2 = read(APP_JS)
        if 'renderCandleSvg(' not in js2.split('// === CANDLE VISUALS ===')[0]:
            hook = '''        ${d.candles_15m ? `<div class="glass-card" style="border-right:3px solid #06B6D4;"><div style="font-size:12px;color:#06B6D4;font-weight:bold;margin-bottom:6px;">🕯 کندل‌های واقعی ۱۵ دقیقه (آخرین ${d.candles_15m.length} کندل)</div>${renderCandleSvg(d.candles_15m, d.detected_pattern)}<div style="font-size:10px;color:#94A3B8;margin-top:6px;">الگوی شناسایی‌شده روی آخرین کندل: <b>${d.detected_pattern || 'none'}</b></div></div>` : ''}
        ${patternGuideHtml(d.detected_pattern)}'''
            target = '        ${lvHtml}'
            if target in js2:
                js2 = js2.replace(target, hook + "\n" + target, 1)
                write(APP_JS, js2)
                print("  ✅ candle chart + guide hooked into modal")
            else:
                print("  ⚠️ modal hook anchor not found")

    print("\n✅ DONE — Phase 2C-3 applied")

if __name__ == "__main__":
    main()
