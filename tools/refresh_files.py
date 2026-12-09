"""从 accounts/ 文件夹刷新成本、售价、订单、推广到本地库。

  python tools/refresh_files.py
  python tools/refresh_files.py --account 示例账号
  python tools/refresh_files.py --status
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import db, file_store  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description="账号文件夹数据刷新")
    p.add_argument("--account", default=None)
    p.add_argument("--shop", default=None)
    p.add_argument("--status", action="store_true")
    p.add_argument("--dir", default=None, help="覆盖 accounts 根目录")
    args = p.parse_args()
    if args.dir:
        os.environ["EC_ACCOUNTS_DIR"] = args.dir

    db.init_db()
    if args.status:
        print(json.dumps(file_store.tree_status(), ensure_ascii=False, indent=2))
        return 0
    result = file_store.refresh(account=args.account, shop_name=args.shop)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
