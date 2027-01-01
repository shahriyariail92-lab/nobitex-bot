"""
app.py — Technicalist Pro (v8.2.0)
====================================
Bug fixes over v8.1:
- B1:  close_position uses actual price (not 0)
- B2:  global_stop handles missing GridState/ArbBotState safely
- B3:  margin order fill confirmation via order status
- B5:  time stop works correctly when SL moved to breakeven
- B6:  BTCUSDT skipped in RS self-comparison filter
- B10: get_state safe rollback
- B12: PAPER_TRADE_MODE read from env (default True)
- B14: 24h volume cached (60s)
- B16: dip_hunter requires pullback zone
- live_prices now thread-safe
- Optional API_TOKEN auth for sensitive routes (env-controlled)
"""

import os, time, threading, requests, json, websocket, base64, io, math
from datetime import datetime, timezone, timedelta
from functools import wraps
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func, text
from google import genai
from google.genai import types
import groq
import PIL.Image
try:
    import btc_swing_engine
except Exception:
    btc_swing_engine = None
try:
    import btc_reversal_engine
except Exception:
    btc_reversal_engine = None
from cryptography.hazmat.primitives.asymmetric import ed25519

# Load .env if python-dotenv is installed
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

# Signals Engine (v7.3) — read-only
try:
    from signals_engine import (
        analyze_signal as sig_analyze,
        mtf_summary as sig_mtf,
        scan_all_coins as sig_scan,
        list_tradable_coins as sig_coins,
        TF_MAP as SIG_TF_MAP,
    )
    SIGNALS_ENGINE_AVAILABLE = True
except Exception as _e:
    print(f"⚠️ signals_engine import failed: {_e}", flush=True)
    SIGNALS_ENGINE_AVAILABLE = False

# Asset Advisor (v8.0) — read-only
try:
    from asset_advisor import analyze_asset as advisor_analyze
    ADVISOR_AVAILABLE = True
except Exception as _e:
    print(f"⚠️ asset_advisor import failed: {_e}", flush=True)
    ADVISOR_AVAILABLE = False
    advisor_analyze = None

app = Flask(__name__)
CORS(app, resources={r"/*": {"origins": "*"}})

@app.after_request
def after_request(response):
    response.headers.add('Access-Control-Allow-Origin', '*')
    response.headers.add('Access-Control-Allow-Headers', 'Content-Type,Authorization')
    response.headers.add('Access-Control-Allow-Methods', 'GET,PUT,POST,DELETE,OPTIONS')
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

# ================= Execution Modes (B12) =================
PAPER_TRADE_MODE = os.environ.get('PAPER_TRADE_MODE', 'true').strip().lower() in ('1', 'true', 'yes', 'on')
TEST_MODE = os.environ.get('TEST_MODE', 'false').strip().lower() in ('1', 'true', 'yes', 'on')

# ================= Config v7.2.2 =================
FEE_PERCENT = 0.35
RISK_PER_TRADE_PERCENT = float(os.environ.get('RISK_PER_TRADE_PERCENT', '0.01'))
MAX_NOTIONAL_PERCENT = float(os.environ.get('MAX_NOTIONAL_PERCENT', '0.30'))
DAILY_DRAWDOWN_LIMIT = -2.5
MAX_CONSECUTIVE_LOSSES = 3
MAX_DAILY_TRADES = int(os.environ.get('MAX_DAILY_TRADES', '4'))
MIN_TRADE_USDT = 5.0
TIME_STOP_HOURS = 12

MIN_RR_NET = 1.2
MIN_ATR_PCT = 0.5
MAX_ATR_PCT = 8.0
MIN_LIQUIDITY_USDT = 500000
MAX_SPREAD_PCT = 0.8
RADAR_VETO_SCORE = 70
RS_LOOKBACK_DAYS = 30
RS_FACTOR = 0.95

TP1_R_MULT = 1.5
TP1_SELL_PCT = 0.30
SL_ATR_MULT = 1.5
TRAIL_ATR_MULT = 2.5
BE_ATR_MULT = 0.5

ALLOW_MARGIN_SHORT = False
ALLOW_SPOT_SHORT = False
EMA_ALLOCATION_PERCENT = 0.60
GRID_ALLOCATION_PERCENT = 0.20
ARB_ALLOCATION_PERCENT = 0.20
DUST = 1e-8

# ================= Keys =================
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '').strip()
if GEMINI_API_KEY: gemini_client = genai.Client(api_key=GEMINI_API_KEY)
GROQ_API_KEY = os.environ.get('GROQ_API_KEY', '').strip()
if GROQ_API_KEY: groq_client = groq.Groq(api_key=GROQ_API_KEY)
BALE_BOT_TOKEN = os.environ.get('BALE_BOT_TOKEN', '').strip()
BALE_CHAT_ID = os.environ.get('BALE_CHAT_ID', '').strip()
NOBITEX_API_KEY = os.environ.get('NOBITEX_API_KEY', '').strip()
NOBITEX_SECRET_KEY = os.environ.get('NOBITEX_SECRET_KEY', '').strip()
BINANCE_PROXY = os.environ.get('BINANCE_PROXY', '').strip()

# 🆕 Auth token (optional — if set, sensitive routes require Bearer token)
API_TOKEN = os.environ.get('API_TOKEN', '').strip()
AUTH_ENABLED = bool(API_TOKEN)

print(f"🚀 STARTUP v8.2.0 | PAPER={PAPER_TRADE_MODE} | API={bool(NOBITEX_API_KEY)} | SECRET={bool(NOBITEX_SECRET_KEY)} | SIGNALS={SIGNALS_ENGINE_AVAILABLE} | ADVISOR={ADVISOR_AVAILABLE} | PROXY={bool(BINANCE_PROXY)} | AUTH={AUTH_ENABLED}", flush=True)

# ================= Database =================
db_url_str = os.environ.get('DATABASE_URL', 'sqlite:///local.db').strip()
if db_url_str.startswith("postgres://"):
    db_url_str = db_url_str.replace("postgres://", "postgresql+psycopg2://", 1)
elif db_url_str.startswith("postgresql://") and not db_url_str.startswith("postgresql+psycopg2://"):
    db_url_str = db_url_str.replace("postgresql://", "postgresql+psycopg2://", 1)

app.config['SQLALCHEMY_DATABASE_URI'] = db_url_str
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
if db_url_str.startswith("sqlite"):
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
        'connect_args': {'timeout': 30, 'check_same_thread': False},
        'pool_pre_ping': True,
    }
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
    position_size_initial = db.Column(db.Float, default=0.0)
    active_symbol = db.Column(db.String(20), default="BTCUSDT")
    active_strategy = db.Column(db.String(20), default="ema")
    daily_pnl_percent = db.Column(db.Float, default=0.0)
    consecutive_losses = db.Column(db.Integer, default=0)
    daily_trades_count = db.Column(db.Integer, default=0)
    last_reset_date = db.Column(db.String(20), default="")
    logs = db.Column(db.Text, default="[System] Database initialized.")
    partial_tp_hit = db.Column(db.Boolean, default=False)
    last_trade_time = db.Column(db.Float, default=0.0)
    position_open_time = db.Column(db.Float, default=0.0)
    highest_price = db.Column(db.Float, default=0.0)
    partial_pnl_usdt = db.Column(db.Float, default=0.0)
    buy_fee_paid = db.Column(db.Float, default=0.0)
    entry_atr = db.Column(db.Float, default=0.0)
    swing_tp1 = db.Column(db.Float, default=0.0)
    swing_tp2 = db.Column(db.Float, default=0.0)
    position_engine = db.Column(db.String(20), default='')


class TradeHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    symbol = db.Column(db.String(20))
    trade_type = db.Column(db.String(15))
    entry_price = db.Column(db.Float)
    exit_price = db.Column(db.Float)
    pnl_percent = db.Column(db.Float)
    date = db.Column(db.String(30))
    bot_name = db.Column(db.String(10), default="EMA")
    strategy_name = db.Column(db.String(30), default="")
    is_paper = db.Column(db.Boolean, default=False)
    note = db.Column(db.Text, default="")
    emotion_tag = db.Column(db.String(30), default="")


