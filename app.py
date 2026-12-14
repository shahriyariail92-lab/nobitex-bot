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

# ================= تنظیمات مدیریت ریسک =================
TEST_MODE = False
RISK_PER_TRADE_PERCENT = 0.01
DAILY_DRAWDOWN_LIMIT = -2.0
FEE_PERCENT = 0.5
MAX_CONSECUTIVE_LOSSES = 3
MAX_DAILY_TRADES = 5
MIN_TRADE_USDT = 12.0

EMA_ALLOCATION_PERCENT = 0.50
GRID_ALLOCATION_PERCENT = 0.20
ARB_ALLOCATION_PERCENT = 0.20

GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '').strip()
if GEMINI_API_KEY: gemini_client = genai.Client(api_key=GEMINI_API_KEY)
GROQ_API_KEY = os.environ.get('GROQ_API_KEY', '').strip()
if GROQ_API_KEY: groq_client = groq.Groq(api_key=GROQ_API_KEY)
BALE_BOT_TOKEN = os.environ.get('BALE_BOT_TOKEN', '').strip()
BALE_CHAT_ID = os.environ.get('BALE_CHAT_ID', '').strip()
NOBITEX_API_KEY = os.environ.get('NOBITEX_API_KEY', '').strip()
NOBITEX_SECRET_KEY = os.environ.get('NOBITEX_SECRET_KEY', '').strip()

print(f"🚀 STARTUP CHECK | API_KEY_SET={bool(NOBITEX_API_KEY)} | SECRET_KEY_SET={bool(NOBITEX_SECRET_KEY)}", flush=True)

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
    last_trade_time = db.Column(db.Float, default=0.0)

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

# ================= احراز هویت نوبیتکس =================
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
        print(f"❌ Signature Error: {e}", flush=True)
        return None
    return {
        "Nobitex-Key": NOBITEX_API_KEY,
        "Nobitex-Signature": signature_b64,
        "Nobitex-Timestamp": timestamp,
        "Content-Type": "application/json",
        "User-Agent": "TraderBot/Pro-3.6.0"
    }

# ================= کش موجودی =================
balance_cache = {"spot_usdt": 0.0, "last_update": 0.0}
cache_lock = threading.Lock()

def get_account_balance(force_update=False):
    global balance_cache
    with cache_lock:
        if not force_update and (time.time() - balance_cache["last_update"] < 60):
            return balance_cache["spot_usdt"]
        if TEST_MODE:
            return 1000.0
        if not NOBITEX_API_KEY or not NOBITEX_SECRET_KEY:
            print("❌ DEBUG: NOBITEX keys missing in systemd environment!", flush=True)
            return 0.0

        path = "/users/wallets/list"
        body_str = json.dumps({"type": "spot"}, separators=(',', ':'))
        headers = get_nobitex_headers("POST", path, body_str)
        if not headers:
            return balance_cache["spot_usdt"]
        try:
            res = requests.post(f"https://apiv2.nobitex.ir{path}", headers=headers, data=body_str, timeout=10)
            if res.status_code == 200 and res.json().get('status') == 'ok':
                for wallet in res.json().get('wallets', []):
                    if str(wallet.get('currency', '')).lower() == 'usdt':
                        bal = float(wallet.get('activeBalance', 0.0)) or float(wallet.get('balance', 0.0))
                        balance_cache["spot_usdt"] = bal
                        balance_cache["last_update"] = time.time()
                        return bal
            else:
                print(f"❌ Wallet API Error {res.status_code}: {res.text}", flush=True)
        except Exception as e:
            print(f"❌ Wallet API Exception: {e}", flush=True)
        return balance_cache["spot_usdt"]

def get_allocated_balance(bot_type):
    total_bal = get_account_balance()
    if bot_type == "EMA": return total_bal * EMA_ALLOCATION_PERCENT
    elif bot_type == "GRID": return total_bal * GRID_ALLOCATION_PERCENT
    elif bot_type == "ARB": return total_bal * ARB_ALLOCATION_PERCENT
    return 0.0

