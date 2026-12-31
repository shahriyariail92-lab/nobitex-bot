#!/usr/bin/env python3
"""apply_2c0_learn.py — Add آکادمی تحلیل card + modal + educational endpoint"""
import os, shutil, re
from datetime import datetime

BASE = '/root/nobitex-bot'
TS = datetime.now().strftime('%Y%m%d_%H%M%S')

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

# ═══════════════════════════════════════════════════════════════════════════
# PART 1 — app.py: add /learn/analyze/<symbol> endpoint
# ═══════════════════════════════════════════════════════════════════════════
print("🔧 [1] app.py — /learn/analyze endpoint")
app_py_p = os.path.join(BASE, 'app.py')
app_py = read(app_py_p)

if "def learn_analyze" in app_py:
    print("  ⏭️  already exists")
else:
    LEARN_BLOCK = '''

# ═══════════════════════════════════════
# 🎓 Learn Academy — Educational Analysis
# ═══════════════════════════════════════
@app.route('/learn/analyze/<symbol>', methods=['GET'])
def learn_analyze(symbol):
    if not SIGNALS_ENGINE_AVAILABLE:
        return jsonify({"error": "signals_engine not loaded"}), 500
    try:
        sym = normalize_symbol(symbol)
        mtf = sig_mtf(sym)
        detail = sig_analyze(sym, "1h")
        if not mtf or not detail:
            return jsonify({"error": "insufficient data"}), 404

        ind = detail.get("indicators", {})
        lv = detail.get("levels", {})
        cur = detail.get("price", 0)
        edu = []

        # RSI
        rsi_v = ind.get("rsi", 50) or 50
        if rsi_v >= 80: rs, rr = "bearish", f"RSI={rsi_v:.1f} — اشباع خرید شدید"
        elif rsi_v >= 70: rs, rr = "bearish", f"RSI={rsi_v:.1f} — اشباع خرید"
        elif rsi_v <= 20: rs, rr = "bullish", f"RSI={rsi_v:.1f} — اشباع فروش شدید"
        elif rsi_v <= 30: rs, rr = "bullish", f"RSI={rsi_v:.1f} — اشباع فروش"
        elif rsi_v > 60: rs, rr = "bullish_weak", f"RSI={rsi_v:.1f} — فشار خرید"
        elif rsi_v < 40: rs, rr = "bearish_weak", f"RSI={rsi_v:.1f} — فشار فروش"
        else: rs, rr = "neutral", f"RSI={rsi_v:.1f} — میانی"
        edu.append({"key":"rsi","title":"⚡ RSI (قدرت نسبی)","value":f"{rsi_v:.1f}","status":rs,"reading":rr,
            "what":"شاخصی ۰ تا ۱۰۰ که نشان می‌دهد قیمت نسبت به ۱۴ کندل اخیر چقدر سریع حرکت کرده. بالای ۷۰ = اشباع خرید، زیر ۳۰ = اشباع فروش.",
            "action":"در روند صعودی، RSI زیر ۳۰ = فرصت خرید. در نزولی، بالای ۷۰ = فرصت فروش.",
            "note":"⚠️ RSI زیر ۳۰ در روند نزولی «خرید فوری» نیست؛ ممکن است ماه‌ها بماند."})

        # EMA
        e9, e21, e50, e200 = ind.get("ema9"), ind.get("ema21"), ind.get("ema50"), ind.get("ema200")
        if e9 and e21 and e50:
            if cur > e9 > e21 > e50: es, er = "bullish", "قیمت > EMA9 > EMA21 > EMA50 — روند کامل صعودی"
            elif cur < e9 < e21 < e50: es, er = "bearish", "قیمت < EMA9 < EMA21 < EMA50 — روند کامل نزولی"
            elif e9 > e21: es, er = "bullish_weak", "EMA9 > EMA21 — کوتاه‌مدت صعودی"
            else: es, er = "bearish_weak", "EMA9 < EMA21 — کوتاه‌مدت نزولی"
        else: es, er = "neutral", "داده کافی نیست"
        edu.append({"key":"ema","title":"📈 EMA (میانگین متحرک وزنی)","value":f"{e9:.2f}" if e9 else "-","status":es,"reading":er,
            "what":"EMA میانگین N کندل اخیر با وزن بیشتر روی کندل‌های تازه. EMA9 سریع، EMA200 تصویر بلندمدت.",
            "action":"قیمت بالای EMA200 = روند بلندمدت صعودی. ترتیب EMA9>21>50 = روند قوی.",
            "note":"در روند صعودی قوی، اصلاح تا EMA21/50 اغلب فرصت خرید است."})

        # MACD
        ml = ind.get("macd_line", 0) or 0
        msig = ind.get("macd_signal", 0) or 0
        if ml > msig and ml > 0: ms, mr = "bullish", "MACD بالای سیگنال و مثبت"
        elif ml > msig: ms, mr = "bullish_weak", "کراس صعودی در حال شکل‌گیری"
        elif ml < msig and ml < 0: ms, mr = "bearish", "MACD زیر سیگنال و منفی"
        else: ms, mr = "bearish_weak", "کراس نزولی جزئی"
        edu.append({"key":"macd","title":"📊 MACD","value":f"{ml:.4f}","status":ms,"reading":mr,
            "what":"MACD تفاوت دو EMA (۱۲ و ۲۶) است. کراس با خط سیگنال، تغییر مومنتوم را نشان می‌دهد.",
            "action":"کراس از پایین به بالا = خرید، برعکس = فروش.",
            "note":"MACD در بازار رِنج سیگنال‌های اشتباه می‌دهد. با ADX ترکیب کن."})

        # ADX
        adx_v = ind.get("adx", 0) or 0
        if adx_v >= 30: axs, axr = "trend_strong", f"ADX={adx_v:.1f} — روند قوی"
        elif adx_v >= 20: axs, axr = "trend_moderate", f"ADX={adx_v:.1f} — روند متوسط"
        else: axs, axr = "range", f"ADX={adx_v:.1f} — بازار رِنج"
        edu.append({"key":"adx","title":"💪 ADX (قدرت روند)","value":f"{adx_v:.1f}","status":axs,"reading":axr,
            "what":"ADX فقط قدرت روند را می‌سنجد، نه جهت آن. بالای ۲۵ = قوی، زیر ۲۰ = بدون روند.",
            "action":"ADX < 20 = استراتژی‌های روندی را جدی نگیر.",
            "note":"جهت را از EMA و Supertrend بخوان، قدرت را از ADX."})

        # Supertrend
        st = ind.get("supertrend")
        if st == 1: sts, str_ = "bullish", "Supertrend صعودی"
        elif st == -1: sts, str_ = "bearish", "Supertrend نزولی"
        else: sts, str_ = "neutral", "نامشخص"
        edu.append({"key":"supertrend","title":"🔄 Supertrend","value":"▲" if st==1 else "▼" if st==-1 else "-","status":sts,"reading":str_,
            "what":"از ATR برای تشخیص روند استفاده می‌کند.",
            "action":"تا Supertrend صعودی = دنبال خرید. نزولی = دنبال فروش.",
            "note":"در بازارهای پرنوسان بهتر کار می‌کند."})

        # Volume
        vr = ind.get("vol_ratio", 1.0) or 1.0
        if vr >= 2.0: vs, vr_ = "explosive", f"حجم {vr:.1f}x — انفجاری"
        elif vr >= 1.3: vs, vr_ = "high", f"حجم {vr:.1f}x — بالا"
        elif vr < 0.5: vs, vr_ = "very_low", f"حجم {vr:.2f}x — مرده"
        else: vs, vr_ = "normal", f"حجم {vr:.2f}x — عادی"
        edu.append({"key":"volume","title":"📊 حجم معاملات","value":f"{vr:.2f}x","status":vs,"reading":vr_,
            "what":"حجم یعنی مقدار معاملات. حرکت قیمت بدون حجم ضعیف است.",
            "action":"شکست معتبر = حجم ≥ ۲x.",
            "note":"حجم تأییدکننده قیمت است."})

        # Bollinger Bands
        bb = ind.get("bb_position", 50) or 50
        if bb >= 95: bbs, bbr = "bearish", f"BB={bb:.1f}% — چسبیده به باند بالا"
        elif bb >= 85: bbs, bbr = "bearish_weak", f"BB={bb:.1f}% — نزدیک بالا"
        elif bb <= 5: bbs, bbr = "bullish", f"BB={bb:.1f}% — چسبیده به پایین"
        elif bb <= 15: bbs, bbr = "bullish_weak", f"BB={bb:.1f}% — نزدیک پایین"
        else: bbs, bbr = "neutral", f"BB={bb:.1f}% — میانه"
        edu.append({"key":"bb","title":"🎯 Bollinger Bands","value":f"{bb:.1f}%","status":bbs,"reading":bbr,
            "what":"سه خط: میانگین و ±۲ انحراف معیار. قیمت ۹۵٪ مواقع داخل باندها می‌ماند.",
            "action":"در روند قوی، چسبیدن به باند بالا ممکن است ادامه یابد.",
            "note":"باندهای باریک (Squeeze) = انفجاری در راه، ولی جهت نامشخص."})

        # Structure
        struct = ind.get("structure", "unknown")
        st_fa = {"uptrend":"صعودی HH/HL","downtrend":"نزولی LH/LL","range":"رِنج","unknown":"نامشخص"}.get(struct, struct)
        st_s = "bullish" if struct=="uptrend" else "bearish" if struct=="downtrend" else "neutral"
        edu.append({"key":"structure","title":"🏗 ساختار بازار","value":st_fa,"status":st_s,"reading":f"ساختار: {st_fa}",
            "what":"الگوی سقف‌ها و کف‌ها. HH+HL=صعودی، LH+LL=نزولی.",
            "action":"صعودی=خرید، نزولی=فروش، رنج=استراتژی بازگشتی.",
            "note":"ساختار مهم‌ترین است — حتی اگر همه اندیکاتورها BUY بدهند، ساختار نزولی یعنی نباید بخرید."})

        # Support / Resistance
        sup = lv.get("support"); res = lv.get("resistance")
        to_r = lv.get("to_resistance_pct"); to_s = lv.get("to_support_pct")
        srr = []
        if sup and to_s is not None: srr.append(f"حمایت ${sup:,.4f} ({to_s:+.2f}%)")
        if res and to_r is not None: srr.append(f"مقاومت ${res:,.4f} ({to_r:+.2f}%)")
        sr_str = " · ".join(srr) if srr else "سطوح نزدیک نیست"
        edu.append({"key":"levels","title":"📍 حمایت/مقاومت","value":f"S:{sup:,.2f}" if sup else "-","status":"neutral","reading":sr_str,
            "what":"حمایت=خریداران فعال. مقاومت=فروشندگان فعال.",
            "action":"نزدیک مقاومت=R:R ضعیف. نزدیک حمایت=R:R خوب.",
            "note":"سطح ۱٪ دورتر = احتمال برگشت بیشتر."})

        # Candle pattern
        pat = ind.get("candle_pattern","none")
        pat_fa = {"bull_engulf":"🔨 پوشای صعودی","bear_engulf":"🔻 پوشای نزولی","hammer":"🔨 چکش","shooting_star":"⭐ ستاره ثاقب","doji":"❓ دوجی","none":"بدون الگو"}.get(pat,pat)
        pat_s = "bullish" if pat in ("bull_engulf","hammer") else "bearish" if pat in ("bear_engulf","shooting_star") else "neutral"
        edu.append({"key":"candle","title":"🕯 الگوی کندلی","value":pat_fa,"status":pat_s,"reading":pat_fa,
            "what":"الگوهای کندلی = روان‌شناسی جمعی بازار.",
            "action":"الگو در ناحیه مهم یا با حجم = معتبر.",
            "note":"یک الگو به‌تنهایی کافی نیست."})

        # Signal reasoning
        reasoning = []
        for r in (detail.get("reasons_bull") or []):
            reasoning.append({"side":"bull","text":r})
        for r in (detail.get("reasons_bear") or []):
            reasoning.append({"side":"bear","text":r})

        # Learning points (dynamic based on current state)
        lp = []
        if adx_v < 20: lp.append("📚 ADX زیر ۲۰ = بازار رِنج؛ استراتژی‌های روندی را جدی نگیر.")
        if rsi_v >= 70: lp.append("📚 RSI بالای ۷۰ در بازار صعودی می‌تواند مدت‌ها بماند — فروش فوری نکن.")
        elif rsi_v <= 30: lp.append("📚 RSI زیر ۳۰ فقط در روند صعودی «فرصت خرید» است.")
        if vr < 0.7: lp.append("📚 حجم پایین = حرکات مشکوک؛ صبر کن تا حجم بیاید.")
        if to_r is not None and to_r < 2: lp.append(f"📚 قیمت فقط {to_r:.1f}% از مقاومت فاصله دارد — R:R ضعیف.")
        if struct == "downtrend" and (mtf.get("overall") or "").startswith("BUY"):
            lp.append("📚 ⚠️ تضاد: ساختار نزولی ولی سیگنال خرید. احتمال تله.")
        if not lp: lp.append("📚 همه چیز عادی است؛ صبر و انضباط بهترین ابزار شماست.")

        # Next steps
        overall = mtf.get("overall", "NEUTRAL")
        if overall.startswith("BUY_STRONG"): ns = "🎯 ستاپ خرید قوی. حجم + تایید کندل = ورود. SL زیر سوئینگ لو."
        elif overall.startswith("BUY"): ns = "🟡 ستاپ خرید ولی نه قوی. منتظر تایید بیشتر یا حجم کم."
        elif overall.startswith("SELL_STRONG"): ns = "🔻 ستاپ فروش قوی. اگر داری، خروج. شورت فقط با SL بالای سوئینگ های."
        elif overall.startswith("SELL"): ns = "🟠 ستاپ فروش ضعیف. اقدام فعال توصیه نمی‌شود."
        else: ns = "⏸ ستاپ خنثی. منتظر بمان. ورود در بی‌جهتی = ضرر کارمزد."

        return jsonify({
            "symbol": sym,
            "current_price": cur,
            "overall": overall,
            "overall_fa": mtf.get("label", "خنثی"),
            "confidence": mtf.get("confidence", 0),
            "net_score": detail.get("net_score", 0),
            "bull_score": detail.get("bull", 0),
            "bear_score": detail.get("bear", 0),
            "indicators": edu,
            "signal_reasoning": reasoning,
            "learning_points": lp,
            "next_steps": ns,
            "levels": {"support": sup, "resistance": res,
                       "suggested_sl": detail.get("suggested_sl"),
                       "suggested_tp1": detail.get("suggested_tp1"),
                       "suggested_tp2": detail.get("suggested_tp2"),
                       "risk_reward": detail.get("risk_reward")},
            "mtf": {
                "s15": (mtf.get("timeframes",{}).get("short_15m") or {}).get("signal","N/A"),
                "s1h": (mtf.get("timeframes",{}).get("medium_1h") or {}).get("signal","N/A"),
                "s4h": (mtf.get("timeframes",{}).get("long_4h") or {}).get("signal","N/A"),
                "s1d": (mtf.get("timeframes",{}).get("macro_1d") or {}).get("signal","N/A"),
            },
        })
    except Exception as e:
        print(f"learn_analyze err: {e}", flush=True)
        return jsonify({"error": str(e)}), 500
# ═══════════════════════════════════════
# Learn Academy END
# ═══════════════════════════════════════

'''
    anchor = "# ================= Bootstrap ================="
    if anchor in app_py:
        backup(app_py_p)
        app_py = app_py.replace(anchor, LEARN_BLOCK + "\n" + anchor, 1)
        write(app_py_p, app_py)
        print("  ✅ inserted before Bootstrap")
    else:
        backup(app_py_p)
        write(app_py_p, app_py + LEARN_BLOCK)
        print("  ⚠️  Bootstrap not found; appended at end")

