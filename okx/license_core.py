# -*- coding: utf-8 -*-
"""
사용권(라이선스)·사용기한 검사 — 외부 라이브러리 없이 순수 파이썬.

동작:
  - PUBLIC_KEY_HEX 가 비어 있으면 검사를 아예 안 함 (지금처럼 그냥 돌아감).
  - PUBLIC_KEY_HEX 에 '사용권_만들기.py' 가 찍어 준 공개키를 넣으면 그때부터 검사 켜짐.
  - 켜지면 같은 폴더의 license.key 를 읽어 서명을 확인하고, 사용기한을 바이낸스 서버 시간으로 검사.

사용권 파일(license.key)은 사장님이 가진 '비밀키' 로만 만들 수 있습니다.
받는 사람은 위조할 수 없고, 비밀키는 절대 배포하지 않습니다 (사장님 PC 에만 둠).
"""
import base64
import hashlib
import json
import os
import sys
import time
import uuid

# ── 여기에 '사용권_만들기.py' 를 한 번 실행하면 나오는 공개키를 붙여넣으세요 ──
#    (비워 두면 사용권 검사를 하지 않습니다 = 지금까지처럼 그냥 돌아감)
PUBLIC_KEY_HEX = ""

# 사용기한이 지나면: "lock" = 아예 안 켜짐 / "readonly" = 켜지되 새 진입만 막음 (5_gui 가 참고)
EXPIRE_MODE = "lock"

BASE_DIR = os.path.dirname(os.path.abspath(sys.argv[0] if getattr(sys, 'frozen', False) else __file__))
LICENSE_FILE = os.path.join(BASE_DIR, 'license.key')
STATE_FILE = os.path.join(BASE_DIR, '.license_state')   # 시계 되돌리기 방지용 (건드리면 더 엄격해짐)


# ===================== Ed25519 (RFC 8032 참고 구현, 공개 도메인) =====================
_b = 256
_q = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493


def _Hsha(m):
    return hashlib.sha512(m).digest()


def _inv(z):
    return pow(z, _q - 2, _q)