# ================= توابع کمکی =================
def add_log(message):
    state = get_state()
    new_log = f"[{time.strftime('%H:%M:%S')}] {message}"
    state.logs = '\n'.join(([new_log] + (state.logs.split('\n') if state.logs else []))[:30])
    db.session.commit()
    print(new_log, flush=True)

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
    try:
        requests.post(f"https://tapi.bale.ai/bot{BALE_BOT_TOKEN}/sendMessage", json={"chat_id": BALE_CHAT_ID, "text": message}, timeout=10)
    except Exception: pass

# ================= اجرای سفارش =================
def execute_nobitex_order(order_type, amount, price=0, is_margin=False):
    state = get_state()
    base_currency = state.active_symbol.replace("USDT", "").lower().replace("_", "-")
    if price > 0 and (amount * price) < MIN_TRADE_USDT:
        add_log(f"⚠️ Order ignored: Notional (${round(amount*price, 2)}) < Min (${MIN_TRADE_USDT}).")
        return False
    if TEST_MODE: return True
    if not NOBITEX_API_KEY or not NOBITEX_SECRET_KEY:
        add_log("❌ کلید API نوبیتکس در محیط سرویس موجود نیست.")
        return False

    path = "/margin/orders/add" if is_margin else "/market/orders/add"
    payload = {"type": order_type, "srcCurrency": base_currency, "dstCurrency": "usdt", "amount": str(amount)}
    if price > 0 and not is_margin:
        payload["price"] = str(price)
        payload["execution"] = "market"
    else:
        payload["execution"] = "market"

    body_str = json.dumps(payload, separators=(',', ':'))
    headers = get_nobitex_headers("POST", path, body_str)
    if not headers: return False

    try:
        res = requests.post(f"https://apiv2.nobitex.ir{path}", headers=headers, data=body_str, timeout=15)
        if res.json().get('status') == 'ok':
            add_log("✅ سفارش ثبت شد.")
            get_account_balance(force_update=True)
            return True
        else:
            add_log(f"❌ خطای نوبیتکس: {res.text}")
            return False
    except Exception as e:
        add_log(f"❌ خطای ارتباط: {e}")
        return False

# ================= داده‌های بازار =================
def get_ohlc_data(symbol, resolution=60, limit=50):
    end_time = int(time.time())
    start_time = end_time - (limit * resolution * 60)
    url = f"https://apiv2.nobitex.ir/market/udf/history?symbol={symbol}&resolution={resolution}&from={start_time}&to={end_time}"
    try:
        res = requests.get(url, timeout=10)
        if res.status_code == 200 and res.json().get('s') == 'ok':
            data = res.json()
            return {"open": data['o'], "high": data['h'], "low": data['l'], "close": data['c'], "volume": data['v']}
    except Exception: pass
    return None

def check_market_crash():
    btc_15m = get_ohlc_data("BTCUSDT", 15, 3)
    if btc_15m and len(btc_15m['close']) >= 3:
        drop_pct = ((btc_15m['close'][-1] - btc_15m['close'][-2]) / btc_15m['close'][-2]) * 100
        if drop_pct < -2.5:
            return True
    return False

# ================= اندیکاتورها =================
def calculate_ema(prices, period):
    if len(prices) < period: return None
    multiplier = 2 / (period + 1)
    ema = sum(prices[:period]) / period
    for price in prices[period:]:
        ema = (price - ema) * multiplier + ema
    return ema

