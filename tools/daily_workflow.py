#!/usr/bin/env python3
"""一日投产工作流 CLI：核算 → 建议 → 导出交付件。

用法（在项目根）:
  python tools/daily_workflow.py
  python tools/daily_workflow.py --as-of 2026-03-20 --shop 1 --no-agent
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import harness  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description="拼多多顾问一日投产工作流")
    p.add_argument("--as-of", dest="as_of", default=None, help="锚定日 YYYY-MM-DD")
    p.add_argument("--shop", type=int, default=None, help="店铺 id，省略=全店")
    p.add_argument("--no-agent", action="store_true", help="跳过 LLM，仅规则")
    p.add_argument("--no-save", action="store_true", help="不落盘交付件")
    p.add_argument("--json", action="store_true", help="stdout 输出完整 JSON")
    args = p.parse_args()

    result = harness.run_workflow(
        as_of=args.as_of,
        shop_id=args.shop,
        with_agent=not args.no_agent,
        save=not args.no_save,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"as_of={result.get('as_of')} counts={result.get('board_counts')}")
        print(f"advice_source={result.get('advice_source')}")
        for s in result.get("steps") or []:
            print(f"  [{s['id']}] {s.get('detail')}")
        paths = result.get("paths") or {}
        if paths:
            print("deliverables:")
            for k, v in paths.items():
                print(f"  {k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
