"""决策中心的接口：建议生成、审批、执行、回滚、成本与参数。

放在单独模块里，避免 api.py 继续膨胀。
"""
from __future__ import annotations

import json

from . import costing, db, execution, jst, llm, params, rules
from .api import ApiError
from .sync import now_iso


def _admin(user: dict | None) -> None:
    if not user or user.get("role") != "admin":
        raise ApiError("需要管理员权限", 403)


def decision_list(q: dict) -> dict:
    status = q.get("status") or "pending"
    shop_id = int(q["shop"]) if str(q.get("shop") or "").isdigit() and int(q.get("shop") or 0) else None
    data = rules.list_proposals(status, shop_id)
    data["summary"] = execution.exec_summary()
    data["params"] = {
        "target_margin": params.load()["target_margin"],
        "min_margin": params.load()["min_margin"],
        "max_price_delta": params.load()["max_price_delta"],
        "max_bid_delta": params.load()["max_bid_delta"],
    }
    return data


def decision_generate(q: dict, body: dict, user: dict) -> dict:
    _admin(user)
    days = int(body.get("days") or 7)
    days = max(3, min(days, 30))
    shop_id = int(body.get("shop_id") or 0) or None
    result = rules.generate(shop_id=shop_id, days=days)
    return result


def decision_approve(q: dict, body: dict, user: dict) -> dict:
    _admin(user)
    pid = int(body.get("id") or 0)
    if not pid:
        raise ApiError("缺少建议 id")
    return execution.approve(pid, user["username"], body.get("note") or "")


def decision_reject(q: dict, body: dict, user: dict) -> dict:
    _admin(user)
    pid = int(body.get("id") or 0)
    if not pid:
        raise ApiError("缺少建议 id")
    return execution.reject(pid, user["username"], body.get("note") or "")


def decision_preview(q: dict) -> dict:
    pid = int(q.get("id") or 0)
    if not pid:
        raise ApiError("缺少建议 id")
    try:
        return execution.preview(pid, q.get("mode"))
    except execution.ExecError as exc:
        raise ApiError(exc.message, 409, exc.code)


def decision_execute(q: dict, body: dict, user: dict) -> dict:
    _admin(user)
    pid = int(body.get("id") or 0)
    if not pid:
        raise ApiError("缺少建议 id")
    try:
        return execution.execute(pid, user["username"], body.get("mode"))
    except execution.ExecError as exc:
        raise ApiError(exc.message, 409, exc.code)


def decision_rollback(q: dict, body: dict, user: dict) -> dict:
    _admin(user)
    eid = int(body.get("execution_id") or 0)
    if not eid:
        raise ApiError("缺少执行记录 id")
    try:
        return execution.rollback(eid, user["username"])
    except execution.ExecError as exc:
        raise ApiError(exc.message, 409, exc.code)


def executions_list(q: dict) -> dict:
    return {"rows": execution.list_executions(int(q.get("limit") or 100)),
            "summary": execution.exec_summary()}


def costs_list(q: dict) -> dict:
    shop_id = int(q["shop"]) if str(q.get("shop") or "").isdigit() and int(q.get("shop") or 0) else None
    data = costing.table(shop_id, (q.get("q") or "").strip())
    data["jst_configured"] = jst.is_configured()
    return data


def costs_import(q: dict, body: dict, user: dict) -> dict:
    _admin(user)
    text = body.get("csv") or ""
    if not text.strip():
        raise ApiError("没有收到文件内容")
    shop_id = int(body.get("shop_id") or 0) or None
    default_ship = int(float(body.get("default_ship") or 0) * 100)
    try:
        return costing.import_csv(text.encode("utf-8"), shop_id=shop_id, default_ship=default_ship)
    except ValueError as exc:
        raise ApiError(str(exc))


def costs_template() -> tuple[str, bytes]:
    content = (
        "商家编码,商品名称,成本价,包材,运费\n"
        "SN10001,双桥味精 200g 家用小袋装,2.30,0.20,0.60\n"
        "SN10002,双桥味精 400g 家庭装,4.60,0.25,0.70\n"
    )
    return "成本导入模板.csv", ("\ufeff" + content).encode("utf-8")


def costs_jst_sync(q: dict, body: dict, user: dict) -> dict:
    _admin(user)
    shop_id = int(body.get("shop_id") or 0) or None
    return jst.sync_costs(shop_id)


def params_get() -> dict:
    cfg = params.load()
    return {
        "params": cfg,
        "jst": {"configured": jst.is_configured(),
                "partnerid": jst.config()["partnerid"],
                "base": jst.config()["base"]},
        "llm": {"enabled": cfg.get("llm_enabled", 0) == 1,
                "base_url": cfg.get("llm_base_url"),
                "model": cfg.get("llm_model"),
                "has_key": bool(db.get_config("llm_api_key"))},
    }


def params_save(q: dict, body: dict, user: dict) -> dict:
    _admin(user)
    guard_keys = {"platform_fee_rate", "target_margin", "min_margin", "max_price_delta",
                  "max_bid_delta", "daily_exec_limit", "stock_high_days", "stock_low_days"}
    patch = {k: v for k, v in body.items() if k in guard_keys}
    if "exec_mode" in body and body["exec_mode"] in {"dry_run", "live"}:
        patch["exec_mode"] = body["exec_mode"]
    if "llm_enabled" in body:
        patch["llm_enabled"] = 1 if body["llm_enabled"] else 0
    if body.get("llm_base_url"):
        patch["llm_base_url"] = body["llm_base_url"].strip()
    if body.get("llm_model"):
        patch["llm_model"] = body["llm_model"].strip()
    if patch:
        params.update(patch)
    if body.get("llm_api_key"):
        db.set_config("llm_api_key", body["llm_api_key"].strip())
    for key, field in (("jst_partnerid", "jst_partnerid"), ("jst_partnerkey", "jst_partnerkey"),
                       ("jst_token", "jst_token"), ("jst_base", "jst_base")):
        if body.get(field):
            db.set_config(key, body[field].strip())
    return {"ok": True, "params": params.load()}


def llm_test(q: dict) -> dict:
    return llm.test()


def llm_explain(q: dict, body: dict, user: dict) -> dict:
    _admin(user)
    pid = int(body.get("id") or 0)
    row = db.query_one("SELECT * FROM proposals WHERE id = ?", (pid,))
    if not row:
        raise ApiError("建议不存在")
    proposal = dict(row)
    try:
        evidence = json.loads(proposal.get("evidence") or "{}")
    except ValueError:
        evidence = {}
    proposal["evidence"] = evidence
    try:
        text = llm.explain(proposal)
    except llm.LlmError as exc:
        raise ApiError(f"生成解读失败：{exc}", 502)
    db.execute("UPDATE proposals SET narrative = ? WHERE id = ?", (text, pid))
    return {"ok": True, "narrative": text}