def calculate_supertrend(high, low, close, period=10, multiplier=3):
    if len(close) < period: return None
    tr_list = [max(high[i] - low[i], abs(high[i] - close[i-1]), abs(low[i] - close[i-1])) for i in range(1, len(close))]
    if len(tr_list) < period: return None
    atr = sum(tr_list[-period:]) / period
    hl2 = (high[-1] + low[-1]) / 2
    return 1 if close[-1] > (hl2 - (multiplier * atr)) else -1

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
    try:
        ohlc_1d = get_ohlc_data(symbol, 1440, 50)
        ohlc_4h = get_ohlc_data(symbol, 240, 50)
        if not ohlc_1d or not ohlc_4h: return "neutral"
        c1, c4 = ohlc_1d['close'][-1], ohlc_4h['close'][-1]
        e50_1d, e21_4h, e50_4h = calculate_ema(ohlc_1d['close'], 50), calculate_ema(ohlc_4h['close'], 21), calculate_ema(ohlc_4h['close'], 50)
        if e50_1d and c1 > e50_1d and e21_4h > e50_4h and c4 > e50_4h: return "bullish"
        elif e50_1d and c1 < e50_1d and e21_4h < e50_4h and c4 < e50_4h: return "bearish"
    except Exception: pass
    return "neutral"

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
                    if latest > 0 and volume_usdt > 100000:
                        usdt_pairs.append({"symbol": sym.replace("-usdt", "").upper(), "price": latest, "change": day_change, "volume": volume_usdt})
                except Exception: continue
        usdt_pairs.sort(key=lambda x: x['change'], reverse=True)
        return {"gainers": usdt_pairs[:5], "losers": list(reversed(usdt_pairs[-5:]))}
    except Exception: return {"gainers": [], "losers": []}

