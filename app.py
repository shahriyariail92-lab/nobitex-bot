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
    # 🆕 ستون جدید برای خروج پله‌ای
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
                state.partial_tp_hit = False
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
movers_cache = {}
last_movers_time = 0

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
    if bot_type == "EMA": return total_bal * EMA_ALLOCATION_PERCENT
    elif bot_type == "GRID": return total_bal * GRID_ALLOCATION_PERCENT
    elif bot_type == "ARB": return total_bal * ARB_ALLOCATION_PERCENT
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

def get_nobitex_movers():
    try:
        url = "https://apiv2.nobitex.ir/market/stats"
        res = requests.get(url, timeout=10)
        data = res.json().get('stats', {})
        
        usdt_pairs = []
        for sym, info in data.items():
            if sym.endswith('-usdt'):
                try:
                    latest = float(info.get('latest', 0))
                    day_change = float(info.get('dayChange', 0))
                    volume_usdt = float(info.get('volumeDst', 0)) 
                    
                    if latest > 0 and volume_usdt > 5000: 
                        usdt_pairs.append({
                            "symbol": sym.replace("-usdt", "").upper(),
                            "price": latest,
                            "change": day_change,
                            "volume": volume_usdt
                        })
                except Exception:
                    continue
                    
        usdt_pairs.sort(key=lambda x: x['change'], reverse=True)
        
        gainers = usdt_pairs[:5] 
        losers = usdt_pairs[-5:] 
        losers.reverse() 
        
        return {"gainers": gainers, "losers": losers}
    except Exception as e:
        print(f"Movers Scan Error: {e}")
        return {"gainers": [], "losers": []}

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
    except Exception as e: pass
    return "neutral"

def execute_nobitex_order(order_type, amount, price=0, is_margin=False):
    state = get_state()
    base_currency = state.active_symbol.replace("USDT", "").lower()

    if TEST_MODE:
        slippage = price * 0.002 if order_type == "buy" else price * -0.002 
        simulated_price = price + slippage
        add_log(f"🧪 [TEST] {order_type.upper()} {amount} {base_currency.upper()} at ${round(simulated_price, 4)}")
        return True
    
    if not NOBITEX_API_TOKEN:
        add_log("❌ توکن API تنظیم نشده است.")
        return False

    headers = {
        "Authorization": f"Token {NOBITEX_API_TOKEN.strip()}",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Content-Type": "application/x-www-form-urlencoded"
    }
    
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
        
    urls = ["https://apiv2.nobitex.ir/margin/orders/add", "https://apiv2.nobitex.ir/margin/orders/add/"] if is_margin else ["https://apiv2.nobitex.ir/orders/add", "https://apiv2.nobitex.ir/v2/orders/add", "https://apiv2.nobitex.ir/orders/add/"]

    for url in urls:
        try:
            res = requests.post(url, headers=headers, data=data, timeout=15)
            
            if res.status_code == 404: continue 
                
            res_data = res.json()
            if res_data.get('status') == 'ok':
                order_id = res_data.get('order', {}).get('id')
                add_log(f"✅ سفارش {'MARIGIN' if is_margin else 'SPOT'} {data.get('execution')} {order_type} ثبت شد. (ID: {order_id})")
                return True
            else:
                add_log(f"❌ خطای نوبیتکس: {res.text}")
                return False
        except Exception as e:
            print(f"URL {url} failed: {e}")
            continue
            
    add_log(f"❌ خطای نوبیتکس: پاسخ 404 (Not Found). IP سرور شما احتمالا مسدود است.")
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
            close_1d = ohlc_1d['close'][-1]; ema50_1d = calculate_ema(ohlc_1d['close'], 50)
            close_4h = ohlc_4h['close'][-1]; ema21_4h = calculate_ema(ohlc_4h['close'], 21); ema50_4h = calculate_ema(ohlc_4h['close'], 50)
            close_15m = ohlc_15m['close'][-1]; ema9_15m = calculate_ema(ohlc_15m['close'], 9)
            
            daily_bullish = ema50_1d and (close_1d > ema50_1d)
            h4_bullish = ema21_4h and ema50_4h and (close_4h > ema50_4h and ema21_4h > ema50_4h)
            m15_bullish = ema9_15m and (close_15m > ema9_15m)
            daily_bearish = ema50_1d and (close_1d < ema50_1d)
            h4_bearish = ema21_4h and ema50_4h and (close_4h < ema50_4h and ema21_4h < ema50_4h)
            m15_bearish = ema9_15m and (close_15m < ema9_15m)

            if daily_bullish and h4_bullish and m15_bullish: trend = "strong_bullish"
            elif daily_bearish and h4_bearish and m15_bearish: trend = "strong_bearish"
            elif daily_bullish and h4_bullish: trend = "bullish"
            elif daily_bearish and h4_bearish: trend = "bearish"
            mtf_cache[symbol] = {'trend': trend, 'time': current_time}
    except Exception as e: pass
    return trend

