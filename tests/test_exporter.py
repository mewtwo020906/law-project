"""Word export contract tests."""

from __future__ import annotations

import tempfile
from pathlib import Path
import sys
import unittest
import zipfile


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from exporter import export_docx, normalise_report  # noqa: E402


class ExporterTests(unittest.TestCase):
    def test_normalise_report_marks_missing_citation_status(self) -> None:
        report = normalise_report({
            "title": "意见书",
            "analysis": "依据材料[1]，仍需核实。",
            "citations": [{"id": "1", "title": "材料一", "status": "missing", "location": "第2段"}],
        })
        self.assertEqual(report["sections"][0]["heading"], "研究分析")
        self.assertEqual(report["citations"][0].status, "待核实")

    def test_export_is_editable_docx_with_inline_marker_and_locator(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "研究报告.docx"
            result = export_docx({
                "title": "解除合同研究",
                "question": "事实依据是什么？",
                "sections": [{"heading": "分析", "body": "本案依据[1]。", "citations": [{"id": "1", "title": "合同通知", "source": "测试来源", "location": "第1段", "excerpt": "甲方可以解除合同。"}]}],
                "pending": "缺少完整裁判正文",
            }, path)
            self.assertEqual(result["format"], "docx")
            self.assertTrue(path.is_file())
            with zipfile.ZipFile(path) as archive:
                xml = archive.read("word/document.xml").decode("utf-8")
            self.assertIn("本案依据", xml)
            self.assertIn("合同通知", xml)
            self.assertIn("第1段", xml)
            self.assertIn("待核实", xml)

    def test_unsafe_filename_is_sanitised(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = export_docx({"title": "a:/bad*name?"}, Path(directory) / "out.docx")
            self.assertTrue(Path(result["path"]).name.endswith(".docx"))
            self.assertNotIn(":", Path(result["path"]).name)


if __name__ == "__main__":
    unittest.main()
