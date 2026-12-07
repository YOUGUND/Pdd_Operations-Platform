"""决策链路的单元测试：单位经济、护栏、签名、执行层拦截。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import costing, db, execution, jst, params, rules  # noqa: E402


class EconomicsTest(unittest.TestCase):
    def test_margin_and_breakeven(self):
        cost = {"cost_price": 400, "pack_cost": 50, "ship_cost": 50}
        econ = costing.economics(1000, cost, {"platform_fee_rate": 0.006, "target_margin": 0.35,
                                              "min_margin": 0.15})
        self.assertEqual(econ["cost"], 500)
        self.assertEqual(econ["fee"], 6)
        self.assertEqual(econ["margin"], 494)
        self.assertEqual(econ["margin_rate"], 49.4)
        self.assertEqual(econ["breakeven_roi"], 2.02)  # 1000 / 494

    def test_floor_and_target_price(self):
        cost = {"cost_price": 500, "pack_cost": 0, "ship_cost": 0}
        econ = costing.economics(1000, cost, {"platform_fee_rate": 0.0, "target_margin": 0.5,
                                              "min_margin": 0.2})
        self.assertEqual(econ["floor_price"], 625)   # 500 / 0.8
        self.assertEqual(econ["target_price"], 1000)  # 500 / 0.5 == 1000

    def test_negative_margin_has_no_breakeven(self):
        econ = costing.economics(500, {"cost_price": 600, "pack_cost": 0, "ship_cost": 0},
                                 {"platform_fee_rate": 0.0, "target_margin": 0.35, "min_margin": 0.15})
        self.assertLess(econ["margin"], 0)
        self.assertIsNone(econ["breakeven_roi"])


class GuardParamsTest(unittest.TestCase):
    def test_min_margin_never_above_target(self):
        cfg = params.coerce_rates({"platform_fee_rate": 5, "target_margin": 0.4, "min_margin": 0.9,
                                   "max_price_delta": 9, "max_bid_delta": 9})
        self.assertLessEqual(cfg["min_margin"], cfg["target_margin"])
        self.assertLessEqual(cfg["platform_fee_rate"], 0.2)
        self.assertLessEqual(cfg["max_price_delta"], 0.3)

    def test_defaults_sane(self):
        cfg = params.coerce_rates(dict(params.DEFAULTS))
        self.assertLess(cfg["min_margin"], cfg["target_margin"])
        self.assertGreater(cfg["target_margin"], 0)


class RoundingTest(unittest.TestCase):
    def test_price_rounding(self):
        self.assertEqual(rules._round_price(2874), 2870)
        self.assertEqual(rules._round_up_price(2874), 2880)

    def test_up_rounding_is_not_below_input(self):
        for value in (1001, 1004, 999, 12345):
            self.assertGreaterEqual(rules._round_up_price(value), value)


class JstSignTest(unittest.TestCase):
    def test_sign_stable_and_hex(self):
        sig = jst.sign("sku.query", "pid", "pkey", {"page_index": 1, "page_size": 100})
        self.assertEqual(len(sig), 32)
        self.assertEqual(sig, sig.lower())
        self.assertEqual(sig, jst.sign("sku.query", "pid", "pkey", {"page_size": 100, "page_index": 1}))


class ExecutionGuardTest(unittest.TestCase):
    """用临时数据库验证：击穿毛利护栏的改价必须被执行层拦住。"""

    def setUp(self):
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        # 不用 tempfile.mkdtemp：它创建 0700 的目录，在 Windows 沙箱下会读不了
        self.tmp_dir = os.path.join(base, "data", f"testdb_{os.getpid()}_{id(self)}")
        os.makedirs(self.tmp_dir, exist_ok=True)
        self._old_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp_dir, "test.db")
        db.init_db()
        self.shop_id = db.execute(
            "INSERT INTO shops(mall_name, status, is_demo, created_at) VALUES(?,?,?,?)",
            ("测试店", "authorized", 0, "2026-01-01T00:00:00"),
        )
        db.execute(
            "INSERT INTO goods(goods_id, shop_id, goods_name, goods_sn, price, group_price, "
            "sold_quantity, stock, is_onsale, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (1001, self.shop_id, "测试商品", "SKU1", 1000, 1000, 10, 100, 1, "2026-01-01T00:00:00"),
        )
        db.execute(
            "INSERT INTO sku_cost(shop_id, sku_code, sku_name, goods_id, cost_price, pack_cost, "
            "ship_cost, source, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (self.shop_id, "SKU1", "测试商品", 1001, 600, 0, 0, "csv", "2026-01-01T00:00:00"),
        )
        db.set_config("params", '{"platform_fee_rate": 0.0, "min_margin": 0.15, '
                                '"max_price_delta": 0.05, "exec_mode": "dry_run"}')

    def tearDown(self):
        db.DB_PATH = self._old_path
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _proposal(self, current: int, suggested: int) -> int:
        return db.execute(
            """INSERT INTO proposals(kind, shop_id, target_type, target_id, target_name,
                   current_value, suggested_value, unit, reason, evidence, est_impact, risk,
                   status, created_at, rule_key)
               VALUES('price',?,'goods','1001','测试商品',?,?,'fen','test','{}','{}','high',
                      'pending','2026-01-01T00:00:00','test_rule')""",
            (self.shop_id, current, suggested),
        )

    def test_price_below_floor_blocked(self):
        # 成本改成 9.00（毛利已不达标），再降 2% 到 9.80，虽然幅度合规但击穿毛利底线，必须被拦
        db.execute("UPDATE sku_cost SET cost_price = 900 WHERE goods_id = 1001")
        pid = self._proposal(1000, 980)
        with self.assertRaises(execution.ExecError) as ctx:
            execution.execute(pid, "tester", mode="dry_run")
        self.assertIn("低于最低线", ctx.exception.message)

    def test_price_over_delta_blocked(self):
        pid = self._proposal(1000, 1200)  # +20% 超过单次 5%
        with self.assertRaises(execution.ExecError) as ctx:
            execution.execute(pid, "tester", mode="dry_run")
        self.assertIn("超过单次上限", ctx.exception.message)

    def test_upward_fix_below_floor_allowed(self):
        # 本来就是亏的，往好的方向上调（虽然还没到线）应该放行，只做提示
        db.execute("UPDATE sku_cost SET cost_price = 900 WHERE goods_id = 1001")
        pid = self._proposal(1000, 1050)
        result = execution.execute(pid, "tester", mode="dry_run")
        self.assertTrue(result["dry_run"])

    def test_dry_run_records_and_does_not_call_api(self):
        pid = self._proposal(1000, 1050)
        result = execution.execute(pid, "tester", mode="dry_run")
        self.assertTrue(result["dry_run"])
        row = db.query_one("SELECT * FROM executions WHERE proposal_id = ?", (pid,))
        self.assertEqual(row["status"], "success")
        self.assertEqual(row["dry_run"], 1)
        prop = db.query_one("SELECT status, decided_by FROM proposals WHERE id = ?", (pid,))
        self.assertEqual(prop["status"], "executed")
        self.assertEqual(prop["decided_by"], "tester")

    def test_rollback_marks_proposal(self):
        pid = self._proposal(1000, 1050)
        execution.execute(pid, "tester", mode="dry_run")
        row = db.query_one("SELECT * FROM executions WHERE proposal_id = ?", (pid,))
        execution.rollback(row["id"], "tester")
        prop = db.query_one("SELECT status FROM proposals WHERE id = ?", (pid,))
        self.assertEqual(prop["status"], "rolled_back")


if __name__ == "__main__":
    unittest.main()
