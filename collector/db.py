"""지표 SQLite 저장소 — 실행 기록 · 사이트 결과 · 긴 형식 지표 (PLAN P3 · P4).

파일은 저장소 밖 `Paths.db` 에 둔다. 날짜 · 시각은 ISO 문자열로 저장한다.
`dims` 는 키 정렬 · 공백 없는 JSON 으로 저장해, 같은 차원은 항상 같은 문자열이 되게 한다.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any

from collector.rawstore import PRIVATE_DIR_MODE, ensure_private_dir
from collector.types import Metric, SiteResult, SiteStatus

PRIVATE_FILE_MODE = 0o600

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    started_at TEXT,
    finished_at TEXT,
    trigger TEXT,
    status TEXT
);
CREATE TABLE IF NOT EXISTS site_runs (
    run_id INTEGER,
    site TEXT,
    status TEXT,
    started_at TEXT,
    finished_at TEXT,
    pages_ok INTEGER,
    pages_total INTEGER,
    message TEXT
);
CREATE TABLE IF NOT EXISTS metrics (
    obs_date TEXT,
    ref_date TEXT,
    site TEXT,
    key TEXT,
    dims TEXT,
    value_num REAL,
    value_text TEXT,
    extractor_version INTEGER,
    run_id INTEGER,
    PRIMARY KEY (obs_date, ref_date, site, key, dims)
);
"""

UPSERT_METRIC_SQL = """
INSERT INTO metrics (
    obs_date, ref_date, site, key, dims, value_num, value_text, extractor_version, run_id
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT (obs_date, ref_date, site, key, dims) DO UPDATE SET
    value_num = excluded.value_num,
    value_text = excluded.value_text,
    extractor_version = excluded.extractor_version,
    run_id = excluded.run_id
"""

LATEST_SITE_RUNS_SQL = """
SELECT site, status, started_at, finished_at, pages_ok, pages_total, message
FROM (
    SELECT site_runs.*,
           ROW_NUMBER() OVER (PARTITION BY site ORDER BY started_at DESC, rowid DESC) AS rn
    FROM site_runs
)
WHERE rn = 1
ORDER BY site
"""


def connect(path: Path) -> sqlite3.Connection:
    """지표 DB 를 열고 스키마를 만든다. 상위 폴더가 없으면 0o700 으로 만든다.

    Args:
        path: SQLite 파일 경로.

    Returns:
        열린 연결.
    """
    ensure_private_dir(path.parent)
    os.chmod(path.parent, PRIVATE_DIR_MODE)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    for sibling in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
        if sibling.exists():
            os.chmod(sibling, PRIVATE_FILE_MODE)
    return conn


def _dims_json(dims: dict[str, str]) -> str:
    """차원을 정렬된 · 공백 없는 JSON 문자열로 바꾼다. 빈 차원은 `{}`."""
    return json.dumps(dims, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def start_run(conn: sqlite3.Connection, started_at: datetime, trigger: str) -> int:
    """실행 한 번을 `running` 상태로 기록하고 run_id 를 돌려준다."""
    cursor = conn.execute(
        "INSERT INTO runs (started_at, finished_at, trigger, status) "
        "VALUES (?, NULL, ?, 'running')",
        (started_at.isoformat(), trigger),
    )
    conn.commit()
    if cursor.lastrowid is None:
        raise RuntimeError("runs 행 id 를 얻지 못함")
    return int(cursor.lastrowid)


def finish_run(conn: sqlite3.Connection, run_id: int, finished_at: datetime, status: str) -> None:
    """실행을 끝내고 종료 시각과 상태를 적는다.

    Raises:
        ValueError: run_id 가 없을 때.
    """
    cursor = conn.execute(
        "UPDATE runs SET finished_at = ?, status = ? WHERE id = ?",
        (finished_at.isoformat(), status, run_id),
    )
    conn.commit()
    if cursor.rowcount == 0:
        raise ValueError(f"실행 기록 없음: {run_id}")


def record_site(conn: sqlite3.Connection, run_id: int, result: SiteResult) -> None:
    """사이트 하나의 실행 결과를 `site_runs` 에 한 줄 적는다."""
    conn.execute(
        "INSERT INTO site_runs (run_id, site, status, started_at, finished_at, "
        "pages_ok, pages_total, message) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            run_id,
            result.site,
            SiteStatus(result.status).value,
            result.started_at.isoformat(),
            result.finished_at.isoformat(),
            result.pages_ok,
            result.pages_total,
            result.message,
        ),
    )
    conn.commit()


