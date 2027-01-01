// @ts-nocheck
const API_URL = "http://81.12.51.61:5000";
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
})();

document.addEventListener("DOMContentLoaded", () => {
    const overlay = document.getElementById('login-overlay');
    const logged = localStorage.getItem('isLoggedIn') === 'true';
    if (overlay) overlay.style.display = logged ? 'none' : 'flex';
    if (logged) initAppData();
});

function checkLogin() {
    if (document.getElementById('pin-input').value === '1234') {
        localStorage.setItem('isLoggedIn', 'true');
        document.getElementById('login-overlay').style.display = 'none';
        initAppData();
    } else alert('رمز عبور اشتباه است!');
}
function logout(){ localStorage.removeItem('isLoggedIn'); location.reload(); }

function switchPage(pageId, btnElement) {
    document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
    const t = document.getElementById(pageId); if (t) t.classList.add('active');
    if (btnElement && btnElement.classList.contains('nav-btn')) {
        document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
        btnElement.classList.add('active');
    }
    if (pageId === 'wallet-page') fetchWalletDetails();
    if (pageId === 'dashboard-stats-page' || pageId === 'dashboard-page') { fetchDashboardStats(); fetchHomeStatus(); }
    if (pageId === 'journal-page') fetchBotTrades(1, currentJournalBot);
    if (pageId === 'psychology-page') { fetchPsychologyReport(); renderEmotions(); }
    if (pageId === 'dashboard-page') fetchHomeStatus();
}

function safeFetch(url, options={}, timeout=15000) {
    const c = new AbortController(); const t = setTimeout(() => c.abort(), timeout);
    return fetch(url, {...options, signal: c.signal}).finally(() => clearTimeout(t));
}

// ================= 🆕 وضعیت لحظه‌ای خانه =================
async function fetchHomeStatus() {
    try {
        const [regime, dash] = await Promise.all([
            safeFetch(`${API_URL}/market_regime`, {}, 8000).then(r => r.json()).catch(() => ({})),
            safeFetch(`${API_URL}/dashboard_stats`, {}, 8000).then(r => r.json()).catch(() => ({})),
        ]);
        const r = regime.regime || 'unknown';
        const rLabel = r === 'up' ? 'صعودی' : r === 'down' ? 'نزولی' : r === 'range' ? 'رِنج' : 'نامشخص';
        const rColor = r === 'up' ? '#10B981' : r === 'down' ? '#EF4444' : '#F59E0B';
        const mode = regime.paper_mode ? 'Paper' : 'Real';
        const active = (dash.ema_active ? 1 : 0) + (dash.grid_active ? 1 : 0) + (dash.arb_active ? 1 : 0);
        const trades = dash.total_trades || 0;
        const lineEl = document.getElementById('home-status-line');
        if (lineEl) {
            lineEl.innerHTML = `<span style="color:${rColor}; font-weight:bold;">رژیم BTC: ${rLabel}</span> · حالت: <b>${mode}</b> · ربات‌های فعال: <b>${active}</b> · معاملات: <b>${trades}</b>`;
        }
        const extraEl = document.getElementById('home-status-extra');
        if (extraEl) {
            const tips = {
                'up': '✅ بازار صعودی — فرصت ورود لانگ بررسی شود',
                'down': '🛑 بازار نزولی — در تتر بمانید، منتظر برگشت',
                'range': '⏸ بازار رِنج — منتظر شکست معتبر بمانید',
                'unknown': '⚠️ وضعیت بازار نامشخص است'
            };
            extraEl.textContent = tips[r] || '';
        }
        const badge = document.getElementById('home-status-badge');
        if (badge) {
            badge.className = r === 'up' ? 'badge online' : 'badge offline';
            badge.innerText = r === 'up' ? 'فرصت ورود' : r === 'down' ? 'نزولی' : r === 'range' ? 'رِنج' : 'نامشخص';
        }
    } catch (e) {
        const lineEl = document.getElementById('home-status-line');
        if (lineEl) lineEl.innerText = 'وضعیت بازار در دسترس نیست';
    }
}

// ================= بازار =================
let globalCryptoData = [], sparklineInstances = [], currentFilter = 'all';

function loadMarketData(type, btn) {
    document.querySelectorAll('#market-page .tab-btn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    const c = document.getElementById('market-list'), ctrl = document.getElementById('crypto-controls');
    if (!c) return; c.innerHTML = '<div class="loading">در حال دریافت...</div>';
    if (type === 'crypto') { if (ctrl) ctrl.style.display='block'; fetchCryptoList(); }
    else { if (ctrl) ctrl.style.display='none'; fetchFiatData(); }
}

function fetchCryptoList() {
    fetch(`${API_URL}/signals/coins`)
        .then(res => res.json())
        .then(data => {
            globalCryptoData = (data || []).map(c => ({
                id: c.symbol,
                name: c.name,
                symbol: c.name.toLowerCase(),
                current_price: c.price,
                price_change_percentage_24h: c.change_24h,
                total_volume: c.volume_usdt,
                image: "",
                high_24h: c.price,
                low_24h: c.price,
            }));
            const searchVal = document.getElementById('search-input') ? document.getElementById('search-input').value : '';
            renderCryptoList(currentFilter, searchVal);
        })
        .catch(() => {
            const el = document.getElementById('market-list');
            if (el) el.innerHTML = '<p style="color:#EF4444;text-align:center;">خطا در دریافت بازار از نوبیتکس.</p>';
        });
}

function renderCryptoList(filter, searchText) {
    const container = document.getElementById('market-list');
    if (!container) return;
    container.innerHTML = '';
    let filteredData = globalCryptoData;
    if (searchText) filteredData = filteredData.filter(c =>
        c.name.toLowerCase().includes(searchText.toLowerCase()) ||
        c.symbol.toLowerCase().includes(searchText.toLowerCase())
    );
    if (filter === 'gainers') filteredData = [...filteredData].sort((a,b) => (b.price_change_percentage_24h||0)-(a.price_change_percentage_24h||0));
    if (filter === 'losers') filteredData = [...filteredData].sort((a,b) => (a.price_change_percentage_24h||0)-(b.price_change_percentage_24h||0));
    if (filteredData.length === 0) {
        container.innerHTML = '<p style="color:#94A3B8;text-align:center;margin-top:20px;">ارزی یافت نشد.</p>';
        return;
    }
    filteredData.forEach(coin => {
        const price = Number(coin.current_price || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 6 });
        const change = coin.price_change_percentage_24h ? Number(coin.price_change_percentage_24h).toFixed(2) : '0.00';
        const isPos = change >= 0;
        const vol = (Number(coin.total_volume || 0) / 1000000).toFixed(2) + 'M';
        const avatar = coin.name ? coin.name.slice(0, 1) : '?';
        container.innerHTML += `
            <div class="crypto-card-new" onclick="openSignalDetail('${coin.name}USDT')">
                <div class="card-top">
                    <div class="card-info">
                        <div style="width:35px;height:35px;border-radius:50%;background:linear-gradient(135deg,#3B82F6,#1D4ED8);display:flex;align-items:center;justify-content:center;font-weight:bold;color:#fff;">${avatar}</div>
                        <div>
                            <div style="font-weight: bold; font-size: 15px;">${coin.name}</div>
                            <div style="font-size: 11px; color: #94A3B8; text-transform: uppercase;">${coin.name} · $${vol} Vol</div>
                        </div>
                    </div>
                    <div style="text-align: left;">
                        <div style="font-weight: bold; font-size: 15px;">$${price}</div>
                        <div style="font-size: 12px; color: ${isPos ? '#10B981' : '#EF4444'}; font-weight: bold;">${isPos ? '▲' : '▼'} ${Math.abs(change)}%</div>
                    </div>
                </div>
                <div style="display:flex; gap:6px; margin-top:8px;">
                    <button onclick="event.stopPropagation(); openAdvisor('${coin.name}USDT')" style="flex:1; padding:6px; font-size:11px; border-radius:6px; border:1px solid #8B5CF6; background:rgba(139,92,246,0.15); color:#8B5CF6; font-family:Tahoma; cursor:pointer;">🧠 تحلیل حرفه‌ای</button>
                    <button onclick="event.stopPropagation(); openSignalDetail('${coin.name}USDT')" style="flex:1; padding:6px; font-size:11px; border-radius:6px; border:1px solid #06B6D4; background:rgba(6,182,212,0.15); color:#06B6D4; font-family:Tahoma; cursor:pointer;">🔍 سیگنال 4TF</button>
                    <button onclick="event.stopPropagation(); openChart('BINANCE:${coin.name}USDT', '${coin.name}', ${coin.current_price}, '')" style="flex:1; padding:6px; font-size:11px; border-radius:6px; border:1px solid #3B82F6; background:rgba(59,130,246,0.15); color:#3B82F6; font-family:Tahoma; cursor:pointer;">📈 چارت</button><button onclick="event.stopPropagation(); openLearnModal('${coin.name}USDT')" style="flex:1; padding:6px 4px; font-size:10px; border-radius:6px; border:1px solid #A78BFA; background:rgba(167,139,250,0.15); color:#A78BFA; font-family:Tahoma; cursor:pointer;">📚 آموزش</button>
                </div>
            </div>`;
    });
}

function filterCryptoList(){ renderCryptoList(currentFilter, document.getElementById('search-input')?.value || ''); }
function sortCryptoList(type, btn){ currentFilter = type; document.querySelectorAll('.filter-btn').forEach(b=>b.classList.remove('active')); if(btn) btn.classList.add('active'); renderCryptoList(currentFilter, document.getElementById('search-input')?.value || ''); }

function fetchFiatData() {
    const c = document.getElementById('market-list'); if (!c) return;
    c.innerHTML = '<div class="loading">در حال دریافت...</div>';
    fetch('https://raw.githubusercontent.com/iran-market/iran-market.github.io/main/data/popular.json')
        .then(r=>r.json()).then(p=>{
            const items = p.data || [];
            const usd = items.find(i=>i.symbol==='USD_IRR_FREE');
            const g18 = items.find(i=>i.symbol==='GOLD_18K_IRR');
            const g24 = items.find(i=>i.symbol==='GOLD_24K_IRR');
            c.innerHTML = '';
            const f = n => n ? Number(n).toLocaleString('fa-IR') : '--';
            if(usd) c.innerHTML += `<div class="crypto-row"><div class="crypto-info"><span style="font-size:24px;margin-left:10px;">💵</span><div><div class="crypto-name">دلار آزاد</div><div class="crypto-symbol">USD</div></div></div><div class="crypto-price"><div>${f(usd.price)} تومان</div></div></div>`;
            [{item:g18,name:'طلا ۱۸ عیار',symbol:'GOLD18',icon:'🪙'},{item:g24,name:'طلا ۲۴ عیار',symbol:'GOLD24',icon:'🥇'}].forEach(g=>{
                if(g.item) c.innerHTML += `<div class="crypto-row"><div class="crypto-info"><span style="font-size:24px;margin-left:10px;">${g.icon}</span><div><div class="crypto-name">${g.name}</div><div class="crypto-symbol">${g.symbol}</div></div></div><div class="crypto-price"><div>${f(g.item.price)} تومان</div></div></div>`;
            });
        })
        .catch(()=>{ c.innerHTML = '<p style="color:#EF4444;text-align:center;">خطا در دریافت قیمت‌ها.</p>'; });
}

function openChart(symbol, name, price, image) {
    const final = (symbol==='BINANCE:USDTUSDT'||symbol==='BINANCE:USDCUSDT') ? 'BINANCE:BTCUSDT' : symbol;
    const ifr = document.getElementById('tv-chart');
    if (ifr) ifr.src = `https://s.tradingview.com/widgetembed/?symbol=${final}&interval=60&theme=dark&style=1&locale=fa_IR&hide_side_toolbar=0&allow_symbol_change=1&studies=RSI@tv-basicstudies`;
    const n = document.getElementById('chart-coin-name'); if(n) n.innerText = name || 'BTC/USDT';
    const p = document.getElementById('chart-coin-price'); if(p) p.innerText = `$${Number(price).toLocaleString()}`;
    switchPage('chart-page', document.querySelector('.nav-btn:nth-child(3)'));
}

