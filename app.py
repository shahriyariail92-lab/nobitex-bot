import os
import time
import threading
import requests
import json
import websocket
import base64
import io
import math
from datetime import datetime, timezone
from flask import Flask, jsonify, request
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func, text
from google import genai
from google.genai import types
import groq
import PIL.Image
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
RISK_PER_TRADE_PERCENT = 0.015   # ریسک ۱.۵٪ در هر معامله (مناسب سرمایه ۵۰ دلاری)
DAILY_DRAWDOWN_LIMIT = -3.0     # توقف کل سیستم در صورت ۳٪ ضرر روزانه
FEE_PERCENT = 0.5
MAX_CONSECUTIVE_LOSSES = 3
MAX_DAILY_TRADES = 6
MIN_TRADE_USDT = 10.0           # حداقل ارزش سفارش ۱۰ دلار
ALLOW_SPOT_SHORT = False        # در بازار اسپات شورت نمی‌گیریم

EMA_ALLOCATION_PERCENT = 0.60
GRID_ALLOCATION_PERCENT = 0.20
ARB_ALLOCATION_PERCENT = 0.20

GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '').strip()
if GEMINI_API_KEY:
    gemini_client = genai.Client(api_key=GEMINI_API_KEY)
GROQ_API_KEY = os.environ.get('GROQ_API_KEY', '').strip()
if GROQ_API_KEY:
    groq_client = groq.Groq(api_key=GROQ_API_KEY)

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
if db_url_str.startswith("sqlite"):
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {'connect_args': {'timeout': 30, 'check_same_thread': False}}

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

def ensure_db_schema():
    """اطمینان از وجود ستون‌های جدید در دیتابیس‌های قدیمی SQLite"""
    try:
        if db_url_str.startswith("sqlite"):
            with db.engine.connect() as conn:
                res = conn.execute(text("PRAGMA table_info(bot_state)")).fetchall()
                cols = [row[1] for row in res]
                if cols and 'last_trade_time' not in cols:
                    conn.execute(text("ALTER TABLE bot_state ADD COLUMN last_trade_time FLOAT DEFAULT 0.0"))
                    conn.commit()
    except Exception as e:
        print(f"Schema ensure warning: {e}", flush=True)

def get_state():
    state = BotState.query.first()
    if not state:
        state = BotState()
        db.session.add(state)
        db.session.commit()
    return state

# ================= احراز هویت نوبیتکس (Ed25519) =================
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
        "User-Agent": "TraderBot/Pro-4.0.0"
    }

# ================= کش کیف پول و موجودی =================
wallet_cache = {
    "spot": {"usdt": 0.0, "irt": 0.0},
    "margin": {"usdt": 0.0, "irt": 0.0},
    "last_update": 0.0
}
wallet_lock = threading.Lock()

def fetch_wallets_from_nobitex(wallet_type="spot"):
    """دریافت لیست کیف پول از نوبیتکس برای نوع مشخص (spot یا margin)"""
    if TEST_MODE:
        return [{"currency": "usdt", "balance": "1000.0", "activeBalance": "1000.0"},
                {"currency": "rls", "balance": "500000", "activeBalance": "500000"}] if wallet_type == "spot" else []
    if not NOBITEX_API_KEY or not NOBITEX_SECRET_KEY:
        return []
    path = "/users/wallets/list"
    body_str = json.dumps({"type": wallet_type}, separators=(',', ':'))
    headers = get_nobitex_headers("POST", path, body_str)
    if not headers:
        return []
    try:
        res = requests.post(f"https://apiv2.nobitex.ir{path}", headers=headers, data=body_str, timeout=8)
        if res.status_code == 200:
            data = res.json()
            if data.get('status') == 'ok':
                return data.get('wallets', [])
        else:
            print(f"Wallet {wallet_type} HTTP {res.status_code}: {res.text[:200]}", flush=True)
    except Exception as e:
        print(f"Wallet {wallet_type} exception: {e}", flush=True)
    return []

def parse_wallets_usdt_irt(wallets, filter_type=None):
    usdt_total = 0.0
    irt_total = 0.0
    for w in wallets:
        curr = str(w.get('currency', '')).strip().lower()
        w_type = str(w.get('type', '')).strip().lower()
        if filter_type and w_type and w_type != filter_type:
            continue
        active = float(w.get('activeBalance') or 0.0)
        total = float(w.get('balance') or 0.0)
        bal = active if active > 0 else total
        if curr == 'usdt':
            usdt_total += bal
        elif curr in ('rls', 'irt'):
            irt_total += bal
    return round(usdt_total, 4), round(irt_total, 2)

def get_wallet_summary(force_update=False):
    global wallet_cache
    with wallet_lock:
        now = time.time()
        if not force_update and (now - wallet_cache["last_update"] < 25):
            return {
                "spot": dict(wallet_cache["spot"]),
                "margin": dict(wallet_cache["margin"])
            }

        spot_wallets = fetch_wallets_from_nobitex("spot")
        spot_usdt, spot_irt = parse_wallets_usdt_irt(spot_wallets, filter_type=None)

        margin_wallets = fetch_wallets_from_nobitex("margin")
        margin_usdt, margin_irt = parse_wallets_usdt_irt(margin_wallets, filter_type="margin")
        if not margin_wallets:
            # فال‌بک: بعضی اکانت‌ها در لیست کلی با type=margin برمی‌گردند
            all_wallets = fetch_wallets_from_nobitex("")
            if all_wallets:
                margin_usdt, margin_irt = parse_wallets_usdt_irt(all_wallets, filter_type="margin")

        wallet_cache["spot"] = {"usdt": spot_usdt, "irt": spot_irt}
        wallet_cache["margin"] = {"usdt": margin_usdt, "irt": margin_irt}
        wallet_cache["last_update"] = now

        print(f"✅ WALLET CACHE UPDATED | Spot USDT={spot_usdt} | Margin USDT={margin_usdt}", flush=True)
        return {"spot": dict(wallet_cache["spot"]), "margin": dict(wallet_cache["margin"])}

def get_account_balance(force_update=False):
    summary = get_wallet_summary(force_update=force_update)
    return float(summary["spot"]["usdt"])

