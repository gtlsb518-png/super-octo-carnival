#!/usr/bin/env python3
"""
설정 파일 (OKX 버전)
API 키, 수수료, 트레이딩 파라미터 등 설정값
"""

# ==================== API 설정 (여기서 수정!) ====================
# OKX 는 키가 '세 개'입니다:  API Key · Secret Key · Passphrase(키 만들 때 직접 정한 비밀번호)
# 모의거래 키와 실거래 키를 '따로' 넣어 둘 수 있습니다. TESTNET 값만 바꾸면 그 모드의 키로 자동으로 바뀝니다.
#
#   TESTNET = True   → OKX 모의거래(Demo Trading). TESTNET_... 세 개 사용
#                      · OKX 웹 → 우측 상단 '모의거래(Demo Trading)'로 전환 → 개인 센터 → 모의거래 API 에서 발급
#   TESTNET = False  → OKX 실거래. MAINNET_... 세 개 사용
#                      · OKX 웹 → 개인 센터 → API → 키 만들기 (권한: 읽기 + 거래 / '출금'은 절대 켜지 마세요)
#
#   ※ 모의거래 키로 실거래를(또는 반대로) 하면 '50101 API 키가 지금 모드와 다름' 오류가 납니다.
#   ※ 같은 폴더에 settings.json이 있으면 이 파일의 키는 무시됩니다 (화면 🔑 API 키 버튼으로 저장한 값). 지우면 이 파일 사용.
#   ※ OKX 계정 설정: 계정 모드 '현물·선물(Spot and futures)' 이상이어야 선물 거래가 됩니다 (간편 모드는 안 됨).
#     포지션 모드는 단방향(One-way)·양방향(Long/Short) 둘 다 됩니다. 단방향을 추천합니다.

TESTNET = True  # True=모의거래(Demo), False=실거래

# 모의거래 키 (OKX Demo Trading)
TESTNET_API_KEY = ""
TESTNET_API_SECRET = ""
TESTNET_PASSPHRASE = ""

# 실거래 키 (okx.com, 거래 권한)
MAINNET_API_KEY = ""
MAINNET_API_SECRET = ""
MAINNET_PASSPHRASE = ""

# (예전 호환) 위에서 모드에 맞는 키가 비어 있을 때만 이걸 씀. 보통은 비워 둡니다.
API_KEY = ""
API_SECRET = ""
API_PASSPHRASE = ""
# ==================================================================

# ==================== 📊 통계 기준일 ====================
# 화면의 순수익·수수료·펀딩·승률은 이 시각부터의 'OKX 거래 기록'으로 계산합니다.
#  · 비워두면("") 처음 켠 시각부터 셉니다 (bot_stats.json 에 기억)
#  · 🔄 초기화: 프로그램을 끄고 bot_stats.json 을 지운 뒤 켜면 '지금부터' 새로 시작
#  · 날짜를 직접 적으면 그 시각부터: "2026-11-25" 또는 "2026-11-25 22:30"
#  · OKX 는 체결 기록을 최근 3개월까지만 줍니다
STATS_START_DATE = ""

# ==================== 🔌 웹소켓 ====================
# "on"     : 차트·포지션 변화를 웹소켓으로 받음 → API 사용량 대폭 감소  ← 기본
#            끊기면 자동 재접속, 그동안은 조회 방식으로 자동 대체
# "shadow" : 웹소켓은 받기만 하고 매매 판단은 조회 방식. 둘이 같은지 10분마다 콘솔에 보고
# "off"    : 웹소켓 안 씀. 문제 생기면 이걸로
WEBSOCKET_MODE = "on"

# ==================== 🎯 전략 ====================
TIMEFRAME = "15m"           # 매매 봉: "15m"(기본) / "5m" / "30m" / "1h" / "4h". 신호·스위칭은 이 봉 기준
ADX_TIMEFRAME = "1h"        # ADX(추세장/횡보장 → TP 1.5%/1.2% 고르기) 계산 봉. 15분봉 ADX 는 자주 흔들려서 1시간봉.
                            # 매매 봉과 같게 하려면 "15m"
LEVERAGE = 3                # 레버리지 (격리)
UT_KEY = 15                 # UT Bot 키 (트레이딩뷰 UT Bot Alerts 의 Key Value)
UT_ATR = 5                  # UT Bot ATR 기간 (ATR Period)
SIGNAL_MODE = "ut_close"    # "ut_close"  : UT 는 봉 마감 기준, EMA34/55 는 실시간  ← 추천·기본
                            # "live"      : 둘 다 진행 중인 봉 (리페인팅 있음)
                            # "confirmed" : 둘 다 봉 마감 기준
REENTRY = "immediate"       # "immediate" : 익절 후 신호가 그대로면 바로 재진입  ← 기본
                            # "next_bar"  : 익절한 봉에서는 안 들어가고 다음 봉에서 신호 확인 후 진입
SWITCH_MODE = "live"        # "live"  : 진입과 같은 신호로 스위칭  ← 기본
                            # "close" : UT·EMA 둘 다 봉 마감으로 확정됐을 때만 스위칭
EXIT_MODE = "switch"        # 처음 청산 방식: "switch" = 스위칭만 (TP 없이 반대 신호까지 보유)  ← 기본
                            #                 "tp"     = TP 익절 + 스위칭. 화면 🔁 버튼으로 바꾼 코인은 그 설정이 유지

# ==================== 📱 텔레그램 (알림 + 버튼으로 조작) ====================
# 프로그램마다 봇 하나: 텔레그램 @BotFather 에게 /newbot → 받은 토큰을 프로그램 번호에 넣기. 비우면 텔레그램 안 씀
#  · 바이낸스 봇과 같은 토큰을 쓰면 서로 충돌하니 OKX 용은 새로 만드세요
TELEGRAM_BOT_TOKENS = {1: "", 2: ""}
TELEGRAM_CHAT_ID = ""

# ==================== 💵 코인별 진입금 (USDT, 레버리지 곱하기 전 = 증거금) ====================
DEFAULT_AMOUNT = 50                 # 아래에 없는 코인은 이 금액
COIN_AMOUNT = {"BTC": 60}           # 코인별로 다르게: 예) {"BTC": 60, "ETH": 50, "SOL": 30}
# ※ OKX 는 '계약' 단위로 주문합니다 (예: BTC 1계약 = 0.01 BTC, 최소 0.01계약). 켤 때 📏 표에 실제 수량 표시

# ==================== 수수료율 ====================
FEE_RATE = 0.0005  # 0.05% (OKX 선물 테이커 기본 등급). 실제 체결 기록에서 배운 값이 있으면 그걸 씀

# ==================== 트레이딩 설정 ====================
STOP_LOSS_PCT = -8.0      # 손절 ROI % (기본: -8%)
SWITCHING_COOLDOWN = 60   # 스위칭 쿨다운 (초)
CHECK_INTERVAL = 3        # 신호 체크 간격 (초) - 포지션 없을 때
CHECK_INTERVAL_FAST = 0.5  # 신호 체크 간격 (초) - 포지션 있을 때
CLOSE_WAIT_TIME = 5       # 청산 후 대기 시간 (초)
ENTRY_WAIT_TIME = 3       # 진입 후 대기 시간 (초)

# ==================== 시스템 설정 ====================
MAX_LOG_LINES = 100       # 로그 최대 라인 수 (메모리 관리)
MAX_ORDER_RETRY = 3       # 주문 최대 재시도 횟수
CONSECUTIVE_SL_LIMIT = 2  # 연속 손절 제한
