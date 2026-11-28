# 유튜브 업로드 인증 — 1회만 하면 되는 절차

목표: `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN` 세 값을 얻는 것.
한 번 만들면 계속 씁니다(동의화면을 '프로덕션'으로 게시했을 때).

> 준비: 유튜브 **오늘의 쇼핑픽** 채널이 연결된 구글 계정으로 로그인되어 있어야 합니다.
> 계정에 채널이 여러 개면, 인증 화면에서 **오늘의 쇼핑픽** 채널을 선택하세요.

---

## 0. 결론부터 — 가장 쉬운 길

| 상황 | 방법 |
|---|---|
| 스마트폰만 있음 | **A. OAuth Playground** (브라우저에서 클릭 몇 번, 10분) |
| 파이썬을 실행할 기기(PC·Termux)가 있음 | **B. `get_youtube_token.py`** |
| PC가 있음 | **C. 대화형** — `--client-secret` 만 넘기면 브라우저가 자동으로 열립니다 |

어느 방법이든 **1번(Cloud 프로젝트 + API 사용 설정)** 과 **2번(동의화면)** 은 먼저 해야 합니다.

---

## 1. Cloud 프로젝트 + YouTube Data API 사용 설정

1. https://console.cloud.google.com/ 접속 (오늘의 쇼핑픽 채널과 같은 구글 계정)
2. 상단 프로젝트 선택 → **새 프로젝트** → 이름 `shopping-shorts` → 만들기
3. 왼쪽 메뉴 **API 및 서비스** → **라이브러리** → `YouTube Data API v3` 검색 → **사용 설정**

## 2. OAuth 동의 화면

**API 및 서비스** → **OAuth 동의 화면**

1. User Type: **외부(External)** → 만들기
2. 앱 이름 `오늘의 쇼핑픽 자동화`, 사용자 지원 이메일, 개발자 연락처 이메일 입력 → 저장
3. **범위(Scopes)** → `범위 추가 또는 삭제` → `https://www.googleapis.com/auth/youtube.upload` 추가 → 저장
4. **대상(Test users)** → 본인 구글 계정 추가
5. **게시 상태** → **프로덕션 게시(In production)** 로 변경

> ⚠️ '테스트' 상태로 두면 refresh token이 **7일마다 만료**되어 자동화가 매주 멈춥니다.
> 미검수 앱 경고 화면이 나오면 `고급` → `(안전하지 않음) 계속` 으로 진행하면 됩니다. 본인 계정만 쓰므로 문제없습니다.

## 3. OAuth 클라이언트 만들기

**API 및 서비스** → **사용자 인증 정보** → **사용자 인증 정보 만들기** → **OAuth 클라이언트 ID**

| 방법 | 애플리케이션 유형 | 추가 설정 |
|---|---|---|
| A(Playground) | **웹 애플리케이션** | 승인된 리디렉션 URI 에 `https://developers.google.com/oauthplayground` 추가 |
| B·C(스크립트) | **데스크톱 앱** | 없음 |

만들면 **JSON 다운로드**가 있습니다. 이 파일 안에 `client_id`, `client_secret` 이 들어 있습니다. (파일은 저장소에 올리지 마세요.)

---

## A. OAuth Playground로 발급 (스마트폰 권장)

1. https://developers.google.com/oauthplayground 접속
2. 오른쪽 위 **톱니바퀴(⚙)** → **Use your own OAuth credentials** 체크
   → `OAuth Client ID` / `OAuth Client secret` 에 3번에서 만든 **웹 애플리케이션** 값 입력
3. 왼쪽 **Step 1** 의 입력란에 아래 주소를 넣고 **Authorize APIs**
   ```
   https://www.googleapis.com/auth/youtube.upload
   ```
