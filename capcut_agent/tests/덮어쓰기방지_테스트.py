"""덮어쓰기 방지 테스트. 실행: python tests/덮어쓰기방지_테스트.py

- 같은 이름 draft가 있으면 (2), (3)… 으로 비켜 가는지
- ../ 같은 이름이 차단되는지
- 캡컷으로 복사할 때 기존 같은 이름 프로젝트가 백업된 뒤 교체되는지
"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import server as sv
from fastapi import HTTPException


def main():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)

        # 1) _unique_name
        (root / "영상").mkdir()
        assert sv._unique_name(root, "영상") == "영상 (2)"
        (root / "영상 (2)").mkdir()
        assert sv._unique_name(root, "영상") == "영상 (3)"
        assert sv._unique_name(root, "새영상") == "새영상"

        # 2) _safe_child: 밖으로 나가는 이름 차단
        for bad in ["../밖", "..\\밖", "..", ".", "", "a/b"]:
            try:
                sv._safe_child(root, bad)
                raise AssertionError(f"차단 안 됨: {bad!r}")
            except HTTPException:
                pass
        assert sv._safe_child(root, "영상 (2)") == root / "영상 (2)"

        # 3) copy_to_capcut: 기존 프로젝트 백업 후 교체
        outputs = root / "outputs"
        src = outputs / "영상"
        src.mkdir(parents=True)
        (src / "draft_content.json").write_text('{"new": true}', encoding="utf-8")
        capcut = (root / "home" / "AppData" / "Local" / "CapCut" / "User Data"
                  / "Projects" / "com.lveditor.draft")
        dst = capcut / "영상"
        dst.mkdir(parents=True)
        (dst / "draft_content.json").write_text('{"edited": true}', encoding="utf-8")
        (dst / "편집메모.txt").write_text("지우면 안 됨", encoding="utf-8")

        old_output, old_profile = sv.OUTPUT_DIR, os.environ.get("USERPROFILE")
        sv.OUTPUT_DIR = outputs
        os.environ["USERPROFILE"] = str(root / "home")
        try:
            res = asyncio.run(sv.copy_to_capcut("영상"))
            if hasattr(res, "body"):  # 실제 FastAPI
                data = json.loads(res.body.decode("utf-8"))
                assert data["success"] and data["backup"], data
                backup = Path(data["backup"])
            else:  # 테스트용 스텁 환경: 파일 결과로 확인
                backups = list((outputs / "backups" / "캡컷복사전").iterdir())
                assert len(backups) == 1, backups
                backup = backups[0]
            assert (backup / "편집메모.txt").read_text(encoding="utf-8") == "지우면 안 됨"
            assert json.loads((backup / "draft_content.json").read_text(encoding="utf-8")) == {"edited": True}
            assert json.loads((dst / "draft_content.json").read_text(encoding="utf-8")) == {"new": True}

            # 경로 조작 이름은 복사에서도 차단
            try:
                asyncio.run(sv.copy_to_capcut("../영상"))
                raise AssertionError("copy ../ 차단 안 됨")
            except HTTPException:
                pass
        finally:
            sv.OUTPUT_DIR = old_output
            if old_profile is None:
                os.environ.pop("USERPROFILE", None)
            else:
                os.environ["USERPROFILE"] = old_profile

    print("덮어쓰기 방지 테스트 전부 통과")


if __name__ == "__main__":
    main()
