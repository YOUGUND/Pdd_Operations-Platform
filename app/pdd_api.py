"""拼多多开放平台客户端：签名、OAuth 授权、token 刷新、接口调用与错误归一化。

签名规则（官方）：
    sign = MD5(client_secret + 按参数名 ASCII 升序拼接 key+value + client_secret).upper()
注意：sign 本身不参与拼接，空值参数不参与。
"""
from __future__ import annotations

import hashlib
import json
import time
from urllib.parse import urlencode

import requests

from . import db

DEFAULT_GATEWAY = "https://gw-api.pinduoduo.com/api/router"
AUTH_PAGE = "https://mms.pinduoduo.com/open.html"
TOKEN_URL = "https://open-api.pinduoduo.com/oauth/token"

# 权限申请入口，汇报时给用户直接引用
PERMISSION_HINT = "https://open.pinduoduo.com/application/document/api"


class PddError(Exception):
    """接口错误。code 为拼多多 error_code，或本地的 network/config 错误码。"""

    def __init__(self, code: str, message: str, *, raw: dict | None = None):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.raw = raw or {}

    @property
    def is_permission(self) -> bool:
        # 权限包未开通 / 无权限 类错误
        return self.code in {"10001", "10002", "20004", "50000", "50001"} or "权限" in self.message


def sign(params: dict, secret: str) -> str:
    items = sorted((k, v) for k, v in params.items() if k != "sign" and v is not None)
    raw = secret + "".join(f"{k}{v}" for k, v in items) + secret
    return hashlib.md5(raw.encode("utf-8")).hexdigest().upper()


def app_config() -> dict:
    return {
        "client_id": db.get_config("pdd_client_id", "") or "",
        "client_secret": db.get_config("pdd_client_secret", "") or "",
        "redirect_uri": db.get_config("pdd_redirect_uri", "http://127.0.0.1:8080/oauth/callback") or "",
        "gateway": db.get_config("pdd_gateway", DEFAULT_GATEWAY) or DEFAULT_GATEWAY,
    }


def is_configured() -> bool:
    cfg = app_config()
    return bool(cfg["client_id"] and cfg["client_secret"])


class PddClient:
    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or app_config()
        if not self.cfg["client_id"] or not self.cfg["client_secret"]:
            raise PddError("config_missing", "尚未配置 open.pinduoduo.com 应用的 client_id / client_secret")

    # ---------- 底层调用 ----------
    def call(self, api_type: str, biz: dict | None = None, access_token: str | None = None,
             timeout: int = 25, retries: int = 2) -> dict:
        params: dict = {
            "type": api_type,
            "client_id": self.cfg["client_id"],
            "timestamp": str(int(time.time())),
            "data_type": "JSON",
            "version": "V1",
        }
        if access_token:
            params["access_token"] = access_token
        for k, v in (biz or {}).items():
            if v is None:
                continue
            params[k] = v if isinstance(v, (int, float)) else str(v)
        params["sign"] = sign(params, self.cfg["client_secret"])

        last_err: Exception | None = None
        for attempt in range(retries + 1):
            try:
                resp = requests.post(
                    self.cfg["gateway"], json=params, timeout=timeout,
                    headers={"Content-Type": "application/json"},
                )
                break
            except requests.RequestException as exc:  # 网络抖动重试
                last_err = exc
                if attempt == retries:
                    raise PddError("network_error", f"网络请求失败：{exc}") from exc
                time.sleep(1.5 * (attempt + 1))
        else:  # pragma: no cover
            raise PddError("network_error", str(last_err))

        if resp.status_code != 200:
            raise PddError("http_error", f"网关返回 HTTP {resp.status_code}：{resp.text[:200]}")
        try:
            payload = resp.json()
        except ValueError:
            raise PddError("bad_response", f"网关返回非 JSON：{resp.text[:200]}")

        if "error_response" in payload:
            err = payload["error_response"]
            code = str(err.get("error_code", "unknown"))
            msg = err.get("error_msg") or err.get("sub_msg") or "未知错误"
            raise PddError(code, msg, raw=err)
        # 正常响应外层是 xxx_response
        for key, value in payload.items():
            if key.endswith("_response"):
                return value if isinstance(value, dict) else {"result": value}
        return payload

    # ---------- OAuth ----------
    def auth_url(self, state: str) -> str:
        qs = urlencode({
            "response_type": "code",
            "client_id": self.cfg["client_id"],
            "redirect_uri": self.cfg["redirect_uri"],
            "state": state,
        })
        return f"{AUTH_PAGE}?{qs}"

    def _token_request(self, data: dict) -> dict:
        data = {**data, "client_id": self.cfg["client_id"], "client_secret": self.cfg["client_secret"]}
        try:
            resp = requests.post(TOKEN_URL, data=data, timeout=25)
        except requests.RequestException as exc:
            raise PddError("network_error", f"换取 token 失败：{exc}") from exc
        try:
            payload = resp.json()
        except ValueError:
            raise PddError("bad_response", f"token 接口返回非 JSON：{resp.text[:200]}")
        if "access_token" not in payload:
            raise PddError(
                str(payload.get("error_code", "token_error")),
                payload.get("error_msg") or payload.get("error_description") or "换取 token 失败",
                raw=payload,
            )
        return payload

    def exchange_code(self, code: str) -> dict:
        return self._token_request({"grant_type": "authorization_code", "code": code})

    def refresh_token(self, refresh_token: str) -> dict:
        return self._token_request({"grant_type": "refresh_token", "refresh_token": refresh_token})


