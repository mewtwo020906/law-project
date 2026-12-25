"""Offline local search command using the same SQLite store as the web API.

Examples::

    python backend/cli.py --query "行政处理事实依据"
    python backend/cli.py --query "公司法" --case-id case_123 --db data/workbench.sqlite3

The command never invokes an external model.  It prints a stable JSON shape so
shell scripts can distinguish a reliable no-hit from a command error.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

try:
    from .storage import Storage
except ImportError:
    from storage import Storage


def run_query(query: str, *, db_path: str | Path | None = None,
              case_id: str | None = None, limit: int = 10) -> dict:
    if not isinstance(query, str) or not query.strip():
        return {"ok": False, "status": "error", "error": "query_required", "results": []}
    try:
        storage = Storage(db_path)
        result = storage.search(query.strip(), case_id=case_id, limit=limit)
        hits = []
        for item in result.get("hits", []):
            hits.append({
                "title": item.get("title", ""),
                "source": item.get("source", ""),
                "paragraph_text": item.get("text", ""),
                "location": item.get("location", ""),
                "original_url": item.get("url", ""),
            })
        return {"ok": True, "status": result.get("status", "no_hit"), "query": query.strip(), "results": hits}
    except (OSError, ValueError, TypeError) as exc:
        return {"ok": False, "status": "error", "error": str(exc), "results": []}
    finally:
        try:
            storage.close()  # type: ignore[union-attr]
        except (UnboundLocalError, AttributeError):
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", "-q", required=True, help="自然语言检索问题")
    parser.add_argument("--db", help="SQLite 数据库路径，默认使用 WORKBENCH_DB_PATH 或 data/workbench.sqlite3")
    parser.add_argument("--case-id", help="限制到当前案件，同时保留公共资料")
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args(argv)
    output = run_query(args.query, db_path=args.db, case_id=args.case_id, limit=args.limit)
    print(json.dumps(output, ensure_ascii=False))
    return 0 if output.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())

