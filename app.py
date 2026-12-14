import os, time, threading, requests, json, websocket, base64, io, math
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

# ================= تنظیمات =================
TEST_MODE = False
RISK_PER_TRADE_PERCENT = 0.02
DAILY_DRAWDOWN_LIMIT = -3.0
FEE_PERCENT = 0.5
MAX_CONSECUTIVE_LOSSES = 3
MAX_DAILY_TRADES = 6
MIN_TRADE_USDT = 5.0
ALLOW_SPOT_SHORT = False
EMA_ALLOCATION_PERCENT = 0.60
GRID_ALLOCATION_PERCENT = 0.20
ARB_ALLOCATION_PERCENT = 0.20
DUST = 1e-8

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
    try:
        if db_url_str.startswith("sqlite"):
            with db.engine.connect() as conn:
                cols = [row[1] for row in conn.execute(text("PRAGMA table_info(bot_state)")).fetchall()]
                if cols and 'last_trade_time' not in cols:
                    conn.execute(text("ALTER TABLE bot_state ADD COLUMN last_trade_time FLOAT DEFAULT 0.0"))
                    conn.commit()
    except Exception as e:
        print(f"Schema ensure warning: {e}", flush=True)

def get_state():
    state = BotState.query.first()
    if not state:
        state = BotState(); db.session.add(state); db.session.commit()
    return state

# ================= احراز هویت Ed25519 =================
def get_nobitex_headers(method, path, body_str=""):
    if not NOBITEX_API_KEY or not NOBITEX_SECRET_KEY:
        return None
    ts = str(int(time.time() * 1000))
    msg = f"{ts}{method}{path}{body_str}".encode('utf-8')
    try:
        sk = NOBITEX_SECRET_KEY.strip().encode('utf-8')
        pad = len(sk) % 4
        if pad: sk += b'=' * (4 - pad)
        dec = base64.urlsafe_b64decode(sk)
        pk = ed25519.Ed25519PrivateKey.from_private_bytes(dec)
        sig = base64.urlsafe_b64encode(pk.sign(msg)).decode('utf-8').rstrip('=')
    except Exception as e:
        print(f"❌ Signature Error: {e}", flush=True); return None
    return {
        "Nobitex-Key": NOBITEX_API_KEY,
        "Nobitex-Signature": sig,
        "Nobitex-Timestamp": ts,
        "Content-Type": "application/json",
        "User-Agent": "TraderBot/Pro-6.0.0"
    }

# ================= توابع کمکی =================
def normalize_symbol(sym):
    s = str(sym).upper().replace("/", "").replace("-", "")
    return s if s.endswith("USDT") else s + "USDT"

def base_currency_of(symbol):
    return normalize_symbol(symbol).replace("USDT", "").lower()

def add_log(msg):
    try:
        state = get_state()
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        state.logs = '\n'.join(([line] + (state.logs.split('\n') if state.logs else []))[:30])
        db.session.commit()
    except Exception:
        db.session.rollback()
    print(msg, flush=True)

def add_grid_log(msg):
    try:
        state = GridState.query.first()
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        state.logs = '\n'.join(([line] + (state.logs.split('\n') if state.logs else []))[:30])
        db.session.commit()
    except Exception: db.session.rollback()

def add_arb_log(msg):
    try:
        state = ArbBotState.query.first()
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        state.logs = '\n'.join(([line] + (state.logs.split('\n') if state.logs else []))[:30])
        db.session.commit()
    except Exception: db.session.rollback()

def send_bale(msg):
    if not BALE_BOT_TOKEN or not BALE_CHAT_ID: return
    try:
        requests.post(f"https://tapi.bale.ai/bot{BALE_BOT_TOKEN}/sendMessage",
                      json={"chat_id": BALE_CHAT_ID, "text": msg}, timeout=8)
    except Exception: pass

# ================= مدیریت سفارشات باز و کیف پول =================
def get_open_orders():
    if TEST_MODE or not NOBITEX_API_KEY: return []
    path = "/market/orders/list"
    body = json.dumps({"status": "open"}, separators=(',', ':'))
    headers = get_nobitex_headers("POST", path, body)
    if not headers: return []
    try:
        res = requests.post(f"https://apiv2.nobitex.ir{path}", headers=headers, data=body, timeout=8)
        if res.status_code == 200 and res.json().get('status') == 'ok':
            return res.json().get('orders', [])
    except Exception as e:
        print(f"Open orders fetch err: {e}", flush=True)
    return []

def cancel_order_by_id(order_id):
    if TEST_MODE or not order_id: return False
    for path, payload in [
        ("/market/orders/update-status", {"order_id": order_id, "status": "canceled"}),
        ("/market/orders/cancel-batch", {"order_ids": [order_id]})
    ]:
        body = json.dumps(payload, separators=(',', ':'))
        headers = get_nobitex_headers("POST", path, body)
        if not headers: continue
        try:
            res = requests.post(f"https://apiv2.nobitex.ir{path}", headers=headers, data=body, timeout=8)
            if res.status_code == 200 and res.json().get('status') == 'ok':
                print(f"✅ Open order {order_id} canceled via {path}", flush=True)
                return True
        except Exception:
            continue
    return False

def cancel_open_orders(symbol=None, cancel_all=False):
    orders = get_open_orders()
    if not orders: return 0
    canceled = 0
    target_base = base_currency_of(symbol) if symbol else None
    for o in orders:
        o_src = str(o.get('srcCurrency', '')).lower()
        o_dst = str(o.get('dstCurrency', '')).lower()
        o_sym = f"{o_src}usdt" if o_dst == 'usdt' else f"{o_dst}usdt"
        if cancel_all or (target_base and (o_src == target_base or o_dst == target_base)):
            if cancel_order_by_id(o.get('id')):
                canceled += 1
    if canceled > 0:
        time.sleep(0.5)
        get_wallet_summary(force_update=True)
    return canceled

wallet_cache = {"spot": {"usdt": 0.0, "irt": 0.0, "assets": [], "blocked_usdt": 0.0},
                "margin": {"usdt": 0.0, "irt": 0.0, "assets": []},
                "last_update": 0.0}
wallet_lock = threading.Lock()

def fetch_wallets(wallet_type="spot"):
    if TEST_MODE:
        if wallet_type == "spot":
            return [{"currency":"usdt","balance":"1000","activeBalance":"1000"},
                    {"currency":"doge","balance":"500","activeBalance":"500"}]
        return []
    if not NOBITEX_API_KEY or not NOBITEX_SECRET_KEY:
        return []
    path = "/users/wallets/list"
    body = json.dumps({"type": wallet_type} if wallet_type else {}, separators=(',', ':'))
    headers = get_nobitex_headers("POST", path, body)
    if not headers: return []
    try:
        res = requests.post(f"https://apiv2.nobitex.ir{path}", headers=headers, data=body, timeout=8)
        if res.status_code == 200 and res.json().get('status') == 'ok':
            return res.json().get('wallets', [])
        print(f"Wallet {wallet_type} HTTP {res.status_code}: {res.text[:200]}", flush=True)
    except Exception as e:
        print(f"Wallet {wallet_type} err: {e}", flush=True)
    return []