def heal_layout_changed(
    conn: sqlite3.Connection, site: str, day: date, status: str, message: str
) -> bool:
    """관측일(실행 시작 날짜)의 가장 최근 site_runs 행이 layout_changed 면 상태와 메시지를 고친다.

    Args:
        conn: 지표 DB 연결.
        site: 사이트 id.
        day: 관측일.
        status: 새 상태(매니페스트 상태 ok · partial).
        message: 새 메시지.

    Returns:
        고쳤으면 True. 행이 없거나 가장 최근 행이 layout_changed 가 아니면 False.
    """
    row = conn.execute(
        "SELECT rowid, status FROM site_runs WHERE site = ? AND substr(started_at, 1, 10) = ? "
        "ORDER BY started_at DESC, rowid DESC LIMIT 1",
        (site, day.isoformat()),
    ).fetchone()
    if row is None or row[1] != SiteStatus.LAYOUT_CHANGED.value:
        return False
    conn.execute(
        "UPDATE site_runs SET status = ?, message = ? WHERE rowid = ?", (status, message, row[0])
    )
    conn.commit()
    return True


def _metric_rows(
    metrics: Iterable[Metric], extractor_version: int, run_id: int | None
) -> list[tuple[Any, ...]]:
    """지표를 INSERT 행으로 바꾼다. 값 모양이 틀리면 아무것도 쓰기 전에 ValueError.

    Raises:
        ValueError: 값이 둘 다 있거나 둘 다 없을 때.
    """
    rows: list[tuple[Any, ...]] = []
    for metric in metrics:
        if (metric.value_num is None) == (metric.value_text is None):
            raise ValueError(f"value_num 과 value_text 중 하나만 채워야 함: {metric.key}")
        rows.append(
            (
                metric.obs_date.isoformat(),
                metric.ref_date,
                metric.site,
                metric.key,
                _dims_json(metric.dims),
                metric.value_num,
                metric.value_text,
                extractor_version,
                run_id,
            )
        )
    return rows


def put_metrics(
    conn: sqlite3.Connection,
    metrics: Iterable[Metric],
    extractor_version: int,
    run_id: int | None = None,
) -> int:
    """지표를 업서트한다. 기본 키가 같으면 값을 덮어쓴다.

    Args:
        conn: 연결.
        metrics: 지표 목록.
        extractor_version: 추출기 버전.
        run_id: 실행 id. 없으면 NULL.

    Returns:
        쓴 행 수.

    Raises:
        ValueError: 값이 둘 다 있거나 둘 다 없을 때. 이 경우 아무것도 쓰지 않는다.
    """
    rows = _metric_rows(metrics, extractor_version, run_id)
    if not rows:
        return 0
    conn.executemany(UPSERT_METRIC_SQL, rows)
    conn.commit()
    return len(rows)