def perform_pump_dump_scan():
    global radar_memory
    symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT"]
    results = []
    for sym in symbols:
        try:
            ohlc = get_ohlc_data(symbol=sym, resolution=15, limit=30)
            if not ohlc or len(ohlc['close']) < 25: continue
            closes = ohlc['close'][:-1]; volumes = ohlc['volume'][:-1]; opens = ohlc['open'][:-1]
            current_price = closes[-1]; current_open = opens[-1]; current_vol = volumes[-1]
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
            
            status = "عادی"; color = "#64748B"; score = 0
            if bb_width < 3.0:
                status = "در حال جمع شدن انرژی (فشردگی)"; color = "#F59E0B"
                score = int(85 - (bb_width * 10)) 
                if score < 50: score = 50
            if vol_ratio > 2.0: 
                if rsi > 65 and current_price < current_open:
                    status = "هشدار دامپ (فروش نهنگ)"; color = "#EF4444"; score = min(100, int(70 + (vol_ratio * 5) + (rsi - 65)))
                elif rsi < 35 and current_price > current_open and not is_1h_downtrend:
                    status = "احتمال پامپ (خرید نهنگ)"; color = "#10B981"; score = min(100, int(70 + (vol_ratio * 5) + (35 - rsi)))
                elif rsi < 35 and (current_price < current_open or is_1h_downtrend):
                    status = "ادامه روند نزولی (مراقب باشید)"; color = "#F97316"; score = 50

            results.append({
                "symbol": sym.replace("USDT", ""), "price": current_price, "vol_ratio": round(vol_ratio, 2),
                "bb_width": round(bb_width, 2), "rsi": round(rsi, 2), "status": status, "score": score, "color": color
            })
            radar_memory[sym] = {"status": status, "score": score, "time": time.time()}
        except Exception as e: pass
    return results

def get_arbitrage_data():
    try:
        render_url = "https://nobitex-bot-5fs4.onrender.com/scan_arbitrage"
        res = requests.get(render_url, timeout=90) 
        if res.status_code == 200: return res.json()
        return []
    except Exception as e: return []

