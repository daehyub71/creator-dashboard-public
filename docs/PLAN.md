# PLAN — 크리에이터 대시보드 (creator-dashboard)

| 항목 | 내용 |
|------|------|
| 버전 | v0.6 (2026-12-10 22:30 — M7 공개 버전(SPEC D15 · N7). v0.5.1: 표본 규칙 완화(SPEC v0.7.1) · 검증 담당 Fable. v0.5 — SPEC v0.7: 화면은 DashLite 참고(D14) · 사이트별 탭 + 상세(F10). v0.4: 인스타 화면 읽기) |
| 기준 SPEC | v0.5 |
| 결정 | P1 대시보드는 **파이썬 로컬 서버**(사용자 선택 12-10) · P2~P9 는 아래 추천안 — 바꾸려면 말해 주세요 |

## 1. 구조

![구조: launchd 10:30 이 runner 를 부르면 kind: api 는 sites/<id>/collect.py → apihttp.py(urllib, auth.py 가 OAuth · 토큰), kind: ego 는 ego.py → ego-browser nodejs(collect.mjs · custom.mjs)로 나뉘어 둘 다 rawstore 에 원본을 저장하고, 사이트별 extract.py 가 SQLite 에 넣는다. 아래는 launchd 로 상주하는 server/app.py(127.0.0.1:8765)가 dashboard.json 과 SQLite 를 읽어 브라우저에 보인다. 원본 · DB · 토큰(secrets/, 600)은 저장소 밖](images/plan-architecture.png)

*그림 1. 구조 — 수집은 api · ego 두 갈래가 원본 저장에서 합쳐진다(초록), 아래는 상주 서버. 점선 안(원본 · DB · 토큰)은 저장소 밖, 주황은 알림.*

<details><summary>글자 구조도 (API 경로 포함)</summary>

```
 launchd 10:30 (D8)                                   launchd 상주 (P1)
        │                                                    │
        ▼                                                    ▼
 collector/runner ── 사이트마다 ──► ego.py ──► ego-browser nodejs      server/app.py  127.0.0.1:8765
        │              (실패 격리)     │        browser/collect.mjs          │  /api/status
        │                             │        sites/<id>/custom.mjs        │  /api/metrics
        │                             ▼                                     │  /api/fields
        │                    원본 저장 rawstore                              │  정적 화면 (HTML · JS · SVG 차트)
        │                    ~/.cache/creator-dashboard/raw/<날짜>/<site>/   │
        │                             │                                     │
        │                             ▼                                     │
        ├──────────────► 추출 sites/<id>/extract.py ──► SQLite metrics ◄────┘
        │                     (재추출 가능 — F4)         runs · site_runs
        ▼
 notify (맥 알림 + Gmail, 실패 있을 때만 — D10)
```

</details>


- **수집 · 추출 · 서버 모두 파이썬 표준 라이브러리**(subprocess · sqlite3 · http.server · smtplib · json). 외부 패키지는 개발용 `pytest` · `ruff` · `mypy` 만.
- **수집 경로 둘**: `kind: api`(유튜브 — 파이썬 `urllib` 로 공식 API 호출, ego lite 불필요)와 `kind: ego`(인스타 · 위키독스 · 네이버 블로그 · 애드포스트 · 작가와 · 부크크 — 화면 읽기). 유튜브는 API 에 없는 스튜디오 화면 값만 `ego` 쪽 보조 쪽으로 더한다(SPEC D5).
- **브라우저 스크립트는 Node(ego-browser 내장)**. 파이썬이 스크립트 원문 + 입력 JSON 을 표준 입력으로 넘기고, 결과는 절대경로 임시 파일로 받는다(스크립트는 환경 변수 · 작업 폴더를 못 물려받음 — SPEC §6). 패턴은 `seoul-rail-progress/pipeline/ego.py` 와 같다.
- **개인 데이터는 전부 저장소 밖** `~/.cache/creator-dashboard/` (원본 · DB · 로그). 저장소에는 코드와 가짜 수치 표본만(본인 공개 콘텐츠는 그대로 둬도 됨 — SPEC N1).

