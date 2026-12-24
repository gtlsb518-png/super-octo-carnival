import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import server as sv

def seg(a, text):
    words = text.split()
    return {"start": a, "end": a + len(words), "text": text,
            "words": [{"word": w, "start": a + i, "end": a + i + 1}
                      for i, w in enumerate(words)]}

# 같은 문장 3번 찍고 잡담 섞인 경우: 한 번만 남아야 한다
segs = [seg(0, "잠깐 현대차가"), seg(3, "잠깐 현대차가 협력사들 관세를"),
        seg(8, "크게 대신 내준대"), seg(12, "아 이거 뭐지"),
        seg(15, "바로 화신이야"), seg(18, "바로 화신이야")]
keep = [(s["start"], s["end"], int(s["start"]*1e6), int(s["end"]*1e6)) for s in segs]
script = "잠깐 현대차가 협력사들 관세를 크게 대신 내준대. 바로 화신이야."
new_keep, new_segs, stats = sv.select_script_takes(keep, segs, script)
texts = " ".join(s["text"] for s in new_segs)
assert stats["applied"], stats
assert texts.count("잠깐") == 1, texts
assert texts.count("화신이야") == 1, texts
assert "뭐지" not in texts, texts

# 대본이 전혀 다르면 원본 유지
k2, s2, st2 = sv.select_script_takes(keep, segs, "전혀 다른 내용의 대본입니다 오늘 날씨가 좋습니다")
assert not st2["applied"] and len(k2) == len(keep), st2

def make(clips):
    segs, keep = [], []
    for start, words in clips:
        t, ws = start, []
        for w, d in words:
            ws.append({"word": w, "start": t, "end": t + d}); t += d
        segs.append({"start": start, "end": t,
                     "text": " ".join(w for w, _ in words), "words": ws})
        keep.append((start, t, int(start * 1e6), int(t * 1e6)))
    return keep, segs

SCRIPT = "잠깐 현대차가 관세를 내준대 바로 화신이야"
GOOD = [("잠깐", .4), ("현대차가", .5), ("관세를", .5), ("내준대", .5)]
TAIL = [("바로", .4), ("화신이야", .6)]

# 같은 문장 여러 테이크면 뒤쪽 테이크가 남아야 한다
keep, segs = make([(0.0, GOOD[:3]), (2.0, GOOD[:3]), (4.0, GOOD), (6.5, TAIL)])
nk, ns, st = sv.select_script_takes(keep, segs, SCRIPT)
assert nk[0][0] >= 4.0 - 0.01, nk

# 클립 뒤에 붙은 NG(0.9초)를 잘라낸 뒤, 다음 클립과 이어 붙이면서
# 잘라낸 NG 구간이 다시 포함되면 안 된다 (자막에 없는 NG 소리 방지)
keep, segs = make([(0.0, GOOD + [("망했다", .45), ("다시", .45)]), (2.9, TAIL)])
nk, ns, st = sv.select_script_takes(keep, segs, SCRIPT)
assert nk[0][1] <= 2.1 and nk[1][0] >= 2.9 - 0.01, nk
assert "망했다" not in " ".join(s["text"] for s in ns)

# 다음 클립 앞에 붙은 NG도 마찬가지
keep, segs = make([(0.0, GOOD), (2.0, [("망했다", .45), ("다시", .45)] + TAIL)])
nk, ns, st = sv.select_script_takes(keep, segs, SCRIPT)
assert nk[0][1] <= 2.0 + 0.01 and nk[1][0] >= 2.7, nk
assert "망했다" not in " ".join(s["text"] for s in ns)

# 사이가 짧은 쉼(0.3초)뿐인 가까운 클립은 여전히 하나로 이어져야 한다 (0.4초부터는 나눈다 — C4646 손편집)
keep, segs = make([(0.0, GOOD), (2.2, TAIL)])
nk, ns, st = sv.select_script_takes(keep, segs, SCRIPT)
assert len(nk) == 1, nk

