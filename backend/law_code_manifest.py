"""Read-only manifest for an optional legal-code directory."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Any


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _modified_at(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).replace(microsecond=0).isoformat()


def build_law_code_manifest(root: str | Path | None = None) -> dict[str, Any]:
    """Describe an optional law-code directory without writing to it.

    The directory is opt-in through ``LAW_CODE_DIR``. Symlinks are ignored so a
    manifest cannot silently walk outside the configured directory.
    """
    configured = str(root).strip() if root is not None else os.environ.get("LAW_CODE_DIR", "").strip()
    base = Path(configured).expanduser() if configured else None
    result: dict[str, Any] = {
        "read_only": True,
        "source": "LAW_CODE_DIR",
        "root": None,
        "files": [],
        "total_files": 0,
        "digest_algorithm": "sha256",
        "errors": [],
    }
    if base is None:
        result["status"] = "not_configured"
        result["digest"] = None
        return result
    try:
        result["root"] = str(base.resolve())
        if not base.exists():
            result["status"] = "missing"
            result["digest"] = None
            return result
        if not base.is_dir():
            result["status"] = "invalid"
            result["digest"] = None
            return result
        base = base.resolve()
    except (OSError, RuntimeError):
        result["status"] = "unavailable"
        result["digest"] = None
        return result

    records: list[dict[str, Any]] = []
    skipped = 0
    try:
        candidates = sorted(base.rglob("*"), key=lambda item: item.as_posix())
    except OSError:
        candidates = []
    for path in candidates:
        try:
            if path.is_symlink() or not path.is_file():
                continue
            stat = path.stat()
            records.append({
                "path": path.relative_to(base).as_posix(),
                "size": stat.st_size,
                "modified_at": _modified_at(stat.st_mtime),
                "sha256": _file_digest(path),
            })
        except (OSError, ValueError):
            skipped += 1
            continue
    if skipped:
        result["status"] = "partial"
        result["errors"] = [f"skipped_files={skipped}"]
    else:
        result["status"] = "ready"
    result["files"] = records
    result["total_files"] = len(records)
    result["digest"] = hashlib.sha256(
        json.dumps(records, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return result


__all__ = ["build_law_code_manifest"]
