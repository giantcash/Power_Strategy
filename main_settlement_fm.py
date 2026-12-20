##### Shioaji 權勢策略_台指期 1220 加入前日振幅
import shioaji as sj
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from datetime import datetime, timedelta, time, date
import requests
import os
import io
import sys
import calendar
import functools
from FinMind.data import DataLoader

# --- 動態偵測 Shioaji Timeout 例外類別 (相容所有版本) ---
_SJ_TIMEOUT = getattr(sj.error, 'TimeoutError',
                       getattr(sj, 'ShioajiTimeoutError', Exception))
SJ_RETRY_EXCEPTIONS = (_SJ_TIMEOUT, ConnectionError, TimeoutError, OSError)

# ==========================================
# --- 核心邏輯設定區 (自動載入同目錄 .env，系統環境變數優先) ---
# ==========================================
def _load_local_env():
    """從同目錄 .env 載入環境變數 (不覆蓋已存在的系統環境變數)"""
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.isfile(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, val)

_load_local_env()

DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK", "你的_DISCORD_WEBHOOK_URL")
TG_TOKEN = os.getenv("TG_TOKEN", "你的_TG_TOKEN")
TG_CHAT_ID = os.getenv("TG_CHAT_ID", "你的_TG_CHAT_ID")
API_KEY = os.getenv("API_KEY", "你的_API_KEY")
SECRET_KEY = os.getenv("SECRET_KEY", "你的_SECRET_KEY")
FINDMIND_TOKEN = os.getenv("FINDMIND_TOKEN", "你的_FINDMIND_TOKEN")

# ==========================================
# --- Retry 機制與錯誤通知 ---
# ==========================================

