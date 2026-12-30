"""종목 상세 정보(기업 개요·재무·실적 전망·배당·애널리스트·동종 비교) — Yahoo Finance 기반, 읽기 전용.

토스 Open API 에는 재무/배당/컨센서스 엔드포인트가 없어서 yfinance 로 가져온다.
한국 종목은 Yahoo 가 PER·PBR·EPS 를 비워두는 경우가 많아 재무제표로 직접 계산한다.
"""
import math
import time

import pandas as pd
import yfinance as yf
from yfinance import EquityQuery as Q

_cache = {}
TTL = 86400  # 재무 정보는 하루 단위로 거의 안 바뀜


def _n(v):
    try:
        if v is None:
            return None
        f = float(v)
        return None if math.isnan(f) or math.isinf(f) else f
    except (TypeError, ValueError):
        return None


def _row(df, *names):
    """DataFrame(항목×기간)에서 첫 번째로 존재하는 항목의 시리즈(기간 오래된 순)."""
    if df is None or getattr(df, "empty", True):
        return None
    for nm in names:
        if nm in df.index:
            return df.loc[nm].sort_index()
    return None


def _quarters(inc, bal, cf, keep=8):
    cols = sorted(inc.columns)[-keep:] if inc is not None and not inc.empty else []
    get = lambda s, c: _n(s.get(c)) if s is not None else None
    rows = {k: _row(inc, *v) for k, v in {
        "revenue": ("Total Revenue", "Operating Revenue"), "cogs": ("Cost Of Revenue", "Reconciled Cost Of Revenue"),
        "gross": ("Gross Profit",), "opex": ("Operating Expense", "Total Expenses"), "op": ("Operating Income", "Total Operating Income As Reported"),
        "net": ("Net Income Common Stockholders", "Net Income"), "ebit": ("EBIT",), "interest": ("Interest Expense",)}.items()}
    rows.update({k: _row(bal, *v) for k, v in {
        "assets": ("Total Assets",), "liab": ("Total Liabilities Net Minority Interest",),
        "equity": ("Stockholders Equity", "Common Stock Equity"), "cur_assets": ("Current Assets",),
        "cur_liab": ("Current Liabilities",)}.items()})
    rows.update({k: _row(cf, *v) for k, v in {
        "cfo": ("Operating Cash Flow",), "cfi": ("Investing Cash Flow",), "cff": ("Financing Cash Flow",),
        "fcf": ("Free Cash Flow",)}.items()})
    out = []
    for c in cols:
        r = {k: get(s, c) for k, s in rows.items()}
        r["date"] = c.strftime("%Y-%m-%d")
        rev, net, op = r["revenue"], r["net"], r["op"]
        r["net_margin"] = net / rev * 100 if rev and net is not None else None
        r["op_margin"] = op / rev * 100 if rev and op is not None else None
        r["debt_ratio"] = r["liab"] / r["equity"] * 100 if r["liab"] is not None and r["equity"] else None
        r["current_ratio"] = r["cur_assets"] / r["cur_liab"] * 100 if r["cur_assets"] and r["cur_liab"] else None
        ie = abs(r["interest"]) if r["interest"] else None
        r["icr"] = r["ebit"] / ie * 100 if r["ebit"] is not None and ie else None
        out.append(r)
    for i, r in enumerate(out):  # 직전 분기 대비 성장률
        p = out[i - 1] if i else None
        for k in ("revenue", "net", "op"):
            a, b = r[k], p[k] if p else None
            r[k + "_g"] = (a - b) / abs(b) * 100 if a is not None and b else None
    return out


def _dividends(t, price):
    try:
        s = t.dividends
    except Exception:
        return {"items": [], "ttm": None, "count_12m": 0, "yield": None}
    if s is None or len(s) == 0:
        return {"items": [], "ttm": None, "count_12m": 0, "yield": None}
    s = s.sort_index()
    idx = s.index.tz_localize(None) if s.index.tz is not None else s.index
    s.index = idx
    last = idx[-1]
    ttm = s[s.index > last - pd.DateOffset(years=1)]
    items = [{"date": d.strftime("%Y-%m-%d"), "amount": _n(v)} for d, v in s[s.index > last - pd.DateOffset(years=3)].items()]
    tot = _n(ttm.sum())
    return {"items": items, "ttm": tot, "count_12m": int(len(ttm)),
            "yield": tot / price * 100 if tot and price else None}


def _targets(t, info):
    pt = {}
    try:
        pt = t.analyst_price_targets or {}
    except Exception:
        pass
    summ = []
    try:
        df = t.recommendations_summary
        if df is not None and not df.empty:
            row = df.iloc[0]  # period '0m' = 이번 달
            summ = [int(row.get(k) or 0) for k in ("strongBuy", "buy", "hold", "sell", "strongSell")]
    except Exception:
        pass
    return {"target": {k: _n(pt.get(k)) for k in ("current", "high", "low", "mean", "median")},
            "opinions": summ, "count": info.get("numberOfAnalystOpinions"), "key": info.get("recommendationKey")}