// ================= AI و روان‌شناسی =================
function previewImage(input) {
    if(!input.files?.[0]) return; const r = new FileReader();
    r.onload = () => { const p=document.getElementById('image-preview'); if(p) p.src=r.result;
        const c=document.getElementById('image-preview-container'); if(c) c.style.display='block';
        const a=document.getElementById('ai-result'); if(a) a.style.display='none'; };
    r.readAsDataURL(input.files[0]);
}
function analyzeChart() {
    const btn=document.getElementById('analyze-btn'), div=document.getElementById('ai-result'), txt=document.getElementById('ai-result-text');
    const inp=document.getElementById('chart-upload'); if(!inp?.files?.[0]) return alert("لطفاً عکس را انتخاب کنید.");
    btn.innerHTML='<i class="fas fa-spinner fa-spin"></i> در حال تحلیل...'; btn.disabled=true; div.style.display='none';
    const fd=new FormData(); fd.append('image', inp.files[0]);
    safeFetch(`${API_URL}/analyze`, {method:'POST',body:fd}, 45000)
        .then(async r=>{ const d=await r.json(); if(!r.ok) throw new Error(d.error||"خطا"); return d; })
        .then(d=>{ btn.innerHTML='ارسال برای تحلیل'; btn.disabled=false; div.style.display='block'; txt.innerHTML=d.analysis.replace(/\n/g,'<br>'); })
        .catch(e=>{ btn.innerHTML='ارسال برای تحلیل'; btn.disabled=false; alert("خطا: "+e.message); });
}
let emotionChartInstance=null;
function getEmotions(){ return JSON.parse(localStorage.getItem('myEmotions')||'[]'); }
function logEmotion(name){ const e=getEmotions(); e.unshift({emotion:name,date:new Date().toLocaleString('fa-IR')}); localStorage.setItem('myEmotions',JSON.stringify(e)); renderEmotions(); alert(`احساس "${name}" ثبت شد.`); }
function renderEmotions(){
    const e=getEmotions(), c=document.getElementById('emotion-history');
    if(c){ c.innerHTML = !e.length ? '<p style="color:#94A3B8;text-align:center;">هنوز احساسی ثبت نکرده‌اید.</p>' :
        e.slice(0,5).map(x=>`<div class="emotion-log-item"><span>${x.emotion}</span><span style="color:#94A3B8;font-size:11px;">${x.date}</span></div>`).join(''); }
    const cv=document.getElementById('emotionChart'); if(!cv) return;
    const counts={}; e.forEach(x=>counts[x.emotion]=(counts[x.emotion]||0)+1);
    if(emotionChartInstance) emotionChartInstance.destroy();
    const hasEmoData = Object.keys(counts).length > 0;
    emotionChartInstance = new Chart(cv.getContext('2d'), { type:'doughnut',
        data:{labels:hasEmoData?Object.keys(counts):['داده‌ای نیست'],
              datasets:[{data:hasEmoData?Object.values(counts):[1],
              backgroundColor:hasEmoData?['#EF4444','#F59E0B','#8B5CF6','#10B981','#3B82F6','#64748B']:['#334155'],borderWidth:0}]},
        options:{plugins:{legend:{position:'bottom',labels:{color:'#CBD5E1',font:{family:'Tahoma'}}}},cutout:'70%'} });
}

// ================= ژورنال =================
let currentJournalPage=1, currentJournalBot='ALL';
function fetchBotTrades(page=1, bf=currentJournalBot){
    currentJournalPage=page; currentJournalBot=bf;
    safeFetch(`${API_URL}/journal?page=${page}&bot=${bf}`,{},10000).then(r=>r.json())
    .then(d=>renderTrades(d.trades,d.stats,d.has_next)).catch(e=>console.error(e));
}
function filterJournal(bot, btn){ document.querySelectorAll('#journal-page .tab-btn').forEach(b=>b.classList.remove('active')); if(btn) btn.classList.add('active'); fetchBotTrades(1,bot); }
function renderTrades(trades, stats, hasNext){
    const list=document.getElementById('trades-list');
    const wr=document.getElementById('win-rate-text'); const pf=document.getElementById('profit-factor-text');
    if(wr) wr.innerText=`${stats?.win_rate??0}%`; if(pf) pf.innerText=stats?.profit_factor??0;
    if(!list) return;
    if(!trades?.length){ list.innerHTML='<p style="color:#94A3B8;text-align:center;">معامله‌ای ثبت نشده.</p>'; return; }
    let html=trades.map(t=>{
        const pos=t.pnl>=0, color=pos?'#10B981':'#EF4444', bot=t.bot_name||'EMA';
        let type=t.type.includes('long')?'خرید':'فروش'; if(t.type.includes('grid')) type='گرید'; if(t.type.includes('arb')) type='آربیتراژ';
        const paperTag = t.is_paper ? ' <span style="color:#06B6D4; font-size:9px;">[PAPER]</span>' : '';
        const emoTag = t.emotion_tag ? `<span style="font-size:10px; background:rgba(139,92,246,0.2); color:#A78BFA; padding:2px 6px; border-radius:4px; margin-right:4px;">${t.emotion_tag}</span>` : '';
        const noteHtml = t.note ? `<div style="font-size:11px; color:#94A3B8; margin-top:4px; font-style:italic;">📝 ${t.note}</div>` : '';
        const editBtn = t.id ? `<button data-tid="${t.id}" data-note="${encodeURIComponent(t.note||'')}" data-emo="${encodeURIComponent(t.emotion_tag||'')}" onclick="editTradeMetaFromBtn(this)" style="margin-top:6px; font-size:10px; padding:4px 8px; border-radius:6px; border:1px solid #8B5CF6; background:rgba(139,92,246,0.15); color:#8B5CF6; font-family:Tahoma; cursor:pointer;">📝 یادداشت / احساس</button>` : '';
        return `<div class="glass-card" style="display:flex;justify-content:space-between;border-right:3px solid ${color};margin-bottom:8px;padding:10px;">
            <div style="flex:1;"><div style="font-weight:bold;font-size:13px;">${t.symbol}${paperTag} <span style="font-size:10px;color:#94A3B8;border:1px solid #334155;padding:2px 5px;border-radius:4px;">${bot}</span> ${emoTag}</div>
            <div style="font-size:10px;color:#94A3B8;">${type} | ${t.date}</div>${noteHtml}
            ${editBtn}
            </div>
            <div style="text-align:left;"><div style="color:#CBD5E1;font-size:11px;">ورود: $${Number(t.entry).toLocaleString()} | خروج: $${Number(t.exit).toLocaleString()}</div>
            <div style="color:${color};font-size:14px;font-weight:bold;">${pos?'+':''}${t.pnl}%</div></div></div>`;
    }).join('');
    html += `<div style="display:flex;justify-content:space-between;margin-top:15px;">
        <button class="btn-primary" ${currentJournalPage===1?'disabled style="opacity:0.5;"':''} onclick="fetchBotTrades(${currentJournalPage-1},'${currentJournalBot}')">صفحه قبل</button>
        <button class="btn-primary" ${!hasNext?'disabled style="opacity:0.5;"':''} onclick="fetchBotTrades(${currentJournalPage+1},'${currentJournalBot}')">صفحه بعد</button></div>`;
    list.innerHTML = html;
}

// ================= کیف پول =================
let currentWalletTab='spot';
let walletDataCache = { spot:{usdt:0,irt:0,assets:[]}, margin:{usdt:0,irt:0,assets:[]} };

function switchWalletTab(tab, btn){
    currentWalletTab = tab;
    document.querySelectorAll('.wallet-tab-btn, #wallet-page .tab-btn').forEach(b=>b.classList.remove('active'));
    if(btn) btn.classList.add('active');
    renderWalletUI();
    if(!walletDataCache[tab] || (walletDataCache[tab].usdt===0 && walletDataCache[tab].irt===0 && (!walletDataCache[tab].assets || walletDataCache[tab].assets.length===0))) {
        fetchWalletDetails(true);
    }
}

function renderWalletAssets(assets){
    const list=document.getElementById('wallet-assets-list'); if(!list) return;
    if(!assets || !assets.length){ list.innerHTML='<p style="color:#94A3B8;text-align:center;font-size:12px;">دارایی دیگری در کیف پول اسپات وجود ندارد.</p>'; return; }
    list.innerHTML = assets.map(a=>`<div class="wallet-asset-row" style="flex-direction:column; align-items:stretch;">
        <div style="display:flex;justify-content:space-between;align-items:center;">
            <div style="display:flex;align-items:center;gap:10px;">
                <div style="width:36px;height:36px;border-radius:50%;background:linear-gradient(135deg,#3B82F6,#1D4ED8);display:flex;align-items:center;justify-content:center;font-weight:bold;font-size:14px;color:white;">${a.currency.slice(0,1)}</div>
                <div><div class="wallet-asset-currency">${a.currency}</div><div style="font-size:11px;color:#94A3B8;">دارایی اسپات</div></div>
            </div>
            <div class="wallet-asset-balance">${Number(a.balance).toLocaleString(undefined,{maximumFractionDigits:8})}</div>
        </div>
        <button class="btn-primary" style="margin-top:10px; background:linear-gradient(90deg,#8B5CF6,#6D28D9); font-size:12px; padding:8px;" onclick="openAdvisor('${a.currency}USDT')">
            <i class="fas fa-brain"></i> تحلیل حرفه‌ای این دارایی
        </button>
    </div>`).join('');
}

function renderWalletUI(){
    const data = walletDataCache[currentWalletTab] || {usdt:0,irt:0,assets:[]};
    const usdtText = Number(data.usdt||0).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2});
    const irtText = Number(data.irt||0).toLocaleString('en-US',{maximumFractionDigits:0});
    const u=document.getElementById('wallet-usdt-bal'), i=document.getElementById('wallet-irt-bal');
    if(u){ u.innerText=usdtText; u.style.color = currentWalletTab==='margin'?'#F59E0B':'#10B981'; }
    if(i) i.innerText=irtText;
    const card=document.getElementById('wallet-usdt-card'); if(card) card.style.borderRightColor = currentWalletTab==='margin'?'#F59E0B':'#10B981';
    const sec=document.getElementById('wallet-assets-section');
    if(currentWalletTab==='spot'){ if(sec) sec.style.display='block'; renderWalletAssets(data.assets||[]); }
    else { if(sec) sec.style.display='none'; }
    const d=document.getElementById('dash-wallet-bal');
    if(d){ const s=Number(walletDataCache.spot?.usdt||0); d.innerText=`$${s.toFixed(2)}`; d.style.color = s>0?'#10B981':'#EF4444'; }
}

function fetchWalletDetails(force=false){
    safeFetch(`${API_URL}/wallet_details${force?'?force=1':''}`,{},12000).then(r=>r.json())
    .then(d=>{ if(d?.spot && d?.margin){ walletDataCache=d; renderWalletUI(); } })
    .catch(e=>{ console.error(e); const d=document.getElementById('dash-wallet-bal'); if(d && d.innerText.includes('در حال دریافت')){ d.innerText='خطا در دریافت'; d.style.color='#F59E0B'; } });
}

// ================= داشبورد =================
function fetchDashboardStats(){
    safeFetch(`${API_URL}/dashboard_stats`,{},8000).then(r=>r.json()).then(d=>{
        const p=document.getElementById('dash-net-pnl'); if(p){ p.innerText=`${d.net_pnl>0?'+':''}${d.net_pnl}%`; p.style.color=d.net_pnl>=0?'#10B981':'#EF4444'; }
        const w=document.getElementById('dash-win-rate'); if(w) w.innerText=`${d.win_rate}%`;
        const t=document.getElementById('dash-total-trades'); if(t) t.innerText=d.total_trades;
        [['dash-ema-status',d.ema_active],['dash-grid-status',d.grid_active],['dash-arb-status',d.arb_active]].forEach(([id,on])=>{
            const e=document.getElementById(id); if(e){ e.className=on?'badge online':'badge offline'; e.innerText=on?'فعال':'خاموش'; }
        });
        fetchWalletDetails(false);
        fetchRiskDashboard();
        fetchCorrelationMatrix();
        fetchPerformanceAnalytics();
        fetchAttribution();
    }).catch(()=>{ const d=document.getElementById('dash-wallet-bal'); if(d && d.innerText.includes('در حال دریافت')){ d.innerText='خطا در دریافت'; d.style.color='#EF4444'; } });
}
function triggerGlobalStop(){
    if(!confirm("🚨 آیا مطمئن هستید؟")) return; const b=document.getElementById('global-stop-btn'); if(b) b.innerHTML='<i class="fas fa-spinner fa-spin"></i> در حال توقف...';
    fetch(`${API_URL}/global_stop`,{method:'POST'}).then(r=>r.json()).then(d=>{ if(d.status==='success'){ alert('🚨 '+d.message); fetchDashboardStats(); fetchRobotLogs(); fetchGridLogs(); fetchArbLogs(); } if(b) b.innerHTML='<i class="fas fa-power-off"></i> توقف اضطراری کل سیستم'; })
    .catch(()=>{ alert('خطا در ارتباط با سرور!'); if(b) b.innerHTML='<i class="fas fa-power-off"></i> توقف اضطراری کل سیستم'; });
}

