"""자료 검색기 대본(찾기 표시·끼워 넣은 말) → 자막용 대본이 원래 대본과 같아야 한다 (사용자 대본 2026-12 조선주)."""
import sys, re, difflib
from pathlib import Path
HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
import server as sv

orig = (HERE / "data/조선주_원래대본.txt").read_text(encoding="utf-8")
norm = lambda s: re.sub(r"['\"]", "", s).split()
for name in ("조선주_검색기대본.txt", "조선주_검색기대본_괄호.txt"):
    clean, br = sv.parse_broll_script((HERE / "data" / name).read_text(encoding="utf-8"))
    a, b = norm(clean), norm(orig)
    diff = [(op, a[i1:i2], b[j1:j2]) for op, i1, i2, j1, j2 in
            difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if op != "equal"]
    assert not diff, (name, diff)
    if br:
        assert sorted(it["no"] for x in br for it in x["items"] if it["no"] is not None) == list(range(1, 23)), name

# 표시만 있는 괄호('[15. !한화엔진!]')는 다음 문장에 붙는다 (안 그러면 자막 자리를 못 찾아 자료가 빠짐)
clean, br = sv.parse_broll_script((HERE / "data/조선주_검색기대본_괄호.txt").read_text(encoding="utf-8"))
b15 = next(b for b in br if any(it["no"] == 15 for it in b["items"]))
assert clean[b15["span"][0]:b15["span"][1]].startswith("근데 구독자들한테"), clean[b15["span"][0]:b15["span"][1]]

# '60%' 같은 숫자 퍼센트는 찾기 표시가 아니다
c, _ = sv.parse_broll_script("대장주들이 고점 대비 60% 가까이 토막이 났고 20% 올랐어.")
assert c == "대장주들이 고점 대비 60% 가까이 토막이 났고 20% 올랐어.", c
# 조사가 붙은 한 단어 표시는 말한 것 → 남긴다
c, _ = sv.parse_broll_script("1. !한화오션!을 체크해. 2. ?기름값?이야.")
assert c.split() == ["한화오션을", "체크해.", "기름값이야."], c
print("찾기 표시 테스트 통과")
