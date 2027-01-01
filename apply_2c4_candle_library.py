#!/usr/bin/env python3
"""apply_2c4_candle_library.py — Phase 2C-4: 25 Professional Candlestick Patterns"""
import os, shutil
from datetime import datetime

BASE = '/root/nobitex-bot'
TS = datetime.now().strftime('%Y%m%d_%H%M%S')
CANDLE_MOD = f'{BASE}/candle_patterns.py'
APP_PY = f'{BASE}/app.py'
APP_JS = f'{BASE}/app.js'


def backup(p):
    if os.path.exists(p):
        b = f"{p}.bak_{TS}"
        shutil.copy2(p, b)
        print(f"  💾 {os.path.basename(b)}")


# ═══════════════════════════════════════════
# candle_patterns.py — 25 Professional Patterns
# ═══════════════════════════════════════════
CANDLE_MODULE = '''"""
candle_patterns.py — Professional Candlestick Pattern Library (25 patterns)
===========================================================================
Used by professional traders. Covers reversal, continuation, and indecision.
"""


def _body(o, c):
    return abs(c - o)


def _rng(h, l):
    return h - l


def _uw(o, h, c):
    return h - max(o, c)


def _lw(o, l, c):
    return min(o, c) - l


def detect_all(o, h, l, c):
    """
    Detect all patterns on the last candles.
    o, h, l, c: lists (most recent at end). Need >= 3 candles.
    Returns: {pattern_key: {confidence: 0..1, bias: 'bullish'|'bearish'|'neutral'}}
    """
    n = len(c)
    if n < 3:
        return {}

    o1, h1, l1, c1 = o[-1], h[-1], l[-1], c[-1]
    o2, h2, l2, c2 = o[-2], h[-2], l[-2], c[-2]
    o3, h3, l3, c3 = o[-3], h[-3], l[-3], c[-3]

    b1, b2, b3 = _body(o1, c1), _body(o2, c2), _body(o3, c3)
    r1, r2, r3 = _rng(h1, l1), _rng(h2, l2), _rng(h3, l3)
    u1, lw1 = _uw(o1, h1, c1), _lw(o1, l1, c1)

    if r1 <= 0 or r2 <= 0:
        return {}

    p = {}

    # ─── DOJI FAMILY ───
    if b1 / r1 < 0.1:
        p["doji"] = {"confidence": 0.5, "bias": "neutral"}
        if lw1 > r1 * 0.6 and u1 < r1 * 0.1:
            p["dragonfly_doji"] = {"confidence": 0.7, "bias": "bullish"}
        if u1 > r1 * 0.6 and lw1 < r1 * 0.1:
            p["gravestone_doji"] = {"confidence": 0.7, "bias": "bearish"}

    # ─── SINGLE CANDLE ───
    if lw1 > b1 * 2 and u1 < b1 * 0.8 and b1 / r1 < 0.4 and c1 >= o1:
        p["hammer"] = {"confidence": 0.75, "bias": "bullish"}
    if u1 > b1 * 2 and lw1 < b1 * 0.5 and b1 / r1 < 0.4 and c1 >= o1:
        p["inverted_hammer"] = {"confidence": 0.65, "bias": "bullish"}
    if lw1 > b1 * 2 and u1 < b1 * 0.8 and b1 / r1 < 0.4 and c1 < o1:
        p["hanging_man"] = {"confidence": 0.65, "bias": "bearish"}
    if u1 > b1 * 2 and lw1 < b1 * 0.5 and b1 / r1 < 0.4 and c1 <= o1:
        p["shooting_star"] = {"confidence": 0.75, "bias": "bearish"}
    if b1 / r1 > 0.9 and c1 > o1:
        p["bullish_marubozu"] = {"confidence": 0.8, "bias": "bullish"}
    if b1 / r1 > 0.9 and c1 < o1:
        p["bearish_marubozu"] = {"confidence": 0.8, "bias": "bearish"}
    if 0.1 <= b1 / r1 < 0.3 and u1 > b1 and lw1 > b1:
        p["spinning_top"] = {"confidence": 0.5, "bias": "neutral"}

    # ─── TWO CANDLE ───
    if c2 < o2 and c1 > o1 and c1 > o2 and o1 < c2 and b1 > b2:
        p["bull_eng"] = {"confidence": 0.8, "bias": "bullish"}
    if c2 > o2 and c1 < o1 and c1 < o2 and o1 > c2 and b1 > b2:
        p["bear_eng"] = {"confidence": 0.8, "bias": "bearish"}
    if c2 < o2 and c1 > o1 and o1 > c2 and c1 < o2 and b1 < b2 * 0.6:
        p["bull_harami"] = {"confidence": 0.65, "bias": "bullish"}
    if c2 > o2 and c1 < o1 and o1 < c2 and c1 > o2 and b1 < b2 * 0.6:
        p["bear_harami"] = {"confidence": 0.65, "bias": "bearish"}
    if c2 < o2 and c1 > o1 and o1 < c2 and c1 > (o2 + c2) / 2 and c1 < o2:
        p["piercing"] = {"confidence": 0.7, "bias": "bullish"}
    if c2 > o2 and c1 < o1 and o1 > c2 and c1 < (o2 + c2) / 2 and c1 > o2:
        p["dark_cloud"] = {"confidence": 0.7, "bias": "bearish"}
    if h1 < h2 and l1 > l2:
        p["inside_bar"] = {"confidence": 0.6, "bias": "neutral"}
    if abs(l1 - l2) / max(l2, 1e-9) < 0.003 and c2 < o2 and c1 > o1:
        p["tweezer_bottom"] = {"confidence": 0.65, "bias": "bullish"}
    if abs(h1 - h2) / max(h2, 1e-9) < 0.003 and c2 > o2 and c1 < o1:
        p["tweezer_top"] = {"confidence": 0.65, "bias": "bearish"}

    # ─── THREE CANDLE ───
    if c3 < o3 and b3 > r3 * 0.4 and b2 < b3 * 0.5 and c1 > o1 and b1 > r1 * 0.4 and c1 > (o3 + c3) / 2:
        p["morning_star"] = {"confidence": 0.85, "bias": "bullish"}
    if c3 > o3 and b3 > r3 * 0.4 and b2 < b3 * 0.5 and c1 < o1 and b1 > r1 * 0.4 and c1 < (o3 + c3) / 2:
        p["evening_star"] = {"confidence": 0.85, "bias": "bearish"}
    if c3 < o3 and c2 > o2 and o2 > c3 and c2 < o3 and b2 < b3 * 0.6 and c1 > o1 and c1 > c2:
        p["three_inside_up"] = {"confidence": 0.8, "bias": "bullish"}
    if c3 > o3 and c2 < o2 and o2 < c3 and c2 > o3 and b2 < b3 * 0.6 and c1 < o1 and c1 < c2:
        p["three_inside_down"] = {"confidence": 0.8, "bias": "bearish"}
    if c1 > o1 and c2 > o2 and c3 > o3 and c1 > c2 > c3 and b1 > r1 * 0.6 and b2 > r2 * 0.6 and b3 > r3 * 0.6 and o1 > o2 and o2 > o3:
        p["three_white_soldiers"] = {"confidence": 0.85, "bias": "bullish"}
    if c1 < o1 and c2 < o2 and c3 < o3 and c1 < c2 < c3 and b1 > r1 * 0.6 and b2 > r2 * 0.6 and b3 > r3 * 0.6 and o1 < o2 and o2 < o3:
        p["three_black_crows"] = {"confidence": 0.85, "bias": "bearish"}

    return p


def detect_primary(o, h, l, c):
    patterns = detect_all(o, h, l, c)
    if not patterns:
        return "none", {}
    best = max(patterns.items(), key=lambda x: x[1]["confidence"])
    return best[0], patterns
'''