# ================= ربات EMA (با شکارچی بازار حرفه‌ای و خروج هوشمند) =================
def bot_logic_loop():
    global movers_cache, last_movers_time
    last_squeeze_log_time = 0; last_adx_log_time = 0     
    while True:
        with app.app_context():
            state = get_state()
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            if state.last_reset_date != today_str:
                state.daily_pnl_percent = 0.0; state.consecutive_losses = 0; state.daily_trades_count = 0; state.last_reset_date = today_str
                db.session.commit(); add_log("Daily PnL, Loss Counter, and Trade Count Reset to 0%.")
            
            if state.daily_pnl_percent <= DAILY_DRAWDOWN_LIMIT:
                if state.is_active:
                    state.is_active = False; db.session.commit(); add_log("CIRCUIT BREAKER TRIGGERED! Daily loss limit reached."); send_bale_notification("ربات معامله‌گر: ترمز اضطراری (ضرر روزانه) فعال شد! ربات خاموش شد.")
            
            if state.consecutive_losses >= MAX_CONSECUTIVE_LOSSES:
                if state.is_active:
                    state.is_active = False; db.session.commit(); add_log(f"CIRCUIT BREAKER TRIGGERED! {MAX_CONSECUTIVE_LOSSES} consecutive losses reached."); send_bale_notification(f"ربات معامله‌گر: ترمز اضطراری ({MAX_CONSECUTIVE_LOSSES} ضرر متوالی)! ربات خاموش شد.")
            
            if state.daily_trades_count >= MAX_DAILY_TRADES:
                if state.is_active: add_log(f"🛑 MAX DAILY TRADES REACHED."); time.sleep(60); continue
            
            if state and state.is_active:
                try:
                    # 🆕 استراتژی شکارچی بازار (Movers Hunter)
                    if state.active_strategy == "movers_hunter":
                        if time.time() - last_movers_time > 300:
                            movers_cache = get_nobitex_movers()
                            last_movers_time = time.time()
                        
                        best_target = None
                        signal = None
                        selected_ohlc = None
                        
                        def analyze_target(sym):
                            try:
                                ohlc = get_ohlc_data(symbol=sym, resolution=15, limit=30)
                                if not ohlc or len(ohlc['close']) < 25: return None
                                
                                closes = ohlc['close'][:-1]
                                volumes = ohlc['volume'][:-1]
                                current_vol = volumes[-1]
                                avg_vol = sum(volumes[-20:]) / 20
                                
                                if avg_vol == 0 or (current_vol / avg_vol) < 1.5: return None
                                
                                gains, losses = [], []
                                for i in range(1, len(closes)):
                                    change = closes[i] - closes[i-1]
                                    gains.append(change if change > 0 else 0)
                                    losses.append(abs(change) if change < 0 else 0)
                                avg_gain = sum(gains[-14:]) / 14 if len(gains) >= 14 else 0
                                avg_loss = sum(losses[-14:]) / 14 if len(losses) >= 14 else 0
                                rsi = 100 - (100 / (1 + (avg_gain / avg_loss))) if avg_loss > 0 else 100
                                
                                sma20 = sum(closes[-20:]) / 20
                                variance = sum((x - sma20) ** 2 for x in closes[-20:]) / 20
                                std_dev = variance ** 0.5
                                lower_bb = sma20 - (2 * std_dev)
                                
                                return {"rsi": rsi, "price": ohlc['close'][-1], "lower_bb": lower_bb, "ohlc": ohlc}
                            except Exception:
                                return None

                        # ۱. بررسی ارزهای در حال رشد
                        for gainer in movers_cache.get("gainers", []):
                            sym = f"{gainer['symbol']}USDT"
                            analysis = analyze_target(sym)
                            if analysis and 40 < analysis["rsi"] < 60:
                                best_target = sym
                                signal = "long"
                                selected_ohlc = analysis["ohlc"]
                                add_log(f"🚀 Momentum Rider: {sym} in pullback (RSI: {round(analysis['rsi'],2)}).")
                                break
                        
                        # ۲. بررسی ارزهای ریزش‌کرده
                        if not best_target and movers_cache.get("losers"):
                            for loser in movers_cache["losers"]:
                                sym = f"{loser['symbol']}USDT"
                                analysis = analyze_target(sym)
                                if analysis and analysis["rsi"] < 30 and analysis["price"] <= analysis["lower_bb"]:
                                    best_target = sym
                                    signal = "long"
                                    selected_ohlc = analysis["ohlc"]
                                    add_log(f"🎯 Dip Hunter Pro: {sym} oversold at lower BB (RSI: {round(analysis['rsi'],2)}).")
                                    break
                        
                        # ۳. اجرای معامله
                        if best_target and signal == "long" and selected_ohlc:
                            new_symbol = best_target
                            state.active_symbol = new_symbol 
                            current_price = selected_ohlc['close'][-1]
                            add_log(f"🔍 Checking execution for {new_symbol} at ${current_price}...")
                            
                            # فیلتر اسپرد
                            spread_ok = False
                            try:
                                ob_url = f"https://apiv2.nobitex.ir/v2/orderbook/{new_symbol.upper()}"
                                ob_res = requests.get(ob_url, timeout=5)
                                if ob_res.status_code == 200:
                                    ob_data = ob_res.json()
                                    if ob_data.get('status') == 'ok' and ob_data.get('bids') and ob_data.get('asks'):
                                        best_bid = float(ob_data['bids'][0][0])
                                        best_ask = float(ob_data['asks'][0][0])
                                        spread_pct = ((best_ask - best_bid) / best_bid) * 100
                                        if spread_pct <= 1.0: 
                                            spread_ok = True
                                        else:
                                            add_log(f"🛑 Spread Reject: {new_symbol} spread is {round(spread_pct, 2)}% (Max 1%).")
                                    else:
                                        add_log(f"🛑 Spread Reject: Orderbook invalid for {new_symbol}")
                                else:
                                    add_log(f"🛑 Spread Reject: Orderbook failed (HTTP {ob_res.status_code})")
                            except Exception as e:
                                add_log(f"🛑 Spread Reject: Connection error: {e}")

                            if spread_ok:
                                balance = get_allocated_balance("EMA") 
                                atr = calculate_atr(selected_ohlc['high'], selected_ohlc['low'], selected_ohlc['close'], 14)
                                if atr:
                                    sl_price = current_price - (atr * 3.0) 
                                    size = math.floor(((balance * RISK_PER_TRADE_PERCENT) / abs(current_price - sl_price)) * 1e6) / 1e6 if abs(current_price - sl_price) > 0 else 0
                                    
                                    order_value_usdt = size * current_price
                                    add_log(f"💰 Bal: ${round(balance, 2)} | Size: {size} {new_symbol.replace('USDT','')} (${round(order_value_usdt, 2)})")
                                    
                                    # تنظیم حداقل حجم سفارش
                                    min_order_value = 10.5
                                    if order_value_usdt < min_order_value:
                                        required_size = round(min_order_value / current_price, 4)
                                        add_log(f"⚠️ Size too small (${round(order_value_usdt, 2)}). Boosting to minimum order size (${min_order_value} = {required_size} {new_symbol.replace('USDT','')}).")
                                        size = required_size
                                    
                                    if size > 0:
                                        if execute_nobitex_order("buy", size, current_price):
                                            state.in_position = True; state.position_type = "long"; state.entry_price = current_price; state.stop_loss = sl_price
                                            state.take_profit = current_price + (atr * 4); state.position_size = size; state.daily_trades_count += 1; state.partial_tp_hit = False # ریست
                                            db.session.commit()
                                            msg = f"ربات: LONG {new_symbol} باز شد! (Momentum Hunter)"; add_log(msg); send_bale_notification(msg)
                                    else:
                                        add_log(f"❌ Reject: Calculated size is 0.")
                                else:
                                    add_log(f"❌ Reject: ATR calculation failed.")
                            time.sleep(5)
                            continue
                    
                    # بقیه استراتژی‌ها (EMA, MACD, Dip Hunter معمولی)
                    current_symbol = state.active_symbol
                    if not state.in_position:
                        any_open_position = BotState.query.filter_by(in_position=True).first()
                        if any_open_position: add_log("🛑 CORRELATION FILTER: Another bot has an open position."); time.sleep(10); continue

                    ohlc = get_ohlc_data(symbol=current_symbol)
                    if ohlc and len(ohlc['close']) > 0:
                        close_prices = ohlc['close']; current_price = close_prices[-1]
                        radar_signal = radar_memory.get(current_symbol, {"status": "عادی", "score": 0, "time": 0})
                        is_radar_fresh = (time.time() - radar_signal["time"]) < 600
                        radar_force_short = is_radar_fresh and radar_signal["score"] >= 90 and "دامپ" in radar_signal["status"]
                        radar_force_long = is_radar_fresh and radar_signal["score"] >= 90 and "پامپ" in radar_signal["status"]

                        if not state.in_position:
                            signal = None; strategy = state.active_strategy
                            atr = calculate_atr(ohlc['high'], ohlc['low'], close_prices, 14)
                            adx = calculate_adx(ohlc['high'], ohlc['low'], close_prices, 14)
                            
                            if is_radar_fresh and "فشردگی" in radar_signal["status"] and not radar_force_long and not radar_force_short:
                                if time.time() - last_squeeze_log_time > 300: add_log("Market is ranging (Squeeze). Skipping trade."); last_squeeze_log_time = time.time()
                                time.sleep(5); continue
                            if adx and adx < 25 and not radar_force_long and not radar_force_short:
                                if time.time() - last_adx_log_time > 300: add_log(f"ADX is weak ({adx:.2f}). Skipping trade."); last_adx_log_time = time.time()
                                time.sleep(5); continue
                            
                            if strategy == "ema":
                                ema9 = calculate_ema(close_prices, 9); ema21 = calculate_ema(close_prices, 21); supertrend = calculate_supertrend(ohlc['high'], ohlc['low'], close_prices)
                                if ema9 and ema21 and supertrend:
                                    if ema9 > ema21 and supertrend == 1: signal = "long"
                                    elif ema9 < ema21 and supertrend == -1: signal = "short"
                            elif strategy == "macd":
                                macd_line, signal_line = calculate_macd(close_prices)
                                if macd_line and signal_line:
                                    if macd_line > signal_line: signal = "long"
                                    elif macd_line < signal_line: signal = "short"
                            elif strategy == "dip_hunter":
                                gains, losses = [], []
                                for i in range(1, len(close_prices)):
                                    change = close_prices[i] - close_prices[i-1]
                                    gains.append(change if change > 0 else 0); losses.append(abs(change) if change < 0 else 0)
                                avg_gain = sum(gains[-14:]) / 14 if len(gains) >= 14 else 0
                                avg_loss = sum(losses[-14:]) / 14 if len(losses) >= 14 else 0
                                rsi = 100 - (100 / (1 + (avg_gain / avg_loss))) if avg_loss > 0 else 100
                                if rsi < 30: signal = "long"; add_log(f"🩸 DIP DETECTED! RSI is {round(rsi,2)}. Preparing to buy.")

                            if radar_force_short: signal = "short"
                            elif radar_force_long: signal = "long"

                            if signal and atr:
                                if strategy != "dip_hunter":
                                    mtf_trend = get_mtf_trend(current_symbol)
                                    if signal == "long" and ("bearish" in mtf_trend): add_log(f"🛑 MTF Reject: LONG ignored."); time.sleep(5); continue
                                    if signal == "short" and ("bullish" in mtf_trend): add_log(f"🛑 MTF Reject: SHORT ignored."); time.sleep(5); continue
                                
                                obi = check_orderbook_walls(current_symbol)
                                if signal == "long" and obi == "bearish_wall": add_log("🛑 OBI Reject: Strong SELL wall."); time.sleep(5); continue
                                if signal == "short" and obi == "bullish_wall": add_log("🛑 OBI Reject: Strong BUY wall."); time.sleep(5); continue

                                balance = get_allocated_balance("EMA") 
                                if signal == "long":
                                    sl_multiplier = 3.0 if strategy == "dip_hunter" else 2.0
                                    sl_price = current_price - (atr * sl_multiplier) 
                                    size = math.floor(((balance * RISK_PER_TRADE_PERCENT) / abs(current_price - sl_price)) * 1e6) / 1e6 if abs(current_price - sl_price) > 0 else 0
                                    if size > 0 and execute_nobitex_order("buy", size, current_price):
                                        state.in_position = True; state.position_type = "long"; state.entry_price = current_price; state.stop_loss = sl_price
                                        state.take_profit = current_price + (atr * 4); state.position_size = size; state.daily_trades_count += 1; state.partial_tp_hit = False # ریست
                                        db.session.commit()
                                        msg = f"ربات: LONG {current_symbol} باز شد! (استراتژی: {strategy.upper()})"; add_log(msg); send_bale_notification(msg)
                                elif signal == "short":
                                    sl_price = current_price + (atr * 2.0) 
                                    size = math.floor(((balance * RISK_PER_TRADE_PERCENT) / abs(current_price - sl_price)) * 1e6) / 1e6 if abs(current_price - sl_price) > 0 else 0
                                    if size > 0 and execute_nobitex_order("sell", size, current_price):
                                        state.in_position = True; state.position_type = "short"; state.entry_price = current_price; state.stop_loss = sl_price
                                        state.take_profit = current_price - (atr * 3); state.position_size = size; state.daily_trades_count += 1; state.partial_tp_hit = False # ریست
                                        db.session.commit()
                                        msg = f"ربات: SHORT {current_symbol} باز شد! (استراتژی: {strategy.upper()})"; add_log(msg); send_bale_notification(msg)
                            else: add_log("Analyzing " + current_symbol + "... Waiting for signal.")

                        elif state.in_position:
                            atr = calculate_atr(ohlc['high'], ohlc['low'], close_prices, 14)
                            
                            # 🆕 فیلتر خروج اضطراری کلان: اگر بیت‌کوین در ۱۵ دقیقه اخیر بیش از ۲ درصد ریزش کرده باشد
                            try:
                                btc_ohlc = get_ohlc_data(symbol="BTCUSDT", resolution=15, limit=3)
                                if btc_ohlc and len(btc_ohlc['close']) >= 3:
                                    btc_drop_pct = ((btc_ohlc['close'][-1] - btc_ohlc['close'][-2]) / btc_ohlc['close'][-2]) * 100
                                    if btc_drop_pct < -2.0 and state.position_type == "long":
                                        add_log(f"🚨 MACRO EXIT: BTC dropped {round(btc_drop_pct, 2)}% in 15m. Closing LONG to prevent loss.")
                                        if execute_nobitex_order("sell", state.position_size, current_price):
                                            state.in_position = False; state.partial_tp_hit = False; db.session.commit()
                                            send_bale_notification(f"🚨 ربات: خروج اضطراری از {current_symbol} به دلیل ریزش بیت‌کوین.")
                                        continue
                            except Exception as e:
                                pass

                            if state.position_type == "long":
                                # 🆕 خروج پله‌ای (Partial Take Profit) در 50% اول
                                if current_price >= state.take_profit and not state.partial_tp_hit:
                                    half_size = math.floor((state.position_size / 2) * 1e6) / 1e6
                                    add_log(f"💰 PARTIAL TP: Selling 50% ({half_size}) of {current_symbol} at ${current_price}.")
                                    if execute_nobitex_order("sell", half_size, current_price):
                                        state.position_size -= half_size
                                        state.stop_loss = state.entry_price # حد ضرر را روی نقطه ورود قفل کن
                                        state.take_profit = current_price + (atr * 4) # هدف بعدی را بالاتر ببر
                                        state.partial_tp_hit = True 
                                        db.session.commit()
                                        send_bale_notification(f"💰 ربات: ۵۰٪ از {current_symbol} با سود فروخته شد. بقیه با حد ضرر متحرک ادامه می‌دهد.")

                                # 🆕 حد ضرر متحرک بر اساس ATR
                                elif current_price > state.entry_price + (atr * 1.5) and state.stop_loss < state.entry_price:
                                    state.stop_loss = state.entry_price
                                    db.session.commit()
                                    add_log("Trailing Stop: SL moved to Breakeven (Long) based on ATR.")
                                elif atr:
                                    new_sl = current_price - (atr * 2.0) 
                                    if new_sl > state.stop_loss and current_price > state.entry_price:
                                        state.stop_loss = new_sl
                                        db.session.commit()
                                        add_log("Trailing Stop updated (Long) based on ATR.")
                            elif state.position_type == "short":
                                # 🆕 خروج پله‌ای برای شورت
                                if current_price <= state.take_profit and not state.partial_tp_hit:
                                    half_size = math.floor((state.position_size / 2) * 1e6) / 1e6
                                    add_log(f"💰 PARTIAL TP: Buying back 50% ({half_size}) of {current_symbol} at ${current_price}.")
                                    if execute_nobitex_order("buy", half_size, current_price):
                                        state.position_size -= half_size
                                        state.stop_loss = state.entry_price
                                        state.take_profit = current_price - (atr * 4)
                                        state.partial_tp_hit = True
                                        db.session.commit()
                                        send_bale_notification(f"💰 ربات: ۵۰٪ از شورت {current_symbol} با سود بسته شد.")
                                
                                elif current_price < state.entry_price - (atr * 1.5) and state.stop_loss > state.entry_price:
                                    state.stop_loss = state.entry_price
                                    db.session.commit()
                                    add_log("Trailing Stop: SL moved to Breakeven (Short) based on ATR.")
                                elif atr:
                                    new_sl = current_price + (atr * 2.0) 
                                    if new_sl < state.stop_loss and current_price < state.entry_price:
                                        state.stop_loss = new_sl
                                        db.session.commit()
                                        add_log("Trailing Stop updated (Short) based on ATR.")

                            # بررسی فعال شدن حد ضرر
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
                                    state.partial_tp_hit = False 
                                    db.session.commit()
                except Exception as e: add_log(f"Loop Error: {e}")
        time.sleep(5)

