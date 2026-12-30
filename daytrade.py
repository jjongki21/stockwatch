"""단타(당일 매매) 점수 — 토스 1분봉·일봉으로 0~100점.

'지금 많이 움직이고, 사고팔기 쉽고, 오르는 흐름인가'를 보는 규칙이다. 과거 자료로 성과를
검증한 값이 아니며 투자 권유가 아니다.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import yfinance as yf
from yfinance import EquityQuery as Q

import toss

MARKETS = {
    "kr": {"tz": "Asia/Seoul", "open": "09:00", "close": "15:30", "minutes": 800,
           "exchanges": ["KSC", "KOE"], "cap": 1e11},
    "us": {"tz": "America/New_York", "open": "09:30", "close": "16:00", "minutes": 1800,
           "exchanges": ["NMS", "NYQ", "ASE"], "cap": 2e9},
}
UNIVERSE = 30          # 장마다 점수를 매길 종목 수
MIN_VALUE_KRW = 3e9    # 거래대금이 이보다 적으면 후보에서 제외 (사고팔기 어려움)

_universe, _result = {}, {}
_locks = {m: threading.Lock() for m in MARKETS}


def universe(market):
    """오늘(최근 거래일) 거래대금이 큰 종목. Yahoo 거래량 상위에서 고름 (10분 저장)."""
    hit = _universe.get(market)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    cfg = MARKETS[market]
    res = yf.screen(Q("and", [Q("eq", ["region", market]), Q("is-in", ["exchange", *cfg["exchanges"]]),
                              Q("gt", ["intradaymarketcap", cfg["cap"]])]),
                    size=200, sortField="dayvolume", sortAsc=False)
    quotes = res.get("quotes", [])
    quotes.sort(key=lambda x: (x.get("regularMarketPrice") or 0) * (x.get("regularMarketVolume") or 0), reverse=True)
    out = [{"symbol": x["symbol"], "name": x.get("shortName") or x.get("longName")} for x in quotes[:UNIVERSE]]
    _universe[market] = (time.time(), out)
    return out


def session_state(market, now=None):
    """(정규장이 열려 있는지, 마감까지 남은 분)"""
    cfg = MARKETS[market]
    now = now or pd.Timestamp.now(tz=cfg["tz"])
    day = now.strftime("%Y-%m-%d")
    start, end = (pd.Timestamp(f"{day} {cfg[k]}", tz=cfg["tz"]) for k in ("open", "close"))
    is_open = now.weekday() < 5 and start <= now < end
    return is_open, int((end - now).total_seconds() // 60) if is_open else None


def _tier(v, tiers):
    for thr, pts in tiers:
        if v >= thr:
            return pts
    return None


def daily_score(before, last, high, low, day_vol):
    """며칠 들고 갈 때 참고하는 일봉 흐름 점수 (0~100)."""
    closes = [float(x["closePrice"]) for x in before] + [last]
    vols = [float(x["volume"]) for x in before] + [day_vol]
    ma5 = sum(closes[-5:]) / len(closes[-5:])
    ma20 = sum(closes[-20:]) / len(closes[-20:])
    pts = (15 if last > ma5 else 0) + (15 if ma5 > ma20 else 0)
    r3 = (last / closes[-4] - 1) * 100
    pts += 25 if 0 <= r3 <= 8 else 15 if 8 < r3 <= 15 else 5 if r3 > 15 else 12 if r3 >= -3 else 0
    pos = (last - low) / (high - low) if high > low else 0.5  # 하루 중 어디서 끝났는지
    pts += 25 if pos >= .75 else 16 if pos >= .5 else 8 if pos >= .25 else 0
    v20 = sum(vols[-20:]) / len(vols[-20:])
    ratio = sum(vols[-5:]) / len(vols[-5:]) / v20 if v20 else 0
    pts += 20 if ratio >= 1.5 else 14 if ratio >= 1 else 8 if ratio >= .7 else 3
    return pts


def score(market, symbol, fx=1.0):
    """종목 하나의 단타 점수. 자료가 부족하면 None."""
    cfg = MARKETS[market]
    raw = toss.candles(symbol, "1m", cfg["minutes"])
    daily = toss.candles(symbol, "1d", 30)
    if len(raw) < 30 or len(daily) < 6:
        return None
    df = pd.DataFrame(raw)
    for k, c in (("openPrice", "o"), ("highPrice", "h"), ("lowPrice", "l"), ("closePrice", "c"), ("volume", "v")):
        df[c] = df[k].astype(float)
    df.index = pd.to_datetime(df["timestamp"], utc=True).dt.tz_convert(cfg["tz"])
    # 정규장 봉이 있는 가장 최근 날짜
    reg = df.between_time(cfg["open"], cfg["close"], inclusive="left")
    if reg.empty:
        return None
    day = reg.index[-1].strftime("%Y-%m-%d")
    reg = reg[reg.index.strftime("%Y-%m-%d") == day]
    is_open, left = session_state(market)
    live = is_open and day == pd.Timestamp.now(tz=cfg["tz"]).strftime("%Y-%m-%d")
    before = [x for x in daily if x["timestamp"][:10] < day]
    if len(before) < 5 or len(reg) < 5:
        return None
    prev = float(before[-1]["closePrice"])
    avg_vol = sum(float(x["volume"]) for x in before[-20:]) / len(before[-20:])

    last = float(df["c"].iloc[-1]) if live else float(reg["c"].iloc[-1])
    vol = float(reg["v"].sum())
    day_vol = float(df["v"][df.index.strftime("%Y-%m-%d") == day].sum())  # 일봉처럼 정규장 밖 거래 포함
    value_krw = float((reg["c"] * reg["v"]).sum()) * (fx if market == "us" else 1)
    total = (pd.Timestamp(cfg["close"]) - pd.Timestamp(cfg["open"])).total_seconds() / 60
    elapsed = max(10, total - left) / total if live else 1.0
    rvol = day_vol / (avg_vol * elapsed) if avg_vol else 0
    typical = (reg["h"] + reg["l"] + reg["c"]) / 3
    vwap = float((typical * reg["v"]).sum() / vol) if vol else last
    vs_vwap = (last / vwap - 1) * 100
    change = (last / prev - 1) * 100
    rng = (float(reg["h"].max()) - float(reg["l"].min())) / prev * 100

    five = reg["c"].resample("5min").last().dropna()
    ma5, ma20 = float(five.tail(5).mean()), float(five.tail(20).mean())
    back = five.iloc[-7] if len(five) >= 7 else five.iloc[0]
    mom30 = (float(five.iloc[-1]) / float(back) - 1) * 100
    delta = five.diff()
    up = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean().iloc[-1]
    dn = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean().iloc[-1]
    rsi = float(100 - 100 / (1 + up / dn)) if dn else 100.0

    items = []

    def add(name, value, pts, mx):
        items.append({"name": name, "value": value, "points": pts, "max": mx})

    add("거래량 급증", f"평소의 {rvol:.1f}배", _tier(rvol, [(3, 25), (2, 20), (1.5, 15), (1, 9)]) or 3, 25)
    add("거래대금", f"{value_krw / 1e8:,.0f}억 원",
        _tier(value_krw, [(1e11, 20), (3e10, 16), (1e10, 10), (MIN_VALUE_KRW, 5)]) or 0, 20)
    trend = (7 if five.iloc[-1] > ma20 else 0) + (6 if ma5 > ma20 else 0) + (7 if mom30 >= 1 else 4 if mom30 > 0 else 0)
    add("5분봉 흐름", f"최근 30분 {mom30:+.1f}%", trend, 20)
    add("오늘 평균가 대비", f"{vs_vwap:+.1f}%",
        8 if vs_vwap > 3 else 15 if vs_vwap >= 0 else 6 if vs_vwap >= -1 else 0, 15)
    add("하루 변동폭", f"{rng:.1f}%",
        5 if rng > 12 else 12 if rng > 8 else 20 if rng >= 3 else 14 if rng >= 2 else 7 if rng >= 1 else 2, 20)
    penalty = (20 if change > 25 else 12 if change > 15 else 0) + (8 if rsi > 75 else 0)
    penalty = min(20, penalty)
    if penalty:
        add("과열 감점", f"오늘 {change:+.1f}% · 단기 RSI {rsi:.0f}", -penalty, 0)
    total_pts = max(0, min(100, sum(i["points"] for i in items)))

    return {"symbol": symbol, "score": total_pts,
            "daily": daily_score(before, last, float(reg["h"].max()), float(reg["l"].min()), day_vol), "price": last, "change": round(change, 2),
            "rvol": round(rvol, 1), "range": round(rng, 1), "value_krw": value_krw,
            "liquid": value_krw >= MIN_VALUE_KRW, "session": day, "live": live, "items": items}


def rank(market, fx=1.0, ttl=120):
    """장 하나의 후보를 점수순으로. ttl 초 동안 저장."""
    with _locks[market]:
        hit = _result.get(market)
        if hit and time.time() - hit["at"] < ttl:
            return hit

        def one(u):
            try:
                s = score(market, u["symbol"], fx)
                return s and {**s, "name": u["name"]}
            except Exception as e:  # 한 종목 실패는 건너뜀
                print("[단타 점수 실패]", u["symbol"], e)
                return None

        with ThreadPoolExecutor(max_workers=3) as ex:
            rows = [r for r in ex.map(one, universe(market)) if r and r["liquid"]]
        rows.sort(key=lambda r: r["score"], reverse=True)
        is_open, left = session_state(market)
        out = {"at": time.time(), "rows": rows, "open": is_open, "minutes_left": left}
        if rows:
            _result[market] = out
        return out
