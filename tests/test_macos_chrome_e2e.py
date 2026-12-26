"""Native macOS Chrome smoke test for the separated launcher.

This test is intentionally skipped on other operating systems.  On macOS it
starts the same backend and static frontend used by ``platform/launch.py`` and
opens the result with the installed Google Chrome application.  The test does
not download a browser or claim native evidence when Chrome is unavailable.
"""

from __future__ import annotations

import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from urllib.parse import quote
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PLATFORM = ROOT / "platform"
if str(PLATFORM) not in sys.path:
    sys.path.insert(0, str(PLATFORM))

try:
    from playwright.sync_api import sync_playwright, expect
except ImportError:  # pragma: no cover - optional browser dependency
    sync_playwright = None
    expect = None

import launch  # noqa: E402


MACOS_CHROME_PATHS = (
    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)
MACOS_CHROME_PATH = next((path for path in MACOS_CHROME_PATHS if path.is_file()), None)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@unittest.skipUnless(
    sys.platform == "darwin" and sync_playwright is not None and MACOS_CHROME_PATH is not None,
    "requires macOS, Playwright, and an installed native Chrome executable",
)
class MacOSChromeNativeEndToEndTests(unittest.TestCase):
    def test_native_chrome_loads_separated_launcher(self) -> None:
        backend_port = _free_port()
        frontend_port = _free_port()
        while frontend_port == backend_port:
            frontend_port = _free_port()
        backend_url = f"http://127.0.0.1:{backend_port}"
        processes = []
        with tempfile.TemporaryDirectory(prefix="workbench-macos-e2e-") as directory:
            environment = os.environ.copy()
            environment["WORKBENCH_DB_PATH"] = str(Path(directory) / "macos-browser.sqlite")
            environment.pop("LAW_CODE_DIR", None)
            previous_environment = os.environ.copy()
            os.environ.update(environment)
            try:
                python = sys.executable
                processes.append(launch._start_backend(python, backend_port, None, None))
                health = launch._wait(f"{backend_url}/api/health", processes)
                self.assertTrue(health.get("ok"))
                processes.append(launch._start_frontend(python, frontend_port))
                launch._wait(f"http://127.0.0.1:{frontend_port}/", processes, json_response=False)

                playwright = sync_playwright().start()
                try:
                    browser = playwright.chromium.launch(
                        headless=True,
                        executable_path=str(MACOS_CHROME_PATH),
                        args=["--disable-gpu"],
                    )
                    try:
                        page = browser.new_page(viewport={"width": 1280, "height": 1600})
                        url = f"http://127.0.0.1:{frontend_port}/index.html?backend={quote(backend_url, safe='')}"
                        page.goto(url, wait_until="networkidle")
                        expect(page.locator("#status")).to_have_text("\u540e\u7aef\u5df2\u8fde\u63a5", timeout=8_000)
                        expect(page.locator("#lawCodeStatus")).to_contain_text("\u672a\u914d\u7f6e", timeout=8_000)
                        source = Path(directory) / "macos-native.txt"
                        source.write_text("MACOS_NATIVE_TOKEN", encoding="utf-8")
                        page.locator("#files").set_input_files(str(source))
                        page.locator("#importForm button[type='submit']").click()
                        expect(page.locator("#importResult")).to_contain_text("\u5bfc\u5165 1", timeout=8_000)
                        page.locator("#searchInput").fill("MACOS_NATIVE_TOKEN")
                        page.locator("#searchForm button[type='submit']").click()
                        expect(page.locator("#searchResult")).to_contain_text("MACOS_NATIVE_TOKEN", timeout=8_000)
                        research_source = Path(directory) / "macos-research.txt"
                        research_source.write_text(
                            "Title: macOS research fixture\nSource: local macOS test\nMACOS_RESEARCH_FACT\n\n"
                            "MACOS_RESEARCH_EVIDENCE\n\nMACOS_RESEARCH_LIMIT",
                            encoding="utf-8",
                        )
                        page.locator("#files").set_input_files(str(research_source))
                        page.locator("#importForm button[type='submit']").click()
                        expect(page.locator("#importResult")).to_contain_text("\u5bfc\u5165 1", timeout=8_000)
                        question = (
                            "Based on 2024-06-28, analyze MACOS_RESEARCH_FACT, "
                            "MACOS_RESEARCH_EVIDENCE and MACOS_RESEARCH_LIMIT, and form a research opinion."
                        )
                        page.locator("#question").fill(question)
                        page.locator("#researchForm button[type='submit']").click()
                        expect(page.locator("#researchResult")).to_contain_text("S00", timeout=12_000)
                        expect(page.locator("#researchResult")).to_contain_text("S09", timeout=12_000)
                        expect(page.locator("#researchResult")).to_contain_text("MACOS_RESEARCH_FACT", timeout=12_000)
                        expect(page.locator("#researchResult .step-list li")).to_have_count(10)
                        expect(page.locator("#researchResult .citation")).to_have_count(3)
                        with page.expect_download(timeout=8_000) as download_info:
                            page.locator("#researchResult .button-link").click()
                        download_path = download_info.value.path()
                        self.assertIsNotNone(download_path)
                        with zipfile.ZipFile(download_path) as archive:
                            document_xml = archive.read("word/document.xml").decode("utf-8")
                        self.assertIn("MACOS_RESEARCH_FACT", document_xml)
                        self.assertIn("MACOS_RESEARCH_EVIDENCE", document_xml)
                        self.assertIn("MACOS_RESEARCH_LIMIT", document_xml)
                        page.reload(wait_until="networkidle")
                        expect(page.locator("#status")).to_have_text("\u540e\u7aef\u5df2\u8fde\u63a5", timeout=8_000)
                        expect(page.locator("#documents")).to_contain_text("macos-native", timeout=8_000)
                        expect(page.locator("#history")).to_contain_text(question, timeout=8_000)
                        page.locator("#history [data-task]").first.click()
                        expect(page.locator("#researchResult .citation")).to_have_count(3)
                        self.assertIn("backend=", page.url)
                    finally:
                        browser.close()
                finally:
                    playwright.stop()
            finally:
                os.environ.clear()
                os.environ.update(previous_environment)
                launch._stop(processes)


if __name__ == "__main__":
    unittest.main()
