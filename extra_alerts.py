"""보유 종목 추가 알림 — 일 급변동 / 매수·매도 신호 / 안정성 점수 급락.

monitor.check_once 가 매 점검 때 호출한다. 읽기 전용(주문 기능 없음).
상태는 .alert_extra_state.json 에 저장해서 같은 알림을 반복하지 않는다.
"""
import json
import time
from datetime import datetime
from pathlib import Path

import yfinance as yf

import scoring
import toss
from notifier import send_alert

STATE = Path(__file__).with_name(".alert_extra_state.json")
_hist = {}  # 심볼 → (시각, 종가 시리즈) 10분 캐시
ICONS = {"day": "⚡", "buysig": "🟢", "sellsig": "🔴", "score": "🛡️"}


def _state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _closes(ysym):
    hit = _hist.get(ysym)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    h = yf.Ticker(ysym).history(period="6mo", interval="1d", auto_adjust=True)
    c = h["Close"].dropna() if h is not None else None
    _hist[ysym] = (time.time(), c)
    return c


def _signals(c):
    """가장 최근 봉에서 막 발생한 신호 [(kind, 설명)] — 5/20 골든·데드크로스, RSI 30/70 돌파."""
    out = []
    if c is None or len(c) < 30:
        return out
    m5, m20 = c.rolling(5).mean(), c.rolling(20).mean()
    if m5.iloc[-2] <= m20.iloc[-2] and m5.iloc[-1] > m20.iloc[-1]:
        out.append(("buysig", "골든크로스 (5일선이 20일선을 상향 돌파)"))
    if m5.iloc[-2] >= m20.iloc[-2] and m5.iloc[-1] < m20.iloc[-1]:
        out.append(("sellsig", "데드크로스 (5일선이 20일선을 하향 돌파)"))
    d = c.diff()
    up, dn = d.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean(), (-d.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rsi = 100 - 100 / (1 + up / dn)
    if rsi.iloc[-2] < 30 <= rsi.iloc[-1]:
        out.append(("buysig", "RSI 과매도(30) 탈출"))
    if rsi.iloc[-2] > 70 >= rsi.iloc[-1]:
        out.append(("sellsig", "RSI 과매수(70) 이탈"))
    return out


def check(items, prices, names, s):
    """items: 보유 종목, prices: {심볼: 현재가}, names: {심볼: 한글명}, s: 설정. 반환: 이벤트 리스트."""
    st, events, today = _state(), [], datetime.now().strftime("%Y-%m-%d")
    day_pct, want_sig, want_score = float(s.get("day_pct") or 0), s.get("sig_alert", True), s.get("score_alert", True)
    drop = float(s.get("score_drop") or 10)

    def fire(it, kind, why, p, extra=""):
        buy = it["buy_price"]
        nm = names.get(toss.canon(it["symbol"])) or it.get("name") or it["symbol"]
        send_alert(f"{ICONS[kind]} {nm}: {why}", f"현재가 {p:,.2f}" + (f" ({extra})" if extra else ""))
        events.append({"time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "symbol": it["symbol"], "name": nm,
                       "pct": round((p / buy - 1) * 100, 2), "buy": buy, "price": p, "kind": kind, "why": why})

    for it in items:
        sym, p = it["symbol"], prices.get(it["symbol"])
        if p is None or (it.get("alert") or {}).get("enabled") is False:
            continue
        ys = toss.yahoo_symbol(sym) if toss.configured() else sym
        try:
            if day_pct > 0:  # 일 급변동: 전일 종가 대비, 같은 날 같은 방향은 한 번만
                prev = float(yf.Ticker(ys).fast_info["previousClose"])
                ch = (p / prev - 1) * 100
                if abs(ch) >= day_pct:
                    key = f"{sym}|day|{today}|{'up' if ch > 0 else 'down'}"
                    if key not in st:
                        st[key] = 1
                        fire(it, "day", f"오늘 {ch:+.1f}% {'급등' if ch > 0 else '급락'} (전일 종가 대비)", p, f"전일 {prev:,.2f}")
            if want_sig:
                for kind, why in _signals(_closes(ys)):
                    key = f"{sym}|sig|{today}|{why}"
                    if key not in st:
                        st[key] = 1
                        fire(it, kind, why, p)
            if want_score:
                r = scoring.get(ys)
                cur = {"long": r["long"]["score"], "short": r["short"]["score"],
                       "gl": r["long"]["grade"], "gs": r["short"]["grade"]}
                base = st.get(f"{sym}|score")
                if base is None:
                    st[f"{sym}|score"] = cur
                else:
                    lines = []
                    for k, g, label in (("long", "gl", "장기"), ("short", "gs", "단기")):
                        if cur[k] is None or base.get(k) is None:
                            continue
                        if base[k] - cur[k] >= drop:
                            lines.append(f"{label} 안정성 점수 {base[k]} → {cur[k]} ({cur[g]})")
                        elif cur[g] in ("주의", "위험") and base.get(g) not in ("주의", "위험"):
                            lines.append(f"{label} 안정성 등급 {base.get(g)} → {cur[g]} ({cur[k]}점)")
                    if lines:
                        fire(it, "score", " / ".join(lines), p)
                    # 점수가 오르면 기준도 같이 올림(서서히 떨어지는 것도 잡기 위함), 알림이 나가면 새 기준으로 교체
                    new = dict(cur)
                    if not lines:
                        for k in ("long", "short"):
                            if base.get(k) is not None and cur[k] is not None:
                                new[k] = max(base[k], cur[k])
                    st[f"{sym}|score"] = new
        except Exception as e:
            print(f"[추가 알림 실패] {sym}: {e}")
    # 오래된 일별 키 정리
    st = {k: v for k, v in st.items() if "|day|" not in k and "|sig|" not in k or f"|{today}|" in k}
    STATE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    return events
