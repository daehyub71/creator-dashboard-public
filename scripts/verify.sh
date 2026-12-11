#!/usr/bin/env bash
# 검증 스크립트: ruff → mypy → pytest → node --test → 사이트 설정 검사 → 실데이터 흔적 검사.
# 단계마다 PASS/FAIL/SKIP 한 줄만 출력하고, 전체 출력은 로그 파일에 남긴다.
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1

# 실행 파일 폴더 — 기본은 저장소의 venv. 공개 사본 검증(export_public.py)은 저장소 venv 를 가리킨다.
VENV_DIR="${VERIFY_VENV:-$ROOT/venv}"
LOG_DIR="$HOME/.cache/creator-dashboard/verify"
mkdir -p "$LOG_DIR"

FAILED=()

# run_step <단계> <명령...> : 성공하면 PASS, 실패하면 FAIL 을 찍는다.
run_step() {
    local name="$1"
    shift
    if "$@" >"$LOG_DIR/$name.log" 2>&1; then
        echo "PASS $name"
    else
        echo "FAIL $name"
        FAILED+=("$name")
    fi
}

# 1. 린트
run_step ruff "$VENV_DIR/bin/ruff" check .

# 2. 타입 체크 (존재하는 디렉토리만)
MYPY_TARGETS=()
for dir in collector scripts tests server; do
    [ -d "$dir" ] && MYPY_TARGETS+=("$dir")
done
if [ "${#MYPY_TARGETS[@]}" -eq 0 ]; then
    echo "SKIP mypy"
else
    run_step mypy "$VENV_DIR/bin/mypy" "${MYPY_TARGETS[@]}"
fi

# 3. 테스트
run_step pytest "$VENV_DIR/bin/pytest" -q

# 4. JS 테스트 (tests/js/*.test.mjs 가 있을 때만)
JS_TESTS=()
for file in tests/js/*.test.mjs; do
    [ -f "$file" ] && JS_TESTS+=("$file")
done
if [ "${#JS_TESTS[@]}" -eq 0 ]; then
    echo "SKIP node"
else
    run_step node node --test "${JS_TESTS[@]}"
fi

# 5. 사이트 설정 검사
run_step check_sites "$VENV_DIR/bin/python" scripts/check_sites.py

# 6. 실데이터 흔적 검사
run_step check_leaks "$VENV_DIR/bin/python" scripts/check_leaks.py

if [ "${#FAILED[@]}" -eq 0 ]; then
    echo "ALL PASS"
    exit 0
fi
echo "FAILED: ${FAILED[*]}"
exit 1
