"""推广报表导入：把「推广平台 → 报表下载」导出的表格读成结构化数据。

为什么需要它：拼多多开放平台的推广域接口（pdd.ad.api.*）已全部下线（实测
返回 20034），推广花费/成交/ROI 只能从推广后台导出的报表里拿。本模块负责
把那份报表变成 ad_daily 里的行。

只用标准库，因为项目本身不装第三方包：
    .xlsx / .xlsm   → zipfile + xml.etree
    .xls（HTML 伪装）→ html.parser   （拼多多/国内后台最常见的导出格式）
    .csv / .txt     → csv + 编码嗅探
    真·BIFF .xls    → 不支持，会明确提示另存为 xlsx / csv

设计要点：
1. **列名不写死**：按关键词模糊匹配表头，先出映射给人工确认，再入库。
   各店铺导出的列名顺序/叫法都不一样，写死必挂。
2. **一律聚合到「计划 × 天」**：报表可能是商品级/单元级/关键词级，
   直接入库会和 ad_daily 的 UNIQUE(stat_date, shop_id, plan_id) 冲突。
   所以同一个计划同一天的所有行先求和，再写一行。
3. **按文件哈希去重**：同一个文件重复导入会被拦下，不会把数据翻倍。
"""
from __future__ import annotations

import csv
import hashlib
import io
import os
import re
import zipfile
from datetime import date, datetime, timedelta
from typing import Any, Iterable

from . import db


# ---------------------------------------------------------------- 列名映射规则
# 顺序有意义：先匹配更具体的（plan_id 要先于 plan_name），
# 带「率/占比/均价」这类派生指标的列直接跳过，避免把 CTR 当成点击量。
EXCLUDE_HINTS = (
    "率", "占比", "客单价", "单价", "均值", "环比", "同比",
    "cpc", "cpm", "cpt", "cpa", "roi", "acos", "uv", "转化",
)

FIELD_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("plan_id", ("计划id", "计划编号", "planid", "plan_id")),
    ("unit_id", ("单元id", "广告id", "unitid", "unit_id")),
    ("stat_date", ("日期", "统计日", "时间", "date", "day")),
    ("plan_name", ("计划名称", "推广计划", "计划名", "计划")),
    ("unit_name", ("单元名称", "推广单元", "单元名", "单元")),
    ("scene", ("场景", "推广类型", "产品线", "广告类型", "推广场景")),
    ("impression", ("曝光", "展现", "展示量")),
    ("click", ("点击量", "点击数", "点击")),
    ("cost", ("花费", "消耗", "推广费", "消费", "费用", "支出")),
    ("gmv", ("成交金额", "交易额", "成交额", "gmv", "支付金额", "成交总gmv")),
    ("order_num", ("成交笔数", "成交单量", "订单数", "成交订单", "笔数", "成交件数")),
]

# 这些字段缺了就拒绝导入——少一个都会算错 ROI
REQUIRED_FIELDS = ("cost", "gmv")

NUMERIC_FIELDS = ("impression", "click", "cost", "gmv", "order_num")
MONEY_FIELDS = ("cost", "gmv")


def _norm(text: Any) -> str:
    """表头归一化：全角空格、空白、换行、大小写。"""
    s = str(text or "")
    s = s.replace("　", " ").replace("\u00a0", " ")
    return re.sub(r"\s+", "", s).lower()


def _num(text: Any) -> float:
    """把 '¥1,234.56' '12.3%' '-' '—' 之类转成 float。"""
    if text is None:
        return 0.0
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text).strip()
    if s in {"", "-", "—", "--", "N/A", "n/a", "/"}:
        return 0.0
    s = s.replace("¥", "").replace("￥", "").replace(",", "").replace(" ", "")
    s = s.replace("元", "").replace("%", "").replace("％", "")
    try:
        return float(s)
    except ValueError:
        m = re.search(r"-?\d+(?:\.\d+)?", s)
        return float(m.group()) if m else 0.0