def retry(max_retries=3, delay=5, backoff=2, exceptions=(Exception,)):
    """
    通用 retry 裝飾器
    - max_retries: 最大重試次數
    - delay: 初始延遲秒數
    - backoff: 延遲倍數 (指數退避)
    - exceptions: 要捕捉並重試的例外類型 (tuple)
    """
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            import time as time_module
            current_delay = delay
            last_exception = None
            for attempt in range(1, max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt < max_retries:
                        print(f"⚠️ [{func.__name__}] 第 {attempt}/{max_retries} 次失敗: {e}")
                        print(f"   ⏳ 等待 {current_delay} 秒後重試...")
                        time_module.sleep(current_delay)
                        current_delay *= backoff
                    else:
                        print(f"❌ [{func.__name__}] 已達最大重試次數 ({max_retries})，最後錯誤: {e}")
            raise last_exception
        return wrapper
    return decorator

def send_error_notification(token, chat_id, error_msg):
    """發送錯誤通知到 Telegram"""
    try:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = {
            "chat_id": chat_id,
            "text": f"🚨 *台指期權勢策略 - 執行異常*\n"
                    f"📅 時間：`{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n"
                    f"❌ 錯誤：`{error_msg}`",
            "parse_mode": "Markdown"
        }
        requests.post(url, data=payload, timeout=10)
    except Exception:
        print("❌ 錯誤通知也發送失敗，請檢查網路或 Telegram 設定。")

# ==========================================
# --- 功能函數區 ---
# ==========================================

def get_settlement_day(year: int, month: int) -> date:
    """台指期結算日：每月第三個星期三"""
    cal = calendar.monthcalendar(year, month)
    wednesdays = [w[calendar.WEDNESDAY] for w in cal if w[calendar.WEDNESDAY] != 0]
    return date(year, month, wednesdays[2])

def get_target_contract_month(dt: date) -> str:
    """計算目標合約月份：每個月第三個禮拜三(包含)使用當月，之後使用次月"""
    sd = get_settlement_day(dt.year, dt.month)
    if dt <= sd:
        return dt.strftime('%Y%m')
    else:
        # 下個月
        nm = dt.replace(day=28) + timedelta(days=7)
        return nm.strftime('%Y%m')

def get_recent_settlement_days(n: int) -> list[date]:
    """取得最近 n 個結算日（不超過今日），由舊到新排序"""
    today = date.today()
    results: list[date] = []
    year, month = today.year, today.month

    while len(results) < n:
        sd = get_settlement_day(year, month)
        if sd <= today:
            results.append(sd)
        month -= 1
        if month == 0:
            year -= 1
            month = 12
    return sorted(results)

def get_trading_date(ts):
    """計算交易日：15:00 後歸為下一交易日 (週五夜盤歸週一)"""
    if ts.time() >= time(15, 0):
        days_to_add = 3 if ts.weekday() == 4 else 1
        return (ts + timedelta(days=days_to_add)).date()
    elif ts.time() <= time(5, 0):
        return ts.date()
    else:
        return ts.date()

def upload_memory_to_discord(webhook_url, img_bytes, filename="tx_daily_report.png"):
    """將記憶體中的圖片數據傳送到 Discord 並獲取連結"""
    try:
        payload = {"content": f"📊 TX Daily Report - {datetime.now().strftime('%Y-%m-%d %H:%M')}"}
        # 包裝記憶體數據
        files = {"file": (filename, img_bytes, "image/png")}
        r = requests.post(webhook_url, data=payload, files=files)
        
        if r.status_code == 200:
            return r.json()['attachments'][0]['url']
        else:
            print(f"❌ Discord 上傳失敗: {r.status_code}")
            return None
    except Exception as e:
        print(f"❌ Discord 連線異常: {e}")
        return None

def get_foreign_option_oi_msg(loader: DataLoader, n_days: int = 5) -> str:
    """抓取 FinMind 台指選擇權 (TXO) 外資買權/賣權未平倉資料，並格式化最後 n_days 個交易日"""
    try:
        now_d = datetime.now().date()
        start_d = (now_d - timedelta(days=30)).strftime('%Y-%m-%d')
        end_d = now_d.strftime('%Y-%m-%d')
        
        df_opt = loader.taiwan_option_institutional_investors(
            option_id="TXO",
            start_date=start_d,
            end_date=end_d
        )
        if df_opt.empty:
            print("⚠️ 未取得台指選擇權外資資料 (資料為空)")
            return ""
        
        # 篩選外資
        df_foreign = df_opt[df_opt['institutional_investors'] == '外資'].copy()
        if df_foreign.empty:
            print("⚠️ 未取得台指選擇權外資資料")
            return ""
        
        # 取得最後 n_days 個不重複交易日 (由舊到新排序)
        unique_dates = sorted(df_foreign['date'].unique())[-n_days:]
        df_last_n = df_foreign[df_foreign['date'].isin(unique_dates)].copy()
        
        lines = []
        for d in unique_dates:
            dt = pd.to_datetime(d)
            date_str = f"{dt.month}/{dt.day}"
            sub = df_last_n[df_last_n['date'] == d]
            
            # 分別依序取得買權 (Call) 與賣權 (Put)
            for cp_type, cp_label in [("買權", "Call"), ("賣權", "Put")]:
                row_match = sub[sub['call_put'] == cp_type]
                if row_match.empty:
                    continue
                row = row_match.iloc[0]
                long_amt = int(row['long_open_interest_balance_amount'])
                long_vol = int(row['long_open_interest_balance_volume'])
                short_amt = int(row['short_open_interest_balance_amount'])
                short_vol = int(row['short_open_interest_balance_volume'])
                diff_amt = long_amt - short_amt
                diff_vol = long_vol - short_vol
                
                # 若 long - short 金額 >= 0 則為 Buy，否則為 Sell
                side = "Buy" if diff_amt >= 0 else "Sell"
                lines.append(
                    f"{date_str} {side} {cp_label}: "
                    f"{diff_amt:,}({diff_vol:,})"
                    #f"{long_amt:,}({long_vol:,}) / {short_amt:,}({short_vol:,}) / {diff_amt:,}({diff_vol:,})"
                )
                
        return "\n".join(lines)
    except Exception as e:
        print(f"❌ 取得台指選擇權外資未平倉資料異常: {e}")
        return ""

def send_telegram_with_photo_url(token, chat_id, message, photo_url):
    """透過圖片網址傳送 Telegram 訊息 (支援長訊息自動降級或拆分)"""
    url_photo = f"https://api.telegram.org/bot{token}/sendPhoto"
    url_msg = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        # Telegram sendPhoto caption 上限為 1024 字元
        if len(message) <= 1024:
            payload = {
                "chat_id": chat_id,
                "photo": photo_url,
                "caption": message,
                "parse_mode": "Markdown"
            }
            r = requests.post(url_photo, data=payload)
            res = r.json()
            if res.get("ok"):
                return res
            print(f"⚠️ Telegram sendPhoto 失敗 ({res.get('description')})，嘗試降級發送...")

        # 超過 1024 字元或 sendPhoto 失敗時：
        # 1. 發送照片
        requests.post(url_photo, data={"chat_id": chat_id, "photo": photo_url})
        # 2. 獨立發送完整文字訊息 (sendMessage 上限 4096 字元)
        r = requests.post(url_msg, data={
            "chat_id": chat_id,
            "text": message,
            "parse_mode": "Markdown"
        })
        return r.json()
    except Exception as e:
        print(f"❌ Telegram 發送失敗: {e}")
        return None

def detect_gap_ball(df_1min, now_dt):
    """
    偵測開盤跳空球:
    日盤/夜盤開盤第一根 K 棒 vs 連續盤前一根 K 棒
    - 第一根 Low > 前一根 High → 多球 (跳空上漲)
    - 第一根 High < 前一根 Low → 空球 (跳空下跌)
    - 其他 → 無球
    返回: (ball_label, first_bar, prev_bar, last_121_df)
    """
    if df_1min.empty:
        return "⚪無襲", None, None, None

    df = df_1min.sort_values('ts').reset_index(drop=True)
    now_t = now_dt.time()
    today = now_dt.date()

    # 決定要找哪個盤的第一根 K 棒
    wd_now = now_dt.weekday()
    if wd_now >= 5:
        # 週末 (週六=5, 週日=6): 找最近一個週五的夜盤 (15:01)
        days_back = wd_now - 4  # 週六退1天, 週日退2天
        last_friday = today - timedelta(days=days_back)
        mask = ((df['ts'].dt.date == last_friday)
                & (df['ts'].dt.time >= time(15, 1)))
    elif time(8, 45) <= now_t <= time(15, 0):
        # 日盤或收盤時段: 找今天日盤 08:45 的第一根
        mask = ((df['ts'].dt.date == today)
                & (df['ts'].dt.time >= time(8, 45))
                & (df['ts'].dt.time <= time(13, 45)))
    elif now_t >= time(15, 1):
        # 夜盤 (當天 15:01 之後)
        mask = ((df['ts'].dt.date == today)
                & (df['ts'].dt.time >= time(15, 1)))
    else:
        # 凌晨 (00:00~08:44): 夜盤第一根在前一天 15:01
        yesterday = today - timedelta(days=1)
        wd = yesterday.weekday()
        if wd == 6:      # 週日 → 退到週五
            yesterday -= timedelta(days=2)
        elif wd == 5:    # 週六 → 退到週五
            yesterday -= timedelta(days=1)
        mask = ((df['ts'].dt.date == yesterday)
                & (df['ts'].dt.time >= time(15, 1)))

    session_bars = df[mask]

    # 備援機制 (例如國定假日): 若目標時段無資料，改找資料中最後一個盤別的開盤第一根 (前後間隔 > 30 分鐘)
    if session_bars.empty:
        gaps = df['ts'].diff() > pd.Timedelta(minutes=30)
        if gaps.any():
            last_open_pos = gaps[gaps].index[-1]
            session_bars = df.iloc[last_open_pos:]

    if session_bars.empty:
        return "⚪無襲", None, None, None

    first_bar = session_bars.iloc[0]
    first_bar_pos = session_bars.index[0]

    if first_bar_pos == 0:
        return "⚪無襲", first_bar, None, None

    prev_bar = df.iloc[first_bar_pos - 1]

    # 取得第一根 + 前 120 根 (共最多 121 根)
    start_pos = max(0, first_bar_pos - 120)
    last_121 = df.iloc[start_pos:first_bar_pos + 1].copy()

    # 判斷球
    if first_bar['Low'] > prev_bar['High']:
        ball = "🔴多襲"
    elif first_bar['High'] < prev_bar['Low']:
        ball = "🟢空襲"
    else:
        ball = "⚪無襲"

    return ball, first_bar, prev_bar, last_121

# ==========================================
# --- 主程式邏輯 ---
# ==========================================
now = datetime.now()
print(f"--- 任務啟動: {now} ---")

# --- 週末檢查 (僅提示，改為抓取最近交易日資料，不強制停止) ---
if now.weekday() >= 5:
    print(f"ℹ️ 今日為 {now.strftime('%A')} (週末)，程式停止執行(Manual: 將使用最近交易日資料繪圖)。")
# --- mark掉如果需要假日手動執行程式
    sys.exit()

# --- Shioaji API 操作 (加入 retry) ---
@retry(max_retries=3, delay=5, backoff=2, exceptions=SJ_RETRY_EXCEPTIONS)
def sj_login(api_obj, api_key, secret_key):
    """Shioaji 登入 (含 retry)"""
    api_obj.login(api_key=api_key, secret_key=secret_key)
    return api_obj

@retry(max_retries=3, delay=5, backoff=2, exceptions=SJ_RETRY_EXCEPTIONS)
def sj_fetch_kbars(api_obj, contract, start, end):
    """Shioaji 抓取 K 棒 (含 retry)"""
    return api_obj.kbars(contract, start=start, end=end)

def sj_safe_logout(api_obj):
    """Shioaji 安全登出 (不因登出失敗而中斷)"""
    try:
        api_obj.logout()
        print("✅ Shioaji 已登出。")
    except Exception as e:
        print(f"⚠️ Shioaji 登出異常 (已忽略): {e}")

# 1. Shioaji 登入
api = sj.Shioaji()
try:
    sj_login(api, api_key=API_KEY, secret_key=SECRET_KEY)
except SJ_RETRY_EXCEPTIONS as e:
    error_msg = f"Shioaji 登入失敗 (已重試 3 次): {e}"
    print(f"❌ {error_msg}")
    send_error_notification(TG_TOKEN, TG_CHAT_ID, error_msg)
    sys.exit(1)

# --- 資料抓取 (分兩部分) ---
# 主要流程包覆在 try/except/finally 中，確保最終一定會登出
img_buffer = None
try:
    # 1. 歷史 K 棒: 使用 Findmind API
    print("正在從 Findmind 抓取歷史資料...")
    now_date = now.date()
    start_date_fm = (now_date - timedelta(days=110)).strftime('%Y-%m-%d')

    # 現在時間小於 15:00, end_date_fm 請用昨天; 大於等於 15:00, end_date_fm 請用今天
    if now.time() < time(15, 0):
        end_date_fm = (now_date - timedelta(days=1)).strftime('%Y-%m-%d')
    else:
        end_date_fm = now_date.strftime('%Y-%m-%d')

    fm_loader = DataLoader()
    fm_loader.login_by_token(api_token=FINDMIND_TOKEN)
    df_fm_raw = fm_loader.taiwan_futures_daily(
        futures_id="TX",
        start_date=start_date_fm,
        end_date=end_date_fm
    )

    if not df_fm_raw.empty:
        # 邏輯過濾
        # (5) trading_session = position
        df_fm = df_fm_raw[df_fm_raw['trading_session'] == 'position'].copy()
        
        # (6) contract_date: 每個月第三個禮拜三(包含), 請使用當月. 每個月第三個禮拜三之後請用次月
        df_fm['date_dt'] = pd.to_datetime(df_fm['date'])
        df_fm['target_contract'] = df_fm['date_dt'].apply(lambda x: get_target_contract_month(x.date()))
        df_fm = df_fm[df_fm['contract_date'] == df_fm['target_contract']].copy()
        
        # (4) 收盤價(結算價): if settlement_price != 0 請使用 settlement_price, else close
        df_fm['close_price'] = np.where(df_fm['settlement_price'] != 0, df_fm['settlement_price'], df_fm['close'])
        
        # 格式轉換
        df_fm = df_fm[['date', 'open', 'max', 'min', 'close_price', 'volume']].copy()
        df_fm.rename(columns={'close_price': 'close'}, inplace=True)
        df_fm['date'] = pd.to_datetime(df_fm['date'])
    else:
        df_fm = pd.DataFrame()

    # 抓取外資選擇權未平倉資料
    print("正在從 Findmind 抓取外資選擇權未平倉資料...")
    option_oi_msg = get_foreign_option_oi_msg(fm_loader, n_days=5)

    # 2. 當日 K 棒: 使用 Shioaji API (含 retry)
    print("正在從 Shioaji 抓取當日資料...")
    start_date = (now - timedelta(days=7)).strftime('%Y-%m-%d')
    end_date = now.strftime('%Y-%m-%d')
    contract = api.Contracts.Futures.TXF.TXFR1
    kbars = sj_fetch_kbars(api, contract, start=start_date, end=end_date)

    df_sj_raw = pd.DataFrame({**kbars})
    if not df_sj_raw.empty:
        df_sj_raw['ts'] = pd.to_datetime(df_sj_raw['ts'])
        df_sj_raw['trading_date'] = df_sj_raw['ts'].apply(get_trading_date)

        # --- 跳空球偵測 (1 分 K 資料) ---
        ball_label, gap_first_bar, gap_prev_bar, kbar_121 = detect_gap_ball(df_sj_raw, now)

        last_trading_date = df_sj_raw['trading_date'].max()

        # 雙重過濾
        is_last_td = (df_sj_raw['trading_date'] == last_trading_date)
        is_day_session = (df_sj_raw['ts'].dt.time >= time(8, 45)) & (df_sj_raw['ts'].dt.time <= time(13, 45))
        
        now_time = now.time()
        if time(8, 45) <= now_time <= time(13, 45):
            current_target_mask = (df_sj_raw['ts'].dt.time == time(8, 46))
        elif time(13, 46) <= now_time <= time(15, 0):
            current_target_mask = is_day_session
        elif time(15, 1) <= now_time or now_time <= time(8, 44):
            current_target_mask = (df_sj_raw['ts'].dt.time == time(15, 1))
        else:
            current_target_mask = is_day_session

        df_sj_filtered = df_sj_raw[
            (~is_last_td & is_day_session) | 
            (is_last_td & current_target_mask)
        ].copy()

        # 聚合為日線
        df_sj_daily = df_sj_filtered.groupby('trading_date').agg({
            'Open': 'first',
            'High': 'max',
            'Low': 'min',
            'Close': 'last',
            'Volume': 'sum'
        }).reset_index()

        df_sj_daily.rename(columns={'trading_date': 'date', 'High': 'max', 'Low': 'min', 'Open': 'open', 'Close': 'close', 'Volume': 'volume'}, inplace=True)
        df_sj_daily['date'] = pd.to_datetime(df_sj_daily['date'])
    else:
        df_sj_daily = pd.DataFrame()
        ball_label, gap_first_bar, gap_prev_bar, kbar_121 = "⚪無球", None, None, None

    # 合併資料
    df = pd.concat([df_fm, df_sj_daily], ignore_index=True)
    df = df.drop_duplicates(subset=['date'], keep='first').sort_values('date').reset_index(drop=True)

    # 確保只留近 100 天
    df = df.tail(100).reset_index(drop=True)

    # 2. 技術指標計算
    df['20MA'] = df['close'].rolling(window=20).mean()
    std = df['close'].rolling(window=20).std()
    df['Upper'] = df['20MA'] + (std * 2)
    df['Lower'] = df['20MA'] - (std * 2)

    # RSI (N=3, N=6)
    delta = df['close'].diff()
    gain = delta.where(delta > 0, 0)
    loss = -delta.where(delta < 0, 0)

    # RSI 3
    window3 = 3
    avg_gain3 = gain.ewm(alpha=1/window3, min_periods=window3, adjust=False).mean()
    avg_loss3 = loss.ewm(alpha=1/window3, min_periods=window3, adjust=False).mean()
    df['RSI3'] = 100 - (100 / (1 + (avg_gain3 / avg_loss3)))

    # RSI 6
    window6 = 6
    avg_gain6 = gain.ewm(alpha=1/window6, min_periods=window6, adjust=False).mean()
    avg_loss6 = loss.ewm(alpha=1/window6, min_periods=window6, adjust=False).mean()
    df['RSI6'] = 100 - (100 / (1 + (avg_gain6 / avg_loss6)))

    # MACD (保留計算但繪圖移除)
    ema12 = df['close'].ewm(span=12, adjust=False).mean()
    ema26 = df['close'].ewm(span=26, adjust=False).mean()
    df['MACD_Hist'] = (ema12 - ema26) - (ema12 - ema26).ewm(span=9, adjust=False).mean()

    # --- 權勢策略指標計算 ---
    df['RL'] = np.nan
    df['BL'] = np.nan
    df['Signal'] = 0
    df['Message'] = "⚖️【中性觀望】"
    df['prev_close'] = df['close'].shift(1)
    df.loc[0, 'RL'] = df.loc[0, 'close']
    df.loc[0, 'BL'] = df.loc[0, 'close']

    now_time = now.time()

    for i in range(1, len(df)):
        curr_o, curr_c, y_c = df.loc[i, 'open'], df.loc[i, 'close'], df.loc[i, 'prev_close']
        prev_rl, prev_bl = df.loc[i-1, 'RL'], df.loc[i-1, 'BL']
        prev_sig = df.loc[i-1, 'Signal']
        
        # 針對最後一根 K 棒 (當前交易日) 進行時段邏輯判斷
        is_last_bar = (i == len(df) - 1)
        
        if is_last_bar:
            if (time(8, 45) <= now_time <= time(13, 45)) or (time(15, 1) <= now_time or now_time <= time(8, 44)):
                # 1. 08:45-13:45 或 15:01-24:00: RL/BL 直接使用前一根K棒的RL/BL
                curr_rl, curr_bl = prev_rl, prev_bl
            else:
                # 2. 13:46-15:00: 套用目前的權勢策略指標計算
                curr_rl = y_c if (curr_o > y_c and curr_c > y_c) else prev_rl
                curr_bl = y_c if (curr_o < y_c and curr_c < y_c) else prev_bl
        else:
            # 歷史資料正常計算
            curr_rl = y_c if (curr_o > y_c and curr_c > y_c) else prev_rl
            curr_bl = y_c if (curr_o < y_c and curr_c < y_c) else prev_bl
            
        df.loc[i, 'RL'] = curr_rl
        df.loc[i, 'BL'] = curr_bl
        
        # 權勢策略狀態判斷 (PDF 邏輯)
        if curr_c > curr_rl and curr_c > curr_bl:
            # 多方勢
            df.loc[i, 'Signal'] = 1
            df.loc[i, 'Message'] = "🚀【Keep多方勢】" if prev_sig == 1 else "🚀【空方勢轉多方勢】"
        elif curr_c < curr_rl and curr_c < curr_bl:
            # 空方勢
            df.loc[i, 'Signal'] = -1
            df.loc[i, 'Message'] = "📉【Keep空方勢】" if prev_sig == -1 else "📉【多方勢轉空方勢】"
        elif min(curr_rl, curr_bl) <= curr_c <= max(curr_rl, curr_bl):
            # 處於兩線之間
            if curr_rl <= curr_bl:
                # RL 在下，BL 在上 -> 趨勢持續 (Case 3, 7)
                df.loc[i, 'Signal'] = prev_sig
                if prev_sig == 1:
                    df.loc[i, 'Message'] = "🚀【Keep多方勢】"
                elif prev_sig == -1:
                    df.loc[i, 'Message'] = "📉【Keep空方勢】"
                else:
                    df.loc[i, 'Message'] = "⚖️【中性觀望】"
            else:
                # BL 在下，RL 在上 -> 斷勢 (Case 4, 8)
                df.loc[i, 'Signal'] = 0
                if prev_sig == 1:
                    df.loc[i, 'Message'] = "⚖️【斷多方勢】"
                elif prev_sig == -1:
                    df.loc[i, 'Message'] = "⚖️【斷空方勢】"
                else:
                    df.loc[i, 'Message'] = "⚖️【中性觀望】"
        else:
            df.loc[i, 'Signal'] = 0
            df.loc[i, 'Message'] = "⚖️【中性觀望】"

    df['RL'] = df['RL'].ffill()
    df['BL'] = df['BL'].ffill()

    # 3. 訊號點設定 (用於繪圖)
    df['Entry'] = (df['Signal'] == 1) & (df['Signal'].shift(1) != 1)
    df['Exit'] = (df['Signal'] == -1) & (df['Signal'].shift(1) != -1)

    # --- 結算價資料點準備 ---
    settlement_dates = get_recent_settlement_days(3)
    settlement_info = []
    for sd in settlement_dates:
        sd_ts = pd.Timestamp(sd)
        # 在 df 中尋找最接近該結算日的交易資料 (向後找最多 3 天，以防假日)
        for delta in range(0, 4):
            target_date = sd_ts + pd.Timedelta(days=delta)
            mask = df['date'].dt.date == target_date.date()
            if mask.any():
                idx = df.index[mask][0]
                settlement_info.append({
                    'idx': idx,
                    'date_str': sd.strftime('%m/%d'),
                    'price': df.loc[idx, 'close'],
                    'high': df.loc[idx, 'max']
                })
                break

    # 4. 繪圖與記憶體處理
    print("繪製圖表中...")
    # 移除 MACD 圖表，改為 2 個子圖
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(15, 12), sharex=True, 
                                         gridspec_kw={'height_ratios': [3, 1]})
    x_idx = np.arange(len(df))
    y_range = df['max'].max() - df['min'].min()
    label_offset = y_range * 0.05

    # 主圖 K 線與策略線
    for i in x_idx:
        row = df.iloc[i]
        color = 'red' if row['close'] >= row['open'] else 'green'
        ax1.vlines(i, row['min'], row['max'], color=color)
        ax1.add_patch(Rectangle((i-0.3, min(row['open'], row['close'])), 0.6, abs(row['close']-row['open']), color=color))

    ax1.plot(x_idx, df['20MA'], color='blue', ls='--', label='20MA', alpha=0.6)
    ax1.step(x_idx, df['RL'], color='#e91e63', label='RL', where='post', lw=1.5)
    ax1.step(x_idx, df['BL'], color='black', label='BL', where='post', lw=1.5)

    # 標註進出場
    ax1.scatter(np.where(df['Entry'])[0], df.loc[df['Entry'], 'min']-100, marker='^', color='orange', s=150, label='In')
    ax1.scatter(np.where(df['Exit'])[0], df.loc[df['Exit'], 'max']+100, marker='v', color='darkblue', s=150, label='Out')

    # --- 標註結算價 (Settlement) ---
    colors = ['#BBDEFB', '#64B5F6', '#1565C0'] # 淺藍到深藍
    for i, info in enumerate(settlement_info):
        color = colors[min(i, len(colors)-1)]
        # 垂直線
        ax1.axvline(x=info['idx'], color=color, linestyle='--', alpha=0.6, lw=1.2)
        # 水平延伸線 (從結算日延伸到最右側)
        ax1.hlines(y=info['price'], xmin=info['idx'], xmax=len(df)-1, color=color, linestyle='-', alpha=0.7, lw=3)
        # 文字標籤 (顯示在該日最高價上方)
        ax1.text(info['idx'], info['high'] + label_offset, f"{info['date_str']}\nSettle\n{info['price']:.0f}", 
                 color='navy', fontsize=15, fontweight='bold', va='bottom', ha='center',
                 bbox=dict(boxstyle='round,pad=0.3', facecolor='lightyellow', edgecolor=color, alpha=0.8))

    ax1.set_title(f"TX Continuous - Power Strategy Daily Analysis (with Settlement)")
    ax1.legend(loc='upper left', ncol=2)
    ax1.grid(alpha=0.2)

    # 成交量與 RSI (原本的 ax3 變為 ax2)
    ax2.bar(x_idx, df['volume'], color='gray', alpha=0.3)
    ax2_rsi = ax2.twinx()
    ax2_rsi.plot(x_idx, df['RSI3'], color='purple', lw=1.2, label='RSI3')
    ax2_rsi.plot(x_idx, df['RSI6'], color='orange', lw=1.2, label='RSI6')
    ax2_rsi.set_ylim(0, 100)
    ax2_rsi.legend(loc='upper left')

    # X 軸設定
    step = max(1, len(df) // 10)
    ax2.set_xticks(x_idx[::step])
    ax2.set_xticklabels(df['date'].dt.strftime('%m-%d').iloc[::step], rotation=45)

    plt.tight_layout()

    # --- 核心：儲存至記憶體 ---
    img_buffer = io.BytesIO()
    plt.savefig(img_buffer, format='png', bbox_inches='tight')
    plt.close(fig)
    img_buffer.seek(0)

    # 5. 上傳與通知
    print("正在上傳圖表至 Discord (記憶體直傳)...")
    public_img_url = upload_memory_to_discord(DISCORD_WEBHOOK_URL, img_buffer)

    if public_img_url:
        print(f"上傳成功: {public_img_url}")
        last = df.iloc[-1]
        
        # --- 關卡計算 (向上與向下各 5 關) ---
        current_close = last['close']
        unique_levels = []
        seen_prices = set()
        # 由新到舊遍歷，同一價格只取最新的一筆描述 (排除當天資料，從前一天開始找)
        for i in range(len(df)-2, -1, -1):
            row = df.iloc[i]
            d_str = row['date'].strftime('%m/%d')
            for p, label in [(row['open'], "開盤價"), (row['close'], "收盤價"), (row['max'], "最高點"), (row['min'], "最低點")]:
                if p not in seen_prices:
                    unique_levels.append({'price': p, 'desc': f"{d_str} {label}"})
                    seen_prices.add(p)
        
        # 向上 5 關 (高於目前收盤，由低到高排)
        up_levels = sorted([l for l in unique_levels if l['price'] > current_close], key=lambda x: x['price'])[:5]
        # 向下 5 關 (低於目前收盤，由高到低排)
        down_levels = sorted([l for l in unique_levels if l['price'] < current_close], key=lambda x: x['price'], reverse=True)[:5]
        
        up_msg = "\n".join([f"{i+1}. {l['desc']}: `{l['price']:.0f}`" for i, l in enumerate(up_levels)])
        down_msg = "\n".join([f"{i+1}. {l['desc']}: `{l['price']:.0f}`" for i, l in enumerate(down_levels)])

        # --- 報告標題判斷 (日盤/夜盤開盤才加跳空球) ---
        if now.weekday() >= 5:
            report_title = f"台指期權勢策略(夜盤) {ball_label}"
        elif time(8, 45) <= now_time <= time(13, 45):
            report_title = f"台指期權勢策略(日盤) {ball_label}"
        elif time(13, 46) <= now_time <= time(15, 0):
            report_title = "台指期權勢策略(收盤)"
        else:
            report_title = f"台指期權勢策略(夜盤) {ball_label}"

        # --- 平日收盤時段判斷 (13:46~15:00) ---
        is_close_session = (now.weekday() < 5) and (time(13, 46) <= now_time <= time(15, 0))

        # --- 前日振幅 (日盤/夜盤開盤才加入，平日收盤時段不顯示) ---
        prev_range_line = ""
        if not is_close_session and len(df) >= 2:
            prev_day = df.iloc[-2]
            prev_low = prev_day['min']
            prev_high = prev_day['max']
            prev_range = prev_high - prev_low
            prev_range_line = f"前日振幅：`{prev_low:.0f}~{prev_high:.0f}({prev_range:.0f})`\n"

        # Telegram 訊息
        message = (f"📊 *{report_title}*\n"
                   f"📅 日期：`{last['date'].strftime('%Y-%m-%d')}`\n"
                   f"📖 開盤： `{last['open']:.0f}`\n"
                   f"💰 收盤：`{last['close']:.0f}`\n"
                   f"🔴 紅底： `{last['RL']:.0f}`\n"
                   f"⚫ 黑頂： `{last['BL']:.0f}`\n"
                   f"🧪 RSI3/6： `{last['RSI3'].round(2)} / {last['RSI6'].round(2)}`\n"
                   f"📊 差值(3-6)： `{ (last['RSI3'] - last['RSI6']):.2f}`\n"
                   f"🚦 狀態：{last['Message']}\n\n"
                   f"{prev_range_line}\n\n"
                   f"📈 *向上5關卡*:\n{up_msg}\n\n"
                   f"📉 *向下5關卡*:\n{down_msg}")

        if option_oi_msg:
            message += f"\n\n🎯 *外資買權/賣權未平倉*:\n{option_oi_msg}"

        # --- 1. 開盤第一根 K 棒 + 過去 120 根 1K 圖表 (平日收盤時段不發送) ---
        if (gap_first_bar is not None
                and kbar_121 is not None
                and not is_close_session):
            print("繪製 1 分 K 圖表中...")
            fig_1k, (ax_1k_main, ax_1k_vol) = plt.subplots(
                2, 1, figsize=(15, 8), sharex=True,
                gridspec_kw={'height_ratios': [3, 1]})
            kbar_plot = kbar_121.reset_index(drop=True)
            x_1k = np.arange(len(kbar_plot))

            # K 線繪製
            for idx in x_1k:
                row = kbar_plot.iloc[idx]
                color = 'red' if row['Close'] >= row['Open'] else 'green'
                ax_1k_main.vlines(idx, row['Low'], row['High'], color=color)
                body_h = abs(row['Close'] - row['Open']) or 1
                ax_1k_main.add_patch(Rectangle(
                    (idx - 0.3, min(row['Open'], row['Close'])),
                    0.6, body_h, color=color))

            # 標記開盤第一根 K 棒位置 (藍色虛線)
            chart_ball = ball_label.lstrip("🟢🔴⚪")
            last_idx = len(kbar_plot) - 1
            ax_1k_main.axvline(x=last_idx, color='blue', linestyle='--', alpha=0.6, lw=1.5)
            # ax_1k_main.text(last_idx, kbar_plot.iloc[last_idx]['High'],
            #                 f"開盤 {chart_ball} ", color='blue', fontsize=11,
            #                 fontweight='bold', va='bottom', ha='right')

            # 成交量
            vol_colors = ['red' if kbar_plot.iloc[i]['Close'] >= kbar_plot.iloc[i]['Open']
                          else 'green' for i in x_1k]
            ax_1k_vol.bar(x_1k, kbar_plot['Volume'], color=vol_colors, alpha=0.5)

            # 標題
            fb_time = pd.to_datetime(gap_first_bar['ts']).strftime('%Y-%m-%d %H:%M')
            ax_1k_main.set_title(
                f"TX 1-Min K-Line | Opening: {fb_time}",
                fontsize=14)
            ax_1k_main.grid(alpha=0.2)
            ax_1k_vol.set_ylabel('Volume')

            # X 軸標籤
            step_1k = max(1, len(kbar_plot) // 10)
            ax_1k_vol.set_xticks(x_1k[::step_1k])
            ax_1k_vol.set_xticklabels(
                kbar_plot['ts'].dt.strftime('%H:%M').iloc[::step_1k], rotation=45)

            plt.tight_layout()

            # 儲存至記憶體並上傳
            img_buffer_1k = io.BytesIO()
            plt.savefig(img_buffer_1k, format='png', bbox_inches='tight')
            plt.close(fig_1k)
            img_buffer_1k.seek(0)

            print("正在上傳 1 分 K 圖表至 Discord...")
            img_url_1k = upload_memory_to_discord(
                DISCORD_WEBHOOK_URL, img_buffer_1k, filename="tx_1min_kbar.png")
            if img_url_1k:
                requests.post(
                    f"https://api.telegram.org/bot{TG_TOKEN}/sendPhoto",
                    data={"chat_id": TG_CHAT_ID, "photo": img_url_1k})
                print("✅ 1 分 K 圖表發送完畢。")
            else:
                print("⚠️ 1 分 K 圖表上傳失敗。")
            img_buffer_1k.close()

        # --- 2. 發送大盤圖與 Telegram 文字訊息 ---
        send_telegram_with_photo_url(TG_TOKEN, TG_CHAT_ID, message, public_img_url)
        print("✅ Telegram 報告發送完畢。")
    else:
        print("❌ 圖片上傳失敗，停止發送 Telegram。")

except SJ_RETRY_EXCEPTIONS as e:
    error_msg = f"Shioaji API 操作逾時 (已重試): {e}"
    print(f"❌ {error_msg}")
    send_error_notification(TG_TOKEN, TG_CHAT_ID, error_msg)

except Exception as e:
    error_msg = f"執行過程發生未預期錯誤: {e}"
    print(f"❌ {error_msg}")
    send_error_notification(TG_TOKEN, TG_CHAT_ID, error_msg)

finally:
    # 確保一定會登出與清理資源
    sj_safe_logout(api)
    if img_buffer is not None:
        img_buffer.close()
    print("--- 任務結束 ---")
