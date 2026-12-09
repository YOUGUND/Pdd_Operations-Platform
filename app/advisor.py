"""投产运营 Agent：规则出数 + 运营 Skill 约束 + 大模型写建议。

分层：
1. roi_board / costing —— 算保本、分档、建议目标投产（不可被模型改）
2. .cursor/skills/pdd-* —— 搜索/场景节奏、止损加投、定价红线
3. 大模型 —— 在上述硬约束下排出今日优先动作与原因
未开模型时：用规则模板生成同等结构的建议，不挡日常使用。
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

from . import llm, rag, roi_board

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_ROOT = os.path.join(BASE_DIR, ".cursor", "skills")

BUCKET_TITLE = {
    "tighten": "先收",
    "scale": "加大投产",
    "hold": "爆款先守",
    "drop": "真掉量",
    "watch": "先观察",
}


def _read_skill(name: str, limit: int = 3500) -> str:
    path = os.path.join(SKILL_ROOT, name, "SKILL.md")
    if not os.path.isfile(path):
        return ""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    # 去掉 YAML frontmatter，省 token
    if text.startswith("---"):
        parts = text.split("---", 2)
        text = parts[2] if len(parts) >= 3 else text
    return text.strip()[:limit]


def _brief_board(board: dict) -> dict:
    """压缩给模型的事实包：只留决策需要的字段。"""
    rows = []
    for r in board.get("rows") or []:
        rows.append({
            "bucket": r.get("bucket"),
            "bucket_cn": BUCKET_TITLE.get(r.get("bucket") or "", r.get("bucket")),
            "shop": r.get("shop"),
            "goods": r.get("goods"),
            "qty_y": r.get("qty_y"),
            "delta_pct": r.get("delta"),
            "avg7": r.get("avg7"),
            "price_yuan": round((r.get("price") or 0) / 100, 2),
            "margin_rate": r.get("margin_rate"),
            "breakeven_roi": r.get("breakeven_roi"),
            "suggested_roi": r.get("suggested_roi"),
            "action": r.get("action"),
            "action_label": r.get("action_label"),
            "advice": r.get("advice"),
            "path": r.get("path"),
            "tags": r.get("tags") or [],
            "stock_days": r.get("stock_days"),
        })
    panels = []
    for p in board.get("store_panels") or []:
        panels.append({
            "shop": p.get("shop"),
            "net_yuan": round((p.get("net") or 0) / 100, 2),
            "net_delta": p.get("net_delta"),
            "roi": (p.get("roi") or {}).get("value"),
            "breakeven": (p.get("roi") or {}).get("breakeven"),
            "search_roi": (p.get("roi") or {}).get("search"),
            "scene_roi": (p.get("roi") or {}).get("scene"),
            "cost_yuan": round(((p.get("spend") or {}).get("cost") or 0) / 100, 2),
            "ad_gmv_yuan": round(((p.get("spend") or {}).get("gmv") or 0) / 100, 2),
            "loss_plans": (p.get("delivery") or {}).get("loss_plans"),
            "loss_plan_names": (p.get("delivery") or {}).get("loss_plan_names") or [],
            "tighten": (p.get("delivery") or {}).get("tighten_goods"),
            "scale": (p.get("delivery") or {}).get("scale_goods"),
        })
    return {
        "as_of": board.get("as_of"),
        "prev_day": board.get("prev_day"),
        "synced": board.get("synced"),
        "health": board.get("health"),
        "counts": board.get("counts"),
        "totals": {
            "net_yuan": round(((board.get("totals") or {}).get("net") or 0) / 100, 2),
            "delta": (board.get("totals") or {}).get("delta"),
        },
        "params": board.get("params"),
        "rows": rows[:40],
        "store_panels": panels,
        "steady": board.get("steady"),
        "missing_cost": board.get("missing_cost"),
    }


SYSTEM = """你是拼多多多店铺「投产调控 Agent」。
你必须遵守项目运营 Skill，并参考「方法知识库检索结果」里的投放纪律。
硬约束：
1. 用户 JSON 里的数字、分档、suggested_roi、breakeven_roi 是规则引擎算死的，你不得改数、不得发明销量或 ROI。
2. 只能从 rows / store_panels 里已有的商品和计划里挑「今天先做」；不要编造商品名。
3. 目标投产比调高=收投产，调低=加大投产。对照线用 breakeven_roi（BE0）；没有真保本字段时不要假装有 BE*。
4. 优先顺序：先收 > 真掉量 > 爆款先守 > 加大投产 > 先观察。今天先做不超过 8 条。
5. 给出搜索 vs 场景的一句话侧重（若面板有 search_roi/scene_roi）。
6. 默认不自动改线上，动作写成「去推广后台改成 X」。
7. why 里可引用方法库纪律（如搜索先收、周节奏），但数字必须来自事实包。
8. 只输出一个 JSON 对象，不要 markdown 围栏，不要其它说明。

