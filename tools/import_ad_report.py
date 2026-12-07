"""导入拼多多推广报表（命令行）。

为什么有这个工具：pdd.ad.api.* 全系列已下线，推广花费/成交/ROI 只能从
推广后台「工具 → 报表下载」导出的表格里拿。这个脚本把那份表格读进
数据库的 ad_daily，供规则引擎算 ROI。

用法：

    :: 先看映射，不写库（默认就是 dry-run，安全）
    python tools\\import_ad_report.py "D:\\报表\\商品推广_20261201.xls"

    :: 认对了再加 --commit 真正入库
    python tools\\import_ad_report.py "D:\\报表\\商品推广_20261201.xls" --commit

    :: 一次导多个店的报表
    python tools\\import_ad_report.py D:\\报表\\*.xls --commit

    :: 文件名里认不出店铺时，手工指定
    python tools\\import_ad_report.py x.xls --shop 23 --commit

    :: 一份文件含多天的数据，但日期列缺失
    python tools\\import_ad_report.py x.xls --date 2026-12-01
"""
from __future__ import annotations

import argparse
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

for _stream in (sys.stdout, sys.stderr):
    try:
        if (_stream.encoding or "").lower().replace("-", "") not in {"utf8", "utf_8"}:
            _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from app import ad_import, db  # noqa: E402


def explain(report: dict) -> None:
    print(f"\n{'='*72}")
    print(f"文件：{report['filename']}")
    print(f"总行数：{report['format_rows']}   表头在第 {report['header_row']} 行")
    print("\n列映射：")
    for line in report.get("mapping_lines") or []:
        print(line)

    if not report.get("ok"):
        print(f"\n❌ {report.get('error')}")
        for w in report.get("warnings") or []:
            print(f"   ⚠️  {w}")
        return

    print(f"\n店铺：{report['shop_name']}（id={report['shop_id']}）")
    print(f"日期范围：{report['stat_from']} ~ {report['stat_to']}")
    print(f"聚合后记录数：{report['records']} 条（计划 × 天）")
    for w in report.get("warnings") or []:
        print(f"⚠️  {w}")

    print("\n前几行（金额已转成分）：")
    for r in report.get("sample") or []:
        roi = (r["gmv"] / r["cost"]) if r["cost"] else 0
        print(
            f"  {r['stat_date']}  计划{r['plan_id']:<10} {(r['plan_name'] or '(无名)')[:18]:18s}"
            f"  花费{r['cost']/100:>9.2f}  成交{r['gmv']/100:>10.2f}  ROI {roi:>5.2f}"
        )

    if report.get("dry_run"):
        print("\n💡 这是预览，没有写库。确认无误后加上 --commit")
    elif report.get("imported"):
        print(f"\n✅ 已入库：批次 #{report['batch_id']}，{report['imported']} 条")


def main() -> int:
    ap = argparse.ArgumentParser(description="导入拼多多推广报表到 ad_daily")
    ap.add_argument("paths", nargs="+", help="报表文件路径，支持通配符")
    ap.add_argument("--shop", type=int, help="指定店铺 id（文件名认不出时用）")
    ap.add_argument("--shop-code", help="指定店铺编码 shop_code")
    ap.add_argument("--date", help="报表里没有日期列时，统一按这一天入库 YYYY-MM-DD")
    ap.add_argument("--commit", action="store_true", help="真正写库（不加就是预览）")
    ap.add_argument("--list-shops", action="store_true", help="列出所有店铺后退出")
    args = ap.parse_args()

    db.init_db()

    if args.list_shops:
        for s in db.query("SELECT id, mall_name, shop_code, tier, ad_sync, is_demo FROM shops ORDER BY id"):
            flag = "演示" if s["is_demo"] else "真实"
            print(f"  id={s['id']:<4} {s['mall_name']:<24} code={s['shop_code'] or '-':<12}"
                  f" tier={s['tier']} ad_sync={s['ad_sync']:<8} [{flag}]")
        return 0

    files: list[str] = []
    for p in args.paths:
        hits = glob.glob(p)
        files.extend(hits if hits else [p])
    if not files:
        print("没找到任何文件")
        return 1

    failed = 0
    for path in files:
        try:
            report = ad_import.import_file(
                path,
                shop_id=args.shop,
                shop_code=args.shop_code,
                default_date=args.date,
                dry_run=not args.commit,
            )
            explain(report)
            if not report.get("ok"):
                failed += 1
        except Exception as exc:
            failed += 1
            print(f"\n{'='*72}\n文件：{os.path.basename(path)}\n❌ 出错：{exc}")

    print(f"\n{'='*72}\n共 {len(files)} 个文件，成功 {len(files)-failed}，失败 {failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