# ================= ربات گرید =================
def grid_logic_loop():
    time.sleep(10); last_logged_level = None; grid_last_action = None 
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
                        
                        price_range = state.upper_price - state.lower_price; step = price_range / state.grid_count
                        current_level_index = int((current_price - state.lower_price) / step)
                        current_level_index = max(0, min(current_level_index, state.grid_count))
                        
                        if current_price <= state.lower_price:
                            if grid_last_action != "BUY":
                                add_grid_log(f"🟢 [GRID] Price hit LOWER bound (${current_price}). Firing BUY order.")
                                success = execute_nobitex_order("buy", order_size, current_price)
                                if success:
                                    db.session.add(TradeHistory(symbol=state.symbol, trade_type="grid_buy", entry_price=current_price, exit_price=current_price, pnl_percent=0, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="GRID"))
                                    db.session.commit(); grid_last_action = "BUY"
                                else:
                                    add_grid_log("❌ Failed to place GRID BUY order.")
                                    
                        elif current_price >= state.upper_price:
                            if grid_last_action != "SELL":
                                add_grid_log(f"🔴 [GRID] Price hit UPPER bound (${current_price}). Firing SELL order.")
                                success = execute_nobitex_order("sell", order_size, current_price)
                                if success:
                                    db.session.add(TradeHistory(symbol=state.symbol, trade_type="grid_sell", entry_price=current_price, exit_price=current_price, pnl_percent=0, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="GRID"))
                                    db.session.commit(); grid_last_action = "SELL"
                                else:
                                    add_grid_log("❌ Failed to place GRID SELL order.")
                        else:
                            if current_price > state.lower_price * 1.01 and current_price < state.upper_price * 0.99: grid_last_action = None 
                            level_name = f"Level_{current_level_index}"
                            if last_logged_level != level_name:
                                add_grid_log(f"⚪ [GRID] Price is at Grid Level {current_level_index} (${round(current_price, 2)}).")
                                last_logged_level = level_name
                except Exception as e: print(f"Grid Loop Error: {e}")
        time.sleep(15)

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
                        best_opportunity = arb_data[0]; current_spread = best_opportunity['spread']; n_price = best_opportunity['nobitex_price']; target_symbol = best_opportunity['symbol']
                        allocated_bal = get_allocated_balance("ARB"); order_size = (allocated_bal / n_price) * 0.5 
                        
                        if current_spread >= 2.5:
                            add_arb_log(f"🟢 [ARB] Auto-Selected {target_symbol} (Spread: +{current_spread}%). Opening SHORT.")
                            success = execute_nobitex_order("sell", order_size, n_price, is_margin=True) 
                            if success: 
                                state.in_position = True; state.position_type = "short"; state.symbol = target_symbol; state.entry_spread = current_spread; state.entry_nobitex_price = n_price; state.stop_loss_price = n_price * (1 + (ARB_STOP_LOSS_PERCENT / 100)); db.session.commit()
                                send_bale_notification(f"ربات آربیتراژ: شکار کرد! SHORT {target_symbol} (Spread: {current_spread}%)")
                            else: add_arb_log("❌ Failed to open SHORT position.")
                            
                        elif current_spread <= -2.5:
                            add_arb_log(f"🔵 [ARB] Auto-Selected {target_symbol} (Spread: {current_spread}%). Opening LONG.")
                            success = execute_nobitex_order("buy", order_size, n_price, is_margin=True)
                            if success: 
                                state.in_position = True; state.position_type = "long"; state.symbol = target_symbol; state.entry_spread = current_spread; state.entry_nobitex_price = n_price; state.stop_loss_price = n_price * (1 - (ARB_STOP_LOSS_PERCENT / 100)); db.session.commit()
                                send_bale_notification(f"ربات آربیتراژ: شکار کرد! LONG {target_symbol} (Spread: {current_spread}%)")
                            else: add_arb_log("❌ Failed to open LONG position.")
                            
                    elif state.in_position:
                        current_coin_data = next((item for item in arb_data if item['symbol'] == state.symbol), None)
                        if current_coin_data:
                            current_spread = current_coin_data['spread']; n_price = current_coin_data['nobitex_price']
                            
                            if (state.position_type == "short" and n_price >= state.stop_loss_price) or (state.position_type == "long" and n_price <= state.stop_loss_price):
                                add_arb_log(f"🛑 [ARB] STOP LOSS HIT on {state.symbol}!")
                                success = execute_nobitex_order("buy" if state.position_type == "short" else "sell", order_size, n_price, is_margin=True)
                                if success:
                                    db.session.add(TradeHistory(symbol=state.symbol, trade_type=f"arb_{state.position_type}", entry_price=state.entry_nobitex_price, exit_price=n_price, pnl_percent=-ARB_STOP_LOSS_PERCENT, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="ARB"))
                                    state.in_position = False; state.position_type = "none"; db.session.commit()
                                    send_bale_notification(f"🚨 ربات آربیتراژ: حد ضرر {state.symbol} فعال شد! (-{ARB_STOP_LOSS_PERCENT}%)")

                            elif (state.position_type == "short" and current_spread <= 0.5) or (state.position_type == "long" and current_spread >= -0.5):
                                add_arb_log(f"🎯 [ARB] {state.symbol} Spread closed to {current_spread}%. Closing position.")
                                success = execute_nobitex_order("buy" if state.position_type == "short" else "sell", order_size, n_price, is_margin=True)
                                if success:
                                    profit = abs(state.entry_spread - current_spread)
                                    db.session.add(TradeHistory(symbol=state.symbol, trade_type=f"arb_{state.position_type}", entry_price=state.entry_nobitex_price, exit_price=n_price, pnl_percent=profit, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="ARB"))
                                    state.in_position = False; state.position_type = "none"; db.session.commit()
                                    send_bale_notification(f"ربات آربیتراژ: پوزیشن {state.symbol} با سود {round(profit, 2)}% بسته شد.")
                except Exception as e: pass
        time.sleep(60)