# ═══════════════════════════════════════════════════════════════════════════
# PART 2 — index.html: add آکادمی تحلیل card + modal
# ═══════════════════════════════════════════════════════════════════════════
print("\n🔧 [2] index.html — آکادمی تحلیل card + modal")
html_p = os.path.join(BASE, 'index.html')
html = read(html_p)

LEARN_CARD_HTML = '''    <!-- 🆕 آکادمی تحلیل -->
    <div class="glass-card" id="learn-academy-card" style="border-right: 3px solid #A78BFA; margin-bottom: 15px;">
      <div style="font-size:14px; color:#A78BFA; font-weight:bold; margin-bottom:8px;">🎓 آکادمی تحلیل — یادگیری گام‌به‌گام</div>
      <p style="font-size:11px; color:#94A3B8; margin-bottom:10px; line-height:1.8;">
        هر ارز را انتخاب کن تا تحلیل کامل با توضیح همه شاخص‌ها، دلیل سیگنال، و نکات آموزشی را ببینی.
      </p>
      <select id="learn-symbol-select" style="width:100%; padding:10px; border-radius:8px; background:#0F172A; color:white; border:1px solid #334155; font-family:Tahoma; margin-bottom:10px;">
        <option value="">— انتخاب ارز —</option>
        <option value="BTCUSDT">BTC/USDT</option>
        <option value="ETHUSDT">ETH/USDT</option>
        <option value="SOLUSDT">SOL/USDT</option>
        <option value="XRPUSDT">XRP/USDT</option>
        <option value="DOGEUSDT">DOGE/USDT</option>
        <option value="ADAUSDT">ADA/USDT</option>
        <option value="AVAXUSDT">AVAX/USDT</option>
        <option value="DOTUSDT">DOT/USDT</option>
        <option value="LINKUSDT">LINK/USDT</option>
        <option value="TRXUSDT">TRX/USDT</option>
      </select>
      <button onclick="if(document.getElementById('learn-symbol-select').value) openLearnModal(document.getElementById('learn-symbol-select').value); else alert('لطفاً یک ارز انتخاب کنید');" class="btn-primary" style="width:100%; background:linear-gradient(90deg,#8B5CF6,#6D28D9);">
        🚀 شروع تحلیل آموزشی
      </button>
    </div>
'''

