"""자료 검색기 대본(찾기 표시·끼워 넣은 말) → 자막용 대본이 원래 대본과 같아야 한다 (사용자 대본 2026-12 조선주)."""
import sys, re, difflib
from pathlib import Path
HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
import server as sv

orig = (HERE / "data/조선주_원래대본.txt").read_text(encoding="utf-8")
norm = lambda s: re.sub(r"['\"]", "", s.replace(sv.MARK_WORD, "")).split()
# (2026-12-21 규칙) ; $ @ % 표시 안 말은 대본 그대로, 나머지 표시('말' ?말? !말!)는 자막용 대본에서 아예 뺀다
#  → 자막용 대본 = 원래 대본에서 그 표시 말(+붙은 조사)만 빠진 것
DROPPED = {"배가", "한화오션을", "가스선.", "삼성중공업이랑,", "탱크를", "한국카본,", "동성화인텍을", "군함이든", "가스선이든,"}
for name in ("조선주_검색기대본.txt", "조선주_검색기대본_괄호.txt"):
    clean, br = sv.parse_broll_script((HERE / "data" / name).read_text(encoding="utf-8"))
    a = [w for w in norm(clean) if re.sub(r"[.,?!]", "", w)]
    b, left = [], {}
    for w in norm(orig):                       # 표시 말은 대본에 한 번씩만 (같은 말이 표시 없이 또 나오면 남김)
        if w in DROPPED and w not in left:
            left[w] = 1; continue
        b.append(w)
    diff = [(op, a[i1:i2], b[j1:j2]) for op, i1, i2, j1, j2 in
            difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if op != "equal"]
    assert not diff, (name, diff)
    for kw in ("액화질소", "세계지도", "lng", "한화엔진s", "코스피"):
        assert kw not in clean, (name, kw)
    if br:
        assert sorted(it["no"] for x in br for it in x["items"] if it["no"] is not None) == list(range(1, 23)), name

# 표시만 있는 괄호('[15. !한화엔진!]')는 다음 문장에 붙는다 (안 그러면 자막 자리를 못 찾아 자료가 빠짐)
clean, br = sv.parse_broll_script((HERE / "data/조선주_검색기대본_괄호.txt").read_text(encoding="utf-8"))
b15 = next(b for b in br if any(it["no"] == 15 for it in b["items"]))
assert clean[b15["span"][0]:b15["span"][1]].startswith("근데 구독자들한테"), clean[b15["span"][0]:b15["span"][1]]

# '60%' 같은 숫자 퍼센트는 찾기 표시가 아니다
c, _ = sv.parse_broll_script("대장주들이 고점 대비 60% 가까이 토막이 났고 20% 올랐어.")
c = c.replace(sv.MARK_WORD, "")
assert c == "대장주들이 고점 대비 60% 가까이 토막이 났고 20% 올랐어.", c
# 조사가 붙은 한 단어 표시는 말한 것 → 남긴다
c, _ = sv.parse_broll_script("1. !한화오션!을 체크해. 2. ?기름값?이야.")
c = c.replace(sv.MARK_WORD, "")
assert c.split() == ["체크해.", "."], c          # 자료용 표시 말(+조사)은 자막용 대본에서 뺌
# 찾기 표시 안 말은 대본으로 자막에 채워 넣지 않는다 (사용자 2026-12-21) — 말한 건 들린 대로
def make(words):
    t, ws = 0.0, []
    for w in words:
        ws.append({"word": w, "start": t, "end": t + 0.4}); t += 0.4
    return [(0.0, t, 0, int(t * 1e6))], [{"start": 0.0, "end": t, "text": " ".join(words), "words": ws}]
clean, _ = sv.parse_broll_script("오늘 1. !제미나이! 기사 봤는데 진짜 대박이야.")
k, segs = make(["오늘", "기사", "봤는데", "진짜", "대박이야"])
nk, ns, st = sv.select_script_takes(k, segs, clean)
txt = sv.strip_periods(" ".join(x["text"] for x in ns))
assert "제미나이" not in txt and "기사 봤는데" in txt, txt
chunks = sv.subtitle_chunks_for_timeline(segs, k, 12, clean) if hasattr(sv, "subtitle_chunks_for_timeline") else []
assert not any("제미나이" in c["text"] for c in chunks), chunks
# 말한 문장이 통째로 표시 안에 있어도 자막에 그대로 나온다
clean, _ = sv.parse_broll_script("2. ;대통령이 페루에 갔는데, 거기서 손을 잡았;어.")
k, segs = make(["대통령이", "페루에", "갔는데,", "거기서", "손을", "잡았어"])
nk, ns, st = sv.select_script_takes(k, segs, clean)
txt = sv.strip_periods(" ".join(x["text"] for x in ns))
assert "대통령이 페루에 갔는데" in txt and "\u2063" not in txt, txt
# 표시 뒤에 조사가 붙어 말한 것('!삼성전자!가')도 자막에 남는다 (2026-12-21 점검에서 빠지던 것)
clean, _ = sv.parse_broll_script("[1. !삼성전자!가 실적을 크게 냈어.]")
k, segs = make(["삼성전자가", "실적을", "크게", "냈어"])
nk, ns, st = sv.select_script_takes(k, segs, clean, marked_script=sv.parse_broll_script("[1. !삼성전자!가 실적을 크게 냈어.]", marks=True)[0])
txt = sv.strip_periods(" ".join(x["text"] for x in ns))
assert txt.startswith("삼성전자가"), txt

# ;말;(기사 표시)은 살린다 — 대본 그대로 자막에 (빠진 말도 채워 넣음)
clean, _ = sv.parse_broll_script("오늘 1. ;제미나이; 기사 봤는데 진짜 대박이야.")
assert sv.MARK_WORD not in clean, repr(clean)
k, segs = make(["오늘", "기사", "봤는데", "진짜", "대박이야"])
nk, ns, st = sv.select_script_takes(k, segs, clean)
txt = sv.strip_periods(" ".join(x["text"] for x in ns))
assert "제미나이" in txt, txt
# ; $ @ % 표시는 기호만 빼고 말은 대본 그대로, 나머지 기호·특수문자 낀 말은 자막에 끼워 넣지 않음 (사용자 2026-12-21)
c, br = sv.parse_broll_script("[1. ;삼성전자 실적이 좋아;.] [2. $HD현대, 잠수함$ 수출이야.] [3. @코스피 반등@이야.] [4. %AI 반도체%가 핵심.]")
assert sv.MARK_WORD not in c and c.split() == "삼성전자 실적이 좋아. HD현대, 잠수함 수출이야. 코스피 반등이야. AI 반도체가 핵심.".split(), repr(c)
assert [it["no"] for b in br for it in b["items"]] == [1, 2, 3, 4]
c, _ = sv.parse_broll_script("5. !코스피!가 올랐어. 로봇%을 만드는 #태그 회사. 60%의 3.7% +26% 1,300억")
assert "코스피" not in c, c
marked = [w for w in c.split() if sv.MARK_WORD in w]
assert [w.replace(sv.MARK_WORD, "") for w in marked] == ["로봇%을", "#태그"], marked
print("찾기 표시 테스트 통과")
