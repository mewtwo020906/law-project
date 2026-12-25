"""End-to-end HTTP coverage for the next research-workbench phase."""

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


class FeatureEndToEndTests(unittest.TestCase):
    """Exercise the browser-facing JSON contract across a real HTTP server."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.servers: list[LocalServer] = []
        self.threads: list[threading.Thread] = []
        self.base = self.start_server("first.sqlite")

    def tearDown(self) -> None:
        for server in self.servers:
            server.shutdown()
        for server in self.servers:
            server.server_close()
        for thread in self.threads:
            thread.join(timeout=2)
        self.temp.cleanup()

    def start_server(self, filename: str) -> str:
        server = LocalServer(("127.0.0.1", 0), ApiHandler,
                             db_path=Path(self.temp.name) / filename)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.servers.append(server)
        self.threads.append(thread)
        return f"http://127.0.0.1:{server.server_port}"

    def call(self, base: str, method: str, route: str,
             payload: object | None = None) -> tuple[int, bytes, dict | None]:
        body = None
        headers = {}
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = request.Request(base + route, data=body, headers=headers, method=method)
        try:
            with request.urlopen(req, timeout=5) as response:
                raw = response.read()
                content_type = response.headers.get("Content-Type", "")
                return response.status, raw, json.loads(raw.decode("utf-8")) if "json" in content_type else None
        except error.HTTPError as exc:
            raw = exc.read()
            content_type = exc.headers.get("Content-Type", "")
            return exc.code, raw, json.loads(raw.decode("utf-8")) if "json" in content_type else None

    def test_sources_cases_scholar_and_backup_round_trip(self) -> None:
        status, _, info = self.call(self.base, "GET", "/api/info")
        self.assertEqual(status, 200)
        self.assertTrue({"official_historical_sources", "case_import", "scholar_mode"}.issubset(info["features"]))

        register = {
            "law_name": "公司法", "article": "第二十八条", "version_label": "2018年版",
            "effective_from": "2018-01-01", "effective_to": "2024-06-30",
            "text": "2018版第二十八条原文", "source_url": "https://flk.npc.gov.cn/detail2.html",
            "verified": True,
        }
        status, _, response = self.call(self.base, "POST", "/api/law-sources/register", register)
        self.assertEqual(status, 201)
        self.assertEqual(response["source"]["status"], "registered")
        law_query = "/api/law-sources?" + urlencode({
            "law_name": "公司法", "article": "第二十八条", "on_date": "2024-06-28",
        })
        status, _, response = self.call(self.base, "GET", law_query)
        self.assertEqual(status, 200)
        self.assertEqual(response["source"]["status"], "matched")
        self.assertEqual(response["source"]["version_label"], "2018年版")

        case_payload = {
            "files": [{
                "filename": "判决.txt",
                "content": "标题：合同解除判决\n案号：(2024)京01民终9号\n法院：北京市第一中级人民法院\n裁判日期：2024年6月28日\n正文：合同解除应有法律依据。",
            }, {
                "filename": "待补.json",
                "metadata": {"title": "待补正文案例", "case_number": "(2023)沪01民初2号",
                             "url": "https://example.test/pending"},
            }],
            "visibility": "public",
        }
        status, _, response = self.call(self.base, "POST", "/api/case-records/import", case_payload)
        self.assertEqual(status, 200)
        self.assertEqual(response["counts"]["imported"], 1)
        self.assertEqual(response["counts"]["pending"], 1)
        status, _, response = self.call(self.base, "GET", "/api/search?" + urlencode({"q": "合同解除"}))
        self.assertEqual(status, 200)
        self.assertEqual(response["status"], "matched")
        self.assertEqual(response["hits"][0]["case_number"], "(2024)京01民终9号")
        self.assertEqual(response["hits"][0]["body_status"], "full")
        status, _, response = self.call(self.base, "POST", "/api/research", {
            "question": "根据2024年6月28日材料分析合同解除的法律适用和证据。",
            "law_name": "公司法", "law_date": "2024-06-28", "law_article": "第二十八条",
        })
        self.assertEqual(status, 200)
        s04 = next(step for step in response["task"]["steps"] if step["id"] == "S04")
        self.assertEqual(s04["status"], "completed")

        status, _, response = self.call(self.base, "POST", "/api/scholars/import", {
            "scholar": "张三", "title": "行政法论", "edition": "第2版", "version": "2024",
            "source": "出版社", "filename": "book.txt", "content": "行政裁量应当说明理由。",
            "content_kind": "原话",
        })
        self.assertEqual(status, 200)
        book_id = response["book"]["book_id"]
        status, _, response = self.call(self.base, "POST", "/api/scholars/search", {
            "scholar": "张三", "query": "行政裁量", "book_ids": [book_id], "content_kind": "原话",
        })
        self.assertEqual(status, 200)
        self.assertEqual(response["status"], "matched")
        self.assertEqual(response["hits"][0]["book_id"], book_id)

        status, raw, _ = self.call(self.base, "GET", "/api/backup")
        self.assertEqual(status, 200)
        backup = json.loads(raw.decode("utf-8"))
        self.assertEqual(len(backup["law_versions"]), 1)
        self.assertEqual(len(backup["case_records"]), 2)
        self.assertEqual(len(backup["scholar_books"]), 1)
        self.assertFalse(backup["contains_secrets"])

        restored_base = self.start_server("restored.sqlite")
        status, _, response = self.call(restored_base, "POST", "/api/restore", {"backup": backup})
        self.assertEqual(status, 200)
        self.assertEqual(response["counts"]["law_versions_added"], 1)
        self.assertEqual(response["counts"]["case_records_added"], 2)
        self.assertEqual(response["counts"]["scholar_books_added"], 1)

        status, _, response = self.call(restored_base, "GET", law_query)
        self.assertEqual(status, 200)
        self.assertEqual(response["source"]["status"], "matched")
        status, _, response = self.call(restored_base, "GET", "/api/case-records")
        self.assertEqual(status, 200)
        self.assertEqual(len(response["records"]), 2)
        status, _, response = self.call(restored_base, "GET", "/api/scholars/books?" + urlencode({"scholar": "张三"}))
        self.assertEqual(status, 200)
        self.assertEqual(response["books"][0]["id"], book_id)
        status, _, response = self.call(restored_base, "POST", "/api/scholars/search", {
            "scholar": "张三", "query": "行政裁量", "book_ids": [book_id],
        })
        self.assertEqual(status, 200)
        self.assertEqual(response["status"], "matched")


if __name__ == "__main__":
    unittest.main()
