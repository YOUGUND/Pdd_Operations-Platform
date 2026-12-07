"""执行层：人工确认 → 护栏校验 → 调用拼多多写接口 → 记录审计 → 可回滚。

安全设计（这一段是整条链路里最不能省的地方）：
1. 默认 dry_run，只在本地记录「将会改什么」，不碰线上；
2. live 模式必须显式在设置里切换，且每次执行前弹窗二次确认；
3. 执行前重新校验护栏（毛利、调价幅度、今日执行条数），不信任建议生成时的结论；
4. 每次执行都落 executions 表，保存改前/改后值，支持一键回滚；
5. 演示店铺永远不许执行。
"""
from __future__ import annotations

import json
from datetime import datetime

from . import db, params, pdd_api
from .pdd_api import PddError
from .sync import CST, now_iso


class ExecError(Exception):
    def __init__(self, message: str, code: str = "exec_error"):
        super().__init__(message)
        self.message = message
        self.code = code


def _get_proposal(pid: int) -> dict:
    row = db.query_one("SELECT * FROM proposals WHERE id = ?", (pid,))
    if not row:
        raise ExecError("建议不存在", "not_found")
    return dict(row)


def _get_shop(shop_id: int | None) -> dict:
    row = db.query_one("SELECT * FROM shops WHERE id = ?", (shop_id,))
    if not row:
        raise ExecError("找不到对应店铺，无法执行", "shop_missing")
    return dict(row)


def _today_exec_count() -> int:
    today = datetime.now(CST).strftime("%Y-%m-%d")
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM executions WHERE dry_run = 0 AND date(created_at) = ?", (today,))
    return row["n"] if row else 0


# ---------------- 审批 ----------------
def approve(pid: int, user: str, note: str = "") -> dict:
    p = _get_proposal(pid)
    if p["status"] not in {"pending", "approved"}:
        raise ExecError(f"当前状态是 {p['status']}，不能再确认")
    db.execute("UPDATE proposals SET status='approved', decided_at=?, decided_by=? WHERE id=?",
               (now_iso(), user, pid))
    if note:
        db.execute("UPDATE proposals SET narrative = COALESCE(narrative,'') || ? WHERE id = ?",
                   (f"\n[确认备注] {note}", pid))
    return {"ok": True, "status": "approved"}


def reject(pid: int, user: str, note: str = "") -> dict:
    p = _get_proposal(pid)
    if p["status"] in {"executed", "rolled_back"}:
        raise ExecError("已执行的建议不能驳回")
    db.execute("UPDATE proposals SET status='rejected', decided_at=?, decided_by=? WHERE id=?",
               (now_iso(), user, pid))
    if note:
        db.execute("UPDATE proposals SET narrative = COALESCE(narrative,'') || ? WHERE id = ?",
                   (f"\n[驳回原因] {note}", pid))
    return {"ok": True, "status": "rejected"}


