"""SQLite 数据层：建表、迁移、通用查询helper。

金额统一用「分」存整数，前端展示时再除以 100，避免浮点误差。
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from typing import Any, Iterable, Sequence

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "ec.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'viewer',
    must_change   INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    ip         TEXT,
    ua         TEXT
);

-- 键值配置：拼多多应用凭证、同步游标等
CREATE TABLE IF NOT EXISTS config (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shops (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    mall_id           INTEGER,
    mall_name         TEXT NOT NULL,
    owner_id          TEXT,
    access_token      TEXT,
    refresh_token     TEXT,
    token_expires_at  TEXT,
    scope             TEXT,
    status            TEXT NOT NULL DEFAULT 'authorized',
    is_demo           INTEGER NOT NULL DEFAULT 0,
    authorized_at     TEXT,
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    order_sn       TEXT PRIMARY KEY,
    shop_id        INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    goods_id       INTEGER,
    goods_name     TEXT,
    sku_id         INTEGER,
    spec           TEXT,
    sku_code       TEXT,                       -- 商家编码-规格维度，对齐售价/成本「商品编码」
    quantity       INTEGER NOT NULL DEFAULT 1,
    order_amount   INTEGER NOT NULL DEFAULT 0,  -- 订单金额，分
    pay_amount     INTEGER NOT NULL DEFAULT 0,  -- 实付金额，分
    refund_amount  INTEGER NOT NULL DEFAULT 0,  -- 退款金额，分
    order_status   INTEGER,
    status_desc    TEXT,
    after_sales    INTEGER NOT NULL DEFAULT 0,
    created_time   TEXT NOT NULL,
    confirm_time   TEXT,
    sync_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_created ON orders(created_time);
CREATE INDEX IF NOT EXISTS idx_orders_shop ON orders(shop_id, created_time);
CREATE INDEX IF NOT EXISTS idx_orders_goods ON orders(goods_id);

CREATE TABLE IF NOT EXISTS goods (
    goods_id      INTEGER PRIMARY KEY,
    shop_id       INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    goods_name    TEXT,
    goods_sn      TEXT,
    price         INTEGER NOT NULL DEFAULT 0,  -- 分
    group_price   INTEGER NOT NULL DEFAULT 0,
    sold_quantity INTEGER NOT NULL DEFAULT 0,
    stock         INTEGER NOT NULL DEFAULT 0,
    cat_id        INTEGER,
    is_onsale     INTEGER NOT NULL DEFAULT 1,
    thumb_url     TEXT,
    updated_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_goods_shop ON goods(shop_id);

CREATE TABLE IF NOT EXISTS ad_daily (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    stat_date   TEXT NOT NULL,
    shop_id     INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    plan_id     INTEGER NOT NULL DEFAULT 0,
    plan_name   TEXT,
    scene       TEXT,
    impression  INTEGER NOT NULL DEFAULT 0,
    click       INTEGER NOT NULL DEFAULT 0,
    cost        INTEGER NOT NULL DEFAULT 0,  -- 分
    gmv         INTEGER NOT NULL DEFAULT 0,  -- 分
    order_num   INTEGER NOT NULL DEFAULT 0,
    raw_json    TEXT,
    sync_at     TEXT NOT NULL,
    UNIQUE(stat_date, shop_id, plan_id)
);
CREATE INDEX IF NOT EXISTS idx_ad_date ON ad_daily(stat_date);

CREATE TABLE IF NOT EXISTS competitors (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    platform     TEXT NOT NULL DEFAULT '拼多多',
    title        TEXT NOT NULL,
    shop_name    TEXT,
    price        INTEGER NOT NULL DEFAULT 0,  -- 分
    coupon       TEXT,
    url          TEXT,
    my_goods_id  INTEGER,
    note         TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alerts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    level      TEXT NOT NULL DEFAULT 'info',  -- info / warn / danger
    kind       TEXT NOT NULL,
    title      TEXT NOT NULL,
    detail     TEXT,
    created_at TEXT NOT NULL,
    read_at    TEXT
);

CREATE TABLE IF NOT EXISTS sync_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    shop_id     INTEGER,
    status      TEXT NOT NULL,
    rows        INTEGER NOT NULL DEFAULT 0,
    message     TEXT,
    started_at  TEXT NOT NULL,
    finished_at TEXT
);

-- ========== 成本与决策闭环 ==========

-- SKU 成本（来自聚水潭，或 CSV/手工导入）
CREATE TABLE IF NOT EXISTS sku_cost (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id    INTEGER,
    sku_code   TEXT NOT NULL,           -- 商家编码 / 聚水潭 i_id
    sku_name   TEXT,
    goods_id   INTEGER,
    sku_id     INTEGER,
    cost_price INTEGER NOT NULL DEFAULT 0,   -- 采购成本，分
    pack_cost  INTEGER NOT NULL DEFAULT 0,   -- 包材，分
    ship_cost  INTEGER NOT NULL DEFAULT 0,   -- 均摊运费，分
    sell_price INTEGER NOT NULL DEFAULT 0,   -- 该规格拼单价（分）；一链多规格各自不同
    source     TEXT NOT NULL DEFAULT 'manual', -- jst / csv / manual
    updated_at TEXT NOT NULL
);
-- 同一商品编码可对应多条拼多多链接；唯一键带上 goods_id（0=未绑定）
CREATE UNIQUE INDEX IF NOT EXISTS idx_sku_cost_shop_code_gid
    ON sku_cost(IFNULL(shop_id, -1), sku_code, IFNULL(goods_id, 0));

-- 竞品每日快照（价格/销量靠人工或第三方采集登记）
CREATE TABLE IF NOT EXISTS competitor_daily (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    competitor_id INTEGER NOT NULL REFERENCES competitors(id) ON DELETE CASCADE,
    stat_date     TEXT NOT NULL,
    price         INTEGER NOT NULL DEFAULT 0,   -- 分
    sales         INTEGER NOT NULL DEFAULT 0,   -- 近30天销量/已拼件数
    note          TEXT,
    created_at    TEXT NOT NULL,
    UNIQUE(competitor_id, stat_date)
);

-- 推广计划/单元缓存（出价建议与执行都用这里的 unit_id）
CREATE TABLE IF NOT EXISTS ad_targets (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id    INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    plan_id    INTEGER NOT NULL DEFAULT 0,
    plan_name  TEXT,
    unit_id    INTEGER NOT NULL DEFAULT 0,
    unit_name  TEXT,
    goods_id   INTEGER,
    bid        INTEGER NOT NULL DEFAULT 0,     -- 出价，分
    budget     INTEGER NOT NULL DEFAULT 0,     -- 日预算，分
    scene      TEXT,
    status     TEXT NOT NULL DEFAULT 'ok',
    updated_at TEXT NOT NULL,
    UNIQUE(shop_id, unit_id)
);

-- 决策建议单（人工确认后才执行）
CREATE TABLE IF NOT EXISTS proposals (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    kind           TEXT NOT NULL,        -- price / ad_bid / ad_budget / ad_status / stock
    shop_id        INTEGER,
    target_type    TEXT NOT NULL,        -- sku / unit / plan / goods
    target_id      TEXT NOT NULL,        -- sku_id / unit_id / plan_id / goods_id
    target_name    TEXT,
    current_value  INTEGER NOT NULL DEFAULT 0,
    suggested_value INTEGER NOT NULL DEFAULT 0,
    unit           TEXT NOT NULL DEFAULT 'fen',
    reason         TEXT NOT NULL,
    evidence       TEXT,                 -- JSON：决策依据
    narrative      TEXT,                 -- 人话解释（规则模板或 LLM）
    est_impact     TEXT,                 -- JSON：预估影响
    risk           TEXT NOT NULL DEFAULT 'medium',
    status         TEXT NOT NULL DEFAULT 'pending',  -- pending/approved/rejected/executed/failed/rolled_back
    created_at     TEXT NOT NULL,
    decided_at     TEXT,
    decided_by     TEXT,
    executed_at    TEXT,
    rule_key       TEXT                 -- 去重用的规则标识
);
CREATE INDEX IF NOT EXISTS idx_prop_status ON proposals(status, created_at);

-- 执行记录（审计 + 回滚依据）
CREATE TABLE IF NOT EXISTS executions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_id  INTEGER REFERENCES proposals(id) ON DELETE SET NULL,
    shop_id      INTEGER,
    action       TEXT NOT NULL,        -- sku_price_update / ad_unit_bid_update ...
    target_id    TEXT,
    payload      TEXT,                 -- 实际请求参数
    before_value INTEGER,
    after_value  INTEGER,
    dry_run      INTEGER NOT NULL DEFAULT 1,
    status       TEXT NOT NULL,        -- success / failed
    message      TEXT,
    operator     TEXT,
    created_at   TEXT NOT NULL,
    rolled_back_at TEXT
);

-- 决策台账：记录「你实际动过什么」，以及「动完之后结果如何」。
-- 这是整个系统唯一能「越用越准」的数据来源：
-- 采纳率、预测准确性、白折腾清单，全部从这里算。
CREATE TABLE IF NOT EXISTS decisions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    decided_on   TEXT NOT NULL,            -- 决策日期 YYYY-MM-DD
    shop_id      INTEGER,
    action       TEXT NOT NULL,            -- price_up/price_down/ad_roi_up/ad_roi_down/ad_pause/ad_budget/stock/other
    target_type  TEXT NOT NULL DEFAULT 'goods',  -- goods / sku / ad_goods / plan
    target_id    TEXT,
    target_name  TEXT NOT NULL,
    before_value INTEGER,                  -- 改前值
    after_value  INTEGER,                  -- 改后值
    unit         TEXT NOT NULL DEFAULT 'fen',    -- fen（分）/ roi_x100（投产比×100）
    reason       TEXT,                     -- 当时为什么这么改（判断依据快照）
    expected     TEXT,                     -- 预期效果
    source       TEXT NOT NULL DEFAULT 'manual', -- manual / proposal
    proposal_id  INTEGER REFERENCES proposals(id) ON DELETE SET NULL,
    status       TEXT NOT NULL DEFAULT 'planned', -- planned / done / skipped
    review_due   TEXT,                     -- 计划哪天回填效果
    reviewed_at  TEXT,
    actual_value INTEGER,                  -- 回填时读到的真实值
    outcome      TEXT,                     -- good / flat / bad / unclear
    note         TEXT,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decisions_due ON decisions(status, review_due);
CREATE INDEX IF NOT EXISTS idx_decisions_day ON decisions(decided_on);

-- 报表导入批次（审计 + 去重：同一个文件只入一次）
CREATE TABLE IF NOT EXISTS import_batches (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,               -- ad_report / cost_csv
    shop_id     INTEGER,
    filename    TEXT NOT NULL,
    file_hash   TEXT NOT NULL UNIQUE,
    rows_total  INTEGER NOT NULL DEFAULT 0,
    rows_ok     INTEGER NOT NULL DEFAULT 0,
    rows_skip   INTEGER NOT NULL DEFAULT 0,
    stat_from   TEXT,
    stat_to     TEXT,
    status      TEXT NOT NULL DEFAULT 'imported',
    message     TEXT,
    created_at  TEXT NOT NULL
);

-- 固定开销（顾问交付：房租/人工等按店按月，用于真保本 BE*）
CREATE TABLE IF NOT EXISTS shop_overhead (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id     INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    month       TEXT NOT NULL,                 -- YYYY-MM
    rent        INTEGER NOT NULL DEFAULT 0,    -- 分
    labor       INTEGER NOT NULL DEFAULT 0,
    warehouse   INTEGER NOT NULL DEFAULT 0,
    other       INTEGER NOT NULL DEFAULT 0,
    min_qty     INTEGER NOT NULL DEFAULT 0,    -- 摊销保底件数，防销量过低时 f 爆炸
    note        TEXT,
    updated_at  TEXT NOT NULL,
    UNIQUE(shop_id, month)
);
"""

