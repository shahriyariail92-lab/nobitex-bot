import os
import time
import threading
import requests
from flask import Flask, jsonify, request
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func
from google import genai
from google.genai import types
import groq
import PIL.Image
import io
import base64
import math
from datetime import datetime, timezone

app = Flask(__name__)
CORS(app, resources={r"/*": {"origins": "*"}})

@app.after_request
def after_request(response):
    response.headers.add('Access-Control-Allow-Origin', '*')
    response.headers.add('Access-Control-Allow-Headers', 'Content-Type,Authorization')
    response.headers.add('Access-Control-Allow-Methods', 'GET,PUT,POST,DELETE,OPTIONS')
    return response

# ================= تنظیمات اصلی =================
TEST_MODE = False # ❗ در حالت واقعی هستیم
RISK_PER_TRADE_PERCENT = 0.02
DAILY_DRAWDOWN_LIMIT = -3.0 
FEE_PERCENT = 0.5 
MAX_CONSECUTIVE_LOSSES = 3
MAX_DAILY_TRADES = 10
ARB_STOP_LOSS_PERCENT = 10.0 

# تخصیص سرمایه
EMA_ALLOCATION_PERCENT = 0.30  
GRID_ALLOCATION_PERCENT = 0.20 
ARB_ALLOCATION_PERCENT = 0.20  

GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '').strip()
if GEMINI_API_KEY: gemini_client = genai.Client(api_key=GEMINI_API_KEY)
GROQ_API_KEY = os.environ.get('GROQ_API_KEY', '').strip()
if GROQ_API_KEY: groq_client = groq.Groq(api_key=GROQ_API_KEY)

BALE_BOT_TOKEN = os.environ.get('BALE_BOT_TOKEN', '')
BALE_CHAT_ID = os.environ.get('BALE_CHAT_ID', '')
NOBITEX_API_TOKEN = os.environ.get('NOBITEX_API_TOKEN', '')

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

def sync_with_exchange():
    state = get_state()
    if TEST_MODE or not NOBITEX_API_TOKEN:
        return
    try:
        headers = {"Authorization": f"Token {NOBITEX_API_TOKEN}"}
        res = requests.get("https://apiv2.nobitex.ir/orders/list", headers=headers, timeout=10)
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
                db.session.commit()
    except Exception as e:
        print(f"Sync Error: {e}")

with app.app_context():
    try:
        db.create_all()
        BotState.query.first()
        ArbBotState.query.first()
        TradeHistory.query.first()
    except Exception as e:
        print(f"Schema mismatch detected: {e}. Recreating tables...")
        try:
            TradeHistory.__table__.drop(db.engine)
            BotState.__table__.drop(db.engine)
            GridState.__table__.drop(db.engine)
            ArbBotState.__table__.drop(db.engine)
            db.create_all()
            print("Tables successfully recreated.")
        except Exception as drop_e:
            print(f"Failed to recreate tables: {drop_e}")
            
    if not BotState.query.first():
        db.session.add(BotState())
        db.session.commit()
        
    if not GridState.query.first():
        db.session.add(GridState())
        db.session.commit()

    if not ArbBotState.query.first():
        db.session.add(ArbBotState())
        db.session.commit()
    
    sync_with_exchange()

radar_memory = {} 
mtf_cache = {}

def add_log(message):
    state = get_state()
    timestamp = time.strftime("%H:%M:%S")
    new_log = f"[{timestamp}] {message}"
    current_logs = state.logs.split('\n') if state.logs else []
    current_logs.insert(0, new_log)
    state.logs = '\n'.join(current_logs[:10])
    db.session.commit()
    print(new_log)

def add_grid_log(message):
    state = GridState.query.first()
    timestamp = time.strftime("%H:%M:%S")
    new_log = f"[{timestamp}] {message}"
    current_logs = state.logs.split('\n') if state.logs else []
    current_logs.insert(0, new_log)
    state.logs = '\n'.join(current_logs[:10])
    db.session.commit()
    print(new_log)

def add_arb_log(message):
    state = ArbBotState.query.first()
    timestamp = time.strftime("%H:%M:%S")
    new_log = f"[{timestamp}] {message}"
    current_logs = state.logs.split('\n') if state.logs else []
    current_logs.insert(0, new_log)
    state.logs = '\n'.join(current_logs[:10])
    db.session.commit()
    print(new_log)

def send_bale_notification(message):
    if not BALE_BOT_TOKEN or not BALE_CHAT_ID: return
    try:
        url = f"https://tapi.bale.ai/bot{BALE_BOT_TOKEN}/sendMessage"
        requests.post(url, json={"chat_id": BALE_CHAT_ID, "text": message}, timeout=10)
    except Exception as e: print(f"Bale Error: {e}")

def safe_get_request(url, headers=None, retries=3):
    for attempt in range(retries):
        try:
            res = requests.get(url, headers=headers, timeout=10)
            if res.status_code == 429:
                time.sleep(5) 
                continue
            return res
        except Exception: time.sleep(2)
    return None

def get_account_balance():
    if TEST_MODE or not NOBITEX_API_TOKEN: return 1000.0
    url = "https://apiv2.nobitex.ir/users/wallets/list"
    headers = {"Authorization": f"Token {NOBITEX_API_TOKEN}"}
    res = safe_get_request(url, headers=headers)
    if res:
        try:
            data = res.json()
            if data.get('status') == 'ok':
                for wallet in data['wallets']:
                    if wallet['currency'] == 'usdt': return float(wallet['balance'])
        except Exception: pass
    return 0.0

def get_allocated_balance(bot_type):
    total_bal = get_account_balance()
    if bot_type == "EMA":
        return total_bal * EMA_ALLOCATION_PERCENT
    elif bot_type == "GRID":
        return total_bal * GRID_ALLOCATION_PERCENT
    elif bot_type == "ARB":
        return total_bal * ARB_ALLOCATION_PERCENT
    return 0.0

def get_ohlc_data(symbol, resolution=60, limit=50):
    end_time = int(time.time())
    start_time = end_time - (limit * resolution * 60)
    url = f"https://apiv2.nobitex.ir/market/udf/history?symbol={symbol}&resolution={resolution}&from={start_time}&to={end_time}"
    res = safe_get_request(url, headers={'User-Agent': 'Mozilla/5.0'})
    if res:
        try:
            data = res.json()
            if data.get('s') == 'ok':
                return {"open": data['o'], "high": data['h'], "low": data['l'], "close": data['c'], "volume": data['v']}
        except Exception: pass
    return None

def check_orderbook_walls(symbol):
    try:
        url = f"https://apiv2.nobitex.ir/v2/orderbook/{symbol}"
        res = requests.get(url, timeout=5)
        if res.status_code == 200:
            data = res.json()
            if data.get('status') == 'ok':
                bids = data.get('bids', [])[:5] 
                asks = data.get('asks', [])[:5] 
                total_bid_vol = sum(float(b[0]) * float(b[1]) for b in bids)
                total_ask_vol = sum(float(a[0]) * float(a[1]) for a in asks)
                if total_ask_vol == 0: return "neutral"
                ratio = total_bid_vol / total_ask_vol
                if ratio > 2.0: return "bullish_wall" 
                elif ratio < 0.5: return "bearish_wall" 
                return "neutral"
    except Exception as e:
        print(f"OBI Error: {e}")
    return "neutral"

