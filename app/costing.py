"""成本与单位经济模型：成本导入、毛利、保本 ROI、可接受价格区间。

单位经济（每单，单位：分）：
    到手价 P，成本 C = 采购 + 包材 + 运费，平台费 F = P × fee_rate
    边际贡献 M = P − C − F，毛利率 g = M / P
    保本 ROI = P / M = 1 / g    （推广花费超过 M 就是亏钱投）
    目标价 P* = C / (1 − fee_rate − target_margin)
    保本价 P0 = C / (1 − fee_rate − min_margin)
"""
from __future__ import annotations

import csv
import io
import time

from . import db, params

HEADER_KEYS = {
    "code": ("商家编码", "编码", "sku编码", "sku_code", "skucode", "商品编码", "i_id", "货号"),
    "name": ("商品名称", "名称", "sku名称", "name", "商品"),
    "goods_id": ("商品id", "goods_id", "goodsid", "拼多多商品id"),
    "cost": ("成本价", "成本", "cost", "cost_price", "采购价", "进价"),
    "pack": ("包材", "包材费", "pack"),
    "ship": ("运费", "物流费", "ship", "ship_cost"),
}


def _find_col(header: list[str], keys: tuple[str, ...]) -> int | None:
    normalized = [h.strip().lower().replace(" ", "") for h in header]
    for idx, h in enumerate(normalized):
        if h in keys:
            return idx
    # 退一步：包含匹配
    for idx, h in enumerate(normalized):
        if any(k in h for k in keys if len(k) >= 2):
            return idx
    return None


def _yuan_to_fen(raw: str) -> int:
    text = (raw or "").strip().replace("￥", "").replace("¥", "").replace(",", "")
    if not text:
        return 0
    try:
        return int(round(float(text) * 100))
    except ValueError:
        return 0


def import_csv(content: bytes, shop_id: int | None = None, default_ship: int = 0) -> dict:
    """导入成本表。表头只要包含「编码 + 成本」两列就能用，其余可选。"""
    text = None
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            text = content.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("文件编码无法识别，请另存为 UTF-8 或 GBK 的 CSV")

    sample = "\n".join(text.splitlines()[:3])
    delimiter = ","
    if sample.count("\t") > sample.count(","):
        delimiter = "\t"

    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows = list(reader)
    if not rows:
        raise ValueError("文件是空的")
    header = rows[0]
    cols = {key: _find_col(header, keys) for key, keys in HEADER_KEYS.items()}
    if cols["code"] is None or cols["cost"] is None:
        raise ValueError("表头至少要包含「商家编码」和「成本价」两列")

    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    # 未指定店铺时，沿用已有行的店铺，避免 (shop_id, sku_code) 唯一键失效产生重复行
    existing_shop = {
        r["sku_code"]: r["shop_id"]
        for r in db.query("SELECT sku_code, shop_id FROM sku_cost WHERE shop_id IS NOT NULL")
    }
    payload = []
    skipped = 0
    for row in rows[1:]:
        if not row or len(row) <= max(cols["code"], cols["cost"]):
            continue
        code = row[cols["code"]].strip()
        cost = _yuan_to_fen(row[cols["cost"]])
        if not code or cost <= 0:
            skipped += 1
            continue
        name = row[cols["name"]].strip() if cols["name"] is not None and len(row) > cols["name"] else ""
        goods_id = None
        if cols["goods_id"] is not None and len(row) > cols["goods_id"]:
            raw_gid = row[cols["goods_id"]].strip()
            goods_id = int(raw_gid) if raw_gid.isdigit() else None
        pack = _yuan_to_fen(row[cols["pack"]]) if cols["pack"] is not None and len(row) > cols["pack"] else 0
        ship = (_yuan_to_fen(row[cols["ship"]]) if cols["ship"] is not None and len(row) > cols["ship"]
                else default_ship)
        row_shop = shop_id if shop_id is not None else existing_shop.get(code)
        payload.append((row_shop, code, name, goods_id, cost, pack, ship, "csv", now))

    if not payload:
        raise ValueError("没有解析到有效行，检查「编码 / 成本价」是否为单位价格")

    db.executemany(
        """INSERT INTO sku_cost(shop_id, sku_code, sku_name, goods_id, cost_price, pack_cost,
                                ship_cost, source, updated_at)
           VALUES(?,?,?,?,?,?,?,?,?)
           ON CONFLICT(shop_id, sku_code) DO UPDATE SET
               sku_name = excluded.sku_name,
               goods_id = COALESCE(excluded.goods_id, sku_cost.goods_id),
               cost_price = excluded.cost_price, pack_cost = excluded.pack_cost,
               ship_cost = excluded.ship_cost, source = 'csv',
               updated_at = excluded.updated_at""",
        payload,
    )
    linked = link_goods()
    return {"ok": True, "rows": len(payload), "skipped": skipped, "linked": linked}


