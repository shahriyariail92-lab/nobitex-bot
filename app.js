// @ts-nocheck
// ================= تنظیمات آدرس سرور =================
const API_URL = "http://188.121.110.152:5000";

// ================= سیستم لاگین =================
document.addEventListener("DOMContentLoaded", () => {
    const isLoggedIn = localStorage.getItem('isLoggedIn');
    const overlay = document.getElementById('login-overlay');
    if (overlay) {
        if (isLoggedIn === 'true') overlay.style.display = 'none';
        else overlay.style.display = 'flex';
    }
});

function checkLogin() {
    if (document.getElementById('pin-input').value === '1234') {
        localStorage.setItem('isLoggedIn', 'true');
        document.getElementById('login-overlay').style.display = 'none';
        initAppData();
    } else {
        alert('رمز عبور اشتباه است!');
    }
}
function logout() {
    localStorage.removeItem('isLoggedIn');
    location.reload();
}

// ================= توابع عمومی =================
function switchPage(pageId, btnElement) {
    document.querySelectorAll('.page').forEach(page => page.classList.remove('active'));
    const target = document.getElementById(pageId);
    if (target) target.classList.add('active');
    if (btnElement && btnElement.classList.contains('nav-btn')) {
        document.querySelectorAll('.nav-btn').forEach(btn => btn.classList.remove('active'));
        btnElement.classList.add('active');
    }
    if (pageId === 'wallet-page') fetchWalletDetails();
    if (pageId === 'dashboard-stats-page' || pageId === 'dashboard-page') fetchDashboardStats();
    if (pageId === 'journal-page') fetchBotTrades(1, currentJournalBot);
    if (pageId === 'market-page' && (!globalCryptoData || globalCryptoData.length === 0)) {
        loadMarketData('crypto', document.querySelector('#market-page .tab-btn.active') || document.querySelector('#market-page .tab-btn'));
    }
}

function safeFetch(url, options = {}, timeoutMs = 15000) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    return fetch(url, { ...options, signal: controller.signal })
        .finally(() => clearTimeout(timer));
}

// ================= بازار =================
let globalCryptoData = [];
let sparklineInstances = [];
let currentFilter = 'all';

function loadMarketData(type, btn) {
    document.querySelectorAll('#market-page .tab-btn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    const container = document.getElementById('market-list');
    const controls = document.getElementById('crypto-controls');
    if (!container) return;
    container.innerHTML = '<div class="loading">در حال دریافت...</div>';
    if (type === 'crypto') {
        if (controls) controls.style.display = 'block';
        fetchCryptoList();
    } else {
        if (controls) controls.style.display = 'none';
        fetchFiatData();
    }
}

function fetchCryptoList() {
    const container = document.getElementById('market-list');
    // اول CoinGecko، اگر خطا/خالی بود → Fallback نوبیتکس
    safeFetch("https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=market_cap_desc&per_page=100&page=1&sparkline=true&price_change_percentage=24h", {}, 8000)
        .then(res => { if (!res.ok) throw new Error('CG HTTP ' + res.status); return res.json(); })
        .then(data => {
            if (!Array.isArray(data) || data.length === 0) throw new Error('CG empty');
            globalCryptoData = data;
            const searchVal = document.getElementById('search-input') ? document.getElementById('search-input').value : '';
            renderCryptoList(currentFilter, searchVal);
        })
        .catch(() => {
            // Fallback به نوبیتکس
            safeFetch(`${API_URL}/market_crypto`, {}, 15000)
                .then(res => res.json())
                .then(data => {
                    globalCryptoData = Array.isArray(data) ? data : [];
                    const searchVal = document.getElementById('search-input') ? document.getElementById('search-input').value : '';
                    renderCryptoList(currentFilter, searchVal);
                })
                .catch(() => {
                    if (container) container.innerHTML = '<p style="color:#EF4444; text-align:center;">خطا در دریافت بازار.</p>';
                });
        });
}

function renderCryptoList(filter, searchText) {
    const container = document.getElementById('market-list');
    if (!container) return;
    container.innerHTML = '';
    sparklineInstances.forEach(inst => inst.destroy());
    sparklineInstances = [];
    let filteredData = Array.isArray(globalCryptoData) ? [...globalCryptoData] : [];
    if (searchText) {
        filteredData = filteredData.filter(c =>
            (c.name && c.name.toLowerCase().includes(searchText.toLowerCase())) ||
            (c.symbol && c.symbol.toLowerCase().includes(searchText.toLowerCase()))
        );
    }
    if (filter === 'gainers') {
        filteredData = [...filteredData].sort((a, b) => (b.price_change_percentage_24h || 0) - (a.price_change_percentage_24h || 0));
    } else if (filter === 'losers') {
        filteredData = [...filteredData].sort((a, b) => (a.price_change_percentage_24h || 0) - (b.price_change_percentage_24h || 0));
    }

    if (filteredData.length === 0) {
        container.innerHTML = '<p style="color:#94A3B8; text-align:center; margin-top:20px;">ارزی یافت نشد.</p>';
        return;
    }

    filteredData.forEach((coin) => {
        const price = Number(coin.current_price || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 6 });
        const change = coin.price_change_percentage_24h ? Number(coin.price_change_percentage_24h).toFixed(2) : '0.00';
        const isPos = change >= 0;
        const volume = ((coin.total_volume || 0) / 1000000).toFixed(2) + 'M';
        const canvasId = `spark-${coin.id}`;
        const imgSrc = coin.image || `https://ui-avatars.com/api/?name=${coin.symbol}&background=1E293B&color=38BDF8&bold=true&size=64`;
        const hasSpark = coin.sparkline_in_7d && coin.sparkline_in_7d.price && coin.sparkline_in_7d.price.length > 0;

        container.innerHTML += `
            <div class="crypto-card-new" onclick="openChart('BINANCE:${(coin.symbol || '').toUpperCase()}USDT', '${coin.name || coin.symbol}', ${coin.current_price || 0}, '${imgSrc}')">
                <div class="card-top">
                    <div class="card-info"><img src="${imgSrc}" style="width: 35px; height: 35px; border-radius: 50%;"><div><div style="font-weight: bold; font-size: 15px;">${coin.name || coin.symbol}</div><div style="font-size: 11px; color: #94A3B8; text-transform: uppercase;">${coin.symbol} · ${volume} Vol</div></div></div>
                    <div style="text-align: left;"><div style="font-weight: bold; font-size: 15px;">$${price}</div><div style="font-size: 12px; color: ${isPos ? '#10B981' : '#EF4444'}; font-weight: bold;">${isPos ? '▲' : '▼'} ${Math.abs(change)}%</div></div>
                </div>
                <div class="card-bottom"><div class="card-stats"><span>High: $${Number(coin.high_24h || coin.current_price || 0).toLocaleString()}</span><span>Low: $${Number(coin.low_24h || coin.current_price || 0).toLocaleString()}</span></div>${hasSpark ? `<div class="sparkline-container"><canvas id="${canvasId}"></canvas></div>` : ''}</div>
            </div>`;
    });

    setTimeout(() => {
        filteredData.forEach(coin => {
            if (!coin.sparkline_in_7d || !coin.sparkline_in_7d.price || coin.sparkline_in_7d.price.length === 0) return;
            const canvas = document.getElementById(`spark-${coin.id}`);
            if (!canvas) return;
            const prices = coin.sparkline_in_7d.price;
            const isPos = prices[0] <= prices[prices.length - 1];
            const chart = new Chart(canvas.getContext('2d'), {
                type: 'line',
                data: {
                    labels: prices.map((_, i) => i),
                    datasets: [{ data: prices, borderColor: isPos ? '#10B981' : '#EF4444', borderWidth: 1.5, pointRadius: 0, fill: false, tension: 0.4 }]
                },
                options: {
                    responsive: true, maintainAspectRatio: false,
                    plugins: { legend: { display: false }, tooltip: { enabled: false } },
                    scales: { x: { display: false }, y: { display: false } }
                }
            });
            sparklineInstances.push(chart);
        });
    }, 50);
}