def execute_nobitex_order(order_type, amount, price=0, is_margin=False):
    state = get_state()
    base_currency = state.active_symbol.replace("USDT", "").lower()

    if TEST_MODE:
        slippage = price * 0.002 if order_type == "buy" else price * -0.002 
        simulated_price = price + slippage
        add_log(f"🧪 [TEST] {order_type.upper()} {amount} {base_currency.upper()} at ${round(simulated_price, 4)} (Slippage applied)")
        return True
    
    if not NOBITEX_API_TOKEN:
        add_log("❌ توکن API نوبیتکس تنظیم نشده است.")
        return False

    url = "https://apiv2.nobitex.ir/margin/orders/add" if is_margin else "https://apiv2.nobitex.ir/orders/add"
    headers = {"Authorization": f"Token {NOBITEX_API_TOKEN}"}
    
    data = {
        "type": order_type,
        "srcCurrency": base_currency,
        "dstCurrency": "usdt",
        "amount": str(amount),
    }
    
    if price > 0:
        data["price"] = str(price)
        data["execution"] = "limit" 
    else:
        data["execution"] = "market" 
        
    try:
        res = requests.post(url, headers=headers, data=data, timeout=10)
        
        # 🆕 بررسی دقیق کد وضعیت HTTP
        if res.status_code != 200:
            add_log(f"❌ خطای HTTP {res.status_code} از نوبیتکس. پاسخ: {res.text[:100]}")
            return False
            
        # 🆕 تلاش برای خواندن JSON (اگر نوبیتکس HTML برگرداند، اینجا مدیریت می‌شود)
        try:
            res_data = res.json()
        except ValueError:
            add_log(f"❌ پاسخ نامعتبر از نوبیتکس (HTML دریافت شد): {res.text[:100]}")
            return False
            
        if res_data.get('status') == 'ok':
            order_id = res_data.get('order', {}).get('id')
            add_log(f"✅ سفارش {'MARIGIN' if is_margin else 'SPOT'} {data.get('execution')} {order_type} ثبت شد. (ID: {order_id})")
            return True
        else:
            add_log(f"❌ خطای نوبیتکس: {res.text}")
            return False
    except Exception as e:
        add_log(f"❌ خطای ارتباط شبکه: {e}")
        return False

# ================= اندیکاتورها =================
def calculate_ema(prices, period):
    if len(prices) < period: return None
    multiplier = 2 / (period + 1)
    ema = sum(prices[:period]) / period
    for price in prices[period:]: ema = (price - ema) * multiplier + ema
    return ema

def calculate_supertrend(high, low, close, period=10, multiplier=3):
    if len(close) < period: return None
    tr_list = []
    for i in range(1, len(close)):
        tr = max(high[i] - low[i], abs(high[i] - close[i-1]), abs(low[i] - close[i-1]))
        tr_list.append(tr)
    if len(tr_list) < period: return None
    atr = sum(tr_list[-period:]) / period
    hl2 = (high[-1] + low[-1]) / 2
    lower_band = hl2 - (multiplier * atr)
    return 1 if close[-1] > lower_band else -1

def calculate_macd(prices):
    if len(prices) < 26: return None, None
    ema_fast = calculate_ema(prices, 12)
    ema_slow = calculate_ema(prices, 26)
    if ema_fast is None or ema_slow is None: return None, None
    macd_line = ema_fast - ema_slow
    signal_line = macd_line * 0.9 
    return macd_line, signal_line

def calculate_atr(highs, lows, closes, period=14):
    if len(closes) < period + 1: return None
    tr_list = []
    for i in range(1, len(closes)):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i-1]), abs(lows[i] - closes[i-1]))
        tr_list.append(tr)
    return sum(tr_list[-period:]) / period

def calculate_adx(highs, lows, closes, period=14):
    if len(closes) < period * 2: return 0
    tr_list, plus_dm, minus_dm = [], [], []
    for i in range(1, len(closes)):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i-1]), abs(lows[i] - closes[i-1]))
        tr_list.append(tr)
        up_move = highs[i] - highs[i-1]
        down_move = lows[i-1] - lows[i]
        plus_dm.append(up_move if (up_move > down_move and up_move > 0) else 0)
        minus_dm.append(down_move if (down_move > up_move and down_move > 0) else 0)

    if len(tr_list) < period: return 0
    atr = sum(tr_list[-period:]) / period
    if atr == 0: return 0
    plus_di = (sum(plus_dm[-period:]) / period) / atr * 100
    minus_di = (sum(minus_dm[-period:]) / period) / atr * 100
    dx = abs(plus_di - minus_di) / (plus_di + minus_di) * 100 if (plus_di + minus_di) > 0 else 0
    return dx

def get_mtf_trend(symbol):
    global mtf_cache
    current_time = time.time()
    
    if symbol in mtf_cache and (current_time - mtf_cache[symbol]['time'] < 900):
        return mtf_cache[symbol]['trend']
    
    trend = "neutral"
    try:
        ohlc_1d = get_ohlc_data(symbol=symbol, resolution=1440, limit=50)
        ohlc_4h = get_ohlc_data(symbol=symbol, resolution=240, limit=50)
        ohlc_15m = get_ohlc_data(symbol=symbol, resolution=15, limit=50)

        if ohlc_1d and ohlc_4h and ohlc_15m:
            close_1d = ohlc_1d['close'][-1]
            ema50_1d = calculate_ema(ohlc_1d['close'], 50)
            
            close_4h = ohlc_4h['close'][-1]
            ema21_4h = calculate_ema(ohlc_4h['close'], 21)
            ema50_4h = calculate_ema(ohlc_4h['close'], 50)
            
            close_15m = ohlc_15m['close'][-1]
            ema9_15m = calculate_ema(ohlc_15m['close'], 9)
            
            daily_bullish = ema50_1d and (close_1d > ema50_1d)
            h4_bullish = ema21_4h and ema50_4h and (close_4h > ema50_4h and ema21_4h > ema50_4h)
            m15_bullish = ema9_15m and (close_15m > ema9_15m)
            
            daily_bearish = ema50_1d and (close_1d < ema50_1d)
            h4_bearish = ema21_4h and ema50_4h and (close_4h < ema50_4h and ema21_4h < ema50_4h)
            m15_bearish = ema9_15m and (close_15m < ema9_15m)

            if daily_bullish and h4_bullish and m15_bullish:
                trend = "strong_bullish"
            elif daily_bearish and h4_bearish and m15_bearish:
                trend = "strong_bearish"
            elif daily_bullish and h4_bullish:
                trend = "bullish"
            elif daily_bearish and h4_bearish:
                trend = "bearish"
                
            mtf_cache[symbol] = {'trend': trend, 'time': current_time}
            
    except Exception as e:
        print(f"MTF Error: {e}")
        
    return trend