## 2. 결정 (PLAN)

| ID | 결정 | 이유 |
|----|------|------|
| P1 | 대시보드 = 파이썬 `http.server` 로컬 서버, **127.0.0.1 에만 묶음**, launchd 로 상주(KeepAlive) | 사용자 선택 (12-10). SQLite 를 직접 읽어 기간 조회가 자유롭다 |
| P2 | 화면은 서버가 내주는 정적 HTML · 바닐라 JS, **차트는 직접 그리는 SVG**(라이브러리 없음) | 최소 의존성. 선 · 막대 · 표 정도면 충분 |
| P3 | 지표는 **긴 형식 한 표** — `obs_date`(모은 날) · `ref_date`(값이 가리키는 날/기간) · `site` · `key` · `dims`(JSON) · `value_num`/`value_text` | 필드 추가 · 삭제에 스키마 변경이 없다(F4 · F5). 애드포스트처럼 과거 날짜 값을 매일 다시 보여 주는 화면은 같은 `ref_date` 의 **가장 최근 관측**을 쓴다 |
| P4 | 지표 키는 `<분류>.<사이트>.<이름>` (`channel.youtube.subscribers`, `sales.jakkawa.settlement` …) | SPEC §8 — 나중에 `life.*` 를 같은 틀에 넣는다 |
| P5 | 사이트 플러그인 `sites/<id>/` = `site.json`(필수) + `extract.py`(필수) + `kind` 별 수집기: `api` 는 `collect.py`(필수), `ego` 는 공통 `collect.mjs` + `custom.mjs`(선택) | F1 · SPEC D5 · §8 |
| P7 | **OAuth · 토큰은 직접 구현**(표준 라이브러리): 구글은 설치형 앱 루프백 흐름(127.0.0.1 임시 포트로 한 번 받기) → 새로고침 토큰 저장. 토큰 파일은 `~/.cache/creator-dashboard/secrets/` 권한 600 | 외부 SDK 없이 최소 의존성. 토큰은 저장소 · `.env` 밖에서 갱신된다 |
| P8 | API 원본 = **요청마다 응답 JSON 원문** 저장(요청 URL 의 토큰 · 키는 가림). 추출기는 화면 원본과 같은 인터페이스로 읽는다 | SPEC F3 · 재추출 |
| P9 | 쿼터: YouTube Data API 는 하루 10,000 단위 중 수십 단위만 쓴다(채널 · 영상 목록 · 통계 묶음 요청). Analytics API 는 보고서 몇 건 | 하루 1회 실행이라 여유 |
| P6 | JS 순수 함수(숫자 포맷 · 차트 좌표 계산)는 `node --test`(내장, 의존성 없음)로 테스트 | 최소 의존성 |

![지표 모델: 날짜별 원본 폴더(글자 · 스냅샷 · 캡처 · 다운로드)를 extract.py 가 읽어 obs_date · ref_date · site · key · dims · value 한 표에 넣고, 언제든 원본에서 다시 추출한다. dashboard.json 이 카드 · 차트 · 표에 띄울 키를 고른다](images/plan-metrics-model.png)

*그림 2. 지표 모델(P3 · P4) — 원본은 남기고 언제든 재추출, 지표는 긴 형식 한 표, 화면 필드는 `dashboard.json` 으로 고른다. 표의 값은 자리표시(n)다.*

## 3. 모듈