def get_allocated_balance(bot_type):
    total_bal = get_account_balance(force_update=False)
    if bot_type == "EMA":
        return total_bal * EMA_ALLOCATION_PERCENT
    elif bot_type == "GRID":
        return total_bal * GRID_ALLOCATION_PERCENT
    elif bot_type == "ARB":
        return total_bal * ARB_ALLOCATION_PERCENT
    return 0.0

# ================= توابع کمکی و لاگ =================
def add_log(message):
    try:
        state = get_state()
        new_log = f"[{time.strftime('%H:%M:%S')}] {message}"
        state.logs = '\n'.join(([new_log] + (state.logs.split('\n') if state.logs else []))[:30])
        db.session.commit()
    except Exception:
        db.session.rollback()
    print(message, flush=True)

def add_grid_log(message):
    try:
        state = GridState.query.first()
        new_log = f"[{time.strftime('%H:%M:%S')}] {message}"
        state.logs = '\n'.join(([new_log] + (state.logs.split('\n') if state.logs else []))[:30])
        db.session.commit()
    except Exception:
        db.session.rollback()

def add_arb_log(message):
    try:
        state = ArbBotState.query.first()
        new_log = f"[{time.strftime('%H:%M:%S')}] {message}"
        state.logs = '\n'.join(([new_log] + (state.logs.split('\n') if state.logs else []))[:30])
        db.session.commit()
    except Exception:
        db.session.rollback()

def send_bale_notification(message):
    if not BALE_BOT_TOKEN or not BALE_CHAT_ID:
        return
    try:
        requests.post(
            f"https://tapi.bale.ai/bot{BALE_BOT_TOKEN}/sendMessage",
            json={"chat_id": BALE_CHAT_ID, "text": message},
            timeout=8
        )
    except Exception:
        pass

# ================= اجرای سفارش در نوبیتکس =================
def execute_nobitex_order(order_type, amount, price=0, is_margin=False):
    state = get_state()
    base_currency = state.active_symbol.replace("USDT", "").lower().replace("_", "-")
    amount = float(amount)
    if amount <= 0:
        return False

    # بررسی حداقل ارزش سفارش
    ref_price = price if price > 0 else 1.0
    if price > 0 and (amount * ref_price) < MIN_TRADE_USDT:
        add_log(f"⚠️ Order ignored: value ${round(amount * ref_price, 2)} < min ${MIN_TRADE_USDT}.")
        return False

    if TEST_MODE:
        add_log(f"🧪 [TEST] {order_type.upper()} {amount} {base_currency.upper()} @ {price}")
        return True
    if not NOBITEX_API_KEY or not NOBITEX_SECRET_KEY:
        add_log("❌ کلید API نوبیتکس موجود نیست.")
        return False

    path = "/margin/orders/add" if is_margin else "/market/orders/add"
    payload = {
        "type": order_type,
        "srcCurrency": base_currency,
        "dstCurrency": "usdt",
        "amount": str(round(amount, 8))
    }

    # سفارش Limit تهاجمی برای تضمین پر شدن (اجتناب از خطای پارامترهای Market)
    if price > 0:
        if order_type == "buy":
            limit_price = round(price * 1.003, 8)  # 0.3% بالاتر برای خرید فوری
        else:
            limit_price = round(price * 0.997, 8)  # 0.3% پایین‌تر برای فروش فوری
        payload["price"] = str(limit_price)
        payload["execution"] = "limit"
    else:
        payload["execution"] = "market"

    body_str = json.dumps(payload, separators=(',', ':'))
    headers = get_nobitex_headers("POST", path, body_str)
    if not headers:
        return False

    try:
        res = requests.post(f"https://apiv2.nobitex.ir{path}", headers=headers, data=body_str, timeout=12)
        data = res.json() if res.headers.get('content-type', '').startswith('application/json') else {}
        if data.get('status') == 'ok':
            add_log(f"✅ سفارش {order_type.upper()} ثبت شد | ID: {data.get('order', {}).get('id', '-')}")
            get_wallet_summary(force_update=True)
            return True
        else:
            add_log(f"❌ خطای نوبیتکس: {res.text[:200]}")
            return False
    except Exception as e:
        add_log(f"❌ خطای ارتباط سفارش: {e}")
        return False

# ================= داده‌های بازار و اندیکاتورها =================
live_prices = {}

def on_ws_message(ws, message):
    try:
        data = json.loads(message)
        if "push" in data and "pub" in data["push"]:
            pub = data["push"]["pub"]
            if "data" in pub:
                ticker = pub["data"]
                symbol = ticker.get("symbol")
                price = float(ticker.get("lastTradePrice") or ticker.get("bestAskPrice") or 0)
                if symbol and price > 0:
                    live_prices[symbol] = price
    except Exception:
        pass

def on_ws_close(ws, close_status_code, close_msg):
    time.sleep(5)
    start_ws()

def on_ws_open(ws):
    ws.send(json.dumps({"id": 1, "connect": {}}))
    symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ARBUSDT", "AVAXUSDT"]
    for i, sym in enumerate(symbols):
        ws.send(json.dumps({"id": i + 2, "subscribe": {"channel": f"public:ticker-{sym}"}}))

def start_ws():
    ws = websocket.WebSocketApp(
        "wss://ws.nobitex.ir/connection/websocket",
        on_open=on_ws_open,
        on_message=on_ws_message,
        on_close=on_ws_close
    )
    ws.run_forever()

def get_ohlc_data(symbol, resolution=60, limit=50):
    end_time = int(time.time())
    start_time = end_time - (limit * resolution * 60)
    url = f"https://apiv2.nobitex.ir/market/udf/history?symbol={symbol}&resolution={resolution}&from={start_time}&to={end_time}"
    try:
        res = requests.get(url, timeout=8)
        if res.status_code == 200 and res.json().get('s') == 'ok':
            data = res.json()
            return {
                "open": data['o'], "high": data['h'], "low": data['l'],
                "close": data['c'], "volume": data['v']
            }
    except Exception:
        pass
    return None

def check_market_crash():
    btc_15m = get_ohlc_data("BTCUSDT", 15, 3)
    if btc_15m and len(btc_15m['close']) >= 3:
        drop_pct = ((btc_15m['close'][-1] - btc_15m['close'][-2]) / btc_15m['close'][-2]) * 100
        if drop_pct < -2.5:
            return True
    return False

