"""业务接口层：概览、日报周报、推广复盘、商品、竞品、设置、鉴权。

约定：所有金额出参单位为「分」，由前端统一换算成元；日期为北京时间。
"""
from __future__ import annotations

import csv
import io
import json
import secrets
from datetime import date, datetime, timedelta

from . import auth, db, demo, pdd_api
from .pdd_api import PddError
from .sync import CST, run_sync, now_iso

STAT_TIME = "COALESCE(NULLIF(o.confirm_time,''), o.created_time)"
VALID_ORDER = "o.order_status IS NOT NULL"


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "bad_request"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


# ---------------- 参数与工具 ----------------
def parse_date(value: str | None, default: date) -> date:
    if not value:
        return default
    try:
        return datetime.strptime(value[:10], "%Y-%m-%d").date()
    except ValueError:
        raise ApiError(f"日期格式不正确：{value}")


def range_params(q: dict, default_days: int = 7) -> tuple[str, str]:
    today = datetime.now(CST).date()
    end = parse_date(q.get("end"), today)
    start = parse_date(q.get("start"), end - timedelta(days=default_days - 1))
    if start > end:
        raise ApiError("开始日期不能晚于结束日期")
    if (end - start).days > 400:
        raise ApiError("单次查询范围不要超过 400 天")
    return start.isoformat(), end.isoformat()


def shop_filter(q: dict, alias: str = "o") -> tuple[str, list]:
    raw = q.get("shop")
    if raw in (None, "", "all", "0"):
        return "", []
    try:
        shop_id = int(raw)
    except ValueError:
        raise ApiError("shop 参数不正确")
    return f" AND {alias}.shop_id = ? ", [shop_id]


def date_filter(start: str, end: str, alias: str = "o") -> tuple[str, list]:
    col = STAT_TIME if alias == "o" else f"{alias}.stat_date"
    return f" AND date({col}) BETWEEN ? AND ? ", [start, end]


def yuan(fen: int) -> float:
    return round((fen or 0) / 100.0, 2)


# ---------------- 核心指标 ----------------
def sales_metrics(start: str, end: str, shop_id: int | None) -> dict:
    where, args = date_filter(start, end)
    if shop_id:
        where += " AND o.shop_id = ?"
        args.append(shop_id)
    row = db.query_one(
        f"""SELECT COUNT(*) AS orders,
                   COALESCE(SUM(o.pay_amount),0) AS gmv,
                   COALESCE(SUM(o.refund_amount),0) AS refunds,
                   COALESCE(SUM(o.quantity),0) AS qty,
                   COALESCE(SUM(CASE WHEN o.after_sales=1 THEN 1 ELSE 0 END),0) AS after_sales
            FROM orders o WHERE 1=1 {where}""",
        args,
    )
    orders = row["orders"] or 0
    gmv = row["gmv"] or 0
    return {
        "orders": orders,
        "gmv": gmv,
        "refunds": row["refunds"] or 0,
        "qty": row["qty"] or 0,
        "after_sales": row["after_sales"] or 0,
        "aov": int(gmv / orders) if orders else 0,
        "refund_rate": round((row["refunds"] or 0) / gmv * 100, 2) if gmv else 0.0,
    }


def ad_metrics(start: str, end: str, shop_id: int | None) -> dict:
    where, args = " AND date(stat_date) BETWEEN ? AND ? ", [start, end]
    if shop_id:
        where += " AND shop_id = ?"
        args.append(shop_id)
    row = db.query_one(
        f"""SELECT COALESCE(SUM(cost),0) AS cost, COALESCE(SUM(gmv),0) AS gmv,
                   COALESCE(SUM(impression),0) AS impression, COALESCE(SUM(click),0) AS click,
                   COALESCE(SUM(order_num),0) AS order_num
            FROM ad_daily WHERE 1=1 {where}""",
        args,
    )
    cost = row["cost"] or 0
    gmv = row["gmv"] or 0
    return {
        "cost": cost,
        "gmv": gmv,
        "roi": round(gmv / cost, 2) if cost else 0.0,
        "impression": row["impression"] or 0,
        "click": row["click"] or 0,
        "ctr": round((row["click"] or 0) / row["impression"] * 100, 2) if row["impression"] else 0.0,
        "cpc": round(cost / row["click"] / 100, 3) if row["click"] else 0.0,
        "order_num": row["order_num"] or 0,
    }