function filterCryptoList() {
    renderCryptoList(currentFilter, document.getElementById('search-input')?.value || '');
}
function sortCryptoList(filterType, btn) {
    currentFilter = filterType;
    document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    renderCryptoList(currentFilter, document.getElementById('search-input')?.value || '');
}

function fetchFiatData() {
    const container = document.getElementById('market-list');
    if (!container) return;
    container.innerHTML = '<div class="loading">در حال دریافت...</div>';
    fetch('https://raw.githubusercontent.com/iran-market/iran-market.github.io/main/data/popular.json')
        .then(res => res.json())
        .then(payload => {
            const items = payload.data || [];
            const usdItem = items.find(item => item.symbol === 'USD_IRR_FREE');
            const gold18Item = items.find(item => item.symbol === 'GOLD_18K_IRR');
            const gold24Item = items.find(item => item.symbol === 'GOLD_24K_IRR');
            container.innerHTML = '';
            const formatPrice = (num) => num ? Number(num).toLocaleString('fa-IR') : '--';
            if (usdItem) container.innerHTML += `<div class="crypto-row"><div class="crypto-info"><span style="font-size:24px; margin-left:10px;">💵</span><div><div class="crypto-name">دلار آزاد</div><div class="crypto-symbol">USD</div></div></div><div class="crypto-price"><div>${formatPrice(usdItem.price)} تومان</div></div></div>`;
            [
                { item: gold18Item, name: 'طلا ۱۸ عیار', symbol: 'GOLD18', icon: '🪙' },
                { item: gold24Item, name: 'طلا ۲۴ عیار', symbol: 'GOLD24', icon: '🥇' }
            ].forEach(g => {
                if (g.item) container.innerHTML += `<div class="crypto-row"><div class="crypto-info"><span style="font-size:24px; margin-left:10px;">${g.icon}</span><div><div class="crypto-name">${g.name}</div><div class="crypto-symbol">${g.symbol}</div></div></div><div class="crypto-price"><div>${formatPrice(g.item.price)} تومان</div></div></div>`;
            });
        })
        .catch(() => {
            container.innerHTML = '<p style="color:#EF4444; text-align:center;">خطا در دریافت قیمت‌ها.</p>';
        });
}

function openChart(symbol, coinName, price, image) {
    let finalSymbol = (symbol === "BINANCE:USDTUSDT" || symbol === "BINANCE:USDCUSDT") ? "BINANCE:BTCUSDT" : symbol;
    const iframe = document.getElementById('tv-chart');
    if (iframe) iframe.src = `https://s.tradingview.com/widgetembed/?symbol=${finalSymbol}&interval=60&theme=dark&style=1&locale=fa_IR&hide_side_toolbar=0&allow_symbol_change=1&studies=RSI@tv-basicstudies`;
    const nameEl = document.getElementById('chart-coin-name');
    if (nameEl && image) nameEl.innerHTML = `<img src="${image}" style="width:20px; height:20px; vertical-align:middle; margin-left:5px;"> ${coinName}`;
    const priceEl = document.getElementById('chart-coin-price');
    if (priceEl) priceEl.innerText = `$${Number(price).toLocaleString()}`;
    switchPage('chart-page', document.querySelector('.nav-btn:nth-child(3)'));
}

// ================= هوش مصنوعی =================
function previewImage(input) {
    if (!input.files || !input.files[0]) return;
    const reader = new FileReader();
    reader.onload = function () {
        const preview = document.getElementById('image-preview');
        if (preview) preview.src = reader.result;
        const container = document.getElementById('image-preview-container');
        if (container) container.style.display = 'block';
        const res = document.getElementById('ai-result');
        if (res) res.style.display = 'none';
    };
    reader.readAsDataURL(input.files[0]);
}
function analyzeChart() {
    const btn = document.getElementById('analyze-btn');
    const resultDiv = document.getElementById('ai-result');
    const resultText = document.getElementById('ai-result-text');
    const fileInput = document.getElementById('chart-upload');
    if (!fileInput || !fileInput.files[0]) return alert("لطفاً عکس را انتخاب کنید.");
    btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> در حال تحلیل...';
    btn.disabled = true;
    resultDiv.style.display = 'none';
    const formData = new FormData();
    formData.append('image', fileInput.files[0]);
    safeFetch(`${API_URL}/analyze`, { method: 'POST', body: formData }, 45000)
        .then(async res => {
            const data = await res.json();
            if (!res.ok) throw new Error(data.error || "خطا");
            return data;
        })
        .then(data => {
            btn.innerHTML = 'ارسال برای تحلیل';
            btn.disabled = false;
            resultDiv.style.display = 'block';
            resultText.innerHTML = data.analysis.replace(/\n/g, '<br>');
        })
        .catch(err => {
            btn.innerHTML = 'ارسال برای تحلیل';
            btn.disabled = false;
            alert("خطا: " + err.message);
        });
}

// ================= روان‌شناسی =================
let emotionChartInstance = null;
function getEmotions() { return JSON.parse(localStorage.getItem('myEmotions') || '[]'); }
function logEmotion(emotionName) {
    const emotions = getEmotions();
    emotions.unshift({ emotion: emotionName, date: new Date().toLocaleString('fa-IR') });
    localStorage.setItem('myEmotions', JSON.stringify(emotions));
    renderEmotions();
    alert(`احساس "${emotionName}" ثبت شد.`);
}
function renderEmotions() {
    const emotions = getEmotions();
    const container = document.getElementById('emotion-history');
    if (container) {
        if (!emotions.length) container.innerHTML = '<p style="color:#94A3B8; text-align:center;">هنوز احساسی ثبت نکرده‌اید.</p>';
        else container.innerHTML = emotions.slice(0, 5).map(e => `<div class="emotion-log-item"><span>${e.emotion}</span><span style="color:#94A3B8; font-size:11px;">${e.date}</span></div>`).join('');
    }
    const canvas = document.getElementById('emotionChart');
    if (!canvas) return;
    const counts = {};
    emotions.forEach(e => counts[e.emotion] = (counts[e.emotion] || 0) + 1);
    if (emotionChartInstance) emotionChartInstance.destroy();
    emotionChartInstance = new Chart(canvas.getContext('2d'), {
        type: 'doughnut',
        data: {
            labels: Object.keys(counts).length ? Object.keys(counts) : ['داده‌ای نیست'],
            datasets: [{
                data: Object.values(counts).length ? Object.values(counts) : [1],
                backgroundColor: ['#EF4444', '#F59E0B', '#8B5CF6', '#10B981', '#3B82F6', '#64748B'],
                borderWidth: 0
            }]
        },
        options: {
            plugins: { legend: { position: 'bottom', labels: { color: '#CBD5E1', font: { family: 'Tahoma' } } } },
            cutout: '70%'
        }
    });
}

