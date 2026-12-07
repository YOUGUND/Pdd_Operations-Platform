"""今日投产清单：分档规则，以及用临时库验证「店内前三」和掉量。"""
from __future__ import annotations

import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import db, roi_board  # noqa: E402


def _item(**kw):
    base = {
        "qty_y": 0, "qty_prev": 0, "avg7": 0, "is_top3": False,
        "margin": 600, "margin_rate": 60.0, "breakeven_roi": 1.67,
        "floor_price": 500, "has_cost": True, "stock_days": 30,
    }
    base.update(kw)
    return base


class ClassifyTest(unittest.TestCase):
    def test_scale_when_hot_margin_and_stock_ok(self):
        row = roi_board.classify(
            _item(qty_y=20, qty_prev=10, avg7=8, is_top3=True),
            floor=0.15, target=0.35,
        )
        self.assertEqual(row["bucket"], "scale")
        self.assertEqual(row["action"], "ad_roi_down")
        self.assertEqual(row["suggested_roi"], round(1.67 * 0.75, 2))

    def test_tighten_beats_hot(self):
        row = roi_board.classify(
            _item(qty_y=20, qty_prev=20, avg7=10, is_top3=True,
                  margin=100, margin_rate=10, breakeven_roi=10, floor_price=1200),
            floor=0.15, target=0.35,
        )
        self.assertEqual(row["bucket"], "tighten")
        self.assertEqual(row["suggested_roi"], 10)
        self.assertTrue(row["also_hot"])

    def test_pause_when_margin_negative(self):
        row = roi_board.classify(
            _item(qty_y=6, qty_prev=6, avg7=6, margin=-50, margin_rate=-5,
                  breakeven_roi=None, floor_price=1500),
            floor=0.15, target=0.35,
        )
        self.assertEqual(row["bucket"], "tighten")
        self.assertEqual(row["action"], "ad_pause")
        self.assertIsNone(row["suggested_roi"])

    def test_hold_when_stock_short(self):
        row = roi_board.classify(
            _item(qty_y=15, qty_prev=8, avg7=8, is_top3=True, stock_days=2),
            floor=0.15, target=0.35,
        )
        self.assertEqual(row["bucket"], "hold")
        self.assertEqual(row["action"], "")

    def test_hold_when_margin_below_target(self):
        row = roi_board.classify(
            _item(qty_y=12, qty_prev=12, is_top3=True, margin_rate=20, breakeven_roi=5,
                  stock_days=40),
            floor=0.15, target=0.35,
        )
        self.assertEqual(row["bucket"], "hold")

    def test_real_drop_and_one_day_watch(self):
        drop = roi_board.classify(
            _item(qty_y=2, qty_prev=20, avg7=18, is_top3=False),
            floor=0.15, target=0.35,
        )
        watch = roi_board.classify(
            _item(qty_y=8, qty_prev=14, avg7=9, is_top3=False),
            floor=0.15, target=0.35,
        )
        self.assertEqual(drop["bucket"], "drop")
        self.assertEqual(watch["bucket"], "watch")

    def test_surge_from_zero_is_hot_scale(self):
        row = roi_board.classify(
            _item(qty_y=10, qty_prev=0, avg7=0, is_top3=False),
            floor=0.15, target=0.35,
        )
        self.assertEqual(row["bucket"], "scale")
        self.assertIn("放量", row["tags"])

    def test_small_rise_is_not_surge(self):
        self.assertFalse(roi_board.is_surge(9, 1))
        self.assertTrue(roi_board.is_surge(15, 10))
        self.assertTrue(roi_board.is_dod_drop(7, 10))
        self.assertFalse(roi_board.is_dod_drop(8, 10))

    def test_scale_uses_true_be_when_overhead(self):
        row = roi_board.classify(
            _item(qty_y=20, qty_prev=10, avg7=8, is_top3=True,
                  breakeven_roi=1.67, true_breakeven_roi=2.4, overhead_alloc=200),
            floor=0.15, target=0.35,
        )
        self.assertEqual(row["bucket"], "scale")
        self.assertEqual(row["suggested_roi"], round(2.4 * 0.75, 2))

    def test_hold_when_overhead_kills_true_margin(self):
        # BE* 缺失（M*≤0）且有摊销 → 爆款也先守，不加投
        row = roi_board.classify(
            _item(qty_y=20, qty_prev=10, avg7=8, is_top3=True,
                  breakeven_roi=1.67, true_breakeven_roi=None, overhead_alloc=800),
            floor=0.15, target=0.35,
        )
        self.assertEqual(row["bucket"], "hold")