# ---------------- 生成执行计划（不产生副作用） ----------------
def _build_plan(p: dict, mode: str) -> dict:
    """把建议单翻译成具体的接口调用参数，并在这一步做护栏校验。"""
    cfg = params.coerce_rates(params.load())
    kind = p["kind"]
    warnings: list[str] = []

    if kind == "price":
        if p["target_type"] != "goods":
            raise ExecError("改价建议的目标必须是商品")
        goods_id = int(p["target_id"])
        current, suggested = int(p["current_value"]), int(p["suggested_value"])
        if current <= 0:
            raise ExecError("当前价格异常，拒绝执行")
        delta = abs(suggested - current) / current
        if delta > cfg["max_price_delta"] + 1e-6:
            raise ExecError(
                f"调价幅度 {delta*100:.1f}% 超过单次上限 {cfg['max_price_delta']*100:.0f}%，请分批调整")
        # 用最新成本重算底线，防止成本同步后建议已过期。
        # 规则：只要这次调整让毛利变得更差、且落在底线以下，就拦；
        # 如果本来就是亏的、这次是往好的方向调（但仍未到线），放行并提示需分批。
        from . import costing

        cost_row = db.query_one(
            "SELECT * FROM sku_cost WHERE goods_id = ? ORDER BY cost_price DESC LIMIT 1", (goods_id,))
        if cost_row:
            after = costing.economics(suggested, cost_row, cfg)
            now = costing.economics(current, cost_row, cfg)
            if after["margin_rate"] / 100 < cfg["min_margin"]:
                if suggested < current:
                    raise ExecError(
                        f"改到 {suggested/100:.2f} 元后毛利只有 {after['margin_rate']}%，"
                        f"低于最低线 {cfg['min_margin']*100:.0f}%，已拦截")
                warnings.append(
                    f"调后毛利率 {after['margin_rate']}% 仍低于底线 "
                    f"{cfg['min_margin']*100:.0f}%（原为 {now['margin_rate']}%），属于分批修正的一步")
        shop = _get_shop(p["shop_id"])
        sku_prices: list[dict] = []
        sku_note = ""
        skus: list[dict] = []
        if mode == "live":
            skus = pdd_api.fetch_skus(shop, goods_id)
        if skus:
            same_band = [s for s in skus
                         if abs(int(s.get("group_price") or s.get("multi_price") or 0) - current) <= 1]
            target = same_band if same_band else (skus if len(skus) == 1 else [])
            for s in target:
                sku_id = int(s.get("sku_id") or 0)
                if not sku_id:
                    continue
                single = int(s.get("single_price") or 0)
                if single and single >= suggested:
                    new_single = single
                else:
                    new_single = int(round(suggested * 1.1))
                sku_prices.append({"sku_id": sku_id, "group_price": suggested,
                                   "single_price": new_single})
            if not sku_prices:
                raise ExecError("该商品有多个 SKU 且价格不一致，无法安全批量改价，请到后台单独处理")
            sku_note = f"影响 {len(sku_prices)} 个 SKU"
        else:
            warnings.append("未取到 SKU 列表（模拟模式或缺少商品查询权限），执行时将按商品全量 SKU 处理")
        return {
            "action": "sku_price_update",
            "api": "pdd.goods.sku.price.update",
            "payload": {"goods_id": goods_id, "sku_price_list": sku_prices},
            "shop": shop,
            "before": current,
            "after": suggested,
            "unit": "分",
            "warnings": warnings,
            "note": sku_note,
        }

    if kind == "ad_bid":
        unit_id = int(p["target_id"])
        current, suggested = int(p["current_value"]), int(p["suggested_value"])
        if current <= 0:
            raise ExecError("当前出价异常，拒绝执行")
        delta = abs(suggested - current) / current
        if delta > cfg["max_bid_delta"] + 1e-6:
            raise ExecError(
                f"出价调整幅度 {delta*100:.0f}% 超过单次上限 {cfg['max_bid_delta']*100:.0f}%")
        unit = db.query_one("SELECT * FROM ad_targets WHERE unit_id = ?", (unit_id,))
        if not unit:
            raise ExecError("找不到推广单元，请先同步推广数据")
        shop = _get_shop(unit["shop_id"])
        is_tr = (unit["scene"] or "").lower() in {"tr", "全站推广"}
        return {
            "action": "unit_tr_bid_update" if is_tr else "unit_bid_update",
            "api": "pdd.ad.api.unit.tr.update.optimization.bid" if is_tr
                   else "pdd.ad.api.unit.update.unit.bid",
            "payload": {"unit_id": unit_id, ("optimization_bid" if is_tr else "bid"): suggested},
            "shop": shop,
            "before": current,
            "after": suggested,
            "unit": "分",
            "warnings": warnings,
            "note": unit["unit_name"] or unit["plan_name"] or "",
        }

    raise ExecError(f"暂不支持执行这类建议：{kind}")


def preview(pid: int, mode: str | None = None) -> dict:
    p = _get_proposal(pid)
    mode = mode or params.exec_mode()
    plan = _build_plan(p, "dry_run" if mode == "dry_run" else "live")
    return {
        "proposal": p,
        "mode": mode,
        "action": plan["action"],
        "api": plan["api"],
        "payload": plan["payload"],
        "shop": plan["shop"]["mall_name"],
        "before": plan["before"],
        "after": plan["after"],
        "warnings": plan["warnings"],
        "note": plan["note"],
        "delta_pct": round((plan["after"] - plan["before"]) / plan["before"] * 100, 2),
    }