# 이어 붙인 뒤 0.67초 쉼(마 뜨는 구간)은 나눠서 빠져야 한다.
# (이어 붙이기 0.75초 이하 + 나누기 0.8초 초과였던 사각지대 회귀 방지)
keep, segs = make([(0.0, GOOD), (2.57, TAIL)])
nk, ns, st = sv.select_script_takes(keep, segs, SCRIPT)
assert len(nk) == 2, nk
assert nk[0][1] <= 2.0 + 0.11 and nk[1][0] >= 2.57 - 0.11, nk

# 대본에 있는데 인식에서 빠진 단어(작은)는 채워 넣는다
S2 = "가전이랑 공장 기계에 들어가는 작은 모터를 오십년 만든 회사야"
keep, segs = make([(0.0, [("가전이랑", .4), ("공장", .4), ("기계에", .4),
                          ("들어가는", .4), ("모터를", .4), ("오십년", .4),
                          ("만든", .4), ("회사야", .4)])])
nk, ns, st = sv.select_script_takes(keep, segs, S2)
assert "작은 모터를" in ns[0]["text"], ns[0]["text"]

# 인식 변형(자근)이 이미 자막에 있으면 대본 단어를 중복으로 넣지 않는다
# (2026-12-17 변경: 빠진 대본 단어 수 = 잘못 들은 단어 수면 대본 글자로 바꾼다 → '자근'이 '작은'으로, 한 번만)
keep, segs = make([(0.0, [("가전이랑", .4), ("공장", .4), ("기계에", .4),
                          ("들어가는", .4), ("자근", .3), ("모터를", .4),
                          ("오십년", .4), ("만든", .4), ("회사야", .4)])])
nk, ns, st = sv.select_script_takes(keep, segs, S2)
assert ns[0]["text"].count("작은") == 1 and "자근" not in ns[0]["text"], ns[0]["text"]

# 건너뛴 문장(연속 4단어 이상 빠짐)은 유령 자막으로 채우지 않는다
S3 = "처음 문장 시작해요 중간에 있는 이 문장은 통째로 건너뛰고 말하지 않았어요 마지막 문장 끝나요"
keep, segs = make([(0.0, [("처음", .3), ("문장", .3), ("시작해요", .4),
                          ("마지막", .3), ("문장", .3), ("끝나요", .4)])])
nk, ns, st = sv.select_script_takes(keep, segs, S3)
assert "건너뛰고" not in ns[0]["text"], ns[0]["text"]

# 첫 단어가 빠진 경우도 채워 넣는다
keep, segs = make([(0.0, [("공장", .4), ("기계에", .4), ("들어가는", .4),
                          ("작은", .3), ("모터를", .4), ("오십년", .4),
                          ("만든", .4), ("회사야", .4)])])
nk, ns, st = sv.select_script_takes(keep, segs, S2)
assert ns[0]["text"].startswith("가전이랑"), ns[0]["text"]
# 다시 시작하며 겹친 조각(주가→주가가)은 자막뿐 아니라 소리도 빠져야 한다.
# v30은 자막에서만 빼서 클립 앞 0.6초 안 조각 소리가 그대로 남았다.
S4 = "주가가 반토막 나면서 힘들었지"
keep, segs = make([(0.0, [("주가", .3), ("주가가", .4), ("반토막", .4),
                          ("나면서", .4), ("힘들었지", .5)])])
nk, ns, st = sv.select_script_takes(keep, segs, S4)
assert nk[0][0] >= 0.3 - 0.01, nk            # 조각 구간(0~0.3초)이 클립에 없음
assert ns[0]["text"] == S4, ns[0]["text"]
assert st["coverage"] == 1.0 and st["restart_frags"] == 1, st

# 클립 중간 겹친 조각(배당→배당수익률도)도 그 구간만 도려낸다
S5 = "그래서 배당수익률도 두배가 되는거지"
keep, segs = make([(0.0, [("그래서", .4), ("배당", .3), ("배당수익률도", .6),
                          ("두배가", .4), ("되는거지", .5)])])
nk, ns, st = sv.select_script_takes(keep, segs, S5)
assert not any(a < 0.7 - 0.01 and b > 0.4 + 0.01 for a, b, *_ in nk), nk
assert " ".join(s["text"] for s in ns) == S5, ns

