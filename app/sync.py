"""数据同步：把拼多多接口数据落到本地库。

注意几个官方硬限制（决定了这里的翻页与时间窗写法）：
1. pdd.order.list.get 按「成交时间」查询，起止间隔不能超过 24 小时，只能取近 3 个月；
2. 订单/商品/推广都是分页接口，需要翻页直到 has_next 为 false；
3. 推广报表接口需要「推广优化」类权限包，未开通时只影响推广模块。
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from . import db, pdd_api
from .pdd_api import PddError

CST = timezone(timedelta(hours=8))
MAX_PAGES = 200


def now_iso() -> str:
    return datetime.now(CST).strftime("%Y-%m-%dT%H:%M:%S")


def cst_day(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=CST)


def day_range(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


# ---------------- 同步日志 ----------------
def log_start(kind: str, shop_id: int | None) -> int:
    return db.execute(
        "INSERT INTO sync_logs(kind, shop_id, status, started_at) VALUES(?,?,?,?)",
        (kind, shop_id, "running", now_iso()),
    )


def log_finish(log_id: int, status: str, rows: int, message: str = "") -> None:
    db.execute(
        "UPDATE sync_logs SET status = ?, rows = ?, message = ?, finished_at = ? WHERE id = ?",
        (status, rows, message[:500], now_iso(), log_id),
    )


# ---------------- 订单 ----------------
def _to_int(value, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _pick(data: dict, *keys, default=None):
    for k in keys:
        if k in data and data[k] not in (None, ""):
            return data[k]
    return default


def map_order(item: dict, shop_id: int) -> tuple:
    sku_code = _pick(
        item,
        "outer_id", "outerId", "outer_goods_id", "sku_code", "skuCode",
        "merchant_sku_code", default="",
    )
    sku_code = str(sku_code or "").strip() or None
    return (
        str(_pick(item, "order_sn", "orderSn", default="")),
        shop_id,
        _to_int(_pick(item, "goods_id", "goodsId"), 0) or None,
        _pick(item, "goods_name", "goodsName", default=""),
        _to_int(_pick(item, "sku_id", "skuId"), 0) or None,
        _pick(item, "spec", default=""),
        sku_code,
        _to_int(_pick(item, "goods_quantity", "quantity", "goods_num"), 1) or 1,
        _to_int(_pick(item, "order_amount", "orderAmount"), 0),
        _to_int(_pick(item, "pay_amount", "payAmount"), 0),
        _to_int(_pick(item, "refund_amount", "refundAmount"), 0),
        _to_int(_pick(item, "order_status", "orderStatus"), 0),
        _pick(item, "order_status_desc", "status_desc", default=""),
        1 if _pick(item, "after_sales_status", "afterSalesStatus", default=0) else 0,
        str(_pick(item, "created_time", "createdTime", default="")),
        str(_pick(item, "confirm_time", "confirmTime", default="")),
        now_iso(),
    )


ORDER_UPSERT = """
INSERT INTO orders(order_sn, shop_id, goods_id, goods_name, sku_id, spec, sku_code, quantity,
                   order_amount, pay_amount, refund_amount, order_status, status_desc,
                   after_sales, created_time, confirm_time, sync_at)
VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(order_sn) DO UPDATE SET
    goods_name = excluded.goods_name, quantity = excluded.quantity,
    sku_code = COALESCE(excluded.sku_code, orders.sku_code),
    order_amount = excluded.order_amount, pay_amount = excluded.pay_amount,
    refund_amount = excluded.refund_amount, order_status = excluded.order_status,
    status_desc = excluded.status_desc, after_sales = excluded.after_sales,
    confirm_time = excluded.confirm_time, sync_at = excluded.sync_at