// ================= ژورنال =================
let currentJournalPage = 1;
let currentJournalBot = 'ALL';

function fetchBotTrades(page = 1, botFilter = currentJournalBot) {
    currentJournalPage = page;
    currentJournalBot = botFilter;
    safeFetch(`${API_URL}/journal?page=${page}&bot=${botFilter}`, {}, 10000)
        .then(res => res.json())
        .then(data => renderTrades(data.trades, data.stats, data.has_next))
        .catch(err => console.error("Error fetching journal:", err));
}

function filterJournal(botType, btn) {
    document.querySelectorAll('#journal-page .tab-btn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    fetchBotTrades(1, botType);
}

function renderTrades(trades, stats, hasNext) {
    const list = document.getElementById('trades-list');
    const wrEl = document.getElementById('win-rate-text');
    const pfEl = document.getElementById('profit-factor-text');
    if (wrEl) wrEl.innerText = `${stats?.win_rate ?? 0}%`;
    if (pfEl) pfEl.innerText = stats?.profit_factor ?? 0;
    if (!list) return;

    if (!trades || !trades.length) {
        list.innerHTML = '<p style="color:#94A3B8; text-align:center;">معامله‌ای ثبت نشده.</p>';
    } else {
        let html = trades.map(t => {
            const isProfit = t.pnl >= 0;
            const color = isProfit ? '#10B981' : '#EF4444';
            const botName = t.bot_name || 'EMA';
            let typeLabel = t.type.includes('long') ? 'خرید' : 'فروش';
            if (t.type.includes('grid')) typeLabel = 'گرید';
            if (t.type.includes('arb')) typeLabel = 'آربیتراژ';

            return `<div class="glass-card" style="display:flex; justify-content:space-between; border-right: 3px solid ${color}; margin-bottom:8px; padding:10px;">
                <div>
                    <div style="font-weight:bold; font-size:13px;">${t.symbol} <span style="font-size:10px; color:#94A3B8; border:1px solid #334155; padding:2px 5px; border-radius:4px;">${botName}</span></div>
                    <div style="font-size:10px; color:#94A3B8;">${typeLabel} | ${t.date}</div>
                </div>
                <div style="text-align:left;">
                    <div style="color:#CBD5E1; font-size:11px;">ورود: $${Number(t.entry).toLocaleString()} | خروج: $${Number(t.exit).toLocaleString()}</div>
                    <div style="color: ${color}; font-size:14px; font-weight:bold;">${isProfit ? '+' : ''}${t.pnl}%</div>
                </div>
            </div>`;
        }).join('');

        html += `<div style="display:flex; justify-content:space-between; margin-top:15px;">
            <button class="btn-primary" ${currentJournalPage === 1 ? 'disabled style="opacity:0.5;"' : ''} onclick="fetchBotTrades(${currentJournalPage - 1}, '${currentJournalBot}')">صفحه قبل</button>
            <button class="btn-primary" ${!hasNext ? 'disabled style="opacity:0.5;"' : ''} onclick="fetchBotTrades(${currentJournalPage + 1}, '${currentJournalBot}')">صفحه بعد</button>
        </div>`;
        list.innerHTML = html;
    }
}

// ================= کیف پول =================
let currentWalletTab = 'spot';
let walletDataCache = { spot: { usdt: 0, irt: 0, assets: [] }, margin: { usdt: 0, irt: 0, assets: [] } };

function switchWalletTab(tab, btn) {
    currentWalletTab = tab;
    document.querySelectorAll('.wallet-tab-btn, #wallet-page .tab-btn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    renderWalletUI();
}

function renderWalletAssets(assets) {
    const list = document.getElementById('wallet-assets-list');
    if (!list) return;
    if (!assets || !assets.length) {
        list.innerHTML = '<p style="color:#94A3B8; text-align:center; font-size:12px;">دارایی دیگری در کیف پول اسپات وجود ندارد.</p>';
        return;
    }
    list.innerHTML = assets.map(a => `<div class="wallet-asset-row">
        <div style="display:flex; align-items:center; gap:10px;">
            <div style="width:36px; height:36px; border-radius:50%; background:linear-gradient(135deg,#3B82F6,#1D4ED8); display:flex; align-items:center; justify-content:center; font-weight:bold; font-size:14px; color:white;">${a.currency.slice(0,1)}</div>
            <div><div class="wallet-asset-currency">${a.currency}</div><div style="font-size:11px; color:#94A3B8;">دارایی اسپات</div></div>
        </div>
        <div class="wallet-asset-balance">${Number(a.balance).toLocaleString(undefined,{maximumFractionDigits:8})}</div>
    </div>`).join('');
}

function renderWalletUI() {
    const data = walletDataCache[currentWalletTab] || { usdt: 0, irt: 0, assets: [] };
    const usdtText = Number(data.usdt || 0).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const irtText = Number(data.irt || 0).toLocaleString('en-US', { maximumFractionDigits: 0 });
    const u = document.getElementById('wallet-usdt-bal'), i = document.getElementById('wallet-irt-bal');
    if (u) { u.innerText = usdtText; u.style.color = currentWalletTab === 'margin' ? '#F59E0B' : '#10B981'; }
    if (i) i.innerText = irtText;
    const card = document.getElementById('wallet-usdt-card');
    if (card) card.style.borderRightColor = currentWalletTab === 'margin' ? '#F59E0B' : '#10B981';
    const sec = document.getElementById('wallet-assets-section');
    if (currentWalletTab === 'spot') { if (sec) sec.style.display = 'block'; renderWalletAssets(data.assets || []); }
    else { if (sec) sec.style.display = 'none'; }
    const d = document.getElementById('dash-wallet-bal');
    if (d) { const s = Number(walletDataCache.spot?.usdt || 0); d.innerText = `$${s.toFixed(2)}`; d.style.color = s > 0 ? '#10B981' : '#EF4444'; }
}

function fetchWalletDetails(force = false) {
    safeFetch(`${API_URL}/wallet_details${force ? '?force=1' : ''}`, {}, 12000)
        .then(r => r.json())
        .then(d => { if (d?.spot && d?.margin) { walletDataCache = d; renderWalletUI(); } })
        .catch(e => { console.error(e); });
}

// ================= داشبورد =================
function fetchDashboardStats() {
    safeFetch(`${API_URL}/dashboard_stats`, {}, 8000).then(r => r.json()).then(d => {
        const p = document.getElementById('dash-net-pnl');
        if (p) { p.innerText = `${d.net_pnl > 0 ? '+' : ''}${d.net_pnl}%`; p.style.color = d.net_pnl >= 0 ? '#10B981' : '#EF4444'; }
        const w = document.getElementById('dash-win-rate'); if (w) w.innerText = `${d.win_rate}%`;
        const t = document.getElementById('dash-total-trades'); if (t) t.innerText = d.total_trades;
        [['dash-ema-status', d.ema_active], ['dash-grid-status', d.grid_active], ['dash-arb-status', d.arb_active]].forEach(([id, on]) => {
            const e = document.getElementById(id);
            if (e) { e.className = on ? 'badge online' : 'badge offline'; e.innerText = on ? 'فعال' : 'خاموش'; }
        });
        fetchWalletDetails(false);
    }).catch(() => {});
}

function triggerGlobalStop() {
    if (!confirm("🚨 آیا مطمئن هستید؟")) return;
    const b = document.getElementById('global-stop-btn');
    if (b) b.innerHTML = '<i class="fas fa-spinner fa-spin"></i> در حال توقف...';
    fetch(`${API_URL}/global_stop`, { method: 'POST' }).then(r => r.json()).then(d => {
        if (d.status === 'success') { alert('🚨 ' + d.message); fetchDashboardStats(); fetchRobotLogs(); fetchGridLogs(); fetchArbLogs(); }
        if (b) b.innerHTML = '<i class="fas fa-power-off"></i> توقف اضطراری کل سیستم';
    }).catch(() => { alert('خطا در ارتباط با سرور!'); if (b) b.innerHTML = '<i class="fas fa-power-off"></i> توقف اضطراری کل سیستم'; });
}

// ================= ربات EMA =================
function switchBotTab(id, btn) {
    ['ema-bot-section', 'grid-bot-section', 'arb-bot-section'].forEach(x => { const e = document.getElementById(x); if (e) e.style.display = 'none'; });
    const t = document.getElementById(id); if (t) t.style.display = 'block';
    document.querySelectorAll('#robot-page .tab-btn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
}

function toggleRobot() {
    const t = document.getElementById('robot-toggle'), b = document.getElementById('robot-status-badge');
    if (b) { b.innerText = 'در حال ارسال...'; b.className = 'badge offline'; }
    fetch(`${API_URL}/toggle`, { method: 'POST' }).then(r => r.json()).then(d => {
        if (d.status === 'error') { alert(d.message); if (t) t.checked = false; fetchRobotLogs(); return; }
        if (b) { b.className = d.is_active ? 'badge online' : 'badge offline'; b.innerText = d.is_active ? 'فعال' : 'خاموش'; }
    }).catch(() => { alert("خطا در اتصال!"); if (t) t.checked = false; if (b) { b.className = 'badge offline'; b.innerText = 'قطع ارتباط'; } });
}

let lastRobotLog = "";
function fetchRobotLogs() {
    safeFetch(`${API_URL}/status`, {}, 8000).then(r => r.json()).then(d => {
        const t = document.getElementById('robot-toggle'), b = document.getElementById('robot-status-badge');
        const pp = document.getElementById('position-panel'), ss = document.getElementById('robot-symbol'), st = document.getElementById('robot-strategy'), rb = document.getElementById('reset-breaker-btn');
        if (t && d.is_active !== t.checked) t.checked = d.is_active;
        if (b) { b.className = d.is_active ? 'badge online' : 'badge offline'; b.innerText = d.is_active ? 'فعال' : 'خاموش'; }
        if (d.daily_pnl <= -3.0 || d.consecutive_losses >= 3) {
            if (b) { b.className = 'badge offline'; b.innerText = '⛔ ترمز اضطراری'; b.style.color = '#EF4444'; b.style.borderColor = '#EF4444'; }
            if (rb) rb.style.display = 'block';
        } else {
            if (b) { b.style.color = ''; b.style.borderColor = ''; }
            if (rb) rb.style.display = 'none';
        }
        if (ss && d.active_symbol && ss.value !== d.active_symbol) ss.value = d.active_symbol;
        if (st && d.active_strategy && st.value !== d.active_strategy) st.value = d.active_strategy;
        if (ss) { const m = d.active_strategy === 'movers_hunter'; ss.disabled = m; ss.style.opacity = m ? '0.5' : '1'; }
        if (pp) {
            if (d.in_position) {
                pp.style.display = 'block';
                const pt = document.getElementById('pos-type');
                if (pt) { pt.innerText = d.position_type === 'long' ? 'خرید (LONG)' : 'فروش (SHORT)'; pt.style.color = d.position_type === 'long' ? '#10B981' : '#EF4444'; }
                const pe = document.getElementById('pos-entry'), ps = document.getElementById('pos-sl'), ptp = document.getElementById('pos-tp');
                if (pe) pe.innerText = `$${Number(d.entry_price).toLocaleString()}`;
                if (ps) ps.innerText = `$${Number(d.stop_loss).toLocaleString()}`;
                if (ptp) ptp.innerText = `$${Number(d.take_profit).toLocaleString()}`;
            } else pp.style.display = 'none';
        }
        const lc = document.getElementById('robot-logs');
        if (lc && d.logs?.length) { lc.innerHTML = d.logs.map(x => `<div>${x}</div>`).join(''); }
        if (d.logs?.[0] && d.logs[0] !== lastRobotLog && (d.logs[0].includes('سفارش') || d.logs[0].includes('بسته شد') || d.logs[0].includes('OPEN'))) {
            lastRobotLog = d.logs[0];
            fetchWalletDetails(true);
        }
    }).catch(() => {});
}

function resetCircuitBreaker() {
    if (!confirm("آیا مطمئن هستید؟")) return;
    const b = document.getElementById('reset-breaker-btn');
    if (b) b.innerHTML = '<i class="fas fa-spinner fa-spin"></i> در حال ریست...';
    fetch(`${API_URL}/reset_breaker`, { method: 'POST' }).then(r => r.json()).then(d => {
        if (d.status === 'success') { alert('✅ ' + d.message); if (b) { b.style.display = 'none'; b.innerHTML = '<i class="fas fa-exclamation-triangle"></i> ریست ترمز اضطراری'; } fetchRobotLogs(); }
        else alert('❌ خطا: ' + d.message);
    }).catch(() => { alert('❌ خطای ارتباط با سرور!'); if (b) b.innerHTML = '<i class="fas fa-exclamation-triangle"></i> ریست ترمز اضطراری'; });
}

function changeActiveSymbol() {
    const s = document.getElementById('robot-symbol')?.value; if (!s) return;
    fetch(`${API_URL}/set_symbol`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ symbol: s }) })
        .then(r => r.json()).then(d => { if (d.status === 'success') fetchRobotLogs(); else { alert("خطا: " + d.message); fetchRobotLogs(); } }).catch(() => alert("خطا!"));
}

