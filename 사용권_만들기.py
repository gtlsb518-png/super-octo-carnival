# -*- coding: utf-8 -*-
"""
사용권(license.key) 만들기 — 사장님 전용. 받는 사람에게 주지 마세요.

처음 한 번:
  python 사용권_만들기.py
  → 비밀키(_사용권_비밀키.txt)와 공개키가 만들어집니다.
    화면에 나온 PUBLIC_KEY_HEX 줄을 license_core.py 에 붙여넣고 exe 를 다시 만드세요.
    (비밀키 파일은 이 PC 에만 두세요. 이게 있어야 사용권을 만들 수 있습니다.)

사용권 만들기:
  python 사용권_만들기.py "홍길동" 90           → 오늘부터 90일
  python 사용권_만들기.py "홍길동" 2026-12-31    → 그 날짜까지
  python 사용권_만들기.py "홍길동" 90 --machine  → 이 컴퓨터에만 쓰게 묶기(이 PC 에서 실행)
  python 사용권_만들기.py "홍길동" 무제한         → 기한 없음

만들어진 license.key 를 받는 사람에게 exe 와 같이 주세요.
"""
import sys
import os
import datetime as dt

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import license_core as lic

SECRET_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '_사용권_비밀키.txt')


def ensure_keypair():
    if os.path.exists(SECRET_FILE):
        with open(SECRET_FILE, 'r', encoding='utf-8') as f:
            sk = f.read().strip()
        pk = lic._publickey(bytes.fromhex(sk)).hex()
        return sk, pk
    sk, pk = lic.make_keypair()
    with open(SECRET_FILE, 'w', encoding='utf-8') as f:
        f.write(sk)
    try:
        os.chmod(SECRET_FILE, 0o600)
    except Exception:
        pass
    print("=" * 64)
    print("🔑 새 키를 만들었습니다. (처음 한 번만)")
    print(f"   비밀키 파일: {SECRET_FILE}")
    print("   이 파일은 이 컴퓨터에만 두세요. 절대 남에게 주거나 배포하지 마세요.")
    print("   이게 있어야만 사용권을 만들 수 있습니다. 잃어버리면 기존 사용권을 못 늘립니다.")
    print("-" * 64)
    print("   아래 줄을 license_core.py 의 PUBLIC_KEY_HEX 에 붙여넣고 exe 를 다시 만드세요:")
    print()
    print(f'PUBLIC_KEY_HEX = "{pk}"')
    print("=" * 64)
    return sk, pk


def main():
    sk, pk = ensure_keypair()
    args = [a for a in sys.argv[1:]]
    if not args:
        print("\n사용권을 만들려면: python 사용권_만들기.py \"이름\" 90   (또는 날짜/무제한)")
        return
    name = args[0]
    term = args[1] if len(args) > 1 else '무제한'
    bind_machine = '--machine' in args

    if term in ('무제한', '0', 'unlimited'):
        expiry = ''
    elif '-' in term:
        y, m, d = (int(x) for x in term.split('-'))
        expiry = f"{y:04d}-{m:02d}-{d:02d}"
    else:
        days = int(term)
        end = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)
        expiry = end.strftime('%Y-%m-%d')

    data = {'name': name, 'expiry': expiry,
            'machine': lic.machine_id() if bind_machine else '',
            'issued': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d')}
    text = lic.sign_license(data, sk)
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'license.key')
    with open(out, 'w', encoding='utf-8') as f:
        f.write(text)
    print("\n✅ 사용권을 만들었습니다:", out)
    print(f"   사용자: {name}")
    print(f"   사용기한: {expiry or '무제한'}")
    if bind_machine:
        print(f"   이 컴퓨터에만 사용 (기기코드 {data['machine']})")
    if not lic.PUBLIC_KEY_HEX.strip():
        print("\n⚠️ 아직 license_core.py 에 공개키를 안 넣었습니다.")
        print("   위에 나온 PUBLIC_KEY_HEX 줄을 넣고 exe 를 다시 만들어야 검사가 켜집니다.")
    print("\n이 license.key 를 exe 와 같은 폴더에 넣어 받는 사람에게 주세요.")


if __name__ == '__main__':
    main()
