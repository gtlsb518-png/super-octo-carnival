"""자료 보존 테스트. 실행: python tests/자료보존_테스트.py

- 영상 2개를 이어서 만들어도 첫 영상 자료가 사라지지 않는지
- 같은 이름 draft를 다시 만들어도(자막 수정 재생성) 자료 복사본이 남는지
- 캡컷으로 복사하면 자료 경로가 캡컷 프로젝트 안쪽을 가리키는지
- 순서 배치로 만든 영상도 자료가 그 draft 안에 복사되는지
- 편집 끝난 프로젝트에 자료를 넣어도 자료가 그 프로젝트 안에 복사되는지
"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import server as sv
from PIL import Image


def material_path(draft_dir: Path, name: str) -> str:
    dc = json.loads((draft_dir / "draft_content.json").read_text(encoding="utf-8"))
    return [m["path"] for m in dc["materials"]["videos"]
            if m["material_name"] == name][0]


def main():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        out = root / "outputs"
        shared = root / "materials"
        shared.mkdir()
        img = shared / "자료.png"
        Image.new("RGB", (100, 100), (255, 0, 0)).save(img)
        vid = root / "영상.mp4"
        vid.write_bytes(b"fake")

        d1 = sv.build_draft(vid, [], 10.0, out, draft_name="영상1",
                            append_files=[img])
        p1 = material_path(d1, "자료.png")
        assert Path(p1).exists(), "첫 영상 자료 복사본이 없음"
        # draft_meta_info의 자료 목록도 공용 폴더가 아니라 복사본을 가리켜야 한다
        meta = json.loads((d1 / "draft_meta_info.json").read_text(encoding="utf-8"))
        meta_paths = meta["draft_materials"][0]["value"]
        assert p1 in meta_paths, "메타 정보가 자료 복사본을 가리키지 않음"
        assert str(img).replace("\\", "/") not in meta_paths, \
            "메타 정보가 공용 폴더 원본을 가리킴"

        # 윈도우 경로: 저장된 슬래시 표기를 역슬래시 Path로도 바꿔야 한다
        win_src = r"C:\Users\me\CapCut\outputs\영상1"
        win_dst = r"C:\Users\me\AppData\Local\CapCut\영상1"
        stored = "C:/Users/me/CapCut/outputs/영상1/materials/자료.png"
        fixed = sv._rewrite_material_paths(stored, win_src, win_dst)
        assert fixed == "C:/Users/me/AppData/Local/CapCut/영상1/materials/자료.png", \
            f"윈도우 경로 교체 실패: {fixed}"

        # 두 번째 영상: 공용 폴더의 같은 이름 파일이 다른 내용으로 바뀐 상황
        Image.new("RGB", (100, 100), (0, 0, 255)).save(img)
        d2 = sv.build_draft(vid, [], 10.0, out, draft_name="영상2",
                            append_files=[img])
        p2 = material_path(d2, "자료.png")
        assert Path(p2).exists(), "두 번째 영상 자료 복사본이 없음"
        assert Path(p1).exists(), "두 번째 영상을 만들자 첫 영상 자료가 사라짐"
        assert Path(p1).read_bytes() != Path(p2).read_bytes(), \
            "첫 영상 자료가 두 번째 영상 자료로 바뀜"

        # 같은 이름 재생성(자막 수정)에도 자료가 남아야 한다
        sv.build_draft(vid, [], 10.0, out, draft_name="영상1",
                       append_files=[Path(p1)])
        assert Path(p1).exists(), "같은 이름 재생성에서 자료가 사라짐"

        # 캡컷으로 복사하면 경로가 캡컷 프로젝트 안 materials를 가리켜야 한다
        capcut = (root / "home" / "AppData" / "Local" / "CapCut"
                  / "User Data" / "Projects" / "com.lveditor.draft")
        capcut.mkdir(parents=True)
        old_output, old_profile = sv.OUTPUT_DIR, os.environ.get("USERPROFILE")
        sv.OUTPUT_DIR = out
        os.environ["USERPROFILE"] = str(root / "home")
        try:
            asyncio.run(sv.copy_to_capcut("영상1"))
        finally:
            sv.OUTPUT_DIR = old_output
            if old_profile is None:
                os.environ.pop("USERPROFILE", None)
            else:
                os.environ["USERPROFILE"] = old_profile
        dst = capcut / "영상1"
        assert (dst / "materials" / "자료.png").exists()
        txt = (dst / "draft_content.json").read_text(encoding="utf-8")
        assert str(dst / "materials").replace("\\", "/") in txt
        assert str(out / "영상1" / "materials").replace("\\", "/") not in txt

        # 순서 배치: 공용 폴더 자료가 바뀌어도 먼저 만든 순서 영상이 안 바뀌어야 한다
        seq_img = shared / "순서.png"
        Image.new("RGB", (100, 100), (255, 0, 0)).save(seq_img)
        s1, _ = sv.build_sequence_draft([seq_img], out, draft_name="순서1")
        sp1 = material_path(s1, "순서.png")
        assert str(s1 / "materials").replace("\\", "/") in sp1, \
            "순서 배치 자료가 draft 안에 복사되지 않음"
        Image.new("RGB", (100, 100), (0, 0, 255)).save(seq_img)
        s2, _ = sv.build_sequence_draft([seq_img], out, draft_name="순서2")
        sp2 = material_path(s2, "순서.png")
        assert Path(sp1).exists() and Path(sp1).read_bytes() != Path(sp2).read_bytes(), \
            "두 번째 순서 영상을 만들자 첫 순서 영상 자료가 바뀜"

        # 편집 끝난 프로젝트에 자료 넣기: 자료가 그 프로젝트 폴더 안에 복사돼야 한다
        proj = capcut / "프로젝트1"
        proj.mkdir(parents=True)
        (proj / "draft_content.json").write_text(json.dumps({
            "id": "TID", "duration": 10_000_000,
            "canvas_config": {"width": 1080, "height": 1920},
            "materials": {"texts": [{"id": "T1", "content": json.dumps(
                {"text": "안녕하세요 반갑습니다"}, ensure_ascii=False)}],
                          "videos": [], "video_effects": [], "material_animations": []},
            "tracks": [
                {"type": "video", "name": "", "segments": [
                    {"id": "S0", "material_id": "M0",
                     "target_timerange": {"start": 0, "duration": 10_000_000}}]},
                {"type": "text", "name": "", "segments": [
                    {"id": "S1", "material_id": "T1",
                     "target_timerange": {"start": 0, "duration": 10_000_000},
                     "clip": {"transform": {"y": -0.1941}}}]},
            ]}, ensure_ascii=False), encoding="utf-8")
        inject_img = shared / "넣을자료.png"
        Image.new("RGB", (100, 100), (255, 0, 0)).save(inject_img)

        class FakeRequest:
            async def body(self):
                return json.dumps({
                    "project": "프로젝트1",
                    "script": "[안녕하세요 반갑습니다]",
                    "broll": [{"files": [str(inject_img)]}]},
                    ensure_ascii=False).encode("utf-8")

        old_backup = sv.BACKUP_DIR
        sv.BACKUP_DIR = root / "backups"
        os.environ["USERPROFILE"] = str(root / "home")
        try:
            asyncio.run(sv.apply_broll(FakeRequest()))
        finally:
            sv.BACKUP_DIR = old_backup
            if old_profile is None:
                os.environ.pop("USERPROFILE", None)
            else:
                os.environ["USERPROFILE"] = old_profile
        copied = proj / "materials" / "넣을자료.png"
        assert copied.exists(), "프로젝트에 넣은 자료가 프로젝트 안에 복사되지 않음"
        dc = json.loads((proj / "draft_content.json").read_text(encoding="utf-8"))
        paths = [m["path"] for m in dc["materials"]["videos"]
                 if m.get("material_name") == "넣을자료.png"]
        assert paths and str(proj / "materials").replace("\\", "/") in paths[0], \
            "넣은 자료 경로가 프로젝트 안을 가리키지 않음"
        before = copied.read_bytes()
        Image.new("RGB", (100, 100), (0, 0, 255)).save(inject_img)
        assert copied.read_bytes() == before, "공용 폴더가 바뀌자 프로젝트 자료가 바뀜"

    print("자료 보존 테스트 전부 통과")


if __name__ == "__main__":
    main()
