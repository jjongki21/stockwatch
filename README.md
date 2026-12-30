# StockWatch — 한국/미국 주식 검색 + ±7% 경고

```
pip install -r requirements.txt
python stockwatch.py search kr --market-cap-min 1e12 --per-max 15 --dividend-yield-min 3
python stockwatch.py search us --per-max 20 --roe-min 15 --change-52w-min 10
python stockwatch.py add 005930 72000 --qty 10     # 한국: 6자리 코드
python stockwatch.py add AAPL 180.5 --qty 5        # 미국: 티커
python stockwatch.py watch                         # 5분마다 ±7% 감시
```
- 조건: market-cap, per, pbr, roe, price, volume, change-1d, change-52w, dividend-yield (min/max)
- 알림: 콘솔 + Windows 토스트 + 텔레그램(.env 설정 시)
- 같은 방향 경고는 1%p 더 움직일 때만 재알림, 기준 안으로 돌아오면 초기화
- 데이터: Yahoo Finance (약 15~20분 지연 가능). 투자 조언이 아닙니다.

## 웹에서 보기

https://jjongki21.github.io/stockwatch/ — 집 PC가 토스·시세를 조회해 Supabase 에 올리고, 화면은 로그인한 허용 계정만 읽습니다. PC의 `.env` 에 `SUPABASE_EMAIL`, `SUPABASE_PASSWORD` 를 넣으면 올리기 시작합니다. 화면을 고치면 `python tools/build_web.py` 를 실행해 `docs/` 를 다시 만듭니다.

## 설치와 실행 (Windows)

1. [Code] → Download ZIP 으로 받아 압축을 풉니다.
2. `StockWatch 시작.bat` 을 더블클릭합니다. 처음에는 파이썬과 패키지를 내려받습니다.
3. 새 버전은 `StockWatch 업데이트.bat`, 종료는 `StockWatch 종료.bat`.

자세한 순서는 `처음 설치 안내.txt` 를 보세요.

## 웹 UI
```
python app.py      # http://127.0.0.1:5000
```
탭: 조건 검색 / 종목 찾기(한글 이름·티커) / 내 보유종목(±기준 경고, 자동 감시, 경고 기록).
서버가 켜져 있는 동안 백그라운드에서 감시하며 웹 토스트·브라우저 알림·Windows 토스트·텔레그램으로 알립니다.

## 토스증권 API 연동 (읽기 전용)
- `.env` 에 `TOSS_CLIENT_ID`, `TOSS_CLIENT_SECRET` 저장 (`.gitignore` 로 제외됨, 절대 공유/커밋 금지)
- `toss.py`: 토큰(캐시) / 현재가 / 일·분 캔들 / 종목 검색 / 계좌·보유종목 조회. **주문 API는 구현하지 않았습니다.**
- 현재가·차트·검색·±7% 경고 시세는 토스 우선, 실패하거나 지원하지 않는 구간(60분 이상 분봉)은 Yahoo로 대체
- 조건 검색(스크리너)은 토스에 해당 API가 없어 Yahoo 사용
- 보유종목: 화면의 "토스에서 가져오기" 또는 "토스 자동 동기화"(점검 때마다 평균매수가·수량 갱신)
- 토스 허용 IP 등록 필요 (WTS 설정 > Open API > 허용 IP 관리)

## 내 계좌 탭 (토스 · 조회 전용)
- **자산**: 총 주문 가능 금액(원화+달러 환산), 총 투자금액, 평가금액, 평가손익, 오늘 손익
- **거래내역**: 원화/달러 · 전체/거래/환전/입출금/입출고/배당금/이자·수수료 · 기간 · 더 보기
- **주문내역**: 종료 주문 / 미체결 / 조건주문, 국내·해외 필터
- **수익분석**: 연도별 월 단위 판매수익(추정, 평균단가법) + 받은 배당금 + 이자, 종목별 판매수익. 토스 API에 실현손익이 없어 거래내역으로 직접 계산(`pnl.py`)하며 토스앱 수치와 다를 수 있음. 예상 배당금은 API 미제공
- 화면은 다크 테마입니다.