def perform_pump_dump_scan():
    global radar_memory
    symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT"]
    results = []
    
    for sym in symbols:
        try:
            ohlc = get_ohlc_data(symbol=sym, resolution=15, limit=30)
            if not ohlc or len(ohlc['close']) < 25: continue
            closes = ohlc['close'][:-1] 
            volumes = ohlc['volume'][:-1]
            opens = ohlc['open'][:-1]
            current_price = closes[-1]
            current_open = opens[-1]
            current_vol = volumes[-1]
            avg_vol = sum(volumes[-20:]) / 20
            vol_ratio = current_vol / avg_vol if avg_vol > 0 else 1
            if current_vol == 0: continue

            sma20 = sum(closes[-20:]) / 20
            variance = sum((x - sma20) ** 2 for x in closes[-20:]) / 20
            std_dev = variance ** 0.5
            bb_width = ((sma20 + (2 * std_dev)) - (sma20 - (2 * std_dev))) / sma20 * 100
            
            gains, losses = [], []
            for i in range(1, len(closes)):
                change = closes[i] - closes[i-1]
                gains.append(change if change > 0 else 0)
                losses.append(abs(change) if change < 0 else 0)
            avg_gain = sum(gains[-14:]) / 14 if len(gains) >= 14 else 0
            avg_loss = sum(losses[-14:]) / 14 if len(losses) >= 14 else 0
            rsi = 100 - (100 / (1 + (avg_gain / avg_loss))) if avg_loss > 0 else 100
            
            ohlc_1h = get_ohlc_data(symbol=sym, resolution=60, limit=30)
            ema9_1h = calculate_ema(ohlc_1h['close'], 9) if ohlc_1h else None
            ema21_1h = calculate_ema(ohlc_1h['close'], 21) if ohlc_1h else None
            is_1h_downtrend = True if (ema9_1h and ema21_1h and ema9_1h < ema21_1h) else False
            
            status = "عادی"
            color = "#64748B"
            score = 0
            if bb_width < 3.0:
                status = "در حال جمع شدن انرژی (فشردگی)"
                color = "#F59E0B"
                score = int(85 - (bb_width * 10)) 
                if score < 50: score = 50
            if vol_ratio > 2.0: 
                if rsi > 65 and current_price < current_open:
                    status = "هشدار دامپ (فروش نهنگ)"
                    color = "#EF4444"
                    score = min(100, int(70 + (vol_ratio * 5) + (rsi - 65)))
                elif rsi < 35 and current_price > current_open and not is_1h_downtrend:
                    status = "احتمال پامپ (خرید نهنگ)"
                    color = "#10B981"
                    score = min(100, int(70 + (vol_ratio * 5) + (35 - rsi)))
                elif rsi < 35 and (current_price < current_open or is_1h_downtrend):
                    status = "ادامه روند نزولی (مراقب باشید)"
                    color = "#F97316" 
                    score = 50

            results.append({
                "symbol": sym.replace("USDT", ""), "price": current_price, "vol_ratio": round(vol_ratio, 2),
                "bb_width": round(bb_width, 2), "rsi": round(rsi, 2), "status": status, "score": score, "color": color
            })
            
            radar_memory[sym] = {"status": status, "score": score, "time": time.time()}
            
        except Exception as e: print(f"Error scanning {sym}: {e}")
    return results

def get_arbitrage_data():
    try:
        nobitex_url = "https://apiv2.nobitex.ir/market/stats"
        nobitex_res = requests.get(nobitex_url, timeout=10)
        nobitex_data = nobitex_res.json().get('stats', {})

        binance_url = "https://data-api.binance.vision/api/v3/ticker/price"
        binance_res = requests.get(binance_url, timeout=10)
        binance_data = {item['symbol']: float(item['price']) for item in binance_res.json()}

        symbols = ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "BNB", "TRX", "LTC", "DOT", "SHIB", "AVAX", "LINK", "MATIC", "UNI", "ATOM", "ETC", "XLM", "FIL", "APT"]
        
        results = []
        for sym in symbols:
            b_symbol = f"{sym}USDT"
            n_symbol = f"{sym.lower()}-usdt"
            
            if b_symbol in binance_data and n_symbol in nobitex_data:
                b_price = binance_data[b_symbol]
                n_price = float(nobitex_data[n_symbol]['latest'])
                
                if b_price > 0:
                    spread = ((n_price - b_price) / b_price) * 100
                    results.append({
                        "symbol": sym,
                        "binance_price": b_price,
                        "nobitex_price": n_price,
                        "spread": round(spread, 2)
                    })
        
        results.sort(key=lambda x: abs(x['spread']), reverse=True)
        return results
    except Exception as e:
        print(f"Arbitrage Scan Error: {e}")
        return []

