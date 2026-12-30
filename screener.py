"""조건 검색: 한국(KOSPI/KOSDAQ) / 미국 주식. Yahoo Finance 스크리너 사용."""
import yfinance as yf
from yfinance import EquityQuery as Q

REGION = {"kr": "kr", "us": "us"}
# OTC/핑크시트 제외: 주요 거래소만
EXCHANGES = {"kr": ["KSC", "KOE"], "us": ["NMS", "NYQ", "ASE"]}

# 조건 키 -> (Yahoo 필드, 연산자)
CRITERIA = {
    "market_cap_min":  ("intradaymarketcap", "gt"),
    "market_cap_max":  ("intradaymarketcap", "lt"),
    "per_min":         ("peratio.lasttwelvemonths", "gt"),
    "per_max":         ("peratio.lasttwelvemonths", "lt"),
    "pbr_max":         ("pricebookratio.quarterly", "lt"),
    "roe_min":         ("returnonequity.lasttwelvemonths", "gt"),   # %
    "price_min":       ("intradayprice", "gt"),
    "price_max":       ("intradayprice", "lt"),
    "volume_min":      ("avgdailyvol3m", "gt"),
    "change_1d_min":   ("percentchange", "gt"),                      # 오늘 등락률 %
    "change_1d_max":   ("percentchange", "lt"),
    "change_52w_min":  ("fiftytwowkpercentchange", "gt"),
    "change_52w_max":  ("fiftytwowkpercentchange", "lt"),
    "dividend_yield_min": ("forward_dividend_yield", "gt"),          # %
}

SORT = {"market_cap": "intradaymarketcap", "change": "percentchange",
        "volume": "dayvolume", "per": "peratio.lasttwelvemonths"}


def screen(market: str, criteria: dict, sort_by="market_cap", ascending=False, limit=25):
    market = market.lower()
    if market not in REGION:
        raise ValueError("market은 'kr' 또는 'us'")
    conds = [Q("eq", ["region", REGION[market]]),
             Q("is-in", ["exchange", *EXCHANGES[market]])]
    for key, val in criteria.items():
        if key not in CRITERIA:
            raise ValueError(f"알 수 없는 조건: {key} (가능: {', '.join(CRITERIA)})")
        field, op = CRITERIA[key]
        conds.append(Q(op, [field, val]))
    res = yf.screen(Q("and", conds), size=min(limit, 250),
                    sortField=SORT.get(sort_by, "intradaymarketcap"), sortAsc=ascending)
    rows = []
    for x in res.get("quotes", []):
        rows.append({
            "symbol": x.get("symbol"),
            "name": x.get("shortName") or x.get("longName"),
            "price": x.get("regularMarketPrice"),
            "currency": x.get("currency"),
            "chg_1d%": x.get("regularMarketChangePercent"),
            "chg_52w%": x.get("fiftyTwoWeekChangePercent"),
            "market_cap": x.get("marketCap"),
            "per": x.get("trailingPE"),
            "div_yield%": x.get("dividendYield"),
        })
    return rows


def print_rows(rows):
    if not rows:
        print("조건에 맞는 종목이 없습니다.")
        return
    f = lambda v, d=2: "-" if v is None else f"{v:,.{d}f}"
    print(f"{'코드':<12}{'이름':<20}{'현재가':>14}{'1일%':>8}{'52주%':>9}{'PER':>8}{'배당%':>7}")
    for r in rows:
        print(f"{r['symbol']:<12}{(r['name'] or '')[:18]:<20}"
              f"{f(r['price']):>14}{f(r['chg_1d%']):>8}{f(r['chg_52w%']):>9}"
              f"{f(r['per'],1):>8}{f(r['div_yield%']):>7}")
