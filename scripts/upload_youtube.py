#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
유튜브 비공개(private) 업로드 스크립트 — YouTube Data API v3

  output/short.mp4 + output/script.json 을 읽어
  제목·설명·태그·고지 문구를 넣고 privacyStatus=private 로 업로드한다.

필요한 Secrets (GitHub > Settings > Secrets and variables > Actions)
  YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, YOUTUBE_REFRESH_TOKEN

사용 예
  python scripts/upload_youtube.py --file output/short.mp4 --meta output/script.json
  python scripts/upload_youtube.py --dry-run          # 업로드 없이 요청 내용만 검증
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
CATEGORY_ID = "26"  # Howto & Style (생활/쇼핑)
API_SERVICE_NAME = "youtube"
API_VERSION = "v3"


def log(msg: str) -> None:
    print(msg, flush=True)


def die(msg: str) -> "NoReturn":  # noqa: F821
    print(f"[오류] {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def build_credentials(client_id: str, client_secret: str, refresh_token: str):
    from google.oauth2.credentials import Credentials

    return Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=SCOPES,
    )


def ensure_access_token(creds) -> None:
    from google.auth.transport.requests import Request

    if not creds.valid:
        creds.refresh(Request())
    if not creds.token:
        die("액세스 토큰을 받지 못했습니다. YOUTUBE_REFRESH_TOKEN 값을 확인하세요.")


def build_body(script: dict, privacy: str) -> dict:
    title = (script.get("title") or "").strip()
    if len(title) > 100:
        title = title[:100]
    description = (script.get("description") or "").strip()
    tags = [str(t) for t in (script.get("tags") or []) if str(t).strip()]
    # 태그 총 길이 500자 제한
    kept, total = [], 0
    for t in tags:
        if total + len(t) + 1 > 480:
            break
        kept.append(t)
        total += len(t) + 1
    return {
        "snippet": {
            "title": title,
            "description": description,
            "tags": kept,
            "categoryId": CATEGORY_ID,
            "defaultLanguage": "ko",
            "defaultAudioLanguage": "ko",
        },
        "status": {
            "privacyStatus": privacy,          # 기본 private — 검수 후 스튜디오 앱에서 공개 전환
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True,     # AI 생성 이미지·음성 사용 고지
            "license": "youtube",
            "embeddable": True,
        },
    }


def upload(video_path: Path, body: dict, creds) -> str:
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    youtube = build(API_SERVICE_NAME, API_VERSION, credentials=creds, cache_discovery=False)
    media = MediaFileUpload(str(video_path), mimetype="video/mp4", chunksize=4 * 1024 * 1024,
                            resumable=True)
    request = youtube.videos().insert(
        part="snippet,status", body=body, media_body=media, notifySubscribers=False
    )

    response = None
    attempt = 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                log(f"[업로드] {int(status.progress() * 100)}%")
            attempt = 0
        except HttpError as e:
            code = getattr(e.resp, "status", None)
            log(f"[업로드] HttpError {code}: {str(e)[:300]}")
            if code in (500, 502, 503, 504) and attempt < 5:
                attempt += 1
                wait = 2 ** attempt
                log(f"[업로드] {wait}초 후 재시도({attempt}/5)")
                time.sleep(wait)
                continue
            raise
        except Exception as e:  # 네트워크 끊김 등 — 리줌 가능 업로드이므로 재시도
            if attempt < 5:
                attempt += 1
                wait = 2 ** attempt
                log(f"[업로드] {type(e).__name__}: {e} — {wait}초 후 재시도({attempt}/5)")
                time.sleep(wait)
                continue
            raise

    video_id = response.get("id")
    if not video_id:
        die(f"업로드 응답에 video_id가 없습니다: {json.dumps(response)[:500]}")
    return video_id