# ================= ربات EMA (با استراتژی شکار اصلاح) =================
def bot_logic_loop():
    last_squeeze_log_time = 0 
    last_adx_log_time = 0     
    while True:
        with app.app_context():
            state = get_state()
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            if state.last_reset_date != today_str:
                state.daily_pnl_percent = 0.0
                state.consecutive_losses = 0 
                state.daily_trades_count = 0 
                state.last_reset_date = today_str
                db.session.commit()
                add_log("Daily PnL, Loss Counter, and Trade Count Reset to 0%.")
            
            if state.daily_pnl_percent <= DAILY_DRAWDOWN_LIMIT:
                if state.is_active:
                    state.is_active = False
                    db.session.commit()
                    add_log("CIRCUIT BREAKER TRIGGERED! Daily loss limit reached.")
                    send_bale_notification("ربات معامله‌گر: ترمز اضطراری (ضرر روزانه) فعال شد! ربات خاموش شد.")
            
            if state.consecutive_losses >= MAX_CONSECUTIVE_LOSSES:
                if state.is_active:
                    state.is_active = False
                    db.session.commit()
                    add_log(f"CIRCUIT BREAKER TRIGGERED! {MAX_CONSECUTIVE_LOSSES} consecutive losses reached.")
                    send_bale_notification(f"ربات معامله‌گر: ترمز اضطراری ({MAX_CONSECUTIVE_LOSSES} ضرر متوالی)! ربات خاموش شد.")
            
            if state.daily_trades_count >= MAX_DAILY_TRADES:
                if state.is_active:
                    add_log(f"🛑 MAX DAILY TRADES REACHED ({MAX_DAILY_TRADES}). Skipping new trades today.")
                    time.sleep(60)
                    continue
            
            if state and state.is_active:
                try:
                    current_symbol = state.active_symbol
                    
                    if not state.in_position:
                        any_open_position = BotState.query.filter_by(in_position=True).first()
                        if any_open_position:
                            add_log("🛑 CORRELATION FILTER: Another bot has an open position. Skipping.")
                            time.sleep(10)
                            continue

                    ohlc = get_ohlc_data(symbol=current_symbol)
                    if ohlc and len(ohlc['close']) > 0:
                        close_prices = ohlc['close']
                        current_price = close_prices[-1]
                        
                        radar_signal = radar_memory.get(current_symbol, {"status": "عادی", "score": 0, "time": 0})
                        is_radar_fresh = (time.time() - radar_signal["time"]) < 600
                        radar_force_short = is_radar_fresh and radar_signal["score"] >= 90 and "دامپ" in radar_signal["status"]
                        radar_force_long = is_radar_fresh and radar_signal["score"] >= 90 and "پامپ" in radar_signal["status"]

                        if not state.in_position:
                            signal = None
                            strategy = state.active_strategy
                            atr = calculate_atr(ohlc['high'], ohlc['low'], close_prices, 14)
                            adx = calculate_adx(ohlc['high'], ohlc['low'], close_prices, 14)
                            
                            if is_radar_fresh and "فشردگی" in radar_signal["status"] and not radar_force_long and not radar_force_short:
                                if time.time() - last_squeeze_log_time > 300:
                                    add_log("Market is ranging (Squeeze). Skipping trade to avoid whipsaw.")
                                    last_squeeze_log_time = time.time()
                                time.sleep(5)
                                continue

                            if adx and adx < 25 and not radar_force_long and not radar_force_short:
                                if time.time() - last_adx_log_time > 300:
                                    add_log(f"ADX is weak ({adx:.2f}). Ranging market. Skipping trade.")
                                    last_adx_log_time = time.time()
                                time.sleep(5)
                                continue
                            
                            if strategy == "ema":
                                ema9 = calculate_ema(close_prices, 9)
                                ema21 = calculate_ema(close_prices, 21)
                                supertrend = calculate_supertrend(ohlc['high'], ohlc['low'], close_prices)
                                if ema9 and ema21 and supertrend:
                                    if ema9 > ema21 and supertrend == 1: signal = "long"
                                    elif ema9 < ema21 and supertrend == -1: signal = "short"
                            
                            elif strategy == "macd":
                                macd_line, signal_line = calculate_macd(close_prices)
                                if macd_line and signal_line:
                                    if macd_line > signal_line: signal = "long"
                                    elif macd_line < signal_line: signal = "short"
                            
                            # 🆕 استراتژی شکار اصلاح (Dip Hunter)
                            elif strategy == "dip_hunter":
                                # محاسبه RSI برای تشخیص اشباع فروش
                                gains, losses = [], []
                                for i in range(1, len(close_prices)):
                                    change = close_prices[i] - close_prices[i-1]
                                    gains.append(change if change > 0 else 0)
                                    losses.append(abs(change) if change < 0 else 0)
                                avg_gain = sum(gains[-14:]) / 14 if len(gains) >= 14 else 0
                                avg_loss = sum(losses[-14:]) / 14 if len(losses) >= 14 else 0
                                rsi = 100 - (100 / (1 + (avg_gain / avg_loss))) if avg_loss > 0 else 100
                                
                                if rsi < 30: # اشباع فروش شدید (اصلاح بزرگ)
                                    signal = "long"
                                    add_log(f"🩸 DIP DETECTED! RSI is {round(rsi,2)}. Preparing to buy the dip.")

                            if radar_force_short: signal = "short"
                            elif radar_force_long: signal = "long"

                            if signal and atr:
                                # 🆕 در استراتژی شکار اصلاح، فیلترهای روند را نادیده می‌گیریم تا کف را بگیریم
                                if strategy != "dip_hunter":
                                    mtf_trend = get_mtf_trend(current_symbol)
                                    if signal == "long" and ("bearish" in mtf_trend):
                                        add_log(f"🛑 MTF Reject: LONG ignored. 1D/4H Trend is {mtf_trend}.")
                                        time.sleep(5)
                                        continue
                                    if signal == "short" and ("bullish" in mtf_trend):
                                        add_log(f"🛑 MTF Reject: SHORT ignored. 1D/4H Trend is {mtf_trend}.")
                                        time.sleep(5)
                                        continue
                                
                                obi = check_orderbook_walls(current_symbol)
                                if signal == "long" and obi == "bearish_wall":
                                    add_log("🛑 OBI Reject: Strong SELL wall detected. LONG ignored.")
                                    time.sleep(5)
                                    continue
                                if signal == "short" and obi == "bullish_wall":
                                    add_log("🛑 OBI Reject: Strong BUY wall detected. SHORT ignored.")
                                    time.sleep(5)
                                    continue

                                balance = get_allocated_balance("EMA") 
                                if signal == "long":
                                    # در شکار اصلاح، حد ضرر را کمی بازتر می‌گیریم (ATR * 3) چون نوسان بالاست
                                    sl_multiplier = 3.0 if strategy == "dip_hunter" else 2.0
                                    sl_price = current_price - (atr * sl_multiplier) 
                                    size = math.floor(((balance * RISK_PER_TRADE_PERCENT) / abs(current_price - sl_price)) * 1e6) / 1e6 if abs(current_price - sl_price) > 0 else 0
                                    if size > 0 and execute_nobitex_order("buy", size, current_price):
                                        state.in_position = True
                                        state.position_type = "long"
                                        state.entry_price = current_price
                                        state.stop_loss = sl_price
                                        state.take_profit = current_price + (atr * 4) # تارگت بالاتر برای اصلاح
                                        state.position_size = size
                                        state.daily_trades_count += 1 
                                        db.session.commit()
                                        msg = f"ربات: LONG {current_symbol} باز شد! (استراتژی: {strategy.upper()})"
                                        add_log(msg)
                                        send_bale_notification(msg)
                                elif signal == "short":
                                    sl_price = current_price + (atr * 2.0) 
                                    size = math.floor(((balance * RISK_PER_TRADE_PERCENT) / abs(current_price - sl_price)) * 1e6) / 1e6 if abs(current_price - sl_price) > 0 else 0
                                    if size > 0 and execute_nobitex_order("sell", size, current_price):
                                        state.in_position = True
                                        state.position_type = "short"
                                        state.entry_price = current_price
                                        state.stop_loss = sl_price
                                        state.take_profit = current_price - (atr * 3)
                                        state.position_size = size
                                        state.daily_trades_count += 1 
                                        db.session.commit()
                                        msg = f"ربات: SHORT {current_symbol} باز شد! (استراتژی: {strategy.upper()})"
                                        add_log(msg)
                                        send_bale_notification(msg)
                            
                            else: add_log("Analyzing " + current_symbol + "... Waiting for signal.")

                        elif state.in_position:
                            # ... (کدهای مدیریت پوزیشن باز دقیقا مثل قبل) ...
                            atr = calculate_atr(ohlc['high'], ohlc['low'], close_prices, 14)
                            if state.position_type == "long":
                                if current_price >= state.take_profit:
                                    if state.stop_loss < state.take_profit * 0.99: 
                                        state.stop_loss = state.take_profit * 0.99 
                                        state.take_profit = current_price + (atr * 2.0) 
                                        db.session.commit()
                                        add_log("🚀 Trailing TP Activated! SL moved to lock profit, TP extended.")
                                elif current_price > state.entry_price * 1.015 and state.stop_loss < state.entry_price:
                                    state.stop_loss = state.entry_price
                                    db.session.commit()
                                    add_log("Trailing Stop: SL moved to Breakeven (Long)")
                                elif atr:
                                    new_sl = current_price - (atr * 2.0) 
                                    if new_sl > state.stop_loss and current_price > state.entry_price:
                                        state.stop_loss = new_sl
                                        db.session.commit()
                                        add_log("Trailing Stop updated (Long)")
                                        
                            elif state.position_type == "short":
                                if current_price <= state.take_profit:
                                    if state.stop_loss > state.take_profit * 1.01:
                                        state.stop_loss = state.take_profit * 1.01
                                        state.take_profit = current_price - (atr * 2.0)
                                        db.session.commit()
                                        add_log("🚀 Trailing TP Activated! SL moved to lock profit, TP extended.")
                                elif current_price < state.entry_price * 0.985 and state.stop_loss > state.entry_price:
                                    state.stop_loss = state.entry_price
                                    db.session.commit()
                                    add_log("Trailing Stop: SL moved to Breakeven (Short)")
                                elif atr:
                                    new_sl = current_price + (atr * 2.0) 
                                    if new_sl < state.stop_loss and current_price < state.entry_price:
                                        state.stop_loss = new_sl
                                        db.session.commit()
                                        add_log("Trailing Stop updated (Short)")

                            if (state.position_type == "long" and current_price <= state.stop_loss) or \
                               (state.position_type == "short" and current_price >= state.stop_loss):
                                if execute_nobitex_order("sell" if state.position_type == "long" else "buy", state.position_size, current_price):
                                    raw_pnl = ((current_price - state.entry_price) / state.entry_price) * 100 if state.position_type == "long" else ((state.entry_price - current_price) / state.entry_price) * 100
                                    pnl = raw_pnl - FEE_PERCENT 
                                    db.session.add(TradeHistory(symbol=current_symbol, trade_type=state.position_type, entry_price=state.entry_price, exit_price=current_price, pnl_percent=pnl, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="EMA"))
                                    add_log("STOP LOSS HIT! PnL: " + str(round(pnl, 2)) + "%")
                                    send_bale_notification(f"ربات: حد ضرر فعال شد. (PnL: {round(pnl, 2)}%)")
                                    state.in_position = False
                                    state.daily_pnl_percent += pnl 
                                    state.consecutive_losses += 1
                                    db.session.commit()
                            
                            elif (state.position_type == "long" and current_price >= state.take_profit) or \
                                 (state.position_type == "short" and current_price <= state.take_profit):
                                if execute_nobitex_order("sell" if state.position_type == "long" else "buy", state.position_size, current_price):
                                    raw_pnl = ((current_price - state.entry_price) / state.entry_price) * 100 if state.position_type == "long" else ((state.entry_price - current_price) / state.entry_price) * 100
                                    pnl = raw_pnl - FEE_PERCENT
                                    db.session.add(TradeHistory(symbol=current_symbol, trade_type=state.position_type, entry_price=state.entry_price, exit_price=current_price, pnl_percent=pnl, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="EMA"))
                                    add_log("TAKE PROFIT HIT! PnL: " + str(round(pnl, 2)) + "%")
                                    send_bale_notification(f"ربات: حد سود فعال شد. (PnL: {round(pnl, 2)}%)")
                                    state.in_position = False
                                    state.daily_pnl_percent += pnl 
                                    state.consecutive_losses = 0
                                    db.session.commit()

                except Exception as e: add_log(f"Loop Error: {e}")
        time.sleep(5)

