"""웹 UI 서버:  python app.py  →  http://127.0.0.1:5000"""
import logging
import hmac
import json
import os
import sys
import threading
import time
from pathlib import Path

import pandas as pd
import requests
import yfinance as yf
from flask import Flask, Response, jsonify, request, send_from_directory

import closing
import cloud_sync
import daytrade
import monitor
import fundamentals
import naverkr
import scoring
import notifier
import pnl
import screener
import toss
from stockwatch import load_env

BASE = Path(__file__).parent
ALERTS = BASE / "alerts.json"
SETTINGS = BASE / "settings.json"
app = Flask(__name__, static_folder=str(BASE / "static"))

# ---- 다른 PC 접속 (같은 공유기 안). .env 에 STOCKWATCH_PASSWORD 가 있을 때만 열림
LOCAL_ADDRS = ("127.0.0.1", "::1")
_fails = {}  # {접속 주소: [틀린 횟수, 마지막 시각]}


def lan_password():
    pw = os.getenv("STOCKWATCH_PASSWORD", "")
    return pw if len(pw) >= 6 else ""


@app.before_request
def _guard():
    # 다른 사이트가 브라우저를 통해 설정을 바꾸지 못하게 함
    origin = request.headers.get("Origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin and origin.split("//")[-1] != request.host:
        return "허용되지 않은 요청입니다", 403
    ip = request.remote_addr
    if ip in LOCAL_ADDRS:
        return None
    pw = lan_password()
    if not pw:
        return "이 PC에서만 접속할 수 있습니다", 403
    n, last = _fails.get(ip, (0, 0))
    if n >= 10 and time.time() - last < 300:
        return "비밀번호를 여러 번 틀렸습니다. 5분 뒤 다시 시도하세요", 429
    auth = request.authorization
    if auth and auth.password is not None and hmac.compare_digest(auth.password.encode(), pw.encode()):
        _fails.pop(ip, None)
        return None
    if auth:
        _fails[ip] = (n + 1 if time.time() - last < 300 else 1, time.time())
    return Response("비밀번호가 필요합니다", 401, {"WWW-Authenticate": 'Basic realm="StockWatch", charset="UTF-8"'})

lock = threading.Lock()


def settings():
    d = {"stop_pct": 2.0, "take_pct": 3.0, "hold_days": 0, "interval_min": 1, "auto_watch": True, "auto_sync": True,
         "day_pct": 5.0, "sig_alert": True, "score_alert": True, "score_drop": 10.0, "sound": True}
    if SETTINGS.exists():
        d.update(json.loads(SETTINGS.read_text(encoding="utf-8")))
    return d


def alert_log():
    try:
        return json.loads(ALERTS.read_text(encoding="utf-8")) if ALERTS.exists() else []
    except ValueError:  # 저장 중 PC가 꺼져 파일이 깨진 경우
        return []


def closing_events(s):
    """보유 기간이 끝나는 종목을 마감 30분 전에 알림."""
    items = monitor.load_portfolio()
    hold = int(s.get("hold_days", 0))
    # 마감 30분 전이 아니면 거래내역을 조회하지 않음
    states = [daytrade.session_state(m) for m in ("kr", "us")]
    if not items or not any(is_open and left <= closing.BEFORE_MIN for is_open, left in states):
        return []
    bought = {}
    if toss.available():
        rows = [{"symbol": i["symbol"], "quantity": i.get("qty"),
                 "currency": "KRW" if closing.market_of(i["symbol"]) == "kr" else "USD"}
                for i in items if i.get("source") == "toss"]
        bought = _bought_dates(rows)

    def is_live(sym, at):
        if not toss.available():
            return True  # 확인할 수 없으면 알리는 쪽을 택함
        try:
            return closing.traded_recently(toss.candles(sym, "1m", 5), at)
        except toss.TossError:
            return True

    fresh = closing.check(items, hold, bought, is_live)
    if not fresh:
        return []
    prices = monitor.get_prices([it["symbol"] for it, _ in fresh])
    events = []
    for it, why in fresh:
        sym, buy = it["symbol"], it["buy_price"]
        price = prices.get(sym, buy)
        pct = (price / buy - 1) * 100
        name = monitor._kname(it) or sym
        notifier.send_alert(f"⏰ {name}: 마감 전에 정리하세요", f"{why}\n현재 {pct:+.2f}%")
        events.append({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "symbol": sym, "name": name,
                       "pct": round(pct, 2), "buy": buy, "price": price, "kind": "close", "why": why})
    return events


def run_check():
    with lock:
        s = settings()
        notifier.SOUND = s.get("pc_sound", False)
        if s["auto_sync"] and toss.available():  # 토스 보유종목(평균매수가) 최신화
            try:
                monitor.sync_from_toss()
            except Exception as e:
                print("[토스 동기화 실패]", e)
        events = monitor.check_once((s["take_pct"], s["stop_pct"]), extra=s)
        try:
            events += closing_events(s)
        except Exception as e:
            print("[마감 알림 실패]", e, flush=True)
        if events:
            log = (events[::-1] + alert_log())[:200]
            ALERTS.write_text(json.dumps(log, ensure_ascii=False), encoding="utf-8")
    return events


last_check = time.time()  # 마지막으로 점검이 정상 종료된 시각


def keep_awake():
    """서버가 켜져 있는 동안 PC가 절전에 들어가지 않게 함 (화면은 꺼질 수 있음)."""
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)