// ================= ربات EMA =================
function switchBotTab(id, btn){
    ['ema-bot-section','grid-bot-section','arb-bot-section'].forEach(x=>{ const e=document.getElementById(x); if(e) e.style.display='none'; });
    const t=document.getElementById(id); if(t) t.style.display='block';
    document.querySelectorAll('#robot-page .tab-btn').forEach(b=>b.classList.remove('active')); if(btn) btn.classList.add('active');
}
function toggleRobot(){
    const t=document.getElementById('robot-toggle'), b=document.getElementById('robot-status-badge'); if(b){ b.innerText='در حال ارسال...'; b.className='badge offline'; }
    fetch(`${API_URL}/toggle`,{method:'POST'}).then(r=>r.json()).then(d=>{
        if(d.status==='error'){ alert(d.message); if(t) t.checked=false; fetchRobotLogs(); return; }
        if(b){ b.className=d.is_active?'badge online':'badge offline'; b.innerText=d.is_active?'فعال':'خاموش'; }
    }).catch(()=>{ alert("خطا در اتصال!"); if(t) t.checked=false; if(b){ b.className='badge offline'; b.innerText='قطع ارتباط'; } });
}
let lastRobotLog = "";
function fetchRobotLogs(){
    safeFetch(`${API_URL}/status`,{},8000).then(r=>r.json()).then(d=>{
        const t=document.getElementById('robot-toggle'), b=document.getElementById('robot-status-badge');
        const pp=document.getElementById('position-panel'), ss=document.getElementById('robot-symbol'), st=document.getElementById('robot-strategy'), rb=document.getElementById('reset-breaker-btn');
        if(t && d.is_active!==t.checked) t.checked=d.is_active;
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
        } catch(e) {}
        if(d.daily_pnl<=-3.0 || d.consecutive_losses>=3){ if(b){ b.className='badge offline'; b.innerText='⛔ ترمز اضطراری'; b.style.color='#EF4444'; b.style.borderColor='#EF4444'; } if(rb) rb.style.display='block'; }
        else { if(b){ b.style.color=''; b.style.borderColor=''; } if(rb) rb.style.display='none'; }
        if(ss && d.active_symbol && ss.value!==d.active_symbol) ss.value=d.active_symbol;
        if(st && d.active_strategy && st.value!==d.active_strategy) st.value=d.active_strategy;
        if(ss){ const btcOnly=(d.active_strategy==='movers_hunter'||d.active_strategy==='btc_swing'||d.active_strategy==='btc_reversal'||d.active_strategy==='auto_regime'||d.active_strategy==='btc_reversal'||d.active_strategy==='auto_regime'); ss.disabled=btcOnly; ss.style.opacity=btcOnly?'0.5':'1'; if(d.active_strategy==='btc_swing'||d.active_strategy==='btc_reversal'||d.active_strategy==='auto_regime'||d.active_strategy==='btc_reversal'||d.active_strategy==='auto_regime'){ ss.value='BTCUSDT'; } }
        if(pp){
            if(d.in_position){ pp.style.display='block';
                const pt=document.getElementById('pos-type'); if(pt){ pt.innerText=d.position_type==='long'?'خرید (LONG)':'فروش (SHORT)'; pt.style.color=d.position_type==='long'?'#10B981':'#EF4444'; }
                const pe=document.getElementById('pos-entry'), ps=document.getElementById('pos-sl'), ptp=document.getElementById('pos-tp');
                if(pe) pe.innerText=`$${Number(d.entry_price).toLocaleString()}`;
                if(ps) ps.innerText=`$${Number(d.stop_loss).toLocaleString()}`;
                if(ptp) ptp.innerText=`$${Number(d.take_profit).toLocaleString()}`;
            } else pp.style.display='none';
        }
        const lc=document.getElementById('robot-logs');
        if(lc && d.logs?.length){ lc.innerHTML=d.logs.map(x=>`<div>${x}</div>`).join(''); }
        if(d.logs?.[0] && d.logs[0]!==lastRobotLog && (d.logs[0].includes('سفارش') || d.logs[0].includes('بسته شد') || d.logs[0].includes('Filled'))){
            lastRobotLog = d.logs[0]; fetchWalletDetails(true);
        }
    }).catch(()=>{});
}
function resetCircuitBreaker(){
    if(!confirm("آیا مطمئن هستید؟")) return; const b=document.getElementById('reset-breaker-btn'); if(b) b.innerHTML='<i class="fas fa-spinner fa-spin"></i> در حال ریست...';
    fetch(`${API_URL}/reset_breaker`,{method:'POST'}).then(r=>r.json()).then(d=>{ if(d.status==='success'){ alert('✅ '+d.message); if(b){ b.style.display='none'; b.innerHTML='<i class="fas fa-exclamation-triangle"></i> ریست ترمز اضطراری'; } fetchRobotLogs(); } else alert('❌ خطا: '+d.message); })
    .catch(()=>{ alert('❌ خطای ارتباط با سرور!'); if(b) b.innerHTML='<i class="fas fa-exclamation-triangle"></i> ریست ترمز اضطراری'; });
}
function changeActiveSymbol(){
    const s=document.getElementById('robot-symbol')?.value; if(!s) return;
    fetch(`${API_URL}/set_symbol`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol:s})})
    .then(r=>r.json()).then(d=>{ if(d.status==='success') fetchRobotLogs(); else { alert("خطا: "+d.message); fetchRobotLogs(); } }).catch(()=>alert("خطا!"));
}
function changeStrategy(){
    const s=document.getElementById('robot-strategy')?.value; if(!s) return;
    fetch(`${API_URL}/set_strategy`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({strategy:s})})
    .then(r=>r.json()).then(d=>{ if(d.status==='success') fetchRobotLogs(); else { alert("خطا: "+d.message); fetchRobotLogs(); } }).catch(()=>alert("خطا!"));
}
function closePositionManually(){
    if(!confirm("آیا مطمئن هستید؟")) return;
    fetch(`${API_URL}/close_position`,{method:'POST'}).then(r=>r.json()).then(d=>{ alert(d.status==='success'?"بسته شد.":"خطا: "+d.message); fetchRobotLogs(); fetchWalletDetails(true); }).catch(()=>alert("خطا!"));
}

// ================= گرید و آربیتراژ =================
function fetchGridLogs(){
    safeFetch(`${API_URL}/grid/status`,{},8000).then(r=>r.json()).then(d=>{
        const t=document.getElementById('grid-toggle'), b=document.getElementById('grid-status-badge');
        if(t && d.is_active!==t.checked) t.checked=d.is_active;
        if(b){ b.className=d.is_active?'badge online':'badge offline'; b.innerText=d.is_active?'فعال':'خاموش'; }
        const u=document.getElementById('grid-upper'), l=document.getElementById('grid-lower'), s=document.getElementById('grid-symbol');
        if(d.upper_price>0 && u && u.value===''){ u.value=d.upper_price; if(l) l.value=d.lower_price; if(s) s.value=d.symbol; }
        const lc=document.getElementById('grid-logs'); if(lc && d.logs?.length) lc.innerHTML=d.logs.map(x=>`<div>${x}</div>`).join('');
    }).catch(()=>{});
}
function toggleGridBot(){
    const t=document.getElementById('grid-toggle'), b=document.getElementById('grid-status-badge'); if(b) b.innerText='در حال ارسال...';
    fetch(`${API_URL}/grid/toggle`,{method:'POST'}).then(r=>r.json()).then(d=>{ if(b){ b.className=d.is_active?'badge online':'badge offline'; b.innerText=d.is_active?'فعال':'خاموش'; } fetchGridLogs(); })
    .catch(()=>{ alert("خطا در اتصال!"); if(t) t.checked=!t.checked; });
}
function setGridParams(){
    const u=document.getElementById('grid-upper')?.value, l=document.getElementById('grid-lower')?.value, s=document.getElementById('grid-symbol')?.value;
    if(!u||!l) return alert("لطفا سقف و کف قیمت را وارد کنید.");
    if(parseFloat(u)<=parseFloat(l)) return alert("سقف باید بزرگتر از کف باشد.");
    fetch(`${API_URL}/grid/set_params`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({upper:u,lower:l,symbol:s})})
    .then(r=>r.json()).then(d=>{ if(d.status==='success'){ alert('✅ تنظیمات ذخیره شد.'); fetchGridLogs(); } }).catch(()=>alert("خطا!"));
}
function fetchArbLogs(){
    safeFetch(`${API_URL}/arb_bot/status`,{},8000).then(r=>r.json()).then(d=>{
        const t=document.getElementById('arb-toggle'), b=document.getElementById('arb-status-badge'), p=document.getElementById('arb-position-panel'), ts=document.getElementById('arb-current-target');
        if(t && d.is_active!==t.checked) t.checked=d.is_active;
        if(b){ b.className=d.is_active?'badge online':'badge offline'; b.innerText=d.is_active?'فعال':'خاموش'; }
        if(p){
            if(d.in_position){ p.style.display='block';
                const pt=document.getElementById('arb-pos-type'); if(pt){ pt.innerText=d.position_type==='long'?'خرید (LONG)':'فروش (SHORT)'; pt.style.color=d.position_type==='long'?'#10B981':'#EF4444'; }
                const es=document.getElementById('arb-entry-spread'); if(es) es.innerText=d.entry_spread;
                if(ts) ts.innerText=`(معامله روی: ${d.symbol})`;
            } else { p.style.display='none'; if(ts) ts.innerText=d.is_active?"(در حال اسکن...)":"(در انتظار)"; }
        }
        const lc=document.getElementById('arb-logs'); if(lc && d.logs?.length) lc.innerHTML=d.logs.map(x=>`<div>${x}</div>`).join('');
    }).catch(()=>{});
}
function toggleArbBot(){ const t=document.getElementById('arb-toggle'), b=document.getElementById('arb-status-badge'); if(b) b.innerText='در حال ارسال...'; fetch(`${API_URL}/arb_bot/toggle`,{method:'POST'}).then(r=>r.json()).then(d=>{ if(b){ b.className=d.is_active?'badge online':'badge offline'; b.innerText=d.is_active?'فعال':'خاموش'; } fetchArbLogs(); }).catch(()=>{ alert("خطا در اتصال!"); if(t) t.checked=!t.checked; }); }
function forceResetArbBot(){ if(!confirm("آیا مطمئن هستید؟")) return; fetch(`${API_URL}/arb_bot/force_reset`,{method:'POST'}).then(r=>r.json()).then(d=>{ alert(d.status==='success'?'✅ '+d.message:'❌ خطا: '+d.message); fetchArbLogs(); }).catch(()=>alert('❌ خطای ارتباط با سرور!')); }

// ================= اسکنرها =================
function scanPumpDump(){
    const c=document.getElementById('pump-results'); if(!c) return;
    c.innerHTML='<p style="color:#94A3B8;text-align:center;"><i class="fas fa-spinner fa-spin"></i> در حال اسکن...</p>';
    safeFetch(`${API_URL}/scan_pump_dump`,{},20000).then(r=>{if(!r.ok) throw new Error('Error'); return r.json();})
    .then(d=>{ c.innerHTML='';
        if(!d?.length){ c.innerHTML='<p style="color:#F59E0B;text-align:center;">داده‌ای یافت نشد.</p>'; return; }
        d.sort((a,b)=>b.score-a.score);
        d.forEach(x=>{ const ic=x.score>=80?'fa-exclamation-triangle':x.score>=50?'fa-bolt':'fa-circle';
            c.innerHTML+=`<div class="pump-card" style="border-right-color:${x.color};box-shadow:0 0 10px ${x.color}33;"><div class="pump-info"><div class="pump-symbol"><i class="fas ${ic}" style="color:${x.color};margin-left:5px;"></i>${x.symbol}</div><div class="pump-status" style="color:${x.color};">${x.status}</div></div><div class="pump-details"><span>قیمت: $${x.price.toLocaleString()}</span><span>حجم: ${x.vol_ratio}x | RSI: ${x.rsi} | BB: ${x.bb_width}%</span></div><div class="pump-score" style="color:${x.color};">${x.score}%</div></div>`; });
    }).catch(()=>{ c.innerHTML='<p style="color:#EF4444;text-align:center;">سرور در حال پردازش است، ۱۰ ثانیه دیگر تلاش کنید.</p>'; });
}

function scanMovers(){
    const c=document.getElementById('movers-results'); if(!c) return;
    c.innerHTML='<p style="color:#94A3B8;text-align:center;"><i class="fas fa-spinner fa-spin"></i> در حال اسکن...</p>';
    safeFetch(`${API_URL}/scan_movers`,{},20000).then(r=>r.json())
    .then(d=>{ c.innerHTML='';
        if(!d || (!d.gainers&&!d.losers)){ c.innerHTML='<p style="color:#F59E0B;text-align:center;">داده‌ای یافت نشد.</p>'; return; }
        let h='';
        if((d.gainers||[]).length){
            h+='<h5 style="color:#10B981;margin:10px 0;">🚀 بیشترین رشد (Gainers)</h5>';
            d.gainers.forEach(x=>{ h+=`<div class="pump-card" style="border-right-color:#10B981;box-shadow:0 0 10px #10B98133;margin-bottom:8px;"><div class="pump-info"><div class="pump-symbol" style="color:#10B981;">${x.symbol}</div></div><div class="pump-details"><span>قیمت: $${Number(x.price).toLocaleString()}</span><span>حجم: $${(x.volume/1e6).toFixed(1)}M</span></div><div class="pump-score" style="color:#10B981;">${x.change>0?'+':''}${Number(x.change).toFixed(1)}%</div></div>`; });
        } else { h+='<h5 style="color:#10B981;margin:10px 0;">🚀 بیشترین رشد (Gainers)</h5><p style="color:#94A3B8;text-align:center;font-size:12px;">در حال حاضر رشدی وجود ندارد</p>'; }
        if((d.losers||[]).length){
            h+='<h5 style="color:#EF4444;margin:20px 0 10px 0;">📉 بیشترین افت (Losers)</h5>';
            d.losers.forEach(x=>{ h+=`<div class="pump-card" style="border-right-color:#EF4444;box-shadow:0 0 10px #EF444433;margin-bottom:8px;"><div class="pump-info"><div class="pump-symbol" style="color:#EF4444;">${x.symbol}</div></div><div class="pump-details"><span>قیمت: $${Number(x.price).toLocaleString()}</span><span>حجم: $${(x.volume/1e6).toFixed(1)}M</span></div><div class="pump-score" style="color:#EF4444;">${Number(x.change).toFixed(1)}%</div></div>`; });
        }
        c.innerHTML=h;
    }).catch(e=>{ c.innerHTML=`<p style="color:#EF4444;text-align:center;">خطا: ${e.message}</p>`; });
}