function changeStrategy() {
    const s = document.getElementById('robot-strategy')?.value; if (!s) return;
    fetch(`${API_URL}/set_strategy`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ strategy: s }) })
        .then(r => r.json()).then(d => { if (d.status === 'success') fetchRobotLogs(); else { alert("خطا: " + d.message); fetchRobotLogs(); } }).catch(() => alert("خطا!"));
}

function closePositionManually() {
    if (!confirm("آیا مطمئن هستید؟")) return;
    fetch(`${API_URL}/close_position`, { method: 'POST' }).then(r => r.json()).then(d => { alert(d.status === 'success' ? "بسته شد." : "خطا: " + d.message); fetchRobotLogs(); fetchWalletDetails(true); }).catch(() => alert("خطا!"));
}

// ================= گرید و آربیتراژ =================
function fetchGridLogs() {
    safeFetch(`${API_URL}/grid/status`, {}, 8000).then(r => r.json()).then(d => {
        const t = document.getElementById('grid-toggle'), b = document.getElementById('grid-status-badge');
        if (t && d.is_active !== t.checked) t.checked = d.is_active;
        if (b) { b.className = d.is_active ? 'badge online' : 'badge offline'; b.innerText = d.is_active ? 'فعال' : 'خاموش'; }
        const u = document.getElementById('grid-upper'), l = document.getElementById('grid-lower'), s = document.getElementById('grid-symbol');
        if (d.upper_price > 0 && u && u.value === '') { u.value = d.upper_price; if (l) l.value = d.lower_price; if (s) s.value = d.symbol; }
        const lc = document.getElementById('grid-logs'); if (lc && d.logs?.length) lc.innerHTML = d.logs.map(x => `<div>${x}</div>`).join('');
    }).catch(() => {});
}