# ================= ربات اصلی EMA + Movers Hunter =================
def bot_logic_loop():
    last_movers_time = 0
    last_skip_log_time = 0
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
                add_log("Daily PnL Reset.")

            if (state.daily_pnl_percent <= DAILY_DRAWDOWN_LIMIT or state.consecutive_losses >= MAX_CONSECUTIVE_LOSSES):
                if state.is_active or GridState.query.first().is_active or ArbBotState.query.first().is_active:
                    state.is_active = False
                    GridState.query.first().is_active = False
                    ArbBotState.query.first().is_active = False
                    db.session.commit()
                    add_log("🚨 GLOBAL CIRCUIT BREAKER! ALL BOTS STOPPED.")
                    send_bale_notification("🚨 ترمز اضطراری! همه ربات‌ها خاموش شدند.")

            if state.daily_trades_count >= MAX_DAILY_TRADES:
                time.sleep(60); continue
            if time.time() - state.last_trade_time < 900 and state.consecutive_losses > 0:
                time.sleep(10); continue

            if state and state.is_active:
                try:
                    # اولویت ۱: شکارچی بازار
                    if state.active_strategy == "movers_hunter":
                        if check_market_crash():
                            if time.time() - last_skip_log_time > 60:
                                add_log("🛑 Market crash detected. Skipping Movers Hunter.")
                                last_skip_log_time = time.time()
                            time.sleep(30); continue

                        if time.time() - last_movers_time > 300:
                            movers_cache = get_nobitex_movers()
                            last_movers_time = time.time()

                        best_target = None
                        selected_ohlc = None

                        def analyze_target(sym, is_gainer):
                            try:
                                ohlc = get_ohlc_data(sym, 15, 50)
                                if not ohlc or len(ohlc['close']) < 30: return None
                                closes, volumes = ohlc['close'], ohlc['volume']
                                current_price = closes[-1]
                                gains = [closes[i] - closes[i-1] if closes[i] > closes[i-1] else 0 for i in range(1, len(closes))]
                                losses = [abs(closes[i] - closes[i-1]) if closes[i] < closes[i-1] else 0 for i in range(1, len(closes))]
                                rsi = 100 - (100 / (1 + (sum(gains[-14:]) / 14 / (sum(losses[-14:]) / 14)))) if sum(losses[-14:]) > 0 else 100
                                ema9 = calculate_ema(closes, 9)
                                ema21 = calculate_ema(closes, 21)
                                vol_ratio = volumes[-1] / (sum(volumes[-20:]) / 20) if sum(volumes[-20:]) > 0 else 1

                                if is_gainer:
                                    if 40 < rsi < 58 and current_price > ema21 and current_price > ema9 and vol_ratio > 1.2:
                                        return {"rsi": rsi, "price": current_price, "ohlc": ohlc, "reason": "Pullback Uptrend"}
                                else:
                                    if rsi < 35 and closes[-1] > ema9 and closes[-2] <= ema9 and vol_ratio > 1.5:
                                        return {"rsi": rsi, "price": current_price, "ohlc": ohlc, "reason": "Reversal Confirmed"}
                            except Exception: return None

                        for gainer in movers_cache.get("gainers", []):
                            sym = f"{gainer['symbol']}USDT"
                            analysis = analyze_target(sym, is_gainer=True)
                            if analysis:
                                best_target, selected_ohlc = sym, analysis["ohlc"]
                                add_log(f"🚀 Movers: {analysis['reason']} on {sym} (RSI: {round(analysis['rsi'],2)})")
                                break

                        if not best_target and movers_cache.get("losers"):
                            for loser in movers_cache["losers"]:
                                sym = f"{loser['symbol']}USDT"
                                analysis = analyze_target(sym, is_gainer=False)
                                if analysis:
                                    best_target, selected_ohlc = sym, analysis["ohlc"]
                                    add_log(f"🎯 Movers: {analysis['reason']} on {sym} (RSI: {round(analysis['rsi'],2)})")
                                    break

                        if best_target and selected_ohlc:
                            current_price = selected_ohlc['close'][-1]
                            balance = get_allocated_balance("EMA")
                            atr = calculate_atr(selected_ohlc['high'], selected_ohlc['low'], selected_ohlc['close'], 14)
                            if atr and balance >= MIN_TRADE_USDT:
                                sl_price = current_price - (atr * 2.5)
                                size = (balance * RISK_PER_TRADE_PERCENT) / (current_price - sl_price)
                                size = math.floor(size * 1e6) / 1e6
                                if execute_nobitex_order("buy", size, current_price):
                                    state.active_symbol = best_target
                                    state.in_position = True
                                    state.position_type = "long"
                                    state.entry_price = current_price
                                    state.stop_loss = sl_price
                                    state.take_profit = current_price + (atr * 4.0)
                                    state.position_size = size
                                    state.daily_trades_count += 1
                                    state.partial_tp_hit = False
                                    db.session.commit()
                                    send_bale_notification(f"ربات Movers: LONG {best_target} باز شد!")
                            else:
                                if time.time() - last_skip_log_time > 60:
                                    add_log(f"⏸ Movers skip: balance=${round(balance,2)} or ATR invalid.")
                                    last_skip_log_time = time.time()
                        time.sleep(5); continue

                    # اولویت ۲: EMA / Supertrend
                    current_symbol = state.active_symbol
                    if not state.in_position and (GridState.query.first().is_active or BotState.query.filter_by(in_position=True).first()):
                        time.sleep(10); continue

                    ohlc = get_ohlc_data(current_symbol)
                    if ohlc and len(ohlc['close']) > 0:
                        close_prices = ohlc['close']
                        current_price = close_prices[-1]

                        if not state.in_position:
                            if check_market_crash():
                                if time.time() - last_skip_log_time > 60:
                                    add_log("🛑 Market crash detected. Skipping.")
                                    last_skip_log_time = time.time()
                                time.sleep(30); continue

                            strategy = state.active_strategy
                            atr = calculate_atr(ohlc['high'], ohlc['low'], close_prices, 14)
                            adx = calculate_adx(ohlc['high'], ohlc['low'], close_prices, 14)

                            if adx and adx < 25:
                                if time.time() - last_skip_log_time > 60:
                                    add_log(f"⏸ {current_symbol} ADX weak ({adx:.1f} < 25). Waiting for trend.")
                                    last_skip_log_time = time.time()
                                time.sleep(10); continue

                            signal = None
                            if strategy == "ema":
                                ema9, ema21 = calculate_ema(close_prices, 9), calculate_ema(close_prices, 21)
                                supertrend = calculate_supertrend(ohlc['high'], ohlc['low'], close_prices)
                                if ema9 > ema21 and supertrend == 1: signal = "long"
                                elif ema9 < ema21 and supertrend == -1: signal = "short"

                            if signal and atr:
                                mtf_trend = get_mtf_trend(current_symbol)
                                if (signal == "long" and "bearish" in mtf_trend) or (signal == "short" and "bullish" in mtf_trend):
                                    if time.time() - last_skip_log_time > 60:
                                        add_log(f"⏸ MTF trend ({mtf_trend}) rejects {signal.upper()} on {current_symbol}.")
                                        last_skip_log_time = time.time()
                                    time.sleep(10); continue

                                balance = get_allocated_balance("EMA")
                                if balance < MIN_TRADE_USDT:
                                    if time.time() - last_skip_log_time > 60:
                                        add_log(f"❌ موجودی کافی نیست (${round(balance,2)} < ${MIN_TRADE_USDT}). کلیدها/کیف پول را چک کنید.")
                                        last_skip_log_time = time.time()
                                    time.sleep(30); continue

                                if signal == "long":
                                    sl_price = current_price - (atr * 2.0)
                                    size = (balance * RISK_PER_TRADE_PERCENT) / (current_price - sl_price)
                                    size = math.floor(size * 1e6) / 1e6
                                    if execute_nobitex_order("buy", size, current_price):
                                        state.in_position = True
                                        state.position_type = "long"
                                        state.entry_price = current_price
                                        state.stop_loss = sl_price
                                        state.take_profit = current_price + (atr * 4)
                                        state.position_size = size
                                        state.daily_trades_count += 1
                                        db.session.commit()
                                        send_bale_notification(f"LONG {current_symbol} باز شد.")
                                elif signal == "short":
                                    sl_price = current_price + (atr * 2.0)
                                    size = (balance * RISK_PER_TRADE_PERCENT) / (sl_price - current_price)
                                    size = math.floor(size * 1e6) / 1e6
                                    if execute_nobitex_order("sell", size, current_price):
                                        state.in_position = True
                                        state.position_type = "short"
                                        state.entry_price = current_price
                                        state.stop_loss = sl_price
                                        state.take_profit = current_price - (atr * 4)
                                        state.position_size = size
                                        state.daily_trades_count += 1
                                        db.session.commit()
                                        send_bale_notification(f"SHORT {current_symbol} باز شد.")
                            else:
                                if time.time() - last_skip_log_time > 60:
                                    add_log(f"🔎 Analyzing {current_symbol}... Waiting for signal.")
                                    last_skip_log_time = time.time()

                        elif state.in_position:
                            atr = calculate_atr(ohlc['high'], ohlc['low'], close_prices, 14)
                            if state.position_type == "long":
                                if current_price > state.entry_price + (atr * 1.0) and state.stop_loss < state.entry_price:
                                    state.stop_loss = state.entry_price
                                    db.session.commit()
                                    add_log("Trailing: Breakeven.")
                                elif current_price > state.entry_price + (atr * 2.0):
                                    new_sl = current_price - (atr * 2.5)
                                    if new_sl > state.stop_loss:
                                        state.stop_loss = new_sl
                                        db.session.commit()
                            elif state.position_type == "short":
                                if current_price < state.entry_price - (atr * 1.0) and state.stop_loss > state.entry_price:
                                    state.stop_loss = state.entry_price
                                    db.session.commit()
                                    add_log("Trailing: Breakeven.")
                                elif current_price < state.entry_price - (atr * 2.0):
                                    new_sl = current_price + (atr * 2.5)
                                    if new_sl < state.stop_loss:
                                        state.stop_loss = new_sl
                                        db.session.commit()

                            if (state.position_type == "long" and current_price <= state.stop_loss) or (state.position_type == "short" and current_price >= state.stop_loss):
                                if execute_nobitex_order("sell" if state.position_type == "long" else "buy", state.position_size, current_price):
                                    raw_pnl = ((current_price - state.entry_price) / state.entry_price) * 100 if state.position_type == "long" else ((state.entry_price - current_price) / state.entry_price) * 100
                                    pnl = raw_pnl - FEE_PERCENT
                                    db.session.add(TradeHistory(symbol=current_symbol, trade_type=state.position_type, entry_price=state.entry_price, exit_price=current_price, pnl_percent=pnl, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="EMA"))
                                    state.in_position = False
                                    state.daily_pnl_percent += pnl
                                    if pnl < 0:
                                        state.consecutive_losses += 1
                                        state.last_trade_time = time.time()
                                    else:
                                        state.consecutive_losses = 0
                                    db.session.commit()
                                    send_bale_notification(f"بسته شد. PnL: {round(pnl, 2)}%")
                except Exception as e:
                    add_log(f"Loop Error: {e}")
        time.sleep(2)

