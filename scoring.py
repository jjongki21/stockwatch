"""안정성 점수 — 장기(재무 체력·수익성·가격) / 단기(추세·모멘텀·변동성) 각 0~100점.

기준은 일반적으로 쓰이는 분석 기준을 단순화한 것이며 참고용이다(투자 권유 아님).
데이터가 없는 항목은 점수 계산에서 빼고, 남은 항목의 만점 기준으로 환산한다.
"""
import json
import math
import threading
import time
from pathlib import Path

import pandas as pd
import yfinance as yf

import fundamentals

TTL = 86400  # 재무·추세는 하루 단위로 거의 안 바뀜 → 하루 저장
FILE = Path(__file__).with_name(".score_cache.json")  # 서버를 껐다 켜도 유지
_lock = threading.Lock()


def _load():
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


_cache = _load()  # {심볼: [저장시각, 결과]}


def _tier(v, tiers, higher_better=True):
    """tiers: [(기준값, 득점비율)] 좋은 쪽부터. 첫 번째로 만족하는 비율, 없으면 0."""
    for thr, frac in tiers:
        if (v >= thr) if higher_better else (v <= thr):
            return frac
    return 0.0


def _item(name, value, pts, mx, note, show=None):
    st = "good" if pts >= mx * 0.7 else "ok" if pts >= mx * 0.4 else "bad"
    return {"name": name, "value": show if show is not None else value, "points": round(pts, 1), "max": mx, "note": note, "status": st}


def _grade(score):
    return "양호" if score >= 75 else "보통" if score >= 55 else "주의" if score >= 35 else "위험"


def _finish(items):
    got = [i for i in items if i["points"] is not None]
    mx = sum(i["max"] for i in got)
    score = round(sum(i["points"] for i in got) / mx * 100) if mx else None
    return {"score": score, "grade": _grade(score) if score is not None else None, "items": items,
            "coverage": round(mx / sum(i["max"] for i in items) * 100) if items else 0}


def _na(name, mx, note):
    return {"name": name, "value": "데이터 없음", "points": None, "max": mx, "note": note, "status": "na"}


def _f(v, d=1, suf=""):
    return "-" if v is None else f"{v:,.{d}f}{suf}"