def watcher():
    global last_check
    keep_awake()  # 이 스레드가 살아 있는 동안만 유지됨
    while True:
        wait = 60
        try:
            s = settings()
            wait = max(1, s["interval_min"]) * 60
            if s["auto_watch"] and not cloud_sync.standby:
                run_check()
                last_check = time.time()
        except Exception as e:
            print("[watch 오류]", e, flush=True)
        time.sleep(wait)


@app.get("/api/alerts")
def api_alerts():
    s = settings()
    return jsonify(alerts=alert_log()[:30], age=int(time.time() - last_check),
                   interval_sec=int(max(1, s["interval_min"]) * 60), auto_watch=bool(s["auto_watch"]))


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


def a_market(a):
    return a.get("market", "us").lower()


@app.get("/api/screen")
def api_screen():
    a = request.args
    crit = {}
    for k in screener.CRITERIA:
        v = a.get(k)
        if v not in (None, ""):
            try:
                crit[k] = float(v)
            except ValueError:
                return jsonify(error=f"{k}: 숫자가 아닙니다"), 400
    try:
        rows = screener.screen(a.get("market", "us"), crit, a.get("sort", "market_cap"),
                               a.get("asc") == "1", int(a.get("limit", 25)))
        if toss.configured():  # 토스 종목명(한글)으로 교체. 없으면 Yahoo 이름 유지
            nm = toss.name_map()
            for r in rows:
                r["name"] = nm.get(toss.canon(r["symbol"])) or r["name"]
        return jsonify(rows=rows, fx=_fx_krw() if a_market(a) == "us" else None)
    except Exception as e:
        return jsonify(error=str(e)), 400


@app.get("/api/lookup")
def api_lookup():
    q = request.args.get("q", "").strip()
    out = []
    if not q:
        return jsonify(results=out)
    if toss.available():  # 토스증권 전체 종목 목록(한글/영문 이름·코드) 검색
        try:
            for it in toss.search(q):
                out.append({"symbol": it["symbol"], "name": it["name"], "market": it["market"]})
            if out:
                return jsonify(results=out, source="toss")
        except Exception as e:
            print("[토스 검색 실패 → 대체 검색]", e)
    try:  # 한국 종목: 네이버 자동완성 (한글 이름 지원)
        r = requests.get("https://ac.stock.naver.com/ac", params={"q": q, "target": "stock"},
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=6).json()
        for it in r.get("items", [])[:8]:
            if it.get("nationCode") == "KOR" and len(it["code"]) == 6:
                suffix = ".KS" if it["typeCode"] == "KOSPI" else ".KQ"
                out.append({"symbol": it["code"] + suffix, "name": it["name"], "market": it["typeName"]})
    except Exception:
        pass
    try:  # 미국/기타: Yahoo
        for x in yf.Search(q, max_results=8, news_count=0).quotes:
            if x.get("quoteType") in ("EQUITY", "ETF") and not any(o["symbol"] == x["symbol"] for o in out):
                out.append({"symbol": x["symbol"], "name": x.get("shortname") or x.get("longname"),
                            "market": x.get("exchDisp")})
    except Exception:
        pass
    return jsonify(results=out[:12])


_fx_cache = [0, None]


@app.get("/api/fx")
def api_fx():
    """USD→KRW 환율 (10분 저장)"""
    if time.time() - _fx_cache[0] > 600:
        v = _fx_krw()
        if v:
            _fx_cache[:] = [time.time(), v]
    return jsonify(usdkrw=_fx_cache[1])


def _fx_krw():
    try:
        return float(yf.Ticker("KRW=X").fast_info["lastPrice"])
    except Exception:
        return None


_bidask_cache = {}


def _kr_code():
    sym = request.args.get("symbol", "")
    return naverkr.code_of(toss.canon(sym) if toss.configured() else sym)