# ================= ربات گرید =================
def grid_logic_loop():
    time.sleep(10)
    while True:
        with app.app_context():
            state = GridState.query.first()
            if state and state.is_active and state.upper_price > 0 and state.lower_price > 0:
                try:
                    ohlc = get_ohlc_data(state.symbol, 5, 2)
                    if ohlc and len(ohlc['close']) > 0:
                        current_price = ohlc['close'][-1]
                        hard_stop_loss = state.lower_price * 0.95
                        if current_price <= hard_stop_loss:
                            add_grid_log(f"🚨 HARD STOP LOSS HIT! Stopping Grid.")
                            state.is_active = False
                            db.session.commit()
                            send_bale_notification("🚨 ربات گرید به دلیل ریزش شدید متوقف شد!")
                            continue
                        allocated_bal = get_allocated_balance("GRID")
                        if allocated_bal < MIN_TRADE_USDT:
                            time.sleep(30); continue
                        order_size = (allocated_bal / current_price) * 0.1
                        if current_price <= state.lower_price:
                            if execute_nobitex_order("buy", order_size, current_price):
                                add_grid_log("🟢 [GRID] BUY at lower bound.")
                                db.session.add(TradeHistory(symbol=state.symbol, trade_type="grid_buy", entry_price=current_price, exit_price=current_price, pnl_percent=0, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="GRID"))
                                db.session.commit()
                        elif current_price >= state.upper_price:
                            if execute_nobitex_order("sell", order_size, current_price):
                                add_grid_log("🔴 [GRID] SELL at upper bound.")
                                db.session.add(TradeHistory(symbol=state.symbol, trade_type="grid_sell", entry_price=current_price, exit_price=current_price, pnl_percent=0, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), bot_name="GRID"))
                                db.session.commit()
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
                    res = requests.get("https://nobitex-bot-5fs4.onrender.com/scan_arbitrage", timeout=90)
                    arb_data = res.json() if res.status_code == 200 else []
                    if not arb_data: time.sleep(60); continue
                    allocated_bal = get_allocated_balance("ARB")
                    if allocated_bal < MIN_TRADE_USDT: time.sleep(60); continue
                    if not state.in_position:
                        opp = arb_data[0]
                        order_size = (allocated_bal / opp['nobitex_price']) * 0.5
                        if opp['spread'] >= 2.5:
                            if execute_nobitex_order("sell", order_size, opp['nobitex_price'], is_margin=True):
                                state.in_position, state.position_type, state.symbol, state.entry_spread, state.entry_nobitex_price, state.stop_loss_price = True, "short", opp['symbol'], opp['spread'], opp['nobitex_price'], opp['nobitex_price'] * 1.05
                                db.session.commit()
                        elif opp['spread'] <= -2.5:
                            if execute_nobitex_order("buy", order_size, opp['nobitex_price'], is_margin=True):
                                state.in_position, state.position_type, state.symbol, state.entry_spread, state.entry_nobitex_price, state.stop_loss_price = True, "long", opp['symbol'], opp['spread'], opp['nobitex_price'], opp['nobitex_price'] * 0.95
                                db.session.commit()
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

