"""账号/店铺文件夹数据源（以你放的真实文件为准）。

支持两种布局：
  A. 扁平（当前盛食达）：accounts/{店铺}/店铺售卖价格.xlsx + 订单/ + 推广/
  B. 嵌套：accounts/{账号}/{店铺}/...

公用成本：accounts/_shared/成本.xlsx|csv  （键=商品编码，单件成本）
售价表键：商品ID；算利润时用「商品编码」按 *N / A+B 展开成成本。
订单/推广键：商品ID。
"""
from __future__ import annotations

import csv
import hashlib
import io
import os
import re
import time
from datetime import datetime
from typing import Any

from . import ad_import, cost_formula, costing, db, demo
from .sync import now_iso

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_ROOT = os.path.join(BASE_DIR, "accounts")
SKIP_DIRS = {"_shared", "__shared", "shared", ".git", "__pycache__"}
PRICE_NAMES = (
    "店铺售卖价格.xlsx", "店铺售卖价格.xls", "prices.csv", "售价.csv", "价格.csv",
    "prices.xlsx", "售价.xlsx",
)
COST_NAMES = ("成本.xlsx", "成本.xls", "costs.csv", "成本.csv", "sku_cost.csv")


def accounts_root() -> str:
    return os.environ.get("EC_ACCOUNTS_DIR") or DEFAULT_ROOT


# ---------- 通用读写 ----------

def _read_table(path: str) -> list[list[Any]]:
    low = path.lower()
    if low.endswith((".xlsx", ".xlsm", ".xls")):
        return ad_import.read_table(path)
    text = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            s = text.decode(enc)
            break
        except UnicodeDecodeError:
            s = None
    if s is None:
        raise ValueError(f"无法识别编码：{path}")
    sample = "\n".join(s.splitlines()[:3])
    delim = "\t" if sample.count("\t") > sample.count(",") else ","
    rows = list(csv.reader(io.StringIO(s), delimiter=delim))
    # 单元格去 BOM/制表残留
    return [[str(c).replace("\ufeff", "").strip() for c in row] for row in rows]


def _norm_header(h: str) -> str:
    return re.sub(r"\s+", "", (h or "").strip().lower().replace("　", ""))


def _find(header: list[str], keys: tuple[str, ...]) -> int | None:
    """按 keys 优先级找列：先精确，再包含；避免「线上款式编码」抢在「商品编码」前。"""
    norms = [_norm_header(h) for h in header]
    for key in keys:
        k = _norm_header(key)
        for i, h in enumerate(norms):
            if h == k:
                return i
    for key in keys:
        k = _norm_header(key)
        if len(k) < 2:
            continue
        for i, h in enumerate(norms):
            if k in h:
                return i
    return None


def _cell(row: list[Any], idx: int | None, default: str = "") -> str:
    if idx is None or idx >= len(row):
        return default
    return str(row[idx] if row[idx] is not None else default).strip()


def _yuan_fen(raw: Any) -> int:
    s = str(raw or "").strip().replace("￥", "").replace("¥", "").replace(",", "")
    if not s or s in {"-", "—"}:
        return 0
    try:
        return int(round(float(s) * 100))
    except ValueError:
        m = re.search(r"-?\d+(?:\.\d+)?", s)
        return int(round(float(m.group()) * 100)) if m else 0


def _to_int(raw: Any, default: int = 0) -> int:
    s = str(raw or "").strip().replace(",", "")
    if not s:
        return default
    try:
        return int(round(float(s)))
    except ValueError:
        return default


def _date_from_name(name: str) -> str | None:
    m = re.search(r"(20\d{2})[-_./]?(\d{1,2})[-_./]?(\d{1,2})", name)
    if not m:
        return None
    try:
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date().isoformat()
    except ValueError:
        return None


def _first_dir(parent: str, names: tuple[str, ...]) -> str | None:
    for name in names:
        p = os.path.join(parent, name)
        if os.path.isdir(p):
            return p
    lower_map = {
        n.lower(): n for n in os.listdir(parent)
        if os.path.isdir(os.path.join(parent, n))
    }
    for name in names:
        real = lower_map.get(name.lower())
        if real:
            return os.path.join(parent, real)
    return None