function toggleGridBot() {
    const t = document.getElementById('grid-toggle'), b = document.getElementById('grid-status-badge');
    if (b) b.innerText = 'در حال ارسال...';
    fetch(`${API_URL}/grid/toggle`, { method: 'POST' }).then(r => r.json()).then(d => {
        if (b) { b.className = d.is_active ? 'badge online' : 'badge offline'; b.innerText = d.is_active ? 'فعال' : 'خاموش'; }
        fetchGridLogs();
    }).catch(() => { alert("خطا در اتصال!"); if (t) t.checked = !t.checked; });
}

function setGridParams() {
    const u = document.getElementById('grid-upper')?.value, l = document.getElementById('grid-lower')?.value, s = document.getElementById('grid-symbol')?.value;
    if (!u || !l) return alert("لطفا سقف و کف قیمت را وارد کنید.");
    if (parseFloat(u) <= parseFloat(l)) return alert("سقف باید بزرگتر از کف باشد.");
    fetch(`${API_URL}/grid/set_params`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ upper: u, lower: l, symbol: s }) })
        .then(r => r.json()).then(d => { if (d.status === 'success') { alert('✅ تنظیمات ذخیره شد.'); fetchGridLogs(); } }).catch(() => alert("خطا!"));
}

function fetchArbLogs() {
    safeFetch(`${API_URL}/arb_bot/status`, {}, 8000).then(r => r.json()).then(d => {
        const t = document.getElementById('arb-toggle'), b = document.getElementById('arb-status-badge'), p = document.getElementById('arb-position-panel'), ts = document.getElementById('arb-current-target');
        if (t && d.is_active !== t.checked) t.checked = d.is_active;
        if (b) { b.className = d.is_active ? 'badge online' : 'badge offline'; b.innerText = d.is_active ? 'فعال' : 'خاموش'; }
        if (p) {
            if (d.in_position) {
                p.style.display = 'block';
                const pt = document.getElementById('arb-pos-type');
                if (pt) { pt.innerText = d.position_type === 'long' ? 'خرید (LONG)' : 'فروش (SHORT)'; pt.style.color = d.position_type === 'long' ? '#10B981' : '#EF4444'; }
                const es = document.getElementById('arb-entry-spread'); if (es) es.innerText = d.entry_spread;
                if (ts) ts.innerText = `(معامله روی: ${d.symbol})`;
            } else {
                p.style.display = 'none';
                if (ts) ts.innerText = d.is_active ? "(در حال اسکن...)" : "(در انتظار)";
            }
        }
        const lc = document.getElementById('arb-logs'); if (lc && d.logs?.length) lc.innerHTML = d.logs.map(x => `<div>${x}</div>`).join('');
    }).catch(() => {});
}

function toggleArbBot() {
    const t = document.getElementById('arb-toggle'), b = document.getElementById('arb-status-badge');
    if (b) b.innerText = 'در حال ارسال...';
    fetch(`${API_URL}/arb_bot/toggle`, { method: 'POST' }).then(r => r.json()).then(d => {
        if (b) { b.className = d.is_active ? 'badge online' : 'badge offline'; b.innerText = d.is_active ? 'فعال' : 'خاموش'; }
        fetchArbLogs();
    }).catch(() => { alert("خطا در اتصال!"); if (t) t.checked = !t.checked; });
}

function forceResetArbBot() {
    if (!confirm("آیا مطمئن هستید؟")) return;
    fetch(`${API_URL}/arb_bot/force_reset`, { method: 'POST' }).then(r => r.json()).then(d => {
        alert(d.status === 'success' ? '✅ ' + d.message : '❌ خطا: ' + d.message);
        fetchArbLogs();
    }).catch(() => alert('❌ خطای ارتباط با سرور!'));
}

// ================= اسکنرها =================
function scanPumpDump() {
    const c = document.getElementById('pump-results'); if (!c) return;
    c.innerHTML = '<p style="color:#94A3B8; text-align:center;"><i class="fas fa-spinner fa-spin"></i> در حال اسکن...</p>';
    safeFetch(`${API_URL}/scan_pump_dump`, {}, 20000)
        .then(r => { if (!r.ok) throw new Error('Error'); return r.json(); })
        .then(d => {
            c.innerHTML = '';
            if (!d?.length) { c.innerHTML = '<p style="color:#F59E0B; text-align:center;">داده‌ای یافت نشد.</p>'; return; }
            d.sort((a, b) => b.score - a.score);
            d.forEach(x => {
                const ic = x.score >= 80 ? 'fa-exclamation-triangle' : x.score >= 50 ? 'fa-bolt' : 'fa-circle';
                c.innerHTML += `<div class="pump-card" style="border-right-color:${x.color}; box-shadow:0 0 10px ${x.color}33;"><div class="pump-info"><div class="pump-symbol"><i class="fas ${ic}" style="color:${x.color}; margin-left:5px;"></i>${x.symbol}</div><div class="pump-status" style="color:${x.color};">${x.status}</div></div><div class="pump-details"><span>قیمت: $${x.price.toLocaleString()}</span><span>حجم: ${x.vol_ratio}x | RSI: ${x.rsi} | BB: ${x.bb_width}%</span></div><div class="pump-score" style="color:${x.color};">${x.score}%</div></div>`;
            });
        })
        .catch(() => { c.innerHTML = '<p style="color:#EF4444; text-align:center;">سرور در حال پردازش است، ۱۰ ثانیه دیگر تلاش کنید.</p>'; });
}