function scanBinance(){
    const c=document.getElementById('binance-results'); if(!c) return;
    c.innerHTML='<p style="color:#94A3B8;text-align:center;"><i class="fas fa-spinner fa-spin"></i> در حال اسکن بازار جهانی...</p>';
    safeFetch(`${API_URL}/scan_binance`,{},30000).then(r=>{if(!r.ok) throw new Error('خطای سرور: '+r.status); return r.json();})
    .then(d=>{ c.innerHTML='';
        if(d.error){ c.innerHTML=`<p style="color:#F59E0B;text-align:center;">⚠️ ${d.error}</p><p style="color:#94A3B8;text-align:center;font-size:11px;">اگر سرور به بایننس دسترسی ندارد، متغیر BINANCE_PROXY را در فایل سرویس تنظیم کنید.</p>`; return; }
        if(!d || (!d.gainers&&!d.losers)){ c.innerHTML='<p style="color:#F59E0B;text-align:center;">داده‌ای یافت نشد.</p>'; return; }
        let h='<h5 style="color:#10B981;margin:10px 0;">🚀 بیشترین رشد</h5>';
        (d.gainers||[]).forEach(x=>{ h+=`<div class="pump-card" style="border-right-color:#10B981;box-shadow:0 0 10px #10B98133;margin-bottom:8px;"><div class="pump-info"><div class="pump-symbol" style="color:#10B981;">${x.symbol}</div></div><div class="pump-details"><span>قیمت: $${Number(x.price).toLocaleString()}</span><span>حجم ۲۴س: $${(x.volume/1e6).toFixed(1)}M</span></div><div class="pump-score" style="color:#10B981;">${x.change_24h>0?'+':''}${Number(x.change_24h).toFixed(1)}%</div></div>`; });
        h+='<h5 style="color:#EF4444;margin:20px 0 10px 0;">📉 بیشترین افت</h5>';
        (d.losers||[]).forEach(x=>{ h+=`<div class="pump-card" style="border-right-color:#EF4444;box-shadow:0 0 10px #EF444433;margin-bottom:8px;"><div class="pump-info"><div class="pump-symbol" style="color:#EF4444;">${x.symbol}</div></div><div class="pump-details"><span>قیمت: $${Number(x.price).toLocaleString()}</span><span>حجم ۲۴س: $${(x.volume/1e6).toFixed(1)}M</span></div><div class="pump-score" style="color:#EF4444;">${Number(x.change_24h).toFixed(1)}%</div></div>`; });
        c.innerHTML=h;
    }).catch(e=>{ c.innerHTML=`<p style="color:#EF4444;text-align:center;">خطا: ${e.message}</p>`; });
}

function scanArbitrage(){
    const c=document.getElementById('arbitrage-results'); if(!c) return;
    c.innerHTML='<p style="color:#94A3B8;text-align:center;"><i class="fas fa-spinner fa-spin"></i> در حال اسکن...</p>';
    safeFetch(`${API_URL}/scan_arbitrage`,{},30000).then(r=>r.json())
    .then(d=>{ c.innerHTML='';
        if(!d || d.error) throw new Error(d?.error||'خطا');
        if(!d.length){ c.innerHTML='<p style="color:#F59E0B;text-align:center;">اختلاف قیمتی یافت نشد. (برای دسترسی به بایننس، BINANCE_PROXY را ست کنید)</p>'; return; }
        d.forEach(x=>{ const pos=x.spread>=0, color=pos?'#10B981':'#EF4444';
            c.innerHTML+=`<div class="pump-card" style="border-right-color:${color};box-shadow:0 0 10px ${color}33;margin-bottom:8px;"><div class="pump-info"><div class="pump-symbol" style="color:${color};">${x.symbol}</div></div><div class="pump-details"><span>نوبیتکس: $${Number(x.nobitex_price).toLocaleString()}</span><span>بایننس: $${Number(x.binance_price).toLocaleString()}</span></div><div class="pump-score" style="color:${color};">${pos?'+':''}${x.spread}%</div></div>`; });
    }).catch(()=>{ c.innerHTML='<p style="color:#EF4444;text-align:center;">سرور در حال پردازش است، ۱۰ ثانیه دیگر تلاش کنید.</p>'; });
}

// ================= سیگنال‌ها =================
let allSignals = [];
let currentSignalFilter = 'all';

async function scanAllSignals() {
    const container = document.getElementById('signals-list');
    if (!container) return;
    container.innerHTML = '<p style="color:#94A3B8; text-align:center;"><i class="fas fa-spinner fa-spin"></i> در حال اسکن (۳۰-۶۰ ثانیه)...</p>';
    try {
        const res = await safeFetch(`${API_URL}/signals/scan`, {}, 180000);
        const data = await res.json();
        allSignals = data || [];
        if (!allSignals.length) { container.innerHTML = '<p style="color:#F59E0B; text-align:center;">سیگنالی یافت نشد.</p>'; return; }
        renderSignalsList();
    } catch (e) { container.innerHTML = `<p style="color:#EF4444; text-align:center;">خطا: ${e.message}</p>`; }
}

