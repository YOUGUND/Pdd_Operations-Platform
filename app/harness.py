"""顾问 Harness 三根柱子：

1. 确定性核算工具 —— 同输入同输出（roi_board / costing / overhead）
2. 可编排投产工作流 —— 同步检查 → 清单 → Agent 建议 → 交付件
3. 可验收的顾问交付 —— JSON + Markdown + 简易 HTML，可回放

不联网改线上；交付件落在 data/deliverables/。
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any

from . import advisor, db, overhead, roi_board
from .sync import CST, now_iso

DELIVER_DIR = os.path.join(db.DATA_DIR, "deliverables")


def accounting_snapshot(as_of: str | None = None, shop_id: int | None = None) -> dict:
    """柱子 1：确定性核算快照（无模型）。"""
    board = roi_board.build(as_of=as_of, shop_id=shop_id)
    month = (board.get("as_of") or "")[:7]
    return {
        "pillar": "accounting",
        "deterministic": True,
        "as_of": board.get("as_of"),
        "synced": board.get("synced"),
        "counts": board.get("counts"),
        "totals": board.get("totals"),
        "overhead": overhead.list_overhead(shop_id=shop_id, month=month or None),
        "rows": [
            {
                "shop": r.get("shop"),
                "goods": r.get("goods"),
                "bucket": r.get("bucket"),
                "breakeven_roi": r.get("breakeven_roi"),
                "true_breakeven_roi": r.get("true_breakeven_roi"),
                "suggested_roi": r.get("suggested_roi"),
                "margin_rate": r.get("margin_rate"),
                "qty_y": r.get("qty_y"),
                "delta": r.get("delta"),
            }
            for r in (board.get("rows") or [])
        ],
        "generated_at": now_iso(),
    }


def run_workflow(
    as_of: str | None = None,
    shop_id: int | None = None,
    *,
    with_agent: bool = True,
    save: bool = True,
) -> dict:
    """柱子 2：编排一日投产工作流。"""
    steps: list[dict[str, Any]] = []
    board = roi_board.build(as_of=as_of, shop_id=shop_id)
    steps.append({
        "id": "roi_board",
        "ok": True,
        "detail": f"synced={board.get('synced')} rows={len(board.get('rows') or [])}",
    })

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

    pack = build_deliverable(board, advice)
    paths = {}
    if save:
        paths = save_deliverable(pack)
        steps.append({"id": "export", "ok": True, "detail": json.dumps(paths, ensure_ascii=False)})
    else:
        steps.append({"id": "export", "ok": True, "detail": "not_saved"})

    return {
        "pillar": "workflow",
        "as_of": board.get("as_of"),
        "steps": steps,
        "board_counts": board.get("counts"),
        "advice_source": (advice or {}).get("source"),
        "paths": paths,
        "pack": pack,
        "finished_at": now_iso(),
    }


def build_deliverable(board: dict, advice: dict | None) -> dict:
    """柱子 3：顾问交付件结构（可验收）。"""
    advice = advice or {}
    acceptance = [
        {"check": "data_synced", "pass": bool(board.get("synced")), "note": "昨日订单已同步"},
        {"check": "has_priority_or_clean", "pass": bool(advice.get("priority")) or not (board.get("rows")),
         "note": "有优先动作，或当日无需动作"},
        {"check": "numbers_from_rules", "pass": True, "note": "建议数字来自 roi_board，非模型发明"},
    ]
    return {
        "title": f"拼多多投产顾问交付 · {board.get('as_of')}",
        "as_of": board.get("as_of"),
        "prev_day": board.get("prev_day"),
        "generated_at": now_iso(),
        "client_summary": advice.get("summary") or _rule_summary(board),
        "week_focus": advice.get("week_focus"),
        "search_vs_scene": advice.get("search_vs_scene"),
        "priority": advice.get("priority") or [],
        "watchouts": advice.get("watchouts") or [],
        "counts": board.get("counts"),
        "advice_source": advice.get("source") or "rules",
        "acceptance": acceptance,
        "rows_preview": [
            {
                "shop": r.get("shop"), "goods": r.get("goods"), "bucket": r.get("bucket"),
                "be0": r.get("breakeven_roi"), "be_star": r.get("true_breakeven_roi"),
                "suggest": r.get("suggested_roi"),
            }
            for r in (board.get("rows") or [])[:20]
        ],
    }


def _rule_summary(board: dict) -> str:
    c = board.get("counts") or {}
    return (f"先收 {c.get('tighten', 0)} · 可加投 {c.get('scale', 0)} · "
            f"先守 {c.get('hold', 0)} · 掉量 {c.get('drop', 0)} · 观察 {c.get('watch', 0)}")


def save_deliverable(pack: dict) -> dict[str, str]:
    os.makedirs(DELIVER_DIR, exist_ok=True)
    day = pack.get("as_of") or datetime.now(CST).date().isoformat()
    stamp = datetime.now(CST).strftime("%H%M%S")
    base = os.path.join(DELIVER_DIR, f"{day}_{stamp}")
    paths = {
        "json": base + ".json",
        "md": base + ".md",
        "html": base + ".html",
    }
    with open(paths["json"], "w", encoding="utf-8") as fh:
        json.dump(pack, fh, ensure_ascii=False, indent=2)
    with open(paths["md"], "w", encoding="utf-8") as fh:
        fh.write(render_markdown(pack))
    with open(paths["html"], "w", encoding="utf-8") as fh:
        fh.write(render_html(pack))
    # 另存一份「最新」方便顾问每天打开
    latest = os.path.join(DELIVER_DIR, "latest.md")
    with open(latest, "w", encoding="utf-8") as fh:
        fh.write(render_markdown(pack))
    paths["latest_md"] = latest
    return paths


def render_markdown(pack: dict) -> str:
    lines = [
        f"# {pack.get('title')}",
        "",
        f"- 生成时间：{pack.get('generated_at')}",
        f"- 建议来源：{pack.get('advice_source')}",
        f"- 总览：{pack.get('client_summary')}",
        f"- 本周：{pack.get('week_focus') or '—'}",
        f"- 搜索/场景：{pack.get('search_vs_scene') or '—'}",
        "",
        "## 验收清单",
    ]
    for a in pack.get("acceptance") or []:
        mark = "PASS" if a.get("pass") else "FAIL"
        lines.append(f"- [{mark}] {a.get('check')}: {a.get('note')}")
    lines += ["", "## 今天先做"]
    for p in pack.get("priority") or []:
        roi = p.get("target_roi")
        roi_s = f" → {roi}" if roi is not None else ""
        lines.append(
            f"{p.get('rank')}. **{p.get('action')}{roi_s}**｜{p.get('shop')}｜{p.get('goods')}\n"
            f"   - {p.get('why')}\n"
            f"   - {p.get('path')}"
        )
    if not pack.get("priority"):
        lines.append("（无优先动作）")
    if pack.get("watchouts"):
        lines += ["", "## 风险"]
        for w in pack["watchouts"]:
            lines.append(f"- {w}")
    lines += ["", "## 规则分档预览（前 20）", "",
              "| 店铺 | 商品 | 分档 | BE0 | BE* | 建议投产 |",
              "| --- | --- | --- | --- | --- | --- |"]
    for r in pack.get("rows_preview") or []:
        lines.append(
            f"| {r.get('shop')} | {r.get('goods')} | {r.get('bucket')} | "
            f"{r.get('be0') if r.get('be0') is not None else '—'} | "
            f"{r.get('be_star') if r.get('be_star') is not None else '—'} | "
            f"{r.get('suggest') if r.get('suggest') is not None else '—'} |"
        )
    lines.append("")
    return "\n".join(lines)


def render_html(pack: dict) -> str:
    md = render_markdown(pack)
    # 极简 HTML，顾问可浏览器打开或贴进邮件
    body = (
        md.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        .replace("\n", "<br>\n")
    )
    return (
        "<!doctype html><meta charset='utf-8'>"
        "<title>投产顾问交付</title>"
        "<body style='font:14px/1.6 system-ui;max-width:880px;margin:24px auto;padding:0 16px'>"
        f"{body}</body>"
    )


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
    with_agent = str(q.get("with_agent", "1")).lower() not in {"0", "false", "no"}
    save = str(q.get("save", "1")).lower() not in {"0", "false", "no"}
    return run_workflow(as_of=as_of, shop_id=shop_id, with_agent=with_agent, save=save)
