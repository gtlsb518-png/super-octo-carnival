"""자막 줄나눔 기준 테스트. 실행: python tests/자막_기준_테스트.py

기존 규칙(숫자 안 쪼개기, 이름+수치, 종결어미, 금액 표기 등)이
전체 최적화(DP) 줄나눔에서도 그대로 지켜지는지 확인한다.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import server as sv


def words(text):
    out, t = [], 0
    for w in text.split():
        dur = int(len(w) * 130_000)
        out.append({"word": w, "tl_start": t, "tl_end": t + dur})
        t += dur
    return out


def chunk(text, max_chars=10):
    return [" ".join(w["word"] for w in g)
            for g in sv.chunk_words_korean(words(text), max_chars)]


CASES = [
    # 전체 최적화로 고쳐진 자리 (절 섞임·균형)
    ("먼저 차트를 보시면 가격이 크게 올랐고 그래서 많은 사람들이 지금 주목하고 있습니다",
     ["먼저 차트를 보시면", "가격이 크게 올랐고", "그래서 많은 사람들이", "지금 주목하고 있습니다"]),
    ("반도체 빠지는 날 계좌 전체가 빠져",
     ["반도체 빠지는 날", "계좌 전체가 빠져"]),
    ("삼성전자 하이닉스 둘 다 오르고 있어",
     ["삼성전자 하이닉스", "둘 다 오르고 있어"]),
    ("하이닉스 물린 사람들 다들 손해 봤잖아",
     ["하이닉스 물린 사람들", "다들 손해 봤잖아"]),
    ("잠깐 MLCC 세계 1위 무라타가 나왔다",
     ["잠깐 MLCC 세계 1위", "무라타가 나왔다"]),
    # 기존 규칙 유지
    ("그리고 오늘 삼화콘덴서 +26% 올랐어",
     ["그리고 오늘", "삼화콘덴서 +26% 올랐어"]),
    ("58만 원 문 앞이야 242만 원 찍고 왔어",
     ["58만원 문 앞이야", "242만원 찍고 왔어"]),
    ("아쉬워할 필요 없어 그냥 놓을 수 있어",
     ["아쉬워할 필요 없어", "그냥 놓을 수 있어"]),
    ("같은 판에서 같이 수혜 받을 기업이 바로 여기야",
     ["같은 판에서 같이", "수혜 받을 기업이", "바로 여기야"]),
    ("우리 반이야 오케이?", ["우리 반이야", "오케이?"]),
    ("수주가 끊겼어 놉", ["수주가 끊겼어", "놉"]),
    ("AI로 막아야 돼", ["AI로 막아야 돼"]),
    ("두 줄 다 잡고 있어", ["두 줄 다 잡고 있어"]),
    ("전력 사이클이 한번 돌면 신나는 불장인데 축소하면 재미없어",
     ["전력 사이클이 한번 돌면", "신나는 불장인데", "축소하면 재미없어"]),
    ("오늘 그 답 주려고 왔어, 물타도 되는 자리야",
     ["오늘 그 답 주려고 왔어,", "물타도 되는 자리야"]),
    ("비트코인이 10만 달러를 돌파한 이후에도 거래량은 계속 늘어나고 있는 상황입니다",
     ["비트코인이 10만 달러를", "돌파한 이후에도", "거래량은 계속", "늘어나고 있는 상황입니다"]),
    ("오늘 삼성전자 실적이 좋아 영업이익이 9조를 넘었어",
     ["오늘 삼성전자", "실적이 좋아", "영업이익이 9조를 넘었어"]),
    ("근데 하이닉스 물린 사람들은 다들 손해 봤잖아",
     ["근데 하이닉스", "물린 사람들은", "다들 손해 봤잖아"]),
]

failed = 0
for text, expected in CASES:
    got = chunk(text)
    if got != expected:
        failed += 1
        print(f"FAIL: {text}\n  기대: {expected}\n  실제: {got}")

# 단어가 하나도 사라지거나 순서가 바뀌면 안 된다
for text, _ in CASES:
    joined = " ".join(chunk(text)).replace("만원", "만 원")
    if joined.split() != text.split():
        # 금액 붙여쓰기(58만원)만 허용
        if joined.replace(" ", "") != text.replace(" ", ""):
            failed += 1
            print(f"FAIL(단어 보존): {text} -> {joined}")

print(f"{len(CASES)}개 중 {len(CASES) - failed}개 통과" if not failed
      else f"실패 {failed}건")
sys.exit(1 if failed else 0)