def parse_balances(wallets):
    usdt_active = usdt_total = irt = blocked_usdt = 0.0
    for w in wallets:
        curr = str(w.get('currency', '')).strip().lower()
        active = float(w.get('activeBalance') or 0.0)
        total = float(w.get('balance') or 0.0)
        blocked = max(0.0, total - active)
        if curr == 'usdt':
            usdt_active += active
            usdt_total += total if total > 0 else active
            blocked_usdt += blocked
        elif curr in ('rls', 'irt'):
            irt += active if active > 0 else total
    return round(usdt_active, 4), round(usdt_total, 4), round(irt, 2), round(blocked_usdt, 4)

def extract_assets(wallets):
    assets = []
    for w in wallets:
        curr = str(w.get('currency', '')).strip().lower()
        if curr in ('usdt', 'rls', 'irt'): continue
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
            return {
                "spot": {"usdt": wallet_cache["spot"]["usdt"], "irt": wallet_cache["spot"]["irt"],
                         "blocked_usdt": wallet_cache["spot"].get("blocked_usdt", 0.0),
                         "assets": [dict(a) for a in wallet_cache["spot"]["assets"]]},
                "margin": {"usdt": wallet_cache["margin"]["usdt"], "irt": wallet_cache["margin"]["irt"],
                           "assets": [dict(a) for a in wallet_cache["margin"]["assets"]]}
            }
        spot_w = fetch_wallets("spot")
        s_active, s_total, s_irt, s_blocked = parse_balances(spot_w)
        s_assets = extract_assets(spot_w)

        margin_w = fetch_wallets("margin")
        m_active, m_total, m_irt, _ = parse_balances(margin_w)
        m_assets = extract_assets(margin_w)

        if m_total == 0 and m_irt == 0:
            all_w = fetch_wallets("")
            if any(str(w.get('type', '')).lower() == 'margin' for w in all_w):
                mw = [w for w in all_w if str(w.get('type', '')).lower() == 'margin']
                m_active, m_total, m_irt, _ = parse_balances(mw)
                m_assets = extract_assets(mw)

        wallet_cache["spot"] = {"usdt": s_active, "total_usdt": s_total,
                                "blocked_usdt": s_blocked, "irt": round(s_irt / 10, 0), "assets": s_assets}
        wallet_cache["margin"] = {"usdt": m_active, "total_usdt": m_total,
                                  "irt": round(m_irt / 10, 0), "assets": m_assets}
        wallet_cache["last_update"] = now
        print(f"✅ WALLET | Spot Active USDT={s_active} (Total={s_total}, Blocked={s_blocked}), IRT={round(s_irt/10)}, Assets={len(s_assets)} | Margin USDT={m_active}", flush=True)
        return {
            "spot": {"usdt": s_active, "irt": round(s_irt / 10, 0), "blocked_usdt": s_blocked,
                     "assets": [dict(a) for a in s_assets]},
            "margin": {"usdt": m_active, "irt": round(m_irt / 10, 0), "assets": [dict(a) for a in m_assets]}
        }

def get_account_balance(force_update=False):
    return float(get_wallet_summary(force_update)["spot"]["usdt"])

def get_allocated_balance(bot_type):
    total = get_account_balance(False)
    if bot_type == "EMA": return total * EMA_ALLOCATION_PERCENT
    if bot_type == "GRID": return total * GRID_ALLOCATION_PERCENT
    if bot_type == "ARB": return total * ARB_ALLOCATION_PERCENT
    return 0.0

def get_currency_balance(currency, wallet_type="spot"):
    wallets = fetch_wallets(wallet_type)
    total = 0.0
    cur = currency.strip().lower()
    for w in wallets:
        if str(w.get('currency', '')).strip().lower() == cur:
            active = float(w.get('activeBalance') or 0.0)
            bal = float(w.get('balance') or 0.0)
            total += active if active > 0 else bal
    return round(total, 8)

# ================= قیمت و اجرای سفارش امن =================
live_prices = {}

def get_current_price(symbol):
    norm = normalize_symbol(symbol)
    if norm in live_prices and live_prices[norm] > 0:
        return live_prices[norm]
    ohlc = get_ohlc_data(norm, 5, 2)
    if ohlc and ohlc['close']:
        return ohlc['close'][-1]
    return 0.0

