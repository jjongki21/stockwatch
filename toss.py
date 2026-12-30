"""토스증권 Open API 클라이언트 — 읽기 전용.

* 주문/취소/정정 등 거래 API는 의도적으로 구현하지 않았습니다 (GET 요청만 보냅니다).
* 인증 정보는 .env 의 TOSS_CLIENT_ID / TOSS_CLIENT_SECRET 에서만 읽습니다.
* 클라이언트당 유효 토큰은 1개라서(재발급 시 이전 토큰 즉시 무효) 토큰을 파일에 캐시해 재사용합니다.
* 문서: https://developers.tossinvest.com/docs
"""
import json
import os
import random
import threading
import time
from datetime import date
from pathlib import Path

import requests

BASE = "https://openapi.tossinvest.com"
DIR = Path(__file__).parent
TOKEN_FILE = DIR / ".toss_token.json"
STOCKS_FILE = DIR / ".toss_stocks.json"
MARKETS = ["KOSPI", "KOSDAQ", "NASDAQ", "NYSE", "AMEX"]

_lock = threading.Lock()
_tok = {"token": None, "exp": 0.0, "cid": None}
_stocks = {"date": None, "items": []}
_down_until = 0.0  # 연결 실패/IP 차단 시 잠시 호출을 건너뜀(대체 데이터 사용)


class TossError(Exception):
    def __init__(self, msg, status=None, code=None):
        super().__init__(msg)
        self.status, self.code = status, code


def configured() -> bool:
    return bool(os.getenv("TOSS_CLIENT_ID") and os.getenv("TOSS_CLIENT_SECRET"))


def available() -> bool:
    return configured() and time.time() >= _down_until


def _mark_down(sec=60):
    global _down_until
    _down_until = time.time() + sec


def canon(sym: str) -> str:
    """Yahoo식(005930.KS) → 토스식(005930)."""
    s = sym.strip().upper()
    for suf in (".KS", ".KQ"):
        if s.endswith(suf):
            return s[: -len(suf)]
    return s


def _err(r) -> TossError:
    try:
        j = r.json()
    except Exception:
        return TossError(f"HTTP {r.status_code}", r.status_code)
    e = j.get("error")
    if isinstance(e, dict):
        return TossError(f"{e.get('code')}: {e.get('message')}", r.status_code, e.get("code"))
    return TossError(f"{e}: {j.get('error_description', '')}".strip(": "), r.status_code, str(e))


# ---------------------------------------------------------------- 토큰
def get_token(force=False) -> str:
    cid = os.getenv("TOSS_CLIENT_ID", "").strip()
    secret = os.getenv("TOSS_CLIENT_SECRET", "").strip()
    if not cid or not secret:
        raise TossError("TOSS_CLIENT_ID / TOSS_CLIENT_SECRET 이 .env 에 없습니다")
    with _lock:
        now = time.time()
        if not force:
            if _tok["token"] and _tok["cid"] == cid and _tok["exp"] > now + 60:
                return _tok["token"]
            if TOKEN_FILE.exists():
                try:
                    d = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
                    if d.get("cid") == cid and d["exp"] > now + 60:
                        _tok.update(token=d["token"], exp=d["exp"], cid=cid)
                        return d["token"]
                except Exception:
                    pass
        r = requests.post(f"{BASE}/oauth2/token", timeout=10, headers={"Accept": "application/json"},
                          data={"grant_type": "client_credentials", "client_id": cid, "client_secret": secret})
        if r.status_code != 200:
            raise _err(r)
        j = r.json()
        exp = time.time() + int(j.get("expires_in", 3600))
        _tok.update(token=j["access_token"], exp=exp, cid=cid)
        TOKEN_FILE.write_text(json.dumps({"cid": cid, "token": j["access_token"], "exp": exp}), encoding="utf-8")
        return j["access_token"]


def _get(path, params=None, account=None):
    """GET 전용. 429는 Retry-After 만큼 쉬고 재시도, 401은 토큰 1회 재발급."""
    headers = {"Accept": "application/json"}
    if account is not None:
        headers["X-Tossinvest-Account"] = str(account)
    refreshed = False
    for attempt in range(5):
        try:
            headers["Authorization"] = f"Bearer {get_token()}"
            r = requests.get(BASE + path, params=params, headers=headers, timeout=15)
        except requests.RequestException:
            _mark_down()
            raise TossError("토스 API에 연결할 수 없습니다")
        if r.status_code == 429:
            time.sleep(float(r.headers.get("Retry-After", 1)) + random.random() * 0.3)
            continue
        if r.status_code == 401 and not refreshed:
            refreshed = True
            get_token(force=True)
            continue
        break
    if not r.ok:
        e = _err(r)
        if r.status_code in (403, 500):
            _mark_down()
        raise e
    return r.json().get("result")


# ---------------------------------------------------------------- 시세
def prices(symbols) -> dict:
    """{토스심볼: {symbol,lastPrice,currency,timestamp}}"""
    syms = list(dict.fromkeys(canon(s) for s in symbols))
    out = {}
    for i in range(0, len(syms), 200):
        for it in _get("/api/v1/prices", {"symbols": ",".join(syms[i:i + 200])}) or []:
            out[it["symbol"]] = it
    return out


