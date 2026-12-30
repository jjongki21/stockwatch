"""보유 종목 ±N% 감시. portfolio.json 의 매수가 기준."""
import json
import time
from datetime import datetime
from pathlib import Path

import yfinance as yf

import toss
from notifier import send_alert

BASE = Path(__file__).parent
PORTFOLIO = BASE / "portfolio.json"
STATE = BASE / "alert_state.json"   # 중복 알림 방지


def load_portfolio():
    if not PORTFOLIO.exists():
        return []
    return json.loads(PORTFOLIO.read_text(encoding="utf-8"))


def save_portfolio(items):
    PORTFOLIO.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def normalize_symbol(sym: str) -> str:
    """토스 연결 시: 토스 심볼(005930, AAPL)로 통일하고 존재 여부 확인.
    미연결 시: 6자리 숫자면 .KS/.KQ 를 Yahoo 로 확인."""
    sym = sym.strip().upper()
    if toss.available():
        c = toss.canon(sym)
        try:
            if c not in toss.prices([c]):
                raise ValueError(f"종목 {c}을(를) 토스증권에서 찾을 수 없습니다")
            return c
        except toss.TossError:
            pass  # 토스 장애 → 아래 기존 방식
    if sym.isdigit() and len(sym) == 6:
        for suffix in (".KS", ".KQ"):
            if yf.Ticker(sym + suffix).fast_info.get("lastPrice"):
                return sym + suffix
        raise ValueError(f"한국 종목 {sym}을(를) 찾을 수 없습니다")
    return sym


def add_holding(symbol, buy_price, qty=0.0):
    sym = normalize_symbol(symbol)
    old = next((i for i in load_portfolio() if toss.canon(i["symbol"]) == toss.canon(sym)), None)
    items = [i for i in load_portfolio() if toss.canon(i["symbol"]) != toss.canon(sym)]
    new = {"symbol": sym, "buy_price": float(buy_price), "qty": float(qty), "source": "manual"}
    if old and old.get("alert"):
        new["alert"] = old["alert"]
    items.append(new)
    save_portfolio(items)
    return sym


def remove_holding(symbol):
    c = toss.canon(symbol)
    items = load_portfolio()
    left = [i for i in items if toss.canon(i["symbol"]) != c]
    save_portfolio(left)
    return len(items) - len(left)


def sync_from_toss(account_seq=None):
    """토스증권 보유종목(평균매수가·수량)을 portfolio.json 에 반영. 수동 등록 종목은 유지."""
    accts = toss.accounts()
    if not accts:
        raise ValueError("토스 계좌가 없습니다")
    seq = account_seq or accts[0]["accountSeq"]
    ov = toss.holdings(seq)
    prev = {toss.canon(i["symbol"]): i.get("alert") for i in load_portfolio() if i.get("alert")}
    synced = []
    for it in ov.get("items", []):
        qty = float(it.get("quantity") or 0)
        if qty <= 0:
            continue
        synced.append({"symbol": it["symbol"], "name": it.get("name"), "currency": it.get("currency"),
                       "buy_price": float(it["averagePurchasePrice"]), "qty": qty, "source": "toss",
                       **({"alert": prev[it["symbol"]]} if it["symbol"] in prev else {})})
    keep = [i for i in load_portfolio()
            if i.get("source") != "toss" and toss.canon(i["symbol"]) not in {s["symbol"] for s in synced}]
    save_portfolio(keep + synced)
    return {"synced": len(synced), "kept_manual": len(keep), "account": seq}


def get_prices(symbols):
    """{입력심볼: 현재가}. 토스 우선, 실패/누락분은 Yahoo 로 대체."""
    prices = {}
    if toss.available():
        try:
            tp = toss.prices(symbols)
            for s in symbols:
                it = tp.get(toss.canon(s))
                if it and it.get("lastPrice") is not None:
                    prices[s] = float(it["lastPrice"])
        except toss.TossError as e:
            print(f"[토스 시세 실패 → Yahoo 대체] {e}")
    for s in symbols:
        if s in prices:
            continue
        try:
            prices[s] = float(yf.Ticker(toss.yahoo_symbol(s)).fast_info["lastPrice"])
        except Exception as e:
            print(f"[시세 실패] {s}: {e}")
    return prices


def load_state():
    try:
        return json.loads(STATE.read_text()) if STATE.exists() else {}
    except ValueError:  # 깨진 파일 때문에 알림이 계속 실패하지 않게 새로 시작
        return {}


ALERT_KEYS = ("enabled", "up", "down", "target", "stop")
ICONS = {"up": "📈", "down": "📉", "target": "🎯", "stop": "🛑"}


def _num(v):
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def levels(it, default_th=7.0):
    """종목별 알림 규칙(비어 있으면 전체 기준 사용)."""
    a = it.get("alert") or {}
    # default_th: 숫자 하나(상승·하락 같음) 또는 (익절 %, 손절 %)
    up_th, down_th = default_th if isinstance(default_th, (tuple, list)) else (default_th, default_th)
    return {"enabled": a.get("enabled", True) is not False,
            "up": _num(a.get("up")) or up_th, "down": _num(a.get("down")) or down_th,
            "target": _num(a.get("target")), "stop": _num(a.get("stop")),
            "custom": any(_num(a.get(k)) for k in ("up", "down", "target", "stop")) or a.get("enabled") is False}