# 조각이 연달아 붙어도(주→주가→주가가) 전부 빠진다
keep, segs = make([(0.0, [("주", .2), ("주가", .3), ("주가가", .4),
                          ("반토막", .4), ("나면서", .4), ("힘들었지", .5)])])
nk, ns, st = sv.select_script_takes(keep, segs, S4)
assert nk[0][0] >= 0.5 - 0.01 and ns[0]["text"] == S4, (nk, ns)

# 대본에 두 단어가 다 있으면(배당·배당수익률도) 정상 발화라 건드리지 않는다
S6 = "배당 배당수익률도 두배가 되는거지 정말이야"
keep, segs = make([(0.0, [("배당", .3), ("배당수익률도", .6), ("두배가", .4),
                          ("되는거지", .5), ("정말이야", .5)])])
nk, ns, st = sv.select_script_takes(keep, segs, S6)
assert len(nk) == 1 and nk[0][0] <= 0.01 and ns[0]["text"] == S6, (nk, ns)
assert st["restart_frags"] == 0, st

# 정렬된 단어끼리 부분문자열이어도(반도체·반도체값이) 건드리지 않는다
S7 = "주가는 반도체 반도체값이 꼭지라는 걱정에"
keep, segs = make([(0.0, [("주가는", .4), ("반도체", .4), ("반도체값이", .6),
                          ("꼭지라는", .5), ("걱정에", .4)])])
nk, ns, st = sv.select_script_takes(keep, segs, S7)
assert len(nk) == 1 and ns[0]["text"] == S7 and st["restart_frags"] == 0, (nk, ns, st)

# 겹친 조각이 아닌 중간 말(음)은 v28처럼 넓게 자르지 않고 그대로 둔다
keep, segs = make([(0.0, [("그래서", .4), ("음", .2), ("배당수익률도", .6),
                          ("두배가", .4), ("되는거지", .5)])])
nk, ns, st = sv.select_script_takes(keep, segs, S5)
assert len(nk) == 1 and "음" in ns[0]["text"], (nk, ns)

# 다음 클립 앞에 붙은 조각을 잘라낸 뒤 이어 붙이기가 다시 포함시키지 않는다
keep, segs = make([(0.0, [("그래서", .4), ("지금", .4), ("주목해", .5)]),
                   (1.6, [("주가", .3), ("주가가", .4), ("반토막", .4), ("났어", .4)])])
nk, ns, st = sv.select_script_takes(keep, segs, "그래서 지금 주목해 주가가 반토막 났어")
assert not any(a < 1.9 - 0.01 and b > 1.6 + 0.01 for a, b, *_ in nk), nk
assert "주가 주가가" not in " ".join(s["text"] for s in ns), ns
# ── 2026-12-22 (C4623) 문장 통째로 마지막 테이크 · 표시 안 이름 ──
W = lambda s, d=.35: [(w, d) for w in s.split()]
RAW = "첫째, '원자로' 방금 말한 !두산에너빌리티!야.\n배관을 잇는 부품을 만드는 !태광!에 밑줄 쳐."
def pick(raw, clips):
    k, s = make(clips)
    return sv.select_script_takes(k, s, sv.parse_broll_script(raw)[0], marked_script=sv.parse_broll_script(raw, marks=True)[0])
