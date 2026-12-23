from flask import Flask, jsonify, request, send_from_directory
import requests, time, math, statistics
from datetime import datetime, timezone

app = Flask(__name__, static_folder="static")
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
PAIRS = {
    "EUR/USD": "EURUSD=X", "GBP/USD": "GBPUSD=X", "USD/JPY": "JPY=X",
    "AUD/USD": "AUDUSD=X", "USD/CHF": "CHF=X", "USD/CAD": "CAD=X",
    "NZD/USD": "NZDUSD=X", "EUR/GBP": "EURGBP=X", "EUR/JPY": "EURJPY=X",
    "GBP/JPY": "GBPJPY=X"
}
HEADERS = {"User-Agent": "Mozilla/5.0 PocketAnalyzer/1.0"}

def fetch_yahoo_candles(pair):
    symbol = PAIRS.get(pair)
    if not symbol:
        raise ValueError("Unsupported currency pair")
    params = {"range": "1d", "interval": "1m", "includePrePost": "true"}
    r = requests.get(YAHOO.format(symbol), params=params, headers=HEADERS, timeout=12)
    r.raise_for_status()
    payload = r.json()
    result = payload.get("chart", {}).get("result")
    if not result:
        err = payload.get("chart", {}).get("error") or {}
        raise RuntimeError(err.get("description", "Yahoo: no market data"))
    item = result[0]
    timestamps = item.get("timestamp") or []
    quote = item.get("indicators", {}).get("quote", [{}])[0]
    opens, highs, lows, closes, volumes = [quote.get(k) or [] for k in ("open","high","low","close","volume")]
    rows = []
    for i, ts in enumerate(timestamps):
        vals = [opens[i] if i < len(opens) else None,
                highs[i] if i < len(highs) else None,
                lows[i] if i < len(lows) else None,
                closes[i] if i < len(closes) else None]
        if all(v is not None for v in vals):
            rows.append({"time": int(ts), "open": float(vals[0]), "high": float(vals[1]),
                         "low": float(vals[2]), "close": float(vals[3]),
                         "volume": float(volumes[i] or 0) if i < len(volumes) else 0})
    # Exclude the current, potentially unfinished minute. A one-minute
    # forecast must be based only on completed candles.
    completed_before = (int(time.time()) // 60) * 60
    rows = [x for x in rows if x["time"] + 60 <= completed_before]
    if len(rows) < 80:
        raise RuntimeError("Yahoo: not enough completed one-minute candles")
    return rows

def fetch_biquote_candles(pair):
    symbols = {
        "EUR/USD":"EURUSD", "GBP/USD":"GBPUSD", "USD/JPY":"USDJPY",
        "AUD/USD":"AUDUSD", "USD/CHF":"USDCHF", "USD/CAD":"USDCAD",
        "NZD/USD":"NZDUSD", "EUR/GBP":"EURGBP", "EUR/JPY":"EURJPY",
        "GBP/JPY":"GBPJPY"
    }
    ticker = symbols.get(pair)
    if not ticker:
        raise ValueError("Unsupported currency pair")
    url = f"https://biquote.io/api/{ticker}/ohlc"
    r = requests.get(url, params={"interval":"1m","limit":300}, headers=HEADERS, timeout=12)
    r.raise_for_status()
    payload = r.json()
    bars = payload.get("bars") or payload.get("data") or []
    rows = []
    for bar in bars:
        try:
            if bar.get("isOpen"):
                continue
            stamp = bar.get("openTime") or bar.get("time") or bar.get("timestamp")
            if isinstance(stamp, str):
                stamp = datetime.fromisoformat(stamp.replace("Z","+00:00")).timestamp()
            elif stamp is not None:
                stamp = float(stamp)
                if stamp > 10**12:
                    stamp /= 1000
            if stamp is None:
                continue
            rows.append({"time":int(stamp), "open":float(bar["open"]),
                         "high":float(bar["high"]), "low":float(bar["low"]),
                         "close":float(bar["close"]),
                         "volume":float(bar.get("tickVolume") or bar.get("volume") or 0)})
        except (KeyError, TypeError, ValueError):
            continue
    rows.sort(key=lambda x:x["time"])
    # Exclude any minute whose full 60-second interval has not elapsed.
    completed_before = (int(time.time()) // 60) * 60
    rows = [x for x in rows if x["time"] + 60 <= completed_before]
    if len(rows) < 80:
        raise RuntimeError("Biquote: не получено достаточно закрытых минутных свечей")
    return rows

def fetch_candles(pair):
    bq_rows = None
    yh_rows = None
    errors = []
    try:
        bq_rows = fetch_biquote_candles(pair)
    except Exception as e:
        errors.append("Biquote: " + str(e))
    try:
        yh_rows = fetch_yahoo_candles(pair)
    except Exception as e:
        errors.append("Yahoo: " + str(e))

    if bq_rows:
        rows, source = bq_rows, "Biquote (основной)"
        fallback_used = False
    elif yh_rows:
        rows, source = yh_rows, "Yahoo Finance (резервный)"
        fallback_used = True
    else:
        raise RuntimeError("Оба бесплатных источника недоступны. " + " | ".join(errors))

    comparison = {"available":False, "difference_percent":None, "status":"Второй источник недоступен"}
    if bq_rows and yh_rows:
        a, b = bq_rows[-1]["close"], yh_rows[-1]["close"]
        if a:
            diff = abs(a-b)/a*100
            comparison = {"available":True, "difference_percent":round(diff,5),
                           "status":"Цены близки" if diff <= 0.15 else "Есть расхождение"}
    return rows, source, fallback_used, comparison, errors

def ema(values, period):
    if len(values) < period: return None
    k = 2 / (period + 1)
    out = [sum(values[:period]) / period]
    for v in values[period:]:
        out.append(v * k + out[-1] * (1-k))
    return out[-1]

def rsi(values, period=14):
    if len(values) <= period: return None
    gains, losses = [], []
    for i in range(1, len(values)):
        d = values[i] - values[i-1]
        gains.append(max(d, 0)); losses.append(max(-d, 0))
    avg_gain = sum(gains[:period])/period
    avg_loss = sum(losses[:period])/period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain*(period-1)+gains[i])/period
        avg_loss = (avg_loss*(period-1)+losses[i])/period
    if avg_loss == 0: return 100.0
    return 100 - 100/(1 + avg_gain/avg_loss)


import sqlite3, json, threading
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "pocket_analyzer_v6.sqlite3"
DB_LOCK = threading.Lock()
STRATEGIES = ("trend", "macd", "momentum", "rsi", "candle", "price_action", "bollinger", "stochastic", "adx", "fibonacci", "multi_timeframe")

def db():
    con = sqlite3.connect(DB_PATH, timeout=15)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with DB_LOCK:
        con = db()
        con.executescript("""
        CREATE TABLE IF NOT EXISTS signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pair TEXT NOT NULL,
            signal_candle_time INTEGER NOT NULL,
            signal_time INTEGER NOT NULL,
            direction TEXT NOT NULL,
            entry_price REAL,
            exit_price REAL,
            outcome TEXT,
            settled_at INTEGER,
            components TEXT NOT NULL,
            confidence INTEGER NOT NULL,
            UNIQUE(pair, signal_candle_time)
        );
        CREATE TABLE IF NOT EXISTS weights (
            pair TEXT NOT NULL,
            strategy TEXT NOT NULL,
            weight REAL NOT NULL DEFAULT 1.0,
            updated_at INTEGER NOT NULL,
            PRIMARY KEY(pair, strategy)
        );
        """)
        con.commit()
        con.close()

init_db()

def get_weights(pair):
    con = db()
    result = {s: 1.0 for s in STRATEGIES}
    for row in con.execute("SELECT strategy, weight FROM weights WHERE pair=?", (pair,)):
        result[row["strategy"]] = float(row["weight"])
    con.close()
    return result

def update_weights(pair, components, actual):
    if actual not in ("UP", "DOWN"):
        return
    now = int(time.time())
    con = db()
    for strategy, predicted in components.items():
        if predicted not in ("UP", "DOWN"):
            continue
        row = con.execute(
            "SELECT weight FROM weights WHERE pair=? AND strategy=?",
            (pair, strategy)
        ).fetchone()
        weight = float(row["weight"]) if row else 1.0
        # Small bounded online update; no single result can dominate the model.
        weight += 0.035 if predicted == actual else -0.035
        weight = max(0.45, min(1.80, weight))
        con.execute("""
            INSERT INTO weights(pair,strategy,weight,updated_at) VALUES(?,?,?,?)
            ON CONFLICT(pair,strategy) DO UPDATE SET
              weight=excluded.weight, updated_at=excluded.updated_at
        """, (pair, strategy, weight, now))
    con.commit()
    con.close()

def settle_pending(pair, rows):
    by_time = {int(x["time"]): x for x in rows}
    con = db()
    pending = con.execute(
        "SELECT * FROM signals WHERE pair=? AND settled_at IS NULL ORDER BY signal_candle_time",
        (pair,)
    ).fetchall()
    settled = 0
    weight_updates = []
    now = int(time.time())
    for signal in pending:
        entry_time = int(signal["signal_candle_time"]) + 60
        bar = by_time.get(entry_time)
        if not bar or entry_time + 60 > now:
            continue
        entry, exit_price = float(bar["open"]), float(bar["close"])
        if exit_price > entry:
            outcome = "WIN" if signal["direction"] == "UP" else "LOSS"
        elif exit_price < entry:
            outcome = "WIN" if signal["direction"] == "DOWN" else "LOSS"
        else:
            outcome = "DRAW"
        con.execute("""
            UPDATE signals SET entry_price=?, exit_price=?, outcome=?, settled_at=?
            WHERE id=? AND settled_at IS NULL
        """, (entry, exit_price, outcome, now, signal["id"]))
        if outcome in ("WIN", "LOSS"):
            actual_direction = "UP" if exit_price > entry else "DOWN"
            weight_updates.append((json.loads(signal["components"]), actual_direction))
        settled += 1
    con.commit()
    con.close()
    for components, actual_direction in weight_updates:
        update_weights(pair, components, actual_direction)
    return settled

def _stochastic(rows, period=14):
    if len(rows) < period + 2:
        return None, None
    ks = []
    for end in range(len(rows)-3, len(rows)):
        window = rows[end-period+1:end+1]
        hh = max(float(x["high"]) for x in window)
        ll = min(float(x["low"]) for x in window)
        close = float(rows[end]["close"])
        ks.append(50.0 if hh == ll else (close-ll)/(hh-ll)*100)
    return ks[-1], sum(ks[-3:])/3

def _adx_direction(rows, period=14):
    if len(rows) < period + 2:
        return "NEUTRAL", 0.0
    plus_dm, minus_dm, tr_values = [], [], []
    for prev, cur in zip(rows[-period-1:-1], rows[-period:]):
        up = float(cur["high"]) - float(prev["high"])
        down = float(prev["low"]) - float(cur["low"])
        plus_dm.append(max(up, 0.0) if up > down else 0.0)
        minus_dm.append(max(down, 0.0) if down > up else 0.0)
        tr_values.append(max(float(cur["high"])-float(cur["low"]),
                             abs(float(cur["high"])-float(prev["close"])),
                             abs(float(cur["low"])-float(prev["close"]))))
    tr = sum(tr_values)
    if tr <= 0:
        return "NEUTRAL", 0.0
    pdi, mdi = 100*sum(plus_dm)/tr, 100*sum(minus_dm)/tr
    dx = 100*abs(pdi-mdi)/max(pdi+mdi, 1e-12)
    return ("UP" if pdi > mdi else "DOWN") if dx >= 20 else "NEUTRAL", dx

def _aggregate_closes(rows, group_size):
    return [float(rows[i+group_size-1]["close"])
            for i in range(0, len(rows)-group_size+1, group_size)]

def analyze(rows, weights=None):
    if len(rows) < 80:
        raise ValueError("Для анализа нужно не менее 80 закрытых минутных свечей")
    weights = weights or {s: 1.0 for s in STRATEGIES}
    closes = [float(x["close"]) for x in rows]
    e9, e21, e50 = ema(closes,9), ema(closes,21), ema(closes,50)
    e9_prev, e21_prev = ema(closes[:-3],9), ema(closes[:-3],21)
    r = rsi(closes)
    macd_series = [ema(closes[:i],12)-ema(closes[:i],26)
                   for i in range(26, len(closes)+1)]
    macd_line = macd_series[-1]
    sig = ema(macd_series,9) if len(macd_series) >= 9 else macd_line
    hist = macd_line - sig
    momentum3 = closes[-1] - closes[-4]

    ranges = [max(float(x["high"])-float(x["low"]), 0) for x in rows[-15:]]
    avg_range = statistics.mean(ranges) if ranges else 0
    candle = rows[-1]
    candle_range = max(float(candle["high"])-float(candle["low"]), 1e-12)
    body = float(candle["close"])-float(candle["open"])
    body_ratio = abs(body)/candle_range
    close_position = (float(candle["close"])-float(candle["low"]))/candle_range
    price = closes[-1]

    # Price action: look for a rejection near a recent 20-candle extreme.
    recent = rows[-21:-1]
    support = min(float(x["low"]) for x in recent)
    resistance = max(float(x["high"]) for x in recent)
    tolerance = max(avg_range * 0.35, price * 0.00002)
    pa = "NEUTRAL"
    if float(candle["low"]) <= support + tolerance and body > 0 and close_position >= 0.60:
        pa = "UP"
    elif float(candle["high"]) >= resistance - tolerance and body < 0 and close_position <= 0.40:
        pa = "DOWN"

    # Bollinger: only count a return inside the band after touching an outer band.
    bb_window = closes[-20:]
    bb_mid = statistics.mean(bb_window)
    bb_std = statistics.pstdev(bb_window)
    bb_upper, bb_lower = bb_mid + 2*bb_std, bb_mid - 2*bb_std
    prev_close = closes[-2]
    bollinger = "NEUTRAL"
    if prev_close < bb_lower and price > prev_close:
        bollinger = "UP"
    elif prev_close > bb_upper and price < prev_close:
        bollinger = "DOWN"

    k, d = _stochastic(rows)
    stochastic = "NEUTRAL"
    if k is not None and d is not None:
        if k < 25 and k > d:
            stochastic = "UP"
        elif k > 75 and k < d:
            stochastic = "DOWN"

    adx_direction, adx_value = _adx_direction(rows)

    # Fibonacci retracement zone in the latest 50-candle swing.
    swing = rows[-50:]
    swing_high = max(float(x["high"]) for x in swing)
    swing_low = min(float(x["low"]) for x in swing)
    swing_size = max(swing_high-swing_low, 1e-12)
    fib = "NEUTRAL"
    if closes[-10] < price:  # upward impulse, then a pullback into 38.2–61.8%
        retrace = (swing_high-price)/swing_size
        if 0.382 <= retrace <= 0.618 and body > 0:
            fib = "UP"
    elif closes[-10] > price:
        retrace = (price-swing_low)/swing_size
        if 0.382 <= retrace <= 0.618 and body < 0:
            fib = "DOWN"

    # Multi-timeframe confirmation from completed 5m and 15m aggregates.
    c5, c15 = _aggregate_closes(rows, 5), _aggregate_closes(rows, 15)
    mtf = "NEUTRAL"
    if len(c5) >= 12 and len(c15) >= 6:
        m5 = "UP" if ema(c5,3) > ema(c5,6) else "DOWN"
        m15 = "UP" if ema(c15,2) > ema(c15,4) else "DOWN"
        if m5 == m15:
            mtf = m5

    components = {
        "trend": "UP" if e9 > e21 > e50 and e9 > e9_prev and e21 > e21_prev
                 else "DOWN" if e9 < e21 < e50 and e9 < e9_prev and e21 < e21_prev else "NEUTRAL",
        "macd": "UP" if hist > 0 else "DOWN" if hist < 0 else "NEUTRAL",
        "momentum": "UP" if momentum3 > 0 else "DOWN" if momentum3 < 0 else "NEUTRAL",
        "rsi": "UP" if r is not None and 52 <= r <= 68
               else "DOWN" if r is not None and 32 <= r <= 48 else "NEUTRAL",
        "candle": "UP" if body > 0 and close_position >= 0.65 and body_ratio >= 0.25
                  else "DOWN" if body < 0 and close_position <= 0.35 and body_ratio >= 0.25 else "NEUTRAL",
        "price_action": pa, "bollinger": bollinger, "stochastic": stochastic,
        "adx": adx_direction, "fibonacci": fib, "multi_timeframe": mtf
    }
    up_vote = sum(float(weights.get(key,1.0)) for key,value in components.items() if value == "UP")
    down_vote = sum(float(weights.get(key,1.0)) for key,value in components.items() if value == "DOWN")
    active = sum(value != "NEUTRAL" for value in components.values())
    total_vote = up_vote + down_vote
    agreement = max(up_vote, down_vote) / total_vote if total_vote else 0
    range_ok = avg_range > 0 and candle_range <= avg_range * 2.2
    direction = "WAIT"
    if range_ok and active >= 5 and agreement >= 0.70 and abs(up_vote-down_vote) >= 2.0:
        direction = "UP" if up_vote > down_vote else "DOWN"

    reasons = []
    if not range_ok:
        reasons.append("Волатильность неподходящая: тихий рынок или резкий всплеск")
    labels = {"trend":"Тренд EMA", "macd":"MACD", "momentum":"Импульс", "rsi":"RSI",
              "candle":"Свечная модель", "price_action":"Price Action", "bollinger":"Bollinger Bands",
              "stochastic":"Stochastic", "adx":"ADX", "fibonacci":"Fibonacci", "multi_timeframe":"Таймфреймы M5/M15"}
    for key, value in components.items():
        readable = "ВВЕРХ" if value == "UP" else "ВНИЗ" if value == "DOWN" else "НЕЙТРАЛЬНО"
        reasons.append(f"{labels[key]}: {readable} · адаптивный вес {float(weights.get(key,1.0)):.2f}")
    reasons.append("ADX: сила тренда " + str(round(adx_value,1)))
    if direction == "WAIT":
        reasons.append("Недостаточно подтверждений: пропуск сделки")
    else:
        reasons.append("Направление выбрано адаптивным голосованием для этой валютной пары")
    return {
        "direction": direction,
        "confidence": round(agreement*100) if total_vote else 0,
        "score": round(up_vote-down_vote, 3), "rsi": round(r,1) if r is not None else None,
        "ema9": e9, "ema21": e21, "ema50": e50,
        "macd": "BUY" if hist > 0 else "SELL" if hist < 0 else "NEUTRAL",
        "price": price, "reasons": reasons, "timestamp": int(rows[-1]["time"]),
        "up_checks": sum(value == "UP" for value in components.values()),
        "down_checks": sum(value == "DOWN" for value in components.values()),
        "active_votes": active, "up_votes": round(up_vote,3), "down_votes": round(down_vote,3),
        "quality_score": round((agreement*65)+(active/len(STRATEGIES)*35),1),
        "components": components, "weights": weights,
        "score_label": "Согласие стратегий, не вероятность выигрыша",
        "strategy_count": len(STRATEGIES), "adaptive": True
    }

def record_signal(pair, result, signal_candle_time=None):
    if result["direction"] == "WAIT":
        return None
    candle_time = int(result["timestamp"] if signal_candle_time is None else signal_candle_time)
    con = db()
    con.execute("""
        INSERT OR IGNORE INTO signals
        (pair,signal_candle_time,signal_time,direction,components,confidence)
        VALUES(?,?,?,?,?,?)
    """, (pair, candle_time, candle_time+60,
          result["direction"], json.dumps(result["components"]), int(result["confidence"])))
    con.commit()
    row = con.execute(
        "SELECT * FROM signals WHERE pair=? AND signal_candle_time=?",
        (pair, candle_time)
    ).fetchone()
    con.close()
    return dict(row) if row else None

def stats_for(pair):
    con = db()
    rows = con.execute(
        "SELECT outcome, COUNT(*) n FROM signals WHERE pair=? AND outcome IS NOT NULL GROUP BY outcome",
        (pair,)
    ).fetchall()
    counts = {r["outcome"]: int(r["n"]) for r in rows}
    wins, losses, draws = counts.get("WIN",0), counts.get("LOSS",0), counts.get("DRAW",0)
    total = wins + losses
    recent = con.execute(
        "SELECT direction,outcome,signal_time,entry_price,exit_price FROM signals "
        "WHERE pair=? AND outcome IN ('WIN','LOSS') ORDER BY id DESC LIMIT 50",
        (pair,)
    ).fetchall()
    con.close()
    recent_total = len(recent)
    recent_wins = sum(r["outcome"] == "WIN" for r in recent)
    return {
        "wins": wins, "losses": losses, "draws": draws, "settled": wins+losses+draws,
        "accuracy": round(wins/total*100,1) if total else None,
        "recent_50_accuracy": round(recent_wins/recent_total*100,1) if recent_total else None,
        "weights": get_weights(pair),
        "note": "Статистика по закрытым минутным прогнозам; не гарантия будущего результата."
    }

def backtest(rows, weights=None):
    warmup = 80
    wins = losses = skipped = 0
    samples = []
    for i in range(warmup, len(rows)-1):
        result = analyze(rows[:i+1], weights)
        direction = result["direction"]
        if direction == "WAIT":
            skipped += 1
            continue
        bar = rows[i+1]
        change = float(bar["close"]) - float(bar["open"])
        if change == 0:
            skipped += 1
            continue
        won = (change > 0 and direction == "UP") or (change < 0 and direction == "DOWN")
        wins += int(won)
        losses += int(not won)
        samples.append({"time":int(bar["time"]), "direction":direction, "won":won})
    total = wins + losses
    return {"wins":wins, "losses":losses, "skipped":skipped, "tested":total,
            "accuracy":round(wins/total*100,1) if total else None,
            "warning":"Мало тестов: нужно минимум 30 закрытых сигналов" if total < 30 else
                      "Исторический тест не гарантирует будущий результат",
            "recent":samples[-20:]}


@app.get("/")
def index():
    return send_from_directory("static", "index.html")

@app.get("/api/pairs")
def pairs():
    return jsonify(list(PAIRS.keys()))

@app.get("/api/analyze")
def api_analyze():
    pair = request.args.get("pair", "EUR/USD")
    try:
        rows, source, fallback_used, comparison, source_errors = fetch_candles(pair)
        settled_now = settle_pending(pair, rows)
        weights = get_weights(pair)
        result = analyze(rows, weights)
        age = max(0, int(time.time()) - int(rows[-1]["time"]))
        result.update({
            "pair": pair, "candles": rows[-120:], "data_age_seconds": age,
            "source": source, "fallback_used": fallback_used,
            "comparison": comparison, "source_errors": source_errors,
            "source_notice": "Бесплатные неофициальные источники без API-ключа. Котировки могут отличаться от Pocket Option.",
            "server_time": int(time.time()), "settled_now": settled_now
        })
        result["fresh"] = age <= 180
        if not result["fresh"]:
            result["direction"] = "WAIT"
            result["reasons"].insert(0, "Данные устарели: новый сигнал заблокирован")
        result["signal_id"] = None
        result["signal_time"] = None
        result["learning"] = stats_for(pair)
        return jsonify(result)
    except Exception as e:
        return jsonify({"error":str(e), "pair":pair}), 503

@app.get("/api/stats")
def api_stats():
    pair = request.args.get("pair", "EUR/USD")
    if pair not in PAIRS:
        return jsonify({"error":"Unsupported currency pair"}), 400
    return jsonify(stats_for(pair))

@app.get("/api/history")
def api_history():
    pair = request.args.get("pair", "EUR/USD")
    if pair not in PAIRS:
        return jsonify({"error":"Unsupported currency pair"}), 400
    con = db()
    rows = con.execute(
        "SELECT id,direction,outcome,signal_time,entry_price,exit_price,confidence "
        "FROM signals WHERE pair=? ORDER BY id DESC LIMIT 100", (pair,)
    ).fetchall()
    con.close()
    return jsonify([dict(r) for r in rows])

@app.get("/api/auto_scan")
def api_auto_scan():
    """Сканирует пары и возвращает только сильный лучший кандидат; сделок у брокера не открывает."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    scan_started = int(time.time())
    target_candle_time = (scan_started // 60) * 60 + 60

    def scan_one(pair):
        try:
            rows, source, fallback_used, comparison, source_errors = fetch_candles(pair)
            settled_now = settle_pending(pair, rows)
            result = analyze(rows, get_weights(pair))
            age = max(0, int(time.time()) - int(rows[-1]["time"]))
            fresh = age <= 180
            direction = result["direction"] if fresh else "WAIT"
            # Strong candidate gate: enough independent rule families must agree.
            eligible = (fresh and direction in ("UP", "DOWN")
                        and result["active_votes"] >= 5
                        and result["confidence"] >= 70
                        and abs(result["up_votes"] - result["down_votes"]) >= 2.0)
            saved = None
            quality_label = ("СИЛЬНЫЙ КАНДИДАТ" if eligible else
                             "СРЕДНИЙ · НЕ ВЫБРАН" if fresh and direction != "WAIT" else
                             "ОЖИДАНИЕ")
            item = {
                "pair": pair, "direction": direction,
                "confidence": result["confidence"],
                "active_votes": result["active_votes"],
                "up_votes": result["up_votes"], "down_votes": result["down_votes"],
                "quality_score": result["quality_score"],
                "quality_label": quality_label, "eligible": eligible,
                "price": result["price"], "data_age_seconds": age,
                "fresh": fresh, "source": source, "reasons": result["reasons"],
                "components": result["components"],
                "signal_id": None,
                "settled_now": settled_now
            }
            return item
        except Exception as exc:
            return {"pair": pair, "direction": "WAIT", "confidence": 0,
                    "active_votes": 0, "quality_score": 0, "quality_label": "НЕТ ДАННЫХ",
                    "fresh": False, "eligible": False, "error": str(exc)}

    results = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(scan_one, pair) for pair in PAIRS]
        for future in as_completed(futures):
            results.append(future.result())
    order = {pair: index for index, pair in enumerate(PAIRS)}
    results.sort(key=lambda x: order.get(x["pair"], 999))
    finished_at = int(time.time())
    # The scan starts 20 seconds before the current candle closes.
    # Allow it to finish until 2 seconds before the next candle opens;
    # the previous 15-second cutoff left only 5 seconds for scanning all pairs.
    enough_lead_time = finished_at <= target_candle_time - 2
    candidates = [x for x in results if x.get("eligible")]
    if enough_lead_time:
        for item in candidates:
            row = {"direction": item["direction"], "timestamp": target_candle_time - 60,
                   "components": {}, "confidence": item["confidence"]}
            # Keep a lightweight, honest record for the next candle; component
            # details are attached below by the scan result when available.
            row["components"] = item.get("components") or {}
            saved = record_signal(item["pair"], row, signal_candle_time=target_candle_time - 60)
            item["signal_id"] = saved["id"] if saved else None
    else:
        for item in candidates:
            item["eligible"] = False
            item["direction"] = "WAIT"
            item["quality_label"] = "ПОЗДНО · ПРОПУСК"
            item["reasons"] = (item.get("reasons") or []) + ["Сканирование завершилось слишком близко к открытию новой свечи"]
        candidates = []
    candidates.sort(key=lambda x: (x["quality_score"], x["confidence"], x["active_votes"]), reverse=True)
    return jsonify({
        "mode": "PAPER_ONLY",
        "notice": "Только виртуальные прогнозы. Подключения к Pocket Option и реальных сделок нет.",
        "scanned": len(results), "candidates": len(candidates),
        "best": candidates[0] if candidates else None,
        "results": results, "server_time": finished_at,
        "target_candle_time": target_candle_time,
        "seconds_to_target": max(0, target_candle_time-finished_at),
        "reason": "Сканирование завершилось слишком поздно. Вход на эту свечу пропущен." if not enough_lead_time else "Нет сильного сигнала — лучше пропустить."
    })


@app.get("/api/backtest")
def api_backtest():
    pair = request.args.get("pair", "EUR/USD")
    try:
        rows, source, fallback_used, comparison, source_errors = fetch_candles(pair)
        result = backtest(rows, get_weights(pair))
        result.update({"pair":pair, "source":source, "candles_available":len(rows),
                       "mode":"Walk-forward с адаптивными весами по валютной паре; исторический тест не гарантирует будущий результат"})
        return jsonify(result)
    except Exception as e:
        return jsonify({"error":str(e), "pair":pair}), 503

if __name__ == "__main__":
    print("\\nSIGNAL X — STRICT FOREX SCANNER")
    print("Откройте на этом компьютере: http://127.0.0.1:5000")
    print("Телефон в той же Wi-Fi сети: http://IP-КОМПЬЮТЕРА:5000")
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)