def _money_to_fen(text: Any) -> int:
    """金额统一转「分」（项目里金额一律存分）。"""
    return int(round(_num(text) * 100))


def _to_int(text: Any) -> int:
    return int(round(_num(text)))


_EXCEL_EPOCH = datetime(1899, 12, 30)


def _parse_date(text: Any) -> str | None:
    """尽量把各种日期写法认成 YYYY-MM-DD。认不出返回 None。"""
    if text is None:
        return None
    if isinstance(text, datetime):
        return text.strftime("%Y-%m-%d")
    if isinstance(text, date):
        return text.strftime("%Y-%m-%d")
    s = str(text).strip()
    if not s:
        return None
    s = s.replace("年", "-").replace("月", "-").replace("日", "").replace("/", "-")
    s = s.replace(".", "-").replace("T", " ")
    # 2026-12-01 10:00:00 / 2026-12-01
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        y, mo, d = (int(x) for x in m.groups())
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            return None
    # 20261201
    m = re.match(r"^(\d{4})(\d{2})(\d{2})$", s)
    if m:
        y, mo, d = (int(x) for x in m.groups())
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            return None
    # Excel 序列号（数值型日期）
    try:
        v = float(s)
    except ValueError:
        return None
    if 20000 <= v <= 60000:
        return (_EXCEL_EPOCH + timedelta(days=v)).date().isoformat()
    return None