def link_goods(shop_id: int | None = None) -> int:
    """按「商家编码 = 商品货号」自动把成本行关联到拼多多商品。"""
    where = "" if shop_id is None else " AND c.shop_id = ?"
    args: list = [] if shop_id is None else [shop_id]
    rows = db.query(
        f"""SELECT c.id, c.sku_code, g.goods_id FROM sku_cost c
            JOIN goods g ON g.goods_sn = c.sku_code
            WHERE c.goods_id IS NULL {where}""",
        args,
    )
    for row in rows:
        db.execute("UPDATE sku_cost SET goods_id = ?, source = source WHERE id = ?",
                   (row["goods_id"], row["id"]))
    return len(rows)


def economics(price: int, cost_row, param: dict | None = None) -> dict:
    """单个商品的单位经济模型，返回分与百分比。"""
    p = param or params.load()
    fee_rate = float(p["platform_fee_rate"])
    target = float(p["target_margin"])
    floor = float(p["min_margin"])
    cost = (cost_row["cost_price"] if cost_row else 0) + \
           (cost_row["pack_cost"] if cost_row else 0) + \
           (cost_row["ship_cost"] if cost_row else 0)
    fee = int(round(price * fee_rate))
    margin = price - cost - fee
    margin_rate = (margin / price) if price else 0.0
    target_price = int(round(cost / (1 - fee_rate - target))) if cost and (1 - fee_rate - target) > 0 else 0
    floor_price = int(round(cost / (1 - fee_rate - floor))) if cost and (1 - fee_rate - floor) > 0 else 0
    return {
        "price": price,
        "cost": cost,
        "cost_price": cost_row["cost_price"] if cost_row else 0,
        "fee": fee,
        "margin": margin,
        "margin_rate": round(margin_rate * 100, 2),
        "breakeven_roi": round(price / margin, 2) if margin > 0 else None,
        "target_price": target_price,
        "floor_price": floor_price,
        "has_cost": bool(cost),
    }


def cost_map() -> dict[int, dict]:
    """goods_id -> 成本行（同商品多 SKU 时取成本最高的一行，保守估算）。"""
    out: dict[int, dict] = {}
    for row in db.query("SELECT * FROM sku_cost WHERE goods_id IS NOT NULL"):
        gid = row["goods_id"]
        if gid not in out or row["cost_price"] > out[gid]["cost_price"]:
            out[gid] = dict(row)
    return out


def table(shop_id: int | None = None, keyword: str = "") -> dict:
    """成本页表格：成本 + 毛利 + 目标价 + 保本 ROI。"""
    p = params.load()
    where, args = " WHERE 1=1 ", []
    if shop_id:
        where += " AND c.shop_id = ?"
        args.append(shop_id)
    if keyword:
        where += " AND (c.sku_name LIKE ? OR c.sku_code LIKE ? OR g.goods_name LIKE ?)"
        args += [f"%{keyword}%"] * 3
    rows = db.query(
        f"""SELECT c.*, g.goods_name, g.group_price, g.price AS list_price, g.shop_id AS g_shop_id,
                   s.mall_name AS shop_name
            FROM sku_cost c
            LEFT JOIN goods g ON g.goods_id = c.goods_id
            LEFT JOIN shops s ON s.id = COALESCE(c.shop_id, g.shop_id)
            {where} ORDER BY c.updated_at DESC""",
        args,
    )
    out = []
    for r in rows:
        price = r["group_price"] or r["price"] or 0
        econ = economics(price, r, p)
        out.append({
            "id": r["id"], "sku_code": r["sku_code"], "sku_name": r["sku_name"] or r["goods_name"] or "",
            "goods_id": r["goods_id"], "goods_name": r["goods_name"], "shop_name": r["shop_name"],
            "cost_price": r["cost_price"], "pack_cost": r["pack_cost"], "ship_cost": r["ship_cost"],
            "source": r["source"], "updated_at": r["updated_at"],
            "price": price, "margin": econ["margin"], "margin_rate": econ["margin_rate"],
            "breakeven_roi": econ["breakeven_roi"], "target_price": econ["target_price"],
            "floor_price": econ["floor_price"], "has_goods": bool(r["goods_id"]),
        })
    total = len(out)
    missing = sum(1 for r in out if not r["has_goods"])
    return {
        "rows": out, "total": total, "unlinked": missing,
        "params": {"target_margin": p["target_margin"], "min_margin": p["min_margin"],
                   "fee_rate": p["platform_fee_rate"]},
    }