def calculate_ema(prices, period):
    if len(prices) < period:
        return None
    multiplier = 2 / (period + 1)
    ema = sum(prices[:period]) / period
    for price in prices[period:]:
        ema = (price - ema) * multiplier + ema
    return ema

def calculate_supertrend(high, low, close, period=10, multiplier=3):
    if len(close) < period + 1:
        return None
    tr_list = [
        max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
        for i in range(1, len(close))
    ]
    if len(tr_list) < period:
        return None
    atr = sum(tr_list[-period:]) / period
    hl2 = (high[-1] + low[-1]) / 2
    return 1 if close[-1] > (hl2 - (multiplier * atr)) else -1

def calculate_atr(highs, lows, closes, period=14):
    if len(closes) < period + 1:
        return None
    tr_list = [
        max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        for i in range(1, len(closes))
    ]
    return sum(tr_list[-period:]) / period

def calculate_adx(highs, lows, closes, period=14):
    if len(closes) < period * 2:
        return 0
    tr_list, plus_dm, minus_dm = [], [], []
    for i in range(1, len(closes)):
        tr_list.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))
        up, down = highs[i] - highs[i - 1], lows[i - 1] - lows[i]
        plus_dm.append(up if (up > down and up > 0) else 0)
        minus_dm.append(down if (down > up and down > 0) else 0)
    atr = sum(tr_list[-period:]) / period
    if atr == 0:
        return 0
    plus_di = (sum(plus_dm[-period:]) / period) / atr * 100
    minus_di = (sum(minus_dm[-period:]) / period) / atr * 100
    return abs(plus_di - minus_di) / (plus_di + minus_di) * 100 if (plus_di + minus_di) > 0 else 0

def calculate_rsi(closes, period=14):
    if len(closes) < period + 1:
        return 50.0
    gains = [closes[i] - closes[i - 1] if closes[i] > closes[i - 1] else 0 for i in range(1, len(closes))]
    losses = [abs(closes[i] - closes[i - 1]) if closes[i] < closes[i - 1] else 0 for i in range(1, len(closes))]
    avg_gain = sum(gains[-period:]) / period
    avg_loss = sum(losses[-period:]) / period
    if avg_loss == 0:
        return 100.0
    return 100 - (100 / (1 + (avg_gain / avg_loss)))

def get_mtf_trend(symbol):
    try:
        ohlc_1d = get_ohlc_data(symbol, 1440, 50)
        ohlc_4h = get_ohlc_data(symbol, 240, 50)
        if not ohlc_1d or not ohlc_4h:
            return "neutral"
        c1, c4 = ohlc_1d['close'][-1], ohlc_4h['close'][-1]
        e50_1d = calculate_ema(ohlc_1d['close'], 50)
        e21_4h = calculate_ema(ohlc_4h['close'], 21)
        e50_4h = calculate_ema(ohlc_4h['close'], 50)
        if e50_1d and c1 > e50_1d and e21_4h and e50_4h and e21_4h > e50_4h and c4 > e50_4h:
            return "bullish"
        elif e50_1d and c1 < e50_1d and e21_4h and e50_4h and e21_4h < e50_4h and c4 < e50_4h:
            return "bearish"
    except Exception:
        pass
    return "neutral"

def get_nobitex_movers():
    try:
        res = requests.get("https://apiv2.nobitex.ir/market/stats", timeout=8)
        data = res.json().get('stats', {})
        usdt_pairs = []
        for sym, info in data.items():
            if sym.endswith('-usdt'):
                try:
                    latest = float(info.get('latest') or 0)
                    day_change = float(info.get('dayChange') or 0)
                    volume_usdt = float(info.get('volumeDst') or 0)
                    if latest > 0 and volume_usdt > 30000:
                        usdt_pairs.append({
                            "symbol": sym.replace("-usdt", "").upper(),
                            "price": latest,
                            "change": day_change,
                            "volume": volume_usdt
                        })
                except Exception:
                    continue
        usdt_pairs.sort(key=lambda x: x['change'], reverse=True)
        return {"gainers": usdt_pairs[:5], "losers": list(reversed(usdt_pairs[-5:]))}
    except Exception as e:
        print(f"Movers error: {e}", flush=True)
        return {"gainers": [], "losers": []}

def perform_pump_dump_scan():
    symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT"]
    results = []
    for sym in symbols:
        try:
            ohlc = get_ohlc_data(sym, 15, 35)
            if not ohlc or len(ohlc['close']) < 25:
                continue
            closes = ohlc['close'][:-1]
            volumes = ohlc['volume'][:-1]
            opens = ohlc['open'][:-1]
            current_price = live_prices.get(sym, ohlc['close'][-1])
            current_open = opens[-1]
            current_vol = volumes[-1]
            avg_vol = sum(volumes[-20:]) / 20 if sum(volumes[-20:]) > 0 else 1
            vol_ratio = current_vol / avg_vol if avg_vol > 0 else 1
            sma20 = sum(closes[-20:]) / 20
            std_dev = (sum((x - sma20) ** 2 for x in closes[-20:]) / 20) ** 0.5
            bb_width = ((sma20 + 2 * std_dev) - (sma20 - 2 * std_dev)) / sma20 * 100 if sma20 > 0 else 0
            rsi = calculate_rsi(closes)
            ohlc_1h = get_ohlc_data(sym, 60, 30)
            is_1h_downtrend = False
            if ohlc_1h:
                e9 = calculate_ema(ohlc_1h['close'], 9)
                e21 = calculate_ema(ohlc_1h['close'], 21)
                if e9 and e21 and e9 < e21:
                    is_1h_downtrend = True
            status, color, score = "عادی", "#64748B", 0
            if bb_width < 3.0:
                status, color = "در حال جمع شدن انرژی (فشردگی)", "#F59E0B"
                score = max(50, int(85 - bb_width * 10))
            if vol_ratio > 2.0:
                if rsi > 65 and current_price < current_open:
                    status, color = "هشدار دامپ (فروش نهنگ)", "#EF4444"
                    score = min(100, int(70 + vol_ratio * 5 + (rsi - 65)))
                elif rsi < 35 and current_price > current_open and not is_1h_downtrend:
                    status, color = "احتمال پامپ (خرید نهنگ)", "#10B981"
                    score = min(100, int(70 + vol_ratio *5 + (35 - rsi)))
                elif rsi < 35 and (current_price < current_open or is_1h_downtrend):
                    status, color, score = "ادامه روند نزولی", "#F97316", 50
            results.append({
                "symbol": sym.replace("USDT", ""),
                "price": current_price,
                "vol_ratio": round(vol_ratio, 2),
                "bb_width": round(bb_width, 2),
                "rsi": round(rsi, 2),
                "status": status,
                "score": score,
                "color": color
            })
        except Exception:
            pass
    return results