def daily_series(start: str, end: str, shop_id: int | None) -> list[dict]:
    where, args = date_filter(start, end)
    if shop_id:
        where += " AND o.shop_id = ?"
        args.append(shop_id)
    rows = db.query(
        f"""SELECT date({STAT_TIME}) AS d, COUNT(*) AS orders,
                   COALESCE(SUM(o.pay_amount),0) AS gmv,
                   COALESCE(SUM(o.refund_amount),0) AS refunds
            FROM orders o WHERE 1=1 {where} GROUP BY d""",
        args,
    )
    sales = {r["d"]: r for r in rows}

    awhere, aargs = " AND date(stat_date) BETWEEN ? AND ? ", [start, end]
    if shop_id:
        awhere += " AND shop_id = ?"
        aargs.append(shop_id)
    ad_rows = db.query(
        f"""SELECT stat_date AS d, SUM(cost) AS cost, SUM(gmv) AS gmv
            FROM ad_daily WHERE 1=1 {awhere} GROUP BY stat_date""",
        aargs,
    )
    ads = {r["d"]: r for r in ad_rows}

    out = []
    day = date.fromisoformat(start)
    end_day = date.fromisoformat(end)
    while day <= end_day:
        key = day.isoformat()
        s = sales.get(key)
        a = ads.get(key)
        gmv = s["gmv"] if s else 0
        cost = a["cost"] if a else 0
        ad_gmv = a["gmv"] if a else 0
        out.append({
            "date": key,
            "gmv": gmv,
            "orders": s["orders"] if s else 0,
            "refunds": s["refunds"] if s else 0,
            "ad_cost": cost,
            "ad_gmv": ad_gmv,
            "roi": round(ad_gmv / cost, 2) if cost else 0.0,
        })
        day += timedelta(days=1)
    return out


def compare_block(start: str, end: str, shop_id: int | None) -> dict:
    span = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    prev_end = date.fromisoformat(start) - timedelta(days=1)
    prev_start = prev_end - timedelta(days=span - 1)
    cur = sales_metrics(start, end, shop_id)
    prev = sales_metrics(prev_start.isoformat(), prev_end.isoformat(), shop_id)
    cur_ad = ad_metrics(start, end, shop_id)
    prev_ad = ad_metrics(prev_start.isoformat(), prev_end.isoformat(), shop_id)

    def delta(a, b):
        if not b:
            return None
        return round((a - b) / b * 100, 1)

    return {
        "prev_range": [prev_start.isoformat(), prev_end.isoformat()],
        "gmv": {"value": cur["gmv"], "prev": prev["gmv"], "delta": delta(cur["gmv"], prev["gmv"])},
        "orders": {"value": cur["orders"], "prev": prev["orders"], "delta": delta(cur["orders"], prev["orders"])},
        "aov": {"value": cur["aov"], "prev": prev["aov"], "delta": delta(cur["aov"], prev["aov"])},
        "ad_cost": {"value": cur_ad["cost"], "prev": prev_ad["cost"], "delta": delta(cur_ad["cost"], prev_ad["cost"])},
        "roi": {"value": cur_ad["roi"], "prev": prev_ad["roi"], "delta": delta(cur_ad["roi"], prev_ad["roi"])},
        "refund_rate": {"value": cur["refund_rate"], "prev": prev["refund_rate"], "delta": None},
    }


def by_store(start: str, end: str, shop_id: int | None) -> list[dict]:
    where, args = date_filter(start, end)
    if shop_id:
        where += " AND o.shop_id = ?"
        args.append(shop_id)
    rows = db.query(
        f"""SELECT o.shop_id, s.mall_name, COUNT(*) AS orders,
                   COALESCE(SUM(o.pay_amount),0) AS gmv,
                   COALESCE(SUM(o.refund_amount),0) AS refunds
            FROM orders o JOIN shops s ON s.id = o.shop_id
            WHERE 1=1 {where} GROUP BY o.shop_id ORDER BY gmv DESC""",
        args,
    )
    return [{
        "shop_id": r["shop_id"], "shop_name": r["mall_name"], "orders": r["orders"],
        "gmv": r["gmv"], "refunds": r["refunds"],
        "aov": int(r["gmv"] / r["orders"]) if r["orders"] else 0,
    } for r in rows]


def top_goods(start: str, end: str, shop_id: int | None, limit: int = 8) -> list[dict]:
    where, args = date_filter(start, end)
    if shop_id:
        where += " AND o.shop_id = ?"
        args.append(shop_id)
    rows = db.query(
        f"""SELECT o.goods_id, o.goods_name, SUM(o.quantity) AS qty,
                   SUM(o.pay_amount) AS gmv, COUNT(*) AS orders
            FROM orders o WHERE 1=1 {where}
            GROUP BY o.goods_id ORDER BY gmv DESC LIMIT ?""",
        args + [limit],
    )
    return [{"goods_id": r["goods_id"], "goods_name": r["goods_name"], "qty": r["qty"],
             "gmv": r["gmv"], "orders": r["orders"]} for r in rows]


