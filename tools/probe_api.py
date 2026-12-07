"""拼多多开放平台接口可用性探测。

两种模式：

    python tools/probe_api.py           # 拓扑测试：用假凭证判断接口是否已下线
    python tools/probe_api.py --real    # 权限测试：用 data/ec.db 里的真凭证，
                                        # 判断你的应用有没有权限调每个接口

原理：网关的校验顺序是「方法是否存在 → 凭证是否有效 → 权限包是否开通」。
所以：

    error_code 10016  → 接口存在，只是凭证不对（拓扑测试里的"活着"）
    error_code 20034  → 接口存在但已下线
    error_code 10017  → 接口不存在
    真实凭证下 10016/20004/50000 之类 → 权限包没开通

所有请求都是只读的，写接口也只用明显非法的参数（unit_id=0）试探，
不会真的改动线上任何东西。

结论（2026-12 实测）：pdd.ad.api.* 全系列已下线（20034），
推广数据只能通过推广平台「报表下载」导出后导入。
"""
from __future__ import annotations

import hashlib
import os
import sys
import time

import requests

# 被重定向 / 管道捕获时 Python 会退回 cp936，导致中文乱码；统一成 UTF-8。
for _stream in (sys.stdout, sys.stderr):
    try:
        if (_stream.encoding or "").lower().replace("-", "") not in {"utf8", "utf_8"}:
            _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

GATEWAY = "https://gw-api.pinduoduo.com/api/router"

# ---------------------------------------------------------------- 探测清单
# 每组 = (分组名, [方法名, ...])
GROUPS: list[tuple[str, list[str]]] = [
    # 对照组：用来验证判别器本身是否可靠
    # —— 官方标注"不再维护"/"已废弃"的接口仍然是 ALIVE(10016)，
    #    只有真正下线的才返回 OFFLINE(20034)。这两者不能混为一谈。
    ("对照组（判别器自检）", [
        "pdd.goods.information.get",       # 官方标注「后续不再维护」→ 应 ALIVE
        "pdd.goods.cat.template.get",      # 官方标注「已废弃」→ 应 ALIVE
        "pdd.order.number.list.get",       # 老订单号接口 → 应 OFFLINE
    ]),
    ("基础", [
        "pdd.time.get",
        "pdd.mall.info.get",
    ]),
    ("交易域", [
        "pdd.order.list.get",
        "pdd.order.information.get",
        "pdd.order.number.list.increment.get",
        "pdd.refund.list.increment.get",
    ]),
    ("商品域", [
        "pdd.goods.list.get",
        "pdd.goods.detail.get",
        "pdd.goods.skus.get",
        "pdd.goods.sku.price.update",
        "pdd.goods.quantity.update",
    ]),
    ("物流", [
        "pdd.logistics.companies.get",
    ]),
    ("推广域（已全部下线）", [
        "pdd.ad.api.plan.query.list",
        "pdd.ad.api.unit.query.list",
        "pdd.ad.api.report.daily.report.query",
        "pdd.ad.api.report.hourly.report.query",
        "pdd.ad.api.report.entity.report.query",
        "pdd.ad.api.report.tr.daily.report.query",
        "pdd.ad.api.unit.tr.list.ad.info",
        "pdd.ad.api.unit.tr.list.goods.bid.suggest",
        "pdd.ad.api.unit.update.unit.bid",
        "pdd.ad.api.unit.tr.update.optimization.bid",
        "pdd.ad.api.unit.update.optimization.message",
        "pdd.ad.api.plan.update.max.cost",
        "pdd.ad.api.keyword.query.list",
        "pdd.ad.api.advertiser.query.account.balance",
    ]),
    ("多多进宝（CPS 联盟）", [
        "pdd.ddk.goods.search",
        "pdd.ddk.goods.detail",
    ]),
    ("CPS 佣金（商品域）", [
        "pdd.goods.cps.mall.unit.query",
        "pdd.goods.cps.unit.query",
    ]),
]

# 写接口试探时用的"安全参数"：unit_id=0 / goods_id=0 永远匹配不到真实对象，
# 只要方法活着，网关一定先报参数或凭证错误，不会执行。
SAFE_BIZ: dict[str, dict] = {
    "pdd.goods.sku.price.update": {"goods_id": 0, "sku_price_list": "[]"},
    "pdd.goods.quantity.update": {"goods_id": 0, "sku_quantity_list": "[]"},
    "pdd.ad.api.unit.update.unit.bid": {"unit_id": 0, "bid": 1},
    "pdd.ad.api.unit.tr.update.optimization.bid": {"unit_id": 0, "optimization_bid": 1},
    "pdd.ad.api.unit.update.optimization.message": {"unit_id": 0},
    "pdd.ad.api.plan.update.max.cost": {"plan_id": 0, "max_cost": 1},
}