"""


def sync_orders(shop, start: date, end: date) -> dict:
    log_id = log_start("orders", shop["id"])
    rows = 0
    errors: list[str] = []
    try:
        for day in day_range(start, end):
            begin = int(cst_day(day).timestamp())
            finish = begin + 86399
            page = 1
            while page <= MAX_PAGES:
                data = pdd_api.fetch_orders(shop, begin, finish, page=page)
                items = data.get("order_list") or []
                payload = [map_order(it, shop["id"]) for it in items if it.get("order_sn")]
                if payload:
                    db.executemany(ORDER_UPSERT, payload)
                    rows += len(payload)
                has_next = bool(data.get("has_next"))
                if not has_next or not items:
                    break
                page += 1
        log_finish(log_id, "success", rows)
        return {"ok": True, "rows": rows, "errors": errors}
    except PddError as exc:
        log_finish(log_id, "error", rows, str(exc))
        return {"ok": False, "rows": rows, "errors": [str(exc)], "code": exc.code}
    except Exception as exc:  # noqa: BLE001
        log_finish(log_id, "error", rows, repr(exc))
        return {"ok": False, "rows": rows, "errors": [repr(exc)]}


# ---------------- 商品 ----------------
GOODS_UPSERT = """
INSERT INTO goods(goods_id, shop_id, goods_name, goods_sn, price, group_price,
                  sold_quantity, stock, cat_id, is_onsale, thumb_url, updated_at)
VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(goods_id) DO UPDATE SET
    goods_name = excluded.goods_name, goods_sn = excluded.goods_sn,
    price = excluded.price, group_price = excluded.group_price,
    sold_quantity = excluded.sold_quantity, stock = excluded.stock,
    is_onsale = excluded.is_onsale, thumb_url = excluded.thumb_url,
    updated_at = excluded.updated_at
"""


def map_goods(item: dict, shop_id: int) -> tuple:
    return (
        _to_int(_pick(item, "goods_id", "goodsId"), 0),
        shop_id,
        _pick(item, "goods_name", "goodsName", default=""),
        _pick(item, "goods_sn", "goodsSn", default=""),
        _to_int(_pick(item, "price", "market_price"), 0),
        _to_int(_pick(item, "group_price", "groupPrice"), 0),
        _to_int(_pick(item, "sold_quantity", "soldQuantity"), 0),
        _to_int(_pick(item, "quantity", "stock", "sku_quantity"), 0),
        _to_int(_pick(item, "cat_id", "catId"), 0) or None,
        0 if str(_pick(item, "is_onsale", "isOnsale", default=1)) in {"0", "False", "false"} else 1,
        _pick(item, "thumb_url", "image_url", default=""),
        now_iso(),
    )


def sync_goods(shop) -> dict:
    log_id = log_start("goods", shop["id"])
    rows = 0
    try:
        page = 1
        while page <= MAX_PAGES:
            data = pdd_api.fetch_goods_list(shop, page=page)
            items = data.get("goods_list") or []
            payload = [map_goods(it, shop["id"]) for it in items if _pick(it, "goods_id", "goodsId")]
            if payload:
                db.executemany(GOODS_UPSERT, payload)
                rows += len(payload)
            if not data.get("has_next") or not items:
                break
            page += 1
        log_finish(log_id, "success", rows)
        return {"ok": True, "rows": rows, "errors": []}
    except PddError as exc:
        log_finish(log_id, "error", rows, str(exc))
        return {"ok": False, "rows": rows, "errors": [str(exc)], "code": exc.code}


# ---------------- 推广报表 ----------------
AD_UPSERT = """
INSERT INTO ad_daily(stat_date, shop_id, plan_id, plan_name, scene, impression, click,
                     cost, gmv, order_num, raw_json, sync_at)
VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(stat_date, shop_id, plan_id) DO UPDATE SET
    plan_name = excluded.plan_name, impression = excluded.impression, click = excluded.click,
    cost = excluded.cost, gmv = excluded.gmv, order_num = excluded.order_num,
    raw_json = excluded.raw_json, sync_at = excluded.sync_at