@app.get("/api/orderbook")
def api_orderbook():
    code = _kr_code()
    if not code:  # 미국 등: 5단계 호가는 구할 수 없어 Yahoo 최우선 매수·매도 호가(1단계)만 제공
        try:
            ys = request.args.get("symbol", "")
            ys = ys if "." in ys else (toss.yahoo_symbol(ys) if toss.configured() else ys)
            hit = _bidask_cache.get(ys)
            if not hit or time.time() - hit[0] > 4:
                i = yf.Ticker(ys).info
                hit = (time.time(), {"level": 1, "bid": i.get("bid"), "ask": i.get("ask"), "bid_size": i.get("bidSize"),
                                     "ask_size": i.get("askSize"), "state": i.get("marketState"), "currency": i.get("currency")})
                _bidask_cache[ys] = hit
            return jsonify(hit[1])
        except Exception as e:
            return jsonify({"error": f"호가를 가져오지 못했습니다: {e}"}), 502
    try:
        return jsonify(naverkr.orderbook(code))
    except Exception as e:
        return jsonify({"error": f"호가를 가져오지 못했습니다: {e}"}), 502


@app.get("/api/investors")
def api_investors():
    code = _kr_code()
    if not code:
        return jsonify({"error": "투자자별 매매동향은 한국 종목만 지원합니다."}), 400
    try:
        return jsonify({"rows": naverkr.investors(code, 15)})
    except Exception as e:
        return jsonify({"error": f"매매동향을 가져오지 못했습니다: {e}"}), 502


@app.get("/api/score")
def api_score():
    sym = request.args.get("symbol", "")
    try:
        ys = sym if sym.upper().endswith((".KS", ".KQ")) else (toss.yahoo_symbol(sym) if toss.configured() else sym.replace(".", "-"))
        return jsonify(scoring.get(ys, force=request.args.get("refresh") == "1"))
    except Exception as e:
        return jsonify({"error": str(e)}), 502


@app.get("/api/fundamentals")
def api_fundamentals():
    sym = request.args.get("symbol", "")
    try:
        ys = sym if sym.upper().endswith((".KS", ".KQ")) else (toss.yahoo_symbol(sym) if toss.configured() else sym.replace(".", "-"))
        d = dict(fundamentals.get(ys))
        d["peers"] = d["peers"] or []
        names = toss.name_map() if toss.configured() else {}
        d["peers"] = [dict(p, name=names.get(toss.canon(p["symbol"])) or p["name"]) for p in d["peers"]]
        d["name_ko"] = names.get(toss.canon(sym))
        return jsonify(d)
    except Exception as e:
        return jsonify({"error": str(e)}), 502


def _name_of(sym):
    try:
        return toss.name_map().get(toss.canon(sym)) if toss.configured() else None
    except Exception:
        return None


@app.get("/api/names")
def api_names():
    syms = [x for x in request.args.get("symbols", "").split(",") if x]
    return jsonify({x: _name_of(x) for x in syms})


_daily_cache = {}


@app.get("/api/daytrade")
def api_daytrade():
    """단타 점수 순위 (2분 저장). 처음 계산은 30초 안팎 걸림"""
    market = request.args.get("market", "kr")
    if market not in daytrade.MARKETS:
        return jsonify(error="market은 'kr' 또는 'us'"), 400
    if not toss.available():
        return jsonify(error="토스 시세에 연결할 수 없습니다"), 503
    try:
        out = daytrade.rank(market, _fx_krw() or 1)
        nm = toss.name_map()
        for r in out["rows"]:
            r["name"] = nm.get(toss.canon(r["symbol"])) or r["name"]
        return jsonify(out)
    except Exception as e:
        return jsonify(error=str(e)), 502


@app.get("/api/live")
def api_live():
    """현재가만 묶어서 조회 (화면이 1초마다 호출). 토스 시세 1회 호출로 끝남"""
    syms = [s for s in request.args.get("symbols", "").split(",") if s][:100]
    if not toss.available():
        return jsonify(error="토스 시세에 연결할 수 없습니다"), 503
    try:
        pr = toss.prices(syms)
    except Exception as e:
        return jsonify(error=str(e)), 502
    out = {}
    for s in syms:
        p = pr.get(toss.canon(s))
        if p:
            out[s] = {"price": float(p["lastPrice"]), "ts": p.get("timestamp")}
    return jsonify(prices=out)


class _QuietLive(logging.Filter):
    """1초마다 오는 /api/live 요청은 접속 기록에 남기지 않음 (로그 파일이 계속 커지는 것 방지)"""

    def filter(self, record):
        return "/api/live" not in record.getMessage()


logging.getLogger("werkzeug").addFilter(_QuietLive())