| 모듈 | 책임 | 의존 |
|------|------|------|
| `collector/config.py` | `.env` 읽기(값 가리기 포함), 경로 상수(`~/.cache/creator-dashboard`) | — |
| `collector/registry.py` | `sites/*/site.json` 찾기 · 스키마 검증 · 정렬 | config |
| `collector/ego.py` | ego-browser 호출: 스크립트 + 입력 → 결과 JSON, 제한 시간 · 「브라우저 꺼짐」 판정 | config |
| `browser/collect.mjs` | 공통 수집: 쪽마다 이동 → 로그인 화면 판정 → 본문 글자 · 전체 스냅샷 · 캡처 · 다운로드 저장 | (ego 런타임) |
| `browser/login.mjs` | 자동 로그인 1회(D11): 구글 버튼 · 폼 입력 · 2단계 인증/캡차 감지 시 멈춤 | (ego 런타임) |
| `collector/rawstore.py` | 원본 경로 · `manifest.json` · 캡처 30일 정리(D9) | config |
| `collector/db.py` | SQLite 스키마(`runs` · `site_runs` · `metrics`) · 넣기 · 조회 | config |
| `collector/extract.py` | 사이트 추출기 불러오기 · `LayoutChanged` 처리 · 재추출 | registry · rawstore · db |
| `collector/auth.py` | 구글 OAuth 루프백 흐름 · 새로고침, 토큰 파일(600) 읽기 · 쓰기, 비밀값 가림 | config |
| `collector/apihttp.py` | `urllib` 요청 · 재시도 없음 · 응답 원문 저장(토큰 가림) · 쿼터 오류 판정 | config · rawstore |
| `collector/notify.py` | 맥 알림(`osascript`) · Gmail SMTP 묶음 메일 | config |
| `collector/runner.py` · `__main__.py` | 하루 실행 · 손 실행 CLI (`run` · `reextract` · `backfill` · `status`) | 위 전부 |
| `sites/<id>/` | 사이트별 설정 · 추출기 · 수집기(`api`: `collect.py`, `ego`: 선택 `custom.mjs`) | collector 인터페이스 |
| `scripts/auth_setup.py` | 첫 동의 · 토큰 발급을 사람이 한 번 하는 명령(유튜브) | auth |
| `server/app.py` | `/api/status` · `/api/metrics?keys=&from=&to=` · `/api/fields` · 정적 파일 | db · `config/dashboard.json` |
| `server/static/` | 화면 (DESIGN 합의 뒤) | server API |
| `config/dashboard.json` | 화면에 띄울 필드 · 카드 · 차트 · 표 정의(F5) | — |

### 3.1 site.json (초안)

![사이트 플러그인: sites/ 아래에 폴더 하나(new_site/)를 더하면 site.json(필수) · extract.py(필수) · custom.mjs(선택)만으로 registry.py 가 자동으로 찾아 runner 가 돈다. 공통 코드는 고치지 않는다](images/plan-site-plugin.png)

*그림 3. 사이트 추가(P5 · F1) — 폴더 하나(site.json · extract.py + api 면 collect.py, ego 면 선택 custom.mjs)를 더하면 registry 가 찾아 runner 가 돈다.*

```json
{
  "id": "adpost",
  "name": "네이버 애드포스트",
  "category": "sales",
  "kind": "ego",
  "schedule": "daily",
  "login": { "signs": ["/login", "nid.naver.com"], "method": "none" },
  "pages": [
    { "id": "revenue", "url": "https://adpost.naver.com/report/revenue",
      "wait_for": "text=수입 보고서", "capture": ["text", "snapshot", "screenshot"],
      "download": { "click": "text=다운로드" } }
  ],
  "custom_script": null,
  "extractor_version": 1
}
```

`login.method`: `none`(세션만) · `google_button`(위키독스 · 작가와) · `naver_button`(부크크 — 살아 있는 네이버 세션) · `form`(`.env` 키 이름만 적고 값은 넣지 않음).

### 3.2 추출기 인터페이스

```python
def extract(bundle: RawBundle) -> list[Metric]:
    """원본 묶음(쪽별 글자 · 스냅샷 · 다운로드 경로)을 지표 목록으로 바꾼다.
    필수 값을 못 찾으면 LayoutChanged 를 던진다(0 · 빈 값으로 채우지 않음 — N5)."""
```