# 실제로 말한 이름은 잘못 들렸어도 영상·자막에 남는다
nk, ns, st = pick(RAW, [(0.0, W("첫째 원자로")), (2.0, W("방금 말한 두산 에너빌리티야")), (5.0, W("배관을 잇는 부품을 만드는 해강의 밑줄쳐"))])
txt = " ".join(s["text"] for s in ns)
assert all(x in txt for x in ("원자로", "두산에너빌리티야", "태광에 밑줄 쳐")) and "해강" not in txt, txt
assert abs(sum(b - a for a, b, *_ in nk) - 4.2) < 0.2, nk
# 안 말한 검색어는 자막에 안 나온다
nk, ns, st = pick(RAW, [(0.0, W("첫째 방금 말한 회사야")), (5.0, W("배관을 잇는 부품을 만드는 해강의 밑줄쳐"))])
assert "원자로" not in " ".join(s["text"] for s in ns), ns
# 두 번 다 끝까지 말했으면 뒤엣것 하나만, 반만 말한 뒤 테이크는 안 씀
LINE = "아마존이 고른 원전의 심장을 만들지."
nk, ns, st = pick(LINE, [(0.0, W(LINE)), (3.0, W(LINE)), (6.0, W("아마존이 고른"))])
assert len(nk) == 1 and abs(nk[0][0] - 3.0) < 0.05, nk
# 다른 숫자가 앞에 있으면 금액을 합치지 않는다
m = sv.format_money_tokens([{"word": w} for w in ("45", "4만", "5천", "원에서")])
assert [x["word"] for x in m] == ["45", "45,000원에서"], m
# ── 2026-12-22 (C4624 손편집본) ──
# 문장 앞에 끼워 넣은 검색어가 뒷말과 겹치면 그걸 읽은 엔지는 안 남긴다
RAW = "모터만 20개를 넣고, '폴더블폰 경첩' 접는 폰 경첩 기술까지 손가락에 심었어."
nk, ns, st = pick(RAW, [(0.0, W("모터만 20개를 넣고")), (3.0, W("폴더블폰")), (5.0, W("경첩")), (8.0, W("접는 폰 경첩 기술까지 손가락에 심었어"))])
assert "폴더블폰" not in " ".join(s["text"] for s in ns) and not any(2 < a < 7 for a, *_ in nk), (nk, ns)
nk, ns, st = pick("!삼성! 삼성이 로봇을 공개하기도 전에, 돈부터 넣었어.", [(0.0, W("삼성")), (0.8, W("삼성이 로봇을 공개하기도 전에 돈부터 넣었어"))])
assert ns[0]["text"].startswith("삼성이 로봇을") and nk[0][0] >= 0.79, (nk, ns)
# 받아쓰기가 못 적은 이어진 끝소리는 살리고, 멀리 떨어진 소리는 안 살린다
k, s = make([(0.0, W("이게 바로 오늘의 원픽이야")), (2.0, W("바로 원익홀딩스야", .5)), (3.2, [("음", .6)]), (6.0, [("음", .6)])])
s[2]["words"] = s[3]["words"] = []
nk, ns, st = sv.select_script_takes(k, s, "이게 바로 오늘의 원픽이야. 바로 원익홀딩스야.")
assert abs(max(b for _a, b, *_ in nk) - 3.8) < 0.05, nk
# 말끝 여유: 말이 끝난 자리만 늘리고, 다음 소리는 침범하지 않고, 시간은 이어 붙는다
import numpy as np
au = np.full(16000 * 6, 1e-4, dtype=np.float32)
au[0:16000] = .1; au[16000:int(16000 * 1.24)] = .01          # 1초부터 0.24초 동안 작아진 끝소리
au[int(16000 * 1.9):32000] = .1; au[int(16000 * 2.05):48000] = .1
allr = [(0.0, 1.0, 0, 0), (1.9, 2.0, 0, 0), (2.05, 3.0, 0, 0)]
o = sv.extend_clip_tails([(0.0, 1.0, 0, 0), (1.9, 2.0, 0, 0), (2.05, 2.5, 0, 0)], allr, au, 6.0)
assert 1.2 <= o[0][1] <= 1.3 and o[1][1] <= 2.05 and o[2][1] == 2.5, o
assert o[0][3] == o[1][2] and o[1][3] == o[2][2], o
# ── C4624 진짜 소리로 찾은 것 ──
# 작게 말한 조각: 대본 문장 안의 말이면 살리고, 말이 없으면 안 넣는다
loud = [(0.0, 1.5, 0, 0), (4.0, 5.0, 0, 0)]
q = sv.quiet_speech(loud, [(0.0, 3.0, 0, 0), (4.0, 5.2, 0, 0)])
assert len(q) == 1 and abs(q[0][0] - 1.5) < 0.04 and abs(q[0][1] - 3.0) < 0.04, q
assert [k[3] for k in sv.with_quiet(loud, q)][:-1] == [k[2] for k in sv.with_quiet(loud, q)][1:]
k, s = make([(0.0, W("눈치챈 외국인이랑 기관은")), (1.2, W("어제부터 동시에 담기 시작한 거지", .3))])
LINE = "눈치챈 외국인이랑 기관은 어제부터 동시에 담기 시작한 거지."
nk, ns, st = sv.pick_sentence_takes(k, s, LINE, [(1.2, 2.7)])
assert abs(max(b for _a, b, *_ in nk) - 2.7) < 0.05, nk
s[1]["words"] = []
nk, ns, st = sv.pick_sentence_takes(k, s, "눈치챈 외국인이랑 기관은.", [(1.2, 2.7)])
assert max(b for _a, b, *_ in nk) < 1.2, nk
# 문장 중간에 긴 엔지가 끼면 건너뛰고 뒤엣것을 쓴다
k, s = make([(0.0, W("천장만 뚫어주면")), (1.5, W("올해 일월 고점 오만원까지")), (3.5, W("뚫어주면 뭐더라")),
             (5.0, W("올해 일월 고점 오만원까지 넘게 열려 있어"))])