# ═══════════════════════════════════════════
# JS pattern library (25 patterns with SVG)
# ═══════════════════════════════════════════
JS_LIBRARY = r'''

// === PATTERN LIBRARY V2 (25 professional patterns) ===
const CANDLE_PATTERNS_LIBRARY = [
    // ─── REVERSAL BULLISH ───
    {key:'hammer',name:'چکش',en:'Hammer',cat:'reversal_bull',
     svg:'<svg viewBox="0 0 100 120"><line x1="50" y1="30" x2="50" y2="100" stroke="#CBD5E1" stroke-width="1.5"/><rect x="42" y="30" width="16" height="14" fill="#10B981"/></svg>',
     desc:'سایه پایین بلند ≥ ۲× بدنه در حمایت = برگشت صعودی. SL زیر سایه پایین.'},
    {key:'inverted_hammer',name:'چکش معکوس',en:'Inverted Hammer',cat:'reversal_bull',
     svg:'<svg viewBox="0 0 100 120"><line x1="50" y1="20" x2="50" y2="90" stroke="#CBD5E1" stroke-width="1.5"/><rect x="42" y="76" width="16" height="14" fill="#10B981"/></svg>',
     desc:'سایه بالای بلند در کف = فشار خرید در حال شکل‌گیری.'},
    {key:'bull_eng',name:'پوشای صعودی',en:'Bullish Engulfing',cat:'reversal_bull',
     svg:'<svg viewBox="0 0 100 120"><line x1="30" y1="50" x2="30" y2="90" stroke="#CBD5E1"/><rect x="22" y="55" width="16" height="30" fill="#EF4444"/><line x1="65" y1="30" x2="65" y2="105" stroke="#CBD5E1"/><rect x="57" y="30" width="16" height="65" fill="#10B981"/></svg>',
     desc:'کندل سبز دوم کل بدنه قرمز اول را بلعید. ورود: شکست سقف کندل دوم.'},
    {key:'bull_harami',name:'هارامی صعودی',en:'Bullish Harami',cat:'reversal_bull',
     svg:'<svg viewBox="0 0 100 120"><line x1="35" y1="20" x2="35" y2="100" stroke="#CBD5E1"/><rect x="25" y="25" width="20" height="75" fill="#EF4444"/><line x1="70" y1="55" x2="70" y2="90" stroke="#CBD5E1"/><rect x="62" y="60" width="16" height="30" fill="#10B981"/></svg>',
     desc:'کندل سبز کوچک داخل بدنه قرمز بزرگ = کاهش فشار فروش.'},
    {key:'piercing',name:'خط نافذ',en:'Piercing Line',cat:'reversal_bull',
     svg:'<svg viewBox="0 0 100 120"><line x1="30" y1="25" x2="30" y2="95" stroke="#CBD5E1"/><rect x="22" y="30" width="16" height="50" fill="#EF4444"/><line x1="65" y1="40" x2="65" y2="100" stroke="#CBD5E1"/><rect x="57" y="50" width="16" height="45" fill="#10B981"/></svg>',
     desc:'کندل سبز زیر Close قبلی باز و بالای ۵۰٪ بدنه قرمز بسته شد.'},
    {key:'morning_star',name:'ستاره صبح',en:'Morning Star',cat:'reversal_bull',
     svg:'<svg viewBox="0 0 100 120"><line x1="20" y1="25" x2="20" y2="95" stroke="#CBD5E1"/><rect x="12" y="35" width="16" height="50" fill="#EF4444"/><line x1="50" y1="80" x2="50" y2="100" stroke="#CBD5E1"/><rect x="44" y="85" width="12" height="10" fill="#CBD5E1"/><line x1="80" y1="20" x2="80" y2="90" stroke="#CBD5E1"/><rect x="72" y="30" width="16" height="50" fill="#10B981"/></svg>',
     desc:'۳ کندل: قرمز بزرگ، دوجی/کوچک در کف، سبز بزرگ. برگشت قوی.'},
    {key:'dragonfly_doji',name:'دوجی سنجاقک',en:'Dragonfly Doji',cat:'reversal_bull',
     svg:'<svg viewBox="0 0 100 120"><line x1="50" y1="35" x2="50" y2="100" stroke="#CBD5E1" stroke-width="1.5"/><line x1="30" y1="35" x2="70" y2="35" stroke="#10B981" stroke-width="3"/></svg>',
     desc:'بدنه صفر + سایه پایین بلند = خریداران کنترل را گرفتند.'},
    {key:'tweezer_bottom',name:'ته موچین',en:'Tweezer Bottom',cat:'reversal_bull',
     svg:'<svg viewBox="0 0 100 120"><line x1="30" y1="40" x2="30" y2="100" stroke="#CBD5E1"/><rect x="22" y="45" width="16" height="30" fill="#EF4444"/><line x1="68" y1="40" x2="68" y2="100" stroke="#CBD5E1"/><rect x="60" y="45" width="16" height="30" fill="#10B981"/></svg>',
     desc:'دو کندل با کف یکسان = حمایت قوی در آن سطح.'},
    {key:'three_inside_up',name:'سه داخل صعودی',en:'Three Inside Up',cat:'reversal_bull',
     svg:'<svg viewBox="0 0 100 120"><line x1="18" y1="20" x2="18" y2="100" stroke="#CBD5E1"/><rect x="10" y="25" width="16" height="70" fill="#EF4444"/><line x1="50" y1="55" x2="50" y2="95" stroke="#CBD5E1"/><rect x="42" y="60" width="16" height="30" fill="#10B981"/><line x1="82" y1="25" x2="82" y2="70" stroke="#CBD5E1"/><rect x="74" y="30" width="16" height="35" fill="#10B981"/></svg>',
     desc:'هارامی صعودی + کندل سوم بالای Close دوم = تأیید قوی.'},

    // ─── REVERSAL BEARISH ───
    {key:'hanging_man',name:'مرد آویزان',en:'Hanging Man',cat:'reversal_bear',
     svg:'<svg viewBox="0 0 100 120"><line x1="50" y1="30" x2="50" y2="100" stroke="#CBD5E1" stroke-width="1.5"/><rect x="42" y="30" width="16" height="14" fill="#EF4444"/></svg>',
     desc:'شبیه چکش ولی در سقف. سیگنال ضعف روند صعودی.'},
    {key:'shooting_star',name:'ستاره ثاقب',en:'Shooting Star',cat:'reversal_bear',
     svg:'<svg viewBox="0 0 100 120"><line x1="50" y1="20" x2="50" y2="90" stroke="#CBD5E1" stroke-width="1.5"/><rect x="42" y="76" width="16" height="14" fill="#EF4444"/></svg>',
     desc:'سایه بالای بلند در مقاومت = فروشندگان قیمت را برگرداندند.'},
    {key:'bear_eng',name:'پوشای نزولی',en:'Bearish Engulfing',cat:'reversal_bear',
     svg:'<svg viewBox="0 0 100 120"><line x1="30" y1="30" x2="30" y2="70" stroke="#CBD5E1"/><rect x="22" y="35" width="16" height="30" fill="#10B981"/><line x1="65" y1="15" x2="65" y2="90" stroke="#CBD5E1"/><rect x="57" y="25" width="16" height="65" fill="#EF4444"/></svg>',
     desc:'کندل قرمز دوم کل بدنه سبز اول را بلعید. هشدار ریزش.'},
    {key:'bear_harami',name:'هارامی نزولی',en:'Bearish Harami',cat:'reversal_bear',
     svg:'<svg viewBox="0 0 100 120"><line x1="35" y1="20" x2="35" y2="100" stroke="#CBD5E1"/><rect x="25" y="25" width="20" height="75" fill="#10B981"/><line x1="70" y1="55" x2="70" y2="90" stroke="#CBD5E1"/><rect x="62" y="60" width="16" height="30" fill="#EF4444"/></svg>',
     desc:'کندل قرمز کوچک داخل بدنه سبز بزرگ = کاهش قدرت خرید.'},
    {key:'dark_cloud',name:'ابر سیاه',en:'Dark Cloud Cover',cat:'reversal_bear',
     svg:'<svg viewBox="0 0 100 120"><line x1="30" y1="25" x2="30" y2="95" stroke="#CBD5E1"/><rect x="22" y="30" width="16" height="50" fill="#10B981"/><line x1="65" y1="20" x2="65" y2="80" stroke="#CBD5E1"/><rect x="57" y="25" width="16" height="35" fill="#EF4444"/></svg>',
     desc:'کندل قرمز بالای Close قبلی باز و زیر ۵۰٪ بدنه سبز بسته شد.'},
    {key:'evening_star',name:'ستاره غروب',en:'Evening Star',cat:'reversal_bear',
     svg:'<svg viewBox="0 0 100 120"><line x1="20" y1="25" x2="20" y2="95" stroke="#CBD5E1"/><rect x="12" y="35" width="16" height="50" fill="#10B981"/><line x1="50" y1="20" x2="50" y2="40" stroke="#CBD5E1"/><rect x="44" y="25" width="12" height="10" fill="#CBD5E1"/><line x1="80" y1="30" x2="80" y2="100" stroke="#CBD5E1"/><rect x="72" y="40" width="16" height="50" fill="#EF4444"/></svg>',
     desc:'۳ کندل: سبز بزرگ، دوجی در سقف، قرمز بزرگ. برگشت قوی.'},
    {key:'gravestone_doji',name:'دوجی سنگ قبر',en:'Gravestone Doji',cat:'reversal_bear',
     svg:'<svg viewBox="0 0 100 120"><line x1="50" y1="20" x2="50" y2="75" stroke="#CBD5E1" stroke-width="1.5"/><line x1="30" y1="75" x2="70" y2="75" stroke="#EF4444" stroke-width="3"/></svg>',
     desc:'بدنه صفر + سایه بالای بلند = فروشندگان کنترل را گرفتند.'},
    {key:'tweezer_top',name:'سقف موچین',en:'Tweezer Top',cat:'reversal_bear',
     svg:'<svg viewBox="0 0 100 120"><line x1="30" y1="20" x2="30" y2="80" stroke="#CBD5E1"/><rect x="22" y="45" width="16" height="30" fill="#10B981"/><line x1="68" y1="20" x2="68" y2="80" stroke="#CBD5E1"/><rect x="60" y="45" width="16" height="30" fill="#EF4444"/></svg>',
     desc:'دو کندل با سقف یکسان = مقاومت قوی در آن سطح.'},
    {key:'three_inside_down',name:'سه داخل نزولی',en:'Three Inside Down',cat:'reversal_bear',
     svg:'<svg viewBox="0 0 100 120"><line x1="18" y1="20" x2="18" y2="100" stroke="#CBD5E1"/><rect x="10" y="25" width="16" height="70" fill="#10B981"/><line x1="50" y1="55" x2="50" y2="95" stroke="#CBD5E1"/><rect x="42" y="60" width="16" height="30" fill="#EF4444"/><line x1="82" y1="30" x2="82" y2="80" stroke="#CBD5E1"/><rect x="74" y="45" width="16" height="35" fill="#EF4444"/></svg>',
     desc:'هارامی نزولی + کندل سوم زیر Close دوم = تأیید قوی.'},

    // ─── CONTINUATION ───
    {key:'three_white_soldiers',name:'سه سرباز سفید',en:'Three White Soldiers',cat:'continuation',
     svg:'<svg viewBox="0 0 100 120"><line x1="20" y1="60" x2="20" y2="105" stroke="#CBD5E1"/><rect x="12" y="65" width="16" height="35" fill="#10B981"/><line x1="50" y1="40" x2="50" y2="85" stroke="#CBD5E1"/><rect x="42" y="45" width="16" height="35" fill="#10B981"/><line x1="80" y1="20" x2="80" y2="65" stroke="#CBD5E1"/><rect x="72" y="25" width="16" height="35" fill="#10B981"/></svg>',
     desc:'۳ کندل سبز صعودی با بدنه قوی. ادامه روند صعودی.'},
    {key:'three_black_crows',name:'سه کلاغ سیاه',en:'Three Black Crows',cat:'continuation',
     svg:'<svg viewBox="0 0 100 120"><line x1="20" y1="20" x2="20" y2="60" stroke="#CBD5E1"/><rect x="12" y="25" width="16" height="30" fill="#EF4444"/><line x1="50" y1="40" x2="50" y2="80" stroke="#CBD5E1"/><rect x="42" y="45" width="16" height="30" fill="#EF4444"/><line x1="80" y1="60" x2="80" y2="100" stroke="#CBD5E1"/><rect x="72" y="65" width="16" height="30" fill="#EF4444"/></svg>',
     desc:'۳ کندل قرمز نزولی با بدنه قوی. ادامه روند نزولی.'},

    // ─── INDECISION / STRENGTH ───
    {key:'doji',name:'دوجی',en:'Doji',cat:'indecision',
     svg:'<svg viewBox="0 0 100 120"><line x1="50" y1="20" x2="50" y2="100" stroke="#CBD5E1" stroke-width="1.5"/><line x1="30" y1="60" x2="70" y2="60" stroke="#F59E0B" stroke-width="3"/></svg>',
     desc:'بدنه تقریباً صفر. فقط با تأیید کندل بعدی معامله شود.'},
    {key:'spinning_top',name:'فرفره',en:'Spinning Top',cat:'indecision',
     svg:'<svg viewBox="0 0 100 120"><line x1="50" y1="20" x2="50" y2="100" stroke="#CBD5E1" stroke-width="1.5"/><rect x="42" y="55" width="16" height="10" fill="#F59E0B"/></svg>',
     desc:'بدنه کوچک + سایه هر دو طرف = تعادل خریدار و فروشنده.'},
    {key:'inside_bar',name:'کندل داخلی',en:'Inside Bar',cat:'indecision',
     svg:'<svg viewBox="0 0 100 120"><line x1="30" y1="20" x2="30" y2="105" stroke="#CBD5E1" stroke-width="1.5"/><rect x="22" y="25" width="16" height="70" fill="#3B82F6"/><line x1="68" y1="45" x2="68" y2="85" stroke="#CBD5E1"/><rect x="60" y="50" width="16" height="30" fill="#10B981"/></svg>',
     desc:'کندل دوم کاملاً داخل رنج کندل اول. کاهش نوسان = آماده انفجار.'},
    {key:'bullish_marubozu',name:'ماروبوزو صعودی',en:'Bullish Marubozu',cat:'indecision',
     svg:'<svg viewBox="0 0 100 120"><rect x="42" y="20" width="16" height="80" fill="#10B981"/></svg>',
     desc:'بدنه کامل بدون سایه = قدرت خرید کامل.'},
    {key:'bearish_marubozu',name:'ماروبوزو نزولی',en:'Bearish Marubozu',cat:'indecision',
     svg:'<svg viewBox="0 0 100 120"><rect x="42" y="20" width="16" height="80" fill="#EF4444"/></svg>',
     desc:'بدنه کامل بدون سایه = قدرت فروش کامل.'}
];

function patternLibraryHtml(detected_primary, patterns_all) {
    patterns_all = patterns_all || {};
    const detected_set = new Set(Object.keys(patterns_all).filter(k => patterns_all[k]));

    const cats = {
        reversal_bull: {title:'🟢 بازگشت صعودی',color:'#10B981',items:[]},
        reversal_bear: {title:'🔴 بازگشت نزولی',color:'#EF4444',items:[]},
        continuation:  {title:'🔄 ادامه‌دهنده',color:'#3B82F6',items:[]},
        indecision:    {title:'⏸ بی‌تصمیمی / قدرت',color:'#F59E0B',items:[]}
    };
    CANDLE_PATTERNS_LIBRARY.forEach(p => { if (cats[p.cat]) cats[p.cat].items.push(p); });

    let html = '<div class="glass-card" style="border-right:3px solid #F59E0B;">';
    html += '<div style="font-size:13px;font-weight:bold;color:#F59E0B;margin-bottom:10px;">🕯 کتابخانه ۲۵ الگوی حرفه‌ای کندلی (تایم‌فریم ۱۵ دقیقه)</div>';

    if (detected_set.size > 0) {
        html += '<div style="margin-bottom:10px;padding:8px;background:rgba(16,185,129,0.15);border-radius:8px;font-size:11px;color:#10B981;">✅ ' + detected_set.size + ' الگو در آخرین کندل‌ها شناسایی شد</div>';
    } else {
        html += '<div style="margin-bottom:10px;padding:8px;background:rgba(100,116,139,0.2);border-radius:8px;font-size:11px;color:#94A3B8;">هیچ الگوی شناخته‌شده‌ای در آخرین کندل‌ها دیده نمی‌شود</div>';
    }

    Object.entries(cats).forEach(([k, cat]) => {
        if (cat.items.length === 0) return;
        html += '<div style="margin-bottom:12px;">';
        html += '<div style="font-size:12px;font-weight:bold;color:' + cat.color + ';margin-bottom:8px;">' + cat.title + '</div>';
        html += '<div style="display:flex;gap:8px;flex-wrap:wrap;">';
        cat.items.forEach(p => {
            const is_det = detected_set.has(p.key);
            const conf = is_det ? Math.round((patterns_all[p.key].confidence || 0) * 100) : 0;
            const bcol = is_det ? cat.color : '#334155';
            const bg = is_det ? cat.color + '18' : 'rgba(15,23,42,0.5)';
            const op = is_det ? '1' : '0.65';
            html += '<div style="flex:1;min-width:130px;max-width:170px;padding:8px;border-radius:10px;border:1.5px solid ' + bcol + ';background:' + bg + ';opacity:' + op + ';">';
            html += '<div style="font-size:11px;font-weight:bold;color:' + cat.color + ';">' + p.name + (is_det ? ' <span style="color:#10B981;">✅ ' + conf + '%</span>' : '') + '</div>';
            html += '<div style="font-size:9px;color:#94A3B8;margin-bottom:2px;">' + p.en + '</div>';
            html += '<div style="height:78px;display:flex;align-items:center;justify-content:center;margin:2px 0;">' + p.svg + '</div>';
            html += '<div style="font-size:10px;color:#CBD5E1;line-height:1.6;">' + p.desc + '</div>';
            html += '</div>';
        });
        html += '</div></div>';
    });

    html += '</div>';
    return html;
}
// === END PATTERN LIBRARY V2 ===
'''