@app.get("/api/quote")
def api_quote():
    sym = request.args.get("symbol", "")
    nm = _name_of(sym)
    if toss.available():
        try:
            c = toss.canon(sym)
            pr = toss.prices([c]).get(c)
            if pr:
                # 일봉은 하루 한 번만 조회 (현재가의 날짜가 바뀌면 새로 받음). 현재가만 짧은 주기로 갱신
                day = (pr.get("timestamp") or "")[:10]
                hit = _daily_cache.get(c)
                if hit and hit[0] == day and time.time() - hit[1] < 86400:
                    cs = hit[2]
                else:
                    cs = toss.candles(c, "1d", 260)  # 전일 종가 + 52주 범위 계산용
                    _daily_cache[c] = (day, time.time(), cs)
                price, cur = float(pr["lastPrice"]), pr["currency"]
                last_day = cs[-1]["timestamp"][:10] if cs else None
                today = (pr.get("timestamp") or "")[:10]
                prev = None
                if cs:
                    prev_c = cs[-2] if len(cs) >= 2 and last_day == today else cs[-1]
                    prev = float(prev_c["closePrice"])
                yr = cs[-252:]
                return jsonify(symbol=c, price=price, currency=cur, source="toss", name=nm,
                               fx=_fx_krw() if cur == "USD" else None,
                               prev_close=prev or price,
                               year_high=max([float(x["highPrice"]) for x in yr] + [price]),
                               year_low=min([float(x["lowPrice"]) for x in yr] + [price]))
        except Exception as e:
            print("[토스 시세 실패 → Yahoo 대체]", e)
    try:
        sym = toss.yahoo_symbol(sym) if toss.configured() else sym
        fi = yf.Ticker(sym).fast_info
        cur = fi.get("currency")
        return jsonify(symbol=sym, price=float(fi["lastPrice"]), currency=cur, source="yahoo", name=nm,
                       fx=_fx_krw() if cur == "USD" else None,
                       prev_close=float(fi["previousClose"]),
                       year_high=float(fi["yearHigh"]), year_low=float(fi["yearLow"]))
    except Exception as e:
        return jsonify(error=str(e)), 404


# (조회 기간(이동평균 워밍업 포함), 표시할 거래일 수)
RANGES = {"1M": ("2y", 22), "3M": ("2y", 66), "6M": ("2y", 126),
          "1Y": ("3y", 252), "5Y": ("7y", 1260)}
MA_WINDOWS = (5, 20, 60, 120)
VMA_WINDOWS = (5, 20)  # 거래량 이동평균


# 분봉: 분 -> (Yahoo 기본 간격(분), 조회 기간). 지원하지 않는 간격은 기본 간격 봉을 하루 단위로 묶어 만든다.
INTRADAY = {1: ("1m", 1, "7d"), 3: ("1m", 1, "7d"), 5: ("5m", 5, "60d"), 10: ("5m", 5, "60d"),
            15: ("15m", 15, "60d"), 30: ("30m", 30, "60d"), 60: ("60m", 60, "2y"),
            120: ("60m", 60, "2y"), 240: ("60m", 60, "2y")}
INTRADAY_BARS = 300
# 주봉/월봉: (조회 기간, {기간버튼: 표시할 봉 수})
LONG_TF = {"W": ("12y", {"1Y": 52, "3Y": 156, "5Y": 260, "10Y": 520}, "1wk", "3Y"),
           "M": ("max", {"3Y": 36, "5Y": 60, "10Y": 120, "ALL": 99999}, "1mo", "5Y"),
           "Y": ("max", {"ALL": 99999}, "1mo", "ALL")}


def _resample_intraday(df, base_min, target_min):
    """같은 날짜 안에서 base 봉 k개씩 묶어 target 분봉으로 만든다 (날짜 경계를 넘지 않음)."""
    k = target_min // base_min
    if k <= 1:
        return df
    day = df.index.strftime("%Y-%m-%d")
    grp = df.groupby(day).cumcount() // k
    g = df.groupby([day, grp])
    out = g.agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"})
    first = df.index.to_series().groupby([day, grp]).first()  # 시간대(tz) 유지
    out.index = pd.DatetimeIndex(list(first))
    return out


TOSS_MAX_MIN_TF = 15  # 토스 1분봉을 묶어 만들 수 있는 최대 분 단위(그 이상은 호출 수가 너무 많아 Yahoo 사용)
OHLCV = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}


def ysym(sym):
    """Yahoo 조회용 심볼 (005930 → 005930.KS)."""
    return sym if "." in sym else toss.yahoo_symbol(sym)


