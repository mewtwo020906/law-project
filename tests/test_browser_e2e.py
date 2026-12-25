"""Browser-level end-to-end tests for the browser-facing workbench flows.

The test uses the installed Chrome executable instead of downloading a second
browser.  Environments without Playwright or Chrome skip this optional suite.
"""

from __future__ import annotations

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib.parse import quote
import importlib.util

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

try:
    from playwright.sync_api import sync_playwright, expect
except ImportError:  # pragma: no cover - depends on the local test environment
    sync_playwright = None
    expect = None

from official_sources import OfficialSourceAdapter  # noqa: E402
from server import ApiHandler, LocalServer  # noqa: E402


WINDOWS_BROWSER_PATHS = (
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
)
MACOS_BROWSER_PATHS = (
    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
    Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)
LINUX_BROWSER_PATHS = (
    Path("/usr/bin/google-chrome"),
    Path("/usr/bin/chromium"),
    Path("/usr/bin/microsoft-edge"),
)
CHROME_CANDIDATES = WINDOWS_BROWSER_PATHS + MACOS_BROWSER_PATHS + LINUX_BROWSER_PATHS
CHROME_PATH = next((path for path in CHROME_CANDIDATES if path.exists()), None)


class QuietStaticHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_args) -> None:
        return


@unittest.skipUnless(sync_playwright is not None and CHROME_PATH is not None,
                     "requires Playwright and a local Chrome or Edge executable")
class BrowserFeatureEndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.backend = LocalServer(("127.0.0.1", 0), ApiHandler,
                                   db_path=Path(self.temp.name) / "browser.sqlite")
        self.backend_thread = threading.Thread(target=self.backend.serve_forever, daemon=True)
        self.backend_thread.start()
        self._seed_official_sources()
        handler = partial(QuietStaticHandler, directory=str(FRONTEND))
        self.static = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.static_thread = threading.Thread(target=self.static.serve_forever, daemon=True)
        self.static_thread.start()
        self.playwright = sync_playwright().start()
        try:
            self.browser = self.playwright.chromium.launch(
                headless=True,
                executable_path=str(CHROME_PATH),
                args=["--disable-gpu"],
            )
        except Exception as error:
            self.playwright.stop()
            self.static.shutdown()
            self.static.server_close()
            self.backend.shutdown()
            self.backend.server_close()
            self.static_thread.join(timeout=2)
            self.backend_thread.join(timeout=2)
            self.temp.cleanup()
            self.skipTest(f"local Chrome could not be launched: {error}")
        self.page = self.browser.new_page(viewport={"width": 1440, "height": 2200})
        url = f"http://127.0.0.1:{self.static.server_port}/index.html?backend={quote(self.backend_url, safe='')}"
        self.page.goto(url, wait_until="networkidle")
        expect(self.page.locator("#status")).to_have_text("后端已连接", timeout=8_000)

    @property
    def backend_url(self) -> str:
        return f"http://127.0.0.1:{self.backend.server_port}"

    def tearDown(self) -> None:
        if hasattr(self, "browser"):
            self.browser.close()
        if hasattr(self, "playwright"):
            self.playwright.stop()
        if hasattr(self, "static"):
            self.static.shutdown()
            self.static.server_close()
        if hasattr(self, "backend"):
            self.backend.shutdown()
            self.backend.server_close()
        if hasattr(self, "static_thread"):
            self.static_thread.join(timeout=2)
        if hasattr(self, "backend_thread"):
            self.backend_thread.join(timeout=2)
        self.temp.cleanup()

    def _seed_official_sources(self) -> None:
        source = OfficialSourceAdapter(self.backend.storage)
        source.register_version({
            "law_name": "公司法", "article": "第二十八条", "version_label": "2018年版",
            "effective_from": "2018-01-01", "effective_to": "2024-06-30",
            "text": "2018版第二十八条原文", "source_url": "https://flk.npc.gov.cn/detail2.html",
            "verified": True,
        })
        source.register_version({
            "law_name": "公司法", "article": "第四十九条", "version_label": "2023年修订",
            "effective_from": "2024-07-01", "text": "2023修订第四十九条原文",
            "source_url": "https://flk.npc.gov.cn/detail2.html", "verified": True,
        })

    def _write_case_files(self) -> list[str]:
        files = {
            "case-full-one.txt": "标题：合同解除判决\n案号：(2024)京01民终9号\n法院：北京市第一中级人民法院\n裁判日期：2024年6月28日\n正文：合同解除应有法律依据。",
            "case-full-two.txt": "标题：证据责任判决\n案号：(2024)沪01民终3号\n法院：上海市第一中级人民法院\n裁判日期：2024年7月3日\n正文：证明责任应有明确依据。",
            "case-pending.txt": "标题：待补正文案例\n案号：(2023)粤01民初2号\n法院：广东省广州市中级人民法院\n正文状态：待补\n原链接：https://example.test/pending",
        }
        paths = []
        for filename, content in files.items():
            path = Path(self.temp.name) / filename
            path.write_text(content, encoding="utf-8")
            paths.append(str(path))
        return paths

    def _import_scholar(self, title: str, content: str, kind: str) -> None:
        self.page.locator("#scholarTitle").fill(title)
        self.page.locator("#scholarContent").fill(content)
        self.page.locator("#scholarKind").select_option(kind)
        self.page.locator("#scholarImportForm button[type='submit']").click()
        expect(self.page.locator("#scholarImportResult")).to_contain_text("已导入", timeout=8_000)

    def _write_scholar_pdf(self) -> str:
        if importlib.util.find_spec("fitz") is None:
            self.skipTest("requires PyMuPDF to create the browser PDF fixture")
        import fitz

        document = fitz.open()
        document.new_page().insert_text((72, 72), "first page context")
        document.new_page().insert_text((72, 72), "proportionality requires necessity review")
        path = Path(self.temp.name) / "scholar-browser.pdf"
        path.write_bytes(document.tobytes())
        document.close()
        return str(path)

    def test_browser_flows_for_sources_cases_and_restricted_scholar(self) -> None:
        # Official source UI queries both historical versions and surfaces a
        # missing version warning without substituting the newer text.
        self.page.locator("#lawName").fill("公司法")
        self.page.locator("#lawArticle").fill("第二十八条")
        self.page.locator("#lawDate").fill("2024-06-28")
        self.page.locator("#lawForm button[type='submit']").click()
        expect(self.page.locator("#lawResult")).to_contain_text("2018年版", timeout=8_000)
        expect(self.page.locator("#lawResult")).to_contain_text("2018版第二十八条原文")
        expect(self.page.locator("#lawResult")).to_contain_text("施行：2018-01-01")
        expect(self.page.locator("#lawResult")).to_contain_text("全国人大国家法律法规数据库")

        self.page.locator("#lawArticle").fill("第四十九条")
        self.page.locator("#lawDate").fill("2024-07-03")
        self.page.locator("#lawForm button[type='submit']").click()
        expect(self.page.locator("#lawResult")).to_contain_text("2023年修订", timeout=8_000)
        expect(self.page.locator("#lawResult")).to_contain_text("施行：2024-07-01")

        self.page.locator("#lawArticle").fill("第二十八条")
        self.page.locator("#lawDate").fill("2024-07-03")
        self.page.locator("#lawForm button[type='submit']").click()
        expect(self.page.locator("#lawResult")).to_contain_text("缺少请求日期施行的历史版本", timeout=8_000)

        # Three case records are imported through the file chooser.  The
        # pending record remains visible while only full text is searchable.
        case_files = self._write_case_files()
        self.page.locator("#caseFiles").set_input_files(case_files)
        self.page.locator("#caseImportForm button[type='submit']").click()
        expect(self.page.locator("#caseImportResult")).to_contain_text("导入 2 篇", timeout=8_000)
        expect(self.page.locator("#caseImportResult")).to_contain_text("待补 1 篇")
        expect(self.page.locator("#caseRecords")).to_contain_text("合同解除判决")
        expect(self.page.locator("#caseRecords")).to_contain_text("待补正文案例")

        self.page.locator("#caseFiles").set_input_files(case_files[0])
        self.page.locator("#caseImportForm button[type='submit']").click()
        expect(self.page.locator("#caseImportResult")).to_contain_text("重复 1 篇", timeout=8_000)
        expect(self.page.locator("#caseRecords .document-row")).to_have_count(3)
        self.page.locator("#searchInput").fill("合同解除")
        self.page.locator("#searchForm button[type='submit']").click()
        expect(self.page.locator("#searchResult")).to_contain_text("(2024)京01民终9号", timeout=8_000)
        expect(self.page.locator("#searchResult")).to_contain_text("北京市第一中级人民法院")

        # Restricted scholar mode imports two books, then searches only the
        # selected book and content kind.
        self.page.locator("#scholarName").fill("张三")
        self._import_scholar("行政法论", "行政裁量应当说明理由。", "原话")
        self._import_scholar("证据法专题", "作者转述证明责任与程序保障的关系。", "转述")
        self.page.locator("#refreshScholarBooks").click()
        books = self.page.locator("#scholarBooks input[type='checkbox']")
        expect(books).to_have_count(2, timeout=8_000)
        books.nth(0).check()
        self.page.locator("#scholarQuery").fill("行政裁量")
        self.page.locator("#scholarSearchKind").select_option("原话")
        self.page.locator("#scholarSearchButton").click()
        expect(self.page.locator("#scholarResult")).to_contain_text("行政法论", timeout=8_000)
        self.assertNotIn("证据法专题", self.page.locator("#scholarResult").inner_text())

        books.nth(0).uncheck()
        books.nth(1).check()
        self.page.locator("#scholarQuery").fill("证明责任")
        self.page.locator("#scholarSearchKind").select_option("转述")
        self.page.locator("#scholarSearchButton").click()
        expect(self.page.locator("#scholarResult")).to_contain_text("证据法专题", timeout=8_000)
        expect(self.page.locator("#scholarResult")).to_contain_text("转述")
        self.assertNotIn("行政法论", self.page.locator("#scholarResult").inner_text())

        # A browser refresh must reload the persisted case records and scholar
        # catalog from the real backend.
        self.page.reload(wait_until="networkidle")
        expect(self.page.locator("#status")).to_have_text("后端已连接", timeout=8_000)
        expect(self.page.locator("#caseRecords")).to_contain_text("合同解除判决", timeout=8_000)
        self.page.locator("#scholarName").fill("张三")
        self.page.locator("#refreshScholarBooks").click()
        expect(self.page.locator("#scholarBooks input[type='checkbox']")).to_have_count(2, timeout=8_000)

    def test_browser_scholar_pdf_upload_keeps_page_locator(self) -> None:
        pdf_path = self._write_scholar_pdf()
        self.page.locator("#scholarName").fill("周七")
        self.page.locator("#scholarTitle").fill("行政裁量")
        self.page.locator("#scholarEdition").fill("第1版")
        self.page.locator("#scholarVersion").fill("2023")
        self.page.locator("#scholarFile").set_input_files(pdf_path)
        self.page.locator("#scholarKind").select_option("原话")
        self.page.locator("#scholarImportForm button[type='submit']").click()
        expect(self.page.locator("#scholarImportResult")).to_contain_text("已导入 行政裁量", timeout=8_000)
        expect(self.page.locator("#scholarImportResult")).to_contain_text("识别 2 段")
        self.page.locator("#refreshScholarBooks").click()
        books = self.page.locator("#scholarBooks input[type='checkbox']")
        expect(books).to_have_count(1, timeout=8_000)
        books.check()
        self.page.locator("#scholarQuery").fill("proportionality")
        self.page.locator("#scholarSearchKind").select_option("原话")
        self.page.locator("#scholarSearchButton").click()
        expect(self.page.locator("#scholarResult")).to_contain_text("proportionality", timeout=8_000)
        expect(self.page.locator("#scholarResult")).to_contain_text("第2页")


if __name__ == "__main__":
    unittest.main()