def get_arbitrage_data():
    try:
        res = requests.get("https://nobitex-bot-5fs4.onrender.com/scan_arbitrage", timeout=25)
        if res.status_code == 200:
            return res.json()
    except Exception:
        pass
    return []

def get_binance_scan():
    try:
        res = requests.get("https://nobitex-bot-5fs4.onrender.com/scan_binance", timeout=25)
        if res.status_code == 200:
            return res.json()
    except Exception:
        pass
    return {"gainers": [], "losers": []}

# ================= منطق ربات EMA + Movers Hunter =================
def bot_logic_loop():
    last_movers_time = 0
    movers_cache = {"gainers": [], "losers": []}
    last_log_time = 0
    while True:
        with app.app_context():
            try:
                state = get_state()
                today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                if state.last_reset_date != today_str:
                    state.daily_pnl_percent = 0.0
                    state.consecutive_losses = 0
                    state.daily_trades_count = 0
                    state.last_reset_date = today_str
                    db.session.commit()
                    add_log("Daily PnL Reset.")

                if state.daily_pnl_percent <= DAILY_DRAWDOWN_LIMIT or state.consecutive_losses >= MAX_CONSECUTIVE_LOSSES:
                    if state.is_active:
                        state.is_active = False
                        db.session.commit()
                        add_log("🚨 GLOBAL CIRCUIT BREAKER! EMA bot stopped.")
                        send_bale_notification("🚨 ترمز اضطراری فعال شد.")

                if not state.is_active:
                    time.sleep(5)
                    continue

                if state.daily_trades_count >= MAX_DAILY_TRADES:
                    time.sleep(30)
                    continue

                if time.time() - state.last_trade_time < 600 and state.consecutive_losses > 0:
                    time.sleep(10)
                    continue

                # ۱. استراتژی شکارچی بازار
                if state.active_strategy == "movers_hunter" and not state.in_position:
                    if check_market_crash():
                        if time.time() - last_log_time > 60:
                            add_log("🛑 Market crash detected. Skipping Movers Hunter.")
                            last_log_time = time.time()
                        time.sleep(15)
                        continue

                    if time.time() - last_movers_time > 180:
                        movers_cache = get_nobitex_movers()
                        last_movers_time = time.time()

                    best_target = None
                    selected_ohlc = None

                    def analyze_target(sym, is_gainer):
                        try:
                            ohlc = get_ohlc_data(sym, 15, 50)
                            if not ohlc or len(ohlc['close']) < 30:
                                return None
                            closes, volumes = ohlc['close'], ohlc['volume']
                            current_price = live_prices.get(sym, closes[-1])
                            rsi = calculate_rsi(closes)
                            ema9 = calculate_ema(closes, 9)
                            ema21 = calculate_ema(closes, 21)
                            avg_vol = sum(volumes[-20:]) / 20 if sum(volumes[-20:]) > 0 else 1
                            vol_ratio = volumes[-1] / avg_vol if avg_vol > 0 else 1
                            if is_gainer:
                                if 40 < rsi < 58 and ema21 and ema9 and current_price > ema21 and current_price > ema9 and vol_ratio > 1.1:
                                    return {"rsi": rsi, "price": current_price, "ohlc": ohlc, "reason": "Pullback Uptrend"}
                            else:
                                if rsi < 35 and ema9 and closes[-1] > ema9 and closes[-2] <= ema9 and vol_ratio > 1.3:
                                    return {"rsi": rsi, "price": current_price, "ohlc": ohlc, "reason": "Reversal Confirmed"}
                        except Exception:
                            return None

                    for gainer in movers_cache.get("gainers", []):
                        sym = f"{gainer['symbol']}USDT"
                        analysis = analyze_target(sym, True)
                        if analysis:
                            best_target, selected_ohlc = sym, analysis["ohlc"]
                            add_log(f"🚀 Movers Hunter: {analysis['reason']} on {sym} (RSI: {round(analysis['rsi'], 2)})")
                            break

                    if not best_target:
                        for loser in movers_cache.get("losers", []):
                            sym = f"{loser['symbol']}USDT"
                            analysis = analyze_target(sym, False)
                            if analysis:
                                best_target, selected_ohlc = sym, analysis["ohlc"]
                                add_log(f"🎯 Movers Hunter: {analysis['reason']} on {sym} (RSI: {round(analysis['rsi'], 2)})")
                                break

                    if best_target and selected_ohlc:
                        current_price = live_prices.get(best_target, selected_ohlc['close'][-1])
                        balance = get_allocated_balance("EMA")
                        atr = calculate_atr(selected_ohlc['high'], selected_ohlc['low'], selected_ohlc['close'], 14)
                        if atr and balance >= MIN_TRADE_USDT:
                            sl_price = current_price - (atr * 2.5)
                            risk_amount = balance * RISK_PER_TRADE_PERCENT
                            size = risk_amount / abs(current_price - sl_price) if abs(current_price - sl_price) > 0 else 0
                            size = math.floor(size * 1e6) / 1e6
                            if size * current_price >= MIN_TRADE_USDT and execute_nobitex_order("buy", size, current_price):
                                state.active_symbol = best_target
                                state.in_position = True
                                state.position_type = "long"
                                state.entry_price = current_price
                                state.stop_loss = sl_price
                                state.take_profit = current_price + (atr * 3.0)
                                state.position_size = size
                                state.daily_trades_count += 1
                                state.partial_tp_hit = False
                                db.session.commit()
                                send_bale_notification(f"🚀 Movers LONG {best_target} باز شد.")
                        elif time.time() - last_log_time > 60:
                            add_log(f"⏸ Movers signal on {best_target} but balance/size insufficient (Bal: ${round(balance, 2)}).")
                            last_log_time = time.time()

                    time.sleep(5)
                    continue

                # ۲. استراتژی روندی روی نماد فعال
                current_symbol = state.active_symbol
                ohlc = get_ohlc_data(current_symbol, 60, 60)
                if not ohlc or len(ohlc['close']) < 30:
                    time.sleep(5)
                    continue

                closes = ohlc['close']
                highs = ohlc['high']
                lows = ohlc['low']
                current_price = live_prices.get(current_symbol, closes[-1])

                if not state.in_position:
                    if check_market_crash():
                        if time.time() - last_log_time > 60:
                            add_log("🛑 Market crash filter active.")
                            last_log_time = time.time()
                        time.sleep(10)
                        continue

                    atr = calculate_atr(highs, lows, closes, 14)
                    adx = calculate_adx(highs, lows, closes, 14)

                    if adx < 20:
                        if time.time() - last_log_time > 60:
                            add_log(f"⏸ {current_symbol} ADX weak ({adx:.1f} < 20). Waiting for trend.")
                            last_log_time = time.time()
                        time.sleep(10)
                        continue

                    signal = None
                    strategy = state.active_strategy
                    if strategy == "ema":
                        ema9 = calculate_ema(closes, 9)
                        ema21 = calculate_ema(closes, 21)
                        st = calculate_supertrend(highs, lows, closes)
                        if ema9 and ema21 and st:
                            if ema9 > ema21 and st == 1:
                                signal = "long"
                            elif ema9 < ema21 and st == -1:
                                signal = "short"
                    elif strategy == "macd":
                        e12 = calculate_ema(closes, 12)
                        e26 = calculate_ema(closes, 26)
                        if e12 and e26:
                            macd = e12 - e26
                            signal_line = macd * 0.9
                            signal = "long" if macd > signal_line else "short"
                    elif strategy == "dip_hunter":
                        rsi = calculate_rsi(closes)
                        if rsi < 32:
                            signal = "long"

                    if signal == "short" and not ALLOW_SPOT_SHORT and not state.in_position:
                        if time.time() - last_log_time > 60:
                            add_log(f"⏸ Short signal ignored on {current_symbol} (Spot mode).")
                            last_log_time = time.time()
                        signal = None

                    if signal and atr:
                        mtf = get_mtf_trend(current_symbol)
                        if (signal == "long" and "bearish" in mtf) or (signal == "short" and "bullish" in mtf):
                            if time.time() - last_log_time > 60:
                                add_log(f"⏸ MTF {mtf} rejects {signal.upper()} on {current_symbol}.")
                                last_log_time = time.time()
                            time.sleep(10)
                            continue

                        balance = get_allocated_balance("EMA")
                        if balance < MIN_TRADE_USDT:
                            if time.time() - last_log_time > 60:
                                add_log(f"❌ موجودی کافی نیست (${round(balance, 2)} < ${MIN_TRADE_USDT}).")
                                last_log_time = time.time()
                            time.sleep(20)
                            continue

                        if signal == "long":
                            sl_price = current_price - (atr * 2.2)
                            risk_amt = balance * RISK_PER_TRADE_PERCENT
                            size = risk_amt / abs(current_price - sl_price) if abs(current_price - sl_price) > 0 else 0
                            size = math.floor(size * 1e6) / 1e6
                            if size * current_price >= MIN_TRADE_USDT and execute_nobitex_order("buy", size, current_price):
                                state.in_position = True
                                state.position_type = "long"
                                state.entry_price = current_price
                                state.stop_loss = sl_price
                                state.take_profit = current_price + (atr * 3.0)
                                state.position_size = size
                                state.daily_trades_count += 1
                                state.partial_tp_hit = False
                                db.session.commit()
                                send_bale_notification(f"LONG {current_symbol} باز شد | Entry: {round(current_price, 4)}")
                        elif signal == "short" and ALLOW_SPOT_SHORT:
                            sl_price = current_price + (atr * 2.2)
                            risk_amt = balance * RISK_PER_TRADE_PERCENT
                            size = risk_amt / abs(sl_price - current_price) if abs(sl_price - current_price) > 0 else 0
                            size = math.floor(size * 1e6) / 1e6
                            if size * current_price >= MIN_TRADE_USDT and execute_nobitex_order("sell", size, current_price):
                                state.in_position = True
                                state.position_type = "short"
                                state.entry_price = current_price
                                state.stop_loss = sl_price
                                state.take_profit = current_price - (atr * 3.0)
                                state.position_size = size
                                state.daily_trades_count += 1
                                state.partial_tp_hit = False
                                db.session.commit()
                                send_bale_notification(f"SHORT {current_symbol} باز شد.")
                    else:
                        if time.time() - last_log_time > 60:
                            add_log(f"🔎 Analyzing {current_symbol}... Waiting for signal.")
                            last_log_time = time.time()

                else:
                    # مدیریت پوزیشن باز (حد ضرر، حد سود پله‌ای، تریلینگ استاپ)
                    atr = calculate_atr(highs, lows, closes, 14) or (current_price * 0.01)
                    if state.position_type == "long":
                        # حد سود اول: فروش ۵۰٪ و انتقال حد ضرر به نقطه ورود
                        if current_price >= state.take_profit and not state.partial_tp_hit:
                            half_size = math.floor((state.position_size / 2) * 1e6) / 1e6
                            if half_size * current_price >= 5.0 and execute_nobitex_order("sell", half_size, current_price):
                                state.position_size -= half_size
                                state.stop_loss = state.entry_price
                                state.partial_tp_hit = True
                                state.take_profit = current_price + (atr * 3.0)
                                db.session.commit()
                                add_log("💰 PARTIAL TP: 50% sold, SL moved to breakeven.")
                                send_bale_notification(f"💰 سود پله‌ای: ۵۰٪ از {current_symbol} فروخته شد.")

                        # تریلینگ استاپ
                        if current_price > state.entry_price + (atr * 1.5):
                            new_sl = current_price - (atr * 2.2)
                            if new_sl > state.stop_loss:
                                state.stop_loss = new_sl
                                db.session.commit()

                        # فعال شدن حد ضرر
                        if current_price <= state.stop_loss:
                            if execute_nobitex_order("sell", state.position_size, current_price):
                                raw_pnl = ((current_price - state.entry_price) / state.entry_price) * 100
                                pnl = raw_pnl - FEE_PERCENT
                                db.session.add(TradeHistory(
                                    symbol=current_symbol, trade_type="long",
                                    entry_price=state.entry_price, exit_price=current_price,
                                    pnl_percent=pnl, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                                    bot_name="EMA"
                                ))
                                state.in_position = False
                                state.partial_tp_hit = False
                                state.daily_pnl_percent += pnl
                                if pnl < 0:
                                    state.consecutive_losses += 1
                                    state.last_trade_time = time.time()
                                else:
                                    state.consecutive_losses = 0
                                db.session.commit()
                                add_log(f"🔴 پوزیشن بسته شد | PnL: {round(pnl, 2)}%")
                                send_bale_notification(f"پوزیشن {current_symbol} بسته شد | PnL: {round(pnl, 2)}%")
            except Exception as e:
                add_log(f"Loop Error: {e}")
                db.session.rollback()
        time.sleep(3)