CODE_LABEL = {
    "10016": "ALIVE",       # 凭证错 → 接口存在
    "10017": "NOT_FOUND",   # 方法不存在
    "20034": "OFFLINE",     # 已下线
}


def sign(params: dict, secret: str) -> str:
    items = sorted((k, v) for k, v in params.items() if k != "sign" and v is not None)
    raw = secret + "".join(f"{k}{v}" for k, v in items) + secret
    return hashlib.md5(raw.encode("utf-8")).hexdigest().upper()


def call(method: str, client_id: str, secret: str, access_token: str | None = None) -> dict:
    params: dict = {
        "type": method,
        "client_id": client_id,
        "timestamp": str(int(time.time())),
        "data_type": "JSON",
    }
    if access_token:
        params["access_token"] = access_token
    params.update(SAFE_BIZ.get(method, {}))
    params["sign"] = sign(params, secret)
    try:
        resp = requests.post(GATEWAY, data=params, timeout=20)
        payload = resp.json()
    except Exception as exc:  # 网络 / 解析失败
        return {"code": "NET", "msg": f"{type(exc).__name__}: {exc}", "ms": 0}

    err = payload.get("error_response") or {}
    return {
        "code": str(err.get("error_code") or ""),
        "msg": (err.get("error_msg") or "")[:60],
        "sub": (err.get("sub_msg") or "")[:60],
        "ok_payload": None if err else payload,
        "ms": 0,
    }


# ---------------------------------------------------------------- 两种模式
def run_topology() -> None:
    """假凭证：只看接口在不在、有没有下线。"""
    print("拓扑测试（假凭证）—— 判断接口是否已下线\n")
    for group, methods in GROUPS:
        print(f"=== {group} ===")
        for m in methods:
            r = call(m, "probe_dummy_client", "probe_dummy_secret")
            label = CODE_LABEL.get(r["code"], r["msg"] or r["code"])
            print(f"  {m:48s} {r['code']:7s} {label}")
        print()


def load_real_credentials() -> tuple[str, str, list[tuple[str, str]]]:
    """从 data/ec.db 读取 client_id / secret 与每个店铺的 token。"""
    import sqlite3

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    db_path = os.path.join(root, "data", "ec.db")
    if not os.path.exists(db_path):
        sys.exit(f"找不到数据库：{db_path}")

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    cfg = {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM config")}
    cid = cfg.get("pdd_client_id") or ""
    secret = cfg.get("pdd_client_secret") or ""
    if not cid or not secret:
        sys.exit("配置里没有 client_id / client_secret。请先在「设置 → 应用凭证」里填写。")

    shops: list[tuple[str, str]] = []
    for row in con.execute(
        "SELECT mall_name, access_token FROM shops "
        "WHERE access_token IS NOT NULL AND access_token != '' AND COALESCE(is_demo,0)=0"
    ):
        shops.append((row["mall_name"], row["access_token"]))
    return cid, secret, shops


def run_real() -> None:
    """真凭证：看你的应用对每个接口有没有权限。"""
    cid, secret, shops = load_real_credentials()
    if not shops:
        sys.exit("没有已授权的真实店铺（shops 表里全是演示店或没有 token）。")
    mall, token = shops[0]
    print(f"权限测试 —— 店铺：{mall}  client_id：{cid[:6]}…\n")
    print("图例：OK 可调 / NO_PERM 无权限（去申请） / OFFLINE 已下线（申请也没用）\n")

    for group, methods in GROUPS:
        print(f"=== {group} ===")
        for m in methods:
            r = call(m, cid, secret, token)
            code = r["code"]
            if not code:
                verdict = "OK"
                detail = "返回正常"
            elif code == "20034" or "下线" in r["msg"]:
                verdict, detail = "OFFLINE", r["msg"]
            elif code in {"10016", "10017"}:
                verdict, detail = "BAD_APP", r["msg"]
            elif "权限" in r["msg"] or code in {"10001", "10002", "20004", "50000", "50001"}:
                verdict, detail = "NO_PERM", r["msg"]
            else:
                verdict, detail = "OTHER", f"{code} {r['msg']}"
            print(f"  {m:48s} {verdict:9s} {detail}")
        print()

    print("提示：写接口只有 SAFE_BIZ 里那几个会带非法参数试探；"
          "返回 BAD_APP/OTHER 说明接口活着，只是本次参数无效。")


if __name__ == "__main__":
    if "--real" in sys.argv:
        run_real()
    else:
        run_topology()