# ================= API Routes =================
@app.route('/status', methods=['GET'])
def get_status():
    state = get_state()
    return jsonify({"is_active": state.is_active, "in_position": state.in_position, "position_type": state.position_type, "entry_price": state.entry_price, "stop_loss": state.stop_loss, "take_profit": state.take_profit, "position_size": state.position_size, "active_symbol": state.active_symbol, "active_strategy": state.active_strategy, "daily_pnl": round(state.daily_pnl_percent, 2), "consecutive_losses": state.consecutive_losses, "logs": state.logs.split('\n') if state.logs else []})

@app.route('/wallet_balance', methods=['GET'])
def wallet_balance():
    return jsonify({"usdt_balance": get_account_balance(force_update=True)})

@app.route('/wallet_details', methods=['GET'])
def wallet_details():
    result = {"spot": {"usdt": 0.0, "irt": 0.0}, "margin": {"usdt": 0.0, "irt": 0.0}}
    if TEST_MODE or not NOBITEX_API_KEY or not NOBITEX_SECRET_KEY:
        return jsonify(result)
    path = "/users/wallets/list"
    body_str = json.dumps({}, separators=(',', ':'))
    headers = get_nobitex_headers("POST", path, body_str)
    if not headers:
        return jsonify(result)
    try:
        res = requests.post(f"https://apiv2.nobitex.ir{path}", headers=headers, data=body_str, timeout=10)
        if res.status_code == 200 and res.json().get('status') == 'ok':
            for wallet in res.json().get('wallets', []):
                curr = str(wallet.get('currency', '')).lower()
                w_type = str(wallet.get('type', '')).lower()
                bal = float(wallet.get('activeBalance', 0.0)) or float(wallet.get('balance', 0.0))
                if curr == 'usdt':
                    if w_type == 'margin': result['margin']['usdt'] += bal
                    else: result['spot']['usdt'] += bal
                elif curr in ['rls', 'irt']:
                    if w_type == 'margin': result['margin']['irt'] += bal
                    else: result['spot']['irt'] += bal
    except Exception as e:
        print(f"Wallet details error: {e}", flush=True)
    return jsonify(result)