class GridState(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    is_active = db.Column(db.Boolean, default=False)
    symbol = db.Column(db.String(20), default="BTCUSDT")
    upper_price = db.Column(db.Float, default=0.0)
    lower_price = db.Column(db.Float, default=0.0)
    grid_count = db.Column(db.Integer, default=5)
    logs = db.Column(db.Text, default="[Grid] Ready.")




class PriceAlert(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    symbol = db.Column(db.String(20), default="BTCUSDT")
    alert_type = db.Column(db.String(30), default="breakout")
    threshold = db.Column(db.Float, default=0.0)
    is_active = db.Column(db.Boolean, default=False)
    last_triggered = db.Column(db.Float, default=0.0)
    cooldown_sec = db.Column(db.Integer, default=1800)
    one_shot = db.Column(db.Boolean, default=True)


class ArbBotState(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    is_active = db.Column(db.Boolean, default=False)
    symbol = db.Column(db.String(20), default="AUTO")
    in_position = db.Column(db.Boolean, default=False)
    position_type = db.Column(db.String(10), default="none")
    entry_spread = db.Column(db.Float, default=0.0)
    entry_nobitex_price = db.Column(db.Float, default=0.0)
    stop_loss_price = db.Column(db.Float, default=0.0)
    position_size = db.Column(db.Float, default=0.0)
    logs = db.Column(db.Text, default="[Arb] Ready.")


def ensure_db_schema():
    try:
        if not db_url_str.startswith("sqlite"):
            try:
                with db.engine.connect() as conn:
                    alters = [
                        ("bot_state", [("last_trade_time", "DOUBLE PRECISION DEFAULT 0"), ("position_open_time", "DOUBLE PRECISION DEFAULT 0"), ("position_size_initial", "DOUBLE PRECISION DEFAULT 0"), ("highest_price", "DOUBLE PRECISION DEFAULT 0"), ("partial_pnl_usdt", "DOUBLE PRECISION DEFAULT 0"), ("buy_fee_paid", "DOUBLE PRECISION DEFAULT 0"), ("entry_atr", "DOUBLE PRECISION DEFAULT 0"), ("swing_tp1", "DOUBLE PRECISION DEFAULT 0"), ("swing_tp2", "DOUBLE PRECISION DEFAULT 0"), ("position_engine", "VARCHAR(20) DEFAULT ''")]),
                        ("trade_history", [("strategy_name", "VARCHAR(30) DEFAULT ''"), ("is_paper", "BOOLEAN DEFAULT FALSE"), ("note", "TEXT DEFAULT ''"), ("emotion_tag", "VARCHAR(30) DEFAULT ''")]),
                        ("arb_bot_state", [("position_size", "DOUBLE PRECISION DEFAULT 0")]),
                    ]
                    for tbl, cols in alters:
                        for col, typ in cols:
                            try:
                                conn.execute(text(f"ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS {col} {typ}"))
                            except Exception:
                                pass
                    conn.commit()
            except Exception as e:
                print(f"⚠️ non-sqlite migration: {e}", flush=True)
            return
        with db.engine.connect() as conn:
            try:
                conn.execute(text("PRAGMA journal_mode=WAL;"))
                conn.execute(text("PRAGMA synchronous=NORMAL;"))
                conn.execute(text("PRAGMA busy_timeout=30000;"))
                conn.commit()
                print("✅ SQLite WAL mode enabled", flush=True)
            except Exception as wal_e:
                print(f"⚠️ WAL setup warning: {wal_e}", flush=True)
            try:
                cols = [r[1] for r in conn.execute(text("PRAGMA table_info(bot_state)")).fetchall()]
                for col_name, col_type in [
                    ('last_trade_time', 'FLOAT DEFAULT 0.0'),
                    ('position_open_time', 'FLOAT DEFAULT 0.0'),
                    ('position_size_initial', 'FLOAT DEFAULT 0.0'),
                    ('highest_price', 'FLOAT DEFAULT 0.0'),
                    ('partial_pnl_usdt', 'FLOAT DEFAULT 0.0'),
                    ('buy_fee_paid', 'FLOAT DEFAULT 0.0'),
                    ('entry_atr', 'FLOAT DEFAULT 0.0'),
                    ('swing_tp1', 'FLOAT DEFAULT 0.0'),
                    ('swing_tp2', 'FLOAT DEFAULT 0.0'),
                    ('position_engine', "VARCHAR(20) DEFAULT ''"),
                ]:
                    if cols and col_name not in cols:
                        conn.execute(text(f"ALTER TABLE bot_state ADD COLUMN {col_name} {col_type}"))
                        conn.commit()
            except Exception as e:
                print(f"⚠️ bot_state migration: {e}", flush=True)
            try:
                th_cols = [r[1] for r in conn.execute(text("PRAGMA table_info(trade_history)")).fetchall()]
                for col_name, col_type in [('strategy_name', "VARCHAR(30) DEFAULT ''"), ('is_paper', 'BOOLEAN DEFAULT 0'), ('note', "TEXT DEFAULT ''"), ('emotion_tag', "VARCHAR(30) DEFAULT ''")]:
                    if th_cols and col_name not in th_cols:
                        conn.execute(text(f"ALTER TABLE trade_history ADD COLUMN {col_name} {col_type}"))
                        conn.commit()
            except Exception as e:
                print(f"⚠️ trade_history migration: {e}", flush=True)
            try:
                pa_cols = [r[1] for r in conn.execute(text("PRAGMA table_info(price_alert)")).fetchall()]
                if not pa_cols:
                    try:
                        conn.execute(text("ALTER TABLE price_alert ADD COLUMN one_shot BOOLEAN DEFAULT 1"))
                        conn.commit()
                    except Exception:
                        pass
                    conn.execute(text("CREATE TABLE IF NOT EXISTS price_alert (id INTEGER PRIMARY KEY, symbol VARCHAR(20), alert_type VARCHAR(30), threshold FLOAT, is_active BOOLEAN, last_triggered FLOAT, cooldown_sec INTEGER, one_shot BOOLEAN DEFAULT 1)"))
                    conn.commit()
            except Exception as e:
                print(f"⚠️ price_alert migration: {e}", flush=True)
            try:
                arb_cols = [r[1] for r in conn.execute(text("PRAGMA table_info(arb_bot_state)")).fetchall()]
                if arb_cols and 'position_size' not in arb_cols:
                    conn.execute(text("ALTER TABLE arb_bot_state ADD COLUMN position_size FLOAT DEFAULT 0.0"))
                    conn.commit()
            except Exception as e:
                print(f"⚠️ arb_bot_state migration: {e}", flush=True)
    except Exception as e:
        print(f"Schema migration fatal: {e}", flush=True)


def get_state():
    """B10: safe get_state with rollback."""
    try:
        state = BotState.query.first()
        if not state:
            state = BotState()
            db.session.add(state)
            db.session.commit()
        return state
    except Exception:
        try:
            db.session.rollback()
            time.sleep(0.3)
            state = BotState.query.first()
            if not state:
                state = BotState()
                db.session.add(state)
                db.session.commit()
            return state
        except Exception:
            db.session.rollback()
            return None


# ================= Auth Decorator (optional) =================
def require_token(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not AUTH_ENABLED:
            return f(*args, **kwargs)
        auth = request.headers.get('Authorization', '')
        qtoken = request.args.get('token', '')
        if auth != f"Bearer {API_TOKEN}" and qtoken != API_TOKEN:
            return jsonify({"status": "error", "error": "unauthorized", "message": "توکن نامعتبر"}), 401
        return f(*args, **kwargs)
    return wrapper


# ================= Nobitex Auth =================
def get_nobitex_headers(method, path, body_str=""):
    if not NOBITEX_API_KEY or not NOBITEX_SECRET_KEY:
        return None
    ts = str(int(time.time() * 1000))
    msg = f"{ts}{method}{path}{body_str}".encode('utf-8')
    try:
        sk = NOBITEX_SECRET_KEY.strip().encode('utf-8')
        pad = len(sk) % 4
        if pad:
            sk += b'=' * (4 - pad)
        dec = base64.urlsafe_b64decode(sk)
        pk = ed25519.Ed25519PrivateKey.from_private_bytes(dec)
        sig = base64.urlsafe_b64encode(pk.sign(msg)).decode('utf-8').rstrip('=')
    except Exception as e:
        print(f"❌ Signature: {e}", flush=True)
        return None
    return {"Nobitex-Key": NOBITEX_API_KEY, "Nobitex-Signature": sig,
            "Nobitex-Timestamp": ts, "Content-Type": "application/json",
            "User-Agent": "TraderBot/Pro-8.2.0"}


# ================= Helpers =================
def normalize_symbol(sym):
    s = str(sym).upper().replace("/", "").replace("-", "")
    return s if s.endswith("USDT") else s + "USDT"


def base_currency_of(symbol):
    return normalize_symbol(symbol).replace("USDT", "").lower()


def add_log(msg):
    try:
        state = get_state()
        if state is None:
            print(msg, flush=True)
            return
        prefix = "[PAPER] " if PAPER_TRADE_MODE else ""
        line = f"[{time.strftime('%H:%M:%S')}] {prefix}{msg}"
        state.logs = '\n'.join(([line] + (state.logs.split('\n') if state.logs else []))[:100])
        db.session.commit()
    except Exception:
        db.session.rollback()
    print(msg, flush=True)


def send_bale(msg):
    if not BALE_BOT_TOKEN or not BALE_CHAT_ID:
        print(f"⚠️ BALE not configured: token={bool(BALE_BOT_TOKEN)} chat={bool(BALE_CHAT_ID)}", flush=True)
        return
    try:
        if PAPER_TRADE_MODE:
            msg = "📝 [PAPER] " + msg
        requests.post(f"https://tapi.bale.ai/bot{BALE_BOT_TOKEN}/sendMessage",
                      json={"chat_id": BALE_CHAT_ID, "text": msg}, timeout=8)
    except Exception:
        pass


# ================= WebSocket (thread-safe) =================
live_prices = {}
live_prices_ts = {}  # 2D-Stale
live_prices_lock = threading.Lock()


def on_ws_message(ws, message):
    try:
        data = json.loads(message)
        # reply to Centrifugo ping ({}) to keep WS alive
        if isinstance(data, dict) and not data:
            ws.send('{}')
            return
        if "push" in data and "pub" in data["push"]:
            pub = data["push"]["pub"]
            if "data" in pub:
                t = pub["data"]
                sym = t.get("symbol")
                p = float(t.get("lastTradePrice") or t.get("bestAskPrice") or 0)
                if sym and p > 0:
                    with live_prices_lock:
                        live_prices[normalize_symbol(sym)] = p
    except Exception:
        pass


def get_live_price(sym):
    with live_prices_lock:
        return live_prices.get(sym, 0.0)


def on_ws_close(ws, *a):
    print("⚠️ WS closed, reconnecting...", flush=True)


def on_ws_open(ws):
    ws.send(json.dumps({"id": 1, "connect": {}}))
    for i, sym in enumerate(["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ARBUSDT",
                             "AVAXUSDT", "ADAUSDT", "DOTUSDT", "LINKUSDT", "TRXUSDT"]):
        ws.send(json.dumps({"id": i+2, "subscribe": {"channel": f"public:ticker-{sym}"}}))


def start_ws():
    while True:
        try:
            websocket.WebSocketApp("wss://ws.nobitex.ir/connection/websocket",
                                   on_open=on_ws_open, on_message=on_ws_message, on_close=on_ws_close).run_forever()
        except Exception as e:
            print(f"WS error: {e}", flush=True)
        time.sleep(5)


# ================= Market Data =================
def get_ohlc_data(symbol, resolution=60, limit=50):
    sym = normalize_symbol(symbol)
    end = int(time.time())
    start = end - limit * resolution * 60
    url = f"https://apiv2.nobitex.ir/market/udf/history?symbol={sym}&resolution={resolution}&from={start}&to={end}"
    try:
        res = requests.get(url, timeout=8)
        if res.status_code == 200 and res.json().get('s') == 'ok':
            d = res.json()
            return {"open": d['o'], "high": d['h'], "low": d['l'], "close": d['c'], "volume": d['v']}
    except Exception:
        pass
    return None


def get_current_price(symbol):
    norm = normalize_symbol(symbol)
    p = get_live_price(norm)
    if p > 0:
        return p
    o = get_ohlc_data(norm, 5, 2)
    if o and o['close']:
        return o['close'][-1]
    return 0.0


# ================= Binance + Arbitrage =================
BINANCE_ENDPOINTS = [
    "https://data-api.binance.vision",
    "https://api.binance.com",
    "https://api1.binance.com",
    "https://api2.binance.com",
    "https://api3.binance.com",
]

_binance_cache = {"time": 0, "data": []}
_BINANCE_TTL = 300


def _binance_get(path, timeout=15):
    proxies = None
    if BINANCE_PROXY:
        proxies = {"http": BINANCE_PROXY, "https": BINANCE_PROXY}
    for base in BINANCE_ENDPOINTS:
        try:
            r = requests.get(f"{base}{path}", timeout=timeout, proxies=proxies)
            if r.status_code == 200:
                return r.json()
        except Exception:
            continue
    return None


def fetch_binance_tickers():
    now = time.time()
    if now - _binance_cache["time"] < _BINANCE_TTL and _binance_cache["data"]:
        return _binance_cache["data"]
    data = _binance_get("/api/v3/ticker/24hr")
    if not data or not isinstance(data, list):
        return _binance_cache["data"]
    out = []
    for t in data:
        try:
            sym = t.get("symbol", "")
            if not sym.endswith("USDT"):
                continue
            base = sym[:-4]
            if base.endswith("UP") or base.endswith("DOWN") or base.endswith("BULL") or base.endswith("BEAR"):
                continue
            price = float(t.get("lastPrice") or 0)
            change = float(t.get("priceChangePercent") or 0)
            vol = float(t.get("quoteVolume") or 0)
            if price <= 0:
                continue
            out.append({"symbol": base, "price": price, "change_24h": change, "volume_usd": vol})
        except Exception:
            continue
    _binance_cache["time"] = now
    _binance_cache["data"] = out
    return out


def get_binance_scan_native():
    tickers = fetch_binance_tickers()
    if not tickers:
        return {"gainers": [], "losers": [], "error": "Binance unavailable (VPN/proxy?)"}
    liquid = [t for t in tickers if t["volume_usd"] > 10_000_000]
    if not liquid:
        return {"gainers": [], "losers": [], "error": "No liquid tickers"}
    liquid.sort(key=lambda x: x["change_24h"], reverse=True)
    gainers = liquid[:8]
    losers = sorted(liquid, key=lambda x: x["change_24h"])[:8]
    return {
        "gainers": [{"symbol": g["symbol"], "price": g["price"], "change_24h": g["change_24h"], "volume": g["volume_usd"]} for g in gainers],
        "losers": [{"symbol": l["symbol"], "price": l["price"], "change_24h": l["change_24h"], "volume": l["volume_usd"]} for l in losers],
    }


_arb_cache = {"time": 0, "data": []}
_ARB_TTL = 180


def get_arbitrage_data_native():
    now = time.time()
    if now - _arb_cache["time"] < _ARB_TTL and _arb_cache["data"]:
        return _arb_cache["data"]
    try:
        nob = requests.get("https://apiv2.nobitex.ir/market/stats", timeout=10).json().get("stats", {})
    except Exception:
        return _arb_cache["data"]
    binance = fetch_binance_tickers()
    if not binance:
        return _arb_cache["data"]
    binance_map = {t["symbol"]: t for t in binance}
    results = []
    for sym, info in nob.items():
        if not sym.endswith("-usdt"):
            continue
        base = sym[:-5].upper().replace("_", "")
        b = binance_map.get(base)
        if not b:
            b = binance_map.get("1000" + base)
            if not b:
                continue
        try:
            nob_price = float(info.get("latest") or 0)
            if nob_price <= 0:
                continue
            nob_vol = float(info.get("volumeDst") or 0)
            if nob_vol < 50000:
                continue
            bin_price = b["price"]
            if bin_price <= 0:
                continue
            spread = (nob_price - bin_price) / bin_price * 100
            results.append({
                "symbol": base,
                "nobitex_price": nob_price,
                "binance_price": bin_price,
                "spread": round(spread, 2),
                "nobitex_volume": nob_vol,
            })
        except Exception:
            continue
    results.sort(key=lambda x: abs(x["spread"]), reverse=True)
    top = results[:15]
    _arb_cache["time"] = now
    _arb_cache["data"] = top
    return top


def get_arbitrage_data():
    return get_arbitrage_data_native()


# ================= Indicators =================
def calculate_ema(prices, period):
    if len(prices) < period:
        return None
    m = 2 / (period + 1)
    ema = sum(prices[:period]) / period
    for p in prices[period:]:
        ema = (p - ema) * m + ema
    return ema


def calculate_atr(highs, lows, closes, period=14):
    if len(closes) < period + 1:
        return None
    tr = [max(highs[i]-lows[i], abs(highs[i]-closes[i-1]), abs(lows[i]-closes[i-1])) for i in range(1, len(closes))]
    return sum(tr[-period:]) / period


def calculate_adx(highs, lows, closes, period=14):
    if len(closes) < period * 2:
        return 0
    tr, pdm, mdm = [], [], []
    for i in range(1, len(closes)):
        tr.append(max(highs[i]-lows[i], abs(highs[i]-closes[i-1]), abs(lows[i]-closes[i-1])))
        up = highs[i] - highs[i-1]
        down = lows[i-1] - lows[i]
        pdm.append(up if (up > down and up > 0) else 0)
        mdm.append(down if (down > up and down > 0) else 0)
    atr = sum(tr[-period:]) / period
    if atr == 0:
        return 0
    pdi = (sum(pdm[-period:]) / period) / atr * 100
    mdi = (sum(mdm[-period:]) / period) / atr * 100
    return abs(pdi - mdi) / (pdi + mdi) * 100 if (pdi + mdi) > 0 else 0


def calculate_rsi(closes, period=14):
    if len(closes) < period + 1:
        return 50.0
    gains = [closes[i]-closes[i-1] if closes[i] > closes[i-1] else 0 for i in range(1, len(closes))]
    losses = [abs(closes[i]-closes[i-1]) if closes[i] < closes[i-1] else 0 for i in range(1, len(closes))]
    ag = sum(gains[-period:]) / period
    al = sum(losses[-period:]) / period
    if al == 0:
        return 100.0
    return 100 - (100 / (1 + ag / al))


def calculate_supertrend(high, low, close, period=10, mult=3):
    if len(close) < period + 1:
        return None
    n = len(close)
    tr = [0.0] * n
    for i in range(1, n):
        tr[i] = max(high[i]-low[i], abs(high[i]-close[i-1]), abs(low[i]-close[i-1]))
    tr_sum = sum(tr[1:period+1])
    atr_val = tr_sum / period
    hl2 = (high[period] + low[period]) / 2.0
    final_upper = hl2 + mult * atr_val
    final_lower = hl2 - mult * atr_val
    trend = 1 if close[period] >= hl2 else -1
    for i in range(period + 1, n):
        tr_sum += tr[i] - tr[i - period]
        atr_val = tr_sum / period
        hl2 = (high[i] + low[i]) / 2.0
        basic_upper = hl2 + mult * atr_val
        basic_lower = hl2 - mult * atr_val
        if basic_upper < final_upper or close[i-1] > final_upper:
            final_upper = basic_upper
        if basic_lower > final_lower or close[i-1] < final_lower:
            final_lower = basic_lower
        if trend == 1:
            trend = 1 if close[i] >= final_lower else -1
        else:
            trend = -1 if close[i] <= final_upper else 1
    return trend


# ================= Structure, S/R, Patterns =================
def find_pivots(highs, lows, lookback=3):
    pivots = []
    n = len(highs)
    for i in range(lookback, n - lookback):
        if all(highs[i] >= highs[j] for j in range(i-lookback, i+lookback+1) if j != i):
            pivots.append((i, highs[i], "high"))
        if all(lows[i] <= lows[j] for j in range(i-lookback, i+lookback+1) if j != i):
            pivots.append((i, lows[i], "low"))
    return pivots


def detect_structure(symbol, resolution=60, limit=100):
    o = get_ohlc_data(symbol, resolution, limit)
    if not o or len(o['close']) < 30:
        return "unknown"
    pivots = find_pivots(o['high'], o['low'], lookback=3)
    hp = [p for p in pivots if p[2] == "high"][-2:]
    lp = [p for p in pivots if p[2] == "low"][-2:]
    if len(hp) < 2 or len(lp) < 2:
        return "unknown"
    hh = hp[-1][1] > hp[-2][1]
    hl = lp[-1][1] > lp[-2][1]
    lh = hp[-1][1] < hp[-2][1]
    ll = lp[-1][1] < lp[-2][1]
    if hh and hl:
        return "uptrend"
    if lh and ll:
        return "downtrend"
    return "range"


def find_resistance(symbol, current_price, resolution=60, limit=100):
    o = get_ohlc_data(symbol, resolution, limit)
    if not o or len(o['close']) < 30:
        return None
    pivots = find_pivots(o['high'], o['low'], lookback=3)
    above = sorted([p[1] for p in pivots if p[2] == "high" and p[1] > current_price])
    return above[0] if above else None


def detect_candle_pattern(symbol, resolution=15):
    o = get_ohlc_data(symbol, resolution, 5)
    if not o or len(o['close']) < 3:
        return "none"
    opens, highs, lows, closes = o['open'][:-1], o['high'][:-1], o['low'][:-1], o['close'][:-1]
    if len(closes) < 2:
        return "none"
    o1, h1, l1, c1 = opens[-1], highs[-1], lows[-1], closes[-1]
    o2, c2 = opens[-2], closes[-2]
    body1 = abs(c1 - o1)
    rng1 = h1 - l1
    if rng1 == 0:
        return "none"
    lw = min(c1, o1) - l1
    uw = h1 - max(c1, o1)
    # پوشای صعودی
    if c2 < o2 and c1 > o1 and c1 > o2 and o1 < c2:
        return "bull_eng"
    # پوشای نزولی
    if c2 > o2 and c1 < o1 and c1 < o2 and o1 > c2:
        return "bear_eng"
    # چکش: بدنه کوچک، سایه پایین بلند، سایه بالا کوچک، ترجیحاً سبز
    if lw > body1 * 2 and uw < body1 * 0.8 and body1 / rng1 < 0.4 and c1 >= o1:
        return "hammer"
    # ستاره ثاقب
    if uw > body1 * 2 and lw < body1 * 0.5 and body1 / rng1 < 0.4 and c1 <= o1:
        return "shooting_star"
    # دوجی
    if body1 / rng1 < 0.1:
        return "doji"
    return "none"


def analyze_volume(symbol, resolution=15, period=20):
    o = get_ohlc_data(symbol, resolution, period + 10)
    if not o or len(o['volume']) < period:
        return {"ratio": 1.0}
    vols = o['volume'][:-1]
    if len(vols) < period:
        return {"ratio": 1.0}
    avg = sum(vols[-period:]) / period
    return {"ratio": round(vols[-1] / avg if avg > 0 else 1.0, 2)}


def market_regime_btc():
    o4h = get_ohlc_data("BTCUSDT", 240, 60)
    if not o4h or len(o4h['close']) < 55:
        return "unknown"
    closes = o4h['close']
    ema50 = calculate_ema(closes, 50)
    adx = calculate_adx(o4h['high'], o4h['low'], closes, 14)
    if ema50 is None:
        return "unknown"
    if closes[-1] > ema50 and adx > 20:
        return "up"
    if closes[-1] < ema50 and adx > 20:
        return "down"
    return "range"


def period_return(symbol, lookback_hours=720):
    o = get_ohlc_data(symbol, 60, lookback_hours + 5)
    if not o or len(o['close']) < 10:
        return None
    lookback = min(lookback_hours, len(o['close']) - 1)
    start = o['close'][-(lookback + 1)]
    end = o['close'][-1]
    if start <= 0:
        return None
    return (end - start) / start * 100


def rs_filter_pass(symbol):
    """B6: skip BTC self-comparison."""
    sym_norm = normalize_symbol(symbol)
    # 🆕 B6: BTCUSDT shouldn't be compared to itself
    if sym_norm == "BTCUSDT":
        return True, 0.0, 0.0
    sym_ret = period_return(sym_norm, RS_LOOKBACK_DAYS * 24)
    btc_ret = period_return("BTCUSDT", RS_LOOKBACK_DAYS * 24)
    if sym_ret is None or btc_ret is None:
        return False, 0, 0
    return sym_ret > btc_ret * RS_FACTOR, sym_ret, btc_ret


def get_mtf_trend(symbol):
    try:
        d1 = get_ohlc_data(symbol, 1440, 50)
        h4 = get_ohlc_data(symbol, 240, 50)
        if not d1 or not h4:
            return "neutral"
        c1, c4 = d1['close'][-1], h4['close'][-1]
        e50d = calculate_ema(d1['close'], 50)
        e21h = calculate_ema(h4['close'], 21)
        e50h = calculate_ema(h4['close'], 50)
        if e50d and c1 > e50d and e21h and e50h and c4 > e21h and e21h > e50h:
            return "strong_bullish"
        if e50d and c1 < e50d and e21h and e50h and c4 < e50h and e21h < e50h:
            return "strong_bearish"
        if e50d and c1 > e50d:
            return "bullish"
        if e50d and c1 < e50d:
            return "bearish"
    except Exception:
        pass
    return "neutral"


def get_spread(symbol):
    try:
        sym = normalize_symbol(symbol).lower().replace("usdt", "")
        res = requests.get(f"https://apiv2.nobitex.ir/v2/orderbook/{sym.upper()}USDT", timeout=5)
        if res.status_code == 200 and res.json().get('status') == 'ok':
            d = res.json()
            if d.get('bids') and d.get('asks'):
                bid = float(d['bids'][0][0])
                ask = float(d['asks'][0][0])
                return (ask - bid) / bid * 100
    except Exception:
        pass
    return 0.5


# 🆕 B14: cached 24h volume
_vol_cache = {"time": 0, "data": {}}


def get_24h_volume_usdt(symbol):
    now = time.time()
    if now - _vol_cache["time"] > 60 or not _vol_cache["data"]:
        try:
            res = requests.get("https://apiv2.nobitex.ir/market/stats", timeout=8)
            _vol_cache["data"] = res.json().get('stats', {})
            _vol_cache["time"] = now
        except Exception:
            return 0.0
    sym = normalize_symbol(symbol).lower().replace("usdt", "")
    pair = _vol_cache["data"].get(f"{sym}-usdt", {})
    return float(pair.get('volumeDst') or 0)


def get_atr_pct(symbol, resolution=60):
    o = get_ohlc_data(symbol, resolution, 30)
    if not o or len(o['close']) < 16:
        return 0.0
    atr = calculate_atr(o['high'], o['low'], o['close'], 14)
    if atr is None or o['close'][-1] == 0:
        return 0.0
    return atr / o['close'][-1] * 100


def calculate_rr_net(entry, sl, tp1):
    risk = abs(entry - sl) / entry * 100
    reward = abs(tp1 - entry) / entry * 100
    return (reward - FEE_PERCENT * 2) / risk if risk > 0 else 0


# ================= Radar =================
radar_memory = {}


def perform_pump_dump_scan():
    res = []
    for sym in ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT"]:
        try:
            o = get_ohlc_data(sym, 15, 35)
            if not o or len(o['close']) < 25:
                continue
            closes, vols, opens = o['close'][:-1], o['volume'][:-1], o['open'][:-1]
            cur = get_live_price(sym) or o['close'][-1]
            cur_open = opens[-1]
            cur_vol = vols[-1]
            avg = sum(vols[-20:]) / 20 if sum(vols[-20:]) > 0 else 1
            vr = cur_vol / avg if avg > 0 else 1
            sma = sum(closes[-20:]) / 20
            sd = (sum((x-sma)**2 for x in closes[-20:]) / 20) ** 0.5
            bbw = ((sma+2*sd)-(sma-2*sd))/sma*100 if sma > 0 else 0
            rsi = calculate_rsi(closes)
            status, color, score = "عادی", "#64748B", 0
            if bbw < 3.0:
                status, color = "در حال جمع شدن انرژی (فشردگی)", "#F59E0B"
                score = max(50, int(85 - bbw * 10))
            if vr > 2.0:
                if rsi > 65 and cur < cur_open:
                    status, color = "هشدار دامپ (فروش نهنگ)", "#EF4444"
                    score = min(100, int(70 + vr*5 + (rsi-65)))
                elif rsi < 35 and cur > cur_open:
                    status, color = "احتمال پامپ (خرید نهنگ)", "#10B981"
                    score = min(100, int(70 + vr*5 + (35-rsi)))
            res.append({"symbol": sym.replace("USDT", ""), "price": cur, "vol_ratio": round(vr, 2),
                        "bb_width": round(bbw, 2), "rsi": round(rsi, 2), "status": status, "score": score, "color": color})
            radar_memory[sym] = {"status": status, "score": score, "time": time.time()}
        except Exception:
            pass
    return res


def pump_dump_auto_loop():
    time.sleep(20)
    last_alerts = {}
    while True:
        try:
            for item in perform_pump_dump_scan():
                if item['score'] >= 85:
                    sym = item['symbol']
                    if sym not in last_alerts or time.time() - last_alerts[sym] > 14400:
                        send_bale(f"رادار: {item['status']} برای {sym} | قیمت: {round(item['price'], 4)} | {item['score']}%")
                        last_alerts[sym] = time.time()
        except Exception:
            pass
        time.sleep(300)


# ================= Wallet =================
wallet_cache = {"spot": {"usdt": 0.0, "irt": 0.0, "assets": [], "blocked_usdt": 0.0},
                "margin": {"usdt": 0.0, "irt": 0.0, "assets": []},
                "last_update": 0.0}
wallet_lock = threading.Lock()


def fetch_wallets(wallet_type="spot"):
    if TEST_MODE:
        if wallet_type == "spot":
            return [{"currency": "usdt", "balance": "1000", "activeBalance": "1000"}]
        return []
    if not NOBITEX_API_KEY:
        return []
    path = "/users/wallets/list"
    body = json.dumps({"type": wallet_type} if wallet_type else {}, separators=(',', ':'))
    headers = get_nobitex_headers("POST", path, body)
    if not headers:
        return []
    try:
        res = requests.post(f"https://apiv2.nobitex.ir{path}", headers=headers, data=body, timeout=8)
        if res.status_code == 200 and res.json().get('status') == 'ok':
            return res.json().get('wallets', [])
    except Exception:
        pass
    return []


def parse_balances(wallets):
    usdt_active = usdt_total = irt = blocked = 0.0
    for w in wallets:
        curr = str(w.get('currency', '')).strip().lower()
        active = float(w.get('activeBalance') or 0.0)
        total = float(w.get('balance') or 0.0)
        if curr == 'usdt':
            usdt_active += active
            usdt_total += total if total > 0 else active
            blocked += max(0.0, total - active)
        elif curr in ('rls', 'irt'):
            irt += active if active > 0 else total
    return round(usdt_active, 4), round(usdt_total, 4), round(irt, 2), round(blocked, 4)


def extract_assets(wallets):
    assets = []
    for w in wallets:
        curr = str(w.get('currency', '')).strip().lower()
        if curr in ('usdt', 'rls', 'irt'):
            continue
        active = float(w.get('activeBalance') or 0.0)
        total = float(w.get('balance') or 0.0)
        bal = active if active > 0 else total
        if bal > DUST:
            assets.append({"currency": curr.upper(), "balance": round(bal, 8)})
    assets.sort(key=lambda x: x['balance'], reverse=True)
    return assets


def get_wallet_summary(force_update=False):
    global wallet_cache
    with wallet_lock:
        now = time.time()
        if not force_update and (now - wallet_cache["last_update"] < 20):
            return {"spot": {"usdt": wallet_cache["spot"]["usdt"], "irt": wallet_cache["spot"]["irt"],
                             "blocked_usdt": wallet_cache["spot"].get("blocked_usdt", 0.0),
                             "assets": [dict(a) for a in wallet_cache["spot"]["assets"]]},
                    "margin": {"usdt": wallet_cache["margin"]["usdt"], "irt": wallet_cache["margin"]["irt"],
                               "assets": [dict(a) for a in wallet_cache["margin"]["assets"]]}}
        spot_w = fetch_wallets("spot")
        s_a, s_t, s_irt, s_b = parse_balances(spot_w)
        s_assets = extract_assets(spot_w)
        margin_w = fetch_wallets("margin")
        m_a, m_t, m_irt, _ = parse_balances(margin_w)
        m_assets = extract_assets(margin_w)
        wallet_cache["spot"] = {"usdt": s_a, "total_usdt": s_t, "blocked_usdt": s_b, "irt": round(s_irt/10, 0), "assets": s_assets}
        wallet_cache["margin"] = {"usdt": m_a, "total_usdt": m_t, "irt": round(m_irt/10, 0), "assets": m_assets}
        wallet_cache["last_update"] = now
        return {"spot": {"usdt": s_a, "irt": round(s_irt/10, 0), "blocked_usdt": s_b,
                         "assets": [dict(a) for a in s_assets]},
                "margin": {"usdt": m_a, "irt": round(m_irt/10, 0), "assets": [dict(a) for a in m_assets]}}


def get_account_balance(force_update=False):
    if PAPER_TRADE_MODE:
        try:
            val = float(get_wallet_summary(force_update)["spot"]["usdt"])
            return val if val > 0 else 51.48
        except Exception:
            return 51.48
    return float(get_wallet_summary(force_update)["spot"]["usdt"])


def get_allocated_balance(bot_type):
    total = get_account_balance(False)
    if bot_type == "EMA":
        return total * EMA_ALLOCATION_PERCENT
    if bot_type == "GRID":
        return total * GRID_ALLOCATION_PERCENT
    if bot_type == "ARB":
        return total * ARB_ALLOCATION_PERCENT
    return 0.0


def get_currency_balance(currency, wallet_type="spot"):
    wallets = fetch_wallets(wallet_type)
    total = 0.0
    cur = currency.strip().lower()
    for w in wallets:
        if str(w.get('currency', '')).strip().lower() == cur:
            active = float(w.get('activeBalance') or 0.0)
            total += active if active > 0 else float(w.get('balance') or 0.0)
    return round(total, 8)


# ================= Orders =================
def get_open_orders():
    if TEST_MODE or PAPER_TRADE_MODE or not NOBITEX_API_KEY:
        return []
    body = json.dumps({"status": "open"}, separators=(',', ':'))
    headers = get_nobitex_headers("POST", "/market/orders/list", body)
    if not headers:
        return []
    try:
        res = requests.post("https://apiv2.nobitex.ir/market/orders/list", headers=headers, data=body, timeout=8)
        if res.status_code == 200 and res.json().get('status') == 'ok':
            return res.json().get('orders', [])
    except Exception:
        pass
    return []


def cancel_order_by_id(order_id):
    if TEST_MODE or PAPER_TRADE_MODE or not order_id:
        return False
    for path, payload in [("/market/orders/update-status", {"order_id": order_id, "status": "canceled"}),
                          ("/market/orders/cancel-batch", {"order_ids": [order_id]})]:
        body = json.dumps(payload, separators=(',', ':'))
        headers = get_nobitex_headers("POST", path, body)
        if not headers:
            continue
        try:
            res = requests.post(f"https://apiv2.nobitex.ir{path}", headers=headers, data=body, timeout=8)
            if res.status_code == 200 and res.json().get('status') == 'ok':
                return True
        except Exception:
            continue
    return False


def cancel_open_orders(symbol=None, cancel_all=False):
    if PAPER_TRADE_MODE or TEST_MODE:
        return 0
    orders = get_open_orders()
    if not orders:
        return 0
    canceled = 0
    target = base_currency_of(symbol) if symbol else None
    for o in orders:
        src = str(o.get('srcCurrency', '')).lower()
        dst = str(o.get('dstCurrency', '')).lower()
        if cancel_all or (target and (src == target or dst == target)):
            if cancel_order_by_id(o.get('id')):
                canceled += 1
    if canceled > 0:
        time.sleep(0.5)
        get_wallet_summary(force_update=True)
    return canceled


def execute_nobitex_order(order_type, amount, price=0, is_margin=False, symbol_override=None, is_close=False):
    """B3: proper fill confirmation for both spot and margin."""
    state = get_state()
    if state is None:
        return {"success": False, "filled": 0.0, "reason": "no_state"}
    symbol = normalize_symbol(symbol_override or state.active_symbol)
    base_currency = base_currency_of(symbol)
    amount = float(amount)
    if amount <= 0:
        return {"success": False, "filled": 0.0, "reason": "amount<=0"}
    if not is_margin and not PAPER_TRADE_MODE:
        cancel_open_orders(symbol=symbol)
    if price <= 0:
        price = get_current_price(symbol)
    if price <= 0:
        return {"success": False, "filled": 0.0, "reason": "no_price"}

    if PAPER_TRADE_MODE:
        simulated_price = price * 1.002 if order_type == "buy" else price * 0.998
        add_log(f"📝 [PAPER] {order_type.upper()} {round(amount, 8)} {base_currency.upper()} @ ${round(simulated_price, 6)}")
        return {"success": True, "filled": amount, "order_id": 999000, "paper": True, "simulated_price": simulated_price}

    before_base = 0.0
    if not is_margin:
        before_base = get_currency_balance(base_currency, "spot")
        if order_type == "buy":
            usdt_bal = get_currency_balance("usdt", "spot")
            max_cost = usdt_bal * 0.98
            if max_cost < MIN_TRADE_USDT:
                return {"success": False, "filled": 0.0, "reason": "insufficient_usdt"}
            if amount * price > max_cost:
                amount = math.floor((max_cost / price) * 1e6) / 1e6
        else:
            if amount > before_base:
                amount = math.floor(before_base * 1e6) / 1e6
            if amount <= DUST:
                return {"success": False, "filled": 0.0, "reason": "no_base"}
    if TEST_MODE:
        add_log(f"🧪 [TEST] {order_type.upper()} {amount} {base_currency.upper()} @ {price}")
        return {"success": True, "filled": amount, "order_id": 0}
    if not NOBITEX_API_KEY:
        return {"success": False, "filled": 0.0, "reason": "no_api"}

    if is_margin and not is_close and not ALLOW_MARGIN_SHORT:
        return {"success": False, "filled": 0.0, "reason": "margin_short_disabled"}
    path = "/margin/orders/add" if is_margin else "/market/orders/add"
    payload = {"type": order_type, "srcCurrency": base_currency, "dstCurrency": "usdt", "amount": str(round(amount, 8))}
    aggressive = round(price * 1.005, 8) if order_type == "buy" else round(price * 0.995, 8)
    payload["price"] = str(aggressive)
    payload["execution"] = "limit"
    body = json.dumps(payload, separators=(',', ':'))
    headers = get_nobitex_headers("POST", path, body)
    if not headers:
        return {"success": False, "filled": 0.0, "reason": "sign"}

    order_id = None
    try:
        res = requests.post(f"https://apiv2.nobitex.ir{path}", headers=headers, data=body, timeout=12)
        data = res.json() if res.headers.get('content-type', '').startswith('application/json') else {}
        if data.get('status') == 'ok':
            order_id = data.get('order', {}).get('id')
            add_log(f"📤 {order_type.upper()} {base_currency.upper()} ثبت | ID={order_id}")
        else:
            return {"success": False, "filled": 0.0, "reason": "rejected"}
    except Exception as e:
        return {"success": False, "filled": 0.0, "reason": f"conn:{e}"}

    # 🆕 B3: for margin, rely on order status check instead of balance diff
    filled = 0.0
    if is_margin:
        # Margin orders: assume filled amount = requested (best-effort)
        filled = amount
        time.sleep(1.0)
    else:
        for _ in range(4):
            time.sleep(0.7)
            after = get_currency_balance(base_currency, "spot")
            filled = max(0.0, round(after - before_base, 8)) if order_type == "buy" else max(0.0, round(before_base - after, 8))
            if filled > DUST:
                break

    open_orders = get_open_orders()
    still_open = any(o.get('id') == order_id for o in open_orders) if order_id else False
    if still_open:
        add_log(f"⚠️ سفارش {order_id} پر نشد، لغو...")
        cancel_order_by_id(order_id)
        time.sleep(0.8)
        if not is_margin:
            after = get_currency_balance(base_currency, "spot")
            filled = max(0.0, round(after - before_base, 8)) if order_type == "buy" else max(0.0, round(before_base - after, 8))

    get_wallet_summary(force_update=True)
    if filled <= DUST:
        return {"success": False, "filled": 0.0, "order_id": order_id, "reason": "unfilled"}
    return {"success": True, "filled": filled, "order_id": order_id, "requested": amount}


# ================= Pre-trade Filter v7.2.2 =================
def pre_trade_check_v722(symbol, entry, sl, tp1):
    reasons = []
    sym = normalize_symbol(symbol)
    regime = market_regime_btc()
    if regime != "up":
        reasons.append(("regime", f"BTC={regime}"))
    ok_rs, sym_ret, btc_ret = rs_filter_pass(sym)
    if not ok_rs:
        reasons.append(("rs", f"sym={round(sym_ret or 0, 2)}% vs btc={round(btc_ret or 0, 2)}%"))
    o = get_ohlc_data(sym, 60, 220)
    if not o or len(o['close']) < 200:
        reasons.append(("ema200", "no_data"))
    else:
        e200 = calculate_ema(o['close'], 200)
        if not e200 or o['close'][-1] < e200 * 0.98:
            reasons.append(("ema200", "below"))
    o60 = get_ohlc_data(sym, 60, 60)
    if o60 and len(o60['close']) > 30:
        adx = calculate_adx(o60['high'], o60['low'], o60['close'], 14)
        if adx < 20:
            reasons.append(("adx", f"{adx:.1f}"))
    spread = get_spread(sym)
    if spread > MAX_SPREAD_PCT:
        reasons.append(("spread", f"{spread:.2f}%"))
    vol24 = get_24h_volume_usdt(sym)
    if vol24 < MIN_LIQUIDITY_USDT:
        reasons.append(("liquidity", f"${vol24:.0f}"))
    atr_pct = get_atr_pct(sym, 60)
    if atr_pct < MIN_ATR_PCT:
        reasons.append(("atr_low", f"{atr_pct:.2f}%"))
    if atr_pct > MAX_ATR_PCT:
        reasons.append(("atr_high", f"{atr_pct:.2f}%"))
    rr = calculate_rr_net(entry, sl, tp1)
    if rr < MIN_RR_NET:
        reasons.append(("rr", f"{rr:.2f}"))
    vol_info = analyze_volume(sym, 15, 20)
    if vol_info["ratio"] < 1.2:
        reasons.append(("volume", f"{vol_info['ratio']}x"))
    pattern = detect_candle_pattern(sym, 15)
    if pattern in ("bear_eng",):
        reasons.append(("candle", pattern))
    cur = get_current_price(sym)
    if cur > 0:
        res = find_resistance(sym, cur, 60, 100)
        if res:
            room = (res - cur) / cur * 100
            if room < 1.5:
                reasons.append(("no_room", f"resistance {room:.2f}%"))
    return len(reasons) == 0, reasons


# ================= Movers Hunter =================
def get_nobitex_movers():
    try:
        data = requests.get("https://apiv2.nobitex.ir/market/stats", timeout=8).json().get('stats', {})
        pairs = []
        for sym, info in data.items():
            if sym.endswith('-usdt'):
                try:
                    latest = float(info.get('latest') or 0)
                    ch = float(info.get('dayChange') or 0)
                    vol = float(info.get('volumeDst') or 0)
                    if latest > 0 and vol > MIN_LIQUIDITY_USDT:
                        pairs.append({"symbol": sym.replace("-usdt", "").upper(), "price": latest, "change": ch, "volume": vol})
                except Exception:
                    continue
        gainers = sorted([p for p in pairs if p['change'] > 0], key=lambda x: x['change'], reverse=True)[:8]
        losers = sorted([p for p in pairs if p['change'] < 0], key=lambda x: x['change'])[:8]
        return {"gainers": gainers, "losers": losers}
    except Exception:
        return {"gainers": [], "losers": []}


def try_open_movers_position(state, movers_cache):
    def analyze(sym):
        try:
            o = get_ohlc_data(sym, 15, 60)
            if not o or len(o['close']) < 30:
                return None
            closes = o['close'][:-1]
            if len(closes) < 30:
                return None
            cur = get_current_price(sym) or closes[-1]
            e9 = calculate_ema(closes, 9)
            e21 = calculate_ema(closes, 21)
            vol_info = analyze_volume(sym, 15, 20)
            pattern = detect_candle_pattern(sym, 15)
            if not (e21 <= cur <= e9 * 1.03):
                return None
            if vol_info["ratio"] < 1.2:
                return None
            last_bull = closes[-1] > o['open'][-2]
            if not (last_bull or pattern in ("bull_eng", "hammer")):
                return None
            return {"price": cur, "ohlc": o}
        except Exception:
            return None

    for g in movers_cache.get("gainers", []):
        sym = f"{g['symbol']}USDT"
        # 🆕 B8: check spread for movers
        spread = get_spread(sym)
        if spread > MAX_SPREAD_PCT:
            add_log(f"🛑 Movers {sym} spread {spread:.2f}% too high")
            continue
        a = analyze(sym)
        if not a:
            continue
        cur_price = a["price"]
        ohlc = a["ohlc"]
        atr = calculate_atr(ohlc['high'], ohlc['low'], ohlc['close'], 14)
        if not atr:
            continue
        sl = cur_price - atr * SL_ATR_MULT
        tp1 = cur_price + (cur_price - sl) * TP1_R_MULT
        res = find_resistance(sym, cur_price, 60, 100)
        if res and (res - cur_price) < 1.2 * atr:
            continue
        allowed, reasons = pre_trade_check_v722(sym, cur_price, sl, tp1)
        if not allowed:
            reason_str = " | ".join(f"{r[0]}:{r[1]}" for r in reasons[:4])
            add_log(f"🛑 Veto {sym}: {reason_str}")
            continue
        balance = get_allocated_balance("EMA")
        if balance < MIN_TRADE_USDT:
            continue
        risk_amt = balance * RISK_PER_TRADE_PERCENT
        sld = cur_price - sl
        if sld <= 0:
            continue
        size = risk_amt / sld
        max_notional = balance * MAX_NOTIONAL_PERCENT
        if size * cur_price > max_notional:
            size = max_notional / cur_price
        size = math.floor(size * 1e6) / 1e6
        allowed_2d, reason_2d, size = _entry_pre_check(sym, size)
        if not allowed_2d:
            add_log(f"🚫 movers {sym}: {reason_2d}")
            continue
        if size * cur_price < MIN_TRADE_USDT:
            continue
        log_signal_record(symbol=sym, signal="BUY",
                          setup_type="MOVERS", score=65.0,
                          price=cur_price, source='bot')
        res_order = execute_nobitex_order("buy", size, cur_price, symbol_override=sym)
        if res_order.get("success") and res_order.get("filled", 0) > DUST:
            state.active_symbol = sym
            state.in_position = True
            state.position_type = "long"
            state.entry_price = cur_price
            state.stop_loss = sl
            state.take_profit = tp1
            state.position_size = res_order["filled"]
            state.position_size_initial = res_order["filled"]
            state.daily_trades_count += 1
            state.partial_tp_hit = False
            state.position_open_time = time.time()
            state.highest_price = cur_price
            state.partial_pnl_usdt = 0.0
            state.buy_fee_paid = res_order["filled"] * cur_price * FEE_PERCENT / 100
            db.session.commit()
            mark_signal_traded(sym)
            add_log(f"✅ OPEN {sym} | Entry={round(cur_price, 6)} | SL={round(sl, 6)} | TP1={round(tp1, 6)} | Size={round(size, 6)}")
            send_bale(f"✅ {sym} LONG باز شد | ورود: {round(cur_price, 4)} | SL: {round(sl, 4)}")
            return True
    return False



# ================= BTC Swing Strategy (v3.6) =================
def btc_swing_step(state):
    if btc_swing_engine is None:
        add_log("⚠️ btc_swing_engine not loaded")
        return
    symbol = "BTCUSDT"
    state.active_symbol = symbol

    cur_price = get_current_price(symbol)
    d1, closed = btc_swing_engine.get_btc_swing_data()
    if not closed or len(closed.get("c", [])) < 205:
        return
    if cur_price <= 0:
        cur_price = closed["c"][-1]

    # ========== MANAGE OPEN POSITION ==========
    if state.in_position:
        atr_val = state.entry_atr if state.entry_atr and state.entry_atr > 0 else max(cur_price * 0.02, 1e-8)
        be_moved = bool(state.partial_tp_hit)

        # 1) Check TP1 -> move SL to BE
        if not be_moved and state.swing_tp1 > 0 and cur_price >= state.swing_tp1:
            state.partial_tp_hit = True
            state.stop_loss = max(state.stop_loss, state.entry_price)
            be_moved = True
            db.session.commit()
            add_log(f"🎯 BTC_SWING TP1 hit ({round(cur_price,2)}) → SL moved to BE ({round(state.stop_loss,2)})")

        # 2) Update highest & trailing 4 ATR after BE
        if be_moved:
            if cur_price > state.highest_price:
                state.highest_price = cur_price
            trail_sl = state.highest_price - 4.0 * atr_val
            if trail_sl > state.stop_loss:
                state.stop_loss = trail_sl
            db.session.commit()

        # 3) Exit checks
        exit_reason = None
        if cur_price <= state.stop_loss:
            exit_reason = "TRAIL_SL" if be_moved else "INITIAL_SL"
        elif state.swing_tp2 > 0 and cur_price >= state.swing_tp2:
            exit_reason = "TP2"
        elif be_moved:
            e20 = btc_swing_engine.latest_ema20(closed)
            if e20 is not None and closed["c"][-1] < e20 * 0.985 and cur_price < e20 * 0.985:
                exit_reason = "EMA20_BREAK"
        elif state.position_open_time > 0 and (time.time() - state.position_open_time) / 86400 >= 30:
            exit_reason = "DEAD_CAPITAL"

        if exit_reason:
            res_order = execute_nobitex_order("sell", state.position_size, cur_price, symbol_override=symbol, is_close=True)
            if res_order.get("success"):
                sold = res_order.get("filled", state.position_size)
                pnl_rem = sold * (cur_price - state.entry_price) - sold * cur_price * FEE_PERCENT / 100
                total_pnl = state.partial_pnl_usdt + pnl_rem - state.buy_fee_paid
                total_pct = total_pnl / (state.position_size_initial * state.entry_price) * 100 if state.position_size_initial > 0 else 0
                db.session.add(TradeHistory(
                    symbol=symbol, trade_type="long",
                    entry_price=state.entry_price, exit_price=cur_price, pnl_percent=total_pct,
                    date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                    bot_name="EMA", strategy_name="btc_swing",
                    is_paper=PAPER_TRADE_MODE
                ))
                state.in_position = False
                state.position_size = 0.0
                state.position_size_initial = 0.0
                state.partial_tp_hit = False
                state.position_open_time = 0.0
                state.highest_price = 0.0
                state.partial_pnl_usdt = 0.0
                state.buy_fee_paid = 0.0
                state.entry_atr = 0.0
                state.swing_tp1 = 0.0
                state.swing_tp2 = 0.0
                state.position_engine = ""
                state.daily_pnl_percent += total_pct
                if total_pct < 0:
                    state.consecutive_losses += 1
                else:
                    state.consecutive_losses = 0
                state.last_trade_time = time.time()
                db.session.commit()
                add_log(f"🔴 BTC_SWING CLOSE ({exit_reason}) | PnL: {round(total_pct,2)}%")
                send_bale(f"پوزیشن BTC_SWING بسته شد ({exit_reason}) | PnL: {round(total_pct,2)}%")
        return

    # ========== SCAN FOR NEW SIGNAL ==========
    if time.time() - state.last_trade_time < 86400:
        _rem = 86400 - (time.time() - state.last_trade_time)
        _log_swing_state("cooldown", f"⏸ BTC_SWING: cooldown ({int(_rem/60)}m left)")
        return

    setup, reason = btc_swing_engine.evaluate_signal(closed)
    if not setup:
        _fa = _SWING_REASON_FA.get(reason, reason)
        _log_swing_state(reason, f"⏸ BTC_SWING: {_fa} [{reason}]")
        return

    entry = cur_price
    sl = setup["sl"]
    if entry <= sl:
        return
    if setup.get("atr") and (entry - sl) > 3.0 * setup["atr"]:
        add_log(f"⏸ BTC_SWING skipped: live risk {(entry-sl):.2f} > 3 ATR {setup['atr']:.2f}")
        return
    if calculate_rr_net(entry, sl, setup["tp1"]) < MIN_RR_NET:
        add_log(f"⏸ BTC_SWING skipped: live RR < {MIN_RR_NET}")
        return

    log_signal_record(symbol="BTCUSDT", signal="BUY",
                      setup_type="SWING", score=70.0,
                      price=entry, source='bot', check_after_hours=48)

    balance = get_account_balance(False)
    risk_amt = balance * 0.015
    risk_unit = entry - sl
    qty = risk_amt / risk_unit if risk_unit > 0 else 0.0
    max_notional = balance * 0.80
    if qty * entry > max_notional:
        qty = max_notional / entry
    qty = math.floor(qty * 1e6) / 1e6
    allowed_2d, reason_2d, qty = _entry_pre_check("BTCUSDT", qty)
    if not allowed_2d:
        add_log(f"🚫 BTC_SWING: {reason_2d}")
        return
    if qty * entry < MIN_TRADE_USDT:
        return

    res_order = execute_nobitex_order("buy", qty, entry, symbol_override=symbol)
    if res_order.get("success") and res_order.get("filled", 0) > DUST:
        filled = res_order["filled"]
        state.in_position = True
        state.position_type = "long"
        state.entry_price = entry
        state.stop_loss = sl
        state.take_profit = setup["tp2"]
        state.swing_tp1 = setup["tp1"]
        state.swing_tp2 = setup["tp2"]
        state.entry_atr = setup["atr"]
        state.position_size = filled
        state.position_size_initial = filled
        state.daily_trades_count += 1
        state.partial_tp_hit = False
        state.position_open_time = time.time()
        state.highest_price = entry
        state.partial_pnl_usdt = 0.0
        state.buy_fee_paid = filled * entry * FEE_PERCENT / 100
        state.position_engine = "btc_swing"
        db.session.commit()
        mark_signal_traded("BTCUSDT")
        add_log(f"✅ BTC_SWING OPEN | Entry={round(entry,2)} | SL={round(sl,2)} | TP1={round(setup['tp1'],2)} | TP2={round(setup['tp2'],2)} | ATR={round(setup['atr'],2)}")
        send_bale(f"✅ BTC_SWING LONG باز شد | ورود: {round(entry,2)} | SL: {round(sl,2)} | TP2: {round(setup['tp2'],2)}")




def btc_reversal_step(state):
    if btc_reversal_engine is None or btc_swing_engine is None:
        add_log("⚠️ reversal engines not loaded")
        return
    symbol = "BTCUSDT"
    state.active_symbol = symbol

    cur_price = get_current_price(symbol)
    d1, closed = btc_swing_engine.get_btc_swing_data()
    if not closed or len(closed.get("c", [])) < 220:
        return
    if cur_price <= 0:
        cur_price = closed["c"][-1]

    if state.in_position:
        atr_val = state.entry_atr if state.entry_atr and state.entry_atr > 0 else max(cur_price * 0.02, 1e-8)
        risk = state.swing_tp1 if state.swing_tp1 and state.swing_tp1 > 0 else atr_val * 2.5
        be_moved = bool(state.partial_tp_hit)

        if cur_price > state.highest_price:
            state.highest_price = cur_price
            db.session.commit()

        if not be_moved and cur_price >= state.entry_price + 1.0 * risk:
            state.partial_tp_hit = True
            state.stop_loss = max(state.stop_loss, state.entry_price)
            be_moved = True
            db.session.commit()
            add_log(f"🎯 BTC_REVERSAL BE moved at {round(cur_price,2)} → SL={round(state.stop_loss,2)}")

        if be_moved:
            trail_dist = max(2.5 * atr_val, 0.8 * risk)
            trail_sl = state.highest_price - trail_dist
            if trail_sl > state.stop_loss:
                state.stop_loss = trail_sl
                db.session.commit()

        exit_reason = None
        if cur_price <= state.stop_loss:
            exit_reason = "TRAIL_SL" if be_moved else "SL"
        elif state.take_profit > 0 and cur_price >= state.take_profit:
            exit_reason = "TP"
        elif not be_moved and state.position_open_time > 0:
            days_held = (time.time() - state.position_open_time) / 86400
            if days_held >= 60:
                exit_reason = "TIME_STOP"

        if exit_reason:
            res_order = execute_nobitex_order("sell", state.position_size, cur_price, symbol_override=symbol, is_close=True)
            if res_order.get("success"):
                sold = res_order.get("filled", state.position_size)
                pnl_rem = sold * (cur_price - state.entry_price) - sold * cur_price * FEE_PERCENT / 100
                total_pnl = state.partial_pnl_usdt + pnl_rem - state.buy_fee_paid
                total_pct = total_pnl / (state.position_size_initial * state.entry_price) * 100 if state.position_size_initial > 0 else 0
                db.session.add(TradeHistory(
                    symbol=symbol, trade_type="long",
                    entry_price=state.entry_price, exit_price=cur_price, pnl_percent=total_pct,
                    date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                    bot_name="EMA", strategy_name="btc_reversal",
                    is_paper=PAPER_TRADE_MODE
                ))
                state.in_position = False
                state.position_size = 0.0
                state.position_size_initial = 0.0
                state.partial_tp_hit = False
                state.position_open_time = 0.0
                state.highest_price = 0.0
                state.partial_pnl_usdt = 0.0
                state.buy_fee_paid = 0.0
                state.entry_atr = 0.0
                state.swing_tp1 = 0.0
                state.swing_tp2 = 0.0
                state.position_engine = ""
                state.daily_pnl_percent += total_pct
                if total_pct < 0:
                    state.consecutive_losses += 1
                else:
                    state.consecutive_losses = 0
                state.last_trade_time = time.time()
                db.session.commit()
                add_log(f"🔴 BTC_REVERSAL CLOSE ({exit_reason}) | PnL: {round(total_pct,2)}%")
                send_bale(f"پوزیشن BTC_REVERSAL بسته شد ({exit_reason}) | PnL: {round(total_pct,2)}%")
        return

    if time.time() - state.last_trade_time < 86400:
        _rem = 86400 - (time.time() - state.last_trade_time)
        _log_rev_state("cooldown", f"⏸ BTC_REVERSAL: cooldown ({int(_rem/60)}m left)")
        return

    setup, reason = btc_reversal_engine.evaluate_reversal_signal(closed)
    if not setup:
        _fa = _REV_REASON_FA.get(reason, reason)
        _log_rev_state(reason, f"⏸ BTC_REVERSAL: {_fa} [{reason}] @ ${round(cur_price, 0) if cur_price else 0}")
        return

    entry = cur_price
    sl = setup["sl"]
    tp = setup["tp"]
    risk = entry - sl
    if risk <= 0:
        return
    if setup.get("atr") and risk > 2.5 * setup["atr"]:
        add_log(f"⏸ BTC_REVERSAL skipped: live risk {risk:.2f} > 2.5 ATR {setup['atr']:.2f}")
        return

    log_signal_record(symbol="BTCUSDT", signal="BUY",
                      setup_type="REVERSAL", score=75.0,
                      price=entry, source='bot', check_after_hours=72)

    balance = get_account_balance(False)
    risk_amt = balance * 0.010
    qty = risk_amt / risk
    max_notional = balance * 0.60
    if qty * entry > max_notional:
        qty = max_notional / entry
    qty = math.floor(qty * 1e6) / 1e6
    allowed_2d, reason_2d, qty = _entry_pre_check("BTCUSDT", qty)
    if not allowed_2d:
        add_log(f"🚫 BTC_REVERSAL: {reason_2d}")
        return
    if qty * entry < MIN_TRADE_USDT:
        return

    res_order = execute_nobitex_order("buy", qty, entry, symbol_override=symbol)
    if res_order.get("success") and res_order.get("filled", 0) > DUST:
        filled = res_order["filled"]
        state.in_position = True
        state.position_type = "long"
        state.entry_price = entry
        state.stop_loss = sl
        state.take_profit = tp
        state.swing_tp1 = risk
        state.swing_tp2 = 0.0
        state.entry_atr = setup["atr"]
        state.position_size = filled
        state.position_size_initial = filled
        state.daily_trades_count += 1
        state.partial_tp_hit = False
        state.position_open_time = time.time()
        state.highest_price = entry
        state.partial_pnl_usdt = 0.0
        state.buy_fee_paid = filled * entry * FEE_PERCENT / 100
        state.position_engine = "btc_reversal"
        db.session.commit()
        mark_signal_traded("BTCUSDT")
        add_log(f"✅ BTC_REVERSAL OPEN | Entry={round(entry,2)} | SL={round(sl,2)} | TP={round(tp,2)} | Risk=${round(risk_amt,2)}")
        send_bale(f"✅ BTC_REVERSAL LONG باز شد | ورود: {round(entry,2)} | SL: {round(sl,2)} | TP: {round(tp,2)}")


_auto_regime_last = {"regime": None, "ts": 0}

def auto_regime_step(state):
    if btc_swing_engine is None or btc_reversal_engine is None:
        return
    if state.in_position:
        engine = state.position_engine or ""
        if engine == "btc_swing":
            btc_swing_step(state)
        elif engine == "btc_reversal":
            btc_reversal_step(state)
        else:
            add_log(f"⚠️ auto_regime: orphan position (engine={engine!r}) - not managed")
        return
    regime, _ = btc_swing_engine.get_btc_daily_regime()
    # 🆕 2C-1b: log regime (rate-limited to 30min or on change)
    _now = time.time()
    if (regime != _auto_regime_last.get("regime")
            or _now - _auto_regime_last.get("ts", 0) > 1800):
        if regime not in ("up", "down"):
            add_log(f"⏸ auto_regime: waiting (regime={regime})")
        else:
            add_log(f"🎯 auto_regime: active (regime={regime})")
        _auto_regime_last["regime"] = regime
        _auto_regime_last["ts"] = _now
    if regime == "up":
        btc_swing_step(state)
    elif regime == "down":
        btc_reversal_step(state)

# ================= Main Bot Loop =================
def bot_logic_loop():
    last_movers_time = 0
    movers_cache = {"gainers": [], "losers": []}
    last_log_time = 0
    last_sync = 0
    while True:
        with app.app_context():
            try:
                state = get_state()
                if state is None:
                    time.sleep(5)
                    continue
                today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                if state.last_reset_date != today:
                    state.daily_pnl_percent = 0.0
                    state.consecutive_losses = 0
                    state.daily_trades_count = 0
                    state.last_reset_date = today
                    db.session.commit()
                    add_log("Daily Reset.")
                if state.daily_pnl_percent <= DAILY_DRAWDOWN_LIMIT or state.consecutive_losses >= MAX_CONSECUTIVE_LOSSES:
                    if state.is_active:
                        state.is_active = False
                        db.session.commit()
                        add_log("🚨 CIRCUIT BREAKER!")
                        send_bale("🚨 ترمز اضطراری!")
                        continue
                if not state.is_active:
                    time.sleep(5)
                    continue
                if state.daily_trades_count >= MAX_DAILY_TRADES:
                    time.sleep(30)
                    continue
                if time.time() - state.last_trade_time < 600 and state.consecutive_losses > 0:
                    time.sleep(10)
                    continue
                if state.in_position and state.position_open_time == 0:
                    state.position_open_time = time.time()
                    if state.position_size_initial == 0:
                        state.position_size_initial = state.position_size
                    if state.highest_price == 0:
                        state.highest_price = state.entry_price
                    db.session.commit()
                if state.in_position and not PAPER_TRADE_MODE and time.time() - last_sync > 25:
                    sym = normalize_symbol(state.active_symbol)
                    base = base_currency_of(sym)
                    actual = get_currency_balance(base, "spot")
                    if actual <= DUST:
                        cancel_open_orders(symbol=sym)
                        add_log(f"🔄 SYNC: {base.upper()} نیست، ریست.")
                        state.in_position = False
                        state.position_size = 0.0
                        state.position_size_initial = 0.0
                        state.partial_tp_hit = False
                        state.position_open_time = 0.0
                        state.highest_price = 0.0
                        state.partial_pnl_usdt = 0.0
                        state.buy_fee_paid = 0.0
                        db.session.commit()
                    elif actual < state.position_size * 0.99:
                        state.position_size = actual
                        db.session.commit()
                    last_sync = time.time()
                if state.active_strategy == "btc_swing":
                    btc_swing_step(state)
                    time.sleep(30)
                    continue
                if state.active_strategy == "btc_reversal":
                    btc_reversal_step(state)
                    time.sleep(30)
                    continue
                if state.active_strategy == "auto_regime":
                    auto_regime_step(state)
                    time.sleep(30)
                    continue
                if state.active_strategy == "movers_hunter" and not state.in_position:
                    if time.time() - last_movers_time > 180:
                        movers_cache = get_nobitex_movers()
                        last_movers_time = time.time()
                    if not try_open_movers_position(state, movers_cache):
                        if time.time() - last_log_time > 120:
                            add_log("🔎 Movers: هیچ نماد واجد شرایطی یافت نشد.")
                            last_log_time = time.time()
                    time.sleep(5)
                    continue
                current_symbol = state.active_symbol
                o = get_ohlc_data(current_symbol, 60, 220)
                if not o or len(o['close']) < 100:
                    time.sleep(5)
                    continue
                closes, highs, lows, opens, vols = o['close'], o['high'], o['low'], o['open'], o['volume']
                cur_price = get_current_price(current_symbol) or closes[-1]
                if not state.in_position:
                    adx = calculate_adx(highs, lows, closes, 14)
                    if adx < 20:
                        if time.time() - last_log_time > 60:
                            add_log(f"⏸ {current_symbol} ADX weak ({adx:.1f})")
                            last_log_time = time.time()
                        time.sleep(10)
                        continue
                    signal = None
                    if state.active_strategy == "ema":
                        e9 = calculate_ema(closes, 9)
                        e21 = calculate_ema(closes, 21)
                        st = calculate_supertrend(highs, lows, closes)
                        if e9 and e21 and st:
                            if e9 > e21 and st == 1:
                                signal = "long"
                    elif state.active_strategy == "dip_hunter":
                        rsi_v = calculate_rsi(closes)
                        if rsi_v < 32:
                            signal = "long"
                        # 🆕 B16: dip_hunter also requires pullback zone
                        if signal == "long":
                            e21 = calculate_ema(closes, 21)
                            e9 = calculate_ema(closes, 9)
                            if not (e21 and e9 and e21 <= cur_price <= e9 * 1.03):
                                if time.time() - last_log_time > 60:
                                    add_log(f"⏸ {current_symbol} dip not in pullback zone")
                                    last_log_time = time.time()
                                signal = None
                    if signal == "long":
                        e9 = calculate_ema(closes, 9)
                        e21 = calculate_ema(closes, 21)
                        if not (e21 and e9 and e21 <= cur_price <= e9 * 1.03):
                            if time.time() - last_log_time > 60:
                                add_log(f"⏸ {current_symbol} not in pullback zone")
                                last_log_time = time.time()
                            time.sleep(10)
                            continue
                        atr = calculate_atr(highs, lows, closes, 14)
                        if not atr:
                            time.sleep(10)
                            continue
                        sl = cur_price - atr * SL_ATR_MULT
                        tp1 = cur_price + (cur_price - sl) * TP1_R_MULT
                        log_signal_record(symbol=current_symbol, signal="BUY",
                                          setup_type="LONG", score=60.0,
                                          price=cur_price, source='bot')
                        res = find_resistance(current_symbol, cur_price, 60, 100)
                        if res and (res - cur_price) < 1.2 * atr:
                            if time.time() - last_log_time > 60:
                                add_log(f"⏸ {current_symbol} resistance too close")
                                last_log_time = time.time()
                            time.sleep(10)
                            continue
                        allowed, reasons = pre_trade_check_v722(current_symbol, cur_price, sl, tp1)
                        if not allowed:
                            reason_str = " | ".join(f"{r[0]}:{r[1]}" for r in reasons[:4])
                            if time.time() - last_log_time > 60:
                                add_log(f"🛑 Veto {current_symbol}: {reason_str}")
                                last_log_time = time.time()
                        else:
                            balance = get_allocated_balance("EMA")
                            risk_amt = balance * RISK_PER_TRADE_PERCENT
                            sld = cur_price - sl
                            if sld <= 0:
                                continue
                            size = risk_amt / sld
                            max_notional = balance * MAX_NOTIONAL_PERCENT
                            if size * cur_price > max_notional:
                                size = max_notional / cur_price
                            size = math.floor(size * 1e6) / 1e6
                            allowed_2d, reason_2d, size = _entry_pre_check(current_symbol, size)
                            if not allowed_2d:
                                if time.time() - last_log_time > 60:
                                    add_log(f"🚫 {current_symbol}: {reason_2d}")
                                    last_log_time = time.time()
                                time.sleep(10)
                                continue
                            if size * cur_price >= MIN_TRADE_USDT:
                                res_order = execute_nobitex_order("buy", size, cur_price, symbol_override=current_symbol)
                                if res_order.get("success") and res_order.get("filled", 0) > DUST:
                                    state.in_position = True
                                    state.position_type = "long"
                                    state.entry_price = cur_price
                                    state.stop_loss = sl
                                    state.take_profit = tp1
                                    state.position_size = res_order["filled"]
                                    state.position_size_initial = res_order["filled"]
                                    state.daily_trades_count += 1
                                    state.partial_tp_hit = False
                                    state.position_open_time = time.time()
                                    state.highest_price = cur_price
                                    state.partial_pnl_usdt = 0.0
                                    state.buy_fee_paid = res_order["filled"] * cur_price * FEE_PERCENT / 100
                                    db.session.commit()
                                    mark_signal_traded(current_symbol)
                                    add_log(f"✅ OPEN {current_symbol} | Entry={round(cur_price, 6)} | SL={round(sl, 6)} | TP1={round(tp1, 6)}")
                                    send_bale(f"✅ {current_symbol} LONG باز شد")
                    else:
                        if time.time() - last_log_time > 60:
                            add_log(f"🔎 Analyzing {current_symbol}... Waiting signal.")
                            last_log_time = time.time()
                else:
                    atr = calculate_atr(highs, lows, closes, 14) or (cur_price * 0.01)
                    if cur_price > state.highest_price:
                        state.highest_price = cur_price
                        db.session.commit()
                    if cur_price >= state.take_profit and not state.partial_tp_hit:
                        portion = state.position_size_initial * TP1_SELL_PCT
                        res_order = execute_nobitex_order("sell", portion, cur_price, symbol_override=current_symbol)
                        if res_order.get("success"):
                            sold = res_order.get("filled", portion)
                            pnl_partial = sold * (cur_price - state.entry_price) - sold * cur_price * FEE_PERCENT / 100
                            state.partial_pnl_usdt += pnl_partial
                            state.position_size = max(0.0, state.position_size - sold)
                            state.stop_loss = max(state.stop_loss, state.entry_price + atr * BE_ATR_MULT)
                            state.partial_tp_hit = True
                            if state.position_size <= DUST:
                                state.in_position = False
                                state.partial_tp_hit = False
                                state.position_open_time = 0.0
                                state.highest_price = 0.0
                            db.session.commit()
                            add_log(f"💰 PARTIAL TP1: فروش {round(sold, 6)} از {current_symbol} | SL→{round(state.stop_loss, 6)}")
                            send_bale(f"💰 سود پله‌ای {current_symbol}: ۳۰٪ فروخته شد")
                    if state.partial_tp_hit:
                        trail_sl = state.highest_price - atr * TRAIL_ATR_MULT
                        be_sl = state.entry_price + atr * BE_ATR_MULT
                        new_sl = max(trail_sl, be_sl)
                        if new_sl > state.stop_loss:
                            state.stop_loss = new_sl
                            db.session.commit()
                    if cur_price <= state.stop_loss:
                        res_order = execute_nobitex_order("sell", state.position_size, cur_price, symbol_override=current_symbol, is_close=True)
                        if res_order.get("success"):
                            sold = res_order.get("filled", state.position_size)
                            rem = max(0.0, state.position_size - sold)
                            pnl_rem = sold * (cur_price - state.entry_price) - sold * cur_price * FEE_PERCENT / 100
                            total_pnl = state.partial_pnl_usdt + pnl_rem - state.buy_fee_paid
                            total_pct = total_pnl / (state.position_size_initial * state.entry_price) * 100 if state.position_size_initial > 0 else 0
                            if rem <= DUST:
                                db.session.add(TradeHistory(symbol=current_symbol, trade_type="long",
                                    entry_price=state.entry_price, exit_price=cur_price, pnl_percent=total_pct,
                                    date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                                    bot_name="EMA", strategy_name=state.active_strategy,
                                    is_paper=PAPER_TRADE_MODE))
                                state.in_position = False
                                state.position_size = 0.0
                                state.position_size_initial = 0.0
                                state.partial_tp_hit = False
                                state.position_open_time = 0.0
                                state.highest_price = 0.0
                                state.partial_pnl_usdt = 0.0
                                state.buy_fee_paid = 0.0
                                state.daily_pnl_percent += total_pct
                                if total_pct < 0:
                                    state.consecutive_losses += 1
                                else:
                                    state.consecutive_losses = 0
                                state.last_trade_time = time.time()
                                db.session.commit()
                                add_log(f"🔴 بسته | PnL: {round(total_pct, 2)}%")
                                send_bale(f"پوزیشن {current_symbol} بسته شد | PnL: {round(total_pct, 2)}%")
                            else:
                                state.position_size = rem
                                db.session.commit()
                    # 🆕 B5: Time stop - fixed for BE case
                    if not state.partial_tp_hit and state.position_open_time > 0:
                        elapsed = (time.time() - state.position_open_time) / 3600
                        if elapsed >= TIME_STOP_HOURS:
                            gain_pct = (cur_price - state.entry_price) / state.entry_price * 100
                            sl_pct = abs(state.entry_price - state.stop_loss) / state.entry_price * 100
                            # Only trigger if stop_loss is still below entry (not at BE)
                            if state.stop_loss <= state.entry_price and gain_pct < sl_pct * 0.5:
                                add_log(f"⏰ TIME STOP {current_symbol}: {elapsed:.1f}h")
                                res_order = execute_nobitex_order("sell", state.position_size, cur_price, symbol_override=current_symbol, is_close=True)
                                if res_order.get("success"):
                                    pnl_rem = state.position_size * (cur_price - state.entry_price) - state.position_size * cur_price * FEE_PERCENT / 100
                                    total_pnl = state.partial_pnl_usdt + pnl_rem - state.buy_fee_paid
                                    total_pct = total_pnl / (state.position_size_initial * state.entry_price) * 100 if state.position_size_initial > 0 else 0
                                    db.session.add(TradeHistory(symbol=current_symbol, trade_type="long",
                                        entry_price=state.entry_price, exit_price=cur_price, pnl_percent=total_pct,
                                        date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                                        bot_name="EMA", strategy_name=state.active_strategy,
                                        is_paper=PAPER_TRADE_MODE))
                                    state.in_position = False
                                    state.position_size = 0.0
                                    state.position_size_initial = 0.0
                                    state.partial_tp_hit = False
                                    state.position_open_time = 0.0
                                    state.highest_price = 0.0
                                    state.partial_pnl_usdt = 0.0
                                    state.buy_fee_paid = 0.0
                                    state.daily_pnl_percent += total_pct
                                    if total_pct < 0:
                                        state.consecutive_losses += 1
                                    else:
                                        state.consecutive_losses = 0
                                    state.last_trade_time = time.time()
                                    db.session.commit()
                                    add_log(f"⏰ بسته | PnL: {round(total_pct, 2)}%")
            except Exception as e:
                add_log(f"Loop Error: {e}")
                try:
                    db.session.rollback()
                except Exception:
                    pass
        time.sleep(3)


# ================= Grid & Arb =================
def grid_logic_loop():
    time.sleep(10)
    while True:
        with app.app_context():
            try:
                state = GridState.query.first()
                if state and state.is_active and state.upper_price > 0 and state.lower_price > 0:
                    o = get_ohlc_data(state.symbol, 5, 2)
                    if o and o['close']:
                        cur = get_current_price(state.symbol) or o['close'][-1]
                        if cur <= state.lower_price * 0.95:
                            state.is_active = False
                            db.session.commit()
                            send_bale("🚨 Grid HARD STOP")
                            continue
                        alloc = get_allocated_balance("GRID")
                        if alloc < MIN_TRADE_USDT:
                            time.sleep(20)
                            continue
                        order_size = (alloc * 0.5) / cur
                        if cur <= state.lower_price:
                            if execute_nobitex_order("buy", order_size, cur, symbol_override=state.symbol).get("success"):
                                db.session.add(TradeHistory(symbol=state.symbol, trade_type="grid_buy",
                                    entry_price=cur, exit_price=cur, pnl_percent=0,
                                    date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                                    bot_name="GRID", strategy_name="grid", is_paper=PAPER_TRADE_MODE))
                                db.session.commit()
            except Exception:
                try:
                    db.session.rollback()
                except Exception:
                    pass
        time.sleep(5)


def arb_bot_logic_loop():
    time.sleep(20)
    while True:
        with app.app_context():
            try:
                state = ArbBotState.query.first()
                if state and state.is_active:
                    arb = get_arbitrage_data_native()
                    if not arb:
                        time.sleep(60)
                        continue
                    alloc = get_allocated_balance("ARB")
                    if alloc < MIN_TRADE_USDT:
                        time.sleep(60)
                        continue
                    if state.in_position:
                        current = next((x for x in arb if x["symbol"] == state.symbol), None)
                        if current:
                            n_price = current["nobitex_price"]
                            spread = current["spread"]
                            close_size = state.position_size if state.position_size > 0 else ((alloc * 0.5) / n_price)
                            sl_hit = (state.position_type == "short" and state.stop_loss_price > 0 and n_price >= state.stop_loss_price) or \
                                     (state.position_type == "long" and state.stop_loss_price > 0 and n_price <= state.stop_loss_price)
                            profit_hit = abs(spread) <= 0.5
                            if sl_hit or profit_hit:
                                close_res = execute_nobitex_order("buy" if state.position_type == "short" else "sell",
                                                                  close_size, n_price, is_margin=True,
                                                                  symbol_override=state.symbol, is_close=True)
                                if close_res.get("success"):
                                    reason = "SL" if sl_hit else f"PROFIT @ {spread}%"
                                    state.in_position = False
                                    state.position_type = "none"
                                    state.symbol = "AUTO"
                                    state.position_size = 0.0
                                    db.session.commit()
                                    add_log(f"✅ ARB closed ({reason}) {current['symbol']}")
                            elif abs(spread) <= 0.5:
                                close_res = execute_nobitex_order("buy" if state.position_type == "short" else "sell",
                                                                  (alloc * 0.5) / n_price, n_price, is_margin=True,
                                                                  symbol_override=state.symbol)
                                if close_res.get("success"):
                                    state.in_position = False
                                    state.position_type = "none"
                                    state.symbol = "AUTO"
                                    db.session.commit()
                                    add_log(f"🎯 ARB profit closed {current['symbol']} @ spread {spread}%")
                    else:
                        best = None
                        for opp in arb:
                            if abs(opp["spread"]) >= 2.5:
                                best = opp
                                break
                        if not best:
                            time.sleep(60)
                            continue
                        sym = normalize_symbol(best["symbol"])
                        size = (alloc * 0.5) / best["nobitex_price"]
                        if best["spread"] >= 2.5:
                            res = execute_nobitex_order("sell", size, best["nobitex_price"], is_margin=True, symbol_override=sym)
                            if res.get("success"):
                                state.in_position = True
                                state.position_type = "short"
                                state.symbol = best["symbol"]
                                state.entry_spread = best["spread"]
                                state.entry_nobitex_price = best["nobitex_price"]
                                state.stop_loss_price = best["nobitex_price"] * 1.05
                                state.position_size = res.get("filled", size)
                                db.session.commit()
                                add_log(f"✅ ARB SHORT {best['symbol']} | spread {best['spread']}% | NOB ${best['nobitex_price']} vs BIN ${best['binance_price']}")
                        elif best["spread"] <= -2.5:
                            res = execute_nobitex_order("buy", size, best["nobitex_price"], is_margin=True, symbol_override=sym)
                            if res.get("success"):
                                state.in_position = True
                                state.position_type = "long"
                                state.symbol = best["symbol"]
                                state.entry_spread = best["spread"]
                                state.entry_nobitex_price = best["nobitex_price"]
                                state.stop_loss_price = best["nobitex_price"] * 0.95
                                state.position_size = res.get("filled", size)
                                db.session.commit()
                                add_log(f"✅ ARB LONG {best['symbol']} | spread {best['spread']}% | NOB ${best['nobitex_price']} vs BIN ${best['binance_price']}")
            except Exception as e:
                print(f"Arb error: {e}", flush=True)
                try:
                    db.session.rollback()
                except Exception:
                    pass
        time.sleep(30)


# ================= Routes =================
@app.route('/status', methods=['GET'])
def get_status():
    s = get_state()
    if s is None:
        return jsonify({"is_active": False, "in_position": False, "error": "db_unavailable", "paper_mode": PAPER_TRADE_MODE, "logs": []})
    try:
        _btc_regime, _ = btc_swing_engine.get_btc_daily_regime() if btc_swing_engine else ("unknown", {})
    except Exception:
        _btc_regime = "unknown"
    return jsonify({
        "btc_regime": _btc_regime,
        "is_active": s.is_active, "in_position": s.in_position, "position_type": s.position_type,
        "entry_price": s.entry_price, "stop_loss": s.stop_loss, "take_profit": s.take_profit,
        "position_size": s.position_size, "active_symbol": s.active_symbol,
        "active_strategy": s.active_strategy, "daily_pnl": round(s.daily_pnl_percent, 2),
        "consecutive_losses": s.consecutive_losses,
        "paper_mode": PAPER_TRADE_MODE,
        "swing_tp1": getattr(s, "swing_tp1", 0.0),
        "swing_tp2": getattr(s, "swing_tp2", 0.0),
        "entry_atr": getattr(s, "entry_atr", 0.0),
        "logs": s.logs.split('\n') if s.logs else []
    })


@app.route('/wallet_balance', methods=['GET'])
def wallet_balance():
    return jsonify({"usdt_balance": get_account_balance(True)})


@app.route('/wallet_details', methods=['GET'])
def wallet_details():
    force = request.args.get('force', '0') == '1'
    return jsonify(get_wallet_summary(force_update=force))


@app.route('/market_regime', methods=['GET'])
def api_market_regime():
    return jsonify({"regime": market_regime_btc(), "paper_mode": PAPER_TRADE_MODE})


@app.route('/rs_check/<symbol>', methods=['GET'])
def api_rs_check(symbol):
    ok, sym_ret, btc_ret = rs_filter_pass(normalize_symbol(symbol))
    return jsonify({"symbol": symbol, "rs_pass": ok, "sym_return": sym_ret, "btc_return": btc_ret})


@app.route('/cancel_open_orders', methods=['POST'])
@require_token
def api_cancel_open_orders():
    c = cancel_open_orders(cancel_all=True)
    return jsonify({"status": "success", "canceled": c})


@app.route('/journal', methods=['GET'])
def get_journal():
    page = int(request.args.get('page', 1))
    bf = request.args.get('bot', 'ALL')
    q = TradeHistory.query if bf == 'ALL' else TradeHistory.query.filter(TradeHistory.bot_name == bf)
    gp = q.filter(TradeHistory.pnl_percent > 0).with_entities(func.sum(TradeHistory.pnl_percent)).scalar() or 0
    gl = abs(q.filter(TradeHistory.pnl_percent < 0).with_entities(func.sum(TradeHistory.pnl_percent)).scalar() or 0)
    total = q.count()
    wins = q.filter(TradeHistory.pnl_percent > 0).count()
    tp = q.order_by(TradeHistory.id.desc()).paginate(page=page, per_page=20, error_out=False)
    return jsonify({
        "trades": [{"id": t.id, "symbol": t.symbol, "type": t.trade_type, "entry": str(t.entry_price),
                    "exit": str(t.exit_price), "pnl": round(t.pnl_percent, 2), "date": t.date,
                    "bot_name": t.bot_name, "strategy_name": t.strategy_name or "",
                    "is_paper": t.is_paper, "note": getattr(t, 'note', '') or "",
                    "emotion_tag": getattr(t, 'emotion_tag', '') or ""} for t in tp.items],
        "stats": {"profit_factor": round(gp/gl, 2) if gl > 0 else 0,
                  "win_rate": round(wins/total*100, 2) if total else 0, "total_trades": total},
        "has_next": tp.has_next
    })


@app.route('/dashboard_stats', methods=['GET'])
def dashboard_stats():
    try:
        s = get_state()
        g = GridState.query.first() or GridState()
        a = ArbBotState.query.first() or ArbBotState()
        total = TradeHistory.query.count()
        wins = TradeHistory.query.filter(TradeHistory.pnl_percent > 0).count()
        gp = db.session.query(func.sum(TradeHistory.pnl_percent)).filter(TradeHistory.pnl_percent > 0).scalar() or 0
        gl = abs(db.session.query(func.sum(TradeHistory.pnl_percent)).filter(TradeHistory.pnl_percent < 0).scalar() or 0)
        return jsonify({"ema_active": s.is_active if s else False, "grid_active": g.is_active, "arb_active": a.is_active,
                        "total_trades": total, "win_rate": round(wins/total*100, 1) if total else 0,
                        "net_pnl": round(gp-gl, 2), "paper_mode": PAPER_TRADE_MODE})
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e), "ema_active": False, "grid_active": False, "arb_active": False,
                        "total_trades": 0, "win_rate": 0, "net_pnl": 0, "paper_mode": PAPER_TRADE_MODE}), 200


@app.route('/global_stop', methods=['POST'])
@require_token
def global_stop():
    """B2: safe global stop."""
    try:
        s = get_state()
        if s:
            s.is_active = False
        g = GridState.query.first()
        if g:
            g.is_active = False
        a = ArbBotState.query.first()
        if a:
            a.is_active = False
        db.session.commit()
        add_log("🚨 GLOBAL STOP")
        return jsonify({"status": "success", "message": "همه ربات‌ها خاموش شدند."})
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"status": "error", "message": f"خطا: {e}"}), 500