if 'id="learn-academy-card"' in html:
    print("  ⏭️  card already exists")
else:
    anchor_html = '<div id="crypto-controls">'
    if anchor_html in html:
        backup(html_p)
        html = html.replace(anchor_html, LEARN_CARD_HTML + "\n    " + anchor_html, 1)
        write(html_p, html)
        print("  ✅ card inserted before crypto-controls")
    else:
        print("  ⚠️  crypto-controls not found — card NOT inserted")

LEARN_MODAL_HTML = '''
<!-- ═══════════════════════════════════════════════ -->
<!-- 🆕 مودال آکادمی تحلیل -->
<!-- ═══════════════════════════════════════════════ -->
<div id="learn-modal" style="display:none; position:fixed; top:0; left:0; width:100%; height:100%; background:rgba(0,0,0,0.92); z-index:10000; overflow-y:auto;">
  <div class="container" style="padding: 15px; max-width: 900px;">
    <div class="glass-card" style="margin-top: 20px;">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:15px;">
        <h3 id="learn-modal-title" style="font-size:16px; color:#A78BFA;">🎓 آکادمی تحلیل</h3>
        <button onclick="closeLearnModal()" style="background:none; border:none; color:#94A3B8; font-size:26px; cursor:pointer; line-height:1;">×</button>
      </div>
      <div id="learn-analysis-body">
        <p style="color:#94A3B8; text-align:center;">در حال آماده‌سازی...</p>
      </div>
    </div>
  </div>
</div>
'''