function filterSignals(filter, btn) {
    currentSignalFilter = filter;
    document.querySelectorAll('#signals-page .filter-btn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    renderSignalsList();
}

function renderSignalsList() {
    const container = document.getElementById('signals-list'); if (!container) return;
    let filtered = allSignals;
    if (currentSignalFilter === 'BUY') filtered = allSignals.filter(s => s.overall.startsWith('BUY'));
    else if (currentSignalFilter === 'SELL') filtered = allSignals.filter(s => s.overall.startsWith('SELL'));
    else if (currentSignalFilter === 'NEUTRAL') filtered = allSignals.filter(s => s.overall === 'NEUTRAL');
    else if (currentSignalFilter === 'STRONG') filtered = allSignals.filter(s => s.overall.includes('STRONG'));
    if (!filtered.length) { container.innerHTML = '<p style="color:#94A3B8; text-align:center;">سیگنالی در این دسته نیست.</p>'; return; }
    container.innerHTML = filtered.map(s => {
        const sigColor = s.overall === 'BUY_STRONG' ? '#10B981' : s.overall.startsWith('BUY') ? '#34D399' : s.overall === 'SELL_STRONG' ? '#EF4444' : s.overall.startsWith('SELL') ? '#F87171' : '#64748B';
        const tf = s.timeframes || {};
        const badge = (tfSig) => { if (!tfSig) return '<span style="color:#475569;">-</span>'; const c = tfSig.includes('BUY') ? '#10B981' : tfSig.includes('SELL') ? '#EF4444' : '#64748B'; const sym = tfSig.includes('BUY') ? '▲' : tfSig.includes('SELL') ? '▼' : '●'; return `<span style="color:${c}; font-weight:bold;">${sym}</span>`; };
        return `<div class="pump-card" style="border-right-color: ${sigColor}; box-shadow: 0 0 10px ${sigColor}22; cursor:pointer; margin-bottom:8px;" onclick="openSignalDetail('${s.symbol}')">
            <div class="pump-info">
                <div class="pump-symbol" style="color:${sigColor};">${s.symbol.replace('USDT','')}</div>
                <div class="pump-status" style="color:${sigColor}; font-size:11px;">${s.label || s.overall}</div>
                <div style="font-size:11px; color:#94A3B8; margin-top:3px;">
                    15m ${badge(tf.short_15m?.signal)} · 1h ${badge(tf.medium_1h?.signal)} · 4h ${badge(tf.long_4h?.signal)} · 1d ${badge(tf.macro_1d?.signal)}
                    ${s.alignment?.all_aligned ? '<span style="color:#10B981;"> ✅ هم‌سو</span>' : ''}
                </div>
            </div>
            <div class="pump-details" style="align-items:flex-end;">
                <span style="color:#E2E8F0; font-weight:bold;">$${Number(s.price).toLocaleString(undefined,{maximumFractionDigits:6})}</span>
                <span style="color:${(s.change_24h||0)>=0?'#10B981':'#EF4444'};">${(s.change_24h||0)>=0?'+':''}${(s.change_24h||0).toFixed(2)}%</span>
            </div>
            <div class="pump-score" style="color:${sigColor}; font-size:20px;">${s.confidence.toFixed(0)}%</div>
        </div>`;
    }).join('');
}

async function openSignalDetail(symbol) {
    const modal = document.getElementById('signal-modal'); const title = document.getElementById('sig-modal-title'); const body = document.getElementById('sig-modal-body');
    modal.style.display = 'block'; document.body.style.overflow = 'hidden';
    title.innerText = symbol.replace('USDT','');
    body.innerHTML = '<p style="color:#94A3B8; text-align:center;"><i class="fas fa-spinner fa-spin"></i> در حال تحلیل...</p>';
    try {
        const res = await safeFetch(`${API_URL}/signals/mtf/${symbol}`, {}, 60000);
        const data = await res.json();
        renderSignalModal(data);
    } catch (e) { body.innerHTML = `<p style="color:#EF4444;">خطا: ${e.message}</p>`; }
}
function closeSignalModal() { document.getElementById('signal-modal').style.display = 'none'; document.body.style.overflow = ''; }
function renderSignalModal(d) {
    const body = document.getElementById('sig-modal-body');
    const overall = d.overall;
    const sigColor = overall === 'BUY_STRONG' ? '#10B981' : overall.startsWith('BUY') ? '#34D399' : overall === 'SELL_STRONG' ? '#EF4444' : overall.startsWith('SELL') ? '#F87171' : '#64748B';
    const renderTF = (label, tfData) => {
        if (!tfData) return `<div style="padding:10px; background:rgba(255,255,255,0.05); border-radius:8px; margin-bottom:8px; font-size:12px; color:#94A3B8;">${label}: داده کافی نیست</div>`;
        const c = tfData.signal.includes('BUY') ? '#10B981' : tfData.signal.includes('SELL') ? '#EF4444' : '#64748B';
        const ind = tfData.indicators || {};
        const bd = tfData.breakdown || {};
        const bdItems = [
            {k: 'technical', label: '🎯 تکنیکال', max: 50},
            {k: 'momentum', label: '⚡ مومنتوم', max: 95},
            {k: 'volume', label: '📊 حجم', max: 25},
            {k: 'patterns', label: '🧩 الگو', max: 15},
        ];
        const bd_html = bd.technical ? `<div style="margin-top:6px; padding:6px 8px; background:rgba(15,23,42,0.5); border-radius:6px; font-size:10px; color:#CBD5E1; line-height:1.8;">${bdItems.map(it => {
            const b = bd[it.k] || {net: 0};
            const n = b.net || 0;
            const pct = Math.max(0, Math.min(100, Math.round(50 + (n / it.max) * 50)));
            const col = pct > 55 ? '#10B981' : pct < 45 ? '#EF4444' : '#64748B';
            return `<span style="display:inline-block; margin:0 8px 3px 0;">${it.label}: <b style="color:${col};">${pct}%</b> <span style="color:#64748B; font-size:9px;">(${n >= 0 ? '+' : ''}${n})</span></span>`;
        }).join('')}</div>` : '';
        return `<div style="padding:12px; background:rgba(255,255,255,0.05); border-radius:10px; margin-bottom:10px; border-right:4px solid ${c};">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
                <span style="font-weight:bold; font-size:13px; color:#E2E8F0;">${label}</span>
                <span style="color:${c}; font-weight:bold; font-size:12px;">${tfData.label} (${tfData.strength})</span>
            </div>
            <div style="font-size:11px; color:#94A3B8; line-height:1.9;">
                <div>RSI: <b>${ind.rsi || '-'}</b> · ADX: <b>${ind.adx || '-'}</b> · ATR: <b>${ind.atr_pct || '-'}%</b> · حجم: <b>${ind.vol_ratio || '-'}x</b></div>
                <div>Supertrend: <b>${ind.supertrend === 1 ? '▲ صعودی' : ind.supertrend === -1 ? '▼ نزولی' : '-'}</b> · ساختار: <b>${ind.structure || '-'}</b></div>
            </div>
            ${bd_html}
            ${tfData.reasons_bull && tfData.reasons_bull.length ? `<div style="font-size:11px; color:#10B981; margin-top:6px; background:rgba(16,185,129,0.1); padding:6px; border-radius:6px;">✅ ${tfData.reasons_bull.join(' · ')}</div>` : ''}
            ${tfData.reasons_bear && tfData.reasons_bear.length ? `<div style="font-size:11px; color:#EF4444; margin-top:6px; background:rgba(239,68,68,0.1); padding:6px; border-radius:6px;">⚠️ ${tfData.reasons_bear.join(' · ')}</div>` : ''}
        </div>`;
    };
    let html = `
        <div class="glass-card" style="background:rgba(6,182,212,0.08); border:1px solid ${sigColor};">
            <div style="text-align:center;">
                <div style="font-size:11px; color:#94A3B8; margin-bottom:5px;">سیگنال تجمیعی ۴ تایم‌فریم</div>
                <div style="font-size:20px; font-weight:bold; color:${sigColor};">${d.label}</div>
                <div style="font-size:32px; font-weight:bold; color:${sigColor}; margin-top:4px;">${d.confidence.toFixed(0)}%</div>
            </div>
        </div>
        ${renderTF('کوتاه‌مدت (۱۵ دقیقه)', d.timeframes.short_15m)}
        ${renderTF('میان‌مدت (۱ ساعته)', d.timeframes.medium_1h)}
        ${renderTF('بلندمدت (۴ ساعته)', d.timeframes.long_4h)}
        ${renderTF('کلان (۱ روزه)', d.timeframes.macro_1d)}
        <div id="signal-winrate-card" class="glass-card" style="border-right:3px solid #8B5CF6;">
            <div style="font-size:11px; color:#8B5CF6; text-align:center;">
                <i class="fas fa-spinner fa-spin"></i> در حال دریافت آمار تاریخی...
            </div>
        </div>
        <div class="glass-card" style="text-align:center;">
            <a href="https://www.tradingview.com/chart/?symbol=BINANCE:${d.symbol}" target="_blank" style="color:#06B6D4; text-decoration:none; font-size:13px;">
                <i class="fas fa-chart-line"></i> مشاهده چارت TradingView
            </a>
        </div>`;
    body.innerHTML = html;

    const setupType = (d.overall || '').startsWith('BUY') ? 'LONG' :
                      (d.overall || '').startsWith('SELL') ? 'SHORT' : 'NEUTRAL';
    safeFetch(`${API_URL}/signals/winrate/${setupType}?days=30`, {}, 5000)
        .then(r => r.json())
        .then(wr => {
            const el = document.getElementById('signal-winrate-card');
            if (!el) return;
            if (wr.error) {
                el.innerHTML = `<div style="font-size:11px; color:#EF4444; text-align:center;">خطا در آمار</div>`;
                return;
            }
            if (wr.has_data) {
                const color = wr.win_rate >= 55 ? '#10B981' : wr.win_rate >= 45 ? '#F59E0B' : '#EF4444';
                el.innerHTML = `
                    <div style="font-size:12px; color:#8B5CF6; margin-bottom:8px;">📊 عملکرد تاریخی ستاپ ${setupType} (${wr.days} روز)</div>
                    <div style="display:flex; justify-content:space-between; font-size:13px;">
                        <span>نرخ برد:</span>
                        <span style="color:${color}; font-weight:bold;">${wr.win_rate}%</span>
                    </div>
                    <div style="display:flex; justify-content:space-between; font-size:11px; color:#94A3B8; margin-top:6px;">
                        <span>${wr.wins} برد</span>
                        <span>${wr.losses} باخت</span>
                        <span>از ${wr.total} سیگنال</span>
                    </div>`;
            } else {
                el.innerHTML = `<div style="font-size:11px; color:#64748B; text-align:center; padding:8px;">
                    📊 داده تاریخی کافی نیست (${wr.total}/5 سیگنال)</div>`;
            }
        })
        .catch(() => {
            const el = document.getElementById('signal-winrate-card');
            if (el) el.innerHTML = `<div style="font-size:11px; color:#64748B; text-align:center;">آمار در دسترس نیست</div>`;
        });
}

// ================= 🆕 Advisor =================
let advisorChartInstance = null;

async function openAdvisor(symbol) {
    const modal = document.getElementById('advisor-modal');
    const title = document.getElementById('advisor-title');
    const body = document.getElementById('advisor-body');
    if (!modal) return;
    modal.style.display = 'block'; document.body.style.overflow = 'hidden';
    title.innerText = symbol.replace('USDT', '') + ' — تحلیل جامع';
    body.innerHTML = '<p style="color:#94A3B8; text-align:center;"><i class="fas fa-spinner fa-spin"></i> در حال تحلیل...</p>';
    let entry = null;
    try { const st = await safeFetch(`${API_URL}/status`, {}, 8000).then(r => r.json()); if (st.in_position && st.active_symbol === symbol) entry = st.entry_price; } catch (e) {}
    if (!entry) {
        try { const j = await safeFetch(`${API_URL}/journal?bot=ALL&page=1`, {}, 8000).then(r => r.json());
            const last = (j.trades || []).find(t => t.symbol === symbol && (t.type.includes('long') || t.type.includes('grid_buy')));
            if (last) entry = parseFloat(last.entry);
        } catch (e) {}
    }
    const url = `${API_URL}/advisor/analyze/${symbol}` + (entry ? `?entry=${entry}` : '');
    try {
        const res = await safeFetch(url, {}, 60000);
        const data = await res.json();
        if (data.error) { body.innerHTML = `<p style="color:#EF4444; text-align:center;">خطا: ${data.error}</p>`; return; }
        renderAdvisorModal(data);
    } catch (e) { body.innerHTML = `<p style="color:#EF4444; text-align:center;">خطا: ${e.message}</p>`; }
}

function closeAdvisorModal() {
    document.getElementById('advisor-modal').style.display = 'none';
    document.body.style.overflow = '';
    if (advisorChartInstance) { advisorChartInstance.destroy(); advisorChartInstance = null; }
}

function renderAdvisorModal(d) {
    const body = document.getElementById('advisor-body');
    const fmt = (n) => n ? Number(n).toLocaleString(undefined, { maximumFractionDigits: 6 }) : '-';
    const cur = d.current_price; const pnl = d.pnl_percent;
    const pnlStr = pnl !== null ? `${pnl >= 0 ? '+' : ''}${pnl}%` : null;
    const pnlColor = pnl === null ? '#94A3B8' : (pnl >= 0 ? '#10B981' : '#EF4444');
    
    let advisorBanners = '';
    if (d.advisor_mode === 'spot_long_management') {
        advisorBanners += `<div class="glass-card" style="background:rgba(59,130,246,0.12); border:1px solid #3B82F6; font-size:11px; color:#CBD5E1; line-height:1.8;">
            ℹ️ <b>حالت مشاوره:</b> این تحلیل فقط برای <b>دارایی‌های اسپات (Long / نگهداری / خروج)</b> است — ربات سیگنال شورت (Short) صادر نمی‌کند.
        </div>`;
    }
    if (d.range_veto_active && d.setup_type !== 'RANGE') {
        advisorBanners += `<div class="glass-card" style="background:rgba(245,158,11,0.15); border:1px solid #F59E0B; font-size:12px; color:#FBBF24; font-weight:bold;">
            ⏸ گیت ضد رِنج فعال است: ${(d.range_veto_reasons || []).join(' · ')} — ورود جدید توصیه نمی‌شود.
        </div>`;
    }
    if (d.conflict_warning) {
        advisorBanners += `<div class="glass-card" style="background:rgba(239,68,68,0.12); border:1px solid #EF4444; font-size:12px; color:#FCA5A5; line-height:1.8;">
            ${d.conflict_warning}
        </div>`;
    }
    let setupBanner = '';
    if (d.setup_type) {
        const stColor = d.setup_color || '#64748B';
        setupBanner = `<div class="glass-card" style="background:${stColor}22; border:2px solid ${stColor}; text-align:center;">
            <div style="font-size:11px; color:#94A3B8;">وضعیت بازار</div>
            <div style="font-size:18px; font-weight:bold; color:${stColor}; margin:6px 0;">${d.setup_label_fa || '⏸'}</div>
            <div style="font-size:11px; color:#CBD5E1;">${d.setup_reason || ''}</div>
        </div>`;
        if (d.setup_type === 'SHORT') {
            setupBanner += `<div class="glass-card" style="background:rgba(239,68,68,0.12); border:1px solid #EF4444; font-size:11px; color:#FCA5A5; line-height:1.8;">
                ⚠️ <b>توجه:</b> شورت فقط اطلاعاتی است — ربات زنده فعلاً فقط لانگ اسپات معامله می‌کند (PAPER).
            </div>`;
        }
        if (d.setup_type === 'RANGE') {
            setupBanner += `<div class="glass-card" style="background:rgba(245,158,11,0.12); border:1px solid #F59E0B; font-size:11px; color:#FBBF24; line-height:1.8;">
                ⏸ <b>بازار رِنج:</b> بهتر است از ورود خودداری کنید تا شکست معتبر با حجم رخ دهد.
            </div>`;
        }
    }
    let html = setupBanner + advisorBanners + `<div class="glass-card" style="background:rgba(6,182,212,0.1); border-right:4px solid ${d.recommendation_color};">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
            <div><div style="font-size:11px; color:#94A3B8;">قیمت فعلی</div><div style="font-size:22px; font-weight:bold; color:#E2E8F0;">$${fmt(cur)}</div></div>
            ${pnlStr ? `<div style="text-align:left;"><div style="font-size:11px; color:#94A3B8;">سود/ضرر شما (ورود $${fmt(d.entry_price)})</div><div style="font-size:22px; font-weight:bold; color:${pnlColor};">${pnlStr}</div></div>` : ''}
        </div>
        <div style="font-size:12px; color:#CBD5E1; line-height:1.9;">${d.summary || ''}</div>
    </div>
    <div class="glass-card" style="background:${d.recommendation_color}22; border:2px solid ${d.recommendation_color}; text-align:center;">
        <div style="font-size:11px; color:#94A3B8; margin-bottom:5px;">توصیه تحلیلگر</div>
        <div style="font-size:22px; font-weight:bold; color:${d.recommendation_color};">${d.recommendation_label}</div>
        <div style="font-size:12px; color:#94A3B8; margin-top:6px;">اطمینان: ${d.confidence}% · امتیاز: ${d.score >= 0 ? '+' : ''}${d.score}</div>
    </div>`;
    if (d.position_action_label) {
        html += `<div class="glass-card" style="background:${d.position_action_color}18; border-right:4px solid ${d.position_action_color};">
            <div style="font-size:11px; color:#94A3B8; margin-bottom:5px;">🎯 توصیه عملی</div>
            <div style="font-size:15px; font-weight:bold; color:${d.position_action_color};">${d.position_action_label}</div>
        </div>`;
    }
    html += `<div class="glass-card" style="border-right:3px solid #3B82F6;">
        <div style="font-size:12px; color:#3B82F6; margin-bottom:10px;"><i class="fas fa-chart-line"></i> نمودار با سطوح</div>
        <div style="position:relative; height:300px;"><canvas id="advisor-chart"></canvas></div>
    </div>`;
    const isBearishAdvice = (d.recommendation === 'SELL' || d.recommendation === 'REDUCE' || d.score <= -20);
    const setupT = d.setup_type || 'WAIT';
    const levelsTitle = setupT === 'SHORT' ? 'سطوح ورود شورت (SL بالا / TP پایین)' :
                        setupT === 'RANGE' ? 'محدوده رِنج (در کارت بعدی)' :
                        setupT === 'WAIT' ? 'سطوح پیشنهادی (در صورت تغییر روند)' :
                        'سطوح ورود لانگ (SL پایین / TP بالا)';
    if (d.setup_type !== 'RANGE' && d.levels && d.levels.sl > 0) { if (d.setup_type !== 'RANGE' && d.levels && d.levels.sl > 0) { html += `<div class="glass-card" style="border-right:3px solid #F59E0B;">
        <div style="font-size:12px; color:#F59E0B; margin-bottom:10px;">${levelsTitle}</div>
        <div style="display:flex; justify-content:space-between; font-size:13px; margin-bottom:6px;"><span>حد ضرر (SL):</span><span style="color:#EF4444; font-weight:bold;">$${fmt(d.levels.sl)}</span></div>
        <div style="display:flex; justify-content:space-between; font-size:13px; margin-bottom:6px;"><span>هدف اول (TP1):</span><span style="color:#10B981; font-weight:bold;">$${fmt(d.levels.tp1)}</span></div>
        <div style="display:flex; justify-content:space-between; font-size:13px; margin-bottom:6px;"><span>هدف دوم (TP2):</span><span style="color:#10B981; font-weight:bold;">$${fmt(d.levels.tp2)}</span></div>
        <div style="display:flex; justify-content:space-between; font-size:13px;"><span>هدف سوم (TP3):</span><span style="color:#10B981; font-weight:bold;">$${fmt(d.levels.tp3)}</span></div>
    </div>`; } }
        // 🆕 R:R + Position Sizing
    const rr_raw = d.levels?.risk_reward_raw || 0;
    const rr_net = d.levels?.risk_reward_net || 0;
    const sl_v = d.levels?.sl || 0;
    const cur_v = d.current_price || 0;
    const setupTypeRR = d.setup_type || 'WAIT';
    const hasLevelsRR = (setupTypeRR === 'LONG' || setupTypeRR === 'SHORT') && rr_raw > 0 && sl_v > 0;
    if (!hasLevelsRR && setupTypeRR !== 'RANGE') {
        html += `<div class="glass-card" style="border-right:3px solid #F97316;">
            <div style="font-size:12px; color:#F97316; margin-bottom:8px;">🎯 توصیه اجرایی (اسپات)</div>
            <div style="font-size:12px; color:#CBD5E1; line-height:1.9;">
                سیگنال فعلی <b>نزولی / کاهشی</b> است. در حالت اسپات، اقدامی برای <b>باز کردن پوزیشن جدید</b> وجود ندارد؛ اگر دارایی دارید، <b>کاهش تدریجی / خروج</b> بررسی شود. سطوح TP1/TP2/TP3 بالا فقط اهداف احتمالی در صورت برگشت (Long) هستند و برای شورت نیستند.
            </div>
        </div>`;
    } else if (rr_raw > 0 && sl_v > 0) {
        const riskPct = Math.abs((cur_v - sl_v) / cur_v * 100);
        const ps1 = d.position_sizing_1pct;
        const ps2 = d.position_sizing_2pct;
        const rrBad = rr_net < 1.0;
        const rrColor = rr_net >= 1.2 ? '#10B981' : rr_net >= 1.0 ? '#F59E0B' : '#EF4444';
        html += `<div class="glass-card" style="border-right:3px solid ${rrColor};">
            <div style="font-size:12px; color:#10B981; margin-bottom:10px;">📐 نسبت ریسک/ریوارد و حجم پیشنهادی</div>
            <div style="display:flex; justify-content:space-between; font-size:13px; margin-bottom:6px;">
                <span>R:R خام (TP1):</span>
                <span style="color:${rr_raw >= 1.5 ? '#10B981' : rr_raw >= 1.0 ? '#F59E0B' : '#EF4444'}; font-weight:bold;">1 : ${rr_raw.toFixed(2)}</span>
            </div>
            <div style="display:flex; justify-content:space-between; font-size:13px; margin-bottom:6px;">
                <span>R:R پس از کارمزد:</span>
                <span style="color:${rrColor}; font-weight:bold;">1 : ${rr_net.toFixed(2)}</span>
            </div>
            <div style="font-size:11px; color:#94A3B8; margin:8px 0; border-top:1px solid #334155; padding-top:8px;">
                فاصله تا SL: <b>${riskPct.toFixed(2)}%</b>
            </div>`;
        if (rrBad) {
            html += `<div style="background:${rr_net < 0 ? '#EF444422' : '#F59E0B22'}; border:1px solid ${rr_net < 0 ? '#EF4444' : '#F59E0B'}; padding:10px; border-radius:8px; margin-top:8px; color:${rr_net < 0 ? '#EF4444' : '#F59E0B'}; font-size:12px; line-height:1.7;">
                <div style="font-weight:bold; margin-bottom:4px;">${rr_net < 0 ? '🚫 R:R پس از کارمزد منفی' : '⚠️ R:R ضعیف (زیر ۱)'}</div>
                <div>این ستاپ ${rr_net < 0 ? 'حتی با رسیدن به TP1 ضرر می‌دهد' : 'به‌اندازه کافی سود نمی‌دهد'} — <b>ورود توصیه نمی‌شود</b>.</div>
                <div style="margin-top:4px; font-size:11px;">دلیل: R:R خام ${rr_raw.toFixed(2)} است ولی کارمزد ۰.۷٪ رفت‌وبرگشت (و اسلیپیج) آن را به ${rr_net.toFixed(2)} کاهش داد.</div>
            </div>`;
        } else if (ps1) {
            const risk1 = ps1.risk_amount_actual ?? ps1.risk_amount_target ?? ps1.risk_amount ?? 0;
            const target1 = ps1.risk_amount_target ?? 0;
            html += `<div style="font-size:11px; color:#CBD5E1; line-height:1.9;">
                <div>📊 <b>با ریسک ۱٪</b>${ps1.capped_by_spot ? ` (هدف $${fmt(target1)} → واقعی $${fmt(risk1)})` : `: $${fmt(risk1)}`}:</div>
                <div>حجم: <b>${Number(ps1.qty).toFixed(8)}</b> | ارزش: <b>$${fmt(ps1.notional)}</b></div>
                <div>کارمزد ورود+خروج: <b>$${fmt(ps1.total_fees_rt)}</b></div>
                ${ps1.capped_by_spot ? `<div style="color:#F59E0B; margin-top:4px;">⚠️ ${ps1.warning || 'حجم به سقف اسپات محدود شد'}</div>` : ''}
            </div>`;
        }
        if (!rrBad && ps2) {
            const risk2 = ps2.risk_amount_actual ?? ps2.risk_amount_target ?? ps2.risk_amount ?? 0;
            const target2 = ps2.risk_amount_target ?? 0;
            html += `<div style="font-size:11px; color:#CBD5E1; line-height:1.9; margin-top:6px; padding-top:6px; border-top:1px dashed #334155;">
                <div>📊 <b>با ریسک ۲٪</b>${ps2.capped_by_spot ? ` (هدف $${fmt(target2)} → واقعی $${fmt(risk2)})` : `: $${fmt(risk2)}`}:</div>
                <div>حجم: <b>${Number(ps2.qty).toFixed(8)}</b> | ارزش: <b>$${fmt(ps2.notional)}</b></div>
                <div>کارمزد ورود+خروج: <b>$${fmt(ps2.total_fees_rt)}</b></div>
                ${ps2.capped_by_spot ? `<div style="color:#F59E0B; margin-top:4px;">⚠️ ${ps2.warning || 'حجم به سقف اسپات محدود شد'}</div>` : ''}
            </div>`;
        }
        html += `</div>`;
    }
if (setupTypeRR === 'RANGE' && d.range_bounds) {
        const rb = d.range_bounds;
        html += `<div class="glass-card" style="border-right:3px solid #F59E0B;">
            <div style="font-size:12px; color:#F59E0B; margin-bottom:10px;">📏 محدوده رِنج</div>
            <div style="display:flex; justify-content:space-between; font-size:13px; margin-bottom:6px;">
                <span>حمایت (خرید):</span>
                <span style="color:#10B981; font-weight:bold;">$${fmt(rb.support)}</span>
            </div>
            <div style="display:flex; justify-content:space-between; font-size:13px; margin-bottom:6px;">
                <span>مقاومت (فروش):</span>
                <span style="color:#EF4444; font-weight:bold;">$${fmt(rb.resistance)}</span>
            </div>
            <div style="display:flex; justify-content:space-between; font-size:13px; margin-bottom:6px;">
                <span>وسط:</span>
                <span style="color:#94A3B8;">$${fmt(rb.mid)}</span>
            </div>
            <div style="display:flex; justify-content:space-between; font-size:13px;">
                <span>عرض رِنج:</span>
                <span style="color:#F59E0B; font-weight:bold;">${rb.width_pct}%</span>
            </div>
            <div style="font-size:11px; color:#94A3B8; margin-top:8px; line-height:1.8;">
                💡 استراتژی رِنج: خرید نزدیک حمایت، فروش نزدیک مقاومت با حجم کوچک. در صورت شکست با حجم، از رِنج خارج شوید.
            </div>
        </div>`;
    }
    if (d.patterns && d.patterns.length) {
        html += `<div class="glass-card" style="border-right:3px solid #8B5CF6;"><div style="font-size:12px; color:#8B5CF6; margin-bottom:10px;"><i class="fas fa-shapes"></i> الگوهای شناسایی‌شده</div>`;
        d.patterns.forEach(p => {
            const p_color = p.type === 'bullish' ? '#10B981' : p.type === 'bearish' ? '#EF4444' : '#F59E0B';
            html += `<div style="padding:10px; background:rgba(255,255,255,0.05); border-radius:8px; margin-bottom:8px; border-right:3px solid ${p_color};">
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:4px;"><span style="font-weight:bold; color:${p_color}; font-size:13px;">${p.name_fa}</span><span style="font-size:10px; padding:2px 6px; border-radius:4px; background:${p_color}22; color:${p_color};">${p.confirmed ? 'تأیید شده' : 'در انتظار'}</span></div>
                <div style="font-size:11px; color:#94A3B8;">${p.desc}</div>
            </div>`;
        });
        html += `</div>`;
    }
    if (d.reasons && d.reasons.length) {
        html += `<div class="glass-card" style="border-right:3px solid #64748B;"><div style="font-size:12px; color:#64748B; margin-bottom:10px;">دلایل تحلیل</div>`;
        d.reasons.forEach(r => {
            const r_color = r.type === 'bull' ? '#10B981' : r.type === 'bear' ? '#EF4444' : '#94A3B8';
            const icon = r.type === 'bull' ? '✅' : r.type === 'bear' ? '⚠️' : 'ℹ️';
            html += `<div style="font-size:12px; color:#E2E8F0; margin-bottom:6px; padding:6px 8px; background:${r_color}11; border-radius:6px;">${icon} ${r.text}</div>`;
        });
        html += `</div>`;
    }
    html += `<div class="glass-card" style="text-align:center;">
        <a href="https://www.tradingview.com/chart/?symbol=BINANCE:${d.symbol}" target="_blank" style="color:#06B6D4; text-decoration:none; font-size:13px;">
            <i class="fas fa-chart-line"></i> مشاهده چارت کامل در TradingView
        </a>
    </div>`;
    body.innerHTML = html;
    drawAdvisorChart(d);
}

function drawAdvisorChart(d) {
    const canvas = document.getElementById('advisor-chart');
    if (!canvas || !d.chart) return;
    if (advisorChartInstance) advisorChartInstance.destroy();
    const closes = d.chart.closes;
    const labels = d.chart.times.map(t => new Date(t * 1000).toLocaleTimeString('fa-IR', { hour: '2-digit', minute: '2-digit' }));
    const datasets = [{ label: 'قیمت', data: closes, borderColor: '#3B82F6', backgroundColor: 'rgba(59,130,246,0.1)', borderWidth: 2, pointRadius: 0, tension: 0.2, fill: true }];
    const addLine = (value, label, color) => { if (!value) return; datasets.push({ label, data: closes.map(() => value), borderColor: color, borderWidth: 1.5, borderDash: [6, 4], pointRadius: 0, fill: false, tension: 0 }); };
    addLine(d.entry_price, 'ورود', '#F59E0B');
    addLine(d.levels.sl, 'SL', '#EF4444');
    addLine(d.levels.tp1, 'TP1', '#10B981');
    addLine(d.levels.tp2, 'TP2', '#34D399');
    addLine(d.levels.support_levels?.[0]?.level, 'حمایت', '#22D3EE');
    addLine(d.levels.resistance_levels?.[0]?.level, 'مقاومت', '#F97316');
    advisorChartInstance = new Chart(canvas.getContext('2d'), {
        type: 'line',
        data: { labels, datasets },
        options: {
            responsive: true, maintainAspectRatio: false, interaction: { mode: 'index', intersect: false },
            plugins: { legend: { display: true, position: 'bottom', labels: { color: '#CBD5E1', font: { family: 'Tahoma', size: 10 }, boxWidth: 12 } } },
            scales: {
                x: { ticks: { color: '#64748B', font: { size: 9 }, maxTicksLimit: 6 }, grid: { color: 'rgba(255,255,255,0.05)' } },
                y: { ticks: { color: '#64748B', font: { size: 10 } }, grid: { color: 'rgba(255,255,255,0.05)' } }
            }
        }
    });
}


// ================= 🆕 Phase 2B-6: Performance Analytics =================
let equityChartInstance = null;

async function fetchPerformanceAnalytics() {
  const c = document.getElementById('performance-body');
  if (!c) return;
  try {
    const r = await safeFetch(`${API_URL}/analytics/performance?days=90`, {}, 12000);
    const d = await r.json();
    if (d.error) { c.innerHTML = `<p style="color:#EF4444; font-size:12px;">خطا: ${d.error}</p>`; return; }
    if (!d.has_data) {
      c.innerHTML = `<p style="color:#94A3B8; text-align:center; font-size:12px;">
        هنوز معامله‌ای ثبت نشده — پس از اولین معامله بسته‌شده، منحنی سرمایه رسم می‌شود.</p>`;
      return;
    }
    let html = `
      <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px; margin-bottom:12px;">
        <div style="background:rgba(255,255,255,0.03); border-radius:8px; padding:10px;">
          <div style="font-size:11px; color:#94A3B8;">مجموع PnL (${d.days} روز)</div>
          <div style="font-size:18px; font-weight:bold; color:${d.total_pnl >= 0 ? '#10B981' : '#EF4444'};">${d.total_pnl >= 0 ? '+' : ''}${d.total_pnl}%</div>
        </div>
        <div style="background:rgba(255,255,255,0.03); border-radius:8px; padding:10px;">
          <div style="font-size:11px; color:#94A3B8;">تعداد معاملات</div>
          <div style="font-size:18px; font-weight:bold; color:#CBD5E1;">${d.total_trades}</div>
        </div>
      </div>
      <div style="position:relative; height:220px; margin-bottom:12px;">
        <canvas id="equity-chart"></canvas>
      </div>
      <div style="display:flex; justify-content:space-between; font-size:11px; color:#94A3B8; margin-bottom:12px;">
        <span>🔥 بیشترین برد متوالی: <b style="color:#10B981;">${d.streaks.max_win}</b></span>
        <span>❄️ بیشترین باخت متوالی: <b style="color:#EF4444;">${d.streaks.max_loss}</b></span>
      </div>`;

    // Per strategy
    if (d.per_strategy && Object.keys(d.per_strategy).length) {
      html += `<div style="margin-bottom:12px;"><div style="font-size:12px; color:#06B6D4; margin-bottom:8px;">📊 تفکیک استراتژی‌ها</div>`;
      Object.entries(d.per_strategy).forEach(([k, s]) => {
        const pnlColor = s.total_pnl >= 0 ? '#10B981' : '#EF4444';
        const wrColor = s.win_rate >= 55 ? '#10B981' : s.win_rate >= 45 ? '#F59E0B' : '#EF4444';
        html += `<div style="background:rgba(255,255,255,0.03); border-radius:8px; padding:8px 10px; margin-bottom:6px; display:flex; justify-content:space-between; align-items:center; font-size:12px;">
          <div><b style="color:#E2E8F0; text-transform:uppercase;">${k}</b>
            <span style="color:#64748B; font-size:10px;"> (${s.trades} معامله)</span></div>
          <div style="text-align:left;">
            <span style="color:${wrColor}; font-weight:bold;">WR ${s.win_rate}%</span> ·
            <span style="color:${pnlColor}; font-weight:bold;">${s.total_pnl >= 0 ? '+' : ''}${s.total_pnl}%</span>
          </div>
        </div>`;
      });
      html += `</div>`;
    }

    // Monthly
    if (d.monthly && Object.keys(d.monthly).length) {
      html += `<div><div style="font-size:12px; color:#A78BFA; margin-bottom:8px;">🗓 عملکرد ماهانه</div>`;
      Object.entries(d.monthly).sort().reverse().forEach(([mk, m]) => {
        const pc = m.pnl >= 0 ? '#10B981' : '#EF4444';
        html += `<div style="display:flex; justify-content:space-between; font-size:11px; padding:4px 0; border-bottom:1px solid rgba(255,255,255,0.05);">
          <span style="color:#CBD5E1;">${mk}</span>
          <span style="color:#94A3B8;">${m.trades} معامله · WR ${m.win_rate}%</span>
          <span style="color:${pc}; font-weight:bold;">${m.pnl >= 0 ? '+' : ''}${m.pnl}%</span>
        </div>`;
      });
      html += `</div>`;
    }

    c.innerHTML = html;

    // Draw equity chart
    const cv = document.getElementById('equity-chart');
    if (cv && d.equity_curve && d.equity_curve.length) {
      if (equityChartInstance) equityChartInstance.destroy();
      const labels = d.equity_curve.map((x, i) => x.date ? x.date.slice(5, 16) : `#${i+1}`);
      const data = d.equity_curve.map(x => x.cum_pnl);
      equityChartInstance = new Chart(cv.getContext('2d'), {
        type: 'line',
        data: {
          labels: labels,
          datasets: [{
            label: 'سود/ضرر تجمعی (%)',
            data: data,
            borderColor: '#10B981',
            backgroundColor: 'rgba(16,185,129,0.12)',
            borderWidth: 2,
            pointRadius: 0,
            tension: 0.25,
            fill: true,
          }]
        },
        options: {
          responsive: true, maintainAspectRatio: false,
          plugins: { legend: { display: false } },
          scales: {
            x: { ticks: { color: '#64748B', font: { size: 9 }, maxTicksLimit: 6 }, grid: { color: 'rgba(255,255,255,0.04)' } },
            y: { ticks: { color: '#64748B', font: { size: 10 } }, grid: { color: 'rgba(255,255,255,0.04)' } }
          }
        }
      });
    }
  } catch (e) {
    c.innerHTML = `<p style="color:#EF4444; font-size:12px;">خطا در دریافت تحلیل عملکرد</p>`;
  }
}

// ================= راه‌اندازی =================


// ================= 🆕 Alert Management =================
async function fetchAlerts() {
  const c = document.getElementById('alerts-list-container');
  if (!c) return;
  try {
    const r = await safeFetch(`${API_URL}/alerts/list`, {}, 8000);
    const list = await r.json();
    if (!Array.isArray(list) || !list.length) {
      c.innerHTML = '<p style="color:#94A3B8; text-align:center; padding:8px;">آلارمی وجود ندارد</p>';
      return;
    }
    c.innerHTML = list.map(a => {
      const statusColor = a.active ? '#10B981' : '#64748B';
      const typeLabel = {breakout:'شکست صعودی', breakdown:'شکست نزولی', sl_near:'نزدیک SL', tp_near:'نزدیک TP'}[a.type] || a.type;
      const triggered = a.last_triggered > 0 ? new Date(a.last_triggered*1000).toLocaleString('fa-IR') : '-';
      return `<div style="display:flex; justify-content:space-between; align-items:center; padding:8px; background:rgba(255,255,255,0.03); border-radius:6px; margin-bottom:6px; border-right:2px solid ${statusColor};">
        <div style="flex:1;">
          <div style="font-weight:bold; color:#E2E8F0; font-size:12px;">${typeLabel}${a.threshold > 0 ? ' @ $'+Number(a.threshold).toLocaleString() : ''}</div>
          <div style="font-size:10px; color:#94A3B8; margin-top:2px;">آخرین شلیک: ${triggered}</div>
        </div>
        <div style="display:flex; gap:4px;">
          <button onclick="toggleAlert(${a.id})" style="padding:5px 9px; border-radius:5px; border:none; cursor:pointer; background:${a.active ? '#10B98122' : '#F59E0B22'}; color:${a.active ? '#10B981' : '#F59E0B'}; font-size:11px; font-family:Tahoma;">
            ${a.active ? 'فعال' : 'غیرفعال'}
          </button>
          <button onclick="deleteAlert(${a.id})" style="padding:5px 9px; border-radius:5px; border:none; cursor:pointer; background:#EF444422; color:#EF4444; font-size:11px;">
            ✕
          </button>
        </div>
      </div>`;
    }).join('');
  } catch (e) {
    c.innerHTML = '<p style="color:#EF4444; text-align:center; padding:8px;">خطا در دریافت آلارم‌ها</p>';
  }
}

async function addAlert() {
  const type = document.getElementById('alert-type')?.value;
  const threshold = parseFloat(document.getElementById('alert-threshold')?.value || '0');
  const cooldown = parseInt(document.getElementById('alert-cooldown')?.value || '1800');
  const oneShot = document.getElementById('alert-oneshot')?.checked;
  if (!type) return alert('لطفاً نوع آلارم را انتخاب کنید');
  if ((type === 'breakout' || type === 'breakdown') && !threshold) {
    return alert('لطفاً قیمت آستانه را وارد کنید');
  }
  try {
    const r = await fetch(`${API_URL}/alerts/add`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({symbol: 'BTCUSDT', type, threshold, cooldown, one_shot: oneShot})
    });
    const d = await r.json();
    if (d.status === 'success' || d.id) {
      const th = document.getElementById('alert-threshold');
      if (th) th.value = '';
      fetchAlerts();
      alert('✅ آلارم ثبت شد');
    } else {
      alert('خطا: ' + (d.error || 'ناشناخته'));
    }
  } catch (e) { alert('خطا در ارتباط با سرور'); }
}