def _estimates(t):
    out = {"eps": [], "revenue": [], "history": [], "next_date": None}
    labels = {"0q": "이번 분기", "+1q": "다음 분기", "0y": "올해", "+1y": "내년"}
    for key, name in (("eps", "earnings_estimate"), ("revenue", "revenue_estimate")):
        try:
            df = getattr(t, name)
            for p, r in df.iterrows():
                out[key].append({"period": labels.get(p, p), "avg": _n(r.get("avg")), "low": _n(r.get("low")),
                                 "high": _n(r.get("high")), "year_ago": _n(r.get("yearAgoEps") if key == "eps" else r.get("yearAgoRevenue")),
                                 "growth": _n(r.get("growth")), "analysts": _n(r.get("numberOfAnalysts"))})
        except Exception:
            pass
    try:
        for d, r in t.earnings_history.sort_index().iterrows():
            out["history"].append({"date": d.strftime("%Y-%m-%d"), "actual": _n(r.get("epsActual")),
                                   "estimate": _n(r.get("epsEstimate")), "surprise": _n(r.get("surprisePercent"))})
    except Exception:
        pass
    try:
        ed = t.earnings_dates
        fut = ed[ed.index.tz_localize(None) > pd.Timestamp.now()] if ed.index.tz is not None else ed[ed.index > pd.Timestamp.now()]
        if len(fut):
            out["next_date"] = fut.index.min().strftime("%Y-%m-%d")
    except Exception:
        pass
    return out


def _peers(info, sym):
    ind, ex = info.get("industry"), info.get("exchange")
    if not ind:
        return []
    kr = sym.endswith((".KS", ".KQ"))
    try:
        q = Q("and", [Q("eq", ["industry", ind]), Q("eq", ["region", "kr" if kr else "us"]),
                      Q("is-in", ["exchange", *(["KSC", "KOE"] if kr else ["NMS", "NYQ", "ASE"])])])
        res = yf.screen(q, size=8, sortField="intradaymarketcap", sortAsc=False)
    except Exception:
        return []
    out = []
    for x in res.get("quotes", []):
        out.append({"symbol": x.get("symbol"), "name": x.get("shortName") or x.get("longName"), "price": _n(x.get("regularMarketPrice")),
                    "cap": _n(x.get("marketCap")), "per": _n(x.get("trailingPE")), "pbr": _n(x.get("priceToBook")),
                    "chg": _n(x.get("regularMarketChangePercent")), "currency": x.get("currency")})
    return out


def get(ysym, peers=True):
    """peers=False 면 동종 비교(스크리너 호출)를 건너뛴다 — 점수만 필요할 때 빠르다."""
    hit = _cache.get(ysym)
    if hit and time.time() - hit[0] < TTL:
        d = hit[1]
        if peers and d["peers"] is None:
            d["peers"] = _peers({"industry": d["profile"].get("industry")}, ysym)
        return d
    t = yf.Ticker(ysym)
    try:
        info = t.info or {}
    except Exception:
        info = {}
    price = _n(info.get("currentPrice") or info.get("regularMarketPrice"))
    if price is None:
        try:
            price = _n(t.fast_info["lastPrice"])
        except Exception:
            pass
    def df(name):
        try:
            return getattr(t, name)
        except Exception:
            return pd.DataFrame()
    inc, bal, cf = df("quarterly_income_stmt"), df("quarterly_balance_sheet"), df("quarterly_cashflow")
    q = _quarters(inc, bal, cf)
    shares = _n(info.get("sharesOutstanding"))
    # 직접 계산 지표 (Yahoo 값이 비어 있을 때 보완)
    last4 = q[-4:] if len(q) >= 4 else []
    ttm_net = sum(r["net"] for r in last4) if last4 and all(r["net"] is not None for r in last4) else None
    ttm_rev = sum(r["revenue"] for r in last4) if last4 and all(r["revenue"] is not None for r in last4) else None
    eq = q[-1]["equity"] if q else None
    eps = _n(info.get("trailingEps")) or (ttm_net / shares if ttm_net and shares else None)
    bps = _n(info.get("bookValue")) or (eq / shares if eq and shares else None)
    per = _n(info.get("trailingPE")) or (price / eps if price and eps and eps > 0 else None)
    pbr = _n(info.get("priceToBook")) or (price / bps if price and bps and bps > 0 else None)
    cap = _n(info.get("marketCap"))
    psr = _n(info.get("priceToSalesTrailing12Months")) or (cap / ttm_rev if cap and ttm_rev else None)
    roe = _n(info.get("returnOnEquity"))
    roe = roe * 100 if roe is not None else (ttm_net / eq * 100 if ttm_net and eq else None)
    div = _dividends(t, price)
    data = {
        "symbol": ysym, "name": info.get("longName") or info.get("shortName"), "currency": info.get("financialCurrency") or info.get("currency"),
        "profile": {"summary": info.get("longBusinessSummary"), "sector": info.get("sector"), "industry": info.get("industry"),
                    "website": info.get("website"), "employees": info.get("fullTimeEmployees"), "country": info.get("country"),
                    "exchange": info.get("fullExchangeName") or info.get("exchange"), "shares": shares, "market_cap": cap,
                    "city": info.get("city")},
        "metrics": {"per": per, "pbr": pbr, "psr": psr, "eps": eps, "bps": bps, "roe": roe,
                    "debt_ratio": q[-1]["debt_ratio"] if q else None, "current_ratio": q[-1]["current_ratio"] if q else None,
                    "icr": q[-1]["icr"] if q else None, "beta": _n(info.get("beta"))},
        "quarters": q, "dividend": div, "analyst": _targets(t, info), "estimates": _estimates(t), "peers": None,
    }
    _cache[ysym] = (time.time(), data)
    if peers:
        data["peers"] = _peers(info, ysym)
    return data
