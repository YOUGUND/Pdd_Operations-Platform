"""晨报命令行：早上跑一次，看两个东西——各店有没有异常、哪些商品该调 ROI。

用法：

    python tools\\morning_report.py
    python tools\\morning_report.py --as-of 2026-12-01
    python tools\\morning_report.py --save          :: 同时存到 data\\morning\\YYYY-MM-DD.txt

挂 Windows 计划任务（每天 8:30 自动生成）：

    schtasks /create /tn "电商晨报" /tr "python E:\\电商\\tools\\morning_report.py --save" ^
             /sc daily /st 08:30

不联网、不写业务表，只读本地数据库。
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

for _stream in (sys.stdout, sys.stderr):
    try:
        if (_stream.encoding or "").lower().replace("-", "") not in {"utf8", "utf_8"}:
            _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from app import db, morning  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="生成每日晨报")
    ap.add_argument("--as-of", help="统计哪一天，默认取库里最新有数据的那天")
    ap.add_argument("--save", action="store_true", help="同时保存成文本文件")
    args = ap.parse_args()

    db.init_db()
    report = morning.build(args.as_of)
    text = morning.render_text(report)
    print(text)

    if args.save:
        out_dir = os.path.join(db.DATA_DIR, "morning")
        os.makedirs(out_dir, exist_ok=True)
        path = os.path.join(out_dir, f"{report['as_of']}.txt")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"\n已保存：{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