# ---------- 店铺 token 维护 ----------
def token_valid_seconds(shop) -> float:
    exp = shop["token_expires_at"]
    if not exp:
        return 0
    try:
        from datetime import datetime, timezone

        dt = datetime.strptime(exp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return (dt - datetime.now(timezone.utc)).total_seconds()
    except ValueError:
        return 0


def save_token(shop_id: int, payload: dict, mall_name: str | None = None) -> None:
    expires_in = int(payload.get("expires_in") or 0)
    exp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + expires_in)) if expires_in else None
    db.execute(
        "UPDATE shops SET access_token = ?, refresh_token = COALESCE(?, refresh_token), "
        "token_expires_at = ?, scope = ?, owner_id = COALESCE(?, owner_id), status = 'authorized', "
        "mall_name = COALESCE(?, mall_name) WHERE id = ?",
        (
            payload.get("access_token"),
            payload.get("refresh_token"),
            exp,
            payload.get("scope"),
            str(payload.get("owner_id")) if payload.get("owner_id") else None,
            mall_name,
            shop_id,
        ),
    )


def access_token_for(shop) -> str:
    """返回可用 token，临近过期自动刷新。"""
    if not shop["access_token"]:
        raise PddError("unauthorized", f"店铺「{shop['mall_name']}」尚未授权")
    if token_valid_seconds(shop) > 3600:
        return shop["access_token"]
    if not shop["refresh_token"]:
        raise PddError("unauthorized", f"店铺「{shop['mall_name']}」缺少 refresh_token，请重新授权")
    client = PddClient()
    payload = client.refresh_token(shop["refresh_token"])
    save_token(shop["id"], payload)
    return payload["access_token"]


# ---------- 业务接口封装（返回已是内层 dict） ----------
def fetch_orders(shop, start_ts: int, end_ts: int, page: int = 1, page_size: int = 100,
                 order_status: int | None = None) -> dict:
    """成交时间查询，官方限制：起止间隔 ≤ 24 小时、仅近 3 个月。"""
    biz = {
        "start_confirm_at": start_ts,
        "end_confirm_at": end_ts,
        "page": page,
        "page_size": min(page_size, 100),
        "use_has_next": "true",
        "refund_status": 0,
    }
    if order_status is not None:
        biz["order_status"] = order_status
    return PddClient().call("pdd.order.list.get", biz, access_token=access_token_for(shop))


def fetch_order_detail(shop, order_sn: str) -> dict:
    return PddClient().call("pdd.order.information.get", {"order_sn": order_sn},
                            access_token=access_token_for(shop))


def fetch_goods_list(shop, page: int = 1, page_size: int = 100) -> dict:
    return PddClient().call(
        "pdd.goods.list.get",
        {"page": page, "page_size": min(page_size, 100)},
        access_token=access_token_for(shop),
    )


def fetch_goods_detail(shop, goods_id: int) -> dict:
    return PddClient().call("pdd.goods.detail.get", {"goods_id": goods_id},
                            access_token=access_token_for(shop))