# ================= اسکنر خودکار پامپ =================
last_alerts = {} 
def pump_dump_auto_loop():
    time.sleep(30) 
    while True:
        try:
            results = perform_pump_dump_scan()
            current_time = time.time()
            for item in results:
                if item['score'] >= 80:
                    sym = item['symbol']
                    if sym not in last_alerts or (current_time - last_alerts[sym] > 14400):
                        msg = "رادار پامپ/دامپ: " + str(item['status']) + " برای " + sym + " | قیمت: " + str(round(item['price'], 4)) + " | احتمال: " + str(item['score']) + "%"
                        send_bale_notification(msg); last_alerts[sym] = current_time 
        except Exception as e: pass
        time.sleep(300) 

# ================= هشدار آربیتراژ =================
last_arb_alerts = {}
def arbitrage_alert_loop():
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
                        msg = (f"🚨 هشدار فرصت آربیتراژ!\nارز: {sym}\nاختلاف قیمت: {item['spread']}%\nنوبیتکس {direction} از بایننس است.\n💰 نوبیتکس: ${item['nobitex_price']}\n🟡 بایننس: ${item['binance_price']}")
                        send_bale_notification(msg); last_arb_alerts[sym] = current_time
        except Exception as e: pass
        time.sleep(600) 

# ================= ترد ۶: گزارش شبانه =================
last_report_date = ""
def daily_report_loop():
    global last_report_date
    time.sleep(30)
    while True:
        try:
            now = datetime.now(); today_str = now.strftime("%Y-%m-%d")
            if now.strftime("%H:%M") == "23:59" and last_report_date != today_str:
                with app.app_context():
                    state = get_state(); grid_state = GridState.query.first(); arb_state = ArbBotState.query.first()
                    total_trades = TradeHistory.query.count(); winning_trades = TradeHistory.query.filter(TradeHistory.pnl_percent > 0).count()
                    win_rate = round((winning_trades / total_trades) * 100, 1) if total_trades > 0 else 0
                    msg = (f"📊 گزارش روزانه سیستم ({today_str})\n\n🤖 ربات EMA: {'فعال' if state.is_active else 'خاموش'} | پوزیشن: {'باز' if state.in_position else 'بسته'}\n📉 ربات گرید: {'فعال' if grid_state.is_active else 'خاموش'}\n⚖️ ربات آربیتراژ: {'فعال' if arb_state.is_active else 'خاموش'}\n\n📈 کل معاملات ثبت شده: {total_trades}\n🎯 نرخ برد (Win Rate): {win_rate}%\n💵 سود/ضرر امروز (EMA): {round(state.daily_pnl_percent, 2)}%\n\n🌙 سیستم آماده برای فردا.")
                    send_bale_notification(msg); last_report_date = today_str
        except Exception as e: pass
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
@app.route('/status', methods=['GET'])
def get_status():
    state = get_state()
    return jsonify({"is_active": state.is_active, "in_position": state.in_position, "position_type": state.position_type, "entry_price": state.entry_price, "stop_loss": state.stop_loss, "take_profit": state.take_profit, "position_size": state.position_size, "active_symbol": state.active_symbol, "active_strategy": state.active_strategy, "daily_pnl": round(state.daily_pnl_percent, 2), "consecutive_losses": state.consecutive_losses, "logs": state.logs.split('\n') if state.logs else []})