"""


def sync_ads(shop, start: date, end: date) -> dict:
    log_id = log_start("ads", shop["id"])
    rows = 0
    try:
        data = pdd_api.fetch_ad_daily(shop, start.isoformat(), end.isoformat())
        items = (data.get("report_list") or data.get("daily_report_list")
                 or data.get("list") or data.get("ad_report_list") or [])
        payload = []
        for it in items:
            stat_date = str(_pick(it, "date", "stat_date", "day", default=""))[:10]
            plan_id = _to_int(_pick(it, "plan_id", "planId", "campaign_id"), 0)
            payload.append((
                stat_date, shop["id"], plan_id,
                _pick(it, "plan_name", "planName", default=""),
                _pick(it, "scene", "scene_type", default=""),
                _to_int(_pick(it, "impression", "impression_count", "impressionCount"), 0),
                _to_int(_pick(it, "click", "click_count", "clickCount"), 0),
                _to_int(_pick(it, "cost", "spend", "cost_amount"), 0),
                _to_int(_pick(it, "gmv", "gmv_amount", "transaction_amount"), 0),
                _to_int(_pick(it, "order_num", "order_count", "orderNum"), 0),
                json.dumps(it, ensure_ascii=False),
                now_iso(),
            ))
        if payload:
            db.executemany(AD_UPSERT, payload)
            rows = len(payload)
        log_finish(log_id, "success", rows)
        return {"ok": True, "rows": rows, "errors": []}
    except PddError as exc:
        log_finish(log_id, "error", rows, str(exc))
        return {"ok": False, "rows": rows, "errors": [str(exc)], "code": exc.code}


# ---------------- 推广计划 / 单元 → ad_targets ----------------
AD_TARGET_UPSERT = """
INSERT INTO ad_targets(shop_id, plan_id, plan_name, unit_id, unit_name, goods_id, bid, budget, scene, status, updated_at)
VALUES(?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(shop_id, unit_id) DO UPDATE SET
    plan_id = excluded.plan_id, plan_name = excluded.plan_name,
    unit_name = excluded.unit_name, goods_id = excluded.goods_id,
    bid = excluded.bid, budget = excluded.budget, scene = excluded.scene,
    status = excluded.status, updated_at = excluded.updated_at
"""


def _ad_list_items(data: dict, *keys: str) -> list:
    if not isinstance(data, dict):
        return []
    for k in keys:
        v = data.get(k)
        if isinstance(v, list):
            return v
        if isinstance(v, dict):
            for inner in ("list", "result", "unit_list", "plan_list"):
                if isinstance(v.get(inner), list):
                    return v[inner]
    # 有的网关把列表包在 result 里
    result = data.get("result")
    if isinstance(result, dict):
        for inner in ("list", "unitVOList", "planVOList", "result"):
            if isinstance(result.get(inner), list):
                return result[inner]
    if isinstance(result, list):
        return result
    return []


def sync_ad_targets(shop) -> dict:
    """把计划/单元落到 ad_targets，供出价建议与 live 执行使用。"""
    log_id = log_start("ad_targets", shop["id"])
    rows = 0
    errors: list[str] = []
    end = datetime.now(CST).date()
    begin = (end - timedelta(days=7)).isoformat()
    end_s = end.isoformat()
    try:
        plans: list[dict] = []
        page = 1
        while page <= MAX_PAGES:
            data = pdd_api.fetch_ad_plan_list(shop, begin, end_s, page=page)
            chunk = _ad_list_items(data, "plan_list", "list", "result")
            plans.extend(chunk)
            if not chunk or not (data.get("has_next") or (isinstance(data.get("result"), dict) and data["result"].get("has_next"))):
                break
            page += 1

        plan_meta = {}
        for p in plans:
            pid = _to_int(_pick(p, "plan_id", "planId", "campaign_id"), 0)
            if not pid:
                continue
            plan_meta[pid] = {
                "name": _pick(p, "plan_name", "planName", default=""),
                "scene": str(_pick(p, "scenes_type", "scene", "scene_type", default="") or ""),
                "budget": _to_int(_pick(p, "max_cost", "maxCost", "budget"), 0),
            }

        # 无计划列表时仍尝试拉全店单元
        plan_ids = list(plan_meta.keys()) or [None]
        for plan_id in plan_ids:
            page = 1
            while page <= MAX_PAGES:
                try:
                    data = pdd_api.fetch_ad_unit_list(shop, plan_id=plan_id, page=page)
                except PddError as exc:
                    errors.append(str(exc))
                    break
                units = _ad_list_items(data, "unit_list", "list", "result")
                payload = []
                for u in units:
                    unit_id = _to_int(_pick(u, "unit_id", "unitId", "ad_id"), 0)
                    if not unit_id:
                        continue
                    pid = _to_int(_pick(u, "plan_id", "planId"), 0) or (plan_id or 0)
                    meta = plan_meta.get(pid) or {}
                    payload.append((
                        shop["id"], pid, meta.get("name") or _pick(u, "plan_name", default=""),
                        unit_id,
                        _pick(u, "unit_name", "unitName", "ad_name", default=""),
                        _to_int(_pick(u, "goods_id", "goodsId", "product_id"), 0) or None,
                        _to_int(_pick(u, "bid", "optimization_bid", "optimizationBid"), 0),
                        _to_int(_pick(u, "max_cost", "budget"), 0) or meta.get("budget") or 0,
                        meta.get("scene") or str(_pick(u, "scenes_type", "scene", default="") or ""),
                        "ok",
                        now_iso(),
                    ))
                if payload:
                    db.executemany(AD_TARGET_UPSERT, payload)
                    rows += len(payload)
                has_next = bool(data.get("has_next"))
                result = data.get("result")
                if isinstance(result, dict):
                    has_next = has_next or bool(result.get("has_next"))
                if not units or not has_next:
                    break
                page += 1

        status = "success" if not errors else ("partial" if rows else "error")
        log_finish(log_id, status, rows, "; ".join(errors)[:500])
        return {"ok": not errors or rows > 0, "rows": rows, "errors": errors}
    except PddError as exc:
        log_finish(log_id, "error", rows, str(exc))
        return {"ok": False, "rows": rows, "errors": [str(exc)], "code": exc.code}
    except Exception as exc:  # noqa: BLE000
        log_finish(log_id, "error", rows, repr(exc))
        return {"ok": False, "rows": rows, "errors": [repr(exc)]}


# ---------------- 入口 ----------------
VALID_KINDS = ("orders", "goods", "ads", "ad_targets")


def sync_shop(shop, days_back: int = 3,
              kinds: tuple[str, ...] = ("orders", "goods", "ads", "ad_targets")) -> dict:
    end = datetime.now(CST).date()
    start = end - timedelta(days=max(days_back, 1) - 1)
    result: dict = {"shop": shop["mall_name"], "results": {}}
    if "goods" in kinds:
        result["results"]["goods"] = sync_goods(shop)
    if "orders" in kinds:
        result["results"]["orders"] = sync_orders(shop, start, end)
    if "ads" in kinds:
        result["results"]["ads"] = sync_ads(shop, start, end)
    if "ad_targets" in kinds:
        result["results"]["ad_targets"] = sync_ad_targets(shop)
    return result


def run_sync(days_back: int = 3,
             kinds: tuple[str, ...] = ("orders", "goods", "ads", "ad_targets"),
             shop_ids: list[int] | None = None) -> list[dict]:
    shops = db.query("SELECT * FROM shops WHERE is_demo = 0 ORDER BY id")
    out = []
    for shop in shops:
        if shop_ids and shop["id"] not in shop_ids:
            continue
        out.append(sync_shop(shop, days_back=days_back, kinds=kinds))
    return out
