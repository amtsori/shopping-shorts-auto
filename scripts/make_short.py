#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
오늘의 쇼핑픽 — 쇼핑 쇼츠 자동 생성 스크립트 (0원 구성)

  1) Gemini(gemini-3.1-flash-lite)로 25~35초 한국어 쇼츠 대본/자막/제목/설명/태그 생성
  2) edge-tts로 한국어 나레이션(컷별 MP3) 생성
  3) 상품 폴더(assets/products/<id>/)에 AI 영상 클립(*.mp4)이 있으면 **클립 모드**:
     워터마크가 남지 않게 살짝 확대·크롭해 1080x1920/30fps 로 맞추고, 컷별 나레이션
     길이에 맞춰 늦추거나 잘라 쓴 뒤 투명 오버레이(자막·가격·고지)를 합성
  4) 클립이 없으면 **정지 카드 모드**: Pillow로 1080x1920 세로 카드 생성 후 줌/팬
  5) ffmpeg로 나레이션 + (선택)BGM 합성 → output/short.mp4

결과물
  output/script.json      대본·제목·설명·태그·컷별 길이(업로드 스크립트가 읽음)
  output/captions.srt     자막 파일(참고용)
  output/cards/*.png      컷별 카드 이미지
  output/audio/*.mp3      컷별 나레이션
  output/short.mp4        최종 영상 (H.264/AAC, 1080x1920, 30fps)
  output/meta.json        이번 실행의 상품 ID·선택 경로(업로드 성공 뒤 used=true 표시에 사용)
  output/summary.md       실행 요약(GitHub Actions 화면에 표시)

사용 예
  python scripts/make_short.py                      # data/products.json 큐에서 자동 선택
  python scripts/make_short.py --index 2            # 큐의 2번째 상품
  python scripts/make_short.py --name "..." --price 19900 --features "특징1|특징2" --url "..."
  python scripts/make_short.py --gemini-only        # 대본 생성만 (렌더링 없음)
  python scripts/make_short.py --script output/script.json   # 이미 만든 대본으로 재렌더링
  python scripts/make_short.py --mark-used          # output/meta.json 의 큐 상품을 used=true 로 저장
  python scripts/make_short.py --mark-used hanger-tuesliving  # 상품 ID를 직접 지정해 used=true 로 저장
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
W, H = 1080, 1920
FPS = 30

MODEL_DEFAULT = "gemini-3.1-flash-lite"
VOICE_DEFAULT = "ko-KR-SunHiNeural"

# 공정위 「추천·보증 등에 관한 표시·광고 심사지침」(2026-06-01 개정) 대응 고지
NOTICE_VISUAL = (
    "이 영상은 AI로 제작되었으며, 쿠팡 파트너스 활동의 일환으로 "
    "일정액의 수수료를 제공받습니다."
)
NOTICE_TOP = "광고 · AI 생성 영상"
NOTICE_SPOKEN = "쿠팡 파트너스 활동으로 수수료를 받습니다."
NOTICE_AI_LINE = "영상의 이미지와 나레이션은 AI로 생성했습니다."

CHANNEL_NAME = "오늘의 쇼핑픽"
LANDING_HINT = "프로필 링크의 링크셀러에서 상품을 확인할 수 있습니다."

# 유튜브 쇼츠 앱 하단 UI(제목·채널·버튼 영역, 약 260px)에 고지 배너가 가리지 않도록
# 화면 맨 아래에서 이만큼은 아무것도 그리지 않는다.
SAFE_BOTTOM = 260

# 영상 클립 모드: 원본 클립을 이 배율만큼 키운 뒤 가운데를 잘라 쓴다.
#  - Kling(01·02)·Vidu(03·04) 무료 플랜의 우측 하단 워터마크가 잘려 나가고,
#  - 제품 본체는 잘리지 않을 만큼만(좌우 약 4.5%씩) 확대하는 값이다.
CLIP_ZOOM = 1.09
# 나레이션이 길 때 클립을 늦출 수 있는 최대 배율(그보다 길면 마지막 프레임을 이어 붙인다)
CLIP_MAX_SLOW = 1.35

# 카드 본문 배치(화면 좌표). 하단 고지 배너를 올린 만큼 본문도 함께 올려 겹치지 않게 한다.
CAPTION_CY = 840      # 메인 자막 블록의 세로 중심
CAPTION_CY_CLIP = 700 # 영상 클립 모드에서는 제품 로고·본체를 가리지 않게 조금 위로
PRICE_Y = 1190        # 가격/CTA 알약의 위쪽 좌표(마지막 컷 CTA는 CTA_Y)
CTA_Y = 1198

# 표시광고법·의료기기법·전기용품 안전 등에서 문제되는 단정 표현 — 문장 단위로 걷어냈다.
BANNED_PHRASES = [
    "전자파", "살균", "무조건", "최고", "최상", "완벽", "100%", "치료", "통증",
    "질병", "화재", "감전", "안전성 보장", "부작용 없", "영구", "평생", "반영구",
    "다이어트", "숙면 보장", "의사 추천", "식약처 인증",
]

def scrub_claims(text: str, where: str = "") -> str:
    """금지 표현이 들어간 문장만 덜어낸다. 문장이 하나뿐이면 그대로 둔다."""
    if not text:
        return text
    sentences = re.split(r"(?<=[.!?])\s+", str(text))
    kept = [s for s in sentences if not any(p in s for p in BANNED_PHRASES)]
    if kept and len(kept) < len(sentences):
        removed = len(sentences) - len(kept)
        log(f"[검수] {where} 금지 표현 포함 문장 {removed}개 제거")
        return " ".join(kept)
    return text


# ---------------------------------------------------------------------------
# 0. 유틸
# ---------------------------------------------------------------------------
def log(msg: str) -> None:
    print(msg, flush=True)


def die(msg: str) -> "NoReturn":  # noqa: F821
    print(f"[오류] {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    log("$ " + " ".join(str(c) for c in cmd))
    return subprocess.run([str(c) for c in cmd], check=True, **kw)


def which_ffmpeg() -> str:
    env = os.environ.get("FFMPEG_BIN")
    if env and Path(env).exists():
        return env
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:  # 로컬 테스트용: pip install imageio-ffmpeg
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        die(
            "ffmpeg를 찾지 못했습니다. Ubuntu: sudo apt-get install -y ffmpeg / "
            "로컬: pip install imageio-ffmpeg 또는 FFMPEG_BIN 환경변수로 경로 지정"
        )


def which_ffprobe() -> str | None:
    env = os.environ.get("FFPROBE_BIN")
    if env and Path(env).exists():
        return env
    return shutil.which("ffprobe")


_DUR_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)")


def media_duration(path: Path) -> float:
    """ffprobe가 있으면 ffprobe, 없으면 ffmpeg -i 출력에서 길이를 읽는다."""
    probe = which_ffprobe()
    if probe:
        try:
            out = subprocess.run(
                [probe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", str(path)],
                check=True, capture_output=True, text=True,
            ).stdout.strip()
            if out:
                return float(out)
        except Exception:
            pass
    ff = which_ffmpeg()
    proc = subprocess.run([ff, "-hide_banner", "-i", str(path)],
                          capture_output=True, text=True)
    m = _DUR_RE.search(proc.stderr or "")
    if not m:
        return 0.0
    h, mi, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
    return h * 3600 + mi * 60 + s


def won(n: int | str) -> str:
    if isinstance(n, str):
        digits = re.sub(r"[^0-9]", "", n)
        n = int(digits) if digits else 0
    return f"{int(n):,}원"


_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\uFE0F\u2B00-\u2BFF]"
)


def clean_text(s: str) -> str:
    s = _EMOJI_RE.sub("", str(s or ""))
    s = re.sub(r"[ \t]+", " ", s)
    return s.strip()


def find_clips(product_id: str | None) -> list[Path]:
    """assets/products/<product_id>/ 의 세로 영상 클립을 파일명 순서로 돌려준다.

    Kling·Vidu 등으로 만든 01.mp4, 02.mp4 … 를 그대로 넣어 두면 된다.
    검수용 파일(_로 시작하거나 이름에 preview 가 들어간 것)은 컷 소스에서 뺀다.
    """
    if not product_id:
        return []
    folder = ROOT / "assets" / "products" / str(product_id)
    if not folder.is_dir():
        return []
    found = [
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() == ".mp4"
        and not p.name.startswith("_") and "preview" not in p.name.lower()
    ]
    return sorted(found, key=lambda p: p.name)


# ---------------------------------------------------------------------------
# 1. 상품 선택
# ---------------------------------------------------------------------------
def load_products() -> dict:
    path = ROOT / "data" / "products.json"
    if not path.exists():
        die(f"상품 큐 파일이 없습니다: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def pick_product(args) -> tuple[dict, str]:
    """(상품, 선택 경로)를 돌려준다. 경로는 'queue'(큐 자동/인덱스) 또는 'manual'(직접 입력)."""
    data = load_products()
    queue = data.get("products", [])
    if not queue:
        die("data/products.json의 products 배열이 비어 있습니다.")

    if args.name:
        feats = [f.strip() for f in re.split(r"[|\n]", args.features or "") if f.strip()]
        return {
            "id": "custom",
            "name": args.name.strip(),
            "price": int(re.sub(r"[^0-9]", "", args.price or "0") or 0),
            "features": feats,
            "url": (args.url or "").strip(),
            "hook": "",
            "caution": "",
        }, "manual"

    idx = args.index
    if idx is None:
        for i, p in enumerate(queue, start=1):
            if not p.get("used"):
                idx = i
                break
        else:
            idx = 1
            log("[경고] data/products.json 의 모든 상품이 used=true 입니다. "
                "새 상품을 추가하지 않으면 1번 상품으로 다시 만듭니다.")
    if idx < 1 or idx > len(queue):
        die(f"--index 값이 범위를 벗어났습니다(1~{len(queue)}).")
    product = dict(queue[idx - 1])
    product["id"] = product.get("id") or f"product-{idx}"
    if product.get("used"):
        log(f"[안내] {idx}번 상품은 이미 used=true 입니다. (중복 사용)")
    log(f"[선택] {idx}번 상품: {product['name']} / {won(product.get('price', 0))}")
    return product, "queue"


def write_meta(out_dir: Path, script: dict, source: str, final: Path | None) -> Path:
    """이번 실행이 어떤 상품을 썼는지 남긴다. 업로드 성공 뒤 워크플로가 used=true 로 표시할 때 읽는다."""
    meta = {
        "product_id": (script.get("product") or {}).get("id"),
        "product_name": (script.get("product") or {}).get("name"),
        "price": (script.get("product") or {}).get("price"),
        "source": source,
        "from_queue": source == "queue",
        "title": script.get("title"),
        "video": str(final) if final else None,
        "total_seconds": (script.get("audio") or {}).get("total_seconds"),
        "model": script.get("model"),
        "generated_at": script.get("generated_at"),
        "used_marked": False,
        "uploaded": False,
    }
    path = out_dir / "meta.json"
    path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def mark_used(product_id: str | None, out_dir: Path) -> None:
    """data/products.json 의 해당 상품을 used=true 로 저장한다(큐 소진 시에도 안전하게 안내만 한다)."""
    path = ROOT / "data" / "products.json"
    if not path.exists():
        log(f"[사용 표시] 상품 큐 파일이 없습니다: {path} — 건너뜁니다.")
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        log(f"[사용 표시] products.json 을 읽지 못했습니다: {e} — 건너뜁니다.")
        return
    queue = data.get("products", [])
    if not product_id:
        log("[사용 표시] 상품 ID가 없어 건너뜁니다.")
        return
    target = next((p for p in queue if p.get("id") == product_id), None)
    if target is None:
        log(f"[사용 표시] '{product_id}' 를 products.json 에서 찾지 못했습니다 — 건너뜁니다.")
        return

    changed = False
    if target.get("used"):
        log(f"[사용 표시] '{product_id}' 는 이미 used=true 입니다. 변경 없음.")
    else:
        target["used"] = True
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        changed = True
        log(f"[사용 표시] '{product_id}' → used=true 로 저장했습니다.")

    # output/meta.json 에도 표시 결과를 남긴다(기록이 어긋나지 않게)
    meta_path = out_dir / "meta.json"
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("product_id") == product_id:
                meta["used_marked"] = bool(target.get("used"))
                meta_path.write_text(
                    json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    left = [p for p in queue if not p.get("used")]
    if left:
        log(f"[큐] 남은 상품 {len(left)}개: {', '.join(str(p.get('id')) for p in left)}")
        note = f"- **큐 사용 표시**: `{product_id}` → `used=true` (남은 상품 {len(left)}개)"
    else:
        log("[큐] 모든 상품을 사용했습니다. data/products.json 에 새 상품을 추가하고 used=false 로 두세요. "
            "추가하지 않으면 다음 실행은 1번 상품으로 다시 만듭니다.")
        note = (f"- **큐 사용 표시**: `{product_id}` → `used=true` "
                f"— **큐 소진**(모든 상품 사용 완료). `data/products.json` 에 새 상품을 추가하세요.")

    summary = out_dir / "summary.md"
    if summary.exists():
        with summary.open("a", encoding="utf-8") as f:
            f.write("\n" + note + ("" if changed else " (변경 없음)") + "\n")


# ---------------------------------------------------------------------------
# 2. Gemini 대본 생성
# ---------------------------------------------------------------------------
SCRIPT_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING"},
        "description": {"type": "STRING"},
        "tags": {"type": "ARRAY", "items": {"type": "STRING"}},
        "hook": {"type": "STRING"},
        "scenes": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "caption": {"type": "STRING"},
                    "narration": {"type": "STRING"},
                    "visual": {"type": "STRING"},
                },
                "required": ["caption", "narration", "visual"],
            },
        },
    },
    "required": ["title", "description", "tags", "hook", "scenes"],
}


def build_prompt(product: dict) -> str:
    feats = product.get("features") or []
    feat_txt = "\n".join(f"- {f}" for f in feats) if feats else "- (상품명과 가격만으로 일반적인 장점을 서술)"
    caution = product.get("caution") or "없음"
    price = won(product.get("price", 0))
    hook = clean_text(product.get("hook") or "")
    hook_txt = (
        f"- 오프닝 훅(참고): \"{hook}\"\n"
        "  → 이 문구를 첫 1~3초 오프닝으로 쓴다. 그대로 복사하지 말고 20자 이내로 다듬되, "
        "화면에 뜨는 hook 과 1컷 나레이션이 같은 방향을 가리키게 한다.\n"
        if hook else "- 오프닝 훅(참고): 없음 (상품명·특징에서 직접 만든다)\n"
    )
    return f"""너는 유튜브 쇼츠 채널 '{CHANNEL_NAME}'의 쇼츠 기획자다.
생활 꿀템을 소개하는 25~35초 세로형(9:16) 쇼츠 대본을 만든다.

[상품]
- 상품명: {product.get('name')}
- 가격: {price}
- 판매처: 쿠팡 (링크: {product.get('url') or '없음'})
- 소구점/특징:
{feat_txt}
- 표현 주의: {caution}
{hook_txt}
[구성 원칙]
1. 1컷은 4초 안에 끝나는 강한 후킹. hook 문장 하나만 읽는다(20자 이내, 질문이나 누구나 겪는 불편).
2. 2~4컷에서 핵심 장점 3가지를 구체적으로. 추상적인 형용사 대신 장면이 그려지는 말로 쓴다.
3. 마지막 컷은 아래 두 문장만 쓴다(다른 말을 덧붙이지 않는다).
   "프로필 링크에서 확인하세요. 쿠팡 파트너스 활동으로 수수료를 받습니다."
4. 각 컷 나레이션은 28~36자(5~6초), 1컷은 18~24자(4초).
   전체 합계(공백 포함)는 185자를 넘지 않는다. 185자를 넘으면 문장을 지워 185자 이하로 맞춘 뒤 출력한다.
5. 말투는 담백한 존댓말. 과장, 최상급("최고", "완벽", "무조건"), 효능 단정은 쓰지 않는다.
6. 이모지, 특수문자 장식, 영어 남용 금지. 숫자와 쉼표는 그대로 쓴다.

[필드별 규칙]
- title: 50자 이내. 후킹 + 상품 핵심. 해시태그를 넣지 않는다. 느낌표는 1개까지.
- description: 3~5줄. 상품 요약, 사용 상황, "프로필 링크의 링크셀러에서 확인" 안내.
  법정 고지 문구는 넣지 말 것(프로그램이 자동으로 붙인다). 링크 URL도 넣지 말 것.
- tags: 10~15개. 상품명·상황·타깃 키워드. 띄어쓰기 없는 한국어 위주, '#' 없이.
- hook: 첫 3초에 화면에 띄울 한 문장(20자 이내). 상품의 '오프닝 훅(참고)'이 있으면 그 방향을 이어받는다.
- scenes[].caption: 화면 큰 자막. 6~12자, 명사형으로 짧게. 마침표 없음.
- scenes[].narration: TTS가 읽을 문장. 1~2문장, 30~38자. 자연스러운 구어체 존댓말.
  (1컷만 18~24자. 문장은 짧게 끊어 쓴다.)
- scenes[].visual: 그 컷에 보여줄 화면 연출 한 줄(25자 이내).
- 컷 수는 5~7개.
- 마지막 컷 narration의 끝에는 반드시 "{NOTICE_SPOKEN}" 문장을 붙인다.

JSON만 출력한다."""


def call_gemini(product: dict, api_key: str, model: str) -> dict:
    import requests

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={api_key}"
    )
    payload = {
        "contents": [{"role": "user", "parts": [{"text": build_prompt(product)}]}],
        "generationConfig": {
            "temperature": 0.9,
            "topP": 0.95,
            "maxOutputTokens": 4096,
            "responseMimeType": "application/json",
            "responseSchema": SCRIPT_SCHEMA,
        },
    }
    last = ""
    for attempt in range(1, 5):
        try:
            r = requests.post(url, json=payload, timeout=120)
        except Exception as e:  # 네트워크 오류
            last = f"{type(e).__name__}: {e}"
            log(f"[Gemini] 네트워크 오류({attempt}/4): {last}")
            time.sleep(3 * attempt)
            continue
        if r.status_code == 200:
            data = r.json()
            parts = data["candidates"][0]["content"].get("parts", [])
            text = "".join(p.get("text", "") for p in parts).strip()
            if not text:
                die(f"Gemini 응답이 비었습니다: {json.dumps(data)[:600]}")
            return json.loads(text)
        last = f"HTTP {r.status_code}: {r.text[:400]}"
        log(f"[Gemini] 실패({attempt}/4): {last}")
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(5 * attempt)
            continue
        break
    die(f"Gemini 호출 실패 — {last}")


def normalize_script(raw: dict, product: dict) -> dict:
    scenes = []
    for s in (raw.get("scenes") or []):
        cap = clean_text(s.get("caption", ""))[:24].strip(" .,·-")
        nar = clean_text(s.get("narration", ""))
        vis = clean_text(s.get("visual", ""))
        if not cap or not nar:
            continue
        cap = scrub_claims(cap, "자막")
        nar = scrub_claims(nar, "나레이션")
        if not re.search(r"[.!?다요]$", nar):
            nar = nar.rstrip(" ,") + "."
        scenes.append({"caption": cap, "narration": nar, "visual": vis})

    if len(scenes) > 7:  # 가운데 컷을 덜어내 7컷으로
        keep = [0, 1, 2, 3, len(scenes) - 1] if len(scenes) > 7 else list(range(len(scenes)))
        scenes = [scenes[i] for i in keep]
    if len(scenes) < 3:
        die(f"대본 컷이 너무 적습니다({len(scenes)}개). data/products.json의 features를 보강해 주세요.")

    # 전체 분량을 185자 이하로 맞춘다(≈30초). 가장 긴 컷의 끝 문장부터 덜어낸다.
    BUDGET = 185

    def total_chars(items: list[dict]) -> int:
        return sum(len(i["narration"]) for i in items)

    guard = 0
    while total_chars(scenes) > BUDGET and guard < 12:
        guard += 1
        best_i, best_len = None, 0
        for i in range(1, len(scenes)):
            sents = re.split(r"(?<=[.!?])\s+", scenes[i]["narration"])
            if len(sents) < 2:
                continue
            last = sents[-1]
            if i == len(scenes) - 1 and ("쿠팡 파트너스" in last or "수수료" in last):
                continue  # 대가성 고지는 반드시 남긴다
            if len(sents[-1]) > best_len:
                best_i, best_len = i, len(sents[-1])
        if best_i is None:
            break
        sents = re.split(r"(?<=[.!?])\s+", scenes[best_i]["narration"])
        dropped = sents.pop()
        scenes[best_i]["narration"] = " ".join(sents)
        log(f"[대본] '{scenes[best_i]['caption']}' 컷의 문장 하나를 줄였습니다: {dropped}")

    # 1컷은 4초 안에 끝나야 한다 — 장문이면 첫 문장만 남긴다.
    first = scenes[0]["narration"]
    if len(first) > 30:
        m = re.match(r"^(.{8,30}?[.?!])\s", first)
        if m:
            scenes[0]["narration"] = m.group(1)
            log(f"[대본] 1컷 후킹을 짧게 조정: {scenes[0]['narration']}")

    # 예상 재생시간(한국어 약 6.4자/초)이 38초를 넘으면 가운데 컷을 덜어낸다(최소 5컷 유지).
    while len(scenes) > 5 and sum(len(s["narration"]) for s in scenes) / 6.4 > 38:
        dropped = scenes.pop(len(scenes) - 2)
        log(f"[대본] 길이 조정 — '{dropped['caption']}' 컷을 덜어냈습니다.")

    # 마지막 컷은 짧은 CTA 카드로 고정(길면 교체) — 영상 끝이 늘어지는 것을 막는다
    LAST_CTA = "프로필 링크에서 확인하세요."
    if len(scenes[-1]["narration"]) > 52:
        scenes[-1]["narration"] = f"{LAST_CTA} {NOTICE_SPOKEN}"

    # 마지막 컷에 대가성 고지 멘트 보장
    last = scenes[-1]["narration"]
    if "쿠팡 파트너스" not in last or "수수료" not in last:
        last = last.rstrip()
        if not re.search(r"[.!?]$", last):
            last += "."
        scenes[-1]["narration"] = f"{last} {NOTICE_SPOKEN}"

    title = clean_text(raw.get("title", "")).replace("#", "").strip()
    if any(p in title for p in BANNED_PHRASES):
        title = f"{product['name'][:24]} 한 번 써보세요"
    if not title:
        title = f"{product['name']} 한 번 써보세요"
    if len(title) > 50:  # 50자 이내로 줄이기(공백 기준)
        cut = title[:50]
        if " " in cut:
            cut = cut[: cut.rfind(" ")]
        title = cut.rstrip(" ,.-") or title[:50]

    desc = str(raw.get("description", "")).strip()
    desc = scrub_claims(_EMOJI_RE.sub("", desc), "설명란")
    notice_block = f"\n\n{NOTICE_AI_LINE}\n{NOTICE_VISUAL}"
    if NOTICE_VISUAL not in desc:
        desc = desc.rstrip() + notice_block
    if "링크셀러" not in desc:
        desc = desc.rstrip() + f"\n\n{LANDING_HINT}"

    tags: list[str] = []
    for t in (raw.get("tags") or []):
        t = clean_text(t).replace("#", "").replace(",", " ")
        t = "".join(t.split())
        if t and t not in tags:
            tags.append(t)
    tags = [t for t in tags if 1 < len(t) <= 20][:15]

    return {
        "title": title,
        "description": desc,
        "tags": tags,
        "hook": clean_text(raw.get("hook", ""))[:30],
        "scenes": scenes,
        "product": {
            "id": product.get("id"),
            "name": product.get("name"),
            "price": product.get("price"),
            "url": product.get("url"),
            "features": product.get("features", []),
            "hook": product.get("hook", ""),
        },
        "notice": {
            "visual": NOTICE_VISUAL,
            "top": NOTICE_TOP,
            "spoken": NOTICE_SPOKEN,
        },
        "channel": CHANNEL_NAME,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "model": MODEL_DEFAULT,
    }


# ---------------------------------------------------------------------------
# 3. 나레이션 (edge-tts)
# ---------------------------------------------------------------------------
def parse_rate(r: str) -> int:
    try:
        return int(str(r).replace("%", "").replace("+", "").strip())
    except Exception:
        return 0


def fmt_rate(n: int) -> str:
    return f"{n:+d}%"


async def _synth_one(text: str, voice: str, rate: str, out: Path) -> None:
    import edge_tts

    kwargs = {"rate": rate} if rate else {}
    comm = edge_tts.Communicate(text, voice, **kwargs)
    await comm.save(str(out))


def synthesize(scenes: list[dict], voice: str, rate: str, audio_dir: Path) -> list[tuple[Path, float]]:
    audio_dir.mkdir(parents=True, exist_ok=True)
    clips: list[tuple[Path, float]] = []
    for i, scene in enumerate(scenes):
        out = audio_dir / f"voice_{i:02d}.mp3"
        ok = False
        for attempt in range(1, 4):
            try:
                asyncio.run(_synth_one(scene["narration"], voice, rate, out))
                if out.exists() and out.stat().st_size > 1000:
                    ok = True
                    break
            except Exception as e:
                log(f"[TTS] {i + 1}컷 실패({attempt}/3): {type(e).__name__}: {e}")
                time.sleep(2 * attempt)
        if not ok:
            die(f"{i + 1}컷 나레이션 생성에 실패했습니다. --voice 값을 바꾸거나 잠시 후 다시 실행하세요.")
        d = media_duration(out)
        if d <= 0:
            die(f"{i + 1}컷 오디오 길이를 읽지 못했습니다: {out}")
        clips.append((out, d))
    return clips


# ---------------------------------------------------------------------------
# 4. 카드 이미지 (Pillow)
# ---------------------------------------------------------------------------
_FONT_CACHE: dict[tuple[int, bool], any] = {}
_FONT_PATH: dict[str, str] = {}


def _candidate_fonts(bold: bool) -> list[str]:
    env = os.environ.get("FONT_BOLD" if bold else "FONT_REGULAR")
    cands = [p for p in [env] if p]
    if bold:
        cands += [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJKkr-Bold.otf",
            "/usr/share/fonts/truetype/noto/NotoSansKR-Bold.ttf",
            "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
            "C:/Windows/Fonts/malgunbd.ttf",
            "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        ]
    cands += [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJKkr-Regular.otf",
        "/usr/share/fonts/truetype/noto/NotoSansKR-Regular.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        "C:/Windows/Fonts/malgun.ttf",
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ]
    return cands


def load_font(size: int, bold: bool = True):
    from PIL import ImageFont

    key = (size, bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    for path in _candidate_fonts(bold):
        if not path or not Path(path).exists():
            continue
        try:
            if path.lower().endswith(".ttc"):
                best = None
                for idx in range(6):
                    try:
                        f = ImageFont.truetype(path, size, index=idx)
                    except Exception:
                        break
                    family = " ".join(f.getname()).upper()
                    if "KR" in family:
                        best = f
                        break
                    if best is None:
                        best = f
                font = best or ImageFont.truetype(path, size)
            else:
                font = ImageFont.truetype(path, size)
            _FONT_CACHE[key] = font
            _FONT_PATH["bold" if bold else "regular"] = path
            return font
        except Exception:
            continue
    # 최후: 기본 비트맵 폰트(한글 깨짐) — 명확히 알린다
    die(
        "한글 폰트를 찾지 못했습니다. GitHub Actions 워크플로가 fonts-noto-cjk를 설치하는지 확인하거나 "
        "FONT_BOLD 환경변수에 .ttf/.otf 경로를 지정하세요."
    )


def wrap_text(text: str, font, max_w: int) -> list[str]:
    lines: list[str] = []
    for para in str(text).split("\n"):
        words = para.split(" ")
        cur = ""
        for w in words:
            trial = (cur + " " + w).strip()
            if font.getlength(trial) <= max_w:
                cur = trial
                continue
            if cur:
                lines.append(cur)
            while font.getlength(w) > max_w and len(w) > 1:
                cut = len(w)
                while cut > 1 and font.getlength(w[:cut]) > max_w:
                    cut -= 1
                lines.append(w[:cut])
                w = w[cut:]
            cur = w
        if cur:
            lines.append(cur)
    return lines


def fit_block(text: str, max_w: int, max_h: int, sizes: list[int], bold: bool = True):
    """주어진 크기 후보 중 (폰트, 줄목록, 줄높이)를 고른다."""
    best = None
    for size in sizes:
        font = load_font(size, bold=bold)
        lines = wrap_text(text, font, max_w)
        line_h = int(size * 1.28)
        if len(lines) * line_h <= max_h:
            return font, lines, line_h
        best = (font, lines, line_h)
    return best


def hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i: i + 2], 16) for i in (0, 2, 4))  # type: ignore


def vertical_gradient(size: tuple[int, int], top: tuple[int, int, int],
                      bottom: tuple[int, int, int]):
    from PIL import Image

    w, h = size
    img = Image.new("RGB", (1, h))
    px = img.load()
    for y in range(h):
        t = y / max(1, h - 1)
        px[0, y] = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
    return img.resize((w, h), Image.BILINEAR)


def _glow(width: int, height: int, color, alpha: int, cx: int, cy: int,
          radius: int, blur: int, img):
    from PIL import Image, ImageDraw, ImageFilter

    mask = Image.new("L", (width, height), 0)
    d = ImageDraw.Draw(mask)
    d.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=alpha)
    mask = mask.filter(ImageFilter.GaussianBlur(blur))
    layer = Image.new("RGB", (width, height), color)
    img.paste(layer, (0, 0), mask)


# 카드 캔버스는 화면보다 30% 크게 그린다.
# 줌·팬이 가장자리를 잘라도 자막·고지 배너가 화면 밖으로 나가지 않게 하기 위한 여백(bleed)이다.
BLEED = 1.30
CW, CH = int(W * BLEED), int(H * BLEED)
OX, OY = (CW - W) // 2, (CH - H) // 2


def build_background(accent: tuple[int, int, int], rng: random.Random,
                     photo: "Path | None"):
    from PIL import Image, ImageDraw, ImageFilter, ImageOps

    base = vertical_gradient((CW, CH), (9, 12, 22), (24, 30, 48))

    if photo is not None:
        try:
            img = Image.open(photo).convert("RGB")
            img = ImageOps.fit(img, (CW, CH), method=Image.LANCZOS, centering=(0.5, 0.42))
            img = img.filter(ImageFilter.GaussianBlur(1.2))
            base = img
            dark = Image.new("RGBA", (CW, CH), (4, 6, 12, 66))
            dd = ImageDraw.Draw(dark)
            for y in range(CH):
                iy = y - OY
                if iy < 0:
                    a = 215
                elif iy < 620:
                    a = int(215 * (1 - iy / 620) ** 0.75)
                elif iy > 1150:
                    a = int(232 * min(1.0, (iy - 1150) / (H - 1150)) ** 0.7)
                else:
                    a = 0
                dd.line([(0, y), (CW, y)], fill=(4, 6, 12, a))
            base = Image.alpha_composite(base.convert("RGBA"), dark).convert("RGB")
            tint = Image.new("RGB", (CW, CH), accent)
            base = Image.blend(base, tint, 0.05)
        except Exception as e:
            log(f"[이미지] {photo.name} 사용 실패, 텍스트 카드로 대체: {e}")
            photo = None

    if photo is None:
        _glow(CW, CH, accent, 105, OX + 880, OY + 430, 380, 190, base)
        _glow(CW, CH, (255, 255, 255), 40, OX + 150, OY + 1500, 330, 200, base)
        lines = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
        dl = ImageDraw.Draw(lines)
        for i in range(-2, 11):
            x = i * 190 + rng.randint(-24, 24)
            dl.line([(x, 0), (x + 620, CH)], fill=(*accent, 16), width=3)
        base = Image.alpha_composite(base.convert("RGBA"), lines).convert("RGB")

    return base


def _draw_fg(layer, idx: int, total: int, script: dict, accent: tuple[int, int, int],
             ox: int, oy: int, box_alpha: int = 200, caption_cy: int = CAPTION_CY) -> None:
    """상품명 칩·컷 번호·메인 자막·가격/CTA·진행 점을 그린다.

    ox/oy 는 캔버스 안에서 '화면(1080x1920)의 좌상단'이 놓이는 위치다.
    정지 카드 모드에서는 bleed 여백(OX/OY)을, 영상 오버레이 모드에서는 0을 넘긴다.
    box_alpha 는 자막 뒤 어두운 판의 불투명도 — 영상 위에서는 조금 낮춰 상품이 비치게 한다.
    """
    from PIL import ImageDraw

    d = ImageDraw.Draw(layer)
    cx = ox + W // 2

    # --- 상품명 칩 --------------------------------------------------------
    f_pn = load_font(34, bold=True)
    name_lines = wrap_text(script["product"]["name"], f_pn, W - 190)[:2]
    chip_h = 34 + len(name_lines) * 44
    d.rounded_rectangle([ox + 40, oy + 176, ox + W - 40, oy + 176 + chip_h], radius=20,
                        fill=(12, 16, 26, 190), outline=(*accent, 150), width=2)
    yy = oy + 186
    for line in name_lines:
        d.text((ox + 66, yy), line, font=f_pn, fill=(236, 240, 250, 255))
        yy += 44

    # --- 컷 번호(고스트) --------------------------------------------------
    f_num = load_font(150, bold=True)
    num = f"{idx + 1:02d}"
    d.text((ox + W - 60 - f_num.getlength(num), oy + 272), num, font=f_num,
           fill=(255, 255, 255, 26))

    # --- 메인 자막 --------------------------------------------------------
    caption = script["scenes"][idx]["caption"]
    max_w = W - 190
    f_cap, cap_lines, line_h = fit_block(
        caption, max_w, 560, [166, 150, 136, 122, 110, 98, 88], bold=True
    )
    block_h = len(cap_lines) * line_h
    top = caption_cy - block_h // 2
    pad_x, pad_y = 46, 40
    box_w = max(f_cap.getlength(l) for l in cap_lines) + pad_x * 2
    box_w = min(max(box_w, 320), W - 60)
    x0 = cx - box_w // 2
    d.rounded_rectangle(
        [x0, oy + top - pad_y, x0 + box_w, oy + top + block_h + pad_y - 6],
        radius=28, fill=(8, 11, 20, box_alpha),
    )
    d.rounded_rectangle([x0, oy + top - pad_y, x0 + 12, oy + top + block_h + pad_y - 6],
                        radius=6, fill=(*accent, 255))
    for i, line in enumerate(cap_lines):
        lw = f_cap.getlength(line)
        d.text((cx - lw / 2, oy + top + i * line_h), line, font=f_cap,
               fill=(255, 255, 255, 255), stroke_width=6, stroke_fill=(0, 0, 0, 235))

    # --- 가격 / CTA -------------------------------------------------------
    f_price = load_font(84, bold=True)
    price_txt = won(script["product"].get("price", 0))
    is_last = idx == total - 1
    if is_last:
        cta = "프로필 링크에서 확인"
        f_cta = load_font(58, bold=True)
        cw = f_cta.getlength(cta)
        pill_w, pill_h = cw + 110, 112
        px0 = cx - pill_w // 2
        py0 = oy + CTA_Y
        d.rounded_rectangle([px0, py0, px0 + pill_w, py0 + pill_h], radius=pill_h // 2,
                            fill=(*accent, 255))
        d.text((px0 + 55, py0 + 22), cta, font=f_cta, fill=(12, 15, 24, 255))
        small = f"{script['product']['name'][:22]} · {price_txt}"
        f_small = load_font(36, bold=True)
        sw = f_small.getlength(small)
        sy = py0 + pill_h + 20
        d.rounded_rectangle([cx - sw / 2 - 22, sy - 8, cx + sw / 2 + 22, sy + 52],
                            radius=16, fill=(6, 8, 14, 190))
        d.text((cx - sw / 2, sy), small, font=f_small,
               fill=(232, 236, 245, 240))
    else:
        pw = f_price.getlength(price_txt)
        pill_w, pill_h = pw + 96, 122
        px0 = cx - pill_w // 2
        py0 = oy + PRICE_Y
        d.rounded_rectangle([px0, py0, px0 + pill_w, py0 + pill_h], radius=24,
                            fill=(*accent, 245))
        d.text((px0 + 48, py0 + 14), price_txt, font=f_price, fill=(12, 15, 24, 255))
        f_lab = load_font(34, bold=True)
        lab = "쿠팡 가격"
        lw = f_lab.getlength(lab)
        ly = py0 + pill_h + 16
        d.rounded_rectangle([cx - lw / 2 - 20, ly - 6, cx + lw / 2 + 20, ly + 46],
                            radius=14, fill=(6, 8, 14, 175))
        d.text((cx - lw / 2, ly), lab, font=f_lab, fill=(214, 220, 232, 235))

    # --- 컷 진행 점 (하단 고지 배너 바로 위) ------------------------------
    dots_y = oy + notice_bar_geometry()[3] - 50
    gap, r = 30, 7
    start_x = cx - ((total - 1) * gap) // 2
    for i in range(total):
        x = start_x + i * gap
        if i == idx:
            d.ellipse([x - 11, dots_y - 11, x + 11, dots_y + 11], fill=(*accent, 255))
        else:
            d.ellipse([x - r, dots_y - r, x + r, dots_y + r], fill=(255, 255, 255, 90))


def draw_card(scene: dict, idx: int, total: int, script: dict, accent: tuple[int, int, int],
              photo: "Path | None", out_path: Path) -> None:
    from PIL import Image

    base = build_background(accent, random.Random(idx * 977 + 13), photo).convert("RGBA")
    layer = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    # 상단·하단 고지 배너는 draw_bars() 로 따로 그려 화면에 고정한다(줌에 잘리지 않게).
    _draw_fg(layer, idx, total, script, accent, OX, OY, box_alpha=200)

    out = Image.alpha_composite(base, layer).convert("RGB")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out.save(out_path, "PNG", optimize=True)


def draw_overlay(scene: dict, idx: int, total: int, script: dict, accent: tuple[int, int, int],
                 out_path: Path) -> None:
    """움직이는 영상 위에 얹을 투명 오버레이(W×H, RGBA)를 만든다.

    상단 '광고 · AI 생성 영상' 바, 하단 대가성 고지 패널, 자막·가격·CTA 를 한 장에 담아
    ffmpeg overlay 로 합성한다. 영상이 움직여도 글자는 정지 상태로 선명하게 남는다.
    """
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # --- 상단 바: 광고·AI 생성 표시 ---------------------------------------
    d.rectangle([0, 0, W, 104], fill=(6, 8, 14, 238))
    d.rectangle([0, 104, W, 110], fill=(*accent, 255))
    f_top = load_font(34, bold=True)
    d.text((40, 33), NOTICE_TOP, font=f_top, fill=(255, 255, 255, 255))
    f_ch = load_font(30, bold=True)
    ch_w = f_ch.getlength(CHANNEL_NAME)
    d.text((W - 40 - ch_w, 36), CHANNEL_NAME, font=f_ch, fill=(*accent, 255))

    # --- 하단 스크림: 아래로 갈수록 짙어져 글자를 살리고 워터마크를 가린다 ---
    scrim = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ds = ImageDraw.Draw(scrim)
    scrim_top, scrim_full = 1320, 1580
    for y in range(scrim_top, H):
        if y < scrim_full:
            a = int(252 * ((y - scrim_top) / (scrim_full - scrim_top)) ** 1.35)
        else:
            a = 252
        ds.line([(0, y), (W, y)], fill=(6, 8, 14, a))
    img = Image.alpha_composite(img, scrim)
    d = ImageDraw.Draw(img)

    # --- 하단 고지 패널: 화면 끝까지 이어 붙여 아래쪽 워터마크를 완전히 덮는다 ---
    f_notice, n_lines, bar_h, bar_top = notice_bar_geometry()
    d.rounded_rectangle([24, bar_top, W - 24, H], radius=18,
                        corners=(True, True, False, False), fill=(6, 8, 14, 248))
    d.rectangle([24, bar_top, W - 24, bar_top + 4], fill=(*accent, 220))
    ny = bar_top + 30
    for line in n_lines:
        lw = f_notice.getlength(line)
        d.text(((W - lw) / 2, ny), line, font=f_notice, fill=(226, 230, 240, 255))
        ny += 40
    f_small2 = load_font(26, bold=False)
    sub = f"{CHANNEL_NAME} · 광고 표시 · AI 음성"
    sw = f_small2.getlength(sub)
    d.text(((W - sw) / 2, ny + 6), sub, font=f_small2, fill=(150, 158, 176, 235))

    # --- 자막·가격·CTA (영상 위라 판을 조금 투명하게) ---------------------
    # 자막은 정지 카드보다 위쪽에 둔다 — 영상에서는 제품 로고·본체가 가운데·아래에 있어서
    # 자막을 내리면 제품이 가려진다.
    _draw_fg(img, idx, total, script, accent, 0, 0, box_alpha=168, caption_cy=CAPTION_CY_CLIP)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG", optimize=True)


def render_overlays(script: dict, accent: tuple[int, int, int], cards_dir: Path) -> list[Path]:
    """컷별 투명 오버레이 PNG를 만들어 경로 목록을 돌려준다."""
    cards_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    total = len(script["scenes"])
    for i in range(total):
        out = cards_dir / f"overlay_{i:02d}.png"
        draw_overlay(script["scenes"][i], i, total, script, accent, out)
        paths.append(out)
    return paths


def notice_bar_geometry():
    """하단 고지 배너의 (폰트, 줄목록, 높이, 위쪽 좌표)를 계산한다.

    배너는 화면 맨 아래 SAFE_BOTTOM 만큼을 비워 두고 그 위에 붙인다.
    그래야 유튜브 쇼츠 앱의 하단 UI(제목·채널·버튼)에 가리지 않는다.
    """
    f_notice = load_font(31, bold=False)
    n_lines = wrap_text(NOTICE_VISUAL, f_notice, W - 120)
    bar_h = 88 + len(n_lines) * 40
    bottom = H - SAFE_BOTTOM
    return f_notice, n_lines, bar_h, bottom - bar_h


def draw_bars(script: dict, accent: tuple[int, int, int], out_path: Path) -> None:
    """화면 위/아래에 고정되는 고지 배너. 카드와 별도로 그려 ffmpeg에서 합성한다."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # 상단: 광고·AI 생성 표시
    d.rectangle([0, 0, W, 104], fill=(6, 8, 14, 235))
    d.rectangle([0, 104, W, 110], fill=(*accent, 255))
    f_top = load_font(34, bold=True)
    d.text((40, 33), NOTICE_TOP, font=f_top, fill=(255, 255, 255, 255))
    f_ch = load_font(30, bold=True)
    ch_w = f_ch.getlength(CHANNEL_NAME)
    d.text((W - 40 - ch_w, 36), CHANNEL_NAME, font=f_ch, fill=(*accent, 255))

    # 하단: 대가성 + AI 고지 (공정위 2026-06-01 개정 대응)
    # 유튜브 쇼츠 앱 하단 UI(~260px)를 피해 그 위에 올린다 → 하단 여백 SAFE_BOTTOM 확보
    f_notice, n_lines, bar_h, bar_top = notice_bar_geometry()
    bar_bottom = H - SAFE_BOTTOM
    d.rounded_rectangle([24, bar_top, W - 24, bar_bottom], radius=18, fill=(6, 8, 14, 245))
    d.rectangle([24, bar_top, W - 24, bar_top + 4], fill=(*accent, 220))
    ny = bar_top + 30
    for line in n_lines:
        lw = f_notice.getlength(line)
        d.text(((W - lw) / 2, ny), line, font=f_notice, fill=(226, 230, 240, 255))
        ny += 40
    f_small2 = load_font(26, bold=False)
    sub = f"{CHANNEL_NAME} · 광고 표시 · AI 음성"
    sw = f_small2.getlength(sub)
    d.text(((W - sw) / 2, ny + 6), sub, font=f_small2, fill=(150, 158, 176, 235))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG", optimize=True)


def render_cards(script: dict, accent: tuple[int, int, int],
                 cards_dir: Path) -> tuple[list[Path], Path]:
    photos = sorted(
        [p for p in (ROOT / "assets" / "images").glob("*")
         if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}]
    ) if (ROOT / "assets" / "images").exists() else []
    if photos:
        log(f"[이미지] 상품/연출 이미지 {len(photos)}장을 배경으로 사용합니다.")
    else:
        log("[이미지] assets/images 에 이미지가 없어 텍스트 카드로 렌더링합니다.")

    bars = cards_dir / "bars.png"
    draw_bars(script, accent, bars)

    paths: list[Path] = []
    total = len(script["scenes"])
    for i in range(total):
        photo = photos[i % len(photos)] if photos else None
        out = cards_dir / f"card_{i:02d}.png"
        draw_card(script["scenes"][i], i, total, script, accent, photo, out)
        paths.append(out)
    return paths, bars


# ---------------------------------------------------------------------------
# 5. 렌더링 (ffmpeg)
# ---------------------------------------------------------------------------
def build_clip(card: Path, bars: Path, dur: float, idx: int, out: Path) -> None:
    """카드 1장 + 고정 고지 배너 → 천천히 줌되는 클립 (배너는 화면에 고정)."""
    ff = which_ffmpeg()
    frames = max(2, int(round(dur * FPS)))
    lo, hi = BLEED, BLEED * 1.06
    step = (hi - lo) / frames
    if idx % 2 == 0:  # 줌인
        z = f"min({lo:.4f}+{step:.6f}*on,{hi:.4f})"
    else:  # 줌아웃
        z = f"max({hi:.4f}-{step:.6f}*on,{lo:.4f})"
    fc = (
        f"[0:v]zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d={frames}:s={W}x{H}:fps={FPS}[bg];"
        f"[bg][1:v]overlay=0:0:format=auto:eof_action=repeat,format=yuv420p[out]"
    )
    run([
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(card), "-i", str(bars),
        "-filter_complex", fc, "-map", "[out]", "-frames:v", str(frames),
        "-t", f"{dur:.3f}", "-r", str(FPS),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out),
    ])


def build_video_clip(src: Path, dur: float, idx: int, overlay: Path, out: Path) -> None:
    """AI 영상 클립 1개 → 나레이션 길이(dur)에 맞춘 1080x1920/30fps 클립.

    - 확대(CLIP_ZOOM) 후 가운데 크롭: 좌우·아래 끝의 워터마크가 화면 밖으로 나간다.
    - 클립이 짧으면 천천히 늘려 재생(최대 CLIP_MAX_SLOW 배)하고, 그래도 모자라면
      마지막 프레임을 이어 붙여서 나레이션이 잘리지 않게 한다.
    - 클립이 길면 나레이션에 필요한 만큼만 잘라 쓴다.
    """
    ff = which_ffmpeg()
    src_dur = media_duration(src)
    if src_dur <= 0:
        die(f"영상 클립 길이를 읽지 못했습니다: {src}")

    k = dur / src_dur
    filters = [
        f"scale=w={int(W * CLIP_ZOOM)}:h={int(H * CLIP_ZOOM)}:force_original_aspect_ratio=increase",
        f"crop={W}:{H}:(iw-{W})/2:(ih-{H})*0.45",
        "setsar=1",
    ]
    pad = 0.0
    if k > 1.005:
        slow = min(k, CLIP_MAX_SLOW)
        filters.append(f"setpts={slow:.4f}*PTS")
        pad = max(0.0, dur - src_dur * slow)
    filters.append(f"fps={FPS}")
    if pad > 0.05:
        filters.append(f"tpad=stop_mode=clone:stop_duration={pad:.3f}")
    filters += [f"trim=duration={dur:.3f}", "setpts=PTS-STARTPTS", "format=yuv420p"]

    fc = (
        "[0:v]" + ",".join(filters) + "[bg];"
        "[bg][1:v]overlay=0:0:format=auto:eof_action=repeat,format=yuv420p[out]"
    )
    run([
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src), "-i", str(overlay),
        "-filter_complex", fc, "-map", "[out]", "-an",
        "-t", f"{dur:.3f}", "-r", str(FPS),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out),
    ])


def trim_trailing_silence(src: Path, out: Path) -> Path:
    """나레이션 끝에 붙는 긴 무음(edge-tts는 약 1초)을 덜어 낸다.

    이걸 남겨 두면 컷이 바뀔 때마다 1초 넘게 화면만 넘어가는 구간이 생긴다.
    """
    ff = which_ffmpeg()
    run([
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src),
        "-af", "areverse,silenceremove=start_periods=1:start_duration=0.05:"
               "start_threshold=-45dB,areverse",
        "-c:a", "libmp3lame", "-q:a", "4", str(out),
    ])
    return out


def pad_audio(src: Path, extra: float, out: Path) -> Path:
    """나레이션 뒤에 여백(초)을 붙여 컷 경계와 음성 시작을 맞춘다.

    중간 파일은 WAV로 쓴다. MP3는 파일마다 인코더 지연이 붙어 이어 붙일수록
    음성이 조금씩 늦어지기 때문이다(최종 영상에서 AAC로 한 번만 인코딩).
    """
    ff = which_ffmpeg()
    dur = media_duration(src) + extra
    run([
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src), "-af", f"apad=pad_dur={extra:.3f}",
        "-t", f"{dur:.3f}", "-c:a", "pcm_s16le", "-ar", "44100", str(out),
    ])
    return out


def concat_files(files: list[Path], out: Path, work: Path, audio: bool = False) -> None:
    ff = which_ffmpeg()
    lst = work / ("audio_list.txt" if audio else "video_list.txt")
    lst.write_text("".join(f"file '{f.resolve().as_posix()}'\n" for f in files), encoding="utf-8")
    if audio:
        acodec = ["-c:a", "pcm_s16le"] if out.suffix.lower() == ".wav" else ["-c:a", "libmp3lame", "-q:a", "4"]
        run([ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
             "-i", str(lst), *acodec, str(out)])
    else:
        run([ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
             "-i", str(lst), "-c", "copy", str(out)])


def pick_bgm() -> Path | None:
    bgm_dir = ROOT / "assets" / "bgm"
    if not bgm_dir.exists():
        return None
    files = sorted(p for p in bgm_dir.glob("*") if p.suffix.lower() in {".mp3", ".m4a", ".wav"})
    return files[0] if files else None


def mux(video: Path, narration: Path, out: Path, total: float) -> None:
    ff = which_ffmpeg()
    bgm = pick_bgm()
    if bgm is None:
        run([
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(video), "-i", str(narration),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ac", "2", "-ar", "44100",
            "-af", "apad", "-shortest", "-movflags", "+faststart", str(out),
        ])
        return
    fade_out = max(0.5, total - 1.6)
    run([
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video), "-i", str(narration), "-stream_loop", "-1", "-i", str(bgm),
        "-filter_complex",
        (f"[1:a]volume=1.0[voice];"
         f"[2:a]volume=0.11,afade=t=in:st=0:d=1.2,afade=t=out:st={fade_out:.2f}:d=1.6[bg];"
         f"[voice][bg]amix=inputs=2:duration=first:normalize=0,apad[a]"),
        "-map", "0:v:0", "-map", "[a]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ac", "2", "-ar", "44100",
        "-shortest", "-movflags", "+faststart", str(out),
    ])
    log(f"[BGM] {bgm.name} 을(를) 11% 볼륨으로 깔았습니다.")


def write_srt(scenes: list[dict], durations: list[float], out: Path) -> None:
    def ts(t: float) -> str:
        ms = int(round(t * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    lines, t = [], 0.0
    for i, (scene, dur) in enumerate(zip(scenes, durations), start=1):
        lines.append(f"{i}\n{ts(t)} --> {ts(t + dur - 0.05)}\n{scene['caption']}\n")
        t += dur
    out.write_text("\n".join(lines), encoding="utf-8")


# ---------------------------------------------------------------------------
# 6. 메인
# ---------------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser(description="오늘의 쇼핑픽 쇼츠 생성기")
    ap.add_argument("--index", type=int, default=None, help="data/products.json 큐의 상품 번호(1부터)")
    ap.add_argument("--name", default=None, help="수동 입력 상품명")
    ap.add_argument("--price", default=None, help="수동 입력 가격(숫자만)")
    ap.add_argument("--features", default=None, help="수동 입력 특징 ('|' 또는 줄바꿈으로 구분)")
    ap.add_argument("--url", default=None, help="쿠팡 상품(또는 검색) URL")
    ap.add_argument("--script", default=None, help="기존 script.json으로 재렌더링(대본 생성 생략)")
    ap.add_argument("--gemini-only", action="store_true", help="대본 생성만 하고 종료")
    ap.add_argument("--gemini-key", default=os.environ.get("GEMINI_API_KEY"),
                    help="Gemini API 키(기본: 환경변수 GEMINI_API_KEY)")
    ap.add_argument("--model", default=os.environ.get("GEMINI_MODEL", MODEL_DEFAULT))
    ap.add_argument("--voice", default=os.environ.get("TTS_VOICE", VOICE_DEFAULT))
    ap.add_argument("--rate", default=os.environ.get("TTS_RATE", "+0%"),
                    help="나레이션 기본 속도(예: +0%%, -4%%). 길면 자동으로 올려 재생성합니다")
    ap.add_argument("--accent", default=None, help="강조색(#RRGGBB)")
    ap.add_argument("--out-dir", default=str(ROOT / "output"))
    ap.add_argument("--force-cards", action="store_true",
                    help="영상 클립이 있어도 정지 카드 모드로 렌더링")
    ap.add_argument("--mark-used", nargs="?", const="auto", default=None,
                    help="상품 큐의 used 를 true 로 저장하고 종료. 값이 없으면 output/meta.json 의 상품 ID를 쓴다")
    args = ap.parse_args()

    out_dir = Path(args.out_dir)

    # 업로드 성공 뒤 워크플로가 부르는 모드 — 대본 생성·렌더링 없이 used 만 바꾼다.
    if args.mark_used is not None:
        product_id: str | None = args.mark_used if args.mark_used != "auto" else None
        if args.mark_used == "auto":
            meta_path = out_dir / "meta.json"
            if not meta_path.exists():
                log("[사용 표시] output/meta.json 이 없어 건너뜁니다(수동 재렌더링 등).")
                return
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception as e:
                log(f"[사용 표시] meta.json 을 읽지 못했습니다: {e} — 건너뜁니다.")
                return
            if not meta.get("from_queue"):
                log("[사용 표시] 이번 편은 큐 상품이 아니어서(수동 입력·재렌더링) used 를 바꾸지 않습니다.")
                return
            video = meta.get("video")
            if not video or not Path(video).exists():
                log("[사용 표시] 이번 편 영상이 아직 없어(대본만 생성 등) used 를 바꾸지 않습니다.")
                return
            product_id = meta.get("product_id")
        mark_used(product_id, out_dir)
        return

    if not args.voice:
        args.voice = VOICE_DEFAULT
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "cards").mkdir(exist_ok=True)
    (out_dir / "audio").mkdir(exist_ok=True)

    source = "script"
    if args.script:
        script = json.loads(Path(args.script).read_text(encoding="utf-8"))
        log(f"[대본] {args.script} 를 사용합니다(대본 생성 생략).")
    else:
        product, source = pick_product(args)
        if not args.gemini_key:
            die("GEMINI_API_KEY 가 없습니다. 저장소 Settings > Secrets 에 등록하거나 --gemini-key 로 넘기세요.")
        log(f"[Gemini] {args.model} 대본 생성 중...")
        raw = call_gemini(product, args.gemini_key, args.model)
        script = normalize_script(raw, product)
        script["model"] = args.model
        (out_dir / "script.json").write_text(
            json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"[대본] {len(script['scenes'])}컷 · 제목: {script['title']}")

    if args.gemini_only:
        log(json.dumps(script, ensure_ascii=False, indent=2))
        return

    queue_data = json.loads((ROOT / "data" / "products.json").read_text(encoding="utf-8"))
    pid = (script.get("product") or {}).get("id")
    accent_hex = args.accent or next(
        (p.get("accent") for p in queue_data.get("products", []) if p.get("id") == pid), None
    ) or queue_data.get("default_accent", "#FFD43B")
    accent = hex_rgb(accent_hex)

    log("[나레이션] edge-tts 생성 중...")

    def _tighten(items: list[tuple[Path, float]]) -> list[tuple[Path, float]]:
        """나레이션 끝 무음을 덜고 실제 말소리 길이로 다시 쟈다."""
        tight: list[tuple[Path, float]] = []
        for i, (p, d) in enumerate(items):
            q = (out_dir / "audio") / f"tight_{i:02d}.mp3"
            try:
                trim_trailing_silence(p, q)
                nd = media_duration(q)
            except Exception as e:
                log(f"[TTS] {i + 1}컷 끝 무음 정리 건너뜀: {type(e).__name__}: {e}")
                nd = 0.0
            tight.append((q, nd) if nd > 0.4 else (p, d))
        return tight

    clips = _tighten(synthesize(script["scenes"], args.voice, args.rate, out_dir / "audio"))

    # 목표 길이(약 30초)에 맞추기 위해 필요하면 같은 대본을 조금 빠른 속도로 한 번만 다시 읽는다.
    used_rate = fmt_rate(parse_rate(args.rate))
    speech = sum(d for _, d in clips)
    target = 30.5
    if speech > target + 1.5:
        base = parse_rate(args.rate)
        need = speech / target
        new_rate = min(max(int(round((need - 1) * 90)) + base, base), 20)
        if new_rate > base:
            log(f"[길이] 나레이션 {speech:.1f}초 — 속도 {used_rate} → {fmt_rate(new_rate)} 로 다시 생성합니다.")
            clips = _tighten(
                synthesize(script["scenes"], args.voice, fmt_rate(new_rate), out_dir / "audio")) 
            used_rate = fmt_rate(new_rate)
            speech = sum(d for _, d in clips)

    # 그래도 넘치면 가운데 컷을 덜어낸다(이미 만든 나레이션은 그대로 재사용).
    while speech + 2.0 > 37.0 and len(script["scenes"]) > 5:
        drop_at = len(script["scenes"]) - 2
        dropped = script["scenes"].pop(drop_at)
        speech -= clips.pop(drop_at)[1]
        log(f"[길이] '{dropped['caption']}' 컷을 빼고 다시 맞춥니다.")

    # 컷 길이: 나레이션 + 여백, 마지막 컷은 0.7초 여운
    durations = [max(d + 0.30, 2.0) for _, d in clips]
    durations[-1] += 0.45
    total = sum(durations)
    if total < 21.0:  # 21초 미만이면 컷마다 고르게 늘려 최소 길이를 맞춘다
        extra = (21.0 - total) / len(durations)
        durations = [d + extra for d in durations]
        total = sum(durations)
    if total > 40.0:
        log(f"[경고] 총 길이 {total:.1f}초 — 40초를 넘습니다. 대본을 줄이려면 --script 로 수정 후 재렌더링하세요.")
    log(f"[길이] 총 {total:.1f}초 (컷별 {[round(d, 1) for d in durations]})")

    work = out_dir / "_tmp"
    work.mkdir(exist_ok=True)

    product_id = (script.get("product") or {}).get("id")
    sources = [] if args.force_cards else find_clips(product_id)
    video_clips: list[Path] = []
    if sources:
        log(f"[영상] AI 영상 클립 {len(sources)}개를 컷 소스로 사용합니다 "
            f"(확대·크롭 {CLIP_ZOOM:.2f}배, 워터마크 제거).")
        overlays = render_overlays(script, accent, out_dir / "cards")
        for i, dur in enumerate(durations):
            src = sources[i % len(sources)]  # 컷이 더 많으면 클립을 순서대로 다시 쓴다
            clip = work / f"clip_{i:02d}.mp4"
            build_video_clip(src, dur, i, overlays[i], clip)
            log(f"  · {i + 1}컷 {src.name} → {dur:.1f}초")
            video_clips.append(clip)
        mode = "clip"
    else:
        log("[카드] 1080x1920 이미지 생성 중...")
        cards, bars = render_cards(script, accent, out_dir / "cards")
        log("[렌더] 컷별 클립 생성(정지 카드 줌/팬)...")
        for i, (card, dur) in enumerate(zip(cards, durations)):
            clip = work / f"clip_{i:02d}.mp4"
            build_clip(card, bars, dur, i, clip)
            video_clips.append(clip)
        mode = "card"

    silent = work / "silent.mp4"
    concat_files(video_clips, silent, work, audio=False)

    # 컷별 나레이션 뒤에 (컷 길이 - 말소리 길이)만큼 여백을 붙여 이어 붙인다.
    # 그래야 컷이 바뀌는 순간에 그 컷의 나레이션이 정확히 시작된다(자막·음성 밀림 없음).
    padded: list[Path] = []
    for i, (p, d) in enumerate(clips):
        out_p = work / f"voice_pad_{i:02d}.wav"
        padded.append(pad_audio(p, max(0.0, durations[i] - d), out_p))
    narration = work / "narration.wav"
    concat_files(padded, narration, work, audio=True)

    if source == "queue":
        log("[큐] 이번 편 상품: "
            f"{script['product'].get('id')} — 업로드 성공 시 used=true 로 표시됩니다.")

    final = out_dir / "short.mp4"
    log("[렌더] 음성 합성...")
    mux(silent, narration, final, total)

    write_srt(script["scenes"], durations, out_dir / "captions.srt")
    script["audio"] = {"voice": args.voice, "rate": used_rate,
                       "scene_durations": [round(d, 2) for d in durations],
                       "total_seconds": round(media_duration(final), 2)}
    script["visual_mode"] = mode
    if mode == "clip":
        script["video_sources"] = [p.name for p in sources]
    (out_dir / "script.json").write_text(
        json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")

    size_mb = final.stat().st_size / (1024 * 1024)
    summary = f"""# 오늘의 쇼핑픽 — 쇼츠 생성 결과

- **상품**: {script['product']['name']} / {won(script['product'].get('price', 0))}
- **영상**: `{final}` ({script['audio']['total_seconds']}초, {size_mb:.1f}MB, 1080x1920/30fps)
- **화면 모드**: {'AI 영상 클립' if mode == 'clip' else '정지 카드'} ({", ".join(p.name for p in sources) if mode == 'clip' else 'assets/images 배경'})
- **제목**: {script['title']}
- **컷 수**: {len(script['scenes'])}컷
- **고지(화면·설명란 자동 포함)**: {NOTICE_VISUAL}

## 설명란
```
{script['description']}
```

## 태그
{', '.join(script['tags'])}
"""
    (out_dir / "summary.md").write_text(summary, encoding="utf-8")
    write_meta(out_dir, script, source, final)
    log(f"[완료] {final} ({script['audio']['total_seconds']}초, {size_mb:.1f}MB)")
    log(f"[제목] {script['title']}")


if __name__ == "__main__":
    main()