# ---------------- 执行 ----------------
def execute(pid: int, user: str, mode: str | None = None) -> dict:
    p = _get_proposal(pid)
    if p["status"] == "executed":
        raise ExecError("这条建议已经执行过了")
    if p["status"] == "rejected":
        raise ExecError("这条建议已被驳回")
    mode = mode or params.exec_mode()
    if mode not in {"dry_run", "live"}:
        raise ExecError("执行模式只能是 dry_run 或 live")

    cfg = params.load()
    if mode == "live":
        used = _today_exec_count()
        if used >= int(cfg["daily_exec_limit"]):
            raise ExecError(f"今日已执行 {used} 条，达到上限 {cfg['daily_exec_limit']}，明天再改")

    plan = _build_plan(p, mode)
    shop = plan["shop"]
    if shop.get("is_demo") and mode == "live":
        raise ExecError("这是演示店铺，不能执行真实改价")

    status, message = "success", ""
    if mode == "live":
        try:
            if plan["action"] == "sku_price_update":
                if not plan["payload"]["sku_price_list"]:
                    raise ExecError("没有可修改的 SKU")
                pdd_api.update_sku_price(shop, plan["payload"]["goods_id"],
                                        plan["payload"]["sku_price_list"])
            elif plan["action"] == "unit_bid_update":
                pdd_api.update_unit_bid(shop, plan["payload"]["unit_id"], plan["payload"]["bid"])
            elif plan["action"] == "unit_tr_bid_update":
                pdd_api.update_unit_tr_bid(shop, plan["payload"]["unit_id"],
                                           plan["payload"]["optimization_bid"])
            else:
                raise ExecError(f"未知动作：{plan['action']}")
        except PddError as exc:
            status, message = "failed", f"{exc.code}: {exc.message}"
        except ExecError as exc:
            status, message = "failed", exc.message

    exec_id = db.execute(
        """INSERT INTO executions(proposal_id, shop_id, action, target_id, payload, before_value,
               after_value, dry_run, status, message, operator, created_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (pid, p["shop_id"], plan["action"], p["target_id"],
         json.dumps(plan["payload"], ensure_ascii=False), plan["before"], plan["after"],
         1 if mode == "dry_run" else 0, status, message, user, now_iso()),
    )

    if status == "failed":
        db.execute("UPDATE proposals SET status='failed' WHERE id=?", (pid,))
        raise ExecError(f"执行失败：{message}")

    db.execute("UPDATE proposals SET status='executed', executed_at=?, "
               "decided_at=COALESCE(decided_at, ?), decided_by=COALESCE(decided_by, ?) WHERE id=?",
               (now_iso(), now_iso(), user, pid))
    return {
        "ok": True,
        "execution_id": exec_id,
        "dry_run": mode == "dry_run",
        "action": plan["action"],
        "before": plan["before"],
        "after": plan["after"],
        "message": ("模拟执行完成：未改动线上数据，只记录了将执行的参数" if mode == "dry_run"
                    else "已提交到拼多多，稍等 1-2 分钟生效"),
    }


def rollback(exec_id: int, user: str) -> dict:
    row = db.query_one("SELECT * FROM executions WHERE id = ?", (exec_id,))
    if not row:
        raise ExecError("执行记录不存在")
    if row["rolled_back_at"]:
        raise ExecError("这条已经回滚过了")
    if row["status"] != "success":
        raise ExecError("只有执行成功的记录才能回滚")

    payload = json.loads(row["payload"] or "{}")
    before, after = row["before_value"], row["after_value"]
    shop = _get_shop(row["shop_id"])
    message = ""
    if not row["dry_run"]:
        if shop.get("is_demo"):
            raise ExecError("演示店铺不允许回滚调用")
        try:
            if row["action"] == "sku_price_update":
                restore = [{"sku_id": s["sku_id"], "group_price": before,
                            "single_price": max(before, int(s.get("single_price") or before))}
                           for s in payload.get("sku_price_list", [])]
                if not restore:
                    raise ExecError("原执行记录里没有 SKU 信息，无法回滚，请到后台手动改回")
                pdd_api.update_sku_price(shop, payload["goods_id"], restore)
            elif row["action"] == "unit_bid_update":
                pdd_api.update_unit_bid(shop, payload["unit_id"], before)
            elif row["action"] == "unit_tr_bid_update":
                pdd_api.update_unit_tr_bid(shop, payload["unit_id"], before)
            else:
                raise ExecError("未知动作，无法回滚")
        except PddError as exc:
            raise ExecError(f"回滚失败：{exc.code} {exc.message}")

    db.execute("UPDATE executions SET rolled_back_at = ? WHERE id = ?", (now_iso(), exec_id))
    if row["proposal_id"]:
        db.execute("UPDATE proposals SET status='rolled_back' WHERE id = ?", (row["proposal_id"],))
        db.execute(
            """INSERT INTO executions(proposal_id, shop_id, action, target_id, payload, before_value,
                   after_value, dry_run, status, message, operator, created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (row["proposal_id"], row["shop_id"], row["action"] + "_rollback", row["target_id"],
             json.dumps(payload, ensure_ascii=False), after, before, row["dry_run"], "success",
             f"回滚执行记录 #{exec_id}：{user} 操作", user, now_iso()),
        )
    return {"ok": True, "message": "已回滚" + ("" if not row["dry_run"] else "（模拟记录，未动线上）")}


def list_executions(limit: int = 100) -> list[dict]:
    rows = db.query(
        """SELECT e.*, p.kind, p.target_name, s.mall_name AS shop_name
           FROM executions e
           LEFT JOIN proposals p ON p.id = e.proposal_id
           LEFT JOIN shops s ON s.id = e.shop_id
           ORDER BY e.id DESC LIMIT ?""",
        (limit,),
    )
    out = []
    for r in rows:
        item = dict(r)
        try:
            item["payload"] = json.loads(item["payload"] or "{}")
        except ValueError:
            item["payload"] = {}
        out.append(item)
    return out


def exec_summary() -> dict:
    cfg = params.load()
    counts = {r["status"]: r["n"] for r in db.query(
        "SELECT status, COUNT(*) AS n FROM proposals GROUP BY status")}
    today = datetime.now(CST).strftime("%Y-%m-%d")
    used = _today_exec_count()
    live_rows = db.query_one(
        "SELECT COUNT(*) AS n FROM executions WHERE dry_run = 0 AND status='success'")["n"]
    return {
        "mode": cfg["exec_mode"],
        "daily_limit": cfg["daily_exec_limit"],
        "used_today": used,
        "live_total": live_rows,
        "pending": counts.get("pending", 0),
        "approved": counts.get("approved", 0),
        "executed": counts.get("executed", 0),
        "rejected": counts.get("rejected", 0),
        "failed": counts.get("failed", 0),
        "rolled_back": counts.get("rolled_back", 0),
    }
