"""决策台账：记录「我动了什么」和「动完结果如何」。

这是整个系统里唯一能让你「越用越准」的地方。没有它：
- 不知道哪条规则你从来不理（可能该删）
- 不知道哪次判断是瞎猜（可能该校准阈值）
- 一个月后只能说「我好像改过不少」，说不出「其中 12 次白折腾」

用法上分两步：
1. 改之前/改之后记一条（30 秒）
2. 一周后回填「实际效果」（30 秒）

金额一律存「分」，投产比存「×100 的整数」，与项目其他部分保持一致。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
import sqlite3
from typing import Any

from . import db, platform

MONEY = "fen"
ROI = "roi_x100"

OUTCOME_LABEL = {
    "good": "有效",
    "flat": "没变化",
    "bad": "白折腾",
    "unclear": "说不清",
}
STATUS_LABEL = {"planned": "待执行", "done": "已执行", "skipped": "没做"}

# 简写 → (调高, 调低)。方向由 before/after 自动判断，命令行少打几个字。
ALIASES: dict[str, tuple[str, str]] = {
    "price": ("price_up", "price_down"),
    "ad_roi": ("ad_roi_up", "ad_roi_down"),
}


def resolve_action(action: str, before: Any = None, after: Any = None) -> str:
    """把 price / ad_roi 这类简写解析成带方向的完整动作名。"""
    if action in ALIASES:
        up, down = ALIASES[action]
        try:
            b = float(str(before).replace(",", "").replace("元", ""))
            a = float(str(after).replace(",", "").replace("元", ""))
            return up if a >= b else down
        except (TypeError, ValueError):
            return up
    return action


# ---------------------------------------------------------------- 单位处理
def to_stored(value: float | int | str, unit: str) -> int:
    """把用户输入（元 / 倍数）转成库里的整数。"""
    v = float(str(value).replace(",", "").replace("元", "").strip())
    if unit == ROI:
        return int(round(v * 100))
    return int(round(v * 100))  # 元 → 分


def fmt(value: int | None, unit: str) -> str:
    """库里的整数 → 人类可读。"""
    if value is None:
        return "—"
    if unit == ROI:
        return f"{value/100:.2f}"
    return f"{value/100:,.2f} 元"


# ---------------------------------------------------------------- 写台账
def add(
    action: str,
    target_name: str,
    *,
    before: float | int | str | None = None,
    after: float | int | str | None = None,
    target_type: str = "goods",
    target_id: str | int | None = None,
    shop_id: int | None = None,
    reason: str | None = None,
    expected: str | None = None,
    decided_on: str | None = None,
    review_days: int = 7,
    source: str = "manual",
    proposal_id: int | None = None,
    unit: str | None = None,
) -> int:
    """记一条决策。返回台账 id。"""
    action = resolve_action(action, before, after)
    if unit is None:
        # 投产比类动作用倍数记，其余按金额（分）记
        unit = ROI if "roi" in action else MONEY
    if action not in platform.ACTION_LABEL:
        action = "other"

    day = decided_on or date.today().isoformat()
    due = (date.fromisoformat(day) + timedelta(days=review_days)).isoformat()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    return db.execute(
        "INSERT INTO decisions(decided_on, shop_id, action, target_type, target_id,"
        " target_name, before_value, after_value, unit, reason, expected, source,"
        " proposal_id, status, review_due, created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'planned',?,?)",
        (
            day, shop_id, action, target_type,
            None if target_id is None else str(target_id),
            target_name,
            None if before is None else to_stored(before, unit),
            None if after is None else to_stored(after, unit),
            unit, reason, expected, source, proposal_id, due, now,
        ),
    )


def from_proposal(pid: int, *, shop_id: int | None = None, reason: str | None = None) -> int:
    """把一条建议单直接转成台账记录（你决定采纳它时用）。"""
    p = db.query_one("SELECT * FROM proposals WHERE id = ?", (pid,))
    if not p:
        raise ValueError(f"找不到建议单 #{pid}")
    action_map = {
        "price": "price_up" if (p["suggested_value"] or 0) > (p["current_value"] or 0) else "price_down",
        "ad_bid": "ad_roi_up",
        "ad_budget": "ad_budget",
        "ad_status": "ad_pause",
        "stock": "stock",
    }
    action = action_map.get(p["kind"], "other")
    did = add(
        action,
        p["target_name"] or p["target_id"],
        before=p["current_value"], after=p["suggested_value"],
        target_type=p["target_type"], target_id=p["target_id"],
        shop_id=shop_id or p["shop_id"],
        reason=reason or p["reason"] or p["narrative"],
        expected=p["est_impact"],
        source="proposal", proposal_id=p["id"],
        unit=ROI if "roi" in action else MONEY,
    )
    db.execute("UPDATE proposals SET status = 'approved', decided_at = ?, decided_by = 'me'"
               " WHERE id = ? AND status = 'pending'",
               (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), pid))
    return did


def mark_done(did: int, *, actual: float | int | str | None = None) -> None:
    """标记为已执行；如果给了实际值，顺便记下来（这就是自动对账的入口）。"""
    row = db.query_one("SELECT unit FROM decisions WHERE id = ?", (did,))
    if not row:
        raise ValueError(f"找不到台账 #{did}")
    actual_stored = None if actual is None else to_stored(actual, row["unit"])
    db.execute(
        "UPDATE decisions SET status = 'done', actual_value = COALESCE(?, actual_value) WHERE id = ?",
        (actual_stored, did),
    )


def review(did: int, outcome: str, *, actual: float | int | str | None = None,
           note: str | None = None) -> None:
    """回填效果。outcome: good / flat / bad / unclear。"""
    if outcome not in OUTCOME_LABEL:
        raise ValueError(f"outcome 只能是 {list(OUTCOME_LABEL)}")
    row = db.query_one("SELECT unit FROM decisions WHERE id = ?", (did,))
    if not row:
        raise ValueError(f"找不到台账 #{did}")
    actual_stored = None if actual is None else to_stored(actual, row["unit"])
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.execute(
        "UPDATE decisions SET outcome = ?, reviewed_at = ?, status = 'done',"
        " actual_value = COALESCE(?, actual_value), note = COALESCE(?, note) WHERE id = ?",
        (outcome, now, actual_stored, note, did),
    )


# ---------------------------------------------------------------- 读台账
def listing(*, days: int | None = 7, status: str | None = None, limit: int = 50) -> list[sqlite3.Row]:
    sql = "SELECT * FROM decisions WHERE 1=1"
    args: list[Any] = []
    if days:
        sql += " AND decided_on >= ?"
        args.append((date.today() - timedelta(days=days)).isoformat())
    if status:
        sql += " AND status = ?"
        args.append(status)
    sql += " ORDER BY decided_on DESC, id DESC LIMIT ?"
    args.append(limit)
    return db.query(sql, tuple(args))


def due_reviews(as_of: str | None = None) -> list[sqlite3.Row]:
    """到期该回填效果的（还没回填的）。"""
    day = as_of or date.today().isoformat()
    return db.query(
        "SELECT * FROM decisions WHERE reviewed_at IS NULL AND review_due <= ?"
        " ORDER BY review_due, id",
        (day,),
    )


def stats(days: int = 30) -> dict:
    """这段时间的台账统计 —— 「我改了多少、多少有效、多少白折腾」。"""
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = db.query("SELECT * FROM decisions WHERE decided_on >= ?", (since,))

    by_action: dict[str, int] = {}
    outcomes = {k: 0 for k in OUTCOME_LABEL}
    statuses = {k: 0 for k in STATUS_LABEL}
    wasted: list[dict] = []
    reviewed = 0
    for r in rows:
        by_action[r["action"]] = by_action.get(r["action"], 0) + 1
        statuses[r["status"]] = statuses.get(r["status"], 0) + 1
        if r["outcome"]:
            reviewed += 1
            outcomes[r["outcome"]] = outcomes.get(r["outcome"], 0) + 1
            if r["outcome"] == "bad":
                wasted.append({
                    "id": r["id"], "day": r["decided_on"],
                    "action": platform.label(r["action"]),
                    "target": r["target_name"],
                    "before": fmt(r["before_value"], r["unit"]),
                    "after": fmt(r["after_value"], r["unit"]),
                    "note": r["note"],
                })
    return {
        "days": days,
        "total": len(rows),
        "reviewed": reviewed,
        "by_action": by_action,
        "by_status": statuses,
        "by_outcome": outcomes,
        "wasted": wasted,
    }


def render_row(r: Any) -> str:
    b = fmt(r["before_value"], r["unit"])
    a = fmt(r["after_value"], r["unit"])
    outcome = OUTCOME_LABEL.get(r["outcome"] or "", "待回填")
    due = r["review_due"] or ""
    return (f"#{r['id']:<4} {r['decided_on']}  {platform.label(r['action']):10s}"
            f" {r['target_name'][:22]:24s} {b:>12s} → {a:<12s}"
            f" {STATUS_LABEL.get(r['status'], r['status']):6s} {outcome:5s} 回填日 {due}")