async function toggleAlert(id) {
  try {
    await fetch(`${API_URL}/alerts/toggle/${id}`, {method: 'POST'});
    fetchAlerts();
  } catch (e) { alert('خطا'); }
}

async function deleteAlert(id) {
  if (!confirm('این آلارم حذف شود؟')) return;
  try {
    await fetch(`${API_URL}/alerts/delete/${id}`, {method: 'POST'});
    fetchAlerts();
  } catch (e) { alert('خطا'); }
}




// ================= 🆕 Risk Management Dashboard =================
async function fetchRiskDashboard() {
  const c = document.getElementById('risk-dashboard-body');
  if (!c) return;
  try {
    const r = await safeFetch(`${API_URL}/risk_dashboard`, {}, 10000);
    const d = await r.json();
    if (d.error) {
      c.innerHTML = `<p style="color:#EF4444; font-size:12px;">خطا: ${d.error}</p>`;
      return;
    }
    const daily_used = d.daily_loss_used_pct || 0;
    const daily_bar_color = daily_used >= 80 ? '#EF4444' : daily_used >= 50 ? '#F59E0B' : '#10B981';
    const ror = d.risk_of_ruin_pct;
    const ror_color = ror === null ? '#64748B' : ror >= 50 ? '#EF4444' : ror >= 10 ? '#F59E0B' : '#10B981';
    const ror_text = ror === null ? '—' : `${Number(ror).toFixed(1)}%`;
    const rf = d.recovery_factor;
    const rf_color = rf === null ? '#64748B' : rf >= 2 ? '#10B981' : rf >= 1 ? '#F59E0B' : '#EF4444';
    const rf_text = rf === null ? '—' : Number(rf).toFixed(2);

    let html = `
      <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px; margin-bottom:10px;">
        <div style="background:rgba(255,255,255,0.03); border-radius:8px; padding:10px;">
          <div style="font-size:11px; color:#94A3B8;">موجودی فعلی</div>
          <div style="font-size:16px; font-weight:bold; color:#3B82F6;">$${Number(d.equity).toFixed(2)}</div>
        </div>
        <div style="background:rgba(255,255,255,0.03); border-radius:8px; padding:10px;">
          <div style="font-size:11px; color:#94A3B8;">پوزیشن باز</div>
          <div style="font-size:16px; font-weight:bold; color:${d.open_positions > 0 ? '#F59E0B' : '#64748B'};">${d.open_positions}</div>
        </div>
      </div>
      <div style="background:rgba(255,255,255,0.03); border-radius:8px; padding:10px; margin-bottom:10px;">
        <div style="display:flex; justify-content:space-between; font-size:12px; margin-bottom:6px;">
          <span>ضرر روزانه</span>
          <span style="font-weight:bold; color:${d.daily_pnl_percent < 0 ? '#EF4444' : (d.daily_pnl_percent > 0 ? '#10B981' : '#64748B')};">${d.daily_pnl_percent === 0 ? '0' : (d.daily_pnl_percent > 0 ? '+' : '') + d.daily_pnl_percent}%</span>
        </div>
        <div style="background:rgba(255,255,255,0.08); height:8px; border-radius:4px; overflow:hidden;">
          <div style="background:${daily_bar_color}; height:100%; width:${Math.min(100, daily_used)}%; transition:width .3s;"></div>
        </div>
        <div style="font-size:10px; color:#94A3B8; margin-top:4px;" dir="rtl">استفاده از حد <span dir="ltr">${Math.abs(d.daily_loss_limit)}%</span>: <span dir="ltr">${daily_used}%</span></div>
      </div>
      <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px; margin-bottom:10px;">
        <div style="background:rgba(255,255,255,0.03); border-radius:8px; padding:10px;">
          <div style="font-size:11px; color:#94A3B8;">PnL هفتگی</div>
          <div style="font-size:14px; font-weight:bold; color:${d.weekly_pnl < 0 ? '#EF4444' : (d.weekly_pnl > 0 ? '#10B981' : '#64748B')};">${d.weekly_pnl === 0 ? '0' : (d.weekly_pnl > 0 ? '+' : '') + d.weekly_pnl}%</div>
        </div>
        <div style="background:rgba(255,255,255,0.03); border-radius:8px; padding:10px;">
          <div style="font-size:11px; color:#94A3B8;">حداکثر افت (DD)</div>
          <div style="font-size:14px; font-weight:bold; color:${d.max_drawdown_pct > 0 ? '#EF4444' : '#64748B'};">${d.max_drawdown_pct > 0 ? '-' + d.max_drawdown_pct : '0'}%</div>
        </div>
      </div>
      <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px; margin-bottom:10px;">
        <div style="background:rgba(255,255,255,0.03); border-radius:8px; padding:10px;">
          <div style="font-size:11px; color:#94A3B8;">Recovery Factor</div>
          <div style="font-size:14px; font-weight:bold; color:${rf_color};">${rf_text}</div>
        </div>
        <div style="background:rgba(255,255,255,0.03); border-radius:8px; padding:10px;">
          <div style="font-size:11px; color:#94A3B8;">Risk of Ruin</div>
          <div style="font-size:14px; font-weight:bold; color:${ror_color};">${ror_text}</div>
        </div>
      </div>
      <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px; margin-bottom:10px;">
        <div style="background:rgba(255,255,255,0.03); border-radius:8px; padding:10px;">
          <div style="font-size:11px; color:#94A3B8;">معاملات امروز</div>
          <div style="font-size:14px; font-weight:bold; color:${d.daily_trades_count >= d.max_daily_trades * 0.75 ? '#F59E0B' : '#CBD5E1'};"><span dir="ltr">${d.daily_trades_count} / ${d.max_daily_trades}</span></div>
        </div>
        <div style="background:rgba(255,255,255,0.03); border-radius:8px; padding:10px;">
          <div style="font-size:11px; color:#94A3B8;">باخت متوالی</div>
          <div style="font-size:14px; font-weight:bold; color:${d.consecutive_losses >= 2 ? '#EF4444' : '#CBD5E1'};"><span dir="ltr">${d.consecutive_losses} / ${d.max_consecutive_losses}</span></div>
        </div>
      </div>`;

    if (d.total_trades > 0) {
      html += `<div style="background:rgba(255,255,255,0.03); border-radius:8px; padding:10px; margin-bottom:10px;">
        <div style="font-size:11px; color:#94A3B8; margin-bottom:6px;">آمار کل (${d.total_trades} معامله)</div>
        <div style="display:grid; grid-template-columns:1fr 1fr 1fr; gap:6px; font-size:11px;">
          <div><span style="color:#94A3B8;">WR:</span> <b style="color:#10B981;">${d.win_rate}%</b></div>
          <div><span style="color:#94A3B8;">PF:</span> <b style="color:#3B82F6;">${d.profit_factor}</b></div>
          <div><span style="color:#94A3B8;">Exp:</span> <b style="color:${d.expectancy_pct < 0 ? '#EF4444' : (d.expectancy_pct > 0 ? '#10B981' : '#64748B')};">${d.expectancy_pct === 0 ? '0' : (d.expectancy_pct > 0 ? '+' : '') + d.expectancy_pct}%</b></div>
        </div>
      </div>`;
    }
    if (d.psychology_flags && d.psychology_flags.length > 0) {
      html += `<div style="background:rgba(239,68,68,0.1); border:1px solid #EF4444; border-radius:8px; padding:10px;">
        <div style="font-size:12px; color:#EF4444; font-weight:bold; margin-bottom:6px;">⚠️ هشدارهای روانشناسی</div>
        ${d.psychology_flags.map(f => `<div style="font-size:11px; color:#FCA5A5; margin-bottom:4px; line-height:1.7;">${f.msg}</div>`).join('')}
      </div>`;
    }
    c.innerHTML = html;
  } catch (e) {
    c.innerHTML = `<p style="color:#EF4444; font-size:12px;">خطا در دریافت داشبورد ریسک</p>`;
  }
}