# ---------------- 预警 ----------------
def computed_alerts(shop_id: int | None = None) -> list[dict]:
    today = datetime.now(CST).date()
    end = today.isoformat()
    start7 = (today - timedelta(days=6)).isoformat()
    alerts: list[dict] = []

    sfx, sargs = ("", []) if not shop_id else (" AND g.shop_id = ? ", [shop_id])
    goods = db.query(
        f"""SELECT g.goods_id, g.goods_name, g.stock, g.price, g.group_price,
                   COALESCE((SELECT SUM(o.quantity) FROM orders o
                             WHERE o.goods_id = g.goods_id AND date({STAT_TIME}) BETWEEN ? AND ?),0) AS qty7
            FROM goods g WHERE g.is_onsale = 1 {sfx}""",
        [start7, end] + sargs,
    )
    for g in goods:
        daily = (g["qty7"] or 0) / 7.0
        if daily <= 0:
            continue
        days = g["stock"] / daily
        if days < 10:
            level = "danger" if days < 5 else "warn"
            alerts.append({
                "level": level, "kind": "stock",
                "title": f"「{g['goods_name']}」可售仅 {days:.0f} 天",
                "detail": f"近 7 天日均出货 {daily:.0f} 件，当前库存 {g['stock']} 件，建议尽快补货。",
            })

    awhere, aargs = " AND date(stat_date) >= ? ", [(today - timedelta(days=6)).isoformat()]
    if shop_id:
        awhere += " AND shop_id = ?"
        aargs.append(shop_id)
    plans = db.query(
        f"""SELECT plan_name, SUM(cost) AS cost, SUM(gmv) AS gmv, AVG(cost) AS avg_cost
            FROM ad_daily WHERE cost > 0 {awhere} GROUP BY plan_name HAVING cost > 0""",
        aargs,
    )
    for p in plans:
        roi = (p["gmv"] or 0) / (p["cost"] or 1)
        if roi < 2 and p["cost"] > 50000:
            alerts.append({
                "level": "warn", "kind": "roi",
                "title": f"计划「{p['plan_name']}」近 7 天 ROI 仅 {roi:.2f}",
                "detail": f"花费 {yuan(p['cost']):,.0f} 元，产出 {yuan(p['gmv']):,.0f} 元，建议下调出价或换人群。",
            })

    comps = db.query("SELECT * FROM competitors WHERE my_goods_id IS NOT NULL AND my_goods_id > 0")
    price_alerts = 0
    for c in comps:
        if price_alerts >= 3:
            break
        g = db.query_one("SELECT goods_name, group_price, price FROM goods WHERE goods_id = ?", (c["my_goods_id"],))
        if not g:
            continue
        mine = g["group_price"] or g["price"]
        if c["price"] < mine:
            gap = mine - c["price"]
            ratio = gap / mine * 100 if mine else 0
            price_alerts += 1
            alerts.append({
                "level": "warn" if ratio >= 3 else "info", "kind": "price",
                "title": f"「{c['title']}」比我方低 {yuan(gap):,.2f} 元",
                "detail": f"竞品 {yuan(c['price'])} 元 / 我方 {yuan(mine)} 元（{g['goods_name']}），价差 {ratio:.1f}%。",
            })
    order = {"danger": 0, "warn": 1, "info": 2}
    alerts.sort(key=lambda a: order.get(a["level"], 3))
    return alerts[:12]


# ---------------- 各页面数据 ----------------
def overview(q: dict) -> dict:
    start, end = range_params(q, 7)
    shop_id = int(q["shop"]) if str(q.get("shop", "")).isdigit() and int(q.get("shop") or 0) else None
    return {
        "range": [start, end],
        "metrics": sales_metrics(start, end, shop_id),
        "ad": ad_metrics(start, end, shop_id),
        "compare": compare_block(start, end, shop_id),
        "series": daily_series(start, end, shop_id),
        "by_store": by_store(start, end, shop_id),
        "top_goods": top_goods(start, end, shop_id, 6),
        "alerts": computed_alerts(shop_id),
        "stores": [dict(r) for r in db.query("SELECT id, mall_name, is_demo, status FROM shops ORDER BY id")],
        "sync": [dict(r) for r in db.query(
            "SELECT * FROM sync_logs ORDER BY id DESC LIMIT 5")],
    }


def report(q: dict) -> dict:
    start, end = range_params(q, 7)
    shop_id = int(q["shop"]) if str(q.get("shop", "")).isdigit() and int(q.get("shop") or 0) else None
    series = daily_series(start, end, shop_id)
    for row in series:
        row["aov"] = int(row["gmv"] / row["orders"]) if row["orders"] else 0
        row["refund_rate"] = round(row["refunds"] / row["gmv"] * 100, 2) if row["gmv"] else 0.0
    span = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    return {
        "range": [start, end],
        "days": span,
        "summary": sales_metrics(start, end, shop_id),
        "ad": ad_metrics(start, end, shop_id),
        "compare": compare_block(start, end, shop_id),
        "series": series,
        "by_store": by_store(start, end, shop_id),
        "top_goods": top_goods(start, end, shop_id, 10),
        "weekly": weekly_totals(8),
    }


