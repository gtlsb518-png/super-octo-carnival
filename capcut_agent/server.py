"""
CapCut Agent - FastAPI Server (CapCut 8.7.0 호환)
무음 구간 감지 + Whisper 한국어 자막 → CapCut draft 자동 생성
"""

import asyncio
import difflib
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import AsyncGenerator

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

app = FastAPI(title="CapCut Agent")

BASE_DIR   = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
UPLOAD_DIR = BASE_DIR / "uploads"
OUTPUT_DIR = BASE_DIR / "outputs"
CUTOUT_DIR = BASE_DIR / "outputs" / "cutouts"   # 배경 지운 투명 PNG 보관

for d in [UPLOAD_DIR, OUTPUT_DIR, CUTOUT_DIR]:
    d.mkdir(parents=True, exist_ok=True)

_draft_cache: dict[str, Path] = {}
_asr_lock = asyncio.Lock()
_cancel_event = threading.Event()      # 취소 버튼 → 처리 단계마다 확인
_job_running = {"on": False}           # 동시 실행 방지
_current_progress: dict = {}           # 인식 중 취소 신호를 클립 단위로 전달
_last_job: dict = {}                   # 자막 수정 후 다시 만들 때 쓰는 마지막 작업 정보


def _safe_child(parent: Path, name: str) -> Path:
    """이름이 parent 바로 아래 폴더/파일 하나만 가리키게 한다 (../ 등으로 밖으로 못 나감)."""
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        raise HTTPException(400, "이름이 올바르지 않습니다.")
    return parent / name


def _unique_file_name(parent: Path, filename: str) -> str:
    """'이름.srt' -> 겹치면 '이름 (2).srt' (확장자 앞에 번호)."""
    stem, suf = Path(filename).stem, Path(filename).suffix
    if not (parent / filename).exists():
        return filename
    n = 2
    while (parent / f"{stem} ({n}){suf}").exists():
        n += 1
    return f"{stem} ({n}){suf}"


def _sanitize_name(name: str) -> str:
    """윈도우 폴더 이름 금지 문자를 정리한다."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip().rstrip('. ')
    return cleaned or "CapCut_Sequence"


def _unique_name(parent: Path, name: str) -> str:
    """같은 이름이 이미 있으면 '이름 (2)', '이름 (3)'… 으로 비켜 간다 (이전 draft를 지우지 않음)."""
    if not (parent / name).exists():
        return name
    n = 2
    while (parent / f"{name} ({n})").exists():
        n += 1
    return f"{name} ({n})"

# Whisper 모델 lazy init
_whisper_model = None

# ══════════════════════════════════════════════════════════
#  ★ 자막 인식 속도 설정  (이 한 줄만 바꾸면 됩니다)
#      "large-v3" = 제일 정확  (기본)
#      "medium"   = 2~3배 빠름  (종목명 등 정확도 약간 낮아짐)
#      "small"    = 더 빠름     (정확도 더 낮아짐)
#   바꾸고 저장 → 다시 실행하면, 그 모델을 처음 한 번 자동으로 내려받습니다.
#   (자막교정.txt 나 대본으로 종목명은 따로 바로잡을 수 있습니다)
# ══════════════════════════════════════════════════════════
ASR_MODEL = "large-v3"

# 자막 인식 속도(병렬): 클립을 동시에 몇 개씩 인식할지. 2~3 권장.
#   결과물은 하나씩 인식한 것과 완전히 같고(클립끼리 서로 영향 없음) 속도만 빨라진다.
ASR_WORKERS = 2
WHISPER_SR = 16000          # Whisper 입력 샘플레이트 (오디오 한 번만 뽑아 재사용)


def ensure_faster_whisper() -> tuple[bool, str]:
    """
    자막(음성인식) 패키지가 없으면 지금 실행 중인 파이썬에 자동 설치한다.
    포터블 runtime에서도 같은 python.exe에 설치되므로 별도 bat 없이 동작.
    반환: (사용 가능 여부, 안내 메시지)
    """
    import importlib
    try:
        importlib.import_module("faster_whisper")
        return True, "자막 기능 준비됨"
    except ImportError:
        pass

    cmd = [sys.executable, "-m", "pip", "install", "--no-warn-script-location", "faster-whisper"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
    except Exception as e:
        return False, f"설치 실행 실패: {e}"
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()
        return False, " / ".join(tail[-3:]) if tail else "pip 설치 실패"

    importlib.invalidate_caches()
    try:
        importlib.import_module("faster_whisper")
        return True, "자막 기능 설치 완료"
    except ImportError as e:
        return False, f"설치 후에도 불러오지 못함: {e}"


def ensure_rembg() -> tuple[bool, str]:
    """
    배경제거(이미지 누끼) 패키지가 없으면 자동 설치한다.
    캡컷의 '배경제거'는 캡컷이 직접 계산한 마스크 파일이 있어야 화면이 나오는데,
    프로그램이 만든 draft에는 그 파일이 없어서 켜두면 검은 화면이 된다.
    그래서 배경제거는 우리가 직접 해서 투명 PNG로 만들어 넣는다.
    반환: (사용 가능 여부, 안내 메시지)
    """
    import importlib
    try:
        importlib.import_module("rembg")
        importlib.import_module("PIL")
        return True, "배경제거 기능 준비됨"
    except ImportError:
        pass

    cmd = [sys.executable, "-m", "pip", "install", "--no-warn-script-location",
           "pillow", "onnxruntime", "rembg"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
    except Exception as e:
        return False, f"설치 실행 실패: {e}"
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()
        return False, " / ".join(tail[-3:]) if tail else "pip 설치 실패"

    importlib.invalidate_caches()
    try:
        importlib.import_module("rembg")
        importlib.import_module("PIL")
        return True, "배경제거 기능 설치 완료"
    except ImportError as e:
        return False, f"설치 후에도 불러오지 못함: {e}"


_rembg_session = None


def get_rembg_session():
    global _rembg_session
    if _rembg_session is None:
        from rembg import new_session
        _rembg_session = new_session("u2net")   # 첫 실행 때 모델 176MB 내려받음
    return _rembg_session


def make_cutout_png(src: Path, out_dir: Path, stroke: bool = True,
                    stroke_frac: float = 0.15) -> Path | None:
    """
    이미지 배경을 지워 투명 PNG로 저장한다. stroke가 켜져 있으면 흰색 발광 테두리도
    직접 그려 넣는다. 캡컷에서 따로 버튼을 누르지 않아도 바로 보이게 하기 위함.
    같은 설정으로 이미 만든 파일이 있으면 그대로 재사용한다.
    반환: 만들어진 PNG 경로 (실패 시 None)
    """
    from PIL import Image, ImageFilter
    from rembg import remove

    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        st = src.stat()
        key = f"{src}|{st.st_mtime_ns}|{st.st_size}|{int(stroke)}|{stroke_frac:.3f}"
    except OSError:
        return None
    out = out_dir / f"{src.stem}_cut_{hashlib.md5(key.encode()).hexdigest()[:10]}.png"
    if out.exists():
        return out

    try:
        from PIL import ImageOps
        try:
            img = ImageOps.exif_transpose(Image.open(src)).convert("RGBA")   # 회전 정보 반영
        except Exception:
            # PIL 이 못 여는 형식(avif 등) → PNG 사본으로 바꿔서 연다
            img = Image.open(prepare_image_for_capcut(src)).convert("RGBA")
        cut = remove(img, session=get_rembg_session())
        if cut.mode != "RGBA":
            cut = cut.convert("RGBA")

        if stroke and stroke_frac > 0:
            w, h = cut.size
            glow_px = max(2, round(stroke_frac * min(w, h) * 0.1))
            alpha = cut.getchannel("A")
            grown = alpha
            for _ in range(max(1, glow_px // 2)):        # 2px씩 부풀리기
                grown = grown.filter(ImageFilter.MaxFilter(5))
            grown = grown.filter(ImageFilter.GaussianBlur(max(1, glow_px / 4)))
            glow = Image.new("RGBA", cut.size, (255, 255, 255, 255))
            glow.putalpha(grown)
            cut = Image.alpha_composite(glow, cut)

        cut.save(out, "PNG")
        return out
    except Exception:
        return None


def build_cutouts(files: list[Path], out_dir: Path, stroke: bool, stroke_frac: float,
                  progress: dict | None = None) -> dict[str, str]:
    """배경제거 대상 이미지들을 투명 PNG로 미리 만들어 {원본경로: PNG경로} 로 돌려준다."""
    made: dict[str, str] = {}
    for i, f in enumerate(files):
        if progress is not None and progress.get("cancel"):
            break
        png = make_cutout_png(f, out_dir, stroke, stroke_frac)
        if png:
            made[str(f)] = str(png)
        if progress is not None:
            progress["done"] = i + 1
            progress["total"] = len(files)
    return made


def get_whisper_model():
    global _whisper_model
    if _whisper_model is None:
        from faster_whisper import WhisperModel
        try:
            _whisper_model = WhisperModel(ASR_MODEL, device="cuda", compute_type="float16",
                                          num_workers=ASR_WORKERS)
            print(f"[Whisper] GPU 로드 완료 ({ASR_MODEL}, {ASR_WORKERS}개 동시)")
        except Exception:
            # ★ CPU 는 compute_type="auto" — CPU 성능에 맞는 형식을 골라준다.
            #   "int8"을 강제하면 그 명령을 지원 안 하는 CPU에서 프로그램이
            #   통째로 꺼진다(Illegal instruction). "auto"는 그런 CPU에서
            #   자동으로 float32 등으로 내려가 안 꺼진다.
            print(f"[Whisper] GPU 실패 → CPU(auto) fallback ({ASR_MODEL})")
            _whisper_model = WhisperModel(ASR_MODEL, device="cpu", compute_type="auto",
                                          num_workers=ASR_WORKERS)
    return _whisper_model


# ══════════════════════════════════════════════════════════
# 유틸
# ══════════════════════════════════════════════════════════

def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]

def file_hash_full(path: Path) -> str:
    """파일 전체 sha256 (올린 자료가 이미 있는 파일과 같은지 비교용)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sec_to_us(sec: float) -> int:
    return int(sec * 1_000_000)

def now_us() -> int:
    return int(time.time() * 1_000_000)

FPS = 30.0
FRAME_US = int(round(1_000_000 / FPS))   # 한 프레임 길이(us)

# 자막 한 조각의 목표 글자 수 (기본값, UI에서 조절 가능).
# 어절 경계로 이 길이 안팎에서 끊는다. 완성본 참고 자막 기준 조각당 평균 9자.
MAX_SUBTITLE_CHARS = 9

# 말 사이가 이만큼 벌어지면 자막을 끊는다 (자연스러운 호흡 단위 분할)
SUB_PAUSE_BREAK_US = 350_000

def snap_to_frame(sec: float) -> float:
    """초 단위 시간을 가장 가까운 프레임 경계로 스냅 (30fps 기준)"""
    frame = round(sec * FPS)
    return frame / FPS


def snap_us_to_frame(us: int) -> int:
    """
    마이크로초 시각을 가장 가까운 프레임 경계로 스냅 (30fps).
    영상 클립 경계는 이미 프레임 단위인데 자막 조각 경계는 단어 발화 시각
    그대로라 프레임 중간에 떨어진다. 캡컷에서 자막이 한 프레임씩 어긋나
    보이는 것을 막기 위해 자막도 같은 격자에 올린다.
    """
    return int(round(round(us * FPS / 1_000_000) * 1_000_000 / FPS))


# ══════════════════════════════════════════════════════════
# ffmpeg 무음 감지
# ══════════════════════════════════════════════════════════

def detect_silence(video_path: Path, noise_db: float = -40.0, min_silence_sec: float = 0.5,
                   total_duration: float | None = None, gain_db: float = 0.0) -> list[dict]:
    # gain_db: 소리를 먼저 그만큼 키운 뒤 무음을 잰다 (사용자: "17dB 키우고 난 후에 컷편집")
    # ※ 임계값(noise_db)은 '원래 소리' 기준으로 맞춘 값이라 키운 만큼 같이 올린다.
    #   (처음엔 키운 소리에 -30dB 를 그대로 써서 숨소리·잡음까지 말로 잡혀 컷이 거의 안 됐다 — 사용자 보고 2026-12)
    gain = f"volume={gain_db}dB," if gain_db else ""
    thr = noise_db + (gain_db or 0.0)
    cmd = ["ffmpeg", "-i", str(video_path),
           "-af", f"{gain}silencedetect=noise={thr}dB:d={min_silence_sec}",
           "-f", "null", "-"]
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    output = result.stderr
    starts = [float(m) for m in re.findall(r"silence_start:\s*(-?[\d.]+)", output)]
    ends   = [float(m) for m in re.findall(r"silence_end:\s*(-?[\d.]+)", output)]
    # 영상이 무음으로 끝나면 ffmpeg이 마지막 silence_end를 출력하지 않음 → 영상 끝까지 무음 처리
    if len(starts) == len(ends) + 1 and total_duration is not None:
        ends.append(total_duration)
    # 프레임 경계로 스냅 (30fps)
    result_list = []
    for s, e in zip(starts, ends):
        s_snap = snap_to_frame(max(s, 0.0))
        e_snap = snap_to_frame(e)
        if e_snap > s_snap:
            result_list.append({"start": s_snap, "end": e_snap, "duration": round(e_snap - s_snap, 4)})
    return result_list

def extract_audio_wav(video_path: Path) -> Path | None:
    """무음 분석용으로 오디오만 작은 wav로 뽑는다 (여러 번 검사해도 빠르게)."""
    import tempfile
    out = Path(tempfile.gettempdir()) / f"_capcut_lvl_{uuid.uuid4().hex}.wav"
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(video_path),
           "-vn", "-ac", "1", "-ar", "16000", str(out)]
    try:
        subprocess.run(cmd, capture_output=True)
    except Exception:
        return None
    return out if out.exists() and out.stat().st_size > 1000 else None


def extract_audio_file(video_path: Path, out: Path) -> Path | None:
    """오디오 분리용: 영상 소리를 별도 오디오 파일(m4a)로 뽑는다."""
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(video_path),
           "-vn", "-c:a", "aac", "-b:a", "192k", str(out)]
    try:
        subprocess.run(cmd, capture_output=True, timeout=600)
    except Exception:
        return None
    return out if out.exists() and out.stat().st_size > 1000 else None


def load_audio_16k(video_path: Path):
    """
    영상에서 오디오를 '딱 한 번만' 16kHz 모노로 뽑아 메모리에 올린다.
    예전에는 클립마다 ffmpeg 를 다시 돌려 임시 wav 를 만들었는데,
    클립이 100개면 ffmpeg 도 100번 돌아서 그만큼 느렸다. 이걸 없앤다.
    실패하면 None (그러면 각 클립이 알아서 ffmpeg 로 잘라서 인식한다).
    """
    import wave
    import numpy as np
    wav = extract_audio_wav(video_path)
    if not wav:
        return None
    try:
        with wave.open(str(wav), "rb") as f:
            if f.getsampwidth() != 2 or f.getframerate() != WHISPER_SR:
                return None
            raw = f.readframes(f.getnframes())
        return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    except Exception:
        return None
    finally:
        try:
            wav.unlink(missing_ok=True)
        except Exception:
            pass


AUTO_DB_CANDIDATES = [-45.0, -40.0, -35.0, -32.0, -30.0, -27.0, -25.0, -22.0]


def auto_noise_db(audio_path: Path, min_silence_sec: float, total_duration: float,
                  head_trim: float = 0.0, tail_trim: float = 0.0,
                  min_clip_sec: float = 0.0, gain_db: float = 0.0) -> tuple[float, list[str]]:
    """
    무음 기준(dB)을 영상마다 자동으로 고른다.

    녹음 환경마다 방 소음 크기가 달라서 -40dB 가 어떤 영상에서는 딱 맞고 어떤
    영상에서는 숨소리·에어컨 소리까지 '말'로 쳐서 무음이 하나도 안 잘린다.
    그래서 여러 기준으로 실제로 재보고, 말을 자르기 시작하기 직전의 가장 센 값을 쓴다.

    판단 기준:
      - 잘라낸 비율이 늘어나는 쪽이 좋다 (무음이 실제로 없어짐)
      - 단, 0.4초 미만 조각이 25%를 넘으면 말을 토막내기 시작한 것 → 탈락
      - 전체의 75% 넘게 잘라내는 것도 과함 → 탈락
    반환: (고른 dB, 사람이 읽을 수 있는 검사 결과 줄들)
    """
    best, report = None, []
    for db in AUTO_DB_CANDIDATES:
        sil = detect_silence(audio_path, db, min_silence_sec, total_duration, gain_db)
        keeps = compute_keep_ranges(sil, total_duration, head_trim, tail_trim, min_clip_sec)
        if not keeps:
            report.append(f"  {db:>5.0f}dB → 남는 클립 없음")
            continue
        kept = sum(e - s for _a, _b, s, e in keeps) / 1e6
        removed = 1 - kept / total_duration if total_duration else 0
        tiny = sum(1 for _a, _b, s, e in keeps if e - s < 400_000) / len(keeps)
        ok = tiny <= 0.25 and removed <= 0.75
        report.append(f"  {db:>5.0f}dB → 무음 제거 {removed*100:4.1f}% / "
                      f"클립 {len(keeps):3d}개 / 짧은 조각 {tiny*100:4.1f}% {'✓' if ok else '✗'}")
        if ok and (best is None or removed > best[1]):
            best = (db, removed)
    if best is None:
        return -40.0, report + ["  → 판단 실패, 기본값 -40dB 사용"]
    report.append(f"  → 선택: {best[0]:.0f}dB (무음 {best[1]*100:.1f}% 제거)")
    return best[0], report


def get_video_duration(video_path: Path) -> float:
    cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(video_path)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
        return float(json.loads(r.stdout)["format"]["duration"])
    except Exception:
        raise RuntimeError(
            "영상 정보를 읽지 못했어요. 파일이 손상됐거나 지원하지 않는 형식일 수 있어요. "
            f"({video_path.name})")


def compute_keep_ranges(silences: list[dict], total_duration: float,
                        head_trim: float = 0.0, tail_trim: float = 0.0,
                        min_clip_sec: float = 0.0,
                        drop_clips: set[int] | None = None) -> list[tuple[float, float, int, int]]:
    """
    무음을 제외하고 남기는(keep) 구간 목록.
    반환: [(원본_start_sec, 원본_end_sec, 타임라인_start_us, 타임라인_end_us), ...]
    영상 세그먼트와 자막(draft 텍스트/SRT)이 모두 이 함수를 공유하므로
    타이밍이 마이크로초 단위로 완전히 일치한다.

    head_trim / tail_trim: 클립 앞뒤를 이만큼(초) 더 깎는다 (손편집처럼 타이트하게).
                           음수면 반대로 그만큼 더 남긴다 (말이 씹히지 않게 여유).
                           더 남길 때는 잘라낸 무음 안에서만 늘리고, 옆 클립은 침범하지 않는다.
    min_clip_sec:          이보다 짧아진 클립은 통째로 버린다 (0이면 끄기).
    drop_clips:            빼버릴 클립 번호 (같은 말 반복 엔지컷 삭제용).
                           번호는 '빼기 전' 목록 기준이고, 빼고 나면 타임라인은
                           빈틈 없이 다시 이어붙인다.
    """
    # 0.2초(6프레임) 미만 클립은 편집에도 못 쓰고 자막도 "..." 만 붙어서 지저분하다
    floor_sec = max(min_clip_sec, 0.2)

    # 1) 무음을 뺀 원래 keep 구간
    raw: list[tuple[float, float]] = []
    cursor = 0.0
    for sil in sorted(silences, key=lambda x: x["start"]):
        s, e = snap_to_frame(sil["start"]), snap_to_frame(sil["end"])
        if s > cursor:
            raw.append((cursor, s))
        cursor = max(cursor, e)
    if cursor < total_duration:
        raw.append((cursor, total_duration))

    # 2) 앞뒤 여유 조정 (+면 더 깎기, -면 더 남기기)
    picked: list[tuple[float, float, int]] = []   # (원본 start, 원본 end, 길이 us)
    for i, (ks, ke) in enumerate(raw):
        if head_trim or tail_trim:
            nks, nke = ks + head_trim, ke - tail_trim
            # 더 남길 때: 영상 밖 / 옆 클립 침범 금지
            lo = raw[i - 1][1] if i > 0 else 0.0
            hi = raw[i + 1][0] if i + 1 < len(raw) else total_duration
            nks = max(nks, lo)
            nke = min(nke, hi)
            if nke - nks >= floor_sec:      # 너무 깎여 사라지면 원래대로
                ks, ke = nks, nke
        src_start = sec_to_us(snap_to_frame(ks))
        src_end   = sec_to_us(snap_to_frame(ke))
        dur = src_end - src_start
        if dur < sec_to_us(floor_sec):
            continue
        picked.append((ks, ke, dur))

    drop = drop_clips or set()
    ranges: list[tuple[float, float, int, int]] = []
    tl_us = 0
    for i, (ks, ke, dur) in enumerate(picked):
        if i in drop:
            continue
        ranges.append((ks, ke, tl_us, tl_us + dur))
        tl_us += dur
    return ranges


def drop_restart_tails(segments: list[dict], max_words: int = 2, max_chars: int = 6) -> int:
    """
    클립 끝에 남은 짧은 말이 **다음 클립 첫말과 같으면** 떼어낸다.
    말을 꺼냈다가 멈추고 다음 클립에서 처음부터 다시 말한 것(말 다시 시작)이다.
      '…공장 자동화는 현대위아 로봇' / '로봇 두뇌 소프트웨어는'
      '…물량이 안 나갔다는 뜻이야 지금 5일' / '지금 5일, 20일, 60일'
    사용자 요청: "자막이 다음 자막 내용 몇 글자를 자꾸 가져와".
    - 두 어절·6글자 이하의 짧은 꼬리만 (긴 문장 반복은 테이크 반복이라 그대로 둔다)
    - 꼬리가 문장 끝말('거야/했어')이면 건드리지 않는다
    - 클립에 최소 한 어절은 남긴다
    반환: 떼어낸 횟수
    """
    n = 0
    for i in range(len(segments) - 1):
        a = segments[i].get("words") or []
        b = segments[i + 1].get("words") or []
        if len(a) < 2 or not b:
            continue
        for k in range(min(max_words, len(a) - 1, len(b)), 0, -1):
            tail = [_norm_token(w["word"]) for w in a[-k:]]
            head = [_norm_token(w["word"]) for w in b[:k]]
            if not all(tail) or tail != head or sum(len(t) for t in tail) > max_chars:
                continue
            if _ends_clause(a[-1]["word"]):
                continue
            del a[-k:]
            segments[i]["words"] = a
            segments[i]["text"] = " ".join(w["word"] for w in a)
            n += 1
            break
    return n


def split_clips_at_repeats(keep_ranges: list[tuple[float, float, int, int]],
                           segments: list[dict],
                           min_part_sec: float = 0.20,
                           drop_restarts: bool = False,
                           drop_log: list[str] | None = None
                           ) -> tuple[list[tuple[float, float, int, int]], int]:
    """
    한 영상 클립 안에서 같은 말이 바로 이어서 반복되면(= 엔지 재촬영),
    그 사이에서 **영상 클립을 잘라** 둘로 만든다.
      "이 어마어마한 주문서 받아 받아"  →  "… 주문서 받아" / "받아 …"
    사용자 요청: "같은 단어 2개 나오면 영상이랑 자막클립 잘라줘".

    자막은 따로 손댈 필요가 없다 — 단어는 원본 시각을 들고 있고
    `map_words_to_timeline` 이 겹치는 클립으로 다시 배정하므로 같이 나뉜다.
    반환: (새 keep_ranges, 자른 횟수)
    """
    cut_src: list[tuple[float, float]] = []
    n_split = 0
    drops: list[tuple[float, float]] = []      # drop_restarts: 지울 엔지 앞부분 (원본 초)
    for i, (ks, ke, _s, _e) in enumerate(keep_ranges):
        words = (segments[i].get("words") or []) if i < len(segments) else []
        nz = [_norm_token(w["word"]) for w in words]
        # 띄어쓰기가 달라도 같은 말로 보려면 글자를 이어붙여 비교해야 한다.
        #   '같은 판에서' 와 '같은판에서' 는 붙이면 둘 다 '같은판에서'
        at = [0]
        for z in nz:
            at.append(at[-1] + len(z))
        flat = "".join(nz)
        cuts = []
        p = 0
        while p < len(words):
            hit = None
            # ① 앞의 말이 글자 그대로 다시 나오면 = 말을 다시 시작한 것(테이크 재촬영)
            #    '잠깐 MLCC 세계 1위 무라타가 | 잠깐 …',  '같은 판에서 | 같은판에서'
            for q in range(len(words) - 1, p, -1):       # 긴 반복부터
                a, b = at[p], at[q]
                k = b - a
                if k < 3 or b + k > len(flat):           # 3글자 미만은 우연일 수 있다
                    continue
                if q - p > 8:                            # 한참 뒤는 자연스러운 반복
                    continue
                if flat[a:b] == flat[b:b + k]:
                    hit = q
                    break
            restart = hit is not None
            # ② 같은 어절이 바로 뒤/두세 어절 안에 다시 나오는 경우
            #    '받아 | 받아',  '올해 예상은 | 올해 이상은'
            if hit is None and len(nz[p]) >= 2:   # 1글자('이','다')는 우연히 겹쳐서 제외
                for q in range(p + 1, min(p + 4, len(words))):
                    if _same_word(words[p]["word"], words[q]["word"]):
                        hit = q
                        break
            if hit is None:
                p += 1
                continue
            t = snap_to_frame((words[hit - 1].get("end", ks) + words[hit].get("start", ke)) / 2)
            if ks + min_part_sec <= t <= ke - min_part_sec:
                cuts.append(t)
                # 말을 다시 시작한 앞부분(엔지) 지우기 — '삼성이 | 삼성이 주가 | 삼성이 주가 반영이…'
                #   → 마지막에 끝까지 한 테이크만 남긴다 (사용자 요청 2026-12). ①(글자 그대로 다시 시작)만.
                if drop_restarts and restart:
                    d0 = ks if p == 0 else snap_to_frame((words[p - 1].get("end", ks) + words[p].get("start", ks)) / 2)
                    if d0 - ks < min_part_sec:
                        d0 = ks
                    elif d0 not in cuts:
                        cuts.append(d0)
                    drops.append((d0, t))
                    if drop_log is not None:
                        drop_log.append(" ".join(w["word"] for w in words[:hit]
                                                 if d0 <= (w.get("start", 0) + w.get("end", 0)) / 2 <= t))
            p = hit                     # 반복 구간 안에서 또 자르지 않게 건너뛴다
        prev = ks
        for t in sorted(set(cuts)):
            if t - prev >= min_part_sec and ke - t >= min_part_sec:
                cut_src.append((prev, t))
                prev = t
                n_split += 1
        cut_src.append((prev, ke))

    if drops:
        # 지운 구간의 말은 자막에서도 뺀다 (안 빼면 옆 클립 자막으로 붙어 버림)
        inside = lambda w: any(d0 - 1e-6 <= (w.get("start", 0) + w.get("end", w.get("start", 0))) / 2 <= d1 + 1e-6
                               for d0, d1 in drops)
        for seg in segments:
            ws = seg.get("words") or []
            keep = [w for w in ws if not inside(w)]
            if len(keep) != len(ws):
                seg["words"] = keep
                seg["text"] = " ".join(w["word"] for w in keep)
        cut_src = [(a, b) for a, b in cut_src
                   if not any(d0 - 0.02 <= a and b <= d1 + 0.02 for d0, d1 in drops)]   # 통째로 엔지인 조각만
    out: list[tuple[float, float, int, int]] = []
    tl = 0
    for a, b in cut_src:
        dur = sec_to_us(snap_to_frame(b)) - sec_to_us(snap_to_frame(a))
        if dur <= 0:
            continue
        out.append((a, b, tl, tl + dur))
        tl += dur
    return out, n_split


def _same_line(a: str, b: str, sim: float = 0.9) -> bool:
    """두 클립이 '같은 말'인지 (엔지컷 판정). 띄어쓰기·문장부호는 무시."""
    a = re.sub(r"[^0-9A-Za-z가-힣]", "", a)
    b = re.sub(r"[^0-9A-Za-z가-힣]", "", b)
    if len(a) < 2 or len(b) < 2:
        return False
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    # "삼성이" → "삼성이 주가 하락의 원인은" 처럼 하다 만 테이크
    if long.startswith(short):
        return True
    import difflib
    ratio = difflib.SequenceMatcher(None, a, b).ratio()
    if ratio >= sim:
        return True
    # 앞부분이 길게 같고 끝만 조금 다르면 같은 말로 본다
    #   "금리 인하가 시장에" / "금리 인하가 시장엔"  → 같은 말 (인식 차이)
    #   "첫 번째 이유는"    / "두 번째 이유는"      → 다른 말 (앞이 다름)
    pre = 0
    for ca, cb in zip(a, b):
        if ca != cb:
            break
        pre += 1
    return pre >= len(short) * 0.6 and ratio >= 0.8


def find_repeat_ng_clips(keep_ranges: list[tuple[float, float, int, int]],
                         clip_texts: list[str],
                         short_sec: float = 1.5) -> list[int]:
    """
    같은 말을 연달아 여러 번 찍은 구간(엔지컷)에서 '짧은' 테이크를 골라낸다.

    규칙 (사용자 지정):
      - 같은 말이 2개 이상 연달아 나오고 그 클립이 짧으면 → 지운다
      - 같은 말이라도 클립이 길면 → 그냥 둔다 (고를 수 있게)
      - 한 묶음이 전부 짧으면 마지막 하나는 남긴다 (내용이 통째로 사라지지 않게)
    반환: 지울 클립 번호 목록
    """
    if not clip_texts or len(clip_texts) != len(keep_ranges):
        return []
    short_us = sec_to_us(short_sec)
    drop: list[int] = []
    i = 0
    n = len(clip_texts)
    while i < n:
        # 같은 말이 이어지는 묶음 찾기 (묶음 안에서 가장 긴 문장과 비교)
        group = [i]
        rep = clip_texts[i]
        j = i + 1
        while j < n and _same_line(rep, clip_texts[j]):
            group.append(j)
            if len(clip_texts[j]) > len(rep):
                rep = clip_texts[j]
            j += 1
        if len(group) >= 2:
            shorts = [k for k in group if (keep_ranges[k][3] - keep_ranges[k][2]) < short_us]
            if len(shorts) == len(group):
                shorts = shorts[:-1]      # 전부 짧으면 마지막 테이크는 남긴다
            drop.extend(shorts)
        i = j
    return drop


# ══════════════════════════════════════════════════════════
# Whisper 자막 인식
# ══════════════════════════════════════════════════════════

NO_SPEECH_PLACEHOLDER = ""      # 말소리가 없는 클립에는 자막을 만들지 않는다

# Whisper가 잡음·숨소리 구간에 넣는 효과음 태그: [grunting] (laughs) 등
_BRACKET_TAG_RE = re.compile(r"[\[\(\<\{][^\]\)\>\}]*[\]\)\>\}]")

# 괄호가 벗겨진 채 남는 효과음 단어들 (grunting젠스랑 처럼 한글에 붙기도 함)
_SOUND_TAG_WORDS = {
    "grunting", "grunts", "grunt", "groaning", "groans", "sighs", "sighing", "sigh",
    "laughs", "laughing", "laughter", "chuckles", "coughing", "coughs", "cough",
    "music", "applause", "clapping", "breathing", "inhales", "exhales", "breath",
    "silence", "inaudible", "noise", "static", "beep", "beeping", "whispering",
    "gasps", "mumbling", "humming", "footsteps", "typing", "clicking", "singing",
    "speaking", "foreign", "blank", "blankaudio", "subtitles", "sniffs", "clears",
}

# 소문자 영어라도 실제로 쓰이는 표기는 남긴다
_LATIN_KEEP = {
    "etf", "ai", "tv", "pc", "cpu", "gpu", "ceo", "gdp", "hbm", "ssd", "ram",
    "gs", "sk", "lg", "kb", "usa",
    "iphone", "youtube", "google", "apple", "tesla", "nvidia", "chatgpt", "openai",
    "lng", "lpg", "kospi", "kosdaq", "sds", "sdi", "skt", "kt", "cj", "gm", "ev",
    "tsmc", "asml", "amd", "intel", "micron", "meta", "amazon", "microsoft", "sci",
}


def _clean_latin_run(seg: str, script_tokens: set[str]) -> str:
    """
    영문 알파벳 한 덩어리(seg)가 '진짜'인지 판단해서, 진짜면 그대로 남기고
    환각이면 지운다(빈 문자열). 화이트리스트 방식이라 disadvant, enthus,
    owad, wszyst, Vanc, ambiguity처럼 예측 못 할 환각 단어도 전부 걸러진다.
    남기는 경우만 나열:
      - 알려진 효과음/잡음 태그는 대소문자 무관하게 무조건 제거
      - 대문자 약어(ETF, GS, AI, SK...) — 한국어 방송에서 실제로 쓰는 표기
      - 자주 쓰는 소문자 표기(iphone, youtube 등) 목록에 있는 것
      - 대본에 등장하는 단어 (사용자가 넣은 대본은 신뢰할 근거가 있음)
    그 외 모든 영문(소문자/혼합대소문자 단어, disadvant·Vanc류)은 제거.
    """
    low = seg.lower()
    if low in _SOUND_TAG_WORDS:
        return ""
    if low in _LATIN_KEEP or low in script_tokens:
        return seg
    if len(seg) == 1:
        return ""            # "I", "E", "U" — 잡음 구간의 한 글자는 전부 환각
    if seg.isupper() and 2 <= len(seg) <= 6:
        return seg           # ETF, GS, AI 같은 대문자 약어 (한 글자는 제외)
    return ""                # 나머지는 전부 환각으로 간주해 제거


_CORRECTION_MAP: dict | None = None
_CORRECTION_MTIME = None


def get_correction_map() -> dict:
    """사용자 교정 목록(자막교정.txt): 한 줄에 "틀린말=바른말", #은 주석."""
    global _CORRECTION_MAP, _CORRECTION_MTIME
    path = BASE_DIR / "자막교정.txt"
    try:
        mt = path.stat().st_mtime
    except OSError:
        _CORRECTION_MAP = {}; return _CORRECTION_MAP
    if _CORRECTION_MAP is None or mt != _CORRECTION_MTIME:
        m = {}
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                wrong, right = (x.strip() for x in line.split("=", 1))
                if wrong and wrong != right:
                    m[wrong] = right
        except Exception:
            m = {}
        _CORRECTION_MAP = dict(sorted(m.items(), key=lambda kv: -len(kv[0])))
        _CORRECTION_MTIME = mt
    return _CORRECTION_MAP


def apply_corrections(text: str) -> str:
    for wrong, right in get_correction_map().items():
        if wrong in text:
            text = text.replace(wrong, right)
    return text


def clean_recognized_text(text: str, script_tokens: set[str] | None = None) -> str:
    """
    Whisper 환각/효과음 태그를 걸러낸다. 한국어 영상이라는 전제.
    - [grunting], (laughs) 같은 괄호 태그는 통째로 제거
    - 나머지 텍스트 안의 영문 알파벳 덩어리는 전부 _clean_latin_run으로 검사
      → 한글에 그대로 들러붙은 경우("disadvant짠", "wszyst그럼")도
        영문 부분만 정확히 떼어내고 한글은 보존한다
    - 영문이 지워지고 남는 게 문장부호뿐인 조각은 통째로 버린다
    """
    script_tokens = script_tokens or set()
    text = apply_corrections(text)
    text = _BRACKET_TAG_RE.sub(" ", text)
    text = re.sub(r"[A-Za-z]+", lambda m: _clean_latin_run(m.group(0), script_tokens), text)
    out = [tok for tok in text.split() if re.search(r"[가-힣0-9A-Za-z]", tok)]
    return " ".join(out).strip()


def transcribe_clip_words(video_path: Path, start: float, end: float,
                          initial_prompt: str = "", audio=None) -> list[dict]:
    """
    영상의 [start, end] 구간만 잘라내 단독 인식하고, 원본 영상 기준
    '절대 시각'을 가진 단어 목록을 반환한다.
    ★ 드리프트 방지 핵심: 클립을 통째로 텍스트만 뽑던 이전 방식은 클립
    구간 전체에 단어를 균등하게 흩뿌려서, 클립 안에서 말이 한쪽으로
    쏠려 있으면(엔지컷의 머뭇거림·헛기침 등) 자막이 실제 발화 위치와
    어긋났다. word_timestamps로 Whisper가 계산한 실제 단어별 시각을
    그대로 써서 이 문제를 없앤다.
    audio 가 주어지면(미리 뽑아둔 16kHz 배열) 그 구간만 잘라 바로 넘긴다
    (클립마다 ffmpeg 를 다시 돌리지 않아 훨씬 빠르다). 결과는 동일하다.
    반환: [{"start": 원본초, "end": 원본초, "word": str}, ...]
    """
    import tempfile
    model = get_whisper_model()
    tmp = None
    offset = max(start - 0.05, 0)  # 잘라낸 구간의 시작 = 원본 영상에서의 오프셋
    try:
        if audio is not None:
            # 미리 뽑아둔 오디오에서 필요한 구간만 잘라 바로 넘긴다 (ffmpeg 호출 없음)
            i0 = int(offset * WHISPER_SR)
            i1 = min(int((end + 0.05) * WHISPER_SR), len(audio))
            if i1 - i0 < 800:            # 0.05초 미만이면 인식할 게 없다
                return []
            source = audio[i0:i1]
        else:
            tmp = Path(tempfile.gettempdir()) / f"_capcut_clip_{uuid.uuid4().hex}.wav"
            cmd = ["ffmpeg", "-y", "-v", "error",
                   "-ss", f"{offset:.3f}", "-to", f"{end + 0.05:.3f}",
                   "-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000", str(tmp)]
            subprocess.run(cmd, capture_output=True)
            if not tmp.exists() or tmp.stat().st_size < 1500:
                return []
            source = str(tmp)
        initial_prompt = initial_prompt.replace(MARK_WORD, "")
        kwargs = {"initial_prompt": initial_prompt[:700]} if initial_prompt.strip() else {}
        segs, _ = model.transcribe(
            source, language="ko", beam_size=1,
            vad_filter=False,                  # 이미 잘라낸 구간이라 VAD 불필요
            condition_on_previous_text=False,
            no_repeat_ngram_size=3,
            word_timestamps=True,              # 단어별 실제 발화 시각 확보 (드리프트 방지)
            **kwargs,
        )
        words = []
        for s in segs:
            # 짧은/잡음 구간에서 흔한 환각 문구를 거른다
            if getattr(s, "no_speech_prob", 0.0) > 0.8:
                continue
            if getattr(s, "avg_logprob", 0.0) < -1.5:
                continue
            for w in (s.words or []):
                wt = (w.word or "").strip()
                if wt:
                    words.append({"start": offset + w.start, "end": offset + w.end, "word": wt})
        return words
    except Exception:
        return []
    finally:
        try:
            if tmp is not None:
                tmp.unlink()
        except Exception:
            pass


MAX_CHARS_PER_SEC = 14.0    # 한국어 빠른 말이 초당 6~7자. 그 두 배를 넘으면 환각으로 본다
# 자막 한 조각이 화면에 떠 있어야 하는 최소 속도. 손편집본(5ec41315) 실측 최대가
# 11.1자/초라 그걸 상한으로 쓴다. 이보다 빠르면 읽지도 못하고 깜빡이며 지나간다.
READ_CHARS_PER_SEC = 11.0
MIN_DUR_US = 66_667        # 자막 최소 길이 (2프레임)
MIN_SHOW_US = 300_000      # 한 조각이 최소 이만큼은 떠 있어야 읽힌다 (0.3초)

# Whisper가 조용한 구간에 습관적으로 넣는 유튜브 상투 문구 (실제로 말한 적 없음)
HALLUCINATION_LINES = [
    "시청해주셔서감사합니다", "시청해주셔서", "시청해주셔서고맙습니다",
    "끝까지시청해주셔서감사합니다", "지금까지시청해주셔서감사합니다",
    "봐주셔서감사합니다", "영상시청해주셔서감사합니다", "오늘도시청해주셔서감사합니다",
    "구독과좋아요", "구독좋아요부탁드립니다", "구독과좋아요부탁드립니다",
    "다음영상에서만나요", "다음시간에만나요", "다음영상에서뵙겠습니다",
    "한글자막by", "자막제공", "이덕이", "MBC뉴스",
]
_SHORT_ONLY_LINES = {"감사합니다", "고맙습니다", "안녕하세요", "네", "아멘",
                     "수고하셨습니다", "안녕히가세요", "안녕히계세요", "안녕히"}
# 조용한 끝부분에서 Whisper 가 지어내 클립 끝에 붙이는 인사말 (C4082 실측:
#  '…자 지금부터 메모해 안녕히가세요', 단독 '수고하셨습니다')
_HALLUC_TAILS = {"수고하셨습니다", "안녕히가세요", "안녕히계세요", "안녕히",
                 "감사합니다", "고맙습니다", "시청해주셔서감사합니다"}
# 클립 전체가 아니라 일부만 겹쳐도 환각으로 보는 마무리 인사
_HALLUC_CONTAINS = ("다음영상에서", "다음시간에", "시청해주셔서", "구독과좋아요",
                    "구독좋아요", "봐주셔서감사", "영상에서만나",
                    "영상편집및자막", "자막및영상편집")   # 유튜브 자막 크레딧 환각


def _is_number_babble(text: str) -> bool:
    """
    "1, 2, 2 2, 3" 처럼 한 자리 숫자만 늘어놓은 인식인지 (잡음 구간 환각).
    "+12%" "2만 2천" "120일선" 같은 실제 표기는 건드리지 않는다.
    """
    t = text.strip()
    if not t or re.search(r"[가-힣A-Za-z%+]", t):
        return False
    nums = re.findall(r"\d+", t)
    return bool(nums) and all(len(n) == 1 for n in nums)


# 클립 끝에 붙는 '말 아닌 소리' — 헛기침·감탄·입소리가 한두 글자로 인식된 것.
# ('자/네/놉/빵' 처럼 실제로 쓰는 말은 절대 넣지 말 것)
_TRAILING_NOISE = {
    "아", "어", "오", "우", "으", "음", "흠", "헉", "윽", "악", "억", "응",
    "아아", "어어", "오오", "우우", "으으", "음음", "흠흠", "아우", "어우", "에휴",
    "휴", "쩝", "크", "끄", "흐", "하", "허", "호", "히", "후", "푸",
    "뿅", "뿜", "삐", "꺅", "골", "컥", "쉿", "칫", "쯧", "쓰", "츠",
}


# 말끝에 흐리며 붙는 한 글자 — 다음 말을 꺼내려다 만 소리다.
# ('35%는 기본이고, 그' / '그리고 그' → 뒤의 '그'를 뗀다)
_TRAILING_FILLER = {"그", "이", "저", "뭐", "막", "좀", "딱", "또"}


def trim_trailing_noise(words: list[dict], script_tokens: set[str] | None = None) -> list[dict]:
    """
    클립 **끝**에 붙은 말 아닌 소리를 떼어낸다.
    사용자 요청: "뒤에 간혹가다 말하는 내용이 아닌 것들이 자꾸 붙어, 2·3글자들이".
      '대주전자재료 아우' → '대주전자재료',  '말고 골!' → '말고'
    - 헛기침·감탄 목록(`_TRAILING_NOISE`)에 있으면 계속 떼어낸다.
    - 대본이 있으면, 대본에 없는 3글자 이하 꼬리를 한 번 더 떼어낸다
      (대본에 있는 말은 절대 건드리지 않는다).
    말이 통째로 사라지지 않게 최소 한 단어는 남긴다.
    """
    while len(words) >= 2:
        core = _norm_token(words[-1]["word"])
        if not core or (len(core) <= 2 and core in _TRAILING_NOISE):
            words.pop()
            continue
        # 끝에 붙은 인사말 환각 ('안녕히가세요', '안녕히 가세요')
        two = _norm_token(words[-2]["word"]) + core
        if len(words) >= 3 and two in _HALLUC_TAILS:
            del words[-2:]
            continue
        if core in _HALLUC_TAILS:
            words.pop()
            continue
        # 말끝을 흐리며 남긴 한 글자('…기본이고, 그' / '그리고 그')
        if core in _TRAILING_FILLER and len(_norm_token(words[-2]["word"])) >= 2:
            words.pop()
            continue
        break
    if script_tokens and len(words) >= 2:
        core = _norm_token(words[-1]["word"]).lower()
        if core and len(core) <= 3 and not core.isdigit() and core not in script_tokens:
            words.pop()
    return words


def is_hallucinated_line(text: str, clip_sec: float) -> bool:
    """클립 전체가 Whisper 상투 문구면 실제 발화가 아니라고 본다."""
    if _is_number_babble(text):
        return True
    n = re.sub(r"[^0-9A-Za-z가-힣]", "", text)
    if len(n) < 2:
        return False
    if any(p in n for p in _HALLUC_CONTAINS):
        return True
    for p in HALLUCINATION_LINES:
        if n == p:
            return True
        if len(n) >= 5 and (n.startswith(p) or p.startswith(n)):
            return True
    return clip_sec < 1.0 and n in _SHORT_ONLY_LINES


def _is_syllable_soup(words: list[dict]) -> bool:
    """
    "멘 탈 흔" 처럼 한 글자씩 흩어져 나온 인식인지.
    말이 잘린 자리에서 Whisper가 음절만 토해낸 경우라 자막으로 쓸 수 없다.
    """
    if len(words) < 3:
        return False
    ones = sum(1 for w in words if len(re.sub(r"[^가-힣]", "", w["word"])) == 1)
    return ones / len(words) >= 0.7


def drop_rare_latin(segments: list[dict], script_tokens: set[str] | None = None) -> int:
    """
    영상에서 딱 한 번만 나온 영문 덩어리는 지운다 ("QUES" 같은 환각).
    - 3글자 이하(AI, GS, LNG)나 알려진 표기, 대본에 있는 말은 그대로 둔다
    - 두 번 이상 나온 말은 실제로 쓴 표기로 보고 남긴다
    반환: 지운 개수
    """
    from collections import Counter
    script_tokens = script_tokens or set()
    freq = Counter()
    for seg in segments:
        for w in seg.get("words") or []:
            for tok in re.findall(r"[A-Za-z]{2,}", w["word"]):
                freq[tok] += 1
    drop = {t for t, n in freq.items()
            if n == 1 and len(t) >= 4
            and t.lower() not in _LATIN_KEEP and t.lower() not in script_tokens}
    if not drop:
        return 0
    n_drop = 0
    for seg in segments:
        ws = []
        for w in seg.get("words") or []:
            new = re.sub(r"[A-Za-z]{2,}", lambda m: "" if m.group(0) in drop else m.group(0),
                         w["word"]).strip()
            if not new:
                n_drop += 1
                continue
            ws.append({**w, "word": new})
        if seg.get("words"):
            seg["words"] = ws
            seg["text"] = " ".join(x["word"] for x in ws)
    return n_drop


def _is_rare_syllable(ch: str) -> bool:
    """자주 쓰는 한글 2,350자(KS X 1001)에 없는 글자 — 걳·걻·뻇 처럼 더듬은 소리를 잘못 받아쓴 것."""
    if not ("\uac00" <= ch <= "\ud7a3"):
        return False
    try:
        return len(ch.encode("euc-kr")) != 2
    except UnicodeEncodeError:
        return True


def drop_odd_syllable_words(segments: list[dict], script_text: str = "") -> int:
    """
    이상한 글자(잘 안 쓰는 한글)가 들어간 말을 지운다 (사용자 보고 2026-12: '걳는 걸', '로뻇 눈을').
    대본에 그 글자가 있으면 진짜 쓰는 말이니 남긴다. 반환: 지운 단어 수
    """
    allowed = {ch for ch in script_text if _is_rare_syllable(ch)}
    n = 0
    for seg in segments:
        ws = seg.get("words") or []
        keep = [w for w in ws if not any(_is_rare_syllable(c) and c not in allowed for c in w["word"])]
        if len(keep) != len(ws):
            n += len(ws) - len(keep)
            seg["words"] = keep
            seg["text"] = " ".join(x["word"] for x in keep)
    return n


def collapse_doubled_words(segments: list[dict], script_text: str = "") -> int:
    """
    인식이 같은 말을 두 번 붙여 쓴 것을 하나로 (C4615: '셋째, 물류물류' → 사용자 완성본 '셋째, 물류').
    대본에 그 말(A)은 있고 붙인 말(AA)은 없을 때만 — '빨리빨리' 같은 진짜 말은 건드리지 않는다.
    반환: 고친 단어 수
    """
    toks = {_norm_token(w) for w in script_text.replace(MARK_WORD, "").split()}
    if not toks:
        return 0
    # 원래 두 번 겹쳐 쓰는 말(첩어)은 그대로
    keep_dbl = ("빨리", "하나", "차근", "반짝", "슬금", "야금", "꾸역", "조금", "따로", "가끔", "너무", "정말",
                "진짜", "많이", "천천", "살금", "두근", "울긋", "알록", "오순", "도란", "소곤", "중얼", "주섬",
                "흔들", "들썩", "출렁", "꿈틀", "부들", "벌벌", "덜덜", "엉금", "어슬", "기웃", "갈팡", "우물",
                "싱글", "벙글", "생글", "방긋", "꼬박", "또박", "차곡", "구석", "조각", "마디", "사이", "군데")
    def in_script(x):
        return any(t == x or (t.startswith(x) and len(t) - len(x) <= 2) for t in toks)
    n = 0
    for seg in segments:
        changed = False
        for w in seg.get("words") or []:
            m = re.match(r"^([가-힣A-Za-z0-9]{2,})\1([^가-힣A-Za-z0-9]*)$", w["word"])
            if m and not m.group(1).startswith(keep_dbl) and in_script(_norm_token(m.group(1))) \
                    and not in_script(_norm_token(m.group(1) * 2)):
                w["word"] = m.group(1) + m.group(2)
                changed = True; n += 1
        if changed:
            seg["text"] = " ".join(x["word"] for x in seg["words"])
    return n


_INNER_COMMA_RE = re.compile(r"(?<=[가-힣0-9A-Za-z]),(?=[가-힣A-Za-z])")


def split_inner_commas(words: list[dict]) -> list[dict]:
    """"주주들,그동안" 처럼 쉼표 뒤가 붙은 한 어절을 둘로 나눈다."""
    out: list[dict] = []
    for w in words:
        parts = _INNER_COMMA_RE.sub(",\u0000", w["word"]).split("\u0000")
        if len(parts) == 1:
            out.append(w); continue
        keys = ("tl_start", "tl_end") if "tl_start" in w else ("start", "end")
        st = w.get(keys[0], 0); en = w.get(keys[1], st)
        span = (en - st) / len(parts) if en > st else 0
        for i, pt in enumerate(parts):
            piece = {**w, "word": pt}
            if span:
                piece[keys[0]] = type(st)(st + span * i)
                piece[keys[1]] = type(st)(st + span * (i + 1))
            out.append(piece)
    return out


def merge_number_tokens(words: list[dict]) -> list[dict]:
    """Whisper가 "4,300억"을 "4," + "300억"으로 쪼갠 것을 다시 붙인다."""
    out: list[dict] = []
    for w in words:
        if out and out[-1]["word"].endswith("%") and w["word"].startswith("%"):
            # '60% %의' → '60%의' (Whisper 가 %를 두 번 찍은 것)
            ek = "tl_end" if "tl_end" in w else "end"
            rest = w["word"].lstrip("%")
            out[-1] = {**out[-1], "word": out[-1]["word"] + rest,
                       ek: w.get(ek, out[-1].get(ek))}
            continue
        if out and re.fullmatch(r"[+\-]?\d{1,3}(?:,\d{3})*,", out[-1]["word"]) \
                and re.match(r"^\d", w["word"]):
            ek = "tl_end" if "tl_end" in w else "end"
            out[-1] = {**out[-1], "word": out[-1]["word"] + w["word"],
                       ek: w.get(ek, out[-1].get(ek))}
        else:
            out.append(w)
    return out


# 금액 표기: 만 원 단위로 딱 떨어지면 '4만원', 천 원 단위가 있으면 '12,000원'
# '10만 원' → '10만원', '2만 2천 원' → '22,000원', '10000원' → '1만원'
# (사용자 요청 2026-09: "만원 이상은 4만원 7만원, 천원 단위부터 12,000원")
_MONEY_NUM_RE = re.compile(r"[+\-]?(?:\d[\d,]*)?(?:[조억만천백](?:\d[\d,]*)?)*")
_MONEY_RE = re.compile(r"([+\-]?)((?:\d[\d,]*)?(?:[조억만천백](?:\d[\d,]*)?)*)원(\S*)")
# '원' 바로 뒤에 올 수 있는 조사·어미 첫 글자 ('원가', '원픽', '원유' 같은 다른 말 제외)
_MONEY_SUFFIX_HEAD = set("은는이가을를에의도만인까부보으쯤정짜씩대과와밖선어,.?!")


def _money_value(num: str) -> int | None:
    """'2만2천' → 22000, '242만' → 2420000, '99,800' → 99800. 억·조는 None."""
    if not num or "억" in num or "조" in num or not re.search(r"[\d만천백]", num):
        return None
    total = small = 0
    for digits, unit in re.findall(r"(\d[\d,]*)?([만천백])?", num):
        if not digits and not unit:
            continue
        n = int(digits.replace(",", "")) if digits else None
        if unit == "만":
            total += (small + (n or 0) or 1) * 10000
            small = 0
        elif unit:
            small += (1 if n is None else n) * (1000 if unit == "천" else 100)
        else:
            small += n
    return total + small


def format_money_tokens(words: list[dict]) -> list[dict]:
    """금액을 한 어절로 붙이고 '10,000원' 꼴로 쓴다. 억·조 단위는 붙이기만 한다."""
    out: list[dict] = []
    i = 0
    while i < len(words):
        done = False
        for j in range(i, min(i + 4, len(words))):
            tok = words[j]["word"]
            if "원" in tok:
                s = "".join(w["word"] for w in words[i:j + 1])
                m = _MONEY_RE.fullmatch(s)
                if (m and m.group(2) and re.search(r"[\d만천]", m.group(2)[:1])
                        and (not m.group(3) or m.group(3)[0] in _MONEY_SUFFIX_HEAD)):
                    val = _money_value(m.group(2))
                    if val is None:
                        num = m.group(2)                       # 억·조는 붙이기만
                    elif val >= 10000 and val % 10000 == 0:
                        num = f"{val // 10000:,}만"            # 4만원, 242만원
                    else:
                        num = f"{val:,}"                       # 12,000원, 5,000원
                    merged = {**words[i], "word": f"{m.group(1)}{num}원{m.group(3)}",
                              # 줄 나누기는 말한 길이('242만 원')로 계산해 전과 같게 끊는다
                              "say_len": len(" ".join(w["word"] for w in words[i:j + 1]))}
                    for k in ("end", "tl_end"):
                        if k in words[j]:
                            merged[k] = words[j][k]
                    out.append(merged)
                    i = j + 1
                    done = True
                break
            if not _MONEY_NUM_RE.fullmatch(tok):
                break
            # '45' '4만' '5천 원' 처럼 단위 없는 숫자 뒤에 또 숫자가 오면 한 금액이 아니다 (C4623: '4,545,000원')
            if re.search(r"\d$", tok) and j + 1 < len(words) and re.match(r"\d", words[j + 1]["word"]):
                break
        if not done:
            out.append(words[i])
            i += 1
    return out


def collapse_repeats(words: list[dict]) -> list[dict]:
    """같은 어절이 3번 이상 이어지면 한 번만 남긴다 ("오늘 오늘 오늘" → "오늘")."""
    out: list[dict] = []
    i = 0
    while i < len(words):
        j = i
        while j + 1 < len(words) and words[j + 1]["word"] == words[i]["word"]:
            j += 1
        if j - i + 1 >= 3:                 # 3번 이상 이어지면 하나로
            merged = dict(words[i])
            merged["end"] = words[j].get("end", merged.get("end"))
            out.append(merged)
        else:
            out.extend(words[i:j + 1])
        i = j + 1
    return out


def cap_by_speech_rate(words: list[dict], clip_sec: float) -> list[dict]:
    """
    짧은 클립에 말이 되지 않는 분량이 인식되면(Whisper 환각) 잘라낸다.

    0.5초짜리 엔지 조각에 30자짜리 문장이 통째로 들어오는 일이 잦은데, 그대로 두면
    0.07초짜리 자막이 우수수 지나가고 내용도 틀린다. 실제로 말할 수 있는 분량만 남긴다.
    """
    if not words or clip_sec <= 0:
        return words
    budget = max(6, int(clip_sec * MAX_CHARS_PER_SEC))
    used, out = 0, []
    for w in words:
        used += len(w["word"]) + (1 if out else 0)
        if used > budget and out:
            break
        out.append(w)
    return out


def _transcribe_array(audio, time_offset: float = 0.0, initial_prompt: str = "",
                      ns_thresh: float = 0.85, lp_thresh: float = -1.6,
                      no_repeat: int = 3) -> list[dict]:
    """numpy 오디오 배열을 인식해서 단어 목록(원본 시각 = time_offset 기준)을 반환."""
    model = get_whisper_model()
    initial_prompt = initial_prompt.replace(MARK_WORD, "")
    kwargs = {"initial_prompt": initial_prompt[:700]} if initial_prompt.strip() else {}
    try:
        segs, _ = model.transcribe(
            audio, language="ko", beam_size=1,
            vad_filter=False,
            condition_on_previous_text=False,   # 환각이 뒤로 번지지 않게
            no_repeat_ngram_size=no_repeat,
            word_timestamps=True,
            **kwargs,
        )
    except Exception:
        return []
    words = []
    for s in segs:
        if getattr(s, "no_speech_prob", 0.0) > ns_thresh:
            continue
        if getattr(s, "avg_logprob", 0.0) < lp_thresh:
            continue
        for w in (s.words or []):
            wt = (w.word or "").strip()
            if wt:
                words.append({"start": time_offset + w.start,
                              "end": time_offset + w.end, "word": wt})
    return glue_number_bits(words)


def glue_number_bits(words: list[dict]) -> list[dict]:
    """쪼개져 적힌 숫자를 붙인다 ('48' ',000원을' → '48,000원을', '60' '%' → '60%').
    안 붙이면 소리가 '영영영원을' 이 되어 대본과 안 맞는다 (C4645: 그래서 앞 엔지 '10월 고점 48,000원을' 이 남았다)."""
    out: list[dict] = []
    for w in words:
        if out and re.match(r"[,.]\d|%", w["word"]) and re.search(r"\d$", out[-1]["word"]) and w["start"] - out[-1]["end"] < 0.3:
            out[-1] = {**out[-1], "word": out[-1]["word"] + w["word"], "end": w["end"]}
        else:
            out.append(w)
    return out


def keep_words_in_clip(raw: list[dict], ks: float, ke: float,
                       first: bool = False, last: bool = False) -> list[dict]:
    """
    클립 인식 결과에서 **여유 구간(CLIP_PAD_SEC)에서 들린 말을 버린다.**

    클립마다 앞뒤로 0.1초씩 여유를 주고 인식하는데, 경계에 걸친 말은
    앞 클립과 뒤 클립에서 **둘 다** 인식된다. 그래서 자막이 다음 자막의
    앞 몇 글자를 그대로 가져가 보였다 (C4023 실측: 자막 228개 중 23개, 10%).
      '…오픈AI도 전' / '전 세계 보안',  '깐 집이고, 국가' / '국가 보안 AI 사업자야'

    말의 **가운데가 들어 있는 클립** 하나에만 배정한다.
    첫 클립 앞 / 마지막 클립 뒤는 옆에 줄 클립이 없으니 그대로 둔다.
    다 걸러지면, 이 클립과 실제로 겹치는 말 하나는 살려서 자막이 비지 않게 한다.
    """
    lo = -1e9 if first else ks
    hi = 1e9 if last else ke
    kept = [w for w in raw if lo <= (w["start"] + w["end"]) / 2 <= hi]
    if kept or not raw:
        return kept
    # 이 클립 안에 절반 이상 걸쳐 있는 말이면 살린다 (짧은 클립이 통째로 비는 것 방지)
    def ov(w):
        return min(w["end"], ke) - max(w["start"], ks)
    best = max(raw, key=ov)
    if ov(best) >= 0.5 * max(best["end"] - best["start"], 0.01):
        return [best]
    return []


def unstretch_word(w: dict, clips) -> dict:
    """쉬고 나서 한 말인데 시작을 쉬기 전으로 길게 적은 낱말 → 뒤 클립에서 시작한 것으로 고친다.
    (C4645 '바로 HL만도야 | 차트 봐봐' 의 '차트' 436.88~438.42 → 앞 클립 자막에 붙었다)"""
    n = len(re.sub(r"[^0-9A-Za-z가-힣]", "", w["word"]))
    if w["end"] - w["start"] > 0.25 * n + 0.25:
        on = [k for k in clips if min(w["end"], k[1]) - max(w["start"], k[0]) > 0.05]
        if len(on) >= 2:
            return {**w, "start": max(w["start"], on[-1][0])}
    return w


def hear_clips(audio, keep_ranges, g: list[int]) -> list[dict]:
    """이웃한 클립들(번호 목록)을 원본 소리 그대로 한 번에 듣는다. 앞뒤 여유 0.15초는 잘라낸 무음 안에서만."""
    ks, ke = keep_ranges[g[0]][0], keep_ranges[g[-1]][1]
    s = max(ks - min(0.15, max(ks - (keep_ranges[g[0] - 1][1] if g[0] else 0.0), 0.0)), 0.0)
    end = len(audio) / WHISPER_SR
    nxt = keep_ranges[g[-1] + 1][0] if g[-1] + 1 < len(keep_ranges) else end
    e = min(ke + min(0.15, max(nxt - ke, 0.0)), end)
    a0, a1 = int(s * WHISPER_SR), min(int(e * WHISPER_SR), len(audio))
    if a1 - a0 < 800:
        return []
    # 대본 힌트를 주면 짧은 소리에 대본 문장을 지어내서(C4623 0.5초에 '한국 회사가 있어 이게 바로') 힌트 없이 듣는다
    # 같은 문장을 다시 말한 것도 그대로 받아써야 하므로 반복 금지(no_repeat)도 끈다
    return _transcribe_array(audio[a0:a1], s, "", no_repeat=0)


RELISTEN_SYL_PER_SEC = 4.8     # '한 번에 듣기' 덩어리가 초당 이 음절보다 적게 적히면 빠뜨린 말이 있다고 보고 나눠 다시 듣는다


def transcribe_all_clips(video_path: Path,
                         keep_ranges: list[tuple[float, float, int, int]],
                         script_text: str = "",
                         progress: dict | None = None,
                         group_gap: float = 0.0,
                         token_script: str = "") -> list[dict]:
    """
    ★ 클립마다 '그 클립 소리로만' 따로 인식한다. (절대 바꾸지 말 것)

    예전엔 클립들을 이어붙여 한 번에 인식했다(빠름). 그런데 이어붙인 자리에서
    다음 클립 첫말이 앞 클립으로 새어 들어간다.
      실측(C3995 드래프트): 앞 클립 끝말 == 뒤 클립 첫말인 경우가 36/192쌍,
      그중 12건은 두 클립이 원본에서 1.5~10.5초나 떨어져 있어 절대 이어질 수 없는 말이었다.
      ('…풀로 집중해 일단' → '일단 이', '…팔았거든 근데' → '근데 용인이랑…')
      0.23초짜리 클립에 '이 거대한'(4음절) 같은 물리적으로 불가능한 자막도 생겼다.
    → 클립을 따로따로 인식하면 그런 새어듦이 원천적으로 불가능하다.

    속도는 ffmpeg 를 클립마다 다시 돌리지 않고 **오디오를 한 번만 메모리에 올려
    거기서 잘라 쓰는 것**으로 확보한다. 예전 느림의 진짜 원인은 클립별 ffmpeg 였다.
    (오디오 로드 실패 시에만 클립별 ffmpeg 폴백)

    group_gap > 0 (화면 '이어서 말한 건 한 번에 듣기'): 쉼이 이보다 짧은 이웃 클립들을 **원본 소리 그대로**(이어붙이기 아님,
    짧은 쉼도 실제 소리로 들어 있음) 한 덩어리로 인식하고, 낱말을 시각으로 클립에 나눠 준다. 화면 기본은 켬 (사용자 결정 2026-12-22).
    token_script: 말끝 잡음 판정에 쓸 대본 낱말 (찾기 표시 안 말까지 든 대본)
    """
    from concurrent.futures import ThreadPoolExecutor
    CLIP_PAD_SEC = 0.10      # 끝소리가 잘리지 않게 앞뒤로 조금만 (잘라낸 무음 안에서만)
    total = len(keep_ranges)
    counter = {"halluc": 0}
    script_tokens = {_norm_token(w.replace(MARK_WORD, "")).lower() for w in (token_script or script_text).split()}
    script_tokens.discard("")

    def refine(ks: float, ke: float, raw_words: list[dict]) -> dict:
        """인식 단어 → 정제해서 클립 하나의 결과로."""
        # 테이크 고르기용: 정리하기 전 들린 말 그대로 (아래 정리에서 'BHI랑'·'밑줄쳐' 같은 진짜 말도 떨어져 나가서)
        heard = [{"start": min(max(w["start"], ks), ke), "end": min(max(w["end"], ks), ke), "word": p}
                 for w in raw_words for p in re.sub(r"[a-z]{5,}", "", w["word"]).split() if re.search(r"[0-9A-Za-z가-힣%]", p)]
        joined: list[dict] = []
        for w in heard:                      # '33' ',000원' → '33,000원'
            if joined and re.match(r",\d|%", w["word"]) and re.search(r"\d$", joined[-1]["word"]):
                joined[-1] = {**joined[-1], "word": joined[-1]["word"] + w["word"], "end": w["end"]}
            else:
                joined.append(w)
        heard = joined
        if group_gap <= 0:
            heard = cap_by_speech_rate(heard, ke - ks + 2 * CLIP_PAD_SEC)     # 대본 힌트로 지어낸 긴 문장 막기
        words = []
        for w in raw_words:
            cleaned = sanitize_word(clean_recognized_text(w["word"], script_tokens))
            if not cleaned:
                continue
            for piece in cleaned.split():
                if not re.search(r"[0-9A-Za-z가-힣]", piece):
                    continue             # ', 800원' 처럼 쉼표만 떨어져 나온 조각은 버린다
                words.append({"start": min(max(w["start"], ks), ke),
                              "end": min(max(w["end"], ks), ke), "word": piece})
        words = cap_by_speech_rate(
            collapse_repeats(split_inner_commas(merge_number_tokens(words))),
            ke - ks + 2 * CLIP_PAD_SEC)      # 앞뒤 여유까지 듣고 받아쓴 말이라 그만큼 더한다 (C4623 '진짜 중요한 [포인트]')
        words = merge_number_tokens(words)     # 중간에 갈라진 '99,' + '800원에' 재결합
        # 클립 끝에 붙은 헛기침·감탄 같은 '말 아닌 소리'를 떼어낸다
        words = trim_trailing_noise(words, script_tokens)
        # ★ 실제로 한 말은 최대한 다 살린다.
        #   예전엔 '음절 수프'(멘 탈 흔) 판정으로 클립을 통째로 버렸는데,
        #   말을 더듬거나 짧게 끊어 말한 진짜 발화까지 사라져서 그 판정은 쓰지 않는다.
        #   Whisper 가 조용한 데서 지어내는 '시청해주셔서 감사합니다' 류 상투 문구와
        #   숫자만 늘어놓는 잡음만 걸러낸다.
        if words and is_hallucinated_line(" ".join(w["word"] for w in words), ke - ks):
            words = []
            counter["halluc"] += 1
        text = " ".join(w["word"] for w in words)      # 말이 없으면 빈 문자열 ("..." 안 씀)
        return {"start": ks, "end": ke, "text": text, "words": words, "heard": heard}

    # 오디오를 한 번만 메모리에 올린다 (클립마다 ffmpeg 재실행 없음).
    audio = load_audio_16k(video_path)
    if audio is None:
        # 오디오를 못 뽑으면 예전처럼 클립마다 ffmpeg 로 인식 (안전망)
        segs = []
        for i, (ks, ke, _s, _e) in enumerate(keep_ranges):
            if progress is not None and progress.get("cancel"):
                segs.append(refine(ks, ke, [])); continue
            raw = transcribe_clip_words(video_path, ks, ke, script_text) if ke - ks >= 0.15 else []
            segs.append(refine(ks, ke, raw))
            if progress is not None:
                progress.update(done=i + 1, total=total, halluc=counter["halluc"])
        return segs

    # ── 클립 하나만 인식 ────────────────────────────────
    audio_end = len(audio) / WHISPER_SR
    buckets: list[list[dict]] = [[] for _ in keep_ranges]
    n_done = {"n": 0}
    lock = threading.Lock()

    def one_clip(i: int) -> None:
        if progress is not None and progress.get("cancel"):
            with lock:
                n_done["n"] += 1
                progress.update(done=n_done["n"], total=total)
            return
        ks, ke = keep_ranges[i][0], keep_ranges[i][1]
        # 앞뒤 여유는 '잘라낸 무음 안에서만' — 옆 클립 소리는 절대 안 들어간다
        room_lo = ks - (keep_ranges[i - 1][1] if i else 0.0)
        room_hi = (keep_ranges[i + 1][0] if i + 1 < total else audio_end) - ke
        s = max(ks - min(CLIP_PAD_SEC, max(room_lo, 0.0)), 0.0)
        e = min(ke + min(CLIP_PAD_SEC, max(room_hi, 0.0)), audio_end)
        a0, a1 = int(s * WHISPER_SR), min(int(e * WHISPER_SR), len(audio))
        if a1 - a0 >= 800:                    # 0.05초 미만이면 인식할 게 없다
            buckets[i] = keep_words_in_clip(
                _transcribe_array(audio[a0:a1], s, script_text),
                ks, ke, first=(i == 0), last=(i + 1 >= total))
        with lock:
            n_done["n"] += 1
            if progress is not None:
                progress.update(done=n_done["n"], total=total, halluc=counter["halluc"])

    # ── 이어서 말한 이웃 클립을 한 덩어리로 인식 (고른 경우만) ──
    def hear_group(g: list[int]) -> list[dict]:
        return hear_clips(audio, keep_ranges, g)

    def hear_fully(g: list[int]) -> list[dict]:
        """
        덩어리를 듣고, 말한 시간에 비해 받아쓴 글자가 너무 적으면 제일 긴 쉼에서 둘로 나눠 다시 듣는다.
        Whisper 는 같은 말을 여러 번 하면 한 번만 적고 넘어간다 (C4624 실측: 8.9초 말에 24음절만 → 안 적힌 엔지가 클립에 딸려 들어감).
        제대로 적힌 덩어리는 초당 6음절 안팎, 빠뜨린 덩어리는 2.7~4.7음절.
        """
        ws = hear_group(g)
        sec = sum(keep_ranges[i][1] - keep_ranges[i][0] for i in g)
        n = sum(len(_sound_syllables(w["word"])) for w in ws)
        if len(g) < 2 or sec < 1.5 or n >= RELISTEN_SYL_PER_SEC * sec or (progress is not None and progress.get("cancel")):
            return ws
        cut = max(range(1, len(g)), key=lambda k: keep_ranges[g[k]][0] - keep_ranges[g[k - 1]][1])
        ws2 = hear_fully(g[:cut]) + hear_fully(g[cut:])
        n2 = sum(len(_sound_syllables(w["word"])) for w in ws2)
        return ws2 if n2 >= n * 1.1 else ws          # 나눠 들어도 더 안 적히면 원래 느리게 말한 것 → 처음 것

    def one_group(g: list[int]) -> None:
        if not (progress is not None and progress.get("cancel")):
            for w in hear_fully(g):
                w = unstretch_word(w, [keep_ranges[i] for i in g])
                mid = (w["start"] + w["end"]) / 2
                k = min(g, key=lambda i: max(keep_ranges[i][0] - mid, mid - keep_ranges[i][1], 0.0))
                buckets[k].append(w)
        with lock:
            n_done["n"] += len(g)
            if progress is not None:
                progress.update(done=n_done["n"], total=total, halluc=counter["halluc"])

    groups = [[i] for i in range(total)]
    if group_gap > 0 and total:
        groups = [[0]]
        for i in range(1, total):
            if keep_ranges[i][0] - keep_ranges[i - 1][1] <= group_gap \
                    and keep_ranges[i][1] - keep_ranges[groups[-1][0]][0] <= 28.0:      # Whisper 한 창 30초 안
                groups[-1].append(i)
            else:
                groups.append([i])

    # 모델을 num_workers=ASR_WORKERS 로 열어놨으므로 그만큼 동시에 돌린다
    with ThreadPoolExecutor(max_workers=max(1, ASR_WORKERS)) as pool:
        if group_gap > 0:
            list(pool.map(one_group, groups))
        else:
            list(pool.map(one_clip, range(total)))

    segs = [refine(ks, ke, buckets[i]) for i, (ks, ke, _s, _e) in enumerate(keep_ranges)]
    if progress is not None:
        progress.update(done=total, total=total, halluc=counter["halluc"])
    return segs



def make_srt(chunks: list[dict]) -> str:
    """
    자막 클립 목록 [{"start_us", "end_us", "text"}] → SRT 변환.
    (분할은 subtitle_chunks_for_timeline에서 이미 완료된 상태)
    """
    def fmt(us: int) -> str:
        total_ms = round(us / 1000)
        h, rem = divmod(total_ms, 3_600_000)
        m, rem = divmod(rem, 60_000)
        s, ms = divmod(rem, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    lines = []
    for idx, chunk in enumerate(chunks, start=1):
        lines.append(str(idx))
        lines.append(f"{fmt(chunk['start_us'])} --> {fmt(chunk['end_us'])}")
        lines.append(chunk["text"])
        lines.append("")
    return "\n".join(lines)


def _norm_token(s: str) -> str:
    """정렬 비교용 정규화: 한글/영숫자만 남기고 소문자화 (문장부호·공백 제거)."""
    return re.sub(r"[^0-9a-z가-힣]", "", s.lower())


def _best_script_window(clip_norm: list[str], script_norm: list[str],
                        near: int = 0) -> tuple[int, int, float]:
    """
    클립에서 인식된 단어열과 가장 잘 맞는 대본의 '연속 구간'을 찾는다.
    대본 구간을 소모하지 않으므로 같은 문장을 여러 번 찍은 엔지컷도 각자 매칭된다.
    반환: (대본 시작 index, 길이, 유사도)
    """
    import difflib
    target = "".join(clip_norm)
    ns = len(script_norm)
    if not target or ns == 0:
        return 0, 0, 0.0
    n = len(clip_norm)
    sm = difflib.SequenceMatcher(None, autojunk=False)
    sm.set_seq1(target)
    best = (0, 0, 0.0)
    for start in range(ns):
        maxlen = min(ns - start, n + 3)
        for length in range(max(1, n - 2), maxlen + 1):
            sm.set_seq2("".join(script_norm[start:start + length]))
            if sm.quick_ratio() <= best[2]:
                continue          # 상한값으로 가지치기
            r = sm.ratio()
            if near:
                r -= 0.0005 * min(abs(start - near), 60)  # 동점일 때만 순서 우대
            if r > best[2]:
                best = (start, length, r)
    return best


def _retime_words(src: list[dict], new_words: list[str]) -> list[dict]:
    """src 단어들의 시간 구간을 new_words에 글자 수 비례로 재분배."""
    if not new_words:
        return src
    s, e = src[0]["tl_start"], src[-1]["tl_end"]
    span = max(e - s, 0)
    total = sum(len(t) for t in new_words) or 1
    out, cur = [], s
    for i, t in enumerate(new_words):
        we = e if i == len(new_words) - 1 else cur + int(span * len(t) / total)
        out.append({**src[0], "word": t, "tl_start": cur, "tl_end": max(we, cur)})
        cur = we
    return out


def build_script_index(script_text: str) -> tuple[list[str], list[int]]:
    """
    대본을 단어열 + 각 단어가 몇 번째 '문장'인지로 쪼갠다.
    문장 경계: 문장부호(. ? !) 로 끝나는 단어, 또는 줄 끝.
    """
    words: list[str] = []
    sent_of: list[int] = []
    sid = 0
    for line in script_text.splitlines():
        toks = line.split()
        for i, t in enumerate(toks):
            words.append(t)
            sent_of.append(sid)
            if t.endswith((".", "?", "!")) or i == len(toks) - 1:
                sid += 1
    return words, sent_of


def align_clip_to_script(words: list[dict], script_words: list[str], script_norm: list[str],
                         near: int = 0, threshold: float = 0.5,
                         sent_of: list[int] | None = None,
                         tail_room_us: int = 0) -> tuple[list[dict], int, int]:
    """
    한 영상 클립에서 인식된 단어열을, 대본의 '해당 문맥 구간'에 정렬해서 철자를 교정.
    문맥으로 맞추므로 단어 하나씩 비교하는 것보다 오타가 훨씬 줄고,
    띄어쓰기가 달라도(삼성이주가 → 삼성이 주가) 바로잡힌다.

    규칙:
      - 일치/불일치: 대본 단어로 교체 (철자 교정)
      - ★ 대본에만 있는 단어: 인식이 놓친 말로 보고 대본대로 채워 넣는다
        (사용자 요청: "대본 참고해서 자막 클립이 생성되야하고")
      - ★ 대본 한 문장의 SENT_COVER 이상을 실제로 말한 클립은 그 문장 전체로 채운다.
        조금만 말하고 끊긴 엔지컷은 부풀리지 않는다
        ('첫째'만 말한 NG 클립이 '첫째 수주가 끊겼어?'가 되지 않게)
      - 인식에만 있는 단어: 대본에 없는 애드립 → 원문 그대로 유지
      - 대본에서 맞는 구간을 못 찾으면 클립 전체를 원문 그대로 유지
    반환: (교정된 단어열, 다음 클립 탐색 힌트, 교정된 단어 수)
    """
    import difflib
    SENT_COVER = 0.65        # 대본 문장을 통째로 쓰려면 이만큼은 실제로 말해야 함
    clip_norm = [_norm_token(w["word"]) for w in words]
    if not any(clip_norm) or not script_norm:
        return words, near, 0

    start, length, ratio = _best_script_window(clip_norm, script_norm, near)
    if length == 0 or ratio < threshold:
        return words, near, 0      # 대본에 없는 발화 → 손대지 않음

    # ── 대본 문장 통째로 쓰기 ────────────────────────────────
    # 인식이 문장 끝을 놓쳐도('...2조를' 까지만) 대본 문장으로 마저 채운다.
    if sent_of and sent_of[start] == sent_of[start + length - 1]:
        sid = sent_of[start]
        a = start
        while a > 0 and sent_of[a - 1] == sid:
            a -= 1
        b = start + length
        while b < len(sent_of) and sent_of[b] == sid:
            b += 1
        sent_chars = sum(len(script_norm[i]) for i in range(a, b))
        said = sum(len(x) for x in clip_norm)
        if sent_chars and said / sent_chars >= SENT_COVER:
            start, length = a, b - a

    # ── 클립 뒤에 말할 시간이 남아 있으면 대본으로 마저 채운다 ─────
    # 인식이 클립 끝말을 놓친 경우('...2조를' 에서 끊김)를 살린다.
    # 말이 끝나자마자 잘린 엔지컷은 남는 시간이 없어 그대로 둔다.
    if sent_of and tail_room_us > 0:
        SPEAK_US_PER_CHAR = 130_000        # 한 글자 말하는 데 걸리는 대략 시간
        b, sid, budget = start + length, sent_of[start + length - 1], tail_room_us
        while b < len(sent_of) and sent_of[b] == sid and b - (start + length) < 4:
            cost = max(200_000, len(script_norm[b]) * SPEAK_US_PER_CHAR)
            if cost > budget:
                break
            budget -= cost
            b += 1
        length = b - start

    win_words = script_words[start:start + length]
    win_norm = script_norm[start:start + length]
    sm = difflib.SequenceMatcher(None, clip_norm, win_norm, autojunk=False)

    out, fixed = [], 0

    def _add_from_script(names: list[str], at_us: int) -> None:
        """대본에만 있던 말을 채워 넣는다 (표시 구간은 이웃 단어에 붙임)."""
        nonlocal fixed
        for t in names:
            if MARK_WORD in t:
                continue                     # 찾기 표시 안 말은 채워 넣지 않는다 (말한 것만 자막에)
            sw = sanitize_word(t)
            if not sw:
                continue
            out.append({"word": sw, "tl_start": at_us, "tl_end": at_us})
            fixed += 1

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                sw = sanitize_word(win_words[j1 + k]) or words[i1 + k]["word"]
                if words[i1 + k]["word"] != sw:
                    fixed += 1
                out.append({**words[i1 + k], "word": sw})
        elif tag == "replace":
            if any(MARK_WORD in t for t in win_words[j1:j2]):
                out.extend(words[i1:i2])     # 찾기 표시 말로 바꿔 넣지 않고 들린 그대로
            else:
                out.extend(_retime_words(words[i1:i2], win_words[j1:j2]))
                fixed += (i2 - i1)
        elif tag == "delete":
            out.extend(words[i1:i2])   # 애드립 → 그대로
        elif tag == "insert":          # 대본에만 있는 말 → 인식이 놓친 것으로 보고 채움
            at = out[-1]["tl_end"] if out else words[0]["tl_start"]
            _add_from_script(win_words[j1:j2], at)
    return out, start + length, fixed


# 자막에 허용할 문자: 한글(음절+자모)/영문/숫자/공백/기본 문장부호(. , ? ! % -)
# 그 외(이모지, ♪·♫ 같은 음악기호, 화살표 등 특수문자)는 전부 제거한다.
_SUBTITLE_DROP_RE = re.compile(r"[^가-힣ㄱ-ㅣa-zA-Z0-9\s,.?!%\-+]")


# 같은 글자가 3번 이상 이어지는 인식 오류 ("오를때에에에" → "오를때에")
_REPEAT_CHAR_RE = re.compile(r"([가-힣])\1{2,}")


def _is_gibberish(word: str) -> bool:
    """
    Whisper가 잡음에 뱉는 알아볼 수 없는 덩어리인지.
      "쎈쎼쎽쎵쎶쎱쎡쎴쎰쎬쎩쎸쎠쎹..." 같은 것 (한 어절이 지나치게 길거나
      된소리(ㄲㄸㅃㅆㅉ)로 시작하는 글자만 잔뜩 이어진 경우)
    """
    han = [c for c in word if "가" <= c <= "힣"]
    if len(han) >= 12:
        return True
    if len(han) >= 6:
        # 한글 음절 코드에서 초성 인덱스: 1=ㄲ 4=ㄸ 8=ㅃ 10=ㅆ 13=ㅉ
        tense = sum(1 for c in han if (ord(c) - 0xAC00) // 588 in (1, 4, 8, 10, 13))
        if tense / len(han) >= 0.6:
            return True
    return False


def sanitize_word(word: str) -> str:
    """한 단어에서 이모지·특수문자 제거 (자막에 이상한 기호가 들어가지 않게)."""
    word = _SUBTITLE_DROP_RE.sub("", word)
    word = _REPEAT_CHAR_RE.sub(r"\1", word)
    word = word.strip()
    return "" if _is_gibberish(word) else word


# 마침표 제거용: 숫자와 숫자 사이(소수점 3.7%)가 아닌 점만 지운다
_PERIOD_RE = re.compile(r"(?<!\d)\.|\.(?!\d)")


def strip_periods(text: str) -> str:
    """
    자막에서 마침표를 없앤다 (draft 자막·SRT 공통).
    - 3.7% 같은 소수점은 그대로 둔다
    - 말소리 없는 클립 표시("...")는 유지
    - 물음표·느낌표·쉼표는 건드리지 않는다
    """
    if text == NO_SPEECH_PLACEHOLDER:
        return text
    out = _PERIOD_RE.sub("", text)
    out = re.sub(r"(?<!\d),(?=\S)|,(?=[^\d\s])", ", ", out)   # "두고,새" → "두고, 새"
    # 숫자 사이 쉼표는 천 단위 표기라 띄우지 않는다 ("10,405원" → "10, 405원" 방지)
    out = re.sub(r"\s{2,}", " ", out).strip()
    # 어절마다 기호 정리 (사용자 요청 2026-12: 찾기 표시 기호가 자막에 남지 않게)
    #  - 말 앞에 붙은 기호, 말 중간 기호는 뺀다      '?기름값?이야' → '기름값이야'
    #  - 말 뒤에 붙은 , ? ! 는 하나만 남긴다          '틀렸을까?' '맞았을까,' 그대로
    #  - 숫자 표기는 그대로                           '5,100' '3.7%' '+26%'
    out = " ".join(w for w in (_clean_word_marks(t) for t in out.split(" ")) if w)
    # ※ 예전에는 자막 끝 쉼표를 지웠지만, 사용자 요청으로 끝의 , ? ! 는 남긴다
    return out.strip()


def _clean_word_marks(tok: str) -> str:
    tok = re.sub(r"[^\w,.?!%+\-]", "", tok)                          # 따옴표·; 등 남은 특수기호
    m = re.search(r"[,.?!]+$", tok)
    tail = m.group(0) if m else ""
    body = tok[:len(tok) - len(tail)]
    lead = re.match(r"(?:[,.?!%]|[+\-](?!\d))+", body)
    lead = lead.group(0) if lead else ""
    body = body[len(lead):]                                            # 앞에 붙은 기호
    body = re.sub(r"[?!]", "", body)                                   # 중간 ? !
    body = re.sub(r"(?<![\d%])%(?![\d])", "", body) if re.search(r"[가-힣A-Za-z]%|%[가-힣A-Za-z]", body) else body
    #   숫자 없이 글자 사이에 낀 % 는 찾기 표시가 남은 것 ('로봇%을' → '로봇을', C4615). '60%의' '+3.7%' 는 그대로
    body = re.sub(r"(?<!\d)[,.]|[,.](?!\d)", "", body)               # 숫자 사이 아닌 , .
    keep = next((c for c in reversed(tail) if c in ",?!"), "")        # 끝 기호 하나만 (마침표는 빼기)
    if lead and keep and keep in lead:                                 # '!LG전자!' 처럼 양쪽 = 찾기 표시
        keep = ""
    return body + keep if body else ""


def unify_latin_words(segments: list[dict]) -> int:
    """
    영상 전체에서 같은 영어 단어가 제각각 인식된 걸 하나로 통일한다.
      NVIDIA / Nvidia / MVDIIA  →  가장 많이 나온 표기(NVIDIA)로
    대소문자만 다른 것은 무조건 합치고, 철자가 살짝 다른 것은 많이 나온 쪽이
    2번 이상일 때만 합친다. (NAVER 처럼 아예 다른 단어는 건드리지 않는다)
    반환: 바꾼 단어 수
    """
    import difflib
    from collections import Counter
    freq = Counter()
    for seg in segments:
        for w in seg.get("words") or []:
            for tok in re.findall(r"[A-Za-z]{2,}", w["word"]):
                freq[tok] += 1
    if not freq:
        return 0

    canon: dict[str, str] = {}
    ranked = sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))
    for tok, n in ranked:
        for base, bn in ranked:
            if base == tok or tok in canon:
                continue
            if bn < n or (bn == n and base > tok):
                continue
            if base.lower() == tok.lower():             # 대소문자만 다름
                canon[tok] = base
                break
            if bn >= 2 and len(tok) >= 4 and \
                    difflib.SequenceMatcher(None, tok.upper(), base.upper()).ratio() >= 0.65:
                canon[tok] = base                        # 흔한 표기의 오타
                break
    if not canon:
        return 0

    fixed = 0
    for seg in segments:
        for w in seg.get("words") or []:
            new = re.sub(r"[A-Za-z]{2,}", lambda m: canon.get(m.group(0), m.group(0)), w["word"])
            if new != w["word"]:
                w["word"] = new
                fixed += 1
        ws = seg.get("words") or []
        if ws:
            seg["text"] = " ".join(x["word"] for x in ws)
    return fixed


def build_word_stream(segments: list[dict]) -> list[dict]:
    """
    Whisper 세그먼트 → 단어 스트림 [{"time": 발화_중간(초), "start": 발화_시작(초), "word": str}, ...].
    - 단어별 타임스탬프(word_timestamps)가 있으면 실제 발화 시각 사용
    - 없으면(대본 보정으로 텍스트가 교체된 경우 등) 세그먼트 구간에 균등 배분
    - 이모지·특수문자는 제거하고, 비어버린 단어는 버린다
    """
    stream = []
    for seg in segments:
        text = seg["text"].strip()
        if not text:
            continue
        words = seg.get("words") or []
        text_words = text.split()
        if words and len(words) == len(text_words):
            for w, tw in zip(words, text_words):
                tw = sanitize_word(tw)
                if tw:
                    stream.append({"time": (w["start"] + w["end"]) / 2, "start": w["start"], "end": w["end"], "word": tw})
        else:
            n = len(text_words)
            seg_dur = max(seg["end"] - seg["start"], 0.01)
            for wi, tw in enumerate(text_words):
                tw = sanitize_word(tw)
                if not tw:
                    continue
                ws = seg["start"] + seg_dur * wi / n
                we = seg["start"] + seg_dur * (wi + 1) / n
                stream.append({"time": (ws + we) / 2, "start": ws, "end": we, "word": tw})
    stream.sort(key=lambda x: x["time"])
    return stream


def map_words_to_timeline(stream: list[dict],
                          keep_ranges: list[tuple[float, float, int, int]]) -> list[dict]:
    """
    각 단어(원본 발화 시각)를 컷편집된 타임라인 시각(us)으로 매핑.
    - 단어 [start,end]와 가장 많이 겹치는 클립을 골라, 그 클립 안 상대위치로 변환
      → 무음 컷으로 시간이 당겨져도 자막이 실제 화면(발화)과 맞는다
    - 겹치는 클립이 없으면(잘린 무음 안) 중간점 기준 가장 가까운 클립에 붙임
    반환: [{"word", "tl_start"(us), "tl_end"(us)}, ...] tl_start 순 정렬
    """
    if not keep_ranges:
        return []
    mapped = []
    for w in stream:
        ws = w["start"]
        we = w.get("end", ws)
        if we < ws:
            we = ws
        best_i, best_ov = None, 0.0
        for i, (ks, ke, _s, _e) in enumerate(keep_ranges):
            ov = min(we, ke) - max(ws, ks)
            if ov > best_ov:
                best_ov, best_i = ov, i
        if best_i is None:
            t = w["time"]
            best_i, best_d = 0, float("inf")
            for i, (ks, ke, _s, _e) in enumerate(keep_ranges):
                d = 0.0 if ks <= t <= ke else min(abs(t - ks), abs(t - ke))
                if d < best_d:
                    best_d, best_i = d, i
        ks, ke, tl_s, tl_e = keep_ranges[best_i]
        cs = min(max(ws, ks), ke)  # 클립 범위로 클램프
        ce = min(max(we, ks), ke)
        s_us = tl_s + sec_to_us(cs - ks)
        e_us = tl_s + sec_to_us(ce - ks)
        mapped.append({"word": w["word"], "clip": best_i,
                       "tl_start": s_us, "tl_end": max(e_us, s_us)})
    mapped.sort(key=lambda x: (x["clip"], x["tl_start"]))
    return mapped


# 어미처럼 생겼지만 실제로는 명사인 말 — 여기서 문장이 끝났다고 보면 안 된다.
# ('아쉬워할 필요 / 없어' 처럼 서술어가 떨어져 나가는 원인이었다)
_NOT_FINAL_WORDS = {
    "필요", "중요", "주요", "수요", "소요", "강요", "개요", "동요", "고요",   # -요
    "캐나다", "바다",                                                        # -다
    "분야", "시야",                                                          # -야
    "에너지", "이미지", "페이지", "메시지", "복지", "단지", "반지", "아버지",  # -지
    "올해", "이해", "오해", "견해",                                          # -해
}


def _is_verb_final_eo(core: str) -> bool:
    """
    '했어/왔어/없어/있어' 처럼 -어로 끝나는 서술형인지.
    ('단어/영어/용어' 같은 명사는 제외 — 과거형은 앞 글자에 ㅆ받침이 온다)
    """
    if len(core) < 2 or not core.endswith("어"):
        return False
    if core.endswith(("있어", "없어")):
        return True
    c = core[-2]
    return "가" <= c <= "힣" and (ord(c) - 0xAC00) % 28 == 20      # ㅆ 받침 (-았/었/였)


def _is_final_form(core: str) -> bool:
    """구두점을 뺀 어절이 문장을 끝내는 형태인지."""
    if not core or core in _NOT_FINAL_WORDS or core in _NO_END_WORDS:
        return False                     # 뒷말을 꾸미는 말('다/이/저/두')은 문장 끝이 아니다
    if _is_obligation(core):
        return False                     # '막아야' 뒤엔 '돼'가 온다
    return core.endswith(_FINAL_ENDINGS) or _is_verb_final_eo(core)


# '-아야/-어야/-해야' (당위) — 문장이 끝난 게 아니라 뒤에 '돼/한다'가 이어진다.
# ('막아야' 가 '야'로 끝난다고 문장 끝이 돼서 'AI로 막아야 / 돼' 로 갈라졌다)
_OBLIGATION_ENDINGS = ("아야", "어야", "여야", "해야", "돼야", "되야", "봐야", "가야",
                       "와야", "줘야", "둬야", "써야", "켜야", "펴야", "사야",
                       "빼야", "내야", "타야")


# '-어'로 끝나는 명사 — '소프트웨어야'는 당위가 아니라 문장 끝이다
_NOUN_EO = {"단어", "영어", "국어", "용어", "언어", "소프트웨어", "하드웨어", "미디어",
            "제어", "표어", "명령어", "커리어", "시니어", "주니어", "엔지니어"}


def _is_obligation(core: str) -> bool:
    """'막아야/해야/가야' 처럼 뒤에 '돼/한다'가 와야 끝나는 형태인지."""
    if len(core) < 2 or not core.endswith(_OBLIGATION_ENDINGS):
        return False
    return core[:-1] not in _NOUN_EO     # '소프트웨어 + 야' 는 제외


_NUM_TOKEN_RE = re.compile(r"^[+\-]?\d")
# 숫자 바로 뒤에 붙는 단위 — 여기서 끊으면 '242만 / 원' 처럼 한 수치가 갈라진다
_NUM_UNITS = ("원", "달러", "엔", "위안", "개", "명", "주", "배", "층", "위",
              "년", "월", "일", "번", "초", "분", "시간", "퍼센트", "프로",
              "억", "만", "천", "조", "톤", "평", "건", "대", "회", "차")


def _num_unit_pair(prev_word: str, next_word: str) -> bool:
    """앞말이 숫자로 끝나고('82만' '9') 뒷말이 단위로 시작하면('원까지' '%') 한 수치."""
    a = re.sub(r"[^0-9가-힣%]", "", prev_word.replace(MARK_WORD, ""))
    b = re.sub(r"[^0-9가-힣%]", "", next_word.replace(MARK_WORD, ""))
    return bool(re.search(r"\d[만천억조]?$", a)) and (b.startswith(_NUM_UNITS) or b.startswith("%"))


def _is_number_token(word: str) -> bool:
    """'+26%', '28%', '810억에', '10만' 처럼 숫자로 시작하는 말인지."""
    return bool(_NUM_TOKEN_RE.match(word.strip().lstrip("\"'\u201c\u2018([{")))


def _ends_rieul(core: str) -> bool:
    """'받을/올렸을/만들' 처럼 ㄹ관형형으로 끝나는지 (목적격 '-를'은 제외)."""
    if len(core) < 2 or core.endswith("를"):
        return False
    c = core[-1]
    return "가" <= c <= "힣" and (ord(c) - 0xAC00) % 28 == 8


def _is_nun_ji(core: str) -> bool:
    """'뭔지/어떤지/큰지' 처럼 -ㄴ지(연결어미)로 끝나는지 — 문장이 안 끝난다."""
    if len(core) < 2 or not core.endswith("지"):
        return False
    c = core[-2]
    return "가" <= c <= "힣" and (ord(c) - 0xAC00) % 28 == 4      # ㄴ 받침


def _ends_clause(word: str) -> bool:
    """
    한국어 문장 끝인지 — 구두점이거나 종결어미로 끝나는 말.
    → 문장이 끝났는데 다음 문장 첫 단어를 꼬리 합치기로 도로 붙이는 것을 막는다.
      (예: "골드만삭스야" + "다들…" 을 한 줄로 합치지 않는다)
    ★ 연결어미(-까지/-는지/-면서)와 의존명사는 문장 끝이 아니다.
      예전엔 '오만해까지'가 '지'로 끝난다고 문장 끝으로 봐서
      '오만해까지 / 넓혔어' 처럼 서술어가 떨어져 나갔다.
    """
    if word[-1:] in ",.?!…\"”)":
        return True
    return _is_final_ending(word)


def _same_word(a: str, b: str) -> bool:
    """두 어절이 (문장부호 빼고) 같은 말인지 — 바로 이어지는 반복 판별용."""
    na = a.strip().strip(",.?!…\"'”’)]}")
    nb = b.strip().strip(",.?!…\"'”’)]}")
    return bool(na) and na == nb


def _is_final_ending(word: str) -> bool:
    """구두점 없이 종결어미(-야/-어/-지/-거야/-잖아 …)로 문장이 끝나는 말인지.
    (구두점으로 끝나는 건 이미 별도로 문장 끝 처리하므로 여기선 제외)"""
    if word[-1:] in ",.?!…\"”)":
        return False
    core = word.strip().rstrip("\"'”’)]}")
    if not core or core in _BOUND_NOUNS:     # "거야/거지/중이야" 등은 문맥상 이어질 수 있어 제외
        return False
    if core.endswith(_CONNECTIVE_ENDINGS) or _is_nun_ji(core):
        return False                         # "-는지/-면서/-니까/-거나/-ㄴ지" 는 연결어미
                                             # (예: "되는지" "뭔지" 는 종결이 아니라 연결)
    return _is_final_form(core)


# 끊기 좋은 자리를 판단하는 한국어 어미·조사 목록.
# 완성본 자막이 실제로 끊은 지점('불장인데', '대응법까지', '알려줄테니까',
# '찐반등인지', '열리기', '우리가', '반등에' 등)을 분석해 정리했다.
_CONNECTIVE_ENDINGS = (          # 연결어미 — 절이 끝나는 자리라 끊기 가장 좋다
    "는데", "ㄴ데", "은데", "인데", "면서", "으면", "라면", "다면", "면",
    "아서", "어서", "여서", "지만", "으니까", "니까", "니깐",
    "까지", "부터", "는지", "은지", "인지", "이라", "아니라",
    "도록", "다가", "거나", "든지", "때문에", "덕분에", "위해", "통해",
    "해도", "아도", "어도", "여도", "더라도", "면서도", "는데도",
    "대로", "만큼", "처럼", "같이", "보다", "라서", "느라", "려고", "면은",
)
# 절(節)의 끝을 알리는 말 — "~할 때 / ~한 뒤 / ~한 다음" 뒤에서 끊으면 자연스럽다.
# (앞에서 끊으면 안 되는 의존명사이기도 해서 _BOUND_NOUNS 와 짝을 이룬다:
#  "흔들릴 / 때" 는 막고, "흔들릴 때 / 같이" 는 권한다)
_CLAUSE_TAILS = ("때", "때는", "때가", "때도", "때면", "뒤", "뒤에", "후", "후에",
                 "다음", "다음에", "동안", "순간", "순간에", "무렵", "이후", "이전")

# 그 자체가 한 단어이기도 한 어미들 (짧으면 연결어미로 보지 않는다)
_STANDALONE_RISK = ("대로", "만큼", "처럼", "같이", "보다")
_FINAL_ENDINGS = (               # 종결어미 — 문장이 끝나는 자리
    "습니다", "ㅂ니다", "세요", "예요", "이에요", "거든", "잖아", "거야",
    "구나", "네요", "군요", "죠", "요", "다", "야", "해", "지",
)
_PARTICLES = (                   # 조사 — 명사 뒤라 끊어도 무난
    "에서", "에게", "한테", "으로", "마다", "조차", "밖에", "이랑",
    "이나", "나마", "이나마", "라도", "이라도", "마저", "치고", "이든", "든",
    "은", "는", "이", "가", "을", "를", "에", "도", "만", "의", "와", "과", "로",
)


# 앞말에 붙어 다니는 의존명사 — 이 앞에서 끊으면 "하는 / 게" 처럼 어색해진다.
# ("거래되는" 처럼 우연히 같은 글자로 시작하는 말과 섞이지 않게 통째로 비교한다)
_BOUND_NOUNS = {
    "것", "것을", "것이", "것도", "것만", "것과", "것처럼",
    "거", "거야", "거지", "거든", "거라", "걸", "걸로",
    "게", "게다", "겁니다", "건", "건데",
    "수", "수가", "수도", "수는", "수밖에",
    "때", "때가", "때는", "때도", "때문", "때문에", "때문이야",
    "중", "중이야", "중이고", "중이다", "중에", "중에서",
    "뿐", "뿐이야", "뿐만", "데", "데서", "데서나", "데다",
    "줄", "줄은", "터", "테니깐", "테니까", "셈", "척", "만큼", "동안", "채",
}
# 뒷말을 꾸미는 말 — 여기서 끊으면 "전 / 세계" 처럼 한 덩어리가 쪼개진다.
_NO_END_WORDS = {
    "전", "제", "약", "총", "각", "매", "첫", "두", "세", "네", "몇", "여러", "온갖",
    "석", "넉", "엿", "닷",                      # '석 달', '넉 달' — 세는 말

    "다", "더", "잘", "못", "안", "왜", "좀", "딱", "꼭", "또", "새", "온", "막",
    "그", "이", "저", "그런", "이런", "저런", "무슨", "어떤", "어느", "모든", "아무",
    "같은", "다른", "남은", "좋은", "나쁜", "큰", "작은", "많은", "적은", "높은",
    "낮은", "빠른", "느린", "새로운", "짧은", "긴", "어린", "젊은", "진짜", "완전",
}
# 앞말에 붙어 다니는 말 — 이 말 앞에서 끊으면 "단비 / 같은 수익" 처럼 덩어리가 쪼개진다.
_BINDS_BACK = {"같은", "같은데", "처럼", "마냥", "따위"}
# 뒷말을 꾸미는 동사형 어미 — 다음 말이 이걸로 끝나면 그 앞에서 끊는 게 낫다
_ADNOMINAL_TAILS = ("린", "던", "운", "난", "킨", "친", "된", "한", "인", "는", "울")


def _is_clause_tail(word: str, prev_word: str = "") -> bool:
    """
    "~할 때 / ~한 뒤 / ~한 다음" 처럼 절이 끝나는 말인지.
    앞말이 뒷말을 꾸미는 형태(흔들릴 때, 되돌린 다음)일 때만 절로 본다.
    "3시간 동안" "폭락 때" 처럼 명사 뒤에 붙은 건 절이 아니다.
    """
    core = word.strip().rstrip("\"'”’)]}").rstrip(",.?!")
    if not (core in _CLAUSE_TAILS or (len(core) > 1 and core.endswith(_CLAUSE_TAILS))):
        return False
    if not prev_word:
        return True
    return _ends_adnominal(prev_word)


def _ends_adnominal(word: str) -> bool:
    """뒷말을 꾸미는 형태인지 — "물린/했던/흔들릴/할" 처럼."""
    w = word.strip().rstrip("\"'”’)]}").rstrip(",.?!")
    if len(w) < 2:
        return False
    if w.endswith(_ADNOMINAL_TAILS):
        return True
    c = w[-1]
    return "가" <= c <= "힣" and (ord(c) - 0xAC00) % 28 == 8      # ㄹ 받침 (-을/-ㄹ 관형형)


# 조사로 끝나는 '-는' — 관형형이 아니라 그냥 주제격 조사다 ('공부방에서는 / 싹 다')
_PARTICLE_NUN = ("에서는", "에는", "게는", "로는", "까지는", "부터는", "보다는",
                 "한테는", "만은", "말고는", "빼고는")


def _is_adnominal_word(word: str) -> bool:
    """
    '가는 배', '없는 사람들', '물린 사람들', '타고 싶은 사람' 처럼
    바로 뒤 명사를 꾸미는 말인지. 이런 말 뒤에서 끊으면 덩어리가 쪼개져 어색하다.
    (손편집본에서 이 자리를 한 번도 끊지 않았다)
    """
    w = word.strip().rstrip("\"'”’)]}").rstrip(",.?!")
    if len(w) < 2 or w in _NO_END_WORDS:
        return False
    if w.endswith(_PARTICLE_NUN):        # 조사 '-는' 은 끊어도 된다
        return False
    # ㄹ받침 규칙(_ends_adnominal)은 '오늘/서울/2조를' 까지 걸려서 여기선 안 쓴다
    return w.endswith(_ADNOMINAL_TAILS)


def _break_score(word: str, next_word: str = "", prev_word: str = "") -> int:
    """이 어절 뒤에서 끊었을 때 얼마나 자연스러운지 (높을수록 좋은 자리)."""
    w = word.strip()
    if not w:
        return 0
    if w[-1] in ".?!…":
        return 100                       # 문장 끝
    if w[-1] in ",;":
        return 80                        # 쉼표
    core = w.rstrip("\"'”’)]}")
    if not core:
        return 10
    # 다음 말이 의존명사거나, 이 말이 뒷말을 꾸미는 말이면 끊지 않는다
    if core in _NO_END_WORDS:
        return 0
    if next_word and next_word.strip().rstrip(",.?!") in _BOUND_NOUNS:
        return 0
    if next_word and next_word.strip().rstrip(",.?!") in _BINDS_BACK:
        return 0                         # '단비 / 같은' 처럼 앞말에 붙는 말은 떼지 않는다
    nx = next_word.strip().lstrip("\"'“‘([{") if next_word else ""
    if nx and nx[:1].isdigit() and core.endswith(("만", "천", "억", "조", "백", "십")):
        return -1                        # '10만 / 9천을' — 한 숫자는 절대 안 쪼갠다
    if nx and nx.startswith(_NUM_UNITS) and re.search(r"\d", core):
        return -1                        # '242만 / 원 찍고' — 숫자와 단위도 절대 안 뗀다
    if nx and _ends_rieul(core) and _break_score(nx) <= 10:
        return 5                         # '받을 / 기업' 처럼 ㄹ관형형+명사는 붙여 둔다
    if _is_adnominal_word(core):
        return 5                         # 꾸미는 말 — 뒤 명사와 붙어야 한다
    if core.endswith(_STANDALONE_RISK) and len(core) < 5:
        # "그대로" "이만큼" "다 같이" 처럼 그 자체가 한 단어인 경우 —
        # 연결어미(-대로/-만큼/-처럼)만큼 좋은 자리는 아니지만 끊어도 무난하다
        return 30
    if core in _BOUND_NOUNS and _ends_adnominal(prev_word):
        return 50                        # "있는 게" 처럼 덩어리가 완성된 자리
                                         # ("3시간 동안" 처럼 명사 뒤면 해당 없음)
    if _is_clause_tail(core, prev_word) and (prev_word or _ends_adnominal(prev_word)):
        return 55                        # "~할 때 / ~한 뒤 / ~한 다음" → 절이 끝나는 자리
    if core.endswith(_CONNECTIVE_ENDINGS):
        return 60                        # 연결어미
    if _is_obligation(core):
        return 5                         # '막아야 / 돼' 처럼 뒤 서술어와 떨어지면 안 된다
    if _is_final_form(core):
        return 50                        # 종결어미
    if core.endswith(_PARTICLES):
        return 30                        # 조사
    # 다음 말이 뒷말을 꾸미는 형태면("하이닉스 / 물린 사람들") 조금 미룬다
    if _ends_adnominal(next_word):
        return 5
    if next_word and _is_number_token(next_word):
        return 0                         # '삼화콘덴서 / +26%' 처럼 이름과 수치를 안 뗀다
                                         # (조사·어미로 끝나는 말은 위에서 이미 걸러졌다)
    if nx and re.fullmatch(r"\d{1,2}월", core):
        return 0                         # '10월 / 고점만' — 달 이름은 뒷말과 한 덩어리
    return 10                            # 그 밖 (관형형 등 — 끊으면 어색)


def _wlen(x: dict) -> int:
    """어절 글자 수. 금액('2,420,000원')은 말한 그대로('242만 원')의 길이로 센다."""
    return x.get("say_len") or len(x["word"])


def _group_len(ws: list[dict]) -> int:
    """어절 묶음을 이어붙였을 때의 글자 수 (공백 포함)."""
    return sum(_wlen(x) for x in ws) + max(0, len(ws) - 1)


def _best_break_index(cur: list[dict], soft_min: int, after: str = "",
                      prefer_early: bool = False) -> int:
    """
    cur 안에서 가장 자연스럽게 끊을 수 있는 위치 (동점이면 뒤쪽 우선).
    목표 길이보다 조금 짧은 자리라도 훨씬 자연스러우면 그쪽을 쓴다.
      '그래서 오늘 하이닉스 / 물린 사람들' → '그래서 오늘 / 하이닉스 물린 사람들'
    """
    # 끊을 자리를 알려주는 문법 신호가 전혀 없을 때(점수 10 이하)는
    # 두 조각이 고르게 나뉘는 쪽을 고른다.
    #   '반도체 빠지는 날 계좌 / 전체가 빠져'  →  '반도체 빠지는 날 / 계좌 전체가 빠져'
    total = _group_len(cur) + (1 + len(after) if after else 0)
    bal = lambda a: -abs(a - (total - a))

    late = (-99, len(cur) - 1)           # (점수, 위치) — -1(절대 금지)보다 낮게 시작
    late_bal = -10_000
    early = (-99, -1)
    early_bal = -10_000
    early_min = max(6, soft_min - 4)     # 너무 짧은 조각이 생기지 않는 선까지만 앞당김
    acc = 0
    for i, x in enumerate(cur):
        acc += _wlen(x) + (1 if i else 0)
        nxt = cur[i + 1]["word"] if i + 1 < len(cur) else after
        sc = _break_score(x["word"], nxt, cur[i - 1]["word"] if i else "")
        if acc >= soft_min or i == len(cur) - 1:
            # prefer_early: 뒤에 붙을 말이 쉼표로 끝나면, 그 말이 앞말과 함께
            # 한 조각이 되도록 동점일 때 앞쪽에서 끊는다
            if (sc > late[0]) if prefer_early else (sc >= late[0]):
                late, late_bal = (sc, i), bal(acc)
        elif acc >= early_min:
            if sc > early[0]:
                early, early_bal = (sc, i), bal(acc)
            elif sc == early[0] and sc <= 10 and bal(acc) > early_bal:
                early_bal, early = bal(acc), (sc, i)   # 문법 신호 없음 → 고른 쪽
    if late[0] <= 0 and late[1] > 0:
        # 끊으면 안 되는 자리(점수 0)밖에 없다 → 조금 앞에서라도 괜찮은 자리를 쓴다.
        #   '그리고 오늘 삼화콘덴서 / +26%' → '그리고 오늘 / 삼화콘덴서 +26%'
        acc2, alt = 0, None
        for i, x in enumerate(cur):
            acc2 += _wlen(x) + (1 if i else 0)
            if acc2 < 4 or i >= late[1]:
                continue
            nx = cur[i + 1]["word"] if i + 1 < len(cur) else after
            if _break_score(x["word"], nx, cur[i - 1]["word"] if i else "") > 0:
                alt = i                  # 가장 늦은(고르게 나뉘는) 자리
        if alt is not None:
            return alt
    if early[0] > late[0]:
        return early[1]
    # 점수가 같고 둘 다 '문법 신호 없음'이면 고르게 나뉘는 쪽
    if early[0] == late[0] and late[0] <= 10 and early_bal > late_bal:
        return early[1]
    return late[1]


def _good_break_ahead(words: list[dict], i: int, budget: int) -> bool:
    """
    앞으로 budget 글자 안에 '어미로 끝나는 좋은 자리'가 있는지.
    있으면 지금 어정쩡하게 끊지 않고 거기까지 붙이는 게 낫다.
      "전력 사이클이 / 한번 돌면" X → "전력 사이클이 한번 돌면" O
    """
    used = 0
    for k in range(i, len(words)):
        used += len(words[k]["word"]) + (1 if k > i else 0)
        if used > budget:
            return False
        nxt = words[k + 1]["word"] if k + 1 < len(words) else ""
        prev = words[k - 1]["word"] if k else ""
        if _break_score(words[k]["word"], nxt, prev) >= 50:
            return True
    return False


def _rest_len(words: list[dict], i: int, cap: int = 40) -> int:
    """words[i]부터 문장이 끝날 때까지의 글자 수 (공백 포함, cap에서 멈춤)."""
    total = 0
    for k in range(i, len(words)):
        w = words[k]["word"]
        total += _wlen(words[k]) + (1 if k > i else 0)
        if w[-1:] in ".?!…" or total > cap:
            break
    return total


def _absorb_tiny_groups(groups: list[list[dict]], limit: int) -> list[list[dict]]:
    """
    2~3글자짜리 조각이 혼자 남으면 옆 조각에 붙인다.
    ★ 글자 수는 '12자 내외'지 딱 맞춰야 하는 값이 아니다 (사용자 요청:
      "무조건 맞추게 하지마, 12자 내외인 거지").
      '같은 판에서 같이 수혜 받을 / 기업' 처럼 억지로 잘려 2글자만 남는 걸 막는다.
    단 구두점으로 끝난 진짜 한 문장('놉!', '오케이?')은 그대로 둔다.
    """
    if len(groups) < 2:
        return groups
    out = list(groups)
    i = 0
    while i < len(out):
        g = out[i]
        if _group_len(g) > 3 or g[-1]["word"][-1:] in ".?!…":
            i += 1
            continue
        prev = out[i - 1] if i else None
        nxt = out[i + 1] if i + 1 < len(out) else None
        # 붙일 수 있는 이웃 중 더 짧은 쪽으로 (구두점으로 끝난 앞 조각은 건드리지 않음)
        cand = []
        if prev is not None and not _ends_clause(prev[-1]["word"]) \
                and _group_len(prev) + 1 + _group_len(g) <= limit:
            cand.append((_group_len(prev), "prev"))
        if nxt is not None and not _ends_clause(g[-1]["word"]) \
                and _group_len(g) + 1 + _group_len(nxt) <= limit:
            cand.append((_group_len(nxt), "next"))
        if not cand:
            i += 1
            continue
        where = min(cand)[1]
        if where == "prev":
            out[i - 1] = prev + g
            del out[i]
        else:
            out[i + 1] = g + nxt
            del out[i]
    return out


def _rebalance_tail(groups: list[list[dict]], hard: int) -> list[list[dict]]:
    """
    마지막 조각이 "아니야", "1위야" 처럼 혼자 덩그러니 남으면,
    앞 조각에서 어절 몇 개를 넘겨 두 조각을 고르게 만든다.
      아무 종목이나 하는 게 / 아니야   →   아무 종목이나 / 하는 게 아니야
    """
    if len(groups) < 2:
        return groups
    prev, last = groups[-2], groups[-1]
    if _group_len(last) > 4 or len(prev) < 2:
        return groups
    if _ends_clause(prev[-1]["word"]):
        return groups                    # 앞 조각이 문장으로 끝났으면 꼬리는 새 문장이다
                                         # ('우리 반이야' + '오케이?' → 그대로 둔다)
                                         # 반대로 앞이 문장 중간이면 꼬리는 그 문장의 서술어라
                                         # 반드시 끌어온다 ('반도체는 어떻게' + '되냐?')
    best = None
    for k in range(1, len(prev)):
        new_prev, new_last = prev[:-k], prev[-k:] + last
        if _group_len(new_prev) < 3 or _group_len(new_last) > hard:
            break
        sc = _break_score(new_prev[-1]["word"], new_last[0]["word"])
        if _one_chunk(new_prev[-1]["word"], new_last[0]["word"].strip(",.?!"), sc):
            sc = -50                     # '매수 / 타점부터', '한국 / 회사는' 으로 옮겨 끊지 않게
        balance = -abs(_group_len(new_prev) - _group_len(new_last))
        if best is None or (sc, balance) > (best[2], best[3]):
            best = (new_prev, new_last, sc, balance)
    if best:
        groups[-2], groups[-1] = best[0], best[1]
    return groups


def limit_groups(groups: list[list[dict]], max_groups: int) -> list[list[dict]]:
    """
    조각 수를 max_groups 이하로 줄인다 (짧은 클립에서 자막이 깜빡이지 않게).
    글자 수가 고르게 나뉘도록 앞에서부터 묶는다. 순서·내용은 그대로 둔다.
    """
    if max_groups <= 0 or len(groups) <= max_groups:
        return groups
    total = sum(_group_len(g) for g in groups)
    target = total / max_groups
    out: list[list[dict]] = []
    cur: list[dict] = []
    for i, g in enumerate(groups):
        cur = cur + g
        left = len(groups) - i - 1          # 남은 조각 수
        need = max_groups - len(out) - 1    # 앞으로 더 만들어야 할 묶음 수
        if len(out) < max_groups - 1 and (_group_len(cur) >= target or left <= need):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out[:max_groups] if len(out) <= max_groups else out[:max_groups - 1] + [
        [w for g in out[max_groups - 1:] for w in g]]



# ── 자막 줄나눔: 전체 최적화(DP) 방식 ──────────────────────────────
# 기존 방식은 앞에서부터 한 조각씩 결정해서, 뒤를 못 보고 끊는 바람에
# '가격이 크게 / 올랐고 그래서' 처럼 절이 섞이거나 앞 조각이 짧아지는 일이 있었다.
# 새 방식은 클립 전체 단어열을 한 번에 보고, 기존 문법 점수(_break_score)를
# 그대로 쓰면서 길이 균형까지 합친 비용이 가장 낮은 끊기 조합을 고른다.
# 문법 규칙(숫자 안 쪼개기·관형형 뒤 금지·종결어미 등)은 전부 기존 점수에 들어 있다.
_DP_CONJUNCTIONS = {"그리고", "그래서", "하지만", "그런데", "그러나", "또한",
                    "한편", "즉", "따라서", "그러면", "특히", "결국", "근데"}


# 끊는 자리 비용값 — 손편집본 8편에 맞춤 (2026-12-24, scratchpad/c4633/tune.py)
_BRK = {"zero": 20.0, "adn": 4.0, "none": 2.2, "part": 1.0, "adn2": 0.0,
        "short0": 2.0, "short1": 0.7, "gen": 2.0, "adv": 3.0, "light": 4.0, "slack": 0.0,
        "over": 0.28, "under": 0.5, "piece": 1.0, "subj": 0.6, "vadn": 1.0, "obj": 1.2, "rel": 4.0, "relobj": 0.0, "newsubj": 3.0, "adv2": 2.0, "conj": -1.5}
# 뒤 서술어에 붙는 짧은 부사 — 뒤에서 끊으면 '콕 / 집어서', '가만 / 안 두겠다고' 처럼 갈라진다
_TIGHT_ADVERBS = {"콕", "딱", "싹", "꼭", "잘", "못", "안", "더", "덜", "다", "가만", "꽉", "쭉", "확", "쏙", "톡톡", "바로", "직접", "다시", "크게"}

# 한 글자 꾸미는 말 — 앞말과 한 덩어리 ('구글 웨이모한테 갈 / 무인 택시')
_SHORT_ADNOMINAL = {"갈", "줄", "할", "볼", "쓸", "올", "살", "탈", "될", "간", "온", "준", "산", "된"}


_HEAD_NOUNS = ("회사", "부품", "종목", "센서", "패턴", "관련주", "냄새", "포인트", "공장", "관절", "뉴스", "택시", "모양")


def _one_chunk(a: str, b: str, score: int) -> bool:
    """a 와 b 사이를 끊으면 안 되는 한 덩어리인가 (손편집본 8개에서 한 번도 안 끊은 짝)."""
    if a in ("매수", "매도") and b.startswith("타점"):
        return True
    if a == "이번" and re.match(r"(달|주|해)", b) or a == "싹" and b == "다":
        return True
    if a in ("한", "두", "세", "네", "몇") and re.match(r"(명|번|개|곳|달|주|대|배|종목)", b):
        return True
    if re.search(r"\d(시)$", a) and b.startswith("반") or re.search(r"(\d|한|두|세|몇)\s?(주|달|년|일)$", a) and re.match(r"(전|뒤|후)", b):
        return True
    if re.search(r"(고|혀|려|져|아|어)$", a) and re.match(r"있(는|던|을|고|지|어|다|잖|거)", b) and len(a) > 1:
        return True                      # '들고 / 있는', '갇혀 / 있던'
    if a == "한국" and b.startswith("시간") or a in ("삼각", "앤") or b == "앤":
        return True
    if re.search(r"^(수|몇|\d).*[십백천만]$", a) and re.match(r"(대|명|개|번|곳|배|채|건|척|마리)(나|를|가|의|씩|도|로|만|은|는|이나)?$", b):
        return True                      # '수만 / 대나'
    if a == "돈" and b.startswith("냄새") or a == "냄새" and re.match(r"(나는|진동하는)", b) or a == "바닥" and b.startswith("다지기"):
        return True
    return score <= 10 and len(a) >= 2 and b.startswith(_HEAD_NOUNS) and not _is_adnominal_word(a) \
        and not re.search(r"(을|를|은|는|이|가|에|의|로|랑|게|고|면|한|던|된|진)$", a)


_REL_ARG = re.compile(r"(을|를|까지|으로|로|에|에서|게|통째로|직접|같이|먼저|이미)$")


def _is_rel_verb(w: str) -> bool:
    """'만드는' '사둔' '넣는' '줄' 처럼 뒤 이름을 꾸미는 서술어인가 ('작은' 같은 형용사·조사 '-는' 은 제외)."""
    return w in _SHORT_ADNOMINAL or w in ("사둔", "쥔", "꺼낸", "만들", "손잡은") or \
        (len(w) >= 2 and _is_adnominal_word(w) and w not in ("작은", "큰", "많은", "같은", "좋은", "있는", "없는"))


def _dp_break_cost(words: list[dict], j: int, group_len: int) -> float:
    """words[j-1] 뒤에서 끊는 비용. 낮을수록 좋은 자리."""
    last, nxt = words[j - 1]["word"], words[j]["word"]
    prev = words[j - 2]["word"] if j >= 2 else ""
    score = _break_score(last, nxt, prev)
    if score < 0:
        cost = 100.0                     # 숫자 쪼개기 = 절대 금지
    elif score == 0:
        cost = _BRK["zero"]              # 이름+수치, 의존명사 앞 등
    elif score <= 5:
        cost = _BRK["adn"]               # 관형형·꾸미는 말 뒤
    elif score <= 10:
        cost = _BRK["none"]              # 문법 신호 없음
    elif score < 50:
        cost = _BRK["part"]              # 조사 뒤
    elif score < 60:
        cost = -0.4                      # 종결·절 꼬리
    elif score < 80:
        cost = -0.3                      # 연결어미 뒤
    else:
        cost = -3.8                      # 쉼표 뒤
    if nxt.strip(",.?!") in _DP_CONJUNCTIONS:
        cost -= 0.6                      # 접속부사 앞
    # '실적이 좋아'처럼 -아/-어로 끝나는 서술형도 문장 끝으로 본다.
    # (명사 '사과/효과'와 헷갈리지 않게 자주 쓰는 서술형만 목록으로 둔다)
    final_like = last.rstrip(",.?!").endswith(
        ("좋아", "싫어", "많아", "적어", "같아", "맞아", "달라", "비싸"))
    if (_is_final_ending(last) or final_like) and group_len >= 5:
        # 문장이 끝난 자리는 강하게 선호하되, '손해 봤잖아'처럼 어미처럼 생긴
        # 명사 뒤에서 억지로 끊지는 않게 서술형만 더 강하게 준다.
        strong = final_like or _is_verb_final_eo(last.rstrip(",.?!")) or last.endswith(
            ("잖아", "거야", "이야", "예요", "어요", "아요", "죠"))
        cost -= 6.0 if final_like else (4.0 if strong else 1.8)
    if _is_adnominal_word(last.rstrip(",.?!")):
        cost += _BRK["adn2"]             # '물린 / 사람들' 관형형 뒤
    core = last.rstrip(",.?!")
    if core == "봐봐" and group_len >= 4:
        cost -= 6.0                      # '차트 봐봐 / 지난달 천장이던'
    if core in ("아", "자") or core in ("첫째", "둘째", "셋째", "넷째", "다섯째") and \
            _group_len(words[j - 1:]) <= 16:      # 아/자 는 길이와 상관없이
        cost += 8.0                      # '아, 살걸', '셋째, 로봇 몸을 만드는 곳' 은 이어서
    if score < 80:
        if core.endswith("의") and len(core) > 1:
            cost += _BRK["gen"]          # '중국의 / 보복 카드'
        if core in _TIGHT_ADVERBS:
            cost += _BRK["adv"]
        if core.endswith(("기로", "게", "수", "다고", "라고", "자고")) and re.match(r"(한|할|하는|했|있|없|된|되)", nxt):
            cost += _BRK["light"]        # '넣기로 / 한', '쓸 수 / 있게'
        if score <= 10 and (re.fullmatch(r"\d{1,2}월", core) or
                            (j >= 2 and words[j - 2]["word"] == "진짜")):
            cost += 12.0                 # '10월 / 고점만', '진짜 돈 / 냄새 나는'
        nx = nxt.strip(",.?!")
        if re.search(r"(수|몇|[십백천만])$", core) and re.match(r"(대|명|개|번|곳|배|채|건|척|마리)(나|를|가|의|씩|도|이|로|만|은|는|이나)?$", nx) \
                and re.match(r"(수|몇|\d|[일이삼사오육칠팔구십])", core):
            cost += 12.0                 # '수만 / 대나' (C4645)
        if re.search(r"\d(%|퍼센트|배|만?원)$", core) and re.match(r"(넘게|이상|이하|가까이|정도|미만)", nx) \
                or re.search(r"(하루|이틀|사흘|나흘|며칠|\d(일|주|달|년))$", core) and re.match(r"(연속|동안|내내|만에|치[를가은는]?$)", nx):
            cost += 12.0                 # '50% / 넘게', '사흘 / 연속으로' (C4645)
        if core in ("이미", "먼저", "한꺼번에", "누가", "더") and score < 80:
            cost += _BRK["adv2"]         # '회사는 / 이미 고객으로', '로봇을 / 한꺼번에 부리는' — 뒷말에 붙는다 (C4646)
        if core == "잘" and prev == "더":
            cost += 3.0                  # '누가 더 잘 만드냐가'
        if core == "줄" and re.match(r"(원픽|히든)", nx):
            cost -= 6.0                  # '구독자들한테 줄 / 원픽이야' (매 영상 같은 말, 손편집은 늘 여기서 끊음)
        if re.search(r"(은|는|이|가)$", core) and len(core) > 1 and re.match(r"(없|있)", nx) and len(nx) <= 5:
            cost += 2.0                  # '기사님은 / 없지만'
        if _one_chunk(core, nx, score):
            cost += 12.0                 # '핵심 / 부품을', '매수 / 타점부터', '이번 / 달' — 한 덩어리인 말
        if (nx in _SHORT_ADNOMINAL or len(nx) == 2 and _is_adnominal_word(nx)) and not last.endswith((",", ".", "?", "!")):
            cost += _BRK["vadn"]         # '웨이모한테 / 갈 무인 택시', '돈 냄새 / 나는 포인트' — 짧은 꾸미는 말은 앞말에 붙는다
        if len(core) > 1 and (core.endswith(("을", "를")) and len(nx) <= 5 or
                              core.endswith("에") and len(nx) <= 3 and re.search(r"(서|고|면|아|어)$", nx)):
            cost += _BRK["obj"]          # '안전벨트를 / 확인하고'
        if re.search(r"(이|가|은|는|에서는|에서|랑|한테)$", core) and score >= 30:
            cost -= _BRK["subj"]         # 주어·자리말 뒤
        # '감속기를 만드는 / 한국피아이엠이랑' — 목적어+꾸미는 말은 붙이고 그 뒤에서 끊는다 (손편집본 8개 공통)
        if j >= 2 and group_len >= 5 and _is_rel_verb(core) and _REL_ARG.search(prev.rstrip(",.?!")):
            cost += _BRK["rel"] - _BRK["adn"] if 0 < score <= 5 else 0.0
        if _REL_ARG.search(core) and len(core) > 1 and _is_rel_verb(nxt.strip(",.?!")) and j + 1 < len(words):
            cost += _BRK["relobj"]
        # '저점은 올라오고 / 고점은 내려오면서' — 절이 끝나고 새 주어 앞
        if re.search(r"(고|면서|니깐|니까|는데|지만|다가)$", core) and re.search(r"[가-힣](은|는|이|가)$", nxt) \
                and not _is_adnominal_word(nxt) and group_len >= 6:
            cost -= _BRK["newsubj"]
        if core in ("한마디로", "그러니깐", "근데", "일단", "게다가"):
            cost += _BRK["conj"]
    if nxt.strip(",.?!") in ("오케이", "굿나잇", "가즈아", "콜") and j == len(words) - 1:
        cost -= 6.0                      # '직접 만들어보자 / 오케이?'
    if group_len < 7 and score < 80 and not final_like:
        # 너무 짧은 조각에서 약한 신호로 끊지 않기
        cost += (7 - group_len) * (_BRK["short0"] if score <= 10 else _BRK["short1"])
    return cost


def _piece_cost(words: list[dict], i: int, j: int, length: int, max_chars: int, tolerance: int) -> float:
    """words[i:j] 를 한 조각으로 쓰는 비용 (length = 글자 수)."""
    n, hard = len(words), max_chars + tolerance
    over = max(0.0, length - max_chars - _BRK["slack"])
    cost = over * over * _BRK["over"]                    # 목표보다 긴 쪽 벌점
    if length < max_chars:                       # 짧은 쪽은 약하게
        cost += ((max_chars - length) / max_chars) ** 2 * _BRK["under"]
    if length > hard + 2:
        cost += (length - (hard + 2)) * 3.0
    # 2~3글자 조각 방지. 단, 문장이 끝나고 나온 짧은 강조('놉')는 예외
    prev_strong = i > 0 and (
        words[i - 1]["word"][-1:] in ",.?!…" or
        _is_verb_final_eo(words[i - 1]["word"].rstrip(",.?!")))
    alone = j == i + 1 and words[i]["word"].rstrip(",.?!") in ("잠깐", "잠깐만", "자", "콜")      # 혼자 띄우는 말
    if length <= 3 and n > 1 and not prev_strong:
        cost += 0.4 if alone else 5.0
    elif length <= 5 and n > 1 and not prev_strong:
        cost += 0.4
    if j < n:
        cost += _dp_break_cost(words, j, length)
    cost += _BRK["piece"]                        # 조각 수 벌점(과분할 방지)
    # 글자에 비해 표시 시간이 너무 짧은 조각은 조금 피한다
    if "tl_start" in words[i] and "tl_end" in words[j - 1]:
        dur = (words[j - 1]["tl_end"] - words[i]["tl_start"]) / 1e6
        excess = length - dur * 11.0
        if excess > 0:
            cost += excess * 0.08
    return cost


def _dp_chunk_unit(words: list[dict], max_chars: int, tolerance: int) -> list[list[dict]]:
    """한 문장 단위 안에서 비용이 가장 낮은 끊기 조합을 고른다."""
    n = len(words)
    if n == 0:
        return []
    hard = max_chars + tolerance
    pref = [0] * (n + 1)
    for i, w in enumerate(words):
        pref[i + 1] = pref[i] + _wlen(w) + (1 if i else 0)

    def glen(i: int, j: int) -> int:
        return pref[j] - pref[i] - (1 if i else 0)

    INF = float("inf")
    dp = [INF] * (n + 1)
    nxt = [n] * (n + 1)
    dp[n] = 0.0
    for i in range(n - 1, -1, -1):
        for j in range(i + 1, n + 1):
            length = glen(i, j)
            if length > hard + 8 and j > i + 1:
                break
            if dp[j] == INF:
                continue
            cost = _piece_cost(words, i, j, length, max_chars, tolerance)
            if cost + dp[j] < dp[i] - 1e-9:
                dp[i] = cost + dp[j]
                nxt[i] = j
    out, i = [], 0
    while i < n:
        j = nxt[i]
        out.append(words[i:j])
        i = j
    return out


def chunk_words_korean(words: list[dict], max_chars: int, tolerance: int = 3,
                       gap_break_us: int = SUB_PAUSE_BREAK_US) -> list[list[dict]]:
    """
    연속된 단어열을 한국어 자막 조각으로 분할 (전체 최적화 방식).

    - 구두점·긴 쉼·같은 말 반복 자리에서는 반드시 끊는다.
    - 그 외에는 클립 전체를 보고 문법 점수(_break_score)와 길이 균형을
      합친 비용이 가장 낮은 조합을 고른다. (기존 탐욕 방식의
      '가격이 크게 / 올랐고 그래서' 같은 절 섞임을 막기 위함)
    - 문제가 생기면 기존 방식(_chunk_words_korean_greedy)으로 폴백한다.
    """
    try:
        prepared = format_money_tokens(
            merge_number_tokens(split_inner_commas(words)))
        if not prepared:
            return []
        units: list[list[dict]] = []
        cur: list[dict] = []
        for wi, wd in enumerate(prepared):
            if cur and "tl_start" in wd and "tl_end" in cur[-1] and \
                    wd["tl_start"] - cur[-1]["tl_end"] >= gap_break_us and not \
                    _one_chunk(cur[-1]["word"].strip(",.?!"), wd["word"].strip(",.?!"), 10):
                units.append(cur)
                cur = []
            cur.append(wd)
            nxt_word = prepared[wi + 1]["word"] if wi + 1 < len(prepared) else ""
            if not nxt_word:
                break
            if wd["word"][-1:] in ".?!…":
                units.append(cur)
                cur = []
            elif _same_word(wd["word"], nxt_word):
                units.append(cur)
                cur = []
        if cur:
            units.append(cur)
        groups: list[list[dict]] = []
        for unit in units:
            groups.extend(_dp_chunk_unit(unit, max_chars, tolerance))
        if not groups:
            raise ValueError("empty groups")
        return _absorb_tiny_groups(
            _rebalance_tail(groups, max_chars + tolerance + 2),
            max_chars + tolerance + 3)
    except Exception:
        return _chunk_words_korean_greedy(words, max_chars, tolerance,
                                          gap_break_us)


def _chunk_words_korean_greedy(words: list[dict], max_chars: int, tolerance: int = 3,
                       gap_break_us: int = SUB_PAUSE_BREAK_US) -> list[list[dict]]:
    """
    연속된 단어열을 한국어 자막 조각으로 분할.
    - ★ 글자 수만 보고 자르지 않고, 한국어 연결어미·종결어미·조사를 찾아
      '의미 덩어리가 안 깨지는 자리'에서 끊는다.
      예) '확대하면 신나는 불장인데' 를 한 조각으로 유지하고
          '불장인데 축소하면' 처럼 두 절이 섞이지 않게 한다.
    - 문장부호(. ? !)가 나오면 길이와 무관하게 즉시 끊는다.
    - 목표 길이 max_chars 근처에서 어미가 나오면 거기서 끊고,
      최대 max_chars+5자(완성본 최대 14자 수준)를 넘으면 그 안에서
      가장 점수 높은 자리를 찾아 끊는다.
    - 단어 사이 시간 간격이 gap_break_us 이상이면(말 사이 쉼) 무조건 끊음
    - 너무 짧은 꼬리 조각은 직전 조각에 합침 (문장부호로 끝난 경우는 유지)
    """
    words = format_money_tokens(merge_number_tokens(split_inner_commas(words)))
    hard = max_chars + tolerance         # 기본 상한
    soft_min = max(4, max_chars - 2)     # 이 길이부터 어미에서 끊을 수 있음
    groups: list[list[dict]] = []
    cur: list[dict] = []

    for wi, wd in enumerate(words):
        nxt = words[wi + 1]["word"] if wi + 1 < len(words) else ""
        prev_word = words[wi - 1]["word"] if wi else ""
        # 말 사이 쉼이 길면 먼저 끊기
        if cur and "tl_start" in wd and "tl_end" in cur[-1]:
            if wd["tl_start"] - cur[-1]["tl_end"] >= gap_break_us:
                groups.append(cur)
                cur = []

        sc = _break_score(wd["word"], nxt, prev_word)
        # 어미로 끝나는 어절이면 상한을 조금 넘겨도 붙인다
        # ('확대하면 신나는 / 불장인데' 로 절이 잘리는 것을 막기 위함)
        allow = hard + 2 if sc >= 50 else hard
        if cur and _group_len(cur + [wd]) > allow:
            i = _best_break_index(cur, soft_min, wd["word"], prefer_early=sc >= 80)
            groups.append(cur[:i + 1])
            cur = cur[i + 1:]

        cur.append(wd)
        cl = _group_len(cur)

        # 바로 다음 말이 쉼표로 끝나고 같이 담을 자리가 있으면 끊지 않고 붙인다
        # ("오늘 그 답 주려고 / 왔어, 물타도" → "오늘 그 답 주려고 왔어, / 물타도")
        nxt_sc = _break_score(nxt) if nxt else 0
        if sc < 100 and 80 <= nxt_sc < 100 and \
                _group_len(cur + [{"word": nxt}]) <= hard + 2:
            continue                    # 다음이 쉼표 → 같이 담는다 (문장 끝은 제외)

        if sc >= 100:                                   # 문장 끝(구두점) → 무조건
            groups.append(cur); cur = []
        elif nxt and _same_word(wd["word"], nxt):
            groups.append(cur); cur = []                # 같은 말이 바로 반복되면 그 사이에서
                                                        # 끊는다: "우리들 우리들 친구들" →
                                                        # "우리들" / "우리들 친구들"
        elif cl >= 5 and nxt and _is_final_ending(wd["word"]):
            groups.append(cur); cur = []                # 종결어미로 문장이 끝나고 뒤에 말이
                                                        # 더 있으면 → 문장 단위로 먼저 끊는다
                                                        # ("골드만삭스야" 뒤 "다들…" 을 분리)
        elif cl >= 5 and 50 <= sc < 80 and nxt_sc >= 100:
            groups.append(cur); cur = []                # 어미로 끝났는데 다음이 한 문장 → 먼저 끊기
        elif cl >= 5 and sc >= 50 and _is_clause_tail(wd["word"], prev_word):
            groups.append(cur); cur = []                # "~할 때" 뒤 → 절이 끝나는 자리
        elif cl >= 5 and sc >= 80 and cl + 1 + _rest_len(words, wi + 1) > allow:
            groups.append(cur); cur = []                # 쉼표 (남은 문장이 다 안 들어갈 때만)
        elif cl >= soft_min and 50 <= sc < 80:          # 어미 → 목표 길이 근처에서
            groups.append(cur); cur = []
        elif cl >= max(5, soft_min - 2) and 30 <= sc < 50 and nxt \
                and cl + 1 + _wlen(words[wi + 1]) > max_chars \
                and cl + 1 + _rest_len(words, wi + 1) > allow \
                and not _good_break_ahead(words, wi + 1, hard + 2 - cl - 1):
            groups.append(cur); cur = []                # 다음 말까지 넣으면 목표를 넘길 때
                                                        # (남은 문장이 통째로 들어가면 그냥 붙인다)
        elif cl >= 6 and sc >= 30 and _ends_adnominal(nxt) \
                and max_chars < cl + 1 + _rest_len(words, wi + 1) \
                and _rest_len(words, wi + 1) <= hard:
            groups.append(cur); cur = []                # "5분 주사로 / 바꿔주는 기술이야"
                                                        # (남은 문장이 딱 한 줄일 때만)
        elif cl >= max_chars and sc >= 30:              # 조사 등 무난한 자리에서만
            groups.append(cur); cur = []
        # 끊기 나쁜 자리(관형형·꾸미는 말·의존명사 앞)면 상한까지 더 붙였다가
        # 위의 _best_break_index 로 되돌아가 좋은 자리에서 끊는다

    if cur:
        cl = _group_len(cur)
        if groups and cl <= tolerance + 2 and not _ends_clause(groups[-1][-1]["word"]):
            prev = groups[-1]
            # 시간 간격이 크지 않을 때만 꼬리 합침
            close = "tl_start" not in cur[0] or (cur[0]["tl_start"] - prev[-1].get("tl_end", cur[0]["tl_start"]) < gap_break_us)
            # 짧은 꼬리("아니야", "1위야")가 혼자 남지 않도록 상한을 조금 넘겨도 합친다
            if _group_len(prev) + 1 + cl <= hard + 2 and close:
                groups[-1] = prev + cur
                cur = []
        if cur:
            groups.append(cur)
    return _absorb_tiny_groups(_rebalance_tail(groups, hard + 2), hard + 3)


def fit_chunk_durations(chunks: list[dict], clip_start: int, clip_end: int) -> list[dict]:
    """
    한 영상 클립 안에서 자막 조각들의 표시 시간을 다시 나눈다.

    Whisper 가 준 단어 시각은 클립 앞쪽에서 자주 뭉쳐서, 글자가 많은 조각이
    0.3초만 스쳐 지나가는 일이 생긴다.
      실측(C4001): 4.63초 클립인데 '놓친 사람 스톱!'(7자)이 0.30초 = 23자/초.
      손편집본의 최대는 11.1자/초 — 사람이 낼 수 있는 한계다.

    그래서 조각마다 '최소한 이만큼은 떠 있어야 읽힌다'(글자 수 ÷ READ_CHARS_PER_SEC)를
    보장하고, 남는 시간은 원래 시각에서 여유가 있던 조각에 비례해 돌려준다.
    → 말한 순서·시각은 최대한 지키면서 눈에 띄는 '깜빡 자막'만 없어진다.
    """
    n = len(chunks)
    if n <= 1:
        return chunks
    span = clip_end - clip_start
    if span <= 0:
        return chunks
    need = [max(MIN_SHOW_US, int(len(re.sub(r"\s", "", c["text"])) * 1_000_000 / READ_CHARS_PER_SEC))
            for c in chunks]
    cur = [c["end_us"] - c["start_us"] for c in chunks]
    if all(d >= nd for d, nd in zip(cur, need)):
        return chunks                       # 이미 다 충분히 떠 있다

    total_need = sum(need)
    if total_need >= span:
        # 클립 자체가 짧다 → 글자 수 비례로 공평하게 나눈다
        durs = [span * nd / total_need for nd in need]
    else:
        extra = span - total_need
        slack = [max(0, d - nd) for d, nd in zip(cur, need)]
        tot = sum(slack)
        durs = [nd + (extra * sl / tot if tot else extra / n)
                for nd, sl in zip(need, slack)]

    t = clip_start
    for i, c in enumerate(chunks):
        c["start_us"] = t
        t = clip_end if i == n - 1 else min(snap_us_to_frame(int(t + durs[i])), clip_end)
        c["end_us"] = max(t, c["start_us"] + FRAME_US)
        t = c["end_us"]
    chunks[-1]["end_us"] = clip_end
    return chunks


def _last_complete_takes(spoken, script_tokens, sent_of, aligned, aligned_word, aligned_idx,
                         script_original, match_score):
    """
    문장마다 '끝까지 말한' 테이크 중 마지막 것을 쓴다 (사용자 제안 2026-12-18:
    "같은 문장 얘기할 때 먼저 끝까지 얘기하는지 들어서, 끝까지 얘기한 것 중 마지막 걸로").
    끝까지 = 대본 문장 첫 단어(못 알아들었으면 두 번째)부터 마지막 단어까지 순서대로,
             틀림(잘못 들음·군말·빠뜨림)은 문장 3단어당 1개까지, 5단어 이상이면 끝 1단어 빠져도 됨, 한 덩어리로 말한 것.
             끝까지 말한 게 하나도 없으면 70% 이상 말한 것 중 마지막 (사용자 2026-12-21 '뒷테이크가 와야 해':
             인식이 몇 단어 틀리면 '끝까지'로 못 보고 처음 고른 앞 테이크가 남던 것. C4552 인식 오류 10~20% 흉내 시험에서
             섞인 엔지 10.5→5.0초(10%), 16.8→7.4초(15%), 오류 0% 는 그대로)
    찾는 범위 = 앞 문장으로 (새로) 고른 말 뒤 ~ 다음다음 문장으로 고른 말까지. 단 다음 문장의 마지막 완성 테이크보다
             앞에서 시작한 것만 (사용자 2026-12-21 "엔지컷이랑 오케이컷 섞여": 두 문장을 같이 다시 찍으면 뒤 문장으로
             고른 말이 앞 문장 찾는 범위를 막아 앞 문장만 옛 테이크에 남던 것). 끝까지 말한 게 없으면 원래 고른 그대로.
    실측(C4552 프로그램 원본 194클립 vs 손편집본 2종): 완성본 살린 비율 87→90~91%, 더 넣은 NG 10.6→7.8초.
    """
    n = len(spoken)
    sents = {}
    for j, s in enumerate(sent_of):
        sents.setdefault(s, []).append(j)
    chosen = {}
    for i in range(n):
        if aligned[i]:
            chosen.setdefault(sent_of[aligned_idx[i]], []).append(i)
    order = sorted(chosen)

    def renditions(sid, lo, hi, relax=False):
        """sid 문장을 끝까지 말한 테이크들 [(시작, 짝 목록, 틀림)] (같은 클립 안 늦은 시작은 틀림이 적을 때만)"""
        sj = [j for j in sents[sid] if MARK_WORD not in script_original[j]] or sents[sid]
        B = len(sj)
        out = []
        if B < 2:
            return out, sj
        for p in range(lo, hi):
            first_ok = match_score(spoken[p][0], script_tokens[sj[0]]) > 0
            if not (first_ok or (B > 2 and match_score(spoken[p][0], script_tokens[sj[1]]) > 0
                                 and not (p > lo and match_score(spoken[p - 1][0], script_tokens[sj[0]]) > 0))):
                continue
            x, y = p, 0 if first_ok else 1
            pairs, miss, extra = [], y, 0
            while y < B and x < hi:
                if x + 1 < hi and match_score(spoken[x][0], script_tokens[sj[y]]) < 2 and \
                        match_score(spoken[x + 1][0], script_tokens[sj[y]]) == 2:
                    extra += 1; x += 1
                elif match_score(spoken[x][0], script_tokens[sj[y]]) > 0:
                    pairs.append((x, sj[y])); x += 1; y += 1
                elif y + 1 < B and x + 1 < hi and match_score(spoken[x + 1][0], script_tokens[sj[y + 1]]) > 0:
                    miss += 1; x += 1; y += 1
                elif x + 1 < hi and match_score(spoken[x + 1][0], script_tokens[sj[y]]) > 0:
                    extra += 1; x += 1
                elif y + 1 < B and match_score(spoken[x][0], script_tokens[sj[y + 1]]) > 0:
                    miss += 1; y += 1
                else:
                    break
                if miss + extra > max(1, B // 3):
                    break
            if (y >= B or (B >= 5 and y >= B - 1) or (relax and y >= max(3, int(B * 0.7 + 0.999)))) \
                    and miss + extra <= max(1, B // 3) and pairs and \
                    spoken[pairs[-1][0]][3] - spoken[pairs[0][0]][2] < 1.5 + 0.7 * B:
                e = miss + extra
                if out and spoken[p][1] == spoken[out[-1][1][0][0]][1]:
                    if e < out[-1][2]:
                        out[-1] = (p, pairs, e)
                    continue
                out.append((p, pairs, e))
        return out, sj

    prev_end = 0
    for k, sid in enumerate(order):
        lo = prev_end
        # 찾는 범위: 다음다음 문장으로 고른 말까지 (두 문장을 같이 다시 찍은 경우도 뒤 테이크를 보게)
        hi = max(chosen[order[k + 2]]) + 1 if k + 2 < len(order) else n
        hi = max(hi, lo + 1)
        cands, sj = renditions(sid, lo, hi)
        if not cands:
            cands, sj = renditions(sid, lo, hi, relax=True)      # 끝까지 말한 게 없으면 거의 다(70%) 말한 것 중 마지막
        if k + 1 < len(order) and cands:
            nxt, _ = renditions(order[k + 1], lo, hi)
            if nxt:
                limit = nxt[-1][0]            # 다음 문장의 마지막 완성 테이크보다 앞에서 시작한 것만
                cands = [c for c in cands if c[0] < limit] or cands[:1]
        best = cands[-1][1] if cands else None
        if not best:
            prev_end = max([lo] + [i + 1 for i in chosen[sid] if i >= lo])
            continue
        # 빼고 센 찾기 표시 안 말도, 그 테이크 안 제자리에서 들렸으면 같이 짝짓는다
        # (안 그러면 '!삼성전자!가 실적을…' 의 '삼성전자가' 가 짝 없는 말이 돼 자막에서 빠졌다 — 2026-12-21 점검)
        if len(sj) < len(sents[sid]):
            got = dict((j, i) for i, j in best)
            used = {i for i, _ in best}
            for j in sents[sid]:
                if j in got:
                    continue
                prv = max((got[jj] for jj in got if jj < j), default=None)
                nxt = min((got[jj] for jj in got if jj > j), default=None)
                a0 = prv + 1 if prv is not None else max(lo, (nxt or 0) - 3)
                a1 = nxt if nxt is not None else min(hi, (prv or 0) + 4)
                for x in range(a0, a1):
                    if x not in used and match_score(spoken[x][0], script_tokens[j]) > 0:
                        got[j] = x; used.add(x); break
            best = sorted(((i, j) for j, i in got.items()), key=lambda t: t[0])
        for i in chosen[sid]:
            aligned[i] = False; aligned_word[i] = ""; aligned_idx[i] = -1
        for i, j in best:
            aligned[i] = True; aligned_word[i] = script_original[j]; aligned_idx[i] = j
        chosen[sid] = [i for i, _ in best]
        prev_end = max(i for i, _ in best) + 1


# ══════════════════════════════════════════════════════════
# 대본 구절마다 '한 테이크를 통째로' 고르기
# ══════════════════════════════════════════════════════════
_LETTER_KO = {"a": "에이", "b": "비", "c": "씨", "d": "디", "e": "이", "f": "에프", "g": "지", "h": "에이치",
              "i": "아이", "j": "제이", "k": "케이", "l": "엘", "m": "엠", "n": "엔", "o": "오", "p": "피",
              "q": "큐", "r": "알", "s": "에스", "t": "티", "u": "유", "v": "브이", "w": "더블유", "x": "엑스",
              "y": "와이", "z": "지"}


def _read_number(n: int) -> str:
    """12 → 십이, 45000 → 사만오천 (소리로 비교하려고)."""
    if n == 0:
        return "영"
    dg, small, big = "일이삼사오육칠팔구", ["", "십", "백", "천"], ["", "만", "억", "조"]
    out, k = "", 0
    while n > 0 and k < 4:
        part, s = n % 10000, ""
        for p in range(4):
            d = part // 10 ** p % 10
            if d:
                s = ("" if d == 1 and p else dg[d - 1]) + small[p] + s
        if part:
            out = ("" if s == "일" and k == 1 else s) + big[k] + out
        n //= 10000
        k += 1
    return out


def _read_native(n: int) -> str:
    """2 → 두, 12 → 열두 (0·20 넘는 수는 한자 읽기 그대로)."""
    if not 0 < n < 21:
        return _read_number(n)
    one = ["", "한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉"]
    return "스무" if n == 20 else ("열" if n >= 10 else "") + one[n % 10]


def _sound_syllables(word: str) -> str:
    """낱말을 소리 나는 한글 음절로 ('45,000원'·'4만5천원' → 사만오천원, 'DL이앤씨'·'DLENC' → 디엘이엔씨)."""
    if re.search(r"[a-z]{5}", word):          # 소문자 영어 낱말('karang은')은 글자 이름으로 읽으면 엉뚱하게 길어진다
        word = re.sub(r"[A-Za-z]{5,}", "", word)
    w = re.sub(r"(?<=\d),(?=\d)", "", word.lower())
    w = w.replace("%", "퍼센트")
    # 세는 말 앞 작은 수는 우리말로 읽는다 (대본 '두 번' ↔ 인식 '2번')
    w = re.sub(r"(?<![\d.])(\d{1,2})(?=개|번|명|시|살|달|가지|곳|마리|배)", lambda m: _read_native(int(m.group(1))), w)
    w = re.sub(r"(\d+)\.(\d+)", lambda m: _read_number(int(m.group(1))) + "점" +
               "".join(_read_number(int(c)) for c in m.group(2)), w)
    w = re.sub(r"\d+", lambda m: _read_number(int(m.group(0)[:16])), w)
    w = re.sub(r"[a-z]", lambda m: _LETTER_KO[m.group(0)], w)
    return re.sub(r"[^가-힣]", "", w)


_VOWEL_NEAR = {frozenset(p) for p in ((1, 5), (3, 7), (0, 4), (4, 8), (8, 13), (18, 20), (18, 13), (10, 11),
                                      (10, 15), (11, 15), (19, 20), (2, 6), (6, 12), (1, 3), (5, 7), (16, 20))}


def _syl_cost(a: str, b: str) -> float:
    """두 음절의 소리 차이 0(같음)~1(전혀 다름)."""
    if a == b:
        return 0.0
    x, y = ord(a) - 0xAC00, ord(b) - 0xAC00
    v1, v2 = x // 28 % 21, y // 28 % 21
    c = 0.0 if x // 588 == y // 588 else 0.4
    c += 0.0 if v1 == v2 else (0.12 if frozenset((v1, v2)) in _VOWEL_NEAR else 0.4)
    return c + (0.0 if x % 28 == y % 28 else 0.2)


def _has_particle(word: str) -> bool:
    """'두산에너빌리티야'·'태광에' 처럼 조사·어미가 붙었나 (붙었으면 문장 속에서 말하는 이름, 안 붙었으면 끼워 넣은 검색어일 수 있음)."""
    w = re.sub(r"[^가-힣A-Za-z0-9]", "", word)
    return any(w.endswith(p) and len(w) > len(p) + 1 for p in _MARK_PARTICLES)


QUIET_DB = 12.0          # 무음 기준보다 이만큼 더 작은 소리까지 '작게 말한 말' 후보로 본다
QUIET_MIN = 0.35         # 이보다 짧은 작은 소리는 안 본다 (숨·잔향)


def quiet_speech(keep_ranges, softer_ranges) -> list[tuple[float, float]]:
    """
    무음 컷이 버린 '작게 말한' 조각들. softer_ranges = 기준을 QUIET_DB 낮춰 다시 자른 클립.
    (C4624: '눈치챈 외국인이랑 기관은 | 어제부터 동시에 담기 시작한 거지' 뒷부분을 작게 말해 -30dB 기준에 통째로 잘림.)
    소리 기준 자체를 낮추면 숨소리·잡음이 다 들어오므로(예전에 되돌린 것) 후보로만 두고, 대본 문장 안의 말일 때만 쓴다.
    """
    out = []
    for a, b, *_ in softer_ranges:
        x = a
        for c, d, *_ in [k for k in keep_ranges if k[1] > a and k[0] < b]:
            if c - x >= QUIET_MIN:
                out.append((x, c))
            x = max(x, d)
        if b - x >= QUIET_MIN:
            out.append((x, b))
    return [(snap_to_frame(a), snap_to_frame(b)) for a, b in out]


def with_quiet(keep_ranges, quiet) -> list[tuple[float, float, int, int]]:
    """작게 말한 조각을 끼워 넣은 클립 목록 (타임라인 시각 다시 계산)."""
    out, cur = [], 0
    for a, b in sorted([(k[0], k[1]) for k in keep_ranges] + list(quiet)):
        if out and a < out[-1][1]:
            a = out[-1][1]
        if b - a < 0.05:
            continue
        d = sec_to_us(b) - sec_to_us(a)
        out.append((a, b, cur, cur + d)); cur += d
    return out


def split_slow_clips(keep_ranges, segments, spans, audio):
    """
    고른 구절인데 말한 시간에 비해 글자가 적은 클립을, 안에서 소리가 푹 꺼지는 데(0.04초 이상)서 나눈다.
    쉬지 않고 바로 다시 말하면 무음 컷(0.2초)이 못 나눠서 앞 엔지가 붙어 남는다 (C4645: '운전자가 | 운전자가 없는 차는').
    나누기만 하고 버리지는 않는다 — 버릴지는 relisten_heads 가 다시 듣고 정한다.
    반환: (새 클립, 새 받아쓰기, 나눈 수)
    """
    import numpy as np
    slow = set()
    for t0, t1, _u in spans:
        for i, k in enumerate(keep_ranges):
            if k[1] > t0 + 0.02 and k[0] < t1 - 0.02 and k[1] - k[0] >= 1.4:
                n = sum(len(_sound_syllables(w["word"])) for w in (segments[i].get("heard") or segments[i].get("words") or []))
                ws = segments[i].get("heard") or segments[i].get("words") or []
                lead = min((w["start"] for w in ws), default=k[0]) - k[0]      # 말이 안 적힌 앞소리 (C4646 'LG 로봇의 손이랑' 앞 0.6초)
                if n < 5.4 * (k[1] - k[0]) or lead >= 0.4:
                    slow.add(i)
    rs, ss, made = [], [], 0
    for i, (k, sg) in enumerate(zip(keep_ranges, segments)):
        cuts = []
        if i in slow:
            step = int(0.02 * WHISPER_SR)
            x = audio[int(k[0] * WHISPER_SR):int(k[1] * WHISPER_SR)]
            fr = x[:len(x) // step * step].reshape(-1, step)
            db = 10 * np.log10(np.maximum((fr * fr).mean(axis=1), 1e-10))
            low = db < float(np.percentile(db, 75)) - 18.0
            j = 0
            while j < len(low):
                e = j
                while e < len(low) and low[e]:
                    e += 1
                if e - j >= 2 and j * 0.02 >= 0.3 and (len(low) - e) * 0.02 >= 0.5 and (not cuts or (j + e) * 0.01 + k[0] - cuts[-1] >= 0.3):
                    cuts.append(k[0] + (j + e) * 0.01)
                j = max(e, j + 1)
        edges = [k[0]] + cuts[:4] + [k[1]]
        made += len(edges) - 2
        for a, b in zip(edges, edges[1:]):
            part = dict(sg, start=a, end=b, **({"split_of": i} if cuts else {}))
            for key in ("words", "heard"):
                if sg.get(key) is not None:
                    part[key] = [w for w in sg[key] if a <= (w["start"] + w["end"]) / 2 < b or (b == k[1] and (w["start"] + w["end"]) / 2 >= b)
                                 or (a == k[0] and (w["start"] + w["end"]) / 2 < a)]
            part["text"] = " ".join(w["word"] for w in part.get("words") or [])
            rs.append((a, b)); ss.append(part)
    return with_quiet(rs, []) if made else keep_ranges, ss if made else segments, made


def rejoin_splits(keep_ranges, segments, listen):
    """
    split_slow_clips 가 나눴는데 '앞쪽 엔지 | 뒤쪽 오케이' 로 갈리지 않은 클립은 원래대로 붙인다.
    (C4623: '바로 DL이앤씨야' 가 갈라진 채로, 뒤 조각이 다음 문장의 앞 엔지로 표시돼 끝이 잘림) — 표시가 있던 것은 통째로 다시 듣는다.
    """
    parts: dict[int, list[int]] = {}
    for i, sg in enumerate(segments):
        if "split_of" in sg:
            parts.setdefault(sg["split_of"], []).append(i)
    rs, ss = [], []
    whole = {}
    for g in parts.values():
        ng = [bool(segments[i].get("ng_head")) for i in g]
        if not any(x and not y for x, y in zip(ng, ng[1:])):
            whole[g[0]] = (g, any(ng))
    skip = {i for g, _x in whole.values() for i in g[1:]}
    for i, (k, sg) in enumerate(zip(keep_ranges, segments)):
        if i in skip:
            continue
        if i not in whole:
            rs.append((k[0], k[1])); ss.append(sg)
            continue
        g, marked = whole[i]
        ke = keep_ranges[g[-1]][1]
        one = dict(sg, end=ke)
        for key in ("words", "heard"):
            if any(segments[x].get(key) is not None for x in g):
                one[key] = [w for x in g for w in segments[x].get(key) or []]
        if marked:
            one["heard"] = [{**w, "start": min(max(w["start"], k[0]), ke), "end": min(max(w["end"], k[0]), ke)} for w in listen(g)]
        one["text"] = " ".join(w["word"] for w in one.get("words") or [])
        rs.append((k[0], ke)); ss.append(one)
    return with_quiet(rs, []), ss


def find_lost_tails(keep_ranges, lost, audio, total: float) -> list[tuple[float, float, str]]:
    """
    구절의 마지막 낱말을 못 찾았으면, 고른 클립 바로 뒤 무음 속(1.2초까지)을 다시 들어 그 낱말을 찾는다.
    (C4645: '챙겨가자, | 콜?' 의 '콜?' 을 0.2초쯤 작게 말해 무음 컷이 버림)
    lost: [(구절 끝 시각, 못 찾은 끝 낱말들)] → [(시작, 끝, 낱말)]
    """
    out = []
    for t1, tail in lost:
        i = max((i for i, k in enumerate(keep_ranges) if k[0] <= t1 + 0.02), default=None)
        if i is None:
            continue
        ke = keep_ranges[i][1]
        lim = min(keep_ranges[i + 1][0] - 0.02 if i + 1 < len(keep_ranges) else total, ke + 1.2)
        if lim - ke < 0.2:
            continue
        a = max(keep_ranges[i][0], ke - 1.6)
        for w in _transcribe_array(audio[int(a * WHISPER_SR):int(lim * WHISPER_SR)], a, "", no_repeat=0):
            s = _sound_syllables(w["word"])
            hit = next((x for x in tail if x["syl"] and len(x["syl"]) == len(s) and
                        sum(_syl_cost(p, q) for p, q in zip(x["syl"], s)) <= 0.3 * len(s)), None)
            if hit and w["end"] > ke + 0.1:
                out.append((max(w["start"], ke), min(w["end"] + 0.05, lim), w["word"]))
    return out


def relisten_heads(keep_ranges, segments, spans, listen, cancelled=lambda: False) -> int:
    """
    고른 구절마다 맨 앞 클립을 하나씩 빼고 다시 들어 본다. 그래도 구절이 처음부터 끝까지 다 들리면 그 앞 클립은 엔지다
    → 받아쓰기 낱말을 새로 들은 것으로 바꾼다 (그다음 pick_sentence_takes 를 한 번 더 돌리면 저절로 빠진다).
    Whisper 는 바로 다시 말한 앞부분을 안 적거나 시각을 앞당겨 적어서, 받아쓴 글자만으로는 못 가린다
    (C4624: '일단 삼성은 … 첫 로 | 일단 삼성은', '그러니까 로봇 | 그러니까 로봇 싸움은').
    listen(클립 번호들) → 낱말 목록. 반환: 앞 엔지를 찾은 구절 수
    """
    def miss(u, ws):
        """구절을 이 말 안에서 찾을 때 모자란 정도 (앞뒤에 다른 말이 있는 건 괜찮음)."""
        heard = "".join(_sound_syllables(w["word"]) for w in ws)
        row = [0.0] * (len(heard) + 1)
        for w in u["words"]:
            for ch in w["syl"]:
                d = OPT_MISS if w["opt"] else 1.0
                cur, ins = [row[0] + d], 1e9
                for j, y in enumerate(heard, 1):
                    # 문장 중간을 두 번 말해 끼어든 말은 길어도 앞이 엔지인지와 상관없다 → 한 번만 벌점
                    #   (C4645 '앞으로 | 앞으로 현대차 … 핵심 종목만 추려서 | 핵심 종목만 추려서' 에서 벌점이 쌓여 앞 엔지를 못 뗌)
                    ins = min(cur[j - 1] + 0.9, ins)
                    cur.append(min(row[j - 1] + _syl_cost(ch, y), row[j] + d, ins))
                row = cur
        return min(row), len(heard)
    found = 0
    for t0, t1, u in spans:
        if cancelled():
            break
        g = [i for i, k in enumerate(keep_ranges) if k[1] > t0 + 0.02 and k[0] < t1 - 0.02]
        if len(g) < 2 or sum(len(w["syl"]) for w in u["words"]) < 5:
            continue
        heard0 = [w for i in g for w in (segments[i].get("heard") or segments[i].get("words") or [])]
        base, _n = miss(u, heard0)
        cut, best, richer = 0, None, None
        plain = "".join(w["syl"] for w in u["words"] if not w["opt"])
        head = {"words": [{"syl": plain[:5], "opt": False}]}
        for k in range(1, len(g)):
            ws = listen(g[k:])
            m, n = miss(u, ws)
            sec = sum(keep_ranges[i][1] - keep_ranges[i][0] for i in g[k:])
            # 첫머리가 그대로 들려야 한다 ('33,000원 | 천장만 뚫어주면' 에서 앞 숫자를 엔지로 보지 않게)
            if m > base + 1.1 or miss(head, ws)[0] > 0.35 * sum(len(w["syl"]) for w in head["words"]) or n > 10.5 * sec + 2:         # 말이 모자라거나, 그 시간에 할 수 없는 양이면(지어낸 말) 그만
                break
            cut, best = k, ws
        if not cut:
            # 문장 중간에서 다시 말한 걸 한 번만 적어 둔 곳 ('올해 1월 고점 | 올해 1월 고점 5만원까지'):
            # 길게(0.5초) 쉰 데마다 뒷부분만 다시 들어, 글자가 더 나오면 그걸로 바꾼다 (뒤에서부터 3곳까지)
            rests = [k for k in range(1, len(g)) if keep_ranges[g[k]][0] - keep_ranges[g[k - 1]][1] >= 0.5]
            for p in rests[::-1][:3]:
                ws = listen(g[p:])
                n = sum(len(_sound_syllables(w["word"])) for w in ws)
                had = sum(len(_sound_syllables(w["word"])) for i in g[p:]
                          for w in (segments[i].get("heard") or segments[i].get("words") or []))
                if had + 4 <= n <= 10.5 * sum(keep_ranges[i][1] - keep_ranges[i][0] for i in g[p:]) + 2:
                    richer = (p, ws)
                    break
        if not cut and richer is None:
            continue
        found += 1
        if cut and best:                    # 다시 들은 것이 끝말을 빠뜨렸으면 처음 들은 끝말을 붙인다 ('운전자가 없는 [차는]')
            e = best[-1]["end"]
            more = [w for w in heard0 if (w["start"] + w["end"]) / 2 > e and w["start"] >= e - 0.2]
            if more and miss(u, best + more)[0] < miss(u, best)[0] - 0.9:
                best = best + [{**w, "start": max(w["start"], e)} for w in more]
        for i in g[:cut]:
            segments[i]["ng_head"] = True
        for part, ws in ((g[:cut], listen(g[:cut])), (g[cut:], best)) if cut else ((g[richer[0]:], richer[1]),):
            got: dict[int, list[dict]] = {i: [] for i in part}
            for w in ws:
                w = unstretch_word(w, [keep_ranges[i] for i in part])
                mid = (w["start"] + w["end"]) / 2
                i = min(part, key=lambda i: max(keep_ranges[i][0] - mid, mid - keep_ranges[i][1], 0.0))
                ks, ke = keep_ranges[i][0], keep_ranges[i][1]
                got[i].append({**w, "start": min(max(w["start"], ks), ke), "end": min(max(w["end"], ks), ke)})
            for i in part:
                if part[0] == g[0]:
                    # 앞 문장과 같이 쓰는 클립인데 다시 들은 것이 앞 문장 말을 빠뜨렸으면 원래 것을 남긴다 ('없는 차는 | 누가' 의 '차는')
                    def front(l):
                        return [w for w in l if (w["start"] + w["end"]) / 2 < t0 - 0.02]
                    def n_syl(l):
                        return sum(len(_sound_syllables(w["word"])) for w in l)
                    old = front(segments[i].get("heard") or segments[i].get("words") or [])
                    if n_syl(old) > n_syl(front(got[i])):
                        got[i] = old + [w for w in got[i] if w not in front(got[i])]
                segments[i]["heard"] = got[i]
            for i in part:
                segments[i]["words"] = [{k2: v for k2, v in w.items()} for w in segments[i]["heard"]]
                segments[i]["text"] = " ".join(w["word"] for w in segments[i]["words"])
    return found


def recheck_takes(keep_ranges, segments, info, audio, total: float, cancelled=lambda: False):
    """
    고른 구절들을 다시 들어 본다: 느린 클립 나누기 → 앞 엔지 찾기 → 못 찾은 끝말 찾기.
    반환: (클립, 받아쓰기, 새로 찾은 끝말 조각, 앞 엔지 수, 끝말 수) — 이걸로 pick_sentence_takes 를 한 번 더 돌린다.
    """
    kr, sg, _made = split_slow_clips(keep_ranges, segments, info["spans"], audio)
    heads = relisten_heads(kr, sg, info["spans"], lambda g: hear_clips(audio, kr, g), cancelled)
    if _made:
        kr0 = kr
        kr, sg = rejoin_splits(kr, sg, lambda g: hear_clips(audio, kr0, g))
    tails = [] if cancelled() else find_lost_tails(kr, info.get("lost_tail") or [], audio, total)
    for a, b, word in tails:
        i = sum(1 for k in kr if k[0] < a)
        kr = with_quiet(kr, [(a, b)])
        w = {"word": word, "start": a, "end": b}
        sg = sg[:i] + [{"start": a, "end": b, "text": word, "words": [w], "heard": [dict(w)]}] + sg[i:]
    return kr, sg, [(a, b) for a, b, _w in tails], heads, len(tails)


def refine_takes(keep_ranges, segments, script, quiet, got, audio, total: float, cancelled=lambda: False, rounds: int = 3):
    """
    recheck_takes → 다시 고르기를 되풀이한다. 다시 고르면서 다른 테이크로 바뀌거나 새로 들린 문장은 아직 검사 안 한 것이라
    한 번 더 본다 (C4645: '운전자가 | 운전자가 없는', '구글을 비롯해서 |' 가 바뀐 뒤 검사 없이 남았다). 이미 본 문장은 다시 안 듣는다.
    반환: (클립, 받아쓰기, 작은 소리 조각, 고른 결과, 앞 엔지 수, 끝말 수)
    """
    seen, quiet, heads, tails = set(), list(quiet), 0, 0
    for k in range(rounds):
        info = got[2]
        key = lambda x: (round(x[0], 1), round(x[1], 1), x[2]["words"][0]["word"])
        todo = [x for x in info.get("spans") or [] if key(x) not in seen]
        if cancelled() or not todo:
            break
        seen.update(key(x) for x in todo)
        for g in segments:
            g.pop("split_of", None); g.pop("ng_head", None)
        kr, sg, q2, nh, nt = recheck_takes(keep_ranges, segments, {"spans": todo, "lost_tail": info.get("lost_tail") if not k else []},
                                           audio, total, cancelled)
        if not nh and not nt:
            break
        keep_ranges, segments, quiet = kr, sg, quiet + q2
        heads += nh; tails += nt
        got = pick_sentence_takes(keep_ranges, segments, script, quiet)
        if not got[2].get("applied"):
            break
    return keep_ranges, segments, quiet, got, heads, tails


def _is_count_head(ws: list[dict]) -> bool:
    """'첫째,' '두 번째,' '하나,' 처럼 순서만 말하는 짧은 구절인가."""
    return bool(ws) and len(ws) <= 2 and bool(re.fullmatch(
        r"(첫|둘|셋|넷|다섯|여섯|일곱|여덟|아홉|열)째[.,]?|(하나|둘|셋|넷)[.,]|\S*\s?번째[.,]?",
        " ".join(x["word"] for x in ws)))


def _drop_echo_marks(ws: list[dict], prev: list[dict]) -> list[dict]:
    """
    구절 맨 앞에 끼워 넣은 검색어가 바로 뒤 문장과 겹치는 말이면 뺀다 — 말하는 말이 아니라 자료 이름이다
    (C4624: "'폴더블폰 경첩' 접는 폰 경첩 기술까지" · "!삼성! 삼성이 로봇을" → 엔지 '폴더블폰 | 경첩'·'삼성' 이 짝지어져 남음).
    '첫째, !관절!' 처럼 순서 세는 짧은 말 뒤에 온 것은 제목으로 말하는 것이라 남긴다.
    """
    k = 0
    while k < len(ws) and ws[k]["opt"]:
        k += 1
    if not k or k == len(ws) or re.search(r"[가-힣A-Za-z0-9](은|는|을|를|에|에서|의|랑|과|와|으로|까지|부터|인데|이야)[.,?!]*$", ws[k - 1]["word"]):
        return ws
    if _is_count_head(prev):
        return ws
    key = "".join(x["syl"] for x in ws[:k])
    body = "".join(x["syl"] for x in ws[k:])[:len(key) + 14]
    return ws[k:] if any(key[i:i + 2] in body for i in range(len(key) - 1)) else ws


def _split_long_clause(ws: list[dict]) -> list[list[dict]]:
    """
    쉼표 없이 길게 쓴 문장은 이어주는 말(-면 -는데 -고 -니까 …) 뒤에서 나눈다. 촬영할 때 그런 데서 끊어 뒷부분만 다시 말하는 일이 많다.
    (C4633: '컵 천장인 10월 고점만 뚫어주면 | 5월 고점까지 60% 넘게 열려 있어' 를 한 덩어리로 봐서, 바로 이어 말하다 만
     '…60% 넘게' 를 고르고 10초 뒤 끝까지 다시 말한 것을 버림 → 문장이 통째로 잘림)
    ※ 모든 문장에 쓰면 조각마다 다른 테이크가 섞여 나빠진다(C4624 94.8→92.1%) — 덜 말한 것이 뽑힌 문장에만 쓴다.
    """
    n = [0]
    for w in ws:
        n.append(n[-1] + len(w["syl"]))
    if n[-1] < 16:
        return [ws]
    cuts = [k for k in range(1, len(ws)) if n[k] >= 7 and n[-1] - n[k] >= 7 and not ws[k - 1]["opt"]
            and len(ws[k - 1]["syl"]) >= 2
            and re.search(r"(면|는데|은데|인데|니까|니깐|면서|지만|라서|아서|어서|해서|려고|거나|다가|[가-힣]고)$", ws[k - 1]["word"])
            and not re.search(r"(그리고|하고|말고|보고|최고|광고|창고|사고|있는데|라고|다고|자고)$", ws[k - 1]["word"])]
    if not cuts:
        return [ws]
    k = min(cuts, key=lambda k: abs(n[k] - n[-1] / 2))
    return _split_long_clause(ws[:k]) + _split_long_clause(ws[k:])


def _script_units(script_text: str, min_syl: int = 4) -> list[dict]:
    """
    대본 → 구절 목록. 쉼표·문장부호·줄 끝에서 나누고, 너무 짧은 구절('첫째,' '바로')은 이웃과 합친다.
    찾기 표시 안 말(MARK_WORD)은 opt=True — 검색기가 끼워 넣은 말일 수 있어, 안 들려도 벌점이 거의 없다.
    """
    raw, cur = [], []
    for line in re.sub(r"\([^()]{0,20}\)", " ", script_text).splitlines():
        at_line = len(raw)
        for w in line.split():
            syl = _sound_syllables(w.replace(MARK_WORD, ""))
            if not syl:
                if cur and re.search(r"[.?!,]$", w):
                    raw.append(cur); cur = []
                continue
            # "둘째, '부품' 원전 안에서 …" 처럼 짧은 말 + 표시 말이 제목 노릇을 하면 거기서 나눈다 (제목만 말하고 뒤는 다시 찍는 일이 많음)
            if cur and all(x["opt"] for x in cur) and MARK_WORD not in w and at_line < len(raw) \
                    and _is_count_head(raw[-1]):
                raw.append(cur); cur = []
            cur.append({"word": w.replace(MARK_WORD, ""), "syl": syl, "opt": MARK_WORD in w})
            # 문장부호 없이 이어 쓴 대본은 문장 끝말(-야 -어 -지 …)에서 나눈다
            # '부려야 해.'·'가르쳐야 하고,' 의 -야 는 끝말이 아니다 (C4646: 남은 '해.' 가 다음 문장에 붙어 다른 클립으로 감)
            if re.search(r"[.?!,]['\")\]]*$", w) or _is_final_ending(w.replace(MARK_WORD, "")) and not _is_obligation(w.replace(MARK_WORD, "")) \
                    or re.search(r"(거야|거지|거든|잖아|[줄할갈볼릴]게)$", w):
                raw.append(cur); cur = []
        if cur:
            raw.append(cur); cur = []
    raw = [x for x in (_drop_echo_marks(ws, raw[k - 1] if k else []) for k, ws in enumerate(raw)) if x]
    size = lambda ws: sum(len(w["syl"]) for w in ws) if any(not w["opt"] for w in ws) else 0
    units, buf = [], []
    for ws in raw:
        if not buf and units and size(ws) < min_syl and re.search(r"[.?!]$", ws[-1]["word"]) and not re.search(r"[.?!,]$", units[-1][-1]["word"]):
            units[-1] = units[-1] + ws       # 문장부호 없이 갈라진 짧은 끝말은 앞 문장 것
            continue
        buf = buf + ws
        if size(buf) >= min_syl:
            units.append(buf); buf = []
    if buf:
        if units:
            units[-1] = units[-1] + buf
        else:
            units.append(buf)
    return [{"words": u} for u in units]


def _restart_words(words: list[dict], script_sound: str) -> dict[int, int]:
    """
    말하다 바로 처음부터 다시 말한 앞부분의 낱말 번호 → 다시 말한 말이 끝나는 번호 ('원전 안에서 | 원전 안에서 열을' → 앞의 '원전 안에서').
    대본에 원래 두 번 나오는 말(예: '바로 바로')은 건드리지 않는다. 다시 말한 쪽이 끝까지 간 말이라 뒤를 남긴다.
    """
    snd = [_sound_syllables(w["word"]) for w in words]
    out: dict[int, int] = {}
    for i in range(len(words)):
        for n in range(8, 0, -1):                       # 긴 반복부터
            k = i + n
            if k >= len(words) or words[k]["start"] - words[k - 1]["end"] > 4.0:
                continue
            a = "".join(snd[i:k])
            b = "".join(snd[k:k + n + 1])[:len(a)]
            if len(b) < len(a) or not a or a + a in script_sound:
                continue
            if len(a) == 1 and (a != b or len(snd[k]) < 2):     # 한 글자는 다음 낱말 앞머리와 똑같을 때만 ('주 | 주가')
                continue
            d = [_syl_cost(x, y) for x, y in zip(a, b)]
            if sum(d) <= (0.0 if len(a) <= 2 else 0.15 * len(a)) and d[0] <= 0.3 and max(d[-2:]) <= 0.3:
                for w in range(i, k):
                    out[w] = max(out.get(w, 0), k + n - 1)
                break
    return out


# 찾기 표시 안 말 한 음절을 못 들었을 때 벌점 (보통 말은 1) — 끼워 넣은 검색어면 안 말했을 수 있어서 작게, 말한 테이크가 있으면 그쪽이 이기게
OPT_MISS = 0.25
# 문장 중간에 낀 긴 엔지는 음절마다 벌점을 쌓지 않고 한 번에 건너뛴다 ('천장만 뚫어주면 [올해 1월 고점 뚫어주면] 올해 1월 고점 5만원까지')
JUMP_COST = 4.0
JUMP_LATE = 0.08         # 같은 말을 두 번 했으면 뒤엣것을 쓰게, 문장 앞쪽에서 건너뛸수록 조금 싸게
JUMP_SEC = 12.0          # 이보다 오래 떨어진 말까지 이어 붙이지는 않는다 (다른 테이크끼리 섞임)


def pick_sentence_takes(keep_ranges, segments, script_text, quiet=(), _units=None):
    """
    대본 구절마다 '처음부터 끝까지 말한 구간' 하나를 통째로 골라 그 소리만 남긴다. 같은 구절을 여러 번 했으면 마지막 것.

    예전 select_script_takes 는 낱말 하나씩 여러 테이크에서 모아서, 엔지와 오케이컷이 섞이고 대본과 짝이 안 맞은
    말(잘못 들은 종목 이름, 찾기 표시 안 이름)은 영상째 잘려 나갔다 (C4623: '바로 | 이야기야', '방금 말한 | 아마존이').
    여기서는 구간을 통째로 쓰므로 그 안의 말은 잘못 들렸어도 그대로 남는다. 비교는 글자가 아니라 소리(음절)로 한다.
    반환: (keep_ranges, segments, 통계) — select_script_takes 와 같은 모양
    """
    units = _units or _script_units(script_text)
    # 말한 음절 흐름
    words = []
    for s in segments:
        ok = [_norm_token(w["word"]) for w in s.get("words") or []]
        for w in s.get("heard") or s.get("words") or []:
            # weak: 자막 정리에서 떨어진 말 — 테이크 고를 때만 보고, 대본에 없으면 자막엔 안 쓴다
            words.append({**w, "weak": bool(s.get("heard")) and _norm_token(w["word"]) not in ok})
    words.sort(key=lambda w: w["start"])
    words = [w for w in words if _sound_syllables(w["word"])]
    syl, own = [], []                      # 음절, 그 음절이 든 낱말 번호
    first, last = {}, {}                   # 낱말 → 첫/마지막 음절 위치
    for wi, w in enumerate(words):
        for ch in _sound_syllables(w["word"]):
            first.setdefault(wi, len(syl)); last[wi] = len(syl)
            syl.append(ch); own.append(wi)
    # 찾기 표시 안 말은 빼고 본다 ("!삼성! 삼성이" 를 대본이 두 번 말하라는 뜻으로 보지 않게)
    redo = _restart_words(words, "".join(w["syl"] for u in units for w in u["words"] if not w["opt"]))
    ins = [0.1 if o in redo else 0.9 for o in own]      # 다시 시작한 앞부분은 끼어 있어도 벌점 거의 없음 (나중에 도려냄)
    N, info = len(syl), {"applied": False, "clips_before": len(keep_ranges), "spoken": len(words),
                         "script_tokens": sum(len(u["words"]) for u in units)}
    if not units or not N:
        return keep_ranges, segments, info
    total = words[-1]["end"] or 1.0
    cache: dict = {}

    def sub(a, b):
        k = (a, b)
        if k not in cache:
            cache[k] = _syl_cost(a, b)
        return cache[k]

    # ── 구절마다 후보 구간 찾기 (흐름 어디서든 시작·끝나는 부분 정렬) ──
    cands: list[list[dict]] = []
    for u in units:
        S = [(ch, w["opt"]) for w in u["words"] for ch in w["syl"]]
        n_opt = sum(1 for _c, o in S if o)
        need = (len(S) - n_opt) or len(S)
        full = need + OPT_MISS * n_opt
        prev, pst = [0.0] * (N + 1), list(range(N + 1))
        for si, (ch, opt) in enumerate(S, 1):
            dele = OPT_MISS if opt else 1.0
            jump_cost = JUMP_COST + JUMP_LATE * si
            cur, cst = [prev[0] + dele] + [0.0] * N, [pst[0]] + [0] * N
            jv, js, jt = 1e9, 0, 0.0                 # 건너뛰기 출발점: 벌점, 시작 자리, 시각
            for j in range(1, N + 1):
                b, st = prev[j - 1] + sub(ch, syl[j - 1]), pst[j - 1]
                x = prev[j] + dele
                if x < b:
                    b, st = x, pst[j]
                x = cur[j - 1] + ins[j - 1]
                if x < b:
                    b, st = x, cst[j - 1]
                w = own[j - 1]
                if jv + jump_cost < b and words[w]["end"] - jt <= JUMP_SEC:
                    b, st = jv + jump_cost, js
                cur[j], cst[j] = b, st
                if j == last[w] + 1 and (b <= jv or words[w]["end"] - jt > JUMP_SEC):      # 낱말 끝에서만 건너뛰기 시작
                    jv, js, jt = b, st, words[w]["end"]
            prev, pst = cur, cst
        found = []
        for wi in range(len(words)):
            j = last[wi] + 1
            sim = 1 - prev[j] / full
            if sim >= 0.5 and pst[j] < j:
                found.append((sim, own[pst[j]], wi))
        found.sort(key=lambda f: (-f[0], f[1]))
        keep = []
        for sim, a, b in found:                # 겹치는 후보는 제일 잘 맞는 것 하나만
            if all(b < k["a"] or a > k["b"] for k in keep):
                keep.append({"a": a, "b": b, "sim": sim, "need": need})
        for c in keep:
            c.update(_trace_unit(u, c, words, first, last, syl, sub, ins, redo))
            # 앞·뒤를 덜 말한 것(엔지)은 크게 깎고, 끝까지 말했으면 인식이 좀 틀려도 같은 점수로 본다 → 그다음은 '늦은 것'
            c["q"] = min(1.0, c["sim"] / 0.78) - 0.12 * min(c["edge"], 5)
        good = sorted((c for c in keep if c["q"] > 0.25), key=lambda c: c["a"])
        n_full = 0
        for c in good:                          # 끝까지 말한 테이크끼리는 뒤엣것이 이긴다
            c["late"] = 0.3 * min(n_full, 6)
            n_full += c["q"] >= 0.88
        cands.append(good)

    # ── 시간 순서를 지키면서 고르기 ──
    LATE = 2.0                                  # 늦은 테이크 우대 (영상 전체 길이에 걸쳐 이만큼)
    nodes = [(ui, c) for ui, cs in enumerate(cands) for c in cs]
    skip = [0.0]
    for u in units:
        skip.append(skip[-1] + 0.6 * sum(len(w["syl"]) for w in u["words"] if not w["opt"]))
    best = []
    for i, (ui, c) in enumerate(nodes):
        gain = c["need"] * c["q"] + (c["late"] if c["q"] >= 0.88 else 0.0) + LATE * words[c["a"]]["start"] / total
        b, p = -skip[ui], None
        for k in range(i):
            uk, ck = nodes[k]
            if uk < ui and ck["b"] < c["a"]:
                v = best[k][0] - (skip[ui] - skip[uk + 1])
                if uk == ui - 1 and c["a"] == ck["b"] + 1:
                    v += 0.15                    # 같은 점수면 이어 말한 쪽
                if v > b:
                    b, p = v, k
        best.append((b + gain, p))
    if not best:
        return keep_ranges, segments, info
    end = max(range(len(nodes)), key=lambda i: best[i][0] - (skip[-1] - skip[nodes[i][0] + 1]))
    path = []
    while end is not None:
        path.append(nodes[end]); end = best[end][1]
    path.reverse()
    if _units is None:
        # 끝까지 말하지 않은 것이 뽑혔거나 못 찾은 긴 문장은, 이어주는 말에서 나눠 한 번 더 고른다
        short = {ui for ui, c in path if c["tail_lost"] >= 2} | (set(range(len(units))) - {ui for ui, _c in path})
        again = [{"words": x} for ui, u in enumerate(units) for x in (_split_long_clause(u["words"]) if ui in short else [u["words"]])]
        if len(again) > len(units):
            return pick_sentence_takes(keep_ranges, segments, script_text, quiet, again)
    done = sum(c["need"] for _u, c in path)
    allneed = sum(len(w["syl"]) for u in units for w in u["words"] if not w["opt"]) or 1
    info["coverage"] = done / allneed
    info["matched"] = sum(len(c["out"]) for _u, c in path)
    if info["coverage"] < 0.35:
        return keep_ranges, segments, info

    # ── 찾기 표시 이름 자리 ── 대본에 '!비에이치아이!랑' 이 있는데 그 자리 말을 엉뚱하게 받아썼으면('8아이랑') 짝을 못 찾는다.
    # 바로 이어진(0.6초 안) 비슷한 길이의 말이 다른 구절 것이 아니면 그 이름을 말한 것으로 보고 영상을 살린다.
    for pi, (ui, c) in enumerate(path):
        for w0, side in ((c["tail_opt"], 1), (c["head_opt"], -1)):
            if not w0:
                continue
            lost = sum(len(w["syl"]) for w in w0)
            wi, got, take = (c["b"] if side > 0 else c["a"]), 0, []
            stop = (path[pi + 1][1]["a"] if pi + 1 < len(path) else len(words)) if side > 0 else \
                (path[pi - 1][1]["b"] if pi else -1)
            while wi + side != stop:
                nb = wi + side
                gap = (words[nb]["start"] - words[wi]["end"]) * side if side > 0 else words[wi]["start"] - words[nb]["end"]
                k = last[nb] - first[nb] + 1
                if gap > (0.6 if not take else 0.25) or got + k > lost * 1.3 + 1 or nb in redo:
                    break
                take.append(nb); got += k; wi = nb
            if got < max(2, 0.4 * lost):
                continue
            take.sort()
            t0, t1 = words[take[0]]["start"], words[take[-1]]["end"]
            c["a"], c["b"] = min(c["a"], take[0]), max(c["b"], take[-1])
            x = 0
            for w in w0:                         # 자막은 대본의 이름으로
                c["out"].append({"word": w["word"], "start": t0 + (t1 - t0) * x / lost,
                                 "end": t0 + (t1 - t0) * (x + len(w["syl"])) / lost, "_n": side * 1000 + x})
                x += len(w["syl"])

    for ui, c in path:                          # 문장 끝말 표시 (아래 '해' 처리용)
        o = sorted((w for w in c["out"] if w.get("_w", -1) >= 0), key=lambda w: w["_w"])
        if len(o) >= 2 and o[-1]["_w"] == len(units[ui]["words"]) - 1:
            o[-1]["_tail_of"] = o[-2]

    # ── 고른 구간 → 클립. 구간 안의 말은 전부 남긴다 (사이 쉼만 무음 컷대로 뺌) ──
    runs: list[dict] = []
    drop = {wi for _u, c in path for wi in c["cut"]}
    for _ui, c in path:
        mid = range(runs[-1]["b"] + 1, c["a"]) if runs else None
        # 두 구절 사이에 쉼 없이 덧붙인 짧은 말(세 음절까지)은 살린다
        glued = bool(mid) and sum(last[w] - first[w] + 1 for w in mid) <= 3 and all(w not in redo for w in mid) \
            and all(words[w + 1]["start"] - words[w]["end"] <= 0.12 for w in range(runs[-1]["b"], c["a"]))
        if glued:
            runs[-1]["out"] += [{"word": words[w]["word"], "start": words[w]["start"], "end": words[w]["end"], "_n": 0}
                                for w in mid if not words[w]["weak"]]
        if runs and (c["a"] == runs[-1]["b"] + 1 or glued):
            runs[-1]["b"] = c["b"]; runs[-1]["out"] += c["out"]
        else:
            runs.append({"a": c["a"], "b": c["b"], "out": list(c["out"])})
    n_redo = sum(1 for w, e in redo.items() if any(r["a"] <= e <= r["b"] for r in runs))
    split = []                                   # 다시 시작한 앞부분은 소리도 뺀다
    for r in runs:
        a = None
        for wi in range(r["a"], r["b"] + 2):
            if wi <= r["b"] and redo.get(wi, 1 << 30) > r["b"] and wi not in drop:
                a = wi if a is None else a
            elif a is not None:
                split.append({"a": a, "b": wi - 1, "out": []}); a = None
        if split:
            split[-1]["out"] += r["out"]
    runs = split
    taken = {w for r in runs for w in range(r["a"], r["b"] + 1)} | drop
    def _inside(x, y):
        return [k for k, w in enumerate(words) if x <= (w["start"] + w["end"]) / 2 <= y]
    def is_quiet(ks, ke):                         # 작게 말한 후보 조각 (quiet_speech)
        return any(qa - 0.03 <= ks and ke <= qb + 0.03 for qa, qb in quiet)
    def has_word(ks, ke):
        return any(ks - 0.05 <= (w["start"] + w["end"]) / 2 <= ke + 0.05 for w in words)
    pieces = []                                  # [시작, 끝, 구간 번호]
    for ri, r in enumerate(runs):
        t0, t1 = words[r["a"]]["start"], words[r["b"]]["end"]
        p1 = words[r["a"] - 1]["end"] if r["a"] else -9.0
        n0 = words[r["b"] + 1]["start"] if r["b"] + 1 < len(words) else 1e9
        for ks, ke, _s, _e in keep_ranges:
            if ke <= t0 - 0.02 or ks >= t1 + 0.02 or (is_quiet(ks, ke) and not has_word(ks, ke)):
                continue
            # 이 클립 안에서 구간 앞·뒤에 다른 말이 붙어 있으면 그 사이에서 자르고, 아니면 클립 끝 그대로
            a = ks if p1 <= ks + 0.05 else max(ks, (min(p1, t0) + t0) / 2)
            b = ke if n0 >= ke - 0.05 else min(ke, (max(n0, t1) + t1) / 2)
            # 쉼 없이 붙어 있는 짧은 끝말까지 가르면 말끝이 끊긴다 → 다시 시작한 엔지가 아니고 다른 구간 것도 아니면 그대로 둔다
            # (앞쪽은 그러면 안 됨 — '한 거지 | 통 큰' 처럼 앞 엔지 꼬리가 딸려 온다)
            if b < ke and ke - b < 0.4 and all(w not in redo and w not in taken for w in _inside(t1, ke)):
                b = ke
            if b - a >= 0.12:
                pieces.append([a, b, ri])
    # 구간 바로 뒤(0.4초 안)에 이어진 소리인데 받아쓰기가 말을 하나도 못 적은 클립 = 끝말을 길게 끌거나 작게 말한 것 → 살린다
    # (C4624: '바로~~ | 원익홀딩스야' 의 뒷부분, '공개될 거야' 끝이 잘림)
    for ri in range(len(runs)):
        mine = [p for p in pieces if p[2] == ri]
        if not mine:
            continue
        e = mine[-1][1]
        for ks, ke, _s, _e in keep_ranges:
            if ks >= e - 0.02 and ks - e <= 0.4 and ke - mine[-1][1] <= 1.6 and not has_word(ks, ke) \
                    and not is_quiet(ks, ke):
                pieces.append([ks, ke, ri]); e = ke
            elif ks > e:
                break
    pieces.sort()
    merged = []
    for a, b, ri in pieces:
        if merged and merged[-1][2] == ri and a - merged[-1][1] <= 0.38:      # 0.4초 넘게 쉰 데는 자른다 (C4646 손편집)
            merged[-1][1] = max(b, merged[-1][1])
        elif b > (merged[-1][1] if merged else 0):
            merged.append([max(a, merged[-1][1]) if merged else a, b, ri])
    merged = _drop_precursors(merged, words, [w for r in runs for w in r["out"]])
    ranges, segs, cursor = [], [], 0
    outs = sorted((w for r in runs for w in r["out"]), key=lambda w: (w["start"], w["_n"]))
    buckets = [[] for _ in merged]
    for w in outs:                              # 낱말은 가운데가 든 클립, 쉼에 걸렸으면 가까운 클립
        mid = (w["start"] + w["end"]) / 2
        k = min(range(len(merged)), key=lambda i: max(merged[i][0] - mid, mid - merged[i][1], 0.0))
        buckets[k].append(w)
    # 한두 글자 끝말이 다음 문장 클립 맨 앞에 붙었으면 앞 클립으로 (C4646 '한꺼번에 부려야 | 해 그래서 LG는' — 손편집: '부려야 해')
    for k, ws in enumerate(buckets):
        w = ws[0] if len(ws) >= 2 else None
        if w and w.get("_tail_of") and len(_sound_syllables(w["word"])) <= 2:
            kk = next((x for x in range(k) if any(v is w["_tail_of"] for v in buckets[x])), None)
            if kk is not None and merged[k][0] - merged[kk][1] > 0.3:
                ws.pop(0); buckets[kk].append(w)
    for (a, b, _ri), ws in zip(merged, buckets):
        a, b = snap_to_frame(a), snap_to_frame(b)
        if not ws or b - a < 0.1:
            continue
        ws = [{"word": w["word"], "start": min(max(w["start"], a), b), "end": min(max(w["end"], a), b),
               "aligned": True} for w in ws]
        d = sec_to_us(b) - sec_to_us(a)
        ranges.append((a, b, cursor, cursor + d)); cursor += d
        segs.append({"start": a, "end": b, "words": ws, "text": " ".join(w["word"] for w in ws)})
    if not ranges:
        return keep_ranges, segments, info
    used = {i for i, (ks, ke, _s, _e) in enumerate(keep_ranges) if any(a < ke and b > ks for a, b, _x, _y in ranges)}
    missing = [" ".join(w["word"] for w in units[k]["words"])
               for k in range(len(units)) if k not in {u for u, _c in path}]
    info["lost_tail"] = []
    for ui, c in path:
        got_w = {w["_w"] for w in c["out"]}
        miss_w = []
        for k in range(len(units[ui]["words"]) - 1, -1, -1):
            if k in got_w or units[ui]["words"][k]["opt"]:
                break
            miss_w.insert(0, units[ui]["words"][k])
        if 0 < sum(len(w["syl"]) for w in miss_w) <= 6:
            info["lost_tail"].append((words[c["b"]]["end"], miss_w))
    info["spans"] = [(words[c["a"]]["start"], words[c["b"]]["end"], units[ui]) for ui, c in path]
    # 그래도 앞뒤를 덜 말한 것뿐인 구절 → 화면에 알려 준다
    info["short"] = [(words[c["a"]]["start"], words[c["b"]]["end"], " ".join(w["word"] for w in units[ui]["words"]))
                     for ui, c in path if c["tail_lost"] >= 2]
    info["adlib"] = _left_out_speech(words, ranges, units)
    info.update(applied=True, kept_clips=len(ranges), dropped_clips=len(keep_ranges) - len(used),
                restart_frags=n_redo, missing=missing)
    return ranges, segs, info


TAIL_MIN = 0.08      # 소리를 못 잴 때 말끝 여유(초)


def voice_end(db, a: float, b: float, lim: float) -> float:
    """
    말이 끝난 시각 b(무음 컷)를 손편집처럼 다시 잡는다: 그 클립 말소리보다 14dB 작아지는 데 + 0.05초.
    '공개될 거야~' 처럼 끝을 길게 끌면 손편집은 세 편(C4624·C4645·C4646) 모두 소리가 줄 때 바로 잘랐다(무음 컷보다 0.1~0.3초 앞).
    작게 말한 클립은 끝말도 작아서 기준을 더 낮추고, 줄었다가 다시 나는 끝소리는 살린다.
    손편집 끝 82곳과 평균 차이 0.082 → 0.06초, 0.12초 넘게 긴 곳 18 → 7곳.
    """
    import numpy as np
    seg = db[int(a * 100):int(b * 100)]
    if len(seg) < 10:
        return b + TAIL_MIN
    loud = float(np.percentile(seg, 80))
    low = max(loud - 14.0 - 1.2 * max(0.0, -21.0 - loud), -48.0)
    i0, i1 = max(int(b * 100) - 35, int(a * 100) + 10), min(int(min(lim, b + 0.35) * 100), len(db) - 1)
    ib = min(int(b * 100), i1)
    k = next((x for x in range(ib, i0, -1) if db[x] >= low), i0)
    while k + 1 <= i1 and db[k + 1] >= low:
        k += 1
    j, dip = k, float(db[k])
    for x in range(k + 1, i1 + 1):
        dip = min(dip, float(db[x]))
        if db[x] >= loud - 24.0 and (db[x] >= dip + 5.0 or x - k >= 12 and float(np.ptp(db[x - 12:x + 1])) <= 2.0):
            j = x                                        # 다시 났거나, 작아진 채로 고르게 이어지는 끝소리
        if x > ib and dip < loud - 32.0:
            break
    return (j + 1) / 100 + 0.05


def _short_first_sound(a: float, b: float, all_ranges, db) -> float:
    """
    무음에서 시작한 클립 바로 앞(0.25초 안)에 짧고 큰 소리(0.08~0.3초)가 버려져 있으면 그 앞에서 시작한다.
    '일|단' 처럼 첫 글자만 톡 끊어 말하면 무음 컷이 너무 짧다고 버린다 (C4645 97.8초 — 사용자가 손으로 되살림).
    """
    if not any(abs(a - k[0]) <= 0.05 for k in all_ranges):
        return a
    prev = max((k[1] for k in all_ranges if k[1] <= a), default=0.0)
    loud = sorted(db[int(a * 100):int(b * 100) + 1])
    if not loud:
        return a
    loud = float(loud[int(len(loud) * 0.7)])
    lo = max(int(prev * 100) + 8, int((a - 0.6) * 100), 0)
    j = int(a * 100) - 3
    while j > lo and db[j] < loud - 14.0:                # 사이 쉼
        j -= 1
    if j <= lo or a - j / 100 > 0.25:
        return a
    i = j
    while i > lo and db[i - 1] >= loud - 20.0:
        i -= 1
    if i <= lo or not 0.08 <= (j - i + 1) / 100 <= 0.3 or max(db[i:j + 1]) < loud - 4.0:
        return a
    return snap_to_frame(max(i / 100 - 0.03, prev))


def snap_inner_cuts(keep_ranges, all_ranges, audio):
    """
    쉬지 않고 이어진 소리 안을 자른 자리(앞 엔지 | 오케이)를 진짜로 소리가 꺼지는 데로 옮긴다.
    받아쓰기 낱말 시각은 0.2~0.3초쯤 이르게 적히는 일이 많아, 그대로 자르면 앞 엔지 꼬리가 '이어지는 부분'에 남는다
    (C4624 '이게 바로 | 이게 바로 오늘': 210.63 → 210.97 = 손편집본, C4645 '운전자가 | 운전자가 없는': 321.73 → 321.93).
    깊게(14dB) 꺼지는 데가 없으면 그대로 둔다. 무음에서 끊긴 클립 끝은 안 건드린다.
    """
    if audio is None or len(audio) < WHISPER_SR:
        return keep_ranges
    import numpy as np
    step = int(0.01 * WHISPER_SR)
    fr = audio[:len(audio) // step * step].reshape(-1, step)
    pw = np.convolve((fr * fr).mean(axis=1), np.ones(3) / 3, "same")
    db = 10 * np.log10(np.maximum(pw, 1e-10))
    out, cur = [], 0
    for a, b, *_x in keep_ranges:
        def dip(t, lo, hi, pull=0.5):
            """t 근처 [lo, hi] 에서 제일 깊게 꺼진 구간 (시작, 끝) 초. 없으면 None."""
            home = next((k for k in all_ranges if k[0] - 0.01 <= t <= k[1] + 0.01), None)
            if home is None or t - home[0] <= 0.05 or home[1] - t <= 0.05:
                return None                              # 무음에서 끊긴 자리
            i0, i1 = int(max(lo, home[0] + 0.05) * 100), int(min(hi, home[1] - 0.05) * 100)
            if i1 - i0 < 5:
                return None
            loud = float(np.percentile(db[int(home[0] * 100):int(home[1] * 100) + 1], 80))
            # 받아쓰기 시각은 0.2초쯤 이르다 → 그 근처를 우선으로 보고 소리가 꺼진 데를 찾는다 (낱말 속 받침에서 꺼진 데를 잘못 고르지 않게)
            k = i0 + int(np.argmin(db[i0:i1] + pull * np.abs(np.arange(i0, i1) - (t + 0.2) * 100)))
            if db[k] > loud - 14.0:
                if db[k] > float(np.median(db[i0:i1])) - 3.0:
                    return None                          # 작아지는 데가 아예 없음
                return (k / 100, k / 100)                # 깊게 안 꺼지면(붙여 말함) 제일 작아진 데
            top = max(db[k] + 6.0, loud - 20.0)
            x = y = k
            while x > i0 and db[x - 1] <= top:
                x -= 1
            while y < i1 and db[y + 1] <= top:
                y += 1
            return x / 100, (y + 1) / 100
        d = dip(a, a - 0.12, min(a + 0.4, b - 0.3))
        home = next((k for k in all_ranges if k[0] + 0.05 < a < k[1]), None)
        nxt = next((k[0] for k in sorted(all_ranges) if home and k[0] > home[1] + 0.1), None)
        if home and home[1] - a <= 0.15 and nxt is not None and nxt < b - 0.3:
            a = snap_to_frame(nxt)           # 앞 엔지 꼬리 한 토막 뒤 바로 쉼 → 쉰 뒤부터 (C4623 '바로 | 바로 두산에너빌리티')
        elif d and d[1] > d[0]:
            a = snap_to_frame(max(d[1] - 0.02, d[0]))
        elif home and a - home[0] <= 0.15:
            a = snap_to_frame(home[0])       # 쉼 바로 뒤 첫소리를 자른 것 (C4623 '[디]엘이앤씨')
        a = _short_first_sound(a, b, all_ranges, db)
        d = dip(b, max(b - 0.05, a + 0.3), b + 0.45)
        if d:                                # 쉬지 않고 다음 말을 이어 한 클립: 끝말이 잘리지 않게 (C4646 '타점이고'·'노려볼 수 있어')
            b = snap_to_frame(min(d[0] + 0.04, d[1]) if d[1] > d[0] else d[0])
        if out and a < out[-1][1]:
            a = out[-1][1]
        n = sec_to_us(b) - sec_to_us(a)
        out.append((a, b, cur, cur + n)); cur += n
    return out


def extend_clip_tails(keep_ranges, all_ranges, audio, total: float):
    """
    클립 끝을 끝소리가 잦아들 때까지 조금 늘린다 (사용자 C4624: "마지막 말하는 부분이 잘려", 손편집본은 끝을 0.1~0.3초씩 살림).
    무음 컷(-30dB)이 '…거야' 처럼 작아지는 끝소리를 말이 끝난 걸로 보고 잘라서다. 앞쪽은 손편집본도 그대로라 안 건드린다.
    쉬지 않고 이어진 말 중간을 자른 클립(엔지 도려낸 자리)은 늘리지 않는다 — 옆 엔지가 딸려 들어온다.
    keep_ranges: 고른 클립 / all_ranges: 무음 컷 직후 클립 전부 (다음 소리를 침범하지 않게) / audio: 16kHz 배열 또는 None
    """
    keep_ranges = snap_inner_cuts(keep_ranges, all_ranges, audio)
    out, cursor = [], 0
    db_fine = None
    if audio is not None and len(audio) > WHISPER_SR:
        import numpy as np
        fr = audio[:len(audio) // 160 * 160].reshape(-1, 160)                # 0.01초 단위 크기
        db_fine = 10 * np.log10(np.maximum(np.convolve((fr * fr).mean(axis=1), np.ones(3) / 3, "same"), 1e-10))
    starts = sorted(k[0] for k in all_ranges)
    ends = [k[1] for k in all_ranges]
    for i, (a, b, _s, _e) in enumerate(keep_ranges):
        if any(abs(b - e) <= 0.04 for e in ends):               # 진짜 말이 끝난 자리 (뒤가 무음)
            lim = min([x for x in starts if x > b - 0.01] + [total]) - 0.03
            if i + 1 < len(keep_ranges) and keep_ranges[i + 1][0] > a:
                lim = min(lim, keep_ranges[i + 1][0])
            e = voice_end(db_fine, a, b, lim) if db_fine is not None else b + TAIL_MIN
            b = max(snap_to_frame(min(e, lim)), a + 0.1)
        d = sec_to_us(b) - sec_to_us(a)
        out.append((a, b, cursor, cursor + d)); cursor += d
    return out


VERIFY_REACH = 0.7       # 끝말이 잘렸는지 볼 때 클립 뒤로 이만큼(초)까지 본다


def _tail_ends(db, a: float, b: float, lim: float) -> list[float]:
    """클립 끝 b 바로 뒤에 말소리가 더 있으면, 끝으로 삼을 만한 자리(소리가 꺼지는 데)들. 뒤가 조용하면 빈 목록 = 잘린 게 없다."""
    import numpy as np
    seg = db[int(a * 100):int(b * 100)]
    i0, i1 = int(b * 100), min(int(min(lim, b + VERIFY_REACH) * 100), len(db) - 1)
    if len(seg) < 20 or i1 - i0 < 6:
        return []
    loud = float(np.percentile(seg, 80))
    on = db[i0:i1] > loud - 16.0
    if int(on[:30].sum()) < 6:                              # 0.06초도 안 되면 남은 여운일 뿐
        return []
    # 소리 한가운데서 잘렸나: 끝난 자리보다 뒤가 다시 커지거나, 바로 뒤가 아직 큰 소리다.
    # 점점 줄어들기만 하면 끌리는 여운이다 ('지금 확인해~' 는 손편집도 거기서 자름)
    here = float(np.mean(db[max(i0 - 5, 0):i0]))
    if not (float(db[i0:i0 + 30].max()) >= here + 3.0 and float(db[i0:i0 + 30].max()) > loud - 12.0
            or float(np.mean(db[i0:i0 + 8])) > loud - 10.0):
        return []
    # 소리가 나다가 꺼지는 데 (0.03초 이상 꺼짐) + 한 번도 안 꺼지면 그중 제일 작아진 데
    out, x = [], 0
    while x < len(on):
        if on[x]:
            y = x
            while y < len(on) and (on[y] or on[y:y + 3].any()):
                y += 1
            if y - x >= 4 and y < len(on):
                out.append((i0 + y) / 100 + 0.03)
            x = y
        x += 1
    lv = db[i0:i1]
    for x in range(8, len(lv) - 8):                         # 붙여 말한 데서 살짝 작아지는 자리
        if lv[x] == lv[x - 8:x + 9].min() and lv[x] < loud - 7.0 and on[x + 3:].any() and lv[x] > loud - 30.0:
            out.append((i0 + x) / 100)
    out = sorted(out)
    keep = []
    for t in out:
        if t > b + 0.05 and (not keep or t - keep[-1] > 0.06):
            keep.append(t)
    return keep[:4]


def _tail_fit(text: str, heard: list[dict]) -> tuple[float, int]:
    """자막 끝말(8음절까지)이 들린 말의 끝에서 들리나: (모자란 정도, 그 뒤에 더 들린 음절 수)."""
    want = "".join(_sound_syllables(w) for w in text.split())[-8:]
    got = "".join(_sound_syllables(w["word"]) for w in heard)[-16:]
    row = [0.0] * (len(got) + 1)
    for ch in want:
        cur = [row[0] + 1.0]
        for j, y in enumerate(got, 1):
            cur.append(min(row[j - 1] + _syl_cost(ch, y), row[j] + 1.0, cur[j - 1] + 0.9))
        row = cur
    j = min(range(len(row)), key=lambda j: (round(row[j], 2), -j))
    return row[j], len(got) - j


def verify_tails(keep_ranges, segments, audio, total: float, cancelled=lambda: False):
    """
    완성된 클립을 다시 들어 끝말이 다 들리는지 검사하고, 잘렸으면 말이 끝나는 데까지 늘린다 (사용자 2026-12-25: "말 끝나지도 않았는데 잘라버리는 경우").
    클립 바로 뒤에 말소리가 더 있는 클립만 듣는다 — 뒤가 조용하면 잘린 말이 있을 수 없다.
    반환: (클립, 들어 본 수, [(늘린 클립 끝 시각, 늘린 초, 자막 끝말)])
    """
    if audio is None or len(audio) < WHISPER_SR or len(segments) != len(keep_ranges):
        return keep_ranges, 0, []
    import numpy as np
    from concurrent.futures import ThreadPoolExecutor
    fr = audio[:len(audio) // 160 * 160].reshape(-1, 160)
    db = 10 * np.log10(np.maximum(np.convolve((fr * fr).mean(axis=1), np.ones(3) / 3, "same"), 1e-10))
    starts = sorted(k[0] for k in keep_ranges)

    def hear(a, b):
        # 뒤에 조용한 0.2초를 붙여 '여기서 끝난 소리' 로 듣게 한다 (원본 뒷소리는 안 들려준다)
        x = np.concatenate([audio[int(a * WHISPER_SR):int(b * WHISPER_SR)], np.zeros(int(0.2 * WHISPER_SR), dtype=audio.dtype)])
        return _transcribe_array(x, a, "", no_repeat=0)

    def check(i):
        a, b = keep_ranges[i][0], keep_ranges[i][1]
        text = segments[i].get("text") or " ".join(w["word"] for w in segments[i].get("words") or [])
        lim = min([x for x in starts if x > a + 0.01] + [total])
        if cancelled() or not text.strip():
            return None
        ends = _tail_ends(db, a, b, lim)
        if not ends:
            return None
        s = max(a, b - 4.0)
        # 받아쓰기는 잘린 끝말을 알아서 채워 적기도 해서('타점이' → '타점이고') 들린 글자만으로는 잘린 걸 모른다.
        # 소리가 이어지는 건 위에서 확인했으니, 다음 말이 딸려 오지 않는 데까지 가장 길게 늘린다.
        miss, _x = _tail_fit(text, hear(s, b))
        seg = db[int(a * 100):int(b * 100)]
        if miss <= 0.5 and float(np.mean(seg[-4:])) < float(np.percentile(seg, 80)) - 10.0:
            return 0.0                                      # 소리가 꺼진 데서 끝났고 끝말도 다 들린다
        for e in ends[::-1]:
            ws = hear(s, e)
            m, over = _tail_fit(text, ws)
            if ws and over == 0 and m <= min(miss + 0.3, 3.0):
                return e - b
        return 0.0

    with ThreadPoolExecutor(max_workers=max(1, ASR_WORKERS)) as pool:
        got = list(pool.map(check, range(len(keep_ranges))))
    out, cur, log = [], 0, []
    for (a, b, *_x), g, sg in zip(keep_ranges, got, segments):
        if g:
            nb = snap_to_frame(b + g)
            log.append((nb, nb - b, (sg.get("text") or "")[-10:])); b = nb
        d = sec_to_us(b) - sec_to_us(a)
        out.append((a, b, cur, cur + d)); cur += d
    return out, sum(g is not None for g in got), log


def _left_out_speech(words, ranges, units) -> list[tuple[float, float, str]]:
    """대본 어디와도 안 비슷해서 뺀 긴 말(2초·10음절 이상) — 대본에 없이 새로 말한 문장일 수 있어 화면에 알려 준다."""
    script = "".join(w["syl"] for u in units for w in u["words"])
    left = [w for w in words if not any(a - 0.05 <= (w["start"] + w["end"]) / 2 <= b + 0.05 for a, b, _x, _y in ranges)]
    groups: list[list[dict]] = []
    for w in left:
        if groups and w["start"] - groups[-1][-1]["end"] <= 0.6:
            groups[-1].append(w)
        else:
            groups.append([w])
    out = []
    for g in groups:
        p = "".join(_sound_syllables(w["word"]) for w in g)
        if len(p) < 10 or g[-1]["end"] - g[0]["start"] < 1.5:
            continue
        row = [0.0] * (len(script) + 1)
        for ch in p:
            cur = [row[0] + 1.0]
            for j, y in enumerate(script, 1):
                cur.append(min(row[j - 1] + _syl_cost(ch, y), row[j] + 1.0, cur[j - 1] + 0.9))
            row = cur
        if 1 - min(row) / len(p) < 0.5:
            out.append((g[0]["start"], g[-1]["end"], " ".join(w["word"] for w in g)[:60]))
    return out


def _drop_precursors(merged, words, outs):
    """
    고른 클립 중 '바로 다음 클립 앞부분을 먼저 해 본 것'을 뺀다 ('감속기 넣어본 SPG의 표 | 로봇에 감속기를 넣어본 에스피지에 별표 쳐').
    대본 말로 짝지어진 비율이 반 이상이면 진짜 문장이라 건드리지 않는다.
    """
    def sound(a, b):
        return "".join(_sound_syllables(w["word"]) for w in words if a - 0.02 <= (w["start"] + w["end"]) / 2 <= b + 0.02)
    keep = []
    for i, m in enumerate(merged):
        if i + 1 < len(merged):
            p = sound(m[0], m[1])
            f = "".join(sound(x[0], x[1]) for x in merged[i + 1:i + 3])[:int(len(p) * 1.6) + 6]
            got = sum(len(_sound_syllables(w["word"])) for w in outs
                      if w.get("_w", -1) >= 0 and m[0] <= (w["start"] + w["end"]) / 2 <= m[1])
            if len(p) >= 4 and got * 2 < len(p) and f:
                row = [0.0] * (len(f) + 1)
                for ch in p:
                    cur = [row[0] + 1.0]
                    for j, y in enumerate(f, 1):
                        cur.append(min(row[j - 1] + _syl_cost(ch, y), row[j] + 1.0, cur[j - 1] + 0.9))
                    row = cur
                if 1 - min(row) / len(p) >= 0.65:
                    continue
        keep.append(m)
    return keep


def _owner_word(p, first, last, c):
    return next(w for w in range(c["a"], c["b"] + 1) if first[w] <= p <= last[w])


SHORT_ENDS = {"있어", "있지", "있다", "없어", "없지", "했어", "했지", "됐어", "됐지", "같아", "거야", "거지", "이야"}


def _say_as_heard(u, out, used, words, c, T, first, last, redo, pair, S, syl):
    """
    대본과 다르게 말한 부분은 말한 대로 자막에 쓴다 (C4624 손편집: 대본 '진짜 돈 냄새 나는' → 말한 대로 '돈 냄새가 진동하는').
    잘 맞은 낱말들 사이에서, 말한 음절이 대본보다 2 이상 많으면 잘못 들은 게 아니라 다르게 말한 것으로 본다.
    """
    pos, hit = 0, {}
    for wi, w in enumerate(u["words"]):
        n = len(w["syl"])
        hit[wi] = sum(1 for i in range(pos, pos + n) if i in pair and _syl_cost(S[i][0], syl[T[pair[i]]]) <= 0.25) / max(1, n); pos += n
    strong = [x for x in out if hit.get(x["_w"], 0) >= 0.6]
    own = {}                                             # 대본 낱말 → 짝지어진 들린 낱말들
    pos = 0
    for wi, w in enumerate(u["words"]):
        own[wi] = sorted({_owner_word(T[pair[i]], first, last, c) for i in range(pos, pos + len(w["syl"])) if i in pair})
        pos += len(w["syl"])
    # 대본 한 낱말 자리에 여러 낱말을 말함 ('집어줄' → '집어서 알려줄')
    for x in list(out):
        k = x["_w"]
        if k < 0 or u["words"][k]["opt"] or len(own.get(k) or []) < 2 or own[k] in [own.get(k - 1), own.get(k + 1)]:
            continue
        said = [w for w in range(own[k][0], own[k][-1] + 1) if redo.get(w, 1 << 30) > c["b"] and not words[w].get("weak")]
        if len(said) >= 2 and sum(last[w] - first[w] + 1 for w in said) >= len(u["words"][k]["syl"]) + 2 \
                and not set(said) & {w for j, o in own.items() if j != k for w in o}:
            out = [o for o in out if o is not x] + [{"word": words[w]["word"], "start": words[w]["start"],
                                                     "end": words[w]["end"], "_w": k} for w in said]
    for x, y in zip(strong, strong[1:]):
        mid = [k for k in range(x["_w"] + 1, y["_w"])]
        if not own[x["_w"]] or not own[y["_w"]] or any(u["words"][k]["opt"] for k in mid):
            continue
        said = [w for w in range(max(own[x["_w"]]) + 1, min(own[y["_w"]]))
                if redo.get(w, 1 << 30) > c["b"] and not words[w].get("weak")]
        ns, nh = sum(len(u["words"][k]["syl"]) for k in mid), sum(last[w] - first[w] + 1 for w in said)
        if not said or not mid:
            continue
        if not ns + 2 <= nh <= ns + 6:                  # 짧게 들린 건 잘못 들은 것일 때가 많아 대본대로
            # 길이는 비슷해도 소리가 거의 다 다르면 다르게 말한 것 (C4645 '콕 집어서 알려주고' → '싹 다 그냥 떠먹여주고')
            ok = sum(hit[k] * len(u["words"][k]["syl"]) for k in mid)
            if ns < 6 or nh < 6 or nh < 0.7 * ns or nh > ns + 6 or ok > 0.3 * ns:
                continue
        out = [o for o in out if o["_w"] not in mid]
        out += [{"word": words[w]["word"], "start": words[w]["start"], "end": words[w]["end"], "_w": mid[min(k, len(mid) - 1)]}
                for k, w in enumerate(said)]
        for w in said:
            used.update(range(first[w] - T[0], last[w] - T[0] + 1))
    # 끝맺음을 짧게 바꿔 말함 (C4645 대본 '담고 있는 거지' → '담고 있어')
    if strong and own[strong[-1]["_w"]]:
        x = strong[-1]
        mid = list(range(x["_w"] + 1, len(u["words"])))
        said = [w for w in range(max(own[x["_w"]]) + 1, c["b"] + 1) if not words[w].get("weak")]
        ns, nh = sum(len(u["words"][k]["syl"]) for k in mid), sum(last[w] - first[w] + 1 for w in said)
        if len(mid) >= 2 and len(said) == 1 and 2 <= nh <= ns - 2 and ns <= 6 and not any(u["words"][k]["opt"] for k in mid) \
                and re.sub(r"[^가-힣]", "", words[said[0]]["word"]) in SHORT_ENDS \
                and words[said[0]]["start"] - words[said[0] - 1]["end"] < 0.3:
            w = said[0]
            out = [o for o in out if o["_w"] not in mid] + [{"word": words[w]["word"], "start": words[w]["start"],
                                                             "end": words[w]["end"], "_w": mid[0]}]
            used.update(range(first[w] - T[0], last[w] - T[0] + 1))
    out.sort(key=lambda o: (o["start"], o["_w"]))
    return out, used


def _trace_unit(u, c, words, first, last, syl, sub, ins, redo):
    """고른 구간과 대본 구절을 음절로 맞춰서, 자막 낱말(대본 글자·말한 시각)과 앞뒤로 덜 말한 음절 수를 구한다."""
    T = list(range(first[c["a"]], last[c["b"]] + 1))
    S = [(ch, wi) for wi, w in enumerate(u["words"]) for ch in w["syl"]]
    n, m = len(S), len(T)
    D = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        D[i][0] = D[i - 1][0] + (OPT_MISS if u["words"][S[i - 1][1]]["opt"] else 1.0)
    for j in range(1, m + 1):
        D[0][j] = D[0][j - 1] + ins[T[j - 1]]
    jump: dict[tuple[int, int], int] = {}
    ends = {last[w] - T[0] + 1: words[w]["end"] for w in range(c["a"], c["b"] + 1)}
    owner = [w for w in range(c["a"], c["b"] + 1) for _ in range(first[w], last[w] + 1)]
    for i in range(1, n + 1):
        dele = OPT_MISS if u["words"][S[i - 1][1]]["opt"] else 1.0
        jv, js, jt = 1e9, 0, 0.0
        for j in range(1, m + 1):
            D[i][j] = min(D[i - 1][j - 1] + sub(S[i - 1][0], syl[T[j - 1]]), D[i - 1][j] + dele, D[i][j - 1] + ins[T[j - 1]])
            if jv + JUMP_COST + JUMP_LATE * i < D[i][j] and words[owner[j - 1]]["end"] - jt <= JUMP_SEC:
                D[i][j] = jv + JUMP_COST + JUMP_LATE * i; jump[i, j] = js
            if j in ends and (D[i][j] <= jv or ends[j] - jt > JUMP_SEC):
                jv, js, jt = D[i][j], j, ends[j]
    pair, i, j = {}, n, m
    while i and j:
        dele = OPT_MISS if u["words"][S[i - 1][1]]["opt"] else 1.0
        if (i, j) in jump:
            j = jump[i, j]
            continue
        if abs(D[i][j] - D[i - 1][j - 1] - sub(S[i - 1][0], syl[T[j - 1]])) < 1e-9:
            pair[i - 1] = j - 1; i -= 1; j -= 1
        elif abs(D[i][j] - D[i - 1][j] - dele) < 1e-9:
            i -= 1
        else:
            j -= 1
    heard = [0, 0]
    good = {i for i, jj in pair.items() if sub(S[i][0], syl[T[jj]]) <= 0.45}
    # 구간 앞·뒤 끝에 낀 옆 구절 말 떼기: 대본에서 못 들은 음절보다 훨씬 긴 말이면 잘못 들은 게 아니라 남의 말이다
    hits: dict[int, int] = {}
    for i in good:
        w = _owner_word(T[pair[i]], first, last, c)
        hits[w] = hits.get(w, 0) + 1
    gw = {w for w, k in hits.items() if k * 3 >= last[w] - first[w] + 1}     # 세 음절 중 하나는 맞아야 맞은 낱말 ('그러니까' ≠ '빌리티야')
    # 끝에서 쉬었다가 '다시 시작한 말'에 억지로 걸친 것은 이 구절이 아니다
    while len(gw) > 1:
        e = max(gw)
        if e in redo and redo[e] > c["b"] and words[e]["start"] - words[max(w for w in gw if w < e)]["end"] > 0.3:
            gw.discard(e)
        else:
            break
    # 건너뛴 뒤 끝에 붙은 말이 대본과 제대로 안 맞으면(뒤 문장 첫말을 끌어다 쓴 것) 이 구절이 아니다
    #   ('60% 넘게 [열려 있어]' 를 못 말했는데 12초 뒤 '이 히든 종목' 을 '열려 있어' 자리에 맞추던 것)
    order = sorted(gw)
    for x, y in zip(order[::-1][1:], order[::-1]):
        if words[y]["start"] - words[x]["end"] > 1.0:
            late = [w for w in order if w >= y]
            strict = sum(1 for i, jj in pair.items() if _owner_word(T[jj], first, last, c) in late and sub(S[i][0], syl[T[jj]]) <= 0.25)
            if strict < 0.6 * sum(last[w] - first[w] + 1 for w in late):
                gw -= set(late)
            break
    if gw:
        gi = sorted(i for i in good if _owner_word(T[pair[i]], first, last, c) in gw)
        for side, lost in ((0, gi[0]), (1, n - 1 - gi[-1])):
            edge = list(range(c["a"], min(gw))) if side == 0 else list(range(c["b"], max(gw), -1))
            while edge:
                # 맞은 낱말부터 이 끝 낱말까지 사이의 제일 긴 쉼 (한 번이라도 쉬었으면 옆 구절이다)
                run = sorted(edge + [min(gw) if side == 0 else max(gw)])
                gap = max(words[y]["start"] - words[x]["end"] for x, y in zip(run, run[1:]))
                if gap <= 0.35 and sum(last[w] - first[w] + 1 for w in edge) <= lost + 1:
                    break
                edge.pop(0)
                c["a" if side == 0 else "b"] += 1 if side == 0 else -1
        # 반대로 끝말을 못 찾았는데 쉼 없이 이어진 그만한 길이의 말이 있으면 잘못 들은 끝말로 보고 구간에 넣는다
        for side, lost in ((0, gi[0]), (1, n - 1 - gi[-1])):
            wi = c["a"] if side == 0 else c["b"]
            room = lost + 1 - (sum(last[w] - first[w] + 1 for w in range(c["a"], min(gw))) if side == 0 else
                               sum(last[w] - first[w] + 1 for w in range(max(gw) + 1, c["b"] + 1)))
            got = 0
            while lost:
                nb = wi + (-1 if side == 0 else 1)
                if not 0 <= nb < len(words):
                    break
                gap = words[wi]["start"] - words[nb]["end"] if side == 0 else words[nb]["start"] - words[wi]["end"]
                k = last[nb] - first[nb] + 1
                if gap > 0.12 or got + k > room or got + k < 0:
                    break
                got += k; wi = nb
            if got:
                c["a" if side == 0 else "b"] = wi
        heard = [sum(last[w] - first[w] + 1 for w in range(c["a"], min(gw))),
                 sum(last[w] - first[w] + 1 for w in range(max(gw) + 1, c["b"] + 1))]
    pair = {i: jj for i, jj in pair.items() if first[c["a"]] <= T[jj] <= last[c["b"]]}
    good = {i for i in good if i in pair}                # 떼어낸 끝 낱말에 우연히 맞은 글자를 '말했다'로 세지 않게
    # 음절 시각 (낱말 시간을 음절 수로 나눔)
    def t_at(jj, end=False):
        p = T[jj]
        wi = _owner_word(p, first, last, c)
        w, k = words[wi], last[wi] - first[wi] + 1
        return w["start"] + (w["end"] - w["start"]) * (p - first[wi] + (1 if end else 0)) / k
    out, used = [], set()
    pos = 0
    for wi, w in enumerate(u["words"]):
        idx = range(pos, pos + len(w["syl"])); pos += len(w["syl"])
        js = [pair[i] for i in idx if i in pair]
        hit = sum(1 for i in idx if i in good) / max(1, len(w["syl"]))
        # 찾기 표시 안 말(opt)은 그 자리에서 정말 그렇게 들렸을 때만 대본 글자로, 나머지 대본 말은 잘못 들렸어도 대본 글자로 쓴다
        src = sorted({_owner_word(T[jj], first, last, c) for jj in js})
        said = "".join(_sound_syllables(words[x]["word"]) for x in src)
        part = w["opt"] and bool(said) and len(said) >= 2 and len(said) <= 0.6 * len(w["syl"]) and said in w["syl"]
        if js and (hit >= 0.5 or part if w["opt"] else (hit >= 0.34 or len(js) * 2 >= len(w["syl"]))):
            text = w["word"]
            if w["opt"]:
                if all(redo.get(x, 1 << 30) <= c["b"] for x in src):
                    continue                             # 바로 다시 말해서 소리를 뺄 앞부분
                if part:
                    text = " ".join(words[x]["word"] for x in src)      # 'SPG감속기' 중 '감속기' 만 말함 → 말한 만큼만
            out.append({"word": text, "start": t_at(min(js)), "end": t_at(max(js), True), "_w": wi})
            used.update(range(min(js), max(js) + 1))
    out, used = _say_as_heard(u, out, used, words, c, T, first, last, redo, pair, S, syl)
    # 맨 앞 검색어(조사 없음)만 따로 말하고 한참(0.9초) 쉬었으면 문장이 아니다 → 문장 첫말부터
    k = 0
    while k < len(out) and u["words"][out[k]["_w"]]["opt"]:
        k += 1
    if 0 < k < len(out) and out[0]["_w"] == 0 and not _has_particle(out[k - 1]["word"]) \
            and out[k]["start"] - out[k - 1]["end"] > 0.9:
        c["a"] = next(w for w in range(c["a"], c["b"] + 1) if words[w]["end"] > out[k]["start"] + 0.01)
        out = out[k:]
    # 구간 가운데서 인식이 놓친 대본 말은 두 단어까지 채운다 ('[한] 명만 마음을') — 앞뒤 끝은 안 채움(말 안 했을 수 있음)
    fill = []
    for x, y in zip(out, out[1:]):
        lost = [k for k in range(x["_w"] + 1, y["_w"]) if not u["words"][k]["opt"]]
        if 0 < len(lost) <= 2:
            fill += [{"word": u["words"][k]["word"], "start": x["end"], "end": max(x["end"], min(y["start"], x["end"] + 0.3)),
                      "_w": k} for k in lost]
    out += fill
    # 첫 낱말 하나만 못 들었고 나머지는 다 맞으면 첫 낱말도 채운다 (끝은 채우지 않는다)
    if out and out[0]["_w"] == 1 and not u["words"][0]["opt"] and len(out) == len(u["words"]) - 1 and len(out) >= 4:
        out.insert(0, {"word": u["words"][0]["word"], "start": out[0]["start"], "end": out[0]["start"], "_w": 0})
    req = [i for i in range(n) if not u["words"][S[i][1]]["opt"]]
    head = next((k for k, i in enumerate(req) if i in good), len(req))
    tail = next((k for k, i in enumerate(reversed(req)) if i in good), len(req))
    # 대본에 없지만 이 구간에서 말한 낱말: 짧은 것(음·덧붙인 말)은 들린 대로 남기고,
    # 네 음절 넘게 끼어든 말('망했다 다시')은 엔지로 보고 소리까지 뺀다
    extra, cut = [], set()
    for wi in range(c["a"], c["b"] + 1):
        if redo.get(wi, 1 << 30) <= c["b"]:
            continue
        js = [p - T[0] for p in range(first[wi], last[wi] + 1)]
        if sum(1 for jj in js if jj in used) * 2 < len(js):
            if extra and extra[-1][-1] == wi - 1:
                extra[-1].append(wi)
            else:
                extra.append([wi])
    for g in extra:
        if sum(last[w] - first[w] + 1 for w in g) >= 4 and g[0] > c["a"] and g[-1] < c["b"]:
            cut.update(g)
        else:
            out += [{"word": words[w]["word"], "start": words[w]["start"], "end": words[w]["end"], "_w": -1} for w in g if not words[w]["weak"]]
    out.sort(key=lambda w: (w["start"], w["_w"]))
    for k, w in enumerate(out):
        w["_n"] = k
    done = {w["_w"] for w in out}
    tail_opt, head_opt = [], []
    for wi in range(len(u["words"]) - 1, -1, -1):
        if wi in done or not u["words"][wi]["opt"]:
            break
        tail_opt.insert(0, u["words"][wi])
    for wi in range(len(u["words"])):
        if wi in done or not u["words"][wi]["opt"]:
            break
        head_opt.append(u["words"][wi])
    return {"out": out, "cut": cut, "tail_opt": tail_opt, "head_opt": head_opt, "tail_lost": max(0, tail - 1 - heard[1]), "edge": max(0, head - 1 - heard[0]) + max(0, tail - 1 - heard[1])}


def select_script_takes(keep_ranges, segments, script_text, head_trim=0.0, tail_trim=0.0,
                        last_complete=True, marked_script=""):
    """
    대본 기준으로 NG 테이크를 정리한다.

    같은 문장을 여러 번 찍으면 지금까지는 전부 남았다. 대본 단어열과
    인식 단어열을 전체 정렬(DP)해서, 대본을 한 번 읽는 데 실제로 쓰인
    단어만 남기고 나머지 테이크·잡담 클립은 버린다.
    반환: (새 keep_ranges, 새 segments, 통계 dict)
    대본과 너무 안 맞으면(다른 영상 대본 등) 원본 그대로 돌려준다.
    last_complete: 구절마다 끝까지 말한 마지막 테이크를 통째로 (pick_sentence_takes). 못 맞추면 예전 방식으로.
    marked_script: 찾기 표시 안 말까지 든 대본(parse_broll_script(marks=True)) — 없으면 script_text
    """
    if last_complete:
        got = pick_sentence_takes(keep_ranges, segments, marked_script or script_text)
        got[2].pop("spans", None); got[2].pop("lost_tail", None)
        if got[2].get("applied"):
            return got
    # 대본의 (삐) 같은 괄호 지시문은 말할 내용이 아니라 빼고 맞춘다 (C4595: '삐' 클립이 남았음)
    script_original, sent_of = [], []      # sent_of: 대본 단어마다 몇 번째 문장인지 (. ? ! · 줄 끝)
    _sid = 0
    for _line in re.sub(r"\([^()]{0,20}\)", " ", script_text).splitlines():
        _toks = [w for w in _line.split() if _norm_token(w)]
        for _k, _w in enumerate(_toks):
            script_original.append(_w); sent_of.append(_sid)
            if _w.endswith((".", "?", "!")) or _k == len(_toks) - 1:
                _sid += 1
    script_tokens = [_norm_token(w) for w in script_original]
    import bisect
    starts = [ks for ks, _ke, _s, _e in keep_ranges]
    def clip_of(t):
        i = bisect.bisect_right(starts, t) - 1
        if 0 <= i < len(keep_ranges) and keep_ranges[i][0] - 0.05 <= t <= keep_ranges[i][1] + 0.05:
            return i
        return -1
    spoken = []          # (정규화 토큰, 클립번호, 시작, 끝, 원본 단어)
    for seg in segments:
        for w in seg.get("words") or []:
            tok = _norm_token(w.get("word", ""))
            if tok:
                ci = clip_of((w["start"] + w["end"]) / 2)
                if ci >= 0:
                    spoken.append((tok, ci, w["start"], w["end"], w))
    spoken.sort(key=lambda x: x[2])
    if not script_tokens or not spoken:
        return keep_ranges, segments, {"applied": False}
    n, m = len(spoken), len(script_tokens)
    if n * m > 4_000_000:            # 너무 길면 정렬 비용이 커서 건너뜀
        return keep_ranges, segments, {"applied": False, "reason": "too_long"}

    def match_score(a, b):
        if a == b:
            return 2.0
        if a in b or b in a:
            return 1.0
        # 숫자·영문 섞인 토큰은 부분 일치로 본다
        common = len(set(a) & set(b))
        return 0.5 if common >= max(2, min(len(a), len(b)) - 1) else -1.0

    SKIP_SPOKEN = -0.35   # NG 테이크 단어 건너뛰기 (싸게)
    SKIP_SCRIPT = -1.6    # 대본 단어 빠뜨리기 (비싸게)
    # 테이크 갈아타기 벌점 (사용자 보고 2026-12, C4595 프로그램 결과 vs 완성본):
    # 단어마다 따로 고르면 같은 문장을 여러 번 찍었을 때 '로봇 관절을 통째로'(1번 테이크)
    # + '만드는'(2번) + '삼현이랑'(3번)처럼 문장 중간에 테이크를 갈아타서, 엔지 조각이 섞이고
    # 멀쩡한 테이크 끝부분(작게 말한 말끝)이 잘려 나갔다. 건너뛰기를 '새로 시작할 때마다'
    # 벌점을 줘서 한 테이크를 끝까지 이어 쓰는 쪽을 고르게 한다 (affine gap).
    # 그냥 건너뛰기 시작은 조금만, '클립 중간에서' 건너뛰기 시작(그 클립 뒷말을 버리고 다른 테이크로
    # 넘어감)은 크게 벌점. 통째로 버리는 클립(NG 테이크)은 클립 경계에서 건너뛰니 벌점이 작다.
    GAP_OPEN = -0.3
    GAP_OPEN_IN_CLIP = -1.5
    NEG = -1e18
    # M: 마지막이 대본과 짝짓기/대본 건너뛰기, S: 마지막이 인식 단어 건너뛰기
    prevM = [SKIP_SCRIPT * j for j in range(m + 1)]
    prevS = [NEG] * (m + 1)
    backM, backS = [], []  # 행마다 선택 기록
    for i in range(1, n + 1):
        curM = [NEG] * (m + 1)
        curS = [NEG] * (m + 1)
        curS[0] = SKIP_SPOKEN * i            # 맨 앞 잡담은 벌점 없이
        rowM = bytearray(m + 1)              # 0=M에서 대각 1=S에서 대각 2=M에서 대본건너뜀 3=S에서 대본건너뜀
        rowS = bytearray(m + 1)              # 0=M에서 새로 건너뛰기 1=S에서 이어 건너뛰기
        a = spoken[i - 1][0]
        bonus = i * 0.0005                   # 같은 문장을 여러 번 찍었으면 뒤 테이크를 선호
        open_pen = GAP_OPEN + (GAP_OPEN_IN_CLIP if i >= 2 and spoken[i - 1][1] == spoken[i - 2][1] else 0.0)
        # 클립 맨 끝 단어가 대본 단어의 앞 절반도 안 되면('삼현이랑' → '삼') 말하다 끊긴 것 →
        # 그 테이크를 고를 근거로 쓰지 않는다 (뒷부분만 다시 말한 테이크를 쓰게)
        cut_off = i == n or spoken[i][1] != spoken[i - 1][1]
        for j in range(1, m + 1):
            pm, ps = prevM[j - 1], prevS[j - 1]
            if pm >= ps:
                diag, dsrc = pm, 0
            else:
                diag, dsrc = ps, 1
            b_tok = script_tokens[j - 1]
            if cut_off and a != b_tok and b_tok.startswith(a) and len(a) * 2 <= len(b_tok):
                diag += bonus
            else:
                diag += match_score(a, b_tok) + bonus
            lm, ls = curM[j - 1], curS[j - 1]
            if lm >= ls:
                left, lsrc = lm + SKIP_SCRIPT, 2
            else:
                left, lsrc = ls + SKIP_SCRIPT, 3
            if diag >= left:
                curM[j] = diag; rowM[j] = dsrc
            else:
                curM[j] = left; rowM[j] = lsrc
            opn = prevM[j] + SKIP_SPOKEN + (open_pen if j < m else 0.0)   # 맨 뒤 잡담은 벌점 없이
            ext = prevS[j] + SKIP_SPOKEN
            if ext >= opn:
                curS[j] = ext; rowS[j] = 1
            else:
                curS[j] = opn; rowS[j] = 0
        backM.append(rowM); backS.append(rowS)
        prevM, prevS = curM, curS
    # 역추적: 대본과 짝지어진 spoken 단어 표시
    aligned = [False] * n
    aligned_word = [""] * n   # 짝지어진 대본 단어 (자막 글자는 대본대로, 시간은 실제 발화)
    aligned_idx = [-1] * n
    i, j = n, m
    matched = 0
    state = 0 if prevM[m] >= prevS[m] else 1
    while i > 0 and j > 0:
        if state == 0:
            r = backM[i - 1][j]
            if r < 2:
                if match_score(spoken[i - 1][0], script_tokens[j - 1]) > 0:
                    aligned[i - 1] = True
                    aligned_word[i - 1] = script_original[j - 1]
                    aligned_idx[i - 1] = j - 1
                    matched += 1
                i -= 1; j -= 1
                state = r
            else:
                j -= 1
                state = r - 2
        else:
            r = backS[i - 1][j]
            i -= 1
            state = 1 if r == 1 else 0
    # ── 클립을 넘어 다시 시작한 경우 (C4615 '9월' | '9월 9점 원만 뚫어주면') ──
    # 짧은 클립(3단어 이하)을 통째로 짝지었는데 바로 다음 클립이 같은 말로 다시 시작하고 그 말은 짝이 없으면,
    # 앞 클립은 말하다 끊은 엔지 → 짝을 뒤 클립으로 옮긴다 (사용자 완성본도 앞 '9월'을 잘라냄)
    by_clip: dict[int, list[int]] = {}
    for _i in range(n):
        by_clip.setdefault(spoken[_i][1], []).append(_i)
    _clips = sorted(by_clip)
    for _a, _b in zip(_clips, _clips[1:]):
        A, Bw = by_clip[_a], by_clip[_b]
        if not (1 <= len(A) <= 3) or not all(aligned[x] for x in A) or len(Bw) <= len(A):
            continue
        if spoken[Bw[0]][2] - spoken[A[-1]][3] > 3.0:
            continue
        if all(spoken[A[k]][0] == spoken[Bw[k]][0] and not aligned[Bw[k]] for k in range(len(A))):
            for k in range(len(A)):
                x, y = A[k], Bw[k]
                aligned[y], aligned_word[y], aligned_idx[y] = True, aligned_word[x], aligned_idx[x]
                aligned[x], aligned_word[x], aligned_idx[x] = False, "", -1
    if last_complete:
        _last_complete_takes(spoken, script_tokens, sent_of, aligned, aligned_word, aligned_idx,
                             script_original, match_score)
        matched = sum(aligned)
    coverage = matched / max(m, 1)
    if coverage < 0.35:
        return keep_ranges, segments, {"applied": False, "coverage": coverage,
            "spoken": n, "script_tokens": m, "matched": matched,
            "clips_before": len(keep_ranges)}
    # 클립별로 정렬된 단어 구간만 남긴다
    clip_span: dict[int, list[float]] = {}
    clip_words: dict[int, list[dict]] = {}
    # 다시 시작하며 겹친 조각의 시간 구간 (클립번호 -> [(조각 시작, 조각 끝,
    # 다음 정렬 단어 시작, 직전 단어 끝)]). 자막에서만 빼면 소리가 클립에
    # 남으므로, 아래에서 클립 구간에서도 이 조각만 도려낸다.
    frag_spans: dict[int, list[tuple]] = {}
    # 남긴 클립 안의 말은 전부 자막에 넣는다 (정렬 안 된 '안·열·한' 같은
    # 단어를 빼면 자막이 비고 싱크가 틀어진다). 정렬된 단어는 대본 글자로 교체.
    kept_ci = {ci for (tok, ci, ws, we, w), ok in zip(spoken, aligned) if ok}
    # 다시 시작하며 겹친 조각(예: "주가" 뒤 "주가가", "반" 뒤 "반토막")을 찾는다.
    # 자막에서 빼는 것만으로는 부족하다: 클립 구간이 정렬 단어 기준이라
    # 조각이 첫 정렬 단어 앞 0.6초 안에 있으면 소리가 그대로 남는다.
    # 그래서 같은 클립 안 조각은 구간을 기록해 아래에서 소리도 도려낸다.
    # 조각이 연달아 붙은 경우("주 주가 주가가")도 같은 패턴이라, 다음 정렬
    # 단어와 겹치는 정렬 안 된 앞 단어까지 조각에 포함한다.
    frag_idx: set[int] = set()
    for idx, ((tok, ci, ws, we, w), ok) in enumerate(zip(spoken, aligned)):
        if ok or idx + 1 >= n or not aligned[idx + 1]:
            continue
        ntok, nci, nws = spoken[idx + 1][0], spoken[idx + 1][1], spoken[idx + 1][2]
        if not (tok in ntok or ntok in tok):
            continue
        frag_idx.add(idx)
        if ci not in kept_ci or nci != ci:
            continue
        start, j = ws, idx - 1
        while (j >= 0 and not aligned[j] and spoken[j][1] == ci
               and (spoken[j][0] in ntok or ntok in spoken[j][0])):
            frag_idx.add(j)
            start, j = spoken[j][2], j - 1
        prev_end = spoken[j][3] if j >= 0 and spoken[j][1] == ci else None
        frag_spans.setdefault(ci, []).append((start, we, nws, prev_end))
    # ── 대본 다른 자리 말 · 다시 시작한 조각 (사용자 보고 2026-12, C4595) ──
    # 남긴 클립 안에서 대본과 짝지어지지 않은 말 중, 대본에 있는 단어로 된 1~5단어 묶음은
    #  ① 바로 앞/뒤 대본 문장을 다시 말한 조각('넷째, 로봇 | 넷째, 근육이랑', '맡은 | 맡은 LG이노텍을',
    #     '중국이 앞서가도, | 중국이 앞서가도,') → 자막에서 빼고 소리도 도려낸다
    #  ② 대본 다른 자리의 종목 이름이 끼어든 것('HL만도 근데…', '연기금 HL만도 연기금이') → 자막에서만 뺀다
    #     (인식 힌트로 넣은 대본 이름을 쉬는 곳·웅얼거린 곳에 지어 넣는 경우)
    # 대본에 없는 말(애드립·인식 변형 '자근')은 예전처럼 둔다.
    script_vocab = set(script_tokens)

    def _in_vocab(t: str) -> bool:
        return t in script_vocab or (len(t) >= 2 and any(t in v or v in t for v in script_vocab if len(v) >= 2))

    idx = 0
    while idx < n:
        if aligned[idx] or spoken[idx][1] not in kept_ci or idx in frag_idx:
            idx += 1
            continue
        ci = spoken[idx][1]
        e = idx
        while e + 1 < n and not aligned[e + 1] and spoken[e + 1][1] == ci and e + 1 not in frag_idx and e + 1 - idx < 5:
            e += 1
        run = list(range(idx, e + 1))
        toks = [spoken[k][0] for k in run]
        if sum(1 for t in toks if _in_vocab(t)) >= max(1, 0.6 * len(toks)):
            nxt = [spoken[j][0] for j in range(e + 1, min(n, e + 15)) if aligned[j] and spoken[j][1] == ci][:8]
            prv = [spoken[j][0] for j in range(idx - 1, max(-1, idx - 15), -1) if aligned[j] and spoken[j][1] == ci][:8]
            near = nxt + prv
            again = sum(1 for t in toks if any(t in v or v in t for v in near)) >= max(1, 0.6 * len(toks))
            frag_idx.update(run)                      # 자막에서 뺀다 (①·② 모두)
            if again:                                 # ① 다시 말한 조각 → 소리도 도려낸다
                ws0, we0 = spoken[idx][2], spoken[e][3]
                nj = next((j for j in range(e + 1, n) if spoken[j][1] == ci and aligned[j]), None)
                nws = spoken[nj][2] if nj is not None else keep_ranges[ci][1]
                pj = next((j for j in range(idx - 1, -1, -1) if spoken[j][1] == ci), None)
                prev_end = spoken[pj][3] if pj is not None and pj not in run else None
                frag_spans.setdefault(ci, []).append((ws0, we0, nws, prev_end))
        idx = e + 1

    prev_aligned = -1
    unaligned_since: list[int] = []   # 직전 정렬 단어 뒤, 정렬 안 된 단어들의 클립번호
    unaligned_refs: list = []         # 그 단어들의 자막 단어(dict) — 잘못 들은 말을 대본 글자로 바꿀 때
    for idx, ((tok, ci, ws, we, w), ok) in enumerate(zip(spoken, aligned)):
        if ok and ci in kept_ci:
            # 정렬된 두 단어 사이에서 대본이 빠뜨린 단어 수와, 같은 클립에서 정렬 안 된(잘못 들은)
            # 단어 수가 똑같으면 1:1 로 대본 글자로 바꾼다 (C4595: '끝이'→'장치까지', '리벤'→'위는',
            # '로 해냈어'→'98%를 해냈어'). 수가 다르면 예전처럼 둔다(애드립일 수 있음).
            _miss = list(range(prev_aligned + 1, aligned_idx[idx]))
            _refs = [r for r in unaligned_refs if r is not None and r[0] == ci]
            if prev_aligned >= 0 and 0 < len(_miss) <= 3 and len(_refs) == len(_miss) \
                    and len(_refs) == len(unaligned_refs) \
                    and not any(MARK_WORD in script_original[x] for x in _miss):   # 찾기 표시 말은 안 바꿔 넣음
                for (_c, d), miss in zip(_refs, _miss):
                    d["word"] = script_original[miss]
                    d["aligned"] = True
            # 대본에 있는데 자막에서 빠진 단어를 앞 단어 뒤에 채워 넣는다.
            # 단, 연속 4개 이상 빠졌으면 건너뛴 문장·정렬 점프로 보고 채우지 않는다
            # (말하지 않은 문장이 통째로 유령 자막이 되고 한 조각이 30자를 넘었다).
            # 같은 클립 안에 정렬 안 된 단어가 그 자리에 이미 있으면(인식 변형
            # '자근'·'PIM을' 등) 그만큼은 이미 자막에 있는 것으로 보고 중복 삽입하지 않는다.
            missing = list(range(prev_aligned + 1, aligned_idx[idx]))
            if 0 < len(missing) <= 3:
                already = sum(1 for uci in unaligned_since if uci == ci)
                for miss in missing[already:]:
                    if MARK_WORD in script_original[miss]:
                        continue                  # 찾기 표시 안 말은 대본으로 채워 넣지 않는다 (말한 것만)
                    clip_words.setdefault(ci, []).append(
                        {"word": script_original[miss], "start": ws, "end": ws})
        if ok:
            prev_aligned = aligned_idx[idx]
            unaligned_since = []
            unaligned_refs = []
        else:
            unaligned_since.append(ci)
        _d = None
        if ci in kept_ci and idx not in frag_idx:
            _d = {"word": (aligned_word[idx] or w["word"]) if ok else w["word"],
                  "start": ws, "end": we, "aligned": bool(ok)}
            clip_words.setdefault(ci, []).append(_d)
        if not ok:
            unaligned_refs.append((ci, _d) if _d is not None else None)
        if not ok:
            continue
        span = clip_span.setdefault(ci, [ws, we])
        span[0] = min(span[0], ws); span[1] = max(span[1], we)
    new_ranges = []
    new_segments = []
    new_ci = []
    cursor_us = 0
    for ci, (ks, ke, _s, _e) in enumerate(keep_ranges):
        if ci not in clip_span:
            continue
        a, b = clip_span[ci]
        # 클립 앞뒤에 긴 NG·잡담·쉼(0.6초 초과)이 붙어 있으면 그 부분만 잘라낸다.
        # (이어 붙이기 기준 0.75초보다 낮게 잡아야 0.63~0.73초 쉼이 사각지대로 남지 않는다)
        ns = ks if a - ks <= 0.6 else max(ks, a - 0.15)
        ne = ke if ke - b <= 0.6 else min(ke, b + 0.15)
        if ne - ns < 0.05:
            continue
        # 겹친 조각(restart_frag) 구간만 클립에서 도려낸다. 그 외 중간
        # NG는 건드리지 않는다(넓게 자르면 이어진 OK 클립이 깨진다).
        # 자르는 위치는 이웃 단어와의 중간점, 단 앞/뒤 여유(head/tail_trim,
        # 음수=여유)보다 더 남기지는 않고 이웃 단어를 씹지도 않는다.
        pieces = [(ns, ne)]
        for fws, fwe, nws, prev_end in frag_spans.get(ci, []):
            cut = []
            for ps, pe in pieces:
                if fwe <= ps or fws >= pe:
                    cut.append((ps, pe)); continue
                if prev_end is not None:
                    left_end = max(prev_end, min((prev_end + fws) / 2,
                                                 prev_end - tail_trim))
                    if left_end - ps >= 0.05:
                        cut.append((ps, min(left_end, pe)))
                right_start = min(nws, max((fwe + nws) / 2, nws + head_trim))
                if pe - right_start >= 0.05:
                    cut.append((max(right_start, ps), pe))
            pieces = cut
        for ns, ne in pieces:
            seg_words = [w for w in clip_words.get(ci, [])
                         if ns - 0.01 <= w["start"] and w["end"] <= ne + 0.01]
            if ci in frag_spans and not seg_words:
                continue    # 조각만 있던 빈 조각 클립은 만들지 않는다
            dur_us = sec_to_us(ne - ns)
            new_ranges.append((ns, ne, cursor_us, cursor_us + dur_us))
            cursor_us += dur_us
            seg = {"words": seg_words, "start": ns, "end": ne,
                   "text": " ".join(w["word"] for w in seg_words)}
            new_segments.append(seg)
            new_ci.append(ci)
    if not new_ranges:
        return keep_ranges, segments, {"applied": False, "coverage": coverage}
    # 원본에서 가까운 클립끼리는 하나로 이어 붙인다 (잘게 쪼개진 클립 방지,
    # 자막도 클립 경계에 덜 끊겨 싱크가 안정된다). 사이 쉼 0.75초 이하만.
    # 단, 사이에 잘라낸 NG·잡담 단어가 있으면 이어 붙이지 않는다.
    # 붙이면 잘라낸 구간이 통째로 다시 포함돼 자막에 없는 NG 소리가 남는다.
    ng_spans = [(ws, we) for (tok, ci, ws, we, w), ok in zip(spoken, aligned) if not ok]
    merged_ranges, merged_segments = [], []
    last_ci = -10
    for (ks, ke, _s, _e), seg, ci in zip(new_ranges, new_segments, new_ci):
        gap_has_ng = merged_ranges and any(
            ws < ks - 0.01 and we > merged_ranges[-1][1] + 0.01
            for ws, we in ng_spans)
        if (merged_ranges and ci == last_ci + 1 and not gap_has_ng
                and ks - merged_ranges[-1][1] <= 0.75):
            pks, _pke, _ps, _pe = merged_ranges[-1]
            merged_ranges[-1] = (pks, ke, 0, 0)
            mseg = merged_segments[-1]
            mseg["words"] = mseg["words"] + seg["words"]
            mseg["end"] = ke
            mseg["text"] = " ".join(w["word"] for w in mseg["words"])
        else:
            merged_ranges.append((ks, ke, 0, 0))
            merged_segments.append(seg)
        last_ci = ci
    # 긴 클립 안에 쉼(마 뜨는 구간)이 있으면 그 자리에서 나눠 쉼을 뺀다.
    # 기준 0.6초: 이어 붙이기가 0.75초 이하 간격을 붙이므로, 나누기 기준이
    # 그보다 높으면(예전 0.8초) 붙인 쉼 0.63~0.73초가 그대로 남는 사각지대가 생긴다.
    # 나눈 뒤에는 다시 이어 붙이는 단계가 없어 쉼이 되돌아오지 않는다.
    split_ranges, split_segments = [], []
    for (ks, ke, _s, _e), seg in zip(merged_ranges, merged_segments):
        ws = sorted(seg.get("words") or [], key=lambda w: w["start"])
        cuts = [(ks, ke, ws)]
        if ws:
            parts, cur_ws, cur_start = [], [ws[0]], ks
            for prev_w, w in zip(ws, ws[1:]):
                # 쉼에서 나누되, 숫자와 단위 사이('82만 | 원까지')는 나누지 않는다 — 자막이 '82만 / 원까지'로 갈라졌다 (C4615)
                if w["start"] - prev_w["end"] > 0.6 and not _num_unit_pair(prev_w["word"], w["word"]):
                    parts.append((cur_start, prev_w["end"] + 0.1, cur_ws))
                    cur_start, cur_ws = max(ks, w["start"] - 0.1), []
                cur_ws.append(w)
            parts.append((cur_start, ke, cur_ws))
            cuts = parts
        for ns, ne, pws in cuts:
            if ne - ns < 0.05:
                continue
            split_ranges.append((ns, ne, 0, 0))
            split_segments.append({"words": pws, "start": ns, "end": ne,
                "text": " ".join(w["word"] for w in pws)})
    merged_ranges, merged_segments = split_ranges, split_segments
    cursor = 0
    final_ranges = []
    for ks, ke, _s, _e in merged_ranges:
        # draft 영상 클립은 프레임 스냅된 길이로 쌓인다. 자막 타임라인도
        # 같은 스냅 기준으로 계산해야 뒤로 갈수록 밀리지 않는다.
        ks, ke = snap_to_frame(ks), snap_to_frame(ke)
        dur = sec_to_us(ke) - sec_to_us(ks)
        final_ranges.append((ks, ke, cursor, cursor + dur)); cursor += dur
    return final_ranges, merged_segments, {
        "applied": True, "coverage": coverage,
        "kept_clips": len(final_ranges),
        "dropped_clips": len(keep_ranges) - len(set(new_ci)),
        "restart_frags": sum(len(v) for v in frag_spans.values()),
        "spoken": n, "script_tokens": m, "matched": matched,
        "clips_before": len(keep_ranges),
    }


def dedupe_takes_no_script(keep_ranges, segments):
    """대본이 없을 때: 뒤에서 같은 말을 다시 한 클립이 있으면 앞 테이크를 버린다.
    (마지막 테이크만 남기기 — 같은 문장을 여러 번 찍은 경우)"""
    import bisect, difflib
    starts = [ks for ks, _ke, _s, _e in keep_ranges]
    clip_text = [""] * len(keep_ranges)
    for seg in segments:
        ws = seg.get("words") or []
        if not ws:
            continue
        t = (ws[0]["start"] + ws[-1]["end"]) / 2
        i = bisect.bisect_right(starts, t) - 1
        if 0 <= i < len(keep_ranges):
            clip_text[i] = (clip_text[i] + " " + seg.get("text", "")).strip()
    norm = [re.sub(r"[^0-9A-Za-z가-힣]", "", t) for t in clip_text]
    drop = set()
    for i, a in enumerate(norm):
        if len(a) < 6:
            continue
        for j in range(i + 1, min(len(norm), i + 25)):
            b = norm[j]
            if len(b) < 6:
                continue
            if a == b or b.startswith(a) or difflib.SequenceMatcher(None, a, b).ratio() >= 0.85:
                drop.add(i)
                break
    if not drop:
        return keep_ranges, segments, {"applied": False}
    new_ranges, cursor = [], 0
    kept_src = []
    for i, (ks, ke, _s, _e) in enumerate(keep_ranges):
        if i in drop:
            continue
        dur = sec_to_us(ke - ks)
        new_ranges.append((ks, ke, cursor, cursor + dur)); cursor += dur
        kept_src.append((ks, ke))
    new_segments = []
    for seg in segments:
        ws = seg.get("words") or []
        if not ws:
            continue
        t = (ws[0]["start"] + ws[-1]["end"]) / 2
        if any(ks - 0.05 <= t <= ke + 0.05 for ks, ke in kept_src):
            new_segments.append(seg)
    return new_ranges, new_segments, {"applied": True,
        "kept_clips": len(new_ranges), "dropped_clips": len(drop)}


def _is_name_call(words: list[dict]) -> bool:
    """'바로 씨메스로보틱스야' 처럼 종목 이름만 부르는 클립인가. 손편집본은 전부 '바로~~ / ○○야!' 로 나눈다."""
    ws = [w["word"].strip(",.?!~ ") for w in words]
    return len(ws) == 2 and ws[0] == "바로" and len(ws[1]) >= 4 and ws[1].endswith("야") \
        and not ws[1].endswith(("거야", "때문이야", "이거야", "그거야"))


def subtitle_chunks_for_timeline(segments: list[dict],
                                 keep_ranges: list[tuple[float, float, int, int]],
                                 max_chars: int = MAX_SUBTITLE_CHARS,
                                 script_text: str = "",
                                 stats: dict | None = None) -> list[dict]:
    """
    최종 자막 목록 생성 (draft 텍스트 트랙 + SRT 공용).

    ★ 자막은 영상 클립 경계를 절대 넘지 않는다.
      촬영 중 같은 문장을 여러 번 말한 엔지컷("삼성이" / "삼성" / "삼성이 주가" ...)이
      각각 별도 클립이 되는데, 클립마다 그 클립에서 실제로 말한 내용이
      자기 자막으로 붙어야 나중에 테이크를 골라내는 편집이 가능하다.

    ★ 자막은 언제나 한 줄이다 (줄바꿈 없음).
      한 클립 안에서는 문장 단위로 여러 조각으로 끊는다 — 손편집본 기준
      클립당 평균 2.2개, 조각 하나가 0.27~1.83초, 글자 수 9자 안팎.

    - 각 단어는 겹침이 가장 큰 클립 하나에 배정
    - 한 클립 안에서 같은 말을 반복(더듬기·다시 말하기)하면 한 번만 남김
    - 클립 안에서만 한국어 문장/어미 경계로 max_chars(±3) 분할
    - 클립의 자막들은 클립 시작~끝을 빈틈없이 채움 (조각 경계는 실제 발화 시각)
    - 말이 없는 클립은 자막 없음
    - 대본(script_text)이 있으면 클립마다 대본의 해당 구간에 정렬해
      철자 교정 + 인식이 놓친 말을 대본대로 채움 (엔지컷은 부풀리지 않음)
    반환: [{"start_us": int, "end_us": int, "text": str}, ...]
    """

    stream = build_word_stream(segments)
    mapped = map_words_to_timeline(stream, keep_ranges)
    if not mapped:
        return []

    script_words, script_sent = build_script_index(script_text) if script_text.strip() else ([], [])
    script_norm = [_norm_token(w) for w in script_words] if script_words else []
    near, total_fixed = 0, 0

    # 클립별로 단어를 모은다 (자막이 클립을 넘지 않도록)
    per_clip: dict[int, list[dict]] = {}
    for w in mapped:
        per_clip.setdefault(w["clip"], []).append(w)

    out = []
    # ★ 영상 클립 전체를 순회한다 (말이 인식된 클립만이 아니라)
    #   → 클립 하나도 빠짐없이 자막이 붙고, 자막 길이 합 = 영상 클립 길이가 된다.
    for ci, (_ks, _ke, clip_start, clip_end) in enumerate(keep_ranges):
        words = per_clip.get(ci, [])
        if not words:
            # 말이 없는 클립에는 자막을 아예 만들지 않는다 ("..." 표시 없음)
            continue

        # 자막이 뜨는 시각은 대본 보정 전, 실제로 말한 시각 기준
        first_spoken = int(words[0].get("tl_start", clip_start))
        # 마지막 인식 단어 뒤에 남은 클립 시간 = 인식이 놓쳤을 수 있는 말의 길이
        tail_room = max(0, clip_end - max(w.get("tl_end", 0) for w in words))

        # ★ 같은 말을 여러 번 해도 전부 그대로 남긴다 (사용자 요청:
        #   "앞에 자막이 나왔다고 뒤에 안 나오는 게 아니라 다시 나와야 해")
        #   예전의 중복 제거(dedupe_clip_words)는 이 요청으로 뺐다.

        # 대본 참고: 이 클립이 대본의 어느 부분인지 찾아, 그 대본 문장 그대로 자막을 만든다
        if script_norm and words:
            words, near, fixed = align_clip_to_script(words, script_words, script_norm,
                                                      near, sent_of=script_sent,
                                                      tail_room_us=tail_room)
            total_fixed += fixed

        if not words:
            continue

        # ── 클립 안에서 문장 단위로 끊는다 (손편집본과 동일) ──────
        # 손편집본 기준: 클립당 자막 평균 2.2개, 한 조각 0.27~1.83초, 글자 9자 안팎.
        # 자막은 클립 경계를 넘지 않고, 조각은 전부 한 줄이다.
        groups = [[words[0]], words[1:]] if _is_name_call(words) else chunk_words_korean(words, max_chars)
        # 클립이 짧으면 조각 수를 줄인다 — 0.07초짜리 자막이 우수수 지나가지 않게
        if groups:
            groups = limit_groups(groups, max(1, (clip_end - clip_start) // MIN_SHOW_US))
        if not groups:
            continue

        # ── 조각별 표시 구간 ──────────────────────────────
        # ★ 첫 자막은 원칙적으로 클립 시작에 붙인다(손편집본과 동일). 다만 클립이
        #   시작되고 한참(LEAD_SNAP_US 이상) 뒤에야 말이 나오면 그때 띄운다.
        # 마지막 조각은 클립 끝까지 이어져 자막바가 중간에 사라지지 않게 한다.
        # 조각 경계는 실제 발화 시각을 따라가되, 각 조각이 최소 MIN_SHOW_US 는
        # 떠 있도록 앞뒤로 밀어준다 (클립에 자리가 있을 때만).
        LEAD_SNAP_US = 400_000        # 0.4초 안에 말이 시작되면 그냥 클립 시작에 붙인다
        n_g = len(groups)
        if first_spoken - clip_start <= LEAD_SNAP_US:
            first_start = clip_start                  # 바로 말함 → 클립 시작에 붙임
        else:
            # 앞이 길게 비어 있음 → 말하는 시각에 띄운다 (뒤 조각 자리는 남겨둠)
            first_start = min(first_spoken,
                              max(clip_start, clip_end - n_g * MIN_SHOW_US))
            first_start = max(snap_us_to_frame(first_start), clip_start)
        # 조각 경계는 실제 발화 시작 시각 그대로 (최소 표시시간으로 밀면 싱크가 틀어진다)
        bounds = [first_start]
        for g in groups[1:]:
            b = snap_us_to_frame(g[0].get("tl_start", bounds[-1] + FRAME_US))
            b = min(max(b, bounds[-1] + FRAME_US), clip_end - FRAME_US)
            bounds.append(b)
        bounds.append(clip_end)

        name_call = _is_name_call(words)
        clip_out: list[dict] = []
        for gi, g in enumerate(groups):
            s, e = bounds[gi], bounds[gi + 1]
            text = strip_periods(" ".join(w["word"] for w in g))
            if name_call:                      # '바로~~' / '씨메스로보틱스야!'
                text = "바로~~" if gi == 0 else text.rstrip("!?") + "!"
            elif not out and gi == 0 and text in ("잠깐,", "잠깐"):
                text = "잠깐!"                 # 영상 첫마디 — 손편집본은 전부 느낌표
            if not text:                       # 빈 조각은 자막을 만들지 않는다 ("..." 안 씀)
                continue
            if e - s < MIN_DUR_US and clip_out:
                # 자리가 부족하면 직전 자막에 합치고, 그 자리까지 직전 자막이 이어받는다
                clip_out[-1]["text"] += " " + text
                clip_out[-1]["end_us"] = e
                continue
            clip_out.append({"start_us": s, "end_us": e, "text": text})

        if not clip_out:                       # 글자가 하나도 없으면 그 클립엔 자막 없음
            continue

        # ── 클립 경계 강제 정합 ────────────────────────────
        # 이 클립의 자막들은 반드시 first_start ~ clip_end 를 빈틈없이 채운다.
        clip_out[0]["start_us"] = first_start      # 말을 시작한 시각에 첫 자막이 뜬다
        for a, b in zip(clip_out, clip_out[1:]):
            a["end_us"] = b["start_us"]
        clip_out[-1]["end_us"] = clip_end
        # ★ 글자 수에 비해 너무 짧게 스쳐 지나가는 조각을 늘려준다
        clip_out = fit_chunk_durations(clip_out, first_start, clip_end)
        out.extend(clip_out)

    if stats is not None:
        stats["corrected"] = total_fixed
    # 자막은 영상 클립 경계를 지킨다(클립 2개면 자막도 2개로 끊는다).
    # 자막 후처리(중복 합치기·끝음절 흡수)는 넣지 않는다 — 인식 결과 그대로.
    return out


# 끝을 길게 끄는 말 — 받아쓰기는 다음 말 시작을 0.3초쯤 이르게 적는다
_DRAWN_END = re.compile(r"(니깐|니까|까지|면|링크|다가|지만|면서|랑)$")


def settle_subtitle_bounds(chunks: list[dict], keep_ranges, audio) -> int:
    """
    클립 안에서 자막이 바뀌는 자리를 앞말 소리가 줄어든 데로 옮긴다. 반환: 옮긴 수.
    받아쓰기는 다음 낱말의 시작을 0.1~0.4초 이르게 적어서 자막이 말보다 먼저 바뀌었다. 손편집본 3편(C4624·C4645·C4646)은
    같은 경계 132곳 중 112곳을 뒤로(중앙 0.2초, '…테니깐~' 처럼 끌면 0.3~0.4초) 밀었다. 손편집과의 차이 0.175 → 0.06초.
    """
    if audio is None or len(audio) < WHISPER_SR:
        return 0
    import numpy as np
    fr = audio[:len(audio) // 160 * 160].reshape(-1, 160)
    db = 10 * np.log10(np.maximum(np.convolve((fr * fr).mean(axis=1), np.ones(5) / 5, "same"), 1e-10))
    moved = 0
    for ks, _ke, ts, te in keep_ranges:
        mine = [c for c in chunks if ts <= c["start_us"] < te]
        want = []
        for x, y in zip(mine, mine[1:]):
            t = ks + (y["start_us"] - ts) / 1e6
            drawn = bool(_DRAWN_END.search(x["text"].rstrip(",.?!~ ")))
            mid, pull, reach = (0.28, 1.5, 0.5) if drawn else (0.13, 1.0, 0.4)
            if x["text"] == "바로~~":                     # 제일 길게 끈다 → 이름 첫소리 바로 앞의 꺼진 데 (손편집 +0.4초)
                mid, pull, reach = 0.45, 0.6, min(0.9, (y["end_us"] - y["start_us"]) / 1e6 - 0.4)
            lv = db[int(t * 100):int((t + reach) * 100)]
            if not len(lv):
                want.append(y["start_us"])
                continue
            k = int(np.argmin(lv + pull * np.abs(np.arange(len(lv)) / 100 - mid) * 100))
            while k > 0 and lv[k - 1] <= lv[k]:
                k -= 1
            want.append(snap_us_to_frame(y["start_us"] + k * 10_000))
        # 뒤에서부터: 다음 자막이 너무 짧아지지 않게 (밀기 전 자리보다 앞으로는 안 감)
        lim = te
        for y, w in zip(mine[:0:-1], want[::-1]):
            w = max(min(w, snap_us_to_frame(lim - MIN_SHOW_US)), y["start_us"])
            moved += w > y["start_us"]
            lim = y["start_us"] = w
        for x, y in zip(mine, mine[1:]):
            x["end_us"] = y["start_us"]
    return moved


def subtitle_coverage_report(chunks: list[dict],
                             keep_ranges: list[tuple[float, float, int, int]]) -> tuple[int, int]:
    """
    영상 클립 하나하나에 대해 '그 위 자막들의 길이 합 == 영상 클립 길이' 인지 확인.
    반환: (길이가 정확히 일치하는 클립 수, 전체 클립 수)
    """
    ok = 0
    for _ks, _ke, ts, te in keep_ranges:
        covered = sum(min(c["end_us"], te) - max(c["start_us"], ts)
                      for c in chunks
                      if c["start_us"] < te and c["end_us"] > ts)
        if covered == te - ts:
            ok += 1
    return ok, len(keep_ranges)

def _make_text_material(text_id: str, text: str, task_id: str = "") -> dict:
    """자막 텍스트 material (CapCut 8.7.0 호환)"""
    # G마켓 산스 TTF Bold, 크기 11, 배경 활성화
    content_obj = {
        "styles": [{
            "fill": {"content": {"solid": {"color": [1.0, 1.0, 1.0, 1.0]}}, "color": [1.0, 1.0, 1.0, 1.0]},
            "font": {"id": "", "path": "", "title": "G마켓 산스 TTF Bold", "url": ""},
            "range": [0, len(text)],
            "size": 11.0,
            "bold": True, "italic": False,
            "letter_spacing": 0.0, "line_spacing": 0.02, "underline": False,
        }],
        "text": text,
    }
    return {
        "id": text_id,
        "type": "text",
        "recognize_task_id": task_id,
        "name": text[:20] if text else "",
        "recognize_text": "",
        "recognize_model": "",
        "punc_model": "",
        "content": json.dumps(content_obj, ensure_ascii=False),
        "base_content": "",
        "words": {"start_time": [], "end_time": [], "text": []},
        "current_words": {"start_time": [], "end_time": [], "text": []},
        "global_alpha": 1.0,
        "combo_info": {"text_templates": []},
        "caption_template_info": {
            "resource_id": "", "third_resource_id": "", "resource_name": "",
            "category_id": "", "category_name": "", "effect_id": "",
            "request_id": "", "path": "", "is_new": False, "source_platform": 0
        },
        "layer_weight": 1,
        "letter_spacing": 0.0,
        "text_curve": None,
        "text_loop_on_path": False,
        "offset_on_path": 0.0,
        "enable_path_typesetting": False,
        "text_exceeds_path_process_type": 0,
        "text_typesetting_paths": None,
        "text_typesetting_paths_file": "",
        "text_typesetting_path_index": 0,
        "line_spacing": 0.02,
        "has_shadow": False,
        "shadow_color": "", "shadow_alpha": 0.9, "shadow_smoothing": 0.45,
        "shadow_distance": 0.0, "shadow_point": {"x": 0.6364, "y": -0.6364},
        "shadow_angle": -45.0,
        "shadow_thickness_projection_enable": False,
        "shadow_thickness_projection_angle": 0.0,
        "shadow_thickness_projection_distance": 0.0,
        "border_alpha": 1.0, "border_color": "", "border_width": 0.0, "border_mode": 0,
        "style_name": "",
        "text_color": "#ffffff", "text_alpha": 1.0,
        "font_name": "GmarketSansTTFBold", "font_title": "G마켓 산스 TTF Bold", "font_size": 11.0,
        "font_path": "", "font_id": "", "font_resource_id": "",
        "initial_scale": 1.0, "font_url": "",
        "typesetting": 0, "alignment": 1, "line_feed": 1,
        "use_effect_default_color": True,
        "is_rich_text": False,
        "shape_clip_x": False, "shape_clip_y": False,
        "ktv_color": "", "text_to_audio_ids": [],
        "bold_width": 0.0, "italic_degree": 0,
        "underline": False, "underline_width": 0.05, "underline_offset": 0.22,
        "sub_type": 0, "check_flag": 7, "text_size": 11,
        "font_category_name": "", "font_source_platform": 0,
        "font_third_resource_id": "", "font_category_id": "",
        "add_type": 1, "operation_type": 0, "recognize_type": 0,
        "fonts": [],
        "background_color": "#000000", "background_alpha": 0.8, "background_style": 1,
        "background_round_radius": 0.3, "background_width": 0.0, "background_height": 0.0,
        "background_vertical_offset": 0.0, "background_horizontal_offset": 0.0,
        "background_fill": "",
        "single_char_bg_enable": False, "single_char_bg_color": "", "single_char_bg_alpha": 1.0,
        "single_char_bg_round_radius": 0.3, "single_char_bg_width": 0.0,
        "single_char_bg_height": 0.0, "single_char_bg_vertical_offset": 0.0,
        "single_char_bg_horizontal_offset": 0.0,
        "font_team_id": "", "tts_auto_update": False,
        "text_preset_resource_id": "", "group_id": "",
        "preset_id": "", "preset_name": "", "preset_category": "",
        "preset_category_id": "", "preset_index": 0, "preset_has_set_alignment": False,
        "force_apply_line_max_width": False,
        "language": "", "relevance_segment": [], "original_size": [],
        "fixed_width": -1.0, "fixed_height": -1.0, "line_max_width": 0.82,
        "oneline_cutoff": False, "cutoff_postfix": "",
        "subtitle_template_original_fontsize": 0.0, "subtitle_keywords": None,
        "inner_padding": -1.0, "multi_language_current": "none",
        "source_from": "", "is_lyric_effect": False, "lyric_group_id": "",
        "lyrics_template": {"resource_id": "", "resource_name": "", "panel": "", "effect_id": "", "path": "", "category_id": "", "category_name": "", "request_id": ""},
        "is_batch_replace": False, "is_words_linear": False,
        "ssml_content": "", "subtitle_keywords_config": None,
        "sub_template_id": -1, "translate_original_text": "",
    }


def _make_text_segment(seg_id: str, text_mat_id: str, start_us: int, end_us: int,
                       transform_y: float = -0.6907, render_index: int = 15000) -> dict:
    """자막 트랙 세그먼트 (CapCut 8.7.0 호환)"""
    dur = end_us - start_us
    return {
        "id": seg_id,
        "material_id": text_mat_id,
        "source_timerange": None,
        "target_timerange": {"start": start_us, "duration": dur},
        "render_timerange": {"start": 0, "duration": 0},
        "desc": "",
        "state": 0,
        "speed": 1.0,
        "is_loop": False,
        "is_tone_modify": False,
        "reverse": False,
        "intensifies_audio": False,
        "cartoon": False,
        "volume": 1.0,
        "last_nonzero_volume": 1.0,
        "clip": {
            "scale": {"x": 1.11, "y": 1.11},
            "rotation": 0.0,
            "transform": {"x": 0.0, "y": transform_y},
            "flip": {"vertical": False, "horizontal": False},
            "alpha": 1.0,
        },
        "uniform_scale": {"on": True, "value": 1.0},   # 크기는 clip.scale 에만 (캡컷 방식)
        "extra_material_refs": [],
        "render_index": render_index,
        "keyframe_refs": [],
        "enable_lut": False,
        "enable_adjust": False,
        "enable_hsl": False,
        "visible": True,
        "group_id": "",
        "enable_color_curves": True,
        "enable_hsl_curves": True,
        "track_render_index": 1,
        "hdr_settings": None,
        "enable_color_wheels": True,
        "track_attribute": 0,
        "is_placeholder": False,
        "template_id": "",
        "enable_smart_color_adjust": False,
        "template_scene": "default",
        "common_keyframes": [],
        "caption_info": None,
        "responsive_layout": {
            "enable": False, "target_follow": "",
            "size_layout": 0, "horizontal_pos_layout": 0, "vertical_pos_layout": 0
        },
        "enable_color_match_adjust": False,
        "enable_color_correct_adjust": False,
        "enable_adjust_mask": False,
        "raw_segment_id": "",
        "lyric_keyframes": None,
        "enable_video_mask": True,
        "digital_human_template_group_id": "",
        "color_correct_alg_result": "",
        "source": "segmentsourcenormal",
        "enable_mask_stroke": False,
        "enable_mask_shadow": False,
        "enable_color_adjust_pro": False,
    }


def get_video_resolution(video_path: Path) -> tuple[int, int]:
    """원본 영상의 실제 해상도 (실패 시 1920x1080)"""
    try:
        cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0",
               "-show_entries", "stream=width,height", "-of", "json", str(video_path)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        stream = json.loads(r.stdout)["streams"][0]
        return int(stream["width"]), int(stream["height"])
    except Exception:
        return 1920, 1080


# 캔버스 비율 프리셋: (width, height, 자막 y 위치, 자막 권장 글자 수)
#   sub_chars = 그 비율에서 자막 한 줄이 화면을 안 넘고 읽기 좋은 글자 수.
#   세로(숏츠)는 폭이 좁아 짧게, 가로(롱폼)는 폭이 넓어 길게 잡는다.
#   (max_sub_chars 를 0 이하로 주면 이 값을 자동으로 쓴다)
CANVAS_PRESETS = {
    # 숏츠 sub_chars=10 — 손편집본(5ec41315) 자막 글자 수 중앙 9자 / 상위10% 12자 기준
    # 자막 y: 사용자 실제 프로젝트(자막 104개 전부) 값 -0.1941 (화면 위에서 1146px, 약 60%) — 2026-12
    #   (예전 기본 -0.35). 화면의 '자막 위치 Y'(캡컷 위치 숫자, 기본 -373)로 바꿀 수 있고 차트 배치도 따라간다
    "9:16":  {"width": 1080, "height": 1920, "subtitle_y": -0.1941, "sub_chars": 10},  # 숏츠 (기본)
    "16:9":  {"width": 1920, "height": 1080, "subtitle_y": -0.6907, "sub_chars": 20},  # 가로
}


def resolve_sub_chars(max_sub_chars: int, ratio: str) -> int:
    """max_sub_chars 가 0 이하면 '자동' → 화면 비율에 맞는 권장 글자 수를 돌려준다."""
    if max_sub_chars and max_sub_chars > 0:
        return max_sub_chars
    preset = CANVAS_PRESETS.get(ratio, CANVAS_PRESETS["9:16"])
    return preset.get("sub_chars", MAX_SUBTITLE_CHARS)

# ══════════════════════════════════════════════════════════
# 템플릿(0731 프로젝트)에서 추출한 상단 제목 / 하단 날짜 스타일
# ══════════════════════════════════════════════════════════

TEMPLATE_FONT_PATH = "C:/Users/Lusey/AppData/Local/Microsoft/Windows/Fonts/GmarketSansTTFBold.ttf"

# 제목: 상단, 1줄 빨강 + 나머지 흰색, 그림자 있음
TITLE_STYLE = {
    "font_size": 15.0, "size": 15, "y": 0.614609283208847, "scale": 1.023456061119955,
    "line_spacing": 0.12, "check_flag": 39, "render_index": 14001, "track_render_index": 7,
}
# 날짜: 하단, 노란색 + 검정 외곽선
DATE_STYLE = {
    "font_size": 15.0, "size": 15, "y": -0.7106237025002258, "scale": 0.829706636769777,
    "line_spacing": 0.02, "check_flag": 15, "render_index": 14000, "track_render_index": 6,
    "color": [0.941176474094391, 1, 0], "hex": "#f0ff00", "stroke_width": 0.0599999986588955,
}

TITLE_RED = [1, 0, 0]
TITLE_WHITE = [1, 1, 1]

# 랜덤 효과로 사용할 등장 애니메이션 (사용자 즐겨찾기 목록)
# ※ '스크롤', '겹', '흔들림 플래시', '락 세로'는 템플릿에 사용 이력이 없어
#    resource_id를 알 수 없다. 해당 효과를 쓴 프로젝트를 주면 여기에 추가 가능.
# 템플릿에서 통째로 뽑아온 값 (path = 캡컷이 받아둔 효과 캐시 위치).
# path와 third_resource_id가 비어 있으면 캡컷이 효과를 못 찾아 그냥 넘어가는 경우가
# 있어서(= 효과가 간혹 안 들어감), 템플릿에 있던 값을 그대로 넣는다.
_EFF_CACHE = "C:/Users/Lusey/AppData/Local/CapCut/User Data/Cache/effect"
TEMPLATE_IN_ANIMATIONS = [
    {"name": "FF 안", "resource_id": "7211044701367964162",
     "third_resource_id": "7211044701367964162",
     "path": f"{_EFF_CACHE}/7211044701367964162/6a680c49cd11a05f3eb0e5a3fed165f7"},
    {"name": "스워시", "resource_id": "7274915008939561473",
     "third_resource_id": "7274915008939561473",
     "path": f"{_EFF_CACHE}/7274915008939561473/ecaffca7c7e1d7744fa296a29f65b366"},
    {"name": "패들링", "resource_id": "7227021042017899010",
     "third_resource_id": "7227021042017899010",
     "path": f"{_EFF_CACHE}/7227021042017899010/57a259c58a4daddacc897c75ec9c10a4"},
    {"name": "충돌", "resource_id": "7216282356447973890",
     "third_resource_id": "7216282356447973890",
     "path": f"{_EFF_CACHE}/7216282356447973890/8a2213baaae818dc449d13528ec9ec76"},
    {"name": "X 진동", "resource_id": "7223670693685105154",
     "third_resource_id": "7223670693685105154",
     "path": f"{_EFF_CACHE}/7223670693685105154/cde910202607be12ac747e2e76316e7f"},
    {"name": "펄스 줌", "resource_id": "7530463994486820097",
     "third_resource_id": "0",
     "path": f"{_EFF_CACHE}/7530463994486820097/c2223de4486ee5b2a5900d707e9a362b"},
    {"name": "퀀텀 셰이크", "resource_id": "7626732691261607189",
     "third_resource_id": "0",
     "path": f"{_EFF_CACHE}/7626732691261607189/364995ccf6a19b3fafa4183ef62a130c"},
    {"name": "락 3", "resource_id": "6781683302672634382",
     "third_resource_id": "6781683302672634382",
     "path": f"{_EFF_CACHE}/6781683302672634382/e2799421fc7fc57796222bd27966c812"},
]


def _split_title_lines(title_text: str) -> list[str]:
    """제목(썸네일)은 한 줄로 만든다. 여러 줄/여러 공백을 하나의 공백으로 합친다."""
    one = " ".join(title_text.replace("\r", " ").replace("\n", " ").split())
    return [one] if one else [title_text.strip()]


def _make_title_material(mat_id: str, title_text: str) -> dict:
    """
    상단 제목 텍스트 (템플릿 스타일 그대로).
    첫 줄은 빨강, 나머지 줄은 흰색.
    """
    lines = _split_title_lines(title_text)
    full = "\n".join(lines)

    shadow = [{
        "thickness_projection_angle": -45, "thickness_projection_enable": False,
        "diffuse": 0.04281949996948242, "alpha": 0.899999976158142,
        "distance": 4.999999523162842,
        "content": {"render_type": "solid", "solid": {"color": [0, 0, 0]}},
        "angle": -45, "thickness_projection_distance": 0,
    }]

    styles, pos = [], 0
    for i, ln in enumerate(lines):
        end = pos + len(ln) + (1 if i < len(lines) - 1 else 0)   # 개행 포함
        styles.append({
            "fill": {"content": {"render_type": "solid",
                                 "solid": {"color": TITLE_RED if i == 0 else TITLE_WHITE}}},
            "font": {"path": TEMPLATE_FONT_PATH, "id": ""},
            "size": TITLE_STYLE["size"], "shadows": shadow, "bold": True,
            "useLetterColor": True, "range": [pos, end],
        })
        pos = end

    content = {"styles": styles, "text": full}
    mat = _make_text_material(mat_id, full)
    mat.update({
        "content": json.dumps(content, ensure_ascii=False),
        "font_size": TITLE_STYLE["font_size"], "text_size": 30,
        "text_color": "#ffffff",
        "border_color": "#000000", "border_width": 0.08, "border_alpha": 1.0,
        "background_color": "#000000", "background_alpha": 1.0, "background_style": 0,
        "background_round_radius": 0.0, "background_height": 0.14, "background_width": 0.14,
        "line_spacing": TITLE_STYLE["line_spacing"], "alignment": 1, "line_max_width": 0.82,
        "font_path": TEMPLATE_FONT_PATH, "font_name": "", "font_title": "none",
        "has_shadow": True, "shadow_color": "#000000",
        "shadow_alpha": 0.8999999761581421, "shadow_angle": -45.0,
        "shadow_distance": 5.0, "shadow_smoothing": 0.7707509994506836,
        "check_flag": TITLE_STYLE["check_flag"], "add_type": 0,
    })
    return mat


def _make_date_material(mat_id: str, date_text: str) -> dict:
    """하단 날짜 텍스트 (노란색 + 검정 외곽선, 템플릿 스타일 그대로)."""
    content = {
        "styles": [{
            "fill": {"content": {"render_type": "solid", "solid": {"color": DATE_STYLE["color"]}}},
            "font": {"path": TEMPLATE_FONT_PATH, "id": ""},
            "strokes": [{"content": {"render_type": "solid", "solid": {"color": [0, 0, 0]}},
                         "width": DATE_STYLE["stroke_width"], "mode": 0}],
            "size": DATE_STYLE["size"], "useLetterColor": True,
            "range": [0, len(date_text)],
        }],
        "text": date_text,
    }
    mat = _make_text_material(mat_id, date_text)
    mat.update({
        "content": json.dumps(content, ensure_ascii=False),
        "font_size": DATE_STYLE["font_size"], "text_size": 30,
        "text_color": DATE_STYLE["hex"],
        "border_color": "#000000", "border_width": 0.08, "border_alpha": 1.0,
        "background_color": "#000000", "background_alpha": 1.0, "background_style": 0,
        "background_round_radius": 0.0, "background_height": 0.14, "background_width": 0.14,
        "line_spacing": DATE_STYLE["line_spacing"], "alignment": 1, "line_max_width": 0.82,
        "font_path": TEMPLATE_FONT_PATH, "font_name": "", "font_title": "none",
        "has_shadow": False,
        "check_flag": DATE_STYLE["check_flag"], "add_type": 0,
    })
    return mat


def _make_overlay_text_segment(seg_id: str, mat_id: str, start_us: int, end_us: int,
                               style: dict, anim_ref_id: str) -> dict:
    """제목/날짜용 텍스트 세그먼트 (템플릿의 위치·크기·렌더순서 그대로)."""
    seg = _make_text_segment(seg_id, mat_id, start_us, end_us,
                             transform_y=style["y"], render_index=style["render_index"])
    seg["clip"]["scale"] = {"x": style["scale"], "y": style["scale"]}
    seg["uniform_scale"] = {"on": True, "value": 1.0}
    seg["track_render_index"] = style["track_render_index"]
    seg["extra_material_refs"] = [anim_ref_id]
    return seg


def _make_sticker_animation(anim_id: str) -> dict:
    """제목/날짜 텍스트가 참조하는 빈 애니메이션 재료 (템플릿과 동일 구조)."""
    return {"id": anim_id, "type": "sticker_animation", "animations": [],
            "multi_language_current": "none"}


def _make_in_animation(anim_id: str, effect: dict, duration_us: int = 500_000) -> dict:
    """
    영상/이미지 클립에 넣을 등장 애니메이션 재료.
    템플릿(손편집본)에 들어있던 항목과 필드를 똑같이 맞춘다 — path/third_resource_id/
    source_platform/category(in_fav)가 빠지면 캡컷이 효과를 건너뛰는 경우가 있다.
    """
    return {
        "id": anim_id, "type": "sticker_animation", "multi_language_current": "none",
        "animations": [{
            "id": effect["resource_id"], "name": effect["name"],
            "type": "in", "category_id": "in_fav", "category_name": "in_fav",
            "resource_id": effect["resource_id"],
            "third_resource_id": effect.get("third_resource_id", "0"),
            "source_platform": 1,
            "path": effect.get("path", ""),
            "start": 0, "duration": duration_us,
            "anim_adjust_params": None, "platform": "all",
            "panel": "video", "material_type": "video",
            "request_id": "",
        }],
    }


# ── 자료화면 배치 기본값 ──
# scale은 템플릿 사진 29개의 중간값. 위치는 캡컷 화면에 표시되는 픽셀값으로 지정하며
# JSON에는 정규화 좌표로 변환해 넣는다 (정규화 = 픽셀 / (캔버스높이/2), 위쪽이 +).
# 이미지는 지금까지 쓰던 값 그대로, 영상은 조금 더 크게·아래로
MEDIA_PLACE       = {"scale": 0.790416, "x_px": 0.0, "y_px": -892.0}    # 이미지
MEDIA_PLACE_VIDEO = {"scale": 0.87,     "x_px": 0.0, "y_px": -1022.0}   # 영상


def _place_for(is_img: bool, canvas: dict) -> dict:
    """자료화면 배치값 (이미지/영상이 다르다) → 세그먼트에 넣을 형태로."""
    p = MEDIA_PLACE if is_img else MEDIA_PLACE_VIDEO
    nx, ny = _px_to_norm(p["x_px"], p["y_px"], canvas)
    return {"scale": p["scale"], "x": nx, "y": ny}


def assign_random_effects(segments: list[dict], effect_dur_sec: float,
                          seed: str = "") -> list[dict]:
    """
    자료화면 클립 '전부'에 랜덤 등장 효과를 넣는다 (몇 초마다가 아니라 하나하나 전부).
    - 바로 앞 클립과 같은 효과는 피한다
    - 클립보다 긴 효과는 클립 길이에 맞춘다
    - 같은 프로젝트 이름이면 항상 같은 결과 (다시 돌려도 안 바뀜)
    반환: 만들어진 애니메이션 재료 목록 (materials.material_animations 에 넣을 것)
    """
    if effect_dur_sec <= 0 or not segments:
        return []
    import random
    rnd = random.Random(seed)
    eff_us = sec_to_us(effect_dur_sec)
    out, last_pick = [], None
    for seg in segments:
        choices = [x for x in TEMPLATE_IN_ANIMATIONS if x["name"] != last_pick]
        eff = rnd.choice(choices or TEMPLATE_IN_ANIMATIONS)
        last_pick = eff["name"]
        anim_id = str(uuid.uuid4()).upper()
        dur = max(100_000, min(eff_us, seg["target_timerange"]["duration"]))
        out.append(_make_in_animation(anim_id, eff, dur))
        seg.setdefault("extra_material_refs", []).append(anim_id)
    return out


def _px_to_norm(x_px: float, y_px: float, canvas: dict) -> tuple[float, float]:
    """
    캡컷 위치(픽셀) → draft JSON 정규화 좌표.

    ★ 캡컷은 '화면 전체 크기'를 1.0 으로 잡는다 (화면 절반이 아니라).
      즉 1080x1920 에서 화면 안쪽이 -0.5 ~ +0.5 이고, y=-892px → -892/1920 = -0.4646.
      템플릿(손편집본)의 자료화면 y 중앙값이 -0.4775(= -917px)로 여기에 딱 맞는다.
      예전에는 절반(960)으로 나눠서 두 배로 내려가 화면 밖으로 나갔었다.
    """
    w = max(canvas.get("width", 1080), 1)
    h = max(canvas.get("height", 1920), 1)
    return x_px / w, y_px / h

# 배경제거 후 적용하는 '발광' 흰색 획 (템플릿에서 추출)
MATTING_STROKE_RESOURCE_ID = "7172498336719573505"
MATTING_STROKE_PATH = ("C:/Users/Lusey/AppData/Local/CapCut/User Data/Cache/effect/"
                       "7172498336719573505/84834161574d7f941e9120f2d8e78006")


def _make_matting(remove_bg: bool, stroke: bool, stroke_size: float = 0.15,
                  stroke_alpha: float = 0.6) -> dict:
    """
    캡컷 자체 배경제거(matting) 설정.

    ※ 지금은 쓰지 않는다. 캡컷의 배경제거는 캡컷이 직접 계산해 저장한 마스크 파일
      (matting/<해시>)이 있어야 화면이 나오는데, 프로그램이 만든 draft에는 그 파일이
      없어서 켜두면 검은 화면이 된다(캡컷에서 껐다 켜야 다시 계산됨).
      그래서 이미지는 make_cutout_png()로 우리가 직접 배경을 지워 넣는다.
      구조 참고용으로만 남겨둔다.

    flag: 0=없음, 1=배경제거만, 3=배경제거+획(발광)
    """
    mt = {
        "flag": 0, "path": "", "interactiveTime": [],
        "has_use_quick_brush": False, "strokes": [], "has_use_quick_eraser": False,
        "expansion": 0, "feather": 0, "reverse": False,
        "custom_matting_id": "", "enable_matting_stroke": False,
        "is_clould": False, "mask_video_path": "", "cloud_product_fps": 0.0,
    }
    if not remove_bg:
        return mt
    mt["flag"] = 3 if stroke else 1
    mt["custom_matting_id"] = str(uuid.uuid4()).upper()
    if stroke:
        mt["enable_matting_stroke"] = True
        mt["strokes"] = [{
            "resource_id": MATTING_STROKE_RESOURCE_ID,
            "third_resource_id": MATTING_STROKE_RESOURCE_ID,
            "source_platform": 1, "resource_name": "발광",
            "path": MATTING_STROKE_PATH,
            "color": [1.0, 1.0, 1.0, 1.0],          # 흰색
            "adjust_params": [
                {"name": "effects_adjust_size", "value": stroke_size,
                 "default_value": 0.3011000156402588},
                {"name": "effects_adjust_alpha", "value": stroke_alpha,
                 "default_value": 0.6},
            ],
        }]
    return mt


# 이미지로 취급할 확장자 (나머지는 영상으로 간주)
# 인터넷에서 받은 이미지 확장자 전부 (사용자 요청 2026-12: jfif 등). jpg/png 가 아니면 PNG 사본으로 바꿔 넣는다
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".heic", ".heif", ".tif", ".tiff", ".avif",
              ".jfif", ".jpe", ".pjpeg", ".pjp", ".apng", ".ico", ".dib"}
IMAGE_SOURCE_DUR_US = 10_800_000_000   # 이미지 material의 소스 길이 (3시간, CapCut 관례)
DEFAULT_IMAGE_DUR_SEC = 3.0            # 이미지 1장 타임라인 기본 노출 시간


def get_image_size(path: Path) -> tuple[int, int] | None:
    """이미지의 실제 픽셀 크기 (PIL로 직접 읽음). 실패하면 None."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            w, h = im.size
        if w and h and w > 0 and h > 0:
            return int(w), int(h)
    except Exception:
        pass
    return None


NORM_DIR = BASE_DIR / "outputs" / "normalized"   # 캡컷용으로 정리한 이미지 사본


def prepare_image_for_capcut(path: Path) -> Path:
    """
    캡컷에서 크기를 고칠 때 이미지가 찌그러지지 않게, 문제 있는 이미지만 깨끗한 PNG 사본으로 바꾼다.
    (사용자 보고 2026-12: '수정하려고 하면 찌그러져')
      - 회전 정보(EXIF)가 있는 사진: 픽셀은 세로인데 화면은 가로 → draft 에 적은 크기와 어긋남
      - 확장자와 실제 형식이 다른 파일(웹에서 받은 .jpg 가 사실 webp/avif): 크기를 못 읽으면
        1920x1080 으로 잘못 들어가 그 비율로 눌린다
    보통 jpg/png 는 원본 그대로 쓴다. 원본 파일은 건드리지 않는다.
    """
    if path.suffix.lower() not in IMAGE_EXTS or not path.exists():
        return path
    try:
        st = path.stat()
        key = hashlib.md5(f"{path}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()[:12]
    except OSError:
        return path
    out = NORM_DIR / f"{path.stem}_{key}.png"
    if out.exists():
        return out
    suf = path.suffix.lower()
    try:
        from PIL import Image, ImageOps
        with Image.open(path) as im:
            fmt = (im.format or "").upper()
            orient = 1
            try:
                orient = int(im.getexif().get(274, 1) or 1)
            except Exception:
                pass
            ext_ok = (fmt == "JPEG" and suf in (".jpg", ".jpeg")) or (fmt == "PNG" and suf == ".png")
            if orient == 1 and ext_ok:
                return path
            NORM_DIR.mkdir(parents=True, exist_ok=True)
            fixed = ImageOps.exif_transpose(im)
            fixed = fixed.convert("RGBA" if "A" in fixed.getbands() or fixed.mode == "P" else "RGB")
            fixed.save(out, "PNG")
            return out
    except Exception:
        pass
    # PIL 이 못 여는 형식(avif 등) → ffmpeg 로 PNG 변환
    try:
        NORM_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(path), "-frames:v", "1", str(out)],
                       capture_output=True, timeout=60)
        if out.exists() and out.stat().st_size > 0:
            return out
    except Exception:
        pass
    return path


def get_media_info(path: Path) -> tuple[int, int, float | None, bool]:
    """(width, height, duration_sec|None, is_image). 이미지는 duration None."""
    is_image = path.suffix.lower() in IMAGE_EXTS
    if is_image:
        # 이미지는 PIL로 실제 크기를 읽는다. ffprobe가 크기를 못 읽어 1920x1080으로
        # 잘못 잡히면, 캡컷이 그 비율로 이미지를 찌그러뜨리기 때문(모서리로 줄여도 유지).
        sz = get_image_size(path)
        w, h = sz if sz else get_video_resolution(path)
        return w, h, None, True
    w, h = get_video_resolution(path)
    try:
        dur = get_video_duration(path)
    except Exception:
        dur = None
    return w, h, dur, False


def _media_material_dict(material_id: str, path: Path, width: int, height: int,
                         source_dur_us: int, is_image: bool) -> dict:
    """영상/이미지 material dict (CapCut 8.7.0). 기존 비디오 material 구조와 동일, 타입만 분기."""
    p = str(path).replace("\\", "/")
    return {
        "id": material_id, "type": "photo" if is_image else "video",
        "path": p, "media_path": p,
        "duration": source_dur_us, "width": width, "height": height,
        "material_name": path.name,
        "category_id": "", "category_name": "local",
        "has_audio": (not is_image), "source": "none", "source_platform": 0,
        "is_ai_generate_content": False, "is_copyright": False,
        "is_text_edit_overdub": False, "is_unified_beauty_mode": False,
        "local_id": "", "local_material_id": "", "origin_material_id": "",
        "request_id": "", "team_id": "", "text_task_id": "",
        "audio_fade": None, "cartoon_path": "", "check_flag": 63,
        "crop": {"lower_left_x": 0.0, "lower_left_y": 1.0, "lower_right_x": 1.0, "lower_right_y": 1.0,
                 "upper_left_x": 0.0, "upper_left_y": 0.0, "upper_right_x": 1.0, "upper_right_y": 0.0},
        "crop_ratio": "free", "crop_scale": 1.0,
        "extra_type_option": 0, "formula_id": "", "freeze": None,
        "intensifies_audio_path": "", "material_id": material_id, "material_url": p,
        "matting": {"flag": 0, "has_use_quick_brush": False, "has_use_quick_eraser": False,
                    "interactiveTime": [], "path": "", "strokes": []},
        "object_locked": None,
        "picture_from": "none", "picture_set_category_id": "", "picture_set_category_name": "",
        "reverse_intensifies_path": "", "reverse_path": "", "smart_motion": None,
        "stable": {"matrix_path": "", "stable_level": 0, "time_range": {"duration": 0, "start": 0}},
        "text_camera_move": [],
        "video_algorithm": {"algorithms": [], "deflicker": None, "motion_blur_config": None,
                            "noise_reduction": None, "path": "", "time_range": None}
    }


def _media_segment_dict(seg_id: str, material_id: str, src_start_us: int, dur_us: int,
                        tl_start_us: int, is_image: bool,
                        place: dict | None = None) -> dict:
    """메인 트랙 영상/이미지 세그먼트 dict. place가 있으면 크기·위치를 통일한다."""
    sc = place["scale"] if place else 1.0
    px = place["x"] if place else 0.0
    py = place["y"] if place else 0.0
    return {
        "id": seg_id, "material_id": material_id,
        "source_timerange": {"start": src_start_us, "duration": dur_us},
        "target_timerange": {"start": tl_start_us, "duration": dur_us},
        "clip": {"alpha": 1.0, "flip": {"horizontal": False, "vertical": False},
                 "rotation": 0.0, "rotation3d": [], "scale": {"x": sc, "y": sc}, "transform": {"x": px, "y": py}},
        "cartoon": False, "enable_adjust": True, "enable_color_correct_adjust": False,
        "enable_color_curves": True, "enable_lut": True, "enable_smart_color_adjust": False,
        "extra_material_refs": [], "is_placeholder": False, "is_tone_modify": False,
        "last_nonzero_volume": 1.0, "render_index": 0, "reverse": False, "speed": 1.0,
        "template_id": "", "template_scene": "default", "track_attribute": 0, "track_render_index": 0,
        "type": "photo" if is_image else "video",
        # ★ uniform_scale 은 1.0 고정 — 크기는 clip.scale 에만. (캡컷이 직접 만든 자료는 늘 1.0)
        #   여기에 크기(0.79 등)를 같이 넣으면 캡컷에서 크기를 고칠 때 X·Y 가 따로 놀아 찌그러졌다 (사용자 보고 2026-12)
        "uniform_scale": {"on": True, "value": 1.0}, "visible": True,
        "volume": 0.0 if is_image else 1.0, "hdr_settings": None,
        "intensifies_audio": False, "loop": False,
    }


# ── 대본 [ ] 구간에 자료 겹쳐 넣기 ─────────────────────────────
# 사용자가 대본에서 [ ]로 감싼 부분의 자막이 나오는 동안 자료(영상·차트·이미지·기사)를
# 컷편집 영상 '위에' 겹쳐 넣는다. 자리(위치·크기)는 종류마다 정해 둔 것 중에서 고른다.
#
# scale = 캡컷 '크기'(1.0 = 100%), x_px / y_px = 캡컷 위치(px, 위쪽이 +)
# 사용자가 준 값 (2026-12): 차트 가운데 75/0/-17, 이미지 가운데 87/0/426, 차트 2개 칸.
# 아래 자리는 예전부터 쓰던 값(이미지 79/0/-892, 영상 87/0/-1022).
# 기사는 따로 받은 값이 없어 이미지와 같은 값을 쓴다.
BROLL_SLOTS: dict[str, dict] = {
    "video_bottom":   {"label": "영상 아래",        "scale": 0.87,     "x_px": 0.0, "y_px": -1022.0},
    "video_full":     {"label": "영상 전체화면",    "full": True},
    "chart_bottom":   {"label": "차트 아래 작게",   "scale": 0.790416, "x_px": 0.0, "y_px": -892.0},
    "chart_center":   {"label": "차트 가운데 크게", "scale": 0.75,     "x_px": 0.0, "y_px": -17.0},
    "chart_multi":    {"label": "차트 여러 개",     "multi": True},
    "image_bottom":   {"label": "이미지 아래",      "scale": 0.790416, "x_px": 0.0, "y_px": -892.0},
    "image_center":   {"label": "이미지 가운데",    "scale": 0.87,     "x_px": 0.0, "y_px": 426.0},
    "article_center": {"label": "기사 가운데",      "scale": 0.87,     "x_px": 0.0, "y_px": 426.0},
    "article_bottom": {"label": "기사 아래",        "scale": 0.790416, "x_px": 0.0, "y_px": -892.0},
}
# 차트 여러 개: 개수별 칸 위치. 사용자가 준 건 2개까지 — 3~8개는 받기 전까지 자동 배치(임시)
CHART_MULTI_SLOTS: dict[int, list[dict]] = {
    2: [{"scale": 0.59, "x_px": -261.0, "y_px": -758.0},
        {"scale": 0.59, "x_px": 272.0, "y_px": -834.0}],
}
CHART_MULTI_MAX = 12

# ── 차트 여러 개 자동 배치 (사용자 실제 캡컷 작업에서 잰 값, 2026-12) ──
# 화면(1080x1920) 실제 픽셀 기준. 캡컷 위치 숫자 = 2 × (실제 픽셀 거리) 로 바꿔 넣는다.
#   - 차트마다 가로 폭을 같게(466px = 세로 휴대폰 캡처 43%) → 크기 비슷하게
#   - 청록색 선(좌 40 · 우 1040px)을 넘지 않는다
#   - 1줄째: 차트 윗부분(종목명·가격 86px)이 자막 바로 위에 보이게
#     2줄째: 자막 바로 아래부터 (조금 안쪽으로 들여서)
#   - 줄 안에서는 왼쪽→오른쪽으로 엇갈려 쌓고, 나중 차트가 위 (종목명은 가리지 않음)
#   - 1/3초(10프레임)씩 늦게 하나씩 나오고 끝은 같이
#   잰 값: 7개 = 4 + 3,  1번 차트 43% / X -432 / Y -723  → 중심 (324, 1321)
#   사용자 프로젝트(draft_content.json) 복합 클립에서 읽은 실제 값:
#     1줄 위 998~1003, 왼쪽 91~989 / 2줄 위 1224~1232, 왼쪽 148~908, 폭 465 (43.07%)
#     → 위는 줄마다 한 줄로, 좌우 간격은 똑같이 ('들쭉날쭉한 거 일자로 맞춰줘')
CHART_W = 465
CHART_SAFE = (40, 1040)
CHART_HEADER_H = 86
CHART_SUB_BAND = (1086, 1209)        # 사용자 프로젝트 자막 자리 (y -0.1941 → 1146px 중심)
CHART_ROW_TOPS = [1000, 1228]        # 1줄: 자막 위로 종목명·가격 / 2줄: 자막 바로 아래
# 줄마다 왼쪽 시작 ~ 오른쪽 끝 — 모든 줄 같게 (사용자: "2번째 줄은 너무 좁혔어", "12개는 4개 똑같이")
#   (프로젝트 원래 2줄은 148~908 로 안쪽에 들여 있었음)
#   사용자 지정 (2026-12): 첫 차트 = 캡컷 X -284 / Y -741 (43%)
#     → 실제 왼쪽 165.5px, 위 1009px. 줄 끝은 좌우 대칭(X +284 = 오른쪽 914.5px)
CHART_FIRST_X = -284                 # 캡컷 위치 숫자
CHART_FIRST_TOP_FROM_SUB = 137       # 1줄 위 끝 = 자막 중심 − 137px (Y -741 일 때, 세로 캡처 43%)
CHART_ROW_SPANS = [(540 + CHART_FIRST_X / 2 - CHART_W / 2, 540 - CHART_FIRST_X / 2 + CHART_W / 2)] * 3
CHART_MIN_STEP = 90                  # 한 줄 4개(749px 안)여도 43% 그대로 — 간격 약 95px
CHART_STAGGER_US = 333_333           # 1/3초


# 차트에 넣는 '흐리게' 동영상 효과 — 사용자 프로젝트에서 그대로 가져옴 (차트 클립마다 붙어 있었음)
BLUR_EFFECT_ID = "7399464929830423813"
BLUR_EFFECT_FILE = "2db7bf49d9349e308ef0f46c39b14abf"


def make_blur_effect(eff_id: str, strength: float = 0.5) -> dict:
    """캡컷 '흐리게' 동영상 효과 재료 (클립의 extra_material_refs 로 연결)."""
    home = os.environ.get("USERPROFILE", "C:/Users/Lusey").replace("\\", "/")
    return {
        "id": eff_id, "effect_id": BLUR_EFFECT_ID, "resource_id": BLUR_EFFECT_ID,
        "name": "흐리게", "type": "video_effect", "sub_type": 0, "bind_segment_id": "",
        "transparent_params": "",
        "path": f"{home}/AppData/Local/CapCut/User Data/Cache/effect/{BLUR_EFFECT_ID}/{BLUR_EFFECT_FILE}",
        "value": 1.0, "category_id": "100000", "category_name": "동영상 효과", "platform": "all",
        "apply_target_type": 0, "source_platform": 1, "version": "", "item_effect_type": 0,
        "adjust_params": [{"name": "effects_adjust_blur", "value": strength, "default_value": 0.5}],
        "time_range": None, "formula_id": "", "apply_time_range": None,
        "render_index": 11000, "track_render_index": 0, "common_keyframes": [], "request_id": "",
        "algorithm_artifact_path": "", "disable_effect_faces": [], "covering_relation_change": 0,
        "enable_mask": True, "effect_mask": [], "enable_video_mask_stroke": True,
        "enable_video_mask_shadow": True, "aigc_current_artifact_path": "",
        "aigc_current_artifact_cnt": 0, "aigc_current_artifact_freeze_time": -1,
        "aigc_current_artifact_freeze_progress": 0.0, "sdk_extra": "",
    }


def chart_multi_place(sizes: list[tuple[int, int]], canvas: dict | None = None) -> list[dict]:
    """
    차트 n개(최대 12)의 크기·위치 (캡컷 값: scale, x_px, y_px).  sizes = [(가로, 세로), …] 원본 픽셀.
    8개까지는 2줄(자막 위 · 자막 아래), 9~12개는 3줄. 줄 안에서는 엇갈려 쌓는다.
    """
    canvas = canvas or {"width": 1080, "height": 1920}
    W, H = canvas.get("width", 1080), canvas.get("height", 1920)
    n = len(sizes)
    if n == 0:
        return []
    rows_n = 2 if n <= 8 else 3
    if n <= 2:
        rows_n = 1                          # 2개는 한 줄에 좌우로 나란히 (사용자 요청 2026-12-19)
    per = [n // rows_n + (1 if i < n % rows_n else 0) for i in range(rows_n)]
    cw = CHART_W                            # 첫 차트 43% 고정 (12개도 같은 크기)
    # 한 줄에 많으면 종목명이 보일 만큼 폭을 줄인다
    for k, (lo, hi) in zip(per, CHART_ROW_SPANS):
        if k > 1:
            cw = min(cw, (hi - lo) - CHART_MIN_STEP * (k - 1))
    cw = max(cw, 260)

    def fit(w, h):                          # 캡컷 기본 = 화면 안에 맞춤 (크기 100%)
        r = min(W / max(w, 1), H / max(h, 1))
        return w * r, h * r

    # 자막 위치 기준: 1줄은 종목명·가격이 자막 바로 위, 2줄은 자막 바로 아래
    #   (사용자 프로젝트: 자막 중심 1146px → 1줄 위 1000, 2줄 위 1228)
    sub_c = H / 2 - canvas.get("subtitle_y", -0.1941) * H / 2
    tops = [round(sub_c - CHART_FIRST_TOP_FROM_SUB), round(sub_c + 82)]
    if rows_n == 3:
        tops.append(tops[1] + CHART_HEADER_H + 30)
    out, i = [], 0
    for r, k in enumerate(per):
        lo, hi = CHART_ROW_SPANS[min(r, len(CHART_ROW_SPANS) - 1)]
        if k == 1:
            lefts = [lo]                       # 한 줄에 하나면 첫 자리(왼쪽 시작)에
        elif n == 2:
            # 2개는 겹치지 않게 좌우로 나란히 — 화면 가운데를 두고 20px 띄움 (청록 선 안)
            lefts = [max(CHART_SAFE[0], W / 2 - 10 - cw), min(CHART_SAFE[1] - cw, W / 2 + 10)]
        else:
            step = (hi - cw - lo) / (k - 1)
            lefts = [lo + step * j for j in range(k)]
        for left in lefts:
            w, h = sizes[i]
            fw, fh = fit(w, h)
            scale = cw / fw
            ch = fh * scale
            cx = min(max(left, CHART_SAFE[0]), CHART_SAFE[1] - cw) + cw / 2
            cy = (tops[r] if rows_n > 1 else tops[0]) + ch / 2
            out.append({"scale": round(scale, 6),
                        "x_px": round(2 * (cx - W / 2), 1),      # 캡컷 위치 숫자 = 2 × 실제 거리
                        "y_px": round(2 * (H / 2 - cy), 1)})
            i += 1
    return out


def chart_multi_layout(n: int) -> list[dict]:
    """
    차트 n개 칸 위치. 받은 값이 있으면 그대로, 없으면(임시) 2개일 때 모양을 위로 쌓아 만든다:
    왼쪽·오른쪽 두 줄, 아래에서 위로. 홀수면 마지막 하나는 가운데.
    """
    n = max(1, min(n, CHART_MULTI_MAX))
    if n in CHART_MULTI_SLOTS:
        return CHART_MULTI_SLOTS[n]
    if n == 1:
        return [{"scale": BROLL_SLOTS["chart_center"]["scale"], "x_px": 0.0,
                 "y_px": BROLL_SLOTS["chart_center"]["y_px"]}]
    base = CHART_MULTI_SLOTS[2]
    rows = (n + 1) // 2
    scale = base[0]["scale"] if rows <= 2 else 0.5
    step = 380.0 if rows <= 2 else 330.0
    out = []
    for k in range(n):
        r, c = divmod(k, 2)
        last_alone = (n % 2 == 1 and k == n - 1)
        x = 0.0 if last_alone else base[c]["x_px"]
        y = base[0 if last_alone else c]["y_px"] + step * r
        out.append({"scale": scale, "x_px": x, "y_px": y})
    return out


# 종류별로 쓸 수 있는 자리 (자동일 때 이 안에서 고른다, 앞쪽이 기본)
BROLL_KIND_SLOTS = {
    "video":   ["video_bottom", "video_full"],
    "chart":   ["chart_bottom", "chart_center"],
    "image":   ["image_bottom", "image_center"],
    "article": ["article_center", "article_bottom"],
}
# '자동'(기본)일 때 종류별 자리 (사용자 지정 2026-12: 뉴스는 아래, 차트는 가운데, 영상·이미지는 아래)
BROLL_KIND_DEFAULT = {"video": "video_bottom", "chart": "chart_center",
                      "image": "image_bottom", "article": "article_bottom"}
BROLL_LONG_US = 3_000_000      # 이보다 긴 구간이면 크게(전체화면·가운데) 보여준다
_BRACKET_RE = re.compile(r"\[([^\[\]]*)\]")


# 자료 검색기 형식: [1. 오늘 ;삼성전자; 실적이 좋아. 2. ;영업이익;이 9조를 넘었어.]
#   [ ]      = 자료가 나오는 범위
#   1. 2.    = 자료 번호 (파일 이름 '1. xxx.png' 와 맞춘다). 번호가 나온 자리부터 괄호 끝까지 나온다
#   ;말; '말' !말! = 검색기가 쓰는 찾기 표시. 실제로 말하는 문장이라 기호만 지우고 말은 남긴다
#   (번호는 괄호 맨 끝에 와도 번호로 본다 — '[근데 3.]' 처럼 잘못 잘린 대본도 파일은 맞춘다)
_BROLL_NUM_RE = re.compile(r"(?:^|(?<=\s))(\d{1,3})\.(?:\s+|$)")
# 찾기 표시 = 같은 특수기호로 말을 양쪽에서 감싼 것.  ;말; '말' !말! ?말? "말" *말* ~말~ ...
#  - ; ' 는 어디서든 (문장 여러 개에 걸칠 수 있음)
#  - 나머지 기호는 앞이 줄 처음·띄어쓰기·괄호이고, 기호 바로 안쪽이 띄어쓰기가 아닐 때만
#    → '틀렸을까? 그럼…'(물음표 뒤 띄어쓰기), '5,100.', '20%' 같은 보통 문장부호는 표시로 안 봄
# 찾기 표시 안에 있던 말 앞에 붙이는 보이지 않는 표시 (사용자 2026-12-21: "기호 안 말은 자막에 넣지 마, 말한 건 살려")
#  → 대본 맞춤에는 그대로 쓰되(컷편집·자료 자리), 대본 글자로 자막에 '채워 넣거나 바꿔 넣지'는 않는다.
#    실제로 말한 건 들린 대로 자막에 나오고, 말 안 한 검색어(;제미나이; 등)는 절대 안 나온다.
#    자막 글자 정리(_clean_word_marks·sanitize_word)에서 저절로 지워진다.
MARK_WORD = "\u2063"
_MARK_SYMS = '"!?*~#@^&|`$'
_SEARCH_MARK_RE = re.compile(
    r";([^;\n]+);|'([^'\n]+)'|" + "|".join(
        r"(?<![^\s\[(])" + re.escape(c) + r"(?=\S)([^" + re.escape(c) + r"\n]*?\S)" + re.escape(c)
        for c in _MARK_SYMS)
    # %말% (사용자 대본 2026-12): '60%' 같은 숫자 퍼센트와 헷갈리지 않게 안쪽 첫·끝 글자가 숫자가 아닐 때만
    + r"|(?<![^\s\[(])%(?=[^\s\d%])([^%\n]*?[^\s\d%])%")


# 찾기 표시 기호 → 자료 종류 (사용자 지정 2026-12). '자동'일 때 이 종류의 자리 안에서만 고른다
MARK_KIND = {"'": "image", "!": "chart", ";": "article", "?": "video"}
_MARK_SYM_ORDER = [";", "'"] + list(_MARK_SYMS) + ["%"]   # _SEARCH_MARK_RE 그룹 순서


def _first_mark_sym(t: str) -> str:
    m = _SEARCH_MARK_RE.search(t)
    if not m:
        return ""
    gi = next(i for i, g in enumerate(m.groups()) if g is not None)
    return _MARK_SYM_ORDER[gi]


# 찾기 표시 바로 뒤에 붙어도 '말한 것'으로 보는 조사·어미 ('!한화오션!을', '?lng배?가', '?군함?이든')
_MARK_PARTICLES = {
    "은", "는", "이", "가", "을", "를", "의", "에", "에서", "에게", "도", "만", "랑", "이랑", "과", "와",
    "로", "으로", "든", "이든", "라는", "이라는", "인데", "야", "이야", "고", "이고", "까지", "부터",
    "처럼", "보다", "어", "아", "요", "께", "한테", "이라", "라", "이나", "나", "죠", "지",
}


_KEEP_MARK_SYMS = {";", "$", "@", "%"}       # 안 말을 자막에 그대로 쓰는 찾기 표시 (나머지 기호는 끼워 넣은 검색어로 봄)
# 짝 없이 남은 특수기호가 낀 말('로봇%을', '#태그', 'a*b') — 자막에 대본 글자로 넣지 않는다
_ODD_WORD_RE = re.compile(r"(?<!\S)(?!" + "\u2063" + r")(\S*(?:[#*~^&|`@$]|[가-힣A-Za-z]%[가-힣A-Za-z])\S*)")


def _solo_mark_words(raw: str) -> set[str]:
    """대본에서 한 단어짜리 찾기 표시('!한화엔진!')의 말 — 검색기가 다른 표시 앞에 끼워 넣는 종목 이름 후보."""
    out = set()
    for m in _SEARCH_MARK_RE.finditer(raw):
        w = next(g for g in m.groups() if g is not None).strip()
        if w and not re.search(r"\s", w):
            out.add(_norm_token(re.sub(r"[a-z]+$", "", w)))
    return {w for w in out if w}


def _strip_search_marks(t: str, solo: set[str] | frozenset = frozenset(),
                        raw: str | None = None, off: int = 0, marks: bool = False) -> tuple[str, list[str]]:
    """
    찾기용 기호(;말; / '말' / %말% …)를 지우고 말만 남긴다. 표시돼 있던 말 목록도 돌려준다.
    자료 검색기가 찾기용으로 '끼워 넣은' 말(원래 대본에 없는 말)은 자막 대본에서 뺀다 (사용자 요청 2026-12:
    '자료 찾는 대본 그대로 넣지 말고 원래 대본처럼'). 실제 대본 비교로 찾은 규칙:
      ① 표시만 한 줄에 있음                '15. !한화엔진!'               → 뺌
      ② 한 단어 표시 뒤에 조사가 아닌 말이 바로 붙음
                                            '?액화질소?영하', '!한화엔진s!기관' → 표시 말 뺌
      ③ 한 단어 표시 앞의 소문자 영어       '?lng배?가', '?lng가스선?'      → '배가', '가스선'
      ④ %말. 나머지% 의 앞 말(꼬리표)       '%군함. 잠수함이랑 군함%'       → '잠수함이랑 군함'
                                            '%AI. 에 집중돼서…%'            → 'AI에 집중돼서…' (뒤가 조사면 붙임)
      ⑤ 여러 단어 표시 맨 앞에, 다른 곳에서 한 단어로 표시된 종목 이름이 붙음
                                            ';한화엔진 연기금이…;', \'한국카본 탱크\'를 → 맨 앞 말 뺌
    (잘못 빼도 실제로 말했으면 인식된 말이 자막에 그대로 남는다 — 빼는 쪽이 안전)
    """
    kws: list[str] = []

    def keep(m):
        r = _keep(m)
        # ;말; $말$ @말@ %말% 안 말은 대본 그대로 자막에 쓴다 — 기호만 빼고 (사용자 2026-12-21)
        sym = _MARK_SYM_ORDER[next(i for i, g in enumerate(m.groups()) if g is not None)]
        if sym in _KEEP_MARK_SYMS:
            return r
        # '단어' ?영상? !차트! 같은 나머지 표시 = 자료 찾기용 → 자막용 대본에서는 아예 뺀다 (사용자 2026-12-21:
        #  "자료 넣을 때만 인식하고 자막에는 쓰지마"). 자료 번호·종류(kws, sym)는 위에서 이미 기록.
        #  실제로 말했으면 그 소리는 인식된 대로 자막에 나온다 (소리까지 지우지는 않음).
        #  뒤에 붙은 조사('!코스피!가')도 같이 뺀다 — '가'만 남으면 '코스피가'가 대본 '가'로 바뀌어 자막에 '가'만 나온다.
        if marks:                            # 컷 고르기용: 말은 MARK_WORD 를 붙여 남긴다 (말했을 수도 안 했을 수도 있는 말)
            return " ".join(MARK_WORD + x for x in r.split()) or "\u2064"
        return "\u2064"

    def _keep(m):
        w = next(g for g in m.groups() if g is not None)
        kws.append(w.strip())
        # 앞뒤 문맥은 원래 대본 줄에서 본다 (괄호·번호로 잘린 조각만 보면 '13. !한국카본!,' 이 표시만 있는 줄로 보임)
        src, a0, a1 = (raw, off + m.start(), off + m.end()) if raw is not None else (m.string, m.start(), m.end())
        before = src[:a0].rsplit("\n", 1)[-1]
        after = src[a1:].split("\n", 1)[0]
        body = w.strip()
        single = not re.search(r"\s", body)
        # ① 표시만 있는 줄 (자료 번호 '15.' 와 괄호는 빼고 본다) — 한 단어짜리 표시만
        #    ('2. ;삼성전자가 실적을 크게 냈어;.' 처럼 문장 전체를 감싼 줄은 말한 문장이라 남긴다)
        line_rest = _BROLL_NUM_RE.sub("", " " + re.sub(r"[\[\]]", " ", before) + " ") + after
        if single and not re.sub(r"[\s.,!?;:%'\"\[\]]", "", line_rest):
            return ""
        if single:
            glued = re.match(r"[가-힣A-Za-z0-9]+", after)
            if glued and glued.group(0) not in _MARK_PARTICLES:
                return ""                                           # ②
            mm = re.match(r"[a-z]+(?=[가-힣])", body)
            if mm:
                return w.replace(mm.group(0), "", 1)                  # ③
            return w
        sym = _MARK_SYM_ORDER[next(i for i, g in enumerate(m.groups()) if g is not None)]
        if sym == "%":
            mm = re.match(r"\s*(\S+)\.\s+(\S+)(.*)$", w, re.S)
            if mm:                                                    # ④
                label, first, rest = mm.groups()
                if first in _MARK_PARTICLES:
                    return label + first + rest
                # 꼬리표를 빼면 그 마침표(문장 끝)도 사라지므로 표시 뒤에 문장부호가 없으면 붙여 준다
                return first + rest + ("" if re.match(r"[.,!?]", after) else ".")
        first = body.split()[0]
        if solo and _norm_token(first) in solo and len(body.split()) >= 2:
            return w.replace(first, "", 1).lstrip()                  # ⑤
        return w
    out = _SEARCH_MARK_RE.sub(keep, t)
    # 뺀 표시 + 바로 붙은 조사('!코스피!가')는 같이 뺀다. 조사가 아닌 말('?액화질소?영하' 의 '영하')은 남긴다
    out = re.sub("\u2064([^\\s.,?!]*)",
                 lambda mm: "" if (not mm.group(1) or mm.group(1) in _MARK_PARTICLES) else mm.group(1), out)
    out = re.sub(r"(?<=\S) {2,}", " ", out)
    out = _ODD_WORD_RE.sub(lambda mm: MARK_WORD + mm.group(1), out)
    return out, kws


def parse_broll_script(raw: str, marks: bool = False) -> tuple[str, list[dict]]:
    """
    marks=True: 자료용 표시('말' ?말? !말!) 안 말도 MARK_WORD 를 붙여 남긴 대본 (컷 고르기용 — 실제로 말한 이름이 영상째 잘리지 않게)
    대본 → (괄호·번호·찾기 기호를 뺀 대본, 괄호 목록)
    괄호: {"span": (시작, 끝), "items": [{"no": 번호|None, "start": 시작 글자, "keyword": 말}]}
    글자 위치는 모두 '뺀 대본' 기준. 번호 없는 괄호는 항목 하나(no=None).
    """
    solo = _solo_mark_words(raw)

    def plain(t: str, off: int) -> str:
        # 괄호 밖: 찾기 표시 + 자료 번호(1.)도 뺀다 — 안 빼면 대본 맞춤에서 '잠깐, 1' 처럼 자막에 들어감
        # (찾기 표시를 먼저 — 원래 대본 위치로 앞뒤 문맥을 보려고)
        return _BROLL_NUM_RE.sub("", _strip_search_marks(t, solo, raw, off, marks)[0])

    out = ""
    brackets: list[dict] = []
    pos = 0
    for m in _BRACKET_RE.finditer(raw):
        out += plain(raw[pos:m.start()], pos)
        content = m.group(1)
        c0 = m.start(1)
        a = len(out)
        nums = list(_BROLL_NUM_RE.finditer(content))
        items: list[dict] = []
        if not nums:
            c, kw = _strip_search_marks(content, solo, raw, c0, marks)
            out += c
            items.append({"no": None, "start": a, "keyword": kw[0] if kw else "",
                          "sym": _first_mark_sym(content)})
        else:
            out += _strip_search_marks(content[:nums[0].start()], solo, raw, c0, marks)[0]
            for i, nm in enumerate(nums):
                seg = content[nm.end(): nums[i + 1].start() if i + 1 < len(nums) else len(content)]
                st = len(out)
                c, kw = _strip_search_marks(seg, solo, raw, c0 + nm.end(), marks)
                out += c
                items.append({"no": int(nm.group(1)), "start": st, "keyword": kw[0] if kw else "",
                              "sym": _first_mark_sym(seg)})
        brackets.append({"span": (a, len(out)), "items": items})
        pos = m.end()
    out += plain(raw[pos:], pos)
    # 표시만 있던 괄호('[15. !한화엔진!]')는 말이 다 빠져 길이가 0 → 자막에서 자리를 못 찾아 자료가 빠진다.
    # 바로 뒤 문장(다음 문장 끝까지, 없으면 줄 끝까지)에 나오게 한다.
    for b in brackets:
        a0, a1 = b["span"]
        if out[a0:a1].strip():
            continue
        k = a1
        while k < len(out) and out[k].isspace():
            k += 1
        m_end = re.search(r"[.?!](?=\s|$)|\n", out[k:])
        e = k + (m_end.end() if m_end else len(out) - k)
        if e > k:
            b["span"] = (k, e)
            for it in b["items"]:
                it["start"] = k
    # 짝 없이 남은 찾기 기호(';' 하나)는 문장부호 앞·끝에서 지운다 ('담았어;.' → '담았어.')
    # (글자 수가 바뀌므로 괄호 위치도 같이 당긴다)
    keep_idx = [i for i, ch in enumerate(out)
                if not (ch == ";" and (i + 1 == len(out) or out[i + 1] in ".,!?\n \t"))]
    if len(keep_idx) != len(out):
        newpos = {}
        for k, i in enumerate(keep_idx):
            newpos[i] = k
        def mp(x):
            while x < len(out) and x not in newpos:
                x += 1
            return newpos.get(x, len(keep_idx))
        out = "".join(out[i] for i in keep_idx)
        for b in brackets:
            b["span"] = (mp(b["span"][0]), mp(b["span"][1]))
            for it in b["items"]:
                it["start"] = mp(it["start"])
    return out, brackets


def split_two_scripts(orig: str, material: str) -> tuple[str, str, str, list[dict]]:
    """
    (원본 대본, 자료 대본) → (컷 고르기용 대본, 자막용 대본, 자료 자리용 대본, 괄호 목록).
    원본 대본은 말할 내용 그대로라 기호·따옴표를 해석하지 않는다 ("'가방' 속" 의 가방도 말하는 말).
    """
    # 자료 자리는 표시 안 말까지 든 대본으로 찾는다 — '17. !한국피아이엠!이랑' 은 그 이름을 말하는 데서 나와야 한다
    place, brackets = parse_broll_script(material, marks=True)
    if orig.strip():
        return orig, orig, place if place.strip() else orig, brackets
    return place, parse_broll_script(material)[0], place, brackets


def two_scripts_warning(orig: str, material_clean: str) -> str:
    """두 대본이 다른 영상 것 같거나, 원본 칸에 자료 대본을 넣은 것 같으면 알려 줄 말."""
    if not orig.strip():
        return ""
    if re.search(r"\[[^\[\]]*\d{1,3}\.\s", orig) or len(re.findall(r"(?<!\S)[!?;$@%][^\s!?;$@%][^!?;$@%\n]*[!?;$@%]", orig)) >= 2:
        return "⚠ 원본 대본 칸에 번호·기호가 있는 대본이 들어 있어요 — 기호 안 단어가 자막에 섞일 수 있으니 깨끗한 대본을 넣어 주세요"
    a, b = _norm_chars(material_clean), _norm_chars(orig)
    if len(a) >= 20:
        same = sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks() if m.size >= 2)
        if same / len(a) < 0.5:
            return "⚠ 원본 대본과 자료 대본이 많이 달라요 — 같은 영상 대본인지 확인해 주세요 (자료 자리를 못 찾을 수 있어요)"
    return ""


def split_broll_script(raw: str) -> tuple[str, list[tuple[int, int]]]:
    """대본에서 [ ]·번호·찾기 기호를 빼고, 괄호 범위(뺀 대본 기준 글자 위치)만 돌려준다."""
    clean, brackets = parse_broll_script(raw)
    return clean, [b["span"] for b in brackets]


def broll_kind(path: Path) -> str:
    """파일 종류: 영상 확장자면 video, 이름에 차트/기사가 들어가면 chart/article, 나머지는 image."""
    name = path.name.lower()
    if path.suffix.lower() not in IMAGE_EXTS:
        return "video"
    if "차트" in name or "chart" in name:
        return "chart"
    if "기사" in name or "news" in name or "article" in name:
        return "article"
    return "image"


def _norm_chars(s: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", s).lower()


CLIP_SNAP_US = 600_000
SPAN_MIN_MATCH = 0.5      # 괄호 글자 중 이만큼은 자막과 맞아야 그 자리로 본다 (오류 점검 2026-12)


def locate_script_spans(clean_script: str, spans: list[tuple[int, int]],
                        chunks: list[dict], precise_start: bool = False
                        ) -> list[tuple[int, int] | None]:
    """
    대본 구간 → 그 구간을 말하는 자막의 (시작 us, 끝 us).
    대본과 자막 글자를 통째로 맞춰 보고(difflib), 구간 글자가 맞은 자막들 중
    가장 많이 몰려 있는 덩어리를 고른다 (엔지 테이크나 우연히 맞은 글자에 끌려가지 않게).
    """
    import difflib
    s_chars, s_pos = [], []
    for i, ch in enumerate(clean_script):
        n = _norm_chars(ch)
        if n:
            s_chars.append(n)
            s_pos.append(i)
    c_chars, c_of, c_first, c_len = [], [], [], []
    for ci, c in enumerate(chunks):
        nc = _norm_chars(c.get("text", ""))
        c_first.append(len(c_chars))
        c_len.append(len(nc))
        for ch in nc:
            c_chars.append(ch)
            c_of.append(ci)
    if not s_chars or not c_chars:
        return [None] * len(spans)
    sm = difflib.SequenceMatcher(None, "".join(s_chars), "".join(c_chars), autojunk=False)
    match = [-1] * len(s_chars)
    for a, b, size in sm.get_matching_blocks():
        for k in range(size):
            match[a + k] = b + k
    # 찾기 표시 안 말(MARK_WORD 붙은 낱말)은 끼워 넣은 검색어라 안 말했을 수 있다 → 맞으면 자리 찾기에 쓰고, 안 맞아도 못 찾은 걸로 세지 않는다
    marked = [False] * len(clean_script)
    for m in re.finditer(MARK_WORD + r"\S*", clean_script):
        for i in range(m.start(), m.end()):
            marked[i] = True
    def char_time(j, end=False):
        """대본 글자 j 를 말하는 시각 (자막 한 줄 안에서 글자 수로 나눔)."""
        ci = c_of[match[j]]
        ch = chunks[ci]
        frac = (match[j] - c_first[ci] + (1 if end else 0)) / max(c_len[ci], 1)
        return int(ch["start_us"] + frac * (ch["end_us"] - ch["start_us"]))
    out: list[tuple[int, int] | None] = []
    for sa, sb in spans:
        hits = [c_of[match[j]] for j, p in enumerate(s_pos) if sa <= p < sb and match[j] >= 0]
        n_span = sum(1 for p in s_pos if sa <= p < sb and not marked[p])
        n_plain = sum(1 for j, p in enumerate(s_pos) if sa <= p < sb and match[j] >= 0 and not marked[p])
        if not n_span:                       # 표시 말뿐 ('13. !한국카본!,') → 그 이름을 절반 넘게 말했을 때만
            n_span, n_plain = sum(1 for p in s_pos if sa <= p < sb), len(hits)
        # 글자 몇 개만 우연히 맞은 건 못 찾은 것으로 (다른 영상 대본·다른 프로젝트를 골랐을 때 엉뚱한 자리에 넣지 않게)
        if not hits or n_plain < max(1, SPAN_MIN_MATCH * n_span):
            # 괄호 안 뒤 번호인데 그 말을 안 했으면(끼워 넣은 검색어뿐) 괄호 처음이 아니라 바로 다음에 말한 데서 나온다
            nxt = next((j for j, p in enumerate(s_pos) if p >= sa and match[j] >= 0 and p < sa + 40), None) if precise_start else None
            out.append((char_time(nxt), chunks[c_of[match[nxt]]]["end_us"]) if nxt is not None else None)
            continue
        hits.sort()
        groups, cur = [], [hits[0]]
        for h in hits[1:]:
            if h - cur[-1] > 3:          # 자막 3개 넘게 떨어지면 다른 덩어리
                groups.append(cur)
                cur = []
            cur.append(h)
        groups.append(cur)
        best = max(groups, key=len)
        start, stop = chunks[best[0]]["start_us"], chunks[best[-1]]["end_us"]
        # 앞뒤 문장과 자막 한 줄을 같이 쓰면('패턴으로, 3만 3천원') 이 문장 글자가 시작·끝나는 데서 나눈다
        mine = [j for j, p in enumerate(s_pos) if sa <= p < sb and match[j] >= 0 and best[0] <= c_of[match[j]] <= best[-1]]
        j0, j1 = min(mine, key=lambda j: match[j]), max(mine, key=lambda j: match[j])
        c0, c1 = c_of[match[j0]], c_of[match[j1]]
        if match[j0] - c_first[c0] >= 0.35 * c_len[c0]:
            start = char_time(j0)
        if c_first[c1] + c_len[c1] - 1 - match[j1] >= 0.35 * c_len[c1]:
            stop = char_time(j1, True)
        if precise_start:
            # 자막 한 줄 안에서 이 글자가 몇 번째인지로 시작 시각을 나눠 잡는다
            # ('셋째, 케이엔솔 | 서버를…' 이 한 자막이면 '서버를'부터)
            ci = best[0]
            first = min(match[j] for j, p in enumerate(s_pos)
                        if sa <= p < sb and match[j] >= 0 and c_of[match[j]] == ci)
            frac = (first - c_first[ci]) / max(c_len[ci], 1)
            ch = chunks[ci]
            start = int(ch["start_us"] + frac * (ch["end_us"] - ch["start_us"]))
        out.append((start, max(stop, start + 100_000)))
    return out


def expand_to_clips(times: list[tuple[int, int] | None],
                    keep_ranges: list[tuple[float, float, int, int]]
                    ) -> list[tuple[int, int] | None]:
    """
    자료 구간을 컷편집 클립 경계까지 넓힌다 (사용자 요청: "컷편집 하면 그 문장 해당되면 다 넣으면").
    구간이 조금이라도 걸친 클립은 클립 전체를 덮는다 → 자료가 컷 경계에서 딱 맞게 시작·끝난다.
    """
    out: list[tuple[int, int] | None] = []
    for tm in times:
        if tm is None:
            out.append(None)
            continue
        a, b = tm
        hit = [(ts, te) for _ks, _ke, ts, te in keep_ranges if ts < b and te > a]
        if not hit:
            out.append(tm)
            continue
        # 컷 경계가 가까울 때(0.6초 안)만 거기까지 넓힌다. 한 클립에 문장이 여러 개면(말을 이어서 한 긴 클립)
        # 옆 문장까지 덮지 않고 이 문장 자막에서 시작·끝난다 (2026-12-23: 긴 클립에서 자료가 앞 문장부터 나오던 것)
        x, y = min(ts for ts, _ in hit), max(te for _, te in hit)
        out.append((x if a - x <= CLIP_SNAP_US else a, y if y - b <= CLIP_SNAP_US else b))
    # 두 구간이 같은 클립에 있으면 넓힌 끝이 서로 겹친다 → 원래(자막 기준) 경계에서 나눈다
    prev = None
    for i, tm in enumerate(out):
        if tm is None:
            continue
        # 앞 구간보다 뒤에서 시작하면서 겹칠 때만 (순서가 뒤바뀐 구간은 그대로 둔다)
        if prev is not None and out[prev][0] <= times[i][0] < out[prev][1]:
            cut = times[i][0]
            out[prev] = (out[prev][0], cut)
            out[i] = (cut, tm[1])
        prev = i
    return out


def choose_broll_slot(kind: str, dur_us: int, history: list[str]) -> str:
    """
    '자동'일 때 자리 = 종류별 기본 자리 (사용자 지정 2026-12, `BROLL_KIND_DEFAULT`).
    (예전: 길이·앞 자리에 따라 크게/아래를 번갈아 골랐음 — 사용자가 기본값을 정해 줘서 뺌)
    """
    return BROLL_KIND_DEFAULT.get(kind, BROLL_KIND_DEFAULT["image"])


def _clip_range(c) -> dict | None:
    """영상 자료에서 쓸 구간 (초). {"start": 3.2, "end": 8.0 | None}. 이상하면 None."""
    if not isinstance(c, dict):
        return None
    try:
        st = max(0.0, float(c.get("start") or 0.0))
        en = c.get("end")
        en = float(en) if en not in (None, "") else None
    except (TypeError, ValueError):
        return None
    if en is not None and en <= st + 0.05:
        en = None
    return {"start": st, "end": en} if (st > 0 or en) else None


def _custom_place(c) -> dict | None:
    """미리보기에서 사용자가 직접 옮긴 위치·크기 (캡컷 숫자: scale, x_px, y_px). 이상하면 None."""
    if not isinstance(c, dict):
        return None
    try:
        sc, x, y = float(c.get("scale")), float(c.get("x_px")), float(c.get("y_px"))
    except (TypeError, ValueError):
        return None
    if not (0.02 <= sc <= 10 and abs(x) <= 20000 and abs(y) <= 20000):
        return None
    return {"scale": sc, "x_px": x, "y_px": y, "label": "직접 지정"}


def _slot_place(slot: dict, w: int, h: int, canvas: dict) -> dict:
    """자리 → 세그먼트 크기·위치. 전체화면은 자료 비율에 맞춰 화면을 꽉 채우는 크기를 계산한다."""
    if slot.get("full"):
        cw, ch = canvas.get("width", 1080), canvas.get("height", 1920)
        r = min(cw / max(w, 1), ch / max(h, 1))          # 캡컷 기본 = 화면 안에 맞춤
        fw, fh = w * r, h * r
        return {"scale": round(max(cw / fw, ch / fh), 6), "x": 0.0, "y": 0.0}
    nx, ny = _px_to_norm(slot.get("x_px", 0.0), slot.get("y_px", 0.0), canvas)
    return {"scale": slot.get("scale", 1.0), "x": nx, "y": ny}


def _readable_media(path: Path) -> bool:
    """이미지·영상을 실제로 열 수 있는지 (깨진 파일이 1920x1080 기본값으로 들어가는 것 방지)."""
    if path.suffix.lower() in IMAGE_EXTS and get_image_size(path):
        return True
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                            "-show_entries", "stream=width,height", "-of", "json", str(path)],
                           capture_output=True, text=True)
        st = json.loads(r.stdout or "{}").get("streams") or []
        return bool(st and st[0].get("width") and st[0].get("height"))
    except Exception:
        return False


COMPOUND_DRAFTID_TOKEN = "__AGENT_DRAFT_ID__"   # 복합 클립 안쪽 파일 경로의 프로젝트 id 자리 (저장할 때 바꿔 넣음)


def make_compound_clip(lanes: list[list[dict]], inner_videos: list, inner_effects: list,
                       dur_us: int, start_us: int, canvas: dict, name: str = "차트 나열"
                       ) -> tuple[dict, dict, dict]:
    """
    캡컷 '복합 클립' (사용자 프로젝트의 차트 복합 클립 구조 그대로, 2026-12-19):
      겉: 영상 재료(path 없음, 이름 '복합 클립') + 세그먼트 1개, extra_material_refs 에 drafts 재료 id
      drafts 재료(type combination) 안에 작은 draft 통째로 — 빈 메인 줄(flag 0) + 자료 줄들(flag 2)
      안쪽 draft 는 프로젝트 폴더 subdraft/<안쪽 id>/draft_content.json 에도 저장 (write_subdrafts)
    lanes: 안쪽 줄마다 세그먼트 목록 (시간은 0 = 복합 클립 시작)
    반환: (겉 영상 재료, drafts 재료, 겉 세그먼트)
    """
    W, H = canvas.get("width", 1080), canvas.get("height", 1920)
    sub_id = str(uuid.uuid4()).upper()
    platform = {"os": "windows", "os_version": "10.0.26200", "app_id": 359289,
                "app_version": "8.7.0", "app_source": "cc",
                "device_id": "", "hard_disk_id": "", "mac_address": ""}
    tracks = [{"attribute": 0, "flag": 0, "id": str(uuid.uuid4()).upper(), "is_default_name": True,
               "name": "", "segments": [], "type": "video"}]
    for k, segs in enumerate(lanes):
        for sg in segs:
            sg["render_index"] = k + 1
            sg["track_render_index"] = k + 1
        tracks.append({"attribute": 0, "flag": 2, "id": str(uuid.uuid4()).upper(), "is_default_name": True,
                       "name": "", "segments": segs, "type": "video"})
    ratio = "9:16" if H > W else "16:9"
    inner = _draft_content_dict(sub_id, "original", {"width": W, "height": H}, tracks,
                                inner_videos, [], dur_us, platform)
    inner["name"] = name
    inner["materials"]["video_effects"] = inner_effects
    inner["config"]["export_range"] = {"start": 0, "duration": dur_us}
    inner["config"]["maintrack_adsorb"] = False
    del ratio
    did = str(uuid.uuid4()).upper()
    base = f"##_draftpath_placeholder_{COMPOUND_DRAFTID_TOKEN}_##\\subdraft\\{sub_id}\\"
    drafts_mat = {"id": did, "type": "combination", "name": "", "category_id": "", "category_name": "",
                  "formula_id": "", "combination_id": str(uuid.uuid4()).upper(), "combination_type": "none",
                  "aimusic_mv_template_info": None, "precompile_combination": False, "draft": inner,
                  "draft_file_path": base + "draft_content.json", "draft_cover_path": base + "draft_cover.jpg",
                  "draft_config_path": base + "sub_draft_config.json"}
    vid = str(uuid.uuid4()).upper()
    vmat = _media_material_dict(vid, Path(name), W, H, dur_us, False)
    vmat.update({"path": "", "media_path": "", "material_url": "", "material_name": "복합 클립 " + name,
                 "has_audio": False, "extra_type_option": 2, "category_name": "", "source": 0})
    seg = _media_segment_dict(str(uuid.uuid4()).upper(), vid, 0, dur_us, start_us, False)
    seg["extra_material_refs"] = [did]
    return vmat, drafts_mat, seg


def write_subdrafts(project_dir: Path, drafts_mats: list, draft_id: str) -> None:
    """복합 클립 안쪽 draft 를 프로젝트 폴더 subdraft/<id>/ 에 저장하고 경로 자리의 프로젝트 id 를 채운다."""
    for dm in drafts_mats:
        for k in ("draft_file_path", "draft_cover_path", "draft_config_path"):
            if isinstance(dm.get(k), str):
                dm[k] = dm[k].replace(COMPOUND_DRAFTID_TOKEN, draft_id)
        inner = dm.get("draft") or {}
        sub = project_dir / "subdraft" / str(inner.get("id", dm["id"]))
        sub.mkdir(parents=True, exist_ok=True)
        (sub / "draft_content.json").write_text(json.dumps(inner, ensure_ascii=False), encoding="utf-8")
        (sub / "draft_cover.jpg").write_bytes(b"")


CHART_LINE_MAX = 10                   # 차트 나열 칸: 2~10개 (사용자 지정 2026-12-19)
CHART_LINE_GAP_DEFAULT = 0.5          # 차트 사이 간격 기본(초) — 사용자 지정 2026-12-19 (예전 0.33)


def _last_sentence_span(clean: str) -> tuple[int, int] | None:
    """자막용 대본의 마지막 문장 위치 (. ? ! 또는 줄 끝 기준)."""
    end = len(clean.rstrip())
    if end == 0:
        return None
    body = clean[:end]
    cut = -1
    for m in re.finditer(r"[.?!](?=\s)|\n", body[:-1]):
        cut = m.end()
    start = cut + 1 if cut >= 0 else 0
    while start < end and clean[start].isspace():
        start += 1
    return (start, end) if end > start else None


def chart_line_section(clean_script: str, chart_line: dict | None) -> tuple[dict | None, str]:
    """
    '차트 나열' 칸 (사용자 요청 2026-12-19): [ ] 칸과 따로, 대본이 끝나는 타이밍(마지막 문장 ~ 영상 끝)에
    넣은 차트 개수(2~10)대로 자동 배치. 개수별 차트 사이 간격(초), 흐리게(켜면 흐린 것·안 흐린 것 두 세트).
    반환: (섹션 또는 None, 안내 문구)
    """
    if not isinstance(chart_line, dict):
        return None, ""
    files = [str(f) for f in (chart_line.get("files") or []) if f]
    if not files:
        return None, ""
    msg = ""
    if len(files) > CHART_LINE_MAX:
        msg = f"⚠ 차트 나열은 {CHART_LINE_MAX}개까지 — 나머지 {len(files) - CHART_LINE_MAX}개는 뺐습니다"
        files = files[:CHART_LINE_MAX]
    if len(files) < 2:
        return None, "⚠ 차트 나열은 2개부터예요 — 1개라서 넣지 않았습니다"
    span = _last_sentence_span(clean_script or "")
    if not span:
        return None, "⚠ 차트 나열: 대본이 없어서 나올 시간을 못 정했어요"
    gaps = chart_line.get("gaps") or {}
    try:
        gap = float(gaps.get(str(len(files)), CHART_LINE_GAP_DEFAULT))
    except (TypeError, ValueError):
        gap = CHART_LINE_GAP_DEFAULT
    gap = min(max(gap, 0.0), 5.0)
    item = {"no": None, "place": "chart_multi", "files": files, "blur": bool(chart_line.get("blur")),
            "gap_us": int(round(gap * 1_000_000)), "bg": "none", "custom": None, "clip": None, "extras": []}
    return {"span": span, "no": "차트 나열", "line": True, "items": [item]}, msg


def build_broll_overlays(sections: list[dict], times: list[tuple[int, int] | None],
                         canvas: dict, final_duration: int,
                         cutouts: dict[str, str] | None = None,
                         item_starts: list[list[int | None]] | None = None,
                         summary: list[dict] | None = None
                         ) -> tuple[list[dict], list[list[dict]], list[str]]:
    """
    sections: 대본 [ ] 순서. {"no": 칸 번호, "items": [{"no", "keyword", "place", "files"}]}
              (예전 형식 {"place", "files"} 도 항목 하나로 받는다)
    times:    괄호마다 (시작 us, 끝 us) 또는 None
    item_starts: 괄호 안 번호마다 그 번호가 나오는 시각 (첫 번호는 괄호 시작)
    반환: (material 목록, 겹침 트랙별 세그먼트 목록, 로그 줄)

    한 괄호에 번호가 여러 개면 번호 순서대로 위 줄(트랙)에 쌓는다.
    번호가 나온 자리부터 괄호 끝까지 나온다 (사용자 요청: "위에 라인 하나 더 생기고 위에다 넣으면 돼").
    """
    cutouts = cutouts or {}
    materials: list[dict] = []
    tracks: list[list[dict]] = []
    logs: list[str] = []
    history: list[str] = []
    track_end: list[int] = []
    placed: list[dict] = []          # 결과 요약표용 (화면에 표로 보여줌)

    def note(si, a, b, lane, slot_name, fname, extra=False):
        placed.append({"name": str(si), "start": round(a / 1e6, 2), "end": round(b / 1e6, 2),
                       "lane": lane + 1, "slot": BROLL_SLOTS[slot_name]["label"] if slot_name in BROLL_SLOTS else "직접 지정",
                       "file": fname, "extra": extra})

    def put(k: int, seg: dict):
        while len(tracks) <= k:
            tracks.append([])
            track_end.append(0)
        seg["render_index"] = k + 1
        seg["track_render_index"] = k + 1
        tracks[k].append(seg)
        track_end[k] = seg["target_timerange"]["start"] + seg["target_timerange"]["duration"]

    def usable(f: str, si) -> Path | None:
        if not f:
            return None
        if not Path(f).exists():
            logs.append(f"⚠ {si}: 파일이 없어서 뺐습니다 — {f}")
            return None
        return Path(f)

    def size_of(f: Path) -> tuple[int, int]:
        """배치 계산용 실제 크기 (배경제거·회전 정리까지 반영한 파일 기준)."""
        src = Path(cutouts[str(f)]) if str(f) in cutouts else f
        src = prepare_image_for_capcut(src)
        try:
            w, h, _d, _i = get_media_info(src)
            return int(w), int(h)
        except Exception:
            return 1080, 1490

    def add_blur(seg: dict):
        eff_id = str(uuid.uuid4()).upper()
        materials.append(make_blur_effect(eff_id))
        seg.setdefault("extra_material_refs", []).append(eff_id)

    def make_seg(f: Path, a: int, b: int, slot: dict, si, clip: dict | None = None) -> dict | None:
        src_file = Path(cutouts[str(f)]) if str(f) in cutouts else f
        src_file = prepare_image_for_capcut(src_file)   # 찌그러짐 방지 (회전·형식 정리)
        if not _readable_media(src_file):
            logs.append(f"⚠ {si}: 열 수 없는 파일이라 뺐습니다 — {f.name}")
            return None
        w, h, dsec, is_img = get_media_info(src_file)
        dur = b - a
        if not is_img:
            if not dsec:
                logs.append(f"⚠ {si}: 영상 길이를 읽지 못해 뺐습니다 — {f.name}")
                return None
            # 영상 구간 (미리보기에서 고른 시작~끝). 없으면 처음부터
            c0 = min(max(float((clip or {}).get("start") or 0.0), 0.0), max(dsec - 0.1, 0.0))
            c1 = (clip or {}).get("end")
            c1 = min(float(c1), dsec) if c1 and float(c1) > c0 + 0.05 else dsec
            src0 = sec_to_us(snap_to_frame(c0))
            dur = min(dur, sec_to_us(c1) - src0)        # 고른 구간이 문장보다 짧으면 구간 길이까지만
        else:
            src0 = 0
        if dur < 100_000:
            logs.append(f"⚠ {si}: 나오는 시간이 너무 짧아 뺐습니다 — {f.name}")
            return None
        mat_id = str(uuid.uuid4()).upper()
        src_dur_us = IMAGE_SOURCE_DUR_US if is_img else sec_to_us(dsec)
        materials.append(_media_material_dict(mat_id, src_file, w, h, src_dur_us, is_img))
        seg = _media_segment_dict(str(uuid.uuid4()).upper(), mat_id, src0, dur, a, is_img,
                                  place=_slot_place(slot, w, h, canvas))
        seg["volume"] = 0.0        # 말소리 위에 겹치는 자료라 자료 영상 소리는 끈다
        return seg

    def pick_slot(place: str, f: Path, dur: int, sym: str = "") -> str:
        if place in BROLL_SLOTS and place != "chart_multi":
            return place
        # 찾기 표시 기호로 정한 종류가 있으면 그 종류 자리 안에서 (없으면 파일 이름·확장자로)
        return choose_broll_slot(MARK_KIND.get(sym) or broll_kind(f), dur, history)

    # 시간 순서대로 놓는다 (대본 순서와 실제 말한 순서가 다를 수 있음)
    order = sorted(range(len(sections)),
                   key=lambda i: times[i][0] if i < len(times) and times[i] else 1 << 62)
    for idx in order:
        sec, tm = sections[idx], (times[idx] if idx < len(times) else None)
        items = sec.get("items") or [{"no": None, "place": sec.get("place", "auto"),
                                      "files": sec.get("files") or []}]
        starts = (item_starts[idx] if item_starts and idx < len(item_starts) else None) or []
        bno = sec.get("no", idx + 1)
        if not any(it.get("files") or it.get("extras") for it in items):
            continue
        if tm is None:
            logs.append(f"⚠ {bno}번 괄호: 자막에서 대본 위치를 못 찾아 자료를 넣지 않았습니다")
            continue
        t0, t1 = tm
        if sec.get("line"):
            t1 = final_duration                                 # 차트 나열: 마지막 문장 ~ 영상 끝까지
            # 마지막 문장이 짧아 정한 간격대로 다 못 나오면 그만큼 일찍 시작한다 (마지막 차트도 0.5초는 보이게)
            _it = items[0]
            _need = int(_it.get("gap_us", CHART_STAGGER_US)) * (len(_it.get("files") or []) - 1) + 500_000
            if t1 - t0 < _need:
                t0 = max(0, t1 - _need)
        t0 = max(t0, max(track_end) if track_end else 0)        # 앞 괄호 자료와 겹치지 않게
        if sec.get("line") and t1 - t0 < _need:
            logs.append(f"⚠ 차트 나열: 앞 자료와 겹치지 않게 하느라 간격대로 다 못 나와요 "
                        f"({(t1 - t0) / 1e6:.2f}초 안에 {len(items[0].get('files') or [])}개) — 간격을 줄여 보세요")
        t1 = min(t1, final_duration)
        if t1 - t0 < 100_000:
            logs.append(f"⚠ {bno}번 괄호: 자막 길이가 너무 짧아 건너뜁니다")
            continue

        # 사용자가 더 넣은 자료: 이 괄호의 자료들 '위' 줄에 쌓는다 (나중에 한꺼번에 놓음)
        pending_extras: list[tuple[int, dict, str]] = []     # (시작 us, extra, 이름)

        def place_extras(base_lane: int):
            for j, (a, ex, si) in enumerate(pending_extras):
                files = [f for f in (usable(x, si) for x in ex.get("files") or []) if f]
                if not files:
                    continue
                f = files[0]
                if ex.get("custom"):
                    slot_name, slot = "custom", ex["custom"]
                else:
                    slot_name = pick_slot(ex.get("place") or "auto", f, t1 - a)
                    slot = BROLL_SLOTS[slot_name]
                seg = make_seg(f, a, t1, slot, si, ex.get("clip"))
                if seg:
                    put(base_lane + j, seg)
                    history.append(slot_name)
                    note(si, a, a + seg["target_timerange"]["duration"], base_lane + j, slot_name, f.name, True)
                    logs.append(f"{si} 추가 자료 {a / 1e6:.1f}~{t1 / 1e6:.1f}초 · {base_lane + j + 1}번째 줄 · "
                                f"{slot['label']} · {f.name}")

        # ── 번호 없는 괄호: 예전처럼 (차트 여러 개면 나란히, 아니면 나눠서 차례로) ──
        if len(items) == 1 and items[0].get("no") is None:
            it = items[0]
            si = "차트 나열" if sec.get("line") else f"{bno}번 괄호"
            files = [f for f in (usable(x, si) for x in it.get("files") or []) if f]
            # 본 자료 칸이 비어 있어도 '추가 자료'는 넣는다 (그때는 맨 아래 줄부터)
            place = it.get("place") or "auto"
            multi = place == "chart_multi" and len(files) >= 2
            if multi and len(files) > CHART_MULTI_MAX:
                logs.append(f"⚠ {si}: 차트 여러 개는 {CHART_MULTI_MAX}개까지 — 나머지는 뺐습니다")
                files = files[:CHART_MULTI_MAX]
            names, slot_name = [], ""
            # 차트 나열은 화면 미리보기와 같은 자막 위치 기준 (프로젝트에 저장된 자막 y 는 -0.8 처럼 실제 보이는 자리와 다를 수 있음)
            lay_canvas = {**canvas, "subtitle_y": canvas.get("line_subtitle_y", canvas.get("subtitle_y", -0.1941))} \
                if sec.get("line") else canvas
            lay = chart_multi_place([size_of(f) for f in files], lay_canvas) if multi else []
            gap_us = int(it.get("gap_us", CHART_STAGGER_US))
            # 차트 나열 + 흐리게: 흐린 차트 세트와 안 흐린 차트 세트를 둘 다 넣는다 (사용자 요청 2026-12-19)
            #   안 흐린 세트 = 아래 줄들, 흐린 세트 = 그 위 줄들 (캡컷에서 필요 없는 줄만 끄거나 지우면 됨)
            both = multi and bool(sec.get("line")) and bool(it.get("blur"))
            plan = [(k, f, False) for k, f in enumerate(files)]
            if both:
                plan += [(k, f, True) for k, f in enumerate(files)]
            inner_lanes: dict[int, list[dict]] = {}       # 차트 여러 개 = 복합 클립 안쪽 줄들
            inner_mats: list[dict] = []
            for pi, (k, f, blur_copy) in enumerate(plan):
                if multi:
                    a = min(t0 + gap_us * k, max(t0, t1 - 500_000))   # 차트 사이 간격만큼 늦게 하나씩
                    b, lane = t1, (len(files) + k if blur_copy else k)
                    slot_name = "chart_multi"
                    slot = lay[k]
                else:
                    step = (t1 - t0) // len(files)
                    a = t0 + step * k
                    b = t1 if k == len(files) - 1 else a + step
                    lane = 0
                    if it.get("custom"):
                        slot_name, slot = "custom", it["custom"]
                    else:
                        slot_name = pick_slot(place, f, b - a, it.get("sym", ""))
                        slot = BROLL_SLOTS[slot_name]
                n_before = len(materials)
                seg = make_seg(f, a, b, slot, si, None if multi else it.get("clip"))
                want_blur = blur_copy if both else it.get("blur")
                if seg and want_blur and (slot_name.startswith("chart") or slot_name == "custom"):
                    add_blur(seg)
                if seg and multi:
                    # 복합 클립 안쪽으로: 재료도 안쪽 draft 로 옮기고, 시간은 복합 클립 시작 기준
                    inner_mats.extend(materials[n_before:])
                    del materials[n_before:]
                    seg["target_timerange"]["start"] -= t0
                    inner_lanes.setdefault(lane, []).append(seg)
                    note(si, a, a + seg["target_timerange"]["duration"], 1 if both and blur_copy else 0, slot_name,
                         f.name + (" (흐리게)" if both and blur_copy else ""))
                    if not blur_copy:
                        names.append(f.name)
                elif seg:
                    put(lane, seg)
                    note(si, a, a + seg["target_timerange"]["duration"], lane, slot_name,
                         f.name + (" (흐리게)" if both and blur_copy else ""))
                    if not multi:
                        history.append(slot_name)
                    if not blur_copy:
                        names.append(f.name)
            if multi and inner_lanes:
                # 흐린 세트와 안 흐린 세트는 복합 클립을 따로 (사용자 요청 2026-12-22): 안 흐린 것 = 아래 줄, 흐린 것 = 위 줄
                n = len(files)
                groups = [[k for k in sorted(inner_lanes) if k < n], [k for k in sorted(inner_lanes) if k >= n]]
                cname = "차트 나열" if sec.get("line") else f"{bno}번 차트"
                for gi, g in enumerate(groups):
                    if not g:
                        continue
                    segs_in = [s for k in g for s in inner_lanes[k]]
                    ids = {s["material_id"] for s in segs_in} | {x for s in segs_in for x in s["extra_material_refs"]}
                    mine = [m for m in inner_mats if m.get("id") in ids]
                    vmat, dmat, cseg = make_compound_clip(
                        [inner_lanes[k] for k in g],
                        [m for m in mine if m.get("type") != "video_effect"],
                        [m for m in mine if m.get("type") == "video_effect"],
                        t1 - t0, t0, canvas, cname + (" 흐리게" if gi else ""))
                    materials.extend([vmat, dmat])
                    put(gi, cseg)                              # 겉에는 세트마다 복합 클립 하나 = 한 줄
            if names:
                if multi:
                    history.append(slot_name)
                logs.append(f"{si} {t0 / 1e6:.1f}~{t1 / 1e6:.1f}초 · "
                            f"{slot['label'] if not multi else BROLL_SLOTS['chart_multi']['label']}"
                            f"{f' · 간격 {gap_us / 1e6:.2f}초 · 복합 클립 {2 if both else 1}개' if multi else ''}{' · 흐리게+그대로 두 세트' if both else ''}"
                            f" · {', '.join(names)}")
            pending_extras = [(t0, ex, si) for ex in it.get("extras") or []]
            place_extras(1 if files else 0)
            continue

        # ── 번호 있는 괄호: 번호마다 한 줄씩 위로 쌓는다 ──
        multi_idx = [k for k, it in enumerate(items) if it.get("place") == "chart_multi"]
        multi_lay = []
        if len(multi_idx) >= 2:
            mf = [next(iter(f for f in (usable(x, "") for x in items[k].get("files") or []) if f), None)
                  for k in multi_idx]
            multi_lay = chart_multi_place([size_of(f) if f else (1080, 1490) for f in mf], canvas)
        for k, it in enumerate(items):
            si = f"{it['no']}번" if it.get("no") is not None else f"{bno}번 괄호"
            a = t0 if k == 0 else max(t0, min(starts[k] if k < len(starts) and starts[k]
                                              is not None else t0, t1 - 100_000))
            pending_extras.extend((a, ex, si) for ex in it.get("extras") or [])
            files = [f for f in (usable(x, si) for x in it.get("files") or []) if f]
            if not files:
                continue
            f = files[0]                                 # 번호마다 자료 하나
            place = it.get("place") or "auto"
            if place == "chart_multi" and len(multi_idx) >= 2:
                j = multi_idx.index(k)
                slot_name, slot = "chart_multi", multi_lay[min(j, len(multi_lay) - 1)]
                a = min(t0 + CHART_STAGGER_US * j, max(t0, t1 - 500_000))   # 1/3초씩 늦게 하나씩
                if it.get("custom"):
                    slot = it["custom"]               # 미리보기에서 직접 옮긴 위치 (차트 이름은 그대로)
            elif it.get("custom"):
                slot_name, slot = "custom", it["custom"]
            else:
                slot_name = pick_slot(place, f, t1 - a, it.get("sym", ""))
                slot = BROLL_SLOTS[slot_name]
            seg = make_seg(f, a, t1, slot, si, it.get("clip"))
            if seg and it.get("blur") and (slot_name.startswith("chart") or slot_name == "custom"):
                add_blur(seg)
            if seg:
                put(k, seg)
                history.append(slot_name)
                note(si, a, a + seg["target_timerange"]["duration"], k, slot_name, f.name)
                logs.append(f"{si} {a / 1e6:.1f}~{t1 / 1e6:.1f}초 · {k + 1}번째 줄 · "
                            f"{BROLL_SLOTS[slot_name]['label'] if slot_name in BROLL_SLOTS else '직접 지정'} · {f.name}")
        place_extras(len(items))
    if summary is not None:
        summary.extend({"warn": True, "msg": l} for l in logs if l.startswith("⚠"))
        summary.extend(sorted(placed, key=lambda x: (x["start"], x["lane"])))
    return materials, tracks, logs


def _copy_material_into(mat_dir: Path, path_str: str, cache: dict) -> str:
    """자료 파일을 그 draft(프로젝트) 폴더 안 materials에 복사하고 복사본 경로를 돌려준다.

    공용 materials 폴더를 가리키면 다음 영상을 만들 때 그 폴더가 바뀌어
    먼저 만든 영상의 자료가 사라지거나 다른 자료로 바뀐다. 영상마다 자기
    서랍을 따로 갖게 하는 것이 자료 보존의 핵심이라, 자료를 넣는 모든
    경로(컷편집·순서 배치·편집 끝난 프로젝트에 자료 넣기)가 이걸 쓴다.
    """
    if not path_str:
        return path_str
    if path_str in cache:
        return cache[path_str]
    src = Path(path_str)
    if not src.exists() or not src.is_file():
        return path_str
    if src.parent == mat_dir:
        out = str(src).replace("\\", "/")
        cache[path_str] = out
        return out
    mat_dir.mkdir(parents=True, exist_ok=True)
    dest = mat_dir / src.name
    n = 1
    # 이름·크기만 같고 내용이 다른 자료를 같은 파일로 착각하면 안 된다
    while dest.exists() and dest.resolve() != src.resolve() and (
            dest.stat().st_size != src.stat().st_size
            or file_hash_full(dest) != file_hash_full(src)):
        dest = mat_dir / f"{src.stem}_{n}{src.suffix}"; n += 1
    if not dest.exists():
        shutil.copy2(src, dest)
    out = str(dest).replace("\\", "/")
    cache[path_str] = out
    return out


def _copy_materials_into(mat_dir: Path, materials: list) -> None:
    """material dict들의 파일 경로를 mat_dir 안 복사본으로 바꾼다 (제자리 수정)."""
    cache: dict[str, str] = {}
    for m in materials:
        for k in ("path", "media_path", "material_url"):
            if m.get(k):
                m[k] = _copy_material_into(mat_dir, m[k], cache)


def _rewrite_material_paths(text: str, src_dir, dst_dir) -> str:
    """draft JSON 글자 안의 '<src_dir>/materials' 경로를 '<dst_dir>/materials'로 바꾼다.

    저장된 경로는 슬래시 표기인데 윈도우 Path 문자열은 역슬래시 표기라,
    양쪽을 슬래시로 통일해서 바꿔야 한다. 역슬래시 표기와 JSON 이스케이프
    표기로 적힌 경우도 함께 바꾼다.
    """
    src_fwd = str(src_dir).replace("\\", "/").rstrip("/") + "/materials"
    dst_fwd = str(dst_dir).replace("\\", "/").rstrip("/") + "/materials"
    text = text.replace(src_fwd, dst_fwd)
    src_back = src_fwd.replace("/", "\\")
    dst_back = dst_fwd.replace("/", "\\")
    text = text.replace(src_back.replace("\\", "\\\\"),
                        dst_back.replace("\\", "\\\\"))
    text = text.replace(src_back, dst_back)
    return text


def _draft_content_dict(timeline_id: str, ratio: str, canvas: dict, tracks: list,
                        videos_materials: list, text_materials: list, final_duration: int,
                        platform: dict, anim_materials: list | None = None) -> dict:
    """draft_content.json 기본 틀 (컷편집·시퀀스·복합 클립 안쪽 공용)."""
    return {
        "id": timeline_id, "version": 360000, "new_version": "171.0.0", "name": "",
        "duration": final_duration, "create_time": 0, "update_time": 0,
        "fps": 30.0, "is_drop_frame_timecode": False, "color_space": -1,
        "config": {
            "video_mute": False, "record_audio_last_index": 1,
            "extract_audio_last_index": 1, "original_sound_last_index": 1,
            "subtitle_recognition_id": "", "subtitle_taskinfo": [],
            "lyrics_recognition_id": "", "lyrics_taskinfo": [],
            "subtitle_sync": True, "lyrics_sync": True, "voice_change_sync": False,
            "sticker_max_index": 1, "adjust_max_index": 1, "material_save_mode": 0,
            "export_range": None, "maintrack_adsorb": True, "combination_max_index": 1,
            "attachment_info": [], "zoom_info_params": None, "system_font_list": [],
            "multi_language_mode": "none", "multi_language_main": "none",
            "multi_language_current": "none", "multi_language_list": [],
            "subtitle_keywords_config": None, "use_float_render": False},
        "canvas_config": {"ratio": ratio, "width": canvas["width"], "height": canvas["height"], "background": None},
        "tracks": tracks, "group_container": None,
        "materials": {
            "flowers": [], "videos": videos_materials, "texts": text_materials,
            "tail_leaders": [], "audios": [], "images": [],
            "effects": [], "stickers": [], "canvases": [], "transitions": [],
            "audio_effects": [], "audio_fades": [], "beats": [],
            "material_animations": anim_materials or [],
            "placeholders": [], "placeholder_infos": [],
            "speeds": [], "common_mask": [], "chromas": [], "text_templates": [],
            "realtime_denoises": [], "audio_pannings": [], "audio_pitch_shifts": [],
            "video_trackings": [], "hsl": [], "drafts": [], "color_curves": [],
            "hsl_curves": [], "primary_color_wheels": [], "log_color_wheels": [],
            "video_effects": [], "audio_balances": [], "handwrites": [],
            "manual_deformations": [], "manual_beautys": [], "plugin_effects": [],
            "sound_channel_mappings": [], "green_screens": [], "shapes": [],
            "material_colors": [], "digital_humans": [], "digital_human_model_dressing": [],
            "smart_crops": [], "ai_translates": [], "audio_track_indexes": [],
            "loudnesses": [], "vocal_beautifys": [], "vocal_separations": [],
            "smart_relights": [], "time_marks": [], "multi_language_refs": [],
            "video_shadows": [], "video_strokes": [], "video_radius": []},
        "keyframes": {"videos": [], "audios": [], "texts": [], "stickers": [],
                      "filters": [], "adjusts": [], "handwrites": [], "effects": []},
        "keyframe_graph_list": [], "platform": platform, "last_modified_platform": platform,
        "mutable_config": None, "cover": None, "retouch_cover": None,
        "extra_info": None, "relationships": [],
        "render_index_track_mode_on": True, "free_render_index_mode_on": False,
        "static_cover_image_path": "", "source": "default", "time_marks": None,
        "path": "", "lyrics_effects": [],
        "uneven_animation_template_info": {"composition": "", "content": "", "order": "", "sub_template_info_list": []},
        "draft_type": "video", "smart_ads_info": {"page_from": "", "routine": "", "draft_url": ""},
        "function_assistant_info": {
            "smart_rec_applied": False, "fixed_rec_applied": False, "auto_adjust": False,
            "auto_adjust_segid_list": [], "color_correction": False, "color_correction_segid_list": [],
            "enhance_quality": False, "smooth_slow_motion": False, "deflicker_segid_list": [],
            "video_noise_segid_list": [], "enhance_quality_segid_list": [], "smart_segid_list": [],
            "retouch": False, "retouch_segid_list": [], "enhande_voice": False,
            "enhance_voice_segid_list": [], "audio_noise_segid_list": [], "auto_caption": False,
            "auto_caption_segid_list": [], "auto_caption_template_id": "", "caption_opt": False,
            "caption_opt_segid_list": [], "eye_correction": False, "eye_correction_segid_list": [],
            "normalize_loudness": False, "normalize_loudness_segid_list": [],
            "normalize_loudness_audio_denoise_segid_list": [], "auto_adjust_fixed": False,
            "auto_adjust_fixed_value": 50.0, "color_correction_fixed": False,
            "color_correction_fixed_value": 50.0, "normalize_loudness_fixed": False,
            "enhande_voice_fixed": False, "retouch_fixed": False, "enhance_quality_fixed": False,
            "smooth_slow_motion_fixed": False, "fps": {"num": 0, "den": 1}}}


def _finalize_draft(output_dir: Path, draft_name: str, ratio: str, canvas: dict,
                    videos_materials: list, text_materials: list, tracks: list,
                    final_duration: int, source_paths: list[Path],
                    timeline_id: str, project_id: str, draft_id: str, ts: int,
                    anim_materials: list | None = None) -> Path:
    """draft_content/project/meta 조립 + 폴더 저장 (컷편집·시퀀스 공용)."""
    platform = {"os": "windows", "os_version": "10.0.26200", "app_id": 359289,
                "app_version": "8.7.0", "app_source": "cc",
                "device_id": "", "hard_disk_id": "", "mac_address": ""}

    draft_content = _draft_content_dict(timeline_id, ratio, canvas, tracks, videos_materials,
                                        text_materials, final_duration, platform, anim_materials)

    project_json = {
        "config": {"color_space": -1, "render_index_track_mode_on": False, "use_float_render": False},
        "create_time": ts, "id": project_id, "main_timeline_id": timeline_id,
        "timelines": [{"create_time": ts, "id": timeline_id, "is_marked_delete": False, "name": "타임라인 01", "update_time": ts}],
        "update_time": ts, "version": 0}

    capcut_root = Path(os.environ.get("USERPROFILE", "")) / \
        "AppData" / "Local" / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft"
    draft_folder_path = capcut_root / draft_name
    src_values = [str(p).replace("\\", "/") for p in source_paths]

    draft_meta_info = {
        "cloud_draft_cover": False, "cloud_draft_sync": False, "cloud_package_completed_time": "",
        "draft_cloud_capcut_purchase_info": "", "draft_cloud_last_action_download": False,
        "draft_cloud_package_type": "", "draft_cloud_purchase_info": "",
        "draft_cloud_template_id": "", "draft_cloud_tutorial_info": "",
        "draft_cloud_videocut_purchase_info": "",
        "draft_cover": "draft_cover.jpg", "draft_deeplink_url": "",
        "draft_enterprise_info": {"draft_enterprise_extra": "", "draft_enterprise_id": "", "draft_enterprise_name": "", "enterprise_material": []},
        "draft_fold_path": str(draft_folder_path).replace("\\", "/"), "draft_id": draft_id,
        "draft_is_ae_produce": False, "draft_is_ai_packaging_used": False,
        "draft_is_ai_shorts": False, "draft_is_ai_translate": False,
        "draft_is_article_video_draft": False, "draft_is_cloud_temp_draft": False,
        "draft_is_from_deeplink": "false", "draft_is_invisible": False,
        "draft_is_pippit_draft": False, "draft_is_web_article_video": False,
        "draft_materials": [
            {"type": 0, "value": src_values},
            {"type": 1, "value": []}, {"type": 2, "value": []}, {"type": 3, "value": []},
            {"type": 6, "value": []}, {"type": 7, "value": []}, {"type": 8, "value": []}],
        "draft_materials_copied_info": [], "draft_name": draft_name,
        "draft_need_rename_folder": False, "draft_new_version": "",
        "draft_removable_storage_device": "",
        "draft_root_path": str(capcut_root).replace("/", "\\"),
        "draft_segment_extra_info": [], "draft_timeline_materials_size_": 0,
        "draft_type": "", "draft_web_article_video_enter_from": "",
        "tm_draft_cloud_completed": "", "tm_draft_cloud_entry_id": -1,
        "tm_draft_cloud_modified": 0, "tm_draft_cloud_parent_entry_id": -1,
        "tm_draft_cloud_space_id": -1, "tm_draft_cloud_user_id": -1,
        "tm_draft_create": ts, "tm_draft_modified": ts,
        "tm_draft_removed": 0, "tm_duration": final_duration}

    draft_dir = output_dir / draft_name
    draft_dir.mkdir(parents=True, exist_ok=True)   # materials 복사본 보존

    def write(name, data):
        (draft_dir / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    write("draft_content.json", draft_content)
    write("draft_meta_info.json", draft_meta_info)
    write("project.json", project_json)
    write("attachment_pc_common.json", {
        "ai_packaging_infos": [], "ai_packaging_report_info": {"caption_id_list": [], "commercial_material": "", "material_source": "", "method": "", "page_from": "", "style": "", "task_id": "", "text_style": "", "tos_id": "", "video_category": ""},
        "broll": {"ai_packaging_infos": [], "ai_packaging_report_info": {"caption_id_list": [], "commercial_material": "", "material_source": "", "method": "", "page_from": "", "style": "", "task_id": "", "text_style": "", "tos_id": "", "video_category": ""}},
        "commercial_music_category_ids": [], "pc_feature_flag": 0, "recognize_tasks": [],
        "reference_lines_config": {"horizontal_lines": [], "is_lock": False, "is_visible": False, "vertical_lines": []},
        "safe_area_type": 0, "template_item_infos": [], "unlock_template_ids": []})
    write("attachment_pc_timeline.json", {"reference_lines_config": {"horizontal_lines": [], "is_lock": False, "is_visible": False, "vertical_lines": []}, "safe_area_type": 0})
    write("timeline_layout.json", {"dockItems": [{"dockIndex": 0, "ratio": 1, "timelineIds": [timeline_id], "timelineNames": ["타임라인 01"]}], "layoutOrientation": 1})
    write("performance_opt_info.json", {"manual_cancle_precombine_segs": None, "need_auto_precombine_segs": None})
    write("draft_agency_config.json", {"is_auto_agency_enabled": False, "is_auto_agency_popup": False, "is_single_agency_mode": False, "marterials": None, "use_converter": True, "video_resolution": 720})
    write("draft_biz_config.json", {})
    (draft_dir / "draft_cover.jpg").write_bytes(b"")
    return draft_dir


def build_draft(
    video_path: Path,
    silences: list[dict],
    total_duration_sec: float,
    output_dir: Path,
    draft_name: str = "CapCut_Agent_Draft",
    subtitles: list[dict] | None = None,
    ratio: str = "9:16",
    max_sub_chars: int = MAX_SUBTITLE_CHARS,
    script_text: str = "",
    append_files: list[Path] | None = None,
    image_dur_sec: float = DEFAULT_IMAGE_DUR_SEC,
    title_text: str = "",
    date_text: str = "",
    effect_dur_sec: float = 0.0,
    bg_files: set[str] | None = None,
    bg_stroke: bool = True,
    stroke_size: float = 0.15,
    stroke_alpha: float = 0.6,
    unify_place: bool = True,
    head_trim: float = 0.0,
    tail_trim: float = 0.0,
    min_clip_sec: float = 0.0,
    drop_clips: set[int] | None = None,
    cutouts: dict[str, str] | None = None,
    keep_override: list[tuple[float, float, int, int]] | None = None,
    broll_sections: list[dict] | None = None,
    broll_log: list[str] | None = None,
    broll_summary: list[dict] | None = None,
    subtitle_y: float | None = None,
    main_gain_db: float = 0.0,
    split_audio: bool = False,
    subtitle_override: list[dict] | None = None,
    broll_cache: dict | None = None,
    broll_script_text: str | None = None,
) -> Path:
    """
    main_gain_db: 컷편집 영상 클립 소리 키우기 (dB). 캡컷 볼륨 값 = 10^(dB/20).
    split_audio: True면 메인 영상 소리를 끄고, 뽑아낸 오디오를 별도 오디오 트랙에
                 같은 컷으로 넣는다 (캡컷 '오디오 분리'와 같은 결과).
    subtitle_override: 자막 미리보기에서 수정한 자막 목록. 있으면 그대로 쓴다.
    keep_override: 처리 중에 확정한 컷 클립(같은 말 반복 자르기까지 반영). 있으면 그대로 쓴다.
    broll_sections: 대본 [ ] 괄호마다 {"span": (a, b), "no": 칸 번호,
                     "items": [{"no", "start", "keyword", "place", "files"}]}
                   그 괄호 자막이 나오는 컷 클립 동안 자료를 영상 위에 겹쳐 넣는다.
                   괄호 안 번호가 여러 개면 번호마다 위 줄에 쌓는다.
    subtitles:     Whisper 원본 인식 결과 (원본 영상 타임스탬프 + 단어별 시각 기준).
                   발화가 있는 모든 영상 클립 위에 자막 클립을 텍스트 트랙으로 삽입한다.
    ratio:         "9:16" (숏츠 1080x1920, 기본) 또는 "16:9" (가로 1920x1080)
    max_sub_chars: 자막 한 조각 최대 글자 수 (±3자 허용)
    script_text:   대본. 있으면 정답 텍스트로 정렬해 오탈자 교정 + 반복 제거
    append_files:  컷편집 영상 뒤에 순서대로 이어붙일 영상/이미지 파일들 (통합 모드)
    image_dur_sec: 이어붙일 이미지 1장의 노출 시간(초)
    title_text:    상단 제목 (첫 줄 빨강 + 나머지 흰색, 템플릿 스타일)
    date_text:     하단 날짜 (노란색, 보통 오늘 날짜 MM-DD)
    effect_dur_sec: 0보다 크면 모든 자료화면에 랜덤 등장 효과를 이 길이(초)로 부여
                   (메인 컷편집 영상에는 적용하지 않음)
    bg_files:      배경제거를 적용할 파일 경로 집합 (선택한 것만)
    bg_stroke:     배경제거 후 흰색 발광 획 적용 여부
    stroke_size:   획 굵기 (0~1)
    unify_place:   이어붙이는 자료화면의 크기·위치를 MEDIA_PLACE로 통일
    """
    bg_files = bg_files or set()
    canvas = dict(CANVAS_PRESETS.get(ratio, CANVAS_PRESETS["9:16"]))
    if subtitle_y is not None:                 # 화면에서 정한 자막 위치 (차트 배치도 이 기준)
        canvas["subtitle_y"] = subtitle_y
    max_sub_chars = resolve_sub_chars(max_sub_chars, ratio)   # 0 이하면 비율에 맞춰 자동
    src_width, src_height = get_video_resolution(video_path)

    video_str   = str(video_path).replace("\\", "/")
    material_id = str(uuid.uuid4()).upper()
    timeline_id = str(uuid.uuid4()).upper()
    project_id  = str(uuid.uuid4()).upper()
    draft_id    = str(uuid.uuid4()).upper()
    track_id    = str(uuid.uuid4()).upper()
    total_us    = sec_to_us(total_duration_sec)
    ts          = now_us()

    # ── keep 구간 (자막 리매핑과 동일한 함수 공유 → 타이밍 완전 일치) ──
    keep_ranges = keep_override or compute_keep_ranges(silences, total_duration_sec,
                                                       head_trim, tail_trim, min_clip_sec, drop_clips)

    # ── 비디오 세그먼트 ──────────────────────────────────
    main_vol = round(10 ** (max(-60.0, min(20.0, main_gain_db)) / 20), 6)   # +17dB → 7.079458
    segments = []
    timeline_cursor_us = 0
    for ks, ke, tl_s, tl_e in keep_ranges:
        src_start = sec_to_us(snap_to_frame(ks))
        src_end   = sec_to_us(snap_to_frame(ke))
        dur = src_end - src_start
        segments.append({
            "id": str(uuid.uuid4()).upper(),
            "material_id": material_id,
            "source_timerange": {"start": src_start, "duration": dur},
            "target_timerange": {"start": timeline_cursor_us, "duration": dur},
            "clip": {
                "alpha": 1.0,
                "flip": {"horizontal": False, "vertical": False},
                "rotation": 0.0,
                "scale": {"x": 1.0, "y": 1.0},
                "transform": {"x": 0.0, "y": 0.0},
            },
            "cartoon": False,
            "enable_adjust": True,
            "enable_color_correct_adjust": False,
            "enable_color_curves": True,
            "enable_lut": True,
            "enable_smart_color_adjust": False,
            "extra_material_refs": [],
            "is_placeholder": False,
            "is_tone_modify": False,
            "last_nonzero_volume": main_vol,
            "render_index": 0,
            "reverse": False,
            "speed": 1.0,
            "template_id": "",
            "template_scene": "default",
            "track_attribute": 0,
            "track_render_index": 0,
            "type": "video",
            "uniform_scale": {"on": True, "value": 1.0},
            "visible": True,
            "volume": 0.0 if split_audio else main_vol,
            "hdr_settings": None,
            "intensifies_audio": False,
            "loop": False,
        })
        timeline_cursor_us += dur

    # ── 이어붙일 파일들(통합 모드): 컷편집 영상 뒤에 순서대로 배치 ──
    extra_materials = []
    appended_segments = []          # 효과는 이 클립들에만 적용
    cutouts = cutouts or {}
    for f in (append_files or []):
        mat_id = str(uuid.uuid4()).upper()
        # 배경제거를 고른 이미지는 미리 만들어 둔 투명 PNG로 바꿔 넣는다
        # (캡컷 배경제거 버튼을 안 눌러도 처음부터 제대로 보이게)
        src_file = Path(cutouts[str(f)]) if str(f) in cutouts else f
        src_file = prepare_image_for_capcut(src_file)   # 찌그러짐 방지 (회전·형식 정리)
        w, h, dsec, is_img = get_media_info(src_file)
        if is_img:
            src_dur_us = IMAGE_SOURCE_DUR_US
            seg_dur = sec_to_us(image_dur_sec)
        else:
            if not dsec:
                continue
            src_dur_us = sec_to_us(dsec)
            seg_dur = src_dur_us
        if seg_dur < 100_000:
            continue
        mat = _media_material_dict(mat_id, src_file, w, h, src_dur_us, is_img)
        extra_materials.append(mat)
        seg = _media_segment_dict(
            str(uuid.uuid4()).upper(), mat_id, 0, seg_dur, timeline_cursor_us, is_img,
            place=_place_for(is_img, canvas) if unify_place else None)
        segments.append(seg)
        appended_segments.append(seg)
        timeline_cursor_us += seg_dur

    final_duration = timeline_cursor_us

    # ── 자막 텍스트 트랙 ─────────────────────────────────
    # 단어별 발화 시각 기준으로 각 영상 클립에 자막을 배분 →
    # 발화가 있는 모든 클립 위에 자막 클립이 올라간다.
    # max_sub_chars(±3) 초과 텍스트는 같은 클립 위에서 여러 자막 클립으로 균형 분할.
    text_materials = []
    text_segments = []
    sub_chunks = []
    if subtitle_override is not None:
        sub_chunks = subtitle_override
    elif subtitles:
        sub_chunks = subtitle_chunks_for_timeline(subtitles, keep_ranges, max_sub_chars, script_text)

    # ── 대본 [ ] 구간 자료: 그 구간 자막이 나오는 동안 영상 위에 겹쳐 넣기 ──
    broll_tracks: list[list[dict]] = []
    broll_files: list[Path] = []
    broll_effects: list[dict] = []         # 차트 '흐리게' 효과 재료
    broll_drafts: list[dict] = []          # 차트 여러 개 복합 클립 (drafts 재료)
    if broll_sections:
        if not sub_chunks:
            if broll_log is not None:
                broll_log.append("⚠ 자막이 없어서 [ ] 구간 자료를 넣지 못했습니다 (자막 켜고 다시 실행)")
            if broll_summary is not None:
                broll_summary.append({"warn": True, "msg": "⚠ 자막이 없어서 [ ] 자료를 하나도 넣지 못했습니다 — 자막 생성을 켜고 다시 실행하세요"})
        else:
            if broll_cache is not None and "times" in broll_cache:
                # 자막 수정 재생성: 자료 자리를 처음 계산 그대로 쓴다
                times = broll_cache["times"]
                item_starts = broll_cache["item_starts"]
            else:
                times = locate_script_spans(
                    broll_script_text if broll_script_text is not None else script_text,
                    [tuple(s["span"]) for s in broll_sections], sub_chunks)
                _nf = sum(1 for t in times if t)
                if broll_log is not None and len(broll_sections) >= 3 and _nf * 2 < len(broll_sections):
                    broll_log.append(f"⚠ 대본과 자막이 많이 달라요 — 자료 넣을 문장 {len(broll_sections)}개 중 {_nf}개만 찾음 (대본이 이 영상 것인지 확인)")
                times = expand_to_clips(times, keep_ranges)
                # 괄호 안 두 번째 번호부터: 그 번호가 나오는 자막 시각
                item_starts = []
                for sec, tm in zip(broll_sections, times):
                    its = sec.get("items") or []
                    later = [(it["start"], sec["span"][1]) for it in its[1:]]
                    found = locate_script_spans(broll_script_text if broll_script_text is not None else script_text,
                                                later, sub_chunks,
                                                precise_start=True) if later and tm else []
                    item_starts.append([tm[0] if tm else None]
                                       + [x[0] if x else None for x in found])
                if broll_cache is not None:
                    broll_cache["times"] = times
                    broll_cache["item_starts"] = item_starts
            b_mats, broll_tracks, b_logs = build_broll_overlays(
                broll_sections, times, canvas, final_duration, cutouts, item_starts, broll_summary)
            extra_materials.extend(m for m in b_mats if m.get("type") not in ("video_effect", "combination"))
            broll_effects.extend(m for m in b_mats if m.get("type") == "video_effect")
            broll_drafts.extend(m for m in b_mats if m.get("type") == "combination")
            for sec in broll_sections:
                for it in sec.get("items") or [sec]:
                    for x in [it] + (it.get("extras") or []):
                        broll_files.extend(Path(f) for f in (x.get("files") or []) if f)
            if broll_log is not None:
                broll_log.extend(b_logs)

    # ── 랜덤 등장 효과 ───────────────────────────────────
    # 메인(컷편집) 영상에는 넣지 않고, 자료화면(뒤에 이어붙인 것 + [ ] 구간 자료)에만 적용.
    # 자료화면 하나하나에 전부 효과를 넣되, 서로 다른 효과가 나오도록 무작위로 고른다.
    anim_materials = assign_random_effects(
        appended_segments + sorted((sg for tr in broll_tracks for sg in tr),
                                   key=lambda sg: sg["target_timerange"]["start"]),
        effect_dur_sec, draft_name)

    if sub_chunks:
        for idx, chunk in enumerate(sub_chunks):
            text_mat_id = str(uuid.uuid4()).upper()
            text_seg_id = str(uuid.uuid4()).upper()
            text_materials.append(_make_text_material(text_mat_id, chunk["text"]))
            text_segments.append(_make_text_segment(
                text_seg_id, text_mat_id, chunk["start_us"], chunk["end_us"],
                transform_y=canvas["subtitle_y"],
                render_index=15000 + idx,
            ))

    # ── 상단 제목 / 하단 날짜 (템플릿 스타일, 영상 전체 길이) ──
    overlay_tracks = []
    for txt, style, make_mat in (
        (date_text.strip(),  DATE_STYLE,  _make_date_material),
        (title_text.strip(), TITLE_STYLE, _make_title_material),
    ):
        if not txt or final_duration <= 0:
            continue
        mat_id = str(uuid.uuid4()).upper()
        anim_id = str(uuid.uuid4()).upper()
        text_materials.append(make_mat(mat_id, txt))
        anim_materials.append(_make_sticker_animation(anim_id))
        overlay_tracks.append({
            "attribute": 0, "flag": 0, "id": str(uuid.uuid4()).upper(),
            "is_default_name": True, "name": "", "type": "text",
            "segments": [_make_overlay_text_segment(
                str(uuid.uuid4()).upper(), mat_id, 0, final_duration, style, anim_id)],
        })

    # ── 오디오 분리: 뽑아낸 소리를 별도 오디오 트랙에 같은 컷으로 ──
    audio_materials = []
    audio_track = None
    audio_path = None
    if split_audio:
        audio_path = extract_audio_file(
            video_path, output_dir / f"{draft_name}_오디오.m4a")
        if not audio_path:
            # 추출 실패인데 영상까지 무음으로 두면 소리가 통째로 사라진다 → 되돌린다
            for seg in segments[:len(keep_ranges)]:
                seg["volume"] = main_vol
            if broll_log is not None:
                broll_log.append("⚠ 오디오 분리에 실패해서 영상 소리를 그대로 뒀어요 (분리 안 됨)")
        if audio_path:
            a_mat_id = str(uuid.uuid4()).upper()
            a_path_str = str(audio_path).replace("\\", "/")
            audio_materials.append({
                "id": a_mat_id, "type": "music", "path": a_path_str,
                "duration": total_us, "name": audio_path.name,
                "category_id": "", "category_name": "local",
                "source_platform": 0, "local_material_id": a_mat_id,
                "music_id": "", "resource_id": "", "check_flag": 1,
                "effect_id": "", "formula_id": "", "intensifies_path": "",
                "is_ai_clone_tone": False, "is_ai_clone_tone_post": False,
                "is_text_edit_overdub": False, "is_ugc": False,
                "local_id": "", "mock_id": "", "request_id": "",
                "source_from": "", "source_platform_name": "",
                "team_id": "", "text_id": "", "tone_category_id": "",
                "tone_category_name": "", "tone_effect_id": "",
                "tone_effect_name": "", "tone_platform": "",
                "tone_second_category_id": "", "tone_second_category_name": "",
                "tone_speaker": "", "tone_type": "", "video_id": "",
                "wave_points": [],
            })
            a_segs = []
            cursor = 0
            for ks, ke, _tl_s, _tl_e in keep_ranges:
                src_start = sec_to_us(snap_to_frame(ks))
                dur = sec_to_us(snap_to_frame(ke)) - src_start
                a_segs.append({
                    "id": str(uuid.uuid4()).upper(), "material_id": a_mat_id,
                    "source_timerange": {"start": src_start, "duration": dur},
                    "target_timerange": {"start": cursor, "duration": dur},
                    "type": "audio", "volume": main_vol,
                    "last_nonzero_volume": main_vol, "speed": 1.0,
                    "cartoon": False, "enable_adjust": True,
                    "enable_color_correct_adjust": False,
                    "enable_color_curves": True, "enable_lut": True,
                    "enable_smart_color_adjust": False,
                    "extra_material_refs": [], "is_placeholder": False,
                    "is_tone_modify": False, "render_index": 0,
                    "reverse": False, "template_id": "",
                    "template_scene": "default", "track_attribute": 0,
                    "track_render_index": 0, "visible": True,
                    "clip": None, "hdr_settings": None,
                    "intensifies_audio": False, "loop": False,
                    "uniform_scale": {"on": True, "value": 1.0},
                })
                cursor += dur
            audio_track = {"attribute": 0, "flag": 0,
                           "id": str(uuid.uuid4()).upper(),
                           "is_default_name": True, "name": "분리된 오디오",
                           "segments": a_segs, "type": "audio"}

    # ── tracks 구성 ──────────────────────────────────────
    tracks = [
        {"attribute": 0, "flag": 0, "id": track_id,
         "is_default_name": True, "name": "", "segments": segments, "type": "video"}
    ]
    for b_segs in broll_tracks:            # 자료 겹침 트랙 (메인 영상 위)
        if b_segs:
            tracks.append({"attribute": 0, "flag": 0, "id": str(uuid.uuid4()).upper(),
                           "is_default_name": True, "name": "", "segments": b_segs,
                           "type": "video"})
    if text_segments:
        tracks.append({
            "attribute": 0, "flag": 0, "id": str(uuid.uuid4()).upper(),
            "is_default_name": True, "name": "", "segments": text_segments, "type": "text"
        })
    tracks.extend(overlay_tracks)
    if audio_track:
        tracks.append(audio_track)

    # ── platform ─────────────────────────────────────────
    platform = {
        "os": "windows", "os_version": "10.0.26200",
        "app_id": 359289, "app_version": "8.7.0", "app_source": "cc",
        "device_id": "", "hard_disk_id": "", "mac_address": ""
    }

    # 자료 파일을 draft 폴더 안에 복사해 둔다 — 다음 영상을 만들 때
    # 공용 materials 폴더가 바뀌어도 이 draft 자료가 날아가지 않게.
    _mat_dir = output_dir / draft_name / "materials"
    _copied: dict[str, str] = {}
    _copy_materials_into(_mat_dir, extra_materials)
    for _dm in broll_drafts:                # 복합 클립 안쪽 차트 파일도 같이
        _copy_materials_into(_mat_dir, _dm["draft"]["materials"]["videos"])
    for _m in audio_materials:
        if _m.get("path"):
            _m["path"] = _copy_material_into(_mat_dir, _m["path"], _copied)
    broll_files = [Path(_copy_material_into(_mat_dir, str(f).replace("\\", "/"), _copied))
                   for f in broll_files]

    # ── draft_content.json ───────────────────────────────
    draft_content = {
        "id": timeline_id,
        "version": 360000,
        "new_version": "171.0.0",
        "name": "",
        "duration": final_duration,
        "create_time": 0,
        "update_time": 0,
        "fps": 30.0,
        "is_drop_frame_timecode": False,
        "color_space": -1,
        "config": {
            "video_mute": False, "record_audio_last_index": 1,
            "extract_audio_last_index": 1, "original_sound_last_index": 1,
            "subtitle_recognition_id": "", "subtitle_taskinfo": [],
            "lyrics_recognition_id": "", "lyrics_taskinfo": [],
            "subtitle_sync": True, "lyrics_sync": True, "voice_change_sync": False,
            "sticker_max_index": 1, "adjust_max_index": 1, "material_save_mode": 0,
            "export_range": None, "maintrack_adsorb": True, "combination_max_index": 1,
            "attachment_info": [], "zoom_info_params": None, "system_font_list": [],
            "multi_language_mode": "none", "multi_language_main": "none",
            "multi_language_current": "none", "multi_language_list": [],
            "subtitle_keywords_config": None, "use_float_render": False
        },
        "canvas_config": {"ratio": ratio, "width": canvas["width"], "height": canvas["height"], "background": None},
        "tracks": tracks,
        "group_container": None,
        "materials": {
            "flowers": [],
            "videos": [{
                "id": material_id, "type": "video",
                "path": video_str, "media_path": video_str,
                "duration": total_us, "width": src_width, "height": src_height,
                "material_name": video_path.name,
                "category_id": "", "category_name": "local",
                "has_audio": True, "source": "none", "source_platform": 0,
                "is_ai_generate_content": False, "is_copyright": False,
                "is_text_edit_overdub": False, "is_unified_beauty_mode": False,
                "local_id": "", "local_material_id": "", "origin_material_id": "",
                "request_id": "", "team_id": "", "text_task_id": "",
                "audio_fade": None, "cartoon_path": "", "check_flag": 63,
                "crop": {
                    "lower_left_x": 0.0, "lower_left_y": 1.0,
                    "lower_right_x": 1.0, "lower_right_y": 1.0,
                    "upper_left_x": 0.0, "upper_left_y": 0.0,
                    "upper_right_x": 1.0, "upper_right_y": 0.0
                },
                "crop_ratio": "free", "crop_scale": 1.0,
                "extra_type_option": 0, "formula_id": "", "freeze": None,
                "intensifies_audio_path": "", "material_id": material_id,
                "material_url": video_str,
                "matting": {"flag": 0, "has_use_quick_brush": False,
                            "has_use_quick_eraser": False,
                            "interactiveTime": [], "path": "", "strokes": []},
                "object_locked": None,
                "picture_from": "none", "picture_set_category_id": "",
                "picture_set_category_name": "",
                "reverse_intensifies_path": "", "reverse_path": "",
                "smart_motion": None,
                "stable": {"matrix_path": "", "stable_level": 0,
                           "time_range": {"duration": 0, "start": 0}},
                "text_camera_move": [],
                "video_algorithm": {"algorithms": [], "deflicker": None,
                                    "motion_blur_config": None, "noise_reduction": None,
                                    "path": "", "time_range": None}
            }] + extra_materials,
            "texts": text_materials,
            "tail_leaders": [], "audios": audio_materials, "images": [],
            "effects": [], "stickers": [], "canvases": [], "transitions": [],
            "audio_effects": [], "audio_fades": [], "beats": [],
            "material_animations": anim_materials, "placeholders": [], "placeholder_infos": [],
            "speeds": [], "common_mask": [], "chromas": [], "text_templates": [],
            "realtime_denoises": [], "audio_pannings": [], "audio_pitch_shifts": [],
            "video_trackings": [], "hsl": [], "drafts": broll_drafts, "color_curves": [],
            "hsl_curves": [], "primary_color_wheels": [], "log_color_wheels": [],
            "video_effects": broll_effects, "audio_balances": [], "handwrites": [],
            "manual_deformations": [], "manual_beautys": [], "plugin_effects": [],
            "sound_channel_mappings": [], "green_screens": [], "shapes": [],
            "material_colors": [], "digital_humans": [], "digital_human_model_dressing": [],
            "smart_crops": [], "ai_translates": [], "audio_track_indexes": [],
            "loudnesses": [], "vocal_beautifys": [], "vocal_separations": [],
            "smart_relights": [], "time_marks": [], "multi_language_refs": [],
            "video_shadows": [], "video_strokes": [], "video_radius": []
        },
        "keyframes": {"videos": [], "audios": [], "texts": [], "stickers": [],
                      "filters": [], "adjusts": [], "handwrites": [], "effects": []},
        "keyframe_graph_list": [],
        "platform": platform,
        "last_modified_platform": platform,
        "mutable_config": None, "cover": None, "retouch_cover": None,
        "extra_info": None, "relationships": [],
        "render_index_track_mode_on": True, "free_render_index_mode_on": False,
        "static_cover_image_path": "", "source": "default", "time_marks": None,
        "path": "", "lyrics_effects": [],
        "uneven_animation_template_info": {"composition": "", "content": "", "order": "", "sub_template_info_list": []},
        "draft_type": "video",
        "smart_ads_info": {"page_from": "", "routine": "", "draft_url": ""},
        "function_assistant_info": {
            "smart_rec_applied": False, "fixed_rec_applied": False,
            "auto_adjust": False, "auto_adjust_segid_list": [],
            "color_correction": False, "color_correction_segid_list": [],
            "enhance_quality": False, "smooth_slow_motion": False,
            "deflicker_segid_list": [], "video_noise_segid_list": [],
            "enhance_quality_segid_list": [], "smart_segid_list": [],
            "retouch": False, "retouch_segid_list": [],
            "enhande_voice": False, "enhance_voice_segid_list": [],
            "audio_noise_segid_list": [], "auto_caption": False,
            "auto_caption_segid_list": [], "auto_caption_template_id": "",
            "caption_opt": False, "caption_opt_segid_list": [],
            "eye_correction": False, "eye_correction_segid_list": [],
            "normalize_loudness": False, "normalize_loudness_segid_list": [],
            "normalize_loudness_audio_denoise_segid_list": [],
            "auto_adjust_fixed": False, "auto_adjust_fixed_value": 50.0,
            "color_correction_fixed": False, "color_correction_fixed_value": 50.0,
            "normalize_loudness_fixed": False, "enhande_voice_fixed": False,
            "retouch_fixed": False, "enhance_quality_fixed": False,
            "smooth_slow_motion_fixed": False,
            "fps": {"num": 0, "den": 1}
        }
    }

    # ── project.json ─────────────────────────────────────
    project_json = {
        "config": {"color_space": -1, "render_index_track_mode_on": False, "use_float_render": False},
        "create_time": ts, "id": project_id, "main_timeline_id": timeline_id,
        "timelines": [{"create_time": ts, "id": timeline_id, "is_marked_delete": False, "name": "타임라인 01", "update_time": ts}],
        "update_time": ts, "version": 0
    }

    # ── draft_meta_info.json ─────────────────────────────
    capcut_root = Path(os.environ.get("USERPROFILE", "")) / \
        "AppData" / "Local" / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft"
    draft_folder_path = capcut_root / draft_name

    draft_meta_info = {
        "cloud_draft_cover": False, "cloud_draft_sync": False,
        "cloud_package_completed_time": "",
        "draft_cloud_capcut_purchase_info": "", "draft_cloud_last_action_download": False,
        "draft_cloud_package_type": "", "draft_cloud_purchase_info": "",
        "draft_cloud_template_id": "", "draft_cloud_tutorial_info": "",
        "draft_cloud_videocut_purchase_info": "",
        "draft_cover": "draft_cover.jpg", "draft_deeplink_url": "",
        "draft_enterprise_info": {"draft_enterprise_extra": "", "draft_enterprise_id": "", "draft_enterprise_name": "", "enterprise_material": []},
        "draft_fold_path": str(draft_folder_path).replace("\\", "/"),
        "draft_id": draft_id,
        "draft_is_ae_produce": False, "draft_is_ai_packaging_used": False,
        "draft_is_ai_shorts": False, "draft_is_ai_translate": False,
        "draft_is_article_video_draft": False, "draft_is_cloud_temp_draft": False,
        "draft_is_from_deeplink": "false", "draft_is_invisible": False,
        "draft_is_pippit_draft": False, "draft_is_web_article_video": False,
        "draft_materials": [
            # 자료 경로는 원본(공용 폴더)이 아니라 이 draft 안 복사본을 적는다
            {"type": 0, "value": [video_str]
             + list(dict.fromkeys(m["path"] for m in extra_materials if m.get("path")))
             + [m["path"] for m in audio_materials if m.get("path")]},
            {"type": 1, "value": []}, {"type": 2, "value": []},
            {"type": 3, "value": []}, {"type": 6, "value": []},
            {"type": 7, "value": []}, {"type": 8, "value": []}
        ],
        "draft_materials_copied_info": [], "draft_name": draft_name,
        "draft_need_rename_folder": False, "draft_new_version": "",
        "draft_removable_storage_device": "",
        "draft_root_path": str(capcut_root).replace("/", "\\"),
        "draft_segment_extra_info": [], "draft_timeline_materials_size_": 0,
        "draft_type": "", "draft_web_article_video_enter_from": "",
        "tm_draft_cloud_completed": "", "tm_draft_cloud_entry_id": -1,
        "tm_draft_cloud_modified": 0, "tm_draft_cloud_parent_entry_id": -1,
        "tm_draft_cloud_space_id": -1, "tm_draft_cloud_user_id": -1,
        "tm_draft_create": ts, "tm_draft_modified": ts,
        "tm_draft_removed": 0, "tm_duration": final_duration
    }

    # ── 폴더 저장 ─────────────────────────────────────────
    # 위에서 draft 폴더 안 materials에 복사해 둔 자료는 지우면 안 된다
    # (폴더를 통째로 지우면 draft가 없는 자료 경로를 가리키게 된다).
    draft_dir = output_dir / draft_name
    _mat_keep = None
    if (draft_dir / "materials").is_dir():
        _mat_keep = output_dir / f".{draft_name}.materials_keep_{uuid.uuid4().hex[:8]}"
        shutil.move(str(draft_dir / "materials"), str(_mat_keep))
    if draft_dir.exists():
        shutil.rmtree(draft_dir)
    draft_dir.mkdir(parents=True)
    if _mat_keep is not None:
        shutil.move(str(_mat_keep), str(draft_dir / "materials"))

    def write(name, data):
        (draft_dir / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    write_subdrafts(draft_dir, broll_drafts, draft_id)      # 복합 클립 안쪽 draft (경로의 프로젝트 id 도 채움)
    write("draft_content.json", draft_content)
    write("draft_meta_info.json", draft_meta_info)
    write("project.json", project_json)
    write("attachment_pc_common.json", {
        "ai_packaging_infos": [], "ai_packaging_report_info": {"caption_id_list": [], "commercial_material": "", "material_source": "", "method": "", "page_from": "", "style": "", "task_id": "", "text_style": "", "tos_id": "", "video_category": ""},
        "broll": {"ai_packaging_infos": [], "ai_packaging_report_info": {"caption_id_list": [], "commercial_material": "", "material_source": "", "method": "", "page_from": "", "style": "", "task_id": "", "text_style": "", "tos_id": "", "video_category": ""}},
        "commercial_music_category_ids": [], "pc_feature_flag": 0, "recognize_tasks": [],
        "reference_lines_config": {"horizontal_lines": [], "is_lock": False, "is_visible": False, "vertical_lines": []},
        "safe_area_type": 0, "template_item_infos": [], "unlock_template_ids": []
    })
    write("attachment_pc_timeline.json", {"reference_lines_config": {"horizontal_lines": [], "is_lock": False, "is_visible": False, "vertical_lines": []}, "safe_area_type": 0})
    write("timeline_layout.json", {"dockItems": [{"dockIndex": 0, "ratio": 1, "timelineIds": [timeline_id], "timelineNames": ["타임라인 01"]}], "layoutOrientation": 1})
    write("performance_opt_info.json", {"manual_cancle_precombine_segs": None, "need_auto_precombine_segs": None})
    write("draft_agency_config.json", {"is_auto_agency_enabled": False, "is_auto_agency_popup": False, "is_single_agency_mode": False, "marterials": None, "use_converter": True, "video_resolution": 720})
    write("draft_biz_config.json", {})
    (draft_dir / "draft_cover.jpg").write_bytes(b"")

    return draft_dir


def sort_files_by_download_time(paths: list[Path]) -> list[Path]:
    """다운로드(저장) 시간 순 정렬 — 파일 생성/수정 시각 중 이른 값 기준, 오름차순."""
    def key(p: Path):
        try:
            st = p.stat()
            # Windows는 st_ctime이 생성시각, mtime과 함께 더 이른 쪽을 다운로드 시각으로
            return min(getattr(st, "st_ctime", st.st_mtime), st.st_mtime)
        except Exception:
            return 0.0
    return sorted(paths, key=key)


def build_sequence_draft(
    files: list[Path],
    output_dir: Path,
    draft_name: str = "CapCut_Sequence",
    ratio: str = "9:16",
    image_dur_sec: float = DEFAULT_IMAGE_DUR_SEC,
    bg_files: set[str] | None = None,
    stroke_size: float = 0.15,
    unify_place: bool = True,
    cutouts: dict[str, str] | None = None,
    effect_dur_sec: float = 0.0,
    title_text: str = "",
    date_text: str = "",
) -> tuple[Path, list[str]]:
    """
    선택한 영상/이미지 파일들을 다운로드(저장) 시간 순으로 메인 트랙에 이어붙인 draft 생성.
    배경제거를 고른 이미지는 미리 만들어 둔 투명 PNG(cutouts)로 바꿔 넣는다.
    반환: (draft 폴더, 배치된 파일명 순서 목록)
    """
    bg_files = bg_files or set()
    canvas = CANVAS_PRESETS.get(ratio, CANVAS_PRESETS["9:16"])
    ordered = sort_files_by_download_time(list(files))

    timeline_id = str(uuid.uuid4()).upper()
    project_id  = str(uuid.uuid4()).upper()
    draft_id    = str(uuid.uuid4()).upper()
    track_id    = str(uuid.uuid4()).upper()
    ts = now_us()

    segments = []
    videos_materials = []
    placed = []
    cursor = 0
    cutouts = cutouts or {}
    for f in ordered:
        if not f.exists():
            continue
        src_file = Path(cutouts[str(f)]) if str(f) in cutouts else f
        src_file = prepare_image_for_capcut(src_file)   # 찌그러짐 방지 (회전·형식 정리)
        w, h, dsec, is_img = get_media_info(src_file)
        if is_img:
            src_dur_us = IMAGE_SOURCE_DUR_US
            seg_dur = sec_to_us(image_dur_sec)
        else:
            if not dsec:
                continue
            src_dur_us = sec_to_us(dsec)
            seg_dur = src_dur_us
        if seg_dur < 100_000:
            continue
        mat_id = str(uuid.uuid4()).upper()
        mat = _media_material_dict(mat_id, src_file, w, h, src_dur_us, is_img)
        videos_materials.append(mat)
        segments.append(_media_segment_dict(
            str(uuid.uuid4()).upper(), mat_id, 0, seg_dur, cursor, is_img,
            place=_place_for(is_img, canvas) if unify_place else None))
        cursor += seg_dur
        placed.append(f.name)

    if not segments:
        raise ValueError("배치할 수 있는 영상/이미지 파일이 없습니다.")

    # 자료화면 하나하나에 빠짐없이 랜덤 등장 효과
    anim_materials = assign_random_effects(segments, effect_dur_sec, draft_name)

    final_duration = cursor
    tracks = [{"attribute": 0, "flag": 0, "id": track_id,
               "is_default_name": True, "name": "", "segments": segments, "type": "video"}]

    # 상단 제목 / 하단 날짜 (컷편집 모드와 똑같은 스타일·위치)
    text_materials: list = []
    for txt, style, make_mat in (
        (date_text.strip(),  DATE_STYLE,  _make_date_material),
        (title_text.strip(), TITLE_STYLE, _make_title_material),
    ):
        if not txt or final_duration <= 0:
            continue
        mat_id = str(uuid.uuid4()).upper()
        anim_id = str(uuid.uuid4()).upper()
        text_materials.append(make_mat(mat_id, txt))
        anim_materials.append(_make_sticker_animation(anim_id))
        tracks.append({
            "attribute": 0, "flag": 0, "id": str(uuid.uuid4()).upper(),
            "is_default_name": True, "name": "", "type": "text",
            "segments": [_make_overlay_text_segment(
                str(uuid.uuid4()).upper(), mat_id, 0, final_duration, style, anim_id)],
        })

    # 순서 배치 자료도 이 draft 폴더 안에 복사한다 — 공용 폴더를 가리키면
    # 다음 영상을 만들 때 먼저 만든 순서 배치 영상의 자료가 바뀐다.
    _copy_materials_into(output_dir / draft_name / "materials", videos_materials)
    draft_dir = _finalize_draft(output_dir, draft_name, ratio, canvas,
                                videos_materials, text_materials, tracks, final_duration,
                                [Path(m["path"]) for m in videos_materials],
                                timeline_id, project_id, draft_id, ts,
                                anim_materials)
    return draft_dir, placed


# ══════════════════════════════════════════════════════════
# API
# ══════════════════════════════════════════════════════════

@app.get("/")
async def index():
    # 새 버전으로 덮어써도 브라우저가 예전 화면을 기억해 보여주지 않게 (사용자 보고 2026-12-21: '차트 나열 없네')
    return FileResponse(STATIC_DIR / "index.html",
                        headers={"Cache-Control": "no-store, must-revalidate", "Pragma": "no-cache"})


@app.post("/api/process")
async def process_video(
    request: Request,
    video_path: str,
    noise_db: float = -30.0,
    min_silence: float = 0.2,   # 손편집본은 0.13초 쉼도 자름 → 0.3보다 0.2가 맞다
    head_trim: float = 0.0,      # 클립 앞을 더 깎는 양 (ms)
    tail_trim: float = 0.0,      # 클립 뒤를 더 깎는 양 (ms)
    min_clip: float = 0.0,       # 이보다 짧은 클립은 버림 (초, 0이면 끄기)
    ng_short: float = 0.0,       # 같은 말 반복 중 이보다 짧은 테이크 삭제 (초, 0이면 끄기)
    auto_noise: bool = True,     # 무음 기준(dB)을 영상에 맞춰 자동으로 고름
    use_subtitle: bool = False,
    ratio: str = "9:16",
    max_sub_chars: int = MAX_SUBTITLE_CHARS,
    sub_y: float | None = None,  # 자막 위치 (draft 값, 예: -0.1941). 없으면 화면 비율 기본값
    gain_db: float = 17.0,       # 소리를 이만큼 키운 뒤 컷편집 (사용자 지정 2026-12: 17dB). 0이면 그대로
    ng_restart: bool = True,     # 한 클립 안에서 말을 다시 시작한 앞부분(엔지) 지우기
    split_audio: bool = False,   # 영상 소리를 별도 오디오 트랙으로 분리
    script_takes: bool = True,   # 대본 기준으로 NG 테이크 정리 (같은 문장 반복 제거)
    asr_group: bool = True,     # 쉼 0.8초 안으로 이어진 클립은 한 덩어리로 인식 (빠르고 짧은 조각 오인식이 줄어듦)
    last_complete: bool = True,  # 같은 문장은 끝까지 말한 테이크 중 마지막 것 (사용자 제안 2026-12-18)
):
    # POST body(JSON)로 대본 + 이어붙일 파일 목록을 받는다:
    #   {"script": "...", "append_files": ["C:/a.mp4", "C:/b.jpg"], "image_dur": 3.0}
    script_text = ""
    orig_script = ""
    append_files: list[Path] = []
    image_dur = DEFAULT_IMAGE_DUR_SEC
    title_text = ""
    date_text = ""
    effect_dur = 0.0
    bg_files: set[str] = set()
    stroke_size = 0.15
    unify_place = True
    broll_in: list = []
    chart_line_in = None
    try:
        raw = await request.body()
        if raw:
            body = json.loads(raw.decode("utf-8"))
            script_text = (body.get("script") or "").strip()
            orig_script = str(body.get("orig_script") or "").strip()
            broll_in = body.get("broll") or []
            chart_line_in = body.get("chart_line")
            append_files = [Path(p) for p in (body.get("append_files") or []) if p]
            image_dur = float(body.get("image_dur") or DEFAULT_IMAGE_DUR_SEC)
            title_text = (body.get("title") or "").strip()
            date_text = (body.get("date") or "").strip()
            effect_dur = float(body.get("effect_dur") or 0)
            bg_files = {str(Path(p)) for p in (body.get("bg_files") or []) if p}
            stroke_size = float(body.get("stroke_size") or 0.15)
            unify_place = body.get("unify_place", True)
    except Exception:
        script_text = orig_script = ""

    # 대본의 [ ]는 자료 넣을 구간 표시 → 괄호는 빼고 대본으로 쓴다 (자막에 괄호가 나오지 않게)
    # 대본의 [ ]·번호·찾기 기호(;말;)는 자료 표시 → 빼고 대본으로 쓴다 (자막에 나오지 않게)
    # 대본 칸 두 개 (사용자 2026-12-23): 원본 대본 = 자막·컷편집 / 자료 대본([ ]·번호·찾기 기호) = 자료 자리만.
    # 원본 칸이 비어 있으면 예전처럼 자료 대본 하나로 둘 다 한다.
    marked_script, script_text, broll_script, broll_brackets = split_two_scripts(orig_script, script_text)
    _script_warn = two_scripts_warning(orig_script, broll_script if orig_script else "")
    broll_sections = []
    for i, br in enumerate(broll_brackets):
        got = broll_in[i] if i < len(broll_in) and isinstance(broll_in[i], dict) else {}
        got_items = got.get("items") or ([{"place": got.get("place", "auto"),
                                           "files": got.get("files") or []}] if got else [])
        items = []
        for k, it in enumerate(br["items"]):
            g = got_items[k] if k < len(got_items) and isinstance(got_items[k], dict) else {}
            bg = g.get("bg") if g.get("bg") in ("cut", "cut_stroke") else "none"
            # 사용자가 이 문장에 더 넣은 자료 → 위로 쌓는다
            extras = []
            for e in (g.get("extras") or []):
                if isinstance(e, dict) and e.get("files"):
                    extras.append({"place": e.get("place", "auto"), "custom": _custom_place(e.get("custom")), "clip": _clip_range(e.get("clip")),
                                   "bg": e.get("bg") if e.get("bg") in ("cut", "cut_stroke") else "none",
                                   "files": [f for f in e["files"] if f][:1]})
            items.append({**it, "place": g.get("place", "auto"), "bg": bg, "blur": bool(g.get("blur")),
                          "custom": _custom_place(g.get("custom")), "clip": _clip_range(g.get("clip")),
                          "files": [f for f in (g.get("files") or []) if f], "extras": extras})
        if any(it["files"] or it["extras"] for it in items):
            broll_sections.append({"span": br["span"], "no": i + 1, "items": items})
    _cl, _cl_msg = chart_line_section(broll_script, chart_line_in)
    if _cl:
        broll_sections.append(_cl)

    # 자막 글자 수: 0 이하면 '자동' → 화면 비율(숏츠/롱폼)에 맞는 권장값
    auto_chars = not (max_sub_chars and max_sub_chars > 0)
    sub_chars = resolve_sub_chars(max_sub_chars, ratio)
    if not auto_chars and ratio == "9:16":
        # 화면의 글자 수(기본 12)는 '한 줄 최대'다. 줄 나누기가 노리는 길이는 그보다 2자 짧게 잡아야
        # 손편집본(중앙 9자, 상위 10% 12자)과 맞는다 (손편집본 8개 일치: 12 그대로 71.0% → 10 으로 75.9%)
        sub_chars = max(sub_chars - 2, 6)

    async def event_stream() -> AsyncGenerator[str, None]:
        if _job_running["on"]:
            yield f"data: {json.dumps({'step': 'error', 'msg': '이미 처리 중이에요. 끝나거나 취소한 뒤 다시 눌러주세요.'})}\n\n"
            return
        _job_running["on"] = True
        _cancel_event.clear()
        sub_chunks: list[dict] = []
        srt_name = ""
        try:
            video = Path(video_path)
            if not video.exists():
                yield f"data: {json.dumps({'step': 'error', 'msg': f'파일을 찾을 수 없습니다: {video_path}'})}\n\n"
                return
            if _script_warn:
                yield f"data: {json.dumps({'step': 'probe', 'msg': _script_warn})}\n\n"
            if orig_script:
                yield f"data: {json.dumps({'step': 'probe', 'msg': '자막·컷편집은 원본 대본으로, 자료 자리는 자료 대본으로 합니다'})}\n\n"
            if auto_chars:
                _rname = '숏츠(세로)' if ratio == '9:16' else '롱폼(가로)'
                yield f"data: {json.dumps({'step': 'probe', 'msg': f'자막 글자 수 자동: {_rname} → 한 줄 {sub_chars}자'})}\n\n"

            yield f"data: {json.dumps({'step': 'upload', 'msg': f'파일 확인: {video.name}'})}\n\n"

            yield f"data: {json.dumps({'step': 'probe', 'msg': '영상 정보 분석 중...'})}\n\n"
            duration = get_video_duration(video)
            if _cancel_event.is_set():
                yield f"data: {json.dumps({'step': 'cancelled', 'msg': '취소했어요.'})}\n\n"
                return

            # ── 무음 기준(dB) 자동 선택 ──────────────────────
            # 방 소음 크기가 영상마다 달라서 고정 -40dB로는 무음이 안 잘리는 경우가 많다.
            # 오디오만 뽑아 여러 기준으로 실제 재보고, 말을 토막내기 직전 값을 고른다.
            level_wav = None
            db_used = noise_db          # 클로저 안에서 바꿀 값은 지역 변수로 복사
            if auto_noise:
                yield f"data: {json.dumps({'step': 'silence', 'msg': '소리 크기 분석 중... (무음 기준 자동 선택)'})}\n\n"
                loop0 = asyncio.get_event_loop()
                level_wav = await loop0.run_in_executor(None, extract_audio_wav, video)
                if level_wav:
                    picked, lines = await loop0.run_in_executor(
                        None, auto_noise_db, level_wav, min_silence, duration,
                        head_trim / 1000.0, tail_trim / 1000.0, min_clip, gain_db)
                    for ln in lines:
                        yield f"data: {json.dumps({'step': 'silence', 'msg': ln})}\n\n"
                    db_used = picked
                else:
                    yield f"data: {json.dumps({'step': 'silence', 'msg': f'⚠ 소리 분석 실패 → 설정값 {db_used}dB 사용'})}\n\n"

            _g = f'소리 +{gain_db:g}dB 키운 뒤(기준도 같이 +{gain_db:g}) · ' if gain_db else ''
            yield f"data: {json.dumps({'step': 'silence', 'msg': f'무음 구간 감지 중... ({_g}{db_used}dB / {min_silence}s)'})}\n\n"
            silences = detect_silence(level_wav or video, db_used, min_silence,
                                      total_duration=duration, gain_db=gain_db)
            if level_wav:
                try:
                    level_wav.unlink()
                except OSError:
                    pass
            yield f"data: {json.dumps({'step': 'silence_done', 'msg': f'무음 구간 {len(silences)}개 발견', 'silences': silences})}\n\n"
            if _cancel_event.is_set():
                yield f"data: {json.dumps({'step': 'cancelled', 'msg': '취소했어요.'})}\n\n"
                return

            keep_ranges = compute_keep_ranges(silences, duration,
                                              head_trim / 1000.0, tail_trim / 1000.0, min_clip)
            if not keep_ranges:
                # 전부 무음으로 잡히면 빈 draft 가 만들어졌다 (오류 점검 2026-12) → 이유를 알려주고 멈춘다
                yield f"data: {json.dumps({'step': 'error', 'msg': '말소리를 하나도 못 찾았어요 (영상 전체가 무음으로 잡힘). 노이즈 임계값을 -40쪽으로 내리거나 소리 키우기 값을 올려서 다시 해주세요.'})}\n\n"
                return
            tight = []
            if head_trim or tail_trim:
                tight.append(f"앞 여유 {-head_trim:+.0f}ms / 뒤 여유 {-tail_trim:+.0f}ms")
            if min_clip:
                tight.append(f"{min_clip}초 미만 클립 제외")
                n_all = len(compute_keep_ranges(silences, duration,
                                                head_trim / 1000.0, tail_trim / 1000.0, 0.0))
                n_cut = n_all - len(keep_ranges)
                if n_cut > 0:
                    tight.append(f"이 옵션으로 {n_cut}개 삭제됨")
                if n_all and n_cut / n_all > 0.3:
                    warn = (f'⚠ 클립의 {n_cut/n_all*100:.0f}%가 짧다고 삭제됐습니다. '
                            f'말이 통째로 빠질 수 있으니 “짧은 클립 버리기”를 끄거나 '
                            f'최소 무음 길이를 올려보세요.')
                    yield f"data: {json.dumps({'step': 'silence', 'msg': warn})}\n\n"
            if tight:
                yield f"data: {json.dumps({'step': 'silence', 'msg': '컷 조정: ' + ', '.join(tight)})}\n\n"
            yield f"data: {json.dumps({'step': 'silence', 'msg': f'컷 클립 {len(keep_ranges)}개'})}\n\n"

            # 자막 인식
            raw_subs = None
            subtitle_count = 0
            drop_set: set[int] = set()   # 삭제한 반복 엔지컷 번호
            want_sub = use_subtitle   # 클로저 안에서 끄기 위해 지역 변수로 복사
            if ng_short > 0 and not want_sub:
                yield f"data: {json.dumps({'step': 'silence', 'msg': '⚠ 반복 엔지컷 삭제는 자막(음성인식)이 켜져 있어야 합니다. 이번엔 건너뜁니다.'})}\n\n"
            if want_sub:
                # 자막 패키지가 없으면 자동 설치 (포터블 runtime 포함)
                loop = asyncio.get_event_loop()
                yield f"data: {json.dumps({'step': 'asr', 'msg': '자막 기능 확인 중... (없으면 자동 설치, 수 분 소요)'})}\n\n"
                ok, msg = await loop.run_in_executor(None, ensure_faster_whisper)
                if not ok:
                    yield f"data: {json.dumps({'step': 'asr', 'msg': f'⚠ 자막 기능을 준비하지 못했습니다: {msg}'})}\n\n"
                    yield f"data: {json.dumps({'step': 'asr', 'msg': '⚠ 자막 없이 컷편집만 진행합니다. (인터넷 연결 확인 후 다시 시도하세요)'})}\n\n"
                    want_sub = False
                else:
                    yield f"data: {json.dumps({'step': 'asr', 'msg': msg})}\n\n"

            if want_sub:
                _how = '이어서 말한 것끼리 한 번에 인식합니다' if asr_group else '하나씩 따로 인식합니다 (그 클립 소리만 → 옆 클립 말이 섞이지 않음)'
                yield f"data: {json.dumps({'step': 'asr', 'msg': f'클립 {len(keep_ranges)}개를 {_how}. 첫 실행 시 모델 다운로드 ~3GB'})}\n\n"
                async with _asr_lock:
                    loop = asyncio.get_event_loop()
                    prog: dict = {"done": 0, "total": len(keep_ranges)}
                    _current_progress.clear(); _current_progress.update(prog)
                    prog = _current_progress
                    _cut_ranges = list(keep_ranges)          # 무음 컷 직후 클립 (말끝 여유 계산용)
                    _quiet: list[tuple[float, float]] = []
                    if script_text and script_takes and last_complete and ng_short <= 0 and not min_clip:
                        try:
                            _soft = await loop.run_in_executor(
                                None, lambda: detect_silence(video, db_used - QUIET_DB, min_silence,
                                                             total_duration=duration, gain_db=gain_db))
                            _quiet = quiet_speech(keep_ranges, compute_keep_ranges(
                                _soft, duration, head_trim / 1000.0, tail_trim / 1000.0, 0.0))
                            keep_ranges = with_quiet(keep_ranges, _quiet)
                        except Exception:
                            _quiet, keep_ranges = [], list(_cut_ranges)
                    task = loop.run_in_executor(
                        None, transcribe_all_clips, video, keep_ranges, script_text, prog,
                        0.8 if asr_group else 0.0, marked_script)
                    last = -1
                    n_total = len(keep_ranges)
                    while not task.done():
                        await asyncio.sleep(2)
                        if prog.get("phase") == "retry":
                            # 빠진 클립만 따로 다시 인식하는 단계 (여기도 진행률을 보여준다)
                            rd, rt = prog.get("rdone", 0), prog.get("rtotal", 0)
                            key, msg = ("r", rd), f'빠진 클립 다시 인식 {rd}/{rt} ...'
                        else:
                            d = prog.get("done", 0)
                            key, msg = ("a", d), f'자막 인식 {d}/{n_total} 클립...'
                        if key != last:
                            last = key
                            yield f"data: {json.dumps({'step': 'asr', 'msg': msg})}\n\n"
                    raw_subs = await task
                if _cancel_event.is_set():
                    yield f"data: {json.dumps({'step': 'cancelled', 'msg': '취소했어요. (인식하던 클립까지만 마치고 멈췄어요)'})}\n\n"
                    return
                yield f"data: {json.dumps({'step': 'asr', 'msg': f'클립별 인식 완료 ({len(raw_subs)}개)'})}\n\n"
                n_halluc = prog.get("halluc", 0)
                if n_halluc:
                    msg_h = f"상투 문구 환각 제거 {n_halluc}개 (시청해주셔서 감사합니다 등)"
                    yield f"data: {json.dumps({'step': 'asr', 'msg': msg_h})}\n\n"

                n_odd = drop_odd_syllable_words(raw_subs, script_text)
                n_dbl = collapse_doubled_words(raw_subs, script_text)
                if n_dbl:
                    yield f"data: {json.dumps({'step': 'asr', 'msg': f'두 번 붙어 인식된 말 {n_dbl}개 하나로 (물류물류 → 물류)'})}\n\n"
                if n_odd:
                    yield f"data: {json.dumps({'step': 'asr', 'msg': f'이상한 글자 받아쓰기 제거 {n_odd}개 (걳·뻇 등)'})}\n\n"
                n_rare = drop_rare_latin(raw_subs, {w.lower() for w in script_text.split()})
                if n_rare:
                    msg_r = f"한 번만 나온 영문 환각 제거 {n_rare}개 (QUES 등)"
                    yield f"data: {json.dumps({'step': 'asr', 'msg': msg_r})}\n\n"
                n_uni = unify_latin_words(raw_subs)
                if n_uni:
                    yield f"data: {json.dumps({'step': 'asr', 'msg': f'영어 표기 통일 {n_uni}개 (NVIDIA/Nvidia/MVDIIA → 한 가지로)'})}\n\n"

                # ── 같은 말 반복(엔지컷) 중 짧은 테이크 삭제 ──
                if ng_short > 0:
                    texts = [s["text"] for s in raw_subs]
                    dropped = find_repeat_ng_clips(keep_ranges, texts, ng_short)
                    if dropped:
                        for k in dropped[:12]:
                            d_sec = (keep_ranges[k][3] - keep_ranges[k][2]) / 1e6
                            line = f'  - 삭제 {k + 1}번 클립 ({d_sec:.2f}초) “{texts[k][:20]}”'
                            yield f"data: {json.dumps({'step': 'asr', 'msg': line})}\n\n"
                        if len(dropped) > 12:
                            yield f"data: {json.dumps({'step': 'asr', 'msg': f'  ... 외 {len(dropped) - 12}개'})}\n\n"
                        drop_set = set(dropped)
                        raw_subs = [s for i, s in enumerate(raw_subs) if i not in drop_set]  # 지운 클립 말은 옆 클립으로 새지 않게
                        keep_ranges = compute_keep_ranges(
                            silences, duration, head_trim / 1000.0, tail_trim / 1000.0,
                            min_clip, drop_set)
                        yield f"data: {json.dumps({'step': 'asr', 'msg': f'반복 엔지컷 {len(dropped)}개 삭제 → 클립 {len(keep_ranges)}개'})}\n\n"
                    else:
                        yield f"data: {json.dumps({'step': 'asr', 'msg': '반복 엔지컷: 삭제할 짧은 중복 없음'})}\n\n"

                # ── 대본이 있으면: 구절마다 끝까지 말한 마지막 테이크를 통째로 고른다 ──
                # (아래 '말 다시 시작' 정리들보다 먼저 — 그것들이 낱말을 먼저 떼면 어느 테이크가 끝까지 말한 건지 못 본다)
                _take_stats: dict = {}
                if script_text and script_takes and last_complete:
                    _loop = asyncio.get_event_loop()
                    _got = await _loop.run_in_executor(
                        None, pick_sentence_takes, keep_ranges, raw_subs, marked_script, _quiet)
                    if _got[2].get("applied") and asr_group:
                        yield f"data: {json.dumps({'step': 'asr', 'msg': '고른 문장마다 앞에 엔지가 붙었는지 다시 들어 봅니다...'})}\n\n"
                        try:
                            _au = await _loop.run_in_executor(None, load_audio_16k, video)
                            _nh = _nt = 0
                            if _au is not None:
                                async with _asr_lock:
                                    keep_ranges, raw_subs, _quiet, _got, _nh, _nt = await _loop.run_in_executor(
                                        None, refine_takes, keep_ranges, raw_subs, marked_script, _quiet, _got, _au, duration, _cancel_event.is_set)
                            _au = None
                            if _nt:
                                yield f"data: {json.dumps({'step': 'asr', 'msg': f'짧게 말한 끝말 {_nt}곳 찾음'})}\n\n"
                            if _nh:
                                yield f"data: {json.dumps({'step': 'asr', 'msg': f'문장 앞에 붙은 엔지 {_nh}곳 찾음'})}\n\n"
                        except Exception as _ex:
                            print("앞 엔지 다시 듣기 실패:", _ex)
                    _got[2].pop("spans", None); _got[2].pop("lost_tail", None)
                    if _got[2].get("applied"):
                        keep_ranges, raw_subs, _take_stats = _got
                        _used_q = [q for q in _quiet if any(k[0] < q[1] - 0.05 and k[1] > q[0] + 0.05 for k in keep_ranges)]
                        if _used_q:
                            _cut_ranges = with_quiet(_cut_ranges, _used_q)
                            yield f"data: {json.dumps({'step': 'asr', 'msg': f'작게 말해서 무음으로 잘렸던 말 {len(_used_q)}곳 살림'})}\n\n"
                    elif _quiet:                 # 못 골랐으면 작은 소리 후보는 없던 걸로
                        _ok = {round(k[0], 3) for k in _cut_ranges}
                        raw_subs = [s for s, k in zip(raw_subs, keep_ranges) if round(k[0], 3) in _ok]
                        keep_ranges = list(_cut_ranges)
                if not _take_stats.get("applied"):
                    # ── 같은 말이 바로 반복되면 그 자리에서 영상 클립을 자른다 ──
                    # ── 다음 클립에서 다시 시작한 말의 앞머리가 이 클립 끝에 남은 것 떼기 ──
                    n_tail = drop_restart_tails(raw_subs)
                    if n_tail:
                        yield f"data: {json.dumps({'step': 'asr', 'msg': f'다음 클립과 겹치는 말끝 {n_tail}곳 정리'})}\n\n"
                    # '짧은 클립 버리기'를 켰으면 그보다 짧은 조각은 만들지 않는다
                    # (조각을 지우면 말이 사라지므로 아예 그 자리에서 자르지 않음)
                    _ng_log: list[str] = []
                    keep_ranges, n_cut = split_clips_at_repeats(keep_ranges, raw_subs,
                                                                max(0.20, min_clip), ng_restart, _ng_log)
                    if _ng_log:
                        _ex = ' / '.join(_ng_log[:4]) + (' …' if len(_ng_log) > 4 else '')
                        yield f"data: {json.dumps({'step': 'asr', 'msg': f'말 다시 시작한 앞부분(엔지) {len(_ng_log)}곳 지움: {_ex}'})}\n\n"
                    if n_cut:
                        yield f"data: {json.dumps({'step': 'asr', 'msg': f'같은 말이 반복된 자리에서 클립 {n_cut}번 잘랐습니다 → 클립 {len(keep_ranges)}개'})}\n\n"

                if script_takes and not script_text:
                    keep_ranges, raw_subs, _take_stats = dedupe_takes_no_script(keep_ranges, raw_subs)
                    if _take_stats.get("applied"):
                        _m = f"대본이 없어 반복 테이크만 정리: 클립 {_take_stats['dropped_clips']}개 버리고 {_take_stats['kept_clips']}개 남김 (대본을 넣으면 더 정확해요)"
                        yield f"data: {json.dumps({'step': 'asr', 'msg': _m})}\n\n"
                    else:
                        yield f"data: {json.dumps({'step': 'asr', 'msg': '⚠ 대본이 없어 NG 테이크 정리를 못 했어요. 대본을 넣으면 같은 문장 반복을 정리합니다.'})}\n\n"
                if script_text and script_takes:
                    if not _take_stats.get("applied"):
                        keep_ranges, raw_subs, _take_stats = select_script_takes(
                            keep_ranges, raw_subs, script_text,
                            head_trim / 1000.0, tail_trim / 1000.0, last_complete=last_complete,
                            marked_script=marked_script)
                    try:
                        (OUTPUT_DIR / "ng_debug.json").write_text(
                            json.dumps(_take_stats, ensure_ascii=False, indent=2), encoding="utf-8")
                    except Exception:
                        pass
                    if _take_stats.get("applied"):
                        _m = f"대본 기준 NG 테이크 정리: 클립 {_take_stats['clips_before']}개 중 {_take_stats['dropped_clips']}개 버리고 {_take_stats['kept_clips']}개 남김 (대본 일치 {_take_stats['coverage']*100:.0f}%, 인식 {_take_stats['spoken']}단어/대본 {_take_stats['script_tokens']}단어  )"
                        yield f"data: {json.dumps({'step': 'asr', 'msg': _m})}\n\n"
                    else:
                        _m = f"⚠ NG 테이크 정리 건너뜀: 대본 일치 {_take_stats.get('coverage',0)*100:.0f}% (인식 {_take_stats.get('spoken',0)}단어/대본 {_take_stats.get('script_tokens',0)}단어, 클립 {_take_stats.get('clips_before',0)}개  )"
                        yield f"data: {json.dumps({'step': 'asr', 'msg': _m})}\n\n"
                if script_text and script_takes:
                    for _miss in (_take_stats.get("missing") or [])[:8]:
                        yield f"data: {json.dumps({'step': 'asr', 'msg': f'⚠ 대본에 있는데 말한 곳을 못 찾은 구절: {_miss}'})}\n\n"
                    for _a, _b, _txt in (_take_stats.get("short") or [])[:8]:
                        _ts = f"{int(_a // 60)}:{_a % 60:04.1f}~{int(_b // 60)}:{_b % 60:04.1f}"
                        yield f"data: {json.dumps({'step': 'asr', 'msg': f'⚠ 끝까지 말한 걸 못 찾아 일부만 들어간 구절 (원본 {_ts}): {_txt}'})}\n\n"
                    for _a, _b, _txt in (_take_stats.get("adlib") or [])[:8]:
                        _ts = f"{int(_a // 60)}:{_a % 60:04.1f}~{int(_b // 60)}:{_b % 60:04.1f}"
                        yield f"data: {json.dumps({'step': 'asr', 'msg': f'⚠ 대본에 없어서 뺀 말 (원본 {_ts}): {_txt}'})}\n\n"
                if script_text:
                    yield f"data: {json.dumps({'step': 'asr', 'msg': f'대본 {len(script_text)}자 수신 → 문맥 대조 교정 중...'})}\n\n"
                else:
                    yield f"data: {json.dumps({'step': 'asr', 'msg': '대본 없음 → Whisper 인식 그대로 사용'})}\n\n"
                # ── 말끝이 잘리지 않게 끝소리가 잦아들 때까지 늘리기 ──
                try:
                    _aud = await asyncio.get_event_loop().run_in_executor(None, load_audio_16k, video)
                except Exception:
                    _aud = None              # 소리를 못 읽으면 최소 여유만
                _before = sum(k[1] - k[0] for k in keep_ranges)
                keep_ranges = extend_clip_tails(keep_ranges, _cut_ranges, _aud, duration)
                _plus = sum(k[1] - k[0] for k in keep_ranges) - _before
                if _plus > 0.05:
                    yield f"data: {json.dumps({'step': 'asr', 'msg': f'말끝 여유: 끝소리가 잘리지 않게 모두 {_plus:.1f}초 늘림'})}\n\n"
                # ── 완성된 클립 다시 듣고 끝말이 잘렸는지 검사 (대본으로 고른 때만 — 끝말을 알아야 검사할 수 있다) ──
                if script_text and script_takes and locals().get("_take_stats", {}).get("applied") and _aud is not None \
                        and not _cancel_event.is_set():
                    yield f"data: {json.dumps({'step': 'asr', 'msg': '완성된 클립 끝말 검사 중...'})}\n\n"
                    try:
                        keep_ranges, _heard_n, _fixed = await asyncio.get_event_loop().run_in_executor(
                            None, lambda k=keep_ranges, g=raw_subs, x=_aud: verify_tails(k, g, x, duration, _cancel_event.is_set))
                        _m = f"끝말 검사: 클립 {len(keep_ranges)}개 중 뒤에 소리가 이어진 {_heard_n}개를 다시 들음 → "
                        _m += f"잘린 끝말 {len(_fixed)}곳 되살림: " + " / ".join(f"…{_t} (+{_p:.1f}초)" for _e, _p, _t in _fixed[:6]) if _fixed else "잘린 곳 없음"
                    except Exception as _err:
                        _m = f"⚠ 끝말 검사를 못 해서 건너뜀 ({_err})"
                    yield f"data: {json.dumps({'step': 'asr', 'msg': _m})}\n\n"
                _stats: dict = {}
                _takes_applied = bool(locals().get("_take_stats", {}).get("applied")) and bool(script_text)
                _eff_script = "" if _takes_applied else script_text
                sub_chunks = subtitle_chunks_for_timeline(raw_subs, keep_ranges, sub_chars,
                                                          _eff_script, _stats)
                _n_sub = settle_subtitle_bounds(sub_chunks, keep_ranges, _aud)
                _aud = None
                if _n_sub:
                    yield f"data: {json.dumps({'step': 'asr', 'msg': f'자막 바뀌는 자리를 말소리에 맞춰 {_n_sub}곳 옮김'})}\n\n"
                if script_text:
                    n_fixed = _stats.get("corrected", 0)
                    yield f"data: {json.dumps({'step': 'asr', 'msg': f'대본 참고 철자 교정 {n_fixed}개 적용'})}\n\n"
                subtitle_count = len(sub_chunks)

                # 자막이 붙은 클립 수 + 영상 클립 길이와 자막 길이가 일치하는지 확인
                with_sub = sum(1 for _k, _e, ts, te in keep_ranges
                               if any(ts <= c["start_us"] < te for c in sub_chunks))
                fit, n_clips = subtitle_coverage_report(sub_chunks, keep_ranges)
                yield f"data: {json.dumps({'step': 'asr', 'msg': f'자막 적용 클립: {with_sub}/{len(keep_ranges)}개'})}\n\n"
                yield f"data: {json.dumps({'step': 'asr', 'msg': f'영상 클립 = 자막 길이 일치: {fit}/{n_clips}개'})}\n\n"

                srt_content = make_srt(sub_chunks)
                srt_name = _unique_file_name(OUTPUT_DIR, f"{video.stem}.srt")
                (OUTPUT_DIR / srt_name).write_text(srt_content, encoding="utf-8")
                yield f"data: {json.dumps({'step': 'asr_done', 'msg': f'자막 {subtitle_count}개 생성 완료', 'srt_name': srt_name})}\n\n"

            valid_appends = [f for f in append_files if f.exists()]
            if valid_appends:
                ordered = sort_files_by_download_time(valid_appends)
                names = ", ".join(f.name for f in ordered)
                yield f"data: {json.dumps({'step': 'draft', 'msg': f'뒤에 이어붙일 파일 {len(ordered)}개 (다운로드 순): {names}'})}\n\n"
                valid_appends = ordered

            extras = []
            if title_text:
                extras.append("제목")
            if date_text:
                extras.append(f"날짜({date_text})")
            if effect_dur > 0:
                extras.append(f"자료화면 전체 랜덤효과 {effect_dur}초")
            if bg_files:
                extras.append(f"배경제거 {len(bg_files)}개 파일")
            if unify_place:
                extras.append("자료화면 크기·위치 통일")
            if extras:
                yield f"data: {json.dumps({'step': 'draft', 'msg': '적용: ' + ', '.join(extras)})}\n\n"

            # ── 배경제거: 우리가 직접 투명 PNG로 만들어 넣는다 ──
            # 캡컷 배경제거는 캡컷이 만든 마스크 파일이 있어야 해서, draft에 켜두기만 하면
            # 검은 화면이 된다. 그래서 이미지는 미리 배경을 지워 넣는다.
            cutouts: dict[str, str] = {}
            bg_imgs = [f for f in valid_appends
                       if str(f) in bg_files and f.suffix.lower() in IMAGE_EXTS]
            bg_vids = [f for f in valid_appends
                       if str(f) in bg_files and f.suffix.lower() not in IMAGE_EXTS]
            if bg_imgs:
                yield f"data: {json.dumps({'step': 'draft', 'msg': f'배경제거 준비 중... (이미지 {len(bg_imgs)}개, 처음 한 번은 모델 176MB 다운로드)'})}\n\n"
                loop = asyncio.get_event_loop()
                ok, msg = await loop.run_in_executor(None, ensure_rembg)
                if not ok:
                    yield f"data: {json.dumps({'step': 'draft', 'msg': f'⚠ 배경제거 준비 실패: {msg} → 원본 이미지 그대로 넣습니다'})}\n\n"
                else:
                    cprog: dict = {"done": 0, "total": len(bg_imgs)}
                    _current_progress.clear(); _current_progress.update(cprog); cprog = _current_progress
                    ctask = loop.run_in_executor(
                        None, build_cutouts, bg_imgs, CUTOUT_DIR, True, stroke_size, cprog)
                    last_c = -1
                    while not ctask.done():
                        await asyncio.sleep(1)
                        dc = cprog.get("done", 0)
                        if dc != last_c:
                            last_c = dc
                            yield f"data: {json.dumps({'step': 'draft', 'msg': f'배경제거 {dc}/{len(bg_imgs)} ...'})}\n\n"
                    cutouts = await ctask
                    fail = len(bg_imgs) - len(cutouts)
                    done_msg = f'배경제거 완료 {len(cutouts)}개 (흰색 발광 테두리 포함)'
                    if fail:
                        done_msg += f' / 실패 {fail}개는 원본 그대로'
                    yield f"data: {json.dumps({'step': 'draft', 'msg': done_msg})}\n\n"
            if bg_vids:
                yield f"data: {json.dumps({'step': 'draft', 'msg': f'⚠ 영상 {len(bg_vids)}개는 배경제거를 캡컷에서 직접 켜주세요 (영상은 미리 처리하지 않습니다)'})}\n\n"

            # ── 대본 [ ] 자료 중 '배경제거'를 고른 이미지 (흰 테두리는 항목마다 선택) ──
            b_cut: dict[bool, list[Path]] = {False: [], True: []}
            for sec in broll_sections:
                for it in [x for i0 in sec["items"] for x in [i0] + i0.get("extras", [])]:
                    if it.get("bg") in ("cut", "cut_stroke"):
                        for f in it["files"]:
                            fp = Path(f)
                            if fp.suffix.lower() in IMAGE_EXTS and fp.exists():
                                b_cut[it["bg"] == "cut_stroke"].append(fp)
            n_bcut = len(b_cut[False]) + len(b_cut[True])
            if n_bcut:
                yield f"data: {json.dumps({'step': 'draft', 'msg': f'[ ] 자료 배경제거 준비 중... (이미지 {n_bcut}개, 처음 한 번은 모델 176MB 다운로드)'})}\n\n"
                loop = asyncio.get_event_loop()
                ok, msg = await loop.run_in_executor(None, ensure_rembg)
                if not ok:
                    yield f"data: {json.dumps({'step': 'draft', 'msg': f'⚠ 배경제거 준비 실패: {msg} → 원본 이미지 그대로 넣습니다'})}\n\n"
                else:
                    made = 0
                    for with_stroke, flist in b_cut.items():
                        if not flist:
                            continue
                        cprog: dict = {"done": 0, "total": len(flist)}
                        _current_progress.clear(); _current_progress.update(cprog); cprog = _current_progress
                        ctask = loop.run_in_executor(
                            None, build_cutouts, flist, CUTOUT_DIR, with_stroke, stroke_size, cprog)
                        last_c = -1
                        while not ctask.done():
                            await asyncio.sleep(1)
                            dc = cprog.get("done", 0)
                            if dc != last_c:
                                last_c = dc
                                kind = '배경제거+흰 테두리' if with_stroke else '배경제거'
                                yield f"data: {json.dumps({'step': 'draft', 'msg': f'{kind} {dc}/{len(flist)} ...'})}\n\n"
                        got = await ctask
                        cutouts.update(got)
                        made += len(got)
                    done_msg = f'[ ] 자료 배경제거 완료 {made}개'
                    if n_bcut - made:
                        done_msg += f' / 실패 {n_bcut - made}개는 원본 그대로'
                    yield f"data: {json.dumps({'step': 'draft', 'msg': done_msg})}\n\n"

            if _cancel_event.is_set():
                yield f"data: {json.dumps({'step': 'cancelled', 'msg': '취소했어요.'})}\n\n"
                return
            if broll_sections:
                n_f = sum(len(it["files"]) + sum(len(e["files"]) for e in it.get("extras", []))
                          for b in broll_sections for it in b["items"])
                yield f"data: {json.dumps({'step': 'draft', 'msg': f'대본 [ ] 구간 {len(broll_sections)}곳에 자료 {n_f}개 넣는 중...'})}\n\n"
            if _cancel_event.is_set():
                yield f"data: {json.dumps({'step': 'cancelled', 'msg': '취소했어요.'})}\n\n"
                return
            yield f"data: {json.dumps({'step': 'draft', 'msg': f'CapCut draft 생성 중... ({ratio})'})}\n\n"
            # 같은 이름 영상을 다시 돌려도 이전 draft를 지우지 않고 (2), (3)… 으로 새로 만든다
            name = _unique_name(OUTPUT_DIR, video.stem)
            if name != video.stem:
                yield f"data: {json.dumps({'step': 'draft', 'msg': f'같은 이름 draft가 있어 이전 것은 그대로 두고 {name}(으)로 새로 만들어요'})}\n\n"
            b_log: list[str] = [_cl_msg] if _cl_msg else []
            b_sum: list[dict] = []
            b_cache: dict = {}
            # keep_override: 같은 말 반복 자르기까지 반영된 클립을 그대로 draft에 쓴다
            # (예전엔 draft에서 무음 기준으로 다시 계산해서, 반복 자른 게 영상에 안 들어갔다)
            draft_dir = build_draft(video, silences, duration, OUTPUT_DIR, name, raw_subs, ratio,
                                    sub_chars, _eff_script if '_eff_script' in locals() else script_text, valid_appends, image_dur,
                                    title_text, date_text, effect_dur, bg_files,
                                    True, stroke_size, 0.6, bool(unify_place),
                                    head_trim / 1000.0, tail_trim / 1000.0, min_clip, drop_set,
                                    cutouts, keep_ranges, broll_sections, b_log, b_sum,
                                    sub_y if (sub_y is not None and -1.0 < sub_y < 1.0) else None,
                                    main_gain_db=gain_db, split_audio=split_audio,
                                    broll_cache=b_cache, broll_script_text=broll_script,
                                    # SRT 와 똑같은 자막(시각까지). 안 넘기면 draft 가 받아쓰기 시각으로 다시 계산해서 자막 자리 맞춘 게 사라진다
                                    subtitle_override=[dict(c) for c in sub_chunks] or None)
            # 자막 미리보기에서 수정 후 다시 만들 수 있게 이번 작업 정보를 보관
            _last_job.clear()
            _last_job.update({
                "args": (video, silences, duration, OUTPUT_DIR, name, raw_subs, ratio,
                         sub_chars, script_text, valid_appends, image_dur,
                         title_text, date_text, effect_dur, bg_files,
                         True, stroke_size, 0.6, bool(unify_place),
                         head_trim / 1000.0, tail_trim / 1000.0, min_clip, drop_set,
                         cutouts, keep_ranges, broll_sections, [], [],
                         sub_y if (sub_y is not None and -1.0 < sub_y < 1.0) else None),
                "gain_db": gain_db, "split_audio": split_audio,
                "sub_chunks": sub_chunks, "video_stem": name,
                "broll_cache": b_cache, "srt_name": srt_name,
            })
            for ln in b_log:
                yield f"data: {json.dumps({'step': 'draft', 'msg': ln})}\n\n"

            yield f"data: {json.dumps({'step': 'done', 'msg': 'draft 생성 완료!', 'draft_dir': str(draft_dir), 'silence_count': len(silences), 'clip_count': len(keep_ranges), 'subtitle_count': subtitle_count, 'append_count': len(valid_appends), 'broll': b_sum if broll_sections else None, 'subtitles': [{'text': c['text'], 'start': c['start_us'] / 1e6, 'end': c['end_us'] / 1e6} for c in sub_chunks]})}\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'step': 'error', 'msg': str(e)})}\n\n"
        finally:
            _job_running["on"] = False

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.post("/api/cancel")
async def cancel_process():
    """취소 버튼: 단계 사이와 클립 인식 사이에서 멈춘다."""
    _cancel_event.set()
    _current_progress["cancel"] = True
    return JSONResponse({"success": True, "msg": "취소 요청을 보냈어요"})


@app.post("/api/rebuild-subtitles")
async def rebuild_subtitles(request: Request):
    """자막 미리보기에서 고친 자막으로 draft를 다시 만든다 (시간은 그대로)."""
    if not _last_job:
        return JSONResponse({"error": "먼저 draft를 한 번 만들어 주세요"}, status_code=400)
    if _job_running["on"]:
        return JSONResponse({"error": "처리 중에는 다시 만들 수 없어요"}, status_code=400)
    body = await request.json()
    texts = body.get("texts") or []
    chunks = _last_job["sub_chunks"]
    if len(texts) != len(chunks):
        return JSONResponse({"error": "자막 개수가 달라요. 다시 실행해 주세요"}, status_code=400)
    edited = [{"text": str(t).strip(), "start_us": c["start_us"], "end_us": c["end_us"]}
              for t, c in zip(texts, chunks) if str(t).strip()]
    loop = asyncio.get_event_loop()
    draft_dir = await loop.run_in_executor(
        None, lambda: build_draft(
            *_last_job["args"], main_gain_db=_last_job["gain_db"],
            split_audio=_last_job["split_audio"], subtitle_override=edited,
            broll_cache=_last_job.get("broll_cache")))
    _last_job["sub_chunks"] = edited
    if _last_job.get("srt_name"):
        (OUTPUT_DIR / _last_job["srt_name"]).write_text(
            make_srt(edited), encoding="utf-8")
    return JSONResponse({"success": True, "draft_dir": str(draft_dir),
                         "subtitle_count": len(edited)})


def _pick_files_windows(multi: bool, title: str, filt: str) -> list[str]:
    """
    Windows 기본 파일 열기 대화상자(.NET WinForms)를 PowerShell로 띄워 경로를 받는다.
    tkinter가 없는 포터블 Python에서도 동작한다. 비Windows/실패 시 빈 리스트.
    filt 형식: "영상·이미지|*.mp4;*.png|모든 파일|*.*"
    """
    ps = (
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$f=New-Object System.Windows.Forms.OpenFileDialog;"
        f"$f.Multiselect=${'true' if multi else 'false'};"
        f"$f.Title='{title}';"
        f"$f.Filter='{filt}';"
        "$f.RestoreDirectory=$true;"
        # 보이지 않는 맨 앞 창을 실제로 띄운 뒤 그 위에 대화상자를 연다
        # (안 띄우면 대화상자가 브라우저 뒤에 숨어서 '안 열리는' 것처럼 보임)
        "$owner=New-Object System.Windows.Forms.Form;"
        "$owner.TopMost=$true; $owner.ShowInTaskbar=$false; $owner.Opacity=0;"
        "$owner.StartPosition='CenterScreen'; $owner.Show(); $owner.Activate();"
        "$r=$f.ShowDialog($owner); $owner.Close();"
        "if($r -eq [System.Windows.Forms.DialogResult]::OK)"
        "{[Console]::Out.Write($f.FileNames -join \"`n\")}"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-Command", ps],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    except FileNotFoundError:
        raise RuntimeError("파일 선택 창은 윈도우에서만 열려요 — 파일을 끌어다 놓거나 경로를 직접 넣어주세요")
    except subprocess.TimeoutExpired:
        raise RuntimeError("파일 선택 창이 10분 동안 닫히지 않아서 취소했어요")
    out = (r.stdout or "").strip()
    if r.returncode != 0 and not out:
        err = (r.stderr or "").strip().splitlines()
        raise RuntimeError("파일 선택 창을 못 열었어요: " + (err[-1] if err else f"코드 {r.returncode}"))
    return [ln.strip() for ln in out.splitlines() if ln.strip()]


_VIDEO_FILTER = "영상 파일|*.mp4;*.mov;*.avi;*.mkv;*.webm;*.m4v|모든 파일|*.*"
_MEDIA_FILTER = ("영상·이미지|*.mp4;*.mov;*.avi;*.mkv;*.webm;*.m4v;"
                 "*.jpg;*.jpeg;*.png;*.webp;*.bmp;*.gif;*.heic;*.heif;*.tif;*.tiff;*.avif;*.jfif;*.jpe;*.pjpeg;*.pjp;*.apng;*.ico;*.dib|모든 파일|*.*")


# 파일 선택 창은 '닫힐 때까지 기다리는' 블로킹 작업이다. async 함수에서 그냥 부르면
# 창이 열려 있는 동안 서버 전체가 멈춰서 브라우저가 'Failed to fetch' 를 낸다.
# → 반드시 별도 스레드(run_in_executor)에서 돌리고, 창이 겹쳐 열리지 않게 잠근다.
_dialog_lock = asyncio.Lock()


async def _pick_async(multi: bool, title: str, filt: str) -> list[str]:
    if _dialog_lock.locked():
        raise RuntimeError("파일 선택 창이 이미 열려 있습니다. 그 창에서 고르세요.")
    async with _dialog_lock:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, _pick_files_windows, multi, title, filt)


@app.get("/api/browse")
async def browse_file():
    try:
        picked = await _pick_async(False, "영상 파일 선택", _VIDEO_FILTER)
        return JSONResponse({"path": picked[0] if picked else ""})
    except Exception as e:
        return JSONResponse({"path": "", "error": str(e)})


@app.get("/api/media")
async def get_media(path: str, request: Request):
    """
    영상 자료를 브라우저에서 재생 (미리보기에서 쓸 구간 고르기용).
    앞뒤로 건너뛰며 볼 수 있게 Range 요청을 직접 처리한다 (starlette 버전과 상관없이).
    """
    p = Path(path)
    if not p.exists() or not p.is_file() or p.suffix.lower() not in VIDEO_EXTS_PLAY:
        raise HTTPException(404, "영상을 찾을 수 없습니다.")
    size = p.stat().st_size
    ctype = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime",
             ".webm": "video/webm", ".mkv": "video/x-matroska", ".avi": "video/x-msvideo"}.get(p.suffix.lower(), "video/mp4")
    rng = request.headers.get("range", "")
    m = re.match(r"bytes=(\d*)-(\d*)", rng)
    if not m:
        return FileResponse(p, media_type=ctype, headers={"Accept-Ranges": "bytes"})
    start = int(m.group(1)) if m.group(1) else max(0, size - int(m.group(2) or 0))
    end = int(m.group(2)) if m.group(1) and m.group(2) else size - 1
    end = min(end, size - 1, start + 4 * 1024 * 1024 - 1)       # 한 번에 4MB씩
    if start >= size:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})

    def chunks():
        with open(p, "rb") as fh:
            fh.seek(start)
            left = end - start + 1
            while left > 0:
                buf = fh.read(min(256 * 1024, left))
                if not buf:
                    break
                left -= len(buf)
                yield buf
    return StreamingResponse(chunks(), status_code=206, media_type=ctype,
                             headers={"Content-Range": f"bytes {start}-{end}/{size}", "Accept-Ranges": "bytes",
                                      "Content-Length": str(end - start + 1)})


VIDEO_EXTS_PLAY = {".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi"}


@app.get("/api/thumb")
async def get_thumb(path: str, w: int = 320, t: float = 0.5):
    """
    선택한 파일의 미리보기 이미지 (목록에서 마우스 올렸을 때 사용).
    이미지는 원본을 그대로, 영상은 첫 프레임을 ffmpeg으로 뽑아 반환한다.
    """
    p = Path(path)
    if not p.exists() or not p.is_file():
        raise HTTPException(404, "파일을 찾을 수 없습니다.")

    if p.suffix.lower() in IMAGE_EXTS:
        # 브라우저가 못 보여주는 형식(heic·tif·jfif 등)은 PNG 사본으로 보여준다
        if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif"):
            return FileResponse(p)
        return FileResponse(prepare_image_for_capcut(p))

    import tempfile
    w = max(160, min(int(w), 1280))           # 마우스 올렸을 때 크게 보려고 크기를 받는다
    t = max(0.0, min(float(t), 36000.0))     # 영상 구간을 고르면 그 시작 장면을 보여준다
    out = Path(tempfile.gettempdir()) / f"_capcut_thumb_{abs(hash(str(p)))}_{w}_{t:.1f}.jpg"
    if not out.exists():
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(p),
             "-frames:v", "1", "-vf", f"scale={w}:-1", str(out)],
            capture_output=True)
    if not out.exists():
        raise HTTPException(404, "미리보기를 만들 수 없습니다.")
    return FileResponse(out, media_type="image/jpeg")


@app.get("/api/browse-multi")
async def browse_files():
    """파일 여러 개 선택 (영상+이미지). 다운로드(저장) 시간 순으로 정렬해서 반환."""
    try:
        picked = await _pick_async(True, "영상·이미지 파일 여러 개 선택", _MEDIA_FILTER)
        ordered = sort_files_by_download_time([Path(p) for p in picked])
        return JSONResponse({"files": [str(p) for p in ordered]})
    except Exception as e:
        return JSONResponse({"files": [], "error": str(e)})


@app.get("/api/slots")
async def get_slots(ratio: str = "9:16"):
    """화면의 '자리 미리보기'용: 자리 수치(캡컷 크기·위치)와 화면 크기를 그대로 준다."""
    canvas = CANVAS_PRESETS.get(ratio, CANVAS_PRESETS["9:16"])
    return JSONResponse({
        "canvas": {"w": canvas["width"], "h": canvas["height"], "subtitle_y": canvas["subtitle_y"]},
        "slots": BROLL_SLOTS,
        "multi": {str(n): chart_multi_layout(n) for n in range(2, 9)},
        "chart": {"w": CHART_W, "safe": CHART_SAFE, "header_h": CHART_HEADER_H, "sub_band": CHART_SUB_BAND,
                  "first_top": CHART_FIRST_TOP_FROM_SUB,
                  "spans": CHART_ROW_SPANS, "min_step": CHART_MIN_STEP, "max": CHART_MULTI_MAX},
        "kind_slots": BROLL_KIND_SLOTS,
        "kind_default": BROLL_KIND_DEFAULT,
    })


@app.get("/api/cutout-preview")
async def cutout_preview(path: str, stroke: bool = True, size: float = 0.15):
    """
    자료 칸에서 '배경제거'를 고르면 바로 투명 PNG를 만들어 미리 보여준다.
    draft 만들 때와 같은 설정이면 같은 파일을 다시 쓴다(두 번 처리 안 함).
    """
    p = Path(path)
    if not p.exists() or p.suffix.lower() not in IMAGE_EXTS:
        return JSONResponse({"error": "이미지 파일만 배경제거할 수 있습니다"})
    loop = asyncio.get_event_loop()
    ok, msg = await loop.run_in_executor(None, ensure_rembg)
    if not ok:
        return JSONResponse({"error": f"배경제거 준비 실패: {msg}"})
    png = await loop.run_in_executor(None, make_cutout_png, p, CUTOUT_DIR, stroke, float(size))
    if not png:
        return JSONResponse({"error": "배경제거 실패 — 원본 그대로 들어갑니다"})
    return JSONResponse({"path": str(png)})


MATERIAL_DIR = BASE_DIR / "materials"     # 끌어다 놓은 자료 보관 (draft가 이 경로를 쓴다)


@app.post("/api/upload-material")
async def upload_material(request: Request, name: str):
    """
    대본 [ ] 구간 칸에 끌어다 놓은 파일 저장.
    브라우저는 파일 '경로'를 알려주지 않아서 내용을 받아 materials 폴더에 저장하고,
    그 경로를 돌려준다 (캡컷 draft는 이 경로의 파일을 쓴다 → 폴더를 지우면 안 됨).
    같은 이름 파일이 있으면 내용까지 같을 때만 그대로 쓰고, 다르면 '이름_1' 처럼 새로 저장한다.
    """
    safe = Path(name).name.strip() or "material"
    MATERIAL_DIR.mkdir(parents=True, exist_ok=True)
    # 일단 임시 파일로 받으면서 내용 해시를 잰다
    tmp = MATERIAL_DIR / f".upload_{uuid.uuid4().hex}.part"
    h = hashlib.sha256()
    with open(tmp, "wb") as fh:
        async for chunk in request.stream():
            fh.write(chunk)
            h.update(chunk)
    digest = h.hexdigest()
    # 같은 이름 파일이 이미 있으면: 내용까지 같을 때만 그대로 쓰고, 다르면 새 이름으로 저장
    # (검색기는 영상마다 '1. xxx' 로 이름을 붙여서, 이름·크기만 보면 다른 영상 자료가 섞일 수 있음)
    stem, suf = Path(safe).stem, Path(safe).suffix
    n = 0
    while True:
        dest = MATERIAL_DIR / (safe if n == 0 else f"{stem}_{n}{suf}")
        if not dest.exists():
            tmp.replace(dest)
            break
        if dest.stat().st_size == tmp.stat().st_size and file_hash_full(dest) == digest:
            tmp.unlink(missing_ok=True)
            break
        n += 1
    return JSONResponse({"path": str(dest)})


@app.post("/api/build-sequence")
async def build_sequence(request: Request):
    """선택 파일들만으로 순서대로 배치한 새 캡컷 draft 생성 (별도 기능)."""
    body = await request.json()
    files = [Path(p) for p in (body.get("files") or []) if p]
    ratio = body.get("ratio") or "9:16"
    image_dur = float(body.get("image_dur") or DEFAULT_IMAGE_DUR_SEC)
    if _job_running["on"]:
        return JSONResponse({"error": "다른 작업이 처리 중이에요. 끝나거나 취소한 뒤 다시 눌러주세요."},
                            status_code=400)
    name = _sanitize_name((body.get("name") or "CapCut_Sequence").strip())
    _safe_child(OUTPUT_DIR, name)          # ../ 같은 이름으로 outputs 밖을 건드리지 못하게
    name = _unique_name(OUTPUT_DIR, name)  # 같은 이름 draft가 있으면 지우지 않고 (2)로
    files = [f for f in files if f.exists()]
    if not files:
        raise HTTPException(400, "선택된 파일이 없습니다.")
    bg_set = {str(Path(p)) for p in (body.get("bg_files") or []) if p}
    stroke_sz = float(body.get("stroke_size") or 0.15)
    cutouts: dict[str, str] = {}
    bg_imgs = [f for f in files if str(f) in bg_set and f.suffix.lower() in IMAGE_EXTS]
    if bg_imgs:
        ok, _msg = await asyncio.get_event_loop().run_in_executor(None, ensure_rembg)
        if ok:
            cutouts = await asyncio.get_event_loop().run_in_executor(
                None, build_cutouts, bg_imgs, CUTOUT_DIR, True, stroke_sz, None)
    try:
        draft_dir, placed = build_sequence_draft(
            files, OUTPUT_DIR, name, ratio, image_dur, bg_set, stroke_sz,
            bool(body.get("unify_place", True)), cutouts,
            float(body.get("effect_dur") or 0),
            (body.get("title") or "").strip(), (body.get("date") or "").strip())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return JSONResponse({"success": True, "draft_dir": str(draft_dir),
                         "draft_name": draft_dir.name, "count": len(placed), "order": placed})


# ══════════════════════════════════════════════════════════
# 편집 끝난 캡컷 프로젝트에 자료 넣기 (사용자 요청 2026-12:
#   "처음부터 자료 들어가니까 컷편집이 힘들다 → 편집 끝난 프로젝트에 자료만 넣기")
#   - 그 프로젝트의 자막(글자·시간)으로 괄호 문장을 찾아 자료를 넣는다
#   - 프로그램이 넣은 자료 줄은 이름(AGENT_TRACK_NAME)으로 표시 → 다시 넣으면 그 줄만 지우고 새로
#   - 직접 넣은 다른 것은 건드리지 않는다. 넣기 전에 원본을 outputs/backups 에 백업
# ══════════════════════════════════════════════════════════
AGENT_TRACK_NAME = "CapCut Agent 자료"
BACKUP_DIR = OUTPUT_DIR / "backups"
BACKUP_KEEP = 30     # 프로젝트마다 남겨 두는 백업 수 (사용자 요청 2026-12: 10번 이상 되돌리기, 껐다 켜도)


def capcut_projects_root() -> Path:
    return Path(os.environ.get("USERPROFILE", "")) / "AppData" / "Local" / "CapCut" / \
        "User Data" / "Projects" / "com.lveditor.draft"


def _project_dir(name: str) -> Path:
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        raise HTTPException(400, "프로젝트 이름이 올바르지 않습니다.")
    d = capcut_projects_root() / name
    if not (d / "draft_content.json").exists():
        raise HTTPException(404, f"캡컷 프로젝트를 찾을 수 없습니다: {name}")
    return d


def _project_draft_files(proj: Path) -> list[Path]:
    """고칠 draft 파일들: 맨 위 draft_content.json + 같은 타임라인(id)의 사본(Timelines/… 안)."""
    main = proj / "draft_content.json"
    out = [main]
    try:
        tid = json.loads(main.read_text(encoding="utf-8")).get("id")
        for p in proj.rglob("draft_content.json"):
            if p != main:
                try:
                    if json.loads(p.read_text(encoding="utf-8")).get("id") == tid:
                        out.append(p)
                except Exception:
                    pass
    except Exception:
        pass
    return out


def _draft_text_chunks(dc: dict) -> tuple[list[dict], float | None]:
    """프로젝트 자막 → [{start_us, end_us, text}] 와 자막 y 위치 (자막이 제일 많은 텍스트 줄 기준)."""
    texts = {m["id"]: m for m in dc.get("materials", {}).get("texts", [])}
    best = None
    for t in dc.get("tracks", []):
        if t.get("type") == "text" and (best is None or len(t["segments"]) > len(best["segments"])):
            best = t
    if not best:
        return [], None
    chunks, ys = [], []
    for sg in best["segments"]:
        m = texts.get(sg.get("material_id"))
        if not m:
            continue
        try:
            txt = json.loads(m.get("content") or "{}").get("text", "")
        except Exception:
            txt = m.get("text", "") or ""
        tt = sg["target_timerange"]
        if txt.strip():
            chunks.append({"start_us": tt["start"], "end_us": tt["start"] + tt["duration"], "text": txt})
        ys.append(round(sg.get("clip", {}).get("transform", {}).get("y", 0.0), 4))
    chunks.sort(key=lambda c: c["start_us"])
    sub_y = max(set(ys), key=ys.count) if ys else None
    return chunks, sub_y


def _draft_main_ranges(dc: dict) -> list[tuple[float, float, int, int]]:
    """메인 영상 줄(첫 번째 영상 줄)의 컷 클립 → expand_to_clips 용 (타임라인 시간만 씀)."""
    for t in dc.get("tracks", []):
        if t.get("type") == "video":
            return [(0.0, 0.0, s["target_timerange"]["start"],
                     s["target_timerange"]["start"] + s["target_timerange"]["duration"])
                    for s in sorted(t["segments"], key=lambda s: s["target_timerange"]["start"])]
    return []


def _strip_agent_tracks(dc: dict) -> int:
    """예전에 프로그램이 넣은 자료 줄과 그 재료만 지운다 (다른 데서 쓰는 재료는 남김)."""
    gone = [t for t in dc["tracks"] if t.get("name") == AGENT_TRACK_NAME]
    if not gone:
        return 0
    dc["tracks"] = [t for t in dc["tracks"] if t.get("name") != AGENT_TRACK_NAME]
    ids = set()
    for t in gone:
        for sg in t["segments"]:
            ids.add(sg.get("material_id"))
            ids.update(sg.get("extra_material_refs") or [])
    still = set()
    for t in dc["tracks"]:
        for sg in t["segments"]:
            still.add(sg.get("material_id"))
            still.update(sg.get("extra_material_refs") or [])
    mats = dc.get("materials", {})
    for key in ("videos", "video_effects", "material_animations", "drafts"):
        if isinstance(mats.get(key), list):
            mats[key] = [m for m in mats[key] if m.get("id") not in ids or m.get("id") in still]
    return len(gone)


def _broll_sections_from(broll_in: list, brackets: list[dict]) -> list[dict]:
    """화면에서 보낸 칸 정보 + 대본 괄호 → build_broll_overlays 입력 (처리하기 화면과 같은 규칙)."""
    out = []
    for i, br in enumerate(brackets):
        got = broll_in[i] if i < len(broll_in) and isinstance(broll_in[i], dict) else {}
        got_items = got.get("items") or ([{"place": got.get("place", "auto"),
                                           "files": got.get("files") or []}] if got else [])
        items = []
        for k, it in enumerate(br["items"]):
            g = got_items[k] if k < len(got_items) and isinstance(got_items[k], dict) else {}
            bg = g.get("bg") if g.get("bg") in ("cut", "cut_stroke") else "none"
            extras = [{"place": e.get("place", "auto"), "custom": _custom_place(e.get("custom")), "clip": _clip_range(e.get("clip")),
                       "bg": e.get("bg") if e.get("bg") in ("cut", "cut_stroke") else "none",
                       "files": [f for f in e["files"] if f][:1]}
                      for e in (g.get("extras") or []) if isinstance(e, dict) and e.get("files")]
            items.append({**it, "place": g.get("place", "auto"), "bg": bg, "blur": bool(g.get("blur")),
                          "custom": _custom_place(g.get("custom")), "clip": _clip_range(g.get("clip")),
                          "files": [f for f in (g.get("files") or []) if f], "extras": extras})
        if any(it["files"] or it["extras"] for it in items):
            out.append({"span": br["span"], "no": i + 1, "items": items})
    return out


@app.get("/api/capcut-projects")
async def capcut_projects():
    """캡컷 프로젝트 목록 (최근에 고친 것부터)."""
    root = capcut_projects_root()
    if not root.exists():
        return JSONResponse({"root": str(root), "projects": [], "error": "캡컷 프로젝트 폴더를 찾을 수 없습니다"})
    rows = []
    for d in root.iterdir():
        f = d / "draft_content.json"
        if d.is_dir() and f.exists():
            dur = 0
            try:
                meta = json.loads((d / "draft_meta_info.json").read_text(encoding="utf-8"))
                dur = int(meta.get("tm_duration") or 0)
            except Exception:
                pass
            bdir = BACKUP_DIR / d.name
            nb = sum(1 for x in bdir.iterdir() if x.is_dir()) if bdir.exists() else 0
            rows.append({"name": d.name, "mtime": f.stat().st_mtime, "duration": dur / 1e6,
                         "has_backup": nb > 0, "backups": nb})
    rows.sort(key=lambda r: -r["mtime"])
    return JSONResponse({"root": str(root), "projects": rows[:80]})


@app.post("/api/apply-broll")
async def apply_broll(request: Request):
    """편집 끝난 캡컷 프로젝트에 대본 [ ] 자료를 넣는다 (캡컷은 꺼 둔 상태로)."""
    if _job_running["on"]:
        return JSONResponse({"success": False,
                             "msg": "다른 작업이 처리 중이에요. 끝나거나 취소한 뒤 다시 눌러주세요."})
    body = json.loads((await request.body()).decode("utf-8") or "{}")
    proj = _project_dir(body.get("project", ""))
    # 자료 자리는 자료 대본으로만. 자료 대본이 비었으면(차트 나열만 넣을 때) 원본 대본의 마지막 문장을 쓴다
    script_text, brackets = parse_broll_script((body.get("script") or "").strip(), marks=True)
    if not script_text.strip():
        script_text = str(body.get("orig_script") or "").strip()
    sections = _broll_sections_from(body.get("broll") or [], brackets)
    _cl, _cl_msg = chart_line_section(script_text, body.get("chart_line"))
    if _cl:
        sections.append(_cl)
    if not sections:
        return JSONResponse({"success": False, "msg": _cl_msg.lstrip("⚠ ") if _cl_msg else
                             "넣을 자료가 없어요 — 대본 [ ] 칸이나 차트 나열에 파일을 넣어주세요"})
    effect_dur = float(body.get("effect_dur") or 0)
    stroke_size = float(body.get("stroke_size") or 0.15)
    files = _project_draft_files(proj)
    dc = json.loads(files[0].read_text(encoding="utf-8"))

    chunks, sub_y = _draft_text_chunks(dc)
    if not chunks:
        return JSONResponse({"success": False, "msg": "이 프로젝트에 자막이 없어서 자료 자리를 찾을 수 없어요"})

    # 배경제거 (고른 이미지만)
    cutouts: dict[str, str] = {}
    b_cut: dict[bool, list[Path]] = {False: [], True: []}
    for sec in sections:
        for it in [x for i0 in sec["items"] for x in [i0] + i0.get("extras", [])]:
            if it.get("bg") in ("cut", "cut_stroke"):
                for f in it["files"]:
                    fp = Path(f)
                    if fp.suffix.lower() in IMAGE_EXTS and fp.exists():
                        b_cut[it["bg"] == "cut_stroke"].append(fp)
    logs: list[str] = [_cl_msg] if _cl_msg else []
    if b_cut[False] or b_cut[True]:
        loop = asyncio.get_event_loop()
        ok, msg = await loop.run_in_executor(None, ensure_rembg)
        if ok:
            for with_stroke, flist in b_cut.items():
                if flist:
                    cutouts.update(await loop.run_in_executor(
                        None, build_cutouts, flist, CUTOUT_DIR, with_stroke, stroke_size, None))
        else:
            logs.append(f"⚠ 배경제거 준비 실패: {msg} → 원본 그대로")

    cc = dc.get("canvas_config", {})
    canvas = {"width": cc.get("width", 1080), "height": cc.get("height", 1920),
              "subtitle_y": sub_y if sub_y is not None else -0.1941}
    try:                                    # 화면 '자막 위치 Y' (미리보기 기준) — 차트 나열 자리는 이 값으로
        _ly = float(body["sub_y"])
        if -1.0 <= _ly <= 1.0 and canvas["height"] > canvas["width"]:
            canvas["line_subtitle_y"] = _ly
    except (KeyError, TypeError, ValueError):
        pass
    times = locate_script_spans(script_text, [tuple(s["span"]) for s in sections], chunks)
    n_found = sum(1 for t in times if t)
    if len(sections) >= 3 and n_found * 2 < len(sections):
        # 다른 영상의 대본이거나 다른 프로젝트를 고른 것 → 프로젝트를 건드리지 않는다 (오류 점검 2026-12)
        return JSONResponse({"success": False, "msg":
            f"대본과 '{proj.name}' 프로젝트 자막이 많이 달라요 (자료 넣을 문장 {len(sections)}개 중 {n_found}개만 찾음). "
            "프로젝트를 맞게 골랐는지, 대본이 이 영상 것이 맞는지 확인해주세요. 프로젝트는 그대로 두었어요."})
    times = expand_to_clips(times, _draft_main_ranges(dc))
    item_starts = []
    for sec, tm in zip(sections, times):
        later = [(it["start"], sec["span"][1]) for it in sec["items"][1:]]
        found = locate_script_spans(script_text, later, chunks, precise_start=True) if later and tm else []
        item_starts.append([tm[0] if tm else None] + [x[0] if x else None for x in found])

    removed = _strip_agent_tracks(dc)
    summary: list[dict] = []
    mats, tracks, b_logs = build_broll_overlays(sections, times, canvas, int(dc.get("duration", 0)),
                                                cutouts, item_starts, summary)
    # 넣는 자료는 이 프로젝트 폴더 안 materials에 복사해 그 경로를 쓴다.
    # 공용 materials 폴더를 가리키면 다음 영상을 만들 때 이 프로젝트 자료가 바뀐다.
    # (자료를 어디에·어떻게 놓는지는 그대로고, 파일 보관 위치만 프로젝트 안으로 옮긴다)
    _copy_materials_into(proj / "materials",
                         [m for m in mats if m.get("type") not in ("video_effect", "combination")])
    _dmats = [m for m in mats if m.get("type") == "combination"]
    for _dm in _dmats:                      # 복합 클립 안쪽 차트 파일도 프로젝트 안으로
        _copy_materials_into(proj / "materials", _dm["draft"]["materials"]["videos"])
    try:
        _pid = json.loads((proj / "draft_meta_info.json").read_text(encoding="utf-8")).get("draft_id") or dc.get("id", "")
    except Exception:
        _pid = dc.get("id", "")
    write_subdrafts(proj, _dmats, str(_pid))
    logs.extend(b_logs)
    m = dc.setdefault("materials", {})
    m.setdefault("videos", []).extend(x for x in mats if x.get("type") not in ("video_effect", "combination"))
    m.setdefault("video_effects", []).extend(x for x in mats if x.get("type") == "video_effect")
    m.setdefault("drafts", []).extend(x for x in mats if x.get("type") == "combination")
    segs = sorted((sg for tr in tracks for sg in tr), key=lambda sg: sg["target_timerange"]["start"])
    m.setdefault("material_animations", []).extend(assign_random_effects(segs, effect_dur, proj.name))
    # 메인 영상 줄 바로 위에 넣는다 (직접 넣은 다른 자료·제목은 그 위에 그대로)
    main_i = next((i for i, t in enumerate(dc["tracks"]) if t.get("type") == "video"), -1)
    new_tracks = [{"attribute": 0, "flag": 2, "id": str(uuid.uuid4()).upper(), "is_default_name": False,
                   "name": AGENT_TRACK_NAME, "segments": tr, "type": "video"} for tr in tracks if tr]
    dc["tracks"][main_i + 1:main_i + 1] = new_tracks

    # 백업 → 저장
    # 백업 폴더 이름은 겹치지 않게 (같은 초에 두 번 넣어도 원본 백업이 덮이지 않도록)
    stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
    bdir = BACKUP_DIR / proj.name / stamp
    k = 1
    while bdir.exists():
        bdir = BACKUP_DIR / proj.name / f"{stamp}_{k}"
        k += 1
    for f in files:
        dst = bdir / f.relative_to(proj)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)
    # 백업이 너무 쌓이면 가장 오래된 것부터 지운다 (최근 BACKUP_KEEP 번은 항상 되돌릴 수 있음)
    olds = sorted(d for d in (BACKUP_DIR / proj.name).iterdir() if d.is_dir())
    for d in olds[:-BACKUP_KEEP]:
        shutil.rmtree(d, ignore_errors=True)
    out = json.dumps(dc, ensure_ascii=False, separators=(",", ":"))
    for f in files:
        tmp = f.with_name(f.name + ".agent_tmp")
        tmp.write_text(out, encoding="utf-8")
        tmp.replace(f)
    n = sum(1 for x in summary if not x.get("warn"))
    return JSONResponse({"success": True, "project": proj.name, "placed": n, "removed_tracks": removed,
                         "files": len(files), "backup": str(bdir), "broll": summary, "logs": logs,
                         "subtitle_y": sub_y})


@app.post("/api/restore-broll")
async def restore_broll(request: Request):
    """마지막으로 자료 넣기 전 상태로 되돌린다 (가장 최근 백업)."""
    body = json.loads((await request.body()).decode("utf-8") or "{}")
    proj = _project_dir(body.get("project", ""))
    broot = BACKUP_DIR / proj.name
    backs = sorted([d for d in broot.iterdir() if d.is_dir()]) if broot.exists() else []
    if not backs:
        return JSONResponse({"success": False, "msg": "되돌릴 백업이 없어요"})
    last = backs[-1]
    for f in last.rglob("draft_content.json"):
        dst = proj / f.relative_to(last)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)
    shutil.rmtree(last)            # 한 번 되돌린 백업은 지운다 (또 누르면 그 전 백업으로)
    when = f"{last.name[4:6]}/{last.name[6:8]} {last.name[9:11]}:{last.name[11:13]}:{last.name[13:15]}"
    return JSONResponse({"success": True, "msg": f"{when}에 자료 넣기 전 상태로 되돌렸어요", "left": len(backs) - 1})


@app.post("/api/copy-to-capcut/{draft_name}")
async def copy_to_capcut(draft_name: str):
    capcut_dir = Path(os.environ.get("USERPROFILE", "")) / \
        "AppData" / "Local" / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft"
    if not capcut_dir.exists():
        raise HTTPException(404, f"CapCut 폴더를 찾을 수 없습니다: {capcut_dir}")
    src = _safe_child(OUTPUT_DIR, draft_name)
    if not src.exists():
        raise HTTPException(404, "draft를 찾을 수 없습니다.")
    dst = _safe_child(capcut_dir, draft_name)
    backup = ""
    if dst.exists():
        # 편집해 둔 같은 이름 프로젝트를 그냥 지우지 않는다 — 먼저 outputs/backups에 통째로 백업
        stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
        bdir = OUTPUT_DIR / "backups" / "캡컷복사전" / f"{draft_name}_{stamp}"
        bdir.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(dst, bdir)
        backup = str(bdir)
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    # draft 안 materials로 복사해 둔 자료는 경로도 캡컷 프로젝트 안쪽으로 바꿔 둔다
    # (outputs 쪽을 가리키면 outputs를 정리하거나 다음 영상을 만들 때 자료가 끊긴다)
    if (dst / "materials").is_dir():
        for _f in [dst / "draft_content.json", dst / "draft_meta_info.json",
                   *sorted(dst.glob("subdraft/*/draft_content.json"))]:   # 복합 클립 안쪽도
            if not _f.exists():
                continue
            _txt = _f.read_text(encoding="utf-8")
            _txt = _rewrite_material_paths(_txt, src, dst)
            _f.write_text(_txt, encoding="utf-8")
    return JSONResponse({"success": True, "dst": str(dst), "backup": backup})


@app.get("/api/download-srt/{srt_name}")
async def download_srt(srt_name: str):
    srt_path = _safe_child(OUTPUT_DIR, srt_name)
    if not srt_path.exists():
        raise HTTPException(404, "SRT 파일을 찾을 수 없습니다.")
    return FileResponse(srt_path, filename=srt_name, media_type="text/plain")


@app.get("/api/outputs")
async def list_outputs():
    dirs = [d.name for d in OUTPUT_DIR.iterdir() if d.is_dir()]
    return JSONResponse({"drafts": sorted(dirs, reverse=True)})


@app.get("/api/download/{draft_name}")
async def download_draft(draft_name: str):
    draft_dir = _safe_child(OUTPUT_DIR, draft_name)
    if not draft_dir.exists():
        raise HTTPException(404, "draft를 찾을 수 없습니다.")
    zip_path = OUTPUT_DIR / f"{draft_name}.zip"
    shutil.make_archive(str(OUTPUT_DIR / draft_name), "zip", str(draft_dir))
    return FileResponse(zip_path, filename=f"{draft_name}.zip", media_type="application/zip")


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

def _find_free_port(host: str, start: int, tries: int = 20) -> int:
    """start 포트부터 비어 있는 포트를 찾는다 (이전 서버가 떠 있어도 실행되게)."""
    import socket
    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((host, p))
                return p
            except OSError:
                continue
    return start


if __name__ == "__main__":
    try:
        import faulthandler
        faulthandler.enable(open(Path(__file__).parent / "crash_log.txt", "w", encoding="utf-8"))
    except Exception:
        pass
    # 포터블(embeddable) Python은 격리 모드라 스크립트 폴더가 sys.path에 없다.
    # 앱 객체를 직접 넘기고(문자열 "server:app" 금지), 경로도 넣어 둔다.
    sys.path.insert(0, str(BASE_DIR))
    try:
        host = "127.0.0.1"
        port = _find_free_port(host, 8765)
        url = f"http://localhost:{port}"

        import threading, webbrowser
        def _open():
            time.sleep(1.5)
            try:
                webbrowser.open(url)
            except Exception:
                pass
        threading.Thread(target=_open, daemon=True).start()

        print("=" * 52)
        print("  CapCut Agent 실행 중 (2026-12-25 · 자막 자리 캡컷 반영·앞 엔지 되풀이 검사 판)")
        print(f"  브라우저에서 접속: {url}")
        print("  종료: 이 창에서 Ctrl+C")
        print("=" * 52, flush=True)

        uvicorn.run(app, host=host, port=port, log_level="info")

    except KeyboardInterrupt:
        pass
    except Exception:
        import traceback
        err = traceback.format_exc()
        try:
            (BASE_DIR / "error_log.txt").write_text(err, encoding="utf-8")
        except Exception:
            pass
        print("\n" + "=" * 52)
        print("  실행 오류가 발생했습니다.")
        print("  아래 내용과 error_log.txt 파일을 알려주세요.")
        print("=" * 52)
        print(err)
        try:
            input("\n닫으려면 Enter를 누르세요...")
        except Exception:
            pass