def fetch_ad_daily(shop, start_date: str, end_date: str) -> dict:
    """推广（多多搜索/场景）日报表。需要「推广优化」类权限包。"""
    return PddClient().call(
        "pdd.ad.api.report.daily.report.query",
        {"begin_date": start_date, "end_date": end_date, "page": 1, "page_size": 100},
        access_token=access_token_for(shop),
    )


def fetch_ad_plan_list(shop, begin: str, end: str, page: int = 1) -> dict:
    biz: dict = {"begin_date": begin, "end_date": end, "page": page, "page_size": 100}
    aid = advertiser_id(shop)
    if aid:
        biz["advertiser_id"] = aid
    return PddClient().call("pdd.ad.api.plan.query.list", biz, access_token=access_token_for(shop))


def fetch_ad_unit_list(shop, plan_id: int | None = None, page: int = 1) -> dict:
    """推广单元列表；出价执行依赖 unit_id 落入 ad_targets。"""
    biz: dict = {"page": page, "page_size": 100}
    if plan_id:
        biz["plan_id"] = plan_id
    aid = advertiser_id(shop)
    if aid:
        biz["advertiser_id"] = aid
    return PddClient().call("pdd.ad.api.unit.query.list", biz, access_token=access_token_for(shop))


def selftest() -> dict:
    """用无业务权限要求的接口验证凭证是否可用。"""
    try:
        client = PddClient()
        data = client.call("pdd.time.get")
        return {"ok": True, "gateway_time": data.get("time"), "message": "client_id / secret 与网关连通正常"}
    except PddError as exc:
        return {"ok": False, "code": exc.code, "message": exc.message}


# ---------- 写接口（改价 / 改推广），都需要单独的权限包 ----------
def fetch_skus(shop, goods_id: int) -> list[dict]:
    data = PddClient().call("pdd.goods.skus.get", {"goods_id": goods_id},
                            access_token=access_token_for(shop))
    return data.get("sku_list") or data.get("skus") or []


def update_sku_price(shop, goods_id: int, prices: list[dict]) -> dict:
    """pdd.goods.sku.price.update：prices = [{sku_id, group_price(分), single_price(分)}]"""
    return PddClient().call(
        "pdd.goods.sku.price.update",
        {"goods_id": goods_id, "sku_price_list": json.dumps(prices, ensure_ascii=False)},
        access_token=access_token_for(shop),
    )


def advertiser_id(shop) -> str | None:
    """推广接口一般要 advertiser_id，取到后缓存到 config。"""
    key = f"advertiser_id:{shop['id']}"
    cached = db.get_config(key)
    if cached:
        return cached
    try:
        data = PddClient().call("pdd.ad.api.advertiser.query.account.info", {},
                                access_token=access_token_for(shop))
    except PddError:
        return None
    value = data.get("advertiserId") or data.get("advertiser_id")
    if value:
        db.set_config(key, str(value))
        return str(value)
    return None


def update_unit_bid(shop, unit_id: int, bid: int) -> dict:
    """pdd.ad.api.unit.update.unit.bid：普通推广单元出价（单位分）。"""
    biz: dict = {"unit_id": unit_id, "bid": bid}
    aid = advertiser_id(shop)
    if aid:
        biz["advertiser_id"] = aid
    return PddClient().call("pdd.ad.api.unit.update.unit.bid", biz,
                            access_token=access_token_for(shop))


def update_unit_tr_bid(shop, unit_id: int, bid: int) -> dict:
    """pdd.ad.api.unit.tr.update.optimization.bid：全站推广成交出价（单位分）。"""
    biz: dict = {"unit_id": unit_id, "optimization_bid": bid}
    aid = advertiser_id(shop)
    if aid:
        biz["advertiser_id"] = aid
    return PddClient().call("pdd.ad.api.unit.tr.update.optimization.bid", biz,
                            access_token=access_token_for(shop))


def update_plan_budget(shop, plan_id: int, max_cost: int) -> dict:
    """pdd.ad.api.plan.update.max.cost：更新日消耗上限（单位分）。"""
    biz: dict = {"plan_id": plan_id, "max_cost": max_cost}
    aid = advertiser_id(shop)
    if aid:
        biz["advertiser_id"] = aid
    return PddClient().call("pdd.ad.api.plan.update.max.cost", biz,
                            access_token=access_token_for(shop))


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
