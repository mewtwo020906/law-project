"""Integration coverage for the storage-backed API routes."""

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

from model_provider import ProviderNotConfigured  # noqa: E402
from server import ApiHandler, LocalServer  # noqa: E402


class FakeProvider:
    def status(self) -> dict:
        return {"configured": False, "provider": "测试", "model": None}

    def chat(self, messages: list[dict], *, max_tokens: int = 1200) -> str:
        return "外部模型答复"


class FailingProvider(FakeProvider):
    def chat(self, messages: list[dict], *, max_tokens: int = 1200) -> str:
        raise ProviderNotConfigured("模型密钥无效")


class WorkbenchApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.httpd = LocalServer(("127.0.0.1", 0), ApiHandler, db_path=Path(self.temp.name) / "api.sqlite")
        self.httpd.provider = FakeProvider()
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def call(self, method: str, route: str, payload: object | None = None) -> tuple[int, bytes, dict | None]:
        body = None
        headers = {}
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = request.Request(self.base + route, data=body, headers=headers, method=method)
        try:
            with request.urlopen(req, timeout=3) as response:
                raw = response.read()
                content_type = response.headers.get("Content-Type", "")
                return response.status, raw, json.loads(raw.decode("utf-8")) if "json" in content_type else None
        except error.HTTPError as exc:
            raw = exc.read()
            return exc.code, raw, json.loads(raw.decode("utf-8")) if "json" in exc.headers.get("Content-Type", "") else None

    def test_import_search_research_and_export(self) -> None:
        status, _, payload = self.call("POST", "/api/cases", {"name": "甲案"})
        self.assertEqual(status, 201)
        case_id = payload["case"]["id"]
        status, _, payload = self.call("POST", "/api/import", {
            "case_id": case_id,
            "visibility": "private",
            "files": [{"filename": "通知.txt", "content": "标题：解除通知\n正文：甲方可以在违约时解除合同。"}],
        })
        self.assertEqual(status, 200)
        self.assertEqual(payload["counts"]["imported"], 1)
        status, _, payload = self.call("GET", "/api/search?" + urlencode({"q": "解除合同", "case_id": case_id}))
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "matched")
        status, _, payload = self.call("POST", "/api/research", {"question": "解除合同", "case_id": case_id})
        self.assertEqual(status, 200)
        self.assertEqual(payload["task"]["status"], "completed")
        task_id = payload["task"]["id"]
        status, _, _ = self.call("GET", f"/api/tasks/{task_id}/export")
        self.assertEqual(status, 404)
        status, raw, _ = self.call("GET", f"/api/tasks/{task_id}/export?" + urlencode({"case_id": case_id}))
        self.assertEqual(status, 200)
        self.assertTrue(raw.startswith(b"PK"))

    def test_external_call_requires_explicit_confirmation(self) -> None:
        status, _, payload = self.call("POST", "/api/research", {"question": "测试", "external_allowed": True})
        self.assertEqual(status, 400)
        self.assertIn("确认", payload["error"])

    def test_external_failure_marks_task_blocked(self) -> None:
        self.httpd.provider = FailingProvider()
        status, _, payload = self.call("POST", "/api/research", {
            "question": "测试外部失败", "external_allowed": True, "external_confirmed": True,
        })
        self.assertEqual(status, 503)
        self.assertFalse(payload["ok"])
        status, _, payload = self.call("GET", "/api/tasks?" + urlencode({"q": "测试外部失败"}))
        self.assertEqual(status, 200)
        self.assertEqual(payload["tasks"][0]["status"], "blocked")

    def test_backup_and_restore_routes_return_portable_json(self) -> None:
        self.call("POST", "/api/import", {
            "visibility": "public",
            "files": [{"filename": "public.txt", "content": "标题：备份资料\n正文：可恢复原文。"}],
        })
        status, raw, _ = self.call("GET", "/api/backup")
        self.assertEqual(status, 200)
        backup = json.loads(raw.decode("utf-8"))
        self.assertEqual(backup["type"], "law-workbench-backup")
        status, _, payload = self.call("POST", "/api/restore", {"backup": backup})
        self.assertEqual(status, 200)
        self.assertIn("documents_added", payload["counts"])

    def test_complex_research_records_matched_writing_card(self) -> None:
        status, _, payload = self.call("POST", "/api/cards", {
            "name": "行政事实审查", "content": "按争点列出证据和反方依据。",
            "issues": ["事实依据"], "confirmed": True,
        })
        self.assertEqual(status, 201)
        status, _, payload = self.call("POST", "/api/research", {
            "question": "根据本案材料，分析行政处理的事实依据和法律适用，形成一版带出处的研究意见。",
        })
        self.assertEqual(status, 200)
        s07 = next(step for step in payload["task"]["steps"] if step["id"] == "S07")
        self.assertIn("行政事实审查", s07["writing_cards"])


if __name__ == "__main__":
    unittest.main()
