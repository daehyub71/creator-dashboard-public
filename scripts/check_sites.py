"""사이트 설정(`sites/*/site.json`) 검사 스크립트.

검사는 `collector.registry.parse_site` 로 한다 — 실행 코드와 같은 규칙을 쓴다.
`sites/` 가 없거나 비어 있으면 사이트 0개로 통과한다.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from collector.registry import SiteConfigError, parse_site  # noqa: E402


def check_site(path: Path) -> list[str]:
    """하나의 `site.json` 을 검사해 문제 목록을 돌려준다.

    Args:
        path: 검사할 `site.json` 경로. 상위 폴더 이름이 사이트 id 여야 한다.

    Returns:
        문제 목록. 문제가 없으면 빈 목록.
    """
    try:
        parse_site(path)
    except SiteConfigError as exc:
        return list(exc.problems)
    return []


def main() -> int:
    """`sites/*/site.json` 을 전부 검사한다.

    Returns:
        모두 통과하면 0, 실패가 있으면 1.
    """
    sites_dir = ROOT / "sites"
    paths = sorted(sites_dir.glob("*/site.json")) if sites_dir.is_dir() else []
    if not paths:
        print("사이트 0개 — 통과")
        return 0

    failed = 0
    for path in paths:
        rel = path.relative_to(ROOT).as_posix()
        errors = check_site(path)
        if errors:
            failed += 1
            for error in errors:
                print(f"{rel}: {error}")
        else:
            print(f"{rel}: OK")
    print(f"사이트 {len(paths)}개 검사, 실패 {failed}개")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