def _toss_df(sym, tf, bars, mins):
    """토스 캔들(1m/1d)로 일·주·월·년·분봉 DataFrame 생성. 주/월/년은 일봉을 묶고, 분봉은 1분봉을 하루 단위로 묶는다."""
    if tf == "D":
        raw = toss.candles(sym, "1d", bars + 130)
    elif tf == "W":
        raw = toss.candles(sym, "1d", (bars + 125) * 5 + 10)
    elif tf in ("M", "Y"):
        raw = toss.candles(sym, "1d", 6000)
    else:
        raw = toss.candles(sym, "1m", min((bars + 125) * mins, 6000))
    if not raw:
        raise ValueError("토스 캔들 없음")
    df = pd.DataFrame(raw)
    cur = df["currency"].iloc[-1]
    for k, c in (("openPrice", "Open"), ("highPrice", "High"), ("lowPrice", "Low"),
                 ("closePrice", "Close"), ("volume", "Volume")):
        df[c] = df[k].astype(float)
    if tf in ("D", "W", "M", "Y"):
        idx = pd.to_datetime(df["timestamp"].str[:10])
    else:  # 분봉은 거래소 현지 시간으로 변환 (날짜 경계 계산용)
        idx = pd.to_datetime(df["timestamp"], utc=True).dt.tz_convert(
            "America/New_York" if cur == "USD" else "Asia/Seoul")
    df = df.set_index(pd.DatetimeIndex(idx))[list(OHLCV)]
    df = df[~df.index.duplicated(keep="last")].sort_index()
    if tf == "W":
        df = df.resample("W-MON", closed="left", label="left").agg(OHLCV)
    elif tf == "M":
        df = df.resample("MS").agg(OHLCV)
    elif tf == "Y":
        df = df.resample("YS").agg(OHLCV)
    elif mins and mins > 1:
        df = _resample_intraday(df, 1, mins)
    return df.dropna(subset=["Close"])


def _yahoo_df(sym, tf, rng, mins):
    sym = ysym(sym)
    if tf in LONG_TF:
        period, _, interval, _ = LONG_TF[tf]
    elif mins:
        interval, base, period = INTRADAY[mins]
    else:
        period, interval = RANGES[rng][0], "1d"
    df = yf.Ticker(sym).history(period=period, interval=interval, auto_adjust=False).dropna(subset=["Close"])
    if df.empty:
        raise ValueError("데이터가 없습니다 (분봉은 장이 열린 최근 기간만 제공됩니다)")
    if tf == "Y":  # 월봉 -> 년봉
        df = df.resample("YS").agg(OHLCV).dropna(subset=["Close"])
    if mins:
        df = _resample_intraday(df[list(OHLCV)], base, mins)
    return df


@app.get("/api/history")
def api_history():
    sym = request.args.get("symbol", "")
    tf = request.args.get("tf", "D")
    mins = None
    try:
        if tf in LONG_TF:
            _, table, _, dflt = LONG_TF[tf]
            rng = request.args.get("range", dflt)
            bars = table.get(rng, table[dflt])
        elif tf == "D":
            rng = request.args.get("range", "6M")
            rng = rng if rng in RANGES else "6M"
            bars = RANGES[rng][1]
        else:
            mins = int(tf)
            if mins not in INTRADAY:
                return jsonify(error="지원하지 않는 분 단위입니다"), 400
            rng, bars = None, INTRADAY_BARS
        df, source = None, "yahoo"
        if toss.available() and (mins is None or mins <= TOSS_MAX_MIN_TF):
            try:
                df, source = _toss_df(sym, tf, bars, mins), "toss"
            except Exception as e:
                print("[토스 캔들 실패 → Yahoo 대체]", e)
        if df is None:
            df = _yahoo_df(sym, tf, rng, mins)
        for w in MA_WINDOWS:  # 전체 구간에서 계산한 뒤 표시 구간만 잘라냄
            df[f"ma{w}"] = df["Close"].rolling(w).mean()
        for w in VMA_WINDOWS:
            df[f"vma{w}"] = df["Volume"].rolling(w).mean()
        delta = df["Close"].diff()  # RSI(14, Wilder)
        up, dn = delta.clip(lower=0), (-delta).clip(lower=0)
        rs = up.ewm(alpha=1 / 14, adjust=False).mean() / dn.ewm(alpha=1 / 14, adjust=False).mean()
        df["rsi"] = 100 - 100 / (1 + rs)
        df.loc[df.index[:14], "rsi"] = float("nan")
        df = df.tail(bars)
        fmt = "%Y-%m-%d %H:%M" if mins else "%Y" if tf == "Y" else "%Y-%m-%d"
        pts = []
        for i, r in df.iterrows():
            p = {"d": i.strftime(fmt), "o": round(float(r.Open), 4), "h": round(float(r.High), 4),
                 "l": round(float(r.Low), 4), "c": round(float(r.Close), 4),
                 "v": int(r.Volume) if r.Volume == r.Volume else 0}
            for w in MA_WINDOWS:
                m = r[f"ma{w}"]
                p[f"m{w}"] = round(float(m), 4) if m == m else None
            for w in VMA_WINDOWS:
                m = r[f"vma{w}"]
                p[f"vm{w}"] = int(m) if m == m else None
            p["rsi"] = round(float(r.rsi), 2) if r.rsi == r.rsi else None
            pts.append(p)
        c = toss.canon(sym)
        buy = next((p["buy_price"] for p in monitor.load_portfolio() if toss.canon(p["symbol"]) == c), None)
        return jsonify(points=pts, buy_price=buy, source=source)
    except Exception as e:
        return jsonify(error=str(e)), 404