// 🆕 اصلاح واحد USDT/$ به جای تومان
function scanMovers() {
    const c = document.getElementById('movers-results'); if (!c) return;
    c.innerHTML = '<p style="color:#94A3B8; text-align:center;"><i class="fas fa-spinner fa-spin"></i> در حال اسکن بازار نوبیتکس...</p>';
    safeFetch(`${API_URL}/scan_movers`, {}, 20000)
        .then(r => r.json())
        .then(d => {
            c.innerHTML = '';
            if (!d || (!d.gainers && !d.losers)) {
                c.innerHTML = '<p style="color:#F59E0B; text-align:center;">داده‌ای یافت نشد.</p>';
                return;
            }
            let h = '<h5 style="color:#10B981; margin:10px 0;">🚀 بیشترین رشد (Gainers)</h5>';
            if (!d.gainers || d.gainers.length === 0) {
                h += '<p style="color:#94A3B8; text-align:center; font-size:12px; margin-bottom:12px;">در حال حاضر ارزی با رشد مثبت در بازار نیست (بازار نزولی است).</p>';
            } else {
                d.gainers.forEach(x => {
                    h += `<div class="pump-card" style="border-right-color:#10B981; box-shadow:0 0 10px #10B98133; margin-bottom:8px;"><div class="pump-info"><div class="pump-symbol" style="color:#10B981;">${x.symbol}</div></div><div class="pump-details"><span>قیمت: $${Number(x.price).toLocaleString()}</span><span>حجم: $${(x.volume/1e6).toFixed(1)}M</span></div><div class="pump-score" style="color:#10B981;">${x.change > 0 ? '+' : ''}${Number(x.change).toFixed(1)}%</div></div>`;
                });
            }
            h += '<h5 style="color:#EF4444; margin:20px 0 10px 0;">📉 بیشترین افت (Losers)</h5>';
            if (!d.losers || d.losers.length === 0) {
                h += '<p style="color:#94A3B8; text-align:center; font-size:12px;">ارزی با افت منفی ثبت نشده.</p>';
            } else {
                d.losers.forEach(x => {
                    h += `<div class="pump-card" style="border-right-color:#EF4444; box-shadow:0 0 10px #EF444433; margin-bottom:8px;"><div class="pump-info"><div class="pump-symbol" style="color:#EF4444;">${x.symbol}</div></div><div class="pump-details"><span>قیمت: $${Number(x.price).toLocaleString()}</span><span>حجم: $${(x.volume/1e6).toFixed(1)}M</span></div><div class="pump-score" style="color:#EF4444;">${Number(x.change).toFixed(1)}%</div></div>`;
                });
            }
            c.innerHTML = h;
        })
        .catch(e => { c.innerHTML = `<p style="color:#EF4444; text-align:center;">خطا: ${e.message}</p>`; });
}

function scanBinance() {
    const c = document.getElementById('binance-results'); if (!c) return;
    c.innerHTML = '<p style="color:#94A3B8; text-align:center;"><i class="fas fa-spinner fa-spin"></i> در حال اسکن...</p>';
    safeFetch(`${API_URL}/scan_binance`, {}, 25000)
        .then(r => { if (!r.ok) throw new Error('خطای سرور: ' + r.status); return r.json(); })
        .then(d => {
            c.innerHTML = '';
            if (!d || (!d.gainers && !d.losers)) { c.innerHTML = '<p style="color:#F59E0B; text-align:center;">داده‌ای یافت نشد.</p>'; return; }
            let h = '<h5 style="color:#10B981; margin:10px 0;">🚀 بیشترین رشد</h5>';
            (d.gainers || []).forEach(x => {
                h += `<div class="pump-card" style="border-right-color:#10B981; box-shadow:0 0 10px #10B98133; margin-bottom:8px;"><div class="pump-info"><div class="pump-symbol" style="color:#10B981;">${x.symbol}</div></div><div class="pump-details"><span>قیمت: $${Number(x.price).toLocaleString()}</span><span>حجم ۲۴س: $${(x.volume/1e6).toFixed(1)}M</span></div><div class="pump-score" style="color:#10B981;">${x.change_24h > 0 ? '+' : ''}${Number(x.change_24h).toFixed(1)}%</div></div>`;
            });
            h += '<h5 style="color:#EF4444; margin:20px 0 10px 0;">📉 بیشترین افت</h5>';
            (d.losers || []).forEach(x => {
                h += `<div class="pump-card" style="border-right-color:#EF4444; box-shadow:0 0 10px #EF444433; margin-bottom:8px;"><div class="pump-info"><div class="pump-symbol" style="color:#EF4444;">${x.symbol}</div></div><div class="pump-details"><span>قیمت: $${Number(x.price).toLocaleString()}</span><span>حجم ۲۴س: $${(x.volume/1e6).toFixed(1)}M</span></div><div class="pump-score" style="color:#EF4444;">${Number(x.change_24h).toFixed(1)}%</div></div>`;
            });
            c.innerHTML = h;
        })
        .catch(e => { c.innerHTML = `<p style="color:#EF4444; text-align:center;">خطا: ${e.message}</p>`; });
}

function scanArbitrage() {
    const c = document.getElementById('arbitrage-results'); if (!c) return;
    c.innerHTML = '<p style="color:#94A3B8; text-align:center;"><i class="fas fa-spinner fa-spin"></i> در حال اسکن...</p>';
    safeFetch(`${API_URL}/scan_arbitrage`, {}, 30000)
        .then(r => r.json())
        .then(d => {
            c.innerHTML = '';
            if (!d || d.error) throw new Error(d?.error || 'خطا');
            if (!d.length) { c.innerHTML = '<p style="color:#F59E0B; text-align:center;">اختلاف قیمتی یافت نشد.</p>'; return; }
            d.forEach(x => {
                const pos = x.spread >= 0, color = pos ? '#10B981' : '#EF4444';
                c.innerHTML += `<div class="pump-card" style="border-right-color:${color}; box-shadow:0 0 10px ${color}33; margin-bottom:8px;"><div class="pump-info"><div class="pump-symbol" style="color:${color};">${x.symbol}</div></div><div class="pump-details"><span>نوبیتکس: $${Number(x.nobitex_price).toLocaleString()}</span><span>بایننس: $${Number(x.binance_price).toLocaleString()}</span></div><div class="pump-score" style="color:${color};">${pos ? '+' : ''}${x.spread}%</div></div>`;
            });
        })
        .catch(() => { c.innerHTML = '<p style="color:#EF4444; text-align:center;">سرور در حال پردازش است، ۱۰ ثانیه دیگر تلاش کنید.</p>'; });
}

