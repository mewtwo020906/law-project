"""Contract tests for the S00-S09 planner and local executor."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from research_flow import execute, is_complex, new_steps, plan  # noqa: E402


class ResearchFlowTests(unittest.TestCase):
    def test_short_lookup_skips_unneeded_steps(self) -> None:
        self.assertFalse(is_complex("解除合同"))
        self.assertEqual(plan("解除合同"), ["S00", "S01", "S07", "S08"])
        steps = new_steps("解除合同")
        self.assertEqual([step["status"] for step in steps if step["id"] in {"S03", "S04", "S05", "S06", "S09"}], ["skipped"] * 5)

    def test_complex_question_runs_full_chain_and_records_blockers(self) -> None:
        question = "根据本案材料，分析行政处理的事实依据和法律适用，形成一版带出处的研究意见。"
        self.assertTrue(is_complex(question))
        steps, answer, status = execute(question, {
            "status": "matched",
            "hits": [{"title": "通知", "location": "第1段", "text": "行政处理依据"}],
        }, case_id="case_a")
        self.assertEqual([step["id"] for step in steps], [f"S0{i}" for i in range(10)])
        self.assertEqual(next(step for step in steps if step["id"] == "S03")["status"], "blocked")
        self.assertIn("S00", answer)
        self.assertEqual(status, "completed_with_warnings")

    def test_no_hit_is_explicit_and_does_not_claim_sources(self) -> None:
        steps, answer, status = execute("公司法第二十八条", {"status": "no_hit", "hits": []})
        self.assertEqual(next(step for step in steps if step["id"] == "S01")["status"], "blocked")
        self.assertIn("未找到可靠本地命中", answer)
        self.assertEqual(status, "completed_with_warnings")


if __name__ == "__main__":
    unittest.main()