# ================= ربات گرید =================
def grid_logic_loop():
    time.sleep(10)
    while True:
        with app.app_context():
            try:
                state = GridState.query.first()
                if state and state.is_active and state.upper_price > 0 and state.lower_price > 0:
                    ohlc = get_ohlc_data(state.symbol, 5, 2)
                    if ohlc and ohlc['close']:
                        current_price = live_prices.get(state.symbol, ohlc['close'][-1])
                        hard_sl = state.lower_price * 0.95
                        if current_price <= hard_sl:
                            add_grid_log("🚨 HARD STOP LOSS HIT! Stopping Grid.")
                            state.is_active = False
                            db.session.commit()
                            send_bale_notification("🚨 ربات گرید متوقف شد (ریزش شدید).")
                            continue
                        allocated = get_allocated_balance("GRID")
                        if allocated < MIN_TRADE_USDT:
                            time.sleep(20)
                            continue
                        order_size = (allocated * 0.15) / current_price
                        if current_price <= state.lower_price:
                            if execute_nobitex_order("buy", order_size, current_price):
                                add_grid_log(f"🟢 GRID BUY at {round(current_price, 4)}")
                                db.session.add(TradeHistory(
                                    symbol=state.symbol, trade_type="grid_buy",
                                    entry_price=current_price, exit_price=current_price,
                                    pnl_percent=0, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                                    bot_name="GRID"
                                ))
                                db.session.commit()
                        elif current_price >= state.upper_price:
                            if execute_nobitex_order("sell", order_size, current_price):
                                add_grid_log(f"🔴 GRID SELL at {round(current_price, 4)}")
                                db.session.add(TradeHistory(
                                    symbol=state.symbol, trade_type="grid_sell",
                                    entry_price=current_price, exit_price=current_price,
                                    pnl_percent=0, date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                                    bot_name="GRID"
                                ))
                                db.session.commit()
            except Exception as e:
                print(f"Grid error: {e}", flush=True)
                db.session.rollback()
        time.sleep(5)

