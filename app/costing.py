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

    for row_shop, code, name, goods_id, cost, pack, ship, source, now in payload:
        # 先按「店+编码+商品」精确更新；没有则插入（支持同编码多链接）
        existing = db.query_one(
            """SELECT id FROM sku_cost
               WHERE IFNULL(shop_id, -1) = IFNULL(?, -1)
                 AND sku_code = ?
                 AND IFNULL(goods_id, 0) = IFNULL(?, 0)""",
            (row_shop, code, goods_id),
        )
        if existing:
            db.execute(
                """UPDATE sku_cost SET sku_name=?, cost_price=?, pack_cost=?, ship_cost=?,
                       source='csv', updated_at=? WHERE id=?""",
                (name, cost, pack, ship, now, existing["id"]),
            )
        else:
            # 同编码无 goods_id 的旧行：补绑商品，避免再插一条空绑行
            if goods_id:
                orphan = db.query_one(
                    """SELECT id FROM sku_cost
                       WHERE IFNULL(shop_id, -1) = IFNULL(?, -1)
                         AND sku_code = ? AND goods_id IS NULL""",
                    (row_shop, code),
                )
                if orphan:
                    db.execute(
                        """UPDATE sku_cost SET sku_name=?, goods_id=?, cost_price=?, pack_cost=?,
                               ship_cost=?, source='csv', updated_at=? WHERE id=?""",
                        (name, goods_id, cost, pack, ship, now, orphan["id"]),
                    )
                    continue
            db.execute(
                """INSERT INTO sku_cost(shop_id, sku_code, sku_name, goods_id, cost_price,
                                        pack_cost, ship_cost, source, updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (row_shop, code, name, goods_id, cost, pack, ship, source, now),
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


def _prefer_cost(a: dict | None, b) -> dict:
    """同商品多成本行时的择优：file 优先，同级取更高成本（保守）。"""
    b = dict(b)
    if not a:
        return b
    if a.get("source") == "file" and b.get("source") != "file":
        return a
    if b.get("source") == "file" and a.get("source") != "file":
        return b
    if b.get("cost_price", 0) > a.get("cost_price", 0):
        return b
    return a


def _sku_indexes() -> tuple[dict[str, dict], dict[int, list[dict]], dict[tuple[int, str], dict]]:
    """sku_cost 索引：按编码 / 商品ID / (商品ID,编码)。"""
    rows = db.query(
        "SELECT * FROM sku_cost "
        "ORDER BY CASE source WHEN 'file' THEN 0 ELSE 1 END, cost_price DESC"
    )
    by_code: dict[str, dict] = {}
    by_gid: dict[int, list[dict]] = {}
    by_gid_code: dict[tuple[int, str], dict] = {}
    for row in rows:
        d = dict(row)
        code = (d.get("sku_code") or "").strip()
        if code:
            by_code[code] = _prefer_cost(by_code.get(code), d)
        gid = d.get("goods_id")
        if gid:
            gid_i = int(gid)
            by_gid.setdefault(gid_i, []).append(d)
            if code:
                key = (gid_i, code)
                by_gid_code[key] = _prefer_cost(by_gid_code.get(key), d)
    return by_code, by_gid, by_gid_code


def cost_for_sku(sku_code: str, goods_id: int | None = None,
                 indexes: tuple | None = None) -> dict | None:
    """按「商品编码 / 商家编码-规格维度」取成本行；优先同商品ID下的规格。"""
    code = (sku_code or "").strip()
    if not code:
        return None
    by_code, by_gid, by_gid_code = indexes or _sku_indexes()
    if goods_id:
        hit = by_gid_code.get((int(goods_id), code))
        if hit:
            return dict(hit)
        for row in by_gid.get(int(goods_id), []):
            if (row.get("sku_code") or "").strip() == code:
                return dict(row)
    hit = by_code.get(code)
    return dict(hit) if hit else None


def cost_map() -> dict[int, dict]:
    """goods_id -> 成本行（无订单规格时的回退）。

    售价表常把同一商品ID拆成多行 SKU（例如「味林红腰豆410g*24」和「红腰豆432g*24」），
    若一律取最高成本，会把实际卖的 410g 算成 432g 成本，造成假「成本倒挂」。

    规则：
    1. 优先 sku_code == goods.goods_sn（主货号）
    2. 否则用编码表按 goods_sn 回填
    3. 仍没有才在已绑 goods_id 的行里取保守高成本

    有订单时请用 economics_by_order_mix()，按实际售出规格加权。
    """
    by_code, by_gid, _by_gid_code = _sku_indexes()

    out: dict[int, dict] = {}
    goods_rows = db.query(
        "SELECT goods_id, goods_sn FROM goods "
        "WHERE goods_id IS NOT NULL"
    )
    for g in goods_rows:
        gid = int(g["goods_id"])
        sn = (g["goods_sn"] or "").strip()
        picked = None
        # 1) 主货号精确匹配（含该商品自己的多 SKU 行）
        if sn:
            for row in by_gid.get(gid, []):
                if (row.get("sku_code") or "").strip() == sn:
                    picked = _prefer_cost(picked, row)
            if picked is None and sn in by_code:
                picked = dict(by_code[sn])
                picked["goods_id"] = gid
        # 2) 没有主货号命中：在已绑行里取保守高成本
        if picked is None:
            for row in by_gid.get(gid, []):
                picked = _prefer_cost(picked, row)
        if picked is not None:
            out[gid] = picked
    return out


def economics_by_order_mix(
    start: str,
    end: str,
    shop_id: int | None = None,
    param: dict | None = None,
) -> dict[int, dict]:
    """按订单「商家编码-规格维度」对齐商品编码，销量加权毛利。

    推广报表只有商品ID，但一链多规格成本不同；用区间内订单真实规格混合：
        混合毛利率 = Σ(件数 × 单件毛利) / Σ(件数 × 单价)

    返回 goods_id -> economics 增强字段：
      source=order_mix|goods_sn, cost_sku, mix=[{sku_code, qty, ...}]
    无可用订单规格时不出现在结果里（调用方回退 cost_map）。
    """
    p = param or params.load()
    indexes = _sku_indexes()
    where = (
        "WHERE date(created_time) BETWEEN ? AND ? "
        "AND goods_id IS NOT NULL "
        "AND IFNULL(TRIM(sku_code), '') != ''"
    )
    args: list = [start, end]
    if shop_id:
        where += " AND shop_id = ?"
        args.append(shop_id)
    rows = db.query(
        f"""SELECT goods_id, sku_code,
                   SUM(quantity) AS qty,
                   SUM(pay_amount) AS pay
            FROM orders {where}
            GROUP BY goods_id, sku_code""",
        args,
    )
    buckets: dict[int, list[dict]] = {}
    for r in rows:
        gid = int(r["goods_id"])
        code = (r["sku_code"] or "").strip()
        if not code:
            continue
        cost_row = cost_for_sku(code, gid, indexes)
        if not cost_row:
            continue
        qty = int(r["qty"] or 0)
        pay = int(r["pay"] or 0)
        if qty <= 0:
            continue
        # 优先规格拼单价；否则用实收/件数还原成交均价
        unit_price = int(cost_row.get("sell_price") or 0)
        if unit_price <= 0 and pay > 0:
            unit_price = int(round(pay / qty))
        if unit_price <= 0:
            continue
        eco = economics(unit_price, cost_row, p)
        if not eco.get("has_cost"):
            continue
        buckets.setdefault(gid, []).append({
            "sku_code": code,
            "qty": qty,
            "pay": pay,
            "unit_price": unit_price,
            "unit_margin": eco["margin"],
            "margin_rate": eco["margin_rate"],
            "cost_row": cost_row,
            "eco": eco,
        })

    out: dict[int, dict] = {}
    for gid, parts in buckets.items():
        qty_sum = sum(x["qty"] for x in parts)
        price_mass = sum(x["qty"] * x["unit_price"] for x in parts)
        margin_mass = sum(x["qty"] * x["unit_margin"] for x in parts)
        if qty_sum <= 0 or price_mass <= 0:
            continue
        # 销量最多的规格，用于展示编码与保本参考
        top = max(parts, key=lambda x: x["qty"])
        blend_rate = margin_mass / price_mass
        avg_price = int(round(price_mass / qty_sum))
        avg_margin = int(round(margin_mass / qty_sum))
        fee_rate = float(p["platform_fee_rate"])
        target = float(p["target_margin"])
        floor = float(p["min_margin"])
        avg_cost = int(round(avg_price * (1 - fee_rate) - avg_margin))
        out[gid] = {
            "price": avg_price,
            "cost": max(avg_cost, 0),
            "cost_price": top["cost_row"].get("cost_price") or 0,
            "fee": int(round(avg_price * fee_rate)),
            "margin": avg_margin,
            "margin_rate": round(blend_rate * 100, 2),
            "breakeven_roi": round(avg_price / avg_margin, 2) if avg_margin > 0 else None,
            "target_price": int(round(avg_cost / (1 - fee_rate - target))) if avg_cost and (1 - fee_rate - target) > 0 else 0,
            "floor_price": int(round(avg_cost / (1 - fee_rate - floor))) if avg_cost and (1 - fee_rate - floor) > 0 else 0,
            "has_cost": True,
            "source": "order_mix",
            "cost_sku": top["sku_code"],
            "cost_row": top["cost_row"],
            "mix_skus": len(parts),
            "mix_qty": qty_sum,
            "mix": [
                {
                    "sku_code": x["sku_code"],
                    "qty": x["qty"],
                    "unit_price": x["unit_price"],
                    "margin_rate": x["margin_rate"],
                }
                for x in sorted(parts, key=lambda z: -z["qty"])
            ],
        }
    return out


def table(shop_id: int | None = None, keyword: str = "") -> dict:
    """成本页表格：成本 + 毛利 + 目标价 + 保本 ROI。"""
    p = params.load()
    where, args = " WHERE c.source != 'demo' ", []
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
            {where} ORDER BY c.updated_at DESC, c.sku_code""",
        args,
    )
    out = []
    for r in rows:
        # 一链多规格：到手价用该规格拼单价；没有再退回链接级价格
        price = int(r["sell_price"] or 0) or r["group_price"] or r["list_price"] or 0
        econ = economics(price, r, p)
        out.append({
            "id": r["id"], "sku_code": r["sku_code"], "sku_name": r["sku_name"] or r["goods_name"] or "",
            "goods_id": r["goods_id"], "goods_name": r["goods_name"], "shop_name": r["shop_name"],
            "cost_price": r["cost_price"], "pack_cost": r["pack_cost"], "ship_cost": r["ship_cost"],
            "sell_price": int(r["sell_price"] or 0),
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
