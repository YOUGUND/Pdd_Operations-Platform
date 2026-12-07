#!/usr/bin/env python3
"""顾问 Harness 可验收自检：确定性 + 工作流步骤 + 交付件结构。

退出码 0 = 全部通过；非 0 = 失败项数量。
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import db, harness, ops_loop, overhead, roi_board  # noqa: E402


def check(name: str, ok: bool, detail: str = "") -> tuple[bool, str]:
    return ok, f"{'PASS' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail else "")


def main() -> int:
    db.init_db()
    results: list[tuple[bool, str]] = []

    # 1) 确定性：同输入两次 build 分档一致
    b1 = roi_board.build()
    b2 = roi_board.build(as_of=b1.get("as_of"))
    same = (b1.get("counts") == b2.get("counts")
            and [r.get("bucket") for r in b1.get("rows") or []]
            == [r.get("bucket") for r in b2.get("rows") or []])
    results.append(check("deterministic_board", same, f"as_of={b1.get('as_of')}"))

    # 2) 真实保本字段存在
    has_be = all("true_breakeven_roi" in (r or {}) for r in (b1.get("rows") or [])[:5]) or not b1.get("rows")
    results.append(check("true_be_field", has_be))

    # 3) 固定费用模块可调用
    try:
        oh = overhead.list_overhead()
        results.append(check("overhead_list", isinstance(oh, list), f"n={len(oh)}"))
    except Exception as e:
        results.append(check("overhead_list", False, str(e)))

    # 4) 工作流可跑通（规则模式，不落盘也可）
    wf = harness.run_workflow(as_of=b1.get("as_of"), with_agent=False, save=True)
    step_ids = [s["id"] for s in wf.get("steps") or []]
    results.append(check("workflow_steps", step_ids == ["roi_board", "advise", "export"], str(step_ids)))

    pack = wf.get("pack") or {}
    paths = wf.get("paths") or {}
    results.append(check("deliverable_acceptance", bool(pack.get("acceptance")),
                         f"n={len(pack.get('acceptance') or [])}"))
    results.append(check("deliverable_files",
                         all(os.path.isfile(paths.get(k, "")) for k in ("json", "md", "html")),
                         json.dumps(paths, ensure_ascii=False)))

    # 5) 验收项至少有 data_synced
    acc_ids = {a.get("check") for a in pack.get("acceptance") or []}
    results.append(check("acceptance_checks", "data_synced" in acc_ids and "numbers_from_rules" in acc_ids,
                         str(sorted(acc_ids))))

    # 6) 一日总控（不 sync、不 agent，避免外部依赖）
    daily = ops_loop.run_daily(as_of=b1.get("as_of"), do_sync=False, with_agent=False,
                               generate_rules=True, save_deliverable=False)
    step_ok = {s["id"] for s in daily.get("steps") or []}
    results.append(check("ops_loop_steps",
                         {"sync", "accounting", "rules", "advise", "export"} <= step_ok,
                         str(sorted(step_ok))))
    results.append(check("today_actions",
                         isinstance((daily.get("today_actions") or {}).get("actions"), list),
                         str((daily.get("today_actions") or {}).get("counts"))))

    failed = 0
    for ok, line in results:
        print(line)
        if not ok:
            failed += 1
    print(f"\n{len(results) - failed}/{len(results)} passed")
    return failed


if __name__ == "__main__":
    raise SystemExit(main())
