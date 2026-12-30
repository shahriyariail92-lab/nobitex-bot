"""
weekly_report.py — گزارش هفتگی عملکرد ربات به بله
اجرا: هر جمعه 20:00 UTC (23:30 تهران)
"""
import os, sys, requests
from datetime import datetime, timedelta, timezone

try:
    with open('/root/nobitex-bot/.env', 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if '=' in line and not line.startswith('#'):
                k, v = line.split('=', 1)
                v = v.strip().strip('"').strip("'")
                os.environ.setdefault(k.strip(), v)
except Exception:
    pass

BALE_BOT_TOKEN = os.environ.get('BALE_BOT_TOKEN', '').strip()
BALE_CHAT_ID = os.environ.get('BALE_CHAT_ID', '').strip()
API_BASE = 'http://127.0.0.1:5000'


def send_bale(msg):
    if not BALE_BOT_TOKEN or not BALE_CHAT_ID:
        print('⚠️ BALE not configured')
        return False
    try:
        r = requests.post(
            f"https://tapi.bale.ai/bot{BALE_BOT_TOKEN}/sendMessage",
            json={"chat_id": BALE_CHAT_ID, "text": msg},
            timeout=10
        )
        return r.status_code == 200
    except Exception as e:
        print(f'send_bale error: {e}')
        return False


def main():
    try:
        status = requests.get(f"{API_BASE}/status", timeout=10).json()
    except Exception as e:
        print(f'status error: {e}')
        return

    try:
        dash = requests.get(f"{API_BASE}/dashboard_stats", timeout=10).json()
    except Exception:
        dash = {}

    try:
        journal = requests.get(f"{API_BASE}/journal?page=1&bot=ALL", timeout=10).json()
    except Exception:
        journal = {}

    now = datetime.now(timezone.utc)
    week_ago = now - timedelta(days=7)
    trades = journal.get('trades', [])
    week_trades = []
    for t in trades:
        try:
            dt = datetime.strptime(t['date'], '%Y-%m-%d %H:%M').replace(tzinfo=timezone.utc)
            if dt >= week_ago:
                week_trades.append(t)
        except Exception:
            pass

    wins = [t for t in week_trades if t['pnl'] > 0]
    losses = [t for t in week_trades if t['pnl'] <= 0]
    wr = len(wins) / len(week_trades) * 100 if week_trades else 0
    total_pnl = sum(t['pnl'] for t in week_trades)

    active_strat = status.get('active_strategy', '?')
    active_sym = status.get('active_symbol', '?')
    is_active = status.get('is_active', False)
    paper = status.get('paper_mode', True)
    in_pos = status.get('in_position', False)
    daily_pnl = status.get('daily_pnl', 0) or 0
    consec_loss = status.get('consecutive_losses', 0) or 0

    msg = f"""📊 گزارش هفتگی ربات
🗓 {now.strftime('%Y-%m-%d')}

⚙️ وضعیت فعلی:
• ربات: {'فعال ✅' if is_active else 'خاموش ⛔'}
• حالت: {'Paper 📝' if paper else 'Live ⚠️'}
• استراتژی: {active_strat}
• نماد: {active_sym}
• پوزیشن باز: {'بله' if in_pos else 'خیر'}
• سود روزانه: {daily_pnl:+.2f}%
• باخت متوالی: {consec_loss}

📈 هفته گذشته:
• معاملات: {len(week_trades)}
• برد/باخت: {len(wins)}/{len(losses)}
• نرخ برد: {wr:.1f}%
• مجموع PnL: {total_pnl:+.2f}%

📊 کل:
• کل معاملات: {dash.get('total_trades', 0)}
• نرخ برد کل: {dash.get('win_rate', 0)}%
• Net PnL: {dash.get('net_pnl', 0):+.2f}%
"""
    ok = send_bale(msg)
    print('✅ Weekly report sent' if ok else '❌ Failed to send')


if __name__ == '__main__':
    main()
