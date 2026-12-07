"""聚水潭客户端：拉商品/SKU 成本价。

聚水潭有两代开放接口，这里实现的是商家自研常见的「老版开放接口」：
    正式环境 https://open.erp321.com/api/open/query.aspx
    公共参数 partnerid / method / ts / sign / token
    sign = MD5(method + partnerid + 按参数名排序拼接的 key+value + partnerkey)

注意：聚水潭不同套餐/版本开放的接口和字段不完全一致，cost_price 在 sku 维度返回。
拿不到开放平台权限的商家，直接在「成本」页用 CSV 导入更省事。
"""
from __future__ import annotations

import hashlib
import time

import requests

from . import db

DEFAULT_BASE = "https://open.erp321.com/api/open/query.aspx"


class JstError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


def config() -> dict:
    return {
        "partnerid": db.get_config("jst_partnerid", "") or "",
        "partnerkey": db.get_config("jst_partnerkey", "") or "",
        "token": db.get_config("jst_token", "") or "",
        "base": db.get_config("jst_base", DEFAULT_BASE) or DEFAULT_BASE,
    }


def is_configured() -> bool:
    cfg = config()
    return bool(cfg["partnerid"] and cfg["partnerkey"] and cfg["token"])


def sign(method: str, partnerid: str, partnerkey: str, params: dict) -> str:
    parts = "".join(f"{k}{params[k]}" for k in sorted(params) if params[k] is not None)
    raw = f"{method}{partnerid}{parts}{partnerkey}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def call(method: str, params: dict | None = None, timeout: int = 25) -> dict:
    cfg = config()
    if not cfg["partnerid"]:
        raise JstError("config_missing", "尚未配置聚水潭 partnerid / partnerkey / token")
    params = {k: v for k, v in (params or {}).items() if v is not None}
    ts = str(int(time.time()))
    payload = {
        "partnerid": cfg["partnerid"],
        "method": method,
        "ts": ts,
        "sign": sign(method, cfg["partnerid"], cfg["partnerkey"], {**params, "ts": ts}),
        "token": cfg["token"],
        **params,
    }
    try:
        resp = requests.post(cfg["base"], data=payload, timeout=timeout)
        data = resp.json()
    except requests.RequestException as exc:
        raise JstError("network_error", f"网络请求失败：{exc}") from exc
    except ValueError as exc:
        raise JstError("bad_response", f"返回非 JSON：{resp.text[:200]}") from exc

    code = data.get("code", data.get("issuccess"))
    if code not in (0, "0", True) and not data.get("data"):
        raise JstError(str(code), str(data.get("msg") or data.get("message") or "调用失败"))
    return data.get("data") if isinstance(data.get("data"), dict) else data


def fetch_skus(page_size: int = 100, max_pages: int = 100) -> list[dict]:
    """拉商品资料（含 cost_price）。逐页直到没有下一页。"""
    out: list[dict] = []
    page = 1
    while page <= max_pages:
        data = call("sku.query", {"page_index": page, "page_size": page_size})
        items = (data.get("datas") or data.get("items") or data.get("sku_list")
                 or data.get("inventory") or [])
        if not items:
            break
        out.extend(items)
        if len(items) < page_size:
            break
        page += 1
    return out


def _cents(value) -> int:
    try:
        return int(round(float(value) * 100))
    except (TypeError, ValueError):
        return 0


def sync_costs(shop_id: int | None = None) -> dict:
    """把聚水潭 SKU 成本写入 sku_cost。"""
    if not is_configured():
        return {"ok": False, "rows": 0, "message": "未配置聚水潭凭证"}
    rows = fetch_skus()
    payload = []
    for it in rows:
        code = str(it.get("sku_id") or it.get("i_id") or it.get("sku_code") or "").strip()
        if not code:
            continue
        cost = it.get("cost_price")
        if cost in (None, "", 0):
            continue
        payload.append((
            shop_id, code, it.get("name") or it.get("sku_name") or it.get("i_name") or "",
            _cents(cost), 0, 0, "jst",
            time.strftime("%Y-%m-%dT%H:%M:%S"),
        ))
    if payload:
        db.executemany(
            """INSERT INTO sku_cost(shop_id, sku_code, sku_name, cost_price, pack_cost, ship_cost,
                                    source, updated_at)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(shop_id, sku_code) DO UPDATE SET
                   sku_name = excluded.sku_name, cost_price = excluded.cost_price,
                   source = excluded.source, updated_at = excluded.updated_at""",
            payload,
        )
    return {"ok": True, "rows": len(payload), "message": f"同步 {len(payload)} 条成本"}