# ================= ربات گرید =================
def grid_logic_loop():
    # ... (کدهای ربات گرید بدون تغییر) ...
    time.sleep(10)
    last_logged_level = None 
    grid_last_action = None 
    
    while True:
        with app.app_context():
            state = GridState.query.first()
            if state and state.is_active and state.upper_price > 0 and state.lower_price > 0:
                try:
                    ohlc = get_ohlc_data(symbol=state.symbol, resolution=5, limit=2)
                    if ohlc and len(ohlc['close']) > 0:
                        current_price = ohlc['close'][-1]
                        
                        allocated_bal = get_allocated_balance("GRID")
                        order_size = (allocated_bal / current_price) * 0.1 
                        
                        price_range = state.upper_price - state.lower_price
                        step = price_range / state.grid_count
                        current_level_index = int((current_price - state.lower_price) / step)
                        current_level_index = max(0, min(current_level_index, state.grid_count))
                        
                        if current_price <= state.lower_price:
                            if grid_last_action != "BUY":
                                add_grid_log(f"🟢 [GRID] Price hit LOWER bound (${current_price}). Firing BUY order.")
                                execute_nobitex_order("buy", order_size, current_price)
                                db.session.add(TradeHistory(symbol=state.symbol, trade_type="grid_buy", entry_price=current_price, exit_price=current_price, pnl_percent=0, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="GRID"))
                                db.session.commit()
                                grid_last_action = "BUY"
                                
                        elif current_price >= state.upper_price:
                            if grid_last_action != "SELL":
                                add_grid_log(f"🔴 [GRID] Price hit UPPER bound (${current_price}). Firing SELL order.")
                                execute_nobitex_order("sell", order_size, current_price)
                                db.session.add(TradeHistory(symbol=state.symbol, trade_type="grid_sell", entry_price=current_price, exit_price=current_price, pnl_percent=0, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="GRID"))
                                db.session.commit()
                                grid_last_action = "SELL"
                                
                        else:
                            if current_price > state.lower_price * 1.01 and current_price < state.upper_price * 0.99:
                                grid_last_action = None 
                                
                            level_name = f"Level_{current_level_index}"
                            if last_logged_level != level_name:
                                add_grid_log(f"⚪ [GRID] Price is at Grid Level {current_level_index} (${round(current_price, 2)}). Waiting for next trigger.")
                                last_logged_level = level_name
                                
                except Exception as e:
                    print(f"Grid Loop Error: {e}")
        time.sleep(15)