def execute_nobitex_order(order_type, amount, price=0, is_margin=False, symbol_override=None, is_close=False):
    state = get_state()
    symbol = normalize_symbol(symbol_override or state.active_symbol)
    base_currency = base_currency_of(symbol)
    amount = float(amount)
    if amount <= 0:
        return {"success": False, "filled": 0.0, "reason": "amount<=0"}

    # ۱. لغو سفارشات باز قبلی برای آزادسازی USDT/SOL قفل‌شده
    if not is_margin:
        canceled = cancel_open_orders(symbol=symbol)
        if canceled > 0:
            add_log(f"🧹 {canceled} سفارش باز قدیمی برای {symbol} لغو شد.")

    if price <= 0:
        price = get_current_price(symbol)
    if price <= 0:
        add_log(f"❌ قیمت برای {symbol} نامعتبر است.")
        return {"success": False, "filled": 0.0, "reason": "no_price"}

    before_base = 0.0
    if not is_margin:
        before_base = get_currency_balance(base_currency, "spot")
        if order_type == "buy":
            usdt_bal = get_currency_balance("usdt", "spot")
            max_cost = usdt_bal * 0.98
            if max_cost < MIN_TRADE_USDT:
                add_log(f"⚠️ خرید رد شد: موجودی USDT آزاد کافی نیست (${round(usdt_bal,2)}).")
                return {"success": False, "filled": 0.0, "reason": "insufficient_usdt"}
            if amount * price > max_cost:
                amount = math.floor((max_cost / price) * 1e6) / 1e6
            if amount * price < MIN_TRADE_USDT:
                add_log(f"⚠️ خرید رد شد: ارزش سفارش کمتر از ${MIN_TRADE_USDT} (موجودی آزاد USDT: ${round(usdt_bal,2)}).")
                return {"success": False, "filled": 0.0, "reason": "min_notional"}
        else:
            if amount > before_base:
                amount = math.floor(before_base * 1e6) / 1e6
            if amount <= DUST:
                add_log(f"⚠️ فروش رد شد: موجودی {base_currency.upper()} صفر است.")
                return {"success": False, "filled": 0.0, "reason": "no_base_balance"}
            if not is_close and amount * price < MIN_TRADE_USDT:
                add_log(f"⚠️ فروش رد شد: ارزش سفارش کمتر از ${MIN_TRADE_USDT}")
                return {"success": False, "filled": 0.0, "reason": "min_notional"}

    if TEST_MODE:
        add_log(f"🧪 [TEST] {order_type.upper()} {amount} {base_currency.upper()} @ {price}")
        return {"success": True, "filled": amount, "order_id": 0}

    if not NOBITEX_API_KEY or not NOBITEX_SECRET_KEY:
        add_log("❌ کلید API نوبیتکس موجود نیست.")
        return {"success": False, "filled": 0.0, "reason": "no_api_key"}

    path = "/margin/orders/add" if is_margin else "/market/orders/add"
    payload = {
        "type": order_type,
        "srcCurrency": base_currency,
        "dstCurrency": "usdt",
        "amount": str(round(amount, 8))
    }

    # سفارش Limit تهاجمی تضمین‌کننده پر شدن فوری (Taker)
    if order_type == "buy":
        aggressive_price = round(price * 1.005, 8)
    else:
        aggressive_price = round(price * 0.995, 8)
    payload["price"] = str(aggressive_price)
    payload["execution"] = "limit"

    body = json.dumps(payload, separators=(',', ':'))
    headers = get_nobitex_headers("POST", path, body)
    if not headers:
        return {"success": False, "filled": 0.0, "reason": "sign_fail"}

    order_id = None
    try:
        res = requests.post(f"https://apiv2.nobitex.ir{path}", headers=headers, data=body, timeout=12)
        data = res.json() if res.headers.get('content-type', '').startswith('application/json') else {}
        if data.get('status') == 'ok':
            order_id = data.get('order', {}).get('id')
            add_log(f"📤 سفارش {order_type.upper()} {base_currency.upper()} ثبت شد | ID: {order_id}")
        else:
            add_log(f"❌ خطای نوبیتکس در ثبت سفارش: {res.text[:200]}")
            return {"success": False, "filled": 0.0, "reason": "exchange_reject"}
    except Exception as e:
        add_log(f"❌ خطای ارتباط سفارش: {e}")
        return {"success": False, "filled": 0.0, "reason": "connection"}

    # ۲. بررسی پر شدن سفارش و لغو در صورت باز ماندن
    filled = 0.0
    for _ in range(4):
        time.sleep(0.7)
        if not is_margin:
            after_base = get_currency_balance(base_currency, "spot")
            if order_type == "buy":
                filled = max(0.0, round(after_base - before_base, 8))
            else:
                filled = max(0.0, round(before_base - after_base, 8))
            if filled > DUST:
                break

    # بررسی سفارشات باز: اگر سفارش هنوز باز است، لغو شود تا USDT قفل نماند
    open_orders = get_open_orders()
    still_open = any(o.get('id') == order_id for o in open_orders) if order_id else False
    if still_open:
        add_log(f"⚠️ سفارش {order_id} پر نشد؛ در حال لغو برای آزادسازی سرمایه...")
        cancel_order_by_id(order_id)
        time.sleep(0.8)
        if not is_margin:
            after_base = get_currency_balance(base_currency, "spot")
            filled = max(0.0, round(after_base - before_base, 8)) if order_type == "buy" else max(0.0, round(before_base - after_base, 8))

    get_wallet_summary(force_update=True)

    if filled <= DUST:
        add_log(f"❌ سفارش {order_id} پر نشد و لغو شد. سرمایه آزاد شد.")
        return {"success": False, "filled": 0.0, "order_id": order_id, "reason": "unfilled_canceled"}

    add_log(f"✅ سفارش پر شد | مقدار واقعی: {filled}")
    return {"success": True, "filled": filled, "order_id": order_id, "requested": amount}

# ================= داده بازار و اندیکاتورها =================
def on_ws_message(ws, message):
    try:
        data = json.loads(message)
        if "push" in data and "pub" in data["push"]:
            pub = data["push"]["pub"]
            if "data" in pub:
                t = pub["data"]
                sym = t.get("symbol")
                p = float(t.get("lastTradePrice") or t.get("bestAskPrice") or 0)
                if sym and p > 0:
                    live_prices[normalize_symbol(sym)] = p
    except Exception: pass

def on_ws_close(ws, *a):
    time.sleep(5); start_ws()

def on_ws_open(ws):
    ws.send(json.dumps({"id": 1, "connect": {}}))
    for i, sym in enumerate(["BTCUSDT","ETHUSDT","SOLUSDT","XRPUSDT","DOGEUSDT","ARBUSDT","AVAXUSDT"]):
        ws.send(json.dumps({"id": i+2, "subscribe": {"channel": f"public:ticker-{sym}"}}))

def start_ws():
    websocket.WebSocketApp("wss://ws.nobitex.ir/connection/websocket",
                           on_open=on_ws_open, on_message=on_ws_message, on_close=on_ws_close).run_forever()

def get_ohlc_data(symbol, resolution=60, limit=50):
    sym = normalize_symbol(symbol)
    end = int(time.time()); start = end - limit * resolution * 60
    url = f"https://apiv2.nobitex.ir/market/udf/history?symbol={sym}&resolution={resolution}&from={start}&to={end}"
    try:
        res = requests.get(url, timeout=8)
        if res.status_code == 200 and res.json().get('s') == 'ok':
            d = res.json()
            return {"open": d['o'], "high": d['h'], "low": d['l'], "close": d['c'], "volume": d['v']}
    except Exception: pass
    return None

def check_market_crash():
    b = get_ohlc_data("BTCUSDT", 15, 3)
    if b and len(b['close']) >= 3:
        drop = (b['close'][-1] - b['close'][-2]) / b['close'][-2] * 100
        if drop < -2.5: return True
    return False

def calculate_ema(prices, period):
    if len(prices) < period: return None
    m = 2 / (period + 1); ema = sum(prices[:period]) / period
    for p in prices[period:]: ema = (p - ema) * m + ema
    return ema

def calculate_supertrend(high, low, close, period=10, mult=3):
    if len(close) < period + 1: return None
    tr = [max(high[i]-low[i], abs(high[i]-close[i-1]), abs(low[i]-close[i-1])) for i in range(1, len(close))]
    if len(tr) < period: return None
    atr = sum(tr[-period:]) / period; hl2 = (high[-1] + low[-1]) / 2
    return 1 if close[-1] > (hl2 - mult * atr) else -1

def calculate_atr(highs, lows, closes, period=14):
    if len(closes) < period + 1: return None
    tr = [max(highs[i]-lows[i], abs(highs[i]-closes[i-1]), abs(lows[i]-closes[i-1])) for i in range(1, len(closes))]
    return sum(tr[-period:]) / period

def calculate_adx(highs, lows, closes, period=14):
    if len(closes) < period * 2: return 0
    tr, pdm, mdm = [], [], []
    for i in range(1, len(closes)):
        tr.append(max(highs[i]-lows[i], abs(highs[i]-closes[i-1]), abs(lows[i]-closes[i-1])))
        up = highs[i] - highs[i-1]; down = lows[i-1] - lows[i]
        pdm.append(up if (up > down and up > 0) else 0)
        mdm.append(down if (down > up and down > 0) else 0)
    atr = sum(tr[-period:]) / period
    if atr == 0: return 0
    pdi = (sum(pdm[-period:]) / period) / atr * 100
    mdi = (sum(mdm[-period:]) / period) / atr * 100
    return abs(pdi - mdi) / (pdi + mdi) * 100 if (pdi + mdi) > 0 else 0

