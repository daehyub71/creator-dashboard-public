# 크리에이터 대시보드 (creator-dashboard)

[English](README.md) | **한국어**

개인 채널 · 판매 통계 7곳을 매일 아침 자동으로 모아 한 화면에 보여 주는 **로컬 대시보드**.
유튜브는 공식 API 로, 나머지는 ego lite 브라우저로 내 로그인 화면을 읽는다.
수집한 원본은 전부 저장하고(저장소 밖), 지표는 SQLite 에 쌓아 `127.0.0.1` 에서만 보는 파이썬 서버로 띄운다.

![전체 요약 — 가짜 수치](docs/images/screenshot-overview.png)

> 스크린샷은 **가짜**다 — 숫자는 DB 사본을 무작위 배율 · 잡음으로 섞었고, 영상 · 게시물 · 페이지 · 책 제목은 `[영상 제목 23]` 같은 자리표시로 바꿨다.

![유튜브 탭 — 가짜 수치](docs/images/screenshot-youtube.png)

![위키독스 탭 — 책 3권 합계 일별 추이와 지표 전환 버튼, 가짜 수치](docs/images/screenshot-wikidocs.png)

정보 구조:

![정보 구조](docs/images/design-ia.png)

## 무엇을 모으나

| 사이트 | 방식 | 주요 지표 |
|---|---|---|
| 유튜브 | 공식 API (Data v3 + Analytics, OAuth) | 일별 조회수 · 시청 시간 · 구독자 순증 · 유입 경로 · 영상별 |
| 인스타그램 | 화면 읽기 (게시물 인사이트) | 팔로워 · 게시물별 조회 · 반응 · 저장 · 공유 |
| 위키독스 | 화면 읽기 (+ 차트 데이터) | 책별 일별 페이지뷰 · 방문자(화면 차트 데이터에서) · 유입 · 인기 페이지 |
| 네이버 블로그 | 화면 읽기 (통계 iframe) | 일별 조회수 · 방문 · AI 브리핑 인용수 |
| 네이버 애드포스트 | 화면 읽기 | 일별 노출 · 클릭 · 수입 (매체별) |
| 작가와 | 화면 읽기 | 월별 판매 · 정산 · 서점별 |
| 부크크 | 화면 읽기 (네이버 로그인) | 판매 건별 수익 · 누적 저자 수익 |

사이트 하나는 `sites/<id>/` 폴더 하나다 — `site.json`(쪽 목록 · 지표) + 추출기(`extract.py`), API 사이트는 `collect.py`, 과거 채우기가 되는 곳은 `backfill.mjs`.

## 기능

- **매일 10:30 자동 수집** (macOS launchd) — 사람 속도로 하루 한 번, 재시도 반복 없음
- **원본 전부 보관** — 쪽 글자 · 전체 스냅샷 · 캡처(30일) · 내려받은 파일 → `~/.cache/creator-dashboard/raw/`
- **지표는 설정으로** — 무엇을 카드 · 추이 · 표 · 구성 막대로 볼지 `config/dashboard.json` 하나로 정한다(코드 수정 없음)
- **과거 채우기** — 화면에 과거가 있는 사이트는 `backfill` 로 한 번에(유튜브 1년 · 애드포스트 · 블로그 90일 · 작가와 월별)
- **실패 알림** — 로그인 끊김 · 화면 바뀜 · 시간 초과 · 브라우저 꺼짐을 맥 알림 + Gmail 로. 모두 성공한 날은 조용히
- **자동 로그인 1회** — 세션이 끊기면 실행당 한 번만 시도. 2단계 인증 · 캡차는 우회하지 않고 멈춰서 알린다
- **대시보드** — 전체 요약(월 수입 합계 · 수입 출처 · 수집 상태 · 최근 소식) + 사이트별 탭과 상세, 기간 7 · 30 · 90일
- **지표 전환 버튼** — 추이 카드 하나에 여러 지표(예: 조회수 · 시청 시간 · 구독자 순증)를 두고 버튼으로 바꿔 본다. `config/dashboard.json` 의 `options` 로 정한다

## 기술 스택

- Python 3.13 — **실행 코드는 표준 라이브러리만** (`sqlite3` · `http.server` · `urllib` · `smtplib`)
- ego lite 브라우저 스크립트 (`ego-browser nodejs`, Node 내장 런타임)
- 화면: 의존성 없는 HTML · CSS · ES 모듈, 차트는 직접 그린 SVG
- 개발: pytest · ruff · mypy, JS 는 `node --test`