def _hits(it, price, default_th):
    lv = levels(it, default_th)
    if not lv["enabled"]:
        return []
    pct = (price / it["buy_price"] - 1) * 100
    out = []
    if pct >= lv["up"]:
        out.append(("up", f"매수가 대비 +{lv['up']:g}% 이상 상승"))
    if pct <= -lv["down"]:
        out.append(("down", f"매수가 대비 -{lv['down']:g}% 이상 하락"))
    if lv["target"] and price >= lv["target"]:
        out.append(("target", f"목표가 {lv['target']:,g} 도달"))
    if lv["stop"] and price <= lv["stop"]:
        out.append(("stop", f"손절가 {lv['stop']:,g} 이탈"))
    return out


def set_alert(symbol, alert):
    """종목별 알림 규칙 저장. 모두 기본값이면 규칙 삭제."""
    c = toss.canon(symbol)
    items = load_portfolio()
    hit = False
    for it in items:
        if toss.canon(it["symbol"]) == c:
            rule = {"enabled": bool(alert.get("enabled", True))}
            for k in ("up", "down", "target", "stop"):
                v = _num(alert.get(k))
                if v is not None and v > 0:
                    rule[k] = v
            if rule == {"enabled": True}:
                it.pop("alert", None)
            else:
                it["alert"] = rule
            hit = True
    if not hit:
        raise ValueError("보유 목록에 없는 종목입니다")
    save_portfolio(items)


def _kname(it, nm=None):
    """토스 종목명(한글) 우선, 없으면 저장된 이름."""
    try:
        nm = nm if nm is not None else toss.name_map()
        return nm.get(toss.canon(it["symbol"])) or it.get("name")
    except Exception:
        return it.get("name")


def snapshot(threshold=7.0):
    """현재 보유 종목 현황 (웹 표시용)."""
    items = load_portfolio()
    prices = get_prices([i["symbol"] for i in items])
    rows = []
    nm = toss.name_map() if toss.configured() else {}
    for it in items:
        p = prices.get(it["symbol"])
        pct = None if p is None else (p / it["buy_price"] - 1) * 100
        rows.append({**it, "name": _kname(it, nm), "source": it.get("source", "manual"),
                     "price": p, "pct": pct, "levels": levels(it, threshold),
                     "pnl": None if p is None or not it.get("qty") else (p - it["buy_price"]) * it["qty"],
                     "hit": p is not None and bool(_hits(it, p, threshold))})
    return rows


def check_once(threshold=7.0, realert_step=1.0, extra=None):
    """한 번 점검. 종목별 규칙(상승/하락 %, 목표가, 손절가)에 따라 알림.
    ±% 알림은 같은 방향으로 realert_step%p 더 움직여야 재알림, 목표가/손절가는 조건이 풀렸다 다시 닿을 때만 재알림."""
    items = load_portfolio()
    if not items:
        print("portfolio.json이 비었습니다. `add`로 보유 종목을 추가하세요.")
        return []
    prices = get_prices([i["symbol"] for i in items])
    state = load_state()
    new_state, events = {}, []
    print(f"--- {datetime.now():%Y-%m-%d %H:%M:%S} 점검 (기본 기준 {threshold}%) ---")
    for it in items:
        sym, buy = it["symbol"], it["buy_price"]
        p = prices.get(sym)
        if p is None:  # 시세를 못 받으면 이전 상태 유지
            new_state.update({k: v for k, v in state.items() if k.startswith(sym + "|")})
            continue
        pct = (p / buy - 1) * 100
        print(f"{sym:<12} 매수 {buy:>12,.2f}  현재 {p:>12,.2f}  {pct:+6.2f}%")
        for kind, why in _hits(it, p, threshold):
            key = f"{sym}|{kind}"
            last = state.get(key)
            fire = last is None or (kind in ("up", "down") and abs(pct) >= abs(last) + realert_step)
            new_state[key] = pct if fire else last
            if not fire:
                continue
            name = _kname(it) or sym
            send_alert(f"{ICONS[kind]} {name}: {why}",
                       f"매수가 {buy:,.2f} → 현재가 {p:,.2f} ({pct:+.2f}%)"
                       + (f"\n평가손익 {(p-buy)*it['qty']:+,.2f}" if it.get("qty") else ""))
            events.append({"time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "symbol": sym,
                           "name": _kname(it) or it.get("name"), "pct": round(pct, 2), "buy": buy, "price": p,
                           "kind": kind, "why": why})
    STATE.write_text(json.dumps(new_state))
    if extra:  # 일 급변동 / 매수·매도 신호 / 안정성 점수 급락
        try:
            import extra_alerts
            events += extra_alerts.check(items, prices, toss.name_map() if toss.configured() else {}, extra)
        except Exception as e:
            print(f"[추가 알림 오류] {e}")
    return events


def run_loop(threshold=7.0, interval_min=5):
    print(f"감시 시작: {interval_min}분 간격, ±{threshold}%  (Ctrl+C 종료)")
    while True:
        try:
            check_once(threshold)
        except Exception as e:
            print(f"[오류] {e}")
        time.sleep(interval_min * 60)
