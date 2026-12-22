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
assert "폴더블폰" not in s2 and m2 == b2 and sv.MARK_WORD in m2 and len(br2) == 3
# 자료 대본이 비면 원본 대본이 차트 나열 자리(마지막 문장)도 맡는다
assert sv.split_two_scripts(ORIG, "")[2] == ORIG
assert "번호·기호" in sv.two_scripts_warning(MAT, broll)
assert "많이 달라요" in sv.two_scripts_warning("오늘 날씨가 맑습니다. 내일은 비가 많이 옵니다. 우산을 꼭 챙기세요.", broll)
assert not sv.two_scripts_warning("진짜 대박! 이게 바로 오늘의 원픽이야! 믿어져?", "")
# ── 자료 자리: 실제 검색기 대본(조선주) 번호 22개가 모두 자기 말에서 시작해야 한다 (2026-12-23 "제대로 위치에 안 들어가") ──
import re
HERE = Path(__file__).parent
orig = (HERE / "data/조선주_원래대본.txt").read_text(encoding="utf-8")
segs, clips, tt = [], [], 0.0
for line in re.split(r"(?<=[.?!,])\s+|\n+", orig):
    if line.strip():
        a, ws = tt, []
        for w in line.split():
            ws.append({"word": w, "start": tt, "end": tt + .13 * len(w)}); tt += .13 * len(w)
        segs.append({"start": a, "end": tt, "words": ws, "text": line}); clips.append((a, tt, int(a * 1e6), int(tt * 1e6)))
chunks = sv.subtitle_chunks_for_timeline(segs, clips, 10, "", {})
_, _, place, brs = sv.split_two_scripts(orig, (HERE / "data/조선주_검색기대본_괄호.txt").read_text(encoding="utf-8"))
brs = [b for b in brs if any(i["no"] for i in b["items"])]
times = sv.expand_to_clips(sv.locate_script_spans(place, [tuple(b["span"]) for b in brs], chunks), clips)
at = {}
for b, t0 in zip(brs, times):
    later = [(i["start"], b["span"][1]) for i in b["items"][1:]]
    st = [t0] + (sv.locate_script_spans(place, later, chunks, precise_start=True) if later else [])
    for i, x in zip(b["items"], st):
        at[i["no"]] = x and x[0] / 1e6
def said(text):
    k = sv._norm_chars(orig[:orig.index(text)]); n = 0
    for s in segs:
        for w in s["words"]:
            if n + len(sv._norm_chars(w["word"])) > len(k):
                return w["start"]
            n += len(sv._norm_chars(w["word"]))
assert sorted(at) == list(range(1, 23)) and all(v is not None for v in at.values()), at
for no, text in {2: "대통령이 페루에", 13: "한국카본, 동성", 14: "동성화인텍", 17: "가스선이든", 18: "한국에서 짓든", 22: "기관 전체로는"}.items():
    assert abs(at[no] - said(text)) < 0.7, (no, at[no], said(text))
# 한 클립에 문장이 여러 개면 옆 문장까지 덮지 않는다. 컷 경계가 가까우면 거기까지
assert sv.expand_to_clips([(3_000_000, 5_000_000)], [(0, 0, 0, 5_200_000)]) == [(3_000_000, 5_200_000)]
print("두 대본 테스트 통과")