// ================= 🆕 Correlation Matrix =================
async function fetchCorrelationMatrix() {
  const c = document.getElementById('correlation-card-body');
  if (!c) return;
  try {
    const r = await safeFetch(`${API_URL}/correlation_matrix`, {}, 20000);
    const d = await r.json();
    if (d.error) { c.innerHTML = `<p style="color:#EF4444;">خطا: ${d.error}</p>`; return; }
    const assets = d.assets || [];
    const matrix = d.matrix || {};
    if (!assets.length) {
      c.innerHTML = `<p style="color:#94A3B8; text-align:center; font-size:12px;">داده کافی برای محاسبه همبستگی نیست</p>`;
      return;
    }

    let table = '<table style="width:100%; border-collapse:separate; border-spacing:3px; font-size:11px;" dir="ltr">';
    table += '<tr><th style="padding:4px;"></th>';
    for (const a of assets) table += `<th style="padding:4px; color:#CBD5E1; font-weight:bold;">${a}</th>`;
    table += '</tr>';

    for (const a of assets) {
      table += `<tr><td style="padding:4px; color:#CBD5E1; font-weight:bold;">${a}</td>`;
      for (const b of assets) {
        const v = matrix[a]?.[b] ?? 0;
        let bg = '#1E293B', txt = '#64748B';
        if (a === b) { bg = '#334155'; txt = '#94A3B8'; }
        else if (v >= 0.85) { bg = '#7F1D1D'; txt = '#FEE2E2'; }
        else if (v >= 0.7) { bg = '#92400E'; txt = '#FED7AA'; }
        else if (v >= 0.4) { bg = '#1E3A5F'; txt = '#93C5FD'; }
        else if (v >= 0) { bg = '#064E3B'; txt = '#6EE7B7'; }
        else if (v >= -0.3) { bg = '#1F2937'; txt = '#9CA3AF'; }
        else { bg = '#4C1D95'; txt = '#C4B5FD'; }
        table += `<td style="padding:7px 4px; text-align:center; background:${bg}; color:${txt}; font-weight:bold; border-radius:5px;">${v.toFixed(2)}</td>`;
      }
      table += '</tr>';
    }
    table += '</table>';

    let html = table;
    // Legend
    html += `<div style="margin-top:10px; font-size:10px; color:#94A3B8; line-height:1.9; display:flex; flex-wrap:wrap; gap:8px;">
      <span><span style="display:inline-block; width:10px; height:10px; background:#7F1D1D; border-radius:2px;"></span> ≥0.85 خطر</span>
      <span><span style="display:inline-block; width:10px; height:10px; background:#92400E; border-radius:2px;"></span> 0.7-0.85 بالا</span>
      <span><span style="display:inline-block; width:10px; height:10px; background:#1E3A5F; border-radius:2px;"></span> 0.4-0.7 متوسط</span>
      <span><span style="display:inline-block; width:10px; height:10px; background:#064E3B; border-radius:2px;"></span> 0-0.4 پایین</span>
      <span><span style="display:inline-block; width:10px; height:10px; background:#4C1D95; border-radius:2px;"></span> منفی (پوشش)</span>
    </div>`;

    if (d.warnings && d.warnings.length) {
      html += `<div style="margin-top:10px; padding:8px; background:rgba(239,68,68,0.15); border:1px solid #EF4444; border-radius:6px; font-size:11px; color:#FCA5A5; line-height:1.8;">
        ${d.warnings.join('<br>')}
      </div>`;
    }
    if (d.active_positions && d.active_positions.length) {
      html += `<div style="margin-top:8px; font-size:11px; color:#94A3B8;">
        📌 پوزیشن باز فعلی: <b style="color:#10B981;">${d.active_positions.join(', ')}</b>
      </div>`;
    }
    html += `<div style="margin-top:8px; font-size:10px; color:#64748B; text-align:center;">
      محاسبه با Pearson correlation روی ${d.days_used} روز اخیر · کش ۱ ساعته
    </div>`;

    c.innerHTML = html;
  } catch (e) {
    c.innerHTML = `<p style="color:#EF4444; font-size:12px;">خطا در دریافت همبستگی</p>`;
  }
}