# 增量迁移：老库补字段（新库由上面 SCHEMA 直接带上）
MIGRATIONS: list[tuple[str, str, str]] = [
    # (表, 字段, 定义)
    ("shops", "tier", "TEXT NOT NULL DEFAULT 'B'"),        # A/B/C 分层，决定同步频率
    ("shops", "ad_sync", "TEXT NOT NULL DEFAULT 'weekly'"),  # daily/weekly/monthly/off
    ("shops", "shop_code", "TEXT"),                         # 报表文件名里用来认店
    ("ad_daily", "batch_id", "INTEGER"),                    # 来源导入批次
    ("sku_cost", "sell_price", "INTEGER NOT NULL DEFAULT 0"),  # 规格拼单价（分）
    ("orders", "sku_code", "TEXT"),                         # 商家编码-规格维度 ↔ 商品编码
]


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def migrate(conn: sqlite3.Connection) -> None:
    for table, column, ddl in MIGRATIONS:
        if column not in _columns(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    # 旧唯一键 (shop_id, sku_code) 会让同编码多链接互相覆盖；换成带 goods_id
    indexes = {
        row[1]
        for row in conn.execute("SELECT type, name FROM sqlite_master WHERE type = 'index'")
    }
    if "idx_sku_cost_code" in indexes:
        conn.execute("DROP INDEX IF EXISTS idx_sku_cost_code")
    if "idx_sku_cost_shop_code_gid" not in indexes:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_sku_cost_shop_code_gid "
            "ON sku_cost(IFNULL(shop_id, -1), sku_code, IFNULL(goods_id, 0))"
        )
    if "idx_orders_sku_code" not in indexes:
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_sku_code ON orders(sku_code)")


def connect() -> sqlite3.Connection:
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def tx():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with tx() as conn:
        conn.executescript(SCHEMA)
        migrate(conn)


def query(sql: str, args: Sequence[Any] = ()) -> list[sqlite3.Row]:
    conn = connect()
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def query_one(sql: str, args: Sequence[Any] = ()) -> sqlite3.Row | None:
    conn = connect()
    try:
        return conn.execute(sql, args).fetchone()
    finally:
        conn.close()


def execute(sql: str, args: Sequence[Any] = ()) -> int:
    with tx() as conn:
        cur = conn.execute(sql, args)
        return cur.lastrowid or cur.rowcount


def executemany(sql: str, seq: Iterable[Sequence[Any]]) -> int:
    with tx() as conn:
        cur = conn.executemany(sql, list(seq))
        return cur.rowcount


# ---------- config 键值 ----------
def get_config(key: str, default: str | None = None) -> str | None:
    row = query_one("SELECT value FROM config WHERE key = ?", (key,))
    return row["value"] if row else default


def set_config(key: str, value: str) -> None:
    execute(
        "INSERT INTO config(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def get_json_config(key: str, default: Any = None) -> Any:
    import json

    raw = get_config(key)
    if not raw:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default
