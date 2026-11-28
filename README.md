# 오늘의 쇼핑픽 — 0원 쇼핑 쇼츠 자동 생성 패키지

유튜브 쇼츠 채널 **오늘의 쇼핑픽**용입니다.
GitHub Actions(무료)가 대본 → 나레이션 → 카드 이미지 → 영상 렌더링 → **비공개 업로드**까지 하고,
유진 님이 **스마트폰 유튜브 스튜디오 앱에서 30초 검수 후 공개**로 바꾸는 구조입니다.

```
[GitHub Actions · 화·금 09:00 또는 수동 실행]
  ① Gemini(gemini-3.1-flash-lite) 대본·자막·제목·설명·태그 생성
  ② edge-tts 한국어 나레이션
  ③ Pillow 1080x1920 카드 (상단·하단에 AI 생성·쿠팡 파트너스 고지 자동 삽입)
  ④ ffmpeg 줌·팬 + 음성 + BGM(선택) → short.mp4
  ⑤ YouTube Data API 로 privacyStatus=private 업로드
        ↓
[유진 님 · 스마트폰 5분]
  비공개 영상 확인 → 문제 없으면 '공개'로 전환
```

- 서버비 **0원** (공개 저장소 Actions 무료, Gemini 무료 한도, edge-tts 무료)
- 업로드는 **항상 비공개**가 기본값입니다. 무인 공개 업로드는 하지 않습니다.
  (유튜브 '양산형 콘텐츠' 정책 + 공정위 고지 의무 때문입니다.)

---

## 0. 준비물 3가지

| 준비물 | 어디서 | 걸리는 시간 |
|---|---|---|
| GitHub 계정 | 이미 있음(`@amtsori`) | — |
| Gemini API 키 | https://aistudio.google.com/apikey → **Create API key** | 2분 |
| 유튜브 OAuth 4개 값 | Google Cloud Console + 토큰 발급 (→ `docs/01-youtube-oauth.md`) | 20~30분 (1회) |

> 쿠팡 파트너스 링크(`linkseller.net/amtsori`)는 영상이 아니라 **채널 설명란·프로필 링크**로 연결합니다.
> 쇼츠 설명란 링크는 클릭이 안 되기 때문입니다(유튜브 정책, 2023-08-31~ ).

---

## 1. 저장소 만들기

### 방법 A — PC/노트북 (권장, 5분)
1. https://github.com/new → Repository name: `shopping-shorts-auto`
2. **Public** 선택 (Actions 무료 무제한) → Create repository
3. 이 ZIP의 압축을 풀고, 폴더 **안의 내용물 전체**를 GitHub 업로드 화면에 끌어다 놓기
   (`Add file` → `Upload files`). `.github` 폴더가 포함되어야 합니다.
4. Commit changes

### 방법 B — 스마트폰만
1. 방법 A의 1~2단계와 같이 저장소를 만듭니다.
2. `Add file` → `Create new file` 로 아래 7개 파일을 **경로까지 그대로 입력**해 하나씩 만듭니다.
   (경로에 `/`를 치면 폴더가 자동으로 생깁니다. ZIP 안의 파일 내용을 복사해 붙여넣으면 됩니다.)

```
.github/workflows/generate-shorts.yml
scripts/make_short.py
scripts/upload_youtube.py
scripts/get_youtube_token.py
data/products.json
requirements.txt
README.md
```

3. `assets/images/` 폴더는 나중에 이미지를 넣을 때 만들면 됩니다(없어도 동작).

> 스마트폰에서는 폴더째 업로드가 안 되므로 파일을 하나씩 만들어야 합니다. PC가 있으면 방법 A가 훨씬 빠릅니다.

---

## 2. Secrets 4개 등록

저장소 → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**

| Name | Value | 어디서 얻나 |
|---|---|---|
| `GEMINI_API_KEY` | `AIza...` | https://aistudio.google.com/apikey |
| `YOUTUBE_CLIENT_ID` | `...apps.googleusercontent.com` | `client_secret.json` 의 `client_id` |
| `YOUTUBE_CLIENT_SECRET` | `GOCSPX-...` | `client_secret.json` 의 `client_secret` |
| `YOUTUBE_REFRESH_TOKEN` | `1//0g...` | 토큰 발급 스크립트 실행 결과 |

유튜브 4개 값 준비는 `docs/01-youtube-oauth.md` 를 그대로 따라 하면 됩니다.
(Google Cloud 프로젝트 → YouTube Data API v3 사용 설정 → OAuth 동의화면 **프로덕션 게시** → 데스크톱 앱 클라이언트 → refresh token 발급)

> ⚠️ `client_secret.json` 파일과 refresh token은 **저장소에 올리지 마세요**. Secrets에만 넣습니다.
> ⚠️ OAuth 동의화면이 '테스트' 상태면 refresh token이 **7일마다 만료**됩니다. 반드시 '프로덕션'으로 게시하세요.

