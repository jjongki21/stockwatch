"""한국 종목 호가(5단계)·투자자별 매매동향 — 네이버 증권 공개 조회 API (읽기 전용).

토스 Open API 에는 호가/투자자 동향이 없어서 한국 종목에 한해 네이버 증권에서 가져온다.
"""
import re
import time

import requests

_H = {"User-Agent": "Mozilla/5.0"}
_B = "https://m.stock.naver.com/api/stock/"
_cache = {}


def code_of(sym):
    c = re.sub(r"\.(KS|KQ)$", "", sym or "")
    return c if re.fullmatch(r"\d{6}", c) else None


def _get(path, ttl):
    hit = _cache.get(path)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    r = requests.get(_B + path, headers=_H, timeout=8)
    r.raise_for_status()
    j = r.json()
    _cache[path] = (time.time(), j)
    return j


def _i(s):
    try:
        return int(str(s).replace(",", "").replace("+", ""))
    except ValueError:
        return None


def orderbook(code):
    j = _get(f"{code}/askingPrice", 2)
    row = lambda x: {"price": _i(x["price"]), "qty": _i(x["count"]), "rate": x.get("rate", 0)}
    return {"prev_close": j.get("lastClosePrice"), "sell": [row(x) for x in j.get("sellInfo", [])],
            "buy": [row(x) for x in j.get("buyInfos", [])],
            "total_sell": _i(j.get("totalSell")), "total_buy": _i(j.get("totalBuy"))}


def investors(code, n=10):
    j = _get(f"{code}/trend?pageSize={n}", 60)
    out = []
    for x in j:
        d = x["bizdate"]
        out.append({"date": f"{d[:4]}-{d[4:6]}-{d[6:]}", "individual": _i(x["individualPureBuyQuant"]),
                    "foreigner": _i(x["foreignerPureBuyQuant"]), "organ": _i(x["organPureBuyQuant"]),
                    "hold_ratio": x.get("foreignerHoldRatio"), "close": _i(x["closePrice"]),
                    "change": _i(x["compareToPreviousClosePrice"]), "volume": _i(x["accumulatedTradingVolume"])})
    return out  # 최신순