// ================= 🆕 Signals Engine (v7.3) =================
let allSignals = [];
let currentSignalFilter = 'all';
const WALLET_BALANCE_USDT = 43;

async function scanAllSignals() {
    const container = document.getElementById('signals-list');
    if (!container) return;
    container.innerHTML = '<p style="color:#94A3B8; text-align:center;"><i class="fas fa-spinner fa-spin"></i> در حال اسکن بازار (ممکن است ۳۰-۶۰ ثانیه طول بکشد)...</p>';
    try {
        const res = await safeFetch(`${API_URL}/signals/scan`, {}, 180000);
        const data = await res.json();
        allSignals = data || [];
        if (!allSignals.length) {
            container.innerHTML = '<p style="color:#F59E0B; text-align:center;">سیگنالی یافت نشد یا داده کافی نیست.</p>';
            return;
        }
        renderSignalsList();
    } catch (e) {
        container.innerHTML = `<p style="color:#EF4444; text-align:center;">خطا: ${e.message}</p>`;
    }
}

function filterSignals(filter, btn) {
    currentSignalFilter = filter;
    document.querySelectorAll('#signals-page .filter-btn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    renderSignalsList();
}

function renderSignalsList() {
    const container = document.getElementById('signals-list');
    if (!container) return;
    let filtered = allSignals;
    if (currentSignalFilter === 'BUY') filtered = allSignals.filter(s => s.overall.startsWith('BUY'));
    else if (currentSignalFilter === 'SELL') filtered = allSignals.filter(s => s.overall.startsWith('SELL'));
    else if (currentSignalFilter === 'NEUTRAL') filtered = allSignals.filter(s => s.overall === 'NEUTRAL');
    else if (currentSignalFilter === 'STRONG') filtered = allSignals.filter(s => s.overall.includes('STRONG'));
    if (!filtered.length) {
        container.innerHTML = '<p style="color:#94A3B8; text-align:center;">سیگنالی در این دسته نیست.</p>';
        return;
    }
    container.innerHTML = filtered.map(s => {
        const sigColor = s.overall === 'BUY_STRONG' ? '#10B981'
            : s.overall.startsWith('BUY') ? '#34D399'
            : s.overall === 'SELL_STRONG' ? '#EF4444'
            : s.overall.startsWith('SELL') ? '#F87171'
            : '#64748B';
        const tf = s.timeframes || {};
        const badge = (tfSig) => {
            if (!tfSig) return '<span style="color:#475569;">-</span>';
            const c = tfSig.includes('BUY') ? '#10B981' : tfSig.includes('SELL') ? '#EF4444' : '#64748B';
            const sym = tfSig.includes('BUY') ? '▲' : tfSig.includes('SELL') ? '▼' : '●';
            return `<span style="color:${c}; font-weight:bold;">${sym}</span>`;
        };
        return `
            <div class="pump-card" style="border-right-color: ${sigColor}; box-shadow: 0 0 10px ${sigColor}22; cursor:pointer; margin-bottom:8px;" onclick="openSignalDetail('${s.symbol}')">
                <div class="pump-info">
                    <div class="pump-symbol" style="color:${sigColor};">${s.symbol.replace('USDT','')}</div>
                    <div class="pump-status" style="color:${sigColor}; font-size:11px;">${s.label || s.overall}</div>
                    <div style="font-size:11px; color:#94A3B8; margin-top:3px;">
                        15m ${badge(tf.short_15m?.signal)} · 1h ${badge(tf.medium_1h?.signal)} · 4h ${badge(tf.long_4h?.signal)}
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
    const modal = document.getElementById('signal-modal');
    const title = document.getElementById('sig-modal-title');
    const body = document.getElementById('sig-modal-body');
    modal.style.display = 'block';
    document.body.style.overflow = 'hidden';
    title.innerText = symbol.replace('USDT', '');
    body.innerHTML = '<p style="color:#94A3B8; text-align:center;"><i class="fas fa-spinner fa-spin"></i> در حال تحلیل ۳ تایم‌فریم...</p>';
    try {
        const res = await safeFetch(`${API_URL}/signals/mtf/${symbol}`, {}, 60000);
        const data = await res.json();
        renderSignalModal(data);
    } catch (e) {
        body.innerHTML = `<p style="color:#EF4444;">خطا: ${e.message}</p>`;
    }
}

function closeSignalModal() {
    document.getElementById('signal-modal').style.display = 'none';
    document.body.style.overflow = '';
}

function renderSignalModal(d) {
    const body = document.getElementById('sig-modal-body');
    const overall = d.overall;
    const sigColor = overall === 'BUY_STRONG' ? '#10B981'
        : overall.startsWith('BUY') ? '#34D399'
        : overall === 'SELL_STRONG' ? '#EF4444'
        : overall.startsWith('SELL') ? '#F87171'
        : '#64748B';

    const renderTF = (label, tfData) => {
        if (!tfData) return `<div style="padding:10px; background:rgba(255,255,255,0.05); border-radius:8px; margin-bottom:8px; font-size:12px; color:#94A3B8;">${label}: داده کافی نیست</div>`;
        const c = tfData.signal.includes('BUY') ? '#10B981' : tfData.signal.includes('SELL') ? '#EF4444' : '#64748B';
        const ind = tfData.indicators || {};
        const lv = tfData.levels || {};
        return `<div style="padding:12px; background:rgba(255,255,255,0.05); border-radius:10px; margin-bottom:10px; border-right:4px solid ${c};">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
                <span style="font-weight:bold; font-size:13px; color:#E2E8F0;">${label}</span>
                <span style="color:${c}; font-weight:bold; font-size:12px;">${tfData.label} (${tfData.strength})</span>
            </div>
            <div style="font-size:11px; color:#94A3B8; line-height:1.9;">
                <div>RSI: <b>${ind.rsi || '-'}</b> · ADX: <b>${ind.adx || '-'}</b> · ATR: <b>${ind.atr_pct || '-'}%</b> · حجم: <b>${ind.vol_ratio || '-'}x</b></div>
                <div>Supertrend: <b>${ind.supertrend === 1 ? '▲ صعودی' : ind.supertrend === -1 ? '▼ نزولی' : '-'}</b> · ساختار: <b>${ind.structure || '-'}</b> · الگو: <b>${ind.candle_pattern || '-'}</b></div>
                <div>EMA9: ${ind.ema9 || '-'} · EMA21: ${ind.ema21 || '-'} · EMA50: ${ind.ema50 || '-'}</div>
                ${lv.support ? `<div>حمایت: <span style="color:#10B981;">$${lv.support}</span> (${lv.to_support_pct}% پایین‌تر) · مقاومت: <span style="color:#EF4444;">$${lv.resistance || '-'}</span> (${lv.to_resistance_pct || '-'}% بالاتر)</div>` : ''}
            </div>
            ${tfData.reasons_bull && tfData.reasons_bull.length ? `<div style="font-size:11px; color:#10B981; margin-top:6px; background:rgba(16,185,129,0.1); padding:6px; border-radius:6px;">✅ ${tfData.reasons_bull.join(' · ')}</div>` : ''}
            ${tfData.reasons_bear && tfData.reasons_bear.length ? `<div style="font-size:11px; color:#EF4444; margin-top:6px; background:rgba(239,68,68,0.1); padding:6px; border-radius:6px;">⚠️ ${tfData.reasons_bear.join(' · ')}</div>` : ''}
        </div>`;
    };

    const m = d.timeframes.medium_1h;
    const sl = m?.suggested_sl || 0;
    const tp1 = m?.suggested_tp1 || 0;
    const tp2 = m?.suggested_tp2 || 0;
    const rr = m?.risk_reward || 0;
    const curPrice = m?.price || 0;

    let capitalHtml = '';
    if (sl && curPrice) {
        const tradeSize = WALLET_BALANCE_USDT * 0.30;
        const slDistPct = Math.abs(curPrice - sl) / curPrice * 100;
        const riskUSDT = tradeSize * slDistPct / 100;
        const feeUSDT = tradeSize * 0.007;
        const tpDistPct = Math.abs(tp1 - curPrice) / curPrice * 100;
        const profitUSDT = tradeSize * tpDistPct / 100;
        const netProfit = profitUSDT - feeUSDT;
        capitalHtml = `
            <div class="glass-card" style="border-right:3px solid #3B82F6; background:rgba(59,130,246,0.08);">
                <div style="font-size:12px; color:#3B82F6; margin-bottom:10px;"><i class="fas fa-calculator"></i> ماشین‌حساب سرمایه (با ${WALLET_BALANCE_USDT} USDT)</div>
                <div style="display:flex; justify-content:space-between; font-size:12px; margin-bottom:5px;"><span>حجم معامله (۳۰٪):</span><span style="color:#E2E8F0;">$${tradeSize.toFixed(2)}</span></div>
                <div style="display:flex; justify-content:space-between; font-size:12px; margin-bottom:5px;"><span>ریسک در صورت SL:</span><span style="color:#EF4444;">$${riskUSDT.toFixed(2)} (${(riskUSDT/WALLET_BALANCE_USDT*100).toFixed(1)}%)</span></div>
                <div style="display:flex; justify-content:space-between; font-size:12px; margin-bottom:5px;"><span>کارمزد رفت‌وبرگشت:</span><span style="color:#F59E0B;">$${feeUSDT.toFixed(2)} (${(feeUSDT/riskUSDT*100).toFixed(0)}% از ریسک!)</span></div>
                <div style="display:flex; justify-content:space-between; font-size:12px; margin-bottom:5px;"><span>سود خالص در TP1:</span><span style="color:${netProfit>0?'#10B981':'#EF4444'};">$${netProfit.toFixed(2)}</span></div>
                <div style="font-size:11px; color:#F59E0B; margin-top:8px; padding-top:8px; border-top:1px solid rgba(255,255,255,0.1);">
                    ⚠️ کارمزد نوبیتکس ${(feeUSDT/riskUSDT*100).toFixed(0)}٪ از ریسک شما را می‌خورد. برای سوددهی واقعی، به سرمایه بالای ۳۰۰ دلار نیاز دارید.
                </div>
            </div>`;
    }

    let html = `
        <div class="glass-card" style="background:rgba(6,182,212,0.08); border:1px solid ${sigColor};">
            <div style="text-align:center;">
                <div style="font-size:11px; color:#94A3B8; margin-bottom:5px;">سیگنال تجمیعی ۳ تایم‌فریم</div>
                <div style="font-size:20px; font-weight:bold; color:${sigColor};">${d.label}</div>
                <div style="font-size:32px; font-weight:bold; color:${sigColor}; margin-top:4px;">${d.confidence.toFixed(0)}%</div>
                <div style="font-size:11px; color:#94A3B8; margin-top:5px;">
                    ${d.alignment.bull_count}/3 صعودی · ${d.alignment.bear_count}/3 نزولی
                    ${d.alignment.all_aligned ? ' · <span style="color:#10B981; font-weight:bold;">✅ هم‌سویی کامل</span>' : ''}
                </div>
            </div>
        </div>
        ${renderTF('کوتاه‌مدت (۱۵ دقیقه)', d.timeframes.short_15m)}
        ${renderTF('میان‌مدت (۱ ساعته)', d.timeframes.medium_1h)}
        ${renderTF('بلندمدت (۴ ساعته)', d.timeframes.long_4h)}
    `;

    if (sl && sl > 0 && curPrice) {
        html += `
            <div class="glass-card" style="border-right:3px solid #F59E0B;">
                <div style="font-size:12px; color:#F59E0B; margin-bottom:10px;"><i class="fas fa-bullseye"></i> سطوح پیشنهادی (بر اساس ۱ ساعته)</div>
                <div style="display:flex; justify-content:space-between; font-size:13px; margin-bottom:6px;"><span>ورود تقریبی:</span><span style="color:#3B82F6; font-weight:bold;">$${curPrice}</span></div>
                <div style="display:flex; justify-content:space-between; font-size:13px; margin-bottom:6px;"><span>حد ضرر:</span><span style="color:#EF4444; font-weight:bold;">$${sl}</span></div>
                <div style="display:flex; justify-content:space-between; font-size:13px; margin-bottom:6px;"><span>هدف اول (TP1):</span><span style="color:#10B981; font-weight:bold;">$${tp1}</span></div>
                <div style="display:flex; justify-content:space-between; font-size:13px; margin-bottom:6px;"><span>هدف دوم (TP2):</span><span style="color:#10B981; font-weight:bold;">$${tp2}</span></div>
                <div style="display:flex; justify-content:space-between; font-size:13px;"><span>نسبت R:R:</span><span style="color:#3B82F6; font-weight:bold;">1 : ${rr}</span></div>
            </div>`;
    }

    html += capitalHtml;
    html += `<div class="glass-card" style="text-align:center;"><a href="https://www.tradingview.com/chart/?symbol=BINANCE:${d.symbol}" target="_blank" style="color:#06B6D4; text-decoration:none; font-size:13px;"><i class="fas fa-chart-line"></i> مشاهده چارت TradingView</a></div>`;
    body.innerHTML = html;
}

// ================= راه‌اندازی =================
let intervalsStarted = false;
function initAppData() {
    if (localStorage.getItem('isLoggedIn') !== 'true') return;
    fetchCryptoList();
    fetchBotTrades(1, 'ALL');
    renderEmotions();
    fetchDashboardStats();
    fetchRobotLogs();
    fetchGridLogs();
    fetchArbLogs();
    fetchWalletDetails();
    if (!intervalsStarted) {
        intervalsStarted = true;
        setInterval(fetchRobotLogs, 5000);
        setInterval(fetchGridLogs, 8000);
        setInterval(fetchArbLogs, 8000);
        setInterval(fetchDashboardStats, 10000);
        setInterval(fetchWalletDetails, 20000);
    }
}

document.addEventListener("DOMContentLoaded", () => {
    if (localStorage.getItem('isLoggedIn') === 'true') {
        initAppData();
    }
});