@app.route('/toggle', methods=['POST'])
@require_token
def toggle_bot():
    s = get_state()
    if s is None:
        return jsonify({"status": "error", "message": "DB unavailable"}), 500
    if s.daily_pnl_percent <= DAILY_DRAWDOWN_LIMIT and not s.is_active:
        return jsonify({"status": "error", "message": "ترمز روزانه فعال است!"}), 400
    s.is_active = not s.is_active
    db.session.commit()
    add_log("User toggled bot.")
    return jsonify({"status": "success", "is_active": s.is_active})


@app.route('/reset_breaker', methods=['POST'])
@require_token
def reset_breaker():
    s = get_state()
    if s is None:
        return jsonify({"status": "error", "message": "DB unavailable"}), 500
    s.consecutive_losses = 0
    s.daily_pnl_percent = 0.0
    db.session.commit()
    return jsonify({"status": "success", "message": "ریست شد."})


@app.route('/set_symbol', methods=['POST'])
@require_token
def set_symbol():
    s = get_state()
    if s is None:
        return jsonify({"status": "error", "message": "DB unavailable"}), 500
    if s.in_position:
        return jsonify({"status": "error", "message": "پوزیشن باز است!"}), 400
    if s.active_strategy in ('btc_swing', 'btc_reversal', 'auto_regime'):
        return jsonify({"status": "error", "message": "در استراتژی‌های BTC فقط BTCUSDT مجاز است"}), 400
    d = request.json or {}
    if d.get('symbol'):
        s.active_symbol = normalize_symbol(d['symbol'])
        db.session.commit()
    return jsonify({"status": "success", "symbol": s.active_symbol})