def _find_file(folder: str, names: tuple[str, ...]) -> str | None:
    for name in names:
        p = os.path.join(folder, name)
        if os.path.isfile(p):
            return p
    # 模糊：文件名包含「售卖价格」「售价」
    for fn in os.listdir(folder):
        low = fn.lower()
        full = os.path.join(folder, fn)
        if not os.path.isfile(full):
            continue
        if any(k in fn for k in ("售卖价格", "售价", "价格")) and low.endswith((".xlsx", ".xls", ".csv")):
            return full
    return None


def _list_data_files(folder: str | None) -> list[str]:
    if not folder or not os.path.isdir(folder):
        return []
    out = []
    for name in sorted(os.listdir(folder)):
        if name.startswith("~") or name.startswith("."):
            continue
        if name.lower().endswith((".csv", ".txt", ".xlsx", ".xls", ".xlsm")):
            out.append(os.path.join(folder, name))
    return out


def _is_shop_dir(path: str) -> bool:
    """目录内有售价文件或 订单/推广 子目录，视为店铺。"""
    if _find_file(path, PRICE_NAMES):
        return True
    if _first_dir(path, ("订单", "orders", "order")):
        return True
    if _first_dir(path, ("推广", "ads", "ad", "推广报表")):
        return True
    return False


def iter_shops() -> list[dict[str, str]]:
    """发现店铺：扁平 accounts/盛食达 或 嵌套 accounts/账号/店铺。"""
    root = accounts_root()
    found: list[dict[str, str]] = []
    if not os.path.isdir(root):
        return found
    for name in sorted(os.listdir(root)):
        if name in SKIP_DIRS or name.startswith("."):
            continue
        path = os.path.join(root, name)
        if not os.path.isdir(path):
            continue
        if _is_shop_dir(path):
            found.append({"account": name, "shop": name, "path": path})
            continue
        # 嵌套：账号/店铺
        for sub in sorted(os.listdir(path)):
            if sub.startswith("."):
                continue
            sp = os.path.join(path, sub)
            if os.path.isdir(sp) and _is_shop_dir(sp):
                found.append({"account": name, "shop": sub, "path": sp})
    return found


def ensure_shop(account: str, shop_name: str, display_name: str | None = None) -> int:
    title = (display_name or shop_name).strip() or shop_name
    row = db.query_one(
        "SELECT id FROM shops WHERE mall_name = ? OR shop_code = ?",
        (title, f"{account}/{shop_name}"),
    )
    if row:
        db.execute(
            "UPDATE shops SET mall_name=?, owner_id=?, status='authorized', is_demo=0, "
            "shop_code=? WHERE id=?",
            (title, account, f"{account}/{shop_name}", int(row["id"])),
        )
        return int(row["id"])
    now = now_iso()
    return db.execute(
        "INSERT INTO shops(mall_id, mall_name, owner_id, status, is_demo, authorized_at, created_at, shop_code) "
        "VALUES(?,?,?,?,0,?,?,?)",
        (None, title, account, "authorized", now, now, f"{account}/{shop_name}"),
    )


# ---------- 状态 ----------

def tree_status() -> dict[str, Any]:
    root = accounts_root()
    shared = False
    if os.path.isdir(os.path.join(root, "_shared")):
        shared = _find_file(os.path.join(root, "_shared"), COST_NAMES) is not None
    accounts: dict[str, dict] = {}
    for s in iter_shops():
        acc = accounts.setdefault(s["account"], {"name": s["account"], "shops": []})
        order_dir = _first_dir(s["path"], ("订单", "orders", "order"))
        ad_dir = _first_dir(s["path"], ("推广", "ads", "ad", "推广报表"))
        acc["shops"].append({
            "name": s["shop"],
            "prices": bool(_find_file(s["path"], PRICE_NAMES)),
            "orders": len(_list_data_files(order_dir)),
            "ads": len(_list_data_files(ad_dir)),
            "path": os.path.relpath(s["path"], root).replace("\\", "/"),
        })
    return {
        "root": root,
        "exists": os.path.isdir(root),
        "shared_costs": shared,
        "accounts": list(accounts.values()),
        "last_refresh": db.get_config("file_store_refreshed_at"),
    }


