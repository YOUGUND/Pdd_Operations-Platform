"""灌入 / 重建 / 检索方法知识库。

用法：
  python tools/ingest_knowledge.py
  python tools/ingest_knowledge.py --dir knowledge
  python tools/ingest_knowledge.py --file path/to/doc.md
  python tools/ingest_knowledge.py --url https://...
  python tools/ingest_knowledge.py --query "搜索 先收"
  python tools/ingest_knowledge.py --force
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import db, rag  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description="拼多多方法知识库入库 / 检索")
    p.add_argument("--dir", default=None, help="扫描目录，默认 knowledge/")
    p.add_argument("--file", default=None, help="单文件入库")
    p.add_argument("--url", default=None, help="抓取网页入库")
    p.add_argument("--query", default=None, help="检索冒烟")
    p.add_argument("--top", type=int, default=5, help="检索条数")
    p.add_argument("--force", action="store_true", help="强制重扫 knowledge/")
    p.add_argument("--list", action="store_true", help="列出已入库文档")
    args = p.parse_args()

    db.init_db()
    rag.ensure_schema()

    if args.file:
        print(json.dumps(rag.ingest_file(args.file), ensure_ascii=False, indent=2))
    elif args.url:
        print(json.dumps(rag.ingest_url(args.url), ensure_ascii=False, indent=2))
    elif args.query:
        rag.ensure_index(force=args.force)
        hits = rag.retrieve(args.query, top_k=args.top)
        print(json.dumps({"query": args.query, "hits": hits}, ensure_ascii=False, indent=2))
    elif args.list:
        print(json.dumps(rag.list_docs(), ensure_ascii=False, indent=2))
    else:
        result = rag.ingest_dir(args.dir) if args.dir else rag.ensure_index(force=True)
        print(json.dumps(result, ensure_ascii=False, indent=2))

    print("stats:", json.dumps(rag.stats(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