// ================= 🆕 Psychology Tilt Score =================
async function fetchPsychologyReport() {
  const c = document.getElementById('psychology-tilt-body');
  if (!c) return;
  try {
    const r = await safeFetch(`${API_URL}/psychology_report`, {}, 10000);
    const d = await r.json();
    if (d.error) { c.innerHTML = `<p style="color:#EF4444;">خطا: ${d.error}</p>`; return; }

    const score = d.tilt_score || 0;
    const color = d.suggested_action_color || (d.has_data === false ? '#64748B' : '#10B981');
    const circumference = 2 * Math.PI * 50;
    const offset = circumference - (score / 100) * circumference;

    let html = `
      <div style="position:relative; width:140px; height:140px; margin:0 auto 10px;">
        <svg width="140" height="140" style="transform:rotate(-90deg);">
          <circle cx="70" cy="70" r="50" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="12"/>
          <circle cx="70" cy="70" r="50" fill="none" stroke="${color}" stroke-width="12"
            stroke-dasharray="${circumference}" stroke-dashoffset="${offset}"
            stroke-linecap="round" style="transition:stroke-dashoffset .5s;"/>
        </svg>
        <div style="position:absolute; top:0; left:0; width:100%; height:100%; display:flex; flex-direction:column; align-items:center; justify-content:center;">
          <div style="font-size:28px; font-weight:bold; color:${color};">${score}</div>
          <div style="font-size:10px; color:#94A3B8;">از ۱۰۰</div>
        </div>
      </div>
      <div style="padding:10px; border-radius:8px; background:${color}22; border:1px solid ${color}; margin-bottom:10px;">
        <div style="font-size:13px; font-weight:bold; color:${color};">${d.suggested_action_label || '—'}</div>
      </div>`;

    if (d.warnings && d.warnings.length) {
      html += `<div style="text-align:right; padding:10px; background:rgba(239,68,68,0.08); border-radius:8px; margin-bottom:10px;">
        <div style="font-size:11px; color:#EF4444; font-weight:bold; margin-bottom:6px;">⚠️ هشدارها</div>
        ${d.warnings.map(w => `<div style="font-size:11px; color:#FCA5A5; line-height:1.8; margin-bottom:3px;">${w.msg}</div>`).join('')}
      </div>`;
    }

    if (d.suggested_action === 'STOP_NOW') {
      html += `<button class="btn-primary" style="width:100%; background:linear-gradient(90deg,#EF4444,#B91C1C); margin-bottom:10px;" onclick="psychologyStopBot()">
        🛑 توقف فوری ربات
      </button>`;
    }

    if (d.recent_trades && d.recent_trades.length) {
      html += `<div style="text-align:right; padding:10px; background:rgba(255,255,255,0.03); border-radius:8px;">
        <div style="font-size:11px; color:#94A3B8; margin-bottom:6px;">📜 معاملات اخیر</div>
        ${d.recent_trades.slice(0,5).map(t => {
          const c2 = t.outcome === 'WIN' ? '#10B981' : '#EF4444';
          return `<div style="display:flex; justify-content:space-between; font-size:11px; color:#CBD5E1; padding:3px 0; border-bottom:1px solid rgba(255,255,255,0.03);">
            <span>${t.symbol} <span style="color:#64748B;">${t.date}</span></span>
            <span style="color:${c2}; font-weight:bold;">${t.pnl >= 0 ? '+' : ''}${t.pnl}%</span>
          </div>`;
        }).join('')}
      </div>`;
    } else {
      html += `<div style="font-size:11px; color:#94A3B8; padding:10px;">هنوز معامله‌ای ثبت نشده — Tilt Score صفر است</div>`;
    }
    c.innerHTML = html;
  } catch (e) {
    c.innerHTML = `<p style="color:#EF4444; font-size:12px;">خطا در دریافت گزارش روانشناسی</p>`;
  }
}

async function psychologyStopBot() {
  if (!confirm('ربات و همه‌ی سشن‌ها متوقف شوند؟')) return;
  try {
    await fetch(`${API_URL}/global_stop`, { method: 'POST' });
    alert('✅ ربات متوقف شد');
    fetchPsychologyReport();
    fetchRobotLogs();
  } catch (e) { alert('خطا'); }
}


let intervalsStarted = false;
function initAppData(){
    if(localStorage.getItem('isLoggedIn')!=='true') return;
    fetchCryptoList(); fetchBotTrades(1,'ALL'); renderEmotions();
    fetchDashboardStats(); fetchRobotLogs(); fetchGridLogs(); fetchArbLogs(); fetchWalletDetails(); fetchHomeStatus();
    if(!intervalsStarted){ intervalsStarted=true;
        setInterval(fetchRobotLogs,5000); setInterval(fetchGridLogs,8000); setInterval(fetchArbLogs,8000);
        setInterval(fetchDashboardStats,10000); setInterval(fetchWalletDetails,20000);
        setInterval(fetchHomeStatus, 30000);
    }
}


// === DB-BACKED EMOTIONS & EDIT OVERRIDE ===
window.editTradeMetaFromBtn = async function(btn) {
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
        if (typeof fetchBotTrades === 'function') fetchBotTrades(currentJournalPage, currentJournalBot);
    } catch (e) { alert('خطا در ارتباط با سرور'); }
};

window.logEmotion = async function(name) {
    try {
        const r = await fetch(`${API_URL}/emotions/log`, {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({emotion: name})
        });
        const d = await r.json();
        if (d.error) { alert('خطا: ' + d.error); return; }
        await window.renderEmotions();
        alert(`احساس "${name}" ثبت شد.`);
    } catch (e) {
        try {
            const e2 = JSON.parse(localStorage.getItem('myEmotions') || '[]');
            e2.unshift({emotion: name, date: new Date().toLocaleString('fa-IR')});
            localStorage.setItem('myEmotions', JSON.stringify(e2));
            await window.renderEmotions();
            alert(`احساس "${name}" ثبت شد (محلی).`);
        } catch (e2) { alert('خطا در ثبت احساس'); }
    }
};

window.renderEmotions = async function() {
    const c = document.getElementById('emotion-history');
    let recs = [], counts = {};
    try {
        const r = await safeFetch(`${API_URL}/emotions/stats?days=90`, {}, 6000);
        const d = await r.json();
        if (!d.error) { recs = d.recent || []; counts = d.counts || {}; }
    } catch (e) {
        try {
            const e2 = JSON.parse(localStorage.getItem('myEmotions') || '[]');
            recs = e2.slice(0, 20);
            recs.forEach(x => counts[x.emotion] = (counts[x.emotion] || 0) + 1);
        } catch (e2) {}
    }
    if (c) {
        c.innerHTML = !recs.length
            ? '<p style="color:#94A3B8;text-align:center;">هنوز احساسی ثبت نکرده‌اید.</p>'
            : recs.slice(0, 5).map(x => `<div class="emotion-log-item"><span>${x.emotion}</span><span style="color:#94A3B8;font-size:11px;">${x.date}</span></div>`).join('');
    }
    const cv = document.getElementById('emotionChart');
    if (!cv) return;
    const hasEmoData = Object.keys(counts).length > 0;
    if (window._emotionChart) {
        try { window._emotionChart.destroy(); } catch(e) {}
        window._emotionChart = null;
    }
    window._emotionChart = new Chart(cv.getContext('2d'), {
        type: 'doughnut',
        data: {
            labels: hasEmoData ? Object.keys(counts) : ['داده‌ای نیست'],
            datasets: [{
                data: hasEmoData ? Object.values(counts) : [1],
                backgroundColor: hasEmoData
                    ? ['#EF4444','#F59E0B','#8B5CF6','#10B981','#3B82F6','#64748B']
                    : ['#334155'],
                borderWidth: 0
            }]
        },
        options: {
            plugins: { legend: { position: 'bottom', labels: { color: '#CBD5E1', font: { family: 'Tahoma' } } } },
            cutout: '70%'
        }
    });
};
// === END DB-BACKED EMOTIONS OVERRIDE ===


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
        ${d.candles_15m ? `<div class="glass-card" style="border-right:3px solid #06B6D4;"><div style="font-size:12px;color:#06B6D4;font-weight:bold;margin-bottom:6px;">🕯 کندل‌های واقعی ۱۵ دقیقه (آخرین ${d.candles_15m.length} کندل)</div>${renderCandleSvg(d.candles_15m, d.detected_pattern_15m)}<div style="font-size:10px;color:#94A3B8;margin-top:6px;">الگوی ۱۵ دقیقه: <b>${d.detected_pattern_15m || 'none'}</b>${d.detected_pattern && d.detected_pattern !== 'none' && d.detected_pattern !== d.detected_pattern_15m ? '<br>الگوی ۱ ساعته (سیستم قدیمی): <b>' + d.detected_pattern + '</b>' : ''}</div></div>` : ''}
        ${patternLibraryHtml(d.detected_pattern_15m, d.patterns_all_15m)}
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
// === END LEARN ACADEMY ===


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
