"""演示数据：没有真实凭证时先让中台跑起来，页面结构与真实数据完全一致。

生成内容：3 家店铺、10 个商品、近 60 天订单、按计划的推广日报、竞品价格、预警。
真实数据接入后可在「设置」里一键清空。
"""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta

from . import db
from .sync import CST, now_iso

SHOPS = [
    {"mall_name": "双桥食品旗舰店", "owner_id": "demo-1001"},
    {"mall_name": "菲诺厚椰乳专营店", "owner_id": "demo-1002"},
    {"mall_name": "新果汁优选店", "owner_id": "demo-1003"},
]

# (店铺序号, 名称, 标价分, 到手价分, 日均订单数, 库存)
GOODS = [
    (0, "双桥味精 200g 家用小袋装", 590, 490, 42, 3200),
    (0, "双桥味精 400g 家庭装", 990, 850, 33, 2100),
    (0, "双桥味精 1kg 餐饮大包装", 1990, 1750, 19, 860),
    (0, "双桥鸡精 227g 替代味精", 1290, 1090, 15, 1400),
    (1, "菲诺厚椰乳 200ml×6 盒 咖啡椰乳", 3590, 2990, 52, 1800),
    (1, "菲诺厚椰乳 1L×6 整箱 生椰拿铁", 8990, 7990, 27, 620),
    (1, "菲诺生椰小拿铁 200ml×10", 3990, 3390, 18, 900),
    (2, "新的浓缩果汁 橙汁 1L 商用", 2590, 2190, 25, 1500),
    (2, "新的浓缩果汁 柠檬汁 1L 奶茶店", 2690, 2290, 17, 1100),
    (2, "新的芒果果浆 1.2kg 饮品原料", 3290, 2890, 12, 480),
]

# 采购成本 / 包材 / 均摊运费（分），与 GOODS 顺序一一对应
COSTS = [
    (230, 20, 60), (460, 25, 70), (1150, 40, 150), (680, 25, 80),
    (1950, 60, 180), (6600, 90, 350), (2250, 60, 180),
    (1400, 50, 160), (1500, 50, 160), (2750, 60, 220),
]

AD_PLANS = [
    ("多多搜索-核心词", "search", 9001, 0.38),
    ("多多搜索-长尾词", "search", 9002, 0.16),
    ("多多场景-相似店铺", "scene", 9003, 0.18),
    ("多多场景-类目拉新", "scene", 9004, 0.10),
]

DAYS = 60


def has_demo() -> bool:
    row = db.query_one("SELECT COUNT(*) AS n FROM shops WHERE is_demo = 1")
    return bool(row and row["n"] > 0)