class BoardDbTest(unittest.TestCase):
    def setUp(self):
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.tmp_dir = os.path.join(base, "data", f"testdb_{os.getpid()}_{id(self)}")
        os.makedirs(self.tmp_dir, exist_ok=True)
        self._old_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp_dir, "test.db")
        db.init_db()
        db.set_config("params", '{"platform_fee_rate": 0, "target_margin": 0.35, "min_margin": 0.15}')
        self.a = self._shop("甲店")
        self.b = self._shop("乙店")
        self._goods(1, self.a, "放量款", 2000, 400, 400)
        self._goods(2, self.a, "缺货爆款", 2000, 400, 10)
        self._goods(3, self.a, "稳的前三", 2000, 400, 400)
        self._goods(4, self.a, "单日波动", 2000, 400, 400)
        self._goods(5, self.a, "连续掉量", 2000, 400, 400)
        self._goods(6, self.a, "亏本款", 1000, 900, 100)
        self._goods(7, self.b, "乙店唯一", 2000, 400, 400)
        self._fill()

    def tearDown(self):
        db.DB_PATH = self._old_path
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _shop(self, name: str) -> int:
        return db.execute(
            "INSERT INTO shops(mall_name, status, is_demo, created_at) VALUES(?,?,?,?)",
            (name, "authorized", 0, "2026-01-01T00:00:00"),
        )

    def _goods(self, gid: int, shop: int, name: str, price: int, cost: int, stock: int) -> None:
        db.execute(
            "INSERT INTO goods(goods_id, shop_id, goods_name, goods_sn, price, group_price, "
            "sold_quantity, stock, is_onsale, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (gid, shop, name, f"SKU{gid}", price, price, 0, stock, 1, "2026-01-01T00:00:00"),
        )
        db.execute(
            "INSERT INTO sku_cost(shop_id, sku_code, sku_name, goods_id, cost_price, pack_cost, "
            "ship_cost, source, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (shop, f"SKU{gid}", name, gid, cost, 0, 0, "csv", "2026-01-01T00:00:00"),
        )

    def _order(self, gid: int, shop: int, day: str, qty: int, price: int) -> None:
        db.execute(
            "INSERT INTO orders(order_sn, shop_id, goods_id, goods_name, quantity, order_amount, "
            "pay_amount, refund_amount, order_status, created_time, confirm_time, sync_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (f"{gid}-{day}", shop, gid, "", qty, price * qty, price * qty, 0, 1,
             f"{day} 12:00:00", "", "2026-12-03T00:00:00"),
        )

    def _ad(self, shop: int, day: str, plan_id: int, scene: str, name: str,
            cost: int, gmv: int, impression: int, click: int, orders: int) -> None:
        db.execute(
            "INSERT INTO ad_daily(stat_date, shop_id, plan_id, plan_name, scene, impression, click, "
            "cost, gmv, order_num, sync_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (day, shop, plan_id, name, scene, impression, click, cost, gmv, orders, "2026-12-03T00:00:00"),
        )

    def _fill(self) -> None:
        days7 = ["2026-11-25", "2026-11-26", "2026-11-27", "2026-11-28",
                 "2026-11-29", "2026-11-30", "2026-12-01"]
        plan = {
            1: ([(d, 8) for d in days7[:6]] + [("2026-12-01", 10), ("2026-12-02", 20)], 2000),
            2: ([(d, 8) for d in days7] + [("2026-12-02", 15)], 2000),
            3: ([(d, 12) for d in days7] + [("2026-12-02", 12)], 2000),
            4: ([(d, 8) for d in days7[:6]] + [("2026-12-01", 14), ("2026-12-02", 8)], 2000),
            5: ([(d, 20) for d in days7] + [("2026-12-02", 2)], 2000),
            6: ([("2026-12-01", 8), ("2026-12-02", 8)], 1000),
            7: ([(d, 3) for d in days7] + [("2026-12-02", 3)], 2000),
        }
        shops = {1: self.a, 2: self.a, 3: self.a, 4: self.a, 5: self.a, 6: self.a, 7: self.b}
        for gid, (pairs, price) in plan.items():
            for day, qty in pairs:
                self._order(gid, shops[gid], day, qty, price)

    def test_buckets_and_per_shop_top3(self):
        board = roi_board.build(as_of="2026-12-02")
        self.assertTrue(board["synced"])
        by_name = {r["goods"]: r for r in board["rows"]}
        self.assertEqual(by_name["放量款"]["bucket"], "scale")
        self.assertEqual(by_name["放量款"]["suggested_roi"], 0.94)
        self.assertTrue(by_name["放量款"]["is_top3"])
        self.assertEqual(by_name["缺货爆款"]["bucket"], "hold")
        self.assertEqual(by_name["稳的前三"]["bucket"], "scale")
        self.assertEqual(by_name["单日波动"]["bucket"], "watch")
        self.assertFalse(by_name["单日波动"]["is_top3"])
        self.assertEqual(by_name["连续掉量"]["bucket"], "drop")
        self.assertEqual(by_name["亏本款"]["bucket"], "tighten")
        self.assertEqual(by_name["亏本款"]["suggested_roi"], 10.0)
        self.assertEqual(by_name["乙店唯一"]["bucket"], "scale")
        self.assertTrue(by_name["乙店唯一"]["is_top3"])
        self.assertEqual(board["as_of"], "2026-12-02")
        self.assertEqual(board["prev_day"], "2026-12-01")

    def test_store_panels_shape(self):
        self._ad(self.a, "2026-12-02", 1, "search", "搜索主力", 10000, 25000, 1000, 50, 4)
        self._ad(self.a, "2026-12-02", 2, "scene", "场景拉新", 8000, 5000, 800, 40, 1)
        self._ad(self.a, "2026-12-01", 1, "search", "搜索主力", 9000, 27000, 900, 45, 5)
        board = roi_board.build(as_of="2026-12-02")
        panels = {p["shop"]: p for p in board["store_panels"]}
        a = panels["甲店"]
        self.assertEqual(len(a["trend"]), 30)
        self.assertEqual(a["info"]["plans"], 2)
        self.assertGreaterEqual(a["delivery"]["loss_plans"], 1)
        self.assertIsNotNone(a["roi"]["value"])
        self.assertIsNotNone(a["roi"]["search"])
        self.assertEqual(a["spend"]["cost"], 18000)
        self.assertEqual(a["traffic"]["click"], 90)

    def test_advisor_rule_fallback_without_llm(self):
        from app import advisor
        board = roi_board.build(as_of="2026-12-02")
        out = advisor.advise(board=board)
        self.assertIn(out["source"], {"rules", "rules_fallback", "agent"})
        self.assertTrue(out["priority"])
        self.assertEqual(out["priority"][0]["bucket"], "tighten")

    def test_unsynced_day_suppresses_fake_drops(self):
        for day in ("2026-10-25", "2026-10-26", "2026-10-27", "2026-10-28",
                    "2026-10-29", "2026-10-30", "2026-10-31"):
            self._order(5, self.a, day, 20, 2000)
        board = roi_board.build(as_of="2026-11-01")
        self.assertFalse(board["synced"])
        self.assertEqual(board["rows"], [])


if __name__ == "__main__":
    unittest.main()