@app.route('/journal', methods=['GET'])
def get_journal():
    page = int(request.args.get('page', 1)); bot_filter = request.args.get('bot', 'ALL'); per_page = 20
    query_all = TradeHistory.query
    if bot_filter != 'ALL': query_all = query_all.filter(TradeHistory.bot_name == bot_filter)
    gross_profit = query_all.filter(TradeHistory.pnl_percent > 0).with_entities(func.sum(TradeHistory.pnl_percent)).scalar() or 0
    gross_loss = abs(query_all.filter(TradeHistory.pnl_percent < 0).with_entities(func.sum(TradeHistory.pnl_percent)).scalar() or 0)
    total_trades = query_all.count(); winning_trades = query_all.filter(TradeHistory.pnl_percent > 0).count()
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else 0; win_rate = round((winning_trades / total_trades) * 100, 2) if total_trades > 0 else 0
    trades_page = query_all.order_by(TradeHistory.id.desc()).paginate(page=page, per_page=per_page, error_out=False)
    return jsonify({"trades": [{"symbol": t.symbol, "type": t.trade_type, "entry": str(t.entry_price), "exit": str(t.exit_price), "pnl": round(t.pnl_percent, 2), "date": t.date, "bot_name": t.bot_name} for t in trades_page.items], "stats": {"profit_factor": profit_factor, "win_rate": win_rate, "total_trades": total_trades}, "has_next": trades_page.has_next})

