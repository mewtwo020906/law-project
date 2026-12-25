"""Restricted scholar-literature storage and retrieval.

Scholar mode keeps a separate catalog from case documents.  A search must name
the scholar and can optionally name an explicit set of books.  Nothing in this
module stores case facts or silently expands the selected literature scope.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import io
import json
import re
import sqlite3
import uuid
from typing import Any

try:
    from .storage import extract_bytes
except ImportError:
    from storage import extract_bytes


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def _text(value: Any, limit: int) -> str:
    value = "" if value is None else str(value).strip()
    return value[:limit]


def _terms(query: str) -> list[str]:
    query = re.sub(r"[《》“”‘’\"'，。！？；：、,.!?;:()（）\[\]{}]", " ", query.lower())
    words = re.findall(r"[a-z0-9][a-z0-9_-]{1,}|[\u3400-\u9fff]{2,}", query)
    terms: list[str] = []
    for word in words:
        if re.fullmatch(r"[\u3400-\u9fff]+", word) and len(word) > 2:
            terms.extend(word[i:i + 2] for i in range(len(word) - 1))
        terms.append(word)
    return list(dict.fromkeys(terms))[:80]


class ScholarMode:
    def __init__(self, storage):
        self.storage = storage
        self.db = storage.db
        self._lock = storage._lock
        self._schema()

    def _schema(self) -> None:
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS scholar_books (
          id TEXT PRIMARY KEY, scholar TEXT NOT NULL, title TEXT NOT NULL,
          edition TEXT, version TEXT, source TEXT, filename TEXT NOT NULL,
          content_hash TEXT NOT NULL, imported_at TEXT NOT NULL,
          UNIQUE(scholar,title,edition,version,content_hash)
        );
        CREATE TABLE IF NOT EXISTS scholar_passages (
          id TEXT PRIMARY KEY, book_id TEXT NOT NULL REFERENCES scholar_books(id) ON DELETE CASCADE,
          page INTEGER, ordinal INTEGER NOT NULL, text TEXT NOT NULL,
          content_kind TEXT NOT NULL DEFAULT '原话', verification TEXT NOT NULL DEFAULT '待核实'
        );
        CREATE INDEX IF NOT EXISTS scholar_books_name_idx ON scholar_books(scholar,title);
        CREATE INDEX IF NOT EXISTS scholar_passages_text_idx ON scholar_passages(text);
        """)
        self.db.commit()

    def list_scholars(self) -> list[str]:
        with self._lock:
            return [row[0] for row in self.db.execute("SELECT DISTINCT scholar FROM scholar_books ORDER BY scholar").fetchall()]

    def list_books(self, scholar: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if scholar:
                rows = self.db.execute("SELECT id,scholar,title,edition,version,source,filename,imported_at FROM scholar_books WHERE scholar=? ORDER BY title,edition,version", (scholar,)).fetchall()
            else:
                rows = self.db.execute("SELECT id,scholar,title,edition,version,source,filename,imported_at FROM scholar_books ORDER BY scholar,title,edition,version").fetchall()
            return [dict(row) for row in rows]

    def import_book(self, *, scholar: str, title: str, edition: str = "", version: str = "",
                    source: str = "", filename: str = "scholar.txt", content: str | None = None,
                    content_base64: str | None = None, content_kind: str = "原话") -> dict[str, Any]:
        scholar, title = _text(scholar, 120), _text(title, 300)
        if not scholar or not title:
            raise ValueError("scholar 和 title 必填")
        filename = _text(filename, 240) or "scholar.txt"
        if content_base64 is not None:
            try:
                raw = base64.b64decode(content_base64, validate=True)
            except Exception as exc:
                raise ValueError("content_base64 无效") from exc
        elif isinstance(content, str):
            raw = content.encode("utf-8")
        else:
            raise ValueError("需要 content 或 content_base64")
        parsed, body, file_format = extract_bytes(filename, raw)
        body = body.strip()
        if not body:
            raise ValueError("著作正文为空")
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        kind = _text(content_kind, 20) or "原话"
        if kind not in {"原话", "转述", "本案推演"}:
            raise ValueError("content_kind 只能是原话、转述或本案推演")
        with self._lock:
            duplicate = self.db.execute("SELECT id FROM scholar_books WHERE scholar=? AND title=? AND edition=? AND version=? AND content_hash=?", (scholar, title, _text(edition, 120), _text(version, 120), digest)).fetchone()
            if duplicate:
                return {"status": "duplicate", "book_id": duplicate[0], "scholar": scholar, "title": title}
            book_id = _id("book")
            edition, version, source = _text(edition, 120), _text(version, 120), _text(source, 1000)
            self.db.execute("INSERT INTO scholar_books(id,scholar,title,edition,version,source,filename,content_hash,imported_at) VALUES(?,?,?,?,?,?,?,?,?)", (book_id, scholar, title, edition, version, source, filename, digest, _now()))
            pages: list[str] = []
            if parsed.get("_pages"):
                try:
                    pages = [str(page or "") for page in json.loads(parsed["_pages"])]
                except (TypeError, ValueError, json.JSONDecodeError):
                    pages = []
            ordinal = 0
            chunks = [(page_number, page) for page_number, page in enumerate(pages, 1)] if pages else [(None, body)]
            for page_number, page_text in chunks:
                for part in re.split(r"\n\s*\n+", page_text):
                    paragraph = re.sub(r"\s+", " ", part).strip()
                    if not paragraph:
                        continue
                    ordinal += 1
                    self.db.execute("INSERT INTO scholar_passages(id,book_id,page,ordinal,text,content_kind,verification) VALUES(?,?,?,?,?,?,?)", (_id("spass"), book_id, page_number, ordinal, paragraph, kind, "待核实：请回读同版原文"))
            self.db.commit()
        return {"status": "imported", "book_id": book_id, "scholar": scholar, "title": title, "edition": edition, "version": version, "format": file_format, "passage_count": ordinal}

    def search(self, *, scholar: str, query: str, book_ids: list[str] | None = None,
               content_kind: str | None = None, limit: int = 10) -> dict[str, Any]:
        scholar, query = _text(scholar, 120), _text(query, 1000)
        if not scholar or not query:
            raise ValueError("scholar 和 query 必填")
        terms = _terms(query)
        if not terms:
            return {"status": "no_direct_basis", "scholar": scholar, "query": query, "hits": [], "reason": "问题没有可检索词"}
        selected = [str(value) for value in (book_ids or []) if str(value).strip()]
        if not selected:
            return {"status": "needs_identity", "scholar": scholar, "query": query, "hits": [], "reason": "限定学者模式必须明确选择著作"}
        if content_kind and content_kind not in {"原话", "转述", "本案推演"}:
            raise ValueError("content_kind 无效")
        with self._lock:
            books = self.db.execute("SELECT * FROM scholar_books WHERE scholar=?", (scholar,)).fetchall()
            if selected:
                books = [book for book in books if book["id"] in selected]
            if not books:
                return {"status": "needs_identity", "scholar": scholar, "query": query, "hits": [], "reason": "没有找到该学者或选定著作"}
            placeholders = ",".join("?" for _ in books)
            args: list[Any] = [book["id"] for book in books]
            sql = f"SELECT p.*,b.scholar,b.title,b.edition,b.version,b.source FROM scholar_passages p JOIN scholar_books b ON b.id=p.book_id WHERE p.book_id IN ({placeholders})"
            if content_kind:
                sql += " AND p.content_kind=?"
                args.append(content_kind)
            rows = self.db.execute(sql, args).fetchall()
        hits = []
        for row in rows:
            lowered = row["text"].lower()
            matched = [term for term in terms if term in lowered]
            if not matched:
                continue
            hits.append({"passage_id": row["id"], "book_id": row["book_id"], "scholar": row["scholar"], "title": row["title"], "edition": row["edition"], "version": row["version"], "source": row["source"], "text": row["text"], "content_kind": row["content_kind"], "verification": row["verification"], "location": f"第{row['page']}页，第{row['ordinal']}段" if row["page"] else f"第{row['ordinal']}段", "score": len(matched) + (4 if query.lower() in lowered else 0)})
        hits.sort(key=lambda item: (-item["score"], item["title"], item["location"]))
        hits = hits[:max(1, min(int(limit), 50))]
        return {"status": "matched" if hits else "no_direct_basis", "scholar": scholar, "query": query, "book_ids": selected, "hits": hits, "reason": "" if hits else "选定著作中没有直接依据"}
