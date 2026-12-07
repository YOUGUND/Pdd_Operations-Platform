"""规则引擎：把「成本 + 销量 + 推广 + 竞品 + 库存」变成可执行、带依据的建议单。

设计原则：
1. 每条建议都必须带「当前值 → 建议值」和「为什么」，运营能一眼判断要不要点；
2. 所有涉及降价的规则都过一遍毛利护栏，击穿 min_margin 的一律不许降；
3. 只生成建议，不自动执行；执行入口在 execution.py，且有二次确认和回滚。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from . import costing, db, params
from .sync import CST, now_iso

STAT_TIME = "COALESCE(NULLIF(o.confirm_time,''), o.created_time)"


def _round_price(fen: int) -> int:
    """价格取整到 0.1 元，避免出现 4.87 这种不好维护的价格。"""
    return max(1, int(round(fen / 10.0)) * 10)


def _round_up_price(fen: int) -> int:
    """涨价方向向上取整，保证向上调之后毛利真的够线。"""
    import math

    return max(1, int(math.ceil(fen / 10.0)) * 10)


def _yuan(fen: int) -> str:
    return f"{(fen or 0) / 100:.2f}"


def _pct(value: float) -> str:
    return f"{value * 100:.1f}%"


# ---------------- 数据准备 ----------------
def _sales_window(shop_id: int | None, start: str, end: str) -> dict[int, dict]:
    where, args = " AND date(" + STAT_TIME + ") BETWEEN ? AND ? ", [start, end]
    if shop_id:
        where += " AND o.shop_id = ?"
        args.append(shop_id)
    rows = db.query(
        f"""SELECT o.goods_id, SUM(o.quantity) AS qty, SUM(o.pay_amount) AS gmv, COUNT(*) AS orders
            FROM orders o WHERE o.goods_id IS NOT NULL {where} GROUP BY o.goods_id""",
        args,
    )
    return {r["goods_id"]: dict(r) for r in rows}


def _ad_by_plan(shop_id: int | None, start: str, end: str) -> list[dict]:
    where, args = " AND date(stat_date) BETWEEN ? AND ? ", [start, end]
    if shop_id:
        where += " AND shop_id = ?"
        args.append(shop_id)
    rows = db.query(
        f"""SELECT plan_id, plan_name, shop_id, SUM(cost) AS cost, SUM(gmv) AS gmv,
                   SUM(click) AS click, SUM(order_num) AS order_num
            FROM ad_daily WHERE 1=1 {where} GROUP BY plan_id, plan_name, shop_id""",
        args,
    )
    out = []
    for r in rows:
        if not r["cost"]:
            continue
        row = dict(r)
        row["roi"] = round((r["gmv"] or 0) / r["cost"], 2)
        out.append(row)
    return out


def _competitor_pressure() -> list[dict]:
    """竞品最新价 + 是否比我们低。"""
    rows = db.query(
        """SELECT c.*, g.goods_name, g.group_price, g.price AS list_price,
                  (SELECT price FROM competitor_daily d WHERE d.competitor_id = c.id
                   ORDER BY stat_date DESC LIMIT 1) AS last_price,
                  (SELECT sales FROM competitor_daily d WHERE d.competitor_id = c.id
                   ORDER BY stat_date DESC LIMIT 1) AS last_sales
           FROM competitors c JOIN goods g ON g.goods_id = c.my_goods_id
           WHERE c.my_goods_id IS NOT NULL AND c.my_goods_id > 0"""
    )
    out = []
    for r in rows:
        mine = r["group_price"] or r["list_price"] or 0
        theirs = r["last_price"] or r["price"] or 0
        if not mine or not theirs:
            continue
        out.append({**dict(r), "mine": mine, "theirs": theirs, "gap_rate": (theirs - mine) / mine})
    return out


def _sell_days(goods_id: int, stock: int, qty_window: int, days: int) -> float | None:
    daily = qty_window / max(days, 1)
    if daily <= 0:
        return None
    return round(stock / daily, 1)


# ---------------- 建议单写入 ----------------
def _upsert(kind: str, shop_id: int | None, target_type: str, target_id: str, target_name: str,
            current: int, suggested: int, reason: str, evidence: dict, impact: dict,
            risk: str, rule_key: str, narrative: str = "") -> str:
    """同一目标同一规则只保留一条待确认建议；已有已确认未执行的就更新数值。"""
    existing = db.query_one(
        "SELECT * FROM proposals WHERE rule_key = ? AND target_id = ? "
        "AND status IN ('pending','approved') ORDER BY id DESC LIMIT 1",
        (rule_key, str(target_id)),
    )
    evidence_json = json.dumps(evidence, ensure_ascii=False)
    impact_json = json.dumps(impact, ensure_ascii=False)
    if existing:
        if existing["current_value"] == current and existing["suggested_value"] == suggested:
            return "skip"
        db.execute(
            """UPDATE proposals SET shop_id=?, target_type=?, target_name=?, current_value=?,
               suggested_value=?, reason=?, evidence=?, narrative=?, est_impact=?, risk=?,
               created_at=? WHERE id = ?""",
            (shop_id, target_type, target_name, current, suggested, reason, evidence_json,
             narrative, impact_json, risk, now_iso(), existing["id"]),
        )
        return "update"
    db.execute(
        """INSERT INTO proposals(kind, shop_id, target_type, target_id, target_name, current_value,
               suggested_value, unit, reason, evidence, narrative, est_impact, risk, status,
               created_at, rule_key)
           VALUES(?,?,?,?,?,?,?,'fen',?,?,?,?,?,'pending',?,?)""",
        (kind, shop_id, target_type, str(target_id), target_name, current, suggested,
         reason, evidence_json, narrative, impact_json, risk, now_iso(), rule_key),
    )
    return "create"


# ---------------- 主流程 ----------------
def generate(shop_id: int | None = None, days: int = 7) -> dict:
    p = params.coerce_rates(params.load())
    today = datetime.now(CST).date()
    end = today.isoformat()
    start = (today - timedelta(days=days - 1)).isoformat()
    prev_end = (today - timedelta(days=days)).isoformat()
    prev_start = (today - timedelta(days=2 * days - 1)).isoformat()

    sales = _sales_window(shop_id, start, end)
    prev_sales = _sales_window(shop_id, prev_start, prev_end)
    costs = costing.cost_map()
    comps = _competitor_pressure()
    plans = _ad_by_plan(shop_id, start, end)

    goods_rows = db.query(
        "SELECT g.*, s.mall_name AS shop_name FROM goods g JOIN shops s ON s.id = g.shop_id "
        "WHERE g.is_onsale = 1" + (" AND g.shop_id = ?" if shop_id else ""),
        ([shop_id] if shop_id else []),
    )
    stats: dict[int, dict] = {}
    created = updated = skipped = 0

    def add(*args, **kwargs):
        nonlocal created, updated, skipped
        result = _upsert(*args, **kwargs)
        if result == "create":
            created += 1
        elif result == "update":
            updated += 1
        else:
            skipped += 1

    for g in goods_rows:
        gid = g["goods_id"]
        cost_row = costs.get(gid)
        if not cost_row:
            continue
        price = g["group_price"] or g["price"] or 0
        if price <= 0:
            continue
        econ = costing.economics(price, cost_row, p)
        sold = sales.get(gid, {"qty": 0, "gmv": 0, "orders": 0})
        prev = prev_sales.get(gid, {"qty": 0, "gmv": 0, "orders": 0})
        sell_days = _sell_days(gid, g["stock"], sold["qty"], days)
        drop_rate = ((sold["qty"] - prev["qty"]) / prev["qty"]) if prev["qty"] else 0.0
        stats[gid] = {**econ, "sold": sold, "prev": prev, "sell_days": sell_days,
                      "drop_rate": drop_rate, "name": g["goods_name"]}

        # 规则 1：毛利率击穿最低线 → 提价（单次不超过调价上限，差得太多就分批）
        if econ["margin_rate"] / 100 < p["min_margin"]:
            need = econ["floor_price"] or (price + 10)
            cap_price = _round_price(price * (1 + p["max_price_delta"]))
            if cap_price <= price:
                continue
            target = max(min(_round_up_price(need), cap_price), price + 1)
            gap = (target - price) / price
            remaining = max(0.0, (need - target) / target)
            still_below = costing.economics(target, cost_row, p)["margin_rate"] / 100 < p["min_margin"]
            add(
                "price", g["shop_id"], "goods", str(gid), g["goods_name"], price, target,
                f"毛利率 {econ['margin_rate']}% 低于最低线 {p['min_margin']*100:.0f}%，"
                f"每单只赚 {_yuan(econ['margin'])} 元，建议先上调 {gap*100:.1f}%"
                + (f"，距保本价还差 {remaining*100:.0f}%，需分批调整" if still_below else ""),
                {"price": price, "cost": econ["cost"], "fee": econ["fee"], "margin": econ["margin"],
                 "margin_rate": econ["margin_rate"], "floor_price": need,
                 "target_price": econ["target_price"], "sold": sold, "sell_days": sell_days,
                 "still_below_floor": still_below},
                {"margin_after": round((target - econ["cost"] - target * p["platform_fee_rate"]) / target * 100, 2),
                 "per_order_delta": target - price,
                 "note": (f"距保本价还差 {remaining*100:.0f}%" if still_below else "一步到位")},
                "high" if still_below else "medium",
                "margin_below_floor",
            )

        # 规则 2：竞品明显更低 + 我方销量下滑 → 跟价（毛利允许时）
        for c in comps:
            if c["my_goods_id"] != gid:
                continue
            if c["gap_rate"] > -0.05 or drop_rate > -0.10:
                continue
            new_price = _round_up_price(price * (1 + max(c["gap_rate"], -p["max_price_delta"])))
            new_price = max(new_price, econ["floor_price"])
            if new_price >= price or new_price <= econ["floor_price"]:
                break
            new_econ = costing.economics(new_price, cost_row, p)
            if new_econ["margin_rate"] / 100 < p["min_margin"]:
                break
            add(
                "price", g["shop_id"], "goods", str(gid), g["goods_name"], price, new_price,
                f"竞品「{c['title']}」低 {abs(c['gap_rate'])*100:.1f}%，我方 {days} 天销量下滑 "
                f"{abs(drop_rate)*100:.0f}%，跟价后毛利率仍有 {new_econ['margin_rate']}%",
                {"competitor": c["title"], "their_price": c["theirs"], "mine": price,
                 "gap_rate": round(c["gap_rate"] * 100, 2), "drop_rate": round(drop_rate * 100, 1),
                 "sold": sold, "prev": prev, "margin_after": new_econ["margin_rate"]},
                {"margin_after": new_econ["margin_rate"], "per_order_delta": new_price - price,
                 "note": "跟价保量，注意别击穿保本价"},
                "medium", "competitor_undercut",
            )
            break

        # 规则 3：库存压力 → 降价清库（仅当毛利充足）
        if sell_days and sell_days > p["stock_high_days"] and econ["margin_rate"] / 100 > p["target_margin"]:
            new_price = _round_price(price * 0.97)
            new_price = max(new_price, econ["floor_price"])
            if new_price < price:
                new_econ = costing.economics(new_price, cost_row, p)
                add(
                    "price", g["shop_id"], "goods", str(gid), g["goods_name"], price, new_price,
                    f"库存 {g['stock']} 件、可售 {sell_days:.0f} 天，周转过慢，建议小幅降价清库",
                    {"stock": g["stock"], "sell_days": sell_days, "margin_before": econ["margin_rate"],
                     "margin_after": new_econ["margin_rate"]},
                    {"margin_after": new_econ["margin_rate"], "per_order_delta": new_price - price},
                    "low", "overstock",
                )
        # 规则 4：库存告急 → 提价降温，别把库存卖穿
        if sell_days and sell_days < p["stock_low_days"] and drop_rate >= -0.05:
            new_price = _round_price(price * 1.03)
            new_econ = costing.economics(new_price, cost_row, p)
            add(
                "price", g["shop_id"], "goods", str(gid), g["goods_name"], price, new_price,
                f"可售仅 {sell_days:.0f} 天，建议小幅提价降低出货速度，等补货到位",
                {"stock": g["stock"], "sell_days": sell_days, "margin_after": new_econ["margin_rate"]},
                {"margin_after": new_econ["margin_rate"], "per_order_delta": new_price - price},
                "medium", "stockout_guard",
            )

    # 规则 5：推广 ROI 低于保本 ROI → 降出价
    # 计划没有商品映射时，用店铺加权毛利率估一个保本 ROI
    shop_breakeven = _shop_breakeven(stats)
    units = {r["unit_id"]: dict(r) for r in db.query("SELECT * FROM ad_targets WHERE unit_id > 0")}
    for plan in plans:
        if plan["cost"] < 20000:  # 花费低于 200 元不动，避免噪声
            continue
        breakeven = shop_breakeven
        unit = None
        for u in units.values():
            if u["plan_id"] == plan["plan_id"] and u["shop_id"] == plan["shop_id"]:
                unit = u
                if u["goods_id"] and u["goods_id"] in stats and stats[u["goods_id"]]["breakeven_roi"]:
                    breakeven = stats[u["goods_id"]]["breakeven_roi"]
                break
        if not breakeven or plan["roi"] >= breakeven:
            continue
        if not unit or not unit["bid"]:
            continue  # 没有单元/出价数据时不出建议，避免瞎指挥
        import math

        factor = max(1 - p["max_bid_delta"], min(0.95, plan["roi"] / breakeven))
        # 出价向下调整时向上取整，保证幅度不会因为四舍五入超过上限
        new_bid = max(1, int(math.ceil(unit["bid"] * factor)))
        if new_bid >= unit["bid"]:
            continue
        add(
            "ad_bid", plan["shop_id"], "unit", str(unit["unit_id"]), unit["unit_name"] or plan["plan_name"],
            unit["bid"], new_bid,
            f"计划 ROI {plan['roi']} 低于保本 ROI {breakeven}，近 {days} 天花费 {_yuan(plan['cost'])} 元，"
            f"建议出价下调 {(1 - new_bid / unit['bid']) * 100:.0f}%",
            {"plan": plan["plan_name"], "roi": plan["roi"], "breakeven_roi": breakeven,
             "cost": plan["cost"], "gmv": plan["gmv"], "bid": unit["bid"]},
            {"roi_after_est": round(plan["roi"] * (unit["bid"] / new_bid), 2),
             "cost_saving_est": int(plan["cost"] * (1 - new_bid / unit["bid"]))},
            "medium" if plan["roi"] > breakeven * 0.7 else "high",
            "ad_roi_below_breakeven",
        )

    return {"ok": True, "created": created, "updated": updated, "skipped": skipped,
            "range": [start, end], "scanned_goods": len(stats)}


def _shop_breakeven(stats: dict[int, dict]) -> float | None:
    vals = [s["breakeven_roi"] for s in stats.values() if s.get("breakeven_roi")]
    if not vals:
        return None
    return round(sum(vals) / len(vals), 2)


def list_proposals(status: str = "pending", shop_id: int | None = None, limit: int = 100) -> dict:
    where, args = " WHERE 1=1 ", []
    if status and status != "all":
        where += " AND p.status = ?"
        args.append(status)
    if shop_id:
        where += " AND p.shop_id = ?"
        args.append(shop_id)
    rows = db.query(
        f"""SELECT p.*, s.mall_name AS shop_name FROM proposals p
            LEFT JOIN shops s ON s.id = p.shop_id {where}
            ORDER BY CASE p.risk WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, p.id DESC
            LIMIT ?""",
        [*args, limit],
    )
    out = []
    for r in rows:
        item = dict(r)
        for key in ("evidence", "est_impact"):
            try:
                item[key] = json.loads(item[key]) if item[key] else {}
            except ValueError:
                item[key] = {}
        out.append(item)
    counts = {r["status"]: r["n"] for r in db.query(
        "SELECT status, COUNT(*) AS n FROM proposals GROUP BY status")}
    return {"rows": out, "counts": counts}