def weekly_totals(weeks: int = 8) -> list[dict]:
    end = datetime.now(CST).date()
    out = []
    for i in range(weeks - 1, -1, -1):
        w_end = end - timedelta(days=i * 7)
        w_start = w_end - timedelta(days=6)
        m = sales_metrics(w_start.isoformat(), w_end.isoformat(), None)
        a = ad_metrics(w_start.isoformat(), w_end.isoformat(), None)
        out.append({
            "label": f"{w_start:%m/%d}-{w_end:%m/%d}", "start": w_start.isoformat(),
            "end": w_end.isoformat(), "gmv": m["gmv"], "orders": m["orders"],
            "ad_cost": a["cost"], "roi": a["roi"],
        })
    return out


def ad_review(q: dict) -> dict:
    """推广复盘：成交口径为入库的净交易额；对照商品保本 ROI 看盈亏。"""
    from . import costing as costing_mod
    from . import overhead as overhead_mod
    from . import params as params_mod

    start, end = range_params(q, 7)
    shop_id = int(q["shop"]) if str(q.get("shop", "")).isdigit() and int(q.get("shop") or 0) else None
    where, args = " AND date(stat_date) BETWEEN ? AND ? ", [start, end]
    if shop_id:
        where += " AND shop_id = ?"
        args.append(shop_id)
    # 唯一键=商品ID（文件入库时 plan_id=goods_id），不要按名称聚合
    plans = db.query(
        f"""SELECT plan_id,
                   MAX(plan_name) AS plan_name,
                   MAX(scene) AS scene,
                   SUM(cost) AS cost, SUM(gmv) AS gmv,
                   SUM(impression) AS impression, SUM(click) AS click, SUM(order_num) AS order_num
            FROM ad_daily WHERE 1=1 {where}
            GROUP BY plan_id
            ORDER BY cost DESC""",
        args,
    )
    costs = costing_mod.cost_map()
    param = params_mod.coerce_rates(params_mod.load())
    # 订单规格加权：商家编码-规格维度 ↔ 商品编码，避免一链多 SKU 用错成本
    order_mix = costing_mod.economics_by_order_mix(start, end, shop_id, param)
    # 文件源里 plan_id = 商品ID；也兼容 goods 表名
    goods_meta = {
        int(r["goods_id"]): dict(r)
        for r in db.query(
            "SELECT goods_id, goods_name, goods_sn, group_price, price, shop_id FROM goods"
        )
    }
    alloc = overhead_mod.allocation_map(end)

    plan_rows = []
    for p in plans:
        cost, gmv = p["cost"] or 0, p["gmv"] or 0  # gmv 字段已按净交易额入库
        roi = round(gmv / cost, 2) if cost else 0.0
        gid = int(p["plan_id"] or 0)
        meta = goods_meta.get(gid) or {}
        mix = order_mix.get(gid)
        cost_row = None
        if mix:
            eco = mix
            has_cost = True
            price = mix.get("price") or 0
            cost_row = mix.get("cost_row")
            cost_source = "order_mix"
        else:
            price = meta.get("group_price") or meta.get("price") or 0
            cost_row = costs.get(gid)
            has_cost = bool(cost_row) and bool(price)
            eco = costing_mod.economics(price, cost_row, param) if has_cost else {
                "has_cost": False, "margin": 0, "margin_rate": None, "breakeven_roi": None,
            }
            cost_source = "goods_sn" if has_cost else None
        sid = meta.get("shop_id")
        a = alloc.get(sid) or {}
        true_be = None
        be = eco.get("breakeven_roi") if has_cost else None
        if has_cost and be and a.get("has_overhead"):
            tb = overhead_mod.true_breakeven(price, eco["margin"], a.get("per_unit_fen") or 0)
            true_be = tb.get("true_breakeven_roi")
        # 拆开算：货本毛利贡献 / 推广花费 / 推广后净贡献
        # 净贡献 = 净成交×毛利率 − 花费；毛利率优先用订单规格销量加权
        est_gross = None
        est_profit = None
        if has_cost and eco.get("margin_rate") is not None:
            est_gross = int(round(gmv * (eco["margin_rate"] / 100.0)))
            est_profit = int(est_gross - cost)
        if cost_row:
            unit_cost = (cost_row.get("cost_price") or 0) + (cost_row.get("pack_cost") or 0) + (
                cost_row.get("ship_cost") or 0)
        else:
            unit_cost = eco.get("cost") or 0
        status = "no_cost"
        status_label = "缺成本"
        if has_cost:
            if cost <= 0:
                status, status_label = "idle", "无花费"
            elif not be or (eco.get("margin") or 0) <= 0:
                status, status_label = "loss", "成本倒挂"
            elif roi < be:
                status, status_label = "loss", "亏钱"
            elif true_be is not None and roi < true_be:
                status, status_label = "thin", "过单件保本未过真保本"
            elif roi < (true_be or be) * 1.05:
                status, status_label = "edge", "贴着保本"
            else:
                status, status_label = "profit", "赚钱"
        # 推广唯一键=商品ID：名称用链接标题；编码用订单主销规格或成本行
        display_name = meta.get("goods_name") or p["plan_name"] or (str(gid) if gid else "未命名")
        goods_sn = (meta.get("goods_sn") or "").strip() or None
        cost_sku = None
        if mix:
            cost_sku = mix.get("cost_sku")
        elif cost_row:
            cost_sku = cost_row.get("sku_code")
        code_label = None
        if cost_row:
            code_label = (cost_row.get("sku_name") or cost_row.get("sku_code") or "").strip() or None
        if mix and mix.get("mix_skus", 0) > 1:
            code_label = (
                f"{cost_sku} 等{mix['mix_skus']}规格" if cost_sku else f"{mix['mix_skus']}规格混合"
            )
        plan_rows.append({
            "plan_id": p["plan_id"], "plan_name": display_name,
            "goods_id": gid or None, "goods_sn": goods_sn,
            "code_name": code_label or cost_sku or goods_sn,
            "scene": p["scene"],
            "cost": cost, "gmv": gmv, "net_gmv": gmv, "roi": roi,
            "breakeven_roi": be, "true_breakeven_roi": true_be,
            "margin_rate": eco.get("margin_rate") if has_cost else None,
            "unit_price": price if has_cost else None,
            "unit_cost": unit_cost if has_cost else None,
            "cost_sku": cost_sku,
            "cost_source": cost_source,
            "est_gross": est_gross,
            "est_profit": est_profit,
            "status": status, "status_label": status_label,
            "has_cost": has_cost,
            "impression": p["impression"] or 0, "click": p["click"] or 0,
            "ctr": round((p["click"] or 0) / p["impression"] * 100, 2) if p["impression"] else 0.0,
            "cpc": round(cost / p["click"] / 100, 3) if p["click"] else 0.0,
            "order_num": p["order_num"] or 0,
            "cpa": round(cost / p["order_num"] / 100, 2) if p["order_num"] else 0.0,
        })

    buckets = {
        "loss": [r for r in plan_rows if r["status"] == "loss"],
        "thin": [r for r in plan_rows if r["status"] in {"thin", "edge"}],
        "profit": [r for r in plan_rows if r["status"] == "profit"],
        "no_cost": [r for r in plan_rows if r["status"] == "no_cost"],
    }
    pnl = {
        "loss_cost": sum(r["cost"] for r in buckets["loss"]),
        "loss_count": len(buckets["loss"]),
        "thin_count": len(buckets["thin"]),
        "profit_count": len(buckets["profit"]),
        "no_cost_count": len(buckets["no_cost"]),
        "est_profit_total": sum(r["est_profit"] or 0 for r in plan_rows if r["est_profit"] is not None),
        "est_profit_known": sum(1 for r in plan_rows if r["est_profit"] is not None),
    }

    scenes = {}
    for row in plan_rows:
        key = row["scene"] or "其他"
        item = scenes.setdefault(key, {"scene": key, "cost": 0, "gmv": 0})
        item["cost"] += row["cost"]
        item["gmv"] += row["gmv"]
    scene_rows = []
    for item in scenes.values():
        item["roi"] = round(item["gmv"] / item["cost"], 2) if item["cost"] else 0.0
        scene_rows.append(item)

    trend = daily_series(start, end, shop_id)
    summary = ad_metrics(start, end, shop_id)
    suggestions = []
    for row in plan_rows:
        if row["cost"] < 500:  # 分：低于 5 元略过
            continue
        be = row["breakeven_roi"]
        if row["status"] == "loss":
            gap = f"，保本 {be}" if be else ""
            suggestions.append({
                "type": "danger", "plan": row["plan_name"],
                "text": f"净投产 {row['roi']}{gap}，估算{(row['est_profit'] or 0)/100:.0f} 元，建议先收目标投产或暂停。",
            })
        elif row["status"] in {"thin", "edge"}:
            suggestions.append({
                "type": "warn", "plan": row["plan_name"],
                "text": f"净投产 {row['roi']} 贴着保本线，先守、别加投。",
            })
        elif row["status"] == "profit" and row["roi"] >= (be or 0) * 1.2 and row["cost"] >= 20000:
            suggestions.append({
                "type": "good", "plan": row["plan_name"],
                "text": f"净投产 {row['roi']} 高于保本，可小步加投，盯库存。",
            })
        if row["status"] == "no_cost" and row["cost"] >= 20000:
            suggestions.append({
                "type": "warn", "plan": row["plan_name"],
                "text": "有花费但缺成本，无法判断真亏还是赚，先补商品编码成本。",
            })
    return {
        "range": [start, end],
        "gmv_basis": "net",  # 净成交额
        "gmv_basis_label": "净交易额（已扣退）",
        "summary": summary,
        "pnl": pnl,
        "buckets": {
            "loss": buckets["loss"][:30],
            "thin": buckets["thin"][:30],
            "profit": buckets["profit"][:30],
            "no_cost": buckets["no_cost"][:30],
        },
        "plans": plan_rows,
        "scenes": scene_rows, "trend": trend, "suggestions": suggestions,
        "compare": compare_block(start, end, shop_id),
    }


