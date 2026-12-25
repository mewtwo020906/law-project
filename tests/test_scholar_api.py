"""HTTP integration tests for restricted scholar mode."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib import error, request
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from server import ApiHandler, LocalServer  # noqa: E402


class ScholarApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.httpd = LocalServer(("127.0.0.1", 0), ApiHandler, db_path=Path(self.temp.name) / "scholar.sqlite")
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def call(self, method: str, route: str, payload: object | None = None):
        body = None
        headers = {}
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = request.Request(self.base + route, data=body, headers=headers, method=method)
        try:
            with request.urlopen(req, timeout=3) as response:
                raw = response.read()
                return response.status, json.loads(raw.decode("utf-8"))
        except error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_import_list_and_selected_book_search(self) -> None:
        status, payload = self.call("POST", "/api/scholars/import", {
            "scholar": "张三", "title": "行政法论", "edition": "第2版", "version": "2024",
            "source": "出版社", "filename": "book.txt", "content": "第一章 行政行为的合法性\n\n撤销应有法律依据。",
            "content_kind": "原话",
        })
        self.assertEqual(status, 200)
        book_id = payload["book"]["book_id"]
        status, payload = self.call("GET", "/api/scholars/books?" + urlencode({"scholar": "张三"}))
        self.assertEqual(status, 200)
        self.assertEqual(payload["books"][0]["id"], book_id)
        status, payload = self.call("POST", "/api/scholars/search", {
            "scholar": "张三", "query": "合法性", "book_ids": [book_id], "content_kind": "原话",
        })
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "matched")
        self.assertIn("第1段", payload["hits"][0]["location"])
        self.assertEqual(payload["hits"][0]["verification"], "待核实：请回读同版原文")

    def test_search_without_selected_books_is_refused(self) -> None:
        status, payload = self.call("POST", "/api/scholars/search", {"scholar": "张三", "query": "合法性"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "needs_identity")
        self.assertFalse(payload["hits"])


if __name__ == "__main__":
    unittest.main()