def calculate_rsi(closes, period=14):
    if len(closes) < period + 1: return 50.0
    gains = [closes[i]-closes[i-1] if closes[i] > closes[i-1] else 0 for i in range(1, len(closes))]
    losses = [abs(closes[i]-closes[i-1]) if closes[i] < closes[i-1] else 0 for i in range(1, len(closes))]
    ag = sum(gains[-period:]) / period; al = sum(losses[-period:]) / period
    if al == 0: return 100.0
    return 100 - (100 / (1 + ag / al))

def get_mtf_trend(symbol):
    try:
        d1 = get_ohlc_data(symbol, 1440, 50); h4 = get_ohlc_data(symbol, 240, 50)
        if not d1 or not h4: return "neutral"
        c1, c4 = d1['close'][-1], h4['close'][-1]
        e50d = calculate_ema(d1['close'], 50); e21h = calculate_ema(h4['close'], 21); e50h = calculate_ema(h4['close'], 50)
        if e50d and c1 > e50d and e21h and e50h and e21h > e50h and c4 > e50h: return "bullish"
        if e50d and c1 < e50d and e21h and e50h and e21h < e50h and c4 < e50h: return "bearish"
    except Exception: pass
    return "neutral"

def get_nobitex_movers():
    try:
        data = requests.get("https://apiv2.nobitex.ir/market/stats", timeout=8).json().get('stats', {})
        pairs = []
        for sym, info in data.items():
            if sym.endswith('-usdt'):
                try:
                    latest = float(info.get('latest') or 0); ch = float(info.get('dayChange') or 0)
                    vol = float(info.get('volumeDst') or 0)
                    if latest > 0 and vol > 30000:
                        pairs.append({"symbol": sym.replace("-usdt", "").upper(), "price": latest, "change": ch, "volume": vol})
                except Exception: continue
        pairs.sort(key=lambda x: x['change'], reverse=True)
        return {"gainers": pairs[:5], "losers": list(reversed(pairs[-5:]))}
    except Exception: return {"gainers": [], "losers": []}

def perform_pump_dump_scan():
    res = []
    for sym in ["BTCUSDT","ETHUSDT","SOLUSDT","XRPUSDT","DOGEUSDT"]:
        try:
            o = get_ohlc_data(sym, 15, 35)
            if not o or len(o['close']) < 25: continue
            closes, vols, opens = o['close'][:-1], o['volume'][:-1], o['open'][:-1]
            cur = live_prices.get(sym, o['close'][-1]); cur_open = opens[-1]; cur_vol = vols[-1]
            avg = sum(vols[-20:]) / 20 if sum(vols[-20:]) > 0 else 1
            vr = cur_vol / avg if avg > 0 else 1
            sma = sum(closes[-20:]) / 20
            sd = (sum((x-sma)**2 for x in closes[-20:]) / 20) ** 0.5
            bbw = ((sma+2*sd)-(sma-2*sd))/sma*100 if sma > 0 else 0
            rsi = calculate_rsi(closes)
            o1h = get_ohlc_data(sym, 60, 30)
            down = False
            if o1h:
                e9 = calculate_ema(o1h['close'], 9); e21 = calculate_ema(o1h['close'], 21)
                if e9 and e21 and e9 < e21: down = True
            status, color, score = "عادی", "#64748B", 0
            if bbw < 3.0:
                status, color = "در حال جمع شدن انرژی (فشردگی)", "#F59E0B"
                score = max(50, int(85 - bbw * 10))
            if vr > 2.0:
                if rsi > 65 and cur < cur_open:
                    status, color = "هشدار دامپ (فروش نهنگ)", "#EF4444"
                    score = min(100, int(70 + vr*5 + (rsi-65)))
                elif rsi < 35 and cur > cur_open and not down:
                    status, color = "احتمال پامپ (خرید نهنگ)", "#10B981"
                    score = min(100, int(70 + vr*5 + (35-rsi)))
                elif rsi < 35 and (cur < cur_open or down):
                    status, color, score = "ادامه روند نزولی", "#F97316", 50
            res.append({"symbol": sym.replace("USDT",""), "price": cur, "vol_ratio": round(vr,2),
                        "bb_width": round(bbw,2), "rsi": round(rsi,2), "status": status, "score": score, "color": color})
        except Exception: pass
    return res

def get_arbitrage_data():
    try:
        r = requests.get("https://nobitex-bot-5fs4.onrender.com/scan_arbitrage", timeout=25)
        return r.json() if r.status_code == 200 else []
    except Exception: return []

def get_binance_scan():
    try:
        r = requests.get("https://nobitex-bot-5fs4.onrender.com/scan_binance", timeout=25)
        return r.json() if r.status_code == 200 else {"gainers": [], "losers": []}
    except Exception: return {"gainers": [], "losers": []}

# ================= سینک امن با کیف پول =================
def sync_with_exchange():
    state = get_state()
    if TEST_MODE: return
    if state.in_position:
        sym = normalize_symbol(state.active_symbol)
        base = base_currency_of(sym)
        actual = get_currency_balance(base, "spot")
        if actual <= DUST:
            canceled = cancel_open_orders(symbol=sym)
            add_log(f"🔄 SYNC: {base.upper()} در کیف پول نیست. {canceled} سفارش باز لغو شد و پوزیشن ریست شد.")
            state.in_position = False; state.position_size = 0.0; state.partial_tp_hit = False
            db.session.commit()
            get_wallet_summary(force_update=True)
        elif actual < state.position_size * 0.99:
            state.position_size = actual; db.session.commit()

