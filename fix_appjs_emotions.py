#!/usr/bin/env python3
"""fix_appjs_emotions.py — Append DB-backed emotions & editTradeMetaFromBtn overrides to app.js"""
import os, shutil
from datetime import datetime

BASE = '/root/nobitex-bot'
APP_JS = os.path.join(BASE, 'app.js')
MARKER = '// === DB-BACKED EMOTIONS & EDIT OVERRIDE ==='
TS = datetime.now().strftime('%Y%m%d_%H%M%S')

with open(APP_JS, 'r', encoding='utf-8') as f:
    content = f.read()

if MARKER in content:
    print("⏭️  Override already present in app.js — nothing to do.")
    raise SystemExit(0)

bak = f"{APP_JS}.bak_{TS}"
shutil.copy2(APP_JS, bak)
print(f"✅ Backup: {bak}")

OVERRIDE = f'''

{MARKER}
window.editTradeMetaFromBtn = async function(btn) {{
    const id = parseInt(btn.dataset.tid, 10);
    let currentNote = '', currentEmotion = '';
    try {{ currentNote = decodeURIComponent(btn.dataset.note || ''); }} catch(e) {{}}
    try {{ currentEmotion = decodeURIComponent(btn.dataset.emo || ''); }} catch(e) {{}}
    const note = prompt("یادداشت معامله:", currentNote);
    if (note === null) return;
    const emo = prompt("برچسب احساس (خالی یا یکی از: طمع، ترس، انتقام، آرامش، صبر، بی‌حوصلگی)", currentEmotion);
    if (emo === null) return;
    try {{
        const r = await fetch(`${{API_URL}}/journal/update_meta/${{id}}`, {{
            method: 'POST', headers: {{'Content-Type': 'application/json'}},
            body: JSON.stringify({{note, emotion_tag: emo}})
        }});
        const d = await r.json();
        if (d.error) {{ alert('خطا: ' + d.error); return; }}
        alert('✅ ذخیره شد');
        if (typeof fetchBotTrades === 'function') fetchBotTrades(currentJournalPage, currentJournalBot);
    }} catch (e) {{ alert('خطا در ارتباط با سرور'); }}
}};

window.logEmotion = async function(name) {{
    try {{
        const r = await fetch(`${{API_URL}}/emotions/log`, {{
            method: 'POST', headers: {{'Content-Type': 'application/json'}},
            body: JSON.stringify({{emotion: name}})
        }});
        const d = await r.json();
        if (d.error) {{ alert('خطا: ' + d.error); return; }}
        await window.renderEmotions();
        alert(`احساس "${{name}}" ثبت شد.`);
    }} catch (e) {{
        try {{
            const e2 = JSON.parse(localStorage.getItem('myEmotions') || '[]');
            e2.unshift({{emotion: name, date: new Date().toLocaleString('fa-IR')}});
            localStorage.setItem('myEmotions', JSON.stringify(e2));
            await window.renderEmotions();
            alert(`احساس "${{name}}" ثبت شد (محلی).`);
        }} catch (e2) {{ alert('خطا در ثبت احساس'); }}
    }}
}};

window.renderEmotions = async function() {{
    const c = document.getElementById('emotion-history');
    let recs = [], counts = {{}};
    try {{
        const r = await safeFetch(`${{API_URL}}/emotions/stats?days=90`, {{}}, 6000);
        const d = await r.json();
        if (!d.error) {{ recs = d.recent || []; counts = d.counts || {{}}; }}
    }} catch (e) {{
        try {{
            const e2 = JSON.parse(localStorage.getItem('myEmotions') || '[]');
            recs = e2.slice(0, 20);
            recs.forEach(x => counts[x.emotion] = (counts[x.emotion] || 0) + 1);
        }} catch (e2) {{}}
    }}
    if (c) {{
        c.innerHTML = !recs.length
            ? '<p style="color:#94A3B8;text-align:center;">هنوز احساسی ثبت نکرده‌اید.</p>'
            : recs.slice(0, 5).map(x => `<div class="emotion-log-item"><span>${{x.emotion}}</span><span style="color:#94A3B8;font-size:11px;">${{x.date}}</span></div>`).join('');
    }}
    const cv = document.getElementById('emotionChart');
    if (!cv) return;
    const hasEmoData = Object.keys(counts).length > 0;
    if (window._emotionChart) {{
        try {{ window._emotionChart.destroy(); }} catch(e) {{}}
        window._emotionChart = null;
    }}
    window._emotionChart = new Chart(cv.getContext('2d'), {{
        type: 'doughnut',
        data: {{
            labels: hasEmoData ? Object.keys(counts) : ['داده‌ای نیست'],
            datasets: [{{
                data: hasEmoData ? Object.values(counts) : [1],
                backgroundColor: hasEmoData
                    ? ['#EF4444','#F59E0B','#8B5CF6','#10B981','#3B82F6','#64748B']
                    : ['#334155'],
                borderWidth: 0
            }}]
        }},
        options: {{
            plugins: {{ legend: {{ position: 'bottom', labels: {{ color: '#CBD5E1', font: {{ family: 'Tahoma' }} }} }} }},
            cutout: '70%'
        }}
    }});
}};
// === END DB-BACKED EMOTIONS OVERRIDE ===
'''

with open(APP_JS, 'w', encoding='utf-8') as f:
    f.write(content + OVERRIDE)

print("✅ Appended DB-backed emotions & editTradeMetaFromBtn override to app.js")