def append_log(video_id: str, body: dict, script: dict, file_path: Path) -> Path:
    state_dir = ROOT / "state"
    state_dir.mkdir(exist_ok=True)
    log_path = state_dir / "publish_log.json"
    records = []
    if log_path.exists():
        try:
            records = json.loads(log_path.read_text(encoding="utf-8"))
            if isinstance(records, dict):
                records = records.get("uploads", [])
        except Exception:
            records = []
    records.append({
        "video_id": video_id,
        "url": f"https://youtube.com/shorts/{video_id}",
        "studio_url": f"https://studio.youtube.com/video/{video_id}/edit",
        "title": body["snippet"]["title"],
        "privacy": body["status"]["privacyStatus"],
        "product": (script.get("product") or {}).get("name"),
        "file": str(file_path),
        "uploaded_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    })
    log_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    return log_path


def main() -> None:
    ap = argparse.ArgumentParser(description="YouTube 비공개 업로드")
    ap.add_argument("--file", default=str(ROOT / "output" / "short.mp4"))
    ap.add_argument("--meta", default=str(ROOT / "output" / "script.json"))
    ap.add_argument("--privacy", default="private", choices=["private", "unlisted", "public"],
                    help="기본값 private — 검수 후 유튜브 스튜디오 앱에서 직접 공개 전환하세요")
    ap.add_argument("--dry-run", action="store_true", help="업로드하지 않고 요청 내용만 검증")
    args = ap.parse_args()

    video_path = Path(args.file)
    meta_path = Path(args.meta)
    if not video_path.exists():
        die(f"영상 파일이 없습니다: {video_path}")
    if not meta_path.exists():
        die(f"대본 메타데이터가 없습니다: {meta_path}")

    script = json.loads(meta_path.read_text(encoding="utf-8"))
    body = build_body(script, args.privacy)

    log("=" * 60)
    log(f"제목: {body['snippet']['title']} ({len(body['snippet']['title'])}자)")
    log(f"공개범위: {body['status']['privacyStatus']} / 합성미디어 고지: True")
    log(f"태그 {len(body['snippet']['tags'])}개: {', '.join(body['snippet']['tags'])}")
    log(f"영상: {video_path} ({video_path.stat().st_size / 1024 / 1024:.1f}MB)")
    log("=" * 60)

    if args.privacy != "private":
        log("[경고] 공개범위가 private 이 아닙니다. 검수 없는 공개 업로드는 양산형 콘텐츠 정책 위험이 있습니다.")

    if args.dry_run:
        log("[dry-run] 업로드하지 않았습니다. 요청 본문:")
        log(json.dumps(body, ensure_ascii=False, indent=2)[:2000])
        return

    client_id = os.environ.get("YOUTUBE_CLIENT_ID") or os.environ.get("YT_CLIENT_ID")
    client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET") or os.environ.get("YT_CLIENT_SECRET")
    refresh_token = os.environ.get("YOUTUBE_REFRESH_TOKEN") or os.environ.get("YT_REFRESH_TOKEN")
    missing = [n for n, v in [("YOUTUBE_CLIENT_ID", client_id),
                              ("YOUTUBE_CLIENT_SECRET", client_secret),
                              ("YOUTUBE_REFRESH_TOKEN", refresh_token)] if not v]
    if missing:
        die(f"다음 Secrets 가 없습니다: {', '.join(missing)}")

    creds = build_credentials(client_id, client_secret, refresh_token)  # type: ignore[arg-type]
    ensure_access_token(creds)

    video_id = upload(video_path, body, creds)
    log_path = append_log(video_id, body, script, video_path)

    log("")
    log(f"[완료] 비공개 업로드 성공: https://youtube.com/shorts/{video_id}")
    log(f"[스튜디오] https://studio.youtube.com/video/{video_id}/edit")
    log(f"[기록] {log_path}")
    log("")
    log("이제 스마트폰 유튜브 스튜디오 앱에서 [콘텐츠] > 비공개 영상 > 검수 후 [공개]로 바꾸면 됩니다.")

    summary = ROOT / "output" / "summary.md"
    if summary.exists():
        with summary.open("a", encoding="utf-8") as f:
            f.write(f"\n- **업로드(비공개)**: https://youtube.com/shorts/{video_id}\n")
            f.write(f"- **스튜디오 편집**: https://studio.youtube.com/video/{video_id}/edit\n")


if __name__ == "__main__":
    main()
