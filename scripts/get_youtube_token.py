#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
YouTube OAuth Refresh Token 1회 발급 도우미

Google Cloud Console > 사용자 인증 정보 > OAuth 클라이언트 ID 에서
'데스크톱 앱' 유형으로 만든 client_secret_*.json 파일이 필요합니다.

(A) PC/터미널에서 한 번에 (브라우저 자동 열림)
    python scripts/get_youtube_token.py --client-secret client_secret_xxx.json

(B) 스마트폰만으로 (터미널 입력이 어려울 때, 2단계)
    python scripts/get_youtube_token.py --client-secret ...json --print-url
      → 출력된 주소를 브라우저에서 열어 '허용' → 주소창의 code=... 값 복사
    python scripts/get_youtube_token.py --client-secret ...json --exchange 붙여넣은코드

발급된 refresh_token 은
  GitHub > Settings > Secrets and variables > Actions > YOUTUBE_REFRESH_TOKEN
에 넣습니다. 이 값을 채팅·메일·코드에 남기지 마세요.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.server
import json
import os
import secrets
import socket
import sys
import threading
import urllib.parse
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = ROOT / ".oauth_state.json"
SCOPE = "https://www.googleapis.com/auth/youtube.upload"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"


def log(msg: str) -> None:
    print(msg, flush=True)


def load_client(secret_path: str | None, client_id: str | None, client_secret: str | None):
    if client_id and client_secret:
        return client_id, client_secret
    if not secret_path:
        print(
            "client_secret.json 이 필요합니다.\n"
            "Google Cloud Console > API 및 서비스 > 사용자 인증 정보 > OAuth 클라이언트 ID(데스크톱 앱) 에서\n"
            "'JSON 다운로드' 한 파일 경로를 --client-secret 으로 넘겨 주세요.",
            file=sys.stderr,
        )
        sys.exit(1)
    data = json.loads(Path(secret_path).read_text(encoding="utf-8"))
    block = data.get("installed") or data.get("web") or data
    return block["client_id"], block["client_secret"]


def pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).decode().rstrip("=")
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def make_auth_url(client_id: str, redirect_uri: str, state: str, challenge: str) -> str:
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",          # refresh_token 을 항상 새로 받기 위해
        "include_granted_scopes": "true",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return f"{AUTH_URL}?{urllib.parse.urlencode(params)}"


def exchange(client_id: str, client_secret: str, code: str, redirect_uri: str, verifier: str) -> dict:
    import requests

    r = requests.post(TOKEN_URL, data={
        "code": code.strip(),
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
        "code_verifier": verifier,
    }, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"토큰 교환 실패 {r.status_code}: {r.text[:400]}")
    return r.json()


def report(tokens: dict) -> None:
    rt = tokens.get("refresh_token")
    if not rt:
        log("\n[주의] refresh_token 이 오지 않았습니다. 같은 계정으로 이미 발급한 적이 있으면 그때 값이 유효합니다.")
        log("       처음부터 다시 하려면 https://myaccount.google.com/permissions 에서 앱 접근을 삭제한 뒤 재시도하세요.")
        return
    log("\n" + "=" * 68)
    log("아래 값을 GitHub Secrets 의 YOUTUBE_REFRESH_TOKEN 에 저장하세요.")
    log("(이 화면을 캡처해 남기지 말고, 저장 후 창을 닫으세요.)\n")
    log(rt)
    log("=" * 68 + "\n")
    log("같은 화면에서 확인할 값:")
    log(f"  YOUTUBE_CLIENT_ID     = {tokens.get('_client_id', '(client_secret.json 의 client_id)')}")
    log(f"  YOUTUBE_CLIENT_SECRET = (client_secret.json 의 client_secret)")
    log(f"  부여된 스코프          = {tokens.get('scope')}")