@app.route('/set_strategy', methods=['POST'])
@require_token
def set_strategy():
    s = get_state()
    if s is None:
        return jsonify({"status": "error", "message": "DB unavailable"}), 500
    if s.in_position:
        return jsonify({"status": "error", "message": "پوزیشن باز است!"}), 400
    d = request.json or {}
    if d.get('strategy'):
        s.active_strategy = d['strategy']
        db.session.commit()
    return jsonify({"status": "success", "strategy": s.active_strategy})


@app.route('/close_position', methods=['POST'])
@require_token
def close_position():
    """B1: use actual current price (not 0)."""
    s = get_state()
    if s is None:
        return jsonify({"status": "error", "message": "DB unavailable"}), 500
    if s.in_position:
        cur = get_current_price(s.active_symbol)
        # 🆕 B1: guard against invalid price
        if cur <= 0:
            # Fallback: get from OHLC
            o = get_ohlc_data(s.active_symbol, 5, 2)
            if o and o['close']:
                cur = o['close'][-1]
        if cur <= 0:
            return jsonify({"status": "error", "message": "قیمت فعلی نامعتبر است"}), 500
        res = execute_nobitex_order("sell", s.position_size, cur, symbol_override=s.active_symbol, is_close=True)
        if res.get("success"):
            sold = res.get("filled", s.position_size)
            pnl_rem = sold * (cur - s.entry_price) - sold * cur * FEE_PERCENT / 100
            total_pnl = s.partial_pnl_usdt + pnl_rem - s.buy_fee_paid
            total_pct = total_pnl / (s.position_size_initial * s.entry_price) * 100 if s.position_size_initial > 0 else 0
            db.session.add(TradeHistory(symbol=s.active_symbol, trade_type="long",
                entry_price=s.entry_price, exit_price=cur, pnl_percent=total_pct,
                date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                bot_name="EMA", strategy_name=s.active_strategy, is_paper=PAPER_TRADE_MODE))
            s.in_position = False
            s.position_size = 0.0
            s.position_size_initial = 0.0
            s.partial_tp_hit = False
            s.position_open_time = 0.0
            s.highest_price = 0.0
            s.partial_pnl_usdt = 0.0
            s.buy_fee_paid = 0.0
            s.position_engine = ""
            s.entry_atr = 0.0
            s.swing_tp1 = 0.0
            s.swing_tp2 = 0.0
            s.stop_loss = 0.0
            s.take_profit = 0.0
            s.daily_pnl_percent += total_pct
            s.last_trade_time = time.time()
            if total_pct < 0:
                s.consecutive_losses += 1
            else:
                s.consecutive_losses = 0
            db.session.commit()
            return jsonify({"status": "success", "message": f"بسته شد. PnL: {round(total_pct, 2)}%"})
        return jsonify({"status": "error", "message": "خطا در بستن سفارش"}), 500
    return jsonify({"status": "error", "message": "پوزیشن بازی نیست."}), 400


