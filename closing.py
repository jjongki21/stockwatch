"""마감 30분 전 알림: 정한 보유 기간의 마지막 날(또는 이미 지난) 보유 종목. 종목당 하루 한 번."""
import json
from datetime import timedelta
from pathlib import Path

import pandas as pd

import daytrade

STATE = Path(__file__).parent / "closing_state.json"
BEFORE_MIN = 30


def market_of(symbol):
    return "kr" if symbol[:1].isdigit() else "us"  # 국내 코드는 숫자로, 미국 티커는 문자로 시작


def held_days(bought, today):
    """산 날 다음부터 오늘까지의 평일 수 (화면의 계산과 같음)."""
    d, n = pd.Timestamp(bought).date(), 0
    while d < today:
        d += timedelta(days=1)
        n += d.weekday() < 5
    return n


def traded_recently(candles, now):
    """최근 20분 안에 거래가 있었는지. 공휴일에는 알림을 보내지 않기 위한 확인."""
    if not candles:
        return False
    last = max(pd.Timestamp(c["timestamp"]) for c in candles).tz_convert(now.tz)
    return last.date() == now.date() and now - last <= pd.Timedelta(minutes=20)


def due(items, hold_days, bought, now=None):
    """[(종목, 남은 분, 보유 일수|None)] — 지금 마감 전 알림 대상."""
    out = []
    for it in items:
        if (it.get("alert") or {}).get("enabled", True) is False:
            continue
        market = market_of(it["symbol"])
        at = (now or pd.Timestamp.now(tz="UTC")).tz_convert(daytrade.MARKETS[market]["tz"])
        is_open, left = daytrade.session_state(market, at)
        if not is_open or left > BEFORE_MIN:
            continue
        day = bought.get(it["symbol"])
        held = held_days(day, at.date()) if day else None
        if (held is None and hold_days == 0) or (held is not None and held >= hold_days):
            out.append((it, left, held))
    return out


def check(items, hold_days, bought, is_live, now=None):
    """알림 대상 중 오늘 아직 안 보낸 것. is_live(symbol, market_now) 가 False 면 휴장으로 보고 건너뜀."""
    try:
        sent = json.loads(STATE.read_text()) if STATE.exists() else {}
    except ValueError:
        sent = {}
    fresh = []
    for it, left, held in due(items, hold_days, bought, now):
        market = market_of(it["symbol"])
        at = (now or pd.Timestamp.now(tz="UTC")).tz_convert(daytrade.MARKETS[market]["tz"])
        today = at.strftime("%Y-%m-%d")
        if sent.get(it["symbol"]) == today or not is_live(it["symbol"], at):
            continue
        label = f"{hold_days}일" if hold_days else "당일"
        if held is not None and held > hold_days:
            why = f"보유 기간({label})이 지났어요. 마감까지 {left}분"
        else:
            why = f"보유 기간({label}) 마지막 날이에요. 마감까지 {left}분"
        sent[it["symbol"]] = today
        fresh.append((it, why))
    if fresh:
        STATE.write_text(json.dumps(sent))
    return fresh
