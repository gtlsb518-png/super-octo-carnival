# OKX 선물 자동매매 봇 (15분봉)

바이낸스 봇(저장소 맨 위 폴더)과 **같은 전략·같은 화면**을 OKX USDT 무기한(SWAP)에서 돌리는 버전입니다.
매매 판단 코드(UT Bot + EMA34/55, 스위칭, 익절, 1회매매, 강제청산 후 대기, 통계, 엑셀, 텔레그램)는 바이낸스 버전 그대로이고,
**거래소와 통신하는 부분만 OKX 용으로 새로 만들었습니다** (`5_gui.py` 의 `OKXAPI`, 웹소켓 `KlineFeed`·`UserFeed`).

## 실행

```bash
cd okx
python 9_main.py
```

바이낸스 봇과 **다른 폴더**에서 돌므로 `settings.json`·`bot_stats.json`·`trade_history.xlsx` 등이 서로 섞이지 않습니다.

## 처음 설정 (OKX 쪽)

1. **계정 모드**: OKX → 거래 설정 → 계정 모드를 **현물·선물(Spot and futures)** 이상으로 (간편 모드는 선물 불가)
2. **포지션 모드**: 단방향(One-way) 추천. 양방향(Long/Short)도 동작합니다
3. **API 키** (키가 3개: API Key · Secret Key · **Passphrase**)
   - 모의거래: OKX 웹 우측 상단 **모의거래(Demo Trading)** 로 전환 → 개인 센터 → 모의거래 API → 키 만들기
   - 실거래: 개인 센터 → API → 키 만들기 — 권한 **읽기 + 거래** (출금은 절대 켜지 말 것)
4. `1_config.py` 에 넣기 (또는 화면의 🔑 API 키 버튼)

```python
TESTNET = True                 # True = 모의거래, False = 실거래
TESTNET_API_KEY = "..."
TESTNET_API_SECRET = "..."
TESTNET_PASSPHRASE = "..."
```

## 기본 설정 (`1_config.py`)

| 항목 | 값 | 비고 |
|---|---|---|
| `TIMEFRAME` | **"15m"** | 매매 봉 (신호·스위칭) |
| `ADX_TIMEFRAME` | "1h" | TP 1.5%/1.2% 고르는 ADX 만 1시간봉 (15분봉 ADX 는 흔들림). 15분봉으로 하려면 "15m" |
| `LEVERAGE` | 3 | 격리 |
| `UT_KEY` / `UT_ATR` | 15 / 5 | 바이낸스 버전과 같음 |
| `FEE_RATE` | 0.0005 | OKX 테이커 기본 0.05% (실제 체결에서 배운 값이 있으면 그걸 씀) |

## 시간봉 · 코인 고르기

- **시간봉**: 1분 · 3분 · 5분 · 15분 · 30분 · 1시간 · 2시간 · 4시간 · 6시간 · 12시간 · 일봉 전부 (`1_config.py` 의 `TIMEFRAME`, 또는 ➕ 코인 추가 창)
  - 모든 시간봉을 OKX 실제 차트로 499봉씩 받아 빈칸 없이 오는 것 확인
- **코인**: ➕ 코인 추가 창에서 OKX USDT 무기한 **전부** (실거래 543개 / 모의거래 158개, 코인 → 주식 → 원자재 순). 글자를 치면 걸러짐
  - 고르면 바로 **실제 진입 가능 여부**를 보여줌: 수량 단위 · 최소 수량 · 호가 · 최대 레버리지 · 실제 들어갈 수량 · 최소 진입금
  - 진입이 안 되는 금액·레버리지면 추가를 막음
- 시장가 1회 최대 수량(maxMktSz)을 넘는 큰 주문은 자동으로 나눠서 주문
- 전 코인 소수점 점검 결과: [코인_소수점_점검.md](코인_소수점_점검.md)

## 바이낸스와 다른 점 (코드가 알아서 처리)

| | 바이낸스 | OKX |
|---|---|---|
| 심볼 | BTCUSDT | BTC-USDT-SWAP (봇 안에서는 그대로 BTC/USDT) |
| 주문 수량 | 코인 개수 | **계약 수** (BTC 1계약 = 0.01 BTC, ETH 0.1, DOGE 1000 …). 봇이 코인 수량을 계약 수로 바꿔 주문 |
| 키 | 키 + 시크릿 | 키 + 시크릿 + **패스프레이즈** |
| 모의 | testnet.binancefuture.com | 같은 주소 + 헤더 `x-simulated-trading: 1` |
| 격리 설정 | 코인마다 한 번 | 주문마다 `tdMode=isolated` |
| 거래소 TP | algoOrder TAKE_PROFIT_MARKET | `order-algo` conditional, `closeFraction=1` (전량) |
| 강제청산 판별 | clientOrderId `autoclose-` | 주문 category `full_liquidation`/`partial_liquidation`/`adl` + 포지션 기록 type 3·4·5 |
| 봇 TP 판별 | 주문 type | 알고 주문으로 생긴 주문 (algoId / source 6·7·13) |
| 체결 기록 | userTrades (6개월) | fills(3일) + fills-history(3개월), 화면·엑셀엔 바이낸스와 같은 칸으로 |
| 펀딩비 | income FUNDING_FEE | 계좌 기록 bills type 8 |
| 차트 | 항상 실거래 시세 | 항상 실거래 시세 (모의거래여도) |

- **안전장치**: OKX 상품 정보(계약 크기)를 못 받으면 주문하지 않습니다 (잘못 계산하면 수량이 100배가 될 수 있어서). 30초마다 다시 시도
- 청산은 포지션의 계약 수를 그대로 써서 단위 변환 오차 없이 전량 청산 (단방향은 reduceOnly)
- 웹소켓: 차트 `wss://ws.okx.com:8443/ws/v5/business`, 계좌 `…/private` (모의거래는 `wspap.okx.com`). 10초마다 ping

## ⚠️ 아직 확인 안 된 것 (꼭 모의거래로 먼저)

이 코드는 OKX 공식 API 규격대로 만들었고, **가짜 OKX 서버로 주문·수량 변환·포지션·청산·TP·체결 기록·청산 원인·차트·서명·분할 주문을 검사**했습니다.
실제 OKX 공개 데이터로는 **전 코인 수량·호가 계산, 모든 시간봉 차트(조회)** 까지 확인했습니다.
하지만 키가 필요한 주문·계좌 조회와 웹소켓은 개발 환경에서 시험할 수 없었습니다. 모의거래에서 며칠 돌려 보면서 확인할 것:

1. 켤 때 콘솔에 `🏦 OKX 계정: …` 와 `✅ OKX 상품 정보 로드` 가 나오는지
2. 📏 주문 수량 표에 ❌ 없는지
3. 진입 → `📌 거래소 TP 주문 등록` (TP 모드일 때) → OKX 화면 '알고 주문'에 보이는지
4. 익절·스위칭·⏹️ 전체 종료가 OKX 화면과 맞는지, 엑셀 'OKX 거래내역' 시트가 채워지는지
5. 문제가 생기면 `오류기록.txt` 와 콘솔 내용을 보내 주세요
