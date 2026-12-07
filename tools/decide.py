"""决策台账命令行：记一条、看台账、回填效果、看统计。

为什么要用命令行：改完之后你要在 30 秒内把它记下来，
打开网页点五下没人会坚持。一条命令一个回车，才可能长期用。

常用：

    :: 记一条：把某商品目标 ROI 从 5.2 提到 7.2
    python tools\\decide.py ad_roi "厚椰乳 1L×6" 5.2 7.2 -r "真实ROI4.0<保本5.75"

    :: 记一条改价
    python tools\\decide.py price "芒果果浆 1.2kg" 28.90 35.90 -r "毛利率-5.4%"

    :: 看最近 7 天记了什么
    python tools\\decide.py --list

    :: 看哪些到了该回填的时候
    python tools\\decide.py --due

    :: 回填：这条白折腾了
    python tools\\decide.py --review 3 bad -n "改完ROI没动，还是亏"

    :: 回填：这条有效，实际 ROI 到 6.1
    python tools\\decide.py --review 4 good 6.1

    :: 看本月「改了多少、多少有效、多少白折腾」
    python tools\\decide.py --stats

    :: 把系统给的建议单直接转成台账
    python tools\\decide.py --from-proposal 12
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

from app import db, decisions, platform  # noqa: E402

ACTIONS = list(platform.ACTION_LABEL) + list(decisions.ALIASES)


def _add(args) -> int:
    resolved = decisions.resolve_action(args.action, args.before, args.after)
    did = decisions.add(
        args.action, args.target,
        before=args.before, after=args.after,
        shop_id=args.shop, target_type=args.type, target_id=args.id,
        reason=args.reason, expected=args.expected,
        review_days=args.days, unit=args.unit,
    )
    row = db.query_one("SELECT * FROM decisions WHERE id = ?", (did,))
    print(f"✅ 已记入台账 #{did}")
    print(f"   {decisions.render_row(row)}")
    print(f"\n去这里改：{platform.platform_path(resolved)}")
    print(f"入口：{platform.console_url(resolved)}")
    if args.reason:
        print(f"依据：{args.reason}")
    print(f"\n{args.days} 天后跑 `python tools\\decide.py --due` 提醒你回填效果。")
    return 0


def _list(args) -> int:
    rows = decisions.listing(days=args.days, status=args.status, limit=args.limit)
    if not rows:
        print(f"最近 {args.days} 天没有台账记录")
        return 0
    print(f"{'id':<6}{'日期':<12}{'动作':<12}{'对象':<26}{'改前':>13}{'改后':<14}{'状态':<8}{'结果':<7}")
    print("-" * 118)
    for r in rows:
        print(decisions.render_row(r))
    print(f"\n共 {len(rows)} 条")
    return 0


def _due(args) -> int:
    rows = decisions.due_reviews(args.as_of)
    if not rows:
        print("✅ 没有到期待回填的台账")
        return 0
    print(f"有 {len(rows)} 条到该回填效果了：\n")
    for r in rows:
        print(decisions.render_row(r))
        if r["expected"]:
            print(f"      当时的预期：{r['expected']}")
        print(f"      回填：python tools\\decide.py --review {r['id']} <good|flat|bad|unclear> [实际值]")
        print()
    return 0


def _review(args) -> int:
    did, outcome = args.review
    decisions.review(int(did), outcome, actual=args.actual, note=args.note)
    row = db.query_one("SELECT * FROM decisions WHERE id = ?", (int(did),))
    print("✅ 已回填")
    print(f"   {decisions.render_row(row)}")
    return 0


def _stats(args) -> int:
    s = decisions.stats(args.days)
    print(f"=== 最近 {s['days']} 天决策台账 ===")
    print(f"\n共记 {s['total']} 条，已回填 {s['reviewed']} 条")
    if s["total"] == 0:
        print("\n还没有记录。先记一条试试：")
        print('  python tools\\decide.py price "某商品" 28.90 35.90 -r "毛利率击穿底线"')
        return 0

    print("\n按动作：")
    for a, n in sorted(s["by_action"].items(), key=lambda x: -x[1]):
        print(f"  {platform.label(a):14s} {n:>3d}")

    print("\n按状态：")
    for k, v in s["by_status"].items():
        if v:
            print(f"  {decisions.STATUS_LABEL.get(k, k):8s} {v:>3d}")

    if s["reviewed"]:
        print("\n效果分布：")
        for k, v in s["by_outcome"].items():
            if v:
                pct = v / s["reviewed"] * 100
                print(f"  {decisions.OUTCOME_LABEL.get(k, k):8s} {v:>3d}  ({pct:.0f}%)")

    if s["wasted"]:
        print(f"\n⚠️  白折腾清单（{len(s['wasted'])} 条）—— 这类动作以后先别急着做：")
        for w in s["wasted"]:
            print(f"  #{w['id']} {w['day']} {w['action']:12s} {w['target'][:20]:22s}"
                  f" {w['before']} → {w['after']}")
            if w["note"]:
                print(f"       {w['note']}")
    return 0


def _from_proposal(args) -> int:
    did = decisions.from_proposal(args.from_proposal)
    row = db.query_one("SELECT * FROM decisions WHERE id = ?", (did,))
    print(f"✅ 建议单 #{args.from_proposal} 已转为台账 #{did}")
    print(f"   {decisions.render_row(row)}")
    print(f"\n去这里改：{platform.platform_path(row['action'])}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="决策台账：记一条 / 看台账 / 回填效果 / 看统计")
    ap.add_argument("action", nargs="?", help=f"动作：{', '.join(ACTIONS)}")
    ap.add_argument("target", nargs="?", help="改的是什么（商品名/SKU/推广单元名）")
    ap.add_argument("before", nargs="?", help="改前值（元 或 投产比倍数）")
    ap.add_argument("after", nargs="?", help="改后值")

    ap.add_argument("-r", "--reason", help="为什么这么改（判断依据）")
    ap.add_argument("-e", "--expected", help="预期效果")
    ap.add_argument("--shop", type=int, help="店铺 id")
    ap.add_argument("--type", default="goods", choices=["goods", "sku", "ad_goods", "plan"])
    ap.add_argument("--id", help="目标 id（商品ID/SKU/单元ID）")
    ap.add_argument("--days", type=int, default=None, help="回填间隔天数（默认7）/ 统计天数")
    ap.add_argument("--unit", choices=["fen", "roi_x100"], help="强制指定单位")

    ap.add_argument("--list", action="store_true", help="查看台账")
    ap.add_argument("--status", choices=["planned", "done", "skipped"], help="按状态过滤")
    ap.add_argument("--limit", type=int, default=50)

    ap.add_argument("--due", action="store_true", help="查看到期待回填的")
    ap.add_argument("--as-of", help="按指定日期判断是否到期")
    ap.add_argument("--review", nargs=2, metavar=("ID", "OUTCOME"),
                    help="回填：ID 与 good/flat/bad/unclear")
    ap.add_argument("--actual", help="回填时的实际值")
    ap.add_argument("-n", "--note", help="备注")
    ap.add_argument("--stats", action="store_true", help="看统计")
    ap.add_argument("--from-proposal", type=int, metavar="PID", help="把建议单转为台账")

    args = ap.parse_args()
    db.init_db()

    if args.list:
        args.days = args.days if args.days is not None else 7
        return _list(args)
    if args.due:
        return _due(args)
    if args.review:
        return _review(args)
    if args.stats:
        args.days = args.days if args.days is not None else 30
        return _stats(args)
    if args.from_proposal:
        return _from_proposal(args)

    if not (args.action and args.target):
        ap.print_help()
        return 1
    if args.action not in ACTIONS:
        print(f"❌ 未知动作 {args.action!r}，可选：{', '.join(ACTIONS)}")
        return 1
    args.days = args.days if args.days is not None else 7
    return _add(args)


if __name__ == "__main__":
    raise SystemExit(main())