# ================= ربات EMA و Movers Hunter =================
def bot_logic_loop():
    last_movers_time = 0; movers_cache = {"gainers": [], "losers": []}
    last_log_time = 0; last_sync = 0
    while True:
        with app.app_context():
            try:
                state = get_state()
                today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                if state.last_reset_date != today:
                    state.daily_pnl_percent = 0.0; state.consecutive_losses = 0; state.daily_trades_count = 0
                    state.last_reset_date = today; db.session.commit(); add_log("Daily PnL Reset.")

                if state.daily_pnl_percent <= DAILY_DRAWDOWN_LIMIT or state.consecutive_losses >= MAX_CONSECUTIVE_LOSSES:
                    if state.is_active:
                        state.is_active = False; db.session.commit()
                        add_log("🚨 GLOBAL CIRCUIT BREAKER! EMA stopped.")
                        send_bale("🚨 ترمز اضطراری فعال شد.")

                if not state.is_active:
                    time.sleep(5); continue
                if state.daily_trades_count >= MAX_DAILY_TRADES:
                    time.sleep(30); continue
                if time.time() - state.last_trade_time < 600 and state.consecutive_losses > 0:
                    time.sleep(10); continue

                # سینک دوره‌ای پوزیشن با کیف پول
                if state.in_position and time.time() - last_sync > 25:
                    sym = normalize_symbol(state.active_symbol)
                    base = base_currency_of(sym)
                    actual = get_currency_balance(base, "spot")
                    if actual <= DUST:
                        canceled = cancel_open_orders(symbol=sym)
                        add_log(f"🔄 SYNC: {base.upper()} در کیف پول نیست. {canceled} سفارش باز لغو شد. ریست پوزیشن.")
                        state.in_position = False; state.position_size = 0.0; state.partial_tp_hit = False
                        db.session.commit()
                        get_wallet_summary(force_update=True)
                    elif actual < state.position_size * 0.99:
                        state.position_size = actual; db.session.commit()
                    last_sync = time.time()

                # اگر USDT قفل شده باشد و موجودی آزاد کم باشد، سفارشات باز قدیمی را لغو کن
                summary = get_wallet_summary(force_update=False)
                if summary["spot"].get("blocked_usdt", 0.0) > 1.0 and summary["spot"]["usdt"] < MIN_TRADE_USDT:
                    canceled = cancel_open_orders(cancel_all=True)
                    if canceled > 0:
                        add_log(f"🧹 {canceled} سفارش باز قفل‌کننده USDT لغو شد.")
                        get_wallet_summary(force_update=True)

                # ۱. شکارچی بازار
                if state.active_strategy == "movers_hunter" and not state.in_position:
                    if check_market_crash():
                        if time.time() - last_log_time > 60:
                            add_log("🛑 Market crash detected. Skip Movers.")
                            last_log_time = time.time()
                        time.sleep(15); continue
                    if time.time() - last_movers_time > 180:
                        movers_cache = get_nobitex_movers(); last_movers_time = time.time()

                    def analyze(sym, is_gainer):
                        try:
                            o = get_ohlc_data(sym, 15, 50)
                            if not o or len(o['close']) < 30: return None
                            closes, vols = o['close'], o['volume']
                            cur = live_prices.get(sym, closes[-1])
                            rsi = calculate_rsi(closes)
                            e9 = calculate_ema(closes, 9); e21 = calculate_ema(closes, 21)
                            avg = sum(vols[-20:]) / 20 if sum(vols[-20:]) > 0 else 1
                            vr = vols[-1] / avg if avg > 0 else 1
                            if is_gainer:
                                if 40 < rsi < 58 and e21 and e9 and cur > e21 and cur > e9 and vr > 1.1:
                                    return {"rsi": rsi, "price": cur, "ohlc": o, "reason": "Pullback Uptrend"}
                            else:
                                if rsi < 35 and e9 and closes[-1] > e9 and closes[-2] <= e9 and vr > 1.3:
                                    return {"rsi": rsi, "price": cur, "ohlc": o, "reason": "Reversal Confirmed"}
                        except Exception: return None

                    best = None; sel = None
                    for g in movers_cache.get("gainers", []):
                        sym = f"{g['symbol']}USDT"
                        a = analyze(sym, True)
                        if a: best, sel = sym, a; break
                    if not best:
                        for l in movers_cache.get("losers", []):
                            sym = f"{l['symbol']}USDT"
                            a = analyze(sym, False)
                            if a: best, sel = sym, a; break

                    if best and sel:
                        cur_price = live_prices.get(best, sel['price'])
                        balance = get_allocated_balance("EMA")
                        atr = calculate_atr(sel['ohlc']['high'], sel['ohlc']['low'], sel['ohlc']['close'], 14)
                        if atr and balance >= MIN_TRADE_USDT:
                            sl = cur_price - atr * 2.5
                            risk_amt = balance * RISK_PER_TRADE_PERCENT
                            size = risk_amt / abs(cur_price - sl) if abs(cur_price - sl) > 0 else 0
                            size = math.floor(size * 1e6) / 1e6
                            # محدود کردن حجم به کل موجودی آزاد USDT
                            avail_usdt = get_account_balance(False)
                            if size * cur_price > avail_usdt * 0.95:
                                size = math.floor((avail_usdt * 0.95 / cur_price) * 1e6) / 1e6
                            if size * cur_price >= MIN_TRADE_USDT:
                                res = execute_nobitex_order("buy", size, cur_price, symbol_override=best)
                                if res.get("success") and res.get("filled", 0) > DUST:
                                    state.active_symbol = best
                                    state.in_position = True; state.position_type = "long"
                                    state.entry_price = cur_price; state.stop_loss = sl
                                    state.take_profit = cur_price + atr * 3.0
                                    state.position_size = res["filled"]
                                    state.daily_trades_count += 1; state.partial_tp_hit = False
                                    db.session.commit()
                                    add_log(f"🚀 Movers LONG {best} | Filled: {res['filled']}")
                                    send_bale(f"🚀 Movers LONG {best} باز شد.")
                                else:
                                    if time.time() - last_log_time > 60:
                                        add_log(f"⏸ Movers order failed on {best}: {res.get('reason')}")
                                        last_log_time = time.time()
                            elif time.time() - last_log_time > 60:
                                add_log(f"⏸ Movers signal on {best} but size ${round(size*cur_price,2)} < min.")
                                last_log_time = time.time()
                    time.sleep(5); continue

                # ۲. EMA / استراتژی روندی
                current_symbol = state.active_symbol
                o = get_ohlc_data(current_symbol, 60, 60)
                if not o or len(o['close']) < 30:
                    time.sleep(5); continue
                closes, highs, lows = o['close'], o['high'], o['low']
                cur_price = live_prices.get(current_symbol, closes[-1])

                if not state.in_position:
                    if check_market_crash():
                        if time.time() - last_log_time > 60:
                            add_log("🛑 Market crash filter.")
                            last_log_time = time.time()
                        time.sleep(10); continue

                    atr = calculate_atr(highs, lows, closes, 14)
                    adx = calculate_adx(highs, lows, closes, 14)
                    if adx < 20:
                        if time.time() - last_log_time > 60:
                            add_log(f"⏸ {current_symbol} ADX weak ({adx:.1f}).")
                            last_log_time = time.time()
                        time.sleep(10); continue

                    signal = None; strategy = state.active_strategy
                    if strategy == "ema":
                        e9 = calculate_ema(closes, 9); e21 = calculate_ema(closes, 21); st = calculate_supertrend(highs, lows, closes)
                        if e9 and e21 and st:
                            if e9 > e21 and st == 1: signal = "long"
                            elif e9 < e21 and st == -1: signal = "short"
                    elif strategy == "macd":
                        e12 = calculate_ema(closes, 12); e26 = calculate_ema(closes, 26)
                        if e12 and e26:
                            macd = e12 - e26; sig = macd * 0.9
                            signal = "long" if macd > sig else "short"
                    elif strategy == "dip_hunter":
                        if calculate_rsi(closes) < 32: signal = "long"

                    if signal == "short" and not ALLOW_SPOT_SHORT:
                        if time.time() - last_log_time > 60:
                            add_log(f"⏸ Short ignored on {current_symbol} (Spot).")
                            last_log_time = time.time()
                        signal = None

                    if signal and atr:
                        mtf = get_mtf_trend(current_symbol)
                        if (signal == "long" and "bearish" in mtf) or (signal == "short" and "bullish" in mtf):
                            if time.time() - last_log_time > 60:
                                add_log(f"⏸ MTF {mtf} rejects {signal.upper()}.")
                                last_log_time = time.time()
                            time.sleep(10); continue

                        balance = get_allocated_balance("EMA")
                        if balance < MIN_TRADE_USDT:
                            if time.time() - last_log_time > 60:
                                add_log(f"❌ موجودی کافی نیست (${round(balance,2)}).")
                                last_log_time = time.time()
                            time.sleep(20); continue

                        if signal == "long":
                            sl = cur_price - atr * 2.2
                            risk_amt = balance * RISK_PER_TRADE_PERCENT
                            size = risk_amt / abs(cur_price - sl) if abs(cur_price - sl) > 0 else 0
                            size = math.floor(size * 1e6) / 1e6
                            avail = get_account_balance(False)
                            if size * cur_price > avail * 0.95:
                                size = math.floor((avail * 0.95 / cur_price) * 1e6) / 1e6
                            if size * cur_price >= MIN_TRADE_USDT:
                                res = execute_nobitex_order("buy", size, cur_price, symbol_override=current_symbol)
                                if res.get("success") and res.get("filled", 0) > DUST:
                                    state.in_position = True; state.position_type = "long"
                                    state.entry_price = cur_price; state.stop_loss = sl
                                    state.take_profit = cur_price + atr * 3.0
                                    state.position_size = res["filled"]
                                    state.daily_trades_count += 1; state.partial_tp_hit = False
                                    db.session.commit()
                                    add_log(f"LONG {current_symbol} | Filled: {res['filled']}")
                                    send_bale(f"LONG {current_symbol} باز شد.")
                    else:
                        if time.time() - last_log_time > 60:
                            add_log(f"🔎 Analyzing {current_symbol}... Waiting signal.")
                            last_log_time = time.time()

                else:
                    # مدیریت پوزیشن باز
                    atr = calculate_atr(highs, lows, closes, 14) or (cur_price * 0.01)
                    if state.position_type == "long":
                        if cur_price >= state.take_profit and not state.partial_tp_hit:
                            half = math.floor((state.position_size / 2) * 1e6) / 1e6
                            if half * cur_price >= MIN_TRADE_USDT:
                                res = execute_nobitex_order("sell", half, cur_price, symbol_override=current_symbol)
                                if res.get("success"):
                                    sold = res.get("filled", half)
                                    state.position_size = max(0.0, state.position_size - sold)
                                    state.stop_loss = state.entry_price
                                    state.partial_tp_hit = True
                                    if state.position_size <= DUST:
                                        state.in_position = False; state.partial_tp_hit = False
                                    else:
                                        state.take_profit = cur_price + atr * 3.0
                                    db.session.commit()
                                    add_log(f"💰 PARTIAL TP: فروش {sold} از {current_symbol}")
                                    send_bale(f"💰 سود پله‌ای {current_symbol}: ۵۰٪ فروخته شد.")
                        if cur_price > state.entry_price + atr * 1.5:
                            new_sl = cur_price - atr * 2.2
                            if new_sl > state.stop_loss:
                                state.stop_loss = new_sl; db.session.commit()

                        if cur_price <= state.stop_loss:
                            res = execute_nobitex_order("sell", state.position_size, cur_price, symbol_override=current_symbol, is_close=True)
                            if res.get("success"):
                                sold = res.get("filled", state.position_size)
                                remaining = max(0.0, state.position_size - sold)
                                if remaining <= DUST:
                                    raw = ((cur_price - state.entry_price) / state.entry_price) * 100
                                    pnl = raw - FEE_PERCENT
                                    db.session.add(TradeHistory(symbol=current_symbol, trade_type="long",
                                                               entry_price=state.entry_price, exit_price=cur_price,
                                                               pnl_percent=pnl,
                                                               date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                                                               bot_name="EMA"))
                                    state.in_position = False; state.position_size = 0.0; state.partial_tp_hit = False
                                    state.daily_pnl_percent += pnl
                                    if pnl < 0:
                                        state.consecutive_losses += 1; state.last_trade_time = time.time()
                                    else:
                                        state.consecutive_losses = 0
                                    db.session.commit()
                                    add_log(f"🔴 بسته شد | PnL: {round(pnl,2)}%")
                                    send_bale(f"پوزیشن {current_symbol} بسته شد | PnL: {round(pnl,2)}%")
                                else:
                                    state.position_size = remaining; db.session.commit()
                                    add_log(f"⚠️ فروش ناقص؛ باقی‌مانده: {remaining}")
            except Exception as e:
                add_log(f"Loop Error: {e}"); db.session.rollback()
        time.sleep(3)