## 설치 · 실행

```bash
python3.13 -m venv venv
source venv/bin/activate
pip install -r requirements-dev.txt    # 개발 · 검증용(실행에는 필요 없음)
cp .env.example .env                   # 알림 메일 · 자동 로그인 보조 값 (커밋 금지)

python -u scripts/auth_setup.py google # 유튜브 API 첫 동의 → 토큰은 저장소 밖에
python -m collector run                # 수집 (ego lite 가 켜져 있어야)
python -m collector status             # 사이트별 마지막 결과 · 빠진 날
python -m collector backfill --site adpost --days 90
python -m server                       # http://127.0.0.1:8765/

scripts/install_launchd.sh --dry-run install          # 매일 10:30 수집 예약(미리보기)
scripts/install_launchd.sh install-server             # 대시보드 서버 상주
scripts/verify.sh                                     # ruff · mypy · pytest · node · 설정 · 실데이터 흔적 검사
```

## 사이트 추가

사이트 하나 = 폴더 하나. 수집기 · 서버 코드는 고치지 않는다.

1. `sites/<id>/site.json` — 이름 · 종류(`ego` 화면 읽기 또는 `api`) · 로그인 표시와 방법 · 읽을 쪽 목록(주소 · 기다릴 시간 · 저장할 것: 글자 · 스냅샷 · 캡처 · 다운로드). 형식은 `collector/types.py` 의 `SiteSpec` · `PageSpec`, 검사는 `scripts/check_sites.py`. 계정 식별자(채널 ID · 블로그 ID · 책 번호)는 `{변수}` 로 쓰고 `vars` 에 예시 값을 둔다 — 실제 값은 저장소 밖 `~/.cache/creator-dashboard/site_vars.json`(`{"<사이트 id>": {"<변수>": "<값>"}}`)에.
2. `sites/<id>/extract.py` — `extract(bundle: RawBundle) -> list[Metric]`. 저장된 원본에서 지표(`key` · `ref_date` · `dims` · 값)를 뽑는다. 화면이 바뀌어 못 읽으면 `LayoutChanged` 를 올린다(조용히 틀린 값을 내지 않게).
3. (API 사이트) `sites/<id>/collect.py` — `collect(ctx: ApiContext)`. (과거가 화면에 있으면) `sites/<id>/backfill.mjs`.
4. `tests/fixtures/<id>/` 에 **가짜 수치** 표본(`scripts/make_fixtures.py`)을 두고 추출기 테스트를 먼저 쓴다.
5. `config/dashboard.json` 에 카드 · 추이 · 표를 더하면 대시보드에 나온다. 대시보드의 「지표 설정」 화면에서 DB 에 쌓인 지표 키와 사용 여부를 볼 수 있다.

```bash
python -m collector sites                    # 등록 확인
python -m collector run --site <id>          # 한 사이트만 수집
python -m collector reextract --site <id>    # 저장된 원본으로 다시 추출
```

## 구조

```
collector/   수집기 — 실행 · 원본 저장 · 추출 · SQLite · 알림 · 과거 채우기
browser/     ego lite 스크립트 — 쪽 열기 · 저장 · 로그인 판정
sites/       사이트별 폴더 (site.json · extract.py · collect.py · backfill.mjs)
server/      로컬 대시보드 서버 (필드 설정 검증 · 계산 · API) + static/ 화면
config/      dashboard.json — 대시보드 필드 설정
scripts/     검증 · launchd · 인증 · 표본 도구
tests/       pytest · node 테스트, fixtures/ 는 가짜 수치 표본
docs/        설계 문서 — SPEC · PLAN · DESIGN (한국어)
```

문서에 나오는 TASKS · MEASURE · CLAUDE.md 는 비공개 작업 저장소에만 있는 작업 기록이라 이 사본에는 없다.

## 개인 데이터

실제 수치 · 원본 · DB · 토큰 · 로그 · 계정 식별자(`site_vars.json`)는 전부 저장소 밖 `~/.cache/creator-dashboard/`(권한 700)에 있다.
저장소에는 코드와 **가짜 수치 표본**만 들어가며, `scripts/check_leaks.py` 가 비밀값 · 이메일 · 실데이터 흔적을 검사한다.

대시보드 서버에는 로그인이 없다 — `127.0.0.1` 에만 묶고 Host 를 검사하지만, 같은 맥의 다른 프로세스 · 사용자는 읽을 수 있다. 혼자 쓰는 맥에서 쓴다.

## 라이선스

MIT — [LICENSE](LICENSE) 참조.