---

## 3. 첫 실행 (영상만 먼저)

1. 저장소 → **Actions** 탭 → 왼쪽 **오늘의 쇼핑픽 쇼츠 생성** → **Run workflow**
2. `render_only` 를 **true** 로 두고 실행 → 업로드 없이 영상만 만들어집니다.
3. 2~4분 뒤 실행을 열어 **Artifacts** → `short-...` 다운로드 → `short.mp4` 재생해서 확인

괜찮으면 `render_only` 를 **false** 로 다시 실행합니다.
이번에는 `output/short.mp4` 가 **비공개**로 유튜브에 올라가고, 실행 요약에 영상 링크가 찍힙니다.

### 상품 직접 입력하기 (Run workflow 입력란)

| 입력 | 예시 |
|---|---|
| `product_name` | 접이식 계량스푼 3-in-1 |
| `product_price` | 12800 |
| `product_features` | 접으면 손바닥 크기\|자석으로 붙는 평면형\|계량 단위 3종 |
| `product_url` | https://www.coupang.com/... |
| `render_only` | true / false |
| `voice` | `ko-KR-SunHiNeural`(여성) / `ko-KR-InJoonNeural`(남성) |

입력을 비우면 `data/products.json` 큐에서 **아직 안 쓴 첫 상품**을 자동으로 씁니다.

---

## 4. 검수 → 공개 (스마트폰 5분)

1. 실행 요약의 `https://youtube.com/shorts/...` 링크 또는 유튜브 스튜디오 앱 → 콘텐츠 → **비공개**
2. 확인할 것 3가지
   - 첫 3초 후킹이 이상하지 않은가
   - 상품명·가격이 맞는가
   - 화면 아래 고지 문구와 설명란 고지가 들어갔는가
3. 문제 없으면 **공개**로 전환. 고칠 부분이 있으면 비공개로 두고 `product_features`를 다듬어 다시 실행합니다.

---

## 5. 상품 큐 관리 (`data/products.json`)

```json
{
  "id": "hanger-tuesliving",
  "name": "상품명",
  "price": 40400,
  "features": ["특징1", "특징2", "특징3"],
  "url": "https://www.coupang.com/...",
  "hook": "첫 3초에 쓸 한 문장(선택)",
  "caution": "말하면 안 되는 표현(예: 전자파 단정 금지)",
  "accent": "#7C5CFF",
  "used": false
}
```

- `used` 를 `true` 로 바꾸면 자동 선택에서 건너뜁니다. (전부 true면 1번부터 다시)
- **자동 실행에서는 `used` 를 직접 바꾸지 않아도 됩니다.** 비공개 업로드까지 성공하면 워크플로가 그 상품을 `used: true` 로 바꿔 저장소에 자동 커밋·푸시합니다(실행 요약과 `output/meta.json` 에 상품 ID가 남습니다).
  - `render_only: true` 로 영상만 만든 경우, 업로드가 실패한 경우에는 큐를 건드리지 않습니다.
  - 직접 입력(`product_name`)으로 만든 편도 큐를 바꾸지 않습니다.
  - 모든 상품이 `true` 가 되면 실행 로그·요약에 `큐 소진` 안내가 나옵니다. 그때는 아래 형식으로 새 상품을 추가하고 `used: false` 로 두세요(추가하지 않으면 1번 상품으로 다시 만듭니다).
- 손으로 표시하려면: `python scripts/make_short.py --mark-used` (직전 실행의 `output/meta.json` 기준) 또는 `python scripts/make_short.py --mark-used hanger-tuesliving` (상품 ID 지정)
- `accent` 는 카드 강조색입니다. 상품 성격에 맞게 바꾸면 영상이 덜 비슷해 보입니다.
- `caution` 은 대본 프롬프트에 그대로 들어갑니다. 의료·살균·전자파·할인율 같은 표현을 막는 용도입니다.

기본 수록 상품 3종(리서치 보고서 TOP 3): 시스템 행거 40,400원 / 전동 오일 스프레이 18,500원 / 한일의료기 전기요 29,900원

---

## 6. 이미지·BGM 넣기 (선택이지만 권장)

| 폴더 | 내용 | 효과 |
|---|---|---|
| `assets/images/` | 직접 찍은 사진이나 AI 생성 이미지 (jpg/png) | 카드 배경으로 쓰여 "템플릿 같다"는 인상이 크게 줄어듭니다 |
| `assets/bgm/` | 저작권 걱정 없는 음악 1곡 (mp3) | 11% 볼륨으로 자동 삽입 |