_d = -121665 * _inv(121666) % _q
_I = pow(2, (_q - 1) // 4, _q)


def _xrecover(y):
    xx = (y * y - 1) * _inv(_d * y * y + 1)
    x = pow(xx, (_q + 3) // 8, _q)
    if (x * x - xx) % _q != 0:
        x = (x * _I) % _q
    if x % 2 != 0:
        x = _q - x
    return x


_By = 4 * _inv(5) % _q
_Bx = _xrecover(_By)
_B = (_Bx % _q, _By % _q, 1, (_Bx * _By) % _q)
_ident = (0, 1, 1, 0)


def _edadd(P, Q):
    (x1, y1, z1, t1) = P
    (x2, y2, z2, t2) = Q
    a = (y1 - x1) * (y2 - x2) % _q
    bb = (y1 + x1) * (y2 + x2) % _q
    c = t1 * 2 * _d * t2 % _q
    dd = z1 * 2 * z2 % _q
    e = bb - a
    f = dd - c
    g = dd + c
    h = bb + a
    return (e * f % _q, g * h % _q, f * g % _q, e * h % _q)


def _eddouble(P):
    (x1, y1, z1, t1) = P
    a = x1 * x1 % _q
    bb = y1 * y1 % _q
    c = 2 * z1 * z1 % _q
    h = a + bb
    e = h - (x1 + y1) * (x1 + y1) % _q
    g = a - bb
    f = c + g
    return (e * f % _q, g * h % _q, f * g % _q, e * h % _q)


def _scalarmult(P, e):
    if e == 0:
        return _ident
    Q = _scalarmult(P, e // 2)
    Q = _eddouble(Q)
    if e & 1:
        Q = _edadd(Q, P)
    return Q


def _bit(h, i):
    return (h[i // 8] >> (i % 8)) & 1


def _encodepoint(P):
    (x, y, z, t) = P
    zi = _inv(z)
    x = (x * zi) % _q
    y = (y * zi) % _q
    bits = [(y >> i) & 1 for i in range(_b - 1)] + [x & 1]
    return bytes(sum(bits[i * 8 + j] << j for j in range(8)) for i in range(_b // 8))


def _Hint(m):
    h = _Hsha(m)
    return sum(2 ** i * _bit(h, i) for i in range(2 * _b))


def _publickey(sk):
    h = _Hsha(sk)
    a = 2 ** (_b - 2) + sum(2 ** i * _bit(h, i) for i in range(3, _b - 2))
    return _encodepoint(_scalarmult(_B, a))


def _signature(m, sk, pk):
    h = _Hsha(sk)
    a = 2 ** (_b - 2) + sum(2 ** i * _bit(h, i) for i in range(3, _b - 2))
    r = _Hint(h[_b // 8:_b // 4] + m)
    R = _scalarmult(_B, r)
    S = (r + _Hint(_encodepoint(R) + pk + m) * a) % _L
    return _encodepoint(R) + S.to_bytes(32, 'little')


def _isoncurve(P):
    (x, y, z, t) = P
    return (z % _q != 0 and x * y % _q == z * t % _q and
            (y * y - x * x - z * z - _d * t * t) % _q == 0)


def _decodepoint(s):
    y = int.from_bytes(s, 'little') & ((1 << (_b - 1)) - 1)
    x = _xrecover(y)
    if x & 1 != _bit(s, _b - 1):
        x = _q - x
    P = (x, y, 1, (x * y) % _q)
    if not _isoncurve(P):
        raise ValueError("point not on curve")
    return P


def _checkvalid(s, m, pk):
    if len(s) != _b // 4 or len(pk) != _b // 8:
        return False
    try:
        R = _decodepoint(s[:_b // 8])
        A = _decodepoint(pk)
    except Exception:
        return False
    S = int.from_bytes(s[_b // 8:_b // 4], 'little')
    h = _Hint(_encodepoint(R) + pk + m)
    (x1, y1, z1, t1) = _scalarmult(_B, S)
    (x2, y2, z2, t2) = _edadd(R, _scalarmult(A, h))
    return (x1 * z2 - x2 * z1) % _q == 0 and (y1 * z2 - y2 * z1) % _q == 0


# ===================== 사용권 만들기/읽기 =====================
def make_keypair():
    """새 키 한 쌍 생성 → (비밀키hex, 공개키hex). 비밀키는 절대 배포하지 말 것."""
    sk = os.urandom(32)
    return sk.hex(), _publickey(sk).hex()


def _canon(data):
    return json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')


def sign_license(data, secret_hex):
    """data(dict) 에 서명해서 license.key 에 넣을 문자열을 돌려준다."""
    sk = bytes.fromhex(secret_hex.strip())
    pk = _publickey(sk)
    sig = _signature(_canon(data), sk, pk)
    body = {'data': data, 'sig': base64.b64encode(sig).decode()}
    return json.dumps(body, ensure_ascii=False, indent=2)


def machine_id():
    """이 PC 를 대략 구분하는 값 (사용권을 한 대에만 묶고 싶을 때). 완벽하진 않음."""
    raw = f"{uuid.getnode()}|{os.environ.get('COMPUTERNAME', '')}|{os.environ.get('USERNAME', '')}"
    return hashlib.sha256(raw.encode('utf-8', 'ignore')).hexdigest()[:16]


# ===================== 믿을 수 있는 현재 시각 =====================
def _binance_ms():
    import urllib.request
    for host in ('https://fapi.binance.com', 'https://api.binance.com'):
        try:
            path = '/fapi/v1/time' if 'fapi' in host else '/api/v3/time'
            with urllib.request.urlopen(host + path, timeout=8) as r:
                return int(json.loads(r.read())['serverTime'])
        except Exception:
            continue
    return None


def _read_state():
    try:
        with open(STATE_FILE, 'r') as f:
            return int(json.load(f).get('max_ms', 0))
    except Exception:
        return 0


def _write_state(ms):
    try:
        with open(STATE_FILE, 'w') as f:
            json.dump({'max_ms': int(ms)}, f)
    except Exception:
        pass


def trusted_now_ms():
    """바이낸스 서버 시간(우선) → 안 되면 로컬 시각. 시계를 과거로 돌리면 잡아낸다.
    돌려주는 값: (현재ms, online?)  online=False 면 인터넷으로 시간 확인 실패."""
    hi = _read_state()
    srv = _binance_ms()
    if srv is not None:
        if srv > hi:
            _write_state(srv)
        return srv, True
    # 오프라인: 로컬 시각을 쓰되, 전에 본 최고 시각보다 과거면 그 최고 시각을 쓴다 (되돌리기 방지)
    local = int(time.time() * 1000)
    use = max(local, hi)
    if local > hi:
        _write_state(local)
    return use, False


# ===================== 시작 시 검사 =====================
def enabled():
    return bool(PUBLIC_KEY_HEX.strip())


def check():
    """돌려주는 값: dict(ok, mode, reason, info, expired, online)
       ok=True 면 정상. ok=False 면 띄울 메시지는 reason."""
    if not enabled():
        return {'ok': True, 'mode': 'off', 'reason': '', 'info': None, 'expired': False, 'online': True}

    if not os.path.exists(LICENSE_FILE):
        return {'ok': False, 'mode': 'nolicense', 'info': None, 'expired': False, 'online': True,
                'reason': '사용권 파일(license.key)이 없습니다.\n프로그램을 준 사람에게 사용권 파일을 받아 같은 폴더에 넣어주세요.'}
    try:
        with open(LICENSE_FILE, 'r', encoding='utf-8') as f:
            body = json.load(f)
        data = body['data']
        sig = base64.b64decode(body['sig'])
        pk = bytes.fromhex(PUBLIC_KEY_HEX.strip())
    except Exception:
        return {'ok': False, 'mode': 'broken', 'info': None, 'expired': False, 'online': True,
                'reason': '사용권 파일이 손상됐습니다. 사용권 파일을 다시 받아 주세요.'}

    if not _checkvalid(sig, _canon(data), pk):
        return {'ok': False, 'mode': 'badsig', 'info': data, 'expired': False, 'online': True,
                'reason': '사용권이 올바르지 않습니다 (이 프로그램용 사용권이 아니거나 내용이 바뀜).'}

    # 기기 묶기 (license 에 machine 이 들어 있을 때만)
    want_machine = str(data.get('machine', '')).strip()
    if want_machine and want_machine != machine_id():
        return {'ok': False, 'mode': 'machine', 'info': data, 'expired': False, 'online': True,
                'reason': '이 사용권은 다른 컴퓨터에 등록된 것입니다.\n이 컴퓨터용 사용권을 받아 주세요.'}

    # 사용기한
    now_ms, online = trusted_now_ms()
    exp = str(data.get('expiry', '')).strip()   # 'YYYY-MM-DD' (그날 끝까지 사용)
    if exp:
        try:
            import datetime as _dt
            y, m, dd = (int(x) for x in exp.split('-'))
            exp_ms = int(_dt.datetime(y, m, dd, 23, 59, 59, tzinfo=_dt.timezone.utc).timestamp() * 1000)
        except Exception:
            return {'ok': False, 'mode': 'broken', 'info': data, 'expired': False, 'online': online,
                    'reason': '사용권의 날짜 형식이 올바르지 않습니다.'}
        if now_ms > exp_ms:
            left_txt = f"사용기한이 지났습니다 ({exp} 까지).\n연장하려면 프로그램을 준 사람에게 문의하세요."
            return {'ok': False, 'mode': 'expired', 'info': data, 'expired': True, 'online': online,
                    'reason': left_txt}

    return {'ok': True, 'mode': 'ok', 'reason': '', 'info': data, 'expired': False, 'online': online}


def summary(info):
    if not info:
        return ''
    who = info.get('name', '')
    exp = info.get('expiry', '')
    return f"사용자: {who} · 사용기한: {exp or '무제한'}"