# ================= گرید و آربیتراژ =================
def grid_logic_loop():
    time.sleep(10)
    while True:
        with app.app_context():
            try:
                state = GridState.query.first()
                if state and state.is_active and state.upper_price > 0 and state.lower_price > 0:
                    o = get_ohlc_data(state.symbol, 5, 2)
                    if o and o['close']:
                        cur = live_prices.get(normalize_symbol(state.symbol), o['close'][-1])
                        if cur <= state.lower_price * 0.95:
                            add_grid_log("🚨 HARD STOP LOSS GRID! Stopping.")
                            state.is_active = False; db.session.commit()
                            send_bale("🚨 ربات گرید متوقف شد.")
                            continue
                        alloc = get_allocated_balance("GRID")
                        if alloc < MIN_TRADE_USDT: time.sleep(20); continue
                        order_size = (alloc * 0.5) / cur
                        if cur <= state.lower_price:
                            res = execute_nobitex_order("buy", order_size, cur, symbol_override=state.symbol)
                            if res.get("success"):
                                add_grid_log(f"🟢 GRID BUY {state.symbol} @ {round(cur,4)}")
                                db.session.add(TradeHistory(symbol=state.symbol, trade_type="grid_buy",
                                                           entry_price=cur, exit_price=cur, pnl_percent=0,
                                                           date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                                                           bot_name="GRID")); db.session.commit()
                        elif cur >= state.upper_price:
                            res = execute_nobitex_order("sell", order_size, cur, symbol_override=state.symbol)
                            if res.get("success"):
                                add_grid_log(f"🔴 GRID SELL {state.symbol} @ {round(cur,4)}")
                                db.session.add(TradeHistory(symbol=state.symbol, trade_type="grid_sell",
                                                           entry_price=cur, exit_price=cur, pnl_percent=0,
                                                           date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                                                           bot_name="GRID")); db.session.commit()
            except Exception as e:
                print(f"Grid err: {e}", flush=True); db.session.rollback()
        time.sleep(5)