# ================= ربات آربیتراژ =================
def arb_bot_logic_loop():
    time.sleep(20)
    while True:
        with app.app_context():
            try:
                state = ArbBotState.query.first()
                if state and state.is_active:
                    arb_data = get_arbitrage_data()
                    if not arb_data:
                        time.sleep(60)
                        continue
                    allocated = get_allocated_balance("ARB")
                    if allocated < MIN_TRADE_USDT:
                        time.sleep(60)
                        continue
                    if not state.in_position:
                        opp = arb_data[0]
                        order_size = (allocated * 0.5) / opp['nobitex_price']
                        if opp['spread'] >= 2.5:
                            if execute_nobitex_order("sell", order_size, opp['nobitex_price'], is_margin=True):
                                state.in_position = True
                                state.position_type = "short"
                                state.symbol = opp['symbol']
                                state.entry_spread = opp['spread']
                                state.entry_nobitex_price = opp['nobitex_price']
                                state.stop_loss_price = opp['nobitex_price'] * 1.05
                                db.session.commit()
                        elif opp['spread'] <= -2.5:
                            if execute_nobitex_order("buy", order_size, opp['nobitex_price'], is_margin=True):
                                state.in_position = True
                                state.position_type = "long"
                                state.symbol = opp['symbol']
                                state.entry_spread = opp['spread']
                                state.entry_nobitex_price = opp['nobitex_price']
                                state.stop_loss_price = opp['nobitex_price'] * 0.95
                                db.session.commit()
            except Exception as e:
                print(f"Arb error: {e}", flush=True)
                db.session.rollback()
        time.sleep(30)

# ================= اسکنر و هشدار خودکار =================
last_alerts = {}
def pump_dump_auto_loop():
    time.sleep(20)
    while True:
        try:
            results = perform_pump_dump_scan()
            now = time.time()
            for item in results:
                if item['score'] >= 85:
                    sym = item['symbol']
                    if sym not in last_alerts or (now - last_alerts[sym] > 14400):
                        msg = f"رادار پامپ/دامپ: {item['status']} برای {sym} | قیمت: {round(item['price'], 4)} | احتمال: {item['score']}%"
                        send_bale_notification(msg)
                        last_alerts[sym] = now
        except Exception:
            pass
        time.sleep(300)

last_arb_alerts = {}
def arbitrage_alert_loop():
    time.sleep(15)
    while True:
        try:
            results = get_arbitrage_data()
            now = time.time()
            for item in results:
                if abs(item.get('spread', 0)) >= 2.0:
                    sym = item['symbol']
                    if sym not in last_arb_alerts or (now - last_arb_alerts[sym] > 7200):
                        msg = f"🚨 فرصت آربیتراژ: {sym} | اختلاف: {item['spread']}% | نوبیتکس: ${item['nobitex_price']}"
                        send_bale_notification(msg)
                        last_arb_alerts[sym] = now
        except Exception:
            pass
        time.sleep(600)

