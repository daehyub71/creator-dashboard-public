#!/usr/bin/env bash
# launchd 설치 스크립트: 수집(10:30) 예약과 대시보드 서버 상주를 관리한다.
# 사용법: scripts/install_launchd.sh [--dry-run] install | uninstall | status
#                                    | install-server | uninstall-server | status-server
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COLLECT_LABEL="local.creator-dashboard.collect"
SERVER_LABEL="local.creator-dashboard.server"
PLIST_DIR="$HOME/Library/LaunchAgents"
LOG_DIR="$HOME/.cache/creator-dashboard/logs"
PY="$ROOT/venv/bin/python"
GEN="$ROOT/scripts/launchd.py"
DOMAIN="gui/$(id -u)"
DRY_RUN=0
COMMAND=""

# 인자 해석: --dry-run 은 명령 앞뒤 어디에 와도 된다.
for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        install | uninstall | status | install-server | uninstall-server | status-server) COMMAND="$arg" ;;
        *)
            echo "알 수 없는 인자: $arg" >&2
            exit 2
            ;;
    esac
done

if [ -z "$COMMAND" ]; then
    echo "사용법: $0 [--dry-run] install | uninstall | status | install-server | uninstall-server | status-server" >&2
    exit 2
fi

# run <명령...> : 드라이런이면 출력만, 아니면 실행한다.
run() {
    if [ "$DRY_RUN" -eq 1 ]; then
        echo "[dry-run] $*"
    else
        "$@"
    fi
}

# bootout <라벨> : 등록돼 있지 않으면 실패하므로 오류를 무시한다.
bootout_ignore() {
    local label="$1"
    if [ "$DRY_RUN" -eq 1 ]; then
        echo "[dry-run] launchctl bootout $DOMAIN/$label (오류 무시)"
    else
        launchctl bootout "$DOMAIN/$label" 2>/dev/null || true
        # bootout 은 끝나기 전에 돌아올 수 있다 — 바로 bootstrap 하면 실패한다(12-10 실제 발생).
        # 내려간 것이 확인될 때까지 최대 5초 기다린다.
        local i=0
        while launchctl print "$DOMAIN/$label" >/dev/null 2>&1 && [ "$i" -lt 25 ]; do
            sleep 0.2
            i=$((i + 1))
        done
    fi
}

# install_job <라벨> <plist 생성 모드(write | write-server)>
install_job() {
    local label="$1" mode="$2" plist="$PLIST_DIR/$1.plist"
    if [ ! -x "$PY" ]; then
        echo "venv 파이썬이 없다: $PY" >&2
        exit 1
    fi
    run mkdir -p -m 700 "$LOG_DIR"
    run mkdir -p "$PLIST_DIR"
    run "$PY" "$GEN" "$mode" "$plist"
    bootout_ignore "$label"
    run launchctl bootstrap "$DOMAIN" "$plist"
}

# uninstall_job <라벨>
uninstall_job() {
    local label="$1"
    bootout_ignore "$label"
    run rm -f "$PLIST_DIR/$label.plist"
}

# status_job <라벨>
status_job() {
    local label="$1" out
    if ! out="$(launchctl print "$DOMAIN/$label" 2>/dev/null)"; then
        echo "not loaded: $label"
        return 0
    fi
    echo "label: $label"
    # 요약에 필요한 줄만 고른다. 일치하는 줄이 없어도 실패로 보지 않는다.
    printf '%s\n' "$out" | grep -E '^[[:space:]]*(state|pid|last exit code|path|runs) =' || true
}

case "$COMMAND" in
    install) install_job "$COLLECT_LABEL" write ;;
    uninstall) uninstall_job "$COLLECT_LABEL" ;;
    status) status_job "$COLLECT_LABEL" ;;
    install-server) install_job "$SERVER_LABEL" write-server ;;
    uninstall-server) uninstall_job "$SERVER_LABEL" ;;
    status-server) status_job "$SERVER_LABEL" ;;
esac
