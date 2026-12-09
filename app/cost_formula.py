"""商品编码 → 成本展开。

公用成本表存「单件/单规格」编码（如 菠萝840ml = 31.8333）。
售价表编码可能是组合：
  - 菠萝840ml*6      → 31.8333 × 6
  - 巧克力623g+焦糖623g → 两款成本相加

匹配顺序：整码命中 → *N/×N → + 拆分求和 → 去常见前缀再试。
"""
from __future__ import annotations

import re
from typing import Any

# 售价/系统名里偶发品牌前缀，成本表可能没有
STRIP_PREFIXES = ("新的", "正", "只发广东")


def _norm(code: str) -> str:
    s = (code or "").strip()
    s = s.replace("　", "").replace(" ", "")
    s = s.replace("×", "*").replace("ｘ", "*").replace("X", "*")
    return s


def _strip_prefix(code: str) -> list[str]:
    out = [code]
    for p in STRIP_PREFIXES:
        if code.startswith(p) and len(code) > len(p):
            out.append(code[len(p):])
    return out


def build_base_map(rows: list[tuple[str, float]]) -> dict[str, float]:
    """[(商品编码, 成本元), ...] → 归一化编码映射。"""
    m: dict[str, float] = {}
    for code, yuan in rows:
        key = _norm(code)
        if not key:
            continue
        try:
            val = float(yuan)
        except (TypeError, ValueError):
            continue
        if val < 0:
            continue
        m[key] = val
    return m


def _lookup_exact(code: str, base: dict[str, float]) -> float | None:
    for cand in _strip_prefix(code):
        if cand in base:
            return base[cand]
    return None


_MULT_RE = re.compile(r"^(?P<body>.+?)\*(?P<n>\d+)$")


def expand_cost_yuan(code: str, base: dict[str, float],
                     _stack: frozenset[str] | None = None) -> dict[str, Any]:
    """返回 {ok, yuan, formula, missing}。"""
    raw = _norm(code)
    if not raw:
        return {"ok": False, "yuan": None, "formula": "", "missing": ["(空编码)"]}
    stack = _stack or frozenset()
    if raw in stack:
        return {"ok": False, "yuan": None, "formula": raw, "missing": [raw]}
    stack = stack | frozenset([raw])

    hit = _lookup_exact(raw, base)
    if hit is not None:
        return {"ok": True, "yuan": hit, "formula": f"{raw}={hit}", "missing": []}

    # 乘法：xxx*6（整码未命中时）
    m = _MULT_RE.match(raw)
    if m:
        body, n = m.group("body"), int(m.group("n"))
        sub = expand_cost_yuan(body, base, stack)
        if not sub["ok"]:
            return {
                "ok": False,
                "yuan": None,
                "formula": f"({body})*{n}",
                "missing": sub["missing"],
            }
        yuan = round(sub["yuan"] * n, 6)
        return {
            "ok": True,
            "yuan": yuan,
            "formula": f"({sub['formula']})*{n}={yuan}",
            "missing": [],
        }

    # 加法：A+B+C（整码未命中；注意成本表里也可能有「橙+桃840ml」整码）
    if "+" in raw:
        parts = [p for p in raw.split("+") if p]
        if len(parts) >= 2:
            total = 0.0
            bits: list[str] = []
            missing: list[str] = []
            for p in parts:
                sub = expand_cost_yuan(p, base, stack)
                if not sub["ok"]:
                    missing.extend(sub["missing"])
                else:
                    total += sub["yuan"]
                    bits.append(sub["formula"])
            if missing:
                return {"ok": False, "yuan": None, "formula": "+".join(parts), "missing": missing}
            yuan = round(total, 6)
            return {
                "ok": True,
                "yuan": yuan,
                "formula": f"({' + '.join(bits)})={yuan}",
                "missing": [],
            }

    return {"ok": False, "yuan": None, "formula": raw, "missing": [raw]}


def yuan_to_fen(yuan: float) -> int:
    return int(round(float(yuan) * 100))
