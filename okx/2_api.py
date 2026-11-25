#!/usr/bin/env python3
"""
OKX API 안내 (참조용)

실제 OKX 통신 코드는 5_gui.py 의 OKXAPI 클래스에 있습니다.
(바이낸스 버전과 같은 함수 이름·반환 모양이라 매매 판단 코드는 그대로 씁니다)

⚠️ 이 파일은 수정하지 마세요! API 키는 1_config.py 에만 넣습니다.
"""

OKX_REST = "https://www.okx.com"                    # 실거래·모의거래 공통 (모의거래는 헤더 x-simulated-trading: 1)
OKX_WS_REAL = "wss://ws.okx.com:8443/ws/v5"         # 실거래 웹소켓
OKX_WS_DEMO = "wss://wspap.okx.com:8443/ws/v5"      # 모의거래 웹소켓