# ================= ربات آربیتراژ =================
def arb_bot_logic_loop():
    # ... (کدهای ربات آربیتراژ بدون تغییر) ...
    time.sleep(20)
    while True:
        with app.app_context():
            state = ArbBotState.query.first()
            if state and state.is_active:
                try:
                    arb_data = get_arbitrage_data()
                    if not arb_data:
                        time.sleep(60)
                        continue
                    
                    if not state.in_position:
                        best_opportunity = arb_data[0]
                        current_spread = best_opportunity['spread']
                        n_price = best_opportunity['nobitex_price']
                        target_symbol = best_opportunity['symbol']
                        
                        allocated_bal = get_allocated_balance("ARB")
                        order_size = (allocated_bal / n_price) * 0.5 
                        
                        if current_spread >= 2.5:
                            add_arb_log(f"🟢 [ARB] Auto-Selected {target_symbol} (Spread: +{current_spread}%). Opening SHORT.")
                            success = execute_nobitex_order("sell", order_size, n_price, is_margin=True) 
                            
                            if success: 
                                state.in_position = True
                                state.position_type = "short"
                                state.symbol = target_symbol 
                                state.entry_spread = current_spread
                                state.entry_nobitex_price = n_price
                                state.stop_loss_price = n_price * (1 + (ARB_STOP_LOSS_PERCENT / 100))
                                db.session.commit()
                                send_bale_notification(f"ربات آربیتراژ: شکار کرد! SHORT {target_symbol} (Spread: {current_spread}%)")
                            else:
                                add_arb_log("❌ Failed to open SHORT position. Please check API Token/Balance.")
                            
                        elif current_spread <= -2.5:
                            add_arb_log(f"🔵 [ARB] Auto-Selected {target_symbol} (Spread: {current_spread}%). Opening LONG.")
                            success = execute_nobitex_order("buy", order_size, n_price, is_margin=True)
                            
                            if success: 
                                state.in_position = True
                                state.position_type = "long"
                                state.symbol = target_symbol
                                state.entry_spread = current_spread
                                state.entry_nobitex_price = n_price
                                state.stop_loss_price = n_price * (1 - (ARB_STOP_LOSS_PERCENT / 100))
                                db.session.commit()
                                send_bale_notification(f"ربات آربیتراژ: شکار کرد! LONG {target_symbol} (Spread: {current_spread}%)")
                            else:
                                add_arb_log("❌ Failed to open LONG position. Please check API Token/Balance.")
                            
                    elif state.in_position:
                        current_coin_data = next((item for item in arb_data if item['symbol'] == state.symbol), None)
                        
                        if current_coin_data:
                            current_spread = current_coin_data['spread']
                            n_price = current_coin_data['nobitex_price']
                            
                            if (state.position_type == "short" and n_price >= state.stop_loss_price) or \
                               (state.position_type == "long" and n_price <= state.stop_loss_price):
                                add_arb_log(f"🛑 [ARB] STOP LOSS HIT on {state.symbol}! Price moved {ARB_STOP_LOSS_PERCENT}% against us.")
                                success = execute_nobitex_order("buy" if state.position_type == "short" else "sell", order_size, n_price, is_margin=True)
                                
                                if success:
                                    db.session.add(TradeHistory(symbol=state.symbol, trade_type=f"arb_{state.position_type}", entry_price=state.entry_nobitex_price, exit_price=n_price, pnl_percent=-ARB_STOP_LOSS_PERCENT, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="ARB"))
                                    state.in_position = False
                                    state.position_type = "none"
                                    db.session.commit()
                                    send_bale_notification(f"🚨 ربات آربیتراژ: حد ضرر {state.symbol} فعال شد! (-{ARB_STOP_LOSS_PERCENT}%)")
                                else:
                                    add_arb_log("❌ Failed to close STOP LOSS. Retrying...")

                            elif (state.position_type == "short" and current_spread <= 0.5) or \
                                 (state.position_type == "long" and current_spread >= -0.5):
                                
                                add_arb_log(f"🎯 [ARB] {state.symbol} Spread closed to {current_spread}%. Closing position.")
                                success = execute_nobitex_order("buy" if state.position_type == "short" else "sell", order_size, n_price, is_margin=True)
                                
                                if success:
                                    profit = abs(state.entry_spread - current_spread)
                                    db.session.add(TradeHistory(symbol=state.symbol, trade_type=f"arb_{state.position_type}", entry_price=state.entry_nobitex_price, exit_price=n_price, pnl_percent=profit, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="ARB"))
                                    state.in_position = False
                                    state.position_type = "none"
                                    db.session.commit()
                                    send_bale_notification(f"ربات آربیتراژ: پوزیشن {state.symbol} با سود {round(profit, 2)}% بسته شد.")
                                else:
                                    add_arb_log("❌ Failed to close position. Please check API Token or Balance.")
                                
                except Exception as e:
                    print(f"Arb Bot Error: {e}")
        time.sleep(60)

# ================= اسکنر خودکار پامپ =================
last_alerts = {} 
def pump_dump_auto_loop():
    # ... (کدهای بدون تغییر) ...
    time.sleep(30) 
    while True:
        try:
            results = perform_pump_dump_scan()
            current_time = time.time()
            for item in results:
                if item['score'] >= 95:
                    sym = item['symbol']
                    if sym not in last_alerts or (current_time - last_alerts[sym] > 14400):
                        msg = "رادار پامپ/دامپ: " + str(item['status']) + " برای " + sym + " | قیمت: " + str(round(item['price'], 4)) + " | احتمال: " + str(item['score']) + "%"
                        send_bale_notification(msg)
                        last_alerts[sym] = current_time 
        except Exception as e: print(f"Pump Dump Loop Error: {e}")
        time.sleep(300) 

# ================= هشدار آربیتراژ =================
last_arb_alerts = {}
def arbitrage_alert_loop():
    # ... (کدهای بدون تغییر) ...
    time.sleep(15)
    while True:
        try:
            results = get_arbitrage_data()
            current_time = time.time()
            
            for item in results:
                if abs(item['spread']) >= 2.0:
                    sym = item['symbol']
                    if sym not in last_arb_alerts or (current_time - last_arb_alerts[sym] > 7200):
                        direction = "گران‌تر" if item['spread'] > 0 else "ارزان‌تر"
                        msg = (
                            f"🚨 هشدار فرصت آربیتراژ!\n"
                            f"ارز: {sym}\n"
                            f"اختلاف قیمت: {item['spread']}%\n"
                            f"نوبیتکس {direction} از بایننس است.\n"
                            f"💰 نوبیتکس: ${item['nobitex_price']}\n"
                            f"🟡 بایننس: ${item['binance_price']}"
                        )
                        send_bale_notification(msg)
                        last_arb_alerts[sym] = current_time
                        
        except Exception as e:
            print(f"Arb Alert Loop Error: {e}")
        
        time.sleep(600) 

# ================= ترد ۶: گزارش شبانه =================
last_report_date = ""
def daily_report_loop():
    # ... (کدهای بدون تغییر) ...
    global last_report_date
    time.sleep(30)
    while True:
        try:
            now = datetime.now()
            today_str = now.strftime("%Y-%m-%d")
            if now.strftime("%H:%M") == "23:59" and last_report_date != today_str:
                with app.app_context():
                    state = get_state()
                    grid_state = GridState.query.first()
                    arb_state = ArbBotState.query.first()
                    
                    total_trades = TradeHistory.query.count()
                    winning_trades = TradeHistory.query.filter(TradeHistory.pnl_percent > 0).count()
                    win_rate = round((winning_trades / total_trades) * 100, 1) if total_trades > 0 else 0
                    
                    msg = (
                        f"📊 گزارش روزانه سیستم ({today_str})\n\n"
                        f"🤖 ربات EMA: {'فعال' if state.is_active else 'خاموش'} | پوزیشن: {'باز' if state.in_position else 'بسته'}\n"
                        f"📉 ربات گرید: {'فعال' if grid_state.is_active else 'خاموش'}\n"
                        f"⚖️ ربات آربیتراژ: {'فعال' if arb_state.is_active else 'خاموش'}\n\n"
                        f"📈 کل معاملات ثبت شده: {total_trades}\n"
                        f"🎯 نرخ برد (Win Rate): {win_rate}%\n"
                        f"💵 سود/ضرر امروز (EMA): {round(state.daily_pnl_percent, 2)}%\n\n"
                        f"🌙 سیستم آماده برای فردا."
                    )
                    send_bale_notification(msg)
                    last_report_date = today_str
        except Exception as e:
            print(f"Daily Report Error: {e}")
        time.sleep(60)