JSON 形状：
{
  "summary": "40字内总览",
  "week_focus": "本周节奏一句",
  "search_vs_scene": "搜索/场景侧重一句",
  "priority": [
    {
      "rank": 1,
      "bucket": "tighten|scale|hold|drop|watch",
      "shop": "店名",
      "goods": "商品名",
      "action": "提高目标投产|降低目标投产|暂停推广|先观察|先补货|先查原因",
      "target_roi": 8.86,
      "why": "一句话原因，必须引用用户给的数字",
      "path": "推广后台路径"
    }
  ],
  "watchouts": ["风险提示"]
}
target_roi 没有建议值时用 null。
"""


def _parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


def _rule_fallback(board: dict) -> dict:
    """无模型时：按分档顺序拼出同等结构的建议。"""
    order = ["tighten", "scale", "hold", "drop", "watch"]
    by = {k: [] for k in order}
    for r in board.get("rows") or []:
        by.setdefault(r.get("bucket"), []).append(r)
    priority = []
    rank = 1
    for bucket in order:
        for r in by.get(bucket) or []:
            if rank > 8:
                break
            action = r.get("action_label") or BUCKET_TITLE.get(bucket, bucket)
            if r.get("action") == "ad_roi_up":
                action = "提高目标投产"
            elif r.get("action") == "ad_roi_down":
                action = "降低目标投产"
            elif r.get("action") == "ad_pause":
                action = "暂停推广"
            priority.append({
                "rank": rank,
                "bucket": bucket,
                "shop": r.get("shop"),
                "goods": r.get("goods"),
                "action": action,
                "target_roi": r.get("suggested_roi"),
                "why": r.get("advice") or "",
                "path": r.get("path") or "推广后台 → 商品推广 → 目标投产比",
            })
            rank += 1
        if rank > 8:
            break

    panels = board.get("store_panels") or []
    scene_bits = []
    for p in panels[:3]:
        roi = p.get("roi") or {}
        if roi.get("search") is not None or roi.get("scene") is not None:
            scene_bits.append(
                f"{p.get('shop')}：搜索 {roi.get('search') if roi.get('search') is not None else '—'} / "
                f"场景 {roi.get('scene') if roi.get('scene') is not None else '—'}"
            )
    counts = board.get("counts") or {}
    summary = (
        f"规则建议：先收 {counts.get('tighten', 0)}，可加投 {counts.get('scale', 0)}，"
        f"先守 {counts.get('hold', 0)}，掉量 {counts.get('drop', 0)}，观察 {counts.get('watch', 0)}。"
    )
    return {
        "summary": summary,
        "week_focus": "周一清亏损先收；周二到周四只对「加大投产」档小步下调；周五微调；周末少动。",
        "search_vs_scene": "；".join(scene_bits) if scene_bits else "先看各店搜索/场景 ROI，低的一侧先收。",
        "priority": priority,
        "watchouts": (
            ["昨日数据可能未同步，先同步再改投产"]
            if not board.get("synced", True)
            else (["有商品缺成本，保本投产可能算不全"] if board.get("missing_cost") else [])
        ),
        "source": "rules",
        "model": None,
    }


def advise(as_of: str | None = None, shop_id: int | None = None,
           board: dict | None = None) -> dict:
    """生成今日投产 Agent 建议。"""
    board = board or roi_board.build(as_of=as_of, shop_id=shop_id)
    if not board.get("synced", True):
        out = _rule_fallback(board)
        out["summary"] = "数据可能未同步，已抑制掉量/加投类建议。请先同步再要 Agent 建议。"
        out["llm_ready"] = llm.is_ready()
        out["as_of"] = board.get("as_of")
        return out

    if not llm.is_ready():
        out = _rule_fallback(board)
        out["llm_ready"] = False
        out["as_of"] = board.get("as_of")
        out["hint"] = "未开启大模型：当前是规则建议。到「设置 → 大模型」填 API Key 并开启后，可按运营 Skill + 方法库生成更贴合的调控建议。"
        hits = rag.retrieve_for_advice(board, top_k=4)
        out["rag"] = {
            "hits": len(hits),
            "sources": list(dict.fromkeys(h.get("source") for h in hits if h.get("source"))),
            "titles": [h.get("title") for h in hits],
        }
        return out

    skills = "\n\n".join(
        x for x in (
            _read_skill("pdd-ops-advisor"),
            _read_skill("pdd-daily-roi", 2000),
            _read_skill("pdd-true-breakeven", 2000),
        ) if x
    )
    brief = _brief_board(board)
    rag_hits = rag.retrieve_for_advice(board, top_k=6)
    rag_ctx = rag.format_context(rag_hits, max_chars=4500)
    user_content = (
        "【运营 Skill 摘要】\n" + skills[:5000] +
        "\n\n【方法知识库检索结果】\n" + (rag_ctx or "（暂无命中，仅按 Skill 与事实包）") +
        "\n\n【今日规则事实包，不得改数】\n" +
        json.dumps(brief, ensure_ascii=False)
    )
    try:
        raw = llm._chat(
            [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": user_content},
            ],
            temperature=0.2,
            timeout=60,
        )
        data = _parse_json(raw)
    except (llm.LlmError, json.JSONDecodeError, TypeError, ValueError) as exc:
        out = _rule_fallback(board)
        out["llm_ready"] = True
        out["as_of"] = board.get("as_of")
        out["hint"] = f"模型建议失败，已回退规则建议：{exc}"
        out["source"] = "rules_fallback"
        out["rag"] = {"hits": len(rag_hits), "sources": [h.get("source") for h in rag_hits]}
        return out

    priority = data.get("priority") or []
    if not isinstance(priority, list):
        priority = []
    # 轻量校验：商品名必须能在事实包里找到，否则丢掉幻觉行
    known = {(r.get("shop"), r.get("goods")) for r in brief["rows"]}
    known_goods = {r.get("goods") for r in brief["rows"]}
    cleaned = []
    for i, item in enumerate(priority[:8], 1):
        if not isinstance(item, dict):
            continue
        goods = item.get("goods")
        shop = item.get("shop")
        if goods not in known_goods and (shop, goods) not in known:
            continue
        item = dict(item)
        item["rank"] = i
        cleaned.append(item)

    if not cleaned:
        out = _rule_fallback(board)
        out["llm_ready"] = True
        out["as_of"] = board.get("as_of")
        out["hint"] = "模型未返回可校验的商品建议，已回退规则建议。"
        out["source"] = "rules_fallback"
        return out

    cfg = llm.config()
    return {
        "summary": str(data.get("summary") or "")[:120],
        "week_focus": str(data.get("week_focus") or "")[:200],
        "search_vs_scene": str(data.get("search_vs_scene") or "")[:200],
        "priority": cleaned,
        "watchouts": [str(x) for x in (data.get("watchouts") or [])[:5]],
        "source": "agent+rag",
        "model": cfg.get("model"),
        "llm_ready": True,
        "as_of": board.get("as_of"),
        "hint": None,
        "rag": {
            "hits": len(rag_hits),
            "sources": list(dict.fromkeys(h.get("source") for h in rag_hits if h.get("source"))),
            "titles": [h.get("title") for h in rag_hits[:6]],
        },
    }


def from_query(q: dict) -> dict:
    from .api import ApiError, parse_date
    from datetime import datetime
    from .sync import CST

    raw = q.get("shop")
    shop_id = None
    if raw not in (None, "", "all", "0"):
        try:
            shop_id = int(raw)
        except (TypeError, ValueError):
            raise ApiError("shop 参数不正确")
    as_of = None
    if q.get("as_of"):
        as_of = parse_date(q.get("as_of"), datetime.now(CST).date()).isoformat()
    return advise(as_of=as_of, shop_id=shop_id)