def save_state(**kw) -> None:
    STATE_FILE.write_text(json.dumps(kw, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(STATE_FILE, 0o600)
    except Exception:
        pass


def load_state() -> dict:
    if not STATE_FILE.exists():
        print("먼저 --print-url 로 인증 주소를 만들어 주세요.", file=sys.stderr)
        sys.exit(1)
    return json.loads(STATE_FILE.read_text(encoding="utf-8"))


def wait_callback(port: int, timeout: int = 300) -> str:
    result: dict[str, str] = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            qs = urllib.parse.urlparse(self.path).query
            params = urllib.parse.parse_qs(qs)
            if "code" in params:
                result["code"] = params["code"][0]
                body = "<h2>인증 완료!</h2><p>터미널로 돌아가세요. 이 창은 닫아도 됩니다.</p>"
            else:
                result["error"] = params.get("error", ["unknown"])[0]
                body = "<h2>인증 실패</h2><p>터미널 메시지를 확인하세요.</p>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))
            done.set()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", port), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    done.wait(timeout)
    srv.shutdown()
    if "code" not in result:
        raise RuntimeError(f"콜백을 받지 못했습니다: {result.get('error', 'timeout')}")
    return result["code"]


def main() -> None:
    ap = argparse.ArgumentParser(description="YouTube refresh token 발급 도우미")
    ap.add_argument("--client-secret", default=os.environ.get("GOOGLE_CLIENT_SECRET_FILE"),
                    help="client_secret_*.json 경로")
    ap.add_argument("--client-id", default=None)
    ap.add_argument("--client-secret-value", default=None)
    ap.add_argument("--print-url", action="store_true", help="인증 URL만 출력(스마트폰 2단계 모드)")
    ap.add_argument("--exchange", default=None, metavar="CODE", help="인증 코드를 토큰으로 교환")
    ap.add_argument("--port", type=int, default=8765, help="로컬 콜백 포트(기본 8765)")
    args = ap.parse_args()

    client_id, client_secret = load_client(args.client_secret, args.client_id,
                                           args.client_secret_value)

    if args.print_url:
        try:
            s = socket.socket()
            s.bind(("127.0.0.1", args.port))
            s.close()
        except OSError:
            pass
        redirect_uri = f"http://localhost:{args.port}"
        verifier, challenge = pkce_pair()
        state = secrets.token_urlsafe(12)
        save_state(client_id=client_id, client_secret=client_secret,
                   verifier=verifier, state=state, redirect_uri=redirect_uri)
        url = make_auth_url(client_id, redirect_uri, state, challenge)
        log("\n1) 아래 주소를 브라우저에서 엽니다(유튜브 채널이 있는 구글 계정으로 로그인).\n")
        log(url + "\n")
        log("2) '허용'을 누르면 주소창이 아래처럼 바뀝니다. 페이지는 열리지 않아도 정상입니다.")
        log(f"   {redirect_uri}/?state=...&code=4/0A...&scope=...\n")
        log("3) 주소창에서 code= 뒤의 값을 끝까지 복사합니다(x/ 이후 # 앞까지).")
        log("4) 아래처럼 실행합니다:\n")
        rel = Path(__file__).as_posix()
        log(f"   python {rel} --client-secret <같은 json> --exchange \"복사한코드\"\n")
        return

    if args.exchange:
        st = load_state()
        try:
            tokens = exchange(st["client_id"], st["client_secret"], args.exchange,
                              st["redirect_uri"], st["verifier"])
        except RuntimeError as e:
            print(e, file=sys.stderr)
            sys.exit(1)
        tokens["_client_id"] = st["client_id"]
        report(tokens)
        STATE_FILE.unlink(missing_ok=True)
        return

    # 대화형(로컬 브라우저)
    redirect_uri = f"http://localhost:{args.port}"
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(12)
    save_state(client_id=client_id, client_secret=client_secret, verifier=verifier,
               state=state, redirect_uri=redirect_uri)
    url = make_auth_url(client_id, redirect_uri, state, challenge)
    log("브라우저에서 인증을 진행합니다. 열리지 않으면 아래 주소를 직접 여세요:\n")
    log(url + "\n")
    try:
        webbrowser.open(url)
    except Exception:
        pass
    code = wait_callback(args.port)
    tokens = exchange(client_id, client_secret, code, redirect_uri, verifier)
    tokens["_client_id"] = client_id
    report(tokens)
    STATE_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