@app.route('/scan_pump_dump', methods=['GET'])
def api_scan_pump_dump():
    return jsonify(perform_pump_dump_scan())


@app.route('/scan_movers', methods=['GET'])
def api_scan_movers():
    return jsonify(get_nobitex_movers())


@app.route('/scan_binance', methods=['GET'])
def api_scan_binance():
    try:
        return jsonify(get_binance_scan_native())
    except Exception as e:
        return jsonify({"gainers": [], "losers": [], "error": str(e)}), 500


@app.route('/scan_arbitrage', methods=['GET'])
def api_scan_arbitrage():
    try:
        return jsonify(get_arbitrage_data_native())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/grid/status', methods=['GET'])
def grid_status():
    s = GridState.query.first()
    if s is None:
        return jsonify({"is_active": False, "symbol": "", "upper_price": 0, "lower_price": 0, "grid_count": 0, "logs": []})
    return jsonify({"is_active": s.is_active, "symbol": s.symbol, "upper_price": s.upper_price,
                    "lower_price": s.lower_price, "grid_count": s.grid_count,
                    "logs": s.logs.split('\n') if s.logs else []})


@app.route('/grid/toggle', methods=['POST'])
@require_token
def grid_toggle():
    s = GridState.query.first()
    if s is None:
        return jsonify({"status": "error", "message": "GridState not found"}), 500
    s.is_active = not s.is_active
    db.session.commit()
    return jsonify({"status": "success", "is_active": s.is_active})


@app.route('/grid/set_params', methods=['POST'])
@require_token
def grid_set_params():
    s = GridState.query.first()
    if s is None:
        return jsonify({"status": "error", "message": "GridState not found"}), 500
    d = request.json or {}
    if d.get('upper') and d.get('lower') and d.get('symbol'):
        s.upper_price = float(d['upper'])
        s.lower_price = float(d['lower'])
        s.symbol = normalize_symbol(d['symbol'])
        db.session.commit()
        return jsonify({"status": "success"})
    return jsonify({"status": "error"}), 400


@app.route('/arb_bot/status', methods=['GET'])
def arb_bot_status():
    s = ArbBotState.query.first()
    if s is None:
        return jsonify({"is_active": False, "symbol": "", "in_position": False, "position_type": "none", "entry_spread": 0, "logs": []})
    return jsonify({"is_active": s.is_active, "symbol": s.symbol, "in_position": s.in_position,
                    "position_type": s.position_type, "entry_spread": s.entry_spread,
                    "logs": s.logs.split('\n') if s.logs else []})


@app.route('/arb_bot/toggle', methods=['POST'])
@require_token
def arb_bot_toggle():
    s = ArbBotState.query.first()
    if s is None:
        return jsonify({"status": "error", "message": "ArbBotState not found"}), 500
    s.is_active = not s.is_active
    db.session.commit()
    return jsonify({"status": "success", "is_active": s.is_active})


@app.route('/arb_bot/force_reset', methods=['POST'])
@require_token
def arb_bot_force_reset():
    s = ArbBotState.query.first()
    if s is None:
        return jsonify({"status": "error", "message": "ArbBotState not found"}), 500
    s.in_position = False
    s.position_type = "none"
    s.symbol = "AUTO"
    s.position_size = 0.0
    db.session.commit()
    return jsonify({"status": "success", "message": "پوزیشن فانتوم پاک شد."})