def long_term(d):
    m, q = d["metrics"], d["quarters"]
    items = []
    # 안정성
    v = m.get("debt_ratio")
    items.append(_na("부채비율", 15, "부채 ÷ 자본. 100% 이하가 안정적") if v is None else
                 _item("부채비율", v, 15 * _tier(v, [(50, 1), (100, .8), (150, .5), (200, .25)], False), 15, "낮을수록 안정적 (금융업은 원래 높음)", _f(v, 0, "%")))
    v = m.get("current_ratio")
    items.append(_na("유동비율", 10, "유동자산 ÷ 유동부채") if v is None else
                 _item("유동비율", v, 10 * _tier(v, [(200, 1), (150, .8), (100, .5)]), 10, "100% 넘어야 1년 내 갚을 빚보다 현금화 자산이 많음", _f(v, 0, "%")))
    v = m.get("icr")
    items.append(_na("이자보상비율", 5, "이자비용이 없거나 데이터 없음") if v is None else
                 _item("이자보상비율", v, 5 * _tier(v, [(500, 1), (300, .8), (100, .4)]), 5, "300% 이상(3배)이면 이자 부담 여유", _f(v, 0, "%") if v < 10000 else "10,000% 이상"))
    # 수익성
    v = m.get("roe")
    items.append(_na("ROE", 15, "자기자본이익률") if v is None else
                 _item("ROE", v, 15 * _tier(v, [(15, 1), (10, .75), (5, .45), (0, .15)]), 15, "10% 이상이면 자본을 효율적으로 굴림", _f(v, 1, "%")))
    last4 = q[-4:]
    if len(last4) == 4 and all(r["op"] is not None and r["net"] is not None for r in last4):
        n_op = sum(1 for r in last4 if r["op"] > 0)
        n_net = sum(1 for r in last4 if r["net"] > 0)
        items.append(_item("최근 4분기 흑자", n_op + n_net, 15 * (n_op + n_net) / 8, 15, "영업이익·순이익이 모두 흑자인 분기가 많을수록 좋음", f"영업 {n_op}/4 · 순이익 {n_net}/4"))
    else:
        items.append(_na("최근 4분기 흑자", 15, "분기 재무 데이터 부족"))
    if len(last4) == 4 and all(r["cfo"] is not None for r in last4):
        tot = sum(r["cfo"] for r in last4)
        pos = sum(1 for r in last4 if r["cfo"] > 0)
        items.append(_item("영업현금흐름", tot, (10 if tot > 0 else 0) * (.6 + .1 * pos) if tot > 0 else 0, 10,
                           "실제로 현금이 들어와야 함 (최근 4분기 합계 플러스)", f"{'플러스' if tot > 0 else '마이너스'} · {pos}/4분기"))
    else:
        items.append(_na("영업현금흐름", 10, "현금흐름 데이터 부족"))
    if len(q) >= 5 and q[-1]["revenue"] and q[-5]["revenue"]:
        g = (q[-1]["revenue"] / q[-5]["revenue"] - 1) * 100
        items.append(_item("매출 성장(전년 동기)", g, 10 * _tier(g, [(15, 1), (5, .75), (0, .5), (-10, .2)]), 10, "매출이 1년 전보다 늘었는지", _f(g, 1, "%")))
    else:
        items.append(_na("매출 성장(전년 동기)", 10, "5분기 이상 데이터 필요"))
    # 가격
    v = m.get("per")
    if v is None or v <= 0:
        items.append(_item("PER", None, 0, 8, "적자이거나 계산 불가 — 이익 대비 가격을 따질 수 없음", "적자/없음"))
    else:
        items.append(_item("PER", v, 8 * _tier(v, [(10, 1), (15, .85), (25, .55), (40, .25)], False), 8, "낮을수록 이익 대비 저렴 (너무 낮으면 이익 감소 신호일 수도)", _f(v, 1, "배")))
    v = m.get("pbr")
    items.append(_na("PBR", 7, "주가 ÷ 주당순자산") if v is None or v <= 0 else
                 _item("PBR", v, 7 * _tier(v, [(1, 1), (1.5, .8), (3, .5), (6, .2)], False), 7, "1배 근처면 장부가치와 비슷 (낮은 데는 이유가 있을 수 있음)", _f(v, 2, "배")))
    dv = d["dividend"]
    items.append(_item("배당", dv.get("yield"), 5 if dv.get("ttm") else 0, 5, "배당을 꾸준히 주는 회사인지",
                       f"연 {_f(dv['yield'], 2, '%')}" if dv.get("ttm") else "없음"))
    return _finish(items)


