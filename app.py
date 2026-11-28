import os
import time
import threading
import requests
from flask import Flask, jsonify, request
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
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
TEST_MODE = True 
RISK_PER_TRADE_PERCENT = 0.02
DAILY_DRAWDOWN_LIMIT = -3.0 
FEE_PERCENT = 0.5 
MAX_CONSECUTIVE_LOSSES = 3 # 🆕 حداکثر ضرر متوالی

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
    consecutive_losses = db.Column(db.Integer, default=0) # 🆕 شمارش ضرر متوالی
    last_reset_date = db.Column(db.String(20), default="") 
    logs = db.Column(db.Text, default="[System] Database initialized.")

class TradeHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    symbol = db.Column(db.String(20))
    trade_type = db.Column(db.String(10)) 
    entry_price = db.Column(db.Float)
    exit_price = db.Column(db.Float)
    pnl_percent = db.Column(db.Float)
    date = db.Column(db.String(30))

# ================= توابع کمکی دیتابیس =================
def get_state():
    state = BotState.query.first()
    if not state:
        state = BotState()
        db.session.add(state)
        db.session.commit()
    return state

with app.app_context():
    try:
        db.create_all()
        # تست خواندن جدول برای بررسی اینکه آیا ستون‌های جدید وجود دارند یا نه
        BotState.query.first()
    except Exception as e:
        print(f"Schema mismatch detected: {e}. Recreating BotState table...")
        try:
            # اگر جدول قدیمی بود، فقط جدول وضعیت را پاک و مجدد می‌سازیم
            BotState.__table__.drop(db.engine)
            db.create_all()
            print("BotState table successfully recreated.")
        except Exception as drop_e:
            print(f"Failed to recreate table: {drop_e}")
            
    # مقداردهی اولیه
    if not BotState.query.first():
        db.session.add(BotState())
        db.session.commit()

# ================= حافظه اشتراکی رادار =================
radar_memory = {} 

# ================= توابع کمکی =================
def add_log(message):
    state = get_state()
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

def execute_nobitex_order(order_type, amount, price=0):
    state = get_state()
    base_currency = state.active_symbol.replace("USDT", "").lower()

    if TEST_MODE:
        add_log(f"🧪 [TEST] {order_type.upper()} {amount} {base_currency.upper()} placed.")
        return True
    
    if not NOBITEX_API_TOKEN:
        add_log("❌ توکن API نوبیتکس تنظیم نشده است.")
        return False

    url = "https://apiv2.nobitex.ir/orders/add"
    headers = {"Authorization": f"Token {NOBITEX_API_TOKEN}"}
    
    data = {
        "type": order_type,
        "srcCurrency": base_currency,
        "dstCurrency": "usdt",
        "amount": str(amount),
        "execution": "market" 
    }
    try:
        res = requests.post(url, headers=headers, data=data, timeout=10)
        if res.json().get('status') == 'ok':
            add_log(f"✅ سفارش واقعی {order_type} {base_currency.upper()} ثبت شد.")
            return True
        else:
            add_log(f"❌ خطای نوبیتکس: {res.text}")
            return False
    except Exception as e:
        add_log(f"❌ خطای ارتباط: {e}")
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

# ================= هسته اسکنر پامپ و دامپ =================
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

