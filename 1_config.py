#!/usr/bin/env python3
"""
설정 파일
API 키, 수수료, 트레이딩 파라미터 등 설정값
"""

# ==================== API 설정 (여기서 수정!) ====================
# 메인넷 키와 테스트넷 키를 '따로' 넣어 둘 수 있습니다.
# TESTNET 값만 바꾸면 그 모드에 맞는 키로 자동으로 바뀝니다 (키를 다시 붙여넣을 필요 없음).
#
#   TESTNET = True   → 테스트넷(모의). TESTNET_API_KEY / TESTNET_API_SECRET 사용
#                      · https://testnet.binancefuture.com 에서 발급
#   TESTNET = False  → 메인넷(실거래). MAINNET_API_KEY / MAINNET_API_SECRET 사용
#                      · https://www.binance.com 에서 발급 (선물 거래 권한 필요)
#
#   ※ 키 종류로 자동 판별하지 않습니다. TESTNET 값이 어느 키·서버를 쓸지 정합니다.
#   ※ 같은 폴더에 settings.json이 있으면 이 파일이 무시되니 삭제하세요.

TESTNET = True  # True=테스트넷(모의), False=메인넷(실거래)

# 테스트넷 키 (testnet.binancefuture.com)
TESTNET_API_KEY = "GIfUkScBdtzxS9esHcaRe3ybEtyLn2BTslcwR4xhpggaTvhqILpivPefL7fn4Q1v"
TESTNET_API_SECRET = "iRwvo3i9flRN0QaulpMS7CjkX5ginRsRtKmdL9GeEtLIEmRJUtPbu4TPdLHwXqMt"

# 메인넷 키 (binance.com, 선물 거래 권한)
MAINNET_API_KEY = ""
MAINNET_API_SECRET = ""

# (예전 호환) 위에서 모드에 맞는 키가 비어 있을 때만 이걸 씀. 보통은 비워 둡니다.
API_KEY = ""
API_SECRET = ""
# ==================================================================

# ==================== 📊 통계 기준일 ====================
# 화면의 순수익·수수료·펀딩·승률은 이 시각부터의 '바이낸스 거래 기록'으로 계산합니다.
#  · 비워두면("") 처음 켠 시각부터 셉니다 (bot_stats.json 에 기억)
#  · 🔄 초기화: 프로그램을 끄고 bot_stats.json 을 지운 뒤 켜면 '지금부터' 새로 시작
#  · 🖥️ 다른 컴퓨터에서 이어 보기: bot_stats.json 을 같이 복사하면 됩니다
#  · 날짜를 직접 적으면 그 시각부터 (파일과 상관없이): "2026-09-28" 또는 "2026-09-28 22:30"
STATS_START_DATE = ""

# ==================== 🔌 웹소켓 ====================
# "on"     : 차트·포지션 변화를 웹소켓으로 받음 → API 사용량 대폭 감소 (프로그램 여러 개 돌릴 때)
#            끊기면 자동 재접속, 그동안은 조회 방식으로 자동 대체  ← 기본
# "shadow" : 웹소켓은 받기만 하고 매매 판단은 조회 방식. 둘이 같은지 10분마다 콘솔에 보고
# "off"    : 웹소켓 안 씀 (예전과 완전히 같음). 문제 생기면 이걸로
WEBSOCKET_MODE = "on"

# ==================== 🎯 전략 ====================
TIMEFRAME = "1h"            # 매매 봉: "1h"(기본) / "15m" / "30m" / "4h" 등. 신호·스위칭은 이 봉 기준
ADX_TIMEFRAME = "1h"        # ADX(추세장/횡보장 → TP 1.5%/1.2% 고르기) 계산 봉. 1시간봉이 15분봉보다 안정적. 매매 봉과 같게 하려면 TIMEFRAME 과 같은 값
LEVERAGE = 3                # 레버리지 (격리). 1시간봉 UT 15 는 손절 한 번이 커서 3배 (5배면 강제청산이 크게 늘어남)
UT_KEY = 15                 # UT Bot 키 (트레이딩뷰 UT Bot Alerts 의 Key Value). 예전 10
UT_ATR = 5                  # UT Bot ATR 기간 (ATR Period)
SIGNAL_MODE = "ut_close"    # "ut_close"  : UT 는 봉 마감 기준, EMA34/55 는 실시간  ← 추천·기본
                            # "live"      : 둘 다 진행 중인 봉 (예전 방식, 리페인팅 있음)
                            # "confirmed" : 둘 다 봉 마감 기준
