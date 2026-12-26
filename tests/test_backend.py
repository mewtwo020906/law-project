"""Smoke tests for the local backend API.

The tests intentionally use only the Python standard library.  They exercise
the HTTP contract without requiring a real model provider or network access.
Run from the repository root with ``python -m unittest discover -s tests``.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import threading
import tempfile
import unittest
from unittest.mock import patch
from urllib import error, request


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from server import ApiHandler, LocalServer  # noqa: E402


class FakeProvider:
    """Small provider double used to keep API tests offline and deterministic."""

    def __init__(self, configured: bool = True):
        self.configured = configured
        self.calls: list[list[dict]] = []

    def status(self) -> dict:
        return {
            "configured": self.configured,
            "connected": None,
            "provider": "测试模型",
            "protocol": "openai_compatible",
            "model": "test-model" if self.configured else None,
            "base_url": "http://model.invalid" if self.configured else None,
            "error": None,
        }

    def chat(self, messages: list[dict], *, max_tokens: int = 1200) -> str:
        if not self.configured:
            # Use the same exception class as the production provider.
            from model_provider import ProviderNotConfigured

            raise ProviderNotConfigured("模型未配置")
        self.calls.append(messages)
        return "测试答复"


class BackendApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = LocalServer(("127.0.0.1", 0), ApiHandler)
        cls.httpd.provider = FakeProvider()
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.httpd.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)

    def get_json(self, path: str) -> tuple[int, dict]:
        try:
            with request.urlopen(self.base_url + path, timeout=2) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def post_json(self, path: str, payload: object) -> tuple[int, dict]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = request.Request(
            self.base_url + path,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=2) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_health_reports_backend_and_provider(self) -> None:
        status, payload = self.get_json("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["service"], "backend")
        self.assertTrue(payload["provider"]["configured"])

    def test_info_declares_law_directory_read_only(self) -> None:
        status, payload = self.get_json("/api/info")
        self.assertEqual(status, 200)
        self.assertTrue(payload["law_read_only"])
        self.assertTrue(payload["law_code"]["read_only"])
        self.assertIn(payload["law_code"]["status"], {"not_configured", "missing", "ready", "partial", "invalid", "unavailable"})

    def test_law_code_manifest_is_read_only_and_changes_when_source_changes(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "chapter.txt").write_text("first", encoding="utf-8")
            (root / "nested").mkdir()
            (root / "nested" / "appendix.md").write_text("appendix", encoding="utf-8")
            with patch.dict(os.environ, {"LAW_CODE_DIR": str(root)}, clear=False):
                status, payload = self.get_json("/api/law-code/manifest")
                self.assertEqual(status, 200)
                manifest = payload["manifest"]
                self.assertTrue(manifest["read_only"])
                self.assertEqual(manifest["status"], "ready")
                self.assertEqual(manifest["total_files"], 2)
                self.assertEqual([item["path"] for item in manifest["files"]], ["chapter.txt", "nested/appendix.md"])
                self.assertEqual(manifest["files"][0]["size"], 5)
                self.assertEqual(manifest["files"][0]["sha256"], hashlib.sha256(b"first").hexdigest())
                self.assertTrue(manifest["files"][0]["modified_at"].endswith("+00:00"))
                first_digest = manifest["digest"]
                (root / "chapter.txt").write_text("changed", encoding="utf-8")
                status, payload = self.get_json("/api/law-code/manifest")
                self.assertEqual(status, 200)
                self.assertNotEqual(payload["manifest"]["digest"], first_digest)
                self.assertEqual((root / "chapter.txt").read_text(encoding="utf-8"), "changed")

    def test_echo_returns_json_object(self) -> None:
        status, payload = self.post_json("/api/echo", {"hello": "世界", "n": 3})
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"ok": True, "data": {"hello": "世界", "n": 3}})

    def test_chat_normalizes_and_returns_answer(self) -> None:
        status, payload = self.post_json(
            "/api/chat", {"messages": [{"role": "user", "content": "  你好  "}]}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["answer"], "测试答复")
        self.assertEqual(self.httpd.provider.calls[-1], [{"role": "user", "content": "  你好  "}])

    def test_chat_rejects_empty_or_malformed_messages(self) -> None:
        for value in ({}, {"messages": []}, {"messages": [{"role": "user"}]}, {"messages": "问"}):
            with self.subTest(value=value):
                status, payload = self.post_json("/api/chat", value)
                self.assertEqual(status, 400)
                self.assertFalse(payload["ok"])

    def test_unknown_route_is_404(self) -> None:
        status, payload = self.get_json("/api/does-not-exist")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"], "not_found")


class ProviderConfigurationTests(unittest.TestCase):
    def test_unconfigured_provider_returns_503(self) -> None:
        httpd = LocalServer(("127.0.0.1", 0), ApiHandler)
        httpd.provider = FakeProvider(configured=False)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            body = json.dumps({"messages": [{"role": "user", "content": "你好"}]}).encode()
            req = request.Request(
                f"http://127.0.0.1:{httpd.server_port}/api/chat",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(error.HTTPError) as raised:
                request.urlopen(req, timeout=2)
            self.assertEqual(raised.exception.code, 503)
            result = json.loads(raised.exception.read().decode("utf-8"))
            self.assertFalse(result["ok"])
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
