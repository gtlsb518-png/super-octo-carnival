#!/usr/bin/env python3
"""
GUI 통합 모듈

이 파일은 CustomMessageBox와 App 클래스를 포함합니다.
"""

import tkinter as tk
from tkinter import ttk, simpledialog
import threading
import time
import os
import json
from datetime import datetime
import requests
import pandas as pd
import numpy as np
from urllib.parse import urlencode
import hashlib
import hmac
import base64
import webbrowser  # 🔥 트레이딩뷰 차트 열기용

# 엑셀 저장용 (openpyxl)
try:
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    OPENPYXL_AVAILABLE = True
except ImportError:
    OPENPYXL_AVAILABLE = False
    print("⚠️ openpyxl 미설치 - pip install openpyxl 실행하세요")

# 엑셀 파일 경로
# 🔢 프로그램 번호 — 9_main.py 는 1번, 9_main_2.py 는 2번을 정해준다.
#    같은 폴더에서 여러 개를 동시에 돌려도 저장 파일이 서로 덮어쓰지 않도록 이름을 나눈다.
try:
    PROGRAM_NUMBER = max(1, int(os.environ.get('BOT_PROGRAM', '1')))
except ValueError:
    PROGRAM_NUMBER = 1
_FILE_SUFFIX = '' if PROGRAM_NUMBER == 1 else f'_{PROGRAM_NUMBER}'
TRADE_HISTORY_FILE = f'trade_history{_FILE_SUFFIX}.xlsx'
BOT_RUNNING_FILE = f'bot_running{_FILE_SUFFIX}.json'
ONE_SHOT_FILE = f'one_shot{_FILE_SUFFIX}.json'
EXIT_MODE_FILE = f'exit_mode{_FILE_SUFFIX}.json'   # 🔁 청산 방식 (TP+스위칭 / 스위칭만) — 껐다 켜도 유지   # 🎯 1회 매매 버튼 켜 둔 코인 (껐다 켜도 유지)

# 번호 붙은 모듈 import
import importlib

SETTINGS_FILE = 'settings.json'

def _clean_key(v):
    """비어 있거나 안내문('여기에…', 'YOUR…')이면 빈 값으로 본다."""
    s = str(v or '').strip()
    if not s or s.startswith(('여기에', 'YOUR', 'your')):
        return ''
    return s


def _pick_keys(cfg, testnet):
    """지금 모드(모의거래/실거래)에 맞는 키 세트(키·시크릿·패스프레이즈)를 고른다.
    둘 다 넣어 두면 TESTNET 값만 바꿔도 알아서 그 키를 쓴다. 없으면 공용 키(API_KEY…)로."""
    pre = 'TESTNET' if testnet else 'MAINNET'
    k = _clean_key(getattr(cfg, f'{pre}_API_KEY', ''))
    s = _clean_key(getattr(cfg, f'{pre}_API_SECRET', ''))
    p = _clean_key(getattr(cfg, f'{pre}_PASSPHRASE', ''))
    src = '모의거래 키' if testnet else '실거래 키'
    if not (k and s):
        k2 = _clean_key(getattr(cfg, 'API_KEY', ''))
        s2 = _clean_key(getattr(cfg, 'API_SECRET', ''))
        if k2 and s2:
            return k2, s2, _clean_key(getattr(cfg, 'API_PASSPHRASE', '')), '공용 키(API_KEY)'
    return k, s, p, src


def _pick_from_map(d, testnet):
    """settings.json(dict)에서 모드에 맞는 키 세트를 고른다 (화면에서 저장한 값)."""
    pre = 'testnet' if testnet else 'mainnet'
    k = _clean_key(d.get(f'{pre}_api_key', ''))
    s = _clean_key(d.get(f'{pre}_api_secret', ''))
    p = _clean_key(d.get(f'{pre}_passphrase', ''))
    src = '모의거래 키' if testnet else '실거래 키'
    if not (k and s):
        k2 = _clean_key(d.get('api_key', ''))
        s2 = _clean_key(d.get('api_secret', ''))
        if k2 and s2:
            return k2, s2, _clean_key(d.get('api_passphrase', '')), '공용 키'
    return k, s, p, src


_KEY_FIELDS = ('testnet_api_key', 'testnet_api_secret', 'testnet_passphrase',
               'mainnet_api_key', 'mainnet_api_secret', 'mainnet_passphrase')


def current_keys():
    """화면 'API 키' 창에 채워 넣을 지금 값"""
    out = {'testnet': True, 'source': '1_config.py'}
    out.update({k: '' for k in _KEY_FIELDS})
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, 'r', encoding='utf-8') as f:
                s = json.load(f)
            out['source'] = 'settings.json'
            out['testnet'] = bool(s.get('testnet', True))
            for key in _KEY_FIELDS:
                out[key] = str(s.get(key, '') or '')
            return out
        except Exception:
            pass
    try:
        c = importlib.import_module('1_config')
        out['testnet'] = bool(getattr(c, 'TESTNET', True))
        for key in _KEY_FIELDS:
            out[key] = _clean_key(getattr(c, key.upper(), ''))
    except Exception:
        pass
    return out


def save_api_keys(testnet, tn_key, tn_sec, tn_pass, mn_key, mn_sec, mn_pass):
    """화면에서 입력한 키를 settings.json 에 저장 (프로그램을 껐다 켜면 적용)."""
    s = {}
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, 'r', encoding='utf-8') as f:
                s = json.load(f)
        except Exception:
            s = {}
    s['testnet'] = bool(testnet)
    for k, v in zip(_KEY_FIELDS, (tn_key, tn_sec, tn_pass, mn_key, mn_sec, mn_pass)):
        s[k] = str(v or '').strip()
    s.setdefault('fee_rate', 0.0005)
    s['api_key'], s['api_secret'], s['api_passphrase'], _ = _pick_from_map(s, bool(testnet))
    with open(SETTINGS_FILE, 'w', encoding='utf-8') as f:
        json.dump(s, f, ensure_ascii=False, indent=2)


def _print_key_status(where, testnet, key, secret, passphrase, src):
    mode = '모의거래(Demo)' if testnet else '🔴 실거래'
    print("=" * 60)
    print(f"🔑 설정: {where}")
    print(f"   모드: {mode}   |   사용 키: {src}   |   API Key: {key[:6]}...{key[-4:] if len(key) > 10 else ''}"
          f"   |   패스프레이즈: {'있음' if passphrase else '❌ 없음'}")
    if not (key and secret and passphrase):
        kind = '모의거래' if testnet else '실거래'
        pre = 'TESTNET' if testnet else 'MAINNET'
        print(f"   ❌ {kind} 키가 비어 있습니다! 1_config.py 의 {pre}_API_KEY / {pre}_API_SECRET / {pre}_PASSPHRASE"
              f" 세 개를 모두 넣으세요 (또는 화면의 🔑 API 키 버튼).")
    print("=" * 60)


def load_settings():
    # settings.json(화면에서 저장)이 있으면 그게 우선
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, 'r', encoding='utf-8') as f:
                s = json.load(f)
            testnet = bool(s.get('testnet', True))
            key, secret, pp, src = _pick_from_map(s, testnet)
            _print_key_status("settings.json (화면 'API 키' 창에서 저장한 값) — 1_config.py 로 돌리려면 이 파일 삭제",
                              testnet, key, secret, pp, src)
            s['api_key'], s['api_secret'], s['api_passphrase'], s['testnet'] = key, secret, pp, testnet
            s.setdefault('fee_rate', 0.0005)
            return s
        except Exception as e:
            print(f"⚠️ {SETTINGS_FILE} 읽기 실패({e}) → 1_config.py 사용")
    try:
        _config = importlib.import_module('1_config')
        testnet = bool(getattr(_config, 'TESTNET', True))
        key, secret, pp, src = _pick_keys(_config, testnet)
        _print_key_status("1_config.py", testnet, key, secret, pp, src)
        return {'api_key': key, 'api_secret': secret, 'api_passphrase': pp,
                'testnet': testnet, 'fee_rate': getattr(_config, 'FEE_RATE', 0.0005)}
    except Exception as e:
        print(f"❌ 1_config.py 로드 실패: {e}")
        return {'api_key': '', 'api_secret': '', 'api_passphrase': '', 'testnet': True, 'fee_rate': 0.0005}

def save_settings(s):
    try:
        with open(SETTINGS_FILE, 'w', encoding='utf-8') as f:
            json.dump(s, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"설정 저장 실패: {e}")

_settings = load_settings()


def key_hint():
    k = _settings.get('api_key', '') or ''
    if k.startswith('여기에') or len(k) <= 10:
        return '(비어 있음 — 1_config.py 에 키 입력 필요)'
    return f"{k[:6]}…{k[-4:]}"


def key_source():
    return 'settings.json' if os.path.exists(SETTINGS_FILE) else '1_config.py'

# 📊 통계 기준일 (1_config.py 의 STATS_START_DATE = "2026-09-01" 또는 "2026-09-28 22:30").
#    비워두면 처음 켠 시각부터 → bot_stats.json 에 기억. 그 파일을 지우고 켜면 다시 '지금부터' (초기화).
#    ⭐ 컴퓨터를 옮겨도 숫자를 똑같이 보려면 bot_stats.json 을 복사하거나 두 컴퓨터에 같은 날짜를 적으세요.
try:
    STATS_START_DATE = str(getattr(importlib.import_module('1_config'), 'STATS_START_DATE', '') or '').strip()
except Exception:
    STATS_START_DATE = ''
API_KEY = _settings.get('api_key', '')
API_SECRET = _settings.get('api_secret', '')
API_PASSPHRASE = _settings.get('api_passphrase', '')
TESTNET = _settings.get('testnet', True)
FEE_RATE = _settings.get('fee_rate', 0.0005)

# OKX 통신 클래스(OKXAPI)는 아래에 있음. 2_api.py 는 안내용

# 🔥 Indicators 강제 reload (캐시 무시)
_indicators = importlib.import_module('3_indicators')
importlib.reload(_indicators)  # 강제 재로드!
Indicators = _indicators.Indicators

_bot = importlib.import_module('4_bot')
TradingBot = _bot.TradingBot

# 🔥 Volume 함수 직접 정의 (import 캐싱 문제 우회)
def get_volume_info_local(df, ma_period=60):
    """
    거래량 정보 반환 (GUI 표시용) - 로컬 버전
    """
    try:
        # Volume 컬럼 확인
        if 'volume' not in df.columns:
            return {'current': 0, 'average': 0, 'ratio': 0}
        
        volume_ma = df['volume'].rolling(ma_period).mean()
        current_volume = df['volume'].iloc[-1]
        avg_volume = volume_ma.iloc[-1]
        
        if pd.isna(current_volume) or pd.isna(avg_volume) or avg_volume == 0:
            return {'current': 0, 'average': 0, 'ratio': 0}
        
        ratio = current_volume / avg_volume
        
        return {
            'current': float(current_volume),
            'average': float(avg_volume),
            'ratio': float(ratio)
        }
    except Exception as e:
        print(f"[Volume 로컬] 오류: {e}")
        return {'current': 0, 'average': 0, 'ratio': 0}

class CustomMessageBox:
    """알림 창. 글 길이에 맞춰 창 크기가 커지고, 버튼은 항상 아래에 보인다.
    (예전엔 600x300 고정이라 글이 길면 '확인' 버튼이 창 밖으로 밀려 안 보였음)
    Enter = 확인/예, Esc = 닫기/아니오"""

    @staticmethod
    def _open(title, message, fg, buttons):
        top = tk.Toplevel()
        top.title(title)
        top.configure(bg='#2d2d2d')
        result = [None]

        # 버튼을 먼저 아래에 붙인다 → 글이 길어도 버튼은 항상 보임
        btn_frame = tk.Frame(top, bg='#2d2d2d')
        btn_frame.pack(side='bottom', pady=15)
        for text, value, bg, bfg in buttons:
            def _click(v=value):
                result[0] = v
                top.destroy()
            tk.Button(btn_frame, text=text, command=_click, bg=bg, fg=bfg,
                      font=('Arial', 12, 'bold'), padx=30, pady=10).pack(side='left', padx=10)

        lines = str(message).count('\n') + 1
        if lines > 22:
            # 아주 긴 글은 스크롤되는 칸에
            box = tk.Frame(top, bg='#2d2d2d')
            box.pack(side='top', fill='both', expand=True, padx=15, pady=(15, 0))
            sb = tk.Scrollbar(box)
            sb.pack(side='right', fill='y')
            txt = tk.Text(box, bg='#2d2d2d', fg=fg, font=('Arial', 12), wrap='word',
                          yscrollcommand=sb.set, relief='flat', height=20, width=60)
            txt.insert('1.0', message)
            txt.config(state='disabled')
            txt.pack(side='left', fill='both', expand=True)
            sb.config(command=txt.yview)
        else:
            tk.Label(top, text=message, bg='#2d2d2d', fg=fg, font=('Arial', 12),
                     wraplength=550, justify='left').pack(side='top', expand=True, padx=20, pady=(20, 5))

        try:
            top.update_idletasks()
            sh = top.winfo_screenheight()
            w = max(600, top.winfo_reqwidth())
            h = min(max(250, top.winfo_reqheight()), sh - 120)
            x = max(0, (top.winfo_screenwidth() - w) // 2)
            y = max(0, (sh - h) // 2 - 30)
            top.geometry(f"{w}x{h}+{x}+{y}")
        except Exception:
            pass

        first, last = buttons[0][1], buttons[-1][1]
        top.bind('<Return>', lambda e: (result.__setitem__(0, first), top.destroy()))
        top.bind('<Escape>', lambda e: (result.__setitem__(0, last), top.destroy()))
        top.transient()
        top.grab_set()
        try:
            top.focus_force()
        except Exception:
            pass
        top.wait_window()
        return result[0]

    @staticmethod
    def showinfo(title, message):
        CustomMessageBox._open(title, message, '#ffffff', [("확인", True, '#00aa00', '#ffffff')])

    @staticmethod
    def showwarning(title, message):
        CustomMessageBox._open(title, message, '#ffaa00', [("확인", True, '#ffaa00', '#000000')])

    @staticmethod
    def askyesno(title, message):
        r = CustomMessageBox._open(title, message, '#ffffff',
                                   [("예", True, '#00aa00', '#ffffff'),
                                    ("아니오", False, '#aa0000', '#ffffff')])
        return bool(r)

# ==================== 🔌 웹소켓 (차트·계좌 실시간 수신) ====================
# 1_config.py 의 WEBSOCKET_MODE
#   "off"    : 지금까지처럼 조회(REST)만 사용
#   "shadow" : 웹소켓을 켜서 받기만 하고, 판단은 조회 방식이 한다 (값이 같은지 비교해서 콘솔에 보고)
#   "on"     : 차트·포지션 변화를 웹소켓으로 받는다 → API 사용량이 크게 줄어 프로그램을 여러 개 돌릴 수 있음
#              끊기면 자동 재접속, 그동안은 조회 방식으로 자동 대체
try:
    WEBSOCKET_MODE = str(getattr(importlib.import_module('1_config'), 'WEBSOCKET_MODE', 'on')).strip().lower()
except Exception:
    WEBSOCKET_MODE = 'on'
if WEBSOCKET_MODE not in ('off', 'shadow', 'on'):
    print(f"⚠️ WEBSOCKET_MODE='{WEBSOCKET_MODE}' 는 없는 값 → 'on' 으로 실행")
    WEBSOCKET_MODE = 'on'

WS_AVAILABLE = False
_WS_INSTALLING = False


def _install_ws_lib_background():
    """websocket-client 가 없으면 뒤에서 설치 (프로그램은 기다리지 않고 조회 방식으로 먼저 시작)"""
    global websocket, WS_AVAILABLE, _WS_INSTALLING
    _WS_INSTALLING = True
    try:
        import subprocess, sys as _sys
        print("📦 웹소켓 라이브러리 설치 중 (뒤에서 진행 — 그동안 조회 방식으로 거래)...")
        subprocess.check_call([_sys.executable, '-m', 'pip', 'install', '-q', 'websocket-client'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
        import websocket as _w
        websocket = _w
        WS_AVAILABLE = True
        print("   ✅ 웹소켓 라이브러리 설치 완료 → 곧 웹소켓으로 전환")
    except Exception as _e:
        print(f"⚠️ 웹소켓 라이브러리 설치 실패({_e}) → 조회 방식으로 계속 (수동: pip install websocket-client)")
    finally:
        _WS_INSTALLING = False


if WEBSOCKET_MODE != 'off':
    try:
        import websocket  # websocket-client
        WS_AVAILABLE = True
    except ImportError:
        threading.Thread(target=_install_ws_lib_background, daemon=True).start()


def _disable_console_quickedit():
    """윈도우 콘솔을 마우스로 클릭하면 '선택' 모드가 되어 출력이 멈추고, 콘솔에 글을 쓰던
    봇까지 같이 멈춘다. 그 모드를 꺼서 클릭해도 안 멈추게 한다."""
    if os.name != 'nt':
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.GetStdHandle(-10)                      # 입력 핸들
        mode = ctypes.c_uint32()
        if k32.GetConsoleMode(h, ctypes.byref(mode)):
            k32.SetConsoleMode(h, (mode.value & ~0x0040) | 0x0080)   # QUICK_EDIT 끄기
    except Exception:
        pass


_disable_console_quickedit()

# 📈 신호 계산에 쓰는 봉 개수. UT 는 앞쪽 기록에 따라 값이 달라지는 지표라 짧으면 트레이딩뷰와 어긋난다
#   (측정: 200봉이면 UT 방향이 5%, 진입 신호가 2.5% 시점에서 트레이딩뷰(긴 기록)와 다름 → 499봉이면 0.02%)
#   499 = OKX 조회 무게가 200봉과 같은(2) 최대 개수
SIGNAL_BARS = 499
BOT_VERSION = '2026-11-08'   # 화면 제목·켤 때 콘솔에 표시 (어느 파일로 돌고 있는지 확인용)

_INTERVAL_MS = {'1m': 60_000, '3m': 180_000, '5m': 300_000, '15m': 900_000, '30m': 1_800_000,
                '1h': 3_600_000, '2h': 7_200_000, '4h': 14_400_000, '6h': 21_600_000,
                '8h': 28_800_000, '12h': 43_200_000, '1d': 86_400_000}


def _now_ms():
    return int(time.time() * 1000)


class WSConn:
    """끊기면 알아서 다시 붙는 웹소켓 연결 하나 (OKX 용).

    urls_fn() 이 돌려주는 주소 후보를 차례로 쓴다. 붙었는데 아무것도 안 오면 다음 후보로.
    OKX 는 30초 동안 아무것도 안 오가면 끊기 때문에 10초마다 'ping' 글자를 보낸다 (답은 'pong').
    인터넷 끊김은 1→2→4…30초 간격으로 재접속.
    """

    PING_SEC = 10

    def __init__(self, name, urls_fn, on_message, on_open=None):
        self.name, self.urls_fn, self.on_message, self.on_open = name, urls_fn, on_message, on_open
        self.connected = False
        self.last_msg = 0.0
        self.msgs = 0
        self.url_idx = 0
        self.cur_url = None
        self.reconnects = 0
        self.last_err = None
        self._ws = None
        self._stop = False
        self._thread = None

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True, name=f"ws-{self.name}")
            self._thread.start()
            threading.Thread(target=self._pinger, daemon=True, name=f"ws-ping-{self.name}").start()

    def stop(self):
        self._stop = True
        self.close()

    def close(self):
        try:
            if self._ws is not None:
                self._ws.close()
        except Exception:
            pass

    def send(self, obj):
        """구독·로그인 요청 보내기 (dict → JSON)"""
        try:
            if self._ws is not None:
                self._ws.send(obj if isinstance(obj, str) else json.dumps(obj))
                return True
        except Exception as e:
            self.last_err = str(e)
        return False

    def rotate(self):
        """지금 주소가 안 맞는 것 같을 때 다음 후보로"""
        self.url_idx += 1
        self.close()

    def healthy(self, max_silence=None):
        if not self.connected:
            return False
        return max_silence is None or (time.time() - self.last_msg) < max_silence

    def _pinger(self):
        while not self._stop:
            time.sleep(self.PING_SEC)
            if self.connected:
                self.send('ping')

    def _loop(self):
        backoff = 1
        while not self._stop:
            try:
                urls = self.urls_fn() or []
            except Exception as e:
                urls, self.last_err = [], str(e)
            if not urls:
                time.sleep(min(backoff, 30)); backoff = min(backoff * 2, 30)
                continue
            url = urls[self.url_idx % len(urls)]
            got = {'open': False, 'n': 0}

            def _open(ws):
                got['open'] = True
                self.connected = True
                self.cur_url = url
                self.last_msg = time.time()
                if self.on_open:
                    try:
                        self.on_open()
                    except Exception as e:
                        print(f"[🔌 {self.name}] 시작 처리 오류: {e}")

            def _msg(ws, raw):
                got['n'] += 1
                self.msgs += 1
                self.last_msg = time.time()
                if raw == 'pong':
                    return
                try:
                    self.on_message(raw)
                except Exception as e:
                    print(f"[🔌 {self.name}] 메시지 처리 오류: {e}")

            def _err(ws, e):
                self.last_err = str(e)

            def _close(ws, *a):
                self.connected = False

            try:
                self._ws = websocket.WebSocketApp(url, on_open=_open, on_message=_msg,
                                                  on_error=_err, on_close=_close)
                self._ws.run_forever()
            except Exception as e:
                self.last_err = str(e)
            self.connected = False
            if self._stop:
                break
            self.reconnects += 1
            if got['n'] > 0:
                backoff = 1                 # 잘 받다가 끊긴 것 → 같은 주소로 바로 재접속
            elif not got['open']:
                self.url_idx += 1           # 접속 자체가 안 됨 → 다음 후보 주소
            time.sleep(backoff)
            backoff = min(backoff * 2, 30)


# ==================== OKX 이름 바꾸기 ====================
# 봇 안에서는 OKX 때처럼 'BTC/USDT' · 'BTCUSDT' 로 부르고, OKX 와 말할 때만 'BTC-USDT-SWAP' 으로 바꾼다.
_OKX_BAR = {'1m': '1m', '3m': '3m', '5m': '5m', '15m': '15m', '30m': '30m',
            '1h': '1H', '2h': '2H', '4h': '4H', '6h': '6Hutc', '12h': '12Hutc', '1d': '1Dutc'}
_OKX_BAR_BACK = {v: k for k, v in _OKX_BAR.items()}


def okx_inst(symbol):
    """'BTC/USDT' / 'BTCUSDT' → 'BTC-USDT-SWAP'"""
    s = str(symbol).upper().replace('/', '').replace('-SWAP', '').replace('-', '')
    if s.endswith('USDT'):
        return f"{s[:-4]}-USDT-SWAP"
    return s


def okx_sym(inst_id):
    """'BTC-USDT-SWAP' → 'BTCUSDT' (봇 안에서 쓰는 이름)"""
    p = str(inst_id).upper().split('-')
    return ''.join(p[:2]) if len(p) >= 2 else str(inst_id).upper()


def _okx_ws_base(demo):
    return 'wss://wspap.okx.com:8443/ws/v5' if demo else 'wss://ws.okx.com:8443/ws/v5'


class KlineFeed:
    """차트(봉)를 웹소켓으로 받아 코인별로 들고 있는다. 차트는 항상 실거래(메인넷) 시세."""

    KEEP = 500          # 코인당 들고 있을 봉 개수
    STALE_SEC = 25      # 이 시간 동안 아무 메시지(pong 포함)도 없으면 '끊김'으로 본다

    def __init__(self, api, pairs_fn):
        self.api = api
        self.pairs_fn = pairs_fn            # [(symbol 'BTC/USDT', interval '15m'), ...]
        self.lock = threading.Lock()
        self.rows = {}                      # (SYM, iv) -> [[t_ms, o, h, l, c, v], ...] 시간순
        self.need_seed = set()
        self.pairs = set()
        self.dirty = {}
        self.df_cache = {}
        self.cmp = {'checks': 0, 'closed_bad': 0, 'live_max_pct': 0.0, 'not_ready': 0}
        self.conn = WSConn('차트', self._urls, self._on_msg, self._on_open)

    def _norm_pairs(self):
        out = set()
        for sym, iv in self.pairs_fn():
            if iv in _INTERVAL_MS and iv in _OKX_BAR:
                out.add((sym.replace('/', '').upper(), iv))
        return out

    def _urls(self):
        self.pairs = self._norm_pairs()
        if not self.pairs:
            return []
        # 봉(candle) 채널은 OKX 'business' 주소. 차트는 모의거래여도 실거래 시세를 쓴다
        return [f"{_okx_ws_base(False)}/business"]

    def start(self):
        self.conn.start()
        threading.Thread(target=self._seeder, daemon=True, name='ws-seed').start()

    def _on_open(self):
        args = [{'channel': f"candle{_OKX_BAR[iv]}", 'instId': okx_inst(s)} for s, iv in sorted(self.pairs)]
        for i in range(0, len(args), 20):
            self.conn.send({'op': 'subscribe', 'args': args[i:i + 20]})
        with self.lock:
            self.need_seed |= self.pairs        # 끊긴 사이 빈 구간이 있을 수 있으니 다시 채운다

    def _seeder(self):
        """새로 붙었거나 빈 구간이 생긴 코인은 조회로 과거 봉을 채운다 (천천히)"""
        while not self.conn._stop:
            try:
                now_pairs = self._norm_pairs()
                if self.pairs and now_pairs != self.pairs:
                    self.conn.close()           # 코인이 바뀜 → 새 목록으로 다시 구독
                with self.lock:
                    todo = list(self.need_seed)
                for key in todo:
                    sym, iv = key
                    df = self.api._rest_klines(sym, iv, SIGNAL_BARS, fresh=True)
                    if df is not None and len(df):
                        rows = [[int(ts.value // 1_000_000), *map(float, r)]
                                for ts, r in zip(df.index, df[['open', 'high', 'low', 'close', 'volume']].values)]
                        with self.lock:
                            old = self.rows.get(key) or []
                            merged = {r[0]: r for r in rows}
                            for r in old:
                                if r[0] >= rows[-1][0]:
                                    merged[r[0]] = r
                            self.rows[key] = sorted(merged.values())[-self.KEEP:]
                            self.need_seed.discard(key)
                            self.dirty[key] = True
                    time.sleep(0.3)
            except Exception as e:
                print(f"[🔌 차트] 과거 봉 채우기 오류: {e}")
            time.sleep(1)

    def _on_msg(self, raw):
        j = json.loads(raw)
        if j.get('event') == 'error':
            print(f"[🔌 차트] OKX 구독 오류: {j.get('msg')} (코드 {j.get('code')})")
            return
        arg = j.get('arg') or {}
        ch = str(arg.get('channel', ''))
        if not ch.startswith('candle') or not j.get('data'):
            return
        iv = _OKX_BAR_BACK.get(ch[len('candle'):])
        if not iv:
            return
        key = (okx_sym(arg.get('instId', '')), iv)
        with self.lock:
            for k in j['data']:
                # [ts, o, h, l, c, 계약수, 코인수량, USDT금액, 확정여부]  — 거래량은 코인 수량(OKX와 같은 단위)
                row = [int(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4]),
                       float(k[6] if len(k) > 6 else k[5])]
                rows = self.rows.get(key)
                if rows is None:
                    self.rows[key] = [row]
                    self.need_seed.add(key)
                elif row[0] == rows[-1][0]:
                    rows[-1] = row
                elif row[0] > rows[-1][0]:
                    if row[0] - rows[-1][0] > _INTERVAL_MS.get(iv, 0):
                        self.need_seed.add(key)         # 봉이 빠졌다 → 다시 채우기
                    rows.append(row)
                    if len(rows) > self.KEEP:
                        del rows[:-self.KEEP]
                self.dirty[key] = True

    def ready(self, symbol, interval):
        key = (symbol.replace('/', '').upper(), interval)
        with self.lock:
            rows = self.rows.get(key) or []
            if not (self.conn.healthy(self.STALE_SEC) and key not in self.need_seed and len(rows) >= 100):
                return False
            iv = _INTERVAL_MS.get(interval, 3_600_000)
            now = _now_ms()
            cur_open = (now // iv) * iv
            if rows[-1][0] < cur_open - 30_000 and now - cur_open > 30_000:
                self.need_seed.add(key)
                return False
            return True

    def get(self, symbol, interval, limit):
        """조회(REST)와 같은 모양의 DataFrame. 준비 안 됐으면 None"""
        if not self.ready(symbol, interval):
            return None
        key = (symbol.replace('/', '').upper(), interval)
        with self.lock:
            if self.dirty.get(key) or key not in self.df_cache:
                rows = self.rows[key]
                df = pd.DataFrame(rows, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
                df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
                df.set_index('timestamp', inplace=True)
                self.df_cache[key] = df
                self.dirty[key] = False
            df = self.df_cache[key]
        return df.iloc[-int(limit):].copy()

    def compare(self, symbol, interval, rest_df):
        """그림자 모드: 조회로 받은 봉과 웹소켓 봉이 같은지"""
        if rest_df is None or len(rest_df) < 3:
            return
        ws = self.get(symbol, interval, len(rest_df))
        if ws is None:
            self.cmp['not_ready'] += 1
            return
        self.cmp['checks'] += 1
        iv_ms = _INTERVAL_MS.get(interval, 3_600_000)
        now_ms = _now_ms()
        for ts in rest_df.index[-3:-1]:
            if ts not in ws.index:
                continue
            closed_ago = now_ms - (ts.value // 1_000_000 + iv_ms)
            a = rest_df.loc[ts, ['open', 'high', 'low', 'close']].values.astype(float)
            b = ws.loc[ts, ['open', 'high', 'low', 'close']].values.astype(float)
            if closed_ago > 5000 and np.max(np.abs(a - b) / np.maximum(np.abs(a), 1e-12)) > 1e-9:
                self.cmp['closed_bad'] += 1
        ts = rest_df.index[-1]
        if ts in ws.index:
            a, b = float(rest_df['close'].iloc[-1]), float(ws.loc[ts, 'close'])
            if a:
                self.cmp['live_max_pct'] = max(self.cmp['live_max_pct'], abs(a - b) / a * 100)


class UserFeed:
    """내 계좌 알림 (포지션·주문). 주문 서버(모의거래/실거래) 기준.

    OKX 는 접속 후 '로그인' 메시지를 보내고, 로그인되면 positions · orders 채널을 구독한다.
    """

    def __init__(self, api):
        self.api = api
        self.verified = False               # 로그인 + 실제 알림을 한 번이라도 받았나
        self.logged_in = False
        self.events = 0
        self.last_event = {}                # SYMBOL -> 마지막 알림 시각
        self.ws_amt = {}                    # SYMBOL -> 웹소켓이 알려준 수량(계약 수, 부호 포함)
        self.hits = self.misses = 0
        self.pending = {}
        self._login_warned = 0
        self.conn = WSConn('계좌', self._urls, self._on_msg, self._on_open)

    def start(self):
        if not (self.api.api_key and self.api.api_secret and self.api.passphrase):
            print("[🔌 계좌] API 키/패스프레이즈가 비어 있어 계좌 웹소켓은 안 켭니다 (조회 방식)")
            return
        self.conn.start()

    def _urls(self):
        return [f"{_okx_ws_base(self.api.testnet)}/private"]

    def _on_open(self):
        self.logged_in = False
        ts = str(int(time.time() + self.api.time_offset / 1000))
        sign = base64.b64encode(hmac.new(self.api.api_secret.encode('utf-8'),
                                         f"{ts}GET/users/self/verify".encode('utf-8'),
                                         hashlib.sha256).digest()).decode()
        self.conn.send({'op': 'login', 'args': [{'apiKey': self.api.api_key,
                                                 'passphrase': self.api.passphrase,
                                                 'timestamp': ts, 'sign': sign}]})

    def _on_msg(self, raw):
        j = json.loads(raw)
        ev = j.get('event')
        if ev == 'login':
            if str(j.get('code', '0')) == '0':
                self.logged_in = True
                self.conn.send({'op': 'subscribe', 'args': [
                    {'channel': 'positions', 'instType': 'SWAP'},
                    {'channel': 'orders', 'instType': 'SWAP'},
                    {'channel': 'account', 'ccy': 'USDT'}]})
            return
        if ev == 'error':
            if time.time() - self._login_warned > 600:
                self._login_warned = time.time()
                print(f"[🔌 계좌] OKX 웹소켓 오류: {j.get('msg')} (코드 {j.get('code')}) → 조회 방식으로 계속")
            return
        if ev:
            return
        ch = (j.get('arg') or {}).get('channel')
        data = j.get('data') or []
        now = time.time()
        syms = set()
        if ch == 'positions':
            for p in data:
                s = okx_sym(p.get('instId', ''))
                if not s:
                    continue
                try:
                    a = float(p.get('pos') or 0)
                except (TypeError, ValueError):
                    continue
                if p.get('posSide') == 'short':
                    a = -abs(a)
                # OKX 는 변화가 없어도 주기적으로 같은 값을 보낸다 → 수량이 바뀐 것만 '변화'로 본다
                if self.ws_amt.get(s) != a:
                    syms.add(s)
                self.ws_amt[s] = a
        elif ch == 'orders':
            for o in data:
                if o.get('state') in ('filled', 'partially_filled', 'canceled'):
                    s = okx_sym(o.get('instId', ''))
                    if s:
                        syms.add(s)
        elif ch == 'account':
            self.api.invalidate_balance_cache()
            self.verified = True
            return
        else:
            return
        self.verified = True
        if not syms:
            return
        self.events += 1
        for s in syms:
            self.last_event[s] = now
            if s in self.pending:
                self.hits += 1
                self.pending.pop(s, None)
        if self.api.ws_mode == 'on':
            self.api.invalidate_position_cache()      # 포지션이 바뀜 → 다음 확인 때 바로 새로 조회
            self.api.invalidate_balance_cache()

    def note_rest_change(self, symbol):
        now = time.time()
        if now - self.last_event.get(symbol, 0) < 10:
            self.hits += 1
        else:
            self.pending[symbol] = now

    def sweep(self):
        now = time.time()
        for s, t in list(self.pending.items()):
            if now - t > 10:
                self.pending.pop(s, None)
                self.misses += 1

    def healthy(self):
        return self.conn.connected and self.logged_in and self.verified


class WSManager:
    """웹소켓 전체 관리 + 10분마다 상태 보고"""

    def __init__(self, api, mode, pairs_fn):
        self.api, self.mode = api, mode
        self.klines = KlineFeed(api, pairs_fn)
        self.user = UserFeed(api)
        self._was_ok = None

    def start(self):
        self.klines.start()
        self.user.start()
        threading.Thread(target=self._monitor, daemon=True, name='ws-monitor').start()
        print(f"🔌 웹소켓 시작 — 모드: {self.mode} "
              f"({'받기만 하고 판단은 조회 방식' if self.mode == 'shadow' else '차트·포지션을 웹소켓으로'})")

    def chart_ok(self):
        return self.klines.conn.healthy(KlineFeed.STALE_SEC)

    def stop(self):
        self.klines.conn.stop()
        self.user.conn.stop()

    def _monitor(self):
        last_report = time.time() - 540
        while not self.klines.conn._stop:
            time.sleep(5)
            try:
                self.user.sweep()
                ok = self.chart_ok()
                if self.mode == 'on' and self._was_ok is not None and ok != self._was_ok:
                    print("✅ 웹소켓 복구 — 다시 실시간 수신" if ok else
                          "⚠️ 웹소켓 끊김 → 복구될 때까지 조회 방식으로 대신합니다 (자동 재접속 중)")
                self._was_ok = ok
                if time.time() - last_report >= 600:
                    last_report = time.time()
                    print(self.status_text())
            except Exception as e:
                print(f"[🔌 상태 확인 오류] {e}")

    def status_text(self):
        k, u, c = self.klines.conn, self.user.conn, self.klines.cmp
        lines = [f"🔌 웹소켓 [{self.mode}] {datetime.now().strftime('%H:%M')}",
                 f"   차트: {'연결됨' if self.chart_ok() else '끊김'} | 메시지 {k.msgs:,} | 재접속 {k.reconnects}회",
                 f"   계좌: {'연결됨' if u.connected else '끊김'}{' · 로그인' if self.user.logged_in else ' · 로그인 안 됨'}"
                 f"{' · 확인됨' if self.user.verified else ' · 알림 대기'} | 알림 {self.user.events} | 재접속 {u.reconnects}회"]
        if self.mode == 'shadow':
            lines.append(f"   비교: 차트 {c['checks']}회 중 끝난 봉 불일치 {c['closed_bad']}회"
                         f" (진행 중 봉 최대 차이 {c['live_max_pct']:.3f}%) | 포지션 변화 알림 {self.user.hits}회 성공"
                         f" / 놓침 {self.user.misses}회")
        return '\n'.join(lines)


# ==================== OKX API ====================
class OKXAPI:
    """OKX USDT 무기한(SWAP) 선물 API.

    ⭐ 봇·화면 코드는 OKX 때와 '같은 함수 이름, 같은 반환 모양'으로 부른다.
       (수량은 코인 개수, 심볼은 'BTC/USDT', 체결 기록은 OKX userTrades 모양)
       OKX 고유 규칙(계약 수 단위, 'BTC-USDT-SWAP', 알고 주문)은 이 클래스 안에서만 바꾼다.

    · 주문 수량: OKX 는 '계약 수'(sz)로 주문한다. 1계약 = ctVal 코인 (예: BTC 0.01, ETH 0.1, DOGE 1000)
      → 봇이 준 코인 수량을 계약 수로 바꿔 주문하고, 포지션도 코인 수량으로 바꿔 돌려준다.
      거래소 정보(ctVal)를 못 받았으면 주문하지 않는다 (잘못 계산하면 수량이 100배가 될 수 있음).
    · 모의거래(데모): 주소는 같고 헤더 x-simulated-trading: 1 을 붙인다. 차트는 항상 실거래 시세.
    · 포지션 모드: 단방향(net_mode)·양방향(long_short_mode) 모두 지원.
    """

    ws = None
    ws_mode = 'off'
    _last_rest_amt = None
    _balance_cache = None
    _balance_cache_time = 0

    BASE_URL = "https://www.okx.com"
    TP_CLIENT_PREFIX = 'bottp'   # 봇이 건 TP 표시 (OKX 는 주문번호에 영문·숫자만 허용)

    def __init__(self, api_key, api_secret, passphrase='', testnet=True):
        self.api_key = api_key or ''
        self.api_secret = api_secret or ''
        self.passphrase = passphrase or ''
        self.testnet = testnet

        self.base_url = self.BASE_URL
        self.chart_url = self.BASE_URL

        self.session = self._new_session(demo=testnet)          # 주문·계좌 (모의거래면 데모 헤더)
        self.chart_session = self._new_session(demo=False)      # 차트·펀딩비율 (항상 실거래 시세)

        self._position_cache = None
        self._position_cache_time = 0
        self._position_cache_ttl = 1.0
        self._position_cache_lock = threading.Lock()

        self._klines_cache = {}
        self._klines_cache_ttl = 5
        self._klines_cache_lock = threading.Lock()

        self._balance_cache = None
        self._balance_cache_time = 0

        self._inst = {}               # 'BTCUSDT' -> 거래소 정보 dict
        self._inst_loaded_at = 0
        self._inst_try_at = 0
        self._inst_lock = threading.Lock()

        self.pos_mode = 'net_mode'    # 계정 설정에서 읽음
        self.acct_lv = None

        self.ws = None
        self.ws_mode = 'off'
        self._last_rest_amt = None

        self.time_offset = 0
        self._sync_time()
        self._load_account_config()

    # ---------------------------------------------------------------- 기본 통신
    def _new_session(self, demo):
        s = requests.Session()
        s.headers.update({'Content-Type': 'application/json', 'Accept': 'application/json'})
        if demo:
            s.headers.update({'x-simulated-trading': '1'})
        return s

    def _sync_time(self):
        """OKX 서버 시간과 동기화 (서명 시각이 30초 넘게 틀리면 거절됨)"""
        try:
            r = self.chart_session.get(f"{self.base_url}/api/v5/public/time", timeout=10)
            server_time = int(r.json()['data'][0]['ts'])
            self.time_offset = server_time - int(time.time() * 1000)
            print(f"⏰ 시간 동기화 완료: 오프셋 {self.time_offset}ms")
        except Exception as e:
            print(f"⚠️ 시간 동기화 실패: {e}")
            self.time_offset = 0

    def _iso_ts(self):
        t = time.time() + self.time_offset / 1000
        return time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime(t)) + f".{int(t * 1000) % 1000:03d}Z"

    def _okx_call(self, method, path, params=None, body=None, signed=False, quiet=False, chart=False):
        """OKX 호출 → (data 목록, 오류 dict). 성공이면 오류는 None.

        OKX 응답: {"code": "0", "msg": "", "data": [...]}. 주문 거절은 data[0].sCode / sMsg 에 사유.
        """
        sess = self.chart_session if chart else self.session
        query = ('?' + urlencode({k: v for k, v in (params or {}).items() if v is not None})) if params else ''
        request_path = path + query
        body_str = json.dumps(body, separators=(',', ':')) if body is not None else ''
        headers = {}
        if signed:
            if not (self.api_key and self.api_secret and self.passphrase):
                err = {'code': 'NO_KEY', 'msg': 'API 키·시크릿·패스프레이즈 중 비어 있는 것이 있음'}
                self._remember_error(err)
                return None, err
            ts = self._iso_ts()
            pre = f"{ts}{method.upper()}{request_path}{body_str}"
            sign = base64.b64encode(hmac.new(self.api_secret.encode('utf-8'), pre.encode('utf-8'),
                                             hashlib.sha256).digest()).decode()
            headers = {'OK-ACCESS-KEY': self.api_key, 'OK-ACCESS-SIGN': sign,
                       'OK-ACCESS-TIMESTAMP': ts, 'OK-ACCESS-PASSPHRASE': self.passphrase}
        try:
            url = f"{self.base_url}{request_path}"
            if method.upper() == 'GET':
                resp = sess.get(url, headers=headers, timeout=10)
            else:
                resp = sess.post(url, data=body_str, headers=headers, timeout=10)
        except requests.exceptions.ConnectionError:
            print("🔌 연결 끊김! 2초 후 재시도...")
            time.sleep(2)
            if chart:
                self.chart_session = self._new_session(demo=False)
            else:
                self.session = self._new_session(demo=self.testnet)
            err = {'code': 'NET', 'msg': '인터넷 연결 끊김'}
            self._remember_error(err)
            return None, err
        except requests.exceptions.Timeout:
            print("⏰ 타임아웃! 다음 루프 재시도...")
            err = {'code': 'TIMEOUT', 'msg': '응답 시간 초과'}
            self._remember_error(err)
            return None, err
        except Exception as e:
            print(f"API 오류: {e}")
            err = {'code': None, 'msg': str(e)}
            self._remember_error(err)
            return None, err

        try:
            j = resp.json()
        except ValueError:
            err = {'code': None, 'msg': resp.text[:200], 'http': resp.status_code}
            if not quiet:
                print(f"API 오류 (HTTP {resp.status_code}): {resp.text[:200]}")
            self._remember_error(err)
            return None, err

        code = str(j.get('code', ''))
        data = j.get('data')
        if code == '0' and resp.status_code == 200:
            return (data if isinstance(data, list) else ([] if data is None else [data])), None

        # 실패 → 사유 정리 (주문 거절은 data[0].sCode 에 진짜 사유가 있음)
        scode, smsg = code, j.get('msg', '')
        if isinstance(data, list) and data and isinstance(data[0], dict) and str(data[0].get('sCode', '0')) != '0':
            scode, smsg = str(data[0].get('sCode')), data[0].get('sMsg', '') or smsg
        try:
            icode = int(scode)
        except (TypeError, ValueError):
            icode = scode
        err = {'code': icode, 'msg': smsg, 'http': resp.status_code}
        if icode in (50102, 50112):          # 시각이 틀림
            print("⚠️ 시간 오류! 재동기화...")
            self._sync_time()
        elif icode == 50011 or resp.status_code == 429:
            print("⚠️ 요청 제한(OKX)! 2초 대기...")
            time.sleep(2)
        elif not quiet:
            print(f"API 오류: {err}")
        self._remember_error(err)
        return None, err

    def _get(self, path, params=None, signed=True, quiet=False, chart=False):
        data, _ = self._okx_call('GET', path, params=params, signed=signed, quiet=quiet, chart=chart)
        return data

    def _post(self, path, body, quiet=False):
        data, _ = self._okx_call('POST', path, body=body, signed=True, quiet=quiet)
        return data

    def _request(self, method, endpoint, params=None, signed=False, quiet=False):
        """(예전 호환) OKX 주소를 바로 부를 때. 데이터 목록 또는 None"""
        if method.upper() == 'GET':
            return self._get(endpoint, params=params, signed=signed, quiet=quiet)
        return self._post(endpoint, params or {}, quiet=quiet)

    # ---------------------------------------------------------------- 계정 설정
    def _load_account_config(self):
        """포지션 모드(단방향/양방향)와 계정 모드 확인. 키가 없으면 건너뜀"""
        if not (self.api_key and self.api_secret and self.passphrase):
            return
        cfg = self._get('/api/v5/account/config', quiet=True)
        if not cfg:
            err = self.last_order_error() or {}
            print(f"⚠️ OKX 계정 설정 조회 실패: {err.get('msg')} (코드 {err.get('code')})")
            hint = self.ORDER_HINTS.get(err.get('code'))
            if hint:
                print(f"   💡 {hint}")
            return
        c = cfg[0]
        self.pos_mode = c.get('posMode') or 'net_mode'
        self.acct_lv = str(c.get('acctLv', ''))
        lv_text = {'1': '간편(Spot) — ❌ 선물 거래 불가', '2': '현물·선물(단일 통화 증거금)',
                   '3': '다중 통화 증거금', '4': '포트폴리오 증거금'}.get(self.acct_lv, self.acct_lv)
        print(f"🏦 OKX 계정: 모드 {lv_text} | 포지션 모드 "
              f"{'단방향(net)' if self.pos_mode == 'net_mode' else '양방향(long/short)'}")
        if self.acct_lv == '1':
            print("   ❌ 지금 계정 모드로는 선물을 거래할 수 없습니다. OKX 웹/앱 → 거래 설정 → 계정 모드를 "
                  "'현물·선물(Spot and futures)' 이상으로 바꾸세요.")

    def _hedge(self):
        return self.pos_mode == 'long_short_mode'

    # ---------------------------------------------------------------- 거래소 정보 (계약 단위)
    def _load_exchange_info(self, force=False):
        """SWAP 상품 정보 (계약 크기 ctVal, 수량 단위 lotSz, 최소 minSz, 호가 tickSz). 6시간마다 갱신"""
        now = time.time()
        if not force and self._inst and now - self._inst_loaded_at < 6 * 3600:
            return
        if not force and not self._inst and now - self._inst_try_at < 30:
            return
        with self._inst_lock:
            if not force and self._inst and now - self._inst_loaded_at < 6 * 3600:
                return
            self._inst_try_at = now
            # 모의거래는 상품 목록이 다를 수 있어 주문 서버(데모 헤더) 기준으로 받는다
            rows = self._get('/api/v5/public/instruments', params={'instType': 'SWAP'}, signed=False, quiet=True)
            if not rows:
                if not self._inst:
                    print("⚠️ OKX 상품 정보(계약 크기) 로드 실패 → 30초 뒤 다시 시도. 그동안 주문은 하지 않습니다")
                return
            inst = {}
            for r in rows:
                if r.get('settleCcy') != 'USDT' or r.get('ctType', 'linear') != 'linear':
                    continue
                inst[okx_sym(r['instId'])] = {
                    'instId': r['instId'], 'ctVal': r.get('ctVal') or '1', 'lotSz': r.get('lotSz') or '1',
                    'minSz': r.get('minSz') or r.get('lotSz') or '1', 'tickSz': r.get('tickSz') or '0.0001',
                    'state': r.get('state', 'live'), 'maxMktSz': r.get('maxMktSz'),
                    'lever': r.get('lever') or '', 'cat': str(r.get('instCategory') or '1'),
                    'rule': r.get('ruleType') or 'normal', 'listTime': r.get('listTime') or '0',
                }
            if inst:
                self._inst = inst
                self._inst_loaded_at = now
                print(f"✅ OKX 상품 정보 로드: USDT 무기한 {len(inst)}개 (계약 크기·수량·호가 단위)")

    def _info(self, symbol):
        self._load_exchange_info()
        return self._inst.get(symbol.replace('/', '').upper())

    def is_tradable(self, symbol):
        """이 서버(모의/실거래)에서 지금 거래되는 USDT 무기한인지. True / False / None(모름)"""
        self._load_exchange_info()
        if not self._inst:
            return None
        i = self._inst.get(symbol.replace('/', '').upper())
        return bool(i and i.get('state') == 'live')

    CAT_TEXT = {'1': '코인', '3': '주식', '4': '원자재'}

    def all_symbols(self):
        """이 서버에서 지금 거래되는 USDT 무기한 전부 → ['BTC/USDT', …] (코인 먼저, 이름순)"""
        self._load_exchange_info()
        rows = [(v.get('cat') != '1', k) for k, v in self._inst.items() if v.get('state') == 'live']
        return [f"{k[:-4]}/USDT" for _, k in sorted(rows)]

    def coin_kind(self, symbol):
        """'코인' / '주식' / '원자재' (+ ' · 프리마켓')"""
        i = self._info(symbol) or {}
        t = self.CAT_TEXT.get(i.get('cat'), '기타')
        return t + (' · 프리마켓' if i.get('rule') == 'pre_market' else '')

    def max_leverage(self, symbol):
        i = self._info(symbol) or {}
        try:
            return int(float(i.get('lever') or 0)) or None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _dec(x):
        from decimal import Decimal
        return Decimal(str(x))

    def _coin_step(self, info):
        return self._dec(info['lotSz']) * self._dec(info['ctVal'])

    def _to_contracts(self, symbol, qty_coin):
        """코인 수량 → 계약 수 문자열 (lotSz 배수로 내림). 거래소 정보가 없으면 None"""
        from decimal import ROUND_DOWN
        info = self._info(symbol)
        if not info:
            return None
        lot = self._dec(info['lotSz'])
        c = self._dec(qty_coin) / self._dec(info['ctVal'])
        # 1e-9 여유: 0.29999999… 처럼 부동소수점 오차로 한 단위 덜 나가지 않게
        n = ((c / lot) + self._dec('1e-9')).to_integral_value(rounding=ROUND_DOWN)
        sz = n * lot
        return format(sz.normalize(), 'f') if sz != 0 else '0'

    def _contracts_to_coin(self, symbol, contracts):
        info = self._info(symbol)
        ct = float(info['ctVal']) if info else 1.0
        return float(contracts) * ct

    def round_qty(self, symbol, qty):
        """주문 수량(코인)을 OKX 단위(lotSz × ctVal)의 배수로 내림 → (문자열, 숫자)"""
        from decimal import ROUND_DOWN
        info = self._info(symbol)
        if not info:
            return '0', 0.0
        step = self._coin_step(info)
        q = self._dec(qty)
        q = ((q / step) + self._dec('1e-9')).to_integral_value(rounding=ROUND_DOWN) * step
        s_ = format(q.normalize(), 'f') if q != 0 else '0'
        return s_, float(q)

    def qty_units(self, symbol):
        """코인의 주문 단위 정보 (코인 기준). src='거래소' 면 OKX 가 준 값"""
        info = self._info(symbol)
        if not info:
            # 거래소 정보를 못 받음 → 진입 불가로 표시되게 (0으로 나누지 않게 1 로)
            return {'step': '1', 'min': '1', 'tick': '0.0001', 'notional': 0.0, 'src': '예비값'}
        step = self._coin_step(info)
        mn = self._dec(info['minSz']) * self._dec(info['ctVal'])
        return {'step': format(step.normalize(), 'f'), 'min': format(mn.normalize(), 'f'),
                'tick': info['tickSz'], 'notional': 0.0, 'src': '거래소'}

    def min_qty(self, symbol):
        info = self._info(symbol)
        if not info:
            return float('inf')
        return float(self._dec(info['minSz']) * self._dec(info['ctVal']))

    def round_price(self, symbol, price):
        """tickSz 배수로 가격 반올림 → 문자열"""
        from decimal import ROUND_HALF_UP
        info = self._info(symbol)
        tick = self._dec(info['tickSz'] if info else '0.0001')
        steps = (self._dec(price) / tick).quantize(self._dec('1'), rounding=ROUND_HALF_UP)
        result = steps * tick
        decimals = max(0, -tick.normalize().as_tuple().exponent)
        return f"{result:.{decimals}f}"

    # ---------------------------------------------------------------- 잔고
    def get_balance(self):
        """USDT 잔고 (5초 캐시, 웹소켓 'on' 이면 30초 + 변화 알림 시 즉시)"""
        ttl = 5
        if self.ws is not None and self.ws_mode == 'on' and self.ws.user.healthy():
            ttl = 30
        if self._balance_cache is not None and time.time() - self._balance_cache_time < ttl:
            return self._balance_cache
        rows = self._get('/api/v5/account/balance', params={'ccy': 'USDT'}, quiet=True)
        if rows:
            bal = None
            for d in rows[0].get('details', []) or []:
                if d.get('ccy') == 'USDT':
                    for k in ('cashBal', 'eq', 'availBal'):
                        try:
                            if d.get(k) not in (None, ''):
                                bal = float(d[k]); break
                        except (TypeError, ValueError):
                            pass
            self._balance_cache = bal if bal is not None else 0.0
            self._balance_cache_time = time.time()
            return self._balance_cache
        return self._balance_cache if self._balance_cache is not None else 0.0

    def invalidate_balance_cache(self):
        if self.ws_mode == 'on':
            self._balance_cache_time = 0

    # ---------------------------------------------------------------- 사용량 (OKX 는 헤더로 안 알려줌)
    def used_weight(self, which):
        return None

    def _slow(self, which):
        return 1

    # ---------------------------------------------------------------- 웹소켓
    def start_websockets(self, pairs_fn, mode=None):
        mode = mode or WEBSOCKET_MODE
        if mode == 'off' or self.ws is not None:
            return None
        if not WS_AVAILABLE:
            if _WS_INSTALLING:
                def _later():
                    for _ in range(80):
                        time.sleep(5)
                        if WS_AVAILABLE:
                            self.start_websockets(pairs_fn, mode)
                            return
                        if not _WS_INSTALLING:
                            return
                threading.Thread(target=_later, daemon=True).start()
            return None
        self.ws_mode = mode
        self.ws = WSManager(self, mode, pairs_fn)
        self.ws.start()
        return self.ws

    # ---------------------------------------------------------------- 차트
    def get_klines(self, symbol, interval, limit=None):
        """차트 데이터 (항상 실거래 시세). 웹소켓 'on' 이면 웹소켓 값, 안 되면 조회."""
        limit = SIGNAL_BARS if limit is None else limit
        ws = self.ws
        if ws is not None and self.ws_mode == 'on':
            df = ws.klines.get(symbol, interval, limit)
            if df is not None:
                key = (symbol, interval)
                chk = self.__dict__.setdefault('_ws_spot', {})
                if limit >= 100 and time.time() - chk.get(key, 0) > 300:
                    chk[key] = time.time()
                    rest = self._rest_klines(symbol, interval, limit)
                    if rest is not None:
                        bad0 = ws.klines.cmp['closed_bad']
                        ws.klines.compare(symbol, interval, rest)
                        if ws.klines.cmp['closed_bad'] > bad0:
                            print(f"⚠️ [웹소켓 점검] {symbol} 차트가 조회 값과 다름 → 조회 값 사용 + 다시 채움")
                            with ws.klines.lock:
                                ws.klines.need_seed.add((symbol.replace('/', '').upper(), interval))
                            return rest
                return df
        df = self._rest_klines(symbol, interval, limit)
        if ws is not None and self.ws_mode == 'shadow' and df is not None and limit >= 100:
            try:
                ws.klines.compare(symbol, interval, df)
            except Exception as e:
                print(f"[🔌 비교 오류] {e}")
        return df

    def _rest_klines(self, symbol, interval, limit=None, fresh=False):
        """차트 데이터를 조회(REST)로 — 실거래 시세. OKX 는 한 번에 300개까지라 나눠서 받는다"""
        limit = int(SIGNAL_BARS if limit is None else limit)
        cache_key = f"{symbol}_{interval}_{limit}"
        with self._klines_cache_lock:
            now = time.time()
            if not fresh and cache_key in self._klines_cache:
                cached_data, cached_time = self._klines_cache[cache_key]
                if (now - cached_time) < self._klines_cache_ttl:
                    return cached_data.copy()
        bar = _OKX_BAR.get(interval)
        if not bar:
            print(f"차트 데이터 오류: OKX 에 없는 봉 간격 {interval}")
            return None
        inst = okx_inst(symbol)
        rows, after = [], None
        try:
            for _ in range(5):
                need = min(300, limit - len(rows))
                if need <= 0:
                    break
                params = {'instId': inst, 'bar': bar, 'limit': need}
                if after:
                    params['after'] = after
                data = self._get('/api/v5/market/candles', params=params, signed=False, quiet=True, chart=True)
                if data is None:
                    if not rows:
                        return None
                    break
                if not data:
                    break
                rows += data
                after = data[-1][0]        # 가장 오래된 봉 시각 → 그보다 이전 것
                if len(data) < need:
                    break
            if not rows:
                return None
            recs = {}
            for k in rows:
                recs[int(k[0])] = [int(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4]),
                                   float(k[6] if len(k) > 6 else k[5])]
            df = pd.DataFrame(sorted(recs.values()), columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
            df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
            df.set_index('timestamp', inplace=True)
            df = df.iloc[-limit:]
            with self._klines_cache_lock:
                self._klines_cache[cache_key] = (df, time.time())
            return df.copy()
        except Exception as e:
            print(f"차트 데이터 가져오기 오류: {e}")
        return None

    # ---------------------------------------------------------------- 레버리지 / 마진
    def set_leverage(self, symbol, leverage):
        inst = okx_inst(symbol)
        sides = ['long', 'short'] if self._hedge() else [None]
        ok = True
        for ps in sides:
            body = {'instId': inst, 'lever': str(int(leverage)), 'mgnMode': 'isolated'}
            if ps:
                body['posSide'] = ps
            if self._post('/api/v5/account/set-leverage', body, quiet=True) is None:
                ok = False
                print(f"[⚠️ 레버리지 설정 실패] {symbol}: {self.last_order_error()}")
        if ok:
            self.__dict__.setdefault('_lev_set', {})[symbol] = int(leverage)
        return ok

    def ensure_leverage(self, symbol, leverage):
        if self.__dict__.get('_lev_set', {}).get(symbol) == int(leverage):
            return True
        return self.set_leverage(symbol, leverage)

    def set_margin_type(self, symbol, margin_type='ISOLATED'):
        """OKX 는 주문마다 격리(isolated)를 지정하므로 따로 바꿀 것이 없다"""
        return True

    # ---------------------------------------------------------------- 오류 기억 (스레드별)
    def _remember_error(self, err):
        if not hasattr(self, '_tls'):
            self._tls = threading.local()
        self._tls.last_error = err

    def last_order_error(self):
        return getattr(getattr(self, '_tls', None), 'last_error', None)

    ORDER_HINTS = {
        50101: 'API 키가 지금 모드와 다름 → 모의거래 키는 TESTNET=True, 실거래 키는 TESTNET=False',
        50102: 'PC 시계가 맞지 않음 → 윈도우 시간 동기화',
        50103: 'API 키 헤더 오류 → 키 확인', 50105: '패스프레이즈(Passphrase)가 틀림',
        50111: 'API 키가 틀림', 50113: '시크릿 키가 틀림(서명 오류)', 50110: 'API 키에 허용되지 않은 IP',
        50120: 'API 키에 거래 권한 없음 → OKX API 키 설정에서 Trade 권한',
        51010: '계정 모드가 간편(Spot) → OKX 거래 설정에서 계정 모드를 현물·선물로',
        51000: '주문 값 오류', 51001: '이 서버(모의/실거래)에 없는 코인',
        51008: '증거금(잔고) 부족', 51004: '이 레버리지에서 허용되는 최대 포지션 초과',
        51020: '주문 수량이 최소 수량보다 작음', 51121: '수량이 주문 단위의 배수가 아님',
        51169: '줄일 포지션이 없음 (이미 청산됨)', 51202: '시장가 최대 수량 초과',
        'NO_INST': 'OKX 상품 정보(계약 크기)를 못 받아 주문 보류 — 잠시 후 자동 재시도',
        'NO_KEY': '1_config.py 의 API 키·시크릿·패스프레이즈를 모두 넣으세요',
    }

    # ---------------------------------------------------------------- 주문
    def _place(self, symbol, side, sz, reduce_only=False, pos_side=None, cl_id=None):
        """계약 수(sz) 로 시장가 주문 → OKX 응답 data[0] 또는 None.
        OKX 는 시장가 1회 최대 계약 수(maxMktSz)가 있어서 넘으면 나눠서 보낸다 (거절 51202 방지)"""
        info = self._info(symbol) or {}
        mx = self._dec(info['maxMktSz']) if info.get('maxMktSz') not in (None, '', '0') else None
        if mx is not None and self._dec(sz) > mx:
            from decimal import ROUND_DOWN
            lot = self._dec(info.get('lotSz') or '1')
            chunk = (mx / lot).to_integral_value(rounding=ROUND_DOWN) * lot
            left, res = self._dec(sz), []
            while left > 0:
                part = min(left, chunk)
                r = self._place_one(symbol, side, format(part.normalize(), 'f'), reduce_only, pos_side, None)
                if r is None:
                    break
                res.append(r)
                left -= part
            if not res:
                return None
            print(f"[✂️ 나눠서 주문] {symbol}: {sz}계약 → 시장가 최대 {mx}계약씩 {len(res)}번"
                  + ("" if left <= 0 else f" (남은 {left}계약 실패)"))
            out = dict(res[-1])
            out['_parts'] = [x.get('ordId') for x in res]
            return out
        return self._place_one(symbol, side, sz, reduce_only, pos_side, cl_id)

    def _place_one(self, symbol, side, sz, reduce_only=False, pos_side=None, cl_id=None):
        body = {'instId': okx_inst(symbol), 'tdMode': 'isolated', 'side': side.lower(),
                'ordType': 'market', 'sz': str(sz)}
        if self._hedge():
            body['posSide'] = pos_side or ('long' if side.lower() == 'buy' else 'short')
        elif reduce_only:
            body['reduceOnly'] = True
        if cl_id:
            body['clOrdId'] = cl_id
        data = self._post('/api/v5/trade/order', body)
        return data[0] if data else None

    def _order_as_binance(self, symbol, od, fallback_side=None):
        """OKX 주문 정보 → OKX 주문 모양 (봇이 avgPrice·orderId·executedQty·status 를 읽음)"""
        st = {'filled': 'FILLED', 'partially_filled': 'PARTIALLY_FILLED', 'live': 'NEW',
              'canceled': 'CANCELED', 'mmp_canceled': 'CANCELED'}.get(od.get('state'), str(od.get('state', '')).upper())
        try:
            ex = self._contracts_to_coin(symbol, od.get('accFillSz') or 0)
        except (TypeError, ValueError):
            ex = 0.0
        return {
            'orderId': od.get('ordId'), 'clientOrderId': od.get('clOrdId', ''),
            'symbol': symbol.replace('/', '').upper(),
            'side': str(od.get('side') or fallback_side or '').upper(),
            'type': str(od.get('ordType', 'market')).upper(),
            'status': st, 'avgPrice': od.get('avgPx') or '', 'executedQty': str(ex),
            'updateTime': int(od.get('uTime') or od.get('fillTime') or 0),
        }

    def get_order(self, symbol, order_id):
        rows = self._get('/api/v5/trade/order', params={'instId': okx_inst(symbol), 'ordId': str(order_id)}, quiet=True)
        if not rows:
            return None
        return self._order_as_binance(symbol, rows[0])

    def _after_order(self, symbol, r, side):
        """주문 직후 체결가를 붙여서 OKX 모양으로 돌려준다 (시장가는 거의 바로 체결)"""
        out = {'orderId': r.get('ordId'), 'clientOrderId': r.get('clOrdId', ''),
               'symbol': symbol.replace('/', '').upper(), 'side': side.upper(), 'status': 'NEW', 'avgPrice': ''}
        parts = r.get('_parts') or [r.get('ordId')]
        for _ in range(3):
            time.sleep(0.25)
            ods = [self.get_order(symbol, oid) for oid in parts]
            if all(od and od.get('avgPrice') for od in ods):
                if len(ods) == 1:
                    return ods[0]
                q = sum(float(od['executedQty']) for od in ods)
                avg = sum(float(od['avgPrice']) * float(od['executedQty']) for od in ods) / q if q else 0.0
                return dict(ods[-1], avgPrice=str(avg), executedQty=str(q))
        return out

    def create_order(self, symbol, side, quantity, position_side=None, reduce_only=False):
        self._remember_error(None)
        info = self._info(symbol)
        if not info:
            self._remember_error({'code': 'NO_INST', 'msg': 'OKX 상품 정보(계약 크기) 없음 → 주문 보류'})
            print(f"주문 보류: {symbol} — OKX 상품 정보를 아직 못 받음")
            return None
        sz = self._to_contracts(symbol, quantity)
        if sz is None or float(sz) <= 0 or self._dec(sz) < self._dec(info['minSz']):
            mq = self.min_qty(symbol)
            print(f"주문 수량 부족: {quantity} → 계약 {sz} (최소 {info['minSz']}계약 = {mq}개)")
            self._remember_error({'code': 'MIN_QTY', 'msg': f'수량 {quantity}이 최소 수량 {mq}보다 작음'})
            return None
        pos_side = None
        if self._hedge():
            if reduce_only:
                pos_side = 'long' if side.upper() == 'SELL' else 'short'
            else:
                pos_side = 'long' if side.upper() == 'BUY' else 'short'
        r = self._place(symbol, side, sz, reduce_only=reduce_only, pos_side=pos_side)
        if r is None:
            print(f"주문 실패: {symbol} {side} {quantity} (계약 {sz})")
            return None
        self.invalidate_position_cache()
        return self._after_order(symbol, r, side)

    def tp_error_text(self):
        e = getattr(self, '_tp_error', None) or {}
        return f"{e.get('msg', '응답 없음')} (코드 {e.get('code')})"

    @staticmethod
    def _clean_id(cid, n=32):
        import re as _re
        return _re.sub(r'[^A-Za-z0-9]', '', str(cid))[:n]

    def create_tp_order(self, symbol, position_side, stop_price, quantity=None, client_id=None):
        """🔥 거래소 측 TP 주문 (OKX 알고 주문 conditional, 도달하면 시장가로 전량 청산)

        1) closeFraction=1 (포지션 전부)  2) 안 되면 계약 수 + reduceOnly
        이미 같은 TP 가 걸려 있으면(중복 거절) 성공으로 본다.
        """
        inst = okx_inst(symbol)
        side = 'sell' if position_side == 'long' else 'buy'
        trig = self.round_price(symbol, stop_price)
        cid = self._clean_id(client_id or f"{self.TP_CLIENT_PREFIX}{okx_sym(inst)[:10]}{int(time.time() * 1000)}")
        if not cid.startswith(self.TP_CLIENT_PREFIX):
            cid = (self.TP_CLIENT_PREFIX + cid)[:32]
        base = {'instId': inst, 'tdMode': 'isolated', 'side': side, 'ordType': 'conditional',
                'tpTriggerPx': trig, 'tpOrdPx': '-1', 'tpTriggerPxType': 'last'}
        if self._hedge():
            base['posSide'] = position_side
        else:
            base['reduceOnly'] = True
        self._tp_error = None
        first_err = None
        for attempt_cid in (cid, (cid[:19] + str(int(time.time() * 1000))[-13:])[:32]):
            r = self._post('/api/v5/trade/order-algo', dict(base, closeFraction='1', algoClOrdId=attempt_cid), quiet=True)
            if r:
                return r[0]
            first_err = first_err or self.last_order_error() or {}
            # 계약 수 지정 방식
            if quantity is None:
                pos = self.get_position(symbol)
                quantity = abs(float(pos['amount'])) if pos else None
            if quantity:
                sz = self._to_contracts(symbol, quantity)
                if sz and float(sz) > 0:
                    r = self._post('/api/v5/trade/order-algo', dict(base, sz=sz, algoClOrdId=attempt_cid), quiet=True)
                    if r:
                        return r[0]
            if self.has_open_tp(symbol) is True:      # 이미 걸려 있음 (중복 거절)
                return {'algoId': 'existing', 'algoClOrdId': cid}
        self._tp_error = self.last_order_error() or first_err
        print(f"[⚠️ TP 주문 실패] {symbol}: {self._tp_error}")
        return None

    def _pending_algos(self, symbol):
        """대기 중인 알고 주문 (conditional + oco). 조회 실패면 None"""
        out = []
        for ot in ('conditional', 'oco'):
            rows = self._get('/api/v5/trade/orders-algo-pending',
                             params={'instType': 'SWAP', 'instId': okx_inst(symbol), 'ordType': ot}, quiet=True)
            if rows is None:
                return None
            out += rows
        return out

    def cancel_all_orders(self, symbol):
        """심볼의 모든 대기 주문 취소 — 일반 주문 + 알고(TP) 주문 둘 다"""
        inst = okx_inst(symbol)
        ok = True
        pend = self._get('/api/v5/trade/orders-pending', params={'instType': 'SWAP', 'instId': inst}, quiet=True)
        if pend:
            for i in range(0, len(pend), 20):
                if self._post('/api/v5/trade/cancel-batch-orders',
                              [{'instId': inst, 'ordId': o['ordId']} for o in pend[i:i + 20]], quiet=True) is None:
                    ok = False
        elif pend is None:
            ok = False
        algos = self._pending_algos(symbol)
        if algos:
            for i in range(0, len(algos), 10):
                if self._post('/api/v5/trade/cancel-algos',
                              [{'instId': inst, 'algoId': a['algoId']} for a in algos[i:i + 10]], quiet=True) is None:
                    ok = False
        elif algos is None:
            ok = False
        return {'code': '0'} if ok else None

    def has_open_tp(self, symbol):
        """이미 걸려 있는 TP(익절) 대기 주문이 있는지. True / False / None(조회 실패)"""
        try:
            algos = self._pending_algos(symbol)
            if algos is None:
                self._tp_query_err = self.last_order_error() or {}
                return None
            return any(str(a.get('tpTriggerPx') or '') not in ('', '0') for a in algos)
        except Exception as e:
            print(f"[대기주문 조회 실패] {symbol}: {e}")
            return None

    # ---------------------------------------------------------------- 포지션
    def _fetch_positions(self, quiet=False):
        """OKX 포지션 목록 (SWAP). 실패 시 None, 없으면 []"""
        return self._get('/api/v5/account/positions', params={'instType': 'SWAP'}, quiet=quiet)

    def _signed_contracts(self, p):
        try:
            a = float(p.get('pos') or 0)
        except (TypeError, ValueError):
            return 0.0
        if p.get('posSide') == 'short':
            return -abs(a)
        if p.get('posSide') == 'long':
            return abs(a)
        return a

    def positions_raw(self, quiet=False):
        """OKX positionRisk 모양의 전체 포지션 목록 (화면의 '전체 종료' 등이 씀). 실패 시 None"""
        rows = self._fetch_positions(quiet=quiet)
        if rows is None:
            return None
        out = []
        for p in rows:
            sym = okx_sym(p.get('instId', ''))
            amt = self._signed_contracts(p)
            if not amt:
                continue
            out.append({'symbol': sym, 'positionAmt': str(self._contracts_to_coin(sym, amt)),
                        'entryPrice': p.get('avgPx') or '0', 'markPrice': p.get('markPx') or '0',
                        'unRealizedProfit': p.get('upl') or '0', 'leverage': p.get('lever') or '1'})
        return out

    def get_position(self, symbol):
        ttl = self._position_cache_ttl
        ws = self.ws
        if ws is not None and self.ws_mode == 'on':
            ttl = max(ttl, 5.0 if ws.user.healthy() else 3.0)
        with self._position_cache_lock:
            now = time.time()
            if self._position_cache is not None and (now - self._position_cache_time) < ttl:
                positions = self._position_cache
            elif now < self.__dict__.get('_pos_fail_until', 0):
                if self._position_cache is not None and (now - self._position_cache_time) < 30:
                    positions = self._position_cache
                else:
                    return None
            else:
                positions = self._fetch_positions()
                if positions is not None:
                    self._position_cache = positions
                    self._position_cache_time = now
                    if self.__dict__.get('_pos_fails'):
                        print(f"✅ 포지션 조회 복구 (실패 {self._pos_fails}번 뒤)")
                    self._pos_fails = 0
                    if ws is not None:
                        self._check_position_changes(positions)
                else:
                    self._pos_fails = self.__dict__.get('_pos_fails', 0) + 1
                    self._pos_fail_until = now + min(15.0, 1.5 * 2 ** (self._pos_fails - 1))
                    if self._position_cache is not None and (now - self._position_cache_time) < 30:
                        positions = self._position_cache
                    else:
                        return None

        if positions is None:
            return None
        want = symbol.replace('/', '').upper()
        for p in positions:
            if okx_sym(p.get('instId', '')) != want:
                continue
            c = self._signed_contracts(p)
            if not c:
                continue
            amt = self._contracts_to_coin(symbol, abs(c))
            entry_price = float(p.get('avgPx') or 0)
            mark_price = float(p.get('markPx') or p.get('last') or entry_price or 0)
            leverage = int(float(p.get('lever') or 1))
            if entry_price > 0:
                if c > 0:
                    roi_pct = ((mark_price - entry_price) / entry_price) * 100 * leverage
                else:
                    roi_pct = ((entry_price - mark_price) / entry_price) * 100 * leverage
            else:
                roi_pct = 0.0
            return {
                'side': 'long' if c > 0 else 'short',
                'amount': amt,
                'entry_price': entry_price,
                'mark_price': mark_price,
                'leverage': leverage,
                'pnl': float(p.get('upl') or 0),
                'roi_pct': roi_pct,
                '_contracts': abs(c),
            }
        return False

    def _check_position_changes(self, positions):
        try:
            amt = {okx_sym(p.get('instId', '')): self._signed_contracts(p) for p in positions}
            prev = self._last_rest_amt
            self._last_rest_amt = amt
            if prev is None:
                return
            for s in set(amt) | set(prev):
                if abs(amt.get(s, 0.0) - prev.get(s, 0.0)) > 1e-12:
                    self.ws.user.note_rest_change(s)
        except Exception:
            pass

    def get_trade_price(self, symbol):
        """주문 서버의 최종 체결가 (모의거래면 모의거래 가격). 1초 캐시, 실패 시 None"""
        sc = symbol.replace('/', '').upper()
        cache = self.__dict__.setdefault('_trade_px', {})
        hit = cache.get(sc)
        if hit and time.time() - hit[1] < 1.0:
            return hit[0]
        rows = self._get('/api/v5/market/ticker', params={'instId': okx_inst(symbol)}, signed=False, quiet=True)
        try:
            px = float(rows[0]['last'])
        except (TypeError, KeyError, ValueError, IndexError):
            return None
        cache[sc] = (px, time.time())
        return px

    def invalidate_position_cache(self):
        with self._position_cache_lock:
            self._position_cache = None
            self._position_cache_time = 0

    def close_position(self, symbol):
        try:
            self.cancel_all_orders(symbol)
        except Exception:
            pass
        self.invalidate_position_cache()
        position = self.get_position(symbol)
        if position:
            side = 'SELL' if position['side'] == 'long' else 'BUY'
            # 포지션의 계약 수를 그대로 써서 단위 변환 오차 없이 전량 청산
            pos_side = position['side'] if self._hedge() else None
            r = self._place(symbol, side, format(self._dec(position['_contracts']).normalize(), 'f'),
                            reduce_only=True, pos_side=pos_side)
            self.invalidate_position_cache()
            if not r:
                print(f"주문 실패: {symbol} 청산 {side} {position['amount']}")
                again = self.get_position(symbol)
                if again is not None and not again:
                    print(f"[ℹ️] {symbol}: 거래소 TP 가 먼저 청산 — 봇 청산 주문은 취소됨 (반대 포지션 안 열림)")
                    return {'already_closed': True}
                return None
            return self._after_order(symbol, r, side)
        return True

    # ---------------------------------------------------------------- 주문 기록 · 청산 원인
    def _orders_history(self, symbol, since_ms):
        """체결된 주문 기록 (최근 7일). 최신이 앞. 실패 시 None"""
        rows = self._get('/api/v5/trade/orders-history',
                         params={'instType': 'SWAP', 'instId': okx_inst(symbol), 'state': 'filled',
                                 'begin': int(since_ms), 'limit': 100}, quiet=True)
        if rows is None:
            return None
        return sorted(rows, key=lambda o: int(o.get('fillTime') or o.get('uTime') or 0), reverse=True)

    def _positions_history(self, symbol, since_ms):
        rows = self._get('/api/v5/account/positions-history',
                         params={'instType': 'SWAP', 'instId': okx_inst(symbol), 'limit': 20}, quiet=True)
        if rows is None:
            return None
        return [r for r in rows if int(r.get('uTime') or 0) >= int(since_ms)]

    @staticmethod
    def _is_liq_order(o):
        return str(o.get('category', '')) in ('full_liquidation', 'partial_liquidation', 'adl')

    def _is_tp_order(self, o):
        return (bool(o.get('algoId')) or str(o.get('source', '')) in ('6', '7', '13')
                or str(o.get('algoClOrdId', '')).startswith(self.TP_CLIENT_PREFIX)
                or str(o.get('clOrdId', '')).startswith(self.TP_CLIENT_PREFIX))

    def get_close_reason(self, symbol, lookback_ms=10 * 60 * 1000, had_algo_tp=False, pos_side=None):
        """포지션이 왜 닫혔는지.  'tp' / 'manual' / 'liq' / 'not_closed' / None(모름)

        OKX 규칙:
          · 강제청산·ADL: 주문 category 가 full_liquidation / partial_liquidation / adl
            (포지션 기록 type 3·4·5 로도 확인)
          · 봇이 건 TP: 알고 주문으로 생긴 주문 → algoId 가 있거나 source 6·7·13
        """
        try:
            since = int(time.time() * 1000) + self.time_offset - int(lookback_ms)
            orders = self._orders_history(symbol, since)
            if orders is None:
                return None
            ph = self._positions_history(symbol, since) or []
            o = orders[0] if orders else None
            last_fill = int(o.get('fillTime') or o.get('uTime') or 0) if o else 0
            # 포지션 기록의 마지막이 강제청산이고, 그 뒤로 체결된 주문이 없으면 강제청산
            if ph and str(ph[0].get('type')) in ('3', '4', '5') and int(ph[0].get('uTime') or 0) >= last_fill - 2000:
                return 'liq'
            if o is None:
                return None
            if self._is_liq_order(o):
                return 'liq'
            if pos_side in ('long', 'short'):
                closing = 'sell' if pos_side == 'long' else 'buy'
                if str(o.get('side', '')).lower() != closing:
                    return 'not_closed'
            if self._is_tp_order(o):
                return 'tp'
            return 'manual'
        except Exception as e:
            print(f"[청산 원인 조회 실패] {symbol}: {e}")
            return None

    def last_liq_fill(self, symbol, lookback_ms=24 * 3600 * 1000):
        """마지막으로 체결된 주문이 강제청산(ADL 포함)이면 ('long'/'short', 시각ms), 아니면 None"""
        try:
            since = int(time.time() * 1000) + self.time_offset - int(lookback_ms)
            orders = self._orders_history(symbol, since) or []
            if orders and self._is_liq_order(orders[0]):
                o = orders[0]
                side = 'long' if str(o.get('side')).lower() == 'sell' else 'short'
                if o.get('posSide') in ('long', 'short'):
                    side = o['posSide']
                return side, int(o.get('fillTime') or o.get('uTime') or 0)
            ph = self._positions_history(symbol, since) or []
            if ph and str(ph[0].get('type')) in ('3', '4', '5'):
                t = int(ph[0].get('uTime') or 0)
                last_fill = int(orders[0].get('fillTime') or 0) if orders else 0
                if t >= last_fill - 1000:
                    d = str(ph[0].get('direction') or ph[0].get('posSide') or '')
                    return ('short' if d == 'short' else 'long'), t
        except Exception as e:
            print(f"[강제청산 기록 확인 실패] {symbol}: {e}")
        return None

    def last_tp_fill_ms(self, symbol, lookback_ms=2 * 3600 * 1000):
        """마지막으로 체결된 주문이 익절(TP)이면 그 시각(ms), 아니면 None"""
        try:
            since = int(time.time() * 1000) + self.time_offset - int(lookback_ms)
            orders = self._orders_history(symbol, since) or []
            if orders and self._is_tp_order(orders[0]):
                return int(orders[0].get('fillTime') or orders[0].get('uTime') or 0)
        except Exception as e:
            print(f"[익절 기록 확인 실패] {symbol}: {e}")
        return None

    # ---------------------------------------------------------------- 펀딩비
    def get_funding_rate(self, symbol):
        """현재 펀딩비율(%) + 다음 정산 시각(ms). 실패 시 (None, None)"""
        try:
            rows = self._get('/api/v5/public/funding-rate', params={'instId': okx_inst(symbol)},
                             signed=False, quiet=True, chart=True)
            d = rows[0]
            return float(d['fundingRate']) * 100, int(d.get('fundingTime') or d.get('nextFundingTime'))
        except Exception as e:
            print(f"[펀딩비율 조회 실패] {symbol}: {e}")
            return None, None

    def _bills(self, symbol=None, bill_type='8', start_ms=None, end_ms=None, max_pages=30):
        """계좌 기록 (type 8 = 펀딩비). 7일 넘으면 보관 기록(3개월)까지. 시간순. 실패 시 None"""
        now = int(time.time() * 1000)
        old = start_ms is not None and now - int(start_ms) > 6 * 86400 * 1000
        paths = ['/api/v5/account/bills-archive'] if old else ['/api/v5/account/bills']
        out, seen = [], set()
        for path in paths:
            after = None
            for _ in range(max_pages):
                params = {'instType': 'SWAP', 'type': bill_type, 'limit': 100}
                if symbol:
                    params['instId'] = okx_inst(symbol)
                if start_ms is not None:
                    params['begin'] = int(start_ms)
                if end_ms is not None:
                    params['end'] = int(end_ms)
                if after:
                    params['after'] = after
                rows = self._get(path, params=params, quiet=True)
                if rows is None:
                    return None
                for r in rows:
                    if r.get('billId') not in seen:
                        seen.add(r.get('billId'))
                        out.append(r)
                if len(rows) < 100:
                    break
                after = rows[-1].get('billId')
                time.sleep(0.25)
        return sorted(out, key=lambda r: (int(r.get('ts') or 0), int(r.get('billId') or 0)))

    @staticmethod
    def _bill_amount(r):
        for k in ('balChg', 'pnl'):
            try:
                if r.get(k) not in (None, ''):
                    return float(r[k])
            except (TypeError, ValueError):
                pass
        return 0.0

    def get_funding_paid(self, symbol, start_ms=None):
        """실제로 낸(−)/받은(+) 펀딩비 합계 → (합계, 횟수). 실패 시 (None, 0)"""
        try:
            rows = self._bills(symbol, '8', start_ms)
            if rows is None:
                return None, 0
            return sum(self._bill_amount(r) for r in rows), len(rows)
        except Exception as e:
            print(f"[펀딩비 조회 실패] {symbol}: {e}")
            return None, 0

    def get_funding_between(self, symbol, start_ms, end_ms):
        if int(start_ms) // 3_600_000 == int(end_ms) // 3_600_000:
            return 0.0
        rows = self._bills(symbol, '8', int(start_ms), int(end_ms) + 1000, max_pages=5)
        if rows is None:
            return None
        return sum(self._bill_amount(r) for r in rows)

    def get_income_all(self, income_type, start_ms):
        """계좌 전체 펀딩비 기록 (OKX income 모양). 실패 시 None"""
        if income_type != 'FUNDING_FEE':
            return []
        rows = self._bills(None, '8', start_ms, max_pages=50)
        if rows is None:
            return None
        return [{'symbol': okx_sym(r.get('instId', '')), 'income': str(self._bill_amount(r)),
                 'incomeType': 'FUNDING_FEE', 'time': int(r.get('ts') or 0), 'tranId': r.get('billId'),
                 'asset': r.get('ccy', 'USDT')} for r in rows]

    def get_income_history(self, symbol, income_type=None, limit=10):
        rows = self._bills(symbol, '8', None, max_pages=1) or []
        return [{'symbol': okx_sym(r.get('instId', '')), 'income': str(self._bill_amount(r)),
                 'incomeType': 'FUNDING_FEE', 'time': int(r.get('ts') or 0)} for r in rows[-limit:]]

    # ---------------------------------------------------------------- 📒 체결 내역
    def _fill_as_binance(self, f):
        """OKX 체결 → OKX userTrades 모양"""
        sym = okx_sym(f.get('instId', ''))
        qty = self._contracts_to_coin(sym, f.get('fillSz') or 0)
        px = float(f.get('fillPx') or 0)
        fee = float(f.get('fee') or 0)          # OKX: 음수 = 낸 수수료
        ps = str(f.get('posSide') or 'net')
        return {
            'id': int(f.get('billId') or f.get('tradeId') or 0),
            'time': int(f.get('ts') or f.get('fillTime') or 0),
            'symbol': sym, 'side': str(f.get('side', '')).upper(),
            'price': str(px), 'qty': str(qty), 'quoteQty': str(qty * px),
            'commission': str(-fee), 'commissionAsset': f.get('feeCcy') or 'USDT',
            'maker': f.get('execType') == 'M',
            'realizedPnl': str(f.get('fillPnl') or '0'),
            'orderId': int(f.get('ordId') or 0),
            'positionSide': {'long': 'LONG', 'short': 'SHORT'}.get(ps, 'BOTH'),
        }

    def get_user_trades(self, symbol, from_id=None, start_ms=None, limit=1000, end_ms=None):
        """체결 기록 (OKX userTrades 와 같은 모양, 시간순). 실패 시 None

        OKX 는 최신부터 100개씩 거꾸로 준다 → 원하는 범위까지 거꾸로 넘기며 모은다.
          · 최근 3일: /fills, 그 이전(최대 3개월): /fills-history
          · from_id: 체결번호(billId)가 from_id 이상인 것
        """
        inst = okx_inst(symbol)
        now = int(time.time() * 1000) + self.time_offset
        out, seen = [], set()
        three_days = now - 3 * 86400 * 1000 + 60 * 1000
        need_hist = (start_ms is not None and int(start_ms) < three_days) or from_id is not None
        paths = ['/api/v5/trade/fills'] + (['/api/v5/trade/fills-history'] if need_hist else [])
        for path in paths:
            after = None
            reached = False
            for _ in range(60):
                params = {'instType': 'SWAP', 'instId': inst, 'limit': 100}
                if start_ms is not None and from_id is None:
                    params['begin'] = int(start_ms)
                    if end_ms is not None:
                        params['end'] = int(end_ms)
                if after:
                    params['after'] = after
                rows = self._get(path, params=params, quiet=True)
                if rows is None:
                    return None
                for f in rows:
                    t = self._fill_as_binance(f)
                    if t['id'] in seen:
                        continue
                    if from_id is not None and t['id'] < int(from_id):
                        reached = True
                        continue
                    seen.add(t['id'])
                    out.append(t)
                if reached or len(rows) < 100:
                    break
                after = rows[-1].get('billId')
                time.sleep(0.1)
            if reached:
                break
            if path.endswith('/fills') and from_id is None and not need_hist:
                break
        out.sort(key=lambda t: (int(t['time']), int(t['id'])))
        return out

    def get_fee_usdt(self, trades):
        usdt, other = 0.0, {}
        for t in trades:
            fee = abs(float(t.get('commission', 0) or 0))
            asset = t.get('commissionAsset', 'USDT')
            if asset in ('USDT', 'USDC'):
                usdt += fee
            else:
                other[asset] = other.get(asset, 0.0) + fee
        for asset, amt in other.items():
            px = self.asset_usdt_price(asset)
            if px:
                usdt += amt * px
            else:
                print(f"[수수료 환산 실패] {asset} {amt} — USDT 합계에서 빠짐")
        return usdt

    def asset_usdt_price(self, asset):
        cache = self.__dict__.setdefault('_asset_px', {})
        hit = cache.get(asset)
        if hit and time.time() - hit[1] < 600:
            return hit[0]
        try:
            rows = self._get('/api/v5/market/ticker', params={'instId': f'{asset}-USDT'},
                             signed=False, quiet=True, chart=True)
            px = float(rows[0]['last'])
            cache[asset] = (px, time.time())
            return px
        except Exception:
            return hit[0] if hit else None

    def get_round_trip(self, symbol):
        """방금 청산된 포지션 한 건을 체결 기록에서 그대로 복원 (OKX 버전과 같은 계산)"""
        trades = self.get_user_trades(symbol, start_ms=int(time.time() * 1000) - 3 * 86400 * 1000 + 120 * 1000)
        if not trades:
            return None
        while trades and float(trades[-1].get('realizedPnl', 0) or 0) == 0:
            trades.pop()
        if not trades:
            return None
        net, got = 0.0, []
        for t in reversed(trades):
            q = float(t['qty'])
            net += q if t['side'] == 'BUY' else -q
            got.append(t)
            if len(got) >= 2 and abs(net) < 1e-9 * max(1.0, q) + 1e-12:
                break
        else:
            return None
        got.reverse()
        close_side = got[-1]['side']
        opens = [t for t in got if t['side'] != close_side]
        closes = [t for t in got if t['side'] == close_side]

        def vwap(ts):
            q = sum(float(t['qty']) for t in ts)
            return sum(float(t['price']) * float(t['qty']) for t in ts) / q if q else 0.0
        realized = sum(float(t.get('realizedPnl', 0) or 0) for t in got)
        fee = self.get_fee_usdt(got)
        try:
            notional = sum(float(t['qty']) * float(t['price']) for t in got)
            if notional > 0 and fee > 0:
                r = fee / notional
                old = getattr(self, '_fee_rate_obs', None)
                self._fee_rate_obs = r if old is None else old * 0.7 + r * 0.3
        except Exception:
            pass
        return {
            'realized_pnl': realized, 'commission': fee, 'net_pnl': realized - fee,
            'entry_fee': self.get_fee_usdt(opens), 'close_fee': self.get_fee_usdt(closes),
            'entry_price': vwap(opens), 'exit_price': vwap(closes),
            'qty': sum(float(t['qty']) for t in opens),
            'open_time': int(got[0]['time']), 'close_time': int(got[-1]['time']),
            'side': 'LONG' if close_side == 'SELL' else 'SHORT', 'fills': len(got),
        }

    def fee_rate(self):
        return getattr(self, '_fee_rate_obs', None) or FEE_RATE

    def get_last_trade_info(self, symbol):
        """방금 청산된 거래의 실현손익·수수료 (OKX 체결 기록 기준)"""
        for attempt in range(3):
            try:
                rt = self.get_round_trip(symbol)
                if rt:
                    return rt
            except Exception as e:
                print(f"[⚠️ 체결 기록 조회 실패] {symbol}: {e}")
            time.sleep(1)
        try:
            since = int(time.time() * 1000) - 10 * 60 * 1000
            rows = self.get_user_trades(symbol, start_ms=since) or []
            realized = sum(float(r.get('realizedPnl', 0) or 0) for r in rows)
            fee = self.get_fee_usdt(rows)
            print(f"[⚠️ 대체 계산] {symbol}: 최근 10분 체결 기록 기준")
            return {'realized_pnl': realized, 'commission': fee, 'net_pnl': realized - fee}
        except Exception as e:
            print(f"[⚠️ 거래 정보 조회 실패] {symbol}: {e}")
            return None


# 봇·화면 코드는 예전 이름(BinanceAPI)으로 부른다 → OKX 로 연결
BinanceAPI = OKXAPI


# ==================== 지표 계산 ====================
# 🔥 Indicators는 3_indicators.py에서 import됨 (중복 제거!)
# 위의 import 섹션에서 이미 로드됨: from 3_indicators import Indicators

# 🔥 스레드 Lock (로그 중복 방지)
import threading
LOG_LOCK = threading.Lock()
ENTRY_LOCK = threading.Lock()
CLOSE_LOCK = threading.Lock()  # 🔥 거래소 TP 체결 감지 중복 방지
EXCEL_LOCK = threading.RLock()  # 🔥 엑셀 동시 저장 방지 (코인 두 개가 동시에 청산되면 한 줄이 사라지던 문제)

def fmt_px(p):
    """가격 표시: 싼 코인도 자릿수가 보이게 (0.10 → 0.10261)"""
    try:
        p = float(p)
    except (TypeError, ValueError):
        return str(p)
    if p >= 100:
        return f"{p:,.2f}"
    if p >= 1:
        return f"{p:.4f}"
    return f"{p:.6f}".rstrip('0').rstrip('.') if p > 0 else "0"


def refund_entry_charge(cfg, side):
    """진입 때 통계에 미리 뺀 진입 수수료를 되돌린다.

    청산 때는 '진입+청산' 수수료를 한 번에 더하므로, 이걸 안 하면
    진입 수수료가 두 번 빠진다 (수수료·순수익이 실제보다 나빠 보이던 원인).
    """
    amt = cfg.pop(f'_fee_charged_{side}', 0) or 0
    if amt:
        st = cfg['stats']
        st[f'{side}_fee'] = st.get(f'{side}_fee', 0) - amt
        st['total_fee'] = st.get('total_fee', 0) - amt
        st['total_pnl'] = st.get('total_pnl', 0) + amt

# 💵 코인별 진입금 (1_config.py 의 COIN_AMOUNT / DEFAULT_AMOUNT). 설정이 없으면 BTC 60, 나머지 50
try:
    _cfgmod = importlib.import_module('1_config')
    DEFAULT_AMOUNT = float(getattr(_cfgmod, 'DEFAULT_AMOUNT', 50))
    COIN_AMOUNT = {str(k).upper().replace('/USDT', '').replace('USDT', ''): float(v)
                   for k, v in dict(getattr(_cfgmod, 'COIN_AMOUNT', {'BTC': 60})).items()}
except Exception as _e:
    print(f"⚠️ 진입금 설정 읽기 실패({_e}) → BTC 60, 나머지 50")
    DEFAULT_AMOUNT, COIN_AMOUNT = 50.0, {'BTC': 60.0}


def coin_amount(symbol):
    base = symbol.upper().replace('/USDT', '').replace('USDT', '')
    return COIN_AMOUNT.get(base, DEFAULT_AMOUNT)


# 🎯 전략 설정 (1_config.py 의 LEVERAGE / SIGNAL_MODE / REENTRY). 없거나 잘못되면 아래 기본값
#   SIGNAL_MODE  'ut_close'  = UT 는 봉 마감 기준, EMA34/55 는 실시간 (기본·추천)
#                'live'      = 둘 다 실시간 (진행 중인 봉, 리페인팅 있음)
#                'confirmed' = 둘 다 봉 마감 기준
#   REENTRY      'immediate' = 익절 후 신호가 그대로면 바로 재진입 (기본 — 테스트넷 운영 후 사용자 선택)
#                'next_bar'  = 익절한 봉에서는 다시 안 들어가고 다음 봉부터
SIGNAL_MODES = ('ut_close', 'live', 'confirmed')
REENTRY_MODES = ('next_bar', 'immediate')
try:
    LEVERAGE = int(getattr(_cfgmod, 'LEVERAGE', 3))
    if not 1 <= LEVERAGE <= 20:
        raise ValueError(f"LEVERAGE={LEVERAGE} (1~20만 가능)")
except Exception as _e:
    print(f"⚠️ 레버리지 설정 오류({_e}) → 3배")
    LEVERAGE = 3
try:
    SIGNAL_MODE = str(getattr(_cfgmod, 'SIGNAL_MODE', 'ut_close')).strip().lower()
except Exception:
    SIGNAL_MODE = 'ut_close'
if SIGNAL_MODE not in SIGNAL_MODES:
    print(f"⚠️ SIGNAL_MODE='{SIGNAL_MODE}' 은 없는 값 → 'ut_close'")
    SIGNAL_MODE = 'ut_close'
try:
    REENTRY_MODE = str(getattr(_cfgmod, 'REENTRY', 'immediate')).strip().lower()
except Exception:
    REENTRY_MODE = 'immediate'
if REENTRY_MODE not in REENTRY_MODES:
    print(f"⚠️ REENTRY='{REENTRY_MODE}' 은 없는 값 → 'immediate'")
    REENTRY_MODE = 'immediate'

try:
    SWITCH_MODE = str(getattr(_cfgmod, 'SWITCH_MODE', 'live')).strip().lower()
except Exception:
    SWITCH_MODE = 'live'
if SWITCH_MODE not in ('close', 'live'):
    print(f"⚠️ SWITCH_MODE='{SWITCH_MODE}' 은 없는 값 → 'live'")
    SWITCH_MODE = 'live'
SWITCH_TEXT = {'close': '봉 확정 후', 'live': '신호 즉시'}
# 🔁 처음 청산 방식 (코인별 🔁 버튼으로 바꾸면 exit_mode*.json 에 저장돼 그게 우선)
try:
    EXIT_MODE = str(getattr(_cfgmod, 'EXIT_MODE', 'switch')).strip().lower()
except Exception:
    EXIT_MODE = 'switch'
if EXIT_MODE not in ('tp', 'switch'):
    print(f"⚠️ EXIT_MODE='{EXIT_MODE}' 은 없는 값 → 'switch'")
    EXIT_MODE = 'switch'

# 🕒 매매 봉 (1_config.py 의 TIMEFRAME). 신호·스위칭은 이 봉 기준 (ADX 는 ADX_TIMEFRAME)
TIMEFRAMES = ('1m', '3m', '5m', '15m', '30m', '1h', '2h', '4h', '6h', '12h', '1d')   # OKX 가 주는 봉 전부
try:
    TIMEFRAME = str(getattr(_cfgmod, 'TIMEFRAME', '15m')).strip().lower()
except Exception:
    TIMEFRAME = '15m'
if TIMEFRAME not in TIMEFRAMES:
    print(f"⚠️ TIMEFRAME='{TIMEFRAME}' 은 없는 값 ({'/'.join(TIMEFRAMES)}) → '15m'")
    TIMEFRAME = '15m'
# 📄 예전 1_config.py 를 그대로 쓰면(키 때문에 설정 파일만 안 바꾼 경우) 봉·배율이 예전 값으로 돈다 → 크게 알림
_cfg_missing = [k for k in ('TIMEFRAME', 'LEVERAGE', 'UT_KEY', 'UT_ATR') if not hasattr(_cfgmod, k)]
if _cfg_missing:
    print("=" * 60)
    print(f"⚠️ 1_config.py 에 {', '.join(_cfg_missing)} 줄이 없습니다 — 예전 설정 파일 같습니다.")
    print(f"   지금 돌아가는 값: {TIMEFRAME} · {LEVERAGE}배 (빠진 값은 기본값 15분봉 · 3배 · UT 15/5)")
    if TIMEFRAME != '15m':
        print(f"   ❗ 매매 봉이 {TIMEFRAME} 입니다. 15분봉으로 하려면 1_config.py 에 TIMEFRAME = \"15m\"")
    print("   새 압축파일의 1_config.py 에서 그 줄들을 복사해 넣으세요.")
    print("=" * 60)
TF_TEXT = {'1m': '1분봉', '3m': '3분봉', '5m': '5분봉', '15m': '15분봉', '30m': '30분봉', '1h': '1시간봉',
           '2h': '2시간봉', '4h': '4시간봉', '6h': '6시간봉', '12h': '12시간봉', '1d': '일봉'}
# 📈 UT Bot 값 (1_config.py 의 UT_KEY / UT_ATR) — 기본 15 / 5
try:
    UT_KEY = float(getattr(_cfgmod, 'UT_KEY', 15))
    UT_ATR = int(getattr(_cfgmod, 'UT_ATR', 5))
except Exception:
    UT_KEY, UT_ATR = 15.0, 5
if not (1 <= UT_KEY <= 50) or not (1 <= UT_ATR <= 50):
    print(f"⚠️ UT_KEY={UT_KEY} / UT_ATR={UT_ATR} 범위 밖 → 15 / 5")
    UT_KEY, UT_ATR = 15.0, 5
UT_KEY = int(UT_KEY) if float(UT_KEY).is_integer() else UT_KEY
# 📐 ADX 봉 (TP 1.5%/1.2% 고르기용) — 기본 1시간봉 (15분봉 ADX 는 자주 흔들림)
try:
    ADX_TIMEFRAME = str(getattr(_cfgmod, 'ADX_TIMEFRAME', '1h')).strip().lower()
except Exception:
    ADX_TIMEFRAME = '1h'
if ADX_TIMEFRAME not in TIMEFRAMES:
    print(f"⚠️ ADX_TIMEFRAME='{ADX_TIMEFRAME}' 은 없는 값 ({'/'.join(TIMEFRAMES)}) → '1h'")
    ADX_TIMEFRAME = '1h'

SIGNAL_MODE_TEXT = {'ut_close': 'UT 봉마감 + EMA 실시간', 'live': '즉시 (둘 다 실시간)',
                    'confirmed': '확정 (둘 다 봉마감)'}
REENTRY_TEXT = {'next_bar': '익절 후 다음 봉', 'immediate': '익절 후 바로'}
# 스위칭 'live' = 진입과 같은 신호 (ut_close 면 UT 봉마감 + EMA 실시간)
SWITCH_TEXT['live'] = SIGNAL_MODE_TEXT.get(SIGNAL_MODE, '신호 즉시')


def calc_signals(df, coin):
    """봇·화면이 똑같이 쓰는 신호 계산. df 는 진행 중인 봉까지 포함된 원본 캔들.

    - 'ut_close' : UT 는 마감된 봉까지(df[:-1]), EMA·가격은 진행 중인 봉까지(df)
    - 'live'     : 전부 진행 중인 봉까지
    - 'confirmed': 전부 마감된 봉까지
    """
    mode = coin.get('signal_mode', SIGNAL_MODE)
    args = (coin['ut_sens'], coin['ut_atr'], coin['ema_fast'], coin['ema_slow'])
    if mode == 'confirmed':
        return Indicators.get_signals(df[:-1], *args)
    if mode == 'ut_close':
        return Indicators.get_signals(df, *args, ut_df=df[:-1])
    return Indicators.get_signals(df, *args)


# 🪙 프로그램별 코인 (프로그램 1 = 1~10번, 2 = 11~20번 ...)
# 실제로 돌리는 프로그램 번호 (여기 없는 번호의 코인 포지션은 '관리 안 됨' 경고 대상)
PROGRAMS_IN_USE = (1, 2)
PROGRAM_COINS = {
    1: [  # 1 ~ 10
        {'symbol': 'BTC/USDT', 'name': 'Bitcoin'},
        {'symbol': 'ETH/USDT', 'name': 'Ethereum'},
        {'symbol': 'BNB/USDT', 'name': 'BNB'},
        {'symbol': 'SOL/USDT', 'name': 'Solana'},
        {'symbol': 'XRP/USDT', 'name': 'Ripple'},
        {'symbol': 'ADA/USDT', 'name': 'Cardano'},
        {'symbol': 'DOGE/USDT', 'name': 'Dogecoin'},
        {'symbol': 'TRX/USDT', 'name': 'TRON'},
        {'symbol': 'SUI/USDT', 'name': 'Sui'},
        {'symbol': 'LINK/USDT', 'name': 'Chainlink'},
    ],
    2: [  # 11 ~ 20 — 오래 상장돼 거래량이 많은 무기한 선물
        {'symbol': 'AVAX/USDT', 'name': 'Avalanche'},
        {'symbol': 'LTC/USDT', 'name': 'Litecoin'},
        {'symbol': 'BCH/USDT', 'name': 'Bitcoin Cash'},
        {'symbol': 'DOT/USDT', 'name': 'Polkadot'},
        {'symbol': 'XLM/USDT', 'name': 'Stellar'},
        {'symbol': 'HBAR/USDT', 'name': 'Hedera'},
        {'symbol': 'ETC/USDT', 'name': 'Ethereum Classic'},  # UNI 대신 (진입 안 돼서 교체)
        {'symbol': 'FIL/USDT', 'name': 'Filecoin'},   # NEAR 대신 (테스트넷 NEAR 호가가 비정상이라 교체)
        {'symbol': 'AAVE/USDT', 'name': 'Aave'},
        {'symbol': 'ATOM/USDT', 'name': 'Cosmos'},
    ],
    3: [  # 21 ~ 30 — 🚧 준비 중 (아직 배포 안 함). 코인 정해지면 여기에 추가
        {'symbol': 'UNI/USDT', 'name': 'Uniswap'},
    ],
}


# ==================== 트레이딩 봇 ====================
class TradingBot:
    def __init__(self, api, coin_config, log_callback, stats_callback, excel_callback=None, bot_type='long', app=None, is_reconnect=False):
        self.api = api
        self.config = coin_config
        self.log_callback = log_callback
        self.stats_callback = stats_callback
        self.excel_callback = excel_callback
        self.bot_type = bot_type
        self.app = app
        self.is_reconnect = is_reconnect
        self.running = False
        self.position = None
        self.entry_price = None
        # last_close_time, is_closing, is_entering은 coin에 저장 (LONG/SHORT 공유)
        
        # 🔥 로그 ID (중복 방지)
        self._last_log_id = None

        # 🔥 리페인팅 추적 (즉시진입 모드 전용)
        #    진행 중인 봉 신호로 들어간 거래를 기록해 두고,
        #    그 봉이 닫히면 신호가 살아남았는지(리페인팅 여부) 로그로 알려준다.
        self._pending_repaint = []

        # 통계 추적
        self.stats = {
            'total_pnl': 0,
            'long_count': 0,
            'short_count': 0,
            'long_win': 0,
            'short_win': 0,
            'long_loss': 0,
            'short_loss': 0,
            'long_profit': 0,
            'short_profit': 0,
            'long_fee': 0,  # 🔥 LONG 수수료
            'short_fee': 0,  # 🔥 SHORT 수수료
            'total_fee': 0,  # 🔥 총 수수료
        }
    
    def format_price(self, price):
        """코인별 소수점 자릿수에 맞게 가격 포맷"""
        symbol = self.config['symbol'].replace('/', '')
        # 가격대별 소수점 결정
        if price >= 10000:  # BTC
            return f"{price:.2f}"
        elif price >= 1000:  # ETH
            return f"{price:.2f}"
        elif price >= 100:  # BNB, SOL
            return f"{price:.2f}"
        elif price >= 10:
            return f"{price:.3f}"
        elif price >= 1:
            return f"{price:.4f}"
        elif price >= 0.1:
            return f"{price:.5f}"
        elif price >= 0.01:
            return f"{price:.6f}"
        else:  # TRX, DOGE 등
            return f"{price:.8f}"
    
    def log(self, message, position_type):
        """포지션 타입에 따라 올바른 로그에 기록 (중복 방지)"""
        # 🔥 중복 로그 방지 (같은 메시지 연속 출력 차단)
        log_id = f"{position_type}:{message[:50]}"  # 메시지 앞 50자로 ID 생성
        with LOG_LOCK:
            if self._last_log_id == log_id:
                return  # 중복이면 무시
            self._last_log_id = log_id
        self.log_callback(message, position_type)

    # ==================== 리페인팅 추적 ====================
    @staticmethod
    def _fmt_bar(t):
        """봉 시각을 보기 좋게"""
        try:
            return t.strftime('%m/%d %H:%M')
        except Exception:
            return str(t)

    def _trade_seq_snapshot(self):
        """지금까지 청산 완료된 거래 수 (LONG+SHORT). 조기청산 판단용."""
        st = self.config.get('stats', {})
        return st.get('long_count', 0) + st.get('short_count', 0)

    def mark_live_entry(self, pos_type, df_used, entry_price):
        """진행 중(미확정) 봉 신호로 진입했을 때 기록 + 안내 로그.

        확정봉 모드면 아무것도 하지 않는다.
        """
        if self.config.get('signal_mode', 'live') != 'live':
            return None
        try:
            bar_time = df_used.index[-1]
        except Exception:
            return None
        with LOG_LOCK:
            seq = self.config.get('live_trade_seq', 0) + 1
            self.config['live_trade_seq'] = seq
        self._pending_repaint.append({
            'no': seq, 'side': pos_type, 'bar': bar_time,
            'price': entry_price, 'closed_snapshot': self._trade_seq_snapshot(),
        })
        self.log(f"   ⚡ #{seq}번 거래 — 진행 중인 봉({self._fmt_bar(bar_time)}) 신호로 진입", pos_type)
        self.log(f"      → 아직 리페인팅 가능. 이 봉이 닫히면 확정 여부를 알려드립니다.", pos_type)
        print(f"[⚡ 즉시진입] {self.config['symbol']} {pos_type} #{seq} "
              f"기준봉={self._fmt_bar(bar_time)} (미확정)")
        return seq

    # ==================== ❌ 주문 거절 사유 표시 ====================
    ORDER_ERROR_HINTS = dict(OKXAPI.ORDER_HINTS, MIN_QTY='주문 수량이 최소 수량보다 작음 → 진입금이나 레버리지를 늘리세요')

    def report_order_failure(self, pos_type, qty):
        """진입 주문이 거절됐을 때 OKX가 말한 이유를 봇 로그에 띄운다.

        같은 이유는 5분에 한 번만 표시 (9초마다 재시도하면서 로그가 도배되지 않게).
        """
        err = self.api.last_order_error() or {}
        code = err.get('code')
        msg = err.get('msg') or '응답 없음 (인터넷 연결 확인)'
        key = f"{pos_type}:{code}"
        now = time.time()
        seen = self.config.setdefault('_order_fail_log', {})
        if now - seen.get(key, 0) < 300:
            return
        seen[key] = now
        self.log(f"❌ {pos_type} 진입 주문 거절 — OKX: {msg} (코드 {code})", pos_type)
        hint = self.ORDER_ERROR_HINTS.get(code)
        if hint:
            self.log(f"   💡 {hint}", pos_type)
        self.log(f"   요청 수량 {qty} | 신호가 유지되면 계속 재시도합니다 (같은 오류는 5분마다 표시)", pos_type)
        print(f"[❌ 주문 거절] {self.config['symbol']} {pos_type} qty={qty} → {code} {msg}")

    # ==================== 💸 펀딩비 로그 ====================
    def log_funding_rate(self, pos_type):
        """진입 시점: 지금 펀딩비율이 얼마고 다음 정산이 언제인지 알려준다."""
        rate, nxt = self.api.get_funding_rate(self.config['symbol'])
        if rate is None:
            return
        notional = self.config['amount'] * self.config['leverage']
        cost = notional * rate / 100.0
        # LONG은 비율이 양수일 때 내고, SHORT은 그때 받는다
        pays = (rate > 0) if pos_type == 'LONG' else (rate < 0)
        word = '낼 돈' if pays else '받을 돈'
        try:
            mins = max(0, int((nxt - time.time() * 1000) / 60000))
            when = f"{mins//60}시간 {mins%60}분 뒤" if mins >= 60 else f"{mins}분 뒤"
        except Exception:
            when = '?'
        self.log(f"   💸 펀딩비율 {rate:+.4f}% → 1회당 {word} ${abs(cost):.3f} "
                 f"(다음 정산 {when})", pos_type)
        if abs(rate) >= 0.05:
            self.log(f"      ⚠️ 펀딩비가 높습니다({abs(rate):.3f}%). 오래 들고 있으면 손해가 큽니다.",
                     pos_type)

    def report_funding(self, pos_type=None, force=False):
        """보유 중 펀딩비가 새로 정산되면 '이번에 얼마 냈/받았는지'와 합계를 로그로 남긴다.

        OKX 계좌 기록(income)을 읽으므로 추정이 아니라 실제 금액.
        합계는 '프로그램을 켠 뒤' 이 코인에서 정산된 펀딩비다.
        펀딩은 정각에만 정산되므로 정각이 지나고 1분 반~5분 반 뒤에 한 번만 조회 (조회 1번에 가중치 30).
        """
        # 로그를 어느 쪽(LONG/SHORT)에 찍을지 — 실제 보유 방향을 따른다
        #   (봇이 저장하는 포지션 정보는 {'side': 'long'/'short', ...} 형식)
        if pos_type is None:
            p = self.config.get('_cached_position') or {}
            side = p.get('side') if isinstance(p, dict) else None
            if side in ('long', 'short'):
                pos_type = side.upper()
            else:
                try:
                    pos_type = 'LONG' if float(p['positionAmt']) > 0 else 'SHORT'
                except Exception:
                    pos_type = self.bot_type.upper()
        now = time.time()
        since = self.config.get('_funding_since')
        if since is None:
            # 프로그램을 켠(처음 조회한) 시점부터 집계 — 그 전 포지션의 펀딩비는 섞지 않는다
            since = int(now * 1000) - 60 * 1000
            self.config['_funding_since'] = since

        # 기록이 올라올 시간(1분 반)을 두고, 아직 안 본 정각이 지났을 때만 조회
        #   코인마다 0~4분씩 늦춰서 프로그램 여러 개의 코인이 정각에 한꺼번에 조회하지 않게
        delay = 90 + sum(map(ord, self.config['symbol'])) % 240
        hour = int((now - delay) // 3600)
        seen = self.config.get('_funding_hour')
        if not force and (seen is None or hour <= seen):
            if seen is None:
                self.config['_funding_hour'] = hour      # 켠 직후엔 새로 정산된 게 없으니 다음 정각부터
            return
        self.config['_funding_hour'] = hour

        total, cnt = self.api.get_funding_paid(self.config['symbol'], since)
        if total is None:
            return
        prev = self.config.get('_funding_last_total')
        self.config['_funding_last_total'] = total
        self.config['stats']['funding_total'] = total

        if cnt == 0:
            return
        # 새 정산이 없으면(금액 그대로) 로그를 남기지 않는다 — 정산은 8시간에 한 번
        if prev is not None and abs(total - prev) <= 1e-9:
            return

        def said(x):
            return f"${abs(x):.3f} {'냄' if x < 0 else '받음'}"

        sym = self.config['symbol']
        if prev is not None:
            d = total - prev
            self.log(f"💸 {sym} 펀딩비 정산 — 이번에 {said(d)} ({pos_type} 보유 중)", pos_type)
        else:
            self.log(f"💸 {sym} 펀딩비 정산 ({pos_type} 보유 중)", pos_type)
        self.log(f"   프로그램 켠 뒤 이 코인 합계: {said(total)} (정산 {cnt}회)", pos_type)
        print(f"[💸 펀딩비] {sym} {pos_type} 합계 {total:+.4f} USDT ({cnt}회)"
              + (f" / 이번 {total - prev:+.4f}" if prev is not None else ""))

    def check_repaint(self, df_full):
        """기준봉이 닫혔으면 그 신호가 살아남았는지 확인해 로그로 알린다.

        df_full: 진행 중 봉까지 포함된 원본 캔들 (마지막 행 = 미완성 봉)
        """
        if not self._pending_repaint or df_full is None or len(df_full) < 3:
            return
        closed_idx = df_full.index[:-1]      # 마지막 봉은 아직 진행 중
        if len(closed_idx) == 0:
            return
        still_pending = []
        for rec in self._pending_repaint:
            bar = rec['bar']
            if bar not in closed_idx:
                still_pending.append(rec)    # 아직 안 닫힘 → 다음에 다시 확인
                continue
            try:
                pos = df_full.index.get_loc(bar)
                # 그 봉까지만 잘라서 = 그 봉이 '마지막 완성봉'인 상태로 재계산
                sig = Indicators.get_signals(
                    df_full.iloc[:pos + 1],
                    self.config['ut_sens'], self.config['ut_atr'],
                    self.config['ema_fast'], self.config['ema_slow'])
            except Exception as e:
                print(f"[리페인팅 확인 실패] {self.config['symbol']} #{rec['no']}: {e}")
                continue

            if rec['side'] == 'LONG':
                survived = sig.get('ut_position_long', False) and sig.get('ema_long', False)
            else:
                survived = sig.get('ut_position_short', False) and sig.get('ema_short', False)

            # 기준봉이 닫히기 전에 이미 청산됐는지
            closed_early = self._trade_seq_snapshot() > rec['closed_snapshot']

            no, side, bt = rec['no'], rec['side'], self._fmt_bar(bar)
            if survived:
                self.log(f"🔍 #{no}번 거래 — 기준봉({bt}) 마감 → ✅ 신호 확정 "
                         f"(리페인팅 없었음, 확정봉 기준으로도 맞는 진입)", side)
                print(f"[🔍 확정] {self.config['symbol']} #{no} {side} 신호 유지됨")
            else:
                self.log(f"🔍 #{no}번 거래 — 기준봉({bt}) 마감 → ⚠️ 리페인팅 발생! "
                         f"확정봉 기준으론 없던 신호였습니다", side)
                print(f"[🔍 리페인팅] {self.config['symbol']} #{no} {side} 신호 사라짐")

            if closed_early:
                self.log(f"      ↳ 이 거래는 기준봉이 닫히기 전에 이미 청산됐습니다 "
                         f"({'리페인팅 피함' if not survived else '정상'})", side)
            else:
                self.log(f"      ↳ 이 거래는 아직 보유 중입니다", side)

        self._pending_repaint = still_pending

    def save_trade_excel(self, pos_type, roi_pct, pnl_usd, entry_fee, close_fee, total_fee, net_profit, trade_type):
        """엑셀에 거래 기록 저장 - OKX 실제 데이터 우선"""
        if not self.excel_callback:
            return
        a_pnl, a_fee, a_net, a_roi = pnl_usd, total_fee, net_profit, roi_pct
        a_efee, a_cfee = entry_fee, close_fee
        actual = None
        try:
            time.sleep(0.3)   # 체결 기록이 올라올 짧은 여유 (못 찾으면 get_last_trade_info 가 1초 간격으로 다시 봄)
            bd = self.api.get_last_trade_info(self.config['symbol'])
            if bd and bd.get('realized_pnl', 0) != 0:
                a_pnl = bd['realized_pnl']
                a_fee = bd['commission']
                # 체결 기록으로 복원된 경우 진입/청산 수수료를 실제 값으로 나눠 적는다
                a_efee = bd.get('entry_fee', a_fee / 2)
                a_cfee = bd.get('close_fee', a_fee / 2)
                # 실제 증거금 = 실제 체결금액 ÷ 배율 (BTC 처럼 수량 단위로 깎이면 진입금과 다름)
                margin = self.config['amount']
                if bd.get('qty') and bd.get('entry_price'):
                    margin = bd['qty'] * bd['entry_price'] / max(1, self._pos_leverage())
                if margin > 0:
                    a_roi = (a_pnl / margin) * 100
                # 들고 있는 동안의 펀딩비
                fund = None
                if bd.get('open_time') and bd.get('close_time'):
                    fund = self.api.get_funding_between(self.config['symbol'], bd['open_time'], bd['close_time'])
                a_net = a_pnl - a_fee + (fund or 0.0)
                actual = {'pnl': a_pnl, 'fee': a_fee, 'fund': fund, 'net': a_net, 'roi': a_roi,
                          'exit_px': bd.get('exit_price'), 'entry_px': bd.get('entry_price'),
                          'notional': (bd.get('qty') or 0) * (bd.get('entry_price') or 0)}
                print(f"[📊 OKX] {self.config['symbol']} {pos_type} 실현:{a_pnl:.4f} 수수료:{a_fee:.4f} "
                      f"펀딩:{(fund or 0):+.4f} 순:{a_net:.4f}")
        except Exception as e:
            print(f"[⚠️ OKX 조회 실패] {e}")
        if True:
            self.excel_callback(
                coin=self.config,
                position_type=pos_type,
                entry_amount=self.config['amount'],
                leverage=self._pos_leverage(),
                tp_pct=self.config.get('entry_tp_long', 0) if pos_type == 'LONG' else self.config.get('entry_tp_short', 0),
                sl_pct=0,
                roi_pct=a_roi,
                profit_usdt=a_pnl if a_pnl > 0 else 0,
                loss_usdt=abs(a_pnl) if a_pnl < 0 else 0,
                entry_fee=a_efee,
                close_fee=a_cfee,
                total_fee=a_fee,
                net_profit=a_net,
                trade_type=trade_type,
                funding=(actual or {}).get('fund')
            )
        return actual

    @staticmethod
    def _fund_text(actual):
        """청산 로그용 펀딩비 문구 (없으면 빈칸)"""
        f = (actual or {}).get('fund')
        if not f:
            return ''
        return f" | 펀딩: {'+' if f > 0 else '-'}${abs(f):.3f}"
    
    def place_exchange_tp(self, pos_type, entry_price, tp_pct):
        """🔥 진입 직후 거래소에 TP 트리거 주문 등록

        설정한 TP 가격에 도달하면 거래소가 즉시 청산 → 폴링 지연/슬리피지 최소화.
        등록 실패 시 False 반환 (기존 봇 폴링 익절이 백업으로 동작).

        🔥 청산 방식이 '스위칭만'이면 TP 주문을 걸지 않음 (반대신호까지 보유).
        """
        if self.config.get('exit_mode', 'tp') == 'switch':
            self.log(f"   🔁 청산 방식: 스위칭만 → TP 주문 없음 (반대신호까지 보유)", pos_type)
            return False
        if isinstance(tp_pct, (tuple, list)):      # (TP%, ADX, 장세) 묶음이 들어와도 TP% 만
            tp_pct = tp_pct[0] if tp_pct else self.config.get('tp', 1.2)
        try:
            tp_pct = float(tp_pct)
            if pos_type == 'LONG':
                tp_price = entry_price * (1 + tp_pct / 100)
            else:
                tp_price = entry_price * (1 - tp_pct / 100)
            self.config[f'tp_algo_{pos_type.lower()}'] = False
            # 같은 포지션(방향+진입가)엔 같은 주문번호 → 다시 걸어도 중복으로 쌓이지 않게
            sc = self.config['symbol'].replace('/', '')
            cid = f"bottp_{sc[:12]}_{pos_type[0]}{int(round(float(entry_price) * 1e6)) % 10**9}"
            result = self.api.create_tp_order(self.config['symbol'], pos_type.lower(), tp_price,
                                              client_id=cid)
            if result:
                self.config[f'tp_algo_{pos_type.lower()}'] = True
                self._tp_ok_for = (pos_type, round(float(entry_price), 8))
                tp_price_str = self.api.round_price(self.config['symbol'], tp_price)
                self.log(f"   📌 거래소 TP 주문 등록: ${tp_price_str} (도달 시 즉시 청산)", pos_type)
                print(f"[📌 TP 주문] {self.config['symbol']} {pos_type} → ${tp_price_str}")
                return True
            self.log(f"   ⚠️ 거래소 TP 주문 등록 실패 → 봇 폴링으로 익절 처리", pos_type)
            self.log(f"      OKX: {self.api.tp_error_text()}", pos_type)
        except Exception as e:
            print(f"[{self.config['symbol']}] TP 주문 등록 오류: {e}")
        return False

    def _handle_external_close(self):
        self._close_consumed = False
        try:
            self._handle_external_close_body()
        finally:
            if self._close_consumed:   # 이 스레드가 기록을 맡았으면 끝났으니 재진입 허용 (오류가 나도 해제)
                self.config['_recording_close'] = 0

    def _handle_external_close_body(self):
        """🔥 포지션이 봇 청산 없이 사라짐.

        세 가지 경우가 있어 원인을 판별한다.
          · 봇이 건 TP 주문 체결  → 정상. 그대로 재진입 가능
          · 사람이 수동 청산       → 이 코인 봇을 끈다 (재진입 차단)
          · OKX 강제청산/ADL  → 이 코인 봇을 끈다 (재진입 차단)

        멈추는 건 '이 코인'만이고, 프로그램과 다른 코인은 계속 돈다.
        나중에 시작/강제시작 버튼을 누르면 다시 진입한다.
        """
        with CLOSE_LOCK:
            prev = self.config.get('_cached_position')
            if not prev or not isinstance(prev, dict) or self.config.get('is_closing'):
                return
            side = prev.get('side')
            if side not in ('long', 'short') or not self.config.get(f'entry_tp_{side}'):
                return
            self.config['_cached_position'] = None  # 소비 (중복 기록 방지)
            self.config['_recording_close'] = time.time()
            self._close_consumed = True

        pos_type = side.upper()
        symbol = self.config['symbol']

        # 🛡️ 정말 닫혔는지 다시 확인 — 거래소가 잠깐 포지션을 못 보여주면 '사라짐'으로 보여 수동청산으로 오인했다
        for _ in range(2):
            time.sleep(2)
            try:
                self.api.invalidate_position_cache()
                again = self.api.get_position(symbol)
            except Exception:
                again = None
            if again and isinstance(again, dict) and again.get('side') == side:
                self._restore_after_false_close(prev, '다시 보니 포지션이 그대로 있음')
                return

        # OKX 실현 손익 조회 (원인 판별 폴백에도 쓰이므로 먼저 한다)
        pnl_usd = prev.get('pnl', 0)
        position_size = self.config['amount'] * self.config['leverage']
        entry_fee = self.config.get(f'entry_fee_{side}', position_size * FEE_RATE)
        close_fee = position_size * FEE_RATE
        total_fee = entry_fee + close_fee
        realized_ok = False
        info = None
        try:
            time.sleep(0.3)   # 체결 기록이 올라올 짧은 여유 (못 찾으면 다시 봄)
            info = self.api.get_last_trade_info(symbol)
            if info and info.get('realized_pnl', 0) != 0:
                pnl_usd = info['realized_pnl']
                realized_ok = True
                if info.get('commission', 0) > 0:
                    total_fee = info['commission']
        except Exception as e:
            print(f"[{symbol}] 실현 손익 조회 실패: {e}")

        # 🔍 왜 닫혔는지 판별
        reason = self.api.get_close_reason(symbol, had_algo_tp=bool(self.config.get(f'tp_algo_{side}')), pos_side=side)
        if reason == 'not_closed':
            self._restore_after_false_close(prev, '마지막 체결이 진입 주문뿐 (닫는 주문 없음)')
            return
        if reason is None:
            # 주문 조회 실패 → 손익 부호로 보수적 추정.
            # 봇 TP는 +1.5%에서만 체결되므로 손실이면 TP일 수 없다.
            # 실현 손익을 우선 쓰고, 그것도 없으면 마지막 미실현 손익으로 본다.
            # 확실하지 않으면 '수동청산'으로 보고 코인을 멈추지 않는다 (예전엔 손실이면 무조건 수동청산 → 코인 정지)
            reason = 'unknown'
            if pnl_usd > 0 and self.config.get(f'tp_algo_{side}'):
                reason = 'tp'        # 거래소 TP 주문이 걸려 있었고 수익 → 익절로 봄
            elif pnl_usd < 0 and self.config['amount'] > 0 and -pnl_usd >= 0.8 * self.config['amount']:
                reason = 'liq'       # 증거금을 거의 다 잃음 = 강제청산
            src = '실현손익' if realized_ok else '미실현손익(추정)'
            print(f"[청산 원인 추정] {symbol}: 주문조회 실패 → {src} {pnl_usd:+.2f} 기준 '{reason}'")

        label = {'tp': '익절(TP주문)', 'manual': '밖에서 청산(OKX 앱 등)', 'liq': '강제청산', 'unknown': '청산(원인 확인 안 됨)'}[reason]
        print(f"[🎯 외부 청산 감지] {symbol} {pos_type} — {label}")

        # 잔여 주문 정리
        try:
            self.api.cancel_all_orders(symbol)
        except Exception:
            pass

        net_profit = pnl_usd - total_fee
        roi_pct = (pnl_usd / self.config['amount']) * 100 if self.config['amount'] > 0 else 0

        # 통계 (기존 익절 경로와 동일한 방식)
        refund_entry_charge(self.config, side)  # 진입 때 미리 뺀 수수료는 되돌리고 합계로 한 번만
        self.config['stats'][f'{side}_fee'] = self.config['stats'].get(f'{side}_fee', 0) + total_fee
        self.config['stats']['total_fee'] = self.config['stats'].get('total_fee', 0) + total_fee
        self.config['stats'][f'{side}_count'] += 1
        if net_profit > 0:
            self.config['stats'][f'{side}_win'] += 1
        else:
            self.config['stats'][f'{side}_loss'] += 1
        self.config['stats'][f'{side}_profit'] += net_profit
        self.config['stats']['total_pnl'] += net_profit

        count = self.config['stats'][f'{side}_count']
        profit_sign = '+' if net_profit >= 0 else ''

        # 엑셀 저장 (+ OKX 실제 체결 기준 값으로 로그)
        _a = self.save_trade_excel(pos_type, roi_pct, pnl_usd, entry_fee, close_fee, total_fee, net_profit, label)
        if _a:
            pnl_usd, total_fee, net_profit = _a['pnl'], _a['fee'], _a['net']
        profit_sign = '+' if net_profit >= 0 else '-'
        fund_txt = self._fund_text(_a)

        # 로그
        if reason == 'tp':
            # ROI = 실현 수익 ÷ 실제 증거금 (OKX 기록 기준, 수수료 빼기 전) — 목표 ROI 와 같은 기준
            tp_pct = self._tp_pct(side)
            lev = self._pos_leverage()
            act_roi = (_a or {}).get('roi', roi_pct)
            self.log(f"✅ {pos_type} 익절! 거래소 TP 주문 체결 (#{count})", pos_type)
            self.log(f"   💰 실현 수익: ${pnl_usd:.2f} | ROI {act_roi:+.2f}% (목표 {tp_pct * lev:.2f}%)", pos_type)
            e_px, x_px = (_a or {}).get('entry_px'), (_a or {}).get('exit_px')
            if e_px and x_px:
                tgt = e_px * (1 + tp_pct / 100) if side == 'long' else e_px * (1 - tp_pct / 100)
                slip = ((x_px - tgt) if side == 'long' else (tgt - x_px)) / e_px * 100
                self.log(f"   📍 진입 ${fmt_px(e_px)} → 청산 ${fmt_px(x_px)} (목표가 ${fmt_px(tgt)}"
                         + (f", 목표보다 {abs(slip):.2f}% 불리하게 체결)" if slip < -0.01 else ")"), pos_type)
            self.log(f"   💸 수수료: ${total_fee:.3f}{fund_txt} | 순수익: {profit_sign}${abs(net_profit):.2f}", pos_type)
            self._warn_bad_tp_fill(pos_type, pnl_usd)
            print(f"[✅ 익절] {symbol} {pos_type} 거래소 TP 체결 | 순수익 {profit_sign}${abs(net_profit):.2f}")
        else:
            icon = {'manual': '⏸️', 'liq': '💀'}.get(reason, '❔')
            self.log(f"{icon} {pos_type} {label} 감지! (#{count})", pos_type)
            self.log(f"   💰 실현 손익: ${pnl_usd:.2f} | 수수료: ${total_fee:.3f}{fund_txt} "
                     f"| 순손익: {profit_sign}${abs(net_profit):.2f}", pos_type)
            print(f"[{icon} {label}] {symbol} {pos_type} | 순손익 {profit_sign}${abs(net_profit):.2f}")

        self.stats_callback()
        self.config['last_close_time'] = time.time()
        if reason == 'tp':
            self._block_reentry_this_bar((info or {}).get('close_time'))
            if self._reentry_blocked() and not self.config.get('_tp_block_announced_bar') == self.config.get('tp_block_bar'):
                self.config['_tp_block_announced_bar'] = self.config.get('tp_block_bar')
                self.config['_tp_block_logged'] = True
                self.log(f"   ⏳ 익절한 봉이라 다음 봉에서 신호 확인 후 진입", pos_type)
            try:   # 재시작해도 이어지게 기록 (원인 확인 전 먼저 막을 땐 기록 안 했으므로)
                if getattr(self, 'app', None):
                    self.app._refresh_running_state()
            except Exception:
                pass

        # 봇이 건 TP 가 아니면 = 밖에서 닫힘(OKX 앱 등) / 강제청산 / 원인 모름
        if reason != 'tp':
            # 원인 확인 전에 걸어둔 '이번 봉 진입 금지'는 익절용이라 푼다
            # (안 풀면 사용자가 바로 시작 버튼을 눌러도 다음 봉까지 안 들어갔음)
            self.config['tp_block_bar'] = None
            # 🔒 코인을 멈추는 건 사용자 버튼(⏸️ 정지 · ⏹️ 전체 종료 · 🎯 1회매매)뿐.
            #    밖에서 닫혔든 강제청산이든 원인을 모르든 → 멈추지 않고, 같은 신호엔 안 들어가고 다음 신호를 기다린다
            if self.config.get('one_shot'):
                self.halt_coin(f'1회 매매: {label}', pos_type)
            else:
                if reason == 'liq':
                    # 처리한 강제청산 시각 (거래소 시계 기준) — 켤 때 같은 기록으로 또 막지 않게
                    self.config['liq_seen_ms'] = int((info or {}).get('close_time') or 0) or \
                        int(time.time() * 1000) + int(getattr(self.api, 'time_offset', 0) or 0)
                self._set_liq_block(side, why={'liq': 'liq', 'manual': 'external'}.get(reason, 'unknown'))
        elif self.config.get('one_shot'):
            # 🎯 1회 매매: 거래소 TP 로 익절 1번 → 이 코인 정지 (재진입 안 함)
            self.halt_coin('1회 매매: 익절 완료', pos_type, detected=False)

        # 신호/ROI 초기화 (재진입 대비)
        self.config['prev_signals'] = {
            'ut_long': False, 'ut_short': False,
            'ema_long': False, 'ema_short': False,
            'long_signal': False, 'short_signal': False
        }
        self.config[f'entry_tp_{side}'] = None
        self.config[f'chart_entry_{side}'] = None
        self.config[f'entry_fee_{side}'] = 0
        self.config['roi'][f'{side}_entry'] = None
        self.config['roi'][f'{side}_current'] = 0
        self.config['roi'][f'{side}_max'] = 0
        self.config['roi'][f'{side}_min'] = 0

    def _restore_after_false_close(self, prev, why):
        """포지션이 사라진 것처럼 보였지만 실제로는 안 닫힘 → 기록·정지 없이 그대로 관리"""
        side = prev.get('side')
        self.config['_cached_position'] = prev
        self.config['has_position'] = True
        self.config['_recording_close'] = 0
        self._close_consumed = False
        self.config['tp_block_bar'] = None          # 오인해서 걸어둔 '이번 봉 진입 금지' 해제
        print(f"[🛡️ 청산 아님] {self.config['symbol']} {str(side).upper()}: {why} → 기록·정지 없이 그대로 관리")
        self.log(f"🛡️ 거래소가 잠깐 포지션을 안 보여줬지만 청산은 아님 ({why}) → 그대로 관리", str(side).upper())

    def _force_hold_check(self, mine, auto_sl):
        """🔥 강제진입으로 신호와 반대로 들어간 포지션 — 진입할 때 이미 켜져 있던 반대 신호로는 스위칭하지 않는다
        (예전엔 강제진입하자마자 봇이 그 신호를 보고 바로 되돌려 수수료만 냈다).
        그 반대 신호가 한 번 꺼지면 유지가 풀리고, 그 뒤 새로 켜지는 반대 신호(UT+EMA)에는 정상 스위칭."""
        if self.config.get('force_hold') != mine:
            return auto_sl
        if auto_sl:
            if not self.config.get('_force_hold_logged'):
                self.config['_force_hold_logged'] = True
                opp = 'SHORT' if mine == 'long' else 'LONG'
                self.log(f"🔥 강제진입 유지 — 지금 {opp} 신호는 진입 전부터 켜져 있던 것이라 스위칭 안 함 "
                         f"(이 신호가 꺼졌다가 다시 켜지면 스위칭)", mine.upper())
                print(f"[🔥 강제진입 유지] {self.config['symbol']} {mine.upper()} — 진입 전부터 켜져 있던 {opp} 신호로는 스위칭 안 함")
            return False
        was_held = self.config.get('_force_hold_logged')
        self.config['force_hold'] = None
        self.config['_force_hold_logged'] = False
        try:
            if getattr(self, 'app', None):
                self.app._refresh_running_state()
        except Exception:
            pass
        if was_held:
            self.log("🔓 강제진입 유지 해제 — 이제 반대 신호가 새로 뜨면 스위칭", mine.upper())
            print(f"[🔓 강제진입 유지 해제] {self.config['symbol']} {mine.upper()} — 반대 신호가 새로 뜨면 스위칭")
        return False

    def halt_coin(self, why, pos_type, detected=True):
        """🛑 이 코인만 매매 정지 (재진입 차단).

        - long_active / short_active 를 끄면 신호가 떠도 진입하지 않는다.
        - 스레드는 살려둔다 → 프로그램도, 다른 코인도 그대로 돌아간다.
        - 나중에 시작/강제시작 버튼을 누르면 다시 진입한다.
        """
        was_long = self.config.get('long_active')
        was_short = self.config.get('short_active')
        self.config['long_active'] = False
        self.config['short_active'] = False
        self.config['halted_reason'] = why
        self.config['halted_at'] = time.time()
        try:   # 프로그램을 껐다 켜도(자동 재연결) 이 코인은 멈춘 채로 두게 기록
            if self.app:
                self.app._refresh_running_state()
        except Exception:
            pass

        # 남아있는 예약 주문(TP 등) 정리
        try:
            self.api.cancel_all_orders(self.config['symbol'])
        except Exception:
            pass

        sym = self.config['symbol']
        for t in ('LONG', 'SHORT'):
            self.log(f"🛑 {sym} 봇 정지 — {why}{' 감지' if detected else ''}", t)
            self.log(f"   이 코인만 멈췄습니다. 다른 코인·프로그램은 그대로 돌아갑니다.", t)
            self.log(f"   ▶️ 다시 매매하려면 시작(또는 강제시작) 버튼을 누르세요.", t)
        print("=" * 60)
        print(f"🛑 [{sym}] 봇 정지 — {why}")
        print(f"   LONG {was_long} → False | SHORT {was_short} → False")
        print(f"   다른 코인은 계속 실행 중. 시작 버튼으로 재개하세요.")
        print("=" * 60)

    def get_htf_adx(self, df_fallback):
        """🔥 ADX를 1시간봉(완성봉)으로 계산 — TP 결정용

        - 60초 캐시 (LONG/SHORT 봇 공유, API 부하 최소화)
        - 1시간봉 조회 실패 시 매매봉 데이터로 폴백
        """
        adx_period = self.config.get('adx_period', 10)
        adx_interval = self.config.get('adx_interval', '1h')

        cache = self.config.get('_adx_htf_cache')
        now = time.time()
        if cache and (now - cache[1]) < 60:
            return cache[0]

        df_adx = df_fallback
        if adx_interval and adx_interval != self.config.get('timeframe'):
            try:
                df_h = self.api.get_klines(self.config['symbol'], adx_interval)
                if df_h is not None and len(df_h) > adx_period + 5:
                    df_adx = df_h[:-1]  # 완성된 봉만
            except Exception as e:
                print(f"[{self.config['symbol']}] {adx_interval} ADX 조회 실패(매매봉 사용): {e}")

        adx_value = Indicators.calculate_adx(df_adx, period=adx_period)
        self.config['_adx_htf_cache'] = (adx_value, now)
        return adx_value

    def get_dynamic_tp(self, df):
        """
        ADX 기반 동적 TP 계산 (🔥 ADX는 1시간봉 기준!)

        Args:
            df: OHLCV 데이터프레임 (매매봉 - 1시간봉 조회 실패 시 폴백용)

        Returns:
            tuple: (tp, adx_value, market_type)
                - tp: 적용할 TP 값
                - adx_value: 현재 ADX 값 (1시간봉)
                - market_type: '추세장' 또는 '횡보장'
        """
        try:
            # 🔥 1시간봉 ADX (60초 캐시)
            adx_value = self.get_htf_adx(df)

            # ADX 기준으로 TP 결정
            if adx_value >= 21:
                # 추세장
                tp = self.config['tp_trend']
                market_type = '추세장'
            else:
                # 횡보장 (ADX < 21)
                tp = self.config['tp_sideways']
                market_type = '횡보장'
            
            return tp, adx_value, market_type
            
        except Exception as e:
            print(f"[{self.config['symbol']}] 동적 TP 계산 실패: {e}")
            # 오류 시 기본 TP 사용
            return self.config['tp'], 20.0, '알 수 없음'
        
    def start(self):
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()
        
    def stop(self):
        self.running = False
        
    def _why(self, sig, live_ema):
        """📊 진입·스위칭 근거 한 줄 — 트레이딩뷰와 바로 맞춰 보게 (UT 가 어느 봉 마감 기준인지, EMA 값)"""
        try:
            ut = 'Buy' if sig.get('ut_position_long') else ('Sell' if sig.get('ut_position_short') else '-')
            ef, es = float(sig['ema_fast_val']), float(sig['ema_slow_val'])
            when = ''
            df = getattr(self, '_cached_df', None)
            if df is not None and len(df):
                t = df.index[-1]           # 'ut_close' 면 진행 중인 봉의 시작 = 마지막 마감봉이 끝난 시각
                if SIGNAL_MODE == 'confirmed':
                    t = t + pd.Timedelta(milliseconds=_INTERVAL_MS.get(self.config['timeframe'], 900_000))
                when = datetime.fromtimestamp(t.timestamp()).strftime('%H:%M') + ' 마감봉 '
            return (f"   📊 근거: UT {ut} ({when}기준) · EMA{self.config.get('ema_fast', 34)} {fmt_px(ef)} "
                    f"{'>' if ef > es else '<'} EMA{self.config.get('ema_slow', 55)} {fmt_px(es)} ({'실시간' if live_ema else '봉 마감'})")
        except Exception:
            return None

    def _tp_pct(self, side):
        """이 포지션의 TP% 를 숫자로. (TP%, ADX, 장세) 묶음 등이 잘못 저장돼 있어도 TP% 만 꺼내고 고쳐 둔다"""
        key = f'entry_tp_{side}'
        v = self.config.get(key)
        if isinstance(v, (tuple, list)):
            v = v[0] if v else None
        try:
            v = float(v) if v else None
        except (TypeError, ValueError):
            v = None
        if v is None:
            try:
                return float(self.config.get('tp', 0.3))
            except (TypeError, ValueError):
                return 0.3
        if self.config.get(key) != v:
            print(f"[🔧 TP 값 정리] {self.config['symbol']} {side.upper()}: {self.config.get(key)!r} → {v}")
            self.config[key] = v
        return v

    def _tp_ok_at_trade_price(self, side, entry, leverage, target_roi):
        """표시가격(mark) 기준으로 목표 ROI 에 닿았을 때, 실제 체결가로도 닿았는지 한 번 더 확인.

        테스트넷은 표시가격과 체결가가 크게 벌어지는 코인이 있어서(예: NEAR), 표시가격만 보고
        시장가로 닫으면 '익절'인데 실제로는 손해로 체결됐다. 체결가로 아직이면 기다린다
        (거래소에 건 TP 주문은 체결가 기준이라 그쪽이 제때 닫아 준다). 체결가 조회 실패면 예전처럼 진행.
        """
        px = self.api.get_trade_price(self.config['symbol'])
        if not px or not entry:
            return True
        roi = ((px - entry) if side == 'long' else (entry - px)) / entry * 100 * leverage
        if roi >= target_roi:
            return True
        key = (side, round(float(entry), 8))
        if getattr(self, '_tp_gap_warned', None) != key:
            self._tp_gap_warned = key
            msg = (f"⏸️ 표시가격으로는 목표 도달인데 실제 체결가로는 ROI {roi:+.2f}% (목표 {target_roi:.2f}%) "
                   f"→ 지금 닫으면 손해라 기다립니다")
            self.log(msg, side.upper())
            print(f"[⏸️ 익절 보류] {self.config['symbol']} {side.upper()} {msg}")
        return False

    def _warn_bad_tp_fill(self, pos_type, realized):
        """익절로 닫혔는데 실현손익이 마이너스면 숨기지 않고 알린다 (체결가가 TP 가격보다 크게 불리)"""
        if realized is None or realized >= 0:
            return
        self.log(f"   ⚠️ 익절 주문으로 닫혔지만 실제 체결가가 나빠서 손해입니다 (실현 ${realized:.2f})", pos_type)
        self.log(f"      호가가 얇거나 실제 시장과 떨어져 있어 시장가가 미끄러진 것 — 테스트넷 일부 코인에서 생깁니다", pos_type)
        print(f"[⚠️ 손해 익절] {self.config['symbol']} {pos_type} 실현 {realized:+.2f} — 체결가 미끄러짐")

    def _pos_leverage(self):
        """방금까지 들고 있던 포지션의 실제 배율 (모르면 설정값)"""
        return self.config.get('_pos_lev') or self.config['leverage']

    # ==================== ⏳ 익절 후 다음 봉 재진입 ====================
    def _bar_no(self, ms=None):
        """그 시각이 몇 번째 봉인지 (OKX 봉은 UTC 기준 시간 단위로 끊긴다)"""
        tf_ms = _INTERVAL_MS.get(self.config.get('timeframe', '1h'), 3_600_000)
        return int((ms if ms else _now_ms()) // tf_ms)

    def _block_reentry_this_bar(self, close_ms=None, announce=True):
        """익절했으면 그 봉이 끝날 때까지 새 진입 금지 (REENTRY='next_bar' 일 때만)

        announce=False: 청산 원인을 아직 모를 때 먼저 막아만 둔다 (화면에 '익절한 봉' 문구 안 띄움)
        """
        if REENTRY_MODE != 'next_bar':
            return
        if not close_ms or _now_ms() - close_ms > 15 * 60 * 1000:
            close_ms = None          # 체결 시각을 모르거나 오래된 기록이면 지금 시각 기준
        bar = self._bar_no(close_ms)
        if self.config.get('tp_block_bar') == bar:
            return
        self.config['tp_block_bar'] = bar
        self.config['_tp_block_logged'] = not announce
        try:   # 같은 봉 안에서 프로그램을 껐다 켜도 이어지게
            if announce and getattr(self, 'app', None):
                self.app._refresh_running_state()
        except Exception:
            pass
        if announce and bar >= self._bar_no():
            print(f"[⏳ 다음 봉 대기] {self.config['symbol']}: 익절한 봉이라 다음 봉부터 진입")

    def _restore_tp_block(self):
        """켤 때 포지션이 없으면: 이번 봉에 익절했는지 확인해서 다음 봉 재진입 규칙을 이어간다.
        (켜져 있을 때 걸어둔 대기는 bot_running.json, 꺼진 사이 체결된 거래소 TP 는 OKX 주문 기록으로)
        """
        if REENTRY_MODE != 'next_bar':
            return
        if time.time() - self.config.get('_tp_restore_at', 0) < 60:   # 롱·숏 봇이 둘 다 부르므로 한 번만
            return
        self.config['_tp_restore_at'] = time.time()
        now_bar = self._bar_no()
        bar = None
        try:
            saved = self.app._saved_tp_block().get(self.config['symbol']) if getattr(self, 'app', None) else None
            if saved is not None and int(saved) >= now_bar:
                bar = int(saved)
        except Exception:
            pass
        if bar is None:
            t = self.api.last_tp_fill_ms(self.config['symbol'])
            if t and self._bar_no(t) >= now_bar:
                bar = self._bar_no(t)
        if bar is not None:
            self.config['tp_block_bar'] = bar
            self.config['_tp_block_logged'] = True
            self.log(f"⏳ 이번 봉에 이미 익절했습니다 → 다음 봉에서 신호 확인 후 진입", self.bot_type.upper())
            print(f"[⏳ 다음 봉 대기] {self.config['symbol']}: 이번 봉에 익절 기록 있음 (재시작 전/꺼진 사이)")

    # ==================== 💀 강제청산 후 다음 신호 대기 ====================
    def _set_liq_block(self, side, announce=True, why='liq'):
        """강제청산된(또는 🛑 버튼으로 직접 청산한) 방향(side)은 지금 이어지는 신호에서 다시 안 들어간다.
        신호가 끝나면(스위칭과 같은 기준) 풀린다. 반대 신호는 바로 진입 가능.
        why: 'liq' OKX 강제청산 / 'manual' 🛑 강제청산 버튼 / 'restore' 껐다 켜서 이어받음"""
        self.config['liq_block'] = side
        self.config['_liq_block_logged'] = False
        try:
            if getattr(self, 'app', None):
                self.app._refresh_running_state()
        except Exception:
            pass
        if announce:
            S = side.upper()
            head = {'liq': '⏸️ 강제청산 후 멈추지 않고 다음 신호를 기다립니다',
                    'manual': '⏸️ 직접 청산 — 봇은 멈추지 않고 다음 신호를 기다립니다',
                    'restore': '⏸️ 청산 후 다음 신호 대기를 이어갑니다',
                    'unknown': '⏸️ 청산 원인을 확인 못 해서 멈추지 않고 다음 신호를 기다립니다',
                    'external': '⏸️ 밖에서 청산됨 (OKX 앱 등) — 봇은 멈추지 않고 다음 신호를 기다립니다'}.get(why, '⏸️ 청산 후 다음 신호를 기다립니다')
            for t in ('LONG', 'SHORT'):
                self.log(f"{head} — 지금 {S} 신호에서는 다시 안 들어가고, "
                         f"{S} 신호가 끝난 뒤 새 신호(또는 반대 신호)가 뜨면 진입", t)
            if why in ('manual', 'external'):
                self.log(f"   진입을 완전히 막으려면 ⏸️ 정지 버튼을 누르세요", S)
        print(f"[⏸️ 다음 신호 대기] {self.config['symbol']} {side.upper()} ({why}) — 같은 신호 재진입 막음")

    def _liq_block_refresh(self):
        """매 루프 (포지션 있어도) — 강제청산된 쪽 봇만, 자기 신호로 '그 신호가 끝났는지' 본다.
        롱·숏 봇은 신호를 따로 새로 받으므로 다른 봇이 풀면 아직 옛 신호를 든 봇이 같은 방향으로 바로 들어갈 수 있다."""
        blk = self.config.get('liq_block')
        if blk != self.bot_type:
            return
        sw = getattr(self, '_cached_switch_signals', None) or getattr(self, '_cached_signals', None)
        if not sw:
            return
        still = (sw.get('ut_position_long', False) and sw.get('ema_long')) if blk == 'long' \
            else (sw.get('ut_position_short', False) and sw.get('ema_short'))
        if still:
            return
        self.config['liq_block'] = None
        try:
            if getattr(self, 'app', None):
                self.app._refresh_running_state()
        except Exception:
            pass
        self.log(f"🔓 청산된 {blk.upper()} 신호가 끝났습니다 → 다음 신호부터 다시 진입", blk.upper())
        print(f"[🔓 대기 해제] {self.config['symbol']} {blk.upper()} 신호 끝 → 다음 신호부터 진입")

    def _liq_block_check(self, signals=None):
        """진입 직전. 이 봇이 강제청산된 방향이고 그 신호가 아직 이어지면 True (진입 안 함). 반대 방향은 항상 False."""
        if self.config.get('liq_block') != self.bot_type:
            return False
        if not self.config.get('_liq_block_logged'):
            self.config['_liq_block_logged'] = True
            print(f"[⏸️ 대기] {self.config['symbol']} {self.bot_type.upper()}: 강제청산된 신호가 아직 이어지는 중 → 진입 안 함")
        return True

    def _restore_liq_block(self):
        """켤 때 포지션이 없으면: 강제청산 후 대기 중이었는지(저장 파일) / 꺼진 사이 강제청산됐는지(OKX 기록) 확인"""
        if self.config.get('one_shot'):
            return
        if time.time() - self.config.get('_liq_restore_at', 0) < 60:   # 롱·숏 봇이 둘 다 부르므로 한 번만
            return
        self.config['_liq_restore_at'] = time.time()
        side = None
        why = 'restore'
        try:
            side = self.app._saved_liq_block().get(self.config['symbol']) if getattr(self, 'app', None) else None
        except Exception:
            side = None
        if side not in ('long', 'short'):
            why = 'liq'
            r = self.api.last_liq_fill(self.config['symbol'])
            seen = self.config.get('liq_seen_ms') or 0
            try:
                seen = max(seen, int(self.app._saved_liq_seen().get(self.config['symbol']) or 0) if getattr(self, 'app', None) else 0)
            except Exception:
                pass
            if r and r[1] <= seen + 60_000:   # 이미 처리했던 강제청산 (대기도 이미 풀림) → 다시 막지 않는다
                r = None
            side = r[0] if r else None
            if side:
                self.config['liq_seen_ms'] = r[1]
                self.log(f"💀 꺼져 있는 사이 {side.upper()} 강제청산 기록이 있습니다", side.upper())
        if side in ('long', 'short'):
            self._set_liq_block(side, announce=True, why=why)

    def _reentry_blocked(self):
        b = self.config.get('tp_block_bar')
        return b is not None and self._bar_no() <= b

    def _tp_watch_interval(self):
        # 다시 걸기가 계속 실패하면 간격을 늘린다 (3분 → 최대 15분)
        return 180 * min(5, 1 + getattr(self, '_tp_watch_fails', 0))

    def _ensure_exchange_tp(self, pos):
        """포지션이 있는데 거래소 TP 주문이 없으면 다시 건다 (프로그램이 꺼져도 익절되게).
        🔁 '스위칭만'이면 반대로 — 남아 있는 TP 주문이 있으면 취소한다
        (청산 방식을 바꾼 순간 취소가 실패했거나, 막 들어간 포지션의 TP 가 바꾼 뒤에 걸린 경우)"""
        if self.config.get('exit_mode', 'tp') == 'switch':
            if self.api.has_open_tp(self.config['symbol']) is True:
                try:
                    self.api.cancel_all_orders(self.config['symbol'])
                    self.config[f"tp_algo_{pos['side']}"] = False
                    self.log(f"🧹 청산 방식이 스위칭만인데 거래소 TP 주문이 남아 있어 취소했습니다 (반대 신호까지 보유)",
                             pos['side'].upper())
                except Exception as e:
                    print(f"[🧹 TP 취소 실패] {self.config['symbol']}: {e}")
            return
        side = pos['side']
        existing = self.api.has_open_tp(self.config['symbol'])
        if existing is True:
            self._tp_watch_fails = 0
            return
        if existing is None:
            # 대기 주문 조회가 안 됨 → 이 포지션에 이번 실행 중 TP 를 건 적이 있으면 그대로 둔다.
            # 건 적이 없으면(이어받기 전 포지션 등) 같은 주문번호로 한 번 걸어본다 (중복 방지)
            if getattr(self, '_tp_ok_for', None) == (side.upper(), round(float(pos['entry_price']), 8)):
                return
            err = getattr(self.api, '_tp_query_err', {}) or {}
            print(f"[🛡️] {self.config['symbol']} 대기 주문 조회 실패 ({err.get('msg', '응답 없음')}) → TP 한 번 걸어봄")
        tp = self.config.get(f'entry_tp_{side}')
        if not tp:
            try:
                df = self.api.get_klines(self.config['symbol'], self.config['timeframe'])
                r = self.get_dynamic_tp(df) if df is not None else None
                tp = r[0] if isinstance(r, tuple) else r      # (TP%, ADX, 장세) 중 TP% 만
            except Exception:
                tp = None
            try:
                tp = float(tp) if tp else float(self.config.get('tp', 1.2))
            except (TypeError, ValueError):
                tp = float(self.config.get('tp', 1.2))
            self.config[f'entry_tp_{side}'] = tp
        self.log(f"🛡️ 거래소 익절 주문이 없어서 다시 겁니다 (TP {tp}%)", side.upper())
        ok = self.place_exchange_tp(side.upper(), pos['entry_price'], tp)
        self._tp_watch_fails = 0 if ok else getattr(self, '_tp_watch_fails', 0) + 1

    def _takeover_position(self, pos):
        """🔄 OKX에 열려 있는 포지션을 청산하지 않고 그대로 이어받는다.

        인터넷이 끊겼다 복구됐거나, 프로그램을 다시 켰거나, 시작 버튼을
        다시 눌렀을 때 — 멀쩡한 포지션을 시장가로 닫아 손실을 확정짓지
        않도록 한다. 진입가·ROI·TP를 OKX 실제 값으로 복원한다.
        """
        side = pos['side']                     # 'long' / 'short'
        pos_type = side.upper()
        entry = pos['entry_price']
        roi = pos.get('roi_pct', 0.0)

        # 🔒 코인당 LONG/SHORT 봇 2개가 동시에 시작하므로 한 번만 실행되게 막는다
        #    (안 막으면 TP 주문이 두 번 걸리고 로그도 두 번 찍힌다)
        with CLOSE_LOCK:
            last = self.config.get('_takeover_at', 0)
            if time.time() - last < 60:
                self.config['has_position'] = True
                print(f"[🔄 이어받기 생략] {self.config['symbol']} {self.bot_type.upper()} "
                      f"— 다른 봇이 이미 처리함")
                return
            self.config['_takeover_at'] = time.time()

        self.config['has_position'] = True
        self.config['_cached_position'] = pos
        self.config['roi'][f'{side}_entry'] = entry
        self.config['roi'][f'{side}_current'] = roi
        self.config['roi'][f'{side}_max'] = max(self.config['roi'].get(f'{side}_max', 0) or 0, roi)
        self.config['roi'][f'{side}_min'] = min(self.config['roi'].get(f'{side}_min', 0) or 0, roi)
        if not self.config.get(f'chart_entry_{side}'):
            self.config[f'chart_entry_{side}'] = entry
        if not self.config.get(f'entry_fee_{side}'):
            self.config[f'entry_fee_{side}'] = self.config['amount'] * self.config['leverage'] * FEE_RATE

        # TP 기준이 없으면 지금 시장 상태로 다시 정한다
        #   (이게 있어야 폴링 익절과 외부청산 감지가 동작한다)
        if not self.config.get(f'entry_tp_{side}'):
            tp = self.config.get('tp_sideways', 1.2)
            try:
                df = self.api.get_klines(self.config['symbol'], self.config['timeframe'])
                if df is not None and len(df) > 60:
                    tp, _adx, _mt = self.get_dynamic_tp(df[:-1])
            except Exception:
                pass
            self.config[f'entry_tp_{side}'] = tp

        print(f"[🔄 포지션 이어받음] {self.config['symbol']} {pos_type}")
        print(f"   진입가 ${entry} | 수량 {pos['amount']} | ROI {roi:+.2f}% | PNL ${pos['pnl']:.2f}")
        print(f"   TP {self.config[f'entry_tp_{side}']}% 기준으로 계속 관리합니다 (청산 안 함)")
        self.log(f"🔄 기존 {pos_type} 포지션 이어받음 — 진입가 ${entry} | ROI {roi:+.2f}%", pos_type)
        self.log(f"   청산하지 않고 그대로 관리합니다.", pos_type)

        # 거래소 TP 주문이 사라졌으면 다시 걸어준다 (이미 있으면 그대로 둔다)
        try:
            if self.config.get('exit_mode', 'tp') != 'switch':
                existing = self.api.has_open_tp(self.config['symbol'])
                if existing is True:
                    self.config[f'tp_algo_{side}'] = True
                    print(f"   기존 TP 주문이 살아 있어 그대로 둡니다")
                else:
                    self.place_exchange_tp(pos_type, entry, self.config[f'entry_tp_{side}'])
        except Exception as e:
            print(f"[{self.config['symbol']}] TP 재등록 실패(폴링 익절로 대체): {e}")

    def _run(self):
        if self.is_reconnect:
            print(f"[🔄 재연결] {self.config['symbol']} {self.bot_type.upper()} - 포지션/ROI 유지!")
            try:
                ep = self.api.get_position(self.config['symbol'])
                if ep:
                    self._takeover_position(ep)
                elif ep is False:
                    print(f"[🔄 재연결] {self.config['symbol']} 포지션 없음")
                    self._restore_tp_block()
                    self._restore_liq_block()
                else:
                    print(f"[🔄 재연결] {self.config['symbol']} 포지션 확인 안 됨 (API 응답 없음)")
            except Exception as e:
                print(f"[🔄 재연결] {self.config['symbol']} 확인 실패: {e}")
        else:
            print(f"[🔍 시작 체크] {self.config['symbol']} - 기존 포지션 확인 중...")
            took_over = False
            try:
                existing_position = self.api.get_position(self.config['symbol'])
                if existing_position:
                    # 🔥 기존 포지션은 절대 청산하지 않는다 — 그대로 이어받는다.
                    #    (인터넷 끊김/재시작 후 시작 버튼을 눌러도 손실이 확정되지 않도록)
                    self._takeover_position(existing_position)
                    took_over = True
                elif existing_position is None:
                    # API 실패 — 포지션이 있는지 없는지 모름. 건드리지 않는다.
                    print(f"[⚠️ 확인 불가] {self.config['symbol']} API 응답 없음 "
                          f"— 기존 포지션에 손대지 않고 시작합니다")
                else:
                    print(f"[✅ 포지션 없음] {self.config['symbol']} 깨끗한 상태로 시작!")
                    print(f"")
                    self._restore_tp_block()
                    self._restore_liq_block()
                    # 🔥 이전 세션의 잔여 TP 주문 정리 (포지션이 확실히 없을 때만)
                    try:
                        self.api.cancel_all_orders(self.config['symbol'])
                    except Exception:
                        pass
            except Exception as e:
                print(f"[⚠️ 체크 실패] {self.config['symbol']} 포지션 확인 실패: {e}")
                print(f"")

            # 🔥 포지션을 이어받았으면 진입가·ROI를 지우면 안 된다
            if not took_over:
                print(f"[🔄 초기화] {self.config['symbol']} ROI 및 진입가 초기화 중...")
                self.config['roi'] = {
                    'long_entry': None, 'long_current': 0, 'long_max': 0, 'long_min': 0,
                    'short_entry': None, 'short_current': 0, 'short_max': 0, 'short_min': 0,
                }
                self.config['chart_entry_long'] = None
                self.config['chart_entry_short'] = None
                self.config['restart_entry_long'] = None
                self.config['restart_entry_short'] = None
                self.config['entry_fee_long'] = 0
                self.config['entry_fee_short'] = 0
                self.config['entry_tp_long'] = None
                self.config['entry_tp_short'] = None
                print(f"[✅ 초기화 완료] {self.config['symbol']} 모든 데이터 리셋!")
                print(f"")
        
        # 시작하자마자 즉시 체크 (0초 대기)
        first_check = True
        last_heartbeat = time.time()  # 🔥 하트비트
        loop_count = 0
        consecutive_errors = 0  # 🔥 연속 오류 카운터
        last_api_resync = time.time()  # 🔥 API 재동기화
        
        print(f"[🚀 봇 시작] {self.config['symbol']} - 스레드 시작!")
        print(f"")
        
        while self.running:
            try:
                loop_count += 1
                
                # 🔥 하트비트 (1시간마다 = 3600초)
                if time.time() - last_heartbeat > 3600:
                    print(f"[💓] {self.config['symbol']} 동작 중 (루프 #{loop_count}, {datetime.now().strftime('%Y-%m-%d %H:%M:%S')})")
                    print(f"   플래그: entering_long={self.config.get('is_entering_long')}, entering_short={self.config.get('is_entering_short')}, closing={self.config.get('is_closing')}")
                    print(f"   연속오류: {consecutive_errors}회")
                    last_heartbeat = time.time()
                
                # 🔥 API 시간 재동기화 (6시간마다)
                if time.time() - last_api_resync > 21600:
                    try:
                        self.api._sync_time()
                        print(f"[🔄 시간 재동기화] {self.config['symbol']}")
                        last_api_resync = time.time()
                    except:
                        pass
                
                # 🔥 플래그 타임아웃 (stuck 방지) - 봇 타입별!
                entering_key = f'is_entering_{self.bot_type}'
                if self.config.get(entering_key):
                    start_time = self.config.get(f'{entering_key}_start', 0)
                    if start_time > 0 and time.time() - start_time > 60:
                        print(f"[⚠️ 리셋] {self.config['symbol']}: {entering_key} 60초 stuck")
                        self.config[entering_key] = False
                
                if self.config.get('is_closing'):
                    start_time = self.config.get('is_closing_start', 0)
                    if start_time > 0 and time.time() - start_time > 30:
                        print(f"[⚠️ 리셋] {self.config['symbol']}: is_closing 30초 stuck")
                        self.config['is_closing'] = False
                
                # 🔥🔥🔥 루프 주기: 포지션 있으면 1초, 없으면 5초 (청산 직후 1분은 1초 — 익절 후 재진입을 빨리)
                #   (측정: 코인 10개 모두 보유 시 API 가중치 분당 약 640 = 한도 2,400의 27%)
                if not first_check:
                    _just_closed = time.time() - (self.config.get('last_close_time') or 0) < 60
                    loop_interval = 1 if (self.config.get('has_position') or _just_closed) else 5
                    time.sleep(loop_interval)
                first_check = False
                
                # 🔥🔥🔥 캔들 조회 주기 (1시간봉이라 더 자주 볼 필요 없음)
                # 포지션 있으면 6초마다 (1초 루프 × 6회)
                # 포지션 없으면 15초마다 (5초 루프 × 3회)
                if not hasattr(self, '_kline_check_count'):
                    self._kline_check_count = 0
                self._kline_check_count += 1
                
                # 청산 직후 1분은 루프가 1초라 → 차트는 5번에 1번(5초)만 (캐시 5초와 같게, API 낭비 없게)
                _jc = time.time() - (self.config.get('last_close_time') or 0) < 60
                kline_interval = 6 if self.config.get('has_position') else (5 if _jc else 3)
                
                if self._kline_check_count >= kline_interval:
                    self._kline_check_count = 0
                    df = self.api.get_klines(self.config['symbol'], self.config['timeframe'])
                    if df is None or len(df) < 60:
                        consecutive_errors += 1
                        if consecutive_errors >= 10:
                            print(f"[⚠️ 네트워크] {self.config['symbol']}: 연속 {consecutive_errors}회 실패, 30초 대기")
                            time.sleep(30)
                        continue
                    
                    # 성공 시 오류 카운터 리셋
                    consecutive_errors = 0
                    
                    # 🔥🔥🔥 신호 기준 봉 선택
                    #   'ut_close'  = UT 는 완성된 봉, EMA 는 진행 중인 봉 포함 (UT 리페인팅 없음)
                    #   'confirmed' = 완성된 봉만 (트레이딩뷰와 동일, 리페인팅 없음)
                    #   'live'      = 진행 중인 봉 포함 (신호 즉시 반응, 리페인팅 가능)
                    _mode = self.config.get('signal_mode', SIGNAL_MODE)
                    if _mode == 'confirmed':
                        df_closed = df[:-1]
                    else:
                        df_closed = df
                        if _mode == 'live':
                            # 🔍 진행 중이던 기준봉이 닫혔으면 리페인팅 여부 판정 후 로그
                            self.check_repaint(df)

                    # 캐시에 저장
                    self._cached_df = df_closed
                    self._cached_signals = calc_signals(df, self.config)
                    # 🔄 스위칭은 봉이 확정된 신호로만 (SWITCH_MODE='close') — 봉 중간 EMA 크로스로 뒤집지 않게
                    self._cached_switch_signals = (calc_signals(df, dict(self.config, signal_mode='confirmed'))
                                                   if SWITCH_MODE == 'close' else self._cached_signals)
                    self._cached_dynamic_tp = self.get_dynamic_tp(df_closed)

                    # 💸 포지션 보유 중이면 정각(펀딩 정산)이 지난 뒤 누적 펀딩비 보고
                    #    (LONG 봇만 조회 — 코인당 1번이면 충분, API 부하 절감)
                    if self.config.get('has_position') and self.bot_type == 'long':
                        self.report_funding()


                else:
                    # 캐시된 데이터 사용
                    if not hasattr(self, '_cached_df') or self._cached_df is None:
                        continue  # 아직 캐시 없으면 스킵
                    df_closed = self._cached_df
                
                # 캐시된 신호 사용
                if not hasattr(self, '_cached_signals') or self._cached_signals is None:
                    continue
                signals = self._cached_signals
                self._liq_block_refresh()      # 💀 강제청산 후 대기 — 그 신호가 끝났으면 풂 (청산된 쪽 봇만, 자기 신호로)
                dynamic_tp, adx_value, market_type = self._cached_dynamic_tp if hasattr(self, '_cached_dynamic_tp') else (self.config.get('tp', 1.5), 25, '추세장')
                
                # 🔥🔥🔥 포지션 확인
                # 포지션 있으면 매 루프마다 (2초)
                # 포지션 없으면 60초마다 (5초 루프 × 12회)
                if self.config.get('is_entering_long') or self.config.get('is_entering_short') or self.config.get('is_closing'):
                    current_position = self.api.get_position(self.config['symbol'])
                elif self.config.get('has_position'):  # 포지션 있으면 매번 체크 (3초마다)
                    current_position = self.api.get_position(self.config['symbol'])
                    if current_position is None:
                        # 🔥 API 실패(None)면 has_position 유지 + 이전 캐시 사용!
                        # 이래야 TP/SL 체크가 계속 됨 (익절 가능!)
                        current_position = self.config.get('_cached_position')
                    elif current_position is False or not current_position:
                        # 🔁 '포지션 없음'이 나와도 바로 믿지 않고 최신 값으로 한 번 더 확인
                        #    (다른 봇 스레드의 조회가 '진입 체결 직전' 상태를 읽어 와서, 막 들어간 포지션을
                        #     없다고 판단 → 그 뒤 익절을 못 알아채 기록이 빠지던 문제)
                        _re = None
                        try:
                            self.api.invalidate_position_cache()
                            _re = self.api.get_position(self.config['symbol'])
                        except Exception:
                            _re = None
                        if _re or _re is None:
                            # 실제로는 포지션이 있음(_re) 또는 확인 실패(None) → 청산으로 보지 않고 다음 루프에서 다시
                            current_position = _re if _re else self.config.get('_cached_position')
                        else:
                            if (self.config.get('_cached_position') and not self.config.get('is_closing')
                                    and self.config.get('tp_block_bar') != self._bar_no()):
                                # 봇이 닫은 게 아닌데 포지션이 사라짐 → 원인 확인(몇 초) 전에 먼저 이번 봉 진입을 막는다
                                #   (롱·숏 봇 스레드가 따로 돌아서, 그 사이 다른 쪽이 바로 재진입하는 것 방지)
                                self._block_reentry_this_bar(announce=False)
                            _prev = self.config.get('_cached_position')
                            if (isinstance(_prev, dict) and not self.config.get('is_closing')
                                    and self.config.get(f"entry_tp_{_prev.get('side')}")):
                                # 거래소에서 닫힘 → 기록 정리(손익·엑셀)가 끝날 때까지 새 진입 대기
                                #   (롱·숏 봇 스레드가 따로 돌아서, 정리 도중 다른 쪽이 재진입하면 정리가 새 포지션 값을 지웠음)
                                self.config['_recording_close'] = time.time()
                            self.config['has_position'] = False  # 실제로 포지션 없음
                            # 🔥 봇이 청산한 게 아니면 = 거래소 TP 주문 체결 → 기록!
                            self._handle_external_close()
                else:
                    # 포지션 없으면 60초마다 (5초 × 12회)
                    if not hasattr(self, '_position_check_count'):
                        self._position_check_count = 0
                    self._position_check_count += 1
                    
                    if self._position_check_count >= 12:  # 60초마다
                        current_position = self.api.get_position(self.config['symbol'])
                        self._position_check_count = 0
                        if current_position:
                            self.config['has_position'] = True
                    else:
                        current_position = None
                
                # 🔥 봇 루프에서 가져온 포지션을 coin에 캐시 (ROI 표시용)
                if current_position and isinstance(current_position, dict):
                    self.config['_cached_position'] = current_position
                    if current_position.get('leverage'):
                        # 실제 포지션 배율 (설정을 3배→5배로 바꾼 직후 남아 있던 3배 포지션도 정확히 계산)
                        self.config['_pos_lev'] = int(current_position['leverage'])
                elif current_position is False and not self.config.get('has_position'):
                    # 포지션이 사라졌어도 '청산 처리(기록)'가 끝나기 전에는 지우지 않는다
                    #   (진입 직후 10초 '진입 중' 동안 익절되면, 그 경로에서 먼저 지워져 기록이 빠졌음)
                    self.config['_cached_position'] = None

                # 🛡️ 거래소 익절 주문 감시: 포지션이 있는데 TP 주문이 없으면 다시 건다 (3분마다)
                if (current_position and isinstance(current_position, dict)
                        and current_position.get('side') == self.bot_type
                        and not self.config.get('is_closing')
                        and time.time() - getattr(self, '_tp_watch_at', 0) > self._tp_watch_interval()):
                    self._tp_watch_at = time.time()
                    try:
                        self._ensure_exchange_tp(current_position)
                    except Exception as e:
                        print(f"[🛡️ TP 감시 오류] {self.config['symbol']}: {e}")
                
                # 🔥 신호는 항상 업데이트 (포지션 유무 무관!)
                # 📊 현재 신호 - ut_position 사용 (현재 UT Bot 상태)
                current_long_signal = signals.get('ut_position_long', False) and signals['ema_long']
                current_short_signal = signals.get('ut_position_short', False) and signals['ema_short']
                
                # 📊 이전 신호 (없으면 None)
                prev_signals = self.config.get('prev_signals', {})
                prev_long_signal = prev_signals.get('long_signal')
                prev_short_signal = prev_signals.get('short_signal')
                
                # 진입 로직
                if not current_position and not self.config.get('has_position'):
                    # 포지션이 없을 때만 진입 (has_position 플래그도 체크!)
                    side = None
                    pos_type = None
                    
                    # 🚨 최근 청산 확인 (2초 강제 대기) - coin에서 공유
                    #   (중복 진입은 진입 직전 포지션 재확인이 따로 막는다. 예전 5초 → 익절 후 재진입이 느렸음)
                    if self.config.get('last_close_time'):
                        time_since_close = time.time() - self.config['last_close_time']
                        if time_since_close < 2:
                            # 🔥 대기 중에는 신호 업데이트 안 함! (False 유지)
                            # 대기 완료 후 False→True 감지
                            continue

                    # 📝 거래소에서 닫힌 포지션의 기록 정리 중이면 끝날 때까지 대기 (보통 1~2초, 최대 30초)
                    if time.time() - (self.config.get('_recording_close') or 0) < 30:
                        continue

                    # ⏳ 익절한 봉이면 신호 확인 자체를 다음 봉까지 쉰다 (콘솔에 5초마다 같은 줄이 쌓이지 않게)
                    if self._reentry_blocked():
                        if not self.config.get('_tp_block_logged'):
                            self.config['_tp_block_logged'] = True
                            self.log(f"⏳ 익절한 봉이라 다음 봉에서 신호 확인 후 진입", self.bot_type.upper())
                        continue

                    # 이 봇(롱/숏)이 꺼져 있으면 진입 확인을 건너뛴다 (정지된 코인이 5초마다 콘솔에 신호를 찍던 것 방지)
                    if not self.config.get(f'{self.bot_type}_active'):
                        continue

                    # 💀 강제청산된 방향의 신호가 아직 이어지면 이 봇은 진입 안 함 (반대 방향은 그대로 진입)
                    if self._liq_block_check(signals):
                        continue

                    # 🔍 디버깅 - 신호 상태 (5초마다)
                    if not hasattr(self, '_last_signal_debug'):
                        self._last_signal_debug = 0
                    if time.time() - self._last_signal_debug > 5:
                        self._last_signal_debug = time.time()
                        if current_long_signal or current_short_signal:
                            print(f"[신호 체크] {self.config['symbol']}")
                            print(f"  Current: LONG={current_long_signal} SHORT={current_short_signal}")
                            print(f"  Prev: LONG={prev_long_signal} SHORT={prev_short_signal}")
                            print(f"  Active: LONG={self.config['long_active']} SHORT={self.config['short_active']}")
                            print(f"  Position: {current_position is not None}")
                    
                    # 🔔 신호 변경 감지
                    # 1. 처음 시작 (prev=None) + 현재 신호 True → 진입 OK!
                    # 2. False→True 변경 → 진입 OK!
                    # 3. True→True 유지 → 진입 안 함
                    
                    long_signal_new = False
                    short_signal_new = False
                    
                    # LONG 신호 체크
                    if current_long_signal:
                        if prev_long_signal is None:
                            # 처음 시작 + 신호 있음 → 진입!
                            long_signal_new = True
                            print(f"[진입 신호] {self.config['symbol']} LONG: None→True")
                        elif prev_long_signal is False:
                            # False→True 변경 → 진입!
                            long_signal_new = True
                            print(f"[진입 신호] {self.config['symbol']} LONG: False→True")
                        elif prev_long_signal is True:
                            # 🔥 포지션 없으면 재진입 허용!
                            if current_position:  # 포지션 있으면 차단
                                print(f"[진입 차단] {self.config['symbol']} LONG: 포지션 있음")
                            else:
                                long_signal_new = True
                                print(f"[진입 신호] {self.config['symbol']} LONG: True→True (신호 유지)")
                    
                    # SHORT 신호 체크
                    if current_short_signal:
                        if prev_short_signal is None:
                            # 처음 시작 + 신호 있음 → 진입!
                            short_signal_new = True
                            print(f"[진입 신호] {self.config['symbol']} SHORT: None→True")
                        elif prev_short_signal is False:
                            # False→True 변경 → 진입!
                            short_signal_new = True
                            print(f"[진입 신호] {self.config['symbol']} SHORT: False→True")
                        elif prev_short_signal is True:
                            # 🔥 포지션 없으면 재진입 허용!
                            if current_position:  # 포지션 있으면 차단
                                print(f"[진입 차단] {self.config['symbol']} SHORT: 포지션 있음")
                            else:
                                short_signal_new = True
                                print(f"[진입 신호] {self.config['symbol']} SHORT: True→True (신호 유지)")
                    
                    # 🚫 이미 진입 중이면 신호 감지 차단 - 봇 타입별!
                    entering_key = f'is_entering_{self.bot_type}'
                    if self.config.get(entering_key):
                        print(f"[진입 차단] {self.config['symbol']}: {entering_key}=True")
                        continue
                    
                    # 🔥 각 봇은 자기 타입만 진입!
                    # LONG 봇은 LONG만, SHORT 봇은 SHORT만
                    # 🔥 손절 쿨다운 체크: 손절 후에는 신호 2개 (UT + EMA) 모두 True일 때만 진입!
                    if self.bot_type == 'long' and self.config['long_active'] and long_signal_new:
                        # 🔥🔥🔥 4H UT 필터 체크!
                        if self.app:
                            filter_4h = self.app.get_4h_filter(self.config['symbol'])
                            if not filter_4h.get('ut_long', True):
                                print(f"[4H 필터] {self.config['symbol']} LONG 차단: 4H UT가 SHORT")
                                continue
                        

                        # 손절 쿨다운 중이면 신호 2개 모두 확인
                        if self.config.get('sl_cooldown_long'):
                            if current_long_signal:  # UT + EMA 둘 다 True
                                print(f"[🔓 쿨다운 해제] {self.config['symbol']} LONG: 신호 2개 충족!")
                                self.config['sl_cooldown_long'] = False
                            else:
                                print(f"[⏸️ 쿨다운 중] {self.config['symbol']} LONG: 신호 2개 충족 대기")
                                continue  # 진입 안 함
                        
                        side = 'BUY'
                        pos_type = 'LONG'
                        print(f"[진입 시도] {self.config['symbol']} LONG")
                        print(f"  UT Bot 상태: {signals.get('ut_position_long', False)} | EMA LONG: {signals['ema_long']}")
                        print(f"  → AND 조건: {current_long_signal}")
                        print(f"  🔍 long_active={self.config['long_active']}")
                        print(f"  🔍 long_signal_new={long_signal_new}")
                        print(f"  🔍 current_position={current_position}")
                        print(f"  🔍 is_entering_long={self.config.get('is_entering_long')}")
                    # 숏이 활성화되어 있고 NEW 숏 신호 발생
                    elif self.bot_type == 'short' and self.config['short_active'] and short_signal_new:
                        # 🔥🔥🔥 4H UT 필터 체크!
                        if self.app:
                            filter_4h = self.app.get_4h_filter(self.config['symbol'])
                            if not filter_4h.get('ut_short', True):
                                print(f"[4H 필터] {self.config['symbol']} SHORT 차단: 4H UT가 LONG")
                                continue
                        

                        # 손절 쿨다운 중이면 신호 2개 모두 확인
                        if self.config.get('sl_cooldown_short'):
                            if current_short_signal:  # UT + EMA 둘 다 True
                                print(f"[🔓 쿨다운 해제] {self.config['symbol']} SHORT: 신호 2개 충족!")
                                self.config['sl_cooldown_short'] = False
                            else:
                                print(f"[⏸️ 쿨다운 중] {self.config['symbol']} SHORT: 신호 2개 충족 대기")
                                continue  # 진입 안 함
                        
                        side = 'SELL'
                        pos_type = 'SHORT'
                        print(f"[진입 시도] {self.config['symbol']} SHORT")
                        print(f"  UT Bot 상태: {signals.get('ut_position_short', False)} | EMA SHORT: {signals['ema_short']}")
                        print(f"  → AND 조건: {current_short_signal}")
                        print(f"  🔍 short_active={self.config['short_active']}")
                        print(f"  🔍 short_signal_new={short_signal_new}")
                        print(f"  🔍 current_position={current_position}")
                        print(f"  🔍 is_entering_short={self.config.get('is_entering_short')}")
                    
                    # 🔥 진입 안 하는 경우 상세 로그
                    if not side:
                        # 꺼진 봇은 10분에 한 번만 알림 (예전엔 5초마다 콘솔에 쌓였음)
                        _off = [d for d, sig in (('LONG', long_signal_new), ('SHORT', short_signal_new))
                                if sig and not self.config[f'{d.lower()}_active']]
                        if _off and time.time() - getattr(self, '_inactive_print_at', 0) > 600:
                            self._inactive_print_at = time.time()
                            for d in _off:
                                print(f"[❌ 진입 불가] {self.config['symbol']} {d}: 봇 비활성화 (시작 버튼을 누르면 진입)")
                        
                        # 신호는 있지만 진입 안된 경우
                        if current_long_signal and not long_signal_new:
                            print(f"[⚠️ 진입 안됨] {self.config['symbol']} LONG: prev={prev_long_signal}, current={current_long_signal}")
                        if current_short_signal and not short_signal_new:
                            print(f"[⚠️ 진입 안됨] {self.config['symbol']} SHORT: prev={prev_short_signal}, current={current_short_signal}")
                        
                        # 🔥 진입 안 하는 경우 신호 업데이트 안 함!
                        # prev 상태 유지 → 다음에 버튼 켜면 진입 가능
                    
                    # ⏳ 익절한 봉에서는 재진입하지 않고 다음 봉에서 신호를 다시 확인 (REENTRY='next_bar')
                    if side and self._reentry_blocked():
                        if not self.config.get('_tp_block_logged'):
                            self.config['_tp_block_logged'] = True
                            self.log(f"⏳ 익절한 봉이라 다음 봉에서 신호 확인 후 진입", pos_type)
                        side = None

                    if side:
                        # 🔒 진입 전 Lock으로 원자적 체크!
                        entering_key = f'is_entering_{self.bot_type}'
                        
                        with ENTRY_LOCK:
                            # 🔥🔥🔥 LONG이든 SHORT이든 어떤 봇이 진입 중이면 차단!
                            if self.config.get('is_entering_long') or self.config.get('is_entering_short'):
                                continue
                            # 🔒 즉시 플래그 설정 (Lock 안에서!)
                            self.config[entering_key] = True
                            self.config[f'{entering_key}_start'] = time.time()
                        
                        # 🔒 포지션 재확인 (다른 봇이 진입했을 수 있음)
                        double_check_position = self.api.get_position(self.config['symbol'])
                        if double_check_position:
                            print(f"[진입 차단] {self.config['symbol']}: 포지션 이미 존재!")
                            self.config[entering_key] = False
                            continue
                        # 🔥 API 실패(None)면 안전하게 진입 차단!
                        if double_check_position is None and self.config.get('has_position'):
                            print(f"[진입 차단] {self.config['symbol']}: API 실패 + has_position=True")
                            self.config[entering_key] = False
                            continue
                        
                        try:
                            # 🧹 포지션이 없는 게 확인됐으니 남은 대기 주문(이전 TP 등) 정리
                            #    — 취소가 실패해 남은 옛 '전량 청산' TP 가 새 포지션을 바로 닫는 일 방지
                            if double_check_position is False:
                                try:
                                    self.api.cancel_all_orders(self.config['symbol'])
                                except Exception:
                                    pass
                            # 🔥 격리 모드 설정 (고정)
                            self.api.set_margin_type(self.config['symbol'], 'ISOLATED')
                            
                            # 진입
                            if self.api.set_leverage(self.config['symbol'], self.config['leverage']):
                                self.config['_pos_lev'] = self.config['leverage']
                            
                            # 수량 계산 (레버리지 고려)
                            qty = (self.config['amount'] * self.config['leverage']) / signals['price']
                            
                            # 🔥 코인별 소수점 = OKX 거래소 정보(stepSize) 그대로 (코드에 적어두지 않음)
                            _, qty = self.api.round_qty(self.config['symbol'], qty)
                            min_qty = self.api.min_qty(self.config['symbol'])
                            
                            # 최소 주문량 체크
                            if qty < min_qty:
                                self.log(f"⚠️ 주문 금액이 너무 작습니다! 현재:{qty} 최소:{min_qty}", pos_type)
                                self.log(f"   💡 진입금을 늘리거나 레버리지를 높이세요", pos_type)
                                self.config[entering_key] = False
                                continue

                            # One-Way Mode: positionSide 없이 주문
                            order = self.api.create_order(self.config['symbol'], side, qty)
                            if order:
                                # 🔥 진입 시점의 TP 저장 (LONG/SHORT 분리!)
                                if pos_type == 'LONG':
                                    self.config['entry_tp_long'] = dynamic_tp
                                    self.config['tp_reached_long'] = False
                                else:  # SHORT
                                    self.config['entry_tp_short'] = dynamic_tp
                                    self.config['tp_reached_short'] = False
                                
                                # 진입 시간 기록
                                self.config['entry_time'] = time.time()
                                
                                # 목표 ROI 계산 (동적 TP 사용)
                                target_tp_roi = dynamic_tp * self.config['leverage']
                                
                                # 🔥 목표 USDT 계산 (LONG/SHORT 분리!)
                                target_usdt = float(qty) * float(signals['price']) * (dynamic_tp / 100)  # 실제 주문금액 × TP%
                                if pos_type == 'LONG':
                                    self.config['target_usdt_long'] = target_usdt
                                else:  # SHORT
                                    self.config['target_usdt_short'] = target_usdt
                                
                                # 🔥 수수료 계산 및 즉시 통계 반영!
                                leverage = self.config['leverage']
                                position_size = float(qty) * float(signals['price'])  # 실제 주문금액 (수량 단위 반영)
                                entry_fee = position_size * self.api.fee_rate()  # 실제 수수료율 (체결에서 학습, 없으면 FEE_RATE)
                                
                                # 🔥 진입 수수료 저장
                                if pos_type == 'LONG':
                                    self.config['entry_fee_long'] = entry_fee
                                    # 🔥 즉시 통계에 반영!
                                    self.config['stats']['long_fee'] = self.config['stats'].get('long_fee', 0) + entry_fee
                                else:
                                    self.config['entry_fee_short'] = entry_fee
                                    # 🔥 즉시 통계에 반영!
                                    self.config['stats']['short_fee'] = self.config['stats'].get('short_fee', 0) + entry_fee
                                
                                # 🔥 전체 수수료 및 PNL에 즉시 반영!
                                self.config['stats']['total_fee'] = self.config['stats'].get('total_fee', 0) + entry_fee
                                self.config['stats']['total_pnl'] -= entry_fee  # 진입 시점에 차감!
                                self.config[f'_fee_charged_{pos_type.lower()}'] = entry_fee  # 청산 때 중복 차감 방지용
                                
                                # 🔥 통계 UI 즉시 업데이트!
                                self.stats_callback()
                                
                                # 🔥🔥🔥 메인넷 차트 진입가 저장! (ROI 0% 시작용)
                                # 테스트넷 체결가가 아닌 메인넷 차트 가격 사용
                                chart_entry_price = signals['price']  # 메인넷 현재가
                                if pos_type == 'LONG':
                                    self.config['chart_entry_long'] = chart_entry_price
                                else:
                                    self.config['chart_entry_short'] = chart_entry_price
                                
                                # 로그 출력 (동적 TP 값으로 표시)
                                entry_price_str = self.format_price(signals['price'])
                                self.log(f"✅ {pos_type} 진입! ${entry_price_str} | {qty}개 | {self.config['timeframe']} | {self.config['leverage']}x", pos_type)
                                _w = self._why(signals, SIGNAL_MODE != 'confirmed')
                                if _w:
                                    self.log(_w, pos_type)
                                self.log(f"   📊 ADX: {adx_value:.1f} ({market_type}) → TP {dynamic_tp}%", pos_type)
                                if self.config.get('exit_mode', 'tp') != 'switch':
                                    self.log(f"   🎯 TP: 가격+{dynamic_tp:.2f}% → ROI +{target_tp_roi:.2f}% → 💰 ${target_usdt:.2f}", pos_type)
                                self.log(f"   💵 주문금액 ${position_size:,.2f} (진입금 {self.config['amount']:g} × {leverage}배"
                                         + (f", 수량 단위 때문에 {position_size / (self.config['amount'] * leverage) * 100:.0f}%" if abs(position_size - self.config['amount'] * leverage) > 0.02 * self.config['amount'] * leverage else "")
                                         + ")", pos_type)
                                self.log(f"   💸 예상 수수료: ${entry_fee:.3f} + ${entry_fee:.3f} = ${entry_fee*2:.3f} ({self.api.fee_rate()*200:.3f}%)", pos_type)
                                self.log(f"   🛡️ SL: AUTO (스위칭)", pos_type)
                                # 🔍 즉시진입 모드면 리페인팅 추적 시작
                                self.mark_live_entry(pos_type, df_closed, signals['price'])
                                # 💸 지금 펀딩비율이 얼마인지 알려주기
                                self.log_funding_rate(pos_type)
                                
                                # 🔥 포지션 있음 플래그 설정!
                                self.config['has_position'] = True
                                

                                
                                # 콘솔 출력
                                print(f"[✅ 진입] {self.config['symbol']} {pos_type} ${entry_price_str} | ADX={adx_value:.1f} ({market_type}) | TP={dynamic_tp}%")
                                print(f"   💰 목표 USDT: ${target_usdt:.2f} | 💸 예상 수수료: ${entry_fee*2:.3f} ({self.api.fee_rate()*200:.3f}%)")
                                
                                # 🔥 order response에서 평균 체결가 가져오기!
                                filled_price = None
                                
                                # 1차 시도: order response에서 직접 가져오기
                                if order and 'avgPrice' in order and order['avgPrice']:
                                    filled_price = float(order['avgPrice'])
                                    print(f"[{self.config['symbol']}] 체결 가격: ${filled_price:.2f}")
                                
                                # 2차 시도: order 정보 재조회
                                if not filled_price and order and 'orderId' in order:
                                    try:
                                        time.sleep(0.5)  # 0.5초 대기
                                        order_info = self.api.get_order(self.config['symbol'], order['orderId'])
                                        if order_info and 'avgPrice' in order_info and order_info['avgPrice']:
                                            filled_price = float(order_info['avgPrice'])
                                            print(f"[{self.config['symbol']}] 체결 가격: ${filled_price:.2f} (재조회)")
                                    except Exception as e:
                                        print(f"[{self.config['symbol']}] order 재조회 실패: {e}")
                                
                                # 3차 시도: 체결 내역(fills)에서 계산
                                if not filled_price and order and 'fills' in order and order['fills']:
                                    try:
                                        total_qty = sum(float(fill['qty']) for fill in order['fills'])
                                        total_cost = sum(float(fill['price']) * float(fill['qty']) for fill in order['fills'])
                                        if total_qty > 0:
                                            filled_price = total_cost / total_qty
                                            print(f"[{self.config['symbol']}] 체결 가격: ${filled_price:.2f} (fills 계산)")
                                    except Exception as e:
                                        print(f"[{self.config['symbol']}] fills 계산 실패: {e}")
                                
                                # 출력 (체결가를 못 가져왔을 경우)
                                if not filled_price:
                                    print(f"[{self.config['symbol']}] 체결 가격 조회 실패 - position에서 확인 예정")
                                
                                # 🔥 ROI 완전 초기화 (진입가 같아도 초기화!)
                                if pos_type == 'LONG':
                                    self.config['roi']['long_entry'] = None
                                    self.config['roi']['long_current'] = 0
                                    self.config['roi']['long_max'] = 0
                                    self.config['roi']['long_min'] = 0
                                    # 🔥 order 체결가를 restart_entry로 설정! (가장 정확!)
                                    if filled_price:
                                        self.config['restart_entry_long'] = filled_price
                                        print(f"[{self.config['symbol']}] LONG restart_entry 설정 (order): ${filled_price:.2f}")
                                    else:
                                        # fallback: 포지션 재조회
                                        time.sleep(1)  # 1초 대기 (기존 0.5초보다 길게)
                                        position_check = self.api.get_position(self.config['symbol'])
                                        if position_check:
                                            self.config['restart_entry_long'] = position_check['entry_price']
                                            print(f"[{self.config['symbol']}] LONG restart_entry 설정 (position): ${position_check['entry_price']:.2f}")
                                        else:
                                            self.config['restart_entry_long'] = signals['price']
                                            print(f"[{self.config['symbol']}] LONG restart_entry 설정 (신호): ${signals['price']:.2f}")
                                else:
                                    self.config['roi']['short_entry'] = None
                                    self.config['roi']['short_current'] = 0
                                    self.config['roi']['short_max'] = 0
                                    self.config['roi']['short_min'] = 0
                                    # 🔥 order 체결가를 restart_entry로 설정! (가장 정확!)
                                    if filled_price:
                                        self.config['restart_entry_short'] = filled_price
                                        print(f"[{self.config['symbol']}] SHORT restart_entry 설정 (order): ${filled_price:.2f}")
                                    else:
                                        # fallback: 포지션 재조회
                                        time.sleep(1)  # 1초 대기
                                        position_check = self.api.get_position(self.config['symbol'])
                                        if position_check:
                                            self.config['restart_entry_short'] = position_check['entry_price']
                                            print(f"[{self.config['symbol']}] SHORT restart_entry 설정 (position): ${position_check['entry_price']:.2f}")
                                        else:
                                            self.config['restart_entry_short'] = signals['price']
                                            print(f"[{self.config['symbol']}] SHORT restart_entry 설정 (신호): ${signals['price']:.2f}")
                                
                                # 🔥🔥🔥 거래소 TP 주문 등록 (설정가 도달 시 거래소가 즉시 청산!)
                                tp_base = filled_price or self.config.get(f'restart_entry_{self.bot_type}') or signals['price']
                                self.place_exchange_tp(pos_type, tp_base, dynamic_tp)

                                # 🔥 is_closing 해제 (새 진입이므로)
                                self.config['is_closing'] = False
                                
                                # 🔥 진입 성공 후 신호 False 초기화 (익절 후 재진입 대비!)
                                self.config['prev_signals'] = {
                                    'ut_long': False,
                                    'ut_short': False,
                                    'ema_long': False,
                                    'ema_short': False,
                                    'long_signal': False,
                                    'short_signal': False
                                }
                                
                                # 🔥 진입 성공 시 10초 대기 (중복 완전 차단!)
                                time.sleep(10)  # 10초 대기
                            else:
                                # ❌ 주문 거절 — 이유를 로그로 알린다 (예전엔 조용히 실패했음)
                                self.report_order_failure(pos_type, qty)
                        
                        except Exception as e:
                            self.log(f"❌ 진입 오류: {str(e)}", pos_type)
                            print(f"[❌ 진입 오류] {self.config['symbol']} {pos_type}: {str(e)}")
                        
                        finally:
                            # 진입 완료 - 플래그 해제 (봇 타입별!)
                            self.config[entering_key] = False
                    
                    # 🔥 진입 실패 시 신호 업데이트 안 함!
                    # prev 상태 유지하여 다음에 재시도 가능
                
                # 청산 로직
                elif current_position:
                    # 🔥🔥🔥 핵심: 자기 타입의 포지션만 처리!
                    # LONG 봇은 LONG 포지션만, SHORT 봇은 SHORT 포지션만
                    if current_position['side'] != self.bot_type:
                        # 다른 타입의 포지션이면 무시 (반대 봇이 처리함)
                        continue
                    
                    entry = current_position['entry_price']
                    current = current_position.get('mark_price', signals['price'])
                    leverage = current_position.get('leverage', self.config['leverage'])
                    
                    # 🔥 ROI 업데이트 (익절 판단용)
                    roi_pct = current_position.get('roi_pct', 0)
                    if current_position['side'] == 'long':
                        self.config['roi']['long_current'] = roi_pct
                    else:
                        self.config['roi']['short_current'] = roi_pct
                    
                    # 🔥 OKX ROI 직접 사용
                    pnl_pct = roi_pct
                    pnl_usd = current_position['pnl']
                    
                    if current_position['side'] == 'long':
                        # 🔥 진입 시 저장한 동적 TP 사용! (ADX 기반)
                        user_tp = self._tp_pct('long')
                        target_roi = user_tp * leverage
                        
                        # ROI >= 목표면 즉시 익절 (🔥 '스위칭만' 모드면 TP 익절 안 함)
                        tp_enabled = self.config.get('exit_mode', 'tp') != 'switch'
                        if (tp_enabled and pnl_pct >= target_roi and not self.config.get("is_closing")
                                and self._tp_ok_at_trade_price('long', entry, leverage, target_roi)):
                            print(f"[🎯 익절] {self.config['symbol']} LONG: ROI {pnl_pct:.2f}% >= 목표 {target_roi:.2f}% (TP {user_tp}%)")
                            
                            self.config["is_closing"] = True
                            self.config["is_closing_start"] = time.time()
                            
                            close_success = False
                            for attempt in range(3):
                                try:
                                    result = self.api.close_position(self.config['symbol'])
                                    if result:
                                        close_success = True
                                        break
                                except Exception as e:
                                    print(f"[{self.config['symbol']}] 청산 재시도 {attempt+1}/3")
                                time.sleep(1)
                            
                            if not close_success:
                                self.log(f"❌ 청산 실패! 수동으로 청산하세요!", 'LONG')
                                print(f"[❌ 청산 실패] {self.config['symbol']} LONG - 수동 청산 필요!")
                                self.config["is_closing"] = False
                                continue
                            self._block_reentry_this_bar()   # 기록·통계 처리 전에 먼저 (다른 봇 스레드가 그 사이 진입 못 하게)
                            
                            # 🔥 수수료 계산
                            position_size = self.config['amount'] * self.config['leverage']
                            entry_fee = self.config.get('entry_fee_long', position_size * FEE_RATE)
                            close_fee = position_size * FEE_RATE
                            total_fee = entry_fee + close_fee
                            net_profit = pnl_usd - total_fee
                            
                            # 통계
                            refund_entry_charge(self.config, 'long')  # 진입 때 미리 뺀 수수료는 되돌리고 합계로 한 번만
                            self.config['stats']['long_fee'] = self.config['stats'].get('long_fee', 0) + total_fee
                            self.config['stats']['total_fee'] = self.config['stats'].get('total_fee', 0) + total_fee
                            
                            close_price = current
                            
                            self.config['stats']['long_count'] += 1
                            self.config['stats']['long_win'] += 1
                            self.config['stats']['long_profit'] += net_profit
                            self.config['stats']['total_pnl'] += net_profit
                            
                            profit_sign = '+' if net_profit >= 0 else ''
                            count = self.config['stats']['long_count']
                            
                            # 엑셀 저장
                            _a = self.save_trade_excel('LONG', pnl_pct, pnl_usd, entry_fee, close_fee, total_fee, net_profit, '익절')
                            if _a:   # OKX 실제 체결 기준 (수량 단위·실제 수수료율·펀딩 반영)
                                pnl_usd, total_fee, net_profit, pnl_pct = _a['pnl'], _a['fee'], _a['net'], _a['roi']
                                close_price = _a.get('exit_px') or close_price
                            profit_sign = '+' if net_profit >= 0 else '-'
                            fund_txt = self._fund_text(_a)
                            
                            # 로그
                            self.log(f"✅ LONG 익절! ROI +{pnl_pct:.2f}% (목표 {target_roi:.2f}%) (#{count})", 'LONG')
                            self.log(f"   💰 청산가: ${fmt_px(close_price)} | 수익: ${pnl_usd:.2f} | ROI {pnl_pct:+.2f}%", 'LONG')
                            self.log(f"   💸 수수료: ${total_fee:.3f}{fund_txt} | 순수익: {profit_sign}${abs(net_profit):.2f}", 'LONG')
                            self._warn_bad_tp_fill('LONG', pnl_usd)
                            
                            print(f"[✅ 익절] {self.config['symbol']} LONG ROI +{pnl_pct:.2f}% (목표 {target_roi:.2f}%)")
                            
                            self.stats_callback()
                            self.config['last_close_time'] = time.time()
                            
                            # 신호 초기화
                            self.config['prev_signals'] = {
                                'ut_long': False, 'ut_short': False,
                                'ema_long': False, 'ema_short': False,
                                'long_signal': False, 'short_signal': False
                            }
                            
                            # ROI 초기화
                            self.config['entry_tp_long'] = None
                            self.config['chart_entry_long'] = None
                            self.config['entry_fee_long'] = 0
                            self.config['roi']['long_entry'] = None
                            self.config['roi']['long_current'] = 0
                            self.config['roi']['long_max'] = 0
                            self.config['roi']['long_min'] = 0
                            
                            print(f"[{self.config['symbol']}] LONG 익절 완료 - 재진입 대기")
                            if self.config.get('one_shot'):     # 🎯 1회 매매: 익절 1번이면 이 코인 정지
                                self.halt_coin('1회 매매: 익절 완료', 'LONG', detected=False)
                            self.config["is_closing"] = False
                            continue
                        
                        # 🔥 손절: AUTO(스위칭) - UT Bot 현재 상태 + EMA 크로스
                        sw = getattr(self, '_cached_switch_signals', None) or signals
                        auto_sl = sw.get('ut_position_short', False) and sw['ema_short']
                        auto_sl = self._force_hold_check('long', auto_sl)

                        # 🔍 디버깅: 반대 신호 상태가 바뀔 때만 출력 (예전엔 매초 같은 줄이 쌓였음)
                        _st = (bool(sw.get('ut_position_short', False)), bool(sw['ema_short']))
                        if any(_st) and _st != getattr(self, '_sw_dbg_state', None) and not self.config.get("is_closing"):
                            self._sw_dbg_state = _st
                            print(f"[스위칭 확인] {self.config['symbol']} LONG 보유 중 — 반대(SHORT) 신호 "
                                  f"UT={_st[0]} EMA={_st[1]} ({SWITCH_TEXT[SWITCH_MODE]} 기준) → 둘 다 True 면 스위칭")
                        
                        if auto_sl and not self.config.get("is_closing"):
                            print(f"")
                            print(f"[🔄 스위칭 실행!] {self.config['symbol']} LONG→SHORT ({SWITCH_TEXT[SWITCH_MODE]})")
                            print(f"   ✅ UT Bot 상태: SHORT={sw.get('ut_position_short', False)}")
                            print(f"   ✅ EMA SHORT: {sw['ema_short']}")
                            print(f"   ✅ AND 조건: True")
                            print(f"")
                            
                            self.config["is_closing"] = True
                            self.config["is_closing_start"] = time.time()
                            
                            close_success = False
                            for attempt in range(3):
                                try:
                                    result = self.api.close_position(self.config['symbol'])
                                    if result:
                                        close_success = True
                                        break
                                except Exception as e:
                                    print(f"[{self.config['symbol']}] 스위칭 청산 시도 {attempt+1}/3 실패: {e}")
                                time.sleep(1)
                            
                            if not close_success:
                                self.log(f"❌ 스위칭 청산 실패! 수동으로 청산하세요!", 'LONG')
                                print(f"[❌ 스위칭 실패] {self.config['symbol']} LONG→SHORT - 수동 청산 필요!")
                                self.config["is_closing"] = False
                                continue
                            
                            # 🔥 가격 변동률 계산
                            price_change_pct = ((current - entry) / entry) * 100
                            
                            # 🔥 수수료 계산
                            position_size = self.config['amount'] * self.config['leverage']
                            entry_fee = self.config.get('entry_fee_long', position_size * FEE_RATE)
                            close_fee = position_size * FEE_RATE
                            total_fee = entry_fee + close_fee
                            net_profit = pnl_usd - total_fee
                            
                            refund_entry_charge(self.config, 'long')  # 진입 때 미리 뺀 수수료는 되돌리고 합계로 한 번만
                            self.config['stats']['long_fee'] = self.config['stats'].get('long_fee', 0) + total_fee
                            self.config['stats']['total_fee'] = self.config['stats'].get('total_fee', 0) + total_fee
                            
                            close_price = current
                            
                            self.config['stats']['long_count'] += 1
                            if net_profit > 0:
                                self.config['stats']['long_win'] += 1
                            else:
                                self.config['stats']['long_loss'] += 1
                            self.config['stats']['long_profit'] += net_profit
                            self.config['stats']['total_pnl'] += net_profit
                            
                            profit_sign = '+' if net_profit >= 0 else ''
                            
                            # 🔥 엑셀 저장!
                            _a = self.save_trade_excel('LONG', pnl_pct, pnl_usd, entry_fee, close_fee, total_fee, net_profit,
                                                 '손절(1회매매)' if self.config.get('one_shot') else '스위칭')
                            if _a:   # OKX 실제 체결 기준 (수량 단위·실제 수수료율·펀딩 반영)
                                pnl_usd, total_fee, net_profit, pnl_pct = _a['pnl'], _a['fee'], _a['net'], _a['roi']
                                close_price = _a.get('exit_px') or close_price
                            profit_sign = '+' if net_profit >= 0 else '-'
                            fund_txt = self._fund_text(_a)
                            
                            # 🔥 로그에 청산 가격, 수수료, 순수익 표시
                            self.log(f"{'🛑 LONG 손절 (반대 신호 2개)' if self.config.get('one_shot') else '🔄 LONG→SHORT 스위칭!'} 가격{'+' if price_change_pct >= 0 else ''}{price_change_pct:.2f}% | ROI {'+' if pnl_pct >= 0 else ''}{pnl_pct:.2f}%", 'LONG')
                            self.log(f"   💰 청산가: ${fmt_px(close_price)} | 수익: ${pnl_usd:.2f} | ROI {pnl_pct:+.2f}%", 'LONG')
                            _w = self._why(sw, SWITCH_MODE == 'live' and SIGNAL_MODE != 'confirmed')
                            if _w:
                                self.log(_w, 'LONG')
                            self.log(f"   💸 총 수수료: -${total_fee:.3f}{fund_txt} | 순수익: {profit_sign}${abs(net_profit):.2f}", 'LONG')
                            
                            # 콘솔 출력
                            print(f"[🔄 스위칭] {self.config['symbol']} LONG→SHORT {'+' if price_change_pct >= 0 else ''}{price_change_pct:.2f}%")
                            print(f"   💰 청산가: ${fmt_px(close_price)} | 수익: ${pnl_usd:.2f} | 총 수수료: -${total_fee:.2f} | 순수익: {profit_sign}${abs(net_profit):.2f}")
                            
                            # 통계 업데이트
                            self.stats_callback()
                            
                            # 🎯 1회 매매: 반대로 들어가지 않고 손절로 끝 → 이 코인 정지
                            if self.config.get('one_shot'):
                                self.config['roi']['long_entry'] = None
                                self.config['roi']['long_current'] = 0
                                self.config['restart_entry_long'] = None
                                self.config['target_usdt_long'] = 0
                                self.config['entry_tp_long'] = None
                                self.config['entry_fee_long'] = 0
                                self.halt_coin('1회 매매: 손절 완료 (반대 신호 2개, SHORT 진입 안 함)', 'LONG', detected=False)
                                self.config["warned_position_exists"] = False
                                self.config["is_closing"] = False
                                continue

                            # 🔥 즉시 SHORT 진입 (스위칭)
                            self.log(f"🔄 즉시 SHORT 진입 준비...", 'SHORT')
                            print(f"[{self.config['symbol']}] LONG→SHORT 스위칭: 즉시 SHORT 진입!")
                            
                            # 🔥 LONG ROI 초기화 (청산됨)
                            self.config['roi']['long_entry'] = None
                            self.config['roi']['long_current'] = 0
                            self.config['roi']['long_max'] = 0
                            self.config['roi']['long_min'] = 0
                            self.config['restart_entry_long'] = None  # 재시작 price도 초기화
                            self.config['target_usdt_long'] = 0  # 목표 USDT 초기화!
                            self.config['entry_tp_long'] = None
                            self.config['tp_reached_long'] = False
                            self.config['entry_fee_long'] = 0  # 진입 수수료 초기화
                            
                            # 5초 대기
                            time.sleep(5)
                            
                            # 청산 완료 - 플래그 해제
                            self.config["warned_position_exists"] = False
                            self.config["is_closing"] = False
                            
                            # 🔥 스위칭은 역신호만 있어도 진입! (2개 조건 불필요)
                            # SHORT 봇이 활성화되어 있으면 즉시 진입
                            if self.config['short_active']:
                                try:
                                    # 🔒 진입 플래그 설정 - Lock으로 보호!
                                    with ENTRY_LOCK:
                                        if self.config.get('is_entering_long') or self.config.get('is_entering_short'):
                                            print(f"[{self.config['symbol']}] 스위칭 진입 차단: 다른 진입 중")
                                            continue
                                        self.config["is_entering_short"] = True
                                        self.config["is_entering_short_start"] = time.time()
                                    
                                    # 포지션 재확인
                                    double_check = self.api.get_position(self.config['symbol'])
                                    if double_check:
                                        print(f"[{self.config['symbol']}] 스위칭 실패: 이미 포지션 있음")
                                        self.config["is_entering_short"] = False
                                        continue
                                    
                                    # 레버리지 설정 바꾼 뒤 첫 스위칭이면 거래소 레버리지도 맞춘다 (예: 3배→5배)
                                    try:
                                        if self.api.ensure_leverage(self.config['symbol'], self.config['leverage']):
                                            self.config['_pos_lev'] = self.config['leverage']
                                    except Exception as e:
                                        print(f"[{self.config['symbol']}] 레버리지 설정 실패: {e}")
                                    # 소수점 처리 = OKX 거래소 정보(stepSize) 그대로
                                    raw_qty = self.config['amount'] * self.config['leverage'] / signals['price']
                                    _, qty = self.api.round_qty(self.config['symbol'], raw_qty)
                                    
                                    # SHORT 주문
                                    order = self.api.create_order(self.config['symbol'], 'SELL', qty)
                                    
                                    if order:
                                        # 진입 시간 기록
                                        self.config['entry_time'] = time.time()
                                        
                                        # 목표 ROI (🔥 ADX 동적 TP 사용!)
                                        target_tp_roi = dynamic_tp * self.config['leverage']

                                        # 🔥 목표 USDT 계산 (SHORT 전용!)
                                        target_usdt = float(qty) * float(signals['price']) * (dynamic_tp / 100)  # 실제 주문금액 × TP%
                                        self.config['target_usdt_short'] = target_usdt  # 저장!
                                        self.config['entry_tp_short'] = dynamic_tp
                                        self.config['tp_reached_short'] = False
                                        
                                        # 🔥🔥🔥 메인넷 차트 진입가 저장!
                                        self.config['chart_entry_short'] = signals['price']
                                        
                                        # 🔥 수수료 계산 및 즉시 통계 반영!
                                        leverage = self.config['leverage']
                                        position_size = float(qty) * float(signals['price'])  # 실제 주문금액 (수량 단위 반영)
                                        entry_fee = position_size * self.api.fee_rate()  # 실제 수수료율 (체결에서 학습, 없으면 FEE_RATE)
                                        
                                        # 🔥 진입 수수료 저장 및 즉시 통계 반영!
                                        self.config['entry_fee_short'] = entry_fee
                                        self.config['stats']['short_fee'] = self.config['stats'].get('short_fee', 0) + entry_fee
                                        self.config['stats']['total_fee'] = self.config['stats'].get('total_fee', 0) + entry_fee
                                        self.config['stats']['total_pnl'] -= entry_fee  # 진입 시점에 차감!
                                        self.config['_fee_charged_short'] = entry_fee  # 청산 때 중복 차감 방지용
                                        
                                        # 🔥 통계 UI 즉시 업데이트!
                                        self.stats_callback()
                                        
                                        # 🔥 포지션 있음 플래그 설정!
                                        self.config['has_position'] = True
                                        

                                        self.log(f"✅ SHORT 진입! ${fmt_px(signals['price'])} | {qty}개 | {self.config['timeframe']} | {self.config['leverage']}x", 'SHORT')
                                        if self.config.get('exit_mode', 'tp') != 'switch':
                                            self.log(f"   🎯 TP: 가격+{dynamic_tp:.2f}% → ROI +{target_tp_roi:.2f}% → 💰 ${target_usdt:.2f}", 'SHORT')
                                        self.log(f"   💸 진입 수수료: ${entry_fee:.3f} ({FEE_RATE*100:.2f}%) (청산 시 합산)", 'SHORT')
                                        self.log(f"   🛡️ SL: AUTO (스위칭)", 'SHORT')
                                        # 🔍 즉시진입 모드면 리페인팅 추적 시작
                                        self.mark_live_entry('SHORT', df_closed, signals['price'])
                                        # 💸 지금 펀딩비율이 얼마인지 알려주기
                                        self.log_funding_rate('SHORT')
                                        
                                        print(f"[✅ 진입] {self.config['symbol']} SHORT ${signals['price']:.2f} | {qty}개 | {self.config['leverage']}x")
                                        print(f"   💰 목표 USDT: ${target_usdt:.2f} | 💸 진입 수수료: ${entry_fee:.2f}")
                                        
                                        # 🔥 order response에서 평균 체결가 가져오기!
                                        filled_price = None
                                        
                                        # 1차 시도: order response에서 직접 가져오기
                                        if order and 'avgPrice' in order and order['avgPrice']:
                                            filled_price = float(order['avgPrice'])
                                            print(f"[{self.config['symbol']}] 체결 가격: ${filled_price:.2f}")
                                        
                                        # 2차 시도: order 정보 재조회
                                        if not filled_price and order and 'orderId' in order:
                                            try:
                                                time.sleep(0.5)
                                                order_info = self.api.get_order(self.config['symbol'], order['orderId'])
                                                if order_info and 'avgPrice' in order_info and order_info['avgPrice']:
                                                    filled_price = float(order_info['avgPrice'])
                                                    print(f"[{self.config['symbol']}] 체결 가격: ${filled_price:.2f} (재조회)")
                                            except Exception as e:
                                                print(f"[{self.config['symbol']}] order 재조회 실패: {e}")
                                        
                                        # 3차 시도: 체결 내역(fills)에서 계산
                                        if not filled_price and order and 'fills' in order and order['fills']:
                                            try:
                                                total_qty = sum(float(fill['qty']) for fill in order['fills'])
                                                total_cost = sum(float(fill['price']) * float(fill['qty']) for fill in order['fills'])
                                                if total_qty > 0:
                                                    filled_price = total_cost / total_qty
                                                    print(f"[{self.config['symbol']}] 체결 가격: ${filled_price:.2f} (fills 계산)")
                                            except Exception as e:
                                                print(f"[{self.config['symbol']}] fills 계산 실패: {e}")
                                        
                                        if not filled_price:
                                            print(f"[{self.config['symbol']}] 체결가 조회 실패 - position에서 확인 예정")
                                        
                                        # 🔥 SHORT ROI 완전 초기화 (새 진입)
                                        self.config['roi']['short_entry'] = None
                                        self.config['roi']['short_current'] = 0
                                        self.config['roi']['short_max'] = 0
                                        self.config['roi']['short_min'] = 0
                                        # 🔥 order 체결가를 restart_entry로 설정!
                                        if filled_price:
                                            self.config['restart_entry_short'] = filled_price
                                            print(f"[{self.config['symbol']}] SHORT restart_entry 설정 (order): ${filled_price:.2f}")
                                        else:
                                            # fallback
                                            time.sleep(1)
                                            position_check = self.api.get_position(self.config['symbol'])
                                            if position_check:
                                                self.config['restart_entry_short'] = position_check['entry_price']
                                                print(f"[{self.config['symbol']}] SHORT restart_entry 설정 (position): ${position_check['entry_price']:.2f}")
                                            else:
                                                self.config['restart_entry_short'] = signals['price']
                                                print(f"[{self.config['symbol']}] SHORT restart_entry 설정 (신호): ${signals['price']:.2f}")

                                        # 🔥🔥🔥 거래소 TP 주문 등록 (설정가 도달 시 거래소가 즉시 청산!)
                                        tp_base = filled_price or self.config.get('restart_entry_short') or signals['price']
                                        self.place_exchange_tp('SHORT', tp_base, dynamic_tp)

                                        # 🔥 청산 시간 기록 (진입 성공 후)
                                        self.config['last_close_time'] = time.time()

                                        # 10초 대기
                                        time.sleep(10)
                                    else:
                                        # ❌ 스위칭 진입 주문 거절 — 이유를 로그로 알린다
                                        self.report_order_failure('SHORT', qty)
                                    
                                except Exception as e:
                                    print(f"[{self.config['symbol']}] 스위칭 후 SHORT 진입 실패: {e}")
                                finally:
                                    self.config["is_entering_short"] = False
                            else:
                                print(f"[{self.config['symbol']}] SHORT 봇 비활성화 - 스위칭 진입 안 함")
                            
                            # 🔥 신호 초기화 (False로 - 재진입 허용!)
                            self.config["prev_signals"] = {
                                "ut_long": False,
                                "ut_short": False,  # False로!
                                "ema_long": False,
                                "ema_short": False,
                                "long_signal": False,
                                "short_signal": False  # False로!
                            }
                            
                            continue
                    
                    else:  # short
                        # 🔥 진입 시 저장한 동적 TP 사용! (ADX 기반)
                        user_tp = self._tp_pct('short')
                        target_roi = user_tp * leverage
                        
                        # ROI >= 목표면 즉시 익절 (🔥 '스위칭만' 모드면 TP 익절 안 함)
                        tp_enabled = self.config.get('exit_mode', 'tp') != 'switch'
                        if (tp_enabled and pnl_pct >= target_roi and not self.config.get("is_closing")
                                and self._tp_ok_at_trade_price('short', entry, leverage, target_roi)):
                            print(f"[🎯 익절] {self.config['symbol']} SHORT: ROI {pnl_pct:.2f}% >= 목표 {target_roi:.2f}% (TP {user_tp}%)")
                            
                            self.config["is_closing"] = True
                            self.config["is_closing_start"] = time.time()

                            close_success = False
                            for attempt in range(3):
                                try:
                                    result = self.api.close_position(self.config['symbol'])
                                    if result:
                                        close_success = True
                                        print(f"[✅ 청산 성공] {self.config['symbol']} SHORT")
                                        break
                                except Exception as e:
                                    print(f"[{self.config['symbol']}] SHORT 청산 시도 {attempt+1}/3 실패: {e}")
                                time.sleep(1)
                            
                            if not close_success:
                                self.log(f"❌ 청산 실패! 수동으로 청산하세요!", 'SHORT')
                                print(f"[❌ 청산 실패] {self.config['symbol']} SHORT - 수동 청산 필요!")
                                self.config["is_closing"] = False
                                continue
                            self._block_reentry_this_bar()   # 기록·통계 처리 전에 먼저 (다른 봇 스레드가 그 사이 진입 못 하게)
                            
                            # 🔥 수수료 계산
                            position_size = self.config['amount'] * self.config['leverage']
                            entry_fee = self.config.get('entry_fee_short', position_size * FEE_RATE)
                            close_fee = position_size * FEE_RATE
                            total_fee = entry_fee + close_fee
                            net_profit = pnl_usd - total_fee
                            
                            # 통계
                            refund_entry_charge(self.config, 'short')  # 진입 때 미리 뺀 수수료는 되돌리고 합계로 한 번만
                            self.config['stats']['short_fee'] = self.config['stats'].get('short_fee', 0) + total_fee
                            self.config['stats']['total_fee'] = self.config['stats'].get('total_fee', 0) + total_fee
                            
                            close_price = current
                            
                            self.config['stats']['short_count'] += 1
                            self.config['stats']['short_win'] += 1
                            self.config['stats']['short_profit'] += net_profit
                            self.config['stats']['total_pnl'] += net_profit
                            
                            profit_sign = '+' if net_profit >= 0 else ''
                            count = self.config['stats']['short_count']
                            
                            # 엑셀 저장
                            _a = self.save_trade_excel('SHORT', pnl_pct, pnl_usd, entry_fee, close_fee, total_fee, net_profit, '익절')
                            if _a:   # OKX 실제 체결 기준 (수량 단위·실제 수수료율·펀딩 반영)
                                pnl_usd, total_fee, net_profit, pnl_pct = _a['pnl'], _a['fee'], _a['net'], _a['roi']
                                close_price = _a.get('exit_px') or close_price
                            profit_sign = '+' if net_profit >= 0 else '-'
                            fund_txt = self._fund_text(_a)
                            
                            # 로그
                            self.log(f"✅ SHORT 익절! ROI +{pnl_pct:.2f}% (목표 {target_roi:.2f}%) (#{count})", 'SHORT')
                            self.log(f"   💰 청산가: ${fmt_px(close_price)} | 수익: ${pnl_usd:.2f} | ROI {pnl_pct:+.2f}%", 'SHORT')
                            self.log(f"   💸 수수료: ${total_fee:.3f}{fund_txt} | 순수익: {profit_sign}${abs(net_profit):.2f}", 'SHORT')
                            self._warn_bad_tp_fill('SHORT', pnl_usd)
                            
                            print(f"[✅ 익절] {self.config['symbol']} SHORT ROI +{pnl_pct:.2f}% (목표 {target_roi:.2f}%)")
                            
                            self.stats_callback()
                            self.config['last_close_time'] = time.time()
                            
                            # 신호 초기화
                            self.config['prev_signals'] = {
                                'ut_long': False, 'ut_short': False,
                                'ema_long': False, 'ema_short': False,
                                'long_signal': False, 'short_signal': False
                            }
                            
                            # ROI 초기화
                            self.config['entry_tp_short'] = None
                            self.config['chart_entry_short'] = None
                            self.config['entry_fee_short'] = 0
                            self.config['roi']['short_entry'] = None
                            self.config['roi']['short_current'] = 0
                            self.config['roi']['short_max'] = 0
                            self.config['roi']['short_min'] = 0
                            
                            print(f"[{self.config['symbol']}] SHORT 익절 완료 - 재진입 대기")
                            if self.config.get('one_shot'):     # 🎯 1회 매매: 익절 1번이면 이 코인 정지
                                self.halt_coin('1회 매매: 익절 완료', 'SHORT', detected=False)
                            self.config["is_closing"] = False
                            continue
                        
                        # 🔥 손절: AUTO(스위칭) - UT Bot 현재 상태 + EMA 크로스
                        sw = getattr(self, '_cached_switch_signals', None) or signals
                        auto_sl = sw.get('ut_position_long', False) and sw['ema_long']
                        auto_sl = self._force_hold_check('short', auto_sl)

                        # 🔍 디버깅: 반대 신호 상태가 바뀔 때만 출력 (예전엔 매초 같은 줄이 쌓였음)
                        _st = (bool(sw.get('ut_position_long', False)), bool(sw['ema_long']))
                        if any(_st) and _st != getattr(self, '_sw_dbg_state', None) and not self.config.get("is_closing"):
                            self._sw_dbg_state = _st
                            print(f"[스위칭 확인] {self.config['symbol']} SHORT 보유 중 — 반대(LONG) 신호 "
                                  f"UT={_st[0]} EMA={_st[1]} ({SWITCH_TEXT[SWITCH_MODE]} 기준) → 둘 다 True 면 스위칭")
                        
                        if auto_sl and not self.config.get("is_closing"):
                            print(f"")
                            print(f"[🔄 스위칭 실행!] {self.config['symbol']} SHORT→LONG ({SWITCH_TEXT[SWITCH_MODE]})")
                            print(f"   ✅ UT Bot 상태: LONG={sw.get('ut_position_long', False)}")
                            print(f"   ✅ EMA LONG: {sw['ema_long']}")
                            print(f"   ✅ AND 조건: True")
                            print(f"")
                            
                            # 청산 시작 플래그
                            self.config["is_closing"] = True
                            self.config["is_closing_start"] = time.time()

                            # 🔥 청산 재시도 (최대 3번)
                            close_success = False
                            for attempt in range(3):
                                try:
                                    result = self.api.close_position(self.config['symbol'])
                                    if result:
                                        close_success = True
                                        break
                                except Exception as e:
                                    print(f"[{self.config['symbol']}] SHORT 스위칭 청산 시도 {attempt+1}/3 실패: {e}")
                                time.sleep(1)
                            
                            if not close_success:
                                self.log(f"❌ 스위칭 청산 실패! 수동으로 청산하세요!", 'SHORT')
                                print(f"[❌ 스위칭 실패] {self.config['symbol']} SHORT→LONG - 수동 청산 필요!")
                                self.config["is_closing"] = False
                                continue
                            
                            # 🔥 가격 변동률 계산 (SHORT: 진입가 - 현재가)
                            price_change_pct = ((entry - current) / entry) * 100
                            
                            # 🔥 수수료 계산
                            position_size = self.config['amount'] * self.config['leverage']
                            entry_fee = self.config.get('entry_fee_short', position_size * FEE_RATE)
                            close_fee = position_size * FEE_RATE
                            total_fee = entry_fee + close_fee
                            net_profit = pnl_usd - total_fee
                            
                            refund_entry_charge(self.config, 'short')  # 진입 때 미리 뺀 수수료는 되돌리고 합계로 한 번만
                            self.config['stats']['short_fee'] = self.config['stats'].get('short_fee', 0) + total_fee
                            self.config['stats']['total_fee'] = self.config['stats'].get('total_fee', 0) + total_fee
                            
                            close_price = current
                            
                            self.config['stats']['short_count'] += 1
                            if net_profit > 0:
                                self.config['stats']['short_win'] += 1
                            else:
                                self.config['stats']['short_loss'] += 1
                            self.config['stats']['short_profit'] += net_profit
                            self.config['stats']['total_pnl'] += net_profit
                            
                            profit_sign = '+' if net_profit >= 0 else ''
                            
                            # 🔥 엑셀 저장!
                            _a = self.save_trade_excel('SHORT', pnl_pct, pnl_usd, entry_fee, close_fee, total_fee, net_profit,
                                                 '손절(1회매매)' if self.config.get('one_shot') else '스위칭')
                            if _a:   # OKX 실제 체결 기준 (수량 단위·실제 수수료율·펀딩 반영)
                                pnl_usd, total_fee, net_profit, pnl_pct = _a['pnl'], _a['fee'], _a['net'], _a['roi']
                                close_price = _a.get('exit_px') or close_price
                            profit_sign = '+' if net_profit >= 0 else '-'
                            fund_txt = self._fund_text(_a)
                            
                            # 🔥 로그에 청산 가격, 수수료, 순수익 표시
                            self.log(f"{'🛑 SHORT 손절 (반대 신호 2개)' if self.config.get('one_shot') else '🔄 SHORT→LONG 스위칭!'} 가격{'+' if price_change_pct >= 0 else ''}{price_change_pct:.2f}% | ROI {'+' if pnl_pct >= 0 else ''}{pnl_pct:.2f}%", 'SHORT')
                            self.log(f"   💰 청산가: ${fmt_px(close_price)} | 수익: ${pnl_usd:.2f} | ROI {pnl_pct:+.2f}%", 'SHORT')
                            _w = self._why(sw, SWITCH_MODE == 'live' and SIGNAL_MODE != 'confirmed')
                            if _w:
                                self.log(_w, 'SHORT')
                            self.log(f"   💸 총 수수료: -${total_fee:.3f}{fund_txt} | 순수익: {profit_sign}${abs(net_profit):.2f}", 'SHORT')
                            
                            # 콘솔 출력
                            print(f"[🔄 스위칭] {self.config['symbol']} SHORT→LONG {'+' if price_change_pct >= 0 else ''}{price_change_pct:.2f}%")
                            print(f"   💰 청산가: ${fmt_px(close_price)} | 수익: ${pnl_usd:.2f} | 총 수수료: -${total_fee:.2f} | 순수익: {profit_sign}${abs(net_profit):.2f}")
                            
                            # 통계 업데이트
                            self.stats_callback()
                            
                            # 🎯 1회 매매: 반대로 들어가지 않고 손절로 끝 → 이 코인 정지
                            if self.config.get('one_shot'):
                                self.config['roi']['short_entry'] = None
                                self.config['roi']['short_current'] = 0
                                self.config['restart_entry_short'] = None
                                self.config['target_usdt_short'] = 0
                                self.config['entry_tp_short'] = None
                                self.config['entry_fee_short'] = 0
                                self.halt_coin('1회 매매: 손절 완료 (반대 신호 2개, LONG 진입 안 함)', 'SHORT', detected=False)
                                self.config["warned_position_exists"] = False
                                self.config["is_closing"] = False
                                continue

                            # 🔥 즉시 LONG 진입 (스위칭)
                            self.log(f"🔄 즉시 LONG 진입 준비...", 'LONG')
                            print(f"[{self.config['symbol']}] SHORT→LONG 스위칭: 즉시 LONG 진입!")
                            
                            # 🔥 SHORT ROI 초기화 (청산됨)
                            self.config['roi']['short_entry'] = None
                            self.config['roi']['short_current'] = 0
                            self.config['roi']['short_max'] = 0
                            self.config['roi']['short_min'] = 0
                            self.config['restart_entry_short'] = None  # 재시작 price도 초기화
                            self.config['target_usdt_short'] = 0  # 목표 USDT 초기화!
                            self.config['entry_tp_short'] = None
                            self.config['tp_reached_short'] = False
                            self.config['entry_fee_short'] = 0  # 진입 수수료 초기화
                            
                            # 5초 대기
                            time.sleep(5)
                            
                            # 청산 완료 - 플래그 해제
                            self.config["warned_position_exists"] = False
                            self.config["is_closing"] = False
                            
                            # 🔥 스위칭은 역신호만 있어도 진입! (2개 조건 불필요)
                            # LONG 봇이 활성화되어 있으면 즉시 진입
                            if self.config['long_active']:
                                try:
                                    # 🔒 진입 플래그 설정 - Lock으로 보호!
                                    with ENTRY_LOCK:
                                        if self.config.get('is_entering_long') or self.config.get('is_entering_short'):
                                            print(f"[{self.config['symbol']}] 스위칭 진입 차단: 다른 진입 중")
                                            continue
                                        self.config["is_entering_long"] = True
                                        self.config["is_entering_long_start"] = time.time()
                                    
                                    # 포지션 재확인
                                    double_check = self.api.get_position(self.config['symbol'])
                                    if double_check:
                                        print(f"[{self.config['symbol']}] 스위칭 실패: 이미 포지션 있음")
                                        self.config["is_entering_long"] = False
                                        continue
                                    
                                    # 레버리지 설정 바꾼 뒤 첫 스위칭이면 거래소 레버리지도 맞춘다 (예: 3배→5배)
                                    try:
                                        if self.api.ensure_leverage(self.config['symbol'], self.config['leverage']):
                                            self.config['_pos_lev'] = self.config['leverage']
                                    except Exception as e:
                                        print(f"[{self.config['symbol']}] 레버리지 설정 실패: {e}")
                                    # 소수점 처리 = OKX 거래소 정보(stepSize) 그대로
                                    raw_qty = self.config['amount'] * self.config['leverage'] / signals['price']
                                    _, qty = self.api.round_qty(self.config['symbol'], raw_qty)
                                    
                                    # LONG 주문
                                    order = self.api.create_order(self.config['symbol'], 'BUY', qty)
                                    
                                    if order:
                                        # 진입 시간 기록
                                        self.config['entry_time'] = time.time()
                                        
                                        # 목표 ROI (🔥 ADX 동적 TP 사용!)
                                        target_tp_roi = dynamic_tp * self.config['leverage']

                                        # 🔥 목표 USDT 계산 (LONG 전용!)
                                        target_usdt = float(qty) * float(signals['price']) * (dynamic_tp / 100)  # 실제 주문금액 × TP%
                                        self.config['target_usdt_long'] = target_usdt  # 저장!
                                        self.config['entry_tp_long'] = dynamic_tp
                                        self.config['tp_reached_long'] = False
                                        
                                        # 🔥🔥🔥 메인넷 차트 진입가 저장!
                                        self.config['chart_entry_long'] = signals['price']
                                        
                                        # 🔥 수수료 계산 및 즉시 통계 반영!
                                        leverage = self.config['leverage']
                                        position_size = float(qty) * float(signals['price'])  # 실제 주문금액 (수량 단위 반영)
                                        entry_fee = position_size * self.api.fee_rate()  # 실제 수수료율 (체결에서 학습, 없으면 FEE_RATE)
                                        
                                        # 🔥 진입 수수료 저장 및 즉시 통계 반영!
                                        self.config['entry_fee_long'] = entry_fee
                                        self.config['stats']['long_fee'] = self.config['stats'].get('long_fee', 0) + entry_fee
                                        self.config['stats']['total_fee'] = self.config['stats'].get('total_fee', 0) + entry_fee
                                        self.config['stats']['total_pnl'] -= entry_fee  # 진입 시점에 차감!
                                        self.config['_fee_charged_long'] = entry_fee  # 청산 때 중복 차감 방지용
                                        
                                        # 🔥 통계 UI 즉시 업데이트!
                                        self.stats_callback()
                                        
                                        # 🔥 포지션 있음 플래그 설정!
                                        self.config['has_position'] = True
                                        

                                        self.log(f"✅ LONG 진입! ${fmt_px(signals['price'])} | {qty}개 | {self.config['timeframe']} | {self.config['leverage']}x", 'LONG')
                                        if self.config.get('exit_mode', 'tp') != 'switch':
                                            self.log(f"   🎯 TP: 가격+{dynamic_tp:.2f}% → ROI +{target_tp_roi:.2f}% → 💰 ${target_usdt:.2f}", 'LONG')
                                        self.log(f"   💸 진입 수수료: ${entry_fee:.3f} ({FEE_RATE*100:.2f}%) (청산 시 합산)", 'LONG')
                                        self.log(f"   🛡️ SL: AUTO (스위칭)", 'LONG')
                                        # 🔍 즉시진입 모드면 리페인팅 추적 시작
                                        self.mark_live_entry('LONG', df_closed, signals['price'])
                                        # 💸 지금 펀딩비율이 얼마인지 알려주기
                                        self.log_funding_rate('LONG')
                                        
                                        print(f"[✅ 진입] {self.config['symbol']} LONG ${signals['price']:.2f} | {qty}개 | {self.config['leverage']}x")
                                        print(f"   💰 목표 USDT: ${target_usdt:.2f} | 💸 진입 수수료: ${entry_fee:.2f}")
                                        
                                        # 🔥 order response에서 평균 체결가 가져오기!
                                        filled_price = None
                                        
                                        # 1차 시도: order response에서 직접 가져오기
                                        if order and 'avgPrice' in order and order['avgPrice']:
                                            filled_price = float(order['avgPrice'])
                                            print(f"[{self.config['symbol']}] 체결 가격: ${filled_price:.2f}")
                                        
                                        # 2차 시도: order 정보 재조회
                                        if not filled_price and order and 'orderId' in order:
                                            try:
                                                time.sleep(0.5)
                                                order_info = self.api.get_order(self.config['symbol'], order['orderId'])
                                                if order_info and 'avgPrice' in order_info and order_info['avgPrice']:
                                                    filled_price = float(order_info['avgPrice'])
                                                    print(f"[{self.config['symbol']}] 체결 가격: ${filled_price:.2f} (재조회)")
                                            except Exception as e:
                                                print(f"[{self.config['symbol']}] order 재조회 실패: {e}")
                                        
                                        # 3차 시도: 체결 내역(fills)에서 계산
                                        if not filled_price and order and 'fills' in order and order['fills']:
                                            try:
                                                total_qty = sum(float(fill['qty']) for fill in order['fills'])
                                                total_cost = sum(float(fill['price']) * float(fill['qty']) for fill in order['fills'])
                                                if total_qty > 0:
                                                    filled_price = total_cost / total_qty
                                                    print(f"[{self.config['symbol']}] 체결 가격: ${filled_price:.2f} (fills 계산)")
                                            except Exception as e:
                                                print(f"[{self.config['symbol']}] fills 계산 실패: {e}")
                                        
                                        if not filled_price:
                                            print(f"[{self.config['symbol']}] 체결가 조회 실패 - position에서 확인 예정")
                                        
                                        # 🔥 LONG ROI 완전 초기화 (새 진입)
                                        self.config['roi']['long_entry'] = None
                                        self.config['roi']['long_current'] = 0
                                        self.config['roi']['long_max'] = 0
                                        self.config['roi']['long_min'] = 0
                                        # 🔥 order 체결가를 restart_entry로 설정!
                                        if filled_price:
                                            self.config['restart_entry_long'] = filled_price
                                            print(f"[{self.config['symbol']}] LONG restart_entry 설정 (order): ${filled_price:.2f}")
                                        else:
                                            # fallback
                                            time.sleep(1)
                                            position_check = self.api.get_position(self.config['symbol'])
                                            if position_check:
                                                self.config['restart_entry_long'] = position_check['entry_price']
                                                print(f"[{self.config['symbol']}] LONG restart_entry 설정 (position): ${position_check['entry_price']:.2f}")
                                            else:
                                                self.config['restart_entry_long'] = signals['price']
                                                print(f"[{self.config['symbol']}] LONG restart_entry 설정 (신호): ${signals['price']:.2f}")

                                        # 🔥🔥🔥 거래소 TP 주문 등록 (설정가 도달 시 거래소가 즉시 청산!)
                                        tp_base = filled_price or self.config.get('restart_entry_long') or signals['price']
                                        self.place_exchange_tp('LONG', tp_base, dynamic_tp)

                                        # 🔥 청산 시간 기록 (진입 성공 후)
                                        self.config['last_close_time'] = time.time()

                                        # 10초 대기
                                        time.sleep(10)
                                    else:
                                        # ❌ 스위칭 진입 주문 거절 — 이유를 로그로 알린다
                                        self.report_order_failure('LONG', qty)
                                    
                                except Exception as e:
                                    print(f"[{self.config['symbol']}] 스위칭 후 LONG 진입 실패: {e}")
                                finally:
                                    self.config["is_entering_long"] = False
                            else:
                                print(f"[{self.config['symbol']}] LONG 봇 비활성화 - 스위칭 진입 안 함")
                            
                            # 🔥 신호 초기화 (False로 - 재진입 허용!)
                            self.config["prev_signals"] = {
                                "ut_long": False,  # False로!
                                "ut_short": False,
                                "ema_long": False,
                                "ema_short": False,
                                "long_signal": False,  # False로!
                                "short_signal": False
                            }
                            
                            continue
                
                # 🔥 포지션 있을 때는 익절/손절만 처리 (신호 업데이트 안 함!)
                # 익절/손절 후 prev_signals가 False로 초기화되므로 재진입 가능
            
            except Exception as e:
                # 같은 오류가 매초 쌓이지 않게: 화면 로그는 1분에 한 번, 콘솔엔 어디서 났는지(줄 번호)까지 10분에 한 번
                error_msg = f"❌ 오류: {str(e)}"
                now = time.time()
                seen = self.__dict__.setdefault('_err_seen', {})
                last_log, last_tb = seen.get(error_msg, (0, 0))
                if now - last_tb > 600:
                    import traceback
                    print(f"[❌ 봇 오류] {self.config['symbol']} {self.bot_type.upper()}\n{traceback.format_exc()}")
                    last_tb = now
                if now - last_log > 60:
                    try:
                        self.log(error_msg + " (같은 오류는 1분에 한 번만 표시)", self.bot_type.upper())
                    except Exception:
                        print(error_msg)
                    last_log = now
                seen[error_msg] = (last_log, last_tb)
                time.sleep(1)

# ==================== GUI ====================
STATS_FILE = f"bot_stats{_FILE_SUFFIX}.json"  # 🔥 통계 저장 파일 (프로그램별)
MAX_LOG_LINES = 1000  # 🧹 코인별 LONG/SHORT 로그 최대 보관 줄 수 (넘으면 오래된 것부터 삭제)

class App:
    def __init__(self, root):
        self.root = root
        self.root.title("🤖 자동매매 봇")
        self.root.geometry("1600x900")
        self.root.configure(bg='#1e1e1e')
        
        self.api = OKXAPI(API_KEY, API_SECRET, API_PASSPHRASE, TESTNET)
        self.coins = []
        self.bots = {}
        self.tab_buttons = {}
        self.program_number = None
        self._is_starting = False  # 🔥 시작/재연결 중복 방지
        
        # 🔥🔥🔥 4H UT Bot 필터 (전역 설정)
        self.filter_4h_enabled = False  # OFF 고정
        self.filter_4h_cache = {}  # 코인별 4H 신호 캐시
        self.filter_4h_last_update = 0  # 마지막 업데이트 시간
        
        # 전체 통계 (파일에서 불러오기 시도)
        self.global_stats = {
            'total_pnl': 0,
            'total_trades': 0,
            'total_wins': 0,
            'total_fee': 0,
        }
        
        print("=" * 60)
        print("📊 통계: 파일에서 불러오기 시도...")
        print(f"📝 거래 기록(엑셀): {os.path.abspath(TRADE_HISTORY_FILE)}")
        print("=" * 60)
        
        self.create_ui()
        self.add_default_coins()  # 기본 10개 코인 추가!
        self._load_one_shot()     # 🎯 1회 매매 켜 둔 코인 복원
        self._load_exit_mode()    # 🔁 청산 방식 복원
        threading.Thread(target=self.check_coin_units, daemon=True).start()  # 📏 소수점 점검

        # 🔌 웹소켓 (1_config.py 의 WEBSOCKET_MODE: off / shadow / on)
        try:
            # 매매 봉 + ADX 봉(다르면) 둘 다 구독 → ADX 1시간봉도 조회(REST) 없이
            self.api.start_websockets(lambda: [(c['symbol'], iv) for c in list(self.coins)
                                               for iv in {c.get('timeframe', '1h'), c.get('adx_interval') or c.get('timeframe', '1h')}])
        except Exception as e:
            print(f"⚠️ 웹소켓 시작 실패 → 조회 방식만 사용: {e}")
        
        # 🔥 저장된 통계 불러오기!
        self.load_stats()
        
        # 🔥 엑셀 파일 초기화
        self.init_trade_history_excel()
        
        # 📒 OKX 거래내역 시트 자동 동기화 (5분마다 + 청산 직후)
        self.start_binance_sync()

        # 📊 통계를 OKX 기록으로 계속 맞춤 (다른 컴퓨터·재시작해도 같은 숫자)
        self.start_stats_sync()

        # 📱 텔레그램 (1_config.py 의 TELEGRAM_BOT_TOKENS 에 이 프로그램 번호의 토큰이 있을 때만)
        self.telegram = None
        threading.Thread(target=self._start_telegram, daemon=True).start()
        
        self.update_balance()
        
        # 🔥 4H UT 필터 비활성화
        # self.update_4h_filter()
        
        # 🔥 X 버튼 핸들러 등록
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        
        # 🔥 자동 저장 타이머 (5분마다)
        self.auto_save_stats()
        
        # 🔥 자동 재연결: bot_running.json 있으면 자동으로 이어받기 (프로그램별 파일)
        if os.path.exists(BOT_RUNNING_FILE):
            print("\n" + "=" * 60)
            print("🔄 이전 세션 발견! 자동 재연결 중...")
            print("=" * 60)
            # 연결 테스트
            balance = self.api.get_balance()
            if balance > 0:
                mode = "테스트넷" if self.api.testnet else "메인넷"
                print(f"💰 잔고: ${balance:,.2f} | 모드: {mode}")
                self.root.after(500, lambda: self._auto_reconnect())
            else:
                print("⚠️ API 연결 실패 — 수동 시작 필요")
                os.remove(BOT_RUNNING_FILE)
                self._show_connection_info()
        else:
            self._show_connection_info()
    
    def _show_connection_info(self):
        """연결 테스트 + 안내 팝업"""
        balance = self.api.get_balance()
        mode = "테스트넷" if self.api.testnet else "메인넷"
        chart_source = "메인넷 (실시간)"
        
        CustomMessageBox.showinfo("API 연결", 
            f"✅ 연결 성공!\n\n"
            f"🔑 API 키: {key_hint()}  ({key_source()})\n"
            f"💰 잔고: ${balance:,.2f} USDT\n"
            f"   ↑ OKX {mode} 화면의 잔고와 같은지 확인하세요\n"
            f"     (다르면 다른 계정의 키로 주문하는 중입니다)\n"
            f"🔧 주문 모드: {mode}\n"
            f"📊 차트 데이터: {chart_source}\n\n"
            f"🔗 선물 차트 확인:\n"
            f"https://www.okx.com/trade-swap/btc-usdt-swap\n\n"
            f"🪙 프로그램 #{PROGRAM_NUMBER}: 코인 {len(self.coins)}개 추가됨!"
            + (f"\n\n⚠️ 이 서버에서 거래할 수 없어 뺀 코인:\n{', '.join(self._skipped_coins)}"
               if getattr(self, '_skipped_coins', None) else "")
        )
    
    def open_api_key_dialog(self):
        """🔑 메인넷·테스트넷 API 키를 화면에서 입력 (settings.json 에 저장, 껐다 켜면 적용)."""
        cur = current_keys()
        d = tk.Toplevel(self.root)
        d.title("🔑 API 키 설정")
        d.configure(bg='#2d2d2d')
        d.geometry("660x700")
        d.transient(self.root)
        d.grab_set()

        tk.Label(d, text="메인넷 키와 테스트넷 키를 따로 넣어 둘 수 있습니다.",
                 bg='#2d2d2d', fg='#ffffff', font=('Arial', 12, 'bold')).pack(pady=(14, 2))
        tk.Label(d, text="아래 '모드'가 실제로 어느 키로 돌릴지 정합니다. 껐다 켜면 적용됩니다.",
                 bg='#2d2d2d', fg='#bbbbbb', font=('Arial', 10)).pack(pady=(0, 10))

        mode_var = tk.StringVar(value=('testnet' if cur['testnet'] else 'mainnet'))
        mframe = tk.Frame(d, bg='#2d2d2d'); mframe.pack(pady=4)
        tk.Label(mframe, text="모드:", bg='#2d2d2d', fg='#ffffff', font=('Arial', 11, 'bold')).pack(side='left', padx=6)
        tk.Radiobutton(mframe, text="테스트넷(모의)", variable=mode_var, value='testnet',
                       bg='#2d2d2d', fg='#00ff88', selectcolor='#1e1e1e', font=('Arial', 11), activebackground='#2d2d2d').pack(side='left', padx=6)
        tk.Radiobutton(mframe, text="🔴 메인넷(실거래)", variable=mode_var, value='mainnet',
                       bg='#2d2d2d', fg='#ff6666', selectcolor='#1e1e1e', font=('Arial', 11), activebackground='#2d2d2d').pack(side='left', padx=6)

        entries = {}

        def field(parent, label, key, color):
            tk.Label(parent, text=label, bg='#2d2d2d', fg=color, font=('Arial', 10, 'bold')).pack(anchor='w', padx=20, pady=(8, 0))
            e = tk.Entry(parent, font=('Consolas', 10), width=70, show='*', bg='#1e1e1e', fg='#ffffff', insertbackground='#ffffff')
            e.pack(padx=20, fill='x')
            e.insert(0, cur.get(key, '') or '')
            entries[key] = e

        box = tk.Frame(d, bg='#2d2d2d'); box.pack(fill='both', expand=True)
        field(box, "모의거래 API Key  (OKX → 모의거래(Demo Trading) 화면에서 만든 키)", 'testnet_api_key', '#00ff88')
        field(box, "모의거래 Secret Key", 'testnet_api_secret', '#00ff88')
        field(box, "모의거래 Passphrase  (키 만들 때 정한 비밀번호)", 'testnet_passphrase', '#00ff88')
        field(box, "실거래 API Key  (okx.com · Trade 권한)", 'mainnet_api_key', '#ff8888')
        field(box, "실거래 Secret Key", 'mainnet_api_secret', '#ff8888')
        field(box, "실거래 Passphrase", 'mainnet_passphrase', '#ff8888')

        show_var = tk.BooleanVar(value=False)

        def toggle_show():
            for e in entries.values():
                e.config(show='' if show_var.get() else '*')
        tk.Checkbutton(d, text="키 보이기", variable=show_var, command=toggle_show,
                       bg='#2d2d2d', fg='#ffffff', selectcolor='#1e1e1e', font=('Arial', 10), activebackground='#2d2d2d').pack(pady=(6, 0))

        msg = tk.Label(d, text=f"지금 설정 위치: {cur['source']}", bg='#2d2d2d', fg='#888888', font=('Arial', 9))
        msg.pack(pady=(2, 0))

        def do_save():
            testnet = (mode_var.get() == 'testnet')
            tn_k = entries['testnet_api_key'].get().strip()
            tn_s = entries['testnet_api_secret'].get().strip()
            mn_k = entries['mainnet_api_key'].get().strip()
            mn_s = entries['mainnet_api_secret'].get().strip()
            tn_p = entries['testnet_passphrase'].get().strip()
            mn_p = entries['mainnet_passphrase'].get().strip()
            need_k, need_s, need_p = (tn_k, tn_s, tn_p) if testnet else (mn_k, mn_s, mn_p)
            if not (need_k and need_s and need_p):
                kind = '테스트넷' if testnet else '메인넷'
                CustomMessageBox.showwarning("API 키", f"선택한 모드({kind})의 API Key · Secret Key · Passphrase 세 개를 모두 넣어주세요.")
                return
            try:
                save_api_keys(testnet, tn_k, tn_s, tn_p, mn_k, mn_s, mn_p)
            except Exception as e:
                CustomMessageBox.showwarning("API 키", f"저장 실패:\n{e}")
                return
            d.destroy()
            CustomMessageBox.showinfo("API 키 저장됨",
                f"저장했습니다 (settings.json).\n\n"
                f"모드: {'테스트넷(모의)' if testnet else '🔴 메인넷(실거래)'}\n"
                f"키: {need_k[:6]}…{need_k[-4:]}\n\n"
                f"⚠️ 프로그램을 껐다 켜면 이 키로 연결됩니다.\n"
                f"   (돌고 있는 봇이 있으면 먼저 ⏹️ 전체 종료 후 껐다 켜세요.)")

        btns = tk.Frame(d, bg='#2d2d2d'); btns.pack(pady=12)
        tk.Button(btns, text="저장", command=do_save, bg='#0066cc', fg='#ffffff',
                  font=('Arial', 11, 'bold'), width=12, pady=4).pack(side='left', padx=8)
        tk.Button(btns, text="취소", command=d.destroy, bg='#555555', fg='#ffffff',
                  font=('Arial', 11, 'bold'), width=12, pady=4).pack(side='left', padx=8)

    def _auto_reconnect(self):
        """자동 재연결 — 이전 세션 이어받기"""
        print("🔄 자동 재연결 시작...")
        threading.Thread(target=self._reconnect_all_thread, daemon=True).start()
    
    # ==================== 🎯 1회 매매 ====================
    def _load_one_shot(self):
        try:
            with open(ONE_SHOT_FILE, 'r', encoding='utf-8') as f:
                on = dict(json.load(f))
        except Exception:
            on = {}
        for c in self.coins:
            c['one_shot'] = bool(on.get(c['symbol']))
        n = sum(1 for c in self.coins if c.get('one_shot'))
        if n:
            print(f"🎯 1회 매매 켜진 코인 {n}개: {', '.join(c['symbol'].split('/')[0] for c in self.coins if c.get('one_shot'))}"
                  f" — 익절 또는 손절 1번 뒤 그 코인 정지")
        self._paint_one_shot_all()

    def _save_one_shot(self):
        try:
            with open(ONE_SHOT_FILE, 'w', encoding='utf-8') as f:
                json.dump({c['symbol']: True for c in self.coins if c.get('one_shot')}, f, ensure_ascii=False)
        except Exception as e:
            print(f"⚠️ 1회 매매 설정 저장 실패: {e}")

    def _paint_one_shot(self, coin):
        b = coin.get('one_shot_btn')
        if b is None:
            return
        try:
            on = bool(coin.get('one_shot'))
            b.config(text=f"🎯 1회매매: {'ON' if on else 'OFF'}",
                     bg='#cc6600' if on else '#3d3d3d', fg='#ffffff')
        except tk.TclError:
            pass

    def _paint_one_shot_all(self):
        b = getattr(self, 'one_shot_all_btn', None)
        if b is None:
            return
        n, total = sum(1 for c in self.coins if c.get('one_shot')), len(self.coins)
        try:
            if n == 0:
                b.config(text="🎯 1회매매 전체: OFF", bg='#555555')
            elif n == total:
                b.config(text="🎯 1회매매 전체: ON", bg='#cc6600')
            else:
                b.config(text=f"🎯 1회매매: {n}/{total} ON", bg='#996633')
        except tk.TclError:
            pass

    def _one_shot_changed(self, coins):
        self._save_one_shot()
        for c in coins:
            self._paint_one_shot(c)
            on = bool(c.get('one_shot'))
            msg = ("🎯 1회 매매 ON — 익절 1번 또는 반대 신호 2개(손절) 1번 뒤 이 코인 정지 (반대로 들어가지 않음)"
                   if on else "🎯 1회 매매 OFF — 예전처럼 익절 후 재진입·반대 신호면 스위칭")
            for side in ('LONG', 'SHORT'):
                self.add_log(c, side, msg)
        self._paint_one_shot_all()

    def toggle_one_shot(self, coin):
        coin['one_shot'] = not coin.get('one_shot')
        print(f"🎯 {coin['symbol']} 1회 매매 {'ON' if coin['one_shot'] else 'OFF'}")
        self._one_shot_changed([coin])

    def toggle_one_shot_all(self):
        turn_on = not all(c.get('one_shot') for c in self.coins)
        for c in self.coins:
            c['one_shot'] = turn_on
        print(f"🎯 1회 매매 전체 {'ON' if turn_on else 'OFF'} ({len(self.coins)}개 코인)")
        self._one_shot_changed(list(self.coins))

    # ==================== 🔁 청산 방식 (TP+스위칭 / 스위칭만) ====================
    EXIT_MODE_TEXT = {'tp': 'TP+스위칭', 'switch': '스위칭만'}

    def _load_exit_mode(self):
        try:
            with open(EXIT_MODE_FILE, 'r', encoding='utf-8') as f:
                saved = dict(json.load(f))
        except Exception:
            saved = {}
        for c in self.coins:
            if saved.get(c['symbol']) in ('tp', 'switch'):
                c['exit_mode'] = saved[c['symbol']]
        n = sum(1 for c in self.coins if c.get('exit_mode') == 'switch')
        if n:
            print(f"🔁 청산 '스위칭만' 코인 {n}개: "
                  f"{', '.join(c['symbol'].split('/')[0] for c in self.coins if c.get('exit_mode') == 'switch')}"
                  f" — TP 없이 반대 신호 2개에 스위칭")
        self._paint_exit_mode_all()

    def _save_exit_mode(self):
        try:
            with open(EXIT_MODE_FILE, 'w', encoding='utf-8') as f:
                json.dump({c['symbol']: c.get('exit_mode', 'tp') for c in self.coins}, f, ensure_ascii=False)
        except Exception as e:
            print(f"⚠️ 청산 방식 저장 실패: {e}")

    def _paint_exit_mode(self, coin):
        b = coin.get('exit_mode_btn')
        if b is None:
            return
        try:
            sw = coin.get('exit_mode', 'tp') == 'switch'
            b.config(text=f"🔁 청산: {'스위칭만' if sw else 'TP+스위칭'}",
                     bg='#996600' if sw else '#2d6a4f', fg='#ffffff')
        except tk.TclError:
            pass

    def _paint_exit_mode_all(self):
        b = getattr(self, 'exit_mode_all_btn', None)
        if b is None:
            return
        n, total = sum(1 for c in self.coins if c.get('exit_mode') == 'switch'), len(self.coins)
        try:
            if n == 0:
                b.config(text="🔁 청산 전체: TP+스위칭", bg='#2d6a4f')
            elif n == total:
                b.config(text="🔁 청산 전체: 스위칭만", bg='#996600')
            else:
                b.config(text=f"🔁 스위칭만 {n}/{total}", bg='#7a6a2a')
        except tk.TclError:
            pass

    def set_exit_mode(self, coin, mode, save=True):
        """청산 방식 바꾸기. 들고 있는 포지션이 있으면 거래소 TP 주문도 바로 맞춘다
        (스위칭만 → TP 주문 취소 / TP+스위칭 → TP 주문 다시 걸기)."""
        mode = 'switch' if mode == 'switch' else 'tp'
        if coin.get('exit_mode', 'tp') == mode:
            return
        coin['exit_mode'] = mode
        if save:
            self._save_exit_mode()
        self._paint_exit_mode(coin)
        self._paint_exit_mode_all()
        text = ("🔁 청산 방식: 스위칭만 — TP 없이 들고 있다가 반대 신호 2개가 뜨면 스위칭"
                if mode == 'switch' else "🔁 청산 방식: TP+스위칭 — TP 에서 익절, 반대 신호 2개면 스위칭")
        for side in ('LONG', 'SHORT'):
            self.add_log(coin, side, text)
        print(f"🔁 {coin['symbol']} 청산 방식 → {self.EXIT_MODE_TEXT[mode]}")

        def _apply(c=coin, m=mode):
            try:
                pos = self.api.get_position(c['symbol'])
            except Exception:
                pos = None
            if not pos:
                return
            side = pos['side']
            if m == 'switch':
                try:
                    self.api.cancel_all_orders(c['symbol'])     # 거래소 TP 주문 정리 (포지션은 그대로)
                    c[f'tp_algo_{side}'] = False
                    self.add_log(c, side.upper(), "   📌 거래소 TP 주문 취소 — 이제 반대 신호까지 보유")
                except Exception as e:
                    print(f"⚠️ {c['symbol']} TP 주문 취소 실패: {e}")
            else:
                b = (getattr(self, 'bots', {}).get(id(c)) or {}).get(side)
                if b is not None:
                    try:
                        b._ensure_exchange_tp(pos)              # 없으면 지금 TP 주문을 건다
                    except Exception as e:
                        print(f"⚠️ {c['symbol']} TP 주문 다시 걸기 실패: {e}")
        threading.Thread(target=_apply, daemon=True).start()

    def toggle_exit_mode(self, coin):
        self.set_exit_mode(coin, 'tp' if coin.get('exit_mode', 'tp') == 'switch' else 'switch')

    def toggle_exit_mode_all(self):
        to = 'tp' if all(c.get('exit_mode', 'tp') == 'switch' for c in self.coins) else 'switch'
        for c in self.coins:
            self.set_exit_mode(c, to, save=False)
        self._save_exit_mode()
        self._paint_exit_mode_all()
        print(f"🔁 청산 방식 전체 → {self.EXIT_MODE_TEXT[to]} ({len(self.coins)}개 코인)")

    def _halted_coins(self):
        """수동청산·강제청산으로 멈춘(롱·숏 둘 다 꺼진) 코인 → {심볼: 이유}"""
        return {c['symbol']: c['halted_reason'] for c in self.coins
                if c.get('halted_reason') and not c.get('long_active') and not c.get('short_active')}

    def _refresh_running_state(self):
        """실행 중일 때만(재연결 파일이 있을 때만) 정지 코인 목록을 갱신"""
        if os.path.exists(BOT_RUNNING_FILE):
            self._save_running_state()

    def _saved_tp_block(self):
        try:
            with open(BOT_RUNNING_FILE, 'r', encoding='utf-8') as f:
                return dict(json.load(f).get('tp_block') or {})
        except Exception:
            return {}

    def _saved_liq_block(self):
        try:
            with open(BOT_RUNNING_FILE, 'r', encoding='utf-8') as f:
                return dict(json.load(f).get('liq_block') or {})
        except Exception:
            return {}

    def _saved_liq_seen(self):
        try:
            with open(BOT_RUNNING_FILE, 'r', encoding='utf-8') as f:
                return dict(json.load(f).get('liq_seen') or {})
        except Exception:
            return {}

    def _saved_paused(self):
        try:
            with open(BOT_RUNNING_FILE, 'r', encoding='utf-8') as f:
                return dict(json.load(f).get('paused') or {})
        except Exception:
            return {}

    def _saved_halted(self):
        try:
            with open(BOT_RUNNING_FILE, 'r', encoding='utf-8') as f:
                return dict(json.load(f).get('halted') or {})
        except Exception:
            return {}

    def _save_running_state(self):
        """봇 실행 상태 저장 — 프로그램 재시작 시 자동 재연결용"""
        try:
            state = {'running': True, 'timestamp': time.time(), 'halted': self._halted_coins(),
                     'tp_block': {c['symbol']: c['tp_block_bar'] for c in self.coins if c.get('tp_block_bar')},
                     'liq_block': {c['symbol']: c['liq_block'] for c in self.coins if c.get('liq_block')},
                     'paused': {c['symbol']: [k for k in ('long', 'short') if c.get(f'{k}_paused')]
                                for c in self.coins if c.get('long_paused') or c.get('short_paused')},
                     'liq_seen': {c['symbol']: c['liq_seen_ms'] for c in self.coins if c.get('liq_seen_ms')},
                     'force_hold': {c['symbol']: c['force_hold'] for c in self.coins if c.get('force_hold')}}
            with open(BOT_RUNNING_FILE, 'w') as f:
                json.dump(state, f)
        except:
            pass
    
    def _clear_running_state(self):
        """봇 종료 상태 — 다음 시작 시 새로 시작"""
        try:
            if os.path.exists(BOT_RUNNING_FILE):
                os.remove(BOT_RUNNING_FILE)
        except:
            pass
    
    def select_program_number(self):
        """프로그램 번호 (9_main.py 의 DEFAULT_PROGRAM: 프로그램1 폴더=1, 프로그램2 폴더=2)"""
        prog_num = PROGRAM_NUMBER
        self.program_number = prog_num
        mode = '테스트넷(모의)' if TESTNET else '🔴 메인넷(실거래)'
        self.root.title(f"🤖 자동매매 봇 - 프로그램 #{prog_num}  |  {mode}  |  키 {key_hint()}  ({key_source()})  |  버전 {BOT_VERSION}")
        return prog_num
    
    def add_default_coins(self):
        """프로그램 번호에 따라 10개 코인 자동 추가"""
        
        # 🪙 프로그램별 담당 코인 (서로 겹치지 않게 — 한 계정에서 동시에 돌리기 때문)
        program_coins = PROGRAM_COINS

        # 프로그램 번호 선택
        prog_num = self.select_program_number()
        wanted = program_coins.get(prog_num)
        if wanted is None:
            print(f"⚠️ 프로그램 #{prog_num} 코인 목록이 없습니다 (1~3번만 있음)")
            wanted = []

        # ✅ 이 서버(테스트넷/메인넷)에서 실제로 거래되는 코인만 쓴다
        #    (상장폐지·테스트넷 미지원 코인은 빼고 알려준다. 거래소 정보를 못 받으면 전부 사용)
        selected_coins, self._skipped_coins = [], []
        for c in wanted:
            ok = None
            try:
                ok = self.api.is_tradable(c['symbol'])
            except Exception:
                ok = None
            if ok is False:
                self._skipped_coins.append(c['symbol'])
            else:
                selected_coins.append(c)

        first = (prog_num - 1) * 10 + 1
        print("=" * 60)
        print(f"🚀 프로그램 #{prog_num} 시작!")
        print(f"📌 담당 코인: {first}번 ~ {first + len(wanted) - 1}번")
        if self._skipped_coins:
            print(f"⚠️ 이 서버에서 거래할 수 없어 뺀 코인: {', '.join(self._skipped_coins)}")
        print("=" * 60)
        
        for i, coin_info in enumerate(selected_coins, 1):
            coin = {
                'symbol': coin_info['symbol'],
                'timeframe': TIMEFRAME,  # 🕒 매매 봉 (1_config.py 의 TIMEFRAME, 기본 15분봉)
                'amount': coin_amount(coin_info['symbol']),  # 진입금 (코인별, 1_config.py)
                'leverage': LEVERAGE,  # 레버리지 (1_config.py 의 LEVERAGE, 기본 5배)
                'tp': 1.2,  # 기본 TP (동적 TP 비활성화 시)
                'sl': 0,  # AUTO 고정
                'ut_sens': UT_KEY,  # 🔥 UT Bot Key Value (1_config.py 의 UT_KEY)
                'ut_atr': UT_ATR,   # 🔥 UT Bot ATR Period (1_config.py 의 UT_ATR)
                'ema_fast': 34,
                'ema_slow': 55,
                'long_active': False,
                'short_active': False,
                # 🔥 동적 TP 설정
                'tp_trend': 1.5,  # ✅ 추세장 TP 1.5% (ADX >= 21) — 시뮬 검증값
                'tp_sideways': 1.2,  # ✅ 횡보장 TP 1.2% (ADX < 21) — 시뮬 검증값
                # 🔥 청산 방식: 'tp'=TP 도달 시 익절(+스위칭) / 'switch'=반대신호 스위칭만
                'exit_mode': EXIT_MODE,   # 🔁 처음 청산 방식 (1_config.py 의 EXIT_MODE, 기본 스위칭만)
                # 🔥 신호 기준 (1_config.py 의 SIGNAL_MODE): 'ut_close'=UT 봉마감+EMA 실시간(기본)
                #    / 'live'=둘 다 진행중 봉 / 'confirmed'=둘 다 완성봉
                'signal_mode': SIGNAL_MODE,
                'adx_period': 10,  # ADX 기간
                'adx_interval': ADX_TIMEFRAME,  # 📐 ADX 계산 봉 (TP 결정용) — 1_config.py 의 ADX_TIMEFRAME (기본 1시간봉)
                # 🔥 거래량 필터 비활성화
                'volume_filter_enabled': False,  # 거래량 필터 비활성화
                'volume_multiplier': 1.0,  # 사용 안 함
            }
            
            self.add_coin(coin)
            num = (prog_num - 1) * 10 + i
            print(f"  #{num:3d}. {coin_info['symbol']:15s} ({coin_info['name']})  진입금 {coin['amount']:g} USDT × {coin['leverage']}배")
        
        margin = sum(coin_amount(c['symbol']) for c in selected_coins)
        # 권장 잔고 배수: 시뮬레이션 최대 낙폭 기준 (3배 ≈ 증거금×4, 5배 ≈ ×5, 그 이상은 ×8)
        mult = 4 if LEVERAGE <= 3 else 5 if LEVERAGE <= 5 else 8
        print(f"  💵 동시 증거금 최대 {margin:,.0f} USDT → 권장 잔고 {margin * mult:,.0f} USDT "
              f"(이 프로그램만, {LEVERAGE}배 기준 증거금×{mult})")
        print(f"  🎯 전략: {TF_TEXT[TIMEFRAME]} · {LEVERAGE}배 · UT {UT_KEY}/{UT_ATR} · ADX {TF_TEXT[ADX_TIMEFRAME]} | 신호 {SIGNAL_MODE_TEXT[SIGNAL_MODE]} | 재진입 {REENTRY_TEXT[REENTRY_MODE]}"
              f" | 스위칭 {SWITCH_TEXT[SWITCH_MODE]} | 신호 {SIGNAL_BARS}봉 | 버전 {BOT_VERSION}")
        print("=" * 60)
        print(f"🪙 프로그램 #{prog_num}: {len(selected_coins)}개 코인 로드 완료!")
        print("=" * 60)
        print()
    
    def create_ui(self):
        # 상단 헤더
        header = tk.Frame(self.root, bg='#2d2d2d', height=80)
        header.pack(fill='x')
        
        # 프로그램 번호 표시
        prog_text = f"🤖 자동매매 봇 - 프로그램 #{self.program_number}" if self.program_number else "🤖 자동매매 봇"
        tk.Label(header, text=prog_text, font=('Arial', 16, 'bold'),
                bg='#2d2d2d', fg='#ffffff').pack(side='left', padx=20, pady=10)
        
        # 전체 통계
        stats_frame = tk.Frame(header, bg='#2d2d2d')
        stats_frame.pack(side='right', padx=20, pady=10)
        
        self.global_pnl_label = tk.Label(stats_frame, text="📊 총 수익: $0.00", 
                                         font=('Arial', 12, 'bold'), bg='#2d2d2d', fg='#00ff00')
        self.global_pnl_label.pack(side='top')
        
        # 🔥 수수료 라벨 (빨간색)
        self.global_fee_label = tk.Label(stats_frame, text="💸 수수료: -$0.00",
                                         font=('Arial', 10), bg='#2d2d2d', fg='#ff6666')
        self.global_fee_label.pack(side='top')

        # 💰 총 펀딩비 (8시간마다 낸 돈 / 받은 돈 합계 — 순수익에 이미 포함)
        self.global_funding_label = tk.Label(stats_frame, text="💰 펀딩비: $0.00",
                                             font=('Arial', 10), bg='#2d2d2d', fg='#aaaaaa')
        self.global_funding_label.pack(side='top')
        
        self.global_trades_label = tk.Label(stats_frame, text="거래: 0회 | 승률: 0%",
                                            font=('Arial', 10), bg='#2d2d2d', fg='#aaaaaa')
        self.global_trades_label.pack(side='top')
        
        # 잔고 표시
        self.balance_label = tk.Label(header, text="잔고: $0.00", font=('Arial', 14, 'bold'),
                                     bg='#2d2d2d', fg='#00ff00')
        self.balance_label.pack(side='right', padx=20, pady=10)
        
        # 탭 프레임
        self.tab_frame = tk.Frame(self.root, bg='#2d2d2d')
        self.tab_frame.pack(fill='x', padx=10, pady=5)
        
        # 전체 제어 버튼들 (크기 통일)
        tk.Button(self.tab_frame, text="▶️ 전체 롱숏 시작", command=self.start_all,
                 bg='#0066cc', fg='#ffffff', font=('Arial', 11, 'bold'),
                 width=14, pady=5).pack(side='left', padx=5)
        
        tk.Button(self.tab_frame, text="🔄 재연결", command=self.reconnect_all,
                 bg='#00aa00', fg='#ffffff', font=('Arial', 11, 'bold'),
                 width=14, pady=5).pack(side='left', padx=5)
        
        tk.Button(self.tab_frame, text="⏹️ 전체 롱숏 종료", command=self.stop_all,
                 bg='#cc0000', fg='#ffffff', font=('Arial', 11, 'bold'),
                 width=14, pady=5).pack(side='left', padx=5)

        # 🎯 1회 매매 전체 켜기/끄기 (코인별 버튼은 각 코인 화면에)
        self.one_shot_all_btn = tk.Button(self.tab_frame, text="🎯 1회매매 전체: OFF", command=self.toggle_one_shot_all,
                                          bg='#555555', fg='#ffffff', font=('Arial', 11, 'bold'),
                                          width=16, pady=5)
        self.one_shot_all_btn.pack(side='left', padx=5)

        # 🔁 청산 방식 전체: TP+스위칭 ↔ 스위칭만
        self.exit_mode_all_btn = tk.Button(self.tab_frame, text="🔁 청산 전체: TP+스위칭", command=self.toggle_exit_mode_all,
                                           bg='#2d6a4f', fg='#ffffff', font=('Arial', 11, 'bold'),
                                           width=20, pady=5)
        self.exit_mode_all_btn.pack(side='left', padx=5)

        # 🔑 API 키 입력 창 (메인넷·테스트넷 따로)
        tk.Button(self.tab_frame, text="🔑 API 키", command=self.open_api_key_dialog,
                  bg='#444444', fg='#ffffff', font=('Arial', 11, 'bold'),
                  width=10, pady=5).pack(side='left', padx=5)

        # 🪙 코인 탭 — 전체 버튼 줄 아래, 2줄로 나눠서 (버튼이 늘어 한 줄이면 잘렸음)
        self.coin_tab_frame = tk.Frame(self.root, bg='#2d2d2d')
        self.coin_tab_frame.pack(fill='x', padx=10, pady=(0, 5))
        
        # 메인 컨텐츠 — 화면보다 길면 마우스 휠/오른쪽 스크롤바로 내려 본다 (로그 창이 잘리던 문제)
        page = tk.Frame(self.root, bg='#1e1e1e')
        page.pack(fill='both', expand=True)
        self.page_canvas = tk.Canvas(page, bg='#1e1e1e', highlightthickness=0)
        page_sb = tk.Scrollbar(page, orient='vertical', command=self.page_canvas.yview)
        self.page_canvas.configure(yscrollcommand=page_sb.set)
        page_sb.pack(side='right', fill='y')
        self.page_canvas.pack(side='left', fill='both', expand=True)
        self.main_frame = tk.Frame(self.page_canvas, bg='#1e1e1e')
        _win = self.page_canvas.create_window((0, 0), window=self.main_frame, anchor='nw')
        self.main_frame.bind('<Configure>',
                             lambda e: self.page_canvas.configure(scrollregion=self.page_canvas.bbox('all')))
        self.page_canvas.bind('<Configure>', lambda e: self.page_canvas.itemconfigure(_win, width=e.width))
        for seq in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
            self.root.bind_all(seq, self._on_wheel)

    def _on_wheel(self, event):
        """마우스 휠 — 로그 창 위면 로그만, 설정 창이면 그 창, 나머지는 프로그램 화면 전체를 위아래로"""
        w = event.widget
        try:
            if isinstance(w, str):
                w = self.root.nametowidget(w)
            if w.winfo_class() in ('Text', 'Listbox', 'TCombobox'):
                return      # 로그 창 등은 자기 스크롤 (기본 동작)
            top = w.winfo_toplevel()
            canvas = getattr(top, '_scroll_canvas', None) or (self.page_canvas if top is self.root else None)
            if canvas is None:
                return
            if getattr(event, 'num', None) == 4:
                step = -1
            elif getattr(event, 'num', None) == 5:
                step = 1
            else:
                step = -1 if event.delta > 0 else 1
            canvas.yview_scroll(step * 3, 'units')
        except (tk.TclError, KeyError, AttributeError):
            pass
    
    def toggle_4h_filter(self):
        """🔥 4H UT 필터 ON/OFF 토글"""
        self.filter_4h_enabled = not self.filter_4h_enabled

        if not hasattr(self, 'filter_4h_btn'):
            print(f"[4H UT 필터] {'ON' if self.filter_4h_enabled else 'OFF'}")
            return

        if self.filter_4h_enabled:
            self.filter_4h_btn.config(text="📊 4H필터: ON", bg='#9900cc')
            print("[4H UT 필터] ON - 4시간봉 방향과 같은 방향만 진입!")
        else:
            self.filter_4h_btn.config(text="📊 4H필터: OFF", bg='#666666')
            print("[4H UT 필터] OFF - 모든 방향 진입 허용!")
    
    def start_all(self):
        """전체 롱숏 시작 — 기존 포지션은 청산하지 않고 이어받는다.

        이미 실행 중인 코인은 건드리지 않는다 (ROI·진입가 초기화 방지).
        """
        
        # 🔥🔥🔥 디버그: 이 로그가 안 나오면 다른 파일이 실행 중!
        print("\n" + "=" * 80)
        print("🔥🔥🔥 [NEW VERSION 2025-01-11 23:50] start_all() 실행! 🔥🔥🔥")
        print("🔥🔥🔥 이 로그가 보이면 최신 파일입니다! 🔥🔥🔥")
        print("🔥🔥🔥 안 보이면 캐시 삭제 후 다시 시작하세요! 🔥🔥🔥")
        print("=" * 80 + "\n")
        
        prog_info = f"프로그램 #{self.program_number}: " if self.program_number else ""
        if CustomMessageBox.askyesno("전체 시작", 
            f"{prog_info}모든 코인의 롱과 숏을 시작하시겠습니까?\n\n"
            f"대상: {len(self.coins)}개 코인\n"
            f"총 {len(self.coins) * 2}개 봇 시작\n\n"
            f"✅ 기존 포지션은 청산하지 않고 그대로 이어받습니다.\n"
            f"✅ 이미 실행 중인 코인은 건드리지 않습니다.\n\n"
            f"💡 순차적으로 시작되므로 약 {len(self.coins)}초 소요됩니다."):
            
            # 🔥 스레드에서 실행 (GUI 멈춤 방지!)
            threading.Thread(target=self._start_all_thread, daemon=True).start()
    
    def _start_all_thread(self):
        if self._is_starting:
            print("[⚠️] 이미 시작/재연결 중!")
            return
        self._is_starting = True
        try:
            count = 0
            skipped = 0
            for i, coin in enumerate(self.coins, 1):
                print(f"\n[전체 시작] {i}/{len(self.coins)}: {coin['symbol']}")

                # 🛑 이미 돌고 있는 코인은 건드리지 않는다 (ROI·진입가 초기화 방지)
                already = coin.get('long_active') and coin.get('short_active')
                running = (id(coin) in self.bots
                           and self.bots[id(coin)].get('long')
                           and getattr(self.bots[id(coin)].get('long'), 'running', False))
                if already and running:
                    skipped += 1
                    print(f"  ⏭️ {coin['symbol']} 이미 실행 중 — 아무것도 하지 않음")
                    continue

                print(f"  🔍 [DEBUG] 코인 처리 시작: {coin['symbol']}")
            
                # 🔥🔥🔥 LONG 완전 초기화! (active 상태 무관)
                print(f"  🔍 [DEBUG] LONG ROI 초기화 시작...")
            
                # 🔥 ROI 관련 모든 값 초기화
                coin['roi']['long_entry'] = None
                coin['roi']['long_current'] = 0
                coin['roi']['long_max'] = 0
                coin['roi']['long_min'] = 0
            
                # 🔥 진입가 관련 모든 값 초기화 (이전 값 절대 사용 안함!)
                coin['chart_entry_long'] = None
                coin['restart_entry_long'] = None
                coin['entry_fee_long'] = 0
            
                # 🔥 TP 관련 초기화
                coin['target_usdt_long'] = 0
                coin['entry_tp_long'] = None
                coin['tp_reached_long'] = False
            
                print(f"  ✅ [DEBUG] LONG 완전 초기화 완료!")
            
                # 🔥 UI 즉시 업데이트 (화면에 - 표시!)
                print(f"  🔍 [DEBUG] UI 업데이트 시작...")
                try:
                    if 'labels' in coin and 'long_current_roi' in coin['labels']:
                        try:
                            self._after_ui(lambda c=coin: (
                                c['labels']['long_current_roi'].config(text="현재: -", fg='#ffffff'),
                                c['labels']['long_max_roi'].config(text="최고: -"),
                                c['labels']['long_min_roi'].config(text="최저: -")
                            ))
                        except: pass
                        print(f"  ✅ {coin['symbol']} LONG ROI → - (UI 업데이트)")
                    else:
                        print(f"  ⚠️ [DEBUG] labels 없음 또는 long_current_roi 없음")
                except Exception as e:
                    print(f"  ⚠️ {coin['symbol']} LONG UI 업데이트 실패: {e}")
            
                # LONG 시작 (무조건 재시작!)
                print(f"  🔍 [DEBUG] LONG 봇 재시작 시작...")
                # 기존 봇 정지
                if id(coin) in self.bots and 'long' in self.bots[id(coin)]:
                    print(f"  🔍 [DEBUG] 기존 LONG 봇 발견! 정지 시작...")
                    self.bots[id(coin)]['long'].stop()
                    time.sleep(1.5)  # 스레드 완전 종료 대기
                    del self.bots[id(coin)]['long']
                    print(f"  🛑 {coin['symbol']} 기존 LONG 봇 정지")
                else:
                    print(f"  🔍 [DEBUG] 기존 LONG 봇 없음 (새로 시작)")
            
                coin['long_active'] = True
                coin.pop('long_paused', None)     # 전체 시작 = ⏸️ 정지도 해제
                # 🛑 수동/강제청산으로 정지됐던 상태 해제
                if coin.pop('halted_reason', None):
                    coin.pop('halted_at', None)
                    print(f"  ▶️ {coin['symbol']} 정지 상태 해제 — 다시 진입합니다")
                coin['last_close_time'] = None
                coin['is_entering_long'] = False; coin['is_entering_short'] = False
                coin['is_closing'] = False
                coin['warned_position_exists'] = False
            
                # 🔥 신호를 None으로 초기화
                coin['prev_signals'] = {
                    'ut_long': None,
                    'ut_short': None,
                    'ema_long': None,
                    'ema_short': None,
                    'long_signal': None,
                    'short_signal': None
                }
            
                if id(coin) not in self.bots:
                    self.bots[id(coin)] = {}
            
                # 🔥 완전히 새 봇 생성!
                self.bots[id(coin)]['long'] = TradingBot(
                    self.api, coin,
                    lambda msg, pos_type, c=coin: self.add_log(c, pos_type, msg),
                    lambda c=coin: self.update_stats(c),
                    self.save_trade_to_excel,
                    bot_type='long',
                    app=self  # 🔥 App 참조 전달
                )
                self.bots[id(coin)]['long'].start()
                count += 1
            
                # 🔥 시작 로그
                self.add_log(coin, 'LONG', "=" * 40)
                self.add_log(coin, 'LONG', "✅ LONG 봇 시작!")
                self.add_log(coin, 'LONG', f"💰 잔고: ${self.api.get_balance():,.2f}")
                self.add_log(coin, 'LONG', "📭 새로 시작 (포지션 무시)")
            
                # 통계 정보
                s = coin['stats']
                self.add_log(coin, 'LONG', f"📊 LONG 통계:")
                self.add_log(coin, 'LONG', f"   거래: {s['long_count']}회 | 익절: {s['long_win']}회 | 손절: {s['long_loss']}회")
                self.add_log(coin, 'LONG', f"   수익: ${s['long_profit']:+,.2f}")
                self.add_log(coin, 'LONG', f"📊 총 통계: ${s['total_pnl']:+,.2f}")
                self.add_log(coin, 'LONG', "=" * 40)
            
                # 🔥🔥🔥 SHORT 완전 초기화! (active 상태 무관)
                print(f"  🔍 [DEBUG] SHORT ROI 초기화 시작...")
            
                # 🔥 ROI 관련 모든 값 초기화
                coin['roi']['short_entry'] = None
                coin['roi']['short_current'] = 0
                coin['roi']['short_max'] = 0
                coin['roi']['short_min'] = 0
            
                # 🔥 진입가 관련 모든 값 초기화 (이전 값 절대 사용 안함!)
                coin['chart_entry_short'] = None
                coin['restart_entry_short'] = None
                coin['entry_fee_short'] = 0
            
                # 🔥 TP 관련 초기화
                coin['target_usdt_short'] = 0
                coin['entry_tp_short'] = None
                coin['tp_reached_short'] = False
            
                print(f"  ✅ [DEBUG] SHORT 완전 초기화 완료!")
            
                # 🔥 UI 즉시 업데이트 (화면에 - 표시!)
                print(f"  🔍 [DEBUG] SHORT UI 업데이트 시작...")
                try:
                    if 'labels' in coin and 'short_current_roi' in coin['labels']:
                        try:
                            self._after_ui(lambda c=coin: (
                                c['labels']['short_current_roi'].config(text="현재: -", fg='#ffffff'),
                                c['labels']['short_max_roi'].config(text="최고: -"),
                                c['labels']['short_min_roi'].config(text="최저: -")
                            ))
                        except: pass
                        print(f"  ✅ {coin['symbol']} SHORT ROI → - (UI 업데이트)")
                    else:
                        print(f"  ⚠️ [DEBUG] labels 없음 또는 short_current_roi 없음")
                except Exception as e:
                    print(f"  ⚠️ {coin['symbol']} SHORT UI 업데이트 실패: {e}")
            
                # SHORT 시작 (무조건 재시작!)
                print(f"  🔍 [DEBUG] SHORT 봇 재시작 시작...")
                # 기존 봇 정지
                if id(coin) in self.bots and 'short' in self.bots[id(coin)]:
                    print(f"  🔍 [DEBUG] 기존 SHORT 봇 발견! 정지 시작...")
                    self.bots[id(coin)]['short'].stop()
                    time.sleep(1.5)  # 스레드 완전 종료 대기
                    del self.bots[id(coin)]['short']
                    print(f"  🛑 {coin['symbol']} 기존 SHORT 봇 정지")
                else:
                    print(f"  🔍 [DEBUG] 기존 SHORT 봇 없음 (새로 시작)")
            
                coin['short_active'] = True
                coin.pop('short_paused', None)
            
                # 🔥 완전히 새 봇 생성!
                self.bots[id(coin)]['short'] = TradingBot(
                    self.api, coin,
                    lambda msg, pos_type, c=coin: self.add_log(c, pos_type, msg),
                    lambda c=coin: self.update_stats(c),
                    self.save_trade_to_excel,
                    bot_type='short',
                    app=self  # 🔥 App 참조 전달
                )
                self.bots[id(coin)]['short'].start()
                count += 1
            
                # 🔥 시작 로그
                self.add_log(coin, 'SHORT', "=" * 40)
                self.add_log(coin, 'SHORT', "✅ SHORT 봇 시작!")
                self.add_log(coin, 'SHORT', f"💰 잔고: ${self.api.get_balance():,.2f}")
                self.add_log(coin, 'SHORT', "📭 시작 (기존 포지션은 이어받음)")
            
                # 통계 정보
                s = coin['stats']
                self.add_log(coin, 'SHORT', f"📊 SHORT 통계:")
                self.add_log(coin, 'SHORT', f"   거래: {s['short_count']}회 | 익절: {s['short_win']}회 | 손절: {s['short_loss']}회")
                self.add_log(coin, 'SHORT', f"   수익: ${s['short_profit']:+,.2f}")
                self.add_log(coin, 'SHORT', f"📊 총 통계: ${s['total_pnl']:+,.2f}")
                self.add_log(coin, 'SHORT', "=" * 40)
            
                # ⚠️ LONG ROI는 이미 위에서 초기화됨 (재초기화하지 않음!)
                # 포지션이 있으면 이미 restart_entry_long과 roi['long_entry']가 설정됨
            
                # 🔥 각 코인마다 0.5초 대기 (API 부하 분산)
                if i < len(self.coins):
                    time.sleep(0.5)
        
            # 🔥🔥🔥 봇들이 첫 신호 체크하기 전에 대기! (중요!)
            print("\n" + "=" * 60)
            print("⏰ 5초 대기 중... (봇 초기화 완료 대기)")
            print("=" * 60)
            time.sleep(5)  # 봇들이 첫 신호 체크하기 전에 대기
        
            # 🔥🔥🔥 모든 봇 시작 후 UI 강제 업데이트!
            print("\n" + "=" * 60)
            print("🔄 UI 강제 업데이트 시작...")
            print("=" * 60)
            for coin in self.coins:
                try:
                    # 🔥 포지션 확인
                    position = self.api.get_position(coin['symbol'])
                
                    if position:
                        # 포지션 있으면 실시간 ROI 표시
                        print(f"  🔍 {coin['symbol']} 포지션: {position['side']} entry=${position['entry_price']:.4f} pnl=${position.get('pnl', 0):.4f}")
                        coin['_cached_position'] = position  # 캐시에 저장
                        # 화면은 메인 스레드에서만 건드린다 (다른 스레드에서 직접 바꾸면 강제 종료될 수 있음)
                        self._after_ui(lambda c=coin: self._update_roi_display(c))
                    else:
                        # 🔥 포지션 없으면 모든 ROI 데이터 초기화 + "-" 표시!
                        coin['roi']['long_entry'] = None
                        coin['roi']['short_entry'] = None
                        coin['roi']['long_current'] = 0
                        coin['roi']['short_current'] = 0
                        coin['roi']['long_max'] = 0
                        coin['roi']['short_max'] = 0
                        coin['roi']['long_min'] = 0
                        coin['roi']['short_min'] = 0
                    
                        if 'labels' in coin and 'long_current_roi' in coin['labels']:
                            try:
                                self._after_ui(lambda c=coin: (
                                    c['labels']['long_current_roi'].config(text="현재: -", fg='#ffffff'),
                                    c['labels']['long_max_roi'].config(text="최고: -"),
                                    c['labels']['long_min_roi'].config(text="최저: -")
                                ))
                            except: pass
                    
                        if 'labels' in coin and 'short_current_roi' in coin['labels']:
                            try:
                                self._after_ui(lambda c=coin: (
                                    c['labels']['short_current_roi'].config(text="현재: -", fg='#ffffff'),
                                    c['labels']['short_max_roi'].config(text="최고: -"),
                                    c['labels']['short_min_roi'].config(text="최저: -")
                                ))
                            except: pass
                        print(f"  ✅ {coin['symbol']} 포지션 없음 - ROI 초기화 완료")
                except Exception as e:
                    print(f"  ⚠️ {coin['symbol']} UI 강제 업데이트 실패: {e}")
        
            # 화면 업데이트 (메인 스레드에서)
            print("=" * 60)
            print("✅ 봇 시작 완료!")
            print("=" * 60 + "\n")
        
            # 🔥 실행 상태 저장 (자동 재연결용)
            self._save_running_state()
        
            self.root.after(0, lambda: CustomMessageBox.showinfo("전체 시작",
                f"✅ {count}개 봇을 시작했습니다!"
                + (f"\n⏭️ {skipped}개 코인은 이미 실행 중이라 건드리지 않았습니다." if skipped else "")
                + f"\n\n📊 기존 포지션은 청산하지 않고 그대로 이어받습니다.\n"
                f"🎯 신호 발생 시 자동으로 진입합니다."))
        finally:
            self._is_starting = False
    
    def reconnect_all(self):
        """전체 재연결 - 기존 포지션 + 통계 + ROI 이어받기"""
        prog_info = f"프로그램 #{self.program_number}: " if self.program_number else ""
        if CustomMessageBox.askyesno("🔄 전체 재연결", 
            f"{prog_info}모든 코인의 포지션을 재연결하시겠습니까?\n\n"
            f"대상: {len(self.coins)}개 코인\n"
            f"총 {len(self.coins) * 2}개 봇 시작\n\n"
            f"✅ 기존 포지션 자동 이어받기\n"
            f"✅ 실시간 ROI 계산 (OKX 기준)\n"
            f"✅ 통계 유지 (총 수익, 수수료 등)\n\n"
            f"💡 순차적으로 시작되므로 약 {len(self.coins)}초 소요됩니다."):
            
            # 🔥 스레드에서 실행 (GUI 멈춤 방지!)
            threading.Thread(target=self._reconnect_all_thread, daemon=True).start()
    
    def _reconnect_all_thread(self):
        if self._is_starting:
            print("[⚠️] 이미 시작/재연결 중!")
            return
        self._is_starting = True
        try:
            count = 0
            reconnected_positions = []
            halted = self._saved_halted()
            # 🔒 멈춤은 사용자 버튼만 — 예전 버전이 '수동청산 감지' 등으로 자동으로 멈춰 둔 코인은 풀어서 다시 돌린다
            #    (🎯 1회매매로 멈춘 코인만 그대로 유지)
            for sym in [k for k, v in halted.items() if not str(v).startswith('1회 매매')]:
                print(f"  ▶️ {sym} 예전에 자동으로 멈췄던 상태 해제 ({halted.pop(sym)}) — 멈춤은 버튼으로만")
            _paused = self._saved_paused()
            try:                      # 🔥 강제진입 유지 (껐다 켜도 지금 신호로 바로 되돌리지 않게)
                with open(BOT_RUNNING_FILE, 'r', encoding='utf-8') as f:
                    _fh = dict(json.load(f).get('force_hold') or {})
            except Exception:
                _fh = {}
            for c in self.coins:
                if _fh.get(c['symbol']) in ('long', 'short'):
                    c['force_hold'] = _fh[c['symbol']]
            for c in self.coins:      # ⏸️ 정지해 둔 방향 (껐다 켜도 유지)
                for k in _paused.get(c['symbol'], []):
                    c[f'{k}_paused'] = True
            for c in self.coins:      # 이번 실행 중에 멈춘 코인도 포함
                if c.get('halted_reason') and not c.get('long_active') and not c.get('short_active'):
                    halted.setdefault(c['symbol'], c['halted_reason'])
        
            for i, coin in enumerate(self.coins, 1):
                print(f"[전체 재연결] {i}/{len(self.coins)}: {coin['symbol']}")
            
                # 🔥 OKX 포지션 확인
                position = None
                for retry in range(3):
                    position = self.api.get_position(coin['symbol'])
                    if position is not None:
                        break
                    if retry < 2:
                        time.sleep(1)

                # 🛑 수동청산·강제청산으로 멈췄던 코인은 재연결해도 멈춘 채로 (시작 버튼을 눌러야 다시 진입)
                if coin['symbol'] in halted and not position:
                    coin['halted_reason'] = halted[coin['symbol']]
                    coin['long_active'] = False
                    coin['short_active'] = False
                    print(f"  🛑 {coin['symbol']} 정지 상태 유지 ({halted[coin['symbol']]}) — 다시 매매하려면 시작 버튼")
                    for t in ('LONG', 'SHORT'):
                        self.add_log(coin, t, f"🛑 정지 상태 유지 ({halted[coin['symbol']]}) — 다시 매매하려면 시작 버튼을 누르세요")
                    continue
            
                # 🔥🔥🔥 포지션이 있으면 실시간 ROI 계산해서 이어받기
                if position:
                    entry_price = position['entry_price']
                    current_price = None
                
                    # 현재가 조회
                    df = self.api.get_klines(coin['symbol'], coin['timeframe'], limit=1)
                    if df is not None and len(df) > 0:
                        current_price = float(df['close'].iloc[-1])
                
                    if current_price:
                        # 실시간 ROI 계산
                        leverage = position.get('leverage') or coin['leverage']
                        if position['side'] == 'long':
                            roi_pct = ((current_price - entry_price) / entry_price) * 100 * leverage
                        else:  # short
                            roi_pct = ((entry_price - current_price) / entry_price) * 100 * leverage
                    
                        reconnected_positions.append({
                            'symbol': coin['symbol'],
                            'side': position['side'],
                            'entry': entry_price,
                            'current': current_price,
                            'roi': roi_pct
                        })
                    
                        # 🔥 ROI 이어받기 (최고/최저는 현재 ROI 기준으로 초기화)
                        if position['side'] == 'long':
                            coin['roi']['long_entry'] = entry_price
                            coin['roi']['long_current'] = roi_pct
                            coin['roi']['long_max'] = max(0, roi_pct)  # 0 이상만
                            coin['roi']['long_min'] = min(0, roi_pct)  # 0 이하만
                        else:
                            coin['roi']['short_entry'] = entry_price
                            coin['roi']['short_current'] = roi_pct
                            coin['roi']['short_max'] = max(0, roi_pct)
                            coin['roi']['short_min'] = min(0, roi_pct)
                    
                        print(f"  🔄 포지션 이어받기: {position['side'].upper()} | 진입가: ${fmt_px(entry_price)} | ROI: {roi_pct:+.2f}%")
                else:
                    # 포지션 없으면 ROI 초기화
                    coin['roi']['long_entry'] = None
                    coin['roi']['long_current'] = 0
                    coin['roi']['long_max'] = 0
                    coin['roi']['long_min'] = 0
                    coin['roi']['short_entry'] = None
                    coin['roi']['short_current'] = 0
                    coin['roi']['short_max'] = 0
                    coin['roi']['short_min'] = 0
            
                # 🔥 플래그 초기화 (공통)
                coin['last_close_time'] = None
                coin['is_entering_long'] = False; coin['is_entering_short'] = False
                coin['is_closing'] = False
                coin['is_closing_start'] = 0
                coin['warned_position_exists'] = False
                coin['prev_short_signal_initialized'] = False
                coin['prev_long_signal_initialized'] = False
                # 🛑 수동/강제청산으로 정지됐던 상태 해제
                if coin.pop('halted_reason', None):
                    coin.pop('halted_at', None)
                    print(f"  ▶️ {coin['symbol']} 정지 상태 해제 — 다시 진입합니다")
            
                # 🔥 LONG 봇 시작
                if not coin['long_active']:
                    coin['long_active'] = True
                    if coin.get('long_paused'):    # ⏸️ 정지해 둔 방향 — 봇은 띄워 포지션은 관리, 새 진입은 안 함
                        coin['long_active'] = False
                        self.add_log(coin, 'LONG', "⏸️ 정지 상태 유지 — 새 진입 안 함 (들고 있는 포지션은 관리). 다시 하려면 ▶️ 시작")
                
                    # 신호 초기화
                    if position and position['side'] == 'long':
                        coin['prev_signals'] = {
                            'ut_long': True, 'ut_short': False,
                            'ema_long': True, 'ema_short': False,
                            'long_signal': True, 'short_signal': False
                        }
                    else:
                        coin['prev_signals'] = {
                            'ut_long': None, 'ut_short': None,
                            'ema_long': None, 'ema_short': None,
                            'long_signal': None, 'short_signal': None
                        }
                
                    if id(coin) not in self.bots:
                        self.bots[id(coin)] = {}
                
                    if 'long' in self.bots[id(coin)]:
                        self.bots[id(coin)]['long'].stop()
                        time.sleep(0.3)
                        del self.bots[id(coin)]['long']
                
                    self.bots[id(coin)]['long'] = TradingBot(
                        self.api, coin,
                        lambda msg, pos_type, c=coin: self.add_log(c, pos_type, msg),
                        lambda c=coin: self.update_stats(c),
                        self.save_trade_to_excel,
                        bot_type='long',
                        app=self,
                        is_reconnect=True
                    )
                    self.bots[id(coin)]['long'].start()
                    count += 1
                
                    # 🔥 재연결 로그
                    self.add_log(coin, 'LONG', "=" * 40)
                    self.add_log(coin, 'LONG', "🔄 LONG 봇 재연결!")
                
                    if position and position['side'] == 'long':
                        roi = coin['roi']['long_current']
                        self.add_log(coin, 'LONG', f"📍 포지션 이어받음!")
                        self.add_log(coin, 'LONG', f"   진입가: ${fmt_px(position['entry_price'])}")
                        self.add_log(coin, 'LONG', f"   현재 ROI: {roi:+.2f}%")
                    else:
                        self.add_log(coin, 'LONG', "📭 포지션 없음 - 신호 대기")
                
                    # 🔥 코인별 통계 표시 (이어받기)
                    s = coin['stats']
                    self.add_log(coin, 'LONG', f"📊 [통계 이어받음]")
                    self.add_log(coin, 'LONG', f"   LONG: {s['long_count']}회 (익절 {s['long_win']} / 손절 {s['long_loss']})")
                    self.add_log(coin, 'LONG', f"   LONG 수익: ${s['long_profit']:+,.2f}")
                    self.add_log(coin, 'LONG', f"   SHORT: {s['short_count']}회 (익절 {s['short_win']} / 손절 {s['short_loss']})")
                    self.add_log(coin, 'LONG', f"   SHORT 수익: ${s['short_profit']:+,.2f}")
                    self.add_log(coin, 'LONG', f"📊 코인 총계: ${s['total_pnl']:+,.2f} | 수수료: ${s['total_fee']:.2f}")
                    self.add_log(coin, 'LONG', "=" * 40)
            
                # 🔥 SHORT 봇 시작
                if not coin['short_active']:
                    coin['short_active'] = True
                    if coin.get('short_paused'):    # ⏸️ 정지해 둔 방향 — 봇은 띄워 포지션은 관리, 새 진입은 안 함
                        coin['short_active'] = False
                        self.add_log(coin, 'SHORT', "⏸️ 정지 상태 유지 — 새 진입 안 함 (들고 있는 포지션은 관리). 다시 하려면 ▶️ 시작")
                
                    # 신호 초기화
                    if position and position['side'] == 'short':
                        coin['prev_signals'] = {
                            'ut_long': False, 'ut_short': True,
                            'ema_long': False, 'ema_short': True,
                            'long_signal': False, 'short_signal': True
                        }
                
                    if id(coin) not in self.bots:
                        self.bots[id(coin)] = {}
                
                    if 'short' in self.bots[id(coin)]:
                        self.bots[id(coin)]['short'].stop()
                        time.sleep(0.3)
                        del self.bots[id(coin)]['short']
                
                    self.bots[id(coin)]['short'] = TradingBot(
                        self.api, coin,
                        lambda msg, pos_type, c=coin: self.add_log(c, pos_type, msg),
                        lambda c=coin: self.update_stats(c),
                        self.save_trade_to_excel,
                        bot_type='short',
                        app=self,
                        is_reconnect=True
                    )
                    self.bots[id(coin)]['short'].start()
                    count += 1
                
                    # 🔥 재연결 로그
                    self.add_log(coin, 'SHORT', "=" * 40)
                    self.add_log(coin, 'SHORT', "🔄 SHORT 봇 재연결!")
                
                    if position and position['side'] == 'short':
                        roi = coin['roi']['short_current']
                        self.add_log(coin, 'SHORT', f"📍 포지션 이어받음!")
                        self.add_log(coin, 'SHORT', f"   진입가: ${fmt_px(position['entry_price'])}")
                        self.add_log(coin, 'SHORT', f"   현재 ROI: {roi:+.2f}%")
                    else:
                        self.add_log(coin, 'SHORT', "📭 포지션 없음 - 신호 대기")
                
                    # 🔥 코인별 통계 표시 (이어받기)
                    s = coin['stats']
                    self.add_log(coin, 'SHORT', f"📊 [통계 이어받음]")
                    self.add_log(coin, 'SHORT', f"   LONG: {s['long_count']}회 (익절 {s['long_win']} / 손절 {s['long_loss']})")
                    self.add_log(coin, 'SHORT', f"   LONG 수익: ${s['long_profit']:+,.2f}")
                    self.add_log(coin, 'SHORT', f"   SHORT: {s['short_count']}회 (익절 {s['short_win']} / 손절 {s['short_loss']})")
                    self.add_log(coin, 'SHORT', f"   SHORT 수익: ${s['short_profit']:+,.2f}")
                    self.add_log(coin, 'SHORT', f"📊 코인 총계: ${s['total_pnl']:+,.2f} | 수수료: ${s['total_fee']:.2f}")
                    self.add_log(coin, 'SHORT', "=" * 40)
            
                # API 부하 분산
                if i < len(self.coins):
                    time.sleep(0.3)
        
            # 결과 메시지
            msg = f"✅ {count}개 봇을 재연결했습니다!\n\n"
            if reconnected_positions:
                msg += f"📍 이어받은 포지션: {len(reconnected_positions)}개\n"
                for p in reconnected_positions[:5]:  # 최대 5개만 표시
                    msg += f"  • {p['symbol']} {p['side'].upper()}: {p['roi']:+.2f}%\n"
                if len(reconnected_positions) > 5:
                    msg += f"  ... 외 {len(reconnected_positions)-5}개\n"
            else:
                msg += "📭 이어받은 포지션 없음\n"
        
            msg += "\n💡 통계와 ROI가 유지됩니다!"
            # 🔥 실행 상태 저장 (자동 재연결용)
            self._save_running_state()
        
            self.root.after(0, lambda: CustomMessageBox.showinfo("전체 재연결", msg))
        finally:
            self._is_starting = False
    
    def stop_all(self):
        """전체 롱숏 종료 (정지 + 청산)"""
        prog_info = f"프로그램 #{self.program_number}: " if self.program_number else ""
        if CustomMessageBox.askyesno("⚠️ 전체 종료", 
            f"{prog_info}이 프로그램 코인의 롱과 숏을 종료하시겠습니까?\n\n"
            f"대상: 이 프로그램 코인 {len(self.coins)}개\n"
            f"   ({', '.join(c['symbol'].replace('/USDT', '') for c in self.coins)})\n"
            f"동작:\n"
            f"  1. 이 코인들의 봇 정지 (진입 차단) 🛑\n"
            f"  2. 이 코인들의 OKX 포지션 청산 🔥\n\n"
            f"✅ 다른 프로그램의 코인 포지션은 건드리지 않습니다.\n"
            f"※ 이 작업은 되돌릴 수 없습니다!"):
            
            # 🔥 스레드로 실행 (UI 프리즈 방지!)
            def _stop_all_thread():
                msg = self.stop_all_run()
                self.root.after(0, lambda: CustomMessageBox.showinfo("전체 종료", msg))

            # 🔥 스레드 시작 (daemon=True로 백그라운드 실행)
            threading.Thread(target=_stop_all_thread, daemon=True).start()
    
    def stop_all_run(self):
        """전체 롱숏 종료 본체 (확인 창 없이) — 이 프로그램 코인만 정지 + 청산. 결과 문구를 돌려준다.
        화면 버튼(확인 후)과 텔레그램 버튼(두 번 확인 후)이 같이 쓴다. 네트워크를 쓰므로 화면 스레드 밖에서 부를 것."""
        closed_count = 0
        stopped_count = 0
        
        # 🔥 1단계: 먼저 모든 봇 정지! (진입 차단)
        print("=" * 60)
        print("🛑 모든 봇 정지 중...")
        print("=" * 60)
        
        for coin in self.coins:
            if coin['long_active']:
                coin['long_active'] = False
                stopped_count += 1
            if coin['short_active']:
                coin['short_active'] = False
                stopped_count += 1
            
            # 봇 중지
            if id(coin) in self.bots:
                if 'long' in self.bots[id(coin)]:
                    self.bots[id(coin)]['long'].stop()
                if 'short' in self.bots[id(coin)]:
                    self.bots[id(coin)]['short'].stop()
            
            # 플래그 초기화
            coin['last_close_time'] = None
            coin['is_entering_long'] = False; coin['is_entering_short'] = False
            coin['is_closing'] = True  # 청산 중!
            coin['warned_position_exists'] = False
            coin['prev_signals'] = {
                'ut_long': None, 'ut_short': None,
                'ema_long': None, 'ema_short': None,
                'long_signal': None, 'short_signal': None
            }
            
            # 🔥 ROI 완전 초기화
            coin['roi']['long_entry'] = None
            coin['roi']['short_entry'] = None
            coin['roi']['long_current'] = 0
            coin['roi']['short_current'] = 0
            coin['roi']['long_max'] = 0
            coin['roi']['short_max'] = 0
            coin['roi']['long_min'] = 0
            coin['roi']['short_min'] = 0
            coin['restart_entry_long'] = None
            coin['restart_entry_short'] = None
            coin['entry_tp'] = None
            coin['tp_reached'] = False
            coin['target_usdt'] = 0  # 목표 USDT 초기화!                    
            # ROI UI 초기화 (메인 스레드에서!)
            if 'labels' in coin:
                for side in ['long', 'short']:
                    if f'{side}_current_roi' in coin['labels']:
                        try:
                            s = side
                            self._after_ui(lambda c=coin, s=s: (
                                c['labels'][f'{s}_current_roi'].config(text="현재: -", fg='#ffffff'),
                                c['labels'][f'{s}_max_roi'].config(text="최고: -"),
                                c['labels'][f'{s}_min_roi'].config(text="최저: -")
                            ))
                        except:
                            pass
        
        print(f"✅ {stopped_count}개 봇 정지 완료!")
        print("=" * 60)
        
        # 🔥 1초 대기 (봇 완전 정지)
        time.sleep(1)
        
        # 🔥 2단계: OKX 모든 포지션 청산
        print("=" * 60)
        print("🔥 이 프로그램 코인의 OKX 포지션 청산 시작... (다른 프로그램 코인은 그대로)")
        mine = {c['symbol'].replace('/', '') for c in self.coins}
        print("=" * 60)
        
        try:
            # OKX에서 모든 포지션 조회
            all_positions = self.api.positions_raw()
            
            if all_positions:
                for pos in all_positions:
                    pos_amt = float(pos['positionAmt'])
                    
                    # 이 프로그램 코인의 포지션만 청산 (같은 계정의 다른 프로그램 포지션까지 닫던 문제)
                    if pos_amt != 0 and pos['symbol'] not in mine:
                        print(f"   ⏭️ {pos['symbol']} — 이 프로그램 코인이 아니라 그대로 둡니다")
                        continue
                    if pos_amt != 0:
                        symbol = pos['symbol']  # BTCUSDT
                        symbol_display = symbol[:-4] + '/' + symbol[-4:]  # BTC/USDT
                        side = 'LONG' if pos_amt > 0 else 'SHORT'
                        pnl = float(pos['unRealizedProfit'])
                        
                        print(f"📍 발견: {symbol_display} {side} (수익: ${pnl:.2f})")

                        # 🔥 잔여 TP 주문 먼저 취소
                        try:
                            self.api.cancel_all_orders(symbol_display)
                        except Exception:
                            pass

                        # 🔥 청산 재시도 (최대 3번)
                        close_success = False
                        for attempt in range(3):
                            try:
                                # 청산 (symbol은 BTCUSDT 형식 그대로)
                                close_side = 'SELL' if pos_amt > 0 else 'BUY'
                                self.api.create_order(symbol_display, close_side, abs(pos_amt), reduce_only=True)
                                
                                close_success = True
                                closed_count += 1
                                print(f"✅ {symbol_display} {side} 청산 완료! (${pnl:+.2f})")
                                break
                                
                            except Exception as e:
                                print(f"❌ {symbol_display} {side} 청산 시도 {attempt+1}/3 실패: {e}")
                                if attempt < 2:
                                    time.sleep(1)
                        
                        if close_success:
                            
                            # GUI에 있는 코인이면 로그 추가
                            for coin in self.coins:
                                if coin['symbol'] == symbol_display:
                                    profit_sign = '+' if pnl >= 0 else ''
                                    self.add_log(coin, side, f"⏹️ 전체 종료 청산!")
                                    self.add_log(coin, side, f"   수익금: {profit_sign}${pnl:.2f}")
                                    
                                    # 통계 업데이트
                                    if side == 'LONG':
                                        coin['stats']['long_count'] += 1
                                        if pnl > 0:
                                            coin['stats']['long_win'] += 1
                                        else:
                                            coin['stats']['long_loss'] += 1
                                        coin['stats']['long_profit'] += pnl
                                        coin['stats']['total_pnl'] += pnl
                                    else:
                                        coin['stats']['short_count'] += 1
                                        if pnl > 0:
                                            coin['stats']['short_win'] += 1
                                        else:
                                            coin['stats']['short_loss'] += 1
                                        coin['stats']['short_profit'] += pnl
                                        coin['stats']['total_pnl'] += pnl
                                    
                                    self.update_stats(coin)
                                    break
                        else:
                            print(f"❌ {symbol_display} {side} 청산 실패! (3회 시도)")
                            
                        # 청산 간 짧은 대기
                        time.sleep(0.5)
                
                if closed_count == 0:
                    print("📭 청산할 포지션이 없습니다.")
                else:
                    print(f"✅ 총 {closed_count}개 포지션 청산 완료!")
            else:
                print("⚠️ 포지션 조회 실패")
                
        except Exception as e:
            print(f"❌ 전체 포지션 조회 오류: {e}")
        
        print("=" * 60)
        
        # 🔥 3단계: 재확인 (혹시 남은 포지션 체크)
        print("=" * 60)
        print("🔍 남은 포지션 재확인 중...")
        print("=" * 60)
        
        try:
            time.sleep(2)  # 2초 대기 후 재확인
            remaining_positions = self.api.positions_raw()
            
            if remaining_positions:
                remaining_count = 0
                for pos in remaining_positions:
                    if float(pos['positionAmt']) != 0 and pos['symbol'] in mine:
                        remaining_count += 1
                        symbol = pos['symbol']
                        print(f"⚠️ 남은 포지션: {symbol} (수량: {pos['positionAmt']})")
                
                if remaining_count > 0:
                    print(f"⚠️ {remaining_count}개 포지션이 남아있습니다!")
                    print("웹에서 수동으로 청산해주세요.")
                else:
                    print("✅ 모든 포지션 청산 확인!")
            else:
                print("✅ 모든 포지션 청산 확인!")
                
        except Exception as e:
            print(f"❌ 재확인 오류: {e}")
        
        print("=" * 60)
        
        # 🔥 실행 상태 삭제 (다음 시작 시 새로 시작)
        self._clear_running_state()
        
        return (f"✅ 전체 종료 완료!\n\n"
                f"청산: {closed_count}개\n"
                f"정지: {stopped_count}개 봇\n\n"
                f"📊 통계: 메모리 초기화됨\n"
                f"📝 거래 기록: {TRADE_HISTORY_FILE}")

    def init_trade_history_excel(self):
        """엑셀 거래 기록 파일 초기화 - 코인별 시트 10개"""
        if not OPENPYXL_AVAILABLE:
            print("⚠️ openpyxl 미설치 - 엑셀 저장 불가")
            return
        
        try:
            # 헤더 설정
            headers = [
                '년도', '월', '일', '시간', '분', '코인', '포지션',
                '진입금액', '레버리지', 'TP%', 'SL%', 'ROI%',
                '수익(USDT)', '손실(USDT)', '진입수수료', '청산수수료',
                '총수수료', '순수익', '거래유형', '펀딩비'
            ]
            
            # 코인 시트 목록 (10개)
            coin_sheets = [c['symbol'].replace('/USDT', '').replace('USDT', '')
                           for c in getattr(self, 'coins', [])] or \
                          ['BTC', 'ETH', 'BNB', 'SOL', 'XRP', 'ADA', 'DOGE', 'TRX', 'SUI', 'LINK']
            
            if os.path.exists(TRADE_HISTORY_FILE):
                # 기존 파일이 있으면 시트만 추가
                try:
                    wb = load_workbook(TRADE_HISTORY_FILE)
                    sheets_added = False
                    for sheet_name in coin_sheets:
                        if sheet_name not in wb.sheetnames:
                            ws = wb.create_sheet(title=sheet_name)
                            # 헤더 추가
                            header_font = Font(bold=True, color='FFFFFF')
                            header_fill = PatternFill(start_color='4472C4', end_color='4472C4', fill_type='solid')
                            for col, header in enumerate(headers, 1):
                                cell = ws.cell(row=1, column=col, value=header)
                                cell.font = header_font
                                cell.fill = header_fill
                                cell.alignment = Alignment(horizontal='center')
                            sheets_added = True
                    
                    if sheets_added:
                        wb.save(TRADE_HISTORY_FILE)
                        print(f"📝 기존 파일에 시트 추가됨: {os.path.abspath(TRADE_HISTORY_FILE)}")
                    else:
                        print(f"📝 기존 거래 기록 파일 사용: {os.path.abspath(TRADE_HISTORY_FILE)}")
                    wb.close()
                except Exception as e:
                    print(f"⚠️ 기존 파일 열기 실패, 새로 생성: {e}")
                    # 새로 생성
                    pass
                else:
                    return
            
            # 새 워크북 생성
            wb = Workbook()
            
            # 기본 시트 제거
            default_sheet = wb.active
            
            # 코인별 시트 생성
            header_font = Font(bold=True, color='FFFFFF')
            header_fill = PatternFill(start_color='4472C4', end_color='4472C4', fill_type='solid')
            
            for i, sheet_name in enumerate(coin_sheets):
                if i == 0:
                    ws = default_sheet
                    ws.title = sheet_name
                else:
                    ws = wb.create_sheet(title=sheet_name)
                
                # 헤더 추가
                for col, header in enumerate(headers, 1):
                    cell = ws.cell(row=1, column=col, value=header)
                    cell.font = header_font
                    cell.fill = header_fill
                    cell.alignment = Alignment(horizontal='center')
                
                # 열 너비 조정
                ws.column_dimensions['F'].width = 12  # 코인
                ws.column_dimensions['G'].width = 10  # 포지션
                ws.column_dimensions['S'].width = 10  # 거래유형
            
            wb.save(TRADE_HISTORY_FILE)
            wb.close()
            print(f"✅ 거래 기록 파일 생성 (코인별 시트 {len(coin_sheets)}개): {os.path.abspath(TRADE_HISTORY_FILE)}")
            
        except Exception as e:
            print(f"❌ 엑셀 파일 초기화 실패: {e}")
    
    # ==================== 📒 OKX 거래내역 시트 ====================
    BINANCE_SHEET = 'OKX 거래내역'
    BINANCE_HEADERS = ['시간', '심볼', '방향', '가격', '수량', '체결금액(USDT)',
                       '수수료', '수수료 자산', '역할', '실현 손익', '주문번호', '체결번호']

    # ==================== 📊 통계 = OKX 기록 ====================
    # 예전엔 통계를 이 컴퓨터의 bot_stats.json 에만 더해 나가서
    #   · 다른 컴퓨터에서 켜면 0부터 다시 시작하고
    #   · 진입 수수료가 두 번 빠지는 등 OKX 숫자와 어긋났다.
    # 이제는 기준일 이후 OKX 체결·펀딩 기록을 읽어 매번 다시 계산한다.
    # → 어느 컴퓨터에서 켜도, 몇 번 껐다 켜도 같은 숫자가 나온다.
    STATS_SYNC_EVERY = 120      # 초 — 전체 코인 다시 맞춤 (진입·청산한 코인은 그 즉시 따로)
    STATS_FUNDING_EVERY = 600   # 초 — 펀딩은 8시간마다라 10분에 한 번이면 충분

    def _stats_start_ms(self):
        """통계 기준 시각(ms). 설정 > 저장된 값(bot_stats.json) > 지금 순서.

        파일을 다 지우고 켜면 '지금부터' 새로 시작 (초기화).
        """
        now = int(time.time() * 1000)
        oldest = now - 179 * 86400 * 1000   # OKX는 체결 기록을 6개월까지만 준다
        ms = None
        if STATS_START_DATE:
            for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
                try:
                    ms = int(datetime.strptime(STATS_START_DATE.strip(), fmt).timestamp() * 1000)
                    break
                except ValueError:
                    continue
            else:
                print(f"⚠️ STATS_START_DATE='{STATS_START_DATE}' 형식 오류 (예: 2026-09-01 또는 2026-09-28 22:30) → 무시")
        if ms is None:
            ms = getattr(self, '_saved_stats_start_ms', None)
        if ms is None:
            ms = now
            print("📊 저장된 통계가 없어 지금부터 새로 셉니다 (다른 컴퓨터에서 이어 보려면 bot_stats.json 을 복사하세요)")
        if ms < oldest:
            print("⚠️ 통계 기준일이 6개월보다 오래됨 → OKX가 주는 6개월치부터 계산")
            ms = oldest
        return int(ms)

    def _wake_stats_sync(self, coin=None):
        ev = getattr(self, '_stats_wake', None)
        if ev is not None:
            if coin is not None:
                self._stats_dirty.add(coin['symbol'])
            ev.set()

    def start_stats_sync(self):
        self._stats_wake = threading.Event()
        self._stats_state = None          # 첫 계산 때 만든다
        self._stats_ok = False
        self._stats_dirty = set()

        def loop():
            time.sleep(5)
            only = None
            while True:
                try:
                    self.sync_stats_from_binance(only)
                except Exception as e:
                    print(f"[📊 통계 동기화 오류] {e}")
                # 첫 계산이 아직 안 끝났으면(조회 실패) 20초 뒤 다시, 끝났으면 2분마다
                woke = self._stats_wake.wait(self.STATS_SYNC_EVERY if self._stats_ok else 20)
                self._stats_wake.clear()
                only = None
                if woke:
                    time.sleep(3)          # 체결 기록이 OKX에 올라올 시간
                    self._stats_wake.clear()
                    only = set(self._stats_dirty)
                    self._stats_dirty.clear()
                    if not only or not self._stats_ok:
                        only = None        # 어떤 코인인지 모르면 / 첫 계산 전이면 전체
        threading.Thread(target=loop, daemon=True).start()

    def _fetch_new_fills(self, sym, st, now_ms):
        """sym 의 새 체결만 가져온다. 실패 시 None (다음에 다시)."""
        got = []
        if st['last_id'] is None:
            # 아직 체결을 못 찾은 코인 → 7일 창으로 기준일부터 훑는다
            t = st['scanned_to']
            first = None
            while t < now_ms:
                end = min(t + 7 * 86400 * 1000 - 1, now_ms)
                rows = self.api.get_user_trades(sym, start_ms=t, end_ms=end)
                if rows is None:
                    return None
                time.sleep(0.15)           # 한꺼번에 몰리지 않게
                if rows:
                    first = int(rows[0]['id'])
                    break
                t = end + 1
            if first is None:
                st['scanned_to'] = now_ms - 60 * 1000   # 1분 겹쳐서 다음에 이어 본다
                return []
            frm = first
        else:
            frm = st['last_id'] + 1
        while True:
            rows = self.api.get_user_trades(sym, from_id=frm)
            if rows is None:
                return None
            got += rows
            if len(rows) < 1000:
                break
            frm = int(rows[-1]['id']) + 1
            time.sleep(0.15)
        seen = st['last_id'] if st['last_id'] is not None else -1
        return [t for t in got if int(t['id']) > seen and int(t['time']) >= st['start_ms']]

    def _fill_fee_usdt(self, t):
        fee = abs(float(t.get('commission', 0) or 0))
        asset = t.get('commissionAsset', 'USDT')
        if asset in ('USDT', 'USDC', 'FDUSD'):
            return fee
        px = self.api.asset_usdt_price(asset)
        return fee * px if px else 0.0

    @staticmethod
    def _apply_fills(st, fills, fee_of):
        """체결을 시간순으로 따라가며 '진입→청산' 한 바퀴씩 묶는다.

        st['trips']  : 끝난 거래 [{side, net, fee, order, 시간·수량·가격}]  (net = 실현손익 − 수수료)
        st['open'][k]: 아직 안 끝난 포지션 {qty, fee, pnl, side, ...}
        """
        eps = 1e-9

        def _new_open(side, sq, fee, rp, t, px):
            return {'qty': sq, 'fee': fee, 'pnl': rp, 'side': side, 'open_t': int(t['time']),
                    'oq': abs(sq), 'onot': abs(sq) * px, 'cq': 0.0, 'cnot': 0.0}

        def _finish(cur, t):
            st['trips'].append({
                'side': cur['side'], 'net': cur['pnl'] - cur['fee'], 'fee': cur['fee'], 'rp': cur['pnl'],
                'order': t['orderId'], 'open_t': cur['open_t'], 'close_t': int(t['time']),
                'qty': cur['oq'], 'entry_px': cur['onot'] / cur['oq'] if cur['oq'] else 0.0,
                'exit_px': cur['cnot'] / cur['cq'] if cur['cq'] else 0.0})

        for t in fills:
            q = float(t['qty'])
            px = float(t.get('price', 0) or 0)
            sq = q if t['side'] == 'BUY' else -q
            fee = fee_of(t)
            rp = float(t.get('realizedPnl', 0) or 0)
            ps = t.get('positionSide') or 'BOTH'
            k = ps if ps in ('LONG', 'SHORT') else 'BOTH'
            cur = st['open'].get(k)
            st['last_id'] = int(t['id'])
            if cur is None or abs(cur['qty']) < eps:
                if rp != 0:
                    # 기준일 전에 잡은 포지션을 청산한 체결 → 청산 건만 거래로 센다
                    side = 'LONG' if t['side'] == 'SELL' else 'SHORT'
                    if k in ('LONG', 'SHORT'):
                        side = k
                    last = st['trips'][-1] if st['trips'] else None
                    if last and last.get('orphan') and last['order'] == t['orderId']:
                        last['net'] += rp - fee; last['fee'] += fee; last['rp'] += rp
                        last['cnot'] += q * px; last['qty'] += q
                        last['exit_px'] = last['cnot'] / last['qty']
                        last['close_t'] = int(t['time'])
                    else:
                        st['trips'].append({'side': side, 'net': rp - fee, 'fee': fee, 'rp': rp,
                                            'order': t['orderId'], 'orphan': True, 'open_t': None,
                                            'close_t': int(t['time']), 'qty': q, 'cnot': q * px,
                                            'exit_px': px, 'entry_px': None})
                    continue
                side = k if k in ('LONG', 'SHORT') else ('LONG' if sq > 0 else 'SHORT')
                st['open'][k] = _new_open(side, sq, fee, rp, t, px)
                continue
            if (cur['qty'] > 0) == (sq > 0):          # 물타기/추가 진입
                cur['qty'] += sq; cur['fee'] += fee; cur['pnl'] += rp
                cur['oq'] += q; cur['onot'] += q * px
                continue
            if abs(sq) <= abs(cur['qty']) + eps:      # 일부/전부 청산
                cur['qty'] += sq; cur['fee'] += fee; cur['pnl'] += rp
                cur['cq'] += q; cur['cnot'] += q * px
                if abs(cur['qty']) <= eps * max(1.0, q):
                    _finish(cur, t)
                    st['open'][k] = None
                continue
            # 한 주문으로 청산 + 반대 진입 (뒤집기) → 수수료를 수량 비율로 나눈다
            close_q = abs(cur['qty'])
            close_part = close_q / abs(sq)
            cur['fee'] += fee * close_part; cur['pnl'] += rp
            cur['cq'] += close_q; cur['cnot'] += close_q * px
            _finish(cur, t)
            rest = sq + cur['qty']
            st['open'][k] = _new_open('LONG' if rest > 0 else 'SHORT', rest, fee * (1 - close_part), 0.0, t, px)

    def _warn_unmanaged_positions(self):
        """어느 프로그램의 코인 목록에도 없는 포지션 = 봇이 관리 안 함 (익절 주문도 없음) → 알려준다"""
        if time.time() - self.__dict__.get('_unmanaged_at', 0) < 600:   # 10분마다
            return
        self._unmanaged_at = time.time()
        positions = self.api.positions_raw(quiet=True)
        if not positions:
            return
        known = {c['symbol'].replace('/', '') for n, lst in PROGRAM_COINS.items()
                 if n in PROGRAMS_IN_USE for c in lst}
        known |= {c['symbol'].replace('/', '') for c in self.coins}
        warned = self.__dict__.setdefault('_unmanaged_warned', {})
        for p in positions:
            try:
                amt = float(p.get('positionAmt', 0))
            except (TypeError, ValueError):
                continue
            sym = p.get('symbol', '')
            if amt and sym not in known and time.time() - warned.get(sym, 0) > 3600:
                warned[sym] = time.time()
                print(f"⚠️ {sym} 포지션({amt:+g}개)은 어느 봇도 관리하지 않습니다 — 익절 주문도 없어요. "
                      f"OKX에서 직접 정리하세요.")

    def _report_big_trades(self, S):
        """손익이 큰 거래는 콘솔에 자세히 (시간·수량·가격). 강제청산 같은 일을 바로 알아보게."""
        seen = self.__dict__.setdefault('_big_reported', set())
        margin = {c['symbol'].replace('/', ''): float(c.get('amount', 50) or 50) for c in self.coins}
        fmt_t = lambda ms: datetime.fromtimestamp(ms / 1000).strftime('%m-%d %H:%M') if ms else '?'
        for sym, st in S['syms'].items():
            m = margin.get(sym, 50.0)
            for tr in st['trips']:
                key = (sym, tr['order'], tr['close_t'])
                if key in seen or abs(tr['net']) < max(10.0, 0.3 * m):
                    continue
                seen.add(key)
                qty, exit_px = tr['qty'], tr['exit_px']
                entry = tr.get('entry_px')
                if entry is None and qty:        # 기준일 전 진입 → 실현손익으로 진입가 역산
                    entry = exit_px - tr['rp'] / qty if tr['side'] == 'LONG' else exit_px + tr['rp'] / qty
                move = ((exit_px - entry) / entry * 100 * (1 if tr['side'] == 'LONG' else -1)) if entry else 0
                tag = '이익' if tr['net'] > 0 else '손실'
                print(f"🔎 {sym[:-4]}/USDT {tr['side']} 큰 {tag} ${tr['net']:+.2f} | "
                      f"진입 {fmt_t(tr['open_t']) if tr['open_t'] else '기준일 전'} ~{fmt_px(entry)} → "
                      f"청산 {fmt_t(tr['close_t'])} {fmt_px(exit_px)} | {qty:g}개 | 가격이 {'유리하게' if move >= 0 else '불리하게'} {abs(move):.1f}% | "
                      f"실현손익 {tr['rp']:+.2f} 수수료 {tr['fee']:.2f}")
                if tr['net'] < 0 and abs(tr['net']) >= 0.9 * m:
                    print(f"   → 증거금({m:.0f} USDT)을 거의 다 잃음 = 강제청산으로 보입니다 "
                          f"(OKX 주문 내역에서 '강제청산/Liquidation' 확인)")

    @staticmethod
    def _compose_stats(st, funding):
        """끝난 거래 + 열린 포지션 수수료 + 펀딩비 → 화면용 통계"""
        out = {'long_count': 0, 'short_count': 0, 'long_win': 0, 'short_win': 0,
               'long_loss': 0, 'short_loss': 0, 'long_profit': 0.0, 'short_profit': 0.0,
               'long_fee': 0.0, 'short_fee': 0.0}
        for tr in st['trips']:
            sd = tr['side'].lower()
            out[f'{sd}_count'] += 1
            out[f'{sd}_win' if tr['net'] > 0 else f'{sd}_loss'] += 1
            out[f'{sd}_profit'] += tr['net']
            out[f'{sd}_fee'] += tr['fee']
        open_net = 0.0
        out['open_count'], out['open_fee'] = 0, 0.0
        for cur in st['open'].values():
            if cur and abs(cur['qty']) > 1e-12:
                out[f"{cur['side'].lower()}_fee"] += cur['fee']   # 진입 수수료는 이미 냈다
                open_net += cur['pnl'] - cur['fee']
                out['open_count'] += 1
                out['open_fee'] += cur['fee']
        out['total_fee'] = out['long_fee'] + out['short_fee']
        out['funding_total'] = funding
        out['total_pnl'] = out['long_profit'] + out['short_profit'] + open_net + funding
        return out

    def sync_stats_from_binance(self, only=None):
        """기준일 이후 OKX 기록으로 코인 통계를 다시 맞춘다 (only=코인 심볼 모음이면 그것만)."""
        if not getattr(self, 'api', None) or not self.coins:
            return
        now = int(time.time() * 1000)
        if self._stats_state is None:
            start = self._stats_start_ms()
            self._saved_stats_start_ms = start
            try:
                self.save_stats()          # 시작 시각을 바로 파일에 남긴다
            except Exception:
                pass
            self._stats_state = {'start_ms': start, 'syms': {},
                                 'fund_ids': set(), 'fund': {}, 'fund_from': start, 'fund_at': 0}
        S = self._stats_state
        first_time = not self._stats_ok
        ok_all = True

        targets = [c for c in list(self.coins) if only is None or c['symbol'] in only]
        failed = []
        for coin in targets:
            sym = coin['symbol'].replace('/', '')
            st = S['syms'].get(sym)
            if st is None:
                st = S['syms'][sym] = {'start_ms': S['start_ms'], 'last_id': None,
                                       'scanned_to': S['start_ms'], 'trips': [], 'open': {}}
            fills = self._fetch_new_fills(sym, st, now)
            if fills is None:
                ok_all = False
                failed.append(sym)
                continue
            if fills:
                self._apply_fills(st, fills, self._fill_fee_usdt)

        # 펀딩비: 계좌 전체 기록 한 번에 받아서 내 코인 것만 (10분에 한 번)
        rows = []
        if time.time() - S['fund_at'] >= self.STATS_FUNDING_EVERY:
            rows = self.api.get_income_all('FUNDING_FEE', S['fund_from'])
            if rows is not None:
                S['fund_at'] = time.time()
        if rows is None:
            ok_all = False
            failed.append('펀딩비 기록')
        else:
            for r in rows:
                tid = r.get('tranId')
                if tid in S['fund_ids']:
                    continue
                S['fund_ids'].add(tid)
                S['fund'][r.get('symbol', '')] = S['fund'].get(r.get('symbol', ''), 0.0) + float(r['income'])
                S['fund_from'] = max(S['fund_from'], int(r['time']))

        if failed:
            err = (self.api.last_order_error() or {}) if hasattr(self.api, 'last_order_error') else {}
            print(f"[📊 통계] OKX 기록 조회 실패: {', '.join(failed)}"
                  + (f" — {err.get('msg')} (코드 {err.get('code')})" if err.get('msg') else '')
                  + " → 잠시 뒤 다시 시도")
        if not ok_all and first_time:
            # 첫 계산이 덜 끝났으면 화면을 바꾸지 않는다 (반쪽 숫자 방지).
            # 단, 같은 코인이 계속 실패해 화면이 0 에 머무르지 않게 3번째부터는 받은 것만이라도 표시
            self._stats_first_fails = getattr(self, '_stats_first_fails', 0) + 1
            if self._stats_first_fails < 3:
                return
            print(f"[📊 통계] 일부 기록을 계속 못 받아서({', '.join(failed)}) 받은 것만 먼저 표시합니다 "
                  f"— 못 받은 코인은 받아지는 대로 채워집니다")

        for coin in (list(self.coins) if (first_time or rows) else targets):   # 새 펀딩이 있으면 전체
            sym = coin['symbol'].replace('/', '')
            st = S['syms'].get(sym)
            if st is None:
                continue
            new = self._compose_stats(st, S['fund'].get(sym, 0.0))
            coin.setdefault('stats', {}).update(new)
            self._refresh_stats_ui(coin)

        try:
            self._report_big_trades(S)
        except Exception as e:
            print(f"[🔎 큰 거래 보고 오류] {e}")
        try:
            self._warn_unmanaged_positions()
        except Exception as e:
            print(f"[⚠️ 포지션 점검 오류] {e}")

        if first_time and ok_all:
            self._stats_ok = True
            since = datetime.fromtimestamp(S['start_ms'] / 1000).strftime('%Y-%m-%d %H:%M')
            tot = sum(c['stats'].get('total_pnl', 0) for c in self.coins)
            fee = sum(c['stats'].get('total_fee', 0) for c in self.coins)
            fund = sum(c['stats'].get('funding_total', 0) for c in self.coins)
            print(f"📊 통계를 OKX 기록으로 맞췄습니다 (기준일 {since}부터) — "
                  f"순수익 ${tot:+.2f} | 수수료 -${fee:.2f} | 펀딩 ${fund:+.2f}")
            self.save_stats()

    @staticmethod
    def min_entry_usdt(units, price, leverage):
        """이 코인에 진입할 수 있는 최소 진입금(증거금, USDT).
        OKX 규칙: 수량 ≥ 최소 수량, 수량은 단위의 배수, 주문금액(수량×가격) ≥ 최소 주문금액"""
        from decimal import Decimal, ROUND_CEILING
        step = Decimal(str(units['step']))
        need = max(Decimal(str(units['min'])),
                   (Decimal(str(units['notional'])) / Decimal(str(price)) / step)
                   .to_integral_value(rounding=ROUND_CEILING) * step)
        # 가격이 조금 움직여도 되게 2% 여유
        return float(need) * price / leverage * 1.02

    def check_coin_units(self):
        """📏 켤 때 코인마다 'OKX 주문 단위'와 실제 주문 수량을 한 번 보여준다.

        수량 소수점은 코드에 적어두지 않고 OKX 거래소 정보(stepSize)를 그대로 쓴다.
        여기서 ❌/⚠️ 가 뜨면 그 코인은 진입이 안 되거나 금액이 크게 달라진다.
        """
        time.sleep(2)
        lines, bad, unknown = [], 0, 0
        for coin in list(self.coins):
            sym = coin['symbol']
            try:
                u = self.api.qty_units(sym)
                df = self.api.get_klines(sym, coin.get('timeframe', '1h'), limit=2)
                price = float(df['close'].iloc[-1]) if df is not None and len(df) else None
            except Exception as e:
                lines.append(f"   {sym:<10} 확인 실패: {e}")
                bad += 1
                continue
            target = coin['amount'] * coin['leverage']
            head = f"   {sym:<10} 단위 {u['step']:<6} 최소 {u['min']:<6} 호가 {u['tick']:<8}"
            if not price:
                unknown += 1
                lines.append(head + " 가격 조회 실패"
                             + (" (거래소 정보도 못 받아 예비값)" if u['src'] != '거래소' else ""))
                continue
            qs, q = self.api.round_qty(sym, target / price)
            real = q * price
            min_in = self.min_entry_usdt(u, price, coin['leverage'])
            self.__dict__.setdefault('_min_entry', {})[sym] = min_in
            mark = '✅'
            note = ''
            if q < float(u['min']) or q <= 0:
                mark, note = '❌', ' ← 최소 수량보다 작음: 진입 불가 (진입금을 늘리세요)'
            elif real < u['notional']:
                mark, note = '❌', f" ← 최소 주문금액 {u['notional']:.0f} USDT 미만: 진입 불가"
            elif real < target * 0.8:
                mark, note = '⚠️', ' ← 단위가 커서 목표 금액보다 20% 넘게 작게 들어감'
            if u['src'] != '거래소':
                note += ' (거래소 정보 못 받아 예비값 사용)'
            if mark != '✅':
                bad += 1
            lines.append(f"{head} → {qs}개 = {real:,.1f} USDT {mark} | 최소 진입금 {min_in:,.1f}{note}")
        print("=" * 60)
        print(f"📏 주문 수량 소수점 점검 (진입금 × 레버리지 기준, 프로그램 #{PROGRAM_NUMBER})")
        for l in lines:
            print(l)
        mins = self.__dict__.get('_min_entry') or {}
        if mins:
            top = max(mins, key=mins.get)
            lev = self.coins[0].get('leverage', 3) if self.coins else 3
            print(f"   💡 모든 코인이 진입되려면 코인당 진입금 최소 {mins[top]:,.1f} USDT "
                  f"({lev}배 기준, 가장 비싼 코인: {top})")
        if bad:
            print(f"   ⚠️ 확인 필요 {bad}개")
        elif unknown:
            print(f"   ⚠️ 가격을 못 받아 {unknown}개는 수량 확인 못 함 (인터넷 확인 — 주문 땐 다시 계산)")
        else:
            print("   모두 정상 ✅")
        print("=" * 60)

    def start_binance_sync(self):
        """OKX 체결 기록을 엑셀에 그대로 옮겨 적는 작업을 5분마다 돌린다."""
        if not OPENPYXL_AVAILABLE:
            return
        self._bn_last_id = self._load_binance_last_ids()

        def loop():
            time.sleep(10)  # 프로그램이 다 뜬 뒤 시작
            while True:
                try:
                    self.sync_binance_trades()
                except Exception as e:
                    print(f"[📒 거래내역 동기화 오류] {e}")
                time.sleep(300)
        threading.Thread(target=loop, daemon=True).start()

    def _load_binance_last_ids(self):
        """엑셀에 이미 적힌 체결번호 중 심볼별 최댓값 (다음엔 그 뒤부터만 가져온다)."""
        last = {}
        if not os.path.exists(TRADE_HISTORY_FILE):
            return last
        try:
            with EXCEL_LOCK:
                wb = load_workbook(TRADE_HISTORY_FILE, read_only=True)
                if self.BINANCE_SHEET in wb.sheetnames:
                    ws = wb[self.BINANCE_SHEET]
                    for row in ws.iter_rows(min_row=2, values_only=True):
                        if not row or row[1] is None or row[11] is None:
                            continue
                        sym, tid = str(row[1]), int(row[11])
                        last[sym] = max(last.get(sym, 0), tid)
                wb.close()
        except Exception as e:
            print(f"[📒 기존 거래내역 읽기 실패] {e}")
        return last

    def sync_binance_trades(self, symbols=None):
        """OKX '거래 내역'을 엑셀 'OKX 거래내역' 시트에 그대로 옮긴다.

        - 값은 OKX가 준 원본 그대로 (봇이 계산한 값 아님)
        - OKX 화면처럼 최신 체결이 맨 위
        - 체결번호로 중복 없이 이어 적는다 (처음엔 최근 7일치)
        """
        if not OPENPYXL_AVAILABLE:
            return
        if not hasattr(self, '_bn_last_id'):
            self._bn_last_id = self._load_binance_last_ids()
        if symbols is None:
            symbols = [c['symbol'] for c in self.coins]

        new_rows = []
        for sym in symbols:
            s = sym.replace('/', '')
            last = self._bn_last_id.get(s)
            got = []
            try:
                if last is None:
                    batch = self.api.get_user_trades(s, start_ms=int(time.time() * 1000) - 7 * 86400 * 1000)
                    got = batch or []
                else:
                    frm = last + 1
                    while True:
                        batch = self.api.get_user_trades(s, from_id=frm)
                        if not batch:
                            break
                        got += batch
                        if len(batch) < 1000:
                            break
                        frm = int(batch[-1]['id']) + 1
            except Exception as e:
                print(f"[📒 {s} 체결 조회 실패] {e}")
                continue
            if last is not None:
                got = [t for t in got if int(t['id']) > last]
            new_rows += got

        if not new_rows:
            return 0

        def row_of(t):
            return [
                datetime.fromtimestamp(int(t['time']) / 1000).strftime('%Y-%m-%d %H:%M:%S'),
                t['symbol'],
                '매수' if t['side'] == 'BUY' else '매도',
                float(t['price']),
                float(t['qty']),
                float(t.get('quoteQty', 0) or 0),
                abs(float(t.get('commission', 0) or 0)),
                t.get('commissionAsset', 'USDT'),
                '메이커' if t.get('maker') else '테이커',
                float(t.get('realizedPnl', 0) or 0),
                int(t['orderId']),
                int(t['id']),
            ]

        try:
            with EXCEL_LOCK:
                # 다른 동기화가 먼저 적었을 수 있으니 잠금 안에서 한 번 더 거른다 (중복 방지)
                new_rows = [t for t in new_rows
                            if int(t['id']) > self._bn_last_id.get(t['symbol'], -1)]
                if not new_rows:
                    return 0
                new_rows.sort(key=lambda t: (int(t['time']), int(t['id'])), reverse=True)  # 최신이 위
                wb = load_workbook(TRADE_HISTORY_FILE) if os.path.exists(TRADE_HISTORY_FILE) else Workbook()
                if self.BINANCE_SHEET in wb.sheetnames:
                    ws = wb[self.BINANCE_SHEET]
                else:
                    ws = wb.create_sheet(title=self.BINANCE_SHEET, index=0)
                    hf = Font(bold=True, color='FFFFFF')
                    fill = PatternFill(start_color='F0B90B', end_color='F0B90B', fill_type='solid')
                    for col, h in enumerate(self.BINANCE_HEADERS, 1):
                        c = ws.cell(row=1, column=col, value=h)
                        c.font = hf; c.fill = fill; c.alignment = Alignment(horizontal='center')
                    for col, w in zip('ABCDEFGHIJKL', (20, 12, 7, 12, 12, 15, 12, 10, 8, 12, 14, 12)):
                        ws.column_dimensions[col].width = w
                    ws.freeze_panes = 'A2'
                ws.insert_rows(2, amount=len(new_rows))
                for r, t in enumerate(new_rows, 2):
                    for c, v in enumerate(row_of(t), 1):
                        ws.cell(row=r, column=c, value=v)
                wb.save(TRADE_HISTORY_FILE)
                wb.close()
                for t in new_rows:
                    k = t['symbol']
                    self._bn_last_id[k] = max(self._bn_last_id.get(k, -1), int(t['id']))
        except PermissionError:
            print("[📒 거래내역] 엑셀 파일이 열려 있어 이번엔 건너뜀 (5분 뒤 다시 시도)")
            return 0
        except Exception as e:
            print(f"[📒 거래내역 저장 실패] {e}")
            return 0

        print(f"[📒 거래내역] OKX 체결 {len(new_rows)}건 엑셀에 추가")
        return len(new_rows)

    def save_trade_to_excel(self, coin, position_type, entry_amount, leverage,
                           tp_pct, sl_pct, roi_pct, profit_usdt, loss_usdt,
                           entry_fee, close_fee, total_fee, net_profit, trade_type, funding=None):
        """거래 기록을 엑셀에 저장 - 코인별 시트 + 파일 잠금 처리
        funding: 이 포지션을 들고 있는 동안 낸(−)/받은(+) 펀딩비 (순수익에 이미 포함). 모르면 빈칸"""
        if not OPENPYXL_AVAILABLE:
            return
        
        # 🔥 코인 심볼에서 시트명 추출 (BTC/USDT → BTC)
        symbol = coin['symbol'].replace('/USDT', '').replace('USDT', '')
        
        # 현재 시간
        now = datetime.now()
        
        # 새 행 데이터
        row_data = [
            now.year,
            now.month,
            now.day,
            now.hour,
            now.minute,
            coin['symbol'],
            position_type,
            entry_amount,
            leverage,
            tp_pct if tp_pct else 0,
            sl_pct if sl_pct else 0,
            round(roi_pct, 2),
            round(profit_usdt, 2) if profit_usdt > 0 else 0,
            round(loss_usdt, 2) if loss_usdt > 0 else 0,
            round(entry_fee, 4),
            round(close_fee, 4),
            round(total_fee, 4),
            round(net_profit, 2),
            trade_type,
            round(funding, 4) if funding is not None else None,
        ]
        
        # 🔥 파일 잠금 대비 - 최대 3회 재시도
        for attempt in range(3):
            try:
                with EXCEL_LOCK:
                    wb = load_workbook(TRADE_HISTORY_FILE)
                
                    # 🔥 코인별 시트 찾기 또는 생성
                    if symbol in wb.sheetnames:
                        ws = wb[symbol]
                    else:
                        # 시트가 없으면 생성
                        ws = wb.create_sheet(title=symbol)
                        # 헤더 추가
                        headers = [
                            '년도', '월', '일', '시간', '분', '코인', '포지션',
                            '진입금액', '레버리지', 'TP%', 'SL%', 'ROI%',
                            '수익(USDT)', '손실(USDT)', '진입수수료', '청산수수료',
                            '총수수료', '순수익', '거래유형', '펀딩비'
                        ]
                        header_font = Font(bold=True, color='FFFFFF')
                        header_fill = PatternFill(start_color='4472C4', end_color='4472C4', fill_type='solid')
                        for col, header in enumerate(headers, 1):
                            cell = ws.cell(row=1, column=col, value=header)
                            cell.font = header_font
                            cell.fill = header_fill
                            cell.alignment = Alignment(horizontal='center')
                
                    # 예전 파일은 '펀딩비' 칸이 없으니 맨 끝(20번째)에 제목만 붙인다 (기존 기록은 그대로)
                    if ws.cell(row=1, column=20).value != '펀딩비':
                        hc = ws.cell(row=1, column=20, value='펀딩비')
                        hc.font = Font(bold=True, color='FFFFFF')
                        hc.fill = PatternFill(start_color='4472C4', end_color='4472C4', fill_type='solid')
                        hc.alignment = Alignment(horizontal='center')
                    ws.append(row_data)
                    wb.save(TRADE_HISTORY_FILE)
                    wb.close()
                
                    print(f"📝 거래 기록 저장 [{symbol}]: {position_type} {trade_type} - 순수익 ${net_profit:.2f}")
                # 📒 청산 직후 OKX 거래내역 시트도 바로 갱신
                threading.Thread(target=self.sync_binance_trades, args=([coin['symbol']],),
                                 daemon=True).start()
                return  # 성공 시 종료
                
            except PermissionError:
                # 🔥 파일이 열려있는 경우
                print(f"⚠️ 엑셀 파일 잠김 (시도 {attempt+1}/3) - 2초 후 재시도...")
                time.sleep(2)
            except Exception as e:
                print(f"❌ 엑셀 저장 실패: {e}")
                return
        
        # 3회 실패 시 CSV로 백업 저장
        try:
            backup_file = f"trade_backup{_FILE_SUFFIX}_{now.strftime('%Y%m%d')}.csv"
            import csv
            with open(backup_file, 'a', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(row_data)
            print(f"📝 CSV 백업 저장: {backup_file}")
        except Exception as e:
            print(f"❌ CSV 백업도 실패: {e}")
    
    def _start_telegram(self):
        try:
            cfg = importlib.import_module('1_config')
            tokens = dict(getattr(cfg, 'TELEGRAM_BOT_TOKENS', {}) or {})
            chat_id = str(getattr(cfg, 'TELEGRAM_CHAT_ID', '') or '').strip() or None
        except Exception as e:
            print(f"⚠️ [텔레그램] 설정 읽기 실패: {e}")
            return
        token = str(tokens.get(PROGRAM_NUMBER) or tokens.get(str(PROGRAM_NUMBER)) or '').strip()
        if not token:
            return
        try:
            tg_mod = importlib.import_module('telegram_bot')
        except Exception as e:
            print(f"⚠️ [텔레그램] telegram_bot.py 를 불러오지 못했습니다: {e}")
            return
        bot = tg_mod.TelegramBot(self, token, PROGRAM_NUMBER, folder=os.getcwd(), chat_id=chat_id)
        if bot.start():
            self.telegram = bot

    def on_closing(self):
        """X 버튼 클릭 시 종료 처리"""
        self._closing_by_user = True   # 9_main.py가 '정상 종료'로 알아보게
        print("=" * 60)
        print("🔚 프로그램 종료 중...")
        print("=" * 60)
        print("📊 통계 저장 중...")
        print(f"📝 거래 기록: {TRADE_HISTORY_FILE}에 저장됨")
        print("=" * 60)
        
        # 🔥 통계 저장!
        self.save_stats()

        # 📱 텔레그램에 종료 알림
        try:
            if getattr(self, 'telegram', None):
                self.telegram.stop()
        except Exception:
            pass
        
        # 모든 봇 정지
        for coin in self.coins:
            if id(coin) in self.bots:
                if 'long' in self.bots[id(coin)]:
                    self.bots[id(coin)]['long'].stop()
                if 'short' in self.bots[id(coin)]:
                    self.bots[id(coin)]['short'].stop()
        
        # 프로그램 종료
        self.root.destroy()
    
    def save_stats(self):
        """🔥 통계 저장 - JSON 파일"""
        try:
            import json
            
            start_ms = getattr(self, '_saved_stats_start_ms', None)
            if start_ms is None and os.path.exists(STATS_FILE):
                try:   # 아직 시작 시각을 못 정했으면 파일에 있던 값을 지킨다 (켜자마자 끄면 초기화되던 문제 방지)
                    with open(STATS_FILE, 'r', encoding='utf-8') as f:
                        start_ms = json.load(f).get('stats_start_ms')
                except Exception:
                    pass
            data = {
                'global_stats': self.global_stats,
                'stats_start_ms': start_ms,
                'coins': {}
            }
            
            # 각 코인별 통계 저장
            for coin in self.coins:
                symbol = coin['symbol']
                data['coins'][symbol] = {
                    'stats': coin.get('stats', {}),
                    'logs': {
                        'long': coin.get('long_logs', [])[-100:],  # 최근 100개만
                        'short': coin.get('short_logs', [])[-100:]
                    }
                }
            
            with open(STATS_FILE, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            
            print(f"✅ 통계 저장 완료: {STATS_FILE}")
        except Exception as e:
            print(f"❌ 통계 저장 실패: {e}")
    
    def load_stats(self):
        """🔥 통계 불러오기 - JSON 파일"""
        try:
            import json
            
            if not os.path.exists(STATS_FILE):
                print(f"📭 저장된 통계 없음 (새로 시작)")
                return
            
            with open(STATS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            
            if data.get('stats_start_ms'):
                self._saved_stats_start_ms = int(data['stats_start_ms'])

            # 전체 통계 불러오기
            if 'global_stats' in data:
                self.global_stats = data['global_stats']
                print(f"✅ 전체 통계 불러옴: 총 수익 ${self.global_stats.get('total_pnl', 0):+,.2f}")
            
            # 각 코인별 통계 불러오기
            if 'coins' in data:
                for coin in self.coins:
                    symbol = coin['symbol']
                    if symbol in data['coins']:
                        coin_data = data['coins'][symbol]
                        
                        # 통계 복원
                        if 'stats' in coin_data:
                            coin['stats'] = coin_data['stats']
                            print(f"  ✅ {symbol} 통계 복원: ${coin['stats'].get('total_pnl', 0):+,.2f}")
                        
                        # 로그 복원
                        if 'logs' in coin_data:
                            coin['long_logs'] = coin_data['logs'].get('long', [])
                            coin['short_logs'] = coin_data['logs'].get('short', [])
                            
                            # GUI 로그 텍스트 위젯에도 추가
                            if 'labels' in coin and 'long_log' in coin['labels'] and coin['long_logs']:
                                try:
                                    log_widget = coin['labels']['long_log']
                                    for log in coin['long_logs']:
                                        log_widget.insert('end', log + '\n')
                                    log_widget.see('end')
                                except:
                                    pass
                            
                            if 'labels' in coin and 'short_log' in coin['labels'] and coin['short_logs']:
                                try:
                                    log_widget = coin['labels']['short_log']
                                    for log in coin['short_logs']:
                                        log_widget.insert('end', log + '\n')
                                    log_widget.see('end')
                                except:
                                    pass
            
            print(f"✅ 통계 불러오기 완료!")
            
            # 🔥 UI에 통계 반영
            self.root.after(500, self._refresh_all_stats_ui)
            
        except Exception as e:
            print(f"❌ 통계 불러오기 실패: {e}")
    
    def _refresh_all_stats_ui(self):
        """🔥 저장된 통계를 UI에 반영"""
        try:
            # 전체 통계 UI 업데이트
            total_pnl = self.global_stats.get('total_pnl', 0)
            total_fee = self.global_stats.get('total_fee', 0)
            total_trades = self.global_stats.get('total_trades', 0)
            total_wins = self.global_stats.get('total_wins', 0)
            
            pnl_color = '#00ff00' if total_pnl >= 0 else '#ff0000'
            pnl_sign = '+' if total_pnl >= 0 else ''
            win_rate = (total_wins / total_trades * 100) if total_trades > 0 else 0
            
            self.global_pnl_label.config(text=f"📊 순수익: {pnl_sign}${total_pnl:.2f}", fg=pnl_color)
            self._set_fee_funding_labels(total_fee)
            self.global_trades_label.config(text=f"거래: {total_trades}회 | 승률: {win_rate:.1f}%")
            
            # 각 코인별 통계 UI 업데이트
            for coin in self.coins:
                if 'stats_label' in coin:
                    try:
                        self.update_stats(coin)
                    except:
                        pass
            
            print("✅ UI 통계 반영 완료!")
        except Exception as e:
            print(f"❌ UI 통계 반영 실패: {e}")
    
    def auto_save_stats(self):
        """🔥 자동 저장 (5분마다)"""
        try:
            # 봇이 실행 중일 때만 저장
            any_active = any(coin.get('long_active') or coin.get('short_active') for coin in self.coins)
            if any_active:
                self.save_stats()
        except:
            pass
        
        # 5분 후 다시 실행
        self.root.after(300000, self.auto_save_stats)  # 300000ms = 5분
    
    def update_balance(self):
        try:
            balance = self.api.get_balance()
            self.balance_label.config(text=f"잔고: ${balance:,.2f} USDT")
        except:
            pass
        self.root.after(5000, self.update_balance)
    
    def update_4h_filter(self):
        """🔥 4H UT Bot 필터 업데이트 (60초마다)"""
        if not self.filter_4h_enabled:
            self.root.after(1800000, self.update_4h_filter)  # 30분마다
            return
        
        try:
            for coin in self.coins:
                symbol = coin['symbol']
                
                # 4H 캔들 조회
                df_4h = self.api.get_klines(symbol, '4h', limit=100)
                if df_4h is None or len(df_4h) < 60:
                    continue
                
                # 완성된 봉만 사용
                df_4h_closed = df_4h[:-1]
                
                # UT Bot 신호 계산 (코인 설정값 사용)
                ut_sens = coin.get('ut_sens', 10)
                ut_atr = coin.get('ut_atr', 5)
                
                signals_4h = Indicators.get_signals(
                    df_4h_closed, ut_sens, ut_atr,
                    coin.get('ema_fast', 34), coin.get('ema_slow', 55)
                )
                
                # 4H UT 포지션 상태 저장
                self.filter_4h_cache[symbol] = {
                    'ut_long': signals_4h.get('ut_position_long', False),
                    'ut_short': signals_4h.get('ut_position_short', False),
                    'updated': time.time()
                }
                
                # API 부하 분산
                time.sleep(0.1)
            
            self.filter_4h_last_update = time.time()
            
            # 콘솔에 상태 출력 (5분마다)
            if int(time.time()) % 300 < 60:
                print(f"\n[4H UT 필터] 업데이트 완료!")
                for symbol, data in self.filter_4h_cache.items():
                    status = "🟢 LONG" if data['ut_long'] else ("🔴 SHORT" if data['ut_short'] else "⚪ NEUTRAL")
                    print(f"  {symbol}: {status}")
                print()
        
        except Exception as e:
            print(f"[4H UT 필터 오류] {e}")
        
        # 60초 후 다시 실행
        self.root.after(1800000, self.update_4h_filter)  # 30분마다
    
    def get_4h_filter(self, symbol):
        """🔥 4H UT 필터 상태 조회"""
        if not self.filter_4h_enabled:
            return {'ut_long': True, 'ut_short': True}  # 필터 OFF면 모두 허용
        
        return self.filter_4h_cache.get(symbol, {'ut_long': True, 'ut_short': True})
    
    def add_coin_dialog(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("코인 추가")
        dialog.geometry("460x820")
        dialog.configure(bg='#2d2d2d')

        # 🪙 OKX 에서 지금 거래되는 USDT 무기한 전부 (코인 → 주식 → 원자재 순). 글자를 치면 걸러짐
        all_syms = []
        try:
            all_syms = self.api.all_symbols()
        except Exception as e:
            print(f"[코인 목록] 불러오기 실패: {e}")
        have = {c['symbol'] for c in self.coins}
        tk.Label(dialog, text=f"코인 (OKX USDT 무기한 {len(all_syms)}개 — 글자를 치면 걸러짐):",
                 bg='#2d2d2d', fg='#ffffff', font=('Arial', 11)).pack(pady=5)
        coin_var = tk.StringVar(value=next((x for x in all_syms if x not in have), 'BTC/USDT'))
        coin_box = ttk.Combobox(dialog, textvariable=coin_var, values=all_syms, font=('Arial', 11), height=20)
        coin_box.pack(pady=5)

        def _filter(event=None):
            t = coin_var.get().strip().upper().replace('/USDT', '').replace('USDT', '')
            coin_box['values'] = [x for x in all_syms if x.startswith(t)] + [x for x in all_syms if t and t in x and not x.startswith(t)] if t else all_syms
        coin_box.bind('<KeyRelease>', _filter)

        tk.Label(dialog, text="시간봉:", bg='#2d2d2d', fg='#ffffff', font=('Arial', 11)).pack(pady=5)
        tf_var = tk.StringVar(value=TIMEFRAME)  # 🕒 기본 = 1_config.py 의 TIMEFRAME
        ttk.Combobox(dialog, textvariable=tf_var, values=list(TIMEFRAMES),
                    state='readonly', font=('Arial', 11)).pack(pady=5)
        tk.Label(dialog, text="   1m·3m·5m·15m·30m·1h·2h·4h·6h·12h·1d (1d = 일봉)", bg='#2d2d2d', fg='#888888',
                 font=('Arial', 9)).pack()
        
        tk.Label(dialog, text="주문 금액 (USDT):", bg='#2d2d2d', fg='#ffffff', font=('Arial', 11)).pack(pady=5)
        amount_var = tk.StringVar(value='50')  # 기본 50
        amount_entry = tk.Entry(dialog, textvariable=amount_var, font=('Arial', 11))
        amount_entry.pack(pady=5)
        
        tk.Label(dialog, text="레버리지:", bg='#2d2d2d', fg='#ffffff', font=('Arial', 11)).pack(pady=5)
        lev_var = tk.IntVar(value=3)  # 🔥 기본 3x (안전!)
        lev_spin = tk.Spinbox(dialog, from_=1, to=20, textvariable=lev_var, font=('Arial', 11))
        lev_spin.pack(pady=5)
        
        # 📏 이 코인에 실제로 진입되는지 (OKX 계약 단위·최소 수량·최대 레버리지)
        unit_label = tk.Label(dialog, text="", bg='#2d2d2d', fg='#00ffff', font=('Consolas', 9), justify='left')
        unit_label.pack(pady=5)
        unit_state = {'ok': None, 'msg': ''}
        price_cache = {}

        def update_units(*args):
            sym = coin_var.get().strip().upper()
            if not sym.endswith('/USDT'):
                sym = sym.replace('USDT', '') + '/USDT'
            try:
                amount, lev = float(amount_var.get()), int(lev_var.get())
            except Exception:
                unit_label.config(text="", fg='#00ffff'); return
            ok, msg = check_entry(sym, amount, lev, price_cache.get(sym))
            unit_state.update(ok=ok, msg=msg)
            unit_label.config(text=msg, fg=('#00ff88' if ok else '#ff6666' if ok is False else '#ffaa00'))
            if sym not in price_cache and self.api.is_tradable(sym):
                def _fetch(s=sym):
                    p = None
                    try:
                        p = self.api.get_trade_price(s)
                    except Exception:
                        pass
                    if p:
                        price_cache[s] = p
                        try:
                            dialog.after(0, update_units)
                        except Exception:
                            pass
                threading.Thread(target=_fetch, daemon=True).start()

        def check_entry(sym, amount, lev, price):
            """→ (True/False/None, 안내문)"""
            if self.api.is_tradable(sym) is False:
                return False, f"❌ {sym} 는 이 서버({'모의거래' if self.api.testnet else '실거래'})에서 거래 안 됨"
            u = self.api.qty_units(sym)
            if u['src'] != '거래소':
                return None, "⚠️ OKX 상품 정보를 아직 못 받음 (잠시 후 다시)"
            mx = self.api.max_leverage(sym)
            head = (f"{self.api.coin_kind(sym)} | 수량 단위 {u['step']}개 · 최소 {u['min']}개 · 호가 {u['tick']}"
                    + (f" · 최대 {mx}배" if mx else ""))
            if mx and lev > mx:
                return False, head + f"\n❌ 레버리지 {lev}배는 안 됨 (이 코인 최대 {mx}배)"
            if not price:
                return None, head + "\n⏳ 가격 확인 중..."
            qs, q = self.api.round_qty(sym, amount * lev / price)
            min_in = self.min_entry_usdt(u, price, lev)
            real = q * price
            if q <= 0 or q < float(u['min']):
                return False, head + f"\n❌ 진입 불가: 최소 진입금 약 {min_in:,.2f} USDT (지금 {amount:g})"
            warn = " ⚠️ 단위가 커서 20% 넘게 작게 들어감" if real < amount * lev * 0.8 else ""
            return True, head + f"\n✅ 진입 가능: {qs}개 ≈ {real:,.2f} USDT (가격 {price:g}) | 최소 진입금 {min_in:,.2f}{warn}"

        coin_var.trace('w', update_units)
        coin_box.bind('<<ComboboxSelected>>', update_units)

        # 🔥 수수료 미리 계산 표시
        fee_label = tk.Label(dialog, text="", bg='#2d2d2d', fg='#ffaa00', font=('Arial', 10))
        fee_label.pack(pady=5)
        
        def update_fee_estimate(*args):
            try:
                amount = float(amount_var.get())
                leverage = int(lev_var.get())
                position_size = amount * leverage
                entry_fee = position_size * FEE_RATE
                close_fee = position_size * FEE_RATE
                total_fee = entry_fee + close_fee
                fee_percent = (total_fee / amount) * 100
                
                fee_label.config(text=f"💸 거래당 수수료: ${total_fee:.2f} ({fee_percent:.2f}%)\n"
                                     f"   진입: ${entry_fee:.2f} + 청산: ${close_fee:.2f}")
            except:
                fee_label.config(text="")
        
        # 값 변경 시 자동 업데이트
        amount_var.trace('w', update_fee_estimate)
        lev_var.trace('w', update_fee_estimate)
        amount_var.trace('w', update_units)
        lev_var.trace('w', update_units)
        update_fee_estimate()  # 초기 표시
        update_units()
        
        tk.Label(dialog, text="익절 (%) - 기본:", bg='#2d2d2d', fg='#ffffff', font=('Arial', 11)).pack(pady=5)
        tp_var = tk.DoubleVar(value=2.0)  # 🔥 2.0% (1시간봉 기준)
        tk.Entry(dialog, textvariable=tp_var, font=('Arial', 11)).pack(pady=5)
        
        # 🔥 동적 TP 설정
        tk.Label(dialog, text="━━━━━━━━━━━━━━━━━━━━━", bg='#2d2d2d', fg='#666666', font=('Arial', 11)).pack(pady=5)
        tk.Label(dialog, text="📊 동적 TP (ADX 기반)", bg='#2d2d2d', fg='#00ffff', font=('Arial', 11, 'bold')).pack(pady=5)
        
        tk.Label(dialog, text="추세장 TP (%) - ADX >= 21:", bg='#2d2d2d', fg='#ffffff', font=('Arial', 11)).pack(pady=5)
        tp_trend_var = tk.DoubleVar(value=1.5)  # ✅ 1.5% (추세장)
        tk.Entry(dialog, textvariable=tp_trend_var, font=('Arial', 11)).pack(pady=5)
        
        tk.Label(dialog, text="횡보장 TP (%) - ADX < 21:", bg='#2d2d2d', fg='#ffffff', font=('Arial', 11)).pack(pady=5)
        tp_sideways_var = tk.DoubleVar(value=1.2)  # ✅ 1.2% (횡보장)
        tk.Entry(dialog, textvariable=tp_sideways_var, font=('Arial', 11)).pack(pady=5)
        
        tk.Label(dialog, text="ADX 기간 (코인 최적: 10):", bg='#2d2d2d', fg='#ffffff', font=('Arial', 11)).pack(pady=5)
        adx_period_var = tk.IntVar(value=10)
        tk.Spinbox(dialog, from_=5, to=20, textvariable=adx_period_var, font=('Arial', 11)).pack(pady=5)
        
        tk.Label(dialog, text="손절: AUTO (스위칭) - 고정", bg='#2d2d2d', fg='#00ffff', font=('Arial', 11, 'bold')).pack(pady=10)
        sl_var = tk.DoubleVar(value=0)  # AUTO 고정
        
        def add():
            symbol = coin_var.get().strip().upper()
            if not symbol.endswith('/USDT'):
                symbol = symbol.replace('USDT', '') + '/USDT'
            timeframe = tf_var.get()
            if timeframe not in TIMEFRAMES:
                CustomMessageBox.showwarning("시간봉", f"⚠️ {timeframe} 은 고를 수 없는 시간봉입니다.")
                return
            # 0️⃣ OKX 에 있는 코인인지 + 실제로 진입되는 금액·레버리지인지
            if all_syms and symbol not in all_syms:
                CustomMessageBox.showwarning("코인 없음", f"⚠️ {symbol} 는 OKX USDT 무기한 목록에 없습니다.\n목록에서 골라주세요.")
                return
            try:
                ok, msg = check_entry(symbol, float(amount_var.get()), int(lev_var.get()),
                                      price_cache.get(symbol) or self.api.get_trade_price(symbol))
            except Exception as e:
                ok, msg = None, f"확인 실패: {e}"
            if ok is False:
                CustomMessageBox.showwarning("진입 불가", f"{symbol}\n\n{msg}\n\n진입금이나 레버리지를 바꿔주세요.")
                return
            
            # 1️⃣ 같은 코인+시간봉 중복 체크
            for existing in self.coins:
                if existing['symbol'] == symbol and existing['timeframe'] == timeframe:
                    CustomMessageBox.showwarning("중복 탭", f"⚠️ {symbol} {timeframe} 탭이 이미 존재합니다!")
                    return
            
            # 2️⃣ 같은 코인의 다른 시간봉 차단
            for existing in self.coins:
                if existing['symbol'] == symbol:
                    CustomMessageBox.showwarning(
                        "코인 중복",
                        f"⚠️ {symbol} 탭이 이미 존재합니다!\n\n"
                        f"기존 시간봉: {existing['timeframe']}\n"
                        f"추가 시도: {timeframe}\n\n"
                        f"같은 코인은 한 번에 1개 시간봉만 거래 가능합니다.\n"
                        f"기존 탭을 삭제한 후 추가해주세요."
                    )
                    return
            
            # 3️⃣ 같은 코인에 포지션이 있는지 체크
            symbol_clean = symbol.replace('/', '')
            try:
                all_positions = self.api.positions_raw()
                if all_positions:
                    for pos in all_positions:
                        pos_amt = float(pos['positionAmt'])
                        if pos['symbol'] == symbol_clean and pos_amt != 0:
                            side_name = 'LONG' if pos_amt > 0 else 'SHORT'
                            CustomMessageBox.showwarning(
                                "포지션 존재",
                                f"⚠️ {symbol}에 이미 포지션이 있습니다!\n\n"
                                f"포지션: {side_name}\n\n"
                                f"같은 코인은 하나의 시간봉만 거래 가능합니다.\n"
                                f"기존 포지션을 청산한 후 추가해주세요."
                            )
                            return
            except Exception as e:
                print(f"포지션 체크 오류: {e}")
            
            coin = {'symbol': symbol, 'timeframe': timeframe, 'amount': float(amount_var.get()),
                   'leverage': lev_var.get(), 'tp': tp_var.get(), 'sl': sl_var.get(),
                   'ut_sens': UT_KEY, 'ut_atr': UT_ATR, 'ema_fast': 34, 'ema_slow': 55,
                   'long_active': False, 'short_active': False,
                   'tp_trend': tp_trend_var.get(), 'tp_sideways': tp_sideways_var.get(),
                   'adx_period': adx_period_var.get(), 'adx_interval': ADX_TIMEFRAME, 'exit_mode': EXIT_MODE}
            self.add_coin(coin)
            dialog.destroy()
        
        tk.Button(dialog, text="추가", command=add, bg='#00aa00', fg='#ffffff',
                 font=('Arial', 12, 'bold'), padx=30, pady=10).pack(pady=20)
    
    def add_coin(self, coin):
        self.coins.append(coin)
        
        # 로그 저장용 리스트 추가
        coin['long_logs'] = []
        coin['short_logs'] = []
        
        # 통계 초기화
        coin['stats'] = {
            'total_pnl': 0,
            'long_count': 0,
            'short_count': 0,
            'long_win': 0,
            'short_win': 0,
            'long_loss': 0,
            'short_loss': 0,
            'long_profit': 0,
            'short_profit': 0,
            # 🔥 수수료 추가!
            'long_fee': 0,  # 롱 수수료 합계
            'short_fee': 0,  # 숏 수수료 합계
            'total_fee': 0,  # 전체 수수료
        }
        
        # ROI 추적
        coin['roi'] = {
            'long_entry': None,
            'long_current': 0,
            'long_max': 0,
            'long_min': 0,
            'short_entry': None,
            'short_current': 0,
            'short_max': 0,
            'short_min': 0,
        }
        
        # 청산 시간 추적 (LONG/SHORT 공유)
        coin['last_close_time'] = None
        
        # 🔥 LONG/SHORT 각각 분리!
        coin['target_usdt_long'] = 0
        coin['target_usdt_short'] = 0
        coin['entry_tp_long'] = None
        coin['entry_tp_short'] = None
        coin['tp_reached_long'] = False
        coin['tp_reached_short'] = False
        
        # 진행 중 플래그 (LONG/SHORT 공유)
        coin['is_entering_long'] = False; coin['is_entering_short'] = False
        coin['is_closing'] = False
        
        # 경고 표시 플래그
        coin['warned_position_exists'] = False
        
        # 🔥 신호 추적 (None으로 초기화 - 첫 신호 감지용)
        coin['prev_signals'] = {
            'ut_long': None,
            'ut_short': None,
            'ema_long': None,
            'ema_short': None,
            'long_signal': None,  # ut_long AND ema_long
            'short_signal': None  # ut_short AND ema_short
        }
        
        # 탭 버튼
        tab_text = f"{coin['symbol'].split('/')[0]} {coin['timeframe']}"
        btn_frame = tk.Frame(getattr(self, 'coin_tab_frame', None) or self.tab_frame, bg='#2d2d2d')
        
        btn = tk.Button(btn_frame, text=tab_text, command=lambda: self.show_coin(coin),
                       bg='#3d3d3d', fg='#ffffff', font=('Arial', 11), padx=15, pady=5)
        btn.pack(side='left')
        
        close_btn = tk.Button(btn_frame, text="✖", command=lambda: self.remove_coin(coin, btn_frame),
                             bg='#aa0000', fg='#ffffff', font=('Arial', 10, 'bold'), padx=5, pady=5)
        close_btn.pack(side='left')
        
        self.tab_buttons[id(coin)] = btn_frame
        self._layout_coin_tabs()
        
        if len(self.coins) == 1:
            self.show_coin(coin)
    
    def _layout_coin_tabs(self, rows=2):
        """코인 탭을 rows 줄로 고르게 나눠 배치 (10개면 5개씩 2줄)"""
        frames = [self.tab_buttons[id(c)] for c in self.coins if id(c) in self.tab_buttons]
        per_row = max(1, -(-len(frames) // rows))
        for i, f in enumerate(frames):
            try:
                f.grid(row=i // per_row, column=i % per_row, padx=5, pady=2, sticky='w')
            except tk.TclError:
                pass

    def remove_coin(self, coin, btn_frame):
        # 포지션 확인
        position = self.api.get_position(coin['symbol'])
        if position:
            CustomMessageBox.showwarning("삭제 불가", "⚠️ 포지션이 열려있습니다!\n\n먼저 롱과 숏을 모두 강제정지한 후\n삭제해주세요.")
            return
        
        if not coin['long_active'] and not coin['short_active']:
            if CustomMessageBox.askyesno("탭 삭제", f"{coin['symbol']} {coin['timeframe']} 탭을 삭제하시겠습니까?"):
                self.coins.remove(coin)
                btn_frame.destroy()
                self.tab_buttons.pop(id(coin), None)
                self._layout_coin_tabs()
                if id(coin) in self.bots:
                    self.bots[id(coin)]['long'].stop()
                    self.bots[id(coin)]['short'].stop()
                    del self.bots[id(coin)]
                # 메인 프레임 초기화
                for w in self.main_frame.winfo_children():
                    w.destroy()
        else:
            CustomMessageBox.showwarning("삭제 불가", "⚠️ 봇이 실행 중입니다!\n\n먼저 롱과 숏을 모두 강제정지한 후\n삭제해주세요.")
    
    def show_coin(self, coin):
        for w in self.main_frame.winfo_children():
            w.destroy()
        try:
            self.page_canvas.yview_moveto(0)     # 코인을 바꾸면 맨 위부터
        except Exception:
            pass
        
        # 잔고 + 신호 상태 (상단) - 컴팩트
        status_frame = tk.LabelFrame(self.main_frame, text=f"📊 {coin['symbol']} - {coin['timeframe']}",
                                    bg='#2d2d2d', fg='#ffffff', font=('Arial', 11, 'bold'))
        status_frame.pack(fill='x', padx=10, pady=5)
        
        # 한 줄에 표시
        status_line = tk.Frame(status_frame, bg='#2d2d2d')
        status_line.pack(pady=5)
        
        # 🔥 트레이딩뷰 차트 버튼
        symbol_clean = coin['symbol'].replace('/', '')  # BTC/USDT → BTCUSDT
        tv_url = f"https://www.tradingview.com/chart/?symbol=OKX:{symbol_clean}.P"
        
        tv_btn = tk.Button(status_line, text="📈 차트", 
                          command=lambda url=tv_url: webbrowser.open(url),
                          bg='#1e88e5', fg='#ffffff', font=('Arial', 9, 'bold'),
                          padx=8, pady=2)
        tv_btn.pack(side='left', padx=5)
        
        # 사용 가능한 USDT (짧게)
        coin['usdt_label'] = tk.Label(status_line, text="💰 $0.00", bg='#2d2d2d', 
                                      fg='#00ff00', font=('Arial', 10, 'bold'))
        coin['usdt_label'].pack(side='left', padx=5)
        
        # 현재가 (짧게)
        coin['price_label'] = tk.Label(status_line, text="💵 $0.00", bg='#2d2d2d',
                                       fg='#ffffff', font=('Arial', 10))
        coin['price_label'].pack(side='left', padx=5)
        
        # UT Bot 상태 (짧게)
        coin['ut_status_label'] = tk.Label(status_line, text="🤖 -", bg='#2d2d2d',
                                           fg='#aaaaaa', font=('Arial', 10))
        coin['ut_status_label'].pack(side='left', padx=5)
        
        # EMA 상태 (짧게)
        coin['ema_status_label'] = tk.Label(status_line, text="📈 -", bg='#2d2d2d', 
                                            fg='#aaaaaa', font=('Arial', 10))
        coin['ema_status_label'].pack(side='left', padx=5)
        

        # 디버깅은 제거 (너무 길어짐)
        coin['debug_label'] = None
        
        # 🔥 ADX & Volume 프레임 (반으로 나눔)
        adx_vol_frame = tk.LabelFrame(self.main_frame, text="📊 ADX(1시간봉) - 동적 TP | 📊 Volume", bg='#2d2d2d', fg='#00ffff',
                                 font=('Arial', 10, 'bold'))
        adx_vol_frame.pack(fill='x', padx=10, pady=5)
        
        # 전체 프레임을 좌우로 나눔
        main_content = tk.Frame(adx_vol_frame, bg='#2d2d2d')
        main_content.pack(fill='x', padx=10, pady=5)
        
        # === 왼쪽: ADX ===
        left_frame = tk.Frame(main_content, bg='#2d2d2d')
        left_frame.pack(side='left', fill='x', expand=True)
        
        # ADX 라벨
        coin['adx_label'] = tk.Label(left_frame, text="ADX:", bg='#2d2d2d', fg='#ffffff',
                                     font=('Arial', 9))
        coin['adx_label'].pack(side='left', padx=5)
        
        # 막대바 캔버스 (길이 증가)
        coin['adx_canvas'] = tk.Canvas(left_frame, width=200, height=20, bg='#1e1e1e', 
                                       highlightthickness=0)
        coin['adx_canvas'].pack(side='left', padx=5)
        
        # ADX 값 라벨
        coin['adx_value_label'] = tk.Label(left_frame, text="--", bg='#2d2d2d', fg='#ffffff',
                                           font=('Arial', 10, 'bold'))
        coin['adx_value_label'].pack(side='left', padx=5)
        
        # 시장 타입 라벨
        coin['market_type_label'] = tk.Label(left_frame, text="(알 수 없음)", bg='#2d2d2d', fg='#aaaaaa',
                                            font=('Arial', 9))
        coin['market_type_label'].pack(side='left', padx=5)
        
        # === 오른쪽: Volume ===
        right_frame = tk.Frame(main_content, bg='#2d2d2d')
        right_frame.pack(side='left', fill='x', expand=True, padx=(20, 0))
        
        # Volume 라벨
        coin['volume_label'] = tk.Label(right_frame, text="Vol:", bg='#2d2d2d', fg='#ffffff',
                                        font=('Arial', 9))
        coin['volume_label'].pack(side='left', padx=5)
        
        # Volume 막대바 (길이 증가)
        coin['volume_canvas'] = tk.Canvas(right_frame, width=200, height=20, bg='#1e1e1e',
                                          highlightthickness=0)
        coin['volume_canvas'].pack(side='left', padx=5)
        
        # Volume 배수 라벨
        coin['volume_ratio_label'] = tk.Label(right_frame, text="--", bg='#2d2d2d', fg='#ffffff',
                                              font=('Arial', 10, 'bold'))
        coin['volume_ratio_label'].pack(side='left', padx=5)
        
        # Volume 상태 라벨
        coin['volume_status_label'] = tk.Label(right_frame, text="(알 수 없음)", bg='#2d2d2d', fg='#aaaaaa',
                                               font=('Arial', 9))
        coin['volume_status_label'].pack(side='left', padx=5)
        
        # TP 라벨 (ADX/Volume 프레임 하단에 추가)
        tp_label_frame = tk.Frame(adx_vol_frame, bg='#2d2d2d')
        tp_label_frame.pack(fill='x', padx=10, pady=(0, 5))
        
        coin['dynamic_tp_label'] = tk.Label(tp_label_frame, text="TP: --", bg='#2d2d2d', fg='#00ff00',
                                           font=('Arial', 9, 'bold'))
        coin['dynamic_tp_label'].pack(side='left', padx=5)
        
        # 설정 - 컴팩트
        settings_frame = tk.LabelFrame(self.main_frame, text="⚙️ 설정", bg='#2d2d2d', fg='#ffffff',
                                      font=('Arial', 10, 'bold'))
        settings_frame.pack(fill='x', padx=10, pady=5)
        
        st = tk.Frame(settings_frame, bg='#2d2d2d')
        st.pack(padx=10, pady=5)
        
        # 한 줄에 모두 표시
        settings_line = tk.Frame(st, bg='#2d2d2d')
        settings_line.pack()
        
        target_roi = coin['tp'] * coin['leverage']
        tk.Label(settings_line, text=f"Lev:{coin['leverage']}x", bg='#2d2d2d', fg='#aaaaaa', 
                font=('Arial', 9)).pack(side='left', padx=3)
        tk.Label(settings_line, text=f"TP:{coin['tp']}%→ROI +{target_roi:.1f}%", bg='#2d2d2d', fg='#00ff00',
                font=('Arial', 9, 'bold')).pack(side='left', padx=3)
        
        # SL은 항상 AUTO (스위칭)
        tk.Label(settings_line, text="SL:AUTO", bg='#2d2d2d', fg='#00ffff',
                font=('Arial', 9, 'bold')).pack(side='left', padx=3)

        # 🔥 청산 방식 표시
        coin['exit_mode_btn'] = tk.Button(settings_line, command=lambda: self.toggle_exit_mode(coin),
                                          font=('Arial', 9, 'bold'), padx=4, pady=0)
        coin['exit_mode_btn'].pack(side='left', padx=3)
        self._paint_exit_mode(coin)

        _sm = coin.get('signal_mode', SIGNAL_MODE)
        tk.Label(settings_line, text={'live': "신호:즉시", 'confirmed': "신호:확정"}.get(_sm, "신호:UT마감"),
                bg='#2d2d2d', fg={'live': '#ffaa00', 'confirmed': '#aaaaaa'}.get(_sm, '#00ff88'),
                font=('Arial', 9, 'bold')).pack(side='left', padx=3)
        tk.Label(settings_line, text="재진입:다음봉" if REENTRY_MODE == 'next_bar' else "재진입:바로",
                bg='#2d2d2d', fg='#aaaaaa', font=('Arial', 9)).pack(side='left', padx=3)
        tk.Label(settings_line, text="스위칭:봉마감" if SWITCH_MODE == 'close' else
                 ("스위칭:UT마감+EMA실시간" if SIGNAL_MODE == 'ut_close' else "스위칭:즉시"),
                bg='#2d2d2d', fg='#aaaaaa', font=('Arial', 9)).pack(side='left', padx=3)
        
        tk.Label(settings_line, text=f"UT:{coin.get('ut_sens', 10)},{coin.get('ut_atr', 5)}", bg='#2d2d2d', fg='#aaaaaa',
                font=('Arial', 9)).pack(side='left', padx=3)
        tk.Label(settings_line, text=f"EMA:{coin.get('ema_fast', 34)},{coin.get('ema_slow', 55)}", bg='#2d2d2d', fg='#aaaaaa',
                font=('Arial', 9)).pack(side='left', padx=3)
        
        # 볼륨 필터 상태 표시
        vol_status = "ON" if coin.get('volume_filter_enabled', True) else "OFF"
        vol_color = '#00ff00' if coin.get('volume_filter_enabled', True) else '#ff4444'
        tk.Label(settings_line, text=f"Vol:{vol_status}", bg='#2d2d2d', fg=vol_color,
                font=('Arial', 9, 'bold')).pack(side='left', padx=3)
        
        tk.Button(settings_line, text="⚙️", command=lambda: self.edit_settings(coin), bg='#3d3d3d', fg='#ffffff',
                 font=('Arial', 9), padx=5, pady=0).pack(side='left', padx=5)

        # 🎯 1회 매매: 켜면 익절 1번 또는 손절(반대 신호 2개) 1번 뒤 이 코인 정지 — 반대로 들어가지 않음
        coin['one_shot_btn'] = tk.Button(settings_line, command=lambda: self.toggle_one_shot(coin),
                                         font=('Arial', 9, 'bold'), padx=5, pady=0)
        coin['one_shot_btn'].pack(side='left', padx=5)
        self._paint_one_shot(coin)
        
        # 코인별 통계 - 컴팩트
        stats_frame = tk.LabelFrame(self.main_frame, text="📊 통계", bg='#2d2d2d', fg='#ffffff',
                                    font=('Arial', 10, 'bold'))
        stats_frame.pack(fill='x', padx=10, pady=5)
        
        coin['stats_label'] = tk.Label(stats_frame, 
                                       text="수익: $0.00 | L:0회 (익0/손0) $0.00 | S:0회 (익0/손0) $0.00",
                                       bg='#2d2d2d', fg='#00ff00', font=('Arial', 9))
        coin['stats_label'].pack(pady=5)
        
        # 롱/숏 패널
        panels = tk.Frame(self.main_frame, bg='#1e1e1e')
        panels.pack(fill='both', expand=True, padx=10, pady=5)
        
        self.create_panel(panels, coin, 'LONG')
        self.create_panel(panels, coin, 'SHORT')
        
        # UI 생성 완료 후 통계 업데이트
        self.update_stats(coin)
        
        # 신호 업데이트 시작
        self.update_signals(coin)
    
    def edit_settings(self, coin):
        dialog = tk.Toplevel(self.root)
        dialog.title("설정 수정")
        dialog.geometry("450x900")  # 높이 증가
        dialog.configure(bg='#2d2d2d')
        
        # 🔥 스크롤 가능한 프레임 추가
        canvas = tk.Canvas(dialog, bg='#2d2d2d', highlightthickness=0)
        scrollbar = tk.Scrollbar(dialog, orient="vertical", command=canvas.yview)
        scrollable_frame = tk.Frame(canvas, bg='#2d2d2d')
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        # 마우스 휠 스크롤 (프로그램 전체 휠 처리기가 이 창 안에서는 이 캔버스를 움직인다)
        dialog._scroll_canvas = canvas
        
        # 🔥 모든 위젯을 scrollable_frame에 추가
        # 진입금
        tk.Label(scrollable_frame, text="진입금 (USDT):", bg='#2d2d2d', fg='#ffffff', font=('Arial', 11)).pack(pady=5)
        amount_var = tk.DoubleVar(value=coin['amount'])
        tk.Entry(scrollable_frame, textvariable=amount_var, font=('Arial', 11)).pack(pady=5)
        
        # 레버리지
        tk.Label(scrollable_frame, text="레버리지:", bg='#2d2d2d', fg='#ffffff', font=('Arial', 11)).pack(pady=5)
        lev_var = tk.IntVar(value=coin['leverage'])
        tk.Spinbox(scrollable_frame, from_=1, to=20, textvariable=lev_var, font=('Arial', 11)).pack(pady=5)
        
        # 익절
        tk.Label(scrollable_frame, text="익절 (%) - 기본:", bg='#2d2d2d', fg='#ffffff', font=('Arial', 11)).pack(pady=5)
        tp_var = tk.DoubleVar(value=coin['tp'])
        tk.Entry(scrollable_frame, textvariable=tp_var, font=('Arial', 11)).pack(pady=5)
        
        # 🔥🔥 청산 방식 선택
        tk.Label(scrollable_frame, text="━━━━━━━━━━━━━━━━━━━━━", bg='#2d2d2d', fg='#666666', font=('Arial', 10)).pack(pady=5)
        tk.Label(scrollable_frame, text="🎯 청산 방식", bg='#2d2d2d', fg='#00ff88', font=('Arial', 11, 'bold')).pack(pady=5)
        exit_mode_var = tk.StringVar(value=coin.get('exit_mode', 'tp'))
        tk.Radiobutton(scrollable_frame, text="TP 익절 + 스위칭", variable=exit_mode_var,
                       value='tp', bg='#2d2d2d', fg='#ffffff', selectcolor='#1e1e1e',
                       font=('Arial', 10), activebackground='#2d2d2d').pack(anchor='w', padx=30)
        tk.Radiobutton(scrollable_frame, text="스위칭만 (TP 없이 반대신호까지 보유) (기본)",
                       variable=exit_mode_var, value='switch', bg='#2d2d2d', fg='#ffaa00',
                       selectcolor='#1e1e1e', font=('Arial', 10),
                       activebackground='#2d2d2d').pack(anchor='w', padx=30)
        tk.Label(scrollable_frame, text="※ 스위칭만: 수수료↓ 큰추세 다먹음 / 수익 반납·물림 깊어짐",
                 bg='#2d2d2d', fg='#888888', font=('Arial', 8)).pack(pady=2)

        # 🔥🔥 신호 기준 봉 선택
        tk.Label(scrollable_frame, text="━━━━━━━━━━━━━━━━━━━━━", bg='#2d2d2d', fg='#666666', font=('Arial', 10)).pack(pady=5)
        tk.Label(scrollable_frame, text="⏱️ 신호 기준 봉", bg='#2d2d2d', fg='#00ff88', font=('Arial', 11, 'bold')).pack(pady=5)
        signal_mode_var = tk.StringVar(value=coin.get('signal_mode', SIGNAL_MODE))
        tk.Radiobutton(scrollable_frame, text="UT 봉 마감 + EMA 실시간 (추천·기본)",
                       variable=signal_mode_var, value='ut_close', bg='#2d2d2d', fg='#00ff88',
                       selectcolor='#1e1e1e', font=('Arial', 10),
                       activebackground='#2d2d2d').pack(anchor='w', padx=30)
        tk.Radiobutton(scrollable_frame, text="둘 다 봉 확정 후 (안전·느림)", variable=signal_mode_var,
                       value='confirmed', bg='#2d2d2d', fg='#ffffff', selectcolor='#1e1e1e',
                       font=('Arial', 10), activebackground='#2d2d2d').pack(anchor='w', padx=30)
        tk.Radiobutton(scrollable_frame, text="둘 다 진행 중 봉 (즉시·리페인팅 있음)",
                       variable=signal_mode_var, value='live', bg='#2d2d2d', fg='#ffaa00',
                       selectcolor='#1e1e1e', font=('Arial', 10),
                       activebackground='#2d2d2d').pack(anchor='w', padx=30)
        tk.Label(scrollable_frame, text="※ UT 봉마감: UT 신호가 봉 중간에 바뀌어도 무시, EMA 는 바로 반영",
                 bg='#2d2d2d', fg='#888888', font=('Arial', 8)).pack(pady=2)

        # 🔥 동적 TP 설정
        tk.Label(scrollable_frame, text="━━━━━━━━━━━━━━━━━━━━━", bg='#2d2d2d', fg='#666666', font=('Arial', 10)).pack(pady=5)
        tk.Label(scrollable_frame, text="📊 동적 TP (ADX 기반) — 'TP 익절' 선택 시에만 적용", bg='#2d2d2d', fg='#00ffff', font=('Arial', 11, 'bold')).pack(pady=5)

        tk.Label(scrollable_frame, text="추세장 TP (%) - ADX >= 21:", bg='#2d2d2d', fg='#ffffff', font=('Arial', 10)).pack(pady=3)
        tp_trend_var = tk.DoubleVar(value=coin.get('tp_trend', 1.5))  # ✅ 기본값 1.5%
        tk.Entry(scrollable_frame, textvariable=tp_trend_var, font=('Arial', 11)).pack(pady=3)
        
        tk.Label(scrollable_frame, text="횡보장 TP (%) - ADX < 21:", bg='#2d2d2d', fg='#ffffff', font=('Arial', 10)).pack(pady=3)
        tp_sideways_var = tk.DoubleVar(value=coin.get('tp_sideways', 1.2))  # ✅ 기본값 1.2%
        tk.Entry(scrollable_frame, textvariable=tp_sideways_var, font=('Arial', 11)).pack(pady=3)
        
        tk.Label(scrollable_frame, text="ADX 기간 (코인 최적: 10):", bg='#2d2d2d', fg='#ffffff', font=('Arial', 10)).pack(pady=3)
        adx_period_var = tk.IntVar(value=coin.get('adx_period', 10))
        tk.Spinbox(scrollable_frame, from_=5, to=20, textvariable=adx_period_var, font=('Arial', 11)).pack(pady=3)
        
        tk.Label(scrollable_frame, text="💡 팁: 동적 TP 사용 안 하려면 추세장/횡보장 같은 값으로 설정", bg='#2d2d2d', fg='#ffff00', font=('Arial', 9, 'italic')).pack(pady=3)
        
        # SL은 항상 AUTO (고정)
        tk.Label(scrollable_frame, text="손절: AUTO (스위칭) - 고정", bg='#2d2d2d', fg='#00ffff', 
                font=('Arial', 11, 'bold')).pack(pady=10)
        
        # --- UT Bot 설정 ---
        tk.Label(scrollable_frame, text="━━━━━━━━━━━━━━━━━━━━━", bg='#2d2d2d', fg='#666666', font=('Arial', 10)).pack(pady=10)
        tk.Label(scrollable_frame, text="📊 UT Bot 설정", bg='#2d2d2d', fg='#00ffff', font=('Arial', 11, 'bold')).pack(pady=5)
        
        tk.Label(scrollable_frame, text="Key Value (Sensitivity):", bg='#2d2d2d', fg='#ffffff', font=('Arial', 10)).pack(pady=3)
        ut_sens_var = tk.DoubleVar(value=coin.get('ut_sens', 10))
        tk.Entry(scrollable_frame, textvariable=ut_sens_var, font=('Arial', 11)).pack(pady=3)
        
        tk.Label(scrollable_frame, text="ATR Period:", bg='#2d2d2d', fg='#ffffff', font=('Arial', 10)).pack(pady=3)
        ut_atr_var = tk.IntVar(value=coin.get('ut_atr', 5))
        tk.Entry(scrollable_frame, textvariable=ut_atr_var, font=('Arial', 11)).pack(pady=3)
        
        # --- EMA 설정 ---
        tk.Label(scrollable_frame, text="━━━━━━━━━━━━━━━━━━━━━", bg='#2d2d2d', fg='#666666', font=('Arial', 10)).pack(pady=10)
        tk.Label(scrollable_frame, text="📈 EMA 설정", bg='#2d2d2d', fg='#00ff00', font=('Arial', 11, 'bold')).pack(pady=5)
        
        tk.Label(scrollable_frame, text="Fast EMA:", bg='#2d2d2d', fg='#ffffff', font=('Arial', 10)).pack(pady=3)
        ema_fast_var = tk.IntVar(value=coin.get('ema_fast', 34))
        tk.Entry(scrollable_frame, textvariable=ema_fast_var, font=('Arial', 11)).pack(pady=3)
        
        tk.Label(scrollable_frame, text="Slow EMA:", bg='#2d2d2d', fg='#ffffff', font=('Arial', 10)).pack(pady=3)
        ema_slow_var = tk.IntVar(value=coin.get('ema_slow', 55))
        tk.Entry(scrollable_frame, textvariable=ema_slow_var, font=('Arial', 11)).pack(pady=3)
        
        # --- 거래량 필터 설정 ---
        tk.Label(scrollable_frame, text="━━━━━━━━━━━━━━━━━━━━━", bg='#2d2d2d', fg='#666666', font=('Arial', 10)).pack(pady=10)
        tk.Label(scrollable_frame, text="📊 거래량 필터", bg='#2d2d2d', fg='#ffaa00', font=('Arial', 11, 'bold')).pack(pady=5)
        
        # 거래량 필터 활성화
        volume_filter_var = tk.BooleanVar(value=coin.get('volume_filter_enabled', True))
        volume_check = tk.Checkbutton(scrollable_frame, text="거래량 필터 활성화", variable=volume_filter_var,
                                      bg='#2d2d2d', fg='#ffffff', selectcolor='#1e1e1e',
                                      font=('Arial', 10), activebackground='#2d2d2d')
        volume_check.pack(pady=5)
        
        tk.Label(scrollable_frame, text="거래량 배수 (평균 × ?):", bg='#2d2d2d', fg='#ffffff', font=('Arial', 10)).pack(pady=3)
        volume_mult_var = tk.DoubleVar(value=coin.get('volume_multiplier', 1.0))
        tk.Entry(scrollable_frame, textvariable=volume_mult_var, font=('Arial', 11)).pack(pady=3)
        
        tk.Label(scrollable_frame, text="💡 거래량이 평균의 N배 이상일 때만 진입", bg='#2d2d2d', fg='#ffff00', font=('Arial', 9, 'italic')).pack(pady=3)
        tk.Label(scrollable_frame, text="(권장: 1.5 | 보수적: 2.0 | 공격적: 1.2)", bg='#2d2d2d', fg='#aaaaaa', font=('Arial', 8, 'italic')).pack(pady=1)
        
        def save():
            coin['amount'] = amount_var.get()  # 진입금 저장!
            coin['leverage'] = lev_var.get()
            coin['tp'] = tp_var.get()
            coin['sl'] = 0  # AUTO 고정
            
            # 🔥 청산 방식 저장
            if exit_mode_var.get() != coin.get('exit_mode', 'tp'):
                self.set_exit_mode(coin, exit_mode_var.get())
            coin['signal_mode'] = signal_mode_var.get()

            # 🔥 동적 TP 저장
            coin['tp_trend'] = tp_trend_var.get()
            coin['tp_sideways'] = tp_sideways_var.get()
            coin['adx_period'] = adx_period_var.get()
            
            # UT Bot & EMA 설정 저장
            coin['ut_sens'] = ut_sens_var.get()
            coin['ut_atr'] = ut_atr_var.get()
            coin['ema_fast'] = ema_fast_var.get()
            coin['ema_slow'] = ema_slow_var.get()
            
            # 🔥 거래량 필터 저장
            coin['volume_filter_enabled'] = volume_filter_var.get()
            coin['volume_multiplier'] = volume_mult_var.get()
            
            CustomMessageBox.showinfo("저장 완료", "설정이 저장되었습니다!\n\nSL은 AUTO (스위칭)로 고정됩니다.")
            dialog.destroy()
            self.show_coin(coin)
        
        tk.Button(scrollable_frame, text="💾 저장", command=save, bg='#00aa00', fg='#ffffff',
                 font=('Arial', 12, 'bold'), padx=30, pady=10).pack(pady=20)

    
    # ==================== 🎛️ 코인 롱/숏 조작 (화면 버튼·텔레그램 버튼 공용, 창 안 띄움) ====================
    def coin_start_side(self, coin, side):
        """▶️ 시작 — 봇을 새로 만들어 시작하고, 안내 문구를 돌려준다 (네트워크를 쓰므로 화면 스레드 밖에서 부를 것)"""
        key = side.lower()
        
        coin[f'{key}_active'] = True
        if coin.pop('halted_reason', None):     # 정지됐던 코인을 사용자가 다시 시작
            coin.pop('halted_at', None)
            self._refresh_running_state()
        if coin.get('liq_block') == key:        # 직접 ▶️ 시작 = 지금 신호로 바로 들어가도 됨 (청산 후 다음 신호 대기 해제)
            coin['liq_block'] = None
            self._refresh_running_state()
        if coin.pop(f'{key}_paused', None):     # ⏸️ 정지 해제
            self._refresh_running_state()
        
        # 🔄 완전 초기화 (이전 데이터 제거!)
        coin['last_close_time'] = None
        coin['is_entering_long'] = False; coin['is_entering_short'] = False
        coin['is_closing'] = False
        coin['warned_position_exists'] = False
        coin['prev_signals'] = {
            'ut_long': None,
            'ut_short': None,
            'ema_long': None,
            'ema_short': None,
            'long_signal': None,
            'short_signal': None
        }
        
        # 🔥 완전히 새로 시작! (이전 포지션 정보 무시!)
        position = self.api.get_position(coin['symbol'])
        
        if key == 'long':
            coin['roi']['long_entry'] = None
            coin['roi']['long_current'] = 0
            coin['roi']['long_max'] = 0
            coin['roi']['long_min'] = 0
            coin['restart_entry_long'] = None  # 무조건 None!
            coin['chart_entry_long'] = None  # 🔥🔥🔥 차트 진입가도 초기화!
            coin['target_usdt_long'] = 0
            coin['entry_tp_long'] = None
            coin['tp_reached_long'] = False
            coin['entry_fee_long'] = 0  # 🔥 수수료도 초기화!
            
            # 🔥 UI 즉시 업데이트 (화면에 - 표시!)
            def _clear(c=coin):
                try:
                    if 'labels' in c and 'long_current_roi' in c['labels']:
                        c['labels']['long_current_roi'].config(text="현재: -", fg='#ffffff')
                        c['labels']['long_max_roi'].config(text="최고: -")
                        c['labels']['long_min_roi'].config(text="최저: -")
                except Exception as e:
                    print(f"⚠️ UI 업데이트 실패: {e}")
            self._after_ui(_clear)
            
            if position and position['side'] == 'long':
                print(f"[{coin['symbol']}] LONG 시작 - 포지션 있음 (진입가 무시, ROI 0%부터)")
            else:
                print(f"[{coin['symbol']}] LONG 시작 - ROI 0%부터")
                
        else:  # short
            coin['roi']['short_entry'] = None
            coin['roi']['short_current'] = 0
            coin['roi']['short_max'] = 0
            coin['roi']['short_min'] = 0
            coin['restart_entry_short'] = None  # 무조건 None!
            coin['chart_entry_short'] = None  # 🔥🔥🔥 차트 진입가도 초기화!
            coin['target_usdt_short'] = 0
            coin['entry_tp_short'] = None
            coin['tp_reached_short'] = False
            coin['entry_fee_short'] = 0  # 🔥 수수료도 초기화!
            
            # 🔥 UI 즉시 업데이트 (화면에 - 표시!)
            def _clear(c=coin):
                try:
                    if 'labels' in c and 'short_current_roi' in c['labels']:
                        c['labels']['short_current_roi'].config(text="현재: -", fg='#ffffff')
                        c['labels']['short_max_roi'].config(text="최고: -")
                        c['labels']['short_min_roi'].config(text="최저: -")
                except Exception as e:
                    print(f"⚠️ UI 업데이트 실패: {e}")
            self._after_ui(_clear)
            
            if position and position['side'] == 'short':
                print(f"[{coin['symbol']}] SHORT 시작 - 포지션 있음 (진입가 무시, ROI 0%부터)")
            else:
                print(f"[{coin['symbol']}] SHORT 시작 - ROI 0%부터")
        
        if id(coin) not in self.bots:
            self.bots[id(coin)] = {}
        
        # 🔥🔥🔥 기존 봇 완전 정지하고 삭제! (중요!)
        if key in self.bots[id(coin)]:
            print(f"[{coin['symbol']}] {key.upper()} 기존 봇 정지 중...")
            self.bots[id(coin)][key].stop()
            time.sleep(0.5)  # 완전히 정지될 때까지 대기
            del self.bots[id(coin)][key]
            print(f"[{coin['symbol']}] {key.upper()} 기존 봇 삭제 완료")
        
        # 🔥 항상 완전히 새 봇 생성! (excel_callback 추가)
        print(f"[{coin['symbol']}] {key.upper()} 새 봇 생성 중...")
        self.bots[id(coin)][key] = TradingBot(
            self.api, coin,
            lambda msg, pos_type, c=coin: self.add_log(c, pos_type, msg),
            lambda: self.update_stats(coin),
            self.save_trade_to_excel,  # 🔥 엑셀 콜백!
            bot_type=key,
            app=self  # 🔥 App 참조 전달
        )
        self.bots[id(coin)][key].start()
        print(f"[{coin['symbol']}] {key.upper()} 새 봇 시작 완료!")
        
        # 즉시 신호 확인 알림
        df = self.api.get_klines(coin['symbol'], coin['timeframe'])
        if df is not None and len(df) >= 60:
            signals = calc_signals(df, coin)

            if side == 'LONG':
                ut_on = signals.get('ut_position_long', False)
                if ut_on and signals['ema_long']:
                    msg = f"✅ {side} 봇 시작!\n\n현재 진입 조건 충족 상태입니다.\n곧 자동으로 진입됩니다."
                else:
                    ut_status = "✅" if ut_on else "❌"
                    ema_status = "✅" if signals['ema_long'] else "❌"
                    msg = f"✅ {side} 봇 시작!\n\nUT Bot: {ut_status}\nEMA 골든크로스: {ema_status}\n\n조건 충족 시 자동 진입됩니다."
            else:  # SHORT
                ut_on = signals.get('ut_position_short', False)
                if ut_on and signals['ema_short']:
                    msg = f"✅ {side} 봇 시작!\n\n현재 진입 조건 충족 상태입니다.\n곧 자동으로 진입됩니다."
                else:
                    ut_status = "✅" if ut_on else "❌"
                    ema_status = "✅" if signals['ema_short'] else "❌"
                    msg = f"✅ {side} 봇 시작!\n\nUT Bot: {ut_status}\nEMA 데드크로스: {ema_status}\n\n조건 충족 시 자동 진입됩니다."
            
            return msg
        else:
            return f"{side} 봇을 시작합니다!"
    

    def coin_pause_side(self, coin, side):
        """⏸️ 정지 — 새 진입만 멈춤. 봇 스레드는 살려 둬서, 들고 있는 포지션은 계속 관리한다
        (반대 신호 스위칭 청산 · TP 익절). 예전엔 스레드까지 멈춰서 '스위칭만' 모드에선 포지션을 닫을 봇이 없었다."""
        key = side.lower()
        coin[f'{key}_active'] = False
        coin[f'{key}_paused'] = True     # 껐다 켜도(자동 재연결) 정지 유지
        self._refresh_running_state()

        # 🔄 플래그 초기화 (재시작 가능하게!)
        coin['last_close_time'] = None
        coin['is_entering_long'] = False; coin['is_entering_short'] = False
        coin['is_closing'] = False
        coin['warned_position_exists'] = False
        coin['prev_signals'] = {
            'ut_long': None,
            'ut_short': None,
            'ema_long': None,
            'ema_short': None,
            'long_signal': None,
            'short_signal': None
        }
        
        self.add_log(coin, side, f"⏸️ {side} 정지 — 새 진입 안 함 (들고 있는 포지션은 반대 신호/TP 로 계속 청산 관리)")
        return (f"{side} 새 진입을 멈춥니다!\n\n"
                f"들고 있는 {side} 포지션이 있으면 그대로 관리합니다\n(반대 신호 스위칭 청산 · TP 익절).\n\n"
                f"📊 통계는 유지됨\n💡 다시 하려면 '▶️ 시작'")

    def coin_force_stop_side(self, coin, side, wait_next=True):
        """🛑 강제청산 — 포지션만 청산. 봇은 멈추지 않고, 이 방향은 지금 신호가 끝난 뒤 다음 신호(UT+EMA)에서 진입.
        반대 신호는 바로 진입. 진입을 완전히 막는 건 ⏸️ 정지 버튼. (화면 라벨은 화면 스레드에서 바꾼다)"""
        key = side.lower()
        # 청산하는 동안 '청산 중' 표시 — 돌고 있는 봇이 '밖에서 닫힘(수동청산)'으로 오인해 코인을 멈추지 않게
        coin['is_closing'] = True
        coin['is_closing_start'] = t_close = time.time()
        position = self.api.get_position(coin['symbol'])
        if position and position.get('side') != key:
            coin['is_closing'] = False
            other = position['side'].upper()
            return f"{side} 포지션이 없습니다.\n\n지금은 {other} 포지션을 들고 있습니다.\n{other} 쪽 🛑강제청산 버튼을 눌러주세요."
        if not position:
            coin['is_closing'] = False
            self.add_log(coin, side, f"🛑 강제 청산 — {side} 포지션 없음 (봇은 그대로)")
            return f"{side} 포지션이 없습니다.\n\n봇은 그대로 돌아갑니다.\n진입을 막으려면 '⏸️ 정지' 버튼을 눌러주세요."
        if position:
            pnl_usd = position['pnl']
            entry_price = position['entry_price']
            
            # 🔥 현재가 조회
            df = self.api.get_klines(coin['symbol'], coin['timeframe'], limit=1)
            current_price = float(df['close'].iloc[-1]) if df is not None and len(df) > 0 else entry_price
            
            # 🔥 ROI 계산
            if position['side'] == 'long':
                roi_pct = ((current_price - entry_price) / entry_price) * 100 * coin['leverage']
            else:
                roi_pct = ((entry_price - current_price) / entry_price) * 100 * coin['leverage']
            
            # 🔥 수수료 계산
            position_size = coin['amount'] * coin['leverage']
            entry_fee = coin.get(f'entry_fee_{key}', position_size * FEE_RATE)
            close_fee = position_size * FEE_RATE
            total_fee = entry_fee + close_fee
            net_profit = pnl_usd - total_fee
            
            # 통계 업데이트 (순수익 기준!)
            refund_entry_charge(coin, key)  # 진입 때 미리 뺀 수수료는 되돌리고 합계로 한 번만
            if side == 'LONG':
                coin['stats']['long_count'] += 1
                if net_profit > 0:
                    coin['stats']['long_win'] += 1
                else:
                    coin['stats']['long_loss'] += 1
                coin['stats']['long_profit'] += net_profit
                coin['stats']['total_pnl'] += net_profit
                coin['stats']['long_fee'] = coin['stats'].get('long_fee', 0) + total_fee
                coin['stats']['total_fee'] = coin['stats'].get('total_fee', 0) + total_fee
            else:  # SHORT
                coin['stats']['short_count'] += 1
                if net_profit > 0:
                    coin['stats']['short_win'] += 1
                else:
                    coin['stats']['short_loss'] += 1
                coin['stats']['short_profit'] += net_profit
                coin['stats']['total_pnl'] += net_profit
                coin['stats']['short_fee'] = coin['stats'].get('short_fee', 0) + total_fee
                coin['stats']['total_fee'] = coin['stats'].get('total_fee', 0) + total_fee
            
            # ⏸️ '다음 신호 대기'는 청산 주문 **전에** 건다 — 청산 직후 돌고 있던 봇 스레드가
            #    같은 신호로 바로 다시 들어가 버리던 틈 막기 (시험에서 실제로 재진입했음)
            bot = self.bots.get(id(coin), {}).get(key)
            waiting = bool(wait_next and coin.get(f'{key}_active') and bot)   # 🔥강제진입이 부를 땐 대기 안 함
            if waiting:
                bot._set_liq_block(key, why='manual')

            # 청산
            if not self.api.close_position(coin['symbol']):
                coin['is_closing'] = False
                if waiting and coin.get('liq_block') == key:     # 청산 못 했으면 대기도 풀어 둔다
                    coin['liq_block'] = None
                    self._refresh_running_state()
                self.add_log(coin, side, f"❌ 강제 청산 실패 — 다시 누르거나 OKX에서 직접 청산하세요")
                return f"{side} 청산에 실패했습니다.\n\n다시 누르거나 OKX에서 직접 청산해 주세요."
            coin['has_position'] = False
            coin['_cached_position'] = None
            coin['force_hold'] = None
            coin[f'entry_tp_{key}'] = None   # 다른 봇 스레드가 이 청산을 '밖에서 닫힘'으로 다시 기록하지 않게
            coin[f'tp_algo_{key}'] = False

            # 🔥 엑셀 저장
            self.save_trade_to_excel(
                coin=coin,
                position_type=side,
                entry_amount=coin['amount'],
                leverage=coin['leverage'],
                tp_pct=coin.get(f'entry_tp_{key}', 0),
                sl_pct=0,
                roi_pct=roi_pct,
                profit_usdt=pnl_usd if pnl_usd > 0 else 0,
                loss_usdt=abs(pnl_usd) if pnl_usd < 0 else 0,
                entry_fee=entry_fee,
                close_fee=close_fee,
                total_fee=total_fee,
                net_profit=net_profit,
                trade_type='강제청산'
            )
            
            # 로그 (먼저 추정값, 몇 초 뒤 OKX 실제 값)
            profit_sign = '+' if net_profit >= 0 else '-'
            self.add_log(coin, side, f"🛑 강제 청산!")
            self.add_log(coin, side, f"   (추정) 수익: ${pnl_usd:.2f} | 수수료: -${total_fee:.3f} | 순수익: {profit_sign}${abs(net_profit):.2f}")

            def _actual_log(c=coin, sd=side):
                try:
                    time.sleep(1)
                    bd = self.api.get_last_trade_info(c['symbol'])
                    if not bd or not bd.get('realized_pnl'):
                        return
                    fund = None
                    if bd.get('open_time') and bd.get('close_time'):
                        fund = self.api.get_funding_between(c['symbol'], bd['open_time'], bd['close_time'])
                    net = bd['realized_pnl'] - bd['commission'] + (fund or 0)
                    self.add_log(c, sd, f"   📊 OKX 실제: 실현 ${bd['realized_pnl']:+.2f} | 수수료 -${bd['commission']:.3f}"
                                       + (f" | 펀딩 {'+' if fund > 0 else '-'}${abs(fund):.3f}" if fund else "")
                                       + f" | 순수익 {'+' if net >= 0 else '-'}${abs(net):.2f}")
                except Exception as e:
                    print(f"[강제청산 실제값 조회 실패] {e}")
            threading.Thread(target=_actual_log, daemon=True).start()
            
            # 통계 업데이트
            self.update_stats(coin)

        # ▶️ 봇은 멈추지 않는다 — 이 방향은 지금 신호가 끝난 뒤 다음 신호에서 진입 (진짜 멈추려면 ⏸️ 정지)
        #    (대기는 위에서 청산 주문 전에 이미 걸었음)

        # '청산 중' 표시는 몇 초 뒤 해제 (그 사이 다른 봇 스레드가 옛 포지션 값을 읽어 와도 수동청산으로 오인하지 않게)
        def _release(c=coin, t0=t_close):
            time.sleep(5)
            if c.get('is_closing_start') == t0:
                c['is_closing'] = False
        threading.Thread(target=_release, daemon=True).start()
        
        # 🔥 ROI 초기화 ("-"로 표시)
        def _clear_roi_labels(c=coin, k=key):
            try:
                if 'labels' in c and f'{k}_current_roi' in c['labels']:
                    c['labels'][f'{k}_current_roi'].config(text="현재: -", fg='#ffffff')
                    c['labels'][f'{k}_max_roi'].config(text="최고: -")
                    c['labels'][f'{k}_min_roi'].config(text="최저: -")
            except tk.TclError:
                pass
        self._after_ui(_clear_roi_labels)
        
        # 🔥 ROI 데이터 초기화 (다음 진입을 위해)
        if key == 'long':
            coin['roi']['long_entry'] = None
            coin['roi']['long_current'] = 0
            coin['roi']['long_max'] = 0
            coin['roi']['long_min'] = 0
            coin['restart_entry_long'] = None
            coin['target_usdt_long'] = 0
            coin['entry_tp_long'] = None
            coin['tp_reached_long'] = False
            coin['entry_fee_long'] = 0
            coin['chart_entry_long'] = None
        else:  # short
            coin['roi']['short_entry'] = None
            coin['roi']['short_current'] = 0
            coin['roi']['short_max'] = 0
            coin['roi']['short_min'] = 0
            coin['restart_entry_short'] = None
            coin['target_usdt_short'] = 0
            coin['entry_tp_short'] = None
            coin['tp_reached_short'] = False
            coin['entry_fee_short'] = 0
            coin['chart_entry_short'] = None
        
        # 플래그 초기화
        coin['last_close_time'] = time.time()   # 청산 직후 2초는 재진입 안 함 (봇 청산과 같게)
        coin['is_entering_long'] = False; coin['is_entering_short'] = False
        coin['warned_position_exists'] = False
        coin['prev_signals'] = {
            'ut_long': None,
            'ut_short': None,
            'ema_long': None,
            'ema_short': None,
            'long_signal': None,
            'short_signal': None
        }
        
        if waiting:
            return (f"{side} 포지션 청산 완료!\n📝 거래 기록 저장됨\n\n"
                    f"봇은 멈추지 않습니다.\n지금 {side} 신호에서는 다시 안 들어가고,\n"
                    f"신호가 끝난 뒤 다음 신호(UT+EMA)가 뜨면 진입합니다.\n반대 신호는 바로 진입합니다.\n\n"
                    f"진입을 완전히 막으려면 '⏸️ 정지' 버튼을 눌러주세요.")
        return f"{side} 포지션 청산 완료!\n📝 거래 기록 저장됨\n\n{side} 봇은 정지 상태라 진입하지 않습니다.\n다시 하려면 '▶️ 시작' 버튼을 눌러주세요."

    def create_panel(self, parent, coin, side):
        color = '#1a3d1a' if side == 'LONG' else '#3d1a1a'
        fg_color = '#00ff00' if side == 'LONG' else '#ff0000'
        
        panel = tk.LabelFrame(parent, text=f"{'🟢' if side == 'LONG' else '🔴'} {side}",
                             bg=color, fg=fg_color, font=('Arial', 12, 'bold'))
        panel.pack(side='left', fill='both', expand=True, padx=5)
        
        content = tk.Frame(panel, bg=color)
        content.pack(padx=10, pady=10, fill='both', expand=True)
        
        # 신호 상태
        sig_frame = tk.LabelFrame(content, text="진입 신호", bg=color, fg='#ffffff', font=('Arial', 10))
        sig_frame.pack(fill='x', pady=5)
        
        ut_label = tk.Label(sig_frame, text="UT: ⚪ OFF", bg=color, fg='#888888', font=('Arial', 10, 'bold'))
        ut_label.pack(pady=2)
        
        ema_label = tk.Label(sig_frame, text="EMA: ⚪ OFF", bg=color, fg='#888888', font=('Arial', 10, 'bold'))
        ema_label.pack(pady=2)
        
        status_label = tk.Label(sig_frame, text="⏸️ 대기중", bg=color, fg='#ffaa00', font=('Arial', 11, 'bold'))
        status_label.pack(pady=5)
        
        key = side.lower()
        if 'labels' not in coin:
            coin['labels'] = {}
        coin['labels'][f'{key}_ut'] = ut_label
        coin['labels'][f'{key}_ema'] = ema_label
        coin['labels'][f'{key}_status'] = status_label
        
        # 📊 실시간 ROI 표시
        roi_frame = tk.LabelFrame(content, text="📊 실시간 ROI", bg=color, fg='#ffffff', font=('Arial', 10))
        roi_frame.pack(fill='x', pady=5)
        
        current_roi_label = tk.Label(roi_frame, text="현재: -", bg=color, fg='#ffffff', font=('Arial', 11, 'bold'))
        current_roi_label.pack(pady=2)
        
        max_roi_label = tk.Label(roi_frame, text="최고: -", bg=color, fg='#00ff00', font=('Arial', 9))
        max_roi_label.pack(pady=1)
        
        min_roi_label = tk.Label(roi_frame, text="최저: -", bg=color, fg='#ff0000', font=('Arial', 9))
        min_roi_label.pack(pady=1)
        
        coin['labels'][f'{key}_current_roi'] = current_roi_label
        coin['labels'][f'{key}_max_roi'] = max_roi_label
        coin['labels'][f'{key}_min_roi'] = min_roi_label
        
        # 버튼
        btn_frame = tk.Frame(content, bg=color)
        btn_frame.pack(fill='x', pady=10)
        
        def start():
            def _start_thread():
                msg = self.coin_start_side(coin, side)
                self.root.after(0, lambda: CustomMessageBox.showinfo("봇 시작", msg))
            # 스레드로 실행 (UI 프리즈 방지)
            threading.Thread(target=_start_thread, daemon=True).start()

        def pause():
            CustomMessageBox.showinfo("정지", self.coin_pause_side(coin, side))

        def force_stop():
            if CustomMessageBox.askyesno("강제 청산", f"{side} 포지션을 시장가로 청산하시겠습니까?\n\n"
                                         f"※ 봇은 멈추지 않습니다 — 지금 {side} 신호가 끝난 뒤\n   다음 신호(UT+EMA)가 뜨면 다시 진입\n"
                                         f"※ 진입을 완전히 막으려면 '⏸️ 정지' 버튼"):
                CustomMessageBox.showinfo("강제 청산", self.coin_force_stop_side(coin, side))

        def force_entry():
            if CustomMessageBox.askyesno("강제 진입", 
                f"{side} 포지션을 강제로 진입하시겠습니까?\n\n※ 기존 포지션이 있으면 청산 후 진입합니다.\n※ 신호 무시하고 즉시 진입합니다.\n※ 통계에 포함됩니다."):
                
                # 🔥 0단계: 잔여 TP 주문 정리
                try:
                    self.api.cancel_all_orders(coin['symbol'])
                except Exception:
                    pass

                # 🔥 1단계: 기존 포지션 청산! — 🛑강제청산과 같은 방식으로 (거래 기록 남기고, 봇이 '수동청산'으로 오인해 코인을 멈추지 않게)
                position = self.api.get_position(coin['symbol'])
                if position:
                    print(f"[{coin['symbol']}] 기존 포지션 발견 → 청산 후 진입")
                    try:
                        r = self.coin_force_stop_side(coin, position['side'].upper(), wait_next=False)
                    except Exception as e:
                        r = f"실패: {e}"
                    if '실패' in r:
                        print(f"[{coin['symbol']}] 청산 실패 - 강제 진입 취소")
                        CustomMessageBox.showwarning("강제 진입 실패", "기존 포지션 청산 실패!\n\n다시 시도하세요.")
                        return
                    coin['is_closing'] = True       # 새 진입 끝날 때까지 '청산 중' 유지 (아래에서 해제)
                    coin['is_closing_start'] = time.time()
                    time.sleep(1)
                coin['liq_block'] = None            # 강제진입 = 지금 들어가겠다는 뜻 → '다음 신호 대기' 해제
                self._refresh_running_state()
                
                # 🔥 2단계: ROI 완전 초기화 (청산 여부 무관)
                if side == 'LONG':
                    coin['roi']['long_entry'] = None
                    coin['roi']['long_current'] = 0
                    coin['roi']['long_max'] = 0
                    coin['roi']['long_min'] = 0
                    coin['restart_entry_long'] = None
                    coin['target_usdt_long'] = 0
                    coin['entry_tp_long'] = None
                    coin['tp_reached_long'] = False
                    print(f"[{coin['symbol']}] LONG ROI 초기화 완료 (0%부터)")
                else:  # SHORT
                    coin['roi']['short_entry'] = None
                    coin['roi']['short_current'] = 0
                    coin['roi']['short_max'] = 0
                    coin['roi']['short_min'] = 0
                    coin['restart_entry_short'] = None
                    coin['target_usdt_short'] = 0
                    coin['entry_tp_short'] = None
                    coin['tp_reached_short'] = False
                    print(f"[{coin['symbol']}] SHORT ROI 초기화 완료 (0%부터)")
                
                # 🔥 3단계: 격리 모드 설정 (고정)
                self.api.set_margin_type(coin['symbol'], 'ISOLATED')
                
                # 레버리지 설정
                self.api.set_leverage(coin['symbol'], coin['leverage'])
                
                # 현재가 가져오기
                df = self.api.get_klines(coin['symbol'], coin['timeframe'], limit=1)
                if df is not None and len(df) > 0:
                    current_price = float(df['close'].iloc[-1])
                    
                    # 수량 계산 (정확하게!)
                    qty = (coin['amount'] * coin['leverage']) / current_price
                    
                    # 🔥 코인별 소수점 = OKX 거래소 정보(stepSize) 그대로
                    _, qty = self.api.round_qty(coin['symbol'], qty)
                    min_qty = self.api.min_qty(coin['symbol'])
                    
                    # 최소 주문량 체크
                    if qty < min_qty:
                        CustomMessageBox.showwarning("주문 불가", 
                            f"주문 금액이 너무 작습니다!\n\n"
                            f"현재 수량: {qty}\n"
                            f"최소 수량: {min_qty}\n\n"
                            f"진입금을 늘리거나 레버리지를 높이세요.")
                        return
                    
                    # 🔥 4단계: 주문 (강제 진입!)
                    order_side = 'BUY' if side == 'LONG' else 'SELL'
                    order = self.api.create_order(coin['symbol'], order_side, qty)
                    
                    if order:
                        # 진입 시간 기록
                        coin['entry_time'] = time.time()
                        
                        # 🔥 동적 TP 계산 (강제 진입도 동적 TP 사용, ADX는 1시간봉!)
                        try:
                            adx_interval = coin.get('adx_interval', '1h')
                            df_full = self.api.get_klines(coin['symbol'], adx_interval, limit=100)
                            if df_full is None or len(df_full) < 50:
                                df_full = self.api.get_klines(coin['symbol'], coin['timeframe'], limit=100)
                            if df_full is not None and len(df_full) >= 50:
                                adx_period = coin.get('adx_period', 10)
                                adx_value = Indicators.calculate_adx(df_full[:-1], period=adx_period)
                                
                                if adx_value >= 21:
                                    dynamic_tp = coin.get('tp_trend', 1.5)  # ✅ 1.5%
                                    market_type = '추세장'
                                else:
                                    dynamic_tp = coin.get('tp_sideways', 1.2)  # ✅ 1.2%
                                    market_type = '횡보장'
                                
                                # 진입 시점 TP 저장 (LONG/SHORT 분리!)
                                if side == 'LONG':
                                    coin['entry_tp_long'] = dynamic_tp
                                else:
                                    coin['entry_tp_short'] = dynamic_tp
                            else:
                                dynamic_tp = coin.get('tp', 0.3)
                                market_type = '기본'
                                adx_value = 0
                                if side == 'LONG':
                                    coin['entry_tp_long'] = dynamic_tp
                                else:
                                    coin['entry_tp_short'] = dynamic_tp
                        except:
                            dynamic_tp = coin.get('tp', 0.3)
                            market_type = '기본'
                            adx_value = 0
                            if side == 'LONG':
                                coin['entry_tp_long'] = dynamic_tp
                            else:
                                coin['entry_tp_short'] = dynamic_tp
                        
                        # 로그 (동적 TP 사용)
                        target_roi = dynamic_tp * coin['leverage']
                        
                        # 🔥 목표 USDT 계산 (LONG/SHORT 분리!)
                        target_usdt = float(qty) * float(current_price) * (dynamic_tp / 100)  # 실제 주문금액 × TP%
                        if side == 'LONG':
                            coin['target_usdt_long'] = target_usdt  # 저장!
                        else:
                            coin['target_usdt_short'] = target_usdt  # 저장!
                        
                        # 🔥 order response에서 평균 체결가 가져오기!
                        filled_price = None
                        
                        # 1차 시도: order response에서 직접 가져오기
                        if order and 'avgPrice' in order and order['avgPrice']:
                            filled_price = float(order['avgPrice'])
                            print(f"[{coin['symbol']}] 강제 진입 체결가: ${filled_price:.2f}")
                        
                        # 2차 시도: order 정보 재조회
                        if not filled_price and order and 'orderId' in order:
                            try:
                                time.sleep(0.5)  # 0.5초 대기
                                order_info = self.api.get_order(coin['symbol'], order['orderId'])
                                if order_info and 'avgPrice' in order_info and order_info['avgPrice']:
                                    filled_price = float(order_info['avgPrice'])
                                    print(f"[{coin['symbol']}] 강제 진입 체결가: ${filled_price:.2f} (재조회)")
                            except Exception as e:
                                print(f"[{coin['symbol']}] order 재조회 실패: {e}")
                        
                        # 3차 시도: 체결 내역(fills)에서 계산
                        if not filled_price and order and 'fills' in order and order['fills']:
                            try:
                                total_qty = sum(float(fill['qty']) for fill in order['fills'])
                                total_cost = sum(float(fill['price']) * float(fill['qty']) for fill in order['fills'])
                                if total_qty > 0:
                                    filled_price = total_cost / total_qty
                                    print(f"[{coin['symbol']}] 강제 진입 체결가: ${filled_price:.2f} (fills 계산)")
                            except Exception as e:
                                print(f"[{coin['symbol']}] fills 계산 실패: {e}")
                        
                        # 출력 (체결가를 못 가져왔을 경우)
                        if not filled_price:
                            print(f"[{coin['symbol']}] 강제 진입 완료 (체결가 조회 실패 - position에서 확인 예정)")
                        
                        # 🔥 수수료 계산 (진입만)
                        position_size = float(qty) * float(current_price)   # 실제 주문금액 (수량 단위 반영)
                        entry_fee = position_size * self.api.fee_rate()     # 진입 수수료 (실제 수수료율)
                        
                        # 🔥 has_position + 캐시 설정 (봇 루프 연동!)
                        coin['has_position'] = True
                        # 🔥 지금 켜져 있는 반대 신호로 바로 되돌리지 않게 (그 신호가 꺼졌다 다시 켜지면 스위칭)
                        coin['force_hold'] = side.lower()
                        coin['_force_hold_logged'] = False
                        self._refresh_running_state()
                        

                        # 🔥 수수료를 통계에 반영!
                        if side == 'LONG':
                            coin['entry_fee_long'] = entry_fee
                            coin['stats']['long_fee'] = coin['stats'].get('long_fee', 0) + entry_fee
                        else:
                            coin['entry_fee_short'] = entry_fee
                            coin['stats']['short_fee'] = coin['stats'].get('short_fee', 0) + entry_fee
                        coin['stats']['total_fee'] = coin['stats'].get('total_fee', 0) + entry_fee
                        coin['stats']['total_pnl'] = coin['stats'].get('total_pnl', 0) - entry_fee
                        coin[f'_fee_charged_{side.lower()}'] = entry_fee  # 청산 때 중복 차감 방지용
                        
                        # 🔥🔥🔥 거래소 TP 주문 등록 (설정가 도달 시 거래소가 즉시 청산!)
                        #   🔁 '스위칭만' 이면 걸지 않는다 (반대 신호까지 보유)
                        switch_only = coin.get('exit_mode', 'tp') == 'switch'
                        coin[f'tp_algo_{side.lower()}'] = False
                        if switch_only:
                            self.add_log(coin, side, f"   🔁 청산 방식: 스위칭만 → TP 주문 없음 (반대신호까지 보유)")
                        else:
                            try:
                                tp_base = filled_price or current_price
                                if side == 'LONG':
                                    tp_price = tp_base * (1 + dynamic_tp / 100)
                                else:
                                    tp_price = tp_base * (1 - dynamic_tp / 100)
                                tp_result = self.api.create_tp_order(coin['symbol'], side.lower(), tp_price)
                                if tp_result:
                                    coin[f'tp_algo_{side.lower()}'] = True
                                    self.add_log(coin, side, f"   📌 거래소 TP 주문 등록: ${self.api.round_price(coin['symbol'], tp_price)}")
                                else:
                                    self.add_log(coin, side, f"   ⚠️ TP 주문 등록 실패 → 봇 폴링으로 익절 처리")
                            except Exception as e:
                                print(f"[{coin['symbol']}] 강제 진입 TP 주문 오류: {e}")

                        self.add_log(coin, side, f"🔥 강제 진입! ${fmt_px(current_price)} | {qty}개 | {coin['timeframe']} | {coin['leverage']}x")
                        if market_type != '기본':
                            self.add_log(coin, side, f"   📊 ADX: {adx_value:.1f} ({market_type}) → TP {dynamic_tp}%")
                        if not switch_only:
                            self.add_log(coin, side, f"   🎯 TP: 가격+{dynamic_tp:.2f}% → ROI +{target_roi:.2f}% → 💰 ${target_usdt:.2f}")
                        self.add_log(coin, side, f"   💸 진입 수수료: ${entry_fee:.3f} ({FEE_RATE*100:.2f}%) (청산 시 합산)")
                        self.add_log(coin, side, f"   🛡️ SL: AUTO (스위칭)")
                        
                        # 신호 초기화 (자동 청산 가능하게)
                        coin['prev_signals'] = {
                            'ut_long': False,
                            'ut_short': False,
                            'ema_long': False,
                            'ema_short': False,
                            'long_signal': False,
                            'short_signal': False
                        }
                        
                        # 🔥 청산 관련 플래그 초기화
                        coin['is_closing'] = False
                        coin['is_entering_long'] = False; coin['is_entering_short'] = False
                        coin['last_close_time'] = None
                        
                        # 🔥 해당 side의 봇이 실행 중이 아니면 자동 시작
                        key = side.lower()
                        if not coin.get(f'{key}_active'):
                            coin[f'{key}_active'] = True
                            
                            # 봇 생성 및 시작
                            if id(coin) not in self.bots:
                                self.bots[id(coin)] = {}
                            
                            if key not in self.bots[id(coin)]:
                                self.bots[id(coin)][key] = TradingBot(
                                    self.api, coin,
                                    lambda msg, pos_type, c=coin: self.add_log(c, pos_type, msg),
                                    lambda: self.update_stats(coin),
                                    self.save_trade_to_excel,  # 🔥 엑셀 콜백!
                                    bot_type=key,
                                    app=self  # 🔥 App 참조 전달
                                )
                            
                            # 봇 시작 (ROI 업데이트를 위해 필수!)
                            self.bots[id(coin)][key].start()
                            print(f"[{coin['symbol']}] 강제 진입 후 {side} 봇 자동 시작 (ROI 0%부터)")
                        
                        CustomMessageBox.showinfo("강제 진입", "강제 진입 완료!\n\n자동 익절/손절이 작동합니다.")
                    else:
                        CustomMessageBox.showwarning("진입 실패", "주문 실패!\n\nAPI 오류를 확인하세요.")
                else:
                    CustomMessageBox.showwarning("진입 실패", "가격 정보를 가져올 수 없습니다!")
        
        # 버튼 가로 1줄 배치
        tk.Button(btn_frame, text="▶️시작", command=start, bg='#00aa00' if side == 'LONG' else '#aa0000',
                 fg='#ffffff', font=('Arial', 9, 'bold'), padx=8, pady=5).pack(side='left', padx=2)
        tk.Button(btn_frame, text="⏸️정지", command=pause, bg='#666666', fg='#ffffff',
                 font=('Arial', 9, 'bold'), padx=8, pady=5).pack(side='left', padx=2)
        tk.Button(btn_frame, text="🔥강제진입", command=force_entry, bg='#0066cc', fg='#ffffff',
                 font=('Arial', 9, 'bold'), padx=8, pady=5).pack(side='left', padx=2)
        tk.Button(btn_frame, text="🛑강제청산", command=force_stop, bg='#ff6600', fg='#ffffff',
                 font=('Arial', 9, 'bold'), padx=8, pady=5).pack(side='left', padx=2)
        
        # 로그
        log_frame = tk.LabelFrame(content, text="📋 로그", bg=color, fg='#ffffff', font=('Arial', 10))
        log_frame.pack(fill='both', expand=True, pady=5)
        
        # 스크롤바 추가
        scroll_frame = tk.Frame(log_frame, bg='#1e1e1e')
        scroll_frame.pack(fill='both', expand=True, padx=5, pady=5)
        
        scrollbar = tk.Scrollbar(scroll_frame)
        scrollbar.pack(side='right', fill='y')
        
        log_text = tk.Text(scroll_frame, height=45, bg='#1e1e1e', fg='#ffffff', font=('Arial', 9),
                          yscrollcommand=scrollbar.set, wrap='word')
        log_text.pack(side='left', fill='both', expand=True)
        scrollbar.config(command=log_text.yview)
        
        coin['labels'][f'{key}_log'] = log_text
        
        # 저장된 로그 복원 (전부 복원!)
        log_list = coin.get(f'{key}_logs', [])
        for log_msg in log_list:  # 전체 로그
            log_text.insert('end', log_msg + '\n')
        
        # 자동 스크롤 (맨 아래로)
        log_text.see('end')
    
    def _set_fee_funding_labels(self, total_fee):
        """맨 위 수수료·펀딩비 표시. 수수료에는 '아직 보유 중인 포지션의 진입 수수료'도 들어 있다고 알려준다."""
        coins = list(self.coins)
        open_n = sum(int(c['stats'].get('open_count', 0) or 0) for c in coins)
        open_fee = sum(float(c['stats'].get('open_fee', 0) or 0) for c in coins)
        fee_txt = f"💸 수수료: -${total_fee:.2f}"
        if open_n:
            fee_txt += f"  (보유 중 {open_n}개 진입분 ${open_fee:.2f} 포함)"
        self.global_fee_label.config(text=fee_txt, fg='#ff6666')
        fund = sum(float(c['stats'].get('funding_total', 0) or 0) for c in coins)
        lbl = getattr(self, 'global_funding_label', None)
        if lbl is not None:
            if abs(fund) < 0.005:
                lbl.config(text="💰 펀딩비: $0.00", fg='#aaaaaa')
            elif fund < 0:
                lbl.config(text=f"💰 펀딩비: -${abs(fund):.2f} (낸 돈, 순수익에 포함)", fg='#ff6666')
            else:
                lbl.config(text=f"💰 펀딩비: +${fund:.2f} (받은 돈, 순수익에 포함)", fg='#00ff00')

    def update_stats(self, coin):
        """진입·청산 뒤 불린다 → 화면 갱신 + OKX 기록으로 다시 맞추기 요청."""
        self._refresh_stats_ui(coin)
        self._wake_stats_sync(coin)

    def _refresh_stats_ui(self, coin):
        """코인별 통계 화면만 다시 그린다 (스레드 안전!)"""
        def _do_update():
            try:
                stats = coin['stats']
                if 'stats_label' in coin and coin['stats_label'].winfo_exists():
                    total_pnl = stats['total_pnl']
                    total_fee = stats.get('total_fee', 0)
                    pnl_color = '#00ff00' if total_pnl >= 0 else '#ff0000'
                    pnl_sign = '+' if total_pnl >= 0 else ''
                    long_total = stats['long_count']
                    long_win = stats['long_win']
                    long_loss = stats['long_loss']
                    long_fee = stats.get('long_fee', 0)
                    long_pnl_sign = '+' if stats['long_profit'] >= 0 else ''
                    short_total = stats['short_count']
                    short_win = stats['short_win']
                    short_loss = stats['short_loss']
                    short_fee = stats.get('short_fee', 0)
                    short_pnl_sign = '+' if stats['short_profit'] >= 0 else ''
                    fund = stats.get('funding_total', 0) or 0
                    fund_txt = f" | 펀딩: {'+' if fund >= 0 else '-'}${abs(fund):.2f}" if fund else ""
                    stats_text = (f"순수익: {pnl_sign}${total_pnl:.2f} | 수수료: -${total_fee:.2f}{fund_txt}\n"
                                f"L:{long_total}회 (익{long_win}/손{long_loss}) {long_pnl_sign}${stats['long_profit']:.2f} (수수료 -${long_fee:.2f})\n"
                                f"S:{short_total}회 (익{short_win}/손{short_loss}) {short_pnl_sign}${stats['short_profit']:.2f} (수수료 -${short_fee:.2f})")
                    coin['stats_label'].config(text=stats_text, fg=pnl_color)
                total_pnl = sum(c['stats']['total_pnl'] for c in self.coins)
                total_fee = sum(c['stats'].get('total_fee', 0) for c in self.coins)
                total_trades = sum(c['stats']['long_count'] + c['stats']['short_count'] for c in self.coins)
                total_wins = sum(c['stats']['long_win'] + c['stats']['short_win'] for c in self.coins)
                self.global_stats['total_pnl'] = total_pnl
                self.global_stats['total_fee'] = total_fee
                self.global_stats['total_trades'] = total_trades
                self.global_stats['total_wins'] = total_wins
                pnl_color = '#00ff00' if total_pnl >= 0 else '#ff0000'
                pnl_sign = '+' if total_pnl >= 0 else ''
                win_rate = (total_wins / total_trades * 100) if total_trades > 0 else 0
                self.global_pnl_label.config(text=f"📊 순수익: {pnl_sign}${total_pnl:.2f}", fg=pnl_color)
                self._set_fee_funding_labels(total_fee)
                self.global_trades_label.config(text=f"거래: {total_trades}회 | 승률: {win_rate:.1f}%")
            except Exception as e:
                print(f"통계 업데이트 오류: {e}")
        try:
            self.root.after(0, _do_update)
        except:
            pass
    
    def add_log(self, coin, side, message):
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        log_line = f"[{timestamp}] {message}"
        tg = getattr(self, 'telegram', None)
        if tg is not None:
            try:
                tg.on_log(coin, side, message)     # 📱 진입·익절·스위칭·청산·오류 줄은 텔레그램 알림
            except Exception:
                pass
        
        key = side.lower()
        
        # 🔥 무조건 리스트에 저장!
        log_key = f'{key}_logs'
        if log_key not in coin:
            coin[log_key] = []
        coin[log_key].append(log_line)
        # 🧹 오래된 로그 정리 — 몇 주씩 켜둬도 메모리가 계속 늘지 않게
        #    (거래 기록은 엑셀에 따로 남으므로 화면 로그는 최근 것만 있으면 됨)
        if len(coin[log_key]) > MAX_LOG_LINES:
            del coin[log_key][:-MAX_LOG_LINES]

        # 🔥 UI가 있으면 실시간 업데이트
        def update_ui():
            if 'labels' in coin and f'{key}_log' in coin['labels']:
                try:
                    log = coin['labels'][f'{key}_log']
                    log.insert('end', log_line + '\n')
                    lines = int(log.index('end-1c').split('.')[0])
                    if lines > MAX_LOG_LINES:
                        log.delete('1.0', f'{lines - MAX_LOG_LINES}.0')
                    log.see('end')
                except:
                    pass
        
        # 메인 스레드에서 실행
        try:
            self.root.after(0, update_ui)
        except:
            pass
    
    def update_signals(self, coin):
        try:
            # 위젯이 삭제되었는지 확인
            if 'usdt_label' in coin:
                try:
                    coin['usdt_label'].winfo_exists()
                except:
                    # 위젯이 삭제됨 - 업데이트 중지
                    return
            
            # 🔥 잔고 조회 최적화 (5초마다만)
            current_time = time.time()
            if not hasattr(self, '_last_balance_update'):
                self._last_balance_update = {}
            if coin['symbol'] not in self._last_balance_update or current_time - self._last_balance_update[coin['symbol']] > 5:
                balance = self.api.get_balance()
                coin['_cached_balance'] = balance
                self._last_balance_update[coin['symbol']] = current_time
            else:
                balance = coin.get('_cached_balance', 0)
            
            if 'usdt_label' in coin:
                try:
                    coin['usdt_label'].config(text=f"💰 ${balance:,.0f}")
                except:
                    return
            
            df = self.api.get_klines(coin['symbol'], coin['timeframe'])
            if df is not None and len(df) >= 60:
                # 🔥 화면도 봇과 '같은 봉'으로 계산한다.
                #    (예전엔 화면은 항상 완성봉, 봇은 즉시 모드라 진행 중 봉을 봐서
                #     화면엔 '진입 조건 충족'인데 봇은 안 들어가는 일이 생겼다)
                df_closed = df[:-1] if coin.get('signal_mode', SIGNAL_MODE) == 'confirmed' else df
                signals = calc_signals(df, coin)

                # 🔥 현재가는 최신 데이터 사용
                current_price = df['close'].iloc[-1]
                
                # 현재가 표시 (실시간 가격)
                if 'price_label' in coin:
                    try:
                        coin['price_label'].config(text=f"💵 ${current_price:,.0f}")
                    except:
                        return
                
                # 디버깅 정보는 제거됨
                
                # UT Bot 상태 표시 (짧게)
                if 'ut_status_label' in coin:
                    try:
                        # 🔥 ut_position 사용 (현재 UT Bot 상태)
                        if signals.get('ut_position_long', False):
                            ut_text = "🤖 🟢L"
                            ut_color = '#00ff00'
                        elif signals.get('ut_position_short', False):
                            ut_text = "🤖 🔴S"
                            ut_color = '#ff0000'
                        else:
                            ut_text = "🤖 ⚪"
                            ut_color = '#aaaaaa'
                        
                        coin['ut_status_label'].config(text=ut_text, fg=ut_color)
                    except:
                        return
                
                # EMA 상태 표시 (짧게)
                if 'ema_status_label' in coin:
                    try:
                        ema_diff = signals['ema_fast_val'] - signals['ema_slow_val']
                        
                        if signals['ema_long']:
                            ema_text = f"📈 🟢G"
                            ema_color = '#00ff00'
                        elif signals['ema_short']:
                            ema_text = f"📉 🔴D"
                            ema_color = '#ff0000'
                        else:
                            ema_text = "📊 ⚪"
                            ema_color = '#aaaaaa'
                        
                        coin['ema_status_label'].config(text=ema_text, fg=ema_color)
                    except:
                        return
                
                # 🔥 ADX 막대바 업데이트 (1시간봉 기준, 60초 캐시 - 봇과 공유)
                if 'adx_canvas' in coin:
                    try:
                        adx_period = coin.get('adx_period', 10)
                        adx_interval = coin.get('adx_interval', '1h')
                        _cache = coin.get('_adx_htf_cache')
                        if _cache and (time.time() - _cache[1]) < 60:
                            adx_value = _cache[0]
                        else:
                            df_adx = df_closed
                            if adx_interval and adx_interval != coin.get('timeframe'):
                                df_h = self.api.get_klines(coin['symbol'], adx_interval)
                                if df_h is not None and len(df_h) > adx_period + 5:
                                    df_adx = df_h[:-1]
                            adx_value = Indicators.calculate_adx(df_adx, period=adx_period)
                            coin['_adx_htf_cache'] = (adx_value, time.time())
                        
                        # 시장 타입 결정
                        if adx_value >= 21:
                            market_type = '추세장'
                            market_color = '#00ff00'
                            current_tp = coin.get('tp_trend', 1.5)  # ✅ 1.5%
                        else:
                            market_type = '횡보장'
                            market_color = '#ffaa00'
                            current_tp = coin.get('tp_sideways', 1.2)  # ✅ 1.2%
                        
                        # ADX 값 라벨 업데이트
                        coin['adx_value_label'].config(text=f"{adx_value:.1f}", fg=market_color)
                        
                        # 시장 타입 라벨 업데이트
                        coin['market_type_label'].config(text=f"({market_type})", fg=market_color)
                        
                        # 🔥 TP 라벨 업데이트 (동적 TP 값 표시)
                        coin['dynamic_tp_label'].config(text="TP: 없음 (스위칭만)" if coin.get('exit_mode', 'tp') == 'switch'
                                                        else f"TP: {current_tp}%")
                        
                        # 막대바 그리기
                        canvas = coin['adx_canvas']
                        canvas.delete('all')
                        
                        # 배경
                        canvas.create_rectangle(0, 0, 200, 20, fill='#1e1e1e', outline='')
                        
                        # ADX 범위: 0~50 (50 이상은 50으로 표시)
                        bar_width = min(adx_value / 50.0 * 200, 200)
                        
                        # 색상 결정
                        if adx_value >= 21:
                            bar_color = '#00ff00'  # 추세장 (초록)
                        else:
                            bar_color = '#ffaa00'  # 횡보장 (주황)
                        
                        # 막대 그리기
                        if bar_width > 0:
                            canvas.create_rectangle(0, 0, bar_width, 20, fill=bar_color, outline='')
                        
                        # 경계선 (25 표시)
                        boundary_x = 25 / 50.0 * 200  # 25는 전체의 50%
                        canvas.create_line(boundary_x, 0, boundary_x, 20, fill='#ffffff', width=1, dash=(2, 2))
                        
                    except Exception as e:
                        print(f"ADX 업데이트 오류: {e}")
                
                # 🔥 Volume 막대바 업데이트 (로컬 함수 사용)
                if 'volume_canvas' in coin:
                    try:
                        # Volume 정보 가져오기 (완성된 봉 기준!)
                        volume_info = get_volume_info_local(df_closed)
                        current_volume = volume_info['current']
                        avg_volume = volume_info['average']
                        ratio = volume_info['ratio']
                        
                        # Volume 배수 설정 가져오기
                        volume_multiplier = coin.get('volume_multiplier', 1.0)
                        
                        # 데이터가 없거나 비정상일 때
                        if ratio == 0 or avg_volume == 0:
                            coin['volume_ratio_label'].config(text="--", fg='#888888')
                            coin['volume_status_label'].config(text="(로딩중)", fg='#888888')
                            
                            # 막대바 배경만
                            canvas = coin['volume_canvas']
                            canvas.delete('all')
                            canvas.create_rectangle(0, 0, 120, 20, fill='#1e1e1e', outline='')
                            canvas.create_text(60, 10, text="로딩중...", fill='#888888', font=('Arial', 8))
                        else:
                            # Volume 상태 결정
                            if ratio >= volume_multiplier:
                                volume_status = '충분'
                                status_color = '#00ff00'
                            elif ratio >= (volume_multiplier * 0.8):
                                volume_status = '보통'
                                status_color = '#ffaa00'
                            else:
                                volume_status = '부족'
                                status_color = '#ff4444'
                            
                            # Volume 배수 라벨 업데이트
                            coin['volume_ratio_label'].config(text=f"×{ratio:.2f}", fg=status_color)
                            
                            # Volume 상태 라벨 업데이트
                            coin['volume_status_label'].config(text=f"({volume_status})", fg=status_color)
                            
                            # 막대바 그리기
                            canvas = coin['volume_canvas']
                            canvas.delete('all')
                            
                            # 배경
                            canvas.create_rectangle(0, 0, 200, 20, fill='#1e1e1e', outline='')
                            
                            # Volume 범위: 0~3.0배 (3배 이상은 200으로 표시)
                            bar_width = min(ratio / 3.0 * 200, 200)
                            
                            # 색상 결정
                            if ratio >= volume_multiplier:
                                bar_color = '#00ff00'  # 충분 (초록)
                            elif ratio >= (volume_multiplier * 0.8):
                                bar_color = '#ffaa00'  # 보통 (주황)
                            else:
                                bar_color = '#ff4444'  # 부족 (빨강)
                            
                            # 막대 그리기
                            if bar_width > 0:
                                canvas.create_rectangle(0, 0, bar_width, 20, fill=bar_color, outline='')
                            
                            # 경계선 (목표 배수 표시)
                            boundary_x = volume_multiplier / 3.0 * 200
                            if boundary_x > 0 and boundary_x < 200:
                                canvas.create_line(boundary_x, 0, boundary_x, 20, fill='#ffffff', width=1, dash=(2, 2))
                        
                    except Exception as e:
                        print(f"[Volume 로컬] 업데이트 오류: {e}")
                        import traceback
                        traceback.print_exc()
                
                
                # 신호 변경 감지를 위한 이전 상태 저장
                prev_ut_long = coin.get('prev_ut_long')
                prev_ut_short = coin.get('prev_ut_short')
                prev_ema_long = coin.get('prev_ema_long')
                prev_ema_short = coin.get('prev_ema_short')
                
                # 신호가 변경되었는지 확인
                signal_changed = (
                    prev_ut_long != signals['ut_long'] or
                    prev_ut_short != signals['ut_short'] or
                    prev_ema_long != signals['ema_long'] or
                    prev_ema_short != signals['ema_short']
                )
                
                # 신호 변경 시에만 콘솔 출력
                if signal_changed or prev_ut_long is None:
                    print(f"\n[{coin['symbol']} {coin['timeframe']}] 🔔 신호 변경!")
                    print(f"  현재가: ${signals['price']:,.2f}")
                    print(f"  🔥 UT 교차: Long={signals['ut_long']} | Short={signals['ut_short']}")
                    print(f"  EMA: Long={signals['ema_long']} | Short={signals['ema_short']}")
                    
                    # UT Bot 현재 포지션 상태 (참고용)
                    print(f"  📊 UT 포지션 상태: Long={signals.get('ut_position_long', False)} | Short={signals.get('ut_position_short', False)} (스위칭용)")
                
                # 현재 상태 저장
                coin['prev_ut_long'] = signals['ut_long']
                coin['prev_ut_short'] = signals['ut_short']
                coin['prev_ema_long'] = signals['ema_long']
                coin['prev_ema_short'] = signals['ema_short']
                
                # 롱 신호
                if 'labels' in coin:
                    if 'long_ut' in coin['labels']:
                        try:
                            # 🔥 ut_position 사용 (현재 상태)
                            ut_on = signals.get('ut_position_long', False)
                            ut_text = "UT: 🟢 ON" if ut_on else "UT: ⚪ OFF"
                            ut_color = '#00ff00' if ut_on else '#888888'
                            coin['labels']['long_ut'].config(text=ut_text, fg=ut_color)
                        except:
                            pass
                    
                    if 'long_ema' in coin['labels']:
                        try:
                            ema_text = "EMA: 🟢 골든크로스" if signals['ema_long'] else "EMA: ⚪ OFF"
                            ema_color = '#00ff00' if signals['ema_long'] else '#888888'
                            coin['labels']['long_ema'].config(text=ema_text, fg=ema_color)
                        except:
                            pass
                    
                    if 'long_status' in coin['labels']:
                        try:
                            # 🔥 진입 조건: ut_position + ema (둘 다 현재 상태)
                            ut_on = signals.get('ut_position_long', False)
                            if ut_on and signals['ema_long']:
                                coin['labels']['long_status'].config(text="✅ 진입 조건 충족!", fg='#00ff00')
                            else:
                                status = "🔄 실행중..." if coin.get('long_active') else "⏸️ 대기중"
                                coin['labels']['long_status'].config(text=status, fg='#ffaa00')
                        except:
                            pass
                    
                    # 숏 신호
                    if 'short_ut' in coin['labels']:
                        try:
                            # 🔥 ut_position 사용 (현재 상태)
                            ut_on = signals.get('ut_position_short', False)
                            ut_text = "UT: 🔴 ON" if ut_on else "UT: ⚪ OFF"
                            ut_color = '#ff0000' if ut_on else '#888888'
                            coin['labels']['short_ut'].config(text=ut_text, fg=ut_color)
                        except:
                            pass
                    
                    if 'short_ema' in coin['labels']:
                        try:
                            ema_text = "EMA: 🔴 데드크로스" if signals['ema_short'] else "EMA: ⚪ OFF"
                            ema_color = '#ff0000' if signals['ema_short'] else '#888888'
                            coin['labels']['short_ema'].config(text=ema_text, fg=ema_color)
                        except:
                            pass
                    
                    if 'short_status' in coin['labels']:
                        try:
                            # 🔥 진입 조건: ut_position + ema (둘 다 현재 상태)
                            ut_on = signals.get('ut_position_short', False)
                            if ut_on and signals['ema_short']:
                                coin['labels']['short_status'].config(text="✅ 진입 조건 충족!", fg='#ff0000')
                            else:
                                status = "🔄 실행중..." if coin.get('short_active') else "⏸️ 대기중"
                                coin['labels']['short_status'].config(text=status, fg='#ffaa00')
                        except:
                            pass
                
                # 📊 ROI 업데이트는 별도 함수에서 처리 (_update_roi_display)
                
        except Exception as e:
            print(f"[⚠️ GUI 업데이트 오류] {coin.get('symbol', 'Unknown')}: {e}")
            # 오류 발생해도 계속 실행
        
        # 🔥🔥🔥 ROI 업데이트는 봇이 실행 중일 때만!
        # 봇이 실행 중이 아니면 ROI 표시 안 함
        if coin.get('long_active') or coin.get('short_active'):
            try:
                self._update_roi_display(coin)
            except Exception as e:
                print(f"[⚠️ ROI 업데이트 오류] {coin.get('symbol', 'Unknown')}: {e}")
        
        # 1초 후 재실행 (빠른 업데이트)
        try:
            self.root.after(1000, lambda: self.update_signals(coin))
        except:
            # 위젯이 삭제되었으면 재실행 안 함
            print(f"[⚠️ GUI 종료] {coin.get('symbol', 'Unknown')}: 업데이트 중단")
            pass
    
    def _after_ui(self, fn):
        """화면 칸 갱신을 화면 스레드에서 실행. 그 사이 다른 코인 탭을 눌러 칸이 없어졌으면 조용히 넘어간다
        (예전엔 '전체 시작' 중 탭을 바꾸면 '화면 동작 중 오류'가 기록됐다)"""
        def run():
            try:
                fn()
            except tk.TclError:
                pass
        try:
            self.root.after(0, run)
        except Exception:
            pass

    def _update_roi_display(self, coin):
        """🔥 OKX 실시간 ROI 업데이트 (봇 루프 캐시 사용 — API 호출 없음!)"""
        position = coin.get('_cached_position')
        self._apply_roi_update(coin, position)
    
    def _apply_roi_update(self, coin, position):
        """ROI 데이터를 UI에 적용 (메인 스레드에서 호출)"""
        try:
        
            # 청산 중이면 "-" 표시
            if coin.get('is_closing'):
                coin['roi']['long_entry'] = None
                coin['roi']['short_entry'] = None
                coin['roi']['long_current'] = 0
                coin['roi']['short_current'] = 0
                coin['roi']['long_max'] = 0
                coin['roi']['short_max'] = 0
                coin['roi']['long_min'] = 0
                coin['roi']['short_min'] = 0
            
                for key in ['long', 'short']:
                    if f'{key}_current_roi' in coin.get('labels', {}):
                        try:
                            coin['labels'][f'{key}_current_roi'].config(text="현재: -", fg='#ffffff')
                            coin['labels'][f'{key}_max_roi'].config(text="최고: -")
                            coin['labels'][f'{key}_min_roi'].config(text="최저: -")
                        except:
                            pass
                return
        
            # 🔥 포지션이 있으면 ROI 계산!
            if position:
                entry_price = position['entry_price']
                pnl = position.get('pnl', 0)
                side = position['side']
                amount = position.get('amount', 0)
                leverage = position.get('leverage', coin.get('leverage', 5))
            
                # 🔥🔥🔥 ROI 직접 계산! (API에 roi_pct 없을 경우 대비)
                if 'roi_pct' in position:
                    roi_pct = position['roi_pct']
                else:
                    # 직접 계산: ROI = (PNL / 초기마진) * 100
                    initial_margin = (entry_price * amount) / leverage
                    if initial_margin > 0:
                        roi_pct = (pnl / initial_margin) * 100
                    else:
                        roi_pct = 0
            
                if side == 'long':
                    coin['roi']['long_entry'] = entry_price
                    coin['roi']['long_current'] = roi_pct
                
                    # 최고/최저 업데이트
                    if roi_pct > 0 and roi_pct > coin['roi'].get('long_max', 0):
                        coin['roi']['long_max'] = roi_pct
                    if roi_pct < 0 and roi_pct < coin['roi'].get('long_min', 0):
                        coin['roi']['long_min'] = roi_pct
                
                    # UI 업데이트
                    if 'long_current_roi' in coin.get('labels', {}):
                        try:
                            roi_color = '#00ff00' if roi_pct >= 0 else '#ff0000'
                            roi_sign = '+' if roi_pct >= 0 else ''
                            coin['labels']['long_current_roi'].config(
                                text=f"현재: {roi_sign}{roi_pct:.2f}%", fg=roi_color
                            )
                            max_val = max(0, coin['roi'].get('long_max', 0))
                            min_val = min(0, coin['roi'].get('long_min', 0))
                            coin['labels']['long_max_roi'].config(text=f"최고: +{max_val:.2f}%")
                            coin['labels']['long_min_roi'].config(text=f"최저: {min_val:.2f}%")
                        except:
                            pass
                
                    # SHORT는 "-" 표시
                    if 'short_current_roi' in coin.get('labels', {}):
                        try:
                            coin['labels']['short_current_roi'].config(text="현재: -", fg='#ffffff')
                            coin['labels']['short_max_roi'].config(text="최고: -")
                            coin['labels']['short_min_roi'].config(text="최저: -")
                        except:
                            pass
            
                else:  # short
                    coin['roi']['short_entry'] = entry_price
                    coin['roi']['short_current'] = roi_pct
                
                    # 최고/최저 업데이트
                    if roi_pct > 0 and roi_pct > coin['roi'].get('short_max', 0):
                        coin['roi']['short_max'] = roi_pct
                    if roi_pct < 0 and roi_pct < coin['roi'].get('short_min', 0):
                        coin['roi']['short_min'] = roi_pct
                
                    # UI 업데이트
                    if 'short_current_roi' in coin.get('labels', {}):
                        try:
                            roi_color = '#00ff00' if roi_pct >= 0 else '#ff0000'
                            roi_sign = '+' if roi_pct >= 0 else ''
                            coin['labels']['short_current_roi'].config(
                                text=f"현재: {roi_sign}{roi_pct:.2f}%", fg=roi_color
                            )
                            max_val = max(0, coin['roi'].get('short_max', 0))
                            min_val = min(0, coin['roi'].get('short_min', 0))
                            coin['labels']['short_max_roi'].config(text=f"최고: +{max_val:.2f}%")
                            coin['labels']['short_min_roi'].config(text=f"최저: {min_val:.2f}%")
                        except:
                            pass
                
                    # LONG은 "-" 표시
                    if 'long_current_roi' in coin.get('labels', {}):
                        try:
                            coin['labels']['long_current_roi'].config(text="현재: -", fg='#ffffff')
                            coin['labels']['long_max_roi'].config(text="최고: -")
                            coin['labels']['long_min_roi'].config(text="최저: -")
                        except:
                            pass
        
            else:
                # 🔥 포지션 없으면 완전 초기화!
                coin['roi']['long_entry'] = None
                coin['roi']['short_entry'] = None
                coin['roi']['long_current'] = 0
                coin['roi']['short_current'] = 0
                coin['roi']['long_max'] = 0
                coin['roi']['short_max'] = 0
                coin['roi']['long_min'] = 0
                coin['roi']['short_min'] = 0
                coin['chart_entry_long'] = None
                coin['chart_entry_short'] = None
                coin['restart_entry_long'] = None
                coin['restart_entry_short'] = None
            
                # is_closing 해제
                if coin.get('is_closing'):
                    coin['is_closing'] = False
            
                # UI는 "-"로 표시
                for key in ['long', 'short']:
                    if f'{key}_current_roi' in coin.get('labels', {}):
                        try:
                            coin['labels'][f'{key}_current_roi'].config(text="현재: -", fg='#ffffff')
                            coin['labels'][f'{key}_max_roi'].config(text="최고: -")
                            coin['labels'][f'{key}_min_roi'].config(text="최저: -")
                        except:
                            pass

        except Exception as e:
            pass

def main():
    try:
        root = tk.Tk()
        app = App(root)
        root.mainloop()
    except Exception as e:
        print("\n" + "="*60)
        print("❌ 프로그램 실행 중 오류 발생!")
        print("="*60)
        print(f"\n오류 내용: {e}\n")
        import traceback
        traceback.print_exc()
        print("\n" + "="*60)
        print("위 오류 메시지를 캡처해서 개발자에게 보내주세요!")
        print("="*60)
        input("\n아무 키나 눌러 종료...")

if __name__ == "__main__":
    main()