def arb_bot_logic_loop():
    time.sleep(20)
    while True:
        with app.app_context():
            try:
                state = ArbBotState.query.first()
                if state and state.is_active:
                    arb = get_arbitrage_data()
                    if not arb: time.sleep(60); continue
                    alloc = get_allocated_balance("ARB")
                    if alloc < MIN_TRADE_USDT: time.sleep(60); continue
                    if not state.in_position:
                        opp = arb[0]
                        sym = normalize_symbol(opp['symbol'])
                        size = (alloc * 0.5) / opp['nobitex_price']
                        if opp['spread'] >= 2.5:
                            res = execute_nobitex_order("sell", size, opp['nobitex_price'], is_margin=True, symbol_override=sym)
                            if res.get("success"):
                                state.in_position = True; state.position_type = "short"
                                state.symbol = opp['symbol']; state.entry_spread = opp['spread']
                                state.entry_nobitex_price = opp['nobitex_price']
                                state.stop_loss_price = opp['nobitex_price'] * 1.05
                                db.session.commit()
                        elif opp['spread'] <= -2.5:
                            res = execute_nobitex_order("buy", size, opp['nobitex_price'], is_margin=True, symbol_override=sym)
                            if res.get("success"):
                                state.in_position = True; state.position_type = "long"
                                state.symbol = opp['symbol']; state.entry_spread = opp['spread']
                                state.entry_nobitex_price = opp['nobitex_price']
                                state.stop_loss_price = opp['nobitex_price'] * 0.95
                                db.session.commit()
            except Exception as e:
                print(f"Arb err: {e}", flush=True); db.session.rollback()
        time.sleep(30)

# ================= اسکنر و گزارش =================
last_alerts = {}
def pump_dump_auto_loop():
    time.sleep(20)
    while True:
        try:
            for item in perform_pump_dump_scan():
                if item['score'] >= 85:
                    sym = item['symbol']
                    if sym not in last_alerts or time.time() - last_alerts[sym] > 14400:
                        send_bale(f"رادار پامپ/دامپ: {item['status']} برای {sym} | قیمت: {round(item['price'],4)} | احتمال: {item['score']}%")
                        last_alerts[sym] = time.time()
        except Exception: pass
        time.sleep(300)

last_arb_alerts = {}
def arbitrage_alert_loop():
    time.sleep(15)
    while True:
        try:
            for item in get_arbitrage_data():
                if abs(item.get('spread', 0)) >= 2.0:
                    sym = item['symbol']
                    if sym not in last_arb_alerts or time.time() - last_arb_alerts[sym] > 7200:
                        send_bale(f"🚨 آربیتراژ: {sym} | اختلاف: {item['spread']}%")
                        last_arb_alerts[sym] = time.time()
        except Exception: pass
        time.sleep(600)

last_report_date = ""
def daily_report_loop():
    global last_report_date
    time.sleep(30)
    while True:
        try:
            now = datetime.now(); today = now.strftime("%Y-%m-%d")
            if now.strftime("%H:%M") == "23:59" and last_report_date != today:
                with app.app_context():
                    state = get_state(); grid = GridState.query.first(); arb = ArbBotState.query.first()
                    total = TradeHistory.query.count()
                    wins = TradeHistory.query.filter(TradeHistory.pnl_percent > 0).count()
                    wr = round(wins/total*100,1) if total else 0
                    send_bale(f"📊 گزارش روزانه ({today})\nEMA: {'فعال' if state.is_active else 'خاموش'} | پوزیشن: {'باز' if state.in_position else 'بسته'}\nگرید: {'فعال' if grid.is_active else 'خاموش'} | آربیتراژ: {'فعال' if arb.is_active else 'خاموش'}\nکل معاملات: {total} | نرخ برد: {wr}% | PnL امروز: {round(state.daily_pnl_percent,2)}%")
                    last_report_date = today
        except Exception: pass
        time.sleep(60)

# ================= API Routes =================
@app.route('/status', methods=['GET'])
def get_status():
    s = get_state()
    return jsonify({"is_active": s.is_active, "in_position": s.in_position, "position_type": s.position_type,
                    "entry_price": s.entry_price, "stop_loss": s.stop_loss, "take_profit": s.take_profit,
                    "position_size": s.position_size, "active_symbol": s.active_symbol,
                    "active_strategy": s.active_strategy, "daily_pnl": round(s.daily_pnl_percent, 2),
                    "consecutive_losses": s.consecutive_losses,
                    "logs": s.logs.split('\n') if s.logs else []})

@app.route('/wallet_balance', methods=['GET'])
def wallet_balance():
    return jsonify({"usdt_balance": get_account_balance(True)})

@app.route('/wallet_details', methods=['GET'])
def wallet_details():
    force = request.args.get('force', '0') == '1'
    return jsonify(get_wallet_summary(force_update=force))

@app.route('/cancel_open_orders', methods=['POST'])
def api_cancel_open_orders():
    canceled = cancel_open_orders(cancel_all=True)
    return jsonify({"status": "success", "canceled": canceled, "message": f"{canceled} سفارش باز لغو شد."})

@app.route('/journal', methods=['GET'])
def get_journal():
    page = int(request.args.get('page', 1)); bf = request.args.get('bot', 'ALL')
    q = TradeHistory.query if bf == 'ALL' else TradeHistory.query.filter(TradeHistory.bot_name == bf)
    gp = q.filter(TradeHistory.pnl_percent > 0).with_entities(func.sum(TradeHistory.pnl_percent)).scalar() or 0
    gl = abs(q.filter(TradeHistory.pnl_percent < 0).with_entities(func.sum(TradeHistory.pnl_percent)).scalar() or 0)
    total = q.count(); wins = q.filter(TradeHistory.pnl_percent > 0).count()
    tp = q.order_by(TradeHistory.id.desc()).paginate(page=page, per_page=20, error_out=False)
    return jsonify({"trades": [{"symbol": t.symbol, "type": t.trade_type, "entry": str(t.entry_price),
                                "exit": str(t.exit_price), "pnl": round(t.pnl_percent,2), "date": t.date,
                                "bot_name": t.bot_name} for t in tp.items],
                    "stats": {"profit_factor": round(gp/gl,2) if gl > 0 else 0,
                              "win_rate": round(wins/total*100,2) if total else 0, "total_trades": total},
                    "has_next": tp.has_next})

@app.route('/dashboard_stats', methods=['GET'])
def dashboard_stats():
    s = get_state(); g = GridState.query.first(); a = ArbBotState.query.first()
    total = TradeHistory.query.count(); wins = TradeHistory.query.filter(TradeHistory.pnl_percent > 0).count()
    gp = db.session.query(func.sum(TradeHistory.pnl_percent)).filter(TradeHistory.pnl_percent > 0).scalar() or 0
    gl = abs(db.session.query(func.sum(TradeHistory.pnl_percent)).filter(TradeHistory.pnl_percent < 0).scalar() or 0)
    return jsonify({"ema_active": s.is_active, "grid_active": g.is_active, "arb_active": a.is_active,
                    "total_trades": total, "win_rate": round(wins/total*100,1) if total else 0,
                    "net_pnl": round(gp-gl,2)})

@app.route('/global_stop', methods=['POST'])
def global_stop():
    get_state().is_active = False; GridState.query.first().is_active = False; ArbBotState.query.first().is_active = False
    db.session.commit(); add_log("🚨 GLOBAL STOP")
    return jsonify({"status": "success", "message": "همه ربات‌ها خاموش شدند."})

@app.route('/toggle', methods=['POST'])
def toggle_bot():
    s = get_state()
    if s.daily_pnl_percent <= DAILY_DRAWDOWN_LIMIT and not s.is_active:
        return jsonify({"status": "error", "message": "ترمز روزانه فعال است!"}), 400
    s.is_active = not s.is_active; db.session.commit(); add_log("User toggled bot.")
    return jsonify({"status": "success", "is_active": s.is_active})