@app.route('/toggle', methods=['POST'])
def toggle_bot():
    state = get_state()
    if state.daily_pnl_percent <= DAILY_DRAWDOWN_LIMIT and not state.is_active:
        return jsonify({"status": "error", "message": "ترمز روزانه فعال است!"}), 400
    state.is_active = not state.is_active
    db.session.commit()
    add_log("User toggled bot.")
    return jsonify({"status": "success", "is_active": state.is_active})

@app.route('/global_stop', methods=['POST'])
def global_stop():
    get_state().is_active = False
    GridState.query.first().is_active = False
    ArbBotState.query.first().is_active = False
    db.session.commit()
    return jsonify({"status": "success", "message": "همه ربات‌ها خاموش شدند."})

@app.route('/reset_breaker', methods=['POST'])
def reset_breaker():
    state = get_state()
    state.consecutive_losses = 0
    state.daily_pnl_percent = 0.0
    db.session.commit()
    return jsonify({"status": "success", "message": "ریست شد."})

@app.route('/set_symbol', methods=['POST'])
def set_symbol():
    state = get_state()
    if state.in_position: return jsonify({"status": "error", "message": "پوزیشن باز است!"}), 400
    state.active_symbol = request.json['symbol']
    db.session.commit()
    return jsonify({"status": "success"})

