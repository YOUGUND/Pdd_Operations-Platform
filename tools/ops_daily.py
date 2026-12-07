#!/usr/bin/env python3
"""一日运营闭环 CLI（给 Windows 计划任务用）。

用法（项目根）:
  python tools/ops_daily.py
  python tools/ops_daily.py --sync --no-agent
  python tools/ops_daily.py --shop 1 --as-of 2026-12-03

计划任务示例（每天 8:10）:
  schtasks /Create /TN "电商运营日闭环" /SC DAILY /ST 08:10 ^
    /TR "python E:\\电商\\tools\\ops_daily.py --sync"
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import db, ops_loop  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description="拼多多多店一日运营闭环")
    p.add_argument("--as-of", dest="as_of", default=None)
    p.add_argument("--shop", type=int, default=None)
    p.add_argument("--sync", action="store_true", help="先同步订单/商品/推广/单元")
    p.add_argument("--sync-days", type=int, default=3)
    p.add_argument("--no-rules", action="store_true", help="不生成价/出价提案")
    p.add_argument("--no-agent", action="store_true", help="跳过 LLM，仅规则")
    p.add_argument("--no-save", action="store_true")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()

    db.init_db()
    result = ops_loop.run_daily(
        as_of=args.as_of,
        shop_id=args.shop,
        do_sync=args.sync,
        sync_days=args.sync_days,
        generate_rules=not args.no_rules,
        with_agent=not args.no_agent,
        save_deliverable=not args.no_save,
    )
    if args.json:
        # raw sync 可能很大，裁掉
        slim = dict(result)
        for s in slim.get("steps") or []:
            s.pop("raw", None)
        print(json.dumps(slim, ensure_ascii=False, indent=2))
    else:
        print(f"as_of={result.get('as_of')} advice={result.get('advice_source')}")
        for s in result.get("steps") or []:
            mark = "OK" if s.get("ok") else "FAIL"
            print(f"  [{mark}] {s['id']}: {s.get('detail')}")
        blockers = result.get("blockers") or []
        if blockers:
            print("blockers:")
            for b in blockers:
                print(f"  - ({b.get('level')}) {b.get('message')}")
        counts = (result.get("today_actions") or {}).get("counts") or {}
        print(f"today_actions: {counts}")
        paths = result.get("paths") or {}
        if paths.get("latest_md"):
            print(f"deliverable: {paths['latest_md']}")
    return 0 if all(s.get("ok") for s in result.get("steps") or []) else 1


if __name__ == "__main__":
    raise SystemExit(main())
