"""可选的大模型解读层（OpenAI 兼容接口）。

定位：规则引擎负责「算什么、建议什么」，LLM 只负责「把依据讲成人话」，
这样即使模型抽风，也不会影响改价/改出价这些钱相关的动作。

未配置 API Key 时全部自动降级为规则模板文案，不影响任何功能。
"""
from __future__ import annotations

import json
import time

import requests

from . import db

DEFAULT_BASE = "https://api.deepseek.com/v1"


class LlmError(Exception):
    pass


def config() -> dict:
    # 开关与地址存在 params（设置页写入）；API Key 单独放 config 表
    from . import params as params_mod
    p = params_mod.load()
    base = (p.get("llm_base_url") or db.get_config("llm_base_url", DEFAULT_BASE)
            or DEFAULT_BASE)
    model = p.get("llm_model") or db.get_config("llm_model", "deepseek-chat") or "deepseek-chat"
    enabled = bool(int(p.get("llm_enabled") or 0)) or db.get_config("llm_enabled", "0") == "1"
    return {
        "enabled": enabled,
        "base_url": str(base).rstrip("/"),
        "model": str(model),
        "api_key": db.get_config("llm_api_key", "") or "",
    }


def is_ready() -> bool:
    cfg = config()
    return bool(cfg["enabled"] and cfg["api_key"])


def _chat(messages: list[dict], temperature: float = 0.3, timeout: int = 25) -> str:
    cfg = config()
    if not cfg["api_key"]:
        raise LlmError("未配置 API Key")
    url = f"{cfg['base_url']}/chat/completions"
    payload = {"model": cfg["model"], "messages": messages, "temperature": temperature}
    try:
        resp = requests.post(
            url, json=payload, timeout=timeout,
            headers={"Authorization": f"Bearer {cfg['api_key']}",
                     "Content-Type": "application/json"},
        )
    except requests.RequestException as exc:
        raise LlmError(f"调用模型失败：{exc}") from exc
    if resp.status_code != 200:
        raise LlmError(f"模型返回 HTTP {resp.status_code}：{resp.text[:160]}")
    try:
        data = resp.json()
        return data["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, ValueError) as exc:
        raise LlmError(f"模型返回格式不对：{resp.text[:160]}") from exc


SYSTEM = (
    "你是一名拼多多食品类目的运营主管，说话直接、口语化，不堆术语。"
    "用户会给你一条待确认的调价或调推广建议，以及它的数据依据。"
    "请用 80~120 个汉字说明：这条建议针对什么问题、为什么这么改、执行时要注意什么。"
    "不要编造数据，不要提出执行以外的操作，不要用 markdown。"
)


def explain(proposal: dict) -> str:
    """给一条建议生成人话解读。"""
    evidence = proposal.get("evidence")
    if isinstance(evidence, str):
        try:
            evidence = json.loads(evidence)
        except ValueError:
            evidence = {}
    prompt = json.dumps({
        "类型": proposal.get("kind"),
        "对象": proposal.get("target_name"),
        "当前值": f"{(proposal.get('current_value') or 0) / 100:.2f} 元",
        "建议值": f"{(proposal.get('suggested_value') or 0) / 100:.2f} 元",
        "规则结论": proposal.get("reason"),
        "数据依据": evidence,
        "风险等级": proposal.get("risk"),
    }, ensure_ascii=False)
    text = _chat([{"role": "system", "content": SYSTEM},
                  {"role": "user", "content": prompt}])
    return text[:400]


def test() -> dict:
    started = time.time()
    try:
        text = _chat([{"role": "user", "content": "只回复两个字：正常"}], temperature=0)
        return {"ok": True, "message": f"模型可用（{round((time.time()-started)*1000)}ms）：{text[:20]}"}
    except LlmError as exc:
        return {"ok": False, "message": str(exc)}
