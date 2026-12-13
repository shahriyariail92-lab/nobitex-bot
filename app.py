import os
import time
import threading
import requests
import json
import websocket
import base64
from flask import Flask, jsonify, request
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func
from google import genai
from google.genai import types
import groq
import PIL.Image
import io
import math
from datetime import datetime, timezone
from cryptography.hazmat.primitives.asymmetric import ed25519

app = Flask(__name__)
CORS(app, resources={r"/*": {"origins": "*"}})

@app.after_request
def after_request(response):
    response.headers.add('Access-Control-Allow-Origin', '*')
    response.headers.add('Access-Control-Allow-Headers', 'Content-Type,Authorization')
    response.headers.add('Access-Control-Allow-Methods', 'GET,PUT,POST,DELETE,OPTIONS')
    return response

# ================= تنظیمات اصلی =================
TEST_MODE = False
RISK_PER_TRADE_PERCENT = 0.02
DAILY_DRAWDOWN_LIMIT = -3.0 
FEE_PERCENT = 0.5 
MAX_CONSECUTIVE_LOSSES = 3
MAX_DAILY_TRADES = 10
ARB_STOP_LOSS_PERCENT = 10.0 

EMA_ALLOCATION_PERCENT = 0.50  
GRID_ALLOCATION_PERCENT = 0.20 
ARB_ALLOCATION_PERCENT = 0.20  

GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '').strip()
if GEMINI_API_KEY: gemini_client = genai.Client(api_key=GEMINI_API_KEY)
GROQ_API_KEY = os.environ.get('GROQ_API_KEY', '').strip()
if GROQ_API_KEY: groq_client = groq.Groq(api_key=GROQ_API_KEY)

BALE_BOT_TOKEN = os.environ.get('BALE_BOT_TOKEN', '')
BALE_CHAT_ID = os.environ.get('BALE_CHAT_ID', '')

# 🆕 تغییر نام متغیرها به API Key و Secret Key
NOBITEX_API_KEY = os.environ.get('NOBITEX_API_KEY', '').strip()
NOBITEX_SECRET_KEY = os.environ.get('NOBITEX_SECRET_KEY', '').strip()

# ================= دیتابیس =================
db_url_str = os.environ.get('DATABASE_URL', 'sqlite:///local.db').strip()

if db_url_str.startswith("postgres://"):
    db_url_str = db_url_str.replace("postgres://", "postgresql+psycopg2://", 1)
elif db_url_str.startswith("postgresql://") and not db_url_str.startswith("postgresql+psycopg2://"):
    db_url_str = db_url_str.replace("postgresql://", "postgresql+psycopg2://", 1)

app.config['SQLALCHEMY_DATABASE_URI'] = db_url_str
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)

