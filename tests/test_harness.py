"""顾问 Harness：确定性核算、固定开销、交付件结构。"""
from __future__ import annotations

import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import db, harness, ops_loop, overhead  # noqa: E402


class OverheadMathTest(unittest.TestCase):
    def test_true_breakeven(self):
        # P=1000分, M=400分, f=100分 → M*=300 → BE*=3.33
        r = overhead.true_breakeven(1000, 400, 100)
        self.assertEqual(r["true_margin"], 300)
        self.assertEqual(r["true_breakeven_roi"], round(1000 / 300, 2))

    def test_true_breakeven_none_when_eaten(self):
        r = overhead.true_breakeven(1000, 100, 200)
        self.assertEqual(r["true_margin"], -100)
        self.assertIsNone(r["true_breakeven_roi"])


class HarnessWorkflowTest(unittest.TestCase):
    def setUp(self):
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.tmp_dir = os.path.join(base, "data", f"testdb_h_{os.getpid()}_{id(self)}")
        os.makedirs(self.tmp_dir, exist_ok=True)
        self._old_path = db.DB_PATH
        self._old_deliver = harness.DELIVER_DIR
        db.DB_PATH = os.path.join(self.tmp_dir, "test.db")
        harness.DELIVER_DIR = os.path.join(self.tmp_dir, "deliverables")
        db.init_db()

    def tearDown(self):
        db.DB_PATH = self._old_path
        harness.DELIVER_DIR = self._old_deliver
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_workflow_exports_acceptance(self):
        result = harness.run_workflow(with_agent=False, save=True)
        self.assertEqual([s["id"] for s in result["steps"]], ["roi_board", "advise", "export"])
        pack = result["pack"]
        checks = {a["check"] for a in pack["acceptance"]}
        self.assertIn("data_synced", checks)
        self.assertIn("numbers_from_rules", checks)
        self.assertTrue(os.path.isfile(result["paths"]["md"]))
        self.assertTrue(os.path.isfile(result["paths"]["json"]))
        self.assertTrue(os.path.isfile(result["paths"]["latest_md"]))

    def test_ops_loop_daily(self):
        result = ops_loop.run_daily(
            with_agent=False, do_sync=False, generate_rules=True, save_deliverable=False,
        )
        ids = [s["id"] for s in result["steps"]]
        self.assertEqual(ids, ["sync", "accounting", "rules", "advise", "export"])
        self.assertIn("actions", result["today_actions"])
        self.assertIn("blockers", result)


if __name__ == "__main__":
    unittest.main()