# ================= اجرای تردها =================
threads_started = False
@app.before_request
def start_background_threads():
    global threads_started
    if not threads_started:
        threading.Thread(target=bot_logic_loop, daemon=True).start()
        threading.Thread(target=pump_dump_auto_loop, daemon=True).start()
        threading.Thread(target=arbitrage_alert_loop, daemon=True).start()
        threading.Thread(target=grid_logic_loop, daemon=True).start()
        threading.Thread(target=arb_bot_logic_loop, daemon=True).start()
        threading.Thread(target=daily_report_loop, daemon=True).start()
        threads_started = True

# ================= API Routes =================
# (تمامی API Routes دقیقا مثل نسخه قبلی هستند و نیازی به تغییر ندارند)
@app.route('/status', methods=['GET'])
def get_status():
    state = get_state()
    return jsonify({
        "is_active": state.is_active, "in_position": state.in_position, 
        "position_type": state.position_type, "entry_price": state.entry_price,
        "stop_loss": state.stop_loss, "take_profit": state.take_profit,
        "position_size": state.position_size, "active_symbol": state.active_symbol,
        "active_strategy": state.active_strategy,
        "daily_pnl": round(state.daily_pnl_percent, 2),
        "consecutive_losses": state.consecutive_losses,
        "logs": state.logs.split('\n') if state.logs else []
    })

@app.route('/journal', methods=['GET'])
def get_journal():
    page = int(request.args.get('page', 1))
    bot_filter = request.args.get('bot', 'ALL')
    per_page = 20
    
    query_all = TradeHistory.query
    if bot_filter != 'ALL':
        query_all = query_all.filter(TradeHistory.bot_name == bot_filter)
    
    gross_profit = query_all.filter(TradeHistory.pnl_percent > 0).with_entities(func.sum(TradeHistory.pnl_percent)).scalar() or 0
    gross_loss = abs(query_all.filter(TradeHistory.pnl_percent < 0).with_entities(func.sum(TradeHistory.pnl_percent)).scalar() or 0)
    total_trades = query_all.count()
    winning_trades = query_all.filter(TradeHistory.pnl_percent > 0).count()
    
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else 0
    win_rate = round((winning_trades / total_trades) * 100, 2) if total_trades > 0 else 0
    
    trades_page = query_all.order_by(TradeHistory.id.desc()).paginate(page=page, per_page=per_page, error_out=False)
        
    return jsonify({
        "trades": [
            {
                "symbol": t.symbol, 
                "type": t.trade_type, 
                "entry": str(t.entry_price), 
                "exit": str(t.exit_price),   
                "pnl": round(t.pnl_percent, 2), 
                "date": t.date,
                "bot_name": t.bot_name
            } for t in trades_page.items
        ],
        "stats": {
            "profit_factor": profit_factor,
            "win_rate": win_rate,
            "total_trades": total_trades
        },
        "has_next": trades_page.has_next
    })

@app.route('/dashboard_stats', methods=['GET'])
def dashboard_stats():
    state = get_state()
    grid_state = GridState.query.first()
    arb_state = ArbBotState.query.first()
    
    total_trades = TradeHistory.query.count()
    winning_trades = TradeHistory.query.filter(TradeHistory.pnl_percent > 0).count()
    win_rate = round((winning_trades / total_trades) * 100, 1) if total_trades > 0 else 0
    
    gross_profit = db.session.query(func.sum(TradeHistory.pnl_percent)).filter(TradeHistory.pnl_percent > 0).scalar() or 0
    gross_loss = abs(db.session.query(func.sum(TradeHistory.pnl_percent)).filter(TradeHistory.pnl_percent < 0).scalar() or 0)
    net_pnl = gross_profit - gross_loss

    return jsonify({
        "ema_active": state.is_active,
        "grid_active": grid_state.is_active,
        "arb_active": arb_state.is_active,
        "total_trades": total_trades,
        "win_rate": win_rate,
        "net_pnl": round(net_pnl, 2)
    })

@app.route('/global_stop', methods=['POST'])
def global_stop():
    state = get_state()
    grid = GridState.query.first()
    arb = ArbBotState.query.first()
    
    state.is_active = False
    grid.is_active = False
    arb.is_active = False
    
    db.session.commit()
    add_log("🚨 GLOBAL EMERGENCY STOP TRIGGERED! All bots stopped.")
    send_bale_notification("🚨 توقف اضطراری کل سیستم فعال شد! تمام ربات‌ها خاموش شدند.")
    return jsonify({"status": "success", "message": "همه ربات‌ها با موفقیت خاموش شدند."})

@app.route('/toggle', methods=['POST'])
def toggle_bot():
    state = get_state()
    
    if state.daily_pnl_percent <= DAILY_DRAWDOWN_LIMIT and not state.is_active:
        return jsonify({"status": "error", "message": "ترمز اضطراری (ضرر روزانه) فعال است! تا فردا صبر کنید."}), 400
        
    if state.consecutive_losses >= MAX_CONSECUTIVE_LOSSES and not state.is_active:
        return jsonify({"status": "error", "message": f"ترمز اضطراری ({MAX_CONSECUTIVE_LOSSES} ضرر متوالی) فعال است! لطفاً دکمه ریست را بزنید یا فردا تلاش کنید."}), 400
        
    state.is_active = not state.is_active
    db.session.commit()
    add_log("User turned the bot " + ("ON" if state.is_active else "OFF"))
    return jsonify({"status": "success", "is_active": state.is_active})

@app.route('/reset_breaker', methods=['POST'])
def reset_breaker():
    state = get_state()
    state.consecutive_losses = 0
    state.daily_pnl_percent = 0.0
    db.session.commit()
    add_log("Circuit Breaker Reset manually by user.")
    return jsonify({"status": "success", "message": "ترمز اضطراری با موفقیت ریست شد."})

@app.route('/set_symbol', methods=['POST'])
def set_symbol():
    state = get_state()
    if state.in_position: return jsonify({"status": "error", "message": "پوزیشن باز دارید!"}), 400
    data = request.json
    if data.get('symbol'):
        state.active_symbol = data['symbol']
        db.session.commit()
        return jsonify({"status": "success", "symbol": data['symbol']})
    return jsonify({"status": "error", "message": "ارز نامعتبر"}), 400

@app.route('/set_strategy', methods=['POST'])
def set_strategy():
    state = get_state()
    if state.in_position: return jsonify({"status": "error", "message": "پوزیشن باز دارید!"}), 400
    data = request.json
    if data.get('strategy'):
        state.active_strategy = data['strategy']
        db.session.commit()
        return jsonify({"status": "success", "strategy": data['strategy']})
    return jsonify({"status": "error", "message": "استراتژی نامعتبر"}), 400