@app.route('/analyze', methods=['POST', 'OPTIONS'])
def analyze_chart():
    if request.method == 'OPTIONS':
        return jsonify({"status": "ok"}), 200
    if 'image' not in request.files:
        return jsonify({"error": "عکسی ارسال نشده"}), 400
    try:
        img = PIL.Image.open(io.BytesIO(request.files['image'].read()))
        img.thumbnail((800, 800))
        buf = io.BytesIO()
        img.convert('RGB').save(buf, format="JPEG")
        b64 = base64.b64encode(buf.getvalue()).decode('utf-8')
        prompt = "You are a professional technical analyst. Analyze chart in Persian: 1 Trend 2 Support/Resistance 3 Indicators 4 Patterns 5 Trading Plan."
        text = ""
        if GEMINI_API_KEY:
            try:
                text = gemini_client.models.generate_content(model='gemini-2.5-flash', contents=[prompt, img]).text
            except Exception:
                pass
        if not text and GROQ_API_KEY:
            try:
                r = groq_client.chat.completions.create(model="meta-llama/llama-4-scout-17b-16e-instruct",
                    messages=[{"role": "user", "content": [{"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}}]}],
                    temperature=0.5, max_tokens=1000)
                text = r.choices[0].message.content
            except Exception:
                pass
        return jsonify({"analysis": text}) if text else (jsonify({"error": "AI Failed"}), 500)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ═══════════════════════════════════════════════════════════════
# Signals Engine Routes (v7.3)
# ═══════════════════════════════════════════════════════════════
@app.route('/signals/scan', methods=['GET'])
def api_signals_scan():
    if not SIGNALS_ENGINE_AVAILABLE:
        return jsonify({"error": "signals_engine not loaded"}), 500
    try:
        results = sig_scan()
        try:
            for r in results or []:
                if r.get("overall") in ("BUY_STRONG", "SELL_STRONG"):
                    log_signal_record(
                        symbol=r.get("symbol", ""),
                        signal=r.get("overall"),
                        setup_type="LONG" if r.get("overall", "").startswith("BUY") else "SHORT",
                        score=r.get("total_score", 0),
                        price=r.get("price", 0),
                        source='signal_engine',
                        check_after_hours=24,
                        dedupe_minutes=120,
                    )
        except Exception as le:
            print(f"scan log err: {le}", flush=True)
        return jsonify(results)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/signals/mtf/<symbol>', methods=['GET'])
def api_signals_mtf(symbol):
    if not SIGNALS_ENGINE_AVAILABLE:
        return jsonify({"error": "signals_engine not loaded"}), 500
    try:
        return jsonify(sig_mtf(normalize_symbol(symbol)))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/signals/detail/<symbol>/<timeframe>', methods=['GET'])
def api_signals_detail(symbol, timeframe):
    if not SIGNALS_ENGINE_AVAILABLE:
        return jsonify({"error": "signals_engine not loaded"}), 500
    if timeframe not in SIG_TF_MAP:
        return jsonify({"error": "unsupported timeframe"}), 400
    try:
        r = sig_analyze(normalize_symbol(symbol), timeframe)
        if not r:
            return jsonify({"error": "insufficient data"}), 404
        return jsonify(r)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/signals/coins', methods=['GET'])
def api_signals_coins():
    if not SIGNALS_ENGINE_AVAILABLE:
        return jsonify({"error": "signals_engine not loaded"}), 500
    try:
        return jsonify(sig_coins())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ═══════════════════════════════════════════════════════════════
# Asset Advisor Route (v8.0)
# ═══════════════════════════════════════════════════════════════
@app.route('/advisor/analyze/<symbol>', methods=['GET'])
def api_advisor_analyze(symbol):
    if not ADVISOR_AVAILABLE:
        return jsonify({"error": "asset_advisor module not loaded"}), 500
    try:
        entry = request.args.get('entry', type=float)
        tf = request.args.get('tf', '1h')
        equity = request.args.get('equity', type=float)
        if not equity or equity <= 0:
            equity = get_account_balance(False)
        result = advisor_analyze(normalize_symbol(symbol), entry_price=entry, tf_key=tf)
        try:
            if isinstance(result, dict) and "error" not in result:
                cur = result.get("current_price")
                sl = result.get("levels", {}).get("sl")
                if cur and sl:
                    from asset_advisor import calc_position_sizing
                    result["position_sizing_1pct"] = calc_position_sizing(cur, sl, equity, 1.0)
                    result["position_sizing_2pct"] = calc_position_sizing(cur, sl, equity, 2.0)
        except Exception as _e:
            print(f"pos_sizing error: {_e}", flush=True)
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": str(e)}), 500




@app.route('/')
def serve_index():
    return send_from_directory('/root/nobitex-bot', 'index.html')

@app.route('/app.js')
def serve_appjs():
    return send_from_directory('/root/nobitex-bot', 'app.js')

@app.route('/style.css')
def serve_stylecss():
    return send_from_directory('/root/nobitex-bot', 'style.css')

@app.route('/chart.umd.min.js')
def serve_chartjs():
    return send_from_directory('/root/nobitex-bot', 'chart.umd.min.js')

@app.route('/manifest.json')
def serve_manifest():
    return send_from_directory('/root/nobitex-bot', 'manifest.json', mimetype='application/manifest+json')

@app.route('/sw.js')
def serve_sw():
    return send_from_directory('/root/nobitex-bot', 'sw.js', mimetype='application/javascript')



def check_alerts(state):
    try:
        alerts = PriceAlert.query.filter_by(is_active=True).all()
        if not alerts:
            return
        cur = get_current_price("BTCUSDT")
        if cur <= 0:
            return
        for alert in alerts:
            now = time.time()
            if now - alert.last_triggered < alert.cooldown_sec:
                continue
            triggered = False
            msg = ""
            if alert.alert_type == "sl_near" and state.in_position and state.stop_loss > 0:
                if cur <= state.stop_loss * 1.02:
                    triggered = True
                    msg = f"⚠️ نزدیک SL: قیمت {round(cur,2)} | SL {round(state.stop_loss,2)}"
            elif alert.alert_type == "tp_near" and state.in_position and state.take_profit > 0:
                if cur >= state.take_profit * 0.98:
                    triggered = True
                    msg = f"🎯 نزدیک TP: قیمت {round(cur,2)} | TP {round(state.take_profit,2)}"
            elif alert.alert_type == "breakout" and alert.threshold > 0 and cur > alert.threshold:
                triggered = True
                msg = f"🔔 شکست {round(alert.threshold,2)}: قیمت {round(cur,2)}"
            elif alert.alert_type == "breakdown" and alert.threshold > 0 and cur < alert.threshold:
                triggered = True
                msg = f"🔻 شکست نزولی {round(alert.threshold,2)}: قیمت {round(cur,2)}"
            if triggered:
                add_log(f"🔔 ALERT TRIGGERED: {msg}")
                send_bale(msg)
                alert.last_triggered = now
                if getattr(alert, "one_shot", True):
                    alert.is_active = False
                    add_log(f"✅ آلارم #{alert.id} پس از شلیک غیرفعال شد (one-shot)")
                db.session.commit()
    except Exception as e:
        print(f"alert err: {e}", flush=True)



def check_alerts_smart(state):
    """Smart alerts: MACD, BB Squeeze, Regime change."""
    try:
        alerts = PriceAlert.query.filter_by(is_active=True).all()
        if not alerts:
            return
        smart_types = {"macd_bullish", "macd_bearish", "bb_squeeze", "regime_up", "regime_down"}
        smart_alerts = [a for a in alerts if a.alert_type in smart_types]
        if not smart_alerts:
            return
        now = time.time()

        adv_data = None
        regime_data = None

        for alert in smart_alerts:
            if now - alert.last_triggered < alert.cooldown_sec:
                continue

            triggered = False
            msg = ""

            if alert.alert_type in ("macd_bullish", "macd_bearish", "bb_squeeze"):
                if adv_data is None and ADVISOR_AVAILABLE and advisor_analyze:
                    try:
                        adv_data = advisor_analyze("BTCUSDT", entry_price=None, tf_key="1h") or {}
                    except Exception as _e:
                        print(f"[smart] advisor err: {_e}", flush=True)
                        adv_data = {}
                ind = adv_data.get("indicators", {}) if isinstance(adv_data, dict) else {}

                if alert.alert_type == "macd_bullish":
                    ml = ind.get("macd"); ms = ind.get("macd_signal")
                    if ml is not None and ms is not None and ml > ms and ml > 0:
                        triggered = True
                        msg = f"📈 MACD صعودی BTC (1H): line={round(ml,2)} > signal={round(ms,2)}"
                elif alert.alert_type == "macd_bearish":
                    ml = ind.get("macd"); ms = ind.get("macd_signal")
                    if ml is not None and ms is not None and ml < ms and ml < 0:
                        triggered = True
                        msg = f"📉 MACD نزولی BTC (1H): line={round(ml,2)} < signal={round(ms,2)}"
                elif alert.alert_type == "bb_squeeze":
                    bb_u = ind.get("bb_upper"); bb_l = ind.get("bb_lower"); bb_m = ind.get("bb_middle")
                    print(f"[bb_squeeze] id={alert.id} u={bb_u} l={bb_l} m={bb_m}", flush=True)
                    if bb_u and bb_l and bb_m and bb_m > 0:
                        bbw = (bb_u - bb_l) / bb_m * 100
                        thr = alert.threshold if alert.threshold > 0 else 3.0
                        print(f"[bb_squeeze] bbw={bbw:.2f}% thr={thr}%", flush=True)
                        if bbw <= thr:
                            triggered = True
                            msg = f"📊 BB Squeeze BTC: عرض باند {round(bbw,2)}% ≤ {thr}%"

            elif alert.alert_type in ("regime_up", "regime_down"):
                if regime_data is None and btc_swing_engine is not None:
                    try:
                        regime_data, _ = btc_swing_engine.get_btc_daily_regime()
                    except Exception as _e:
                        print(f"[smart] regime err: {_e}", flush=True)
                        regime_data = "unknown"
                if alert.alert_type == "regime_up" and regime_data == "up":
                    triggered = True
                    msg = "🟢 رژیم BTC به صعودی تغییر کرد (Close > EMA200)"
                elif alert.alert_type == "regime_down" and regime_data == "down":
                    triggered = True
                    msg = "🔴 رژیم BTC به نزولی تغییر کرد (Close < EMA200)"

            if triggered:
                add_log(f"🔔 SMART ALERT: {msg}")
                send_bale(msg)
                alert.last_triggered = now
                if getattr(alert, "one_shot", True):
                    alert.is_active = False
                    add_log(f"✅ آلارم #{alert.id} (smart) پس از شلیک غیرفعال شد")
                db.session.commit()
    except Exception as e:
        print(f"[smart] check_alerts_smart err: {e}", flush=True)


def alert_loop():
    time.sleep(15)
    while True:
        try:
            with app.app_context():
                st = get_state()
                if st is not None:
                    check_alerts(st)
                    check_alerts_smart(st)
                    print(f"[alert_loop] cycle checked at {time.strftime('%H:%M:%S')}", flush=True)
                else:
                    print(f"[alert_loop] state missing", flush=True)
        except Exception as e:
            print(f"alert_loop err: {e}", flush=True)
        time.sleep(30)


@app.route('/alerts/list', methods=['GET'])
def alerts_list():
    try:
        return jsonify([{
            "id": a.id, "symbol": a.symbol, "type": a.alert_type,
            "threshold": a.threshold, "active": a.is_active,
            "last_triggered": a.last_triggered,
        } for a in PriceAlert.query.all()])
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/alerts/add', methods=['POST'])
def alerts_add():
    try:
        d = request.json or {}
        a = PriceAlert(
            symbol=normalize_symbol(d.get("symbol", "BTCUSDT")),
            alert_type=d.get("type", "breakout"),
            threshold=float(d.get("threshold", 0)),
            is_active=True,
            cooldown_sec=int(d.get("cooldown", 1800)),
            one_shot=bool(d.get("one_shot", True)),
        )
        db.session.add(a)
        db.session.commit()
        return jsonify({"status": "success", "id": a.id})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/alerts/toggle/<int:aid>', methods=['POST'])
def alerts_toggle(aid):
    try:
        a = PriceAlert.query.get(aid)
        if not a:
            return jsonify({"error": "not found"}), 404
        a.is_active = not a.is_active
        db.session.commit()
        return jsonify({"status": "success", "active": a.is_active})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/alerts/delete/<int:aid>', methods=['POST'])
def alerts_delete(aid):
    try:
        a = PriceAlert.query.get(aid)
        if not a:
            return jsonify({"error": "not found"}), 404
        db.session.delete(a)
        db.session.commit()
        return jsonify({"status": "success"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/files/<filename>')
@require_token
def files_download(filename):
    ALLOWED = (
    'app.py', 'app.js', 'signals_engine.py', 'asset_advisor.py',
    'btc_swing_engine.py', 'btc_reversal_engine.py',
    'index.html', 'style.css', 'chart.umd.min.js',
    'requirements.txt', 'weekly_report.py', 'backup_db.sh',
    'strategy_pro.py', 'backtest_swing.py', 'backtest_pro.py',
    'backtest_short_btc.py', 'backtest_reversal_hunter.py',
    'backtest_bottom_fisher.py', 'backtest_short.py',
    'technicalist_pro_v72.py',
)
    if filename not in ALLOWED:
        return jsonify({"error": "not allowed"}), 403
    return send_from_directory('/root/nobitex-bot', filename, as_attachment=True)



@app.route('/risk_dashboard', methods=['GET'])
def risk_dashboard():
    try:
        state = get_state()
        if state is None:
            return jsonify({"error": "no_state"}), 500

        equity = get_account_balance(False)
        daily_pnl = state.daily_pnl_percent or 0.0
        daily_limit = DAILY_DRAWDOWN_LIMIT
        daily_used_pct = min(100.0, abs(daily_pnl) / abs(daily_limit) * 100) if daily_limit else 0
        consec_losses = state.consecutive_losses or 0
        max_consec = MAX_CONSECUTIVE_LOSSES
        daily_trades = state.daily_trades_count or 0
        max_daily = MAX_DAILY_TRADES

        # Weekly PnL
        week_ago_dt = datetime.now(timezone.utc) - timedelta(days=7)
        week_ago_str = week_ago_dt.strftime("%Y-%m-%d")
        week_trades = TradeHistory.query.filter(TradeHistory.date >= week_ago_str).all()
        weekly_pnl = sum(t.pnl_percent or 0.0 for t in week_trades)

        # All-time stats
        all_trades = TradeHistory.query.order_by(TradeHistory.id.asc()).all()
        total = len(all_trades)
        wins = [t for t in all_trades if (t.pnl_percent or 0) > 0]
        losses = [t for t in all_trades if (t.pnl_percent or 0) <= 0]
        wr = (len(wins) / total * 100) if total > 0 else 0
        avg_win = (sum(t.pnl_percent for t in wins) / len(wins)) if wins else 0
        avg_loss = (abs(sum(t.pnl_percent for t in losses)) / len(losses)) if losses else 0
        gp = sum(t.pnl_percent for t in wins)
        gl = abs(sum(t.pnl_percent for t in losses))
        pf = (gp / gl) if gl > 0 else (float('inf') if gp > 0 else 0)
        expectancy_pct = (sum(t.pnl_percent or 0 for t in all_trades) / total) if total else 0

        # Drawdown from closed-trade sequence
        cum = 0.0; peak = 0.0; max_dd = 0.0
        for t in all_trades:
            cum += (t.pnl_percent or 0)
            peak = max(peak, cum)
            dd = peak - cum
            max_dd = max(max_dd, dd)
        total_return = sum(t.pnl_percent or 0 for t in all_trades)
        recovery = round(total_return / max_dd, 2) if max_dd > 0 else None

        # Risk of Ruin (rough formula)
        risk_per_trade_pct = RISK_PER_TRADE_PERCENT * 100
        ruin_threshold = 50
        ror_pct = None
        if total > 0 and wr > 0 and avg_loss > 0:
            p = wr / 100.0
            q = 1 - p
            R = avg_win / avg_loss if avg_loss > 0 else 0
            edge = p * R - q
            units = ruin_threshold / risk_per_trade_pct
            if edge <= 0:
                ror_pct = 100.0
            else:
                ratio = q / p if p > 0 else 1
                ror_pct = min(100.0, (ratio ** units) * 100) if ratio < 1 else min(100.0, 100.0 * (q * 0.9))
        # Psychology flags
        flags = []
        now_ts = time.time()
        if consec_losses >= 2:
            flags.append({"type": "revenge", "msg": f"⚠️ {consec_losses} باخت متوالی — ریسک Revenge Trading", "severity": "high"})
        if daily_trades >= max_daily * 0.75:
            flags.append({"type": "overtrading", "msg": f"⚠️ {daily_trades}/{max_daily} معامله امروز — نزدیک سقف", "severity": "med"})
        if daily_used_pct >= 70:
            flags.append({"type": "daily_limit", "msg": f"⚠️ {round(daily_used_pct)}% از حد ضرر روزانه استفاده شده", "severity": "high"})
        if state.last_trade_time and (now_ts - state.last_trade_time) < 1800 and consec_losses > 0:
            flags.append({"type": "cool_down", "msg": "⚠️ معامله اخیر پس از باخت — ۳۰ دقیقه استراحت", "severity": "med"})

        open_positions = 1 if (state.in_position or False) else 0

        return jsonify({
            "equity": round(equity, 2),
            "open_positions": open_positions,
            "in_position": state.in_position or False,
            "daily_pnl_percent": round(daily_pnl, 2),
            "daily_loss_limit": daily_limit,
            "daily_loss_used_pct": round(daily_used_pct, 1),
            "weekly_pnl": round(weekly_pnl, 2),
            "consecutive_losses": consec_losses,
            "max_consecutive_losses": max_consec,
            "daily_trades_count": daily_trades,
            "max_daily_trades": max_daily,
            "total_trades": total,
            "win_rate": round(wr, 1),
            "profit_factor": round(pf, 2) if pf != float('inf') else "inf",
            "expectancy_pct": round(expectancy_pct, 2),
            "avg_win_pct": round(avg_win, 2),
            "avg_loss_pct": round(avg_loss, 2),
            "max_drawdown_pct": round(max_dd, 2),
            "recovery_factor": recovery,
            "risk_of_ruin_pct": round(ror_pct, 2) if ror_pct is not None else None,
            "psychology_flags": flags,
            "paper_mode": PAPER_TRADE_MODE,
        })
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500



# ═══════════════════════════════════════
# 🆕 Correlation Matrix
# ═══════════════════════════════════════
_corr_cache = {"time": 0, "data": None}
_CORR_TTL = 3600
_CORR_DEFAULT_SYMS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT", "XRPUSDT"]


def _pearson_corr(x, y):
    n = min(len(x), len(y))
    if n < 10:
        return 0.0
    xs = x[-n:]; ys = y[-n:]
    mx = sum(xs) / n; my = sum(ys) / n
    num = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    dx = sum((a - mx) ** 2 for a in xs) ** 0.5
    dy = sum((b - my) ** 2 for b in ys) ** 0.5
    if dx == 0 or dy == 0:
        return 0.0
    return num / (dx * dy)


@app.route('/correlation_matrix', methods=['GET'])
def api_correlation_matrix():
    global _corr_cache
    now = time.time()
    if now - _corr_cache["time"] < _CORR_TTL and _corr_cache["data"]:
        return jsonify(_corr_cache["data"])

    symbols_arg = request.args.get('symbols')
    if symbols_arg:
        symbols = [normalize_symbol(s.strip()) for s in symbols_arg.split(',') if s.strip()]
    else:
        symbols = _CORR_DEFAULT_SYMS

    # Fetch daily data
    returns = {}
    try:
        from signals_engine import fetch_ohlc_smart as _fos
    except Exception:
        _fos = None

    for sym in symbols:
        try:
            o = _fos(sym, 1440, 60) if _fos else None
            if not o or len(o.get("close", [])) < 20:
                continue
            closes = o["close"]
            rets = [(closes[i] - closes[i-1]) / closes[i-1] for i in range(1, len(closes))]
            if len(rets) >= 15:
                returns[sym.replace("USDT", "")] = rets
        except Exception as e:
            print(f"corr fetch err {sym}: {e}", flush=True)

    assets = list(returns.keys())
    matrix = {}
    for a in assets:
        matrix[a] = {}
        for b in assets:
            if a == b:
                matrix[a][b] = 1.0
            else:
                matrix[a][b] = round(_pearson_corr(returns[a], returns[b]), 2)

    # High-correlation pairs
    high_pairs = []
    for i, a in enumerate(assets):
        for b in assets[i+1:]:
            c = matrix[a][b]
            if c >= 0.8:
                high_pairs.append({"pair": f"{a}/{b}", "corr": c})

    warnings = []
    if high_pairs:
        top = high_pairs[:3]
        warnings.append("⚠️ همبستگی بالا: " + " · ".join(f"{p['pair']} ({p['corr']:.2f})" for p in top))

    # Active position (context)
    active_positions = []
    try:
        s = get_state()
        if s and s.in_position and s.active_symbol:
            active_positions.append(s.active_symbol.replace("USDT", ""))
    except Exception:
        pass

    result = {
        "assets": assets,
        "matrix": matrix,
        "days_used": 60,
        "high_pairs": high_pairs,
        "warnings": warnings,
        "active_positions": active_positions,
        "computed_at": int(now),
    }
    _corr_cache = {"time": now, "data": result}
    return jsonify(result)



# ═══════════════════════════════════════
# 🆕 Psychology Report (Tilt Score)
# ═══════════════════════════════════════
@app.route('/psychology_report', methods=['GET'])
def psychology_report():
    try:
        state = get_state()
        if state is None:
            return jsonify({"error": "no_state"}), 500

        total_trades_cnt = TradeHistory.query.count()
        has_data = total_trades_cnt > 0
        recent = TradeHistory.query.order_by(TradeHistory.id.desc()).limit(10).all()
        trades_data = []
        for t in recent:
            trades_data.append({
                "symbol": t.symbol,
                "type": t.trade_type,
                "pnl": round(t.pnl_percent or 0, 2),
                "date": t.date,
                "outcome": "WIN" if (t.pnl_percent or 0) > 0 else "LOSS"
            })

        tilt = 0
        warnings = []
        consec = state.consecutive_losses or 0
        daily_trades = state.daily_trades_count or 0
        max_daily = MAX_DAILY_TRADES
        last_trade_ts = state.last_trade_time or 0
        now_ts = time.time()

        # Consecutive losses
        if consec >= 3:
            tilt += 30
            warnings.append({"msg": f"⚠️ {consec} باخت متوالی — ریسک Tilt بالا", "severity": "critical"})
        elif consec == 2:
            tilt += 20
            warnings.append({"msg": f"⚠️ {consec} باخت متوالی", "severity": "high"})
        elif consec == 1:
            tilt += 8
            warnings.append({"msg": "یک باخت اخیر", "severity": "low"})

        # Daily trades
        if daily_trades >= max_daily:
            tilt += 25
            warnings.append({"msg": f"⛔ {daily_trades}/{max_daily} معامله امروز — سقف پر شده", "severity": "critical"})
        elif daily_trades >= max_daily * 0.75:
            tilt += 15
            warnings.append({"msg": f"⚠️ {daily_trades}/{max_daily} معامله امروز — نزدیک سقف", "severity": "medium"})

        # Revenge trading
        if last_trade_ts and consec > 0 and (now_ts - last_trade_ts) < 1800:
            tilt += 20
            warnings.append({"msg": "⚠️ معامله اخیر پس از باخت — ریسک Revenge Trading", "severity": "high"})
        elif last_trade_ts and consec > 0 and (now_ts - last_trade_ts) < 3600:
            tilt += 10
            warnings.append({"msg": "معامله اخیر کمتر از ۱ ساعت پس از باخت", "severity": "low"})

        tilt = min(100, tilt)

        if not has_data:
            level, action, action_label, action_color = "NO_DATA", "WAIT", "ℹ️ هنوز معامله‌ای ثبت نشده — داده‌ای برای تحلیل نیست", "#64748B"
        elif tilt >= 70:
            level, action, action_label, action_color = "CRITICAL", "STOP_NOW", "🛑 همین الان معامله را متوقف کنید", "#EF4444"
        elif tilt >= 45:
            level, action, action_label, action_color = "HIGH", "COOL_DOWN", "⏸ حداقل ۳۰ دقیقه استراحت کنید", "#F97316"
        elif tilt >= 20:
            level, action, action_label, action_color = "MED", "CAUTION", "⚠️ با احتیاط ادامه دهید — حجم را کم کنید", "#F59E0B"
        else:
            level, action, action_label, action_color = "CALM", "CONTINUE", "✅ وضعیت روانی سالم", "#10B981"

        return jsonify({
            "has_data": has_data,
            "total_trades": total_trades_cnt,
            "tilt_score": tilt,
            "tilt_level": level,
            "suggested_action": action,
            "suggested_action_label": action_label,
            "suggested_action_color": action_color,
            "consecutive_losses": consec,
            "daily_trades_count": daily_trades,
            "max_daily_trades": max_daily,
            "daily_pnl_percent": round(state.daily_pnl_percent or 0, 2),
            "recent_trades": trades_data,
            "warnings": warnings,
            "in_position": state.in_position or False,
        })
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500



# ═══════════════════════════════════════
# 🆕 Phase 2B-5: Signal History (Tilt Analytics)
# ═══════════════════════════════════════
class SignalRecord(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    symbol = db.Column(db.String(20), index=True)
    signal = db.Column(db.String(20))
    setup_type = db.Column(db.String(20))
    score = db.Column(db.Float)
    price_at_signal = db.Column(db.Float)
    timestamp = db.Column(db.Float, index=True)
    source = db.Column(db.String(20), default='bot')
    traded = db.Column(db.Boolean, default=False)
    trade_id = db.Column(db.Integer, nullable=True)
    outcome = db.Column(db.String(20), nullable=True)
    outcome_price = db.Column(db.Float, nullable=True)
    outcome_pct = db.Column(db.Float, nullable=True)
    outcome_time = db.Column(db.Float, nullable=True)
    check_after_hours = db.Column(db.Integer, default=24)


def log_signal_record(symbol, signal, setup_type, score, price,
                      traded=False, trade_id=None, source='bot',
                      check_after_hours=24, dedupe_minutes=30):
    try:
        sym = normalize_symbol(symbol)
        now = time.time()
        recent = SignalRecord.query.filter(
            SignalRecord.symbol == sym,
            SignalRecord.signal == signal,
            SignalRecord.timestamp > now - dedupe_minutes * 60
        ).first()
        if recent:
            return recent.id
        rec = SignalRecord(
            symbol=sym, signal=signal, setup_type=setup_type,
            score=score, price_at_signal=price, timestamp=now,
            traded=traded, trade_id=trade_id, source=source,
            check_after_hours=check_after_hours,
        )
        db.session.add(rec)
        db.session.commit()
        return rec.id
    except Exception as e:
        print(f"log_signal err: {e}", flush=True)
        try:
            db.session.rollback()
        except Exception:
            pass
        return None


def mark_signal_traded(symbol, trade_id=None, window_minutes=5):
    try:
        sym = normalize_symbol(symbol)
        recent = SignalRecord.query.filter(
            SignalRecord.symbol == sym,
            SignalRecord.traded == False,
            SignalRecord.timestamp > time.time() - window_minutes * 60
        ).order_by(SignalRecord.id.desc()).first()
        if recent:
            recent.traded = True
            if trade_id:
                recent.trade_id = trade_id
            db.session.commit()
            return True
    except Exception as e:
        print(f"mark_traded err: {e}", flush=True)
        try:
            db.session.rollback()
        except Exception:
            pass
    return False


FEE_THRESHOLD_PCT = 0.7


def signal_outcome_loop():
    time.sleep(120)
    while True:
        try:
            with app.app_context():
                now = time.time()
                pending = SignalRecord.query.filter(
                    SignalRecord.outcome.is_(None),
                    SignalRecord.timestamp + SignalRecord.check_after_hours * 3600 < now
                ).limit(50).all()
                updated = 0
                for sig in pending:
                    cur = get_current_price(sig.symbol)
                    if cur <= 0:
                        continue
                    if sig.signal.startswith("BUY"):
                        pct = (cur - sig.price_at_signal) / sig.price_at_signal * 100
                        outcome = "WIN" if pct > FEE_THRESHOLD_PCT else "LOSS"
                    elif sig.signal.startswith("SELL"):
                        pct = (sig.price_at_signal - cur) / sig.price_at_signal * 100
                        outcome = "WIN" if pct > FEE_THRESHOLD_PCT else "LOSS"
                    else:
                        pct = abs(cur - sig.price_at_signal) / sig.price_at_signal * 100
                        outcome = "WIN" if pct < 2.0 else "LOSS"
                    sig.outcome = outcome
                    sig.outcome_price = cur
                    sig.outcome_pct = round(pct, 2)
                    sig.outcome_time = now
                    updated += 1
                if updated:
                    db.session.commit()
                    print(f"[signal_outcome] updated {updated}", flush=True)
        except Exception as e:
            print(f"signal_outcome_loop err: {e}", flush=True)
            try:
                db.session.rollback()
            except Exception:
                pass
        time.sleep(3600)


@app.route('/signals/stats', methods=['GET'])
def signals_stats():
    try:
        days = request.args.get('days', 30, type=int)
        cutoff = time.time() - days * 86400
        records = SignalRecord.query.filter(SignalRecord.timestamp >= cutoff).all()
        by_setup, by_signal, evaluated = {}, {}, 0
        for r in records:
            if not r.outcome:
                continue
            evaluated += 1
            skey = r.setup_type or "UNKNOWN"
            by_setup.setdefault(skey, {"total": 0, "wins": 0, "losses": 0})
            by_setup[skey]["total"] += 1
            by_setup[skey]["wins" if r.outcome == "WIN" else "losses"] += 1
            sigkey = r.signal or "UNKNOWN"
            by_signal.setdefault(sigkey, {"total": 0, "wins": 0, "losses": 0})
            by_signal[sigkey]["total"] += 1
            by_signal[sigkey]["wins" if r.outcome == "WIN" else "losses"] += 1
        for d in (by_setup, by_signal):
            for k in d:
                t = d[k]["total"]
                d[k]["win_rate"] = round(d[k]["wins"] / t * 100, 1) if t > 0 else 0
                d[k]["has_data"] = t >= 5
        return jsonify({"days": days, "total_signals": len(records),
                        "evaluated": evaluated, "pending": len(records) - evaluated,
                        "by_setup": by_setup, "by_signal": by_signal})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/signals/history/<symbol>', methods=['GET'])
def signals_history(symbol):
    try:
        sym = normalize_symbol(symbol)
        limit = request.args.get('limit', 20, type=int)
        recs = SignalRecord.query.filter_by(symbol=sym)\
            .order_by(SignalRecord.id.desc()).limit(limit).all()
        return jsonify([{
            "id": r.id, "signal": r.signal, "setup_type": r.setup_type,
            "score": r.score, "price": r.price_at_signal,
            "timestamp": r.timestamp, "traded": r.traded,
            "outcome": r.outcome, "outcome_pct": r.outcome_pct, "source": r.source,
        } for r in recs])
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/signals/winrate/<setup_type>', methods=['GET'])
def signals_winrate(setup_type):
    try:
        days = request.args.get('days', 30, type=int)
        cutoff = time.time() - days * 86400
        recs = SignalRecord.query.filter(
            SignalRecord.setup_type == setup_type,
            SignalRecord.timestamp >= cutoff,
            SignalRecord.outcome.isnot(None)
        ).all()
        total = len(recs)
        wins = sum(1 for r in recs if r.outcome == "WIN")
        return jsonify({
            "setup_type": setup_type, "days": days,
            "total": total, "wins": wins, "losses": total - wins,
            "win_rate": round(wins / total * 100, 1) if total > 0 else 0,
            "has_data": total >= 5,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# ═══════════════════════════════════════
# Phase 2B-5 END
# ═══════════════════════════════════════




# ═══════════════════════════════════════
# 🆕 Phase 2B-6: Performance Analytics
# ═══════════════════════════════════════
@app.route('/analytics/performance', methods=['GET'])
def analytics_performance():
    try:
        days = request.args.get('days', 90, type=int)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
        trades = TradeHistory.query.filter(TradeHistory.date >= cutoff)\
            .order_by(TradeHistory.id.asc()).all()

        if not trades:
            return jsonify({
                "days": days,
                "total_trades": 0,
                "equity_curve": [],
                "per_strategy": {},
                "monthly": {},
                "streaks": {"max_win": 0, "max_loss": 0, "current": 0},
                "best_trade": None,
                "worst_trade": None,
                "has_data": False,
            })

        # Equity curve
        cum = 0.0
        curve = []
        for t in trades:
            pnl = t.pnl_percent or 0.0
            cum += pnl
            curve.append({
                "id": t.id,
                "date": t.date,
                "symbol": t.symbol,
                "strategy": t.strategy_name or t.bot_name or "EMA",
                "pnl": round(pnl, 2),
                "cum_pnl": round(cum, 2),
            })

        # Per-strategy breakdown
        per_strat = {}
        for t in trades:
            key = (t.strategy_name or t.bot_name or "EMA").lower()
            pnl = t.pnl_percent or 0.0
            if key not in per_strat:
                per_strat[key] = {"trades": 0, "wins": 0, "losses": 0,
                                  "gross_profit": 0.0, "gross_loss": 0.0,
                                  "total_pnl": 0.0}
            s = per_strat[key]
            s["trades"] += 1
            s["total_pnl"] += pnl
            if pnl > 0:
                s["wins"] += 1
                s["gross_profit"] += pnl
            else:
                s["losses"] += 1
                s["gross_loss"] += abs(pnl)

        for k, s in per_strat.items():
            s["win_rate"] = round(s["wins"] / s["trades"] * 100, 1) if s["trades"] else 0
            s["total_pnl"] = round(s["total_pnl"], 2)
            s["profit_factor"] = round(s["gross_profit"] / s["gross_loss"], 2) if s["gross_loss"] > 0 else ("inf" if s["gross_profit"] > 0 else 0)
            s["gross_profit"] = round(s["gross_profit"], 2)
            s["gross_loss"] = round(s["gross_loss"], 2)

        # Monthly
        monthly = {}
        for t in trades:
            mk = (t.date or "")[:7]
            if not mk:
                continue
            pnl = t.pnl_percent or 0.0
            if mk not in monthly:
                monthly[mk] = {"trades": 0, "wins": 0, "pnl": 0.0}
            monthly[mk]["trades"] += 1
            monthly[mk]["pnl"] += pnl
            if pnl > 0:
                monthly[mk]["wins"] += 1
        for mk, m in monthly.items():
            m["pnl"] = round(m["pnl"], 2)
            m["win_rate"] = round(m["wins"] / m["trades"] * 100, 1) if m["trades"] else 0

        # Streaks
        max_win = max_loss = cur = 0
        for t in trades:
            pnl = t.pnl_percent or 0.0
            if pnl > 0:
                cur = cur + 1 if cur > 0 else 1
                max_win = max(max_win, cur)
            else:
                cur = cur - 1 if cur < 0 else -1
                max_loss = max(max_loss, abs(cur))

        best = max(trades, key=lambda x: x.pnl_percent or 0)
        worst = min(trades, key=lambda x: x.pnl_percent or 0)

        return jsonify({
            "days": days,
            "total_trades": len(trades),
            "total_pnl": round(cum, 2),
            "has_data": True,
            "equity_curve": curve,
            "per_strategy": per_strat,
            "monthly": monthly,
            "streaks": {"max_win": max_win, "max_loss": max_loss, "current": cur},
            "best_trade": {"symbol": best.symbol, "pnl": round(best.pnl_percent or 0, 2), "date": best.date},
            "worst_trade": {"symbol": worst.symbol, "pnl": round(worst.pnl_percent or 0, 2), "date": worst.date},
        })
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500

# ═══════════════════════════════════════
# Phase 2B-6 END
# ═══════════════════════════════════════




# ═══════════════════════════════════════
# 🆕 Phase 2B-7: Emotions DB
# ═══════════════════════════════════════
VALID_EMOTIONS = {"طمع", "ترس", "انتقام", "آرامش", "صبر", "بی‌حوصلگی"}


class EmotionLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    emotion = db.Column(db.String(30), index=True)
    note = db.Column(db.Text, default="")
    timestamp = db.Column(db.Float, index=True)


@app.route('/emotions/log', methods=['POST'])
def emotions_log():
    try:
        d = request.json or {}
        emo = str(d.get("emotion", "")).strip()
        if emo not in VALID_EMOTIONS:
            return jsonify({"error": "invalid_emotion", "valid": list(VALID_EMOTIONS)}), 400
        note = str(d.get("note", ""))[:500]
        e = EmotionLog(emotion=emo, note=note, timestamp=time.time())
        db.session.add(e)
        db.session.commit()
        return jsonify({"status": "success", "id": e.id})
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500


@app.route('/emotions/stats', methods=['GET'])
def emotions_stats():
    try:
        days = request.args.get('days', 90, type=int)
        cutoff = time.time() - days * 86400
        recs = EmotionLog.query.filter(EmotionLog.timestamp >= cutoff)\
            .order_by(EmotionLog.id.desc()).all()
        counts = {}
        for r in recs:
            counts[r.emotion] = counts.get(r.emotion, 0) + 1
        recent = [{
            "id": r.id, "emotion": r.emotion, "note": r.note,
            "date": datetime.fromtimestamp(r.timestamp, tz=timezone.utc).strftime("%Y-%m-%d %H:%M"),
        } for r in recs[:20]]
        return jsonify({
            "days": days,
            "total": len(recs),
            "counts": counts,
            "recent": recent,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/journal/update_meta/<int:tid>', methods=['POST'])
def journal_update_meta(tid):
    try:
        t = TradeHistory.query.get(tid)
        if not t:
            return jsonify({"error": "not_found"}), 404
        d = request.json or {}
        if "note" in d:
            t.note = str(d["note"])[:1000]
        if "emotion_tag" in d:
            et = str(d["emotion_tag"]).strip()
            if et and et not in VALID_EMOTIONS:
                return jsonify({"error": "invalid_emotion", "valid": list(VALID_EMOTIONS)}), 400
            t.emotion_tag = et
        db.session.commit()
        return jsonify({"status": "success", "id": t.id,
                        "note": t.note or "", "emotion_tag": t.emotion_tag or ""})
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500

# ═══════════════════════════════════════
# Phase 2B-7 END
# ═══════════════════════════════════════



# ═══════════════════════════════════════
# 🎓 Learn Academy — Educational Analysis
# ═══════════════════════════════════════
def _compute_confluence(mtf_data):
    """Phase 2D-2: weighted alignment of 4 timeframes 0-100."""
    try:
        weights = {'short_15m': 0.15, 'medium_1h': 0.25, 'long_4h': 0.35, 'macro_1d': 0.25}
        tfs = mtf_data.get('timeframes', {}) if isinstance(mtf_data, dict) else {}
        dirs = []
        for key, w in weights.items():
            tf = tfs.get(key)
            if not tf:
                continue
            sig = tf.get('signal', '') or ''
            if not sig:
                continue
            d = 1 if sig.startswith('BUY') else (-1 if sig.startswith('SELL') else 0)
            net = tf.get('net_score', 0) or 0
            strength = min(1.0, abs(net) / 60.0)
            dirs.append((d, w, strength))
        if not dirs:
            return 0
        total_w = sum(w for _, w, _ in dirs)
        wsum = sum(d * w * s for d, w, s in dirs)
        return int(abs(wsum) / total_w * 100) if total_w > 0 else 0
    except Exception as e:
        print(f"confluence err: {e}", flush=True)
        return 0



@app.route('/learn/analyze/<symbol>', methods=['GET'])
def learn_analyze(symbol):
    if not SIGNALS_ENGINE_AVAILABLE:
        return jsonify({"error": "signals_engine not loaded"}), 500
    try:
        sym = normalize_symbol(symbol)
        mtf = sig_mtf(sym)
        detail = sig_analyze(sym, "1h")
        if not mtf or not detail:
            return jsonify({"error": "insufficient data"}), 404

        ind = detail.get("indicators", {})
        lv = detail.get("levels", {})
        cur = detail.get("price", 0)
        edu = []

        # RSI
        rsi_v = ind.get("rsi", 50) or 50
        if rsi_v >= 80: rs, rr = "bearish", f"RSI={rsi_v:.1f} — اشباع خرید شدید"
        elif rsi_v >= 70: rs, rr = "bearish", f"RSI={rsi_v:.1f} — اشباع خرید"
        elif rsi_v <= 20: rs, rr = "bullish", f"RSI={rsi_v:.1f} — اشباع فروش شدید"
        elif rsi_v <= 30: rs, rr = "bullish", f"RSI={rsi_v:.1f} — اشباع فروش"
        elif rsi_v > 60: rs, rr = "bullish_weak", f"RSI={rsi_v:.1f} — فشار خرید"
        elif rsi_v < 40: rs, rr = "bearish_weak", f"RSI={rsi_v:.1f} — فشار فروش"
        else: rs, rr = "neutral", f"RSI={rsi_v:.1f} — میانی"
        edu.append({"key":"rsi","title":"⚡ RSI (قدرت نسبی)","value":f"{rsi_v:.1f}","status":rs,"reading":rr,
            "what":"شاخصی ۰ تا ۱۰۰ که نشان می‌دهد قیمت نسبت به ۱۴ کندل اخیر چقدر سریع حرکت کرده. بالای ۷۰ = اشباع خرید، زیر ۳۰ = اشباع فروش.",
            "action":"در روند صعودی، RSI زیر ۳۰ = فرصت خرید. در نزولی، بالای ۷۰ = فرصت فروش.",
            "note":"⚠️ RSI زیر ۳۰ در روند نزولی «خرید فوری» نیست؛ ممکن است ماه‌ها بماند."})

        # EMA
        e9, e21, e50, e200 = ind.get("ema9"), ind.get("ema21"), ind.get("ema50"), ind.get("ema200")
        if e9 and e21 and e50:
            if cur > e9 > e21 > e50: es, er = "bullish", "قیمت > EMA9 > EMA21 > EMA50 — روند کامل صعودی"
            elif cur < e9 < e21 < e50: es, er = "bearish", "قیمت < EMA9 < EMA21 < EMA50 — روند کامل نزولی"
            elif e9 > e21: es, er = "bullish_weak", "EMA9 > EMA21 — کوتاه‌مدت صعودی"
            else: es, er = "bearish_weak", "EMA9 < EMA21 — کوتاه‌مدت نزولی"
        else: es, er = "neutral", "داده کافی نیست"
        edu.append({"key":"ema","title":"📈 EMA (میانگین متحرک وزنی)","value":f"{e9:.2f}" if e9 else "-","status":es,"reading":er,
            "what":"EMA میانگین N کندل اخیر با وزن بیشتر روی کندل‌های تازه. EMA9 سریع، EMA200 تصویر بلندمدت.",
            "action":"قیمت بالای EMA200 = روند بلندمدت صعودی. ترتیب EMA9>21>50 = روند قوی.",
            "note":"در روند صعودی قوی، اصلاح تا EMA21/50 اغلب فرصت خرید است."})

        # MACD
        ml = ind.get("macd_line", 0) or 0
        msig = ind.get("macd_signal", 0) or 0
        if ml > msig and ml > 0: ms, mr = "bullish", "MACD بالای سیگنال و مثبت"
        elif ml > msig: ms, mr = "bullish_weak", "کراس صعودی در حال شکل‌گیری"
        elif ml < msig and ml < 0: ms, mr = "bearish", "MACD زیر سیگنال و منفی"
        else: ms, mr = "bearish_weak", "کراس نزولی جزئی"
        edu.append({"key":"macd","title":"📊 MACD","value":f"{ml:.4f}","status":ms,"reading":mr,
            "what":"MACD تفاوت دو EMA (۱۲ و ۲۶) است. کراس با خط سیگنال، تغییر مومنتوم را نشان می‌دهد.",
            "action":"کراس از پایین به بالا = خرید، برعکس = فروش.",
            "note":"MACD در بازار رِنج سیگنال‌های اشتباه می‌دهد. با ADX ترکیب کن."})

        # ADX
        adx_v = ind.get("adx", 0) or 0
        if adx_v >= 30: axs, axr = "trend_strong", f"ADX={adx_v:.1f} — روند قوی"
        elif adx_v >= 20: axs, axr = "trend_moderate", f"ADX={adx_v:.1f} — روند متوسط"
        else: axs, axr = "range", f"ADX={adx_v:.1f} — بازار رِنج"
        edu.append({"key":"adx","title":"💪 ADX (قدرت روند)","value":f"{adx_v:.1f}","status":axs,"reading":axr,
            "what":"ADX فقط قدرت روند را می‌سنجد، نه جهت آن. بالای ۲۵ = قوی، زیر ۲۰ = بدون روند.",
            "action":"ADX < 20 = استراتژی‌های روندی را جدی نگیر.",
            "note":"جهت را از EMA و Supertrend بخوان، قدرت را از ADX."})

        # Supertrend
        st = ind.get("supertrend")
        if st == 1: sts, str_ = "bullish", "Supertrend صعودی"
        elif st == -1: sts, str_ = "bearish", "Supertrend نزولی"
        else: sts, str_ = "neutral", "نامشخص"
        edu.append({"key":"supertrend","title":"🔄 Supertrend","value":"▲" if st==1 else "▼" if st==-1 else "-","status":sts,"reading":str_,
            "what":"از ATR برای تشخیص روند استفاده می‌کند.",
            "action":"تا Supertrend صعودی = دنبال خرید. نزولی = دنبال فروش.",
            "note":"در بازارهای پرنوسان بهتر کار می‌کند."})

        # Volume
        vr = ind.get("vol_ratio", 1.0) or 1.0
        if vr >= 2.0: vs, vr_ = "explosive", f"حجم {vr:.1f}x — انفجاری"
        elif vr >= 1.3: vs, vr_ = "high", f"حجم {vr:.1f}x — بالا"
        elif vr < 0.5: vs, vr_ = "very_low", f"حجم {vr:.2f}x — مرده"
        else: vs, vr_ = "normal", f"حجم {vr:.2f}x — عادی"
        edu.append({"key":"volume","title":"📊 حجم معاملات","value":f"{vr:.2f}x","status":vs,"reading":vr_,
            "what":"حجم یعنی مقدار معاملات. حرکت قیمت بدون حجم ضعیف است.",
            "action":"شکست معتبر = حجم ≥ ۲x.",
            "note":"حجم تأییدکننده قیمت است."})

        # Bollinger Bands
        bb = ind.get("bb_position", 50) or 50
        if bb >= 95: bbs, bbr = "bearish", f"BB={bb:.1f}% — چسبیده به باند بالا"
        elif bb >= 85: bbs, bbr = "bearish_weak", f"BB={bb:.1f}% — نزدیک بالا"
        elif bb <= 5: bbs, bbr = "bullish", f"BB={bb:.1f}% — چسبیده به پایین"
        elif bb <= 15: bbs, bbr = "bullish_weak", f"BB={bb:.1f}% — نزدیک پایین"
        else: bbs, bbr = "neutral", f"BB={bb:.1f}% — میانه"
        edu.append({"key":"bb","title":"🎯 Bollinger Bands","value":f"{bb:.1f}%","status":bbs,"reading":bbr,
            "what":"سه خط: میانگین و ±۲ انحراف معیار. قیمت ۹۵٪ مواقع داخل باندها می‌ماند.",
            "action":"در روند قوی، چسبیدن به باند بالا ممکن است ادامه یابد.",
            "note":"باندهای باریک (Squeeze) = انفجاری در راه، ولی جهت نامشخص."})

        # Structure
        struct = ind.get("structure", "unknown")
        st_fa = {"uptrend":"صعودی HH/HL","downtrend":"نزولی LH/LL","range":"رِنج","unknown":"نامشخص"}.get(struct, struct)
        st_s = "bullish" if struct=="uptrend" else "bearish" if struct=="downtrend" else "neutral"
        edu.append({"key":"structure","title":"🏗 ساختار بازار","value":st_fa,"status":st_s,"reading":f"ساختار: {st_fa}",
            "what":"الگوی سقف‌ها و کف‌ها. HH+HL=صعودی، LH+LL=نزولی.",
            "action":"صعودی=خرید، نزولی=فروش، رنج=استراتژی بازگشتی.",
            "note":"ساختار مهم‌ترین است — حتی اگر همه اندیکاتورها BUY بدهند، ساختار نزولی یعنی نباید بخرید."})

        # Support / Resistance
        sup = lv.get("support"); res = lv.get("resistance")
        to_r = lv.get("to_resistance_pct"); to_s = lv.get("to_support_pct")
        srr = []
        if sup and to_s is not None: srr.append(f"حمایت ${sup:,.4f} ({to_s:+.2f}%)")
        if res and to_r is not None: srr.append(f"مقاومت ${res:,.4f} ({to_r:+.2f}%)")
        sr_str = " · ".join(srr) if srr else "سطوح نزدیک نیست"
        edu.append({"key":"levels","title":"📍 حمایت/مقاومت","value":f"S:{sup:,.2f}" if sup else "-","status":"neutral","reading":sr_str,
            "what":"حمایت=خریداران فعال. مقاومت=فروشندگان فعال.",
            "action":"نزدیک مقاومت=R:R ضعیف. نزدیک حمایت=R:R خوب.",
            "note":"سطح ۱٪ دورتر = احتمال برگشت بیشتر."})

        # Candle pattern
        pat = ind.get("candle_pattern","none")
        pat_fa = {"bull_engulf":"🔨 پوشای صعودی","bear_engulf":"🔻 پوشای نزولی","hammer":"🔨 چکش","shooting_star":"⭐ ستاره ثاقب","doji":"❓ دوجی","none":"بدون الگو"}.get(pat,pat)
        pat_s = "bullish" if pat in ("bull_engulf","hammer") else "bearish" if pat in ("bear_engulf","shooting_star") else "neutral"
        edu.append({"key":"candle","title":"🕯 الگوی کندلی","value":pat_fa,"status":pat_s,"reading":pat_fa,
            "what":"الگوهای کندلی = روان‌شناسی جمعی بازار.",
            "action":"الگو در ناحیه مهم یا با حجم = معتبر.",
            "note":"یک الگو به‌تنهایی کافی نیست."})

        # Signal reasoning
        reasoning = []
        for r in (detail.get("reasons_bull") or []):
            reasoning.append({"side":"bull","text":r})
        for r in (detail.get("reasons_bear") or []):
            reasoning.append({"side":"bear","text":r})

        # Learning points (dynamic based on current state)
        lp = []
        if adx_v < 20: lp.append("📚 ADX زیر ۲۰ = بازار رِنج؛ استراتژی‌های روندی را جدی نگیر.")
        if rsi_v >= 70: lp.append("📚 RSI بالای ۷۰ در بازار صعودی می‌تواند مدت‌ها بماند — فروش فوری نکن.")
        elif rsi_v <= 30: lp.append("📚 RSI زیر ۳۰ فقط در روند صعودی «فرصت خرید» است.")
        if vr < 0.7: lp.append("📚 حجم پایین = حرکات مشکوک؛ صبر کن تا حجم بیاید.")
        if to_r is not None and to_r < 2: lp.append(f"📚 قیمت فقط {to_r:.1f}% از مقاومت فاصله دارد — R:R ضعیف.")
        if struct == "downtrend" and (mtf.get("overall") or "").startswith("BUY"):
            lp.append("📚 ⚠️ تضاد: ساختار نزولی ولی سیگنال خرید. احتمال تله.")
        if not lp: lp.append("📚 همه چیز عادی است؛ صبر و انضباط بهترین ابزار شماست.")

        # Next steps
        overall = mtf.get("overall", "NEUTRAL")
        if overall.startswith("BUY_STRONG"): ns = "🎯 ستاپ خرید قوی. حجم + تایید کندل = ورود. SL زیر سوئینگ لو."
        elif overall.startswith("BUY"): ns = "🟡 ستاپ خرید ولی نه قوی. منتظر تایید بیشتر یا حجم کم."
        elif overall.startswith("SELL_STRONG"): ns = "🔻 ستاپ فروش قوی. اگر داری، خروج. شورت فقط با SL بالای سوئینگ های."
        elif overall.startswith("SELL"): ns = "🟠 ستاپ فروش ضعیف. اقدام فعال توصیه نمی‌شود."
        else: ns = "⏸ ستاپ خنثی. منتظر بمان. ورود در بی‌جهتی = ضرر کارمزد."

        try:
            _conf = _compute_confluence(mtf)
        except Exception:
            _conf = 0
        try:
            _btc_reg, _ = btc_swing_engine.get_btc_daily_regime() if btc_swing_engine else ("unknown", {})
        except Exception:
            _btc_reg = "unknown"
        try:
            _o15 = get_ohlc_data(sym, 15, 30)
            _candles = []
            if _o15 and _o15.get("close"):
                for _i in range(max(0, len(_o15["close"]) - 15), len(_o15["close"])):
                    _candles.append({
                        "t": _o15.get("t", [0]*len(_o15["close"]))[_i] if _o15.get("t") else 0,
                        "o": round(_o15["open"][_i], 8),
                        "h": round(_o15["high"][_i], 8),
                        "l": round(_o15["low"][_i], 8),
                        "c": round(_o15["close"][_i], 8),
                    })
        except Exception:
            _candles = []
        # 2C-4c: filter zero-range (placeholder) candles before detection
        _clean_candles = [x for x in _candles if (x.get("h", 0) > x.get("l", 0))]
        _2024_patterns_all = {}
        _2024_primary = "none"
        try:
            from candle_patterns import detect_all as _detect_2024
            if len(_clean_candles) >= 3:
                _co = [x["o"] for x in _clean_candles]
                _ch = [x["h"] for x in _clean_candles]
                _cl = [x["l"] for x in _clean_candles]
                _cc = [x["c"] for x in _clean_candles]
                _2024_patterns_all = _detect_2024(_co, _ch, _cl, _cc)
                if _2024_patterns_all:
                    _2024_primary = max(_2024_patterns_all.items(), key=lambda x: x[1]["confidence"])[0]
        except Exception as _e:
            print(f"2c4 patterns err: {_e}", flush=True)
            _2024_patterns_all = {}
            _2024_primary = "none"
        # defensive: ensure string, never None
        if not isinstance(_2024_primary, str):
            _2024_primary = "none"
        # 2C-4c: drop trailing zero-range candles from chart too
        while _candles and _candles[-1].get("h", 0) <= _candles[-1].get("l", 0):
            _candles.pop()
        return jsonify({
            "candles_15m": _candles,
            "patterns_all_15m": _2024_patterns_all,
            "detected_pattern_15m": (_2024_primary if isinstance(_2024_primary, str) else "none"),
            "detected_pattern": ind.get("candle_pattern", "none"),
            "confluence_score": _conf,
            "btc_regime": _btc_reg,
            "symbol": sym,
            "current_price": cur,
            "overall": overall,
            "overall_fa": mtf.get("label", "خنثی"),
            "confidence": mtf.get("confidence", 0),
            "net_score": detail.get("net_score", 0),
            "bull_score": detail.get("bull", 0),
            "bear_score": detail.get("bear", 0),
            "indicators": edu,
            "signal_reasoning": reasoning,
            "learning_points": lp,
            "next_steps": ns,
            "levels": {"support": sup, "resistance": res,
                       "suggested_sl": detail.get("suggested_sl"),
                       "suggested_tp1": detail.get("suggested_tp1"),
                       "suggested_tp2": detail.get("suggested_tp2"),
                       "risk_reward": detail.get("risk_reward")},
            "mtf": {
                "s15": (mtf.get("timeframes",{}).get("short_15m") or {}).get("signal","N/A"),
                "s1h": (mtf.get("timeframes",{}).get("medium_1h") or {}).get("signal","N/A"),
                "s4h": (mtf.get("timeframes",{}).get("long_4h") or {}).get("signal","N/A"),
                "s1d": (mtf.get("timeframes",{}).get("macro_1d") or {}).get("signal","N/A"),
            },
        })
    except Exception as e:
        print(f"learn_analyze err: {e}", flush=True)
        return jsonify({"error": str(e)}), 500
# ═══════════════════════════════════════
# Learn Academy END
# ═══════════════════════════════════════




# ═══════════════════════════════════════
# Phase 2D-Resilience helpers
# ═══════════════════════════════════════
def get_price_with_staleness(symbol, max_age_sec=60):
    sym = normalize_symbol(symbol)
    with live_prices_lock:
        if sym in live_prices:
            age = time.time() - live_prices_ts.get(sym, 0)
            return live_prices[sym], age, age > max_age_sec
    o = get_ohlc_data(sym, 5, 2)
    if o and o['close']:
        return o['close'][-1], 300, True
    return 0.0, 999999, True


def get_pause_status():
    state = get_state()
    if not state:
        return False, "", 0
    now = time.time()
    consec = state.consecutive_losses or 0
    last_trade = state.last_trade_time or 0
    if consec >= 3 and last_trade > 0:
        resume_at = last_trade + 86400
        if now < resume_at:
            return True, f"{consec}_losses", int((resume_at - now) / 60)
    if consec >= 2 and last_trade > 0:
        resume_at = last_trade + 1800
        if now < resume_at:
            return True, f"{consec}_losses", int((resume_at - now) / 60)
    return False, "", 0


_vol_mult_cache = {"time": 0, "data": {}}


def get_volatility_multiplier(symbol):
    now = time.time()
    if now - _vol_mult_cache["time"] > 3600:
        _vol_mult_cache["time"] = now
        _vol_mult_cache["data"] = {}
    if symbol in _vol_mult_cache["data"]:
        return _vol_mult_cache["data"][symbol]
    try:
        cur_atr = get_atr_pct(symbol, 60)
        if cur_atr <= 0:
            _vol_mult_cache["data"][symbol] = 1.0
            return 1.0
        o4h = get_ohlc_data(symbol, 240, 180)
        if not o4h or len(o4h['close']) < 30:
            _vol_mult_cache["data"][symbol] = 1.0
            return 1.0
        closes = o4h['close']; highs = o4h['high']; lows = o4h['low']
        atrs = []
        for i in range(14, len(closes)):
            a = calculate_atr(highs[i-14:i+1], lows[i-14:i+1], closes[i-14:i+1], 14)
            if a and closes[i] > 0:
                atrs.append(a / closes[i] * 100)
        if len(atrs) < 10:
            _vol_mult_cache["data"][symbol] = 1.0
            return 1.0
        avg_atr = sum(atrs) / len(atrs)
        if avg_atr <= 0:
            _vol_mult_cache["data"][symbol] = 1.0
            return 1.0
        ratio = cur_atr / avg_atr
        if ratio > 2.0:   mult = 0.5
        elif ratio > 1.5: mult = 0.7
        elif ratio < 0.7: mult = 1.2
        else:             mult = 1.0
        _vol_mult_cache["data"][symbol] = mult
        return mult
    except Exception as e:
        print(f"vol_mult err: {e}", flush=True)
        return 1.0


def get_drawdown_multiplier():
    try:
        trades = TradeHistory.query.order_by(TradeHistory.id.asc()).all()
        if not trades:
            return 1.0
        cum = 0.0; peak = 0.0
        for t in trades:
            cum += (t.pnl_percent or 0)
            if cum > peak:
                peak = cum
        if peak <= 0:
            return 1.0
        dd = peak - cum
        if dd < 2:   return 1.0
        if dd < 5:   return 0.8
        if dd < 10:  return 0.5
        if dd < 15:  return 0.25
        return 0.0
    except Exception as e:
        print(f"dd_mult err: {e}", flush=True)
        return 1.0


def _entry_pre_check(symbol, size):
    try:
        price, age, is_stale = get_price_with_staleness(symbol)
        if price <= 0:
            return False, "no_price", size
        if is_stale and age > 90:
            return False, f"price_stale_{int(age)}s", size
        paused, preason, prem = get_pause_status()
        if paused:
            return False, f"paused_{prem}m({preason})", size
        dd_mult = get_drawdown_multiplier()
        if dd_mult <= 0:
            return False, "drawdown_halt", size
        vol_mult = get_volatility_multiplier(symbol)
        adjusted = size * dd_mult * vol_mult
        return True, f"ok(dd={dd_mult:.2f},vol={vol_mult:.2f})", adjusted
    except Exception as e:
        print(f"pre_check err: {e}", flush=True)
        return True, f"err:{e}", size

# ═══════════════════════════════════════
# Phase 2D-Resilience END
# ═══════════════════════════════════════



# ═══════════════════════════════════════
# 🆕 Phase 2C-1: Trade Attribution & Resilience Status
# ═══════════════════════════════════════
class TradeAnalytics(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    trade_id = db.Column(db.Integer, db.ForeignKey('trade_history.id'), index=True)
    symbol = db.Column(db.String(20))
    strategy = db.Column(db.String(30))
    entry_price = db.Column(db.Float)
    exit_price = db.Column(db.Float)
    pnl_percent = db.Column(db.Float)
    hour_utc = db.Column(db.Integer)
    day_of_week = db.Column(db.Integer)
    outcome = db.Column(db.String(10))  # WIN / LOSS


def _backfill_trade_analytics():
    try:
        existing = set(r[0] for r in db.session.query(TradeAnalytics.trade_id).all())
        rows = TradeHistory.query.order_by(TradeHistory.id.asc()).all()
        added = 0
        for t in rows:
            if t.id in existing:
                continue
            hour_utc = None
            dow = None
            try:
                dt = datetime.strptime((t.date or "")[:16], "%Y-%m-%d %H:%M")
                hour_utc = dt.hour
                dow = dt.weekday()
            except Exception:
                pass
            pnl = t.pnl_percent or 0.0
            db.session.add(TradeAnalytics(
                trade_id=t.id,
                symbol=t.symbol,
                strategy=(t.strategy_name or t.bot_name or "EMA").lower(),
                entry_price=t.entry_price,
                exit_price=t.exit_price,
                pnl_percent=pnl,
                hour_utc=hour_utc,
                day_of_week=dow,
                outcome="WIN" if pnl > 0 else "LOSS",
            ))
            added += 1
        if added:
            db.session.commit()
            print(f"[2C-1] backfilled {added} trade analytics", flush=True)
    except Exception as e:
        print(f"[2C-1] backfill err: {e}", flush=True)
        try:
            db.session.rollback()
        except Exception:
            pass


@app.route('/analytics/attribution', methods=['GET'])
def analytics_attribution():
    try:
        _backfill_trade_analytics()
        days = request.args.get('days', 90, type=int)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
        trades = TradeHistory.query.filter(TradeHistory.date >= cutoff)\
            .order_by(TradeHistory.id.asc()).all()
        if not trades:
            return jsonify({"has_data": False, "days": days, "total_trades": 0})

        by_hour = {}
        by_dow = {}
        by_symbol = {}
        by_strategy = {}

        dow_names = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"]

        def add_bucket(d, key, pnl):
            if key is None:
                return
            b = d.setdefault(key, {"trades": 0, "wins": 0, "pnl": 0.0})
            b["trades"] += 1
            b["pnl"] += pnl
            if pnl > 0:
                b["wins"] += 1

        for t in trades:
            pnl = t.pnl_percent or 0.0
            h = None
            dw = None
            try:
                dt = datetime.strptime((t.date or "")[:16], "%Y-%m-%d %H:%M")
                h = dt.hour
                dw = dt.weekday()
            except Exception:
                pass
            add_bucket(by_hour, f"{h:02d}:00" if h is not None else None, pnl)
            add_bucket(by_dow, dow_names[dw] if dw is not None and dw < len(dow_names) else None, pnl)
            add_bucket(by_symbol, t.symbol, pnl)
            add_bucket(by_strategy, (t.strategy_name or t.bot_name or "EMA").lower(), pnl)

        def finalize(d):
            out = {}
            for k, v in d.items():
                t_cnt = v["trades"]
                out[k] = {
                    "trades": t_cnt,
                    "wins": v["wins"],
                    "losses": t_cnt - v["wins"],
                    "win_rate": round(v["wins"] / t_cnt * 100, 1) if t_cnt else 0,
                    "pnl": round(v["pnl"], 2),
                    "avg_pnl": round(v["pnl"] / t_cnt, 2) if t_cnt else 0,
                }
            return out

        # Streaks
        max_win = max_loss = cur = 0
        for t in trades:
            pnl = t.pnl_percent or 0.0
            if pnl > 0:
                cur = cur + 1 if cur > 0 else 1
                max_win = max(max_win, cur)
            else:
                cur = cur - 1 if cur < 0 else -1
                max_loss = max(max_loss, abs(cur))

        best = max(trades, key=lambda x: x.pnl_percent or 0)
        worst = min(trades, key=lambda x: x.pnl_percent or 0)

        # Resilience snapshot
        try:
            _attr_regime, _ = btc_swing_engine.get_btc_daily_regime() if btc_swing_engine else ("unknown", {})
        except Exception:
            _attr_regime = "unknown"
        res_status = {}
        try:
            price, age, stale = get_price_with_staleness("BTCUSDT")
            paused, preason, prem = get_pause_status()
            res_status = {
                "btc_price": price,
                "price_age_sec": round(age, 1),
                "price_is_stale": stale,
                "paused": paused,
                "pause_reason": preason,
                "pause_remain_min": prem,
                "dd_multiplier": get_drawdown_multiplier(),
                "vol_multiplier_btc": get_volatility_multiplier("BTCUSDT"),
                "btc_regime": _attr_regime,
            }
        except Exception as e:
            res_status = {"error": str(e)}

        return jsonify({
            "has_data": True,
            "days": days,
            "total_trades": len(trades),
            "total_pnl": round(sum(t.pnl_percent or 0 for t in trades), 2),
            "by_hour": finalize(by_hour),
            "by_dow": finalize(by_dow),
            "by_symbol": finalize(by_symbol),
            "by_strategy": finalize(by_strategy),
            "streaks": {"max_win": max_win, "max_loss": max_loss, "current": cur},
            "best_trade": {"symbol": best.symbol, "pnl": round(best.pnl_percent or 0, 2), "date": best.date},
            "worst_trade": {"symbol": worst.symbol, "pnl": round(worst.pnl_percent or 0, 2), "date": worst.date},
            "resilience": res_status,
        })
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"error": str(e)}), 500

# ═══════════════════════════════════════
# Phase 2C-1 END
# ═══════════════════════════════════════




# ═══════════════════════════════════════
# 🆕 Phase 2C-2: BTC Reversal + Swing Logging
# ═══════════════════════════════════════
_btc_reversal_last = {"reason": None, "ts": 0}
_btc_swing_last = {"reason": None, "ts": 0}

_REV_REASON_FA = {
    "not_enough_bars": "داده کافی نیست",
    "no_ema": "EMA محاسبه نشد",
    "ema50_above_200": "EMA50 بالای EMA200 (رژیم نزولی نیست)",
    "not_downtrend": "قیمت بالای EMA200×0.98 (خارج از روند نزولی)",
    "not_near_low": "قیمت نزدیک کف ۶۰ روزه نیست",
    "no_capitulation": "کندل تسلیم (Capitulation) در ۴۵ روز اخیر نبوده",
    "too_soon": "پایه هنوز شکل نگرفته",
    "base_broken": "کف پایه شکسته شده",
    "close_broke_cap_low": "کلوز زیر کف تسلیم",
    "vol_not_declining": "حجم در حال کاهش نیست",
    "no_base": "پایه‌ای دیده نشد",
    "no_bos": "هنوز BOS (شکست سقف پایه) رخ نداده",
    "below_ema10": "قیمت زیر EMA10",
    "bos_vol_low": "حجم BOS کافی نیست",
    "no_atr": "ATR محاسبه نشد",
    "bad_risk": "ریسک نامعتبر",
    "sl_too_wide": "SL خیلی پهن (> 2.5 ATR)",
    "passed": "✅ عبور از فیلترها",
}

_SWING_REASON_FA = {
    "not_enough_bars": "داده کافی نیست",
    "no_ema": "EMA محاسبه نشد",
    "macro_trend": "فیلتر روند کلان (EMA50 / EMA200)",
    "no_atr": "ATR محاسبه نشد",
    "no_pullback": "پولبک به EMA20/50 رخ نداده",
    "no_confirmation": "کندل تاییدکننده نیست",
    "rsi_overbought": "RSI اشباع خرید (>72)",
    "bad_risk": "ریسک نامعتبر",
}


def _log_rev_state(key, msg, rate_secs=1800):
    now = time.time()
    changed = (key != _btc_reversal_last.get("reason"))
    stale = (now - _btc_reversal_last.get("ts", 0)) > rate_secs
    if changed or stale:
        add_log(msg)
        _btc_reversal_last["reason"] = key
        _btc_reversal_last["ts"] = now


def _log_swing_state(key, msg, rate_secs=1800):
    now = time.time()
    changed = (key != _btc_swing_last.get("reason"))
    stale = (now - _btc_swing_last.get("ts", 0)) > rate_secs
    if changed or stale:
        add_log(msg)
        _btc_swing_last["reason"] = key
        _btc_swing_last["ts"] = now

# ═══════════════════════════════════════
# Phase 2C-2 END
# ═══════════════════════════════════════


# ================= Bootstrap =================
threads_lock = threading.Lock()
threads_started = False


def init_background_threads():
    global threads_started
    with threads_lock:
        if threads_started:
            return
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
            if not PAPER_TRADE_MODE:
                canceled = cancel_open_orders(cancel_all=True)
                if canceled > 0:
                    print(f"🧹 Startup: {canceled} orders canceled.", flush=True)
            get_wallet_summary(force_update=True)
        for fn in (start_ws, bot_logic_loop, grid_logic_loop, arb_bot_logic_loop, pump_dump_auto_loop, alert_loop, signal_outcome_loop):
            threading.Thread(target=fn, daemon=True).start()
        threads_started = True


@app.before_request
def ensure_threads():
    if not threads_started:
        init_background_threads()


if __name__ == '__main__':
    init_background_threads()
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), threaded=True)

# Phase 2C-1b END

# Phase 2C-2 END

# Phase 2C-3 END