@app.route('/set_strategy', methods=['POST'])
def set_strategy():
    state = get_state()
    if state.in_position: return jsonify({"status": "error", "message": "پوزیشن باز است!"}), 400
    state.active_strategy = request.json['strategy']
    db.session.commit()
    return jsonify({"status": "success"})

@app.route('/close_position', methods=['POST'])
def close_position():
    state = get_state()
    if state.in_position and execute_nobitex_order("sell" if state.position_type == "long" else "buy", state.position_size, 0):
        state.in_position = False
        state.partial_tp_hit = False
        db.session.commit()
        return jsonify({"status": "success", "message": "بسته شد."})
    return jsonify({"status": "error", "message": "خطا."}), 400

@app.route('/grid/status', methods=['GET'])
def grid_status():
    state = GridState.query.first()
    return jsonify({"is_active": state.is_active, "symbol": state.symbol, "upper_price": state.upper_price, "lower_price": state.lower_price, "grid_count": state.grid_count, "logs": state.logs.split('\n') if state.logs else []})

@app.route('/grid/toggle', methods=['POST'])
def grid_toggle():
    state = GridState.query.first()
    state.is_active = not state.is_active
    db.session.commit()
    return jsonify({"status": "success", "is_active": state.is_active})

@app.route('/grid/set_params', methods=['POST'])
def grid_set_params():
    state = GridState.query.first()
    data = request.json
    state.upper_price, state.lower_price, state.symbol = float(data['upper']), float(data['lower']), data['symbol']
    db.session.commit()
    return jsonify({"status": "success"})

@app.route('/arb_bot/status', methods=['GET'])
def arb_bot_status():
    state = ArbBotState.query.first()
    return jsonify({"is_active": state.is_active, "symbol": state.symbol, "in_position": state.in_position, "position_type": state.position_type, "entry_spread": state.entry_spread, "logs": state.logs.split('\n') if state.logs else []})

@app.route('/arb_bot/toggle', methods=['POST'])
def arb_bot_toggle():
    state = ArbBotState.query.first()
    state.is_active = not state.is_active
    db.session.commit()
    return jsonify({"status": "success", "is_active": state.is_active})

@app.route('/dashboard_stats', methods=['GET'])
def dashboard_stats():
    state, grid, arb = get_state(), GridState.query.first(), ArbBotState.query.first()
    total_trades, winning_trades = TradeHistory.query.count(), TradeHistory.query.filter(TradeHistory.pnl_percent > 0).count()
    gross_profit = db.session.query(func.sum(TradeHistory.pnl_percent)).filter(TradeHistory.pnl_percent > 0).scalar() or 0
    gross_loss = abs(db.session.query(func.sum(TradeHistory.pnl_percent)).filter(TradeHistory.pnl_percent < 0).scalar() or 0)
    return jsonify({"ema_active": state.is_active, "grid_active": grid.is_active, "arb_active": arb.is_active, "total_trades": total_trades, "win_rate": round((winning_trades / total_trades) * 100, 1) if total_trades > 0 else 0, "net_pnl": round(gross_profit - gross_loss, 2)})

# ================= اجرای تردها =================
threads_started = False
@app.before_request
def start_background_threads():
    global threads_started
    if not threads_started:
        with app.app_context():
            db.create_all()
            if not BotState.query.first(): db.session.add(BotState()); db.session.commit()
            if not GridState.query.first(): db.session.add(GridState()); db.session.commit()
            if not ArbBotState.query.first(): db.session.add(ArbBotState()); db.session.commit()
        threading.Thread(target=bot_logic_loop, daemon=True).start()
        threading.Thread(target=grid_logic_loop, daemon=True).start()
        threading.Thread(target=arb_bot_logic_loop, daemon=True).start()
        threads_started = True

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