@app.route('/close_position', methods=['POST'])
def close_position():
    state = get_state()
    if state.in_position:
        order_type = "sell" if state.position_type == "long" else "buy"
        if execute_nobitex_order(order_type, state.position_size, 0):
            state.in_position = False
            db.session.commit()
            add_log("Panic Close Executed.")
            return jsonify({"status": "success", "message": "Position closed."})
        else:
            return jsonify({"status": "error", "message": "خطا در ارسال سفارش به صرافی."}), 500
    return jsonify({"status": "error", "message": "No open position."})

@app.route('/scan_pump_dump', methods=['GET'])
def api_scan_pump_dump():
    return jsonify(perform_pump_dump_scan())

@app.route('/scan_binance', methods=['GET'])
def scan_binance():
    # ... (کدهای بدون تغییر) ...
    try:
        url = "https://data-api.binance.vision/api/v3/ticker/24hr"
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'}
        res = requests.get(url, headers=headers, timeout=15)
        
        if res.status_code != 200:
            return jsonify({"error": f"خطای بایننس (کد {res.status_code})."}), 500

        data = res.json()
        if not isinstance(data, list):
            return jsonify({"error": "فرمت داده نامعتبر است."}), 500
        
        nobitex_symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "BNBUSDT", "TRXUSDT", "LTCUSDT", "DOTUSDT", "SHIBUSDT", "AVAXUSDT", "LINKUSDT", "UNIUSDT", "ATOMUSDT", "ETCUSDT", "XLMUSDT", "FILUSDT", "APTUSDT"]
        blacklist = ['USDC', 'FDUSD', 'TUSD', 'USDP', 'DAI', 'BUSD', 'AEUR', 'RLUSD', 'USD1', 'U', 'EUR', 'GBP', 'MATIC']
        
        usdt_pairs = []
        for item in data:
            symbol = item.get('symbol', '')
            if symbol.endswith('USDT') and not symbol.endswith('UPUSDT') and not symbol.endswith('DOWNUSDT'):
                base_coin = symbol.replace('USDT', '')
                if base_coin in blacklist: continue
                try:
                    vol = float(item.get('quoteVolume', 0))
                    price = float(item.get('lastPrice', 0))
                    change = float(item.get('priceChangePercent', 0))
                    if vol > 5000000: 
                        usdt_pairs.append({"symbol": base_coin, "full_symbol": symbol, "price": price, "change_24h": change, "volume": vol})
                except ValueError: continue
        
        if not usdt_pairs:
            return jsonify({"error": "هیچ ارز معتبری یافت نشد."}), 500

        usdt_pairs.sort(key=lambda x: x['change_24h'], reverse=True)
        gainers = usdt_pairs[:5]
        losers = usdt_pairs[-5:]
        losers.reverse()

        return jsonify({"gainers": gainers, "losers": losers})
    except Exception as e:
        print(f"Binance Scan Error: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/scan_arbitrage', methods=['GET'])
def scan_arbitrage():
    results = get_arbitrage_data()
    if not results:
        return jsonify({"error": "خطا در دریافت داده یا داده‌ای یافت نشد"}), 500
    return jsonify(results[:10])

@app.route('/grid/status', methods=['GET'])
def grid_status():
    state = GridState.query.first()
    return jsonify({
        "is_active": state.is_active, "symbol": state.symbol, "upper_price": state.upper_price,
        "lower_price": state.lower_price, "grid_count": state.grid_count, "logs": state.logs.split('\n') if state.logs else []
    })

@app.route('/grid/toggle', methods=['POST'])
def grid_toggle():
    state = GridState.query.first()
    state.is_active = not state.is_active
    db.session.commit()
    add_grid_log("User turned the Grid Bot " + ("ON" if state.is_active else "OFF"))
    return jsonify({"status": "success", "is_active": state.is_active})

@app.route('/grid/set_params', methods=['POST'])
def grid_set_params():
    state = GridState.query.first()
    data = request.json
    if data.get('upper') and data.get('lower') and data.get('symbol'):
        state.upper_price = float(data['upper'])
        state.lower_price = float(data['lower'])
        state.symbol = data['symbol']
        db.session.commit()
        add_grid_log(f"Params updated: {state.symbol} | Upper: {state.upper_price} | Lower: {state.lower_price}")
        return jsonify({"status": "success"})
    return jsonify({"status": "error", "message": "اطلاعات ناقص است"}), 400

@app.route('/arb_bot/status', methods=['GET'])
def arb_bot_status():
    state = ArbBotState.query.first()
    return jsonify({
        "is_active": state.is_active, "symbol": state.symbol, "in_position": state.in_position,
        "position_type": state.position_type, "entry_spread": state.entry_spread, "logs": state.logs.split('\n') if state.logs else []
    })

@app.route('/arb_bot/toggle', methods=['POST'])
def arb_bot_toggle():
    state = ArbBotState.query.first()
    state.is_active = not state.is_active
    db.session.commit()
    add_arb_log("User turned the Arb Bot " + ("ON" if state.is_active else "OFF"))
    return jsonify({"status": "success", "is_active": state.is_active})

@app.route('/arb_bot/force_reset', methods=['POST'])
def arb_bot_force_reset():
    state = ArbBotState.query.first()
    state.in_position = False
    state.position_type = "none"
    state.symbol = "AUTO"
    db.session.commit()
    add_arb_log("⚠️ User manually forced reset the Arb Bot state (Phantom Position cleared).")
    return jsonify({"status": "success", "message": "وضعیت ربات آربیتراژ با موفقیت ریست شد."})

@app.route('/analyze', methods=['POST', 'OPTIONS'])
def analyze_chart():
    # ... (کدهای بدون تغییر) ...
    if request.method == 'OPTIONS': return jsonify({"status": "ok"}), 200
    if 'image' not in request.files: return jsonify({"error": "عکسی ارسال نشده"}), 400
    try:
        file = request.files['image']
        img = PIL.Image.open(io.BytesIO(file.read()))
        img.thumbnail((800, 800))
        buffered = io.BytesIO()
        img.convert('RGB').save(buffered, format="JPEG")
        base64_image = base64.b64encode(buffered.getvalue()).decode('utf-8')
        
        prompt = "You are a technical analyst. Analyze the chart image and provide a comprehensive analysis in Persian (with new lines for each section): 1. Overall Trend 2. Support & Resistance 3. Indicators 4. Patterns 5. Trading Plan. Keep it concise."
        ai_text = ""
        if GEMINI_API_KEY:
            try:
                response = gemini_client.models.generate_content(model='gemini-2.5-flash', contents=[prompt, img])
                ai_text = response.text
            except Exception as e: pass
            
        if not ai_text and GROQ_API_KEY:
            try:
                response = groq_client.chat.completions.create(
                    model="meta-llama/llama-4-scout-17b-16e-instruct", 
                    messages=[{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64_image}}]}],
                    temperature=0.5, max_tokens=1000
                )
                ai_text = response.choices[0].message.content
            except Exception as e: pass
            
        if ai_text: return jsonify({"analysis": ai_text})
        return jsonify({"error": "AI Failed"}), 500
    except Exception as e: return jsonify({"error": str(e)}), 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