@app.route('/dashboard_stats', methods=['GET'])
def dashboard_stats():
    state = get_state(); grid_state = GridState.query.first(); arb_state = ArbBotState.query.first()
    total_trades = TradeHistory.query.count(); winning_trades = TradeHistory.query.filter(TradeHistory.pnl_percent > 0).count()
    win_rate = round((winning_trades / total_trades) * 100, 1) if total_trades > 0 else 0
    gross_profit = db.session.query(func.sum(TradeHistory.pnl_percent)).filter(TradeHistory.pnl_percent > 0).scalar() or 0
    gross_loss = abs(db.session.query(func.sum(TradeHistory.pnl_percent)).filter(TradeHistory.pnl_percent < 0).scalar() or 0)
    return jsonify({"ema_active": state.is_active, "grid_active": grid_state.is_active, "arb_active": arb_state.is_active, "total_trades": total_trades, "win_rate": win_rate, "net_pnl": round(gross_profit - gross_loss, 2)})

@app.route('/global_stop', methods=['POST'])
def global_stop():
    state = get_state(); grid = GridState.query.first(); arb = ArbBotState.query.first()
    state.is_active = False; grid.is_active = False; arb.is_active = False; db.session.commit()
    add_log("🚨 GLOBAL EMERGENCY STOP TRIGGERED! All bots stopped."); send_bale_notification("🚨 توقف اضطراری کل سیستم فعال شد! تمام ربات‌ها خاموش شدند.")
    return jsonify({"status": "success", "message": "همه ربات‌ها با موفقیت خاموش شدند."})

@app.route('/toggle', methods=['POST'])
def toggle_bot():
    state = get_state()
    if state.daily_pnl_percent <= DAILY_DRAWDOWN_LIMIT and not state.is_active: return jsonify({"status": "error", "message": "ترمز اضطراری (ضرر روزانه) فعال است!"}), 400
    if state.consecutive_losses >= MAX_CONSECUTIVE_LOSSES and not state.is_active: return jsonify({"status": "error", "message": f"ترمز اضطراری ({MAX_CONSECUTIVE_LOSSES} ضرر متوالی) فعال است!"}), 400
    state.is_active = not state.is_active; db.session.commit(); add_log("User turned the bot " + ("ON" if state.is_active else "OFF"))
    return jsonify({"status": "success", "is_active": state.is_active})