def goods_list(q: dict) -> dict:
    """商品列表按「链接 × 规格编码」展开。

    售价表同一商品ID常有多行规格（拼单价/成本各不同）；若只按 goods_id 聚合，
    搜索「双桥」会只剩十几条链接，规格被吃掉。这里以 sku_cost(file) 展开，
    无成本行的链接仍保留一行。
    """
    from . import costing as costing_mod
    from . import params as params_mod

    today = datetime.now(CST).date()
    start30 = (today - timedelta(days=29)).isoformat()
    end = today.isoformat()
    keyword = (q.get("q") or "").strip()
    shop_id = int(q["shop"]) if str(q.get("shop", "")).isdigit() and int(q.get("shop") or 0) else None
    where, args = " WHERE 1=1 ", []
    if keyword:
        where += (
            " AND (g.goods_name LIKE ? OR g.goods_sn LIKE ? OR CAST(g.goods_id AS TEXT) LIKE ?"
            " OR IFNULL(c.sku_code,'') LIKE ? OR IFNULL(c.sku_name,'') LIKE ?)"
        )
        args += [f"%{keyword}%"] * 5
    if shop_id:
        where += " AND g.shop_id = ?"
        args.append(shop_id)
    # 优先文件导入的规格行；同一链接下手工成本不重复占位
    rows = db.query(
        f"""SELECT g.goods_id, g.goods_name, g.goods_sn, g.price, g.group_price,
                   g.stock, g.sold_quantity, g.is_onsale, s.mall_name AS shop_name,
                   c.id AS cost_id, c.sku_code, c.sku_name, c.cost_price, c.pack_cost,
                   c.ship_cost, c.sell_price, c.source AS cost_source,
                   COALESCE((SELECT SUM(o.quantity) FROM orders o
                             WHERE o.goods_id = g.goods_id AND date({STAT_TIME}) BETWEEN ? AND ?),0) AS qty30,
                   COALESCE((SELECT SUM(o.pay_amount) FROM orders o
                             WHERE o.goods_id = g.goods_id AND date({STAT_TIME}) BETWEEN ? AND ?),0) AS gmv30
            FROM goods g
            JOIN shops s ON s.id = g.shop_id
            LEFT JOIN sku_cost c ON c.goods_id = g.goods_id AND c.source = 'file'
            {where}
            ORDER BY gmv30 DESC, g.goods_id, c.sku_code""",
        [start30, end, start30, end] + args,
    )
    param = params_mod.coerce_rates(params_mod.load())
    out = []
    for g in rows:
        daily = (g["qty30"] or 0) / 30.0
        days = round(g["stock"] / daily, 1) if daily > 0 else None
        gid = g["goods_id"]
        code = (g["sku_code"] or g["goods_sn"] or "").strip()
        cost_row = None
        if g["cost_id"] is not None:
            cost_row = {
                "sku_code": g["sku_code"],
                "sku_name": g["sku_name"],
                "cost_price": g["cost_price"] or 0,
                "pack_cost": g["pack_cost"] or 0,
                "ship_cost": g["ship_cost"] or 0,
                "source": g["cost_source"],
            }
        # 规格自己的拼单价优先，否则退回链接级到手价
        price = g["sell_price"] or g["group_price"] or g["price"] or 0
        eco = costing_mod.economics(price, cost_row, param) if cost_row and price else None
        match = "缺编码"
        if code and cost_row:
            match = "编码对齐"
        elif code and not cost_row:
            match = "缺成本"
        elif cost_row and not code:
            match = "有成本无编码"
        out.append({
            "goods_id": gid,
            "row_key": f"{gid}:{code or g['cost_id'] or 0}",
            "goods_sn": code or None,
            "goods_name": g["goods_name"],  # 链接标题（商品ID维度）
            "code_name": (g["sku_name"] if g["sku_name"] else None) or code or None,
            "cost_sku": (cost_row.get("sku_code") if cost_row else None),
            "shop_name": g["shop_name"],
            "price": price,
            "group_price": price,
            "unit_cost": eco["cost"] if eco else None,
            "margin": eco["margin"] if eco else None,
            "margin_rate": eco["margin_rate"] if eco else None,
            "breakeven_roi": eco["breakeven_roi"] if eco else None,
            "match_status": match,
            "stock": g["stock"],
            "sold_quantity": g["sold_quantity"], "is_onsale": bool(g["is_onsale"]),
            "qty30": g["qty30"], "gmv30": g["gmv30"], "daily_sales": round(daily, 1),
            "sell_days": days,
            "risk": "danger" if days is not None and days < 7 else ("warn" if days is not None and days < 15 else ""),
        })
    return {"rows": out, "total": len(out)}