@app.route('/reset_breaker', methods=['POST'])
def reset_breaker():
    s = get_state(); s.consecutive_losses = 0; s.daily_pnl_percent = 0.0; db.session.commit()
    return jsonify({"status": "success", "message": "ریست شد."})

@app.route('/set_symbol', methods=['POST'])
def set_symbol():
    s = get_state()
    if s.in_position: return jsonify({"status": "error", "message": "پوزیشن باز است!"}), 400
    d = request.json or {}
    if d.get('symbol'): s.active_symbol = normalize_symbol(d['symbol']); db.session.commit()
    return jsonify({"status": "success", "symbol": s.active_symbol})

@app.route('/set_strategy', methods=['POST'])
def set_strategy():
    s = get_state()
    if s.in_position: return jsonify({"status": "error", "message": "پوزیشن باز است!"}), 400
    d = request.json or {}
    if d.get('strategy'): s.active_strategy = d['strategy']; db.session.commit()
    return jsonify({"status": "success", "strategy": s.active_strategy})

@app.route('/close_position', methods=['POST'])
def close_position():
    s = get_state()
    if s.in_position:
        res = execute_nobitex_order("sell" if s.position_type == "long" else "buy",
                                    s.position_size, 0, symbol_override=s.active_symbol, is_close=True)
        if res.get("success"):
            s.in_position = False; s.position_size = 0.0; s.partial_tp_hit = False
            db.session.commit(); return jsonify({"status": "success", "message": "بسته شد."})
        return jsonify({"status": "error", "message": "خطا در ارسال سفارش."}), 500
    return jsonify({"status": "error", "message": "پوزیشن بازی نیست."}), 400

@app.route('/scan_pump_dump', methods=['GET'])
def api_scan_pump_dump(): return jsonify(perform_pump_dump_scan())

@app.route('/scan_movers', methods=['GET'])
def api_scan_movers(): return jsonify(get_nobitex_movers())

@app.route('/scan_binance', methods=['GET'])
def api_scan_binance(): return jsonify(get_binance_scan())

@app.route('/scan_arbitrage', methods=['GET'])
def api_scan_arbitrage(): return jsonify(get_arbitrage_data())

@app.route('/grid/status', methods=['GET'])
def grid_status():
    s = GridState.query.first()
    return jsonify({"is_active": s.is_active, "symbol": s.symbol, "upper_price": s.upper_price,
                    "lower_price": s.lower_price, "grid_count": s.grid_count,
                    "logs": s.logs.split('\n') if s.logs else []})

@app.route('/grid/toggle', methods=['POST'])
def grid_toggle():
    s = GridState.query.first(); s.is_active = not s.is_active; db.session.commit()
    add_grid_log("User toggled Grid."); return jsonify({"status": "success", "is_active": s.is_active})

@app.route('/grid/set_params', methods=['POST'])
def grid_set_params():
    s = GridState.query.first(); d = request.json or {}
    if d.get('upper') and d.get('lower') and d.get('symbol'):
        s.upper_price = float(d['upper']); s.lower_price = float(d['lower']); s.symbol = normalize_symbol(d['symbol'])
        db.session.commit(); add_grid_log("Grid params updated."); return jsonify({"status": "success"})
    return jsonify({"status": "error", "message": "اطلاعات ناقص"}), 400

@app.route('/arb_bot/status', methods=['GET'])
def arb_bot_status():
    s = ArbBotState.query.first()
    return jsonify({"is_active": s.is_active, "symbol": s.symbol, "in_position": s.in_position,
                    "position_type": s.position_type, "entry_spread": s.entry_spread,
                    "logs": s.logs.split('\n') if s.logs else []})

@app.route('/arb_bot/toggle', methods=['POST'])
def arb_bot_toggle():
    s = ArbBotState.query.first(); s.is_active = not s.is_active; db.session.commit()
    add_arb_log("User toggled Arb."); return jsonify({"status": "success", "is_active": s.is_active})

@app.route('/arb_bot/force_reset', methods=['POST'])
def arb_bot_force_reset():
    s = ArbBotState.query.first(); s.in_position = False; s.position_type = "none"; s.symbol = "AUTO"
    db.session.commit(); add_arb_log("Arb Reset.")
    return jsonify({"status": "success", "message": "ریست شد."})

@app.route('/analyze', methods=['POST', 'OPTIONS'])
def analyze_chart():
    if request.method == 'OPTIONS': return jsonify({"status": "ok"}), 200
    if 'image' not in request.files: return jsonify({"error": "عکسی ارسال نشده"}), 400
    try:
        img = PIL.Image.open(io.BytesIO(request.files['image'].read()))
        img.thumbnail((800, 800)); buf = io.BytesIO(); img.convert('RGB').save(buf, format="JPEG")
        b64 = base64.b64encode(buf.getvalue()).decode('utf-8')
        prompt = "You are a professional technical analyst. Analyze chart in Persian: 1 Trend 2 Support/Resistance 3 Indicators 4 Patterns 5 Trading Plan."
        text = ""
        if GEMINI_API_KEY:
            try: text = gemini_client.models.generate_content(model='gemini-2.5-flash', contents=[prompt, img]).text
            except Exception: pass
        if not text and GROQ_API_KEY:
            try:
                r = groq_client.chat.completions.create(model="meta-llama/llama-4-scout-17b-16e-instruct",
                    messages=[{"role":"user","content":[{"type":"text","text":prompt},
                    {"type":"image_url","image_url":{"url":"data:image/jpeg;base64,"+b64}}]}],
                    temperature=0.5, max_tokens=1000)
                text = r.choices[0].message.content
            except Exception: pass
        return jsonify({"analysis": text}) if text else (jsonify({"error": "AI Failed"}), 500)
    except Exception as e: return jsonify({"error": str(e)}), 500

# ================= راه‌اندازی امن تردها با Lock =================
threads_lock = threading.Lock()
threads_started = False

def init_background_threads():
    global threads_started
    with threads_lock:
        if threads_started:
            return
        with app.app_context():
            db.create_all(); ensure_db_schema()
            if not BotState.query.first(): db.session.add(BotState())
            if not GridState.query.first(): db.session.add(GridState())
            if not ArbBotState.query.first(): db.session.add(ArbBotState())
            db.session.commit()
            # در استارتاپ هر سفارش باز قدیمی که سرمایه را قفل کرده لغو شود
            canceled = cancel_open_orders(cancel_all=True)
            if canceled > 0:
                print(f"🧹 Startup: {canceled} open orders canceled.", flush=True)
            sync_with_exchange()
            get_wallet_summary(force_update=True)
        for fn in (start_ws, bot_logic_loop, grid_logic_loop, arb_bot_logic_loop,
                   pump_dump_auto_loop, arbitrage_alert_loop, daily_report_loop):
            threading.Thread(target=fn, daemon=True).start()
        threads_started = True

@app.before_request
def ensure_threads():
    if not threads_started:
        init_background_threads()

if __name__ == '__main__':
    init_background_threads()
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), threaded=True)