@app.route('/reset_breaker', methods=['POST'])
def reset_breaker():
    state = get_state(); state.consecutive_losses = 0; state.daily_pnl_percent = 0.0; db.session.commit()
    add_log("Circuit Breaker Reset manually by user."); return jsonify({"status": "success", "message": "ترمز اضطراری با موفقیت ریست شد."})

@app.route('/set_symbol', methods=['POST'])
def set_symbol():
    state = get_state()
    if state.in_position: return jsonify({"status": "error", "message": "پوزیشن باز دارید!"}), 400
    data = request.json
    if data.get('symbol'):
        state.active_symbol = data['symbol']; db.session.commit(); return jsonify({"status": "success", "symbol": data['symbol']})
    return jsonify({"status": "error", "message": "ارز نامعتبر"}), 400

@app.route('/set_strategy', methods=['POST'])
def set_strategy():
    state = get_state()
    if state.in_position: return jsonify({"status": "error", "message": "پوزیشن باز دارید!"}), 400
    data = request.json
    if data.get('strategy'):
        state.active_strategy = data['strategy']; db.session.commit(); return jsonify({"status": "success", "strategy": data['strategy']})
    return jsonify({"status": "error", "message": "استراتژی نامعتبر"}), 400

@app.route('/close_position', methods=['POST'])
def close_position():
    state = get_state()
    if state.in_position:
        order_type = "sell" if state.position_type == "long" else "buy"
        if execute_nobitex_order(order_type, state.position_size, 0):
            state.in_position = False; state.partial_tp_hit = False; db.session.commit(); add_log("Panic Close Executed.")
            return jsonify({"status": "success", "message": "Position closed."})
        else: return jsonify({"status": "error", "message": "خطا در ارسال سفارش به صرافی."}), 500
    return jsonify({"status": "error", "message": "No open position."})

@app.route('/scan_pump_dump', methods=['GET'])
def api_scan_pump_dump(): return jsonify(perform_pump_dump_scan())

@app.route('/scan_movers', methods=['GET'])
def scan_movers(): return jsonify(get_nobitex_movers())

@app.route('/scan_binance', methods=['GET'])
def scan_binance_proxy():
    try:
        res = requests.get("https://nobitex-bot-5fs4.onrender.com/scan_binance", timeout=90)
        if res.status_code == 200: return jsonify(res.json())
        return jsonify({"error": "Render server error."}), 500
    except Exception as e: return jsonify({"error": str(e)}), 500

@app.route('/scan_arbitrage', methods=['GET'])
def scan_arbitrage_proxy():
    try:
        res = requests.get("https://nobitex-bot-5fs4.onrender.com/scan_arbitrage", timeout=90)
        if res.status_code == 200: return jsonify(res.json())
        return jsonify({"error": "Render server error."}), 500
    except Exception as e: return jsonify({"error": str(e)}), 500

@app.route('/grid/status', methods=['GET'])
def grid_status():
    state = GridState.query.first()
    return jsonify({"is_active": state.is_active, "symbol": state.symbol, "upper_price": state.upper_price, "lower_price": state.lower_price, "grid_count": state.grid_count, "logs": state.logs.split('\n') if state.logs else []})

@app.route('/grid/toggle', methods=['POST'])
def grid_toggle():
    state = GridState.query.first(); state.is_active = not state.is_active; db.session.commit()
    add_grid_log("User turned the Grid Bot " + ("ON" if state.is_active else "OFF")); return jsonify({"status": "success", "is_active": state.is_active})

@app.route('/grid/set_params', methods=['POST'])
def grid_set_params():
    state = GridState.query.first(); data = request.json
    if data.get('upper') and data.get('lower') and data.get('symbol'):
        state.upper_price = float(data['upper']); state.lower_price = float(data['lower']); state.symbol = data['symbol']; db.session.commit()
        add_grid_log(f"Params updated: {state.symbol} | Upper: {state.upper_price} | Lower: {state.lower_price}"); return jsonify({"status": "success"})
    return jsonify({"status": "error", "message": "اطلاعات ناقص است"}), 400

@app.route('/arb_bot/status', methods=['GET'])
def arb_bot_status():
    state = ArbBotState.query.first()
    return jsonify({"is_active": state.is_active, "symbol": state.symbol, "in_position": state.in_position, "position_type": state.position_type, "entry_spread": state.entry_spread, "logs": state.logs.split('\n') if state.logs else []})

@app.route('/arb_bot/toggle', methods=['POST'])
def arb_bot_toggle():
    state = ArbBotState.query.first(); state.is_active = not state.is_active; db.session.commit()
    add_arb_log("User turned the Arb Bot " + ("ON" if state.is_active else "OFF")); return jsonify({"status": "success", "is_active": state.is_active})

@app.route('/arb_bot/force_reset', methods=['POST'])
def arb_bot_force_reset():
    state = ArbBotState.query.first(); state.in_position = False; state.position_type = "none"; state.symbol = "AUTO"; db.session.commit()
    add_arb_log("⚠️ User manually forced reset the Arb Bot state."); return jsonify({"status": "success", "message": "وضعیت ربات آربیتراژ با موفقیت ریست شد."})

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