4. 구글 로그인 → **오늘의 쇼핑픽** 채널 선택 → `계속` → 권한 허용
5. **Step 2** 에서 **Exchange authorization code for tokens** 누르기
6. 오른쪽 응답 JSON의 **`refresh_token`** 값(`1//0g...`)을 복사
7. 저장소 → Settings → Secrets → `YOUTUBE_REFRESH_TOKEN` 에 붙여넣기
   (`client_id`, `client_secret` 도 각각 Secrets 에 넣습니다)

> `refresh_token` 이 안 보이면 이미 발급된 상태입니다.
> https://myaccount.google.com/permissions 에서 해당 앱 접근을 **삭제**한 뒤 3번부터 다시 하면 새로 나옵니다.

---

## B. `get_youtube_token.py` — 2단계(복사·붙여넣기) 방식

파이썬이 있는 기기(PC, 안드로이드 Termux, GitHub Codespaces)에서:

```bash
# 1) 인증 주소 만들기
python scripts/get_youtube_token.py --client-secret client_secret_xxx.json --print-url
```

출력된 주소를 브라우저에서 열고 **허용**을 누릅니다.
`http://localhost:8765/?state=...&code=4/0A...` 로 이동하며 페이지는 열리지 않는데 **정상**입니다.
주소창에서 `code=` 뒤 값(`4/0A...`, `#` 앞까지)을 복사해:

```bash
# 2) 코드를 토큰으로 교환
python scripts/get_youtube_token.py --client-secret client_secret_xxx.json --exchange "4/0A..."
```

화면에 `refresh_token` 이 출력됩니다. Secrets 에 넣고 화면은 닫으세요.

> Termux(안드로이드) 설치: Play 스토어의 Termux → `pkg install python` → `pip install requests`

## C. 대화형 (PC, 한 번에)

```bash
pip install requests
python scripts/get_youtube_token.py --client-secret client_secret_xxx.json
```

브라우저가 자동으로 열리고, 허용하면 터미널에 `refresh_token` 이 출력됩니다.

---

## 4. 확인 — 첫 비공개 업로드

1. 저장소 Actions → **오늘의 쇼핑픽 쇼츠 생성** → **Run workflow**
   - `render_only` = `false`
2. 실행 로그의 `[완료] 비공개 업로드 성공` 과 `https://youtube.com/shorts/...` 확인
3. 유튜브 스튜디오 앱 → 콘텐츠 → **비공개** 로 올라와 있으면 성공

### 자주 나는 인증 오류

| 메시지 | 원인 | 해결 |
|---|---|---|
| `invalid_grant` | refresh token 만료(테스트 상태 7일) 또는 재발급됨 | 동의화면 프로덕션 게시 후 토큰 재발급 |
| `invalid_client` | CLIENT_ID/SECRET 불일치 | JSON 파일의 값과 Secrets 값 비교 |
| `redirect_uri_mismatch` | Playground 방식인데 리디렉션 URI 미등록 | `https://developers.google.com/oauthplayground` 추가 |
| `access_denied` | 허용 화면에서 취소 | 다시 시도, `prompt=consent` 로 재인증 |
| `quotaExceeded` | videos.insert 일 100회 초과 | 태평양시간 자정 이후 |
| 업로드는 되는데 다른 채널에 올라감 | 인증할 때 다른 채널 선택 | 해당 채널 권한 삭제 후 재인증 |

---

## 5. 참고 — 2026-11-26 확인된 API 사실

- `videos.insert` 는 **별도 버킷 100회/일, 1회 1 unit**. 나머지 엔드포인트 합산 10,000 units/일과 별개입니다.
  (옛 자료의 "1,600 units, 하루 6편"은 현재 공식 문서와 다릅니다.)
- 2026-11-02 부터 **미검수 프로젝트도 비공개 제한 없이** 업로드할 수 있습니다. 감사(Audit) 신청은 필요 없습니다.
- `privacyStatus` 를 지정하지 않으면 **public** 이 기본값입니다. 이 패키지는 항상 `private` 을 명시합니다.
- `containsSyntheticMedia: true` 로 AI 생성 미디어 고지를 함께 설정합니다.
