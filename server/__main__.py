"""명령줄 진입점 — `python -m server [--port N]` (127.0.0.1 에만 묶는다)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from collector.config import Paths
from collector.registry import discover
from server.app import DEFAULT_PORT, make_server
from server.fields import DASHBOARD_PATH, load_config


def _port(text: str) -> int:
    """1~65535 사이의 포트 번호."""
    value = int(text)
    if not 1 <= value <= 65535:
        raise argparse.ArgumentTypeError("포트는 1~65535")
    return value


def main(argv: Sequence[str] | None = None) -> int:
    """서버를 띄운다. Ctrl+C 로 끝낸다.

    Args:
        argv: 인자 목록. None 이면 명령줄 인자.

    Returns:
        종료 코드.
    """
    parser = argparse.ArgumentParser(prog="python -m server", description="대시보드 로컬 서버")
    parser.add_argument("--port", type=_port, default=DEFAULT_PORT, help="기본 8765")
    args = parser.parse_args(argv)

    sites = discover()
    config = load_config(DASHBOARD_PATH, frozenset(site.id for site in sites))
    server = make_server(Paths.default(), config, sites, port=args.port)
    print(f"대시보드: http://127.0.0.1:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