## 4. 마일스톤

![마일스톤: M0 → M1 → M2 뒤에 M3(로그인 · 알림 · 예약)와 M4(DESIGN)를 나란히, 둘이 M5(대시보드)로 모이고 M6(5일 운영 · 마무리). 태스크 8 · 9 · 9 · 7 · 4 · 7 · 4개](images/plan-milestones.png)

*그림 4. 마일스톤 순서 — M3 와 M4 는 나란히, 화면 구현(M5)은 시안 합의 뒤.*

| M | 이름 | 범위 | 완료 기준 |
|---|------|------|-----------|
| M0 | 기반 · 실측 | 저장소 · 검증 스크립트 · 14쪽 원본 표본 · 쪽별 필드 목록 · 네이버 통계 · 인스타 게시물 읽기 방법 확정 · **API 준비(사용자)** · 가짜 수치 표본 | `docs/MEASURE.md` 에 쪽별 필드 · 읽기 방법, `scripts/verify.sh` 통과 |
| M1 | 수집 골격 | registry · ego 호출기 · 공통 수집 스크립트 · rawstore · DB · runner/CLI · **API 수집 경로 · OAuth/토큰** · 6개 site.json | 손 실행 1회로 6개 사이트 원본이 날짜 폴더에 쌓이고 `site_runs` 에 결과가 남는다 |
| M2 | 추출기 | 추출기 인터페이스 · 재추출 · 6개 사이트 추출기 | 실제 원본 전체 추출 + 화면과 수작업 대조 일치, 표본 테스트 통과 |
| M3 | 로그인 · 알림 · 예약 | 자동 로그인(D11) · 토큰 갱신 실패 알림 · 알림(D10) · 과거 채우기(F9) · 빠진 날 · launchd 10:30 · 보안 점검 | 예약 실행 1회 자동 성공, 실패 모의 때 알림 · 메일 도착 |
| M4 | DESIGN | IA(전체 요약 탭 + 사이트별 탭 · 탭 안 상세, F10) · DashLite 참고 요소 고르기(D14) · 와이어프레임 · UI 시안(Claude Design 캔버스) · 합의 · `DESIGN.md` | 사용자 합의 기록 |
| M5 | 대시보드 | 필드 설정 · 서버 API · 화면(상태 띠 · 카드 · 추이 · 표) · 서버 상주 | 합의 시안대로 보이고, 필드 설정만 바꿔 카드가 늘고 준다 |
| M6 | 운영 확인 · 마무리 | 연속 5일 자동 실행 · README 2종 · 보안 점검 · 비공개 푸시 | 5일 연속 성공(또는 실패가 알림으로 잡힘) |
| M7 | 공개 버전 | 로컬 사이트 설정(계정 ID 저장소 밖) · 내보내기 스크립트(허용 목록 · 표본 글자 자리표시 · 흔적 검사 · 사본 안 검증) · 공개용 문서 · 가짜 스크린샷 · 보안 점검 · Fable 검증 · 공개 저장소 첫 푸시 | 공개 사본에서 verify 통과 · 흔적 검사 0 · 사용자 확인 뒤 공개 저장소 푸시 |

순서 의존: M0 → M1 → M2 → M3, M4 는 M2 끝난 뒤(실제 지표가 있어야 화면을 그린다) M3 와 나란히 → M5 → M6. M7 은 M5 뒤 언제든(M6 의 5일 관찰과 나란히).

**M7 구조**: 비공개 저장소(작업) → `scripts/export_public.py --out <폴더>` → ① 허용 목록 복사(코드 · 테스트 · 설정 · 예시 site.json · SPEC/PLAN/DESIGN · README 2종 · 공개용 그림) ② 표본 글자 자리표시(`make_fixtures` 공개 모드) ③ 흔적 검사(로컬 사이트 설정의 식별자 · 가림 목록 · DB 글자 값 · 이메일) ④ 사본 안에서 verify → 통과하면 공개 저장소에 한 커밋. 제외: TASKS · MEASURE · INTENT · MAKING-OF · CLAUDE.md(작업 규칙).