# ---------------------------------------------------------------- 读表：三种格式
def _read_xlsx(path: str) -> list[list[str]]:
    """读 xlsx：只用 zipfile + xml.etree。"""
    from xml.etree import ElementTree as ET

    NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.findall(f"{NS}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{NS}t")))

        sheets = [n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")]
        if not sheets:
            raise ValueError("xlsx 里找不到工作表")
        sheets.sort(key=lambda n: int(re.sub(r"\D", "", n) or 0))
        root = ET.fromstring(zf.read(sheets[0]))

    rows: list[list[str]] = []
    for row in root.iter(f"{NS}row"):
        cells: dict[int, str] = {}
        for c in row.findall(f"{NS}c"):
            ref = c.get("r") or ""
            m = re.match(r"([A-Z]+)", ref)
            if not m:
                continue
            idx = 0
            for ch in m.group(1):
                idx = idx * 26 + (ord(ch) - 64)
            idx -= 1
            ctype = c.get("t")
            if ctype == "inlineStr":
                is_el = c.find(f"{NS}is")
                val = "".join(t.text or "" for t in is_el.iter(f"{NS}t")) if is_el is not None else ""
            else:
                v = c.find(f"{NS}v")
                val = v.text if v is not None and v.text is not None else ""
                if ctype == "s" and val != "":
                    try:
                        val = shared[int(val)]
                    except (ValueError, IndexError):
                        pass
            cells[idx] = val
        if cells:
            width = max(cells) + 1
            rows.append([cells.get(i, "") for i in range(width)])
    return rows


class _TableHTMLParser:
    """把 <table> 解析成二维数组。国内后台导出的 .xls 多半是这种。"""

    def __init__(self) -> None:
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._depth_table = 0

    @staticmethod
    def _unescape(s: str) -> str:
        import html as _html

        return _html.unescape(s)

    def feed_html(self, text: str) -> None:
        import html as _html
        import html.parser as _hp

        outer = self

        class P(_hp.HTMLParser):
            def handle_starttag(self, tag, attrs):
                if tag == "table":
                    outer._depth_table += 1
                elif tag == "tr":
                    if outer._row is not None:
                        outer._finish_row()
                    outer._row = []
                elif tag in ("td", "th"):
                    if outer._row is None:
                        outer._row = []
                    outer._cell = []
                elif tag == "br" and outer._cell is not None:
                    outer._cell.append(" ")

            def handle_endtag(self, tag):
                if tag in ("td", "th"):
                    if outer._row is None:
                        outer._row = []
                    outer._row.append("".join(outer._cell or []).strip())
                    outer._cell = None
                elif tag == "tr":
                    outer._finish_row()
                elif tag == "table":
                    outer._depth_table = max(0, outer._depth_table - 1)

            def handle_data(self, data):
                if outer._cell is not None:
                    outer._cell.append(data)

        P(convert_charrefs=True).feed(text)
        self._finish_row()

    def _finish_row(self) -> None:
        if self._row is not None and any(c.strip() for c in self._row):
            self.rows.append(self._row)
        self._row = None
        self._cell = None


def _read_html_table(path: str) -> list[list[str]]:
    raw = open(path, "rb").read()
    text = _decode(raw)
    parser = _TableHTMLParser()
    parser.feed_html(text)
    if not parser.rows:
        raise ValueError("文件看起来是 HTML，但里面没解析到表格")
    return parser.rows


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _read_csv(path: str) -> list[list[str]]:
    text = _decode(open(path, "rb").read())
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel
    return [row for row in csv.reader(io.StringIO(text), dialect)]


def read_table(path: str) -> list[list[str]]:
    """按文件真实内容（不是扩展名）选解析器。国内导出的 .xls 常是 HTML。"""
    ext = os.path.splitext(path)[1].lower()
    head = open(path, "rb").read(2048)
    if head[:2] == b"PK":
        return _read_xlsx(path)
    if head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ValueError(
            "这是旧版 BIFF 格式的 .xls，标准库解析不了。"
            "请用 Excel/WPS 打开后「另存为」.xlsx 或 .csv，再导入。"
        )
    text_head = head.lstrip()
    if text_head.startswith(b"<") or b"<table" in head.lower():
        return _read_html_table(path)
    if ext in {".csv", ".txt", ".tsv"}:
        return _read_csv(path)
    # 最后再试一次 csv
    return _read_csv(path)


# ---------------------------------------------------------------- 表头识别
def detect_header(rows: list[list[str]], scan: int = 15) -> tuple[int, list[str], dict[str, int]]:
    """找到真正的表头行 + 列映射。

    国内报表前面常有标题行、店铺名行、空行，所以往下扫几行再定表头。
    返回 (表头行号, 表头, {字段: 列号})。
    """
    best: tuple[int, list[str], dict[str, int]] | None = None
    for i, row in enumerate(rows[:scan]):
        cells = [_norm(c) for c in row]
        if sum(1 for c in cells if c) < 3:
            continue
        mapping: dict[str, int] = {}
        for idx, h in enumerate(cells):
            if not h or any(k in h for k in EXCLUDE_HINTS):
                continue
            for field, keys in FIELD_RULES:
                if field in mapping:
                    continue
                if any(k in h for k in keys):
                    mapping[field] = idx
                    break
        if best is None or len(mapping) > len(best[2]):
            best = (i, list(row), mapping)
    if not best:
        raise ValueError("前 15 行里没找到像表头的内容")
    return best


def describe_mapping(header: list[str], mapping: dict[str, int]) -> list[str]:
    lines = []
    labels = {
        "stat_date": "日期", "plan_id": "计划ID", "plan_name": "计划名称",
        "unit_id": "单元ID", "unit_name": "单元名称", "scene": "场景",
        "impression": "曝光", "click": "点击", "cost": "花费(元)",
        "gmv": "成交金额(元)", "order_num": "成交笔数",
    }
    for field, _keys in FIELD_RULES:
        if field in mapping:
            lines.append(f"  ✅ {labels.get(field, field):12s} ← 第{mapping[field]+1}列「{header[mapping[field]]}」")
        elif field in REQUIRED_FIELDS:
            lines.append(f"  ❌ {labels.get(field, field):12s} ← 找不到（必需）")
        else:
            lines.append(f"  ·  {labels.get(field, field):12s} ← 未匹配（可选，用默认值）")
    return lines


# ---------------------------------------------------------------- 行 → 记录
def _stable_plan_id(plan_name: str) -> int:
    """报表里没有计划ID时，用计划名生成稳定的伪 ID（同一名字永远同一值）。"""
    return int(hashlib.md5(plan_name.encode("utf-8")).hexdigest()[:8], 16) % 2_000_000_000 or 1


def build_records(
    rows: list[list[str]],
    header_idx: int,
    mapping: dict[str, int],
    *,
    default_date: str | None = None,
    scene_default: str = "商品推广",
) -> tuple[list[dict[str, Any]], list[str]]:
    """把数据行聚合成「计划 × 天」的列表。返回 (记录, 警告)。"""
    warnings: list[str] = []
    agg: dict[tuple[str, int], dict[str, Any]] = {}
    skipped = 0

    for row in rows[header_idx + 1:]:
        def cell(field: str) -> str:
            idx = mapping.get(field)
            if idx is None or idx >= len(row):
                return ""
            return str(row[idx]).strip()

        stat_date = _parse_date(cell("stat_date")) if "stat_date" in mapping else None
        if stat_date is None:
            stat_date = default_date
        if stat_date is None:
            skipped += 1
            continue

        plan_name = cell("plan_name") or ""
        plan_id_txt = cell("plan_id")
        plan_id = _to_int(plan_id_txt) if plan_id_txt else 0
        if not plan_id:
            plan_id = _stable_plan_id(plan_name) if plan_name else 0
        if not plan_id:
            skipped += 1
            continue

        key = (stat_date, plan_id)
        rec = agg.get(key)
        if rec is None:
            rec = {
                "stat_date": stat_date,
                "plan_id": plan_id,
                "plan_name": plan_name,
                "scene": cell("scene") or scene_default,
                "impression": 0, "click": 0, "cost": 0, "gmv": 0, "order_num": 0,
                "raw_rows": 0,
            }
            agg[key] = rec
        rec["raw_rows"] += 1
        if plan_name and not rec["plan_name"]:
            rec["plan_name"] = plan_name
        for f in NUMERIC_FIELDS:
            if f not in mapping:
                continue
            val = _money_to_fen(cell(f)) if f in MONEY_FIELDS else _to_int(cell(f))
            rec[f] += val

    records = sorted(agg.values(), key=lambda r: (r["stat_date"], r["plan_id"]))
    if skipped:
        warnings.append(f"有 {skipped} 行因为没有日期或计划而跳过")
    return records, warnings


# ---------------------------------------------------------------- 店铺识别
def resolve_shop(
    filename: str,
    *,
    shop_id: int | None = None,
    shop_code: str | None = None,
    shops: Iterable[Any] | None = None,
) -> Any:
    """从文件名/店铺编码/店铺名里认出这是哪个店的报表。"""
    rows = list(shops) if shops is not None else db.query(
        "SELECT id, mall_name, shop_code, is_demo FROM shops ORDER BY id"
    )
    if not rows:
        raise ValueError("数据库里没有任何店铺，请先在「设置」里授权")
    if shop_id:
        for s in rows:
            if s["id"] == shop_id:
                return s
        raise ValueError(f"找不到 id={shop_id} 的店铺")
    if shop_code:
        for s in rows:
            if (s["shop_code"] or "") and s["shop_code"] == shop_code:
                return s
        raise ValueError(f"没有店铺的编码是 {shop_code!r}，请先在设置里填 shop_code")

    base = os.path.basename(filename)
    for s in rows:
        code = s["shop_code"] or ""
        if code and code in base:
            return s
    for s in rows:
        name = s["mall_name"] or ""
        if name and name in base:
            return s

    real = [s for s in rows if not s["is_demo"]]
    if len(real) == 1:
        return real[0]
    names = "、".join(f"{s['id']}={s['mall_name']}" for s in rows)
    raise ValueError(
        f"认不出这份报表属于哪个店铺（文件名：{base}）。\n"
        f"  办法一：用 --shop 指定，可选：{names}\n"
        f"  办法二：在设置里给店铺填 shop_code，并让文件名包含它"
    )


# ---------------------------------------------------------------- 主流程
def import_file(
    path: str,
    *,
    shop_id: int | None = None,
    shop_code: str | None = None,
    default_date: str | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """导入一份推广报表。dry_run=True 只解析不写库。"""
    if not os.path.exists(path):
        raise ValueError(f"文件不存在：{path}")

    raw = open(path, "rb").read()
    file_hash = hashlib.sha256(raw).hexdigest()
    filename = os.path.basename(path)

    rows = read_table(path)
    if not rows:
        raise ValueError("文件里没有任何内容")

    header_idx, header, mapping = detect_header(rows)
    missing = [f for f in REQUIRED_FIELDS if f not in mapping]
    report: dict[str, Any] = {
        "filename": filename,
        "file_hash": file_hash,
        "format_rows": len(rows),
        "header_row": header_idx + 1,
        "mapping": mapping,
        "mapping_lines": describe_mapping(header, mapping),
        "missing": missing,
        "dry_run": dry_run,
    }
    if missing:
        report["ok"] = False
        report["error"] = f"缺少必需列：{missing}，无法计算 ROI。请在 Excel 里改一下表头或导出时勾选这些字段。"
        return report

    shop = resolve_shop(filename, shop_id=shop_id, shop_code=shop_code)
    records, warnings = build_records(
        rows, header_idx, mapping, default_date=default_date
    )
    if not records:
        report["ok"] = False
        report["error"] = "解析后没有任何可用数据行（检查一下日期列是否为空）"
        report["warnings"] = warnings
        return report

    dates = [r["stat_date"] for r in records]
    report.update({
        "ok": True,
        "shop_id": shop["id"],
        "shop_name": shop["mall_name"],
        "stat_from": min(dates),
        "stat_to": max(dates),
        "records": len(records),
        "warnings": warnings,
        "sample": records[:5],
    })

    if dry_run:
        return report

    # 同一个文件不重复导入
    existed = db.query_one("SELECT id FROM import_batches WHERE file_hash = ?", (file_hash,))
    if existed:
        report["ok"] = False
        report["error"] = f"这份文件之前已经导入过了（批次 #{existed['id']}），跳过"
        return report

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    total_cost = sum(r["cost"] for r in records)
    with db.tx() as conn:
        cur = conn.execute(
            "INSERT INTO import_batches(kind, shop_id, filename, file_hash, rows_total,"
            " rows_ok, rows_skip, stat_from, stat_to, status, message, created_at)"
            " VALUES('ad_report', ?, ?, ?, ?, ?, 0, ?, ?, 'imported', ?, ?)",
            (shop["id"], filename, file_hash, len(rows), len(records),
             report["stat_from"], report["stat_to"],
             f"聚合为 {len(records)} 条计划日数据，花费合计 {total_cost/100:.2f} 元", now),
        )
        batch_id = cur.lastrowid
        conn.executemany(
            "INSERT INTO ad_daily(stat_date, shop_id, plan_id, plan_name, scene,"
            " impression, click, cost, gmv, order_num, raw_json, batch_id, sync_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(stat_date, shop_id, plan_id) DO UPDATE SET"
            "   plan_name=excluded.plan_name, scene=excluded.scene,"
            "   impression=excluded.impression, click=excluded.click,"
            "   cost=excluded.cost, gmv=excluded.gmv, order_num=excluded.order_num,"
            "   raw_json=excluded.raw_json, batch_id=excluded.batch_id, sync_at=excluded.sync_at",
            [
                (r["stat_date"], shop["id"], r["plan_id"], r["plan_name"], r["scene"],
                 r["impression"], r["click"], r["cost"], r["gmv"], r["order_num"],
                 f'{{"raw_rows":{r["raw_rows"]}}}', batch_id, now)
                for r in records
            ],
        )
    report["batch_id"] = batch_id
    report["imported"] = len(records)
    return report
