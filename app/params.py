"""经营参数：平台费率、毛利护栏、执行上限、执行模式、LLM 配置。

所有参数集中存在 config 表的 params 键里，便于一处改、全链路生效。
"""
from __future__ import annotations

import json

from . import db

DEFAULTS: dict = {
    # 平台技术服务费（拼多多基础技术服务费 0.6%）
    "platform_fee_rate": 0.006,
    # 目标毛利率：用来算「该卖多少钱」
    "target_margin": 0.35,
    # 最低毛利率：降价护栏，任何建议都不能击穿
    "min_margin": 0.15,
    # 单次调价幅度上限
    "max_price_delta": 0.05,
    # 单次出价调整幅度上限
    "max_bid_delta": 0.20,
    # 每天最多执行多少条
    "daily_exec_limit": 20,
    # dry_run = 只记录不真改；live = 真调用拼多多写接口
    "exec_mode": "dry_run",
    # LLM 解释生成（可选）
    "llm_enabled": 0,
    "llm_base_url": "https://api.deepseek.com/v1",
    "llm_model": "deepseek-chat",
    # 库存压力阈值（天）
    "stock_high_days": 90,
    "stock_low_days": 10,
}


def load() -> dict:
    raw = db.get_config("params")
    data = dict(DEFAULTS)
    if raw:
        try:
            data.update({k: v for k, v in json.loads(raw).items() if k in DEFAULTS})
        except ValueError:
            pass
    return data


def update(patch: dict) -> dict:
    data = load()
    for key, value in patch.items():
        if key not in DEFAULTS or value is None or value == "":
            continue
        default = DEFAULTS[key]
        try:
            if isinstance(default, bool):
                data[key] = 1 if str(value).lower() in {"1", "true", "yes", "on"} else 0
            elif isinstance(default, int):
                data[key] = int(float(value))
            elif isinstance(default, float):
                data[key] = float(value)
            else:
                data[key] = str(value)
        except (TypeError, ValueError):
            continue
    db.set_config("params", json.dumps(data, ensure_ascii=False))
    return data


def exec_mode() -> str:
    return load().get("exec_mode", "dry_run")


def coerce_rates(data: dict) -> dict:
    """把 0~1 的比率参数限制在合理区间，防止页面填错把护栏关死。"""
    data["platform_fee_rate"] = min(max(float(data.get("platform_fee_rate", 0.006)), 0), 0.2)
    data["target_margin"] = min(max(float(data.get("target_margin", 0.35)), 0), 0.9)
    data["min_margin"] = min(max(float(data.get("min_margin", 0.15)), 0), data["target_margin"])
    data["max_price_delta"] = min(max(float(data.get("max_price_delta", 0.05)), 0.005), 0.3)
    data["max_bid_delta"] = min(max(float(data.get("max_bid_delta", 0.2)), 0.01), 0.9)
    return data
