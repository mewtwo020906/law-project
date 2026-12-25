from pathlib import Path
import tempfile
import unittest
import sys

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from official_sources import OfficialSourceAdapter  # noqa: E402
from storage import Storage  # noqa: E402


class OfficialSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = Storage(Path(self.temp.name) / "law.sqlite")
        self.source = OfficialSourceAdapter(self.store)
        self.base = {
            "law_name": "公司法",
            "article": "第二十八条",
            "source_url": "https://flk.npc.gov.cn/detail2.html",
            "verified": True,
        }

    def tearDown(self) -> None:
        self.store.close()
        self.temp.cleanup()

    def register(self, **changes):
        payload = {**self.base, **changes}
        return self.source.register_version(payload)

    def test_date_selects_the_version_in_force_without_substitution(self) -> None:
        self.register(version_label="2018年版", effective_from="2018-01-01", effective_to="2024-06-30", text="2018版第二十八条原文")
        self.register(version_label="2023年修订", effective_from="2024-07-01", text="2023修订第二十八条原文")
        old = self.source.query("公司法", "2024-06-28", "第二十八条")
        new = self.source.query("公司法", "2024-07-03", "第二十八条")
        self.assertEqual(old["status"], "matched")
        self.assertEqual(old["version_label"], "2018年版")
        self.assertEqual(new["version_label"], "2023年修订")
        self.assertEqual(new["enforcement_date"], "2024-07-01")
        self.assertEqual(new["source_name"], "全国人大国家法律法规数据库")

    def test_missing_law_and_missing_date_are_distinct(self) -> None:
        self.register(version_label="2018年版", effective_from="2018-01-01", effective_to="2024-06-30", text="原文")
        self.assertEqual(self.source.query("民法典", "2024-06-28")["status"], "missing_law")
        result = self.source.query("公司法", "2024-07-03", "第三十条")
        self.assertEqual(result["status"], "missing_law")
        result = self.source.query("公司法", "2017-12-31", "第二十八条")
        self.assertEqual(result["status"], "missing_version")
        self.assertIn("available_versions", result)

    def test_official_url_and_verified_flag_are_required(self) -> None:
        with self.assertRaises(ValueError):
            self.register(source_url="https://example.com/law", text="原文")
        with self.assertRaises(ValueError):
            self.register(verified=False, text="原文")

    def test_unconfigured_source_is_explicitly_blocked(self) -> None:
        result = self.source.query("公司法", "2024-06-28", "第二十八条")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "not_configured")
        self.assertEqual(self.source.status()["availability"], "blocked")
        self.assertEqual(self.source.status()["status"], "blocked")

    def test_duplicate_registration_is_idempotent(self) -> None:
        first = self.register(version_label="2018年版", effective_from="2018-01-01", text="原文")
        second = self.register(version_label="2018年版", effective_from="2018-01-01", text="原文")
        self.assertEqual(first["status"], "registered")
        self.assertEqual(second["status"], "duplicate")
        self.assertEqual(self.source.status()["stored_verified_versions"], 1)

    def test_verified_versions_round_trip_through_backup(self) -> None:
        self.register(version_label="2018年版", effective_from="2018-01-01", text="备份原文")
        backup = self.store.export_backup()
        target = Storage(Path(self.temp.name) / "restored.sqlite")
        try:
            counts = target.restore_backup(backup)
            self.assertEqual(counts["law_versions_added"], 1)
            restored = OfficialSourceAdapter(target).query("公司法", "2024-06-28", "第二十八条")
            self.assertEqual(restored["status"], "matched")
            self.assertEqual(restored["text"], "备份原文")
        finally:
            target.close()


if __name__ == "__main__":
    unittest.main()