## 5. 테스트 전략

- **TDD**: registry · ego 호출기(가짜 실행기) · rawstore · db · runner(실패 격리) · notify(가짜 SMTP) · 추출기 · 서버 API · 필드 설정.
- **추출기 표본**: 실제 원본에서 숫자 · 제목 · 계정 정보를 가짜로 바꾼 표본을 `tests/fixtures/<site>/` 에 둔다(N6). 바꾸는 도구를 M0 에 만든다. **실제 수치 · 비밀값 · 이메일 · 금융 · 다른 사람 정보는 커밋 금지**(제목 · 캡션은 허용, SPEC v0.7.1).
- **브라우저는 테스트에서 부르지 않는다.** 실제 브라우저 확인은 손 실행(`python -m collector run --site …`)으로.
- **결정적 검증** `scripts/verify.sh`: ruff · mypy · pytest · `node --test` · site.json 전부 검증 · 저장소에 실데이터 흔적 검사(이메일 패턴 · `.env` 값) → 단계별 한 줄 요약.

## 6. 에이전트 운영 (워크스페이스 원칙)

- 계획 · 브리프 · 실데이터 대조는 주 세션(Fable). 구현은 Haiku — 모듈 단위로 파일 소유를 나눠 좁은 브리프로. 검증은 마일스톤 끝 **Fable** 1회(12-10 사용자 지시, 이전: Opus)(verify 출력 · 변경분 · 표본 대조 · 보안만).
- 브라우저 실측(M0) · 실제 화면 대조(T2-8) · 로그인 확인은 실제 계정이 걸려 있어 **주 세션이 직접** 한다.
- 실행 기록은 TASKS 끝 「에이전트 작업 기록」 표에.

## 7. 리스크

| 리스크 | 영향 | 대응 |
|--------|------|------|
| 사이트 화면 변경 | 추출 실패 | 원본은 남음 → `LayoutChanged` 기록 · 알림 → 추출기 고치고 재추출(N5) |
| 구글 · 인스타 로그인 재요구, 2단계 인증 | 그 사이트 하루 빠짐 | D11 자동 1회 → 안 되면 알림, 사용자가 ego lite 에서 로그인 |
| OAuth 새로고침 토큰 만료(구글 앱이 「테스트」 상태면 7일) | API 사이트 수집 중단 | 구글 앱은 「프로덕션」(미검증 · 본인만)으로, 실패하면 「인증 필요」 알림 · `auth_setup.py` 재실행 안내 |
| API 에 없는 값(스튜디오 실시간 48시간 등) | 일부 지표 빠짐 | 그 값만 `ego` 보조 쪽으로(SPEC D5) |
| 10:30 에 맥이 잠듦 · ego lite 꺼짐 | 그날 실행 없음 | launchd 는 깨어날 때 놓친 예약을 돈다 · ego 연결 실패는 「브라우저 꺼짐」으로 기록 · 알림, 대시보드에 빠진 날 표시 |
| 인스타 · 네이버 자동화 감지 | 계정 제한 | 하루 1회 · 쪽 사이 간격 · 게시물 10개 제한(인사이트 화면 10번 열기 약 50초) · 재시도 없음(N3) |
| 네이버 통계 숫자가 본문 글자에 없음 | 추출 어려움 | M0 에서 스냅샷 · 「지표 다운로드」 · 화면이 부르는 요청 중 하나로 확정(T0-4) |
| 원본에 개인 정보(수입 · 이메일) | 유출 | 저장소 밖 저장, verify 에 흔적 검사, 서버는 127.0.0.1 만 |
| 비밀값이 브라우저 스크립트 · 로그에 남음 | 유출 | 값은 실행 직전 스크립트 입력에만 넣고 결과 · 로그에서 가림 · 테스트로 확인 |