last_report_date = ""
def daily_report_loop():
    global last_report_date
    time.sleep(30)
    while True:
        try:
            now_dt = datetime.now()
            today_str = now_dt.strftime("%Y-%m-%d")
            if now_dt.strftime("%H:%M") == "23:59" and last_report_date != today_str:
                with app.app_context():
                    state = get_state()
                    grid = GridState.query.first()
                    arb = ArbBotState.query.first()
                    total = TradeHistory.query.count()
                    wins = TradeHistory.query.filter(TradeHistory.pnl_percent > 0).count()
                    wr = round(wins / total * 100, 1) if total else 0
                    msg = (
                        f"📊 گزارش روزانه ({today_str})\n"
                        f"EMA: {'فعال' if state.is_active else 'خاموش'} | پوزیشن: {'باز' if state.in_position else 'بسته'}\n"
                        f"گرید: {'فعال' if grid.is_active else 'خاموش'} | آربیتراژ: {'فعال' if arb.is_active else 'خاموش'}\n"
                        f"کل معاملات: {total} | نرخ برد: {wr}% | PnL امروز: {round(state.daily_pnl_percent, 2)}%"
                    )
                    send_bale_notification(msg)
                    last_report_date = today_str
        except Exception:
            pass
        time.sleep(60)

# ================= API Routes =================
@app.route('/status', methods=['GET'])
def get_status():
    state = get_state()
    return jsonify({
        "is_active": state.is_active,
        "in_position": state.in_position,
        "position_type": state.position_type,
        "entry_price": state.entry_price,
        "stop_loss": state.stop_loss,
        "take_profit": state.take_profit,
        "position_size": state.position_size,
        "active_symbol": state.active_symbol,
        "active_strategy": state.active_strategy,
        "daily_pnl": round(state.daily_pnl_percent, 2),
        "consecutive_losses": state.consecutive_losses,
        "logs": state.logs.split('\n') if state.logs else []
    })

@app.route('/wallet_balance', methods=['GET'])
def wallet_balance():
    summary = get_wallet_summary(force_update=False)
    return jsonify({
        "usdt_balance": summary["spot"]["usdt"],
        "spot_usdt": summary["spot"]["usdt"],
        "margin_usdt": summary["margin"]["usdt"]
    })

@app.route('/wallet_details', methods=['GET'])
def wallet_details():
    force = request.args.get('force', '0') == '1'
    summary = get_wallet_summary(force_update=force)
    return jsonify({
        "spot": summary["spot"],
        "margin": summary["margin"],
        "status": "ok"
    })

@app.route('/journal', methods=['GET'])
def get_journal():
    page = int(request.args.get('page', 1))
    bot_filter = request.args.get('bot', 'ALL')
    q = TradeHistory.query if bot_filter == 'ALL' else TradeHistory.query.filter(TradeHistory.bot_name == bot_filter)
    gross_profit = q.filter(TradeHistory.pnl_percent > 0).with_entities(func.sum(TradeHistory.pnl_percent)).scalar() or 0
    gross_loss = abs(q.filter(TradeHistory.pnl_percent < 0).with_entities(func.sum(TradeHistory.pnl_percent)).scalar() or 0)
    total_trades = q.count()
    winning_trades = q.filter(TradeHistory.pnl_percent > 0).count()
    trades_page = q.order_by(TradeHistory.id.desc()).paginate(page=page, per_page=20, error_out=False)
    return jsonify({
        "trades": [
            {
                "symbol": t.symbol, "type": t.trade_type,
                "entry": str(t.entry_price), "exit": str(t.exit_price),
                "pnl": round(t.pnl_percent, 2), "date": t.date, "bot_name": t.bot_name
            } for t in trades_page.items
        ],
        "stats": {
            "profit_factor": round(gross_profit / gross_loss, 2) if gross_loss > 0 else 0,
            "win_rate": round((winning_trades / total_trades) * 100, 2) if total_trades > 0 else 0,
            "total_trades": total_trades
        },
        "has_next": trades_page.has_next
    })

@app.route('/dashboard_stats', methods=['GET'])
def dashboard_stats():
    state = get_state()
    grid = GridState.query.first()
    arb = ArbBotState.query.first()
    total_trades = TradeHistory.query.count()
    winning_trades = TradeHistory.query.filter(TradeHistory.pnl_percent > 0).count()
    gross_profit = db.session.query(func.sum(TradeHistory.pnl_percent)).filter(TradeHistory.pnl_percent > 0).scalar() or 0
    gross_loss = abs(db.session.query(func.sum(TradeHistory.pnl_percent)).filter(TradeHistory.pnl_percent < 0).scalar() or 0)
    return jsonify({
        "ema_active": state.is_active,
        "grid_active": grid.is_active,
        "arb_active": arb.is_active,
        "total_trades": total_trades,
        "win_rate": round((winning_trades / total_trades) * 100, 1) if total_trades > 0 else 0,
        "net_pnl": round(gross_profit - gross_loss, 2)
    })

@app.route('/global_stop', methods=['POST'])
def global_stop():
    get_state().is_active = False
    GridState.query.first().is_active = False
    ArbBotState.query.first().is_active = False
    db.session.commit()
    add_log("🚨 GLOBAL EMERGENCY STOP!")
    return jsonify({"status": "success", "message": "همه ربات‌ها خاموش شدند."})

@app.route('/toggle', methods=['POST'])
def toggle_bot():
    state = get_state()
    if state.daily_pnl_percent <= DAILY_DRAWDOWN_LIMIT and not state.is_active:
        return jsonify({"status": "error", "message": "ترمز روزانه فعال است!"}), 400
    state.is_active = not state.is_active
    db.session.commit()
    add_log("User toggled bot.")
    return jsonify({"status": "success", "is_active": state.is_active})

@app.route('/reset_breaker', methods=['POST'])
def reset_breaker():
    state = get_state()
    state.consecutive_losses = 0
    state.daily_pnl_percent = 0.0
    db.session.commit()
    return jsonify({"status": "success", "message": "ترمز اضطراری ریست شد."})

@app.route('/set_symbol', methods=['POST'])
def set_symbol():
    state = get_state()
    if state.in_position:
        return jsonify({"status": "error", "message": "پوزیشن باز دارید!"}), 400
    data = request.json or {}
    if data.get('symbol'):
        state.active_symbol = data['symbol']
        db.session.commit()
        return jsonify({"status": "success", "symbol": state.active_symbol})
    return jsonify({"status": "error", "message": "ارز نامعتبر"}), 400