nk, ns, st = sv.pick_sentence_takes(k, s, "천장만 뚫어주면 올해 일월 고점 오만원까지 넘게 열려 있어.")
assert nk[0][0] < 0.05 and nk[-1][0] >= 4.95 and len(nk) == 2, (nk, ns)
# 앞 클립을 빼고 다시 들어도 문장이 다 들리면 앞은 엔지
k, s = make([(0.0, W("일단")), (0.6, W("삼성은 다음 달 로봇을 공개해"))])
TRUE = {0: W("일단 삼"), 1: W("일단 삼성은 다음 달 로봇을 공개해", .3)}
def listen(g):
    out = []
    for i in g:
        t = k[i][0]
        for w, d in TRUE[i]:
            out.append({"word": w, "start": t, "end": t + d}); t += d
    return out
nk, ns, st = sv.pick_sentence_takes(k, s, "일단 삼성은 다음 달 로봇을 공개해.")
assert nk[0][0] < 0.05 and sv.relisten_heads(k, s, st["spans"], listen) == 1
nk, ns, st = sv.pick_sentence_takes(k, s, "일단 삼성은 다음 달 로봇을 공개해.")
assert nk[0][0] >= 0.55, nk
# 대본보다 더 말한 곳은 말한 대로 자막
nk, ns, st = pick("근데 여기서 진짜 돈 냄새 나는 포인트.", [(0.0, W("근데 여기서 진짜 돈 냄새 진동하는 포인트"))])
assert "진동하는" in ns[0]["text"] and "나는" not in ns[0]["text"], ns
# ── C4633: 쉼표 없는 긴 문장 — 앞부분에 바로 이어 말하다 만 뒷부분 말고, 나중에 끝까지 다시 말한 뒷부분 ──
LONG = "컵 천장인 10월 고점만 뚫어주면 5월 고점까지 60% 넘게 열려 있어. 이 히든 종목의 이름부터 알려줄게."
k, s = make([(0.0, W("컵 천장인 10월 고점만 뚫어주면")), (3.0, W("5월 고점까지 60% 넘게")),
             (12.0, W("5월 고점까지 60% 넘게 열려있어")), (16.0, W("이 히든 종목의 이름부터 알려줄게"))])
nk, ns, st = sv.pick_sentence_takes(k, s, LONG)
txt = " ".join(x["text"] for x in ns)
assert "열려 있어" in txt and not any(2.9 < a < 11 for a, *_ in nk) and not st["short"], (nk, txt)
k, s = make([(0.0, W("컵 천장인 10월 고점만 뚫어주면")), (3.0, W("5월 고점까지 60% 넘게")), (16.0, W("이 히든 종목의 이름부터 알려줄게"))])
assert len(sv.pick_sentence_takes(k, s, LONG)[2]["short"]) == 1        # 끝까지 말한 게 없으면 알려 준다
# ── C4645 (편집 전·후 비교) ──
g = sv.glue_number_bits([{"word": "48", "start": 0, "end": .3}, {"word": ",000원을", "start": .3, "end": .8},
                         {"word": "60", "start": 1, "end": 1.2}, {"word": "%", "start": 1.2, "end": 1.4}, {"word": "넘게", "start": 1.4, "end": 1.7}])