# ---------- 成本 ----------

def load_base_cost_map() -> tuple[dict[str, float], dict[str, Any]]:
    root = accounts_root()
    path = _find_file(os.path.join(root, "_shared"), COST_NAMES)
    if not path:
        return {}, {"ok": False, "error": "未找到 _shared/成本.xlsx"}
    rows = _read_table(path)
    if len(rows) < 2:
        return {}, {"ok": False, "error": "成本表为空"}
    header, body = rows[0], rows[1:]
    c_code = _find(header, ("商品编码", "编码", "sku编码", "sku_code", "货号"))
    c_cost = _find(header, ("成本价", "成本", "cost", "采购价"))
    if c_code is None or c_cost is None:
        return {}, {"ok": False, "error": "成本表需要「商品编码」「成本价」列"}
    pairs: list[tuple[str, float]] = []
    for row in body:
        code = _cell(row, c_code)
        if not code:
            continue
        try:
            yuan = float(str(_cell(row, c_cost)).replace(",", "") or 0)
        except ValueError:
            continue
        pairs.append((code, yuan))
    base = cost_formula.build_base_map(pairs)
    # 同步写入 sku_cost（shop_id 空=公用底表），便于成本页查看
    now = now_iso()
    payload = []
    for code, yuan in base.items():
        payload.append((None, code, code, None, cost_formula.yuan_to_fen(yuan), 0, 0, "shared", now))
    # 清掉旧公用底表再写入，避免脏数据
    db.execute("DELETE FROM sku_cost WHERE source = 'shared' OR (shop_id IS NULL AND source IN ('csv','shared'))")
    if payload:
        db.executemany(
            """INSERT INTO sku_cost(shop_id, sku_code, sku_name, goods_id, cost_price, pack_cost,
                                    ship_cost, source, updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            payload,
        )
    return base, {
        "ok": True,
        "rows": len(base),
        "source": os.path.relpath(path, root).replace("\\", "/"),
    }


# ---------- 售价 + 展开成本 ----------

def load_prices_and_costs(shop_id: int, shop_path: str,
                          base: dict[str, float]) -> dict[str, Any]:
    path = _find_file(shop_path, PRICE_NAMES)
    if not path:
        return {"ok": False, "error": "未找到售价文件", "rows": 0}
    rows = _read_table(path)
    if len(rows) < 2:
        return {"ok": False, "error": "售价表为空", "rows": 0}
    header, body = rows[0], rows[1:]
    col = {
        "shop_name": _find(header, ("店铺名称", "店铺", "mall_name")),
        "goods_id": _find(header, ("商品id", "goods_id", "goodsid")),
        # 展示名按商品编码：优先系统商品名称，不要用线上长标题
        "sys_name": _find(header, ("系统商品名称",)),
        "online_name": _find(header, ("线上商品名称", "商品名称", "商品", "title")),
        # 算成本只用「商品编码 / 系统商品编码」，不要用线上款式编码（常为品牌名如「新的」）
        "code": _find(header, ("商品编码", "系统商品编码", "商家编码", "sku编码")),
        "sys_code": _find(header, ("系统商品编码",)),
        # 售价/到手价一律按拼单价；没有拼单价再退回店铺售价
        "pin_price": _find(header, ("拼单价",)),
        "list_price": _find(header, ("店铺售价", "标价", "售价", "价格", "price")),
        "stock": _find(header, ("线上库存", "库存", "现货库存数", "stock")),
        "onsale": _find(header, ("店铺链接是否上架", "是否上架", "上架")),
    }
    if col["goods_id"] is None:
        return {"ok": False, "error": "售价表缺少「商品ID」", "rows": 0}
    if col["pin_price"] is None and col["list_price"] is None:
        return {"ok": False, "error": "售价表缺少「拼单价」", "rows": 0}

    display_name = None
    now = now_iso()
    goods_n = 0
    cost_n = 0
    missing_codes: list[str] = []
    # 先清本店由文件生成的成本行
    db.execute("DELETE FROM sku_cost WHERE shop_id = ? AND source = 'file'", (shop_id,))

    with db.tx() as conn:
        for row in body:
            gid_s = _cell(row, col["goods_id"])
            if not gid_s:
                continue
            try:
                goods_id = int(float(gid_s))
            except ValueError:
                continue
            if display_name is None and col["shop_name"] is not None:
                display_name = _cell(row, col["shop_name"]) or None
            code = _cell(row, col["code"]) or _cell(row, col["sys_code"])
            sys_name = _cell(row, col["sys_name"]) if col["sys_name"] is not None else ""
            online_name = _cell(row, col["online_name"]) if col["online_name"] is not None else ""
            # 推广/订单唯一键是商品ID：展示名用线上标题区分链接；
            # 商品编码只写入 goods_sn，用来对齐成本（系统商品名称进成本行）。
            name = online_name or sys_name or code or str(goods_id)
            code_name = sys_name or code or name
            pin = _yuan_fen(_cell(row, col["pin_price"])) if col["pin_price"] is not None else 0
            listed = _yuan_fen(_cell(row, col["list_price"])) if col["list_price"] is not None else 0
            # 售价、到手价都按拼单价；缺拼单价才用店铺售价兜底
            sell = pin or listed
            stock = _to_int(_cell(row, col["stock"]))
            onsale_raw = _cell(row, col["onsale"])
            is_onsale = 0 if onsale_raw in {"否", "下架", "0", "false", "False"} else 1

            # 一品多规格：主货号/主名称/主售价以「先写入的有效商品编码」为准，避免被其它规格覆盖
            conn.execute(
                "INSERT INTO goods(goods_id, shop_id, goods_name, goods_sn, price, group_price, "
                "sold_quantity, stock, is_onsale, updated_at) VALUES(?,?,?,?,?,?,0,?,?,?) "
                "ON CONFLICT(goods_id) DO UPDATE SET "
                "shop_id=excluded.shop_id, "
                "goods_sn=COALESCE(NULLIF(goods.goods_sn,''), excluded.goods_sn), "
                "goods_name=CASE "
                "  WHEN NULLIF(goods.goods_sn,'') IS NULL THEN excluded.goods_name "
                "  WHEN goods.goods_sn = excluded.goods_sn THEN excluded.goods_name "
                "  ELSE goods.goods_name END, "
                "price=CASE "
                "  WHEN NULLIF(goods.goods_sn,'') IS NULL THEN excluded.price "
                "  WHEN goods.goods_sn = excluded.goods_sn THEN excluded.price "
                "  ELSE goods.price END, "
                "group_price=CASE "
                "  WHEN NULLIF(goods.goods_sn,'') IS NULL THEN excluded.group_price "
                "  WHEN goods.goods_sn = excluded.goods_sn THEN excluded.group_price "
                "  ELSE goods.group_price END, "
                "stock=excluded.stock, is_onsale=excluded.is_onsale, "
                "updated_at=excluded.updated_at",
                (goods_id, shop_id, name, code or None, sell, sell, stock, is_onsale, now),
            )
            goods_n += 1

            if not code:
                continue
            resolved = cost_formula.expand_cost_yuan(code, base)
            if not resolved["ok"]:
                for m in resolved["missing"]:
                    if m not in missing_codes:
                        missing_codes.append(m)
                continue
            fen = cost_formula.yuan_to_fen(resolved["yuan"])
            # 成本按商品编码落库；sku_name 用系统商品名称；sell_price 存该规格拼单价
            conn.execute(
                """INSERT INTO sku_cost(shop_id, sku_code, sku_name, goods_id, cost_price, pack_cost,
                                        ship_cost, sell_price, source, updated_at)
                   VALUES(?,?,?,?,?,?,0,?,'file',?)""",
                (shop_id, code, code_name, goods_id, fen, 0, sell, now),
            )
            cost_n += 1

    if display_name:
        db.execute("UPDATE shops SET mall_name = ? WHERE id = ?", (display_name, shop_id))

    return {
        "ok": True,
        "rows": goods_n,
        "cost_linked": cost_n,
        "missing_codes": missing_codes[:40],
        "missing_count": len(missing_codes),
        "shop_name": display_name,
        "source": os.path.basename(path),
        "sample_formula": _sample_formula(base),
    }


def _sample_formula(base: dict[str, float]) -> dict[str, Any]:
    demos = ["菠萝840ml*6", "巧克力623g+焦糖623g", "橙味840ml*6"]
    out = {}
    for c in demos:
        out[c] = cost_formula.expand_cost_yuan(c, base)
    return out


# ---------- 订单（键=商品ID） ----------

def load_orders(shop_id: int, shop_path: str) -> dict[str, Any]:
    folder = _first_dir(shop_path, ("订单", "orders", "order"))
    files = _list_data_files(folder)
    total = 0
    errors: list[str] = []
    for path in files:
        try:
            total += _import_orders_file(shop_id, path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{os.path.basename(path)}: {exc}")
    return {"ok": not errors or total > 0, "rows": total, "files": len(files), "errors": errors}


def _import_orders_file(shop_id: int, path: str) -> int:
    rows = _read_table(path)
    if len(rows) < 2:
        return 0
    header, body = rows[0], rows[1:]
    col = {
        "sn": _find(header, ("订单号", "订单编号", "order_sn", "ordersn")),
        "goods_id": _find(header, ("商品id", "goods_id", "goodsid")),
        "name": _find(header, ("商品", "商品名称", "品名", "title")),
        "spec": _find(header, ("商品规格", "规格", "sku")),
        # 一链多规格：用此列对齐售价/成本表「商品编码」，勿只用商品ID估毛利
        "sku_code": _find(
            header,
            ("商家编码-规格维度", "商家编码规格维度", "规格编码", "sku编码", "sku_code", "商家编码"),
        ),
        "qty": _find(header, ("商品数量(件)", "商品数量", "数量", "件数", "quantity")),
        "pay": _find(header, ("商家实收金额(元)", "商家实收金额", "实付金额", "实付", "支付金额", "成交金额")),
        "time": _find(header, ("订单成交时间", "成交时间", "支付时间", "创建时间", "下单时间")),
    }
    if col["goods_id"] is None:
        raise ValueError("订单表缺少「商品id」")
    day = _date_from_name(os.path.basename(path)) or datetime.now().date().isoformat()
    now = now_iso()
    n = 0
    with db.tx() as conn:
        for i, row in enumerate(body):
            gid_s = _cell(row, col["goods_id"])
            if not gid_s:
                continue
            try:
                goods_id = int(float(gid_s))
            except ValueError:
                continue
            qty = _to_int(_cell(row, col["qty"]), 1) or 1
            pay = _yuan_fen(_cell(row, col["pay"]))
            name = _cell(row, col["name"])
            spec = _cell(row, col["spec"])
            sku_code = (_cell(row, col["sku_code"]) or "").strip() or None
            sn = _cell(row, col["sn"])
            if not sn:
                digest = hashlib.md5(
                    f"{shop_id}|{day}|{goods_id}|{i}|{pay}|{qty}|{spec}|{sku_code or ''}".encode()
                ).hexdigest()[:12]
                sn = f"F-{day}-{goods_id}-{digest}"
            created = f"{day}T12:00:00"
            if col["time"] is not None and _cell(row, col["time"]):
                raw_t = _cell(row, col["time"]).replace("/", "-")
                created = raw_t[:19] if len(raw_t) >= 19 else f"{raw_t[:10]}T12:00:00"
            conn.execute(
                "INSERT INTO orders(order_sn, shop_id, goods_id, goods_name, sku_id, spec, sku_code, quantity, "
                "order_amount, pay_amount, refund_amount, order_status, status_desc, after_sales, "
                "created_time, confirm_time, sync_at) VALUES(?,?,?,?,NULL,?,?,?,?,?,0,NULL,NULL,0,?,NULL,?) "
                "ON CONFLICT(order_sn) DO UPDATE SET "
                "shop_id=excluded.shop_id, goods_id=excluded.goods_id, goods_name=excluded.goods_name, "
                "spec=excluded.spec, "
                "sku_code=CASE WHEN IFNULL(TRIM(excluded.sku_code),'')!='' "
                "THEN excluded.sku_code ELSE orders.sku_code END, "
                "quantity=excluded.quantity, order_amount=excluded.order_amount, "
                "pay_amount=excluded.pay_amount, created_time=excluded.created_time, sync_at=excluded.sync_at",
                (sn, shop_id, goods_id, name, spec or None, sku_code, qty, pay, pay, created, now),
            )
            n += 1
    return n


# ---------- 推广（键=商品ID） ----------

def load_ads(shop_id: int, shop_path: str) -> dict[str, Any]:
    folder = _first_dir(shop_path, ("推广", "ads", "ad", "推广报表"))
    files = _list_data_files(folder)
    imported = 0
    errors: list[str] = []
    for path in files:
        try:
            imported += _import_ads_by_goods(shop_id, path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{os.path.basename(path)}: {exc}")
    return {"ok": not errors or imported > 0, "rows": imported, "files": len(files), "errors": errors}


def _import_ads_by_goods(shop_id: int, path: str) -> int:
    rows = _read_table(path)
    if len(rows) < 2:
        return 0
    header, body = rows[0], rows[1:]
    col = {
        "date": _find(header, ("日期", "统计日", "date")),
        "goods_id": _find(header, ("商品id", "goods_id", "goodsid")),
        "name": _find(header, ("商品名称", "推广名称", "计划名称", "商品")),
        "scene": _find(header, ("推广场景", "场景", "广告类型")),
        "cost": _find(header, ("花费(元)", "花费", "消耗", "消费")),
        # 盈亏口径优先净成交（剔除退款后），没有净字段再退回交易额
        "net_gmv": _find(header, ("净交易额(元)", "净交易额", "净成交额")),
        "gmv": _find(header, ("交易额(元)", "成交金额", "交易额", "gmv")),
        "net_orders": _find(header, ("净成交笔数", "净成交订单")),
        "orders": _find(header, ("成交笔数", "订单数")),
        "imp": _find(header, ("曝光量", "曝光", "展现")),
        "click": _find(header, ("点击量", "点击", "点击数")),
    }
    if col["goods_id"] is None:
        raise ValueError("推广表缺少「商品ID」")
    if col["cost"] is None or (col["net_gmv"] is None and col["gmv"] is None):
        raise ValueError("推广表需要「花费」和「净交易额/交易额」")
    fallback = _date_from_name(os.path.basename(path)) or datetime.now().date().isoformat()
    now = now_iso()
    # 聚合：同一天同一商品ID 求和（避免多行冲突）
    bucket: dict[tuple[str, int], dict] = {}
    for row in body:
        gid_s = _cell(row, col["goods_id"])
        if not gid_s:
            continue
        try:
            goods_id = int(float(gid_s))
        except ValueError:
            continue
        day = _cell(row, col["date"])[:10] if col["date"] is not None and _cell(row, col["date"]) else fallback
        day = day.replace("/", "-")
        key = (day, goods_id)
        item = bucket.setdefault(key, {
            "name": _cell(row, col["name"]) or str(goods_id),
            "scene": _cell(row, col["scene"]) or "",
            "cost": 0, "gmv": 0, "orders": 0, "imp": 0, "click": 0,
        })
        item["cost"] += _yuan_fen(_cell(row, col["cost"]))
        if col["net_gmv"] is not None and _cell(row, col["net_gmv"]) != "":
            item["gmv"] += _yuan_fen(_cell(row, col["net_gmv"]))
        else:
            item["gmv"] += _yuan_fen(_cell(row, col["gmv"]))
        if col["net_orders"] is not None and _cell(row, col["net_orders"]) != "":
            item["orders"] += _to_int(_cell(row, col["net_orders"]))
        else:
            item["orders"] += _to_int(_cell(row, col["orders"]))
        item["imp"] += _to_int(_cell(row, col["imp"]))
        item["click"] += _to_int(_cell(row, col["click"]))
        if _cell(row, col["name"]):
            item["name"] = _cell(row, col["name"])

    with db.tx() as conn:
        for (day, goods_id), item in bucket.items():
            # plan_id 用商品ID，便于按商品对齐投产
            conn.execute(
                "INSERT INTO ad_daily(stat_date, shop_id, plan_id, plan_name, scene, "
                "impression, click, cost, gmv, order_num, raw_json, sync_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(stat_date, shop_id, plan_id) DO UPDATE SET "
                "plan_name=excluded.plan_name, scene=excluded.scene, "
                "impression=excluded.impression, click=excluded.click, "
                "cost=excluded.cost, gmv=excluded.gmv, order_num=excluded.order_num, "
                "sync_at=excluded.sync_at",
                (day, shop_id, goods_id, item["name"], item["scene"],
                 item["imp"], item["click"], item["cost"], item["gmv"], item["orders"],
                 f'{{"goods_id":{goods_id}}}', now),
            )
    return len(bucket)


# ---------- 总刷新 ----------

def wipe_virtual_data() -> dict[str, Any]:
    """去掉演示/虚拟店铺与示例数据。"""
    demo.clear_demo()
    removed = db.execute("DELETE FROM shops WHERE is_demo = 1 OR mall_name LIKE '%示例%' OR owner_id LIKE '%示例%'")
    # 演示成本会污染真实「双桥」等搜索与毛利
    orphan_cost = db.execute(
        "DELETE FROM sku_cost WHERE source = 'demo' OR goods_id BETWEEN 10001 AND 10999"
    )
    return {"cleared_demo": True, "removed_shops": removed, "removed_demo_costs": orphan_cost}


def refresh(account: str | None = None, shop_name: str | None = None,
            wipe_virtual: bool = True) -> dict[str, Any]:
    root = accounts_root()
    os.makedirs(root, exist_ok=True)
    started = time.time()
    result: dict[str, Any] = {
        "ok": True, "root": root, "shared": None, "shops": [], "errors": [],
        "wipe": None,
    }
    if wipe_virtual:
        result["wipe"] = wipe_virtual_data()

    base, shared_info = load_base_cost_map()
    result["shared"] = shared_info
    if not shared_info.get("ok"):
        result["errors"].append(shared_info.get("error") or "公用成本失败")

    shops = iter_shops()
    if account:
        shops = [s for s in shops if s["account"] == account]
    if shop_name:
        shops = [s for s in shops if s["shop"] == shop_name]

    for s in shops:
        item: dict[str, Any] = {"account": s["account"], "shop": s["shop"]}
        try:
            sid = ensure_shop(s["account"], s["shop"])
            item["shop_id"] = sid
            # 清本店旧订单/推广后重灌，避免演示残留
            db.execute("DELETE FROM orders WHERE shop_id = ?", (sid,))
            db.execute("DELETE FROM ad_daily WHERE shop_id = ?", (sid,))
            prices = load_prices_and_costs(sid, s["path"], base)
            item["prices"] = prices
            item["orders"] = load_orders(sid, s["path"])
            item["ads"] = load_ads(sid, s["path"])
            for block in ("prices", "orders", "ads"):
                for err in (item[block].get("errors") or []):
                    result["errors"].append(f"{s['account']}/{s['shop']}: {err}")
            if prices.get("missing_count"):
                result["errors"].append(
                    f"{s['shop']}: {prices['missing_count']} 个编码未能展开成本 "
                    f"（例：{', '.join(prices.get('missing_codes') or [])}）"
                )
        except Exception as exc:  # noqa: BLE001
            item["error"] = str(exc)
            result["errors"].append(f"{s['account']}/{s['shop']}: {exc}")
        result["shops"].append(item)

    db.set_config("file_store_refreshed_at", now_iso())
    result["elapsed_ms"] = int((time.time() - started) * 1000)
    result["ok"] = bool(result["shops"]) and shared_info.get("ok", False)
    try:
        db.execute(
            "INSERT INTO sync_logs(kind, status, rows, message, started_at, finished_at) "
            "VALUES(?,?,?,?,?,?)",
            (
                "file_store",
                "success" if result["ok"] else "error",
                sum(int((x.get("orders") or {}).get("rows") or 0) for x in result["shops"]),
                f"店铺 {len(result['shops'])}；缺成本编码提示 {len(result['errors'])}",
                now_iso(), now_iso(),
            ),
        )
    except Exception:
        pass
    return result


def maybe_autoload() -> dict[str, Any] | None:
    root = accounts_root()
    if not os.path.isdir(root):
        return None
    if not iter_shops():
        return None
    return refresh(wipe_virtual=True)