def seed_demo(force: bool = False) -> dict:
    if has_demo() and not force:
        return {"ok": True, "skipped": True}
    rng = random.Random(20261201)
    db.execute("DELETE FROM shops WHERE is_demo = 1")  # 级联清理订单/商品/推广
    db.execute("DELETE FROM competitors")
    db.execute("DELETE FROM alerts")
    db.execute("DELETE FROM proposals")
    db.execute("DELETE FROM executions")
    db.execute("DELETE FROM sku_cost")
    db.execute("DELETE FROM ad_targets")

    shop_ids: list[int] = []
    for shop in SHOPS:
        sid = db.execute(
            "INSERT INTO shops(mall_id, mall_name, owner_id, status, is_demo, authorized_at, created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (None, shop["mall_name"], shop["owner_id"], "authorized", 1, now_iso(), now_iso()),
        )
        shop_ids.append(sid)

    goods_rows = []
    for idx, (shop_idx, name, price, group_price, base, stock) in enumerate(GOODS, start=10001):
        goods_rows.append((
            idx, shop_ids[shop_idx], name, f"SN{idx}", price, group_price,
            rng.randint(800, 9000), stock, 743, 1, "", now_iso(),
        ))
    db.executemany(
        "INSERT INTO goods(goods_id, shop_id, goods_name, goods_sn, price, group_price, "
        "sold_quantity, stock, cat_id, is_onsale, thumb_url, updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        goods_rows,
    )

    today = datetime.now(CST).date()
    order_rows: list[tuple] = []
    ad_rows: list[tuple] = []
    seq = 0
    for shop_idx, sid in enumerate(shop_ids):
        shop_goods = [g for g in goods_rows if g[1] == sid]
        for back in range(DAYS - 1, -1, -1):
            day = today - timedelta(days=back)
            weekend = 1.18 if day.weekday() >= 5 else 1.0
            growth = 1 + (DAYS - 1 - back) * 0.004  # 缓慢增长
            noise = rng.uniform(0.84, 1.16)
            day_gmv = 0
            for g in shop_goods:
                base = next(x[4] for x in GOODS if x[1] == g[2])
                qty = max(0, int(rng.gauss(base * weekend * growth * noise, base * 0.22)))
                for _ in range(qty):
                    seq += 1
                    refund = g[5] if rng.random() < 0.035 else 0
                    after = 1 if refund else 0
                    status = 2 if rng.random() < 0.15 else 1
                    created = datetime(day.year, day.month, day.day,
                                       rng.randint(0, 23), rng.randint(0, 59), rng.randint(0, 59))
                    confirm = created + timedelta(minutes=rng.randint(1, 40))
                    pay = g[5] - refund
                    day_gmv += pay
                    order_rows.append((
                        f"{day:%Y%m%d}{sid}{seq:08d}", sid, g[0], g[2], 0, "默认规格", 1,
                        g[3], pay, refund, status, "已发货" if status == 1 else "已签收",
                        after, created.strftime("%Y-%m-%d %H:%M:%S"),
                        confirm.strftime("%Y-%m-%d %H:%M:%S"), now_iso(),
                    ))
            if day_gmv <= 0:
                continue
            for plan_name, scene, plan_id, share in AD_PLANS:
                gmv = int(day_gmv * share * rng.uniform(0.9, 1.1))
                roi = rng.uniform(2.2, 4.6) if scene == "search" else rng.uniform(1.3, 3.1)
                cost = max(1, int(gmv / roi))           # 分
                cost_yuan = cost / 100
                cpm = rng.uniform(18, 45)               # 元 / 千次曝光
                impression = max(1, int(cost_yuan / cpm * 1000))
                ctr = rng.uniform(0.02, 0.055)
                click = max(1, int(impression * ctr))
                aov_fen = rng.randint(3500, 9000)
                order_num = max(1, gmv // aov_fen)
                ad_rows.append((
                    day.isoformat(), sid, plan_id, plan_name, scene, impression, click,
                    cost, gmv, order_num,
                    json.dumps({"demo": True, "plan": plan_name}, ensure_ascii=False), now_iso(),
                ))

    db.executemany(
        "INSERT INTO orders(order_sn, shop_id, goods_id, goods_name, sku_id, spec, quantity, "
        "order_amount, pay_amount, refund_amount, order_status, status_desc, after_sales, "
        "created_time, confirm_time, sync_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        order_rows,
    )
    db.executemany(
        "INSERT INTO ad_daily(stat_date, shop_id, plan_id, plan_name, scene, impression, click, "
        "cost, gmv, order_num, raw_json, sync_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        ad_rows,
    )

    competitors = [
        ("双桥味精 200g 特惠装", "鲜味调料专营", 459, "满2件9折", 10001, "同款低价，需关注价格带"),
        ("双桥味精 400g 家庭实惠装", "老李调味品", 799, "首件立减2元", 10002, ""),
        ("双桥鸡精 227g 大袋", "厨房好物铺", 1050, "", 10004, "价格已低于我方到手价"),
        ("菲诺厚椰乳 200ml×6 咖啡专用", "咖啡原料仓", 2790, "满39减5", 10005, "主推款竞品，盯紧"),
        ("菲诺厚椰乳 1L×6 整箱", "椰乳直供店", 7590, "百亿补贴", 10006, ""),
        ("新的浓缩橙汁 1L 商用", "饮品原料批发", 1980, "", 10008, "低价引流款"),
        ("新的柠檬浓缩汁 1L", "奶茶原料集采", 2050, "满2件减3", 10009, ""),
    ]
    db.executemany(
        "INSERT INTO competitors(platform, title, shop_name, price, coupon, my_goods_id, note, "
        "created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        [("拼多多", c[0], c[1], c[2], c[3], c[4], c[5], now_iso(), now_iso()) for c in competitors],
    )

    # ---- 成本（模拟聚水潭/CSV 导入的结果）----
    cost_rows = []
    for g, (cost, pack, ship) in zip(goods_rows, COSTS):
        cost_rows.append((g[1], g[3], g[2], g[0], cost, pack, ship, "demo", now_iso()))
    db.executemany(
        "INSERT INTO sku_cost(shop_id, sku_code, sku_name, goods_id, cost_price, pack_cost, "
        "ship_cost, source, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        cost_rows,
    )

    # ---- 推广计划/单元（出价建议的执行对象）----
    unit_rows = []
    for shop_idx, sid in enumerate(shop_ids):
        shop_goods = [g for g in goods_rows if g[1] == sid]
        for i, (plan_name, scene, plan_id, _share) in enumerate(AD_PLANS):
            bid = [85, 62, 45, 38][i] * 1
            unit_rows.append((
                sid, plan_id, plan_name, plan_id * 10 + 1 + shop_idx,
                f"{plan_name}-单元", shop_goods[i % len(shop_goods)][0],
                bid, 30000, "tr" if scene == "tr" else ("search" if scene == "search" else "scene"),
                "ok", now_iso(),
            ))
    db.executemany(
        "INSERT INTO ad_targets(shop_id, plan_id, plan_name, unit_id, unit_name, goods_id, bid, "
        "budget, scene, status, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        unit_rows,
    )

    # ---- 竞品每日快照（近 14 天，价格小幅波动）----
    comp_rows = db.query("SELECT id, price FROM competitors ORDER BY id")
    snap_rows = []
    today = datetime.now(CST).date()
    for c in comp_rows:
        for back in range(13, -1, -1):
            day = today - timedelta(days=back)
            drift = 1 + rng.uniform(-0.03, 0.02) * (1 if back < 7 else -1)
            snap_rows.append((
                c["id"], day.isoformat(), max(100, int(c["price"] * drift)),
                rng.randint(800, 9000), "", now_iso(),
            ))
    db.executemany(
        "INSERT INTO competitor_daily(competitor_id, stat_date, price, sales, note, created_at) "
        "VALUES(?,?,?,?,?,?)",
        snap_rows,
    )

    # ---- 跑一遍规则引擎，让「决策中心」开箱有内容 ----
    from . import rules

    result = rules.generate()

    return {"ok": True, "shops": len(shop_ids), "orders": len(order_rows), "ads": len(ad_rows),
            "costs": len(cost_rows), "units": len(unit_rows), "proposals": result.get("created", 0)}


def clear_demo() -> None:
    db.execute("DELETE FROM shops WHERE is_demo = 1")
    db.execute("DELETE FROM competitors")