def main():
    print("🔧 [1] Creating candle_patterns.py ...")
    if os.path.exists(CANDLE_MOD) and 'detect_all' in open(CANDLE_MOD, encoding='utf-8').read():
        print("  ⏭️  candle_patterns.py already exists")
    else:
        backup(CANDLE_MOD)
        with open(CANDLE_MOD, 'w', encoding='utf-8') as f:
            f.write(CANDLE_MODULE)
        print("  ✅ candle_patterns.py created (25 patterns)")

    # ─── PATCH app.py ───
    print("\n🔧 [2] Patching app.py ...")
    with open(APP_PY, 'r', encoding='utf-8') as f:
        app_py = f.read()

    if 'detected_pattern_15m' in app_py:
        print("  ⏭️  app.py already patched")
    else:
        backup(APP_PY)
        old_ret = '''        return jsonify({
            "candles_15m": _candles,'''
        new_ret = '''        # 2C-4: full pattern library on 15m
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
            print(f"2c4 patterns err: {_e}", flush=True)
        return jsonify({
            "candles_15m": _candles,
            "patterns_all_15m": _2024_patterns_all,
            "detected_pattern_15m": _2024_primary,'''
        if old_ret in app_py:
            app_py = app_py.replace(old_ret, new_ret, 1)
            with open(APP_PY, 'w', encoding='utf-8') as f:
                f.write(app_py)
            print("  ✅ app.py patched (patterns_all_15m + detected_pattern_15m)")
        else:
            print("  ❌ app.py anchor not found — /learn/analyze return not matched")
            raise SystemExit(1)

    # ─── PATCH app.js ───
    print("\n🔧 [3] Patching app.js ...")
    with open(APP_JS, 'r', encoding='utf-8') as f:
        app_js = f.read()

    if 'PATTERN_LIBRARY_V2' in app_js:
        print("  ⏭️  app.js already patched")
    else:
        backup(APP_JS)
        old_call = '${patternGuideHtml(d.detected_pattern)}'
        new_call = '${patternLibraryHtml(d.detected_pattern_15m, d.patterns_all_15m)}'
        if old_call in app_js:
            app_js = app_js.replace(old_call, new_call, 1)
            app_js = app_js + JS_LIBRARY
            with open(APP_JS, 'w', encoding='utf-8') as f:
                f.write(app_js)
            print("  ✅ app.js patched (25-pattern library + modal hook)")
        else:
            print("  ⚠️  call site not found; appending library anyway")
            app_js = app_js + JS_LIBRARY
            with open(APP_JS, 'w', encoding='utf-8') as f:
                f.write(app_js)

    print("\n✅ DONE — Phase 2C-4 applied (25 professional patterns)")


if __name__ == "__main__":
    main()
