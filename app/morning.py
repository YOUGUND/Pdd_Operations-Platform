"""晨报：早上一次跑完你最关心的两件事。

1. 各店销售数据 + 异常（掉量、断崖、退款、库存、毛利击穿）
2. 该调整 ROI 的商品清单（毛利率 → 保本 ROI → 目标 ROI 建议）

设计原则：
- 只用本地数据库，不联网、不依赖任何外部接口，跑一次几百毫秒
- 不需要推广报表：判断"该不该调 ROI"只需要成本 + 售价 + 销量，
  不需要知道实际花了多少广告费
- 输出是纯文本，可以直接看，也可以挂 Windows 计划任务每天推到文件
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from . import costing, db, params

STAT_TIME = "COALESCE(NULLIF(o.confirm_time,''), o.created_time)"


def _dates(as_of: str | None = None) -> tuple[str, str, str]:
    """返回 (统计日, 对比区间起, 对比区间止)。默认统计「昨天」。

    注意：这里**不用库里最新日期**。因为如果同步没跑，最新日期还停在几天前，
    用它当"昨天"会把"数据没同步"误报成"全店暴跌"。统一用真实昨天，
    再由 data_health() 判断昨天到底有没有数据。
    """
    if as_of:
        d = date.fromisoformat(as_of)
    else:
        d = date.today() - timedelta(days=1)
    prev_end = d - timedelta(days=1)
    prev_start = d - timedelta(days=7)
    return d.isoformat(), prev_start.isoformat(), prev_end.isoformat()


def data_health(d: str, stores: list[dict]) -> dict:
    """判断「昨天」的数据到底有没有同步进来。

    全店单量不到近期均值的 30%，基本可以断定是没同步，而不是真的掉量。
    这种情况下不报任何掉量类异常，只提示去同步——避免假警报把真的问题淹掉。
    """
    y_orders = sum(s["orders"] for s in stores)
    avg_orders = sum(s["avg_orders"] for s in stores)
    ratio = (y_orders / avg_orders) if avg_orders else 1.0
    return {
        "as_of_orders": y_orders,
        "avg_orders": round(avg_orders, 1),
        "ratio": round(ratio, 3),
        "synced": ratio >= 0.3,
    }


def _pct(cur: float, base: float) -> float | None:
    if not base:
        return None
    return (cur - base) / base * 100


# ---------------------------------------------------------------- 一、各店销售
def store_snapshot(d: str, prev_start: str, prev_end: str) -> list[dict]:
    rows = db.query(
        f"""SELECT o.shop_id,
                   date({STAT_TIME}) AS day,
                   SUM(o.pay_amount - o.refund_amount) AS net,
                   COUNT(*) AS orders,
                   SUM(o.refund_amount) AS refund
            FROM orders o
            WHERE date({STAT_TIME}) BETWEEN ? AND ?
            GROUP BY o.shop_id, day""",
        (prev_start, d),
    )
    shops = {r["id"]: r["mall_name"] for r in db.query("SELECT id, mall_name FROM shops")}
    agg: dict[int, dict] = {}
    for r in rows:
        sid = r["shop_id"]
        item = agg.setdefault(sid, {"y_net": 0, "y_orders": 0, "p_net": 0, "p_orders": 0,
                                    "y_refund": 0, "p_days": set()})
        if r["day"] == d:
            item["y_net"] += r["net"] or 0
            item["y_orders"] += r["orders"] or 0
            item["y_refund"] += r["refund"] or 0
        elif prev_start <= r["day"] <= prev_end:
            item["p_net"] += r["net"] or 0
            item["p_orders"] += r["orders"] or 0
            item["p_days"].add(r["day"])

    out = []
    for sid, item in agg.items():
        n = max(len(item["p_days"]), 1)
        avg_net = item["p_net"] / n
        avg_orders = item["p_orders"] / n
        out.append({
            "shop_id": sid,
            "shop": shops.get(sid, f"店铺{sid}"),
            "net": item["y_net"],
            "orders": item["y_orders"],
            "avg_net": int(avg_net),
            "avg_orders": round(avg_orders, 1),
            "delta": _pct(item["y_net"], avg_net),
            "refund_rate": round(item["y_refund"] / item["y_net"] * 100, 2) if item["y_net"] else 0.0,
        })
    out.sort(key=lambda x: (x["delta"] if x["delta"] is not None else 0))
    return out


# ---------------------------------------------------------------- 二、异常
def _stock_alerts(prev_start: str, prev_end: str) -> list[dict]:
    """库存告急。跟「昨天有没有数据」无关，所以数据没同步时也照报。"""
    out: list[dict] = []
    goods = db.query(
        f"""SELECT g.goods_id, g.goods_name, g.stock,
                   COALESCE((SELECT SUM(o.quantity) FROM orders o
                             WHERE o.goods_id = g.goods_id
                               AND date({STAT_TIME}) BETWEEN ? AND ?),0) AS qty7
            FROM goods g WHERE g.is_onsale = 1""",
        (prev_start, prev_end),
    )
    for g in goods:
        daily = (g["qty7"] or 0) / 7.0
        if daily <= 0:
            continue
        days = g["stock"] / daily
        if days < 10:
            out.append({
                "level": "danger" if days < 5 else "warn", "kind": "stock",
                "title": f"「{g['goods_name']}」可售只剩 {days:.0f} 天",
                "detail": f"库存 {g['stock']} 件，日均出货 {daily:.0f} 件。卖完就断流，权重恢复很慢。",
            })
    return out


def find_anomalies(d: str, prev_start: str, prev_end: str, stores: list[dict]) -> list[dict]:
    alerts: list[dict] = []
    health = data_health(d, stores)

    # 数据没同步时，任何"掉量"判断都是假的：只报一条提示 + 与昨天无关的库存异常。
    # 否则每天早上都是一屏"暴跌 97%"，真的问题反而被淹掉。
    if not health["synced"]:
        stale = {
            "level": "info", "kind": "stale_data",
            "title": f"「{d}」的数据可能还没同步（昨日 {health['as_of_orders']} 单，"
                     f"前 7 天日均 {health['avg_orders']:.1f} 单）",
            "detail": "掉量类异常已抑制，避免误报。先去「设置 → 同步数据」跑一次再回来看。",
        }
        return [stale] + _stock_alerts(prev_start, prev_end)

    for s in stores:
        if s["delta"] is not None and s["delta"] <= -25 and s["avg_net"] >= 10000:
            alerts.append({
                "level": "danger", "kind": "store_drop",
                "title": f"「{s['shop']}」昨日成交 {s['net']/100:,.0f} 元，比前 7 日均值跌 {abs(s['delta']):.0f}%",
                "detail": f"前 7 日均值 {s['avg_net']/100:,.0f} 元 / {s['avg_orders']:.1f} 单；"
                          f"昨日 {s['orders']} 单。先查是否断货、推广停投或链接被降权。",
            })

    # 商品断崖 / 掉量
    rows = db.query(
        f"""SELECT o.goods_id, date({STAT_TIME}) AS day, SUM(o.quantity) AS qty
            FROM orders o WHERE date({STAT_TIME}) BETWEEN ? AND ?
            GROUP BY o.goods_id, day""",
        (prev_start, d),
    )
    names = {r["goods_id"]: r["goods_name"]
             for r in db.query("SELECT goods_id, goods_name FROM goods")}
    agg: dict[int, dict] = {}
    for r in rows:
        item = agg.setdefault(r["goods_id"], {"y": 0, "p": 0, "days": set()})
        if r["day"] == d:
            item["y"] += r["qty"] or 0
        elif prev_start <= r["day"] <= prev_end:
            item["p"] += r["qty"] or 0
            item["days"].add(r["day"])
    goods_alerts: list[tuple[float, dict]] = []
    for gid, item in agg.items():
        n = max(len(item["days"]), 1)
        avg = item["p"] / n
        name = names.get(gid, f"商品{gid}")
        if avg >= 5 and item["y"] == 0:
            goods_alerts.append((avg, {
                "level": "danger", "kind": "goods_zero",
                "title": f"「{name}」昨日 0 单（前 7 天日均 {avg:.0f} 单）",
                "detail": "断崖式掉量。优先怀疑：下架、库存为 0、价格被压、推广暂停。",
            }))
        elif avg >= 5 and item["y"] < avg * 0.5:
            goods_alerts.append((avg, {
                "level": "warn", "kind": "goods_drop",
                "title": f"「{name}」昨日 {item['y']} 单，只有近期均值的一半",
                "detail": f"前 7 天日均 {avg:.0f} 单 → 昨日 {item['y']} 单。",
            }))
    # 掉量商品按体量排序，最多报 8 条，避免一屏全是同类告警把人淹掉
    goods_alerts.sort(key=lambda x: -x[0])
    alerts.extend(a for _avg, a in goods_alerts[:8])
    if len(goods_alerts) > 8:
        rest = len(goods_alerts) - 8
        alerts.append({
            "level": "info", "kind": "goods_drop_more",
            "title": f"另有 {rest} 个商品也在掉量（按体量排在后面，已折叠）",
            "detail": "这类大面积掉量通常不是单个商品的问题，优先查店铺层面：推广停投、主图/价格改动、活动结束。",
        })

    # 退款率突增
    ref = db.query(
        f"""SELECT date({STAT_TIME}) AS day,
                   SUM(o.pay_amount - o.refund_amount) AS net,
                   SUM(o.refund_amount) AS refund
            FROM orders o WHERE date({STAT_TIME}) BETWEEN ? AND ?
            GROUP BY day""",
        (prev_start, d),
    )
    y_net = y_ref = 0
    p_net = p_ref = 0
    for r in ref:
        if r["day"] == d:
            y_net, y_ref = r["net"] or 0, r["refund"] or 0
        elif prev_start <= r["day"] <= prev_end:
            p_net += r["net"] or 0
            p_ref += r["refund"] or 0
    if y_net and y_ref / y_net >= 0.08:
        base = (p_ref / p_net * 100) if p_net else 0
        alerts.append({
            "level": "warn", "kind": "refund",
            "title": f"昨日退款率 {y_ref/y_net*100:.1f}%，明显偏高",
            "detail": f"近 7 天平均 {base:.1f}%。查一下是不是有批次质量问题或发错货。",
        })

    # 库存（与「昨天有没有数据」无关，单独算）
    alerts.extend(_stock_alerts(prev_start, prev_end))

    order = {"danger": 0, "warn": 1, "info": 2}
    alerts.sort(key=lambda a: order.get(a["level"], 3))
    return alerts


# ---------------------------------------------------------------- 三、ROI 建议
def roi_candidates() -> list[dict]:
    """每个在售商品的：毛利率 → 保本 ROI → 目标 ROI 建议。

    关键点：这里不需要推广花费数据。判断"该不该继续投、ROI 至少要多少"
    只需要 成本、售价、销量三样东西，全部来自本地库。
    """
    p = params.load()
    floor = float(p["min_margin"]) * 100
    target = float(p["target_margin"]) * 100
    cm = costing.cost_map()

    rows = db.query(
        f"""SELECT g.goods_id, g.goods_name, g.shop_id, g.stock, g.price, g.group_price,
                   COALESCE((SELECT SUM(o.quantity) FROM orders o
                             WHERE o.goods_id = g.goods_id
                               AND date({STAT_TIME}) >= date('now','-30 day')),0) AS qty30,
                   COALESCE((SELECT SUM(o.quantity) FROM orders o
                             WHERE o.goods_id = g.goods_id
                               AND date({STAT_TIME}) >= date('now','-60 day')
                               AND date({STAT_TIME}) < date('now','-30 day')),0) AS qty_prev30
            FROM goods g WHERE g.is_onsale = 1"""
    )

    out = []
    for g in rows:
        price = g["group_price"] or g["price"] or 0
        if not price:
            continue
        eco = costing.economics(price, cm.get(g["goods_id"]), p)
        if not eco["has_cost"]:
            if (g["qty30"] or 0) > 0:
                out.append({
                    "goods": g["goods_name"], "shop_id": g["shop_id"],
                    "price": price, "margin_rate": None, "breakeven_roi": None,
                    "qty30": g["qty30"], "level": "info",
                    "advice": "缺成本，算不出保本 ROI —— 先补成本",
                })
            continue

        mr = eco["margin_rate"]
        be = eco["breakeven_roi"]
        qty30 = g["qty30"] or 0
        daily = qty30 / 30.0
        stock_days = (g["stock"] / daily) if daily > 0 else None

        if eco["margin"] <= 0:
            level = "danger"
            advice = f"停投推广；先提价到 {eco['floor_price']/100:.2f} 元（保底价）"
        elif mr < floor:
            level = "danger"
            advice = (f"目标 ROI 必须 ≥ {be}，否则越投越亏；"
                      f"更稳的做法是先提价到 {eco['floor_price']/100:.2f} 元")
        elif mr < target:
            level = "warn"
            advice = f"目标 ROI ≥ {be}（保本线）；想放量也只能贴着这条线走"
        else:
            level = "ok"
            advice = f"健康，可放量：目标 ROI 可设 {round(be*0.75, 2)} 左右冲量"
            if stock_days is not None and stock_days < 15:
                advice = f"健康但库存只够 {stock_days:.0f} 天，先补货再放量"

        out.append({
            "goods": g["goods_name"], "shop_id": g["shop_id"],
            "price": price, "margin_rate": mr, "breakeven_roi": be,
            "qty30": qty30, "qty_prev30": g["qty_prev30"] or 0,
            "stock_days": round(stock_days, 1) if stock_days is not None else None,
            "level": level, "advice": advice,
        })

    order = {"danger": 0, "warn": 1, "info": 2, "ok": 3}
    out.sort(key=lambda x: (order.get(x["level"], 9), -(x["qty30"] or 0)))
    return out


# ---------------------------------------------------------------- 组装 + 渲染
def build(as_of: str | None = None) -> dict:
    d, p_start, p_end = _dates(as_of)
    stores = store_snapshot(d, p_start, p_end)
    alerts = find_anomalies(d, p_start, p_end, stores)
    roi = roi_candidates()
    return {
        "as_of": d,
        "compare_range": [p_start, p_end],
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "health": data_health(d, stores),
        "stores": stores,
        "alerts": alerts,
        "roi": roi,
    }


def render_text(r: dict) -> str:
    Y = lambda fen: f"{fen/100:,.2f}"
    lines: list[str] = []
    lines.append("=" * 78)
    lines.append(f"  晨报  {r['as_of']}    （对比区间 {r['compare_range'][0]} ~ {r['compare_range'][1]}）")
    lines.append("=" * 78)
    health = r.get("health") or {}
    if health and not health.get("synced", True):
        lines.append(f"  ⚠️  数据未同步：昨日只到 {health.get('as_of_orders', 0)} 单"
                     f"（前 7 天日均 {health.get('avg_orders', 0)}）——先同步再看")
    elif health:
        lines.append(f"  ✅ 数据已同步：昨日 {health.get('as_of_orders', 0)} 单")
    lines.append("")

    lines.append("\n【一、各店昨日表现】")
    if not r["stores"]:
        lines.append("  没有数据")
    else:
        lines.append(f"  {'店铺':22s}{'昨日成交':>12s}{'前7日均':>12s}{'变化':>9s}{'单量':>7s}")
        for s in r["stores"]:
            delta = "—" if s["delta"] is None else f"{s['delta']:+.1f}%"
            lines.append(f"  {s['shop'][:20]:22s}{Y(s['net']):>12s}{Y(s['avg_net']):>12s}"
                         f"{delta:>9s}{s['orders']:>7d}")

    lines.append("\n【二、异常】")
    if not r["alerts"]:
        lines.append("  ✅ 没有发现异常")
    else:
        icon = {"danger": "🔴", "warn": "⚠️ ", "info": "ℹ️ "}
        for a in r["alerts"]:
            lines.append(f"  {icon.get(a['level'], '·')} {a['title']}")
            lines.append(f"      {a['detail']}")

    lines.append("\n【三、该调 ROI 的商品】")
    danger = [x for x in r["roi"] if x["level"] == "danger"]
    warn = [x for x in r["roi"] if x["level"] == "warn"]
    if not danger and not warn:
        lines.append("  ✅ 全部健康")
    for level, group, head in (
        ("danger", danger, "🔴 先处理（亏本 / 击穿底线）"),
        ("warn", warn, "⚠️  注意（低于目标毛利）"),
    ):
        if not group:
            continue
        lines.append(f"\n  {head}")
        lines.append(f"  {'商品':24s}{'到手价':>8s}{'毛利率':>8s}{'保本ROI':>9s}{'30天销量':>9s}")
        for x in group:
            mr = "—" if x["margin_rate"] is None else f"{x['margin_rate']:.1f}%"
            be = "—" if x["breakeven_roi"] is None else f"{x['breakeven_roi']}"
            lines.append(f"  {x['goods'][:22]:24s}{Y(x['price']):>8s}{mr:>8s}{be:>9s}{x['qty30']:>9d}")
            lines.append(f"      → {x['advice']}")

    todos = []
    for a in r["alerts"][:5]:
        todos.append(a["title"])
    for x in danger[:5]:
        todos.append(f"{x['goods']}：{x['advice']}")
    lines.append("\n【四、今天先做这几件】")
    if not todos:
        lines.append("  ✅ 没有紧急事项")
    else:
        for i, t in enumerate(todos, 1):
            lines.append(f"  {i}. {t}")

    lines.append(f"\n生成时间 {r['generated_at']}｜数据截至 {r['as_of']}")
    return "\n".join(lines)