def replace_metrics(
    conn: sqlite3.Connection,
    site: str,
    day: date,
    metrics: Iterable[Metric],
    extractor_version: int,
    run_id: int | None = None,
) -> int:
    """사이트의 하루치 지표를 한 트랜잭션으로 갈아 끼운다.

    기존 행 삭제와 새 행 삽입이 함께 커밋되거나 함께 롤백된다. 삽입 도중 실패하면
    그 날의 기존 지표는 그대로 남는다.

    Args:
        conn: 연결.
        site: 사이트 id. 지표의 site 가 모두 같아야 한다.
        day: 관측일. 지표의 obs_date 가 모두 같아야 한다.
        metrics: 새 지표 목록.
        extractor_version: 추출기 버전.
        run_id: 실행 id. 없으면 NULL.

    Returns:
        새로 쓴 행 수.

    Raises:
        ValueError: 다른 사이트 · 다른 날짜 지표가 섞였거나 값 모양이 틀릴 때.
            이 경우 기존 행은 건드리지 않는다.
        sqlite3.Error: 저장 중 실패. 기존 행은 롤백으로 그대로 남는다.
    """
    batch = list(metrics)
    if any(metric.site != site or metric.obs_date != day for metric in batch):
        raise ValueError("다른 사이트 또는 다른 날짜의 지표가 섞여 있음")
    rows = _metric_rows(batch, extractor_version, run_id)
    try:
        conn.execute(
            "DELETE FROM metrics WHERE site = ? AND obs_date = ?",
            (site, day.isoformat()),
        )
        if rows:
            conn.executemany(UPSERT_METRIC_SQL, rows)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return len(rows)


def delete_metrics(conn: sqlite3.Connection, site: str, obs_from: date, obs_to: date) -> int:
    """사이트의 관측일 범위(양끝 포함) 지표를 지운다.

    Returns:
        지운 행 수.

    Raises:
        ValueError: obs_from 이 obs_to 보다 뒤일 때.
    """
    if obs_from > obs_to:
        raise ValueError("obs_from 이 obs_to 보다 뒤임")
    cursor = conn.execute(
        "DELETE FROM metrics WHERE site = ? AND obs_date >= ? AND obs_date <= ?",
        (site, obs_from.isoformat(), obs_to.isoformat()),
    )
    conn.commit()
    return cursor.rowcount


def query_metrics(
    conn: sqlite3.Connection,
    keys: Sequence[str],
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[Metric]:
    """키 목록과 관측일 범위(양끝 포함)로 지표를 고른다. key · obs_date · ref_date · dims 순서.

    Args:
        conn: 연결.
        keys: 고를 지표 키 목록. 비어 있으면 빈 목록.
        date_from: 관측일 시작(포함) 또는 None.
        date_to: 관측일 끝(포함) 또는 None.

    Returns:
        지표 목록.
    """
    if not keys:
        return []
    clauses = [f"key IN ({', '.join('?' * len(keys))})"]
    params: list[Any] = list(keys)
    if date_from is not None:
        clauses.append("obs_date >= ?")
        params.append(date_from.isoformat())
    if date_to is not None:
        clauses.append("obs_date <= ?")
        params.append(date_to.isoformat())
    sql = (
        "SELECT obs_date, ref_date, site, key, dims, value_num, value_text FROM metrics "
        f"WHERE {' AND '.join(clauses)} ORDER BY key, obs_date, ref_date, dims"
    )
    return [
        Metric(
            obs_date=date.fromisoformat(row[0]),
            ref_date=row[1],
            site=row[2],
            key=row[3],
            dims=json.loads(row[4]),
            value_num=row[5],
            value_text=row[6],
        )
        for row in conn.execute(sql, params).fetchall()
    ]


def latest_site_runs(conn: sqlite3.Connection) -> list[SiteResult]:
    """사이트마다 가장 최근 결과 한 줄씩을 사이트 id 순으로 돌려준다."""
    return [
        SiteResult(
            site=row[0],
            status=SiteStatus(row[1]),
            started_at=datetime.fromisoformat(row[2]),
            finished_at=datetime.fromisoformat(row[3]),
            pages_ok=row[4],
            pages_total=row[5],
            message=row[6],
        )
        for row in conn.execute(LATEST_SITE_RUNS_SQL).fetchall()
    ]