@app.route('/set_strategy', methods=['POST'])
def set_strategy():
    state = get_state()
    if state.in_position:
        return jsonify({"status": "error", "message": "پوزیشن باز دارید!"}), 400
    data = request.json or {}
    if data.get('strategy'):
        state.active_strategy = data['strategy']
        db.session.commit()
        return jsonify({"status": "success", "strategy": state.active_strategy})
    return jsonify({"status": "error", "message": "استراتژی نامعتبر"}), 400

@app.route('/close_position', methods=['POST'])
def close_position():
    state = get_state()
    if state.in_position:
        order_type = "sell" if state.position_type == "long" else "buy"
        if execute_nobitex_order(order_type, state.position_size, 0):
            state.in_position = False
            state.partial_tp_hit = False
            db.session.commit()
            return jsonify({"status": "success", "message": "پوزیشن بسته شد."})
        return jsonify({"status": "error", "message": "خطا در ارسال سفارش."}), 500
    return jsonify({"status": "error", "message": "پوزیشن بازی وجود ندارد."}), 400

@app.route('/scan_pump_dump', methods=['GET'])
def api_scan_pump_dump():
    return jsonify(perform_pump_dump_scan())

@app.route('/scan_movers', methods=['GET'])
def api_scan_movers():
    return jsonify(get_nobitex_movers())

@app.route('/scan_binance', methods=['GET'])
def api_scan_binance():
    return jsonify(get_binance_scan())

@app.route('/scan_arbitrage', methods=['GET'])
def api_scan_arbitrage():
    return jsonify(get_arbitrage_data())

@app.route('/grid/status', methods=['GET'])
def grid_status():
    state = GridState.query.first()
    return jsonify({
        "is_active": state.is_active, "symbol": state.symbol,
        "upper_price": state.upper_price, "lower_price": state.lower_price,
        "grid_count": state.grid_count, "logs": state.logs.split('\n') if state.logs else []
    })

@app.route('/grid/toggle', methods=['POST'])
def grid_toggle():
    state = GridState.query.first()
    state.is_active = not state.is_active
    db.session.commit()
    add_grid_log("User toggled Grid.")
    return jsonify({"status": "success", "is_active": state.is_active})

@app.route('/grid/set_params', methods=['POST'])
def grid_set_params():
    state = GridState.query.first()
    data = request.json or {}
    if data.get('upper') and data.get('lower') and data.get('symbol'):
        state.upper_price = float(data['upper'])
        state.lower_price = float(data['lower'])
        state.symbol = data['symbol']
        db.session.commit()
        add_grid_log("Grid params updated.")
        return jsonify({"status": "success"})
    return jsonify({"status": "error", "message": "اطلاعات ناقص"}), 400

@app.route('/arb_bot/status', methods=['GET'])
def arb_bot_status():
    state = ArbBotState.query.first()
    return jsonify({
        "is_active": state.is_active, "symbol": state.symbol,
        "in_position": state.in_position, "position_type": state.position_type,
        "entry_spread": state.entry_spread, "logs": state.logs.split('\n') if state.logs else []
    })

@app.route('/arb_bot/toggle', methods=['POST'])
def arb_bot_toggle():
    state = ArbBotState.query.first()
    state.is_active = not state.is_active
    db.session.commit()
    add_arb_log("User toggled Arb.")
    return jsonify({"status": "success", "is_active": state.is_active})

@app.route('/arb_bot/force_reset', methods=['POST'])
def arb_bot_force_reset():
    state = ArbBotState.query.first()
    state.in_position = False
    state.position_type = "none"
    state.symbol = "AUTO"
    db.session.commit()
    add_arb_log("Arb Reset.")
    return jsonify({"status": "success", "message": "ریست شد."})

@app.route('/analyze', methods=['POST', 'OPTIONS'])
def analyze_chart():
    if request.method == 'OPTIONS':
        return jsonify({"status": "ok"}), 200
    if 'image' not in request.files:
        return jsonify({"error": "عکسی ارسال نشده"}), 400
    try:
        file = request.files['image']
        img = PIL.Image.open(io.BytesIO(file.read()))
        img.thumbnail((800, 800))
        buffered = io.BytesIO()
        img.convert('RGB').save(buffered, format="JPEG")
        base64_image = base64.b64encode(buffered.getvalue()).decode('utf-8')
        prompt = (
            "You are a professional technical analyst. Analyze the chart image and provide "
            "a comprehensive analysis in Persian: 1. Overall Trend 2. Support & Resistance "
            "3. Indicators 4. Patterns 5. Trading Plan."
        )
        ai_text = ""
        if GEMINI_API_KEY:
            try:
                ai_text = gemini_client.models.generate_content(model='gemini-2.5-flash', contents=[prompt, img]).text
            except Exception:
                pass
        if not ai_text and GROQ_API_KEY:
            try:
                response = groq_client.chat.completions.create(
                    model="meta-llama/llama-4-scout-17b-16e-instruct",
                    messages=[{
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64_image}}
                        ]
                    }],
                    temperature=0.5,
                    max_tokens=1000
                )
                ai_text = response.choices[0].message.content
            except Exception:
                pass
        if ai_text:
            return jsonify({"analysis": ai_text})
        return jsonify({"error": "AI Failed"}), 500
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# ================= راه‌اندازی اولیه و تردها =================
threads_started = False
@app.before_request
def start_background_threads():
    global threads_started
    if not threads_started:
        with app.app_context():
            db.create_all()
            ensure_db_schema()
            if not BotState.query.first():
                db.session.add(BotState())
            if not GridState.query.first():
                db.session.add(GridState())
            if not ArbBotState.query.first():
                db.session.add(ArbBotState())
            db.session.commit()
        threading.Thread(target=start_ws, daemon=True).start()
        threading.Thread(target=bot_logic_loop, daemon=True).start()
        threading.Thread(target=grid_logic_loop, daemon=True).start()
        threading.Thread(target=arb_bot_logic_loop, daemon=True).start()
        threading.Thread(target=pump_dump_auto_loop, daemon=True).start()
        threading.Thread(target=arbitrage_alert_loop, daemon=True).start()
        threading.Thread(target=daily_report_loop, daemon=True).start()
        threads_started = True

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), threaded=True)