assert [w["word"] for w in g] == ["48,000원을", "60%", "넘게"] and g[0]["end"] == .8, g
# 비슷한 길이라도 소리가 전혀 다르면, 끝맺음을 짧게 바꿨으면 → 말한 대로 자막
nk, ns, st = pick("무료 공부방에서 콕 집어서 알려주고 있어.", [(0.0, W("무료 공부방에서 싹 다 그냥 떠먹여주고 있어"))])
assert "떠먹여주고" in ns[0]["text"] and "집어서" not in ns[0]["text"], ns
nk, ns, st = pick("연기금은 사흘 연속으로 담고 있는 거지!", [(0.0, W("연기금은 사흘 연속으로 담고 있어"))])
assert ns[0]["text"].endswith("담고 있어"), ns
nk, ns, st = pick("연기금은 사흘 연속으로 담고 있는 거지!", [(0.0, W("연기금은 사흘 연속으로 담고 있는 거지"))])
assert "있는 거지" in ns[0]["text"], ns
# 느린 클립: 안에서 소리가 꺼지는 데서 나누고, 앞 엔지로 안 갈렸으면 원래대로
import numpy as np
A = np.full(16000 * 3, .1, dtype=np.float32) * np.sign(np.sin(np.arange(48000) * .3)).astype(np.float32)
A[int(16000 * .9):int(16000 * .98)] = 0
k, s = make([(0.0, W("운전자가 없는 차는", 1.0))])
kr, sg, n = sv.split_slow_clips(k, s, [(0.0, 3.0, None)], A)
assert n == 1 and len(kr) == 2 and abs(kr[1][0] - .94) < .03, kr
heard = lambda g: W2
W2 = [{"word": "다시", "start": 0.1, "end": .5}]
kr2, sg2 = sv.rejoin_splits(kr, sg, heard)
assert len(kr2) == 1 and kr2[0][1] == 3.0 and sg2[0]["text"] == "운전자가 없는 차는", (kr2, sg2)
sg[1]["ng_head"] = True                                               # 뒤 조각만 표시 = 다음 문장 것 → 붙이고 다시 듣는다
kr2, sg2 = sv.rejoin_splits(kr, sg, heard)
assert len(kr2) == 1 and sg2[0]["heard"][0]["word"] == "다시"
sg[1].pop("ng_head"); sg[0]["ng_head"] = True                         # 앞이 엔지, 뒤가 오케이 → 나눈 채로
assert len(sv.rejoin_splits(kr, sg, heard)[0]) == 2
# 작게 말한 끝말 '콜?' — 고른 클립 바로 뒤 무음 속에서 찾는다
old = sv._transcribe_array
sv._transcribe_array = lambda a, t, *x, **y: [{"word": "챙겨가자", "start": .2, "end": 1.0}, {"word": "콜?", "start": 1.1, "end": 1.3}]
t = sv.find_lost_tails([(0.0, 1.0, 0, 0)], [(1.0, [{"syl": "콜", "word": "콜?"}])], A, 3.0)
assert len(t) == 1 and t[0][2] == "콜?" and t[0][0] >= 1.0, t
sv._transcribe_array = old
# ── 이어지는 자리·클립 끝 (2026-12-24 사용자 요청) ──
def tone(*spans, n=6.0):
    x = np.zeros(int(16000 * n), dtype=np.float32) + 1e-4 * np.sign(np.sin(np.arange(int(16000 * n)) * .9)).astype(np.float32)
    for a, b, v in spans:
        x[int(a * 16000):int(b * 16000)] = v * np.sin(np.arange(int(b * 16000) - int(a * 16000)) * .3)
    return x
