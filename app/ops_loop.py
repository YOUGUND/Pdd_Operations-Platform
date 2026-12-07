"""一日运营总控：把数据→核算→决策→交付串成一条流水线。

对齐 docs/运营自动化蓝图.md。不默认 live 改线上。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from . import advisor, db, harness, overhead, roi_board, rules
from .sync import CST, now_iso, run_sync


def health_blockers(as_of: str | None = None, shop_id: int | None = None) -> list[dict]:
    """阻塞项：没同步、缺成本、缺固定开销、无可执行单元。"""
    board = roi_board.build(as_of=as_of, shop_id=shop_id)
    blockers: list[dict] = []
    if not board.get("synced"):
        blockers.append({
            "code": "unsynced",
            "level": "high",
            "message": f"{board.get('as_of')} 订单可能未同步，掉量/爆款不可信",
        })
    missing = board.get("missing_cost") or 0
    if missing:
        blockers.append({
            "code": "missing_cost",
            "level": "mid",
            "message": f"{missing} 个有销量商品缺成本，算不出保本投产",
        })
    month = (board.get("as_of") or "")[:7]
    oh = overhead.list_overhead(shop_id=shop_id, month=month or None)
    shops = db.query(
        "SELECT id FROM shops WHERE is_demo = 0" + (" AND id = ?" if shop_id else ""),
        ([shop_id] if shop_id else []),
    )
    if shops and not oh:
        blockers.append({
            "code": "no_overhead",
            "level": "low",
            "message": "本月未登记固定开销，加投仍按 BE0（未扣房租人工）",
        })
    units = db.query_one(
        "SELECT COUNT(*) AS n FROM ad_targets WHERE unit_id > 0"
        + (" AND shop_id = ?" if shop_id else ""),
        ([shop_id] if shop_id else []),
    )
    if not (units and units["n"]):
        blockers.append({
            "code": "no_ad_targets",
            "level": "mid",
            "message": "还没有推广单元缓存，出价类建议无法 live 执行（先同步 ad_targets）",
        })
    return blockers


def today_actions(as_of: str | None = None, shop_id: int | None = None,
                  board: dict | None = None) -> dict:
    """统一今日动作：投产分档 + 待确认执行单。"""
    board = board or roi_board.build(as_of=as_of, shop_id=shop_id)
    actions: list[dict[str, Any]] = []

    priority = {"tighten": 0, "drop": 1, "hold": 2, "scale": 3, "watch": 4}
    for r in board.get("rows") or []:
        bucket = r.get("bucket")
        if bucket not in priority:
            continue
        actions.append({
            "id": f"roi:{r.get('shop_id')}:{r.get('goods_id')}:{bucket}",
            "shop": r.get("shop"),
            "shop_id": r.get("shop_id"),
            "goods": r.get("goods"),
            "goods_id": r.get("goods_id"),
            "kind": r.get("action") or f"roi_{bucket}",
            "source": "roi_board",
            "bucket": bucket,
            "be0": r.get("breakeven_roi"),
            "be_star": r.get("true_breakeven_roi"),
            "suggested": r.get("suggested_roi"),
            "api_ready": False,  # 目标投产默认走后台路径
            "path": r.get("path"),
            "console_url": r.get("console_url"),
            "risk": "high" if bucket in {"tighten", "drop"} else ("low" if bucket == "scale" else "medium"),
            "status": "suggested",
            "summary": r.get("advice") or r.get("action_label"),
            "rank_hint": priority[bucket],
        })

    props = rules.list_proposals(status="pending", shop_id=shop_id, limit=50)
    for p in props.get("rows") or []:
        actions.append({
            "id": f"proposal:{p.get('id')}",
            "shop": p.get("shop_name"),
            "shop_id": p.get("shop_id"),
            "goods": p.get("target_name"),
            "goods_id": None,
            "kind": p.get("kind"),
            "source": "rules",
            "bucket": None,
            "be0": None,
            "be_star": None,
            "suggested": p.get("suggested_value"),
            "api_ready": p.get("kind") in {"price", "ad_bid", "ad_budget"},
            "path": "决策中心确认后执行",
            "console_url": None,
            "risk": p.get("risk") or "medium",
            "status": p.get("status") or "pending",
            "summary": p.get("reason") or p.get("narrative") or "",
            "proposal_id": p.get("id"),
            "rank_hint": 0 if p.get("risk") == "high" else 1,
        })

    actions.sort(key=lambda x: (x.get("rank_hint", 9), 0 if x.get("api_ready") else 1))
    return {
        "as_of": board.get("as_of"),
        "counts": {
            "total": len(actions),
            "roi": sum(1 for a in actions if a["source"] == "roi_board"),
            "executable": sum(1 for a in actions if a.get("api_ready")),
            "pending_proposals": len(props.get("rows") or []),
        },
        "board_counts": board.get("counts"),
        "actions": actions[:40],
        "blockers": health_blockers(as_of=board.get("as_of"), shop_id=shop_id),
    }


def run_daily(
    *,
    as_of: str | None = None,
    shop_id: int | None = None,
    do_sync: bool = False,
    sync_days: int = 3,
    generate_rules: bool = True,
    with_agent: bool = True,
    save_deliverable: bool = True,
) -> dict:
    """一日闭环。do_sync 默认 False，避免计划任务在 token 失效时反复打接口；
    正式调度建议显式传 --sync。"""
    steps: list[dict[str, Any]] = []
    started = now_iso()

    if do_sync:
        shop_ids = [shop_id] if shop_id else None
        sync_result = run_sync(
            days_back=sync_days,
            kinds=("orders", "goods", "ads", "ad_targets"),
            shop_ids=shop_ids,
        )
        err_n = sum(
            1 for item in sync_result
            for r in (item.get("results") or {}).values()
            if not r.get("ok")
        )
        steps.append({
            "id": "sync",
            "ok": err_n == 0,
            "detail": f"shops={len(sync_result)} errors={err_n}",
            "raw": sync_result,
        })
    else:
        steps.append({"id": "sync", "ok": True, "detail": "skipped"})

    board = roi_board.build(as_of=as_of, shop_id=shop_id)
    steps.append({
        "id": "accounting",
        "ok": True,
        "detail": f"synced={board.get('synced')} rows={len(board.get('rows') or [])}",
    })

    rules_result = None
    if generate_rules:
        rules_result = rules.generate(shop_id=shop_id, days=7)
        steps.append({
            "id": "rules",
            "ok": True,
            "detail": f"created={rules_result.get('created')} updated={rules_result.get('updated')}",
        })
    else:
        steps.append({"id": "rules", "ok": True, "detail": "skipped"})

    advice = None
    if with_agent:
        advice = advisor.advise(as_of=board.get("as_of"), shop_id=shop_id, board=board)
        steps.append({
            "id": "advise",
            "ok": True,
            "detail": f"source={advice.get('source')} priority={len(advice.get('priority') or [])}",
        })
    else:
        steps.append({"id": "advise", "ok": True, "detail": "skipped"})

    pack = harness.build_deliverable(board, advice)
    # 把统一动作与阻塞项塞进交付件，便于验收
    unified = today_actions(as_of=board.get("as_of"), shop_id=shop_id, board=board)
    pack["today_actions_counts"] = unified.get("counts")
    pack["blockers"] = unified.get("blockers")
    pack["acceptance"] = list(pack.get("acceptance") or []) + [
        {
            "check": "no_high_blockers",
            "pass": not any(b.get("level") == "high" for b in unified.get("blockers") or []),
            "note": "无高优先级阻塞（如未同步）",
        },
    ]

    paths = {}
    if save_deliverable:
        paths = harness.save_deliverable(pack)
        steps.append({"id": "export", "ok": True, "detail": json.dumps(paths, ensure_ascii=False)})
    else:
        steps.append({"id": "export", "ok": True, "detail": "not_saved"})

    # 落一条运行日志，方便设置页/复盘查看
    db.execute(
        "INSERT INTO sync_logs(kind, shop_id, status, rows, message, started_at, finished_at) VALUES(?,?,?,?,?,?,?)",
        (
            "ops_daily",
            shop_id,
            "success" if all(s.get("ok") for s in steps) else "partial",
            unified.get("counts", {}).get("total") or 0,
            json.dumps({"steps": [{"id": s["id"], "ok": s["ok"], "detail": s.get("detail")} for s in steps]},
                       ensure_ascii=False)[:500],
            started,
            now_iso(),
        ),
    )

    return {
        "pillar": "ops_loop",
        "as_of": board.get("as_of"),
        "started_at": started,
        "finished_at": now_iso(),
        "steps": steps,
        "blockers": unified.get("blockers"),
        "today_actions": unified,
        "advice_source": (advice or {}).get("source"),
        "rules": rules_result,
        "paths": paths,
        "pack": pack,
    }


def from_query(q: dict) -> dict:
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
        as_of = parse_date(str(q.get("as_of")), datetime.now(CST).date()).isoformat()

    def flag(key: str, default: bool) -> bool:
        if key not in q:
            return default
        return str(q.get(key)).lower() not in {"0", "false", "no"}

    return run_daily(
        as_of=as_of,
        shop_id=shop_id,
        do_sync=flag("sync", False),
        sync_days=int(q.get("sync_days") or q.get("days") or 3),
        generate_rules=flag("rules", True),
        with_agent=flag("with_agent", True),
        save_deliverable=flag("save", True),
    )
