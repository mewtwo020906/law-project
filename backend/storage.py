"""SQLite-backed document, case, search and task storage for the local workbench.

The module deliberately keeps the storage format boring and inspectable.  Private
documents are scoped by ``case_id`` and are never returned for another case.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import uuid
from typing import Any


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def _clean(value: Any, limit: int = 500) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text[:limit] if text else None


def _synchronised(method):
    """Serialize use of the single SQLite connection across HTTP threads."""
    def wrapped(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    wrapped.__name__ = method.__name__
    wrapped.__doc__ = method.__doc__
    return wrapped


def _plain_metadata(text: str, filename: str) -> tuple[dict[str, str], str]:
    """Read the historical ``标题：/类别：/来源：.../正文：`` format."""
    fields = {
        "标题": "title", "类别": "category", "来源": "source", "原链接": "url",
        "发布日期": "published_at", "施行日期": "effective_date",
    }
    metadata: dict[str, str] = {}
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    body_start = None
    for index, line in enumerate(lines[:30]):
        match = re.match(r"^\s*(标题|类别|来源|原链接|发布日期|施行日期)\s*[：:]\s*(.*)$", line)
        if match:
            metadata[fields[match.group(1)]] = match.group(2).strip()
        if re.match(r"^\s*正文\s*[：:]", line):
            value = re.split(r"[：:]", line, maxsplit=1)[1].strip()
            if value:
                lines[index] = value
            else:
                lines[index] = ""
            body_start = index
            break
    if body_start is not None:
        body = "\n".join(lines[body_start:]).strip()
    else:
        body = text.strip()
    metadata.setdefault("title", Path(filename).stem or "未命名资料")
    metadata.setdefault("category", "其他")
    metadata.setdefault("source", filename)
    return metadata, body


def extract_bytes(filename: str, raw: bytes) -> tuple[dict[str, str], str, str]:
    suffix = Path(filename).suffix.lower()
    if suffix in {".txt", ".md", ".markdown", ""}:
        text = raw.decode("utf-8-sig", errors="replace")
        metadata, body = _plain_metadata(text, filename)
        return metadata, body, suffix.lstrip(".") or "txt"
    if suffix == ".docx":
        try:
            from docx import Document  # type: ignore
        except ImportError as exc:
            raise ValueError("当前 Python 未安装 DOCX 解析依赖") from exc
        document = Document(__import__("io").BytesIO(raw))
        paragraphs = [p.text.strip() for p in document.paragraphs if p.text.strip()]
        metadata, body = _plain_metadata("\n".join(paragraphs), filename)
        return metadata, body, "docx"
    if suffix == ".pdf":
        text = ""
        pages: list[str] = []
        try:
            import fitz  # type: ignore
            pdf = fitz.open(stream=raw, filetype="pdf")
            pages = [page.get_text("text") for page in pdf]
            text = "\n\n".join(pages)
        except Exception:
            try:
                from pypdf import PdfReader  # type: ignore
                pages = [(page.extract_text() or "") for page in PdfReader(__import__("io").BytesIO(raw)).pages]
                text = "\n\n".join(pages)
            except Exception as exc:
                raise ValueError("PDF 没有可读取的文字层，暂不支持 OCR 导入") from exc
        metadata, body = _plain_metadata(text, filename)
        metadata["_pages"] = json.dumps(pages, ensure_ascii=False)
        return metadata, body, "pdf"
    raise ValueError(f"不支持的文件格式：{suffix or '未知'}，支持 PDF、DOCX、TXT、MD")


def _terms(query: str) -> list[str]:
    query = re.sub(r"[《》“”‘’\"'，。！？；：、,.!?;:()（）\[\]{}]", " ", query.lower())
    words = re.findall(r"[a-z0-9][a-z0-9_-]{1,}|[\u3400-\u9fff]{2,}", query)
    result: list[str] = []
    for word in words:
        if re.fullmatch(r"[\u3400-\u9fff]+", word) and len(word) > 2:
            result.extend(word[i:i + 2] for i in range(len(word) - 1))
        result.append(word)
    return list(dict.fromkeys(result))[:80]


class Storage:
    def __init__(self, path: str | Path | None = None):
        configured = path or os.environ.get("WORKBENCH_DB_PATH")
        self.path = Path(configured) if configured else Path(__file__).resolve().parents[1] / "data" / "workbench.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self._schema()

    def _schema(self) -> None:
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS cases (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS documents (
          id TEXT PRIMARY KEY, case_id TEXT REFERENCES cases(id), visibility TEXT NOT NULL,
          title TEXT NOT NULL, category TEXT, source TEXT, url TEXT, published_at TEXT,
          effective_date TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS document_versions (
          id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id), version_no INTEGER NOT NULL,
          content_hash TEXT NOT NULL, filename TEXT NOT NULL, file_format TEXT NOT NULL,
          content TEXT NOT NULL, imported_at TEXT NOT NULL, UNIQUE(document_id, version_no),
          UNIQUE(document_id, content_hash)
        );
        CREATE TABLE IF NOT EXISTS passages (
          id TEXT PRIMARY KEY, version_id TEXT NOT NULL REFERENCES document_versions(id),
          ordinal INTEGER NOT NULL, page INTEGER, heading TEXT, text TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS passages_text_idx ON passages(text);
        CREATE INDEX IF NOT EXISTS documents_case_idx ON documents(case_id, visibility);
        CREATE TABLE IF NOT EXISTS tasks (
          id TEXT PRIMARY KEY, case_id TEXT REFERENCES cases(id), question TEXT NOT NULL,
          status TEXT NOT NULL, external_allowed INTEGER NOT NULL DEFAULT 0,
          external_confirmed INTEGER NOT NULL DEFAULT 0, answer TEXT, steps_json TEXT NOT NULL,
          citations_json TEXT NOT NULL, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cards (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, content TEXT NOT NULL, source TEXT,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        """)
        # Cards were intentionally kept backwards compatible with the first
        # milestone.  These columns describe reusable method metadata only.
        existing_columns = {row[1] for row in self.db.execute("PRAGMA table_info(cards)").fetchall()}
        additions = {
            "applicable_document": "TEXT",
            "issues": "TEXT NOT NULL DEFAULT '[]'",
            "steps_json": "TEXT NOT NULL DEFAULT '[]'",
            "forbidden_json": "TEXT NOT NULL DEFAULT '[]'",
            "confirmed": "INTEGER NOT NULL DEFAULT 0",
        }
        for name, definition in additions.items():
            if name not in existing_columns:
                self.db.execute(f"ALTER TABLE cards ADD COLUMN {name} {definition}")
        self.db.commit()

    @_synchronised
    def close(self) -> None:
        self.db.close()

    @_synchronised
    def list_cases(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT id,name,created_at FROM cases ORDER BY created_at").fetchall()
        return [dict(row) for row in rows]

    @_synchronised
    def create_case(self, name: str, case_id: str | None = None) -> dict[str, Any]:
        name = _clean(name, 120) or "未命名案件"
        case_id = _clean(case_id, 80) or _id("case")
        with self.db:
            self.db.execute("INSERT INTO cases(id,name,created_at) VALUES(?,?,?)", (case_id, name, now()))
        return {"id": case_id, "name": name}

    def _scope(self, case_id: str | None) -> tuple[str, ...]:
        if case_id:
            return (case_id, "public")
        return ("public",)

    @_synchronised
    def import_file(self, filename: str, raw: bytes, *, case_id: str | None = None,
                    visibility: str = "public", metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        if visibility not in {"public", "private"}:
            raise ValueError("visibility 必须是 public 或 private")
        if visibility == "private" and not case_id:
            raise ValueError("私人资料必须指定 case_id")
        if case_id and not self.db.execute("SELECT 1 FROM cases WHERE id=?", (case_id,)).fetchone():
            self.create_case(case_id, case_id)
        parsed, content, file_format = extract_bytes(filename, raw)
        if metadata:
            parsed.update({k: str(v) for k, v in metadata.items() if v is not None})
        content = content.strip()
        if not content:
            raise ValueError("文件中没有可检索正文")
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        existing_version = self.db.execute("""
          SELECT d.id,d.title,v.id AS version_id FROM documents d JOIN document_versions v ON v.document_id=d.id
          WHERE d.case_id IS ? AND d.visibility=? AND v.content_hash=?
        """, (case_id, visibility, digest)).fetchone()
        if existing_version:
            return {"status": "duplicate", "document_id": existing_version[0], "version_id": existing_version[2],
                    "title": existing_version[1], "filename": filename, "reason": "内容已导入"}
        title = _clean(parsed.get("title"), 300) or Path(filename).stem
        existing = self.db.execute("""
          SELECT id FROM documents WHERE case_id IS ? AND visibility=? AND title=? AND COALESCE(source,'')=COALESCE(?, '')
          ORDER BY updated_at DESC LIMIT 1
        """, (case_id, visibility, title, parsed.get("source"))).fetchone()
        document_id = existing[0] if existing else _id("doc")
        version_no = 1
        if existing:
            version_no = self.db.execute("SELECT COALESCE(MAX(version_no),0)+1 FROM document_versions WHERE document_id=?", (document_id,)).fetchone()[0]
        version_id = _id("ver")
        with self.db:
            if not existing:
                self.db.execute("""INSERT INTO documents(id,case_id,visibility,title,category,source,url,published_at,effective_date,created_at,updated_at)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (document_id, case_id, visibility, title, _clean(parsed.get("category")),
                  _clean(parsed.get("source")), _clean(parsed.get("url"), 2000), _clean(parsed.get("published_at")),
                  _clean(parsed.get("effective_date")), now(), now()))
            else:
                self.db.execute("UPDATE documents SET updated_at=? WHERE id=?", (now(), document_id))
            self.db.execute("""INSERT INTO document_versions(id,document_id,version_no,content_hash,filename,file_format,content,imported_at)
              VALUES(?,?,?,?,?,?,?,?)""", (version_id, document_id, version_no, digest, filename, file_format, content, now()))
            # PDF extraction retains page text in metadata.  Keep page numbers
            # on passages so a search hit can be opened at the correct PDF page
            # instead of falling back to an ambiguous paragraph-only locator.
            page_texts: list[str] = []
            if parsed.get("_pages"):
                try:
                    candidate_pages = json.loads(parsed["_pages"])
                    if isinstance(candidate_pages, list):
                        page_texts = [str(page or "") for page in candidate_pages]
                except (TypeError, ValueError, json.JSONDecodeError):
                    page_texts = []
            ordinal = 0
            if page_texts:
                for page_number, page_text in enumerate(page_texts, 1):
                    for part in re.split(r"\n\s*\n+", page_text):
                        text = re.sub(r"\s+", " ", part).strip()
                        if not text:
                            continue
                        ordinal += 1
                        self.db.execute("INSERT INTO passages(id,version_id,ordinal,page,heading,text) VALUES(?,?,?,?,?,?)",
                                        (_id("pass"), version_id, ordinal, page_number, None, text))
            else:
                for part in re.split(r"\n\s*\n+", content):
                    text = re.sub(r"\s+", " ", part).strip()
                    if not text:
                        continue
                    ordinal += 1
                    self.db.execute("INSERT INTO passages(id,version_id,ordinal,page,heading,text) VALUES(?,?,?,?,?,?)",
                                    (_id("pass"), version_id, ordinal, None, None, text))
        return {"status": "imported" if version_no == 1 else "versioned", "document_id": document_id,
                "version_id": version_id, "version_no": version_no, "title": title, "filename": filename,
                "format": file_format}

    @_synchronised
    def import_payload(self, item: dict[str, Any], *, case_id: str | None = None,
                       visibility: str = "public") -> dict[str, Any]:
        filename = _clean(item.get("filename") or item.get("name"), 240) or "import.txt"
        if item.get("content_base64") is not None:
            try:
                raw = base64.b64decode(item["content_base64"], validate=True)
            except Exception as exc:
                raise ValueError("content_base64 无效") from exc
        else:
            content = item.get("content", "")
            if not isinstance(content, str):
                raise ValueError("content 必须是文本或 content_base64")
            raw = content.encode("utf-8")
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else None
        return self.import_file(filename, raw, case_id=case_id, visibility=visibility, metadata=metadata)

    @_synchronised
    def list_documents(self, case_id: str | None = None) -> list[dict[str, Any]]:
        scopes = self._scope(case_id)
        placeholders = ",".join("?" for _ in scopes)
        rows = self.db.execute(f"""SELECT d.id,d.case_id,d.visibility,d.title,d.category,d.source,d.url,d.published_at,d.effective_date,
          d.updated_at, v.id AS version_id,v.version_no,v.filename, length(v.content) AS content_length
          FROM documents d JOIN document_versions v ON v.document_id=d.id
          WHERE (d.visibility='public' OR (d.visibility='private' AND d.case_id=?))
          AND v.version_no=(SELECT MAX(version_no) FROM document_versions WHERE document_id=d.id)
          ORDER BY d.updated_at DESC""", ((case_id,) if case_id else (None,))).fetchall()
        return [dict(row) for row in rows]

    @_synchronised
    def search(self, query: str, *, case_id: str | None = None, limit: int = 10) -> dict[str, Any]:
        query = _clean(query, 1000) or ""
        terms = _terms(query)
        if not terms:
            return {"status": "no_hit", "query": query, "hits": []}
        params: list[Any] = [case_id] if case_id else []
        scope = "(d.visibility='public' OR (d.visibility='private' AND d.case_id=?))" if case_id else "d.visibility='public'"
        sql = f"""SELECT p.id AS passage_id,p.text,p.ordinal,p.page,p.heading,v.id AS version_id,v.version_no,
          d.id AS document_id,d.case_id,d.visibility,d.title,d.category,d.source,d.url,d.published_at,d.effective_date
          FROM passages p JOIN document_versions v ON v.id=p.version_id JOIN documents d ON d.id=v.document_id
          WHERE {scope} AND v.version_no=(SELECT MAX(version_no) FROM document_versions WHERE document_id=d.id)"""
        rows = self.db.execute(sql, params).fetchall()
        hits = []
        for row in rows:
            text = row["text"]
            normalized = text.lower()
            matched = [term for term in terms if term in normalized]
            if not matched:
                continue
            score = len(matched) + (4 if query.lower() in normalized else 0)
            item = dict(row)
            item["score"] = score
            item["location"] = f"第{row['page']}页，第{row['ordinal']}段" if row["page"] else f"第{row['ordinal']}段"
            item["matched_terms"] = matched[:12]
            hits.append(item)
        hits.sort(key=lambda item: (-item["score"], item["title"], item["ordinal"]))
        hits = hits[: max(1, min(int(limit), 50))]
        return {"status": "matched" if hits else "no_hit", "query": query, "terms": terms, "hits": hits}

    @_synchronised
    def create_task(self, question: str, *, case_id: str | None = None, external_allowed: bool = False,
                    external_confirmed: bool = False, steps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        task_id = _id("task")
        created = now()
        if steps is None:
            steps = [{"id": f"S0{i}", "name": name, "status": "pending"} for i, name in enumerate(
                ["识别任务和案件边界", "本地资料检索", "事实与证据对照", "争点和反方审查", "引用与质量复核"], 0)]
        with self.db:
            self.db.execute("""INSERT INTO tasks(id,case_id,question,status,external_allowed,external_confirmed,answer,steps_json,citations_json,error,created_at,updated_at)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (task_id, case_id, question, "running", int(external_allowed),
              int(external_confirmed), None, json.dumps(steps, ensure_ascii=False), "[]", None, created, created))
        return self._get_task_unscoped(task_id) or {}

    def _format_task(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if not row:
            return None
        item = dict(row)
        for key in ("steps_json", "citations_json"):
            item[key[:-5]] = json.loads(item.pop(key))
        item["external_allowed"] = bool(item["external_allowed"])
        item["external_confirmed"] = bool(item["external_confirmed"])
        return item

    def _get_task_unscoped(self, task_id: str) -> dict[str, Any] | None:
        return self._format_task(self.db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())

    @_synchronised
    def finish_task(self, task_id: str, *, answer: str, citations: list[dict[str, Any]],
                    status: str = "completed", error: str | None = None,
                    steps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        stored_steps = self.db.execute("SELECT steps_json FROM tasks WHERE id=?", (task_id,)).fetchone()
        parsed = steps if steps is not None else (json.loads(stored_steps[0]) if stored_steps else [])
        if steps is None:
            for step in parsed:
                step["status"] = "completed" if not error else "blocked"
        with self.db:
            self.db.execute("UPDATE tasks SET status=?,answer=?,citations_json=?,steps_json=?,error=?,updated_at=? WHERE id=?",
                            (status, answer, json.dumps(citations, ensure_ascii=False), json.dumps(parsed, ensure_ascii=False), error, now(), task_id))
        return self._get_task_unscoped(task_id) or {}

    @_synchronised
    def get_task(self, task_id: str, case_id: str | None = None) -> dict[str, Any] | None:
        if case_id:
            row = self.db.execute("SELECT * FROM tasks WHERE id=? AND (case_id=? OR case_id IS NULL)", (task_id, case_id)).fetchone()
        else:
            row = self.db.execute("SELECT * FROM tasks WHERE id=? AND case_id IS NULL", (task_id,)).fetchone()
        return self._format_task(row)

    @_synchronised
    def list_tasks(self, query: str | None = None, case_id: str | None = None) -> list[dict[str, Any]]:
        scope = "(case_id=? OR case_id IS NULL)" if case_id else "case_id IS NULL"
        params: list[Any] = [case_id] if case_id else []
        if query:
            rows = self.db.execute(f"SELECT id FROM tasks WHERE {scope} AND question LIKE ? ORDER BY created_at DESC", (*params, f"%{query}%")).fetchall()
        else:
            rows = self.db.execute(f"SELECT id FROM tasks WHERE {scope} ORDER BY created_at DESC", params).fetchall()
        return [self.get_task(row[0], case_id) for row in rows if self.get_task(row[0], case_id)]

    @_synchronised
    def list_cards(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT id,name,content,source,applicable_document,issues,steps_json,forbidden_json,confirmed,created_at,updated_at FROM cards ORDER BY updated_at DESC").fetchall()
        return [self._format_card(row) for row in rows]

    def _format_card(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if not row:
            return None
        item = dict(row)
        for key in ("issues", "steps_json", "forbidden_json"):
            raw = item.pop(key, "[]")
            try:
                item[key[:-5] if key.endswith("_json") else key] = json.loads(raw or "[]")
            except (TypeError, ValueError, json.JSONDecodeError):
                item[key[:-5] if key.endswith("_json") else key] = []
        item["confirmed"] = bool(item.get("confirmed"))
        return item

    @_synchronised
    def create_card(self, name: str, content: str, source: str | None = None, *,
                    applicable_document: str | None = None, issues: list[str] | None = None,
                    steps: list[str] | None = None, forbidden: list[str] | None = None,
                    confirmed: bool = False) -> dict[str, Any]:
        name = _clean(name, 160) or "未命名写法卡"
        content = _clean(content, 20_000) or ""
        if not content:
            raise ValueError("写法卡内容不能为空")
        def normalise(values):
            if values is None:
                return []
            if not isinstance(values, list):
                raise ValueError("写法卡列表字段必须是数组")
            return [str(value).strip()[:500] for value in values if str(value).strip()][:30]
        issues = normalise(issues)
        steps = normalise(steps)
        forbidden = normalise(forbidden)
        existing_count = self.db.execute("SELECT COUNT(*) FROM cards").fetchone()[0]
        required = ["逐争点对照本案证据与原文段，缺证据明确标注", "主动寻找可能推翻初步判断的依据"]
        if existing_count == 0:
            steps = required + [step for step in steps if step not in required]
        card_id = _id("card")
        timestamp = now()
        with self.db:
            self.db.execute("""INSERT INTO cards(id,name,content,source,applicable_document,issues,steps_json,forbidden_json,confirmed,created_at,updated_at)
              VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (card_id, name, content, _clean(source, 500),
              _clean(applicable_document, 200), json.dumps(issues, ensure_ascii=False), json.dumps(steps, ensure_ascii=False),
              json.dumps(forbidden, ensure_ascii=False), int(bool(confirmed)), timestamp, timestamp))
        return self._format_card(self.db.execute("SELECT id,name,content,source,applicable_document,issues,steps_json,forbidden_json,confirmed,created_at,updated_at FROM cards WHERE id=?", (card_id,)).fetchone()) or {}

    @_synchronised
    def get_card(self, card_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT id,name,content,source,applicable_document,issues,steps_json,forbidden_json,confirmed,created_at,updated_at FROM cards WHERE id=?", (card_id,)).fetchone()
        return self._format_card(row)

    @_synchronised
    def update_card(self, card_id: str, **changes: Any) -> dict[str, Any] | None:
        current = self.get_card(card_id)
        if not current:
            return None
        allowed = {"name", "content", "source", "applicable_document", "issues", "steps", "forbidden", "confirmed"}
        changes = {key: value for key, value in changes.items() if key in allowed and value is not None}
        if "name" in changes:
            changes["name"] = _clean(changes["name"], 160) or current["name"]
        if "content" in changes:
            changes["content"] = _clean(changes["content"], 20_000) or current["content"]
        for key in ("issues", "steps", "forbidden"):
            if key in changes:
                if not isinstance(changes[key], list):
                    raise ValueError("写法卡列表字段必须是数组")
                changes[key + "_json"] = json.dumps([str(v).strip()[:500] for v in changes.pop(key) if str(v).strip()][:30], ensure_ascii=False)
        if "applicable_document" in changes:
            changes["applicable_document"] = _clean(changes["applicable_document"], 200)
        if "source" in changes:
            changes["source"] = _clean(changes["source"], 500)
        if "confirmed" in changes:
            changes["confirmed"] = int(bool(changes["confirmed"]))
        changes["updated_at"] = now()
        with self.db:
            self.db.execute("UPDATE cards SET " + ",".join(f"{key}=?" for key in changes) + " WHERE id=?", (*changes.values(), card_id))
        return self.get_card(card_id)

    @_synchronised
    def delete_card(self, card_id: str) -> bool:
        with self.db:
            cursor = self.db.execute("DELETE FROM cards WHERE id=?", (card_id,))
        return cursor.rowcount > 0

    @_synchronised
    def match_cards(self, query: str, limit: int = 3) -> list[dict[str, Any]]:
        terms = _terms(query)
        if not terms:
            return []
        hits = []
        for card in self.list_cards():
            haystack = " ".join([str(card.get("name") or ""), str(card.get("content") or ""), str(card.get("applicable_document") or ""), " ".join(str(item) for item in (card.get("issues") or []))]).lower()
            matched = [term for term in terms if term in haystack]
            if matched:
                card["match_score"] = len(matched) + (4 if query.lower() in haystack else 0)
                hits.append(card)
        hits.sort(key=lambda card: -card["match_score"])
        return hits[:max(1, min(int(limit), 10))]

    @_synchronised
    def export_backup(self, *, include_private: bool = False,
                      case_ids: list[str] | None = None) -> dict[str, Any]:
        """Export portable data without model configuration or API keys."""
        selected = {str(value) for value in (case_ids or []) if str(value).strip()}

        def allowed(visibility: str | None, case_id: str | None) -> bool:
            if visibility == "public":
                return True
            return bool(include_private and case_id and (not selected or case_id in selected))

        cases = [dict(row) for row in self.db.execute(
            "SELECT id,name,created_at FROM cases ORDER BY created_at").fetchall()]
        documents: list[dict[str, Any]] = []
        for row in self.db.execute("SELECT * FROM documents ORDER BY created_at").fetchall():
            document = dict(row)
            if not allowed(document.get("visibility"), document.get("case_id")):
                continue
            document["versions"] = []
            for version_row in self.db.execute(
                "SELECT * FROM document_versions WHERE document_id=? ORDER BY version_no",
                (document["id"],)).fetchall():
                version = dict(version_row)
                version["passages"] = [dict(passage) for passage in self.db.execute(
                    "SELECT * FROM passages WHERE version_id=? ORDER BY ordinal",
                    (version["id"],)).fetchall()]
                document["versions"].append(version)
            documents.append(document)

        tasks = []
        for row in self.db.execute("SELECT * FROM tasks ORDER BY created_at").fetchall():
            task = dict(row)
            if allowed("private" if task.get("case_id") else "public", task.get("case_id")):
                tasks.append(task)
        exported_cases = [case for case in cases if include_private and
                          (not selected or case["id"] in selected)]
        cards = [dict(row) for row in self.db.execute(
            "SELECT id,name,content,source,applicable_document,issues,steps_json,forbidden_json,confirmed,created_at,updated_at FROM cards ORDER BY updated_at").fetchall()]
        return {"type": "law-workbench-backup", "schema_version": 1, "created_at": now(),
                "includes_private": bool(include_private), "case_ids": sorted(selected),
                "cases": exported_cases, "documents": documents, "cards": cards,
                "tasks": tasks, "contains_secrets": False}

    @_synchronised
    def restore_backup(self, payload: dict[str, Any], *, include_private: bool = False,
                       case_ids: list[str] | None = None) -> dict[str, int]:
        if not isinstance(payload, dict) or payload.get("type") != "law-workbench-backup":
            raise ValueError("备份文件类型不正确")
        if int(payload.get("schema_version", 0)) != 1:
            raise ValueError("不支持的备份版本")
        if payload.get("contains_secrets"):
            raise ValueError("备份文件包含不允许恢复的密钥字段")
        selected = {str(value) for value in (case_ids or []) if str(value).strip()}

        def allowed(visibility: str | None, case_id: str | None) -> bool:
            if visibility == "public":
                return True
            return bool(include_private and case_id and (not selected or case_id in selected))

        counts = {"cases_added": 0, "documents_added": 0, "versions_added": 0,
                  "passages_added": 0, "cards_added": 0, "tasks_added": 0,
                  "private_skipped": 0}
        with self.db:
            for raw_case in payload.get("cases", []):
                if not isinstance(raw_case, dict):
                    continue
                case_id = _clean(raw_case.get("id"), 80)
                if not case_id or not include_private or (selected and case_id not in selected):
                    continue
                before = self.db.execute("SELECT 1 FROM cases WHERE id=?", (case_id,)).fetchone()
                self.db.execute("INSERT OR IGNORE INTO cases(id,name,created_at) VALUES(?,?,?)",
                                (case_id, _clean(raw_case.get("name"), 120) or case_id,
                                 _clean(raw_case.get("created_at"), 80) or now()))
                counts["cases_added"] += int(before is None)

            for raw_document in payload.get("documents", []):
                if not isinstance(raw_document, dict):
                    continue
                visibility, case_id = raw_document.get("visibility"), raw_document.get("case_id")
                if not allowed(visibility, case_id):
                    if visibility == "private":
                        counts["private_skipped"] += 1
                    continue
                document_id = _clean(raw_document.get("id"), 100)
                if not document_id or visibility not in {"public", "private"}:
                    continue
                if visibility == "private" and case_id and not self.db.execute(
                        "SELECT 1 FROM cases WHERE id=?", (case_id,)).fetchone():
                    self.db.execute("INSERT OR IGNORE INTO cases(id,name,created_at) VALUES(?,?,?)",
                                    (case_id, case_id, now()))
                before = self.db.execute("SELECT 1 FROM documents WHERE id=?", (document_id,)).fetchone()
                self.db.execute("""INSERT OR IGNORE INTO documents
                    (id,case_id,visibility,title,category,source,url,published_at,effective_date,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (document_id, case_id, visibility,
                    _clean(raw_document.get("title"), 300) or "未命名资料", _clean(raw_document.get("category")),
                    _clean(raw_document.get("source")), _clean(raw_document.get("url"), 2000),
                    _clean(raw_document.get("published_at")), _clean(raw_document.get("effective_date")),
                    _clean(raw_document.get("created_at"), 80) or now(), _clean(raw_document.get("updated_at"), 80) or now()))
                counts["documents_added"] += int(before is None)
                for raw_version in raw_document.get("versions", []):
                    if not isinstance(raw_version, dict):
                        continue
                    version_id, content, content_hash = (_clean(raw_version.get("id"), 100),
                                                          raw_version.get("content"), raw_version.get("content_hash"))
                    if not version_id or not isinstance(content, str) or not isinstance(content_hash, str):
                        continue
                    if hashlib.sha256(content.encode("utf-8")).hexdigest() != content_hash:
                        raise ValueError(f"备份正文校验失败：{document_id}")
                    before_version = self.db.execute("SELECT 1 FROM document_versions WHERE id=?", (version_id,)).fetchone()
                    self.db.execute("""INSERT OR IGNORE INTO document_versions
                        (id,document_id,version_no,content_hash,filename,file_format,content,imported_at)
                        VALUES(?,?,?,?,?,?,?,?)""", (version_id, document_id, int(raw_version.get("version_no", 1)),
                        content_hash, _clean(raw_version.get("filename"), 240) or "restore.txt",
                        _clean(raw_version.get("file_format"), 20) or "txt", content,
                        _clean(raw_version.get("imported_at"), 80) or now()))
                    counts["versions_added"] += int(before_version is None)
                    for raw_passage in raw_version.get("passages", []):
                        if not isinstance(raw_passage, dict):
                            continue
                        passage_id, text = _clean(raw_passage.get("id"), 100), raw_passage.get("text")
                        if not passage_id or not isinstance(text, str) or not text.strip():
                            continue
                        before_passage = self.db.execute("SELECT 1 FROM passages WHERE id=?", (passage_id,)).fetchone()
                        self.db.execute("""INSERT OR IGNORE INTO passages
                            (id,version_id,ordinal,page,heading,text) VALUES(?,?,?,?,?,?)""",
                            (passage_id, version_id, int(raw_passage.get("ordinal", 1)), raw_passage.get("page"),
                             _clean(raw_passage.get("heading")), text))
                        counts["passages_added"] += int(before_passage is None)

            for raw_card in payload.get("cards", []):
                if not isinstance(raw_card, dict):
                    continue
                card_id, content = _clean(raw_card.get("id"), 100), raw_card.get("content")
                if not card_id or not isinstance(content, str) or not content.strip():
                    continue
                before = self.db.execute("SELECT 1 FROM cards WHERE id=?", (card_id,)).fetchone()
                self.db.execute("""INSERT OR IGNORE INTO cards
                    (id,name,content,source,applicable_document,issues,steps_json,forbidden_json,confirmed,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (card_id, _clean(raw_card.get("name"), 160) or "未命名写法卡", content,
                    _clean(raw_card.get("source"), 500), _clean(raw_card.get("applicable_document"), 200),
                    raw_card.get("issues", "[]") if isinstance(raw_card.get("issues"), str) else json.dumps(raw_card.get("issues", []), ensure_ascii=False),
                    raw_card.get("steps_json", "[]"), raw_card.get("forbidden_json", "[]"), int(bool(raw_card.get("confirmed"))),
                    _clean(raw_card.get("created_at"), 80) or now(), _clean(raw_card.get("updated_at"), 80) or now()))
                counts["cards_added"] += int(before is None)

            for raw_task in payload.get("tasks", []):
                if not isinstance(raw_task, dict):
                    continue
                case_id = raw_task.get("case_id")
                if not allowed("private" if case_id else "public", case_id):
                    continue
                task_id = _clean(raw_task.get("id"), 100)
                if not task_id or not isinstance(raw_task.get("question"), str):
                    continue
                before = self.db.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone()
                self.db.execute("""INSERT OR IGNORE INTO tasks
                    (id,case_id,question,status,external_allowed,external_confirmed,answer,steps_json,citations_json,error,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (task_id, case_id, raw_task["question"], raw_task.get("status", "completed"),
                    int(bool(raw_task.get("external_allowed"))), int(bool(raw_task.get("external_confirmed"))), raw_task.get("answer"),
                    raw_task.get("steps_json", "[]"), raw_task.get("citations_json", "[]"), raw_task.get("error"),
                    _clean(raw_task.get("created_at"), 80) or now(), _clean(raw_task.get("updated_at"), 80) or now()))
                counts["tasks_added"] += int(before is None)
        return counts