# ================= ترد ۱: ربات معامله‌گر =================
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
                state.last_reset_date = today_str
                db.session.commit()
                add_log("Daily PnL and Loss Counter Reset to 0%.")
            
            # ترمز اضطراری روزانه
            if state.daily_pnl_percent <= DAILY_DRAWDOWN_LIMIT:
                if state.is_active:
                    state.is_active = False
                    db.session.commit()
                    add_log("CIRCUIT BREAKER TRIGGERED! Daily loss limit reached.")
                    send_bale_notification("ربات معامله‌گر: ترمز اضطراری (ضرر روزانه) فعال شد! ربات خاموش شد.")
            
            # ترمز اضطراری ضررهای متوالی
            if state.consecutive_losses >= MAX_CONSECUTIVE_LOSSES:
                if state.is_active:
                    state.is_active = False
                    db.session.commit()
                    add_log(f"CIRCUIT BREAKER TRIGGERED! {MAX_CONSECUTIVE_LOSSES} consecutive losses reached.")
                    send_bale_notification(f"ربات معامله‌گر: ترمز اضطراری ({MAX_CONSECUTIVE_LOSSES} ضرر متوالی)! ربات خاموش شد. لطفاً بازار را بررسی کنید.")
            
            if state and state.is_active:
                try:
                    current_symbol = state.active_symbol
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
                            
                            # فیلتر جدید: اگر بازار در حالت فشردگی است، معامله نکن
                            if is_radar_fresh and "فشردگی" in radar_signal["status"] and not radar_force_long and not radar_force_short:
                                if time.time() - last_squeeze_log_time > 300: # هر ۵ دقیقه یکبار لاگ بده
                                    add_log("Market is ranging (Squeeze). Skipping trade to avoid whipsaw.")
                                    last_squeeze_log_time = time.time()
                                time.sleep(5)
                                continue

                            # فیلتر ADX: اگر روند ضعیف است (زیر ۲۵)، معامله نکن
                            if adx and adx < 25 and not radar_force_long and not radar_force_short:
                                if time.time() - last_adx_log_time > 300: # هر ۵ دقیقه یکبار لاگ بده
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

                            if radar_force_short: signal = "short"
                            elif radar_force_long: signal = "long"

                            if signal and atr:
                                balance = get_account_balance()
                                if signal == "long":
                                    sl_price = current_price - (atr * 2.0) 
                                    size = math.floor(((balance * RISK_PER_TRADE_PERCENT) / abs(current_price - sl_price)) * 1e6) / 1e6 if abs(current_price - sl_price) > 0 else 0
                                    if size > 0 and execute_nobitex_order("buy", size, current_price):
                                        state.in_position = True
                                        state.position_type = "long"
                                        state.entry_price = current_price
                                        state.stop_loss = sl_price
                                        state.take_profit = current_price + (atr * 3)
                                        state.position_size = size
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
                                        db.session.commit()
                                        msg = f"ربات: SHORT {current_symbol} باز شد! (استراتژی: {strategy.upper()})"
                                        add_log(msg)
                                        send_bale_notification(msg)
                            
                            else: add_log("Analyzing " + current_symbol + "... Waiting for signal.")

                        elif state.in_position:
                            atr = calculate_atr(ohlc['high'], ohlc['low'], close_prices, 14)
                            if state.position_type == "long":
                                if current_price > state.entry_price * 1.015 and state.stop_loss < state.entry_price:
                                    state.stop_loss = state.entry_price
                                    db.session.commit()
                                    add_log("Trailing Stop: SL moved to Breakeven (Long)")
                                if atr:
                                    new_sl = current_price - (atr * 2.0) 
                                    if new_sl > state.stop_loss and current_price > state.entry_price:
                                        state.stop_loss = new_sl
                                        db.session.commit()
                                        add_log("Trailing Stop updated (Long)")
                            elif state.position_type == "short":
                                if current_price < state.entry_price * 0.985 and state.stop_loss > state.entry_price:
                                    state.stop_loss = state.entry_price
                                    db.session.commit()
                                    add_log("Trailing Stop: SL moved to Breakeven (Short)")
                                if atr:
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
                                    db.session.add(TradeHistory(symbol=current_symbol, trade_type=state.position_type, entry_price=state.entry_price, exit_price=current_price, pnl_percent=pnl, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")))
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
                                    db.session.add(TradeHistory(symbol=current_symbol, trade_type=state.position_type, entry_price=state.entry_price, exit_price=current_price, pnl_percent=pnl, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")))
                                    add_log("TAKE PROFIT HIT! PnL: " + str(round(pnl, 2)) + "%")
                                    send_bale_notification(f"ربات: حد سود فعال شد. (PnL: {round(pnl, 2)}%)")
                                    state.in_position = False
                                    state.daily_pnl_percent += pnl 
                                    state.consecutive_losses = 0
                                    db.session.commit()

                except Exception as e: add_log(f"Loop Error: {e}")
        time.sleep(5)
    continue

# فیلتر ADX: اگر روند ضعیف است (زیر ۲۵)، معامله نکن
if adx and adx < 25 and not radar_force_long and not radar_force_short:
    if time.time() - last_adx_log_time > 300: # هر ۵ دقیقه یکبار لاگ بده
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

                            if radar_force_short: signal = "short"
                            elif radar_force_long: signal = "long"

                            if signal and atr:
                                balance = get_account_balance()
                                if signal == "long":
                                    sl_price = current_price - (atr * 2.0) # 🆕 حد ضرر بازتر شد
                                    size = math.floor(((balance * RISK_PER_TRADE_PERCENT) / abs(current_price - sl_price)) * 1e6) / 1e6 if abs(current_price - sl_price) > 0 else 0
                                    if size > 0 and execute_nobitex_order("buy", size, current_price):
                                        state.in_position = True
                                        state.position_type = "long"
                                        state.entry_price = current_price
                                        state.stop_loss = sl_price
                                        state.take_profit = current_price + (atr * 3)
                                        state.position_size = size
                                        db.session.commit()
                                        msg = f"ربات: LONG {current_symbol} باز شد! (استراتژی: {strategy.upper()})"
                                        add_log(msg)
                                        send_bale_notification(msg)
                                elif signal == "short":
                                    sl_price = current_price + (atr * 2.0) # 🆕 حد ضرر بازتر شد
                                    size = math.floor(((balance * RISK_PER_TRADE_PERCENT) / abs(current_price - sl_price)) * 1e6) / 1e6 if abs(current_price - sl_price) > 0 else 0
                                    if size > 0 and execute_nobitex_order("sell", size, current_price):
                                        state.in_position = True
                                        state.position_type = "short"
                                        state.entry_price = current_price
                                        state.stop_loss = sl_price
                                        state.take_profit = current_price - (atr * 3)
                                        state.position_size = size
                                        db.session.commit()
                                        msg = f"ربات: SHORT {current_symbol} باز شد! (استراتژی: {strategy.upper()})"
                                        add_log(msg)
                                        send_bale_notification(msg)
                            
                            else: add_log("Analyzing " + current_symbol + "... Waiting for signal.")

                        elif state.in_position:
                            atr = calculate_atr(ohlc['high'], ohlc['low'], close_prices, 14)
                            if state.position_type == "long":
                                if current_price > state.entry_price * 1.015 and state.stop_loss < state.entry_price:
                                    state.stop_loss = state.entry_price
                                    db.session.commit()
                                    add_log("Trailing Stop: SL moved to Breakeven (Long)")
                                if atr:
                                    new_sl = current_price - (atr * 2.0) # 🆕 هماهنگ با حد ضرر اولیه
                                    if new_sl > state.stop_loss and current_price > state.entry_price:
                                        state.stop_loss = new_sl
                                        db.session.commit()
                                        add_log("Trailing Stop updated (Long)")
                            elif state.position_type == "short":
                                if current_price < state.entry_price * 0.985 and state.stop_loss > state.entry_price:
                                    state.stop_loss = state.entry_price
                                    db.session.commit()
                                    add_log("Trailing Stop: SL moved to Breakeven (Short)")
                                if atr:
                                    new_sl = current_price + (atr * 2.0) # 🆕 هماهنگ با حد ضرر اولیه
                                    if new_sl < state.stop_loss and current_price < state.entry_price:
                                        state.stop_loss = new_sl
                                        db.session.commit()
                                        add_log("Trailing Stop updated (Short)")

                            if (state.position_type == "long" and current_price <= state.stop_loss) or \
                               (state.position_type == "short" and current_price >= state.stop_loss):
                                if execute_nobitex_order("sell" if state.position_type == "long" else "buy", state.position_size, current_price):
                                    raw_pnl = ((current_price - state.entry_price) / state.entry_price) * 100 if state.position_type == "long" else ((state.entry_price - current_price) / state.entry_price) * 100
                                    pnl = raw_pnl - FEE_PERCENT 
                                    db.session.add(TradeHistory(symbol=current_symbol, trade_type=state.position_type, entry_price=state.entry_price, exit_price=current_price, pnl_percent=pnl, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")))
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
                                    db.session.add(TradeHistory(symbol=current_symbol, trade_type=state.position_type, entry_price=state.entry_price, exit_price=current_price, pnl_percent=pnl, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")))
                                    add_log("TAKE PROFIT HIT! PnL: " + str(round(pnl, 2)) + "%")
                                    send_bale_notification(f"ربات: حد سود فعال شد. (PnL: {round(pnl, 2)}%)")
                                    state.in_position = False
                                    state.daily_pnl_percent += pnl 
                                    state.consecutive_losses = 0
                                    db.session.commit()

                except Exception as e: add_log(f"Loop Error: {e}")
        time.sleep(5)

# ================= ترد ۲: اسکنر خودکار پامپ و دامپ =================
last_alerts = {} 
def pump_dump_auto_loop():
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

# ================= اجرای تردها =================
threads_started = False
@app.before_request
def start_background_threads():
    global threads_started
    if not threads_started:
        threading.Thread(target=bot_logic_loop, daemon=True).start()
        threading.Thread(target=pump_dump_auto_loop, daemon=True).start()
        threads_started = True

# ================= API Routes =================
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
    trades = TradeHistory.query.order_by(TradeHistory.id.desc()).all()
    
    gross_profit = sum(t.pnl_percent for t in trades if t.pnl_percent > 0)
    gross_loss = abs(sum(t.pnl_percent for t in trades if t.pnl_percent < 0))
    
    if gross_loss > 0:
        profit_factor = round(gross_profit / gross_loss, 2)
    else:
        profit_factor = round(gross_profit, 2) if gross_profit > 0 else 0
        
    return jsonify({
        "trades": [
            {
                "symbol": t.symbol, 
                "type": t.trade_type, 
                "entry": str(t.entry_price), # 🆕 تبدیل به رشته برای حفظ دقت اعشار
                "exit": str(t.exit_price),   # 🆕 تبدیل به رشته برای حفظ دقت اعشار
                "pnl": round(t.pnl_percent, 2), 
                "date": t.date
            } for t in trades
        ],
        "profit_factor": profit_factor
    })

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

# 🆕 مسیر جدید برای ریست کردن ترمز اضطراری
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

@app.route('/analyze', methods=['POST', 'OPTIONS'])
def analyze_chart():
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
