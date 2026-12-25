from pathlib import Path
import tempfile
import unittest
import sys
import base64
import io

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from storage import Storage  # noqa: E402
from scholar_mode import ScholarMode  # noqa: E402


class ScholarModeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temp.name) / "scholar.sqlite")
        self.mode = ScholarMode(self.storage)

    def tearDown(self) -> None:
        self.storage.close()
        self.temp.cleanup()

    def test_selected_books_scope_and_locator(self) -> None:
        first = self.mode.import_book(
            scholar="张三", title="法理学导论", edition="第2版", version="2022",
            source="出版社", filename="book.txt", content="第一章\n\n行政法的比例原则和证据责任。",
            content_kind="原话",
        )
        second = self.mode.import_book(
            scholar="张三", title="行政法专题", edition="第1版", version="2021",
            source="出版社", filename="other.txt", content="行政法的比例原则另有说明。",
            content_kind="转述",
        )
        self.assertEqual(self.mode.import_book(
            scholar="张三", title="法理学导论", edition="第2版", version="2022",
            filename="book.txt", content="第一章\n\n行政法的比例原则和证据责任。",
        )["status"], "duplicate")
        result = self.mode.search(scholar="张三", query="比例原则", book_ids=[first["book_id"]])
        self.assertEqual(result["status"], "matched")
        self.assertEqual({hit["book_id"] for hit in result["hits"]}, {first["book_id"]})
        self.assertEqual(result["hits"][0]["edition"], "第2版")
        self.assertIn("第2段", result["hits"][0]["location"])
        self.assertNotIn(second["book_id"], {hit["book_id"] for hit in result["hits"]})

    def test_pdf_import_keeps_page_locator(self) -> None:
        fitz = __import__("importlib").util.find_spec("fitz")
        pypdf = __import__("importlib").util.find_spec("pypdf")
        if not fitz and not pypdf:
            self.skipTest("需要 fitz 或 pypdf 才能解析 PDF")
        if fitz:
            import fitz as pdf
            document = pdf.open()
            document.new_page().insert_text((72, 72), "第一页背景")
            document.new_page().insert_text((72, 72), "proportionality requires necessity review")
            raw = document.tobytes()
            document.close()
        else:
            self.skipTest("没有可用于生成测试 PDF 的 fitz")
        result = self.mode.import_book(
            scholar="周七", title="行政裁量", edition="第1版", version="2023",
            filename="book.pdf", content_base64=base64.b64encode(raw).decode("ascii"), content_kind="原话",
        )
        search = self.mode.search(scholar="周七", query="proportionality", book_ids=[result["book_id"]])
        self.assertEqual(search["status"], "matched")
        self.assertIn("第2页", search["hits"][0]["location"])

    def test_kind_filter_separates_quote_and_paraphrase(self) -> None:
        quote = self.mode.import_book(scholar="李四", title="证据法", filename="quote.txt", content="证明责任应与程序保障相称。", content_kind="原话")
        paraphrase = self.mode.import_book(scholar="李四", title="证据法续编", filename="para.txt", content="作者转述证明责任和程序保障的关系。", content_kind="转述")
        quotes = self.mode.search(scholar="李四", query="证明责任", book_ids=[quote["book_id"], paraphrase["book_id"]], content_kind="原话")
        self.assertEqual(quotes["status"], "matched")
        self.assertEqual({hit["content_kind"] for hit in quotes["hits"]}, {"原话"})
        missing = self.mode.search(scholar="李四", query="完全没有的观点", book_ids=[quote["book_id"]], content_kind="原话")
        self.assertEqual(missing["status"], "no_direct_basis")

    def test_unknown_scholar_does_not_fall_back(self) -> None:
        self.mode.import_book(scholar="王五", title="法学", filename="book.txt", content="合同解释应尊重交易习惯。")
        result = self.mode.search(scholar="赵六", query="合同解释", book_ids=["book_missing"])
        self.assertEqual(result["status"], "needs_identity")
        self.assertEqual(result["hits"], [])

    def test_scholar_books_round_trip_in_backup(self) -> None:
        imported = self.mode.import_book(
            scholar="周七", title="法律方法", edition="第1版", version="2023",
            filename="book.txt", content="解释应当回到同版原文。",
        )
        backup = self.storage.export_backup()
        self.assertEqual(len(backup["scholar_books"]), 1)
        self.assertEqual(backup["scholar_passages"][0]["book_id"], imported["book_id"])
        target = Storage(Path(self.temp.name) / "restored.sqlite")
        ScholarMode(target)
        try:
            restored = target.restore_backup(backup)
            self.assertEqual(restored["scholar_books_added"], 1)
            self.assertEqual(restored["scholar_passages_added"], 1)
            self.assertEqual(target.db.execute("SELECT COUNT(*) FROM scholar_books").fetchone()[0], 1)
        finally:
            target.close()


if __name__ == "__main__":
    unittest.main()
