---
name: pdd-daily-roi
description: >-
  Runs the Pinduoduo multi-store daily ROI adjustment workflow for this ops
  console: sync health, day-over-day sales, hot products, tighten/scale/hold
  buckets, and concrete target-ROI actions. Use when the user asks for 今日投产,
  调投产, 调ROI, 爆款加投, 掉量, 每日建议, or daily ad spend adjustments.
---

# 拼多多每日投产调整

## 编排（本仓库真实流水线）

代码算数，AI 只写人话。不自动改线上，除非用户在中台二次确认。

```
拼多多开放平台(订单/商品/推广日报) ─┐
聚水潭/CSV(单件成本)               ├─► SQLite
固定开销台账(房租/人工，按月)       ─┘
        │
        ▼
roi_board / morning / rules
  · 数据健康（没同步就不报假掉量）
  · 昨日 vs 前一天 + 近 7 日均
  · 保本投产 / 含固定摊销的「真保本」
  · 分档：先收 / 加大投产 / 爆款先守 / 真掉量 / 先观察
        │
        ▼
今日投产页（规则已给出「调哪个、调到多少」）
  └─ 可选：LLM 只把同一条依据写成更顺的话（关掉也不影响建议）
        │
        ▼
人工确认 → 推广后台改「目标投产比」
（execution 默认 dry_run；live 需权限）
        │
        ▼
decisions 台账 → 一周后回填效果
```

**顾问三根柱子：** `app/overhead.py`（真保本）→ `app/harness.py` + `tools/daily_workflow.py`（一日编排）→ `data/deliverables/`（可验收 JSON/MD/HTML）。自检：`python tools/eval_harness.py`。

**日常用法：** 规则分档始终可用；需要更贴合运营节奏时，在今日投产点「生成运营 Agent 建议」或「一日工作流 · 导出交付」
（`advisor.advise`，读取本目录 Skill + 设置中的大模型）。未开模型则回退规则优先清单。  
入口：`http://127.0.0.1:8080/#/roi`。

## 每天建议怎么出

1. 先确认昨日订单已同步。`synced=false` 时只催同步，不报掉量/爆款。
2. 读取「今日投产」分档与各店投放明细（ROI、消耗、亏损计划、流量）。
3. 每条动作必须带：**店铺、商品、当前依据数字、建议目标投产比、后台路径、一句原因**。
4. 口径：
   - 调高目标投产比 = 更挑量、少花钱
   - 调低目标投产比 = 加大投产、更敢买量
   - 保本投产 = 到手价 ÷ 单件毛利（毛利来自聚水潭成本）
   - 真保本见 skill `pdd-true-breakeven`（扣固定开销摊销）
5. 分档优先级：先收 > 真掉量 > 爆款先守 > 加大投产 > 先观察。
6. 爆款定义：该店昨日成交额前 3，或比前日件数涨 ≥50% 且昨日 ≥10 件。  
   加大投产额外要求：毛利达目标线、可售天数 ≥15、建议目标投产 ≈ 保本 × 0.75。
7. 只给建议和路径，不替用户改推广后台；不建议用商家后台爬虫/CDP。

## 输出模板

```markdown
## 今日投产建议（统计日 YYYY-MM-DD）
数据：已同步 / 未同步（…）

### 今天先做
1. [先收] 店名｜商品｜目标投产提到 X（保本 Y / 真保本 Z）｜原因…
2. …

### 可加大（有库存有毛利）
1. …

### 先观察 / 先查原因
1. …

### 不动
其余有销量商品 N 个折叠。
```

## 本地命令

```bat
python -c "from app import roi_board; import json; print(json.dumps(roi_board.build(), ensure_ascii=False)[:2000])"
python -m app.server
```
