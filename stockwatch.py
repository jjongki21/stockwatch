"""사용법:
  python stockwatch.py search kr --market-cap-min 1e12 --per-max 15 --dividend-yield-min 3
  python stockwatch.py search us --per-max 20 --roe-min 15 --sort change
  python stockwatch.py add 005930 72000 --qty 10
  python stockwatch.py add AAPL 180.5 --qty 5
  python stockwatch.py list
  python stockwatch.py remove AAPL
  python stockwatch.py check          # 1회 점검
  python stockwatch.py watch          # 계속 감시 (기본 5분, ±7%)
"""
import argparse
import os
import sys
from pathlib import Path

import monitor
import screener


def load_env():
    env = Path(__file__).parent / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    load_env()
    ap = argparse.ArgumentParser(description="한국/미국 주식 검색 + ±7% 경고")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("search", help="조건 검색")
    s.add_argument("market", choices=["kr", "us"])
    for key in screener.CRITERIA:
        s.add_argument("--" + key.replace("_", "-"), type=float, dest=key)
    s.add_argument("--sort", default="market_cap", choices=list(screener.SORT))
    s.add_argument("--asc", action="store_true")
    s.add_argument("--limit", type=int, default=25)

    a = sub.add_parser("add", help="보유 종목 추가/수정")
    a.add_argument("symbol", help="AAPL 또는 005930 (한국 6자리)")
    a.add_argument("buy_price", type=float)
    a.add_argument("--qty", type=float, default=0)

    r = sub.add_parser("remove", help="보유 종목 삭제")
    r.add_argument("symbol")
    sub.add_parser("list", help="보유 종목 목록")

    for name in ("check", "watch"):
        c = sub.add_parser(name)
        c.add_argument("--threshold", type=float, default=7.0, help="경고 기준 %% (기본 7)")
        if name == "watch":
            c.add_argument("--interval", type=float, default=5, help="점검 간격(분)")

    args = ap.parse_args()
    if args.cmd == "search":
        crit = {k: getattr(args, k) for k in screener.CRITERIA if getattr(args, k) is not None}
        screener.print_rows(screener.screen(args.market, crit, args.sort, args.asc, args.limit))
    elif args.cmd == "add":
        print("추가됨:", monitor.add_holding(args.symbol, args.buy_price, args.qty))
    elif args.cmd == "remove":
        print(f"{monitor.remove_holding(args.symbol)}건 삭제")
    elif args.cmd == "list":
        for i in monitor.load_portfolio():
            print(f"{i['symbol']:<12} 매수가 {i['buy_price']:>12,.2f}  수량 {i['qty']}")
    elif args.cmd == "check":
        monitor.check_once(args.threshold)
    elif args.cmd == "watch":
        monitor.run_loop(args.threshold, args.interval)


if __name__ == "__main__":
    main()
