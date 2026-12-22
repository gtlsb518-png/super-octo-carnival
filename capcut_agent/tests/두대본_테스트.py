"""대본 칸 두 개: 원본 대본 = 자막·컷편집, 자료 대본 = 자료 자리만 (사용자 요청 2026-12-23)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import server as sv
ORIG = "그래서 한 손에 모터만 20개를 넣고, 접는 폰 경첩 기술까지 손가락에 심었어.\n'가방' 속 두산에너빌리티를 봐."
MAT = "[1. 그래서 한 손에 ;모터 사진; 모터만 20개를 넣고,] [2. '폴더블폰 경첩' 접는 폰 경첩 기술까지 손가락에 심었어.]\n[3. !두산에너빌리티!를 봐.]"
marked, script, broll, br = sv.split_two_scripts(ORIG, MAT)
assert marked == script == ORIG                                   # 자막·컷은 원본 그대로 (따옴표 안 말도 말하는 말)
assert "폴더블폰" not in script and "사진" not in script
assert [it["no"] for b in br for it in b["items"]] == [1, 2, 3]
assert not sv.two_scripts_warning(ORIG, broll)
def make(clips):
    k, s = [], []
    for t0, txt in clips:
        ws, t = [], t0
        for w in txt.split():
            ws.append({"word": w, "start": t, "end": t + .35}); t += .35
        k.append((t0, t, int(t0 * 1e6), int(t * 1e6))); s.append({"start": t0, "end": t, "text": txt, "words": ws})
    return k, s
k, s = make([(0.0, "그래서 한 손에 모터만 20개를 넣고"), (4.0, "접는 폰"), (6.0, "접는 폰 경첩 기술까지 손가락에 심었어"),
             (9.0, "가방 속 두산에너빌리티를 봐")])
nk, ns, st = sv.pick_sentence_takes(k, s, marked)
subs = sv.subtitle_chunks_for_timeline(ns, nk, 10, "", {})
txt = " ".join(c["text"] for c in subs)
assert "두산에너빌리티를" in txt and "가방" in txt and "폴더블폰" not in txt and "사진" not in txt, txt
t = sv.locate_script_spans(broll, [tuple(b["span"]) for b in br], subs)
assert all(t) and t[0][0] == 0 and t[1][0] > t[0][0] and t[2][0] > t[1][0], t      # 자료 자리는 자료 대본으로 찾는다
# 원본 칸이 비면 예전처럼 자료 대본 하나로
m2, s2, b2, br2 = sv.split_two_scripts("", MAT)
assert s2 == b2 and "폴더블폰" not in s2 and sv.MARK_WORD in m2 and len(br2) == 3
# 자료 대본이 비면 원본 대본이 차트 나열 자리(마지막 문장)도 맡는다
assert sv.split_two_scripts(ORIG, "")[2] == ORIG
assert "번호·기호" in sv.two_scripts_warning(MAT, broll)
assert "많이 달라요" in sv.two_scripts_warning("오늘 날씨가 맑습니다. 내일은 비가 많이 옵니다. 우산을 꼭 챙기세요.", broll)
assert not sv.two_scripts_warning("진짜 대박! 이게 바로 오늘의 원픽이야! 믿어져?", "")
print("두 대본 테스트 통과")