def short_term(ysym, d):
    items = []
    h = yf.Ticker(ysym).history(period="1y", interval="1d", auto_adjust=True)
    h = h.dropna(subset=["Close"]) if h is not None else pd.DataFrame()
    if len(h) < 60:
        return {"score": None, "grade": None, "items": [], "coverage": 0, "error": "가격 데이터가 부족합니다"}
    c, vol = h["Close"], h["Volume"]
    last = float(c.iloc[-1])
    ma5, ma20, ma60 = c.rolling(5).mean().iloc[-1], c.rolling(20).mean().iloc[-1], c.rolling(60).mean().iloc[-1]
    pts = (10 if last > ma20 else 0) + (10 if ma20 > ma60 else 0) + (5 if ma5 > ma20 else 0)
    items.append(_item("추세 (이동평균)", pts, pts, 25, "현재가 > 20일선, 20일선 > 60일선, 5일선 > 20일선일수록 상승 추세",
                       f"20일선 {'위' if last > ma20 else '아래'} · 60일선 {'위' if ma20 > ma60 else '아래'}"))
    r1 = (last / float(c.iloc[-22]) - 1) * 100 if len(c) > 22 else 0
    f = 1 if 0 <= r1 <= 15 else .8 if 15 < r1 <= 30 else .4 if r1 > 30 else .6 if r1 >= -5 else .2 if r1 >= -15 else 0
    items.append(_item("최근 1개월 수익률", r1, 15 * f, 15, "완만한 상승이 좋음. 급등(30%↑)은 과열, 큰 하락은 약세", _f(r1, 1, "%")))
    delta = c.diff()
    up, dn = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean(), (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rsi = float(100 - 100 / (1 + up.iloc[-1] / dn.iloc[-1])) if dn.iloc[-1] else 100.0
    f = 1 if 40 <= rsi <= 65 else .6 if 30 <= rsi < 40 or 65 < rsi <= 70 else .2
    items.append(_item("RSI(14)", rsi, 15 * f, 15, "40~65가 안정 구간. 70 초과 과열, 30 미만 투매 구간", _f(rsi, 0)))
    hi = float(c.max())
    off = (last / hi - 1) * 100
    items.append(_item("52주 고점 대비", off, 10 * _tier(off, [(-10, 1), (-20, .7), (-35, .4)]), 10, "고점에 가까울수록 강세, 많이 빠져 있으면 약세", _f(off, 1, "%")))
    vol_a = float(c.pct_change().tail(60).std() * math.sqrt(252) * 100)
    items.append(_item("변동성 (연환산)", vol_a, 15 * _tier(vol_a, [(25, 1), (35, .8), (50, .5), (70, .25)], False), 15, "최근 60일 등락 폭. 작을수록 흔들림이 적음", _f(vol_a, 0, "%")))
    v5, v20 = float(vol.tail(5).mean()), float(vol.tail(20).mean())
    ok = v20 > 0 and v5 >= v20 * 0.9 and last >= float(c.iloc[-6])
    items.append(_item("거래량 흐름", v5 / v20 if v20 else None, 5 if ok else 2 if v20 and v5 >= v20 * .9 else 0, 5, "최근 5일 거래량이 20일 평균 이상이면서 가격이 오를 때 좋음",
                       f"20일 평균의 {_f(v5 / v20 * 100, 0, '%')}" if v20 else "-"))
    a = d["analyst"]
    tg, cur = a["target"].get("mean"), a["target"].get("current") or last
    op = a.get("opinions") or []
    if tg and cur and sum(op):
        upside = (tg / cur - 1) * 100
        buy = (op[0] + op[1]) / sum(op) * 100
        pts = 8 * _tier(upside, [(20, 1), (10, .75), (0, .4)]) + 7 * _tier(buy, [(70, 1), (50, .7), (30, .35)])
        items.append(_item("애널리스트 의견", upside, pts, 15, "목표주가 상승 여력 + 매수 의견 비율", f"여력 {_f(upside, 0, '%')} · 매수 {_f(buy, 0, '%')}"))
    else:
        items.append(_na("애널리스트 의견", 15, "의견 데이터 없음"))
    return _finish(items)


def get(ysym, force=False):
    """force=True 면 저장된 점수·재무 캐시를 무시하고 새로 계산한다."""
    hit = _cache.get(ysym)
    if hit and not force and time.time() - hit[0] < TTL:
        return {**hit[1], "cached_at": hit[0]}
    if force:
        fundamentals._cache.pop(ysym, None)
    d = fundamentals.get(ysym, peers=False)
    out = {"symbol": ysym, "name": d.get("name"), "long": long_term(d), "short": short_term(ysym, d)}
    if out["long"]["score"] is not None and out["short"]["score"] is not None:  # 일시적 실패는 저장하지 않음
        with _lock:
            _cache[ysym] = [time.time(), out]
            try:
                FILE.write_text(json.dumps(_cache, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
        out = {**out, "cached_at": _cache[ysym][0]}
    return out