if 'id="learn-modal"' in html:
    print("  ⏭️  modal already exists")
else:
    anchor_nav = '<nav class="bottom-nav">'
    if anchor_nav in html:
        backup(html_p)
        html = html.replace(anchor_nav, LEARN_MODAL_HTML + "\n" + anchor_nav, 1)
        write(html_p, html)
        print("  ✅ modal inserted before bottom-nav")
    else:
        print("  ⚠️  bottom-nav not found — modal NOT inserted")

# ═══════════════════════════════════════════════════════════════════════════
# PART 3 — app.js: add functions + per-card learn button
# ═══════════════════════════════════════════════════════════════════════════
print("\n🔧 [3] app.js — functions + per-card button")
js_p = os.path.join(BASE, 'app.js')
js = read(js_p)

if "// === LEARN ACADEMY ===" in js:
    print("  ⏭️  functions already present")
else:
    LEARN_JS = '''

// === LEARN ACADEMY ===
async function openLearnModal(symbol) {
    const modal = document.getElementById('learn-modal');
    const title = document.getElementById('learn-modal-title');
    const body = document.getElementById('learn-analysis-body');
    if (!modal) return;
    modal.style.display = 'block';
    document.body.style.overflow = 'hidden';
    title.innerText = '🎓 آکادمی تحلیل: ' + symbol.replace('USDT', '') + '/USDT';
    body.innerHTML = '<p style="color:#94A3B8; text-align:center;"><i class="fas fa-spinner fa-spin"></i> در حال تحلیل...</p>';
    try {
        const r = await safeFetch(`${API_URL}/learn/analyze/${symbol}`, {}, 30000);
        const d = await r.json();
        if (d.error) { body.innerHTML = `<p style="color:#EF4444; text-align:center;">خطا: ${d.error}</p>`; return; }
        renderLearnAnalysis(d);
    } catch (e) {
        body.innerHTML = `<p style="color:#EF4444; text-align:center;">خطا: ${e.message}</p>`;
    }
}

function closeLearnModal() {
    document.getElementById('learn-modal').style.display = 'none';
    document.body.style.overflow = '';
}

function renderLearnAnalysis(d) {
    const container = document.getElementById('learn-analysis-body');
    if (!container) return;

    const statusColor = (s) => {
        if (!s) return '#64748B';
        if (s.includes('bearish')) return '#EF4444';
        if (s.includes('bullish')) return '#10B981';
        if (s.includes('explosive')) return '#10B981';
        if (s.includes('high')) return '#10B981';
        if (s.includes('trend_strong')) return '#3B82F6';
        if (s.includes('trend_moderate')) return '#06B6D4';
        if (s.includes('range')) return '#F59E0B';
        if (s.includes('very_low')) return '#EF4444';
        return '#64748B';
    };

    const overall = d.overall || '';
    const oc = overall.startsWith('BUY') ? '#10B981' : overall.startsWith('SELL') ? '#EF4444' : '#64748B';

    let indHtml = '';
    d.indicators.forEach(ind => {
        const c = statusColor(ind.status);
        indHtml += `
        <div class="glass-card" style="border-right:4px solid ${c}; margin-bottom:10px; padding:12px;">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
                <div style="font-weight:bold; color:#E2E8F0; font-size:13px;">${ind.title}</div>
                <div style="font-size:13px; font-weight:bold; color:${c};">${ind.value || '-'}</div>
            </div>
            <div style="font-size:12px; color:#CBD5E1; line-height:1.7; margin-bottom:6px; background:${c}11; padding:6px 8px; border-radius:6px;">
                <b style="color:#94A3B8;">📌 خوانش:</b> ${ind.reading || '-'}
            </div>
            <details style="margin-top:6px;">
                <summary style="cursor:pointer; color:#8B5CF6; font-size:12px; padding:4px 0;">📖 این شاخص چیست و چطور استفاده کنم؟</summary>
                <div style="margin-top:8px; padding:10px; background:rgba(139,92,246,0.08); border-radius:8px; font-size:11px; color:#CBD5E1; line-height:1.9;">
                    <div><b>تعریف:</b> ${ind.what || ''}</div>
                    <div style="margin-top:6px; color:#10B981;"><b>🎯 اقدام:</b> ${ind.action || ''}</div>
                    ${ind.note ? `<div style="margin-top:6px; color:#F59E0B;"><b>💡 نکته طلایی:</b> ${ind.note}</div>` : ''}
                </div>
            </details>
        </div>`;
    });

    let reasonHtml = '';
    if (d.signal_reasoning && d.signal_reasoning.length) {
        reasonHtml = '<div class="glass-card" style="border-right:3px solid #06B6D4;"><div style="font-weight:bold; color:#06B6D4; margin-bottom:8px;">🎯 چرا این سیگنال؟ (تفکیک دلایل)</div>';
        d.signal_reasoning.forEach(b => {
            const c = b.side === 'bull' ? '#10B981' : '#EF4444';
            const icon = b.side === 'bull' ? '✅' : '⚠️';
            reasonHtml += `<div style="font-size:12px; color:${c}; padding:6px 10px; background:${c}11; border-radius:6px; margin-bottom:5px;">${icon} ${b.text}</div>`;
        });
        reasonHtml += '</div>';
    }

    let lpHtml = '';
    if (d.learning_points && d.learning_points.length) {
        lpHtml = '<div class="glass-card" style="border-right:3px solid #8B5CF6; background:rgba(139,92,246,0.05);">';
        lpHtml += '<div style="font-weight:bold; color:#A78BFA; margin-bottom:8px;">📚 نکات یادگیری این لحظه</div>';
        d.learning_points.forEach(p => {
            lpHtml += `<div style="font-size:12px; color:#CBD5E1; line-height:1.9; margin-bottom:5px;">${p}</div>`;
        });
        lpHtml += '</div>';
    }

    let lvHtml = '';
    if (d.levels && (d.levels.support || d.levels.resistance || d.levels.suggested_sl)) {
        lvHtml = '<div class="glass-card" style="border-right:3px solid #F59E0B;"><div style="font-weight:bold; color:#F59E0B; margin-bottom:8px;">📍 سطوح کلیدی</div>';
        if (d.levels.support) lvHtml += `<div style="display:flex; justify-content:space-between; font-size:12px; margin-bottom:4px;"><span>حمایت:</span><span style="color:#10B981;">$${Number(d.levels.support).toLocaleString()}</span></div>`;
        if (d.levels.resistance) lvHtml += `<div style="display:flex; justify-content:space-between; font-size:12px; margin-bottom:4px;"><span>مقاومت:</span><span style="color:#EF4444;">$${Number(d.levels.resistance).toLocaleString()}</span></div>`;
        if (d.levels.suggested_sl) lvHtml += `<div style="display:flex; justify-content:space-between; font-size:12px; margin-bottom:4px;"><span>SL پیشنهادی:</span><span style="color:#EF4444;">$${Number(d.levels.suggested_sl).toLocaleString()}</span></div>`;
        if (d.levels.suggested_tp1) lvHtml += `<div style="display:flex; justify-content:space-between; font-size:12px; margin-bottom:4px;"><span>TP1:</span><span style="color:#10B981;">$${Number(d.levels.suggested_tp1).toLocaleString()}</span></div>`;
        if (d.levels.risk_reward) lvHtml += `<div style="display:flex; justify-content:space-between; font-size:12px;"><span>R:R:</span><span style="color:#3B82F6;">1 : ${d.levels.risk_reward}</span></div>`;
        lvHtml += '</div>';
    }

    let mtfHtml = '';
    if (d.mtf && d.mtf.s15) {
        const color = (s) => (s || '').startsWith('BUY') ? '#10B981' : (s || '').startsWith('SELL') ? '#EF4444' : '#64748B';
        mtfHtml = `<div class="glass-card" style="border-right:3px solid #06B6D4;">
            <div style="font-weight:bold; color:#06B6D4; margin-bottom:8px;">🛰 تحلیل چند تایم‌فریم</div>
            <div style="display:flex; justify-content:space-between; font-size:11px;">
                <span>15m: <b style="color:${color(d.mtf.s15)};">${d.mtf.s15}</b></span>
                <span>1h: <b style="color:${color(d.mtf.s1h)};">${d.mtf.s1h}</b></span>
                <span>4h: <b style="color:${color(d.mtf.s4h)};">${d.mtf.s4h}</b></span>
                <span>1d: <b style="color:${color(d.mtf.s1d)};">${d.mtf.s1d}</b></span>
            </div>
        </div>`;
    }

    container.innerHTML = `
        <div class="glass-card" style="background:${oc}22; border:2px solid ${oc}; text-align:center; margin-bottom:12px;">
            <div style="font-size:11px; color:#94A3B8;">سیگنال تجمیعی</div>
            <div style="font-size:22px; font-weight:bold; color:${oc}; margin:4px 0;">${d.overall_fa || d.overall}</div>
            <div style="font-size:11px; color:#94A3B8;">اطمینان: ${Number(d.confidence || 0).toFixed(0)}% · امتیاز خالص: ${d.net_score}</div>
            <div style="font-size:10px; color:#64748B; margin-top:4px;">امتیاز صعودی: ${d.bull_score} | امتیاز نزولی: ${d.bear_score}</div>
        </div>
        ${lvHtml}
        ${mtfHtml}
        <div style="margin:12px 0 8px 0; font-weight:bold; color:#06B6D4; font-size:13px;">📊 تحلیل کامل هر شاخص (برای جزئیات کلیک کن)</div>
        ${indHtml}
        ${reasonHtml}
        ${lpHtml}
        <div class="glass-card" style="border-right:3px solid #10B981; background:rgba(16,185,129,0.05);">
            <div style="font-weight:bold; color:#10B981; margin-bottom:6px;">🎯 گام بعدی</div>
            <div style="font-size:12px; color:#CBD5E1; line-height:1.9;">${d.next_steps || ''}</div>
        </div>
    `;
}
// === END LEARN ACADEMY ===
'''
    backup(js_p)
    write(js_p, js + LEARN_JS)
    print("  ✅ functions appended")

# Per-card learn button (safe: only if exact pattern exists)
old_btn = "📈 چارت</button>"
new_btn = "📈 چارت</button><button onclick=\"event.stopPropagation(); openLearnModal('${coin.name}USDT')\" style=\"flex:1; padding:6px 4px; font-size:10px; border-radius:6px; border:1px solid #A78BFA; background:rgba(167,139,250,0.15); color:#A78BFA; font-family:Tahoma; cursor:pointer;\">📚 آموزش</button>"
if "openLearnModal('${coin.name}USDT')" in js:
    print("  ⏭️  per-card button already present")
elif old_btn in js:
    js = read(js_p)
    js = js.replace(old_btn, new_btn, 1)
    write(js_p, js)
    print("  ✅ per-card learn button added")
else:
    print("  ⚠️  '📈 چارت</button>' anchor not found — card button skipped (use آکادمی تحلیل card)")

print("\n✅ DONE — Learn Academy applied")
