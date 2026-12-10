"""今日投产清单。

每天看一遍全店：哪些要收投产、哪些爆款可以加大、哪些只是比前一天掉量。
只出建议和后台路径，不改线上。

口径：
- 统计日默认昨天，对比日是前一天；近 7 日均用来判断「是不是只跌了一天」
- 爆款 = 该店昨日成交前 3，或比前日涨 50% 且昨日至少 10 件
- 加大投产 = 把目标投产比收到保本投产的 0.75 倍（更敢买量）
- 先收 = 毛利为负或低于最低毛利率，把目标投产比提到保本线，或直接停投
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from . import costing, db, overhead, params, platform
from .morning import data_health, store_snapshot
from .sync import CST

STAT_TIME = "COALESCE(NULLIF(o.confirm_time,''), o.created_time)"

DROP_RATIO = 0.30
DROP_MIN_PREV = 5
SURGE_RATIO = 0.50
SURGE_MIN_QTY = 10
HOT_TOP = 3
STOCK_DAYS_OK = 15
SCALE_FACTOR = 0.75
AVG_DAYS = 7

BUCKET_ORDER = ("tighten", "scale", "hold", "drop", "watch")


def _dates(as_of: str | None) -> tuple[str, str, str, str]:
    """返回 (统计日, 前一天, 近7日起, 近7日止)。近 7 日不含统计日。"""
    if as_of:
        day = datetime.strptime(as_of[:10], "%Y-%m-%d").date()
    else:
        day = datetime.now(CST).date() - timedelta(days=1)
    prev = day - timedelta(days=1)
    start = day - timedelta(days=AVG_DAYS)
    return day.isoformat(), prev.isoformat(), start.isoformat(), prev.isoformat()


def _pct(cur: float, base: float) -> float | None:
    if not base:
        return None
    return round((cur - base) / base * 100, 1)


def is_surge(qty_y: float, qty_prev: float) -> bool:
    """比前日放量：昨日至少 10 件，且涨幅达到 50%（前日为 0 也算起量）。"""
    if qty_y < SURGE_MIN_QTY:
        return False
    if qty_prev <= 0:
        return True
    return qty_y >= qty_prev * (1 + SURGE_RATIO) - 1e-9


def is_dod_drop(qty_y: float, qty_prev: float) -> bool:
    """比前一天掉量：前日至少 5 件，昨日少了 30% 或更多。"""
    if qty_prev < DROP_MIN_PREV:
        return False
    return qty_y <= qty_prev * (1 - DROP_RATIO) + 1e-9


def is_trend_drop(qty_y: float, avg7: float) -> bool:
    """近 7 日均也在掉：日均至少 5 件，昨日低于日均的 70%。"""
    if avg7 < DROP_MIN_PREV:
        return False
    return qty_y <= avg7 * (1 - DROP_RATIO) + 1e-9


def classify(item: dict, *, floor: float, target: float) -> dict:
    """给一个商品定档。不读数据库。

    item 需要：qty_y, qty_prev, avg7, is_top3, margin, margin_rate,
    breakeven_roi, floor_price, has_cost, stock_days；
    可选 true_breakeven_roi（扣固定摊销后的真保本）。
    """
    qty_y = item.get("qty_y") or 0
    qty_prev = item.get("qty_prev") or 0
    avg7 = item.get("avg7") or 0
    surged = is_surge(qty_y, qty_prev)
    dropped = is_dod_drop(qty_y, qty_prev)
    trend = is_trend_drop(qty_y, avg7)
    hot = bool(item.get("is_top3")) or surged

    margin = item.get("margin") or 0
    mr = item.get("margin_rate")
    has_cost = bool(item.get("has_cost")) and mr is not None
    below_floor = has_cost and (margin <= 0 or mr < floor * 100)
    be = item.get("breakeven_roi")
    true_be = item.get("true_breakeven_roi")
    has_alloc = bool(item.get("overhead_alloc"))
    # 有固定摊销时，加投必须过真保本；否则用毛利保本 + 目标毛利线
    scale_line = true_be if true_be is not None else be
    blocked_by_overhead = has_alloc and has_cost and margin > 0 and true_be is None
    can_scale = (
        has_cost and margin > 0 and mr >= target * 100
        and item.get("stock_days") is not None and item["stock_days"] >= STOCK_DAYS_OK
        and scale_line
        and not blocked_by_overhead
    )
    recent = qty_y > 0 or qty_prev > 0 or avg7 > 0

    tags: list[str] = []
    if item.get("is_top3"):
        tags.append("店内前3")
    if surged:
        tags.append("放量")
    if dropped:
        tags.append("比前日掉量")
    if trend:
        tags.append("近7日也在掉")
    if true_be is not None:
        tags.append("含固定摊销")

    floor_price = item.get("floor_price") or 0
    days = item.get("stock_days")
    action = ""
    suggested = None
    bucket = "steady"
    advice = "量稳，投产先不用动。"

    if below_floor and recent:
        bucket = "tighten"
        if margin <= 0:
            action = "ad_pause"
            advice = f"停投。单件在亏钱，先把价格提到保底价 {floor_price / 100:.2f} 元再考虑推广。"
        else:
            action = "ad_roi_up"
            suggested = be
            advice = (f"目标投产比至少提到 {be}。"
                      f"毛利率 {mr:.1f}% 低于底线 {floor * 100:.0f}%。"
                      f"更稳的做法是先提价到保底价 {floor_price / 100:.2f} 元。")
    elif hot and can_scale:
        bucket = "scale"
        action = "ad_roi_down"
        suggested = round(scale_line * SCALE_FACTOR, 2)
        line_name = "真保本" if true_be is not None else "保本"
        advice = (f"可以把目标投产比收到 {suggested}（{line_name} {scale_line} 的 0.75 倍）换量。"
                  f"毛利率 {mr:.1f}%，按当前卖速库存大约还能卖 {days:.0f} 天。"
                  f"这档会让推广后的利润变薄。")
    elif hot:
        bucket = "hold"
        if blocked_by_overhead:
            alloc = (item.get("overhead_alloc") or 0) / 100
            advice = (f"这是爆款，但扣掉固定摊销约 {alloc:.2f} 元/件后盖不住房租人工，"
                      f"真保本算不出。先别加投，先提价或降固定成本。")
        else:
            advice = _hold_advice(item, target, has_cost, mr, be, days)
            if true_be is not None and be and true_be > be:
                advice += f" 毛利保本 {be}，真保本 {true_be}，加投至少过真保本。"
    elif dropped and trend:
        bucket = "drop"
        advice = (f"昨日 {qty_y:g} 件，前日 {qty_prev:g} 件，近 7 日均 {avg7:.1f} 件也在掉。"
                  f"先查断货、推广是不是停了、链接有没有被降权。先别加大投产。")
    elif dropped:
        bucket = "watch"
        advice = (f"只比前日少（{qty_prev:g} → {qty_y:g}），近 7 日均还有 {avg7:.1f} 件。"
                  f"先观察一天，投产先别动。")

    if dropped and bucket in {"tighten", "scale", "hold"}:
        advice += " 同时比前一天掉量了，确认不是断货再改投产。"

    return {
        "bucket": bucket,
        "action": action,
        "action_label": platform.label(action) if action else _bucket_label(bucket),
        "suggested_roi": suggested,
        "advice": advice,
        "path": platform.platform_path(action) if action else _passive_path(bucket),
        "console_url": platform.console_url(action or "ad_roi_up"),
        "tags": tags,
        "also_hot": hot and bucket == "tighten",
        "also_drop": dropped and bucket in {"tighten", "scale", "hold"},
    }


def _bucket_label(bucket: str) -> str:
    return {
        "hold": "先守住",
        "drop": "先查原因",
        "watch": "先观察",
        "steady": "不用动",
    }.get(bucket, bucket)


def _passive_path(bucket: str) -> str:
    if bucket == "drop":
        return "推广后台 → 商品推广 → 找到该商品，先看推广是否还在投"
    if bucket == "hold":
        return "先补货或补成本，先别去调目标投产比"
    return ""


def _hold_advice(item: dict, target: float, has_cost: bool, mr, be, days) -> str:
    bits = ["这是爆款，先不要加大投产。"]
    if not has_cost:
        bits.append("缺成本或售价，算不出保本投产，先补上。")
        return "".join(bits)
    if mr is not None and mr < target * 100:
        line = f"毛利率 {mr:.1f}% 还没到目标 {target * 100:.0f}%"
        if be:
            line += f"，先守住保本投产 {be}"
        bits.append(line + "。")
    if days is None:
        bits.append("近期出货不稳，先确认库存。")
    elif days < STOCK_DAYS_OK:
        bits.append(f"按当前卖速库存大约只够 {days:.0f} 天，先补货。")
    return "".join(bits)


def _empty(d: str, prev_day: str, p_start: str, p_end: str, health: dict, shops: list[dict]) -> dict:
    return {
        "as_of": d,
        "prev_day": prev_day,
        "compare_range": [p_start, p_end],
        "generated_at": datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"),
        "health": health,
        "synced": bool(health.get("synced", True)),
        "shops": shops,
        "totals": _totals(shops),
        "counts": {k: 0 for k in (*BUCKET_ORDER, "steady")},
        "rows": [],
        "hot": [],
        "store_panels": [],
        "steady": 0,
        "missing_cost": 0,
        "rules": _rules(),
    }


def _rules() -> dict:
    return {
        "drop_pct": int(DROP_RATIO * 100),
        "drop_min_prev": DROP_MIN_PREV,
        "surge_pct": int(SURGE_RATIO * 100),
        "surge_min_qty": SURGE_MIN_QTY,
        "hot_top": HOT_TOP,
        "stock_days": STOCK_DAYS_OK,
        "scale_factor": SCALE_FACTOR,
    }


def _totals(shops: list[dict]) -> dict:
    net = sum(s["net"] for s in shops)
    prev = sum(s["prev_net"] for s in shops)
    qty = sum(s["qty"] for s in shops)
    return {"net": net, "prev_net": prev, "qty": qty, "delta": _pct(net, prev)}


def build(as_of: str | None = None, shop_id: int | None = None) -> dict:
    """组装昨日投产清单。金额单位：分。"""
    d, prev_day, p_start, p_end = _dates(as_of)
    shops = store_snapshot(d, p_start, p_end)
    if shop_id:
        shops = [s for s in shops if s["shop_id"] == shop_id]
    shops = [_shop_row(s, d, prev_day) for s in shops]
    health = data_health(d, shops if shops else store_snapshot(d, p_start, p_end))
    if shop_id and not shops:
        health = {"as_of_orders": 0, "avg_orders": 0, "ratio": 1.0, "synced": True}
    if not health.get("synced", True):
        return _empty(d, prev_day, p_start, p_end, health, shops)

    p = params.coerce_rates(params.load())
    floor = float(p["min_margin"])
    target = float(p["target_margin"])
    costs = costing.cost_map()
    # 优先用近区间订单规格混合毛利，避免一链多 SKU 用错成本
    order_mix = costing.economics_by_order_mix(p_start, d, shop_id, p)
    meta = _goods_meta(shop_id)
    sales = _sales(shop_id, p_start, d)
    alloc = overhead.allocation_map(d)

    items: list[dict] = []
    for gid, days in sales.items():
        info = meta.get(gid, {})
        qty_y = days.get(d, {}).get("qty", 0)
        net_y = days.get(d, {}).get("net", 0)
        qty_prev = days.get(prev_day, {}).get("qty", 0)
        qty7 = 0
        for day, cell in days.items():
            if p_start <= day <= p_end:
                qty7 += cell["qty"]
        avg7 = qty7 / AVG_DAYS
        mix = order_mix.get(gid)
        if mix:
            eco = mix
            price = mix.get("price") or info.get("price") or 0
        else:
            price = info.get("price") or 0
            eco = costing.economics(price, costs.get(gid), p) if price else {
                "has_cost": False, "margin": 0, "margin_rate": None,
                "breakeven_roi": None, "floor_price": 0,
            }
        pace = max(avg7, qty_y)
        stock = info.get("stock") or 0
        stock_days = round(stock / pace, 1) if pace > 0 else None
        sid = info.get("shop_id") or days.get("_shop_id")
        a = alloc.get(sid) or {}
        tb = overhead.true_breakeven(
            price,
            eco["margin"] if eco["has_cost"] else None,
            a.get("per_unit_fen") or 0,
        ) if a.get("has_overhead") else {
            "true_margin": eco["margin"] if eco.get("has_cost") else None,
            "true_breakeven_roi": None,
            "alloc": 0,
        }
        items.append({
            "goods_id": gid,
            "shop_id": sid,
            "shop": info.get("shop") or "未匹配店铺",
            "goods": info.get("name") or days.get("_name") or f"商品{gid}",
            "price": price,
            "stock": stock,
            "qty_y": qty_y,
            "qty_prev": qty_prev,
            "avg7": round(avg7, 1),
            "net_y": net_y,
            "margin": eco["margin"] if eco["has_cost"] else None,
            "margin_rate": eco["margin_rate"] if eco["has_cost"] else None,
            "breakeven_roi": eco["breakeven_roi"],
            "true_breakeven_roi": tb["true_breakeven_roi"] if a.get("has_overhead") else None,
            "true_margin": tb.get("true_margin"),
            "overhead_alloc": (a.get("per_unit_fen") or 0) if a.get("has_overhead") else 0,
            "floor_price": eco["floor_price"],
            "has_cost": bool(eco["has_cost"]),
            "stock_days": stock_days,
            "is_top3": False,
        })

    _mark_top3(items)

    rows = []
    hot = []
    steady = 0
    missing_cost = 0
    counts = {k: 0 for k in (*BUCKET_ORDER, "steady")}
    for item in items:
        decision = classify(item, floor=floor, target=target)
        bucket = decision["bucket"]
        counts[bucket] += 1
        if bucket == "steady":
            steady += 1
            if not item["has_cost"] and (item["qty_y"] or item["qty_prev"]):
                missing_cost += 1
            continue
        row = {**item, **decision, "delta": _pct(item["qty_y"], item["qty_prev"])}
        rows.append(row)
        if item["is_top3"] or is_surge(item["qty_y"], item["qty_prev"]):
            hot.append(row)

    rows.sort(key=lambda r: (BUCKET_ORDER.index(r["bucket"]), -(r["net_y"] or 0), -(r["qty_y"] or 0)))
    hot.sort(key=lambda r: -(r["net_y"] or 0))
    shops.sort(key=lambda s: -(s["net"] or 0))
    store_panels = _store_panels(d, prev_day, shops, rows, costs, p)

    return {
        "as_of": d,
        "prev_day": prev_day,
        "compare_range": [p_start, p_end],
        "generated_at": datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"),
        "health": health,
        "synced": True,
        "shops": shops,
        "totals": _totals(shops),
        "counts": counts,
        "rows": rows,
        "hot": hot[:12],
        "store_panels": store_panels,
        "steady": steady,
        "missing_cost": missing_cost,
        "rules": _rules(),
        "params": {"min_margin": floor, "target_margin": target},
    }


def _ad_day(shop_id: int, day: str) -> dict:
    row = db.query_one(
        """SELECT COALESCE(SUM(cost),0) AS cost, COALESCE(SUM(gmv),0) AS gmv,
                  COALESCE(SUM(impression),0) AS impression, COALESCE(SUM(click),0) AS click,
                  COALESCE(SUM(order_num),0) AS order_num
           FROM ad_daily WHERE shop_id = ? AND stat_date = ?""",
        (shop_id, day),
    )
    return dict(row) if row else {
        "cost": 0, "gmv": 0, "impression": 0, "click": 0, "order_num": 0,
    }


def _ad_metrics(row: dict) -> dict:
    cost = row.get("cost") or 0
    gmv = row.get("gmv") or 0
    impression = row.get("impression") or 0
    click = row.get("click") or 0
    orders = row.get("order_num") or 0
    return {
        "cost": cost,
        "gmv": gmv,
        "impression": impression,
        "click": click,
        "order_num": orders,
        "roi": round(gmv / cost, 2) if cost else None,
        "ctr": round(click / impression * 100, 2) if impression else None,
        "cvr": round(orders / click * 100, 2) if click else None,
        "cpa": round(cost / orders) if orders else None,
    }


def _shop_breakeven(shop_id: int, costs: dict, param: dict) -> float | None:
    """店铺平均保本投产：该店有成本的在售商品，按「到手价」算后取均值。"""
    rows = db.query(
        "SELECT goods_id, group_price, price FROM goods WHERE shop_id = ? AND is_onsale = 1",
        (shop_id,),
    )
    values = []
    for g in rows:
        cost = costs.get(g["goods_id"])
        price = g["group_price"] or g["price"] or 0
        if not cost or not price:
            continue
        eco = costing.economics(price, cost, param)
        if eco["breakeven_roi"]:
            values.append(eco["breakeven_roi"])
    if not values:
        return None
    return round(sum(values) / len(values), 2)


def _scene_rois(shop_id: int, day: str) -> dict[str, float | None]:
    rows = db.query(
        """SELECT scene, SUM(cost) AS cost, SUM(gmv) AS gmv
           FROM ad_daily WHERE shop_id = ? AND stat_date = ?
           GROUP BY scene""",
        (shop_id, day),
    )
    out: dict[str, float | None] = {"search": None, "scene": None}
    for r in rows:
        key = r["scene"] or "other"
        if r["cost"]:
            out[key] = round((r["gmv"] or 0) / r["cost"], 2)
    return out


def _plan_stats(shop_id: int, day: str, breakeven: float | None) -> dict:
    rows = db.query(
        """SELECT plan_id, plan_name, scene, SUM(cost) AS cost, SUM(gmv) AS gmv
           FROM ad_daily WHERE shop_id = ? AND stat_date = ?
           GROUP BY plan_id, plan_name, scene HAVING SUM(cost) > 0""",
        (shop_id, day),
    )
    loss = 0
    names = []
    for r in rows:
        roi = (r["gmv"] or 0) / r["cost"] if r["cost"] else 0
        # 有店铺保本线就用保本线；没有成本时退回 2.0 作为粗线
        line = breakeven if breakeven is not None else 2.0
        if roi < line:
            loss += 1
            names.append(r["plan_name"] or f"计划{r['plan_id']}")
    return {
        "plans": len(rows),
        "loss_plans": loss,
        "loss_plan_names": names[:5],
        "breakeven_roi": breakeven,
    }


def _trend30(shop_id: int, end: str) -> list[dict]:
    start = (date.fromisoformat(end) - timedelta(days=29)).isoformat()
    rows = db.query(
        """SELECT stat_date, SUM(cost) AS cost, SUM(gmv) AS gmv,
                  SUM(impression) AS impression, SUM(click) AS click
           FROM ad_daily
           WHERE shop_id = ? AND stat_date BETWEEN ? AND ?
           GROUP BY stat_date ORDER BY stat_date""",
        (shop_id, start, end),
    )
    by_day = {r["stat_date"]: r for r in rows}
    out = []
    day = date.fromisoformat(start)
    last = date.fromisoformat(end)
    while day <= last:
        key = day.isoformat()
        r = by_day.get(key)
        cost = (r["cost"] if r else 0) or 0
        gmv = (r["gmv"] if r else 0) or 0
        click = (r["click"] if r else 0) or 0
        out.append({
            "date": key,
            "cost": cost,
            "gmv": gmv,
            "click": click,
            "roi": round(gmv / cost, 2) if cost else 0,
        })
        day += timedelta(days=1)
    return out


def _store_panels(
    as_of: str,
    prev_day: str,
    shops: list[dict],
    rows: list[dict],
    costs: dict,
    param: dict,
) -> list[dict]:
    """参考「一店一行」细看板：趋势、ROI、消耗成交、投放分析、流量转化。"""
    by_shop_actions: dict[int, dict] = {}
    for r in rows:
        sid = r.get("shop_id")
        if sid is None:
            continue
        bucket = by_shop_actions.setdefault(sid, {k: 0 for k in BUCKET_ORDER})
        if r["bucket"] in bucket:
            bucket[r["bucket"]] += 1

    panels = []
    for s in shops:
        sid = s["shop_id"]
        cur = _ad_metrics(_ad_day(sid, as_of))
        prev = _ad_metrics(_ad_day(sid, prev_day))
        scenes = _scene_rois(sid, as_of)
        prev_scenes = _scene_rois(sid, prev_day)
        be = _shop_breakeven(sid, costs, param)
        plans = _plan_stats(sid, as_of, be)
        actions = by_shop_actions.get(sid, {k: 0 for k in BUCKET_ORDER})
        panels.append({
            "shop_id": sid,
            "shop": s["shop"],
            "net": s["net"],
            "net_delta": s["delta"],
            "actions": actions,
            "info": {
                "plans": plans["plans"],
                "loss_plans": plans["loss_plans"],
                "tighten": actions.get("tighten", 0),
                "scale": actions.get("scale", 0),
                "hold": actions.get("hold", 0),
                "drop": actions.get("drop", 0),
            },
            "trend": _trend30(sid, as_of),
            "roi": {
                "value": cur["roi"],
                "delta": _pct(cur["roi"] or 0, prev["roi"] or 0) if cur["roi"] is not None and prev["roi"] else None,
                "search": scenes.get("search"),
                "search_delta": _pct(scenes.get("search") or 0, prev_scenes.get("search") or 0)
                if scenes.get("search") is not None and prev_scenes.get("search") else None,
                "scene": scenes.get("scene"),
                "scene_delta": _pct(scenes.get("scene") or 0, prev_scenes.get("scene") or 0)
                if scenes.get("scene") is not None and prev_scenes.get("scene") else None,
                "breakeven": be,
            },
            "spend": {
                "cost": cur["cost"],
                "cost_delta": _pct(cur["cost"], prev["cost"]),
                "gmv": cur["gmv"],
                "gmv_delta": _pct(cur["gmv"], prev["gmv"]),
                "cpa": cur["cpa"],
                "cpa_delta": _pct(cur["cpa"] or 0, prev["cpa"] or 0)
                if cur["cpa"] is not None and prev["cpa"] else None,
            },
            "delivery": {
                "plans": plans["plans"],
                "loss_plans": plans["loss_plans"],
                "loss_plan_names": plans["loss_plan_names"],
                "tighten_goods": actions.get("tighten", 0),
                "scale_goods": actions.get("scale", 0),
                "hold_goods": actions.get("hold", 0),
                "drop_goods": actions.get("drop", 0),
            },
            "traffic": {
                "impression": cur["impression"],
                "impression_delta": _pct(cur["impression"], prev["impression"]),
                "click": cur["click"],
                "click_delta": _pct(cur["click"], prev["click"]),
                "ctr": cur["ctr"],
                "ctr_delta": _pct(cur["ctr"] or 0, prev["ctr"] or 0)
                if cur["ctr"] is not None and prev["ctr"] else None,
                "order_num": cur["order_num"],
                "order_delta": _pct(cur["order_num"], prev["order_num"]),
                "cvr": cur["cvr"],
                "cvr_delta": _pct(cur["cvr"] or 0, prev["cvr"] or 0)
                if cur["cvr"] is not None and prev["cvr"] else None,
            },
        })
    return panels


def _mark_top3(items: list[dict]) -> None:
    by_shop: dict[int | None, list[dict]] = {}
    for item in items:
        by_shop.setdefault(item["shop_id"], []).append(item)
    for group in by_shop.values():
        ranked = sorted(group, key=lambda x: (x["net_y"], x["qty_y"]), reverse=True)
        kept = 0
        for item in ranked:
            if item["qty_y"] <= 0:
                continue
            kept += 1
            if kept <= HOT_TOP:
                item["is_top3"] = True


def _shop_row(s: dict, d: str, prev_day: str) -> dict:
    """store_snapshot 是「昨日 vs 前 7 日均」。这里改成昨日成交对前一天。"""
    rows = db.query(
        f"""SELECT date({STAT_TIME}) AS day,
                   SUM(o.pay_amount - o.refund_amount) AS net,
                   SUM(o.quantity) AS qty,
                   COUNT(*) AS orders
            FROM orders o
            WHERE o.shop_id = ? AND date({STAT_TIME}) IN (?, ?)
            GROUP BY day""",
        (s["shop_id"], d, prev_day),
    )
    y = next((r for r in rows if r["day"] == d), None)
    p = next((r for r in rows if r["day"] == prev_day), None)
    net = (y["net"] if y else 0) or 0
    prev_net = (p["net"] if p else 0) or 0
    return {
        "shop_id": s["shop_id"],
        "shop": s["shop"],
        "net": net,
        "prev_net": prev_net,
        "qty": (y["qty"] if y else 0) or 0,
        "prev_qty": (p["qty"] if p else 0) or 0,
        "orders": (y["orders"] if y else 0) or 0,
        "delta": _pct(net, prev_net),
        "avg_orders": s["avg_orders"],
    }


def _goods_meta(shop_id: int | None) -> dict[int, dict]:
    where, args = "", []
    if shop_id:
        where, args = " WHERE g.shop_id = ?", [shop_id]
    rows = db.query(
        f"""SELECT g.goods_id, g.shop_id, g.goods_name, g.stock, g.price, g.group_price,
                   s.mall_name AS shop
            FROM goods g JOIN shops s ON s.id = g.shop_id {where}""",
        args,
    )
    out = {}
    for r in rows:
        out[r["goods_id"]] = {
            "shop_id": r["shop_id"],
            "shop": r["shop"],
            "name": r["goods_name"],
            "stock": r["stock"] or 0,
            "price": r["group_price"] or r["price"] or 0,
        }
    return out


def from_query(q: dict) -> dict:
    """给 HTTP 层用：解析 shop / as_of。"""
    from .api import ApiError, parse_date

    raw = q.get("shop")
    shop_id = None
    if raw not in (None, "", "all", "0"):
        try:
            shop_id = int(raw)
        except (TypeError, ValueError):
            raise ApiError("shop 参数不正确")
    as_of = None
    if q.get("as_of"):
        as_of = parse_date(q.get("as_of"), datetime.now(CST).date()).isoformat()
    return build(as_of=as_of, shop_id=shop_id)


def _sales(shop_id: int | None, start: str, end: str) -> dict[int, dict]:
    where, args = "", [start, end]
    if shop_id:
        where = " AND o.shop_id = ?"
        args.append(shop_id)
    rows = db.query(
        f"""SELECT o.goods_id, o.shop_id, date({STAT_TIME}) AS day,
                   SUM(o.quantity) AS qty,
                   SUM(o.pay_amount - o.refund_amount) AS net,
                   MAX(o.goods_name) AS goods_name
            FROM orders o
            WHERE o.goods_id IS NOT NULL
              AND date({STAT_TIME}) BETWEEN ? AND ? {where}
            GROUP BY o.goods_id, o.shop_id, day""",
        args,
    )
    out: dict[int, dict] = {}
    for r in rows:
        cell = out.setdefault(r["goods_id"], {"_shop_id": r["shop_id"], "_name": r["goods_name"]})
        cell[r["day"]] = {"qty": r["qty"] or 0, "net": r["net"] or 0}
        if r["goods_name"]:
            cell["_name"] = r["goods_name"]
    return out