- 이미지가 없으면 **텍스트 카드**로 깔끔하게 렌더링됩니다(동작은 동일).
- 이미지는 컷 수만큼 순환 사용됩니다. 컷 수(5~7장)만큼 준비하면 가장 좋습니다.
- 쿠팡 상품 이미지를 그대로 내려받아 쓰는 것은 허용 범위가 확인되지 않았습니다. **직접 촬영 또는 AI 생성 이미지**를 쓰세요.
- BGM은 유튜브 오디오 보관함에서 받은 곡이나 직접 만든 음악만. (CapCut 음악 라이브러리는 수익 채널 사용 불가)

---

## 6-1. 상품 영상 클립 넣기 (가장 효과 큼)

무료 AI 영상 사이트(Kling·Vidu·Hailuo 등)에서 만든 세로 클립을 상품 폴더에 넣어 두면,
정지 카드 대신 **그 영상 위에 자막·가격·고지**만 얹어 렌더링합니다.

```
assets/products/<상품id>/
  01.mp4  02.mp4  03.mp4  04.mp4    ← 파일명 순서대로 컷에 배정
```

- 클립은 **1080x1920 / 30fps**로 자동 변환되고, **1.09배 확대·크롭**으로 우측 하단 워터마크가 화면 밖으로 나갑니다(제품이 잘리지 않을 만큼만).
- 컷마다 나레이션 길이에 맞춰 클립을 천천히 늘리거나(최대 1.35배) 잘라 씁니다. 그래도 모자라면 마지막 프레임을 이어 붙입니다.
- 클립이 컷 수보다 적으면 순서대로 다시 쓰고, 클립이 아예 없으면 기존 **정지 카드 모드**로 자동 폴백합니다.
- `--force-cards` 로 실행하면 클립이 있어도 카드 모드로 렌더링합니다.
- 무료 플랜 클립은 약관상 **비상업적 사용** 조건일 수 있습니다. 공개·수익 영상에 쓸 때는 해당 도구의 이용 조건을 먼저 확인하세요.

---

## 7. 자동 실행 시간 바꾸기

`.github/workflows/generate-shorts.yml` 의 아래 줄을 고칩니다. **UTC 기준**입니다.

```yaml
  schedule:
    - cron: "0 0 * * 2,5"   # UTC 00:00 화·금 = KST 09:00 화·금
```

| 원하는 때(KST) | cron(UTC) |
|---|---|
| 매일 09:00 | `0 0 * * *` |
| 월·수·금 09:00 | `0 0 * * 1,3,5` |
| 화·금 18:00 | `0 9 * * 2,5` |

> 주 2회 이상은 권하지 않습니다. 같은 템플릿이 반복되면 유튜브가 '양산형 콘텐츠'로 판정할 수 있습니다.
> 편마다 상품이 다르고, 유진 님이 검수하며 한 줄이라도 고치는 것이 채널을 지키는 방법입니다.

---

## 7-1. 자동으로 맞춰 주는 것 (직접 손댈 필요 없음)

| 항목 | 동작 |
|---|---|
| 영상 길이 | 나레이션이 길면 **185자 예산**으로 문장을 덜어내고, 그래도 넘치면 TTS 속도를 최대 +20%까지 올려 **25~35초**로 맞춥니다. |
| 마지막 컷 | 항상 짧은 CTA 카드("프로필 링크에서 확인하세요 / 쿠팡 파트너스 활동으로 수수료를 받습니다")로 고정해 영상 끝이 늘어지지 않게 합니다. |
| 고지 배너 | 상단 `광고 · AI 생성 영상`, 하단 `이 영상은 AI로 제작되었으며, 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 제공받습니다.` — 줌 효과와 무관하게 **화면에 고정**됩니다. 하단 배너는 유튜브 쇼츠 앱의 하단 UI(제목·채널·버튼)에 가리지 않도록 **화면 맨 아래 260px을 비워 두고 그 위**에 붙습니다(본문·진행 점도 그 위로 올림). |
| 상품 큐 | 업로드 성공 시 그 상품 `used: true` 자동 커밋(`permissions: contents: write`). 실패·`render_only` 때는 그대로 둡니다. |
| 오프닝 훅 | 상품의 `hook` 값이 있으면 그 방향으로 첫 1~3초를 잡도록 대본 프롬프트에 들어갑니다. |
| 위험 표현 | `전자파·살균·치료·무조건·최고·100%` 등 문장이 대본에 나오면 **자동으로 걷어냅니다**(로그에 `[검수]` 표시). |
| 설명란 | 위 고지 문구와 "AI 생성" 문구, 링크셀러 안내를 **자동으로 붙입니다**. |
| 나레이션·컷 동기화 | 나레이션 끝의 긴 무음을 덜고, 컷 길이에 정확히 맞춰 붙입니다. 컷이 바뀌는 순간 그 컷의 나레이션이 시작되고 자막과 어긋나지 않습니다. |
| 화면 모드 | `assets/products/<상품id>/*.mp4` 클립이 있으면 클립 모드, 없으면 정지 카드 모드로 자동 선택됩니다. |
| 업로드 | `privacyStatus: private`, `containsSyntheticMedia: true` 고정. |