def orders_list(q: dict) -> dict:
    start, end = range_params(q, 7)
    shop_id = int(q["shop"]) if str(q.get("shop", "")).isdigit() and int(q.get("shop") or 0) else None
    page = max(1, int(q.get("page") or 1))
    size = min(100, max(10, int(q.get("size") or 20)))
    where, args = date_filter(start, end)
    if shop_id:
        where += " AND o.shop_id = ?"
        args.append(shop_id)
    total = db.query_one(f"SELECT COUNT(*) AS n FROM orders o WHERE 1=1 {where}", args)["n"]
    rows = db.query(
        f"""SELECT o.*, s.mall_name AS shop_name FROM orders o
            JOIN shops s ON s.id = o.shop_id WHERE 1=1 {where}
            ORDER BY {STAT_TIME} DESC LIMIT ? OFFSET ?""",
        args + [size, (page - 1) * size],
    )
    return {"total": total, "page": page, "size": size, "rows": [dict(r) for r in rows]}


def competitors(q: dict, body: dict | None = None, method: str = "GET", cid: int | None = None) -> dict:
    if method == "GET":
        rows = db.query(
            """SELECT c.*, g.goods_name AS my_goods_name, g.group_price AS my_price
               FROM competitors c LEFT JOIN goods g ON g.goods_id = c.my_goods_id
               ORDER BY c.price ASC"""
        )
        out = []
        for r in rows:
            mine = r["my_price"] or 0
            out.append({**dict(r),
                        "diff": (r["price"] - mine) if mine else None,
                        "diff_rate": round((r["price"] - mine) / mine * 100, 1) if mine else None})
        return {"rows": out}

    if method == "POST":
        title = (body.get("title") or "").strip()
        if not title:
            raise ApiError("竞品名称不能为空")
        price = int(float(body.get("price") or 0) * 100)
        new_id = db.execute(
            """INSERT INTO competitors(platform, title, shop_name, price, coupon, url, my_goods_id,
                                      note, created_at, updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (body.get("platform") or "拼多多", title, body.get("shop_name") or "", price,
             body.get("coupon") or "", body.get("url") or "", int(body.get("my_goods_id") or 0) or None,
             body.get("note") or "", now_iso(), now_iso()),
        )
        return {"ok": True, "id": new_id}

    if method == "PUT" and cid:
        db.execute(
            """UPDATE competitors SET title=?, shop_name=?, price=?, coupon=?, url=?, my_goods_id=?,
               note=?, updated_at=? WHERE id=?""",
            (body.get("title") or "", body.get("shop_name") or "",
             int(float(body.get("price") or 0) * 100), body.get("coupon") or "",
             body.get("url") or "", int(body.get("my_goods_id") or 0) or None,
             body.get("note") or "", now_iso(), cid),
        )
        return {"ok": True}

    if method == "DELETE" and cid:
        db.execute("DELETE FROM competitors WHERE id = ?", (cid,))
        return {"ok": True}
    raise ApiError("不支持的操作", 405)


# ---------------- 设置 ----------------
def mask(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 6:
        return value[:2] + "***"
    return value[:4] + "*" * 6 + value[-2:]


def settings_get() -> dict:
    from . import jst as jst_mod
    from . import llm as llm_mod
    from . import params as params_mod

    cfg = pdd_api.app_config()
    shops = db.query("SELECT * FROM shops ORDER BY id")
    out_shops = []
    for s in shops:
        secs = pdd_api.token_valid_seconds(s)
        out_shops.append({
            "id": s["id"], "mall_name": s["mall_name"], "owner_id": s["owner_id"],
            "status": s["status"], "is_demo": bool(s["is_demo"]),
            "token_valid_days": round(secs / 86400, 1) if secs > 0 else 0,
            "authorized_at": s["authorized_at"], "scope": s["scope"],
        })
    logs = [dict(r) for r in db.query("SELECT * FROM sync_logs ORDER BY id DESC LIMIT 20")]
    guard = params_mod.load()
    from . import file_store as file_store_mod
    from . import rag as rag_mod
    rag_mod.ensure_index()
    return {
        "app": {"client_id": mask(cfg["client_id"]), "configured": pdd_api.is_configured(),
                "redirect_uri": cfg["redirect_uri"], "gateway": cfg["gateway"]},
        "shops": out_shops,
        "demo": demo.has_demo(),
        "logs": logs,
        "guard": guard,
        "jst": {"configured": jst_mod.is_configured(), "partnerid": jst_mod.config()["partnerid"],
                "base": jst_mod.config()["base"]},
        "llm": {"enabled": bool(guard.get("llm_enabled")), "base_url": guard.get("llm_base_url"),
                "model": guard.get("llm_model"), "has_key": bool(db.get_config("llm_api_key"))},
        "rag": rag_mod.stats(),
        "files": file_store_mod.tree_status(),
        "users": [dict(r) for r in db.query("SELECT id, username, role, created_at, last_login_at FROM users")],
    }


def settings_save_app(body: dict) -> dict:
    for key, field in (("pdd_client_id", "client_id"), ("pdd_client_secret", "client_secret"),
                       ("pdd_redirect_uri", "redirect_uri"), ("pdd_gateway", "gateway")):
        val = (body.get(field) or "").strip()
        if val:
            db.set_config(key, val)
    return {"ok": True, "configured": pdd_api.is_configured()}


def auth_url() -> dict:
    if not pdd_api.is_configured():
        raise ApiError("请先填写 client_id / client_secret")
    state = secrets.token_urlsafe(12)
    db.set_config("oauth_state", state)
    return {"url": pdd_api.PddClient().auth_url(state), "state": state}


def oauth_callback(code: str, state: str) -> dict:
    saved = db.get_config("oauth_state")
    if not state or state != saved:
        raise ApiError("授权 state 校验失败，请重新发起授权", 400)
    try:
        payload = pdd_api.PddClient().exchange_code(code)
    except PddError as exc:
        raise ApiError(f"换取授权失败：{exc.message}", 400, exc.code)
    owner_id = str(payload.get("owner_id") or "")
    shop = db.query_one("SELECT id FROM shops WHERE owner_id = ?", (owner_id,))
    if shop:
        pdd_api.save_token(shop["id"], payload)
        shop_id = shop["id"]
    else:
        shop_id = db.execute(
            "INSERT INTO shops(mall_name, owner_id, status, is_demo, authorized_at, created_at) "
            "VALUES(?,?,?,?,?,?)",
            (payload.get("owner_name") or f"店铺{owner_id}", owner_id, "authorized", 0, now_iso(), now_iso()),
        )
        pdd_api.save_token(shop_id, payload, mall_name=payload.get("owner_name"))
    db.execute("DELETE FROM config WHERE key = 'oauth_state'")
    return {"ok": True, "shop_id": shop_id, "mall_name": payload.get("owner_name") or owner_id}


def run_sync_api(body: dict) -> dict:
    days = int(body.get("days") or 3)
    days = max(1, min(days, 90))
    kinds = body.get("kinds") or ["orders", "goods", "ads", "ad_targets"]
    kinds = tuple(k for k in kinds if k in {"orders", "goods", "ads", "ad_targets"})
    result = run_sync(days_back=days, kinds=kinds or ("orders",))
    errors = []
    for item in result:
        for kind, r in item["results"].items():
            for e in r.get("errors") or []:
                errors.append(f"{item['shop']} / {kind}：{e}")
    return {"ok": not errors, "shops": len(result), "detail": result, "errors": errors}


# ---------------- 导出 ----------------
def export_daily_csv(q: dict) -> tuple[str, bytes]:
    start, end = range_params(q, 7)
    series = daily_series(start, end, None)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["日期", "成交金额(元)", "订单数", "退款(元)", "推广花费(元)", "推广成交(元)", "ROI", "客单价(元)"])
    for r in series:
        writer.writerow([
            r["date"], yuan(r["gmv"]), r["orders"], yuan(r["refunds"]),
            yuan(r["ad_cost"]), yuan(r["ad_gmv"]), r["roi"],
            yuan(int(r["gmv"] / r["orders"])) if r["orders"] else 0,
        ])
    filename = f"日报_{start}_{end}.csv"
    return filename, ("\ufeff" + buf.getvalue()).encode("utf-8")