# '이게 바로 | 이게 바로 오늘' : 받아쓰기 시각(1.3)이 아니라 소리가 꺼진 데(1.5~1.6) 뒤에서 시작
A = tone((1.0, 1.5, .1), (1.6, 3.0, .1))
r = sv.snap_inner_cuts([(1.3, 3.0, 0, 0)], [(1.0, 3.0, 0, 0)], A)
assert 1.53 <= r[0][0] <= 1.62 and r[0][1] == 3.0, r
# 앞 엔지 꼬리 0.1초 뒤 쉼 → 쉰 뒤부터 / 무음에서 시작한 클립은 그대로
A = tone((1.0, 1.3, .1), (1.6, 3.0, .1))
r = sv.snap_inner_cuts([(1.2, 3.0, 0, 0)], [(1.0, 1.3, 0, 0), (1.6, 3.0, 0, 0)], A)
assert abs(r[0][0] - 1.6) < .03, r
A = tone((1.6, 3.0, .1))
assert abs(sv.snap_inner_cuts([(1.6, 3.0, 0, 0)], [(1.6, 3.0, 0, 0)], A)[0][0] - 1.6) < .01
# '일|단' : 무음 컷이 버린 짧고 큰 첫소리를 되살린다. 작은 소리(숨)는 안 살린다
A = tone((1.3, 1.45, .1), (1.6, 3.0, .1))
assert 1.24 <= sv.snap_inner_cuts([(1.6, 3.0, 0, 0)], [(1.6, 3.0, 0, 0)], A)[0][0] <= 1.31
A = tone((1.3, 1.45, .01), (1.6, 3.0, .1))
assert abs(sv.snap_inner_cuts([(1.6, 3.0, 0, 0)], [(1.6, 3.0, 0, 0)], A)[0][0] - 1.6) < .01
# 쉼을 건너 길게 적힌 낱말은 뒤 클립 말
w = sv.unstretch_word({"word": "차트", "start": 1.4, "end": 3.2}, [(0, 1.8), (3.0, 4.0)])
assert w["start"] == 3.0
assert sv.unstretch_word({"word": "바로", "start": 1.0, "end": 1.4}, [(0, 1.2), (1.3, 4.0)])["start"] == 1.0
# ── C4646 편집본 ── 끝말 '해' 는 앞 문장 클립에
k, s = make([(0.0, W("일을 가르쳐야 하고 수백 대를 한꺼번에 부려야")), (15.0, W("해 그래서 엘지는 아예 로봇 천 대를 모아놓고"))])
nk, ns, st = sv.pick_sentence_takes(k, s, "일을 가르쳐야 하고, 수백 대를 한꺼번에 부려야 해. 그래서 엘지는 아예 로봇 천 대를 모아놓고.")
assert len(ns) == 1 or (ns[0]["text"].rstrip(".").endswith("부려야 해") and ns[1]["text"].startswith("그래서")), ns
# 종목 이름만 부르는 클립 = '바로~~ / ○○야!', 첫마디 = '잠깐!'
sg = [{"start": 0.0, "end": 2.0, "text": "잠깐, 평생 싸우던 삼성이랑", "words": [{"word": "잠깐,", "start": 0, "end": .4}, {"word": "평생", "start": .5, "end": .9}, {"word": "싸우던", "start": .9, "end": 1.4}, {"word": "삼성이랑", "start": 1.4, "end": 2.0}]},
      {"start": 5.0, "end": 7.5, "text": "바로 씨메스로보틱스야", "words": [{"word": "바로", "start": 5.0, "end": 5.8}, {"word": "씨메스로보틱스야", "start": 6.2, "end": 7.4}]}]
