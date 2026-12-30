"""판매수익(실현손익) 추정 — 평균단가법.

토스 API에는 실현손익 엔드포인트가 없어서 거래내역(BUY/SELL/입출고)으로 직접 계산한다. **추정값**이다.

* 종목·통화별로 보유 수량(qty)과 총 취득원가(cost)를 시간순으로 갱신한다.
* BUY : cost += netAmount(수수료 포함 매수금액), qty += quantity
* SELL: 손익 = netAmount(수수료·세금 차감 후 매도금액) − 평균단가 × 매도수량
* 입출고: 출고 직후 같은 종목이 입고되면(액면분할·병합 등) 출고분의 취득원가를 입고분이 이어받는다.
         이어받을 쌍이 없는 출고는 손익 없이 취득원가만 제거한다(출고/상장폐지 등).
* 해외주식은 달러 기준이며 환율 변동에 따른 원화 손익·양도세는 반영하지 않는다.
"""
from collections import defaultdict
from itertools import groupby


def _f(v):
    try:
        return float(v) if v is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def compute(rows):
    """rows: 토스 거래내역(BUY, SELL, SECURITIES_TRANSFER_IN/OUT). 반환: dict(sales, unknown_basis, ...)."""
    # API 는 최신순 → 뒤집어서 시간순. 같은 시각 안에서는 API 순서(뒤집힌 상태)를 유지(안정 정렬)
    key = lambda t: t.get("transactionTime") or t["settlementDate"]
    rows = sorted(reversed(rows), key=key)
    st = defaultdict(lambda: {"qty": 0.0, "cost": 0.0, "carry": 0.0, "carry_qty": 0.0})
    sales, unknown, disposed, zero_in, no_symbol = [], [], [], [], 0

    def apply(t, final):
        """한 건 처리. 매도 수량이 모자라고 final=False 면 False(보류)를 돌려준다."""
        typ, sym, cur = t["transactionType"], t["symbol"], t["currency"]
        s = st[(sym, cur)]
        q, net = _f(t.get("quantity")), _f(t.get("netAmount"))
        when = key(t)
        if typ == "BUY":
            s["qty"] += q
            s["cost"] += net
        elif typ == "SELL":
            if s["qty"] + 1e-9 < q or s["qty"] <= 0:
                if not final:
                    return False
                unknown.append({"symbol": sym, "currency": cur, "date": when[:10], "quantity": q, "proceeds": net})
                s["qty"] = max(0.0, s["qty"] - q)
                s["cost"] = 0.0 if s["qty"] == 0 else s["cost"]
                return True
            basis = s["cost"] / s["qty"] * q
            sales.append({"symbol": sym, "currency": cur, "date": when[:10], "month": when[:7],
                          "quantity": q, "proceeds": net, "basis": basis, "pnl": net - basis})
            s["qty"] -= q
            s["cost"] -= basis
        elif typ == "SECURITIES_TRANSFER_OUT":
            take = min(q, s["qty"])
            basis = s["cost"] / s["qty"] * take if s["qty"] > 0 else 0.0
            s["qty"] -= take
            s["cost"] -= basis
            s["carry"] += basis
            s["carry_qty"] += q
            s["carry_date"] = when[:10]
        elif typ == "SECURITIES_TRANSFER_IN":
            if s["carry"] or s["carry_qty"]:  # 액면분할/병합: 원가 승계
                s["cost"] += s["carry"]
                s["carry"] = s["carry_qty"] = 0.0
            else:
                zero_in.append({"symbol": sym, "currency": cur, "date": when[:10], "quantity": q})
            s["qty"] += q
        return True

    for _, grp in groupby(rows, key=lambda t: key(t)[:10]):  # 같은 날짜 안에서는 순서가 뒤섞일 수 있음(정산 배치 시각)
        grp = [t for t in grp if not t.get("isCancellation")]  # 주식 취소 거래는 이력에 없음
        no_symbol += sum(1 for t in grp if not t.get("symbol"))
        grp = [t for t in grp if t.get("symbol")]
        grp.sort(key=lambda t: 0 if t["transactionType"] == "SECURITIES_TRANSFER_OUT" else 1)  # 출고 → 입고 순
        deferred = [t for t in grp if not apply(t, False)]  # 같은 날 구매가 뒤에 있는 매도는 보류
        for t in deferred:
            apply(t, True)
    # 승계되지 못한 출고(원가만 제거)
    for (sym, cur), s in st.items():
        if s["carry_qty"] > 0:
            disposed.append({"symbol": sym, "currency": cur, "date": s.get("carry_date"),
                             "quantity": s["carry_qty"], "basis": s["carry"]})
    positions = [{"symbol": k[0], "currency": k[1], "quantity": v["qty"], "cost": v["cost"]}
                 for k, v in st.items() if v["qty"] > 1e-6]
    return {"sales": sales, "unknown_basis": unknown, "disposed": disposed, "zero_cost_in": zero_in,
            "positions": positions, "no_symbol": no_symbol}
