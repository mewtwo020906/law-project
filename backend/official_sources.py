"""Official historical law source adapter.

The workbench never substitutes a current statute for a requested historical
version.  Verified records can be registered from the authorized national
legal database, while an optional endpoint may be configured for a later
adapter.  Network failures are returned as explicit states.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.parse import urlsplit
import uuid
from typing import Any


OFFICIAL_SOURCE_NAME = "全国人大国家法律法规数据库"
OFFICIAL_HOSTS = {"flk.npc.gov.cn", "www.npc.gov.cn", "npc.gov.cn"}


def _id() -> str:
    return "lawver_" + uuid.uuid4().hex


def _date(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 必须是 YYYY-MM-DD")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError as exc:
        raise ValueError(f"{field} 必须是 YYYY-MM-DD") from exc


def _text(value: Any, field: str, limit: int = 200) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 不能为空")
    return value.strip()[:limit]


class OfficialSourceAdapter:
    """Query stored official versions and an optional authorized endpoint."""

    def __init__(self, storage, *, endpoint: str | None = None, timeout: float = 15.0):
        self.storage = storage
        self.endpoint = (endpoint or os.environ.get("OFFICIAL_LAW_SOURCE_ENDPOINT", "")).strip()
        self.timeout = timeout

    def status(self) -> dict[str, Any]:
        count = self.storage.db.execute("SELECT COUNT(*) FROM law_versions").fetchone()[0]
        availability = "ready" if (self.endpoint or count) else "blocked"
        return {
            "source": OFFICIAL_SOURCE_NAME,
            "configured": bool(self.endpoint or count),
            "endpoint_configured": bool(self.endpoint),
            "stored_verified_versions": int(count),
            "network_access": "authorized_endpoint_only",
            "availability": availability,
            "status": availability,
        }

    def _official_url(self, value: Any) -> str:
        url = _text(value, "source_url", 2000)
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.hostname not in OFFICIAL_HOSTS:
            raise ValueError("source_url 必须是全国人大官方 HTTPS 地址")
        return url

    def register_version(self, record: dict[str, Any]) -> dict[str, Any]:
        """Register one verified version supplied through an authorized path."""
        if not isinstance(record, dict):
            raise ValueError("法源记录必须是对象")
        if record.get("verified") is not True:
            raise ValueError("只有已由使用者核验的官方法源才能入库")
        law_name = _text(record.get("law_name"), "law_name", 300)
        article = str(record.get("article") or "").strip()[:100] or None
        version_label = _text(record.get("version_label") or "未标明版本", "version_label", 120)
        effective_from = _date(record.get("effective_from"), "effective_from")
        effective_to = record.get("effective_to")
        if effective_to:
            effective_to = _date(effective_to, "effective_to")
            if effective_to < effective_from:
                raise ValueError("effective_to 不能早于 effective_from")
        text = _text(record.get("text"), "text", 100_000)
        source_url = self._official_url(record.get("source_url"))
        source_status = _text(record.get("source_status") or "official_verified", "source_status", 50)
        content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        with self.storage._lock, self.storage.db:
            existing = self.storage.db.execute(
                "SELECT id FROM law_versions WHERE law_name=? AND article IS ? AND effective_from=? AND content_hash=?",
                (law_name, article, effective_from, content_hash),
            ).fetchone()
            if existing:
                return {"status": "duplicate", "law_version_id": existing[0], "law_name": law_name,
                        "article": article, "version_label": version_label}
            law_id = _id()
            self.storage.db.execute("""INSERT INTO law_versions
                (id,law_name,article,version_label,effective_from,effective_to,text,source_url,source_name,source_status,content_hash,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (law_id, law_name, article, version_label,
                effective_from, effective_to, text, source_url, OFFICIAL_SOURCE_NAME, source_status,
                content_hash, datetime.now(timezone.utc).isoformat(timespec="seconds")))
        return {"status": "registered", "law_version_id": law_id, "law_name": law_name,
                "article": article, "version_label": version_label, "effective_from": effective_from,
                "effective_to": effective_to, "source_url": source_url}

    def _stored_query(self, law_name: str, on_date: str, article: str | None) -> dict[str, Any]:
        params: list[Any] = [law_name]
        sql = "SELECT * FROM law_versions WHERE law_name=?"
        if article:
            sql += " AND article=?"
            params.append(article)
        rows = self.storage.db.execute(sql + " ORDER BY effective_from DESC", params).fetchall()
        if not rows:
            return {"status": "missing_law", "law_name": law_name, "requested_date": on_date,
                    "message": "未找到该法律的已核验官方版本，不能用现行法替代"}
        matches = [row for row in rows if row["effective_from"] <= on_date and
                   (not row["effective_to"] or on_date <= row["effective_to"])]
        if not matches:
            return {"status": "missing_version", "law_name": law_name, "article": article,
                    "requested_date": on_date,
                    "available_versions": [{"version_label": row["version_label"], "effective_from": row["effective_from"],
                                            "effective_to": row["effective_to"]} for row in rows],
                    "message": "已找到该法律，但缺少请求日期施行的历史版本"}
        row = matches[0]
        item = {key: row[key] for key in ("id", "law_name", "article", "version_label", "effective_from",
                                           "effective_to", "text", "source_url", "source_name", "source_status", "content_hash")}
        item["enforcement_date"] = item["effective_from"]
        item["status"] = "matched"
        item["requested_date"] = on_date
        return item

    def _remote_query(self, law_name: str, on_date: str, article: str | None) -> dict[str, Any]:
        if not self.endpoint:
            return {"status": "not_configured", "law_name": law_name, "requested_date": on_date,
                    "message": "官方数据库授权接口尚未配置，本机没有可核验的历史版本"}
        query = urlencode({"law_name": law_name, "on_date": on_date, **({"article": article} if article else {})})
        separator = "&" if "?" in self.endpoint else "?"
        request = Request(self.endpoint + separator + query, headers={"Accept": "application/json"})
        try:
            with urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except Exception:
            return {"status": "unavailable", "law_name": law_name, "requested_date": on_date,
                    "message": "官方数据库当前不可访问，未使用替代版本"}
        if not isinstance(payload, dict):
            return {"status": "unavailable", "law_name": law_name, "requested_date": on_date,
                    "message": "官方数据库返回格式无法识别"}
        records = payload.get("versions")
        if isinstance(records, list):
            for record in records:
                if isinstance(record, dict):
                    try:
                        self.register_version({**record, "law_name": record.get("law_name", law_name),
                                              "article": record.get("article", article), "verified": True})
                    except ValueError:
                        continue
            return self._stored_query(law_name, on_date, article)
        return {"status": "unavailable", "law_name": law_name, "requested_date": on_date,
                "message": "官方数据库没有返回可核验版本"}

    def query(self, law_name: str, on_date: str, article: str | None = None) -> dict[str, Any]:
        law_name = _text(law_name, "law_name", 300)
        on_date = _date(on_date, "on_date")
        article = str(article).strip()[:100] if article else None
        with self.storage._lock:
            result = self._stored_query(law_name, on_date, article)
        if result["status"] not in {"missing_law", "missing_version"}:
            return result
        if self.endpoint:
            return self._remote_query(law_name, on_date, article)
        # An empty local cache means that this installation has no authorized
        # official source.  Surface that explicitly so callers never mistake a
        # missing local row for a complete historical-law lookup.
        if self.status()["stored_verified_versions"] == 0:
            return {
                "status": "blocked",
                "law_name": law_name,
                "requested_date": on_date,
                "article": article,
                "reason": "not_configured",
                "message": "官方数据库授权接口尚未配置，不能确认历史施行版本",
            }
        return result