got = [x["text"] for x in sv.subtitle_chunks_for_timeline(sg, [(0, 2.0, 0, 2000000), (5.0, 7.5, 2000000, 4500000)], 10, "", {})]
assert got[0] == "잠깐!" and got[-2:] == ["바로~~", "씨메스로보틱스야!"], got
assert not sv._is_name_call([{"word": "바로"}, {"word": "그다음이야"}, {"word": "근데"}])
# 클립 끝: 길게 끄는 끝소리는 소리가 줄 때 자르고, 작아졌다 다시 나는 끝말은 살린다
n = 48000; t_ = np.arange(n) / 16000; car = np.sin(np.arange(n) * .3)
env = np.where(t_ < 1.0, .3, .3 * 10 ** (-(t_ - 1.0) * 100 / 20))            # 1.0초부터 1초에 100dB 씩 줄어듦
A = (env * car).astype(np.float32)
r = sv.extend_clip_tails([(0.2, 1.35, 0, 0)], [(0.2, 1.35, 0, 0)], A, 3.0)
assert 1.1 <= r[0][1] <= 1.3, r
A = np.where((t_ > 1.45) & (t_ < 1.6), .06, np.where(t_ < 1.3, .3, .01)) * car        # 작은 끝말
r = sv.extend_clip_tails([(0.2, 1.35, 0, 0)], [(0.2, 1.35, 0, 0)], A.astype(np.float32), 3.0)
assert r[0][1] >= 1.6, r
# 자막 바뀌는 자리 = 앞말 소리가 줄어든 데 (받아쓰기 시각 1.0 은 이르고 실제로는 1.2 에 꺼짐), 붙은 채로·너무 짧지 않게
A = np.where((t_ > 1.18) & (t_ < 1.25), .002, .2) * car
ch = [{"start_us": 0, "end_us": 1000000, "text": "올해 5월에"}, {"start_us": 1000000, "end_us": 2000000, "text": "나란히 투자했는데"}]
assert sv.settle_subtitle_bounds(ch, [(0.0, 2.0, 0, 2000000)], A.astype(np.float32)) == 1
assert 1150000 <= ch[1]["start_us"] <= 1260000 and ch[0]["end_us"] == ch[1]["start_us"] and ch[1]["end_us"] == 2000000, ch
ch = [{"start_us": 0, "end_us": 1000000, "text": "가"}, {"start_us": 1000000, "end_us": 1310000, "text": "나"}]
sv.settle_subtitle_bounds(ch, [(0.0, 1.31, 0, 1310000)], A.astype(np.float32))
assert ch[1]["end_us"] - ch[1]["start_us"] >= 300000, ch
assert sv.settle_subtitle_bounds(ch, [(0.0, 1.31, 0, 1310000)], None) == 0
# 쉬지 않고 다음 말을 이어 한 클립: 끝말이 잘리지 않게 소리가 꺼진 데까지
r = sv.snap_inner_cuts([(0.2, 1.0, 0, 0)], [(0.2, 2.8, 0, 0)], A.astype(np.float32))
assert 1.17 <= r[0][1] <= 1.26, r
# 완성 클립 끝말 검사: 소리 한가운데서 잘렸으면 말끝(1.6)까지, 다음 말(1.9~)은 안 딸려 오게 / 뒤가 조용하면 듣지도 않음
A = (np.where((t_ < 1.6) | ((t_ > 1.75) & (t_ < 2.3)), .2, 1e-4) * car).astype(np.float32)
calls = []
def fake_tr(x, off, *a, **k):
    e = off + len(x) / 16000 - 0.2; calls.append(e)
    return [{"word": w, "start": st, "end": st + .2} for w, st in (("날이", .4), ("타점이고", 1.0), ("오월", 1.8)) if st + .15 <= e]
old = sv._transcribe_array; sv._transcribe_array = fake_tr
kr, h, log = sv.verify_tails([(0.2, 1.3, 0, 0)], [{"text": "날이 타점이고"}], A, 3.0)
assert h == 1 and len(log) == 1 and 1.55 <= kr[0][1] <= 1.7, (kr, log)
calls.clear()
kr, h, log = sv.verify_tails([(0.2, 1.65, 0, 0), (1.75, 2.35, 0, 0)], [{"text": "날이 타점이고"}, {"text": "오월"}], A, 3.0)
assert not log and not calls and kr[0][3] == kr[1][2], (kr, log)
sv._transcribe_array = lambda *a, **k: []                               # 아무것도 못 들으면 안 늘린다
assert not sv.verify_tails([(0.2, 1.3, 0, 0)], [{"text": "날이 타점이고"}], A, 3.0)[2]
sv._transcribe_array = old
print("NG 테이크 테스트 통과")