_toss_status = {"t": 0, "v": None}


@app.get("/api/toss/status")
def api_toss_status():
    if request.args.get("force") or time.time() - _toss_status["t"] > 60:
        _toss_status.update(t=time.time(), v=toss.status())
    return jsonify(_toss_status["v"])


# ------------------------------------------------------------------ 내 계좌 (토스 · 읽기 전용)
_acct = {"seq": None}


def acct():
    if _acct["seq"] is None:
        a = toss.accounts()
        if not a:
            raise toss.TossError("토스 계좌가 없습니다")
        _acct["seq"] = a[0]["accountSeq"]
    return _acct["seq"]


def _f(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _toss_api(fn):
    """토스 호출 공통 처리: 미연결/오류를 JSON 오류로 변환."""
    def wrapper(*a, **kw):
        if not toss.configured():
            return jsonify(error="토스 키가 설정되지 않았습니다 (.env)"), 400
        try:
            return fn(*a, **kw)
        except toss.TossError as e:
            return jsonify(error=str(e), code=e.code), 502
        except Exception as e:
            return jsonify(error=str(e)), 500
    wrapper.__name__ = fn.__name__
    return wrapper


def _bought_dates(items):
    """{심볼: 지금 가진 수량 중 가장 먼저 산 날짜}. 최신 거래부터 거슬러 올라가며 수량을 맞춘다."""
    out = {}
    if not items:
        return out
    try:
        rows = _trade_history()  # 최신순
    except Exception as e:
        print("[매수일 확인 실패]", e)
        return out
    for it in items:
        sym, left = it.get("symbol"), _f(it.get("quantity")) or 0
        tz = "America/New_York" if it.get("currency") == "USD" else "Asia/Seoul"
        for t in rows:
            if left <= 1e-6:
                break
            if t.get("symbol") != sym or t.get("isCancellation"):
                continue
            q = _f(t.get("quantity")) or 0
            if t.get("transactionType") == "BUY":
                left -= q
                when = t.get("transactionTime") or t.get("settlementDate")
                ts = pd.Timestamp(when)
                out[sym] = (ts.tz_convert(tz) if ts.tzinfo else ts).strftime("%Y-%m-%d")
            elif t.get("transactionType") == "SELL":
                left += q
        if left > 1e-6:  # 이력으로 다 설명되지 않으면(입고 등) 모름으로 둠
            out.pop(sym, None)
    return out


@app.get("/api/account/overview")
@_toss_api
def api_acc_overview():
    seq = acct()
    accts = toss.accounts()
    no = next((a.get("accountNo") or "" for a in accts if a["accountSeq"] == seq), "")
    cash_krw = _f(toss.buying_power(seq, "KRW")["cashBuyingPower"]) or 0
    cash_usd = _f(toss.buying_power(seq, "USD")["cashBuyingPower"]) or 0
    fx = toss.exchange_rate("USD", "KRW")
    mid = _f(fx.get("midRate")) or _f(fx.get("rate")) or 0
    h = toss.holdings(seq)
    pair = lambda p: {"krw": _f((p or {}).get("krw")) or 0, "usd": _f((p or {}).get("usd")) or 0}
    tot = lambda p: p["krw"] + p["usd"] * mid
    invested, mv = pair(h.get("totalPurchaseAmount")), pair((h.get("marketValue") or {}).get("amount"))
    pl, dpl = pair((h.get("profitLoss") or {}).get("amount")), pair((h.get("dailyProfitLoss") or {}).get("amount"))
    pl_net = pair((h.get("profitLoss") or {}).get("amountAfterCost"))
    bought = _bought_dates(h.get("items") or [])
    return jsonify(
        account_tail=no[-4:], fx={"mid": mid, "rate": _f(fx.get("rate")), "valid_until": fx.get("validUntil")},
        cash={"krw": cash_krw, "usd": cash_usd, "usd_in_krw": cash_usd * mid, "total_krw": cash_krw + cash_usd * mid},
        invested={**invested, "total_krw": tot(invested)}, market_value={**mv, "total_krw": tot(mv)},
        profit_loss={**pl, "total_krw": tot(pl), "rate": _f((h.get("profitLoss") or {}).get("rate")) or 0},
        profit_loss_net={**pl_net, "total_krw": tot(pl_net), "rate": _f((h.get("profitLoss") or {}).get("rateAfterCost")) or 0},
        daily={**dpl, "total_krw": tot(dpl), "rate": _f((h.get("dailyProfitLoss") or {}).get("rate")) or 0},
        holdings_count=len(h.get("items") or []),
        holdings=[{"symbol": it.get("symbol"), "bought": bought.get(it.get("symbol")), "name": it.get("name"), "country": it.get("marketCountry"),
                   "currency": it.get("currency"), "qty": _f(it.get("quantity")), "price": _f(it.get("lastPrice")),
                   "avg": _f(it.get("averagePurchasePrice")),
                   "invested": _f((it.get("marketValue") or {}).get("purchaseAmount")),
                   "value": _f((it.get("marketValue") or {}).get("amount")),
                   "pl": _f((it.get("profitLoss") or {}).get("amount")), "pl_net": _f((it.get("profitLoss") or {}).get("amountAfterCost")), "pl_rate": _f((it.get("profitLoss") or {}).get("rate")),
                   "day": _f((it.get("dailyProfitLoss") or {}).get("amount")), "day_rate": _f((it.get("dailyProfitLoss") or {}).get("rate")),
                   "value_krw": (_f((it.get("marketValue") or {}).get("amount")) or 0) * (mid if it.get("currency") == "USD" else 1)}
                  for it in (h.get("items") or [])])


@app.get("/api/account/transactions")
@_toss_api
def api_acc_tx():
    a = request.args
    r = toss.transactions(acct(), types=a.get("types"), frm=a.get("from"), to=a.get("to"),
                          limit=min(int(a.get("limit", 50)), 100), cursor=a.get("cursor"))
    names = toss.name_map()
    for t in r.get("transactions", []):
        t["name"] = names.get(t.get("symbol"))
    return jsonify(r)


@app.get("/api/account/orders")
@_toss_api
def api_acc_orders():
    a = request.args
    r = toss.orders(acct(), status=a.get("status", "CLOSED"), frm=a.get("from"), to=a.get("to"),
                    symbol=a.get("symbol"), limit=min(int(a.get("limit", 30)), 100), cursor=a.get("cursor"))
    names = toss.name_map()
    for o in r.get("orders", []):
        o["name"] = names.get(o.get("symbol"))
    return jsonify(r)


@app.get("/api/account/conditional-orders")
@_toss_api
def api_acc_cond():
    a = request.args
    r = toss.conditional_orders(acct(), status=a.get("status", "OPEN"), limit=min(int(a.get("limit", 30)), 100),
                                cursor=a.get("cursor"))
    names = toss.name_map()
    for o in r.get("conditionalOrders", []):
        o["name"] = names.get(o.get("symbol"))
    return jsonify(r)


@app.get("/api/account/income")
@_toss_api
def api_acc_income():
    """월별 받은 배당금·이자 (거래내역의 DIVIDEND / INTEREST 합산)."""
    year = int(request.args.get("year", time.localtime().tm_year))
    months = [{"m": i + 1, "dividend": {"KRW": 0.0, "USD": 0.0}, "interest": {"KRW": 0.0, "USD": 0.0}} for i in range(12)]
    cursor = None
    for _ in range(30):
        r = toss.transactions(acct(), types="DIVIDEND,INTEREST", frm=f"{year}-01-01", to=f"{year}-12-31",
                              limit=100, cursor=cursor)
        for t in r.get("transactions", []):
            kind = "dividend" if t["transactionType"] == "DIVIDEND" else "interest"
            sign = -1 if t.get("isCancellation") else 1
            months[int(t["settlementDate"][5:7]) - 1][kind][t["currency"]] += sign * (_f(t.get("netAmount")) or 0)
        cursor = r.get("nextCursor")
        if not r.get("hasNext") or not cursor:
            break
    tot = {k: {c: sum(m[k][c] for m in months) for c in ("KRW", "USD")} for k in ("dividend", "interest")}
    return jsonify(year=year, months=months, totals=tot)


_tx_cache = {"t": 0, "rows": None}


def _trade_history():
    """매수/매도/입출고 전체 이력 (60초 캐시)."""
    if _tx_cache["rows"] is not None and time.time() - _tx_cache["t"] < 60:
        return _tx_cache["rows"]
    rows, cursor = [], None
    for _ in range(100):
        r = toss.transactions(acct(), types="BUY,SELL,SECURITIES_TRANSFER_IN,SECURITIES_TRANSFER_OUT",
                              limit=100, cursor=cursor)
        rows += r.get("transactions", [])
        cursor = r.get("nextCursor")
        if not r.get("hasNext") or not cursor:
            break
    _tx_cache.update(t=time.time(), rows=rows)
    return rows


@app.get("/api/account/realized")
@_toss_api
def api_acc_realized():
    """판매수익(실현손익) 추정 — 평균단가법. 토스 API에 실현손익이 없어 거래내역으로 계산한다."""
    year = int(request.args.get("year", time.localtime().tm_year))
    res = pnl.compute(_trade_history())
    names = toss.name_map()
    sales = res["sales"]
    zero = lambda: {"pnl": 0.0, "proceeds": 0.0, "basis": 0.0, "n": 0, "wins": 0, "losses": 0}
    months = [{"m": i + 1, "KRW": zero(), "USD": zero()} for i in range(12)]
    totals, by_sym = {"KRW": zero(), "USD": zero()}, {}
    for x in sales:
        if not x["month"].startswith(str(year)):
            continue
        for d in (months[int(x["month"][5:7]) - 1][x["currency"]], totals[x["currency"]],
                  by_sym.setdefault((x["symbol"], x["currency"]), zero())):
            d["pnl"] += x["pnl"]; d["proceeds"] += x["proceeds"]; d["basis"] += x["basis"]; d["n"] += 1
            d["wins"] += x["pnl"] > 0; d["losses"] += x["pnl"] < 0
    symbols = [{"symbol": k[0], "currency": k[1], "name": names.get(k[0]), **v,
                "ret": (v["pnl"] / v["basis"] * 100) if v["basis"] else None} for k, v in by_sym.items()]
    symbols.sort(key=lambda r: r["pnl"], reverse=True)
    for t in totals.values():
        t["ret"] = (t["pnl"] / t["basis"] * 100) if t["basis"] else None
    dis = [{**d, "name": names.get(d["symbol"])} for d in res["disposed"]]
    try:
        fx = float(toss.exchange_rate("USD", "KRW")["midRate"])
    except Exception:
        fx = None
    return jsonify(year=year, fx=fx, years=sorted({x["month"][:4] for x in sales}), months=months, totals=totals,
                   symbols=symbols, notes={"unknown_basis": len(res["unknown_basis"]), "disposed": dis,
                                           "no_symbol": res["no_symbol"], "zero_cost_in": len(res["zero_cost_in"]),
                                           "open_positions": len(res["positions"])})


@app.post("/api/toss/sync")
def api_toss_sync():
    try:
        with lock:
            return jsonify(monitor.sync_from_toss())
    except Exception as e:
        return jsonify(error=str(e)), 400


@app.get("/api/portfolio")
def api_portfolio():
    s = settings()
    return jsonify(rows=monitor.snapshot((s["take_pct"], s["stop_pct"])), settings=s, alerts=alert_log()[:30])


@app.post("/api/portfolio")
def api_add():
    d = request.get_json()
    try:
        sym = monitor.add_holding(d["symbol"], d["buy_price"], d.get("qty") or 0)
        return jsonify(symbol=sym)
    except Exception as e:
        return jsonify(error=str(e)), 400


@app.delete("/api/portfolio/<symbol>")
def api_del(symbol):
    return jsonify(removed=monitor.remove_holding(symbol))


@app.put("/api/portfolio/<symbol>/alert")
def api_alert(symbol):
    try:
        monitor.set_alert(symbol, request.get_json() or {})
        return jsonify(ok=True)
    except Exception as e:
        return jsonify(error=str(e)), 400


@app.post("/api/check")
def api_check():
    return jsonify(events=run_check())


@app.post("/api/settings")
def api_settings():
    s = settings()
    d = request.get_json()
    for k, cast in (("stop_pct", float), ("take_pct", float), ("hold_days", int), ("interval_min", float), ("auto_watch", bool), ("auto_sync", bool),
                      ("day_pct", float), ("sig_alert", bool), ("score_alert", bool), ("score_drop", float), ("sound", bool)):
        if k in d:
            s[k] = cast(d[k])
    SETTINGS.write_text(json.dumps(s), encoding="utf-8")
    return jsonify(s)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    load_env()
    threading.Thread(target=watcher, daemon=True).start()
    cloud_sync.start(int(os.getenv("PORT", 5000)))
    host = "0.0.0.0" if lan_password() else "127.0.0.1"  # 비밀번호가 없으면 이 PC 전용
    app.run(host=host, port=int(os.getenv("PORT", 5000)), debug=False)
