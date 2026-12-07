"""固定开销与真保本 BE*（确定性核算）。

单件毛利 M 仍来自聚水潭/CSV。
月固定 F 按店登记；摊到近 30 天销量（或 min_qty 保底）：
    f = F / Q
    M* = M - f
    BE* = P / M*   （仅当 M* > 0）
"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import db
from .sync import CST, now_iso

STAT_TIME = "COALESCE(NULLIF(o.confirm_time,''), o.created_time)"


def _month(day: str | None = None) -> str:
    if day:
        return day[:7]
    return datetime.now(CST).strftime("%Y-%m")


def list_overhead(shop_id: int | None = None, month: str | None = None) -> list[dict]:
    where, args = " WHERE 1=1 ", []
    if shop_id:
        where += " AND o.shop_id = ?"
        args.append(shop_id)
    if month:
        where += " AND o.month = ?"
        args.append(month)
    rows = db.query(
        f"""SELECT o.*, s.mall_name AS shop
            FROM shop_overhead o JOIN shops s ON s.id = o.shop_id
            {where} ORDER BY o.month DESC, s.id""",
        args,
    )
    out = []
    for r in rows:
        total = (r["rent"] or 0) + (r["labor"] or 0) + (r["warehouse"] or 0) + (r["other"] or 0)
        out.append({**dict(r), "total": total})
    return out


def upsert(shop_id: int, month: str, *, rent: float = 0, labor: float = 0,
           warehouse: float = 0, other: float = 0, min_qty: int = 0,
           note: str = "") -> dict:
    month = month[:7]
    to_fen = lambda y: int(round(float(y or 0) * 100))
    db.execute(
        """INSERT INTO shop_overhead(shop_id, month, rent, labor, warehouse, other, min_qty, note, updated_at)
           VALUES(?,?,?,?,?,?,?,?,?)
           ON CONFLICT(shop_id, month) DO UPDATE SET
             rent=excluded.rent, labor=excluded.labor, warehouse=excluded.warehouse,
             other=excluded.other, min_qty=excluded.min_qty, note=excluded.note,
             updated_at=excluded.updated_at""",
        (shop_id, month, to_fen(rent), to_fen(labor), to_fen(warehouse), to_fen(other),
         max(0, int(min_qty or 0)), note or "", now_iso()),
    )
    row = db.query_one("SELECT * FROM shop_overhead WHERE shop_id=? AND month=?", (shop_id, month))
    total = (row["rent"] + row["labor"] + row["warehouse"] + row["other"])
    return {**dict(row), "total": total}


def delete(oid: int) -> None:
    db.execute("DELETE FROM shop_overhead WHERE id = ?", (oid,))


def qty30_by_shop(as_of: str | None = None) -> dict[int, int]:
    end = as_of or (datetime.now(CST).date() - timedelta(days=1)).isoformat()
    start = (datetime.fromisoformat(end) - timedelta(days=29)).date().isoformat()
    rows = db.query(
        f"""SELECT shop_id, COALESCE(SUM(quantity),0) AS qty
            FROM orders o
            WHERE date({STAT_TIME}) BETWEEN ? AND ?
            GROUP BY shop_id""",
        (start, end),
    )
    return {r["shop_id"]: int(r["qty"] or 0) for r in rows}


def allocation_map(as_of: str | None = None) -> dict[int, dict]:
    """shop_id -> {total_fen, qty, per_unit_fen, month}。"""
    month = _month(as_of)
    qtys = qty30_by_shop(as_of)
    out = {}
    for row in list_overhead(month=month):
        total = row["total"]
        qty = max(qtys.get(row["shop_id"], 0), row["min_qty"] or 0)
        per = int(round(total / qty)) if qty > 0 and total > 0 else 0
        out[row["shop_id"]] = {
            "month": month,
            "total_fen": total,
            "qty": qty,
            "per_unit_fen": per,
            "has_overhead": total > 0,
        }
    return out


def true_breakeven(price_fen: int, margin_fen: int | None, per_unit_fen: int) -> dict:
    """确定性公式：同输入同输出。"""
    if not price_fen or margin_fen is None:
        return {"true_margin": None, "true_breakeven_roi": None, "alloc": per_unit_fen}
    true_m = margin_fen - (per_unit_fen or 0)
    return {
        "true_margin": true_m,
        "true_breakeven_roi": round(price_fen / true_m, 2) if true_m > 0 else None,
        "alloc": per_unit_fen or 0,
    }