## 8. 파일 구조

```
.github/workflows/generate-shorts.yml   실행 정의(수동 + 화·금 09:00)
scripts/make_short.py                   대본→나레이션→카드→렌더링
scripts/upload_youtube.py               비공개 업로드(private)
scripts/get_youtube_token.py            refresh token 1회 발급 도우미
data/products.json                      상품 큐(기본 3종)
requirements.txt                        파이썬 패키지
assets/images/  assets/bgm/             (선택) 배경 이미지·BGM
assets/products/<상품id>/*.mp4          (선택·권장) AI 영상 클립 — 있으면 클립 모드로 렌더링
docs/01-youtube-oauth.md                유튜브 인증 자세한 절차
output/                                 실행할 때 생기는 결과물(저장소에 커밋하지 않음)
  short.mp4  script.json  captions.srt  summary.md  meta.json  cards/  audio/
state/publish_log.json                  업로드 기록(영상 ID·시각)
```

---

## 9. 자주 나는 오류

| 증상 | 원인 | 해결 |
|---|---|---|
| `GEMINI_API_KEY 가 없습니다` | Secrets 이름 오타 | `GEMINI_API_KEY` 정확히 등록 |
| Gemini `HTTP 400 API key not valid` | 키 오류/삭제됨 | AI Studio에서 키 재발급 |
| Gemini `HTTP 429` | 무료 한도 초과(하루 500회) | 잠시 후 재실행. 한도는 태평양시간 자정에 초기화 |
| `refresh_token` 오류 / `invalid_grant` | 동의화면 '테스트' 상태로 7일 만료 | 동의화면을 **프로덕션 게시** 후 토큰 재발급 |
| `한글 폰트를 찾지 못했습니다` | 폰트 미설치 | 워크플로의 `fonts-noto-cjk` 설치 단계가 있는지 확인 |
| 영상이 0바이트/짧음 | TTS 실패 또는 컷 길이 계산 오류 | 실행 로그의 `[TTS]`, `[길이]` 줄 확인. `voice`를 `ko-KR-InJoonNeural`로 바꿔 재시도 |
| 업로드가 `quotaExceeded` | 일 100편 한도 | 다음 날(태평양시간 자정) 이후 |
| Actions가 안 돌아감 | 저장소 Settings → Actions → General 에서 워크플로 허용 필요 | 'Allow all actions' 로 변경 |
| 영상은 올라갔는데 `used` 커밋이 안 됨 | 워크플로 권한 부족 또는 동시 실행 충돌 | 워크플로 상단 `permissions: contents: write` 확인. 저장소 Settings → Actions → General → Workflow permissions 가 `Read and write permissions` 인지 확인 |

로그를 볼 때: Actions → 실행 클릭 → **대본 생성 + 나레이션 + 렌더링** 단계 펼치기.

---

## 10. 비용과 정책

**비용: 0원**
- GitHub Actions: 공개 저장소 표준 러너 무료
- Gemini API: `gemini-3.1-flash-lite` 무료 한도(하루 500회) — 1편에 1회 호출
- edge-tts: 무료 (Microsoft Edge 읽기 음성)
- YouTube Data API: `videos.insert` 는 100회/일 별도 버킷, 1회 1 unit

**지켜야 할 것**
1. **고지 자동 삽입** — 화면 상단 `광고 · AI 생성 영상`, 하단 `이 영상은 AI로 제작되었으며, 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 제공받습니다.`, 설명란 동일 문구 + AI 생성 문구. (공정위 추천·보증 심사지침 2026-06-01 개정)
2. **비공개 기본값** — `upload_youtube.py --privacy` 를 바꾸지 마세요. 사람 검수 없이 공개하면 양산형 콘텐츠 정책 위험이 있습니다.
3. **표현 주의** — 살균·치료·전자파 없음·화재 안전·할인율 추정은 쓰지 않습니다. `caution` 필드가 이를 막습니다.
4. **이미지 저작권** — 직접 촬영/AI 생성만. 남의 상세페이지 이미지 금지.

---

## 11. 보안

- API 키·refresh token은 **Secrets에만**. 이 저장소(공개)의 코드·이슈·PR·로그에 붙여넣지 마세요.
- `client_secret.json`, `.oauth_state.json` 은 `.gitignore` 에 들어 있습니다. 실수로 올리지 마세요.
- refresh token을 재발급하려면 https://myaccount.google.com/permissions 에서 앱 접근을 삭제한 뒤 다시 발급합니다.
- 저장소를 **Private** 로 바꾸면 Actions 사용료가 발생할 수 있습니다(월 $12 상당 크레딧). 공개 저장소 유지가 0원입니다.