class BotState(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    is_active = db.Column(db.Boolean, default=False)
    in_position = db.Column(db.Boolean, default=False)
    position_type = db.Column(db.String(10), default="none")
    entry_price = db.Column(db.Float, default=0.0)
    stop_loss = db.Column(db.Float, default=0.0)
    take_profit = db.Column(db.Float, default=0.0)
    position_size = db.Column(db.Float, default=0.0)
    active_symbol = db.Column(db.String(20), default="BTCUSDT") 
    active_strategy = db.Column(db.String(20), default="ema")
    daily_pnl_percent = db.Column(db.Float, default=0.0) 
    consecutive_losses = db.Column(db.Integer, default=0)
    daily_trades_count = db.Column(db.Integer, default=0) 
    last_reset_date = db.Column(db.String(20), default="") 
    logs = db.Column(db.Text, default="[System] Database initialized.")
    partial_tp_hit = db.Column(db.Boolean, default=False)

class TradeHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    symbol = db.Column(db.String(20))
    trade_type = db.Column(db.String(15)) 
    entry_price = db.Column(db.Float)
    exit_price = db.Column(db.Float)
    pnl_percent = db.Column(db.Float)
    date = db.Column(db.String(30))
    bot_name = db.Column(db.String(10), default="EMA")

class GridState(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    is_active = db.Column(db.Boolean, default=False)
    symbol = db.Column(db.String(20), default="BTCUSDT")
    upper_price = db.Column(db.Float, default=0.0)
    lower_price = db.Column(db.Float, default=0.0)
    grid_count = db.Column(db.Integer, default=5)
    logs = db.Column(db.Text, default="[Grid System] Ready.")

class ArbBotState(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    is_active = db.Column(db.Boolean, default=False)
    symbol = db.Column(db.String(20), default="AUTO") 
    in_position = db.Column(db.Boolean, default=False)
    position_type = db.Column(db.String(10), default="none") 
    entry_spread = db.Column(db.Float, default=0.0)
    entry_nobitex_price = db.Column(db.Float, default=0.0)
    stop_loss_price = db.Column(db.Float, default=0.0)
    logs = db.Column(db.Text, default="[Arb System] Ready.")

def get_state():
    state = BotState.query.first()
    if not state:
        state = BotState()
        db.session.add(state)
        db.session.commit()
    return state

# 🆕 تابع جدید برای ساخت هدرهای امنیتی Ed25519
def get_nobitex_headers(method, path, body_str=""):
    if not NOBITEX_API_KEY or not NOBITEX_SECRET_KEY:
        return None
    timestamp = str(int(time.time() * 1000))
    message = f"{timestamp}{method}{path}{body_str}".encode('utf-8')
    try:
        secret_key_bytes = NOBITEX_SECRET_KEY.strip().encode('utf-8')
        missing_padding = len(secret_key_bytes) % 4
        if missing_padding:
            secret_key_bytes += b'=' * (4 - missing_padding)
        decoded_secret = base64.urlsafe_b64decode(secret_key_bytes)
        private_key = ed25519.Ed25519PrivateKey.from_private_bytes(decoded_secret)
        signature = private_key.sign(message)
        signature_b64 = base64.urlsafe_b64encode(signature).decode('utf-8').rstrip('=')
    except Exception as e:
        print(f"Signature Error: {e}")
        return None
        
    return {
        "Nobitex-Key": NOBITEX_API_KEY,
        "Nobitex-Signature": signature_b64,
        "Nobitex-Timestamp": timestamp,
        "Content-Type": "application/json",
        "User-Agent": "TraderBot/MyBot-1.0.0"
    }

def sync_with_exchange():
    state = get_state()
    if TEST_MODE or not NOBITEX_API_KEY:
        return
    try:
        path = "/market/orders/list"
        body_str = "{}"
        headers = get_nobitex_headers("POST", path, body_str)
        if not headers: return
        
        res = requests.post(f"https://apiv2.nobitex.ir{path}", headers=headers, data=body_str, timeout=10)
        if res.status_code == 200:
            data = res.json()
            open_orders = data.get('orders', [])
            if state.in_position and not open_orders:
                add_log("🔄 SYNC: Local DB shows open position, but Exchange is empty. Resetting DB.")
                state.in_position = False
                state.position_type = "none"
                state.entry_price = 0.0
                state.stop_loss = 0.0
                state.take_profit = 0.0
                state.position_size = 0.0
                state.partial_tp_hit = False
                db.session.commit()
    except Exception as e:
        print(f"Sync Error: {e}")

with app.app_context():
    try:
        db.create_all()
    except Exception as e:
        print(f"Schema mismatch: {e}")
    if not BotState.query.first(): db.session.add(BotState()); db.session.commit()
    if not GridState.query.first(): db.session.add(GridState()); db.session.commit()
    if not ArbBotState.query.first(): db.session.add(ArbBotState()); db.session.commit()
    sync_with_exchange()

radar_memory = {} 
mtf_cache = {}
movers_cache = {}
last_movers_time = 0
failed_targets_cooldown = {}

# ================= WebSocket =================
live_prices = {}
ws_connected = False

def on_ws_message(ws, message):
    try:
        data = json.loads(message)
        if "push" in data and "pub" in data["push"]:
            pub = data["push"]["pub"]
            if "data" in pub:
                ticker = pub["data"]
                symbol = ticker.get("symbol")
                price = float(ticker.get("lastTradePrice") or ticker.get("bestAskPrice") or 0)
                if symbol and price > 0: live_prices[symbol] = price
    except Exception: pass

def on_ws_close(ws, close_status_code, close_msg):
    global ws_connected
    ws_connected = False
    time.sleep(5)
    start_ws()

def on_ws_open(ws):
    global ws_connected
    ws_connected = True
    ws.send(json.dumps({"id": 1, "connect": {}}))
    symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ARBUSDT", "AUSDT", "GUSDT"]
    for i, sym in enumerate(symbols):
        ws.send(json.dumps({"id": i+2, "subscribe": {"channel": f"public:ticker-{sym}"}}))

def start_ws():
    ws = websocket.WebSocketApp("wss://ws.nobitex.ir/connection/websocket",
                                on_open=on_ws_open, on_message=on_ws_message, on_close=on_ws_close)
    ws.run_forever()

# ================= توابع کمکی =================
def add_log(message):
    state = get_state()
    new_log = f"[{time.strftime('%H:%M:%S')}] {message}"
    current_logs = state.logs.split('\n') if state.logs else []
    current_logs.insert(0, new_log)
    state.logs = '\n'.join(current_logs[:30])
    db.session.commit()
    print(new_log)

def add_grid_log(message):
    state = GridState.query.first()
    new_log = f"[{time.strftime('%H:%M:%S')}] {message}"
    state.logs = '\n'.join(([new_log] + (state.logs.split('\n') if state.logs else []))[:30])
    db.session.commit()

def add_arb_log(message):
    state = ArbBotState.query.first()
    new_log = f"[{time.strftime('%H:%M:%S')}] {message}"
    state.logs = '\n'.join(([new_log] + (state.logs.split('\n') if state.logs else []))[:30])
    db.session.commit()

def send_bale_notification(message):
    if not BALE_BOT_TOKEN or not BALE_CHAT_ID: return
    try: requests.post(f"https://tapi.bale.ai/bot{BALE_BOT_TOKEN}/sendMessage", json={"chat_id": BALE_CHAT_ID, "text": message}, timeout=10)
    except Exception: pass

def safe_get_request(url, headers=None, retries=3):
    for _ in range(retries):
        try:
            res = requests.get(url, headers=headers, timeout=10)
            if res.status_code == 429: time.sleep(5); continue
            return res
        except Exception: time.sleep(2)
    return None

# 🆕 استفاده از روش جدید برای خواندن موجودی
def get_account_balance():
    if TEST_MODE: return 1000.0
    if not NOBITEX_API_KEY or not NOBITEX_SECRET_KEY: return 0.0
        
    path = "/users/wallets/list"
    body_str = json.dumps({"type": "spot"}, separators=(',', ':'))
    headers = get_nobitex_headers("POST", path, body_str)
    
    try:
        res = requests.post(f"https://apiv2.nobitex.ir{path}", headers=headers, data=body_str, timeout=10)
        if res.status_code == 200:
            data = res.json()
            if data.get('status') == 'ok':
                for wallet in data.get('wallets', []):
                    if str(wallet.get('currency', '')).lower() == 'usdt':
                        return float(wallet.get('activeBalance', 0.0))
    except Exception as e:
        print(f"Wallet API Exception: {e}")
    return 0.0

def get_allocated_balance(bot_type):
    total_bal = get_account_balance()
    if bot_type == "EMA": return total_bal * EMA_ALLOCATION_PERCENT
    elif bot_type == "GRID": return total_bal * GRID_ALLOCATION_PERCENT
    elif bot_type == "ARB": return total_bal * ARB_ALLOCATION_PERCENT
    return 0.0

def get_ohlc_data(symbol, resolution=60, limit=50):
    end_time = int(time.time())
    start_time = end_time - (limit * resolution * 60)
    url = f"https://apiv2.nobitex.ir/market/udf/history?symbol={symbol}&resolution={resolution}&from={start_time}&to={end_time}"
    res = safe_get_request(url)
    if res:
        try:
            data = res.json()
            if data.get('s') == 'ok': return {"open": data['o'], "high": data['h'], "low": data['l'], "close": data['c'], "volume": data['v']}
        except Exception: pass
    return None

def get_nobitex_movers():
    try:
        res = requests.get("https://apiv2.nobitex.ir/market/stats", timeout=10)
        data = res.json().get('stats', {})
        usdt_pairs = []
        for sym, info in data.items():
            if sym.endswith('-usdt'):
                try:
                    latest = float(info.get('latest', 0))
                    day_change = float(info.get('dayChange', 0))
                    volume_usdt = float(info.get('volumeDst', 0)) 
                    if latest > 0 and volume_usdt > 5000: 
                        usdt_pairs.append({"symbol": sym.replace("-usdt", "").upper(), "price": latest, "change": day_change, "volume": volume_usdt})
                except Exception: continue
        usdt_pairs.sort(key=lambda x: x['change'], reverse=True)
        return {"gainers": usdt_pairs[:5], "losers": list(reversed(usdt_pairs[-5:]))}
    except Exception: return {"gainers": [], "losers": []}

def check_orderbook_walls(symbol):
    try:
        res = requests.get(f"https://apiv2.nobitex.ir/v2/orderbook/{symbol}", timeout=5)
        if res.status_code == 200:
            data = res.json()
            if data.get('status') == 'ok':
                bids = data.get('bids', [])[:5]; asks = data.get('asks', [])[:5] 
                total_bid_vol = sum(float(b[0]) * float(b[1]) for b in bids)
                total_ask_vol = sum(float(a[0]) * float(a[1]) for a in asks)
                if total_ask_vol == 0: return "neutral"
                ratio = total_bid_vol / total_ask_vol
                if ratio > 2.0: return "bullish_wall" 
                elif ratio < 0.5: return "bearish_wall" 
    except Exception: pass
    return "neutral"

# 🆕 استفاده از روش جدید برای ثبت سفارش
def execute_nobitex_order(order_type, amount, price=0, is_margin=False):
    state = get_state()
    base_currency = state.active_symbol.replace("USDT", "").lower().replace("_", "-") 
    if TEST_MODE:
        add_log(f"🧪 [TEST] {order_type.upper()} {amount} {base_currency.upper()} at ${round(price, 4)}")
        return True
    if not NOBITEX_API_KEY: return False
    
    path = "/margin/orders/add" if is_margin else "/market/orders/add"
    payload = {"type": order_type, "srcCurrency": base_currency, "dstCurrency": "usdt", "amount": str(amount)}
    if price > 0: payload["price"] = str(price); payload["execution"] = "limit" 
    else: payload["execution"] = "market" 
    
    body_str = json.dumps(payload, separators=(',', ':'))
    headers = get_nobitex_headers("POST", path, body_str)
    
    try:
        res = requests.post(f"https://apiv2.nobitex.ir{path}", headers=headers, data=body_str, timeout=15)
        res_data = res.json()
        if res_data.get('status') == 'ok':
            add_log(f"✅ سفارش ثبت شد. (ID: {res_data.get('order', {}).get('id')})")
            return True
        else: 
            add_log(f"❌ خطای نوبیتکس: {res.text}")
            return False
    except Exception as e:
        add_log(f"❌ خطای ارتباط: {e}")
        return False

# ================= اندیکاتورها (بدون تغییر) =================
def calculate_ema(prices, period):
    if len(prices) < period: return None
    multiplier = 2 / (period + 1)
    ema = sum(prices[:period]) / period
    for price in prices[period:]: ema = (price - ema) * multiplier + ema
    return ema

def calculate_supertrend(high, low, close, period=10, multiplier=3):
    if len(close) < period: return None
    tr_list = [max(high[i] - low[i], abs(high[i] - close[i-1]), abs(low[i] - close[i-1])) for i in range(1, len(close))]
    if len(tr_list) < period: return None
    atr = sum(tr_list[-period:]) / period; hl2 = (high[-1] + low[-1]) / 2
    return 1 if close[-1] > (hl2 - (multiplier * atr)) else -1

def calculate_macd(prices):
    if len(prices) < 26: return None, None
    ema_fast = calculate_ema(prices, 12); ema_slow = calculate_ema(prices, 26)
    if ema_fast is None or ema_slow is None: return None, None
    return ema_fast - ema_slow, (ema_fast - ema_slow) * 0.9 

def calculate_atr(highs, lows, closes, period=14):
    if len(closes) < period + 1: return None
    tr_list = [max(highs[i] - lows[i], abs(highs[i] - closes[i-1]), abs(lows[i] - closes[i-1])) for i in range(1, len(closes))]
    return sum(tr_list[-period:]) / period

def calculate_adx(highs, lows, closes, period=14):
    if len(closes) < period * 2: return 0
    tr_list, plus_dm, minus_dm = [], [], []
    for i in range(1, len(closes)):
        tr_list.append(max(highs[i] - lows[i], abs(highs[i] - closes[i-1]), abs(lows[i] - closes[i-1])))
        up, down = highs[i] - highs[i-1], lows[i-1] - lows[i]
        plus_dm.append(up if (up > down and up > 0) else 0)
        minus_dm.append(down if (down > up and down > 0) else 0)
    atr = sum(tr_list[-period:]) / period
    if atr == 0: return 0
    plus_di = (sum(plus_dm[-period:]) / period) / atr * 100
    minus_di = (sum(minus_dm[-period:]) / period) / atr * 100
    return abs(plus_di - minus_di) / (plus_di + minus_di) * 100 if (plus_di + minus_di) > 0 else 0

def get_mtf_trend(symbol):
    global mtf_cache
    if symbol in mtf_cache and (time.time() - mtf_cache[symbol]['time'] < 900): return mtf_cache[symbol]['trend']
    trend = "neutral"
    try:
        ohlc_1d = get_ohlc_data(symbol, 1440, 50); ohlc_4h = get_ohlc_data(symbol, 240, 50); ohlc_15m = get_ohlc_data(symbol, 15, 50)
        if ohlc_1d and ohlc_4h and ohlc_15m:
            c1, c4, c15 = ohlc_1d['close'][-1], ohlc_4h['close'][-1], ohlc_15m['close'][-1]
            e50_1d, e21_4h, e50_4h, e9_15m = calculate_ema(ohlc_1d['close'], 50), calculate_ema(ohlc_4h['close'], 21), calculate_ema(ohlc_4h['close'], 50), calculate_ema(ohlc_15m['close'], 9)
            db, h4b, m15b = e50_1d and (c1 > e50_1d), e21_4h and e50_4h and (c4 > e50_4h and e21_4h > e50_4h), e9_15m and (c15 > e9_15m)
            dbr, h4br, m15br = e50_1d and (c1 < e50_1d), e21_4h and e50_4h and (c4 < e50_4h and e21_4h < e50_4h), e9_15m and (c15 < e9_15m)
            if db and h4b and m15b: trend = "strong_bullish"
            elif dbr and h4br and m15br: trend = "strong_bearish"
            elif db and h4b: trend = "bullish"
            elif dbr and h4br: trend = "bearish"
            mtf_cache[symbol] = {'trend': trend, 'time': time.time()}
    except Exception: pass
    return trend

def perform_pump_dump_scan():
    global radar_memory
    results = []
    for sym in ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT"]:
        try:
            ohlc = get_ohlc_data(sym, 15, 30)
            if not ohlc or len(ohlc['close']) < 25: continue
            closes, volumes, opens = ohlc['close'][:-1], ohlc['volume'][:-1], ohlc['open'][:-1]
            current_price, current_open, current_vol = live_prices.get(sym, closes[-1]), opens[-1], volumes[-1]
            vol_ratio = current_vol / (sum(volumes[-20:]) / 20) if sum(volumes[-20:]) > 0 else 1
            if current_vol == 0: continue
            sma20 = sum(closes[-20:]) / 20; std_dev = (sum((x - sma20) ** 2 for x in closes[-20:]) / 20) ** 0.5
            bb_width = ((sma20 + (2 * std_dev)) - (sma20 - (2 * std_dev))) / sma20 * 100
            gains = [closes[i] - closes[i-1] if closes[i] > closes[i-1] else 0 for i in range(1, len(closes))]
            losses = [abs(closes[i] - closes[i-1]) if closes[i] < closes[i-1] else 0 for i in range(1, len(closes))]
            avg_gain, avg_loss = sum(gains[-14:]) / 14, sum(losses[-14:]) / 14
            rsi = 100 - (100 / (1 + (avg_gain / avg_loss))) if avg_loss > 0 else 100
            ohlc_1h = get_ohlc_data(sym, 60, 30)
            is_1h_downtrend = calculate_ema(ohlc_1h['close'], 9) < calculate_ema(ohlc_1h['close'], 21) if ohlc_1h else False
            status, color, score = "عادی", "#64748B", 0
            if bb_width < 3.0: status, color, score = "فشردگی", "#F59E0B", max(50, int(85 - (bb_width * 10)))
            if vol_ratio > 2.0: 
                if rsi > 65 and current_price < current_open: status, color, score = "هشدار دامپ", "#EF4444", min(100, int(70 + (vol_ratio * 5) + (rsi - 65)))
                elif rsi < 35 and current_price > current_open and not is_1h_downtrend: status, color, score = "احتمال پامپ", "#10B981", min(100, int(70 + (vol_ratio * 5) + (35 - rsi)))
                elif rsi < 35 and (current_price < current_open or is_1h_downtrend): status, color, score = "ادامه نزول", "#F97316", 50
            results.append({"symbol": sym.replace("USDT", ""), "price": current_price, "vol_ratio": round(vol_ratio, 2), "bb_width": round(bb_width, 2), "rsi": round(rsi, 2), "status": status, "score": score, "color": color})
            radar_memory[sym] = {"status": status, "score": score, "time": time.time()}
        except Exception: pass
    return results

def get_arbitrage_data():
    try:
        res = requests.get("https://nobitex-bot-5fs4.onrender.com/scan_arbitrage", timeout=90) 
        return res.json() if res.status_code == 200 else []
    except Exception: return []

# ================= ربات EMA =================
def bot_logic_loop():
    global movers_cache, last_movers_time, failed_targets_cooldown
    last_squeeze_log, last_adx_log = 0, 0     
    while True:
        with app.app_context():
            state = get_state()
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            if state.last_reset_date != today_str:
                state.daily_pnl_percent = 0.0; state.consecutive_losses = 0; state.daily_trades_count = 0; state.last_reset_date = today_str
                db.session.commit(); add_log("Daily PnL Reset.")
            
            if (state.daily_pnl_percent <= DAILY_DRAWDOWN_LIMIT or state.consecutive_losses >= MAX_CONSECUTIVE_LOSSES) and state.is_active:
                state.is_active = False; db.session.commit(); add_log("CIRCUIT BREAKER!"); send_bale_notification("ربات: ترمز اضطراری!")
            
            if state.daily_trades_count >= MAX_DAILY_TRADES: time.sleep(60); continue
            
            if state and state.is_active:
                try:
                    if state.active_strategy == "movers_hunter":
                        if time.time() - last_movers_time > 300:
                            movers_cache = get_nobitex_movers(); last_movers_time = time.time()
                        
                        best_target, signal, selected_ohlc = None, None, None
                        def analyze_target(sym):
                            try:
                                ohlc = get_ohlc_data(sym, 15, 30)
                                if not ohlc or len(ohlc['close']) < 25: return None
                                closes, volumes = ohlc['close'][:-1], ohlc['volume'][:-1]
                                if sum(volumes[-20:]) == 0 or (volumes[-1] / (sum(volumes[-20:]) / 20)) < 1.5: return None
                                gains = [closes[i] - closes[i-1] if closes[i] > closes[i-1] else 0 for i in range(1, len(closes))]
                                losses = [abs(closes[i] - closes[i-1]) if closes[i] < closes[i-1] else 0 for i in range(1, len(closes))]
                                rsi = 100 - (100 / (1 + (sum(gains[-14:]) / 14 / (sum(losses[-14:]) / 14)))) if sum(losses[-14:]) > 0 else 100
                                sma20 = sum(closes[-20:]) / 20; std_dev = (sum((x - sma20) ** 2 for x in closes[-20:]) / 20) ** 0.5
                                return {"rsi": rsi, "price": live_prices.get(sym, ohlc['close'][-1]), "lower_bb": sma20 - (2 * std_dev), "ohlc": ohlc}
                            except Exception: return None

                        for gainer in movers_cache.get("gainers", []):
                            sym = f"{gainer['symbol']}USDT"
                            if time.time() - failed_targets_cooldown.get(sym, 0) < 300: continue 
                            analysis = analyze_target(sym)
                            if analysis and 40 < analysis["rsi"] < 60: best_target, signal, selected_ohlc = sym, "long", analysis["ohlc"]; add_log(f"🚀 Momentum: {sym}"); break
                        
                        if not best_target and movers_cache.get("losers"):
                            for loser in movers_cache["losers"]:
                                sym = f"{loser['symbol']}USDT"
                                if time.time() - failed_targets_cooldown.get(sym, 0) < 300: continue 
                                analysis = analyze_target(sym)
                                if analysis and analysis["rsi"] < 30 and analysis["price"] <= analysis["lower_bb"]: best_target, signal, selected_ohlc = sym, "long", analysis["ohlc"]; add_log(f"🎯 Dip: {sym}"); break
                        
                        if best_target and signal == "long" and selected_ohlc:
                            current_price = live_prices.get(best_target, selected_ohlc['close'][-1])
                            spread_ok = False
                            try:
                                ob = requests.get(f"https://apiv2.nobitex.ir/v2/orderbook/{best_target.upper()}", timeout=5).json()
                                if ob.get('status') == 'ok' and ob.get('bids') and ob.get('asks'):
                                    if ((float(ob['asks'][0][0]) - float(ob['bids'][0][0])) / float(ob['bids'][0][0])) * 100 <= 1.5: spread_ok = True
                                    else: failed_targets_cooldown[best_target] = time.time()
                            except Exception: failed_targets_cooldown[best_target] = time.time()
                            
                            if spread_ok:
                                balance = get_allocated_balance("EMA") 
                                atr = calculate_atr(selected_ohlc['high'], selected_ohlc['low'], selected_ohlc['close'], 14)
                                if atr and balance > 0:
                                    sl_price = current_price - (atr * 3.0) 
                                    size = math.floor(((balance * RISK_PER_TRADE_PERCENT) / abs(current_price - sl_price)) * 1e6) / 1e6 if abs(current_price - sl_price) > 0 else 0
                                    if (size * current_price) < 20.0: size = round(20.0 / current_price, 4)
                                    add_log(f"💰 Bal: ${round(balance, 2)} | Size: {size}")
                                    
                                    if size > 0 and execute_nobitex_order("buy", size, current_price):
                                        state.active_symbol = best_target
                                        state.in_position = True; state.position_type = "long"; state.entry_price = current_price; state.stop_loss = sl_price; state.take_profit = current_price + (atr * 4); state.position_size = size; state.daily_trades_count += 1; state.partial_tp_hit = False; db.session.commit()
                                        send_bale_notification(f"ربات: LONG {best_target} باز شد!")
                                    else: failed_targets_cooldown[best_target] = time.time()
                                else:
                                    if balance <= 0: add_log(f"❌ Reject: Balance is ${balance}.")
                                    failed_targets_cooldown[best_target] = time.time()
                        time.sleep(5); continue
                    
                    current_symbol = state.active_symbol
                    if not state.in_position and BotState.query.filter_by(in_position=True).first(): time.sleep(10); continue
                    
                    ohlc = get_ohlc_data(current_symbol)
                    if ohlc and len(ohlc['close']) > 0:
                        close_prices = ohlc['close']; current_price = live_prices.get(current_symbol, close_prices[-1])
                        radar_signal = radar_memory.get(current_symbol, {"status": "عادی", "score": 0, "time": 0})
                        is_radar_fresh = (time.time() - radar_signal["time"]) < 600
                        rf_short = is_radar_fresh and radar_signal["score"] >= 90 and "دامپ" in radar_signal["status"]
                        rf_long = is_radar_fresh and radar_signal["score"] >= 90 and "پامپ" in radar_signal["status"]

                        if not state.in_position:
                            signal, strategy = None, state.active_strategy
                            atr = calculate_atr(ohlc['high'], ohlc['low'], close_prices, 14); adx = calculate_adx(ohlc['high'], ohlc['low'], close_prices, 14)
                            
                            if is_radar_fresh and "فشردگی" in radar_signal["status"] and not rf_long and not rf_short:
                                if time.time() - last_squeeze_log > 300: add_log("Squeeze. Skip."); last_squeeze_log = time.time()
                                time.sleep(5); continue
                            if adx and adx < 25 and not rf_long and not rf_short:
                                if time.time() - last_adx_log > 300: add_log(f"ADX weak ({adx:.2f}). Skip."); last_adx_log = time.time()
                                time.sleep(5); continue
                            
                            if strategy == "ema":
                                ema9, ema21, supertrend = calculate_ema(close_prices, 9), calculate_ema(close_prices, 21), calculate_supertrend(ohlc['high'], ohlc['low'], close_prices)
                                if ema9 and ema21 and supertrend:
                                    if ema9 > ema21 and supertrend == 1: signal = "long"
                                    elif ema9 < ema21 and supertrend == -1: signal = "short"
                            elif strategy == "macd":
                                macd, sig = calculate_macd(close_prices)
                                if macd and sig: signal = "long" if macd > sig else "short"
                            elif strategy == "dip_hunter":
                                gains = [close_prices[i] - close_prices[i-1] if close_prices[i] > close_prices[i-1] else 0 for i in range(1, len(close_prices))]
                                losses = [abs(close_prices[i] - close_prices[i-1]) if close_prices[i] < close_prices[i-1] else 0 for i in range(1, len(close_prices))]
                                rsi = 100 - (100 / (1 + (sum(gains[-14:]) / 14 / (sum(losses[-14:]) / 14)))) if sum(losses[-14:]) > 0 else 100
                                if rsi < 30: signal = "long"

                            if rf_short: signal = "short"
                            elif rf_long: signal = "long"

                            if signal and atr:
                                if strategy != "dip_hunter":
                                    mtf_trend = get_mtf_trend(current_symbol)
                                    if (signal == "long" and "bearish" in mtf_trend) or (signal == "short" and "bullish" in mtf_trend): time.sleep(5); continue
                                obi = check_orderbook_walls(current_symbol)
                                if (signal == "long" and obi == "bearish_wall") or (signal == "short" and obi == "bullish_wall"): time.sleep(5); continue
                                
                                balance = get_allocated_balance("EMA") 
                                if signal == "long":
                                    sl_price = current_price - (atr * (3.0 if strategy == "dip_hunter" else 2.0)) 
                                    size = math.floor(((balance * RISK_PER_TRADE_PERCENT) / abs(current_price - sl_price)) * 1e6) / 1e6 if abs(current_price - sl_price) > 0 else 0
                                    if (size * current_price) < 20.0: size = round(20.0 / current_price, 4)
                                    if size > 0 and execute_nobitex_order("buy", size, current_price):
                                        state.in_position = True; state.position_type = "long"; state.entry_price = current_price; state.stop_loss = sl_price; state.take_profit = current_price + (atr * 4); state.position_size = size; state.daily_trades_count += 1; state.partial_tp_hit = False; db.session.commit()
                                        send_bale_notification(f"ربات: LONG {current_symbol} باز شد!")
                                elif signal == "short":
                                    sl_price = current_price + (atr * 2.0) 
                                    size = math.floor(((balance * RISK_PER_TRADE_PERCENT) / abs(current_price - sl_price)) * 1e6) / 1e6 if abs(current_price - sl_price) > 0 else 0
                                    if (size * current_price) < 20.0: size = round(20.0 / current_price, 4)
                                    if size > 0 and execute_nobitex_order("sell", size, current_price):
                                        state.in_position = True; state.position_type = "short"; state.entry_price = current_price; state.stop_loss = sl_price; state.take_profit = current_price - (atr * 3); state.position_size = size; state.daily_trades_count += 1; state.partial_tp_hit = False; db.session.commit()
                                        send_bale_notification(f"ربات: SHORT {current_symbol} باز شد!")

                        elif state.in_position:
                            atr = calculate_atr(ohlc['high'], ohlc['low'], close_prices, 14)
                            btc_ohlc = get_ohlc_data("BTCUSDT", 15, 3)
                            if btc_ohlc and len(btc_ohlc['close']) >= 3 and state.position_type == "long":
                                if ((btc_ohlc['close'][-1] - btc_ohlc['close'][-2]) / btc_ohlc['close'][-2]) * 100 < -2.0:
                                    if execute_nobitex_order("sell", state.position_size, current_price): state.in_position = False; state.partial_tp_hit = False; db.session.commit(); send_bale_notification(f"🚨 خروج اضطراری از {current_symbol}.")
                                    continue

                            if state.position_type == "long":
                                if current_price >= state.take_profit and not state.partial_tp_hit:
                                    half_size = math.floor((state.position_size / 2) * 1e6) / 1e6
                                    if execute_nobitex_order("sell", half_size, current_price):
                                        state.position_size -= half_size; state.stop_loss = state.entry_price; state.take_profit = current_price + (atr * 4); state.partial_tp_hit = True; db.session.commit(); send_bale_notification(f"💰 ۵۰٪ {current_symbol} فروخته شد.")
                                elif current_price > state.entry_price + (atr * 1.5) and state.stop_loss < state.entry_price: state.stop_loss = state.entry_price; db.session.commit()
                                elif atr:
                                    new_sl = current_price - (atr * 2.0) 
                                    if new_sl > state.stop_loss and current_price > state.entry_price: state.stop_loss = new_sl; db.session.commit()
                            elif state.position_type == "short":
                                if current_price <= state.take_profit and not state.partial_tp_hit:
                                    half_size = math.floor((state.position_size / 2) * 1e6) / 1e6
                                    if execute_nobitex_order("buy", half_size, current_price):
                                        state.position_size -= half_size; state.stop_loss = state.entry_price; state.take_profit = current_price - (atr * 4); state.partial_tp_hit = True; db.session.commit(); send_bale_notification(f"💰 ۵۰٪ شورت {current_symbol} بسته شد.")
                                elif current_price < state.entry_price - (atr * 1.5) and state.stop_loss > state.entry_price: state.stop_loss = state.entry_price; db.session.commit()
                                elif atr:
                                    new_sl = current_price + (atr * 2.0) 
                                    if new_sl < state.stop_loss and current_price < state.entry_price: state.stop_loss = new_sl; db.session.commit()

                            if (state.position_type == "long" and current_price <= state.stop_loss) or (state.position_type == "short" and current_price >= state.stop_loss):
                                if execute_nobitex_order("sell" if state.position_type == "long" else "buy", state.position_size, current_price):
                                    raw_pnl = ((current_price - state.entry_price) / state.entry_price) * 100 if state.position_type == "long" else ((state.entry_price - current_price) / state.entry_price) * 100
                                    pnl = raw_pnl - FEE_PERCENT 
                                    db.session.add(TradeHistory(symbol=current_symbol, trade_type=state.position_type, entry_price=state.entry_price, exit_price=current_price, pnl_percent=pnl, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="EMA"))
                                    state.in_position = False; state.daily_pnl_percent += pnl; state.consecutive_losses += 1; state.partial_tp_hit = False; db.session.commit()
                                    send_bale_notification(f"ربات: حد ضرر فعال شد. (PnL: {round(pnl, 2)}%)")
                except Exception as e: add_log(f"Loop Error: {e}")
        time.sleep(2)

# ================= ربات گرید =================
def grid_logic_loop():
    time.sleep(10); last_logged_level, grid_last_action = None, None 
    while True:
        with app.app_context():
            state = GridState.query.first()
            if state and state.is_active and state.upper_price > 0 and state.lower_price > 0:
                try:
                    ohlc = get_ohlc_data(state.symbol, 5, 2)
                    if ohlc and len(ohlc['close']) > 0:
                        current_price = live_prices.get(state.symbol, ohlc['close'][-1])
                        order_size = (get_allocated_balance("GRID") / current_price) * 0.1 
                        step = (state.upper_price - state.lower_price) / state.grid_count
                        level_idx = max(0, min(int((current_price - state.lower_price) / step), state.grid_count))
                        if current_price <= state.lower_price and grid_last_action != "BUY":
                            if execute_nobitex_order("buy", order_size, current_price):
                                db.session.add(TradeHistory(symbol=state.symbol, trade_type="grid_buy", entry_price=current_price, exit_price=current_price, pnl_percent=0, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="GRID")); db.session.commit(); grid_last_action = "BUY"
                        elif current_price >= state.upper_price and grid_last_action != "SELL":
                            if execute_nobitex_order("sell", order_size, current_price):
                                db.session.add(TradeHistory(symbol=state.symbol, trade_type="grid_sell", entry_price=current_price, exit_price=current_price, pnl_percent=0, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="GRID")); db.session.commit(); grid_last_action = "SELL"
                        else:
                            if state.lower_price * 1.01 < current_price < state.upper_price * 0.99: grid_last_action = None 
                            if last_logged_level != f"Level_{level_idx}": add_grid_log(f"⚪ [GRID] Level {level_idx} (${round(current_price, 2)})."); last_logged_level = f"Level_{level_idx}"
                except Exception: pass
        time.sleep(5)

# ================= ربات آربیتراژ =================
def arb_bot_logic_loop():
    time.sleep(20)
    while True:
        with app.app_context():
            state = ArbBotState.query.first()
            if state and state.is_active:
                try:
                    arb_data = get_arbitrage_data()
                    if not arb_data: time.sleep(60); continue
                    if not state.in_position:
                        opp = arb_data[0]; order_size = (get_allocated_balance("ARB") / opp['nobitex_price']) * 0.5 
                        if opp['spread'] >= 2.5:
                            if execute_nobitex_order("sell", order_size, opp['nobitex_price'], is_margin=True):
                                state.in_position, state.position_type, state.symbol, state.entry_spread, state.entry_nobitex_price, state.stop_loss_price = True, "short", opp['symbol'], opp['spread'], opp['nobitex_price'], opp['nobitex_price'] * 1.1; db.session.commit()
                        elif opp['spread'] <= -2.5:
                            if execute_nobitex_order("buy", order_size, opp['nobitex_price'], is_margin=True):
                                state.in_position, state.position_type, state.symbol, state.entry_spread, state.entry_nobitex_price, state.stop_loss_price = True, "long", opp['symbol'], opp['spread'], opp['nobitex_price'], opp['nobitex_price'] * 0.9; db.session.commit()
                    elif state.in_position:
                        current = next((item for item in arb_data if item['symbol'] == state.symbol), None)
                        if current:
                            if (state.position_type == "short" and current['nobitex_price'] >= state.stop_loss_price) or (state.position_type == "long" and current['nobitex_price'] <= state.stop_loss_price):
                                if execute_nobitex_order("buy" if state.position_type == "short" else "sell", order_size, current['nobitex_price'], is_margin=True):
                                    state.in_position = False; state.position_type = "none"; db.session.commit()
                            elif (state.position_type == "short" and current['spread'] <= 0.5) or (state.position_type == "long" and current['spread'] >= -0.5):
                                if execute_nobitex_order("buy" if state.position_type == "short" else "sell", order_size, current['nobitex_price'], is_margin=True):
                                    state.in_position = False; state.position_type = "none"; db.session.commit()
                except Exception: pass
        time.sleep(60)

# ================= اسکنر خودکار و هشدار =================
last_alerts = {} 
def pump_dump_auto_loop():
    time.sleep(30) 
    while True:
        try:
            for item in perform_pump_dump_scan():
                if item['score'] >= 80 and (item['symbol'] not in last_alerts or time.time() - last_alerts[item['symbol']] > 14400):
                    send_bale_notification(f"رادار: {item['status']} برای {item['symbol']} | احتمال: {item['score']}%"); last_alerts[item['symbol']] = time.time()
        except Exception: pass
        time.sleep(300) 

last_arb_alerts = {}
def arbitrage_alert_loop():
    time.sleep(15)
    while True:
        try:
            for item in get_arbitrage_data():
                if abs(item['spread']) >= 2.0 and (item['symbol'] not in last_arb_alerts or time.time() - last_arb_alerts[item['symbol']] > 7200):
                    send_bale_notification(f"🚨 آربیتراژ: {item['symbol']} | اختلاف: {item['spread']}%"); last_arb_alerts[item['symbol']] = time.time()
        except Exception: pass
        time.sleep(600) 

last_report_date = ""
def daily_report_loop():
    global last_report_date
    time.sleep(30)
    while True:
        try:
            now = datetime.now(); today_str = now.strftime("%Y-%m-%d")
            if now.strftime("%H:%M") == "23:59" and last_report_date != today_str:
                with app.app_context():
                    state, grid, arb = get_state(), GridState.query.first(), ArbBotState.query.first()
                    send_bale_notification(f"📊 گزارش روزانه ({today_str})\nEMA: {'فعال' if state.is_active else 'خاموش'} | گرید: {'فعال' if grid.is_active else 'خاموش'} | آربیتراژ: {'فعال' if arb.is_active else 'خاموش'}")
                    last_report_date = today_str
        except Exception: pass
        time.sleep(60)

# ================= اجرای تردها =================
threads_started = False
@app.before_request
def start_background_threads():
    global threads_started
    if not threads_started:
        threading.Thread(target=start_ws, daemon=True).start()
        threading.Thread(target=bot_logic_loop, daemon=True).start()
        threading.Thread(target=pump_dump_auto_loop, daemon=True).start()
        threading.Thread(target=arbitrage_alert_loop, daemon=True).start()
        threading.Thread(target=grid_logic_loop, daemon=True).start()
        threading.Thread(target=arb_bot_logic_loop, daemon=True).start()
        threading.Thread(target=daily_report_loop, daemon=True).start()
        threads_started = True

# ================= API Routes =================
@app.route('/status', methods=['GET'])
def get_status():
    state = get_state()
    return jsonify({"is_active": state.is_active, "in_position": state.in_position, "position_type": state.position_type, "entry_price": state.entry_price, "stop_loss": state.stop_loss, "take_profit": state.take_profit, "position_size": state.position_size, "active_symbol": state.active_symbol, "active_strategy": state.active_strategy, "daily_pnl": round(state.daily_pnl_percent, 2), "consecutive_losses": state.consecutive_losses, "logs": state.logs.split('\n') if state.logs else []})

@app.route('/journal', methods=['GET'])
def get_journal():
    page = int(request.args.get('page', 1)); bot_filter = request.args.get('bot', 'ALL')
    q = TradeHistory.query if bot_filter == 'ALL' else TradeHistory.query.filter(TradeHistory.bot_name == bot_filter)
    gross_profit = q.filter(TradeHistory.pnl_percent > 0).with_entities(func.sum(TradeHistory.pnl_percent)).scalar() or 0
    gross_loss = abs(q.filter(TradeHistory.pnl_percent < 0).with_entities(func.sum(TradeHistory.pnl_percent)).scalar() or 0)
    total_trades, winning_trades = q.count(), q.filter(TradeHistory.pnl_percent > 0).count()
    trades_page = q.order_by(TradeHistory.id.desc()).paginate(page=page, per_page=20, error_out=False)
    return jsonify({"trades": [{"symbol": t.symbol, "type": t.trade_type, "entry": str(t.entry_price), "exit": str(t.exit_price), "pnl": round(t.pnl_percent, 2), "date": t.date, "bot_name": t.bot_name} for t in trades_page.items], "stats": {"profit_factor": round(gross_profit / gross_loss, 2) if gross_loss > 0 else 0, "win_rate": round((winning_trades / total_trades) * 100, 2) if total_trades > 0 else 0, "total_trades": total_trades}, "has_next": trades_page.has_next})

@app.route('/dashboard_stats', methods=['GET'])
def dashboard_stats():
    state, grid, arb = get_state(), GridState.query.first(), ArbBotState.query.first()
    total_trades, winning_trades = TradeHistory.query.count(), TradeHistory.query.filter(TradeHistory.pnl_percent > 0).count()
    gross_profit = db.session.query(func.sum(TradeHistory.pnl_percent)).filter(TradeHistory.pnl_percent > 0).scalar() or 0
    gross_loss = abs(db.session.query(func.sum(TradeHistory.pnl_percent)).filter(TradeHistory.pnl_percent < 0).scalar() or 0)
    return jsonify({"ema_active": state.is_active, "grid_active": grid.is_active, "arb_active": arb.is_active, "total_trades": total_trades, "win_rate": round((winning_trades / total_trades) * 100, 1) if total_trades > 0 else 0, "net_pnl": round(gross_profit - gross_loss, 2)})

@app.route('/wallet_balance', methods=['GET'])
def wallet_balance():
    return jsonify({"usdt_balance": get_account_balance()})

@app.route('/global_stop', methods=['POST'])
def global_stop():
    get_state().is_active = False; GridState.query.first().is_active = False; ArbBotState.query.first().is_active = False; db.session.commit()
    return jsonify({"status": "success", "message": "همه ربات‌ها خاموش شدند."})

@app.route('/toggle', methods=['POST'])
def toggle_bot():
    state = get_state()
    if state.daily_pnl_percent <= DAILY_DRAWDOWN_LIMIT and not state.is_active: return jsonify({"status": "error", "message": "ترمز روزانه فعال است!"}), 400
    state.is_active = not state.is_active; db.session.commit(); add_log("User toggled bot.")
    return jsonify({"status": "success", "is_active": state.is_active})

@app.route('/reset_breaker', methods=['POST'])
def reset_breaker():
    state = get_state(); state.consecutive_losses = 0; state.daily_pnl_percent = 0.0; db.session.commit()
    return jsonify({"status": "success", "message": "ریست شد."})

@app.route('/set_symbol', methods=['POST'])
def set_symbol():
    state = get_state()
    if state.in_position: return jsonify({"status": "error", "message": "پوزیشن باز است!"}), 400
    state.active_symbol = request.json['symbol']; db.session.commit(); return jsonify({"status": "success"})

@app.route('/set_strategy', methods=['POST'])
def set_strategy():
    state = get_state()
    if state.in_position: return jsonify({"status": "error", "message": "پوزیشن باز است!"}), 400
    state.active_strategy = request.json['strategy']; db.session.commit(); return jsonify({"status": "success"})

@app.route('/close_position', methods=['POST'])
def close_position():
    state = get_state()
    if state.in_position and execute_nobitex_order("sell" if state.position_type == "long" else "buy", state.position_size, 0):
        state.in_position = False; state.partial_tp_hit = False; db.session.commit(); return jsonify({"status": "success", "message": "بسته شد."})
    return jsonify({"status": "error", "message": "خطا یا پوزیشن باز نیست."}), 400

@app.route('/scan_pump_dump', methods=['GET'])
def api_scan_pump_dump(): return jsonify(perform_pump_dump_scan())

@app.route('/scan_movers', methods=['GET'])
def scan_movers(): return jsonify(get_nobitex_movers())

@app.route('/scan_binance', methods=['GET'])
def scan_binance_proxy():
    try: return jsonify(requests.get("https://nobitex-bot-5fs4.onrender.com/scan_binance", timeout=90).json())
    except Exception as e: return jsonify({"error": str(e)}), 500

@app.route('/scan_arbitrage', methods=['GET'])
def scan_arbitrage_proxy():
    try: return jsonify(requests.get("https://nobitex-bot-5fs4.onrender.com/scan_arbitrage", timeout=90).json())
    except Exception as e: return jsonify({"error": str(e)}), 500

@app.route('/grid/status', methods=['GET'])
def grid_status():
    state = GridState.query.first()
    return jsonify({"is_active": state.is_active, "symbol": state.symbol, "upper_price": state.upper_price, "lower_price": state.lower_price, "grid_count": state.grid_count, "logs": state.logs.split('\n') if state.logs else []})

@app.route('/grid/toggle', methods=['POST'])
def grid_toggle():
    state = GridState.query.first(); state.is_active = not state.is_active; db.session.commit()
    return jsonify({"status": "success", "is_active": state.is_active})

@app.route('/grid/set_params', methods=['POST'])
def grid_set_params():
    state = GridState.query.first(); data = request.json
    state.upper_price, state.lower_price, state.symbol = float(data['upper']), float(data['lower']), data['symbol']; db.session.commit()
    return jsonify({"status": "success"})

@app.route('/arb_bot/status', methods=['GET'])
def arb_bot_status():
    state = ArbBotState.query.first()
    return jsonify({"is_active": state.is_active, "symbol": state.symbol, "in_position": state.in_position, "position_type": state.position_type, "entry_spread": state.entry_spread, "logs": state.logs.split('\n') if state.logs else []})

@app.route('/arb_bot/toggle', methods=['POST'])
def arb_bot_toggle():
    state = ArbBotState.query.first(); state.is_active = not state.is_active; db.session.commit()
    return jsonify({"status": "success", "is_active": state.is_active})

@app.route('/arb_bot/force_reset', methods=['POST'])
def arb_bot_force_reset():
    state = ArbBotState.query.first(); state.in_position = False; state.position_type = "none"; state.symbol = "AUTO"; db.session.commit()
    return jsonify({"status": "success", "message": "ریست شد."})

@app.route('/analyze', methods=['POST', 'OPTIONS'])
def analyze_chart():
    if request.method == 'OPTIONS': return jsonify({"status": "ok"}), 200
    if 'image' not in request.files: return jsonify({"error": "عکسی ارسال نشده"}), 400
    try:
        file = request.files['image']; img = PIL.Image.open(io.BytesIO(file.read())); img.thumbnail((800, 800)); buffered = io.BytesIO(); img.convert('RGB').save(buffered, format="JPEG"); base64_image = base64.b64encode(buffered.getvalue()).decode('utf-8')
        prompt = "You are a technical analyst. Analyze the chart image and provide a comprehensive analysis in Persian: 1. Overall Trend 2. Support & Resistance 3. Indicators 4. Patterns 5. Trading Plan."
        ai_text = ""
        if GEMINI_API_KEY:
            try: ai_text = gemini_client.models.generate_content(model='gemini-2.5-flash', contents=[prompt, img]).text
            except Exception: pass
        if not ai_text and GROQ_API_KEY:
            try:
                response = groq_client.chat.completions.create(model="meta-llama/llama-4-scout-17b-16e-instruct", messages=[{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64_image}}]}], temperature=0.5, max_tokens=1000)
                ai_text = response.choices[0].message.content
            except Exception: pass
        if ai_text: return jsonify({"analysis": ai_text})
        return jsonify({"error": "AI Failed"}), 500
    except Exception as e: return jsonify({"error": str(e)}), 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