def candles(symbol, interval="1d", total=200, max_pages=40):
    """오래된 순 리스트. interval: '1m' | '1d'. 200개씩 페이지로 이어 받음."""
    out, before = [], None
    for _ in range(max_pages):
        params = {"symbol": canon(symbol), "interval": interval,
                  "count": min(200, max(1, total - len(out)))}
        if before:
            params["before"] = before
        res = _get("/api/v1/candles", params) or {}
        got = res.get("candles") or []
        out.extend(got)
        before = res.get("nextBefore")
        if not before or not got or len(out) >= total:
            break
    out.reverse()
    return out


# ---------------------------------------------------------------- 계좌 (읽기)
def accounts():
    return _get("/api/v1/accounts") or []


def holdings(account_seq):
    return _get("/api/v1/holdings", account=account_seq) or {}


def buying_power(account_seq, currency="KRW"):
    return _get("/api/v1/buying-power", {"currency": currency}, account=account_seq)


def exchange_rate(base="USD", quote="KRW"):
    return _get("/api/v1/exchange-rate", {"baseCurrency": base, "quoteCurrency": quote})


def _clean(d):
    return {k: v for k, v in d.items() if v not in (None, "")}


def orders(account_seq, status="CLOSED", frm=None, to=None, symbol=None, limit=20, cursor=None):
    """status: OPEN(미체결, 한 번에 전부) | CLOSED(종료 주문, 페이지)"""
    return _get("/api/v1/orders", _clean({"status": status, "from": frm, "to": to, "symbol": symbol,
                                          "limit": limit, "cursor": cursor}), account=account_seq) or {}


def conditional_orders(account_seq, status="OPEN", symbol=None, limit=20, cursor=None):
    return _get("/api/v1/conditional-orders", _clean({"status": status, "symbol": symbol, "limit": limit,
                                                      "cursor": cursor}), account=account_seq) or {}


def transactions(account_seq, types=None, frm=None, to=None, limit=20, cursor=None):
    """types: 'BUY,SELL' 처럼 쉼표 구분. 가능한 값: BUY SELL SECURITIES_TRANSFER_IN/OUT DEPOSIT WITHDRAWAL
    EXCHANGE_IN/OUT DIVIDEND INTEREST FEE"""
    return _get("/api/v1/transactions", _clean({"transactionTypes": types, "from": frm, "to": to,
                                                "limit": limit, "cursor": cursor}), account=account_seq) or {}


def name_map():
    """{심볼: 종목명} (전체 종목 목록 캐시 이용)"""
    try:
        return {it["symbol"]: it["name"] for it in _load_stocks()}
    except Exception:
        return {}


# ---------------------------------------------------------------- 종목 검색 (전체 목록을 하루 1회 캐시)
def _load_stocks():
    today = date.today().isoformat()
    if _stocks["date"] == today:
        return _stocks["items"]
    if STOCKS_FILE.exists():
        try:
            d = json.loads(STOCKS_FILE.read_text(encoding="utf-8"))
            if d.get("date") == today:
                _stocks.update(d)
                return d["items"]
        except Exception:
            pass
    items = []
    for m in MARKETS:  # STOCK_ALL 한도 1회/초
        for it in _get("/api/v1/stocks/all", {"market": m}) or []:
            items.append({"symbol": it["symbol"], "name": it.get("name"), "market": m,
                          "type": it.get("securityType")})
        time.sleep(1.1)
    _stocks.update(date=today, items=items)
    STOCKS_FILE.write_text(json.dumps(_stocks, ensure_ascii=False), encoding="utf-8")
    return items


def search(q, limit=12):
    q = q.strip().lower()
    if not q:
        return []
    scored = []
    for it in _load_stocks():
        name, sym = (it["name"] or "").lower(), it["symbol"].lower()
        if sym == q or name == q:
            s = 0
        elif name.startswith(q) or sym.startswith(q):
            s = 1
        elif q in name:
            s = 2
        else:
            continue
        scored.append((s, 0 if it["type"] == "STOCK" else 1, len(name), it))
    scored.sort(key=lambda t: t[:3])
    return [t[3] for t in scored[:limit]]


def market_of(symbol):
    sym = canon(symbol)
    for it in _load_stocks():
        if it["symbol"] == sym:
            return it["market"]
    return None


def yahoo_symbol(symbol):
    """토스 심볼 → Yahoo 심볼 (한국 종목은 .KS/.KQ 필요). 토스 실패 시 대체 조회용."""
    s = canon(symbol)
    if len(s) == 6 and s[0].isdigit():
        try:
            m = market_of(s)
        except Exception:
            m = None
        return s + (".KQ" if m == "KOSDAQ" else ".KS")
    return s.replace(".", "-")  # 미국 클래스주: BRK.B → BRK-B (Yahoo 표기)


def status():
    """UI 표시용 연결 상태. 비밀값은 절대 포함하지 않음."""
    if not configured():
        return {"configured": False, "ok": False, "message": ".env 에 토스 키가 없습니다"}
    try:
        accts = accounts()
        return {"configured": True, "ok": True,
                "accounts": [{"seq": a["accountSeq"], "no": a.get("accountNo"), "type": a.get("accountType")}
                             for a in accts]}
    except TossError as e:
        return {"configured": True, "ok": False, "message": str(e), "code": e.code}
    except requests.RequestException as e:
        return {"configured": True, "ok": False, "message": f"네트워크 오류: {e.__class__.__name__}"}