REENTRY = "immediate"       # "immediate" : 익절 후 신호가 그대로면 바로 재진입 (익절이 계속 이어짐)  ← 기본
                            # "next_bar"  : 익절한 봉에서는 안 들어가고 다음 봉에서 신호 확인 후 진입
SWITCH_MODE = "live"        # "live"  : 진입과 같은 신호로 스위칭 — SIGNAL_MODE 가 "ut_close" 면 UT 는 봉 마감, EMA 는 실시간  ← 기본
                            # "close" : UT·EMA 둘 다 봉 마감으로 확정됐을 때만 스위칭 (봉 중간 EMA 흔들림에 안 뒤집힘)
EXIT_MODE = "switch"        # 처음 청산 방식: "switch" = 스위칭만 (TP 없이 반대 신호까지 보유)  ← 기본
                            #                 "tp"     = TP 익절 + 스위칭. 화면 🔁 버튼으로 바꾼 코인은 그 설정이 저장돼 계속 유지

# ==================== 📱 텔레그램 (알림 + 버튼으로 조작) ====================
# 프로그램마다 봇 하나: 텔레그램 @BotFather 에게 /newbot → 받은 토큰을 프로그램 번호에 넣기. 비우면 텔레그램 안 씀
#  · 프로그램 3~12 도 같은 식으로 추가: {1: "...", 2: "...", 3: "..."}
#  · 처음 켜고 그 봇에게 아무 말이나 보내면 그 대화방이 '주인'으로 등록됨 (다른 사람은 조작 불가)
TELEGRAM_BOT_TOKENS = {1: "", 2: ""}
TELEGRAM_CHAT_ID = ""       # 주인 대화방 번호를 직접 정하려면 (보통 비워 두면 됨)

# ==================== 💵 코인별 진입금 (USDT, 레버리지 곱하기 전 = 증거금) ====================
DEFAULT_AMOUNT = 50                 # 아래에 없는 코인은 이 금액
COIN_AMOUNT = {"BTC": 60}           # 코인별로 다르게: 예) {"BTC": 60, "ETH": 50, "SOL": 30}
# ※ 너무 작으면 바이낸스 최소 주문금액 때문에 진입이 안 됩니다 (켤 때 📏 표에 ❌ 와 최소 진입금 표시)

# ==================== 수수료율 ====================
FEE_RATE = 0.0004  # 0.04% (바이낸스 선물 테이커 - 추천인 코드 할인 적용)
# 진입 0.04% + 청산 0.04% = 1거래당 0.08%

# ==================== 트레이딩 설정 ====================
STOP_LOSS_PCT = -8.0      # 손절 ROI % (기본: -8%)
SWITCHING_COOLDOWN = 60   # 스위칭 쿨다운 (초)
CHECK_INTERVAL = 3        # 신호 체크 간격 (초) - 포지션 없을 때
CHECK_INTERVAL_FAST = 0.5  # 신호 체크 간격 (초) - 포지션 있을 때 (빠른 익절!)
CLOSE_WAIT_TIME = 5       # 청산 후 대기 시간 (초)
ENTRY_WAIT_TIME = 3       # 진입 후 대기 시간 (초)

# ==================== 시스템 설정 ====================
MAX_LOG_LINES = 100       # 로그 최대 라인 수 (메모리 관리)
MAX_ORDER_RETRY = 3       # 주문 최대 재시도 횟수
CONSECUTIVE_SL_LIMIT = 2  # 연속 손절 제한
