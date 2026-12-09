# 电商运营中台（拼多多多店铺）

本机运行的**运营操作系统**：确定性核算 → 一日编排 → 人机确认执行 → 可验收交付。

> 完整产品设计见 **[docs/运营自动化蓝图.md](docs/运营自动化蓝图.md)**（北极星）。  
> 三根柱子：核算工具 · 可编排投产工作流 · 可验收顾问交付。

数据：聚水潭/CSV（成本）+ 拼多多开放平台（销量/推广/价格）+ 人工台账（竞品/固定开销）。  
决策：规则算数，可选 LLM 只排序与写人话。  
执行：官方写接口，**默认模拟**，二次确认，可回滚。禁止 MMS 爬虫。

纯 Python 标准库 + SQLite。前端为 **Vue 3**（`app/static/js`，无 Node 构建；Vue 可走 CDN 或 `python tools/download_vue.py` 落到本地 vendor）。双击 `启动.bat` → <http://127.0.0.1:8080>。

**方法知识库（RAG）**：`knowledge/` 下的投放方法文档经 SQLite FTS 检索，接入运营 Agent。重建/检索：`python tools/ingest_knowledge.py`；网页入库加 `--url`。

**账号文件夹数据（可不接开放平台）**：`accounts/{账号}/{店铺}/` 下放 `prices.csv`、`订单/`、`推广/`；公用成本在 `accounts/_shared/costs.csv`。登录或设置页「从文件夹刷新」会读入本地库并展示。命令行：`python tools/refresh_files.py`。

## 一日怎么跑

```bat
python tools/ops_daily.py --sync
```

流水线：`同步(订单/商品/推广/单元)` → `BE0/BE*` → `投产分档` → `价/出价提案` → `Agent 排序` → `data/deliverables/`。

Windows 计划任务（每天 8:10）：

```bat
schtasks /Create /TN "电商运营日闭环" /SC DAILY /ST 08:10 /TR "python E:\电商\tools\ops_daily.py --sync"
```

页面入口：**今日作战** →「跑完整日闭环」或「顾问交付导出」。

## 现在能做什么

| 页面 | 内容 |
| --- | --- |
| 概览 | 成交、ROI、退款、异常 |
| **今日作战** | 投产五档、统一今日动作、Agent、日闭环、交付导出 |
| **决策中心** | 可执行改价/改出价；确认后 dry_run 或 live；可回滚 |
| 日报 / 周报 | 区间明细、导出 CSV |
| 推广复盘 | 计划级搜索/场景 |
| 商品 | 库存与可售天数 |
| **成本与毛利** | SKU 成本 + **店铺固定开销 → 真保本 BE*** |
| 竞品价格 | 人工登记价差 |
| 设置 | 凭证、护栏、模型、演示数据 |

## 自动化等级

| 等级 | 含义 | 默认 |
| --- | --- | --- |
| L1 建议 | 算出调谁、调到多少 | 始终开 |
| L2 编排 | `ops_daily` / 计划任务跑完一天 | 建议开 |
| L3 执行 | 官方写接口改价/出价 | 默认 dry_run |
| L4 复盘 | 建议 vs 实际回填 | 台账已有，UI 增强中 |

## 决策与执行

```
成本(BE0/BE*) + 销量/推广 ──► 规则 / 投产板 ──► 今日动作
                                      │
                         ┌────────────┴────────────┐
                    需后台改投产              api_ready 提案
                    （交付件给路径）            决策中心确认
                                                    │
                                           护栏 → dry_run / live
                                                    │
                                              审计 · 回滚
```

内置规则：毛利击穿、竞品压价掉量、库存积压、库存告急、推广亏损。  
保本 ROI = 到手价 ÷ 单件毛利；有固定开销时加投过 **BE\***。

## 快速开始

1. 双击 **`启动.bat`**（或 `python -m app.server`）。
2. 打开 <http://127.0.0.1:8080>；账号 `admin`，密码见 `data/初始密码.txt`。
3. 设置里填拼多多凭证 → 授权店铺 → 同步；成本页导入 CSV 或聚水潭。
4. 今日作战看清单；需要自动跑天：挂 `ops_daily.py --sync`。

## 接真实数据

### 拼多多读

开放平台商家自研应用 → `client_id` / `client_secret` → 订单、商品、推广优化权限 → 设置里授权同步。  
订单仅近 3 个月，成交时间窗 ≤24h（程序按天切窗）。

### 拼多多写（L3）

| 动作 | 接口 |
| --- | --- |
| 改 SKU 价 | `pdd.goods.sku.price.update` |
| 改单元出价 | `pdd.ad.api.unit.update.unit.bid` |
| 全站推广出价 | `pdd.ad.api.unit.tr.update.optimization.bid` |
| 日预算 | `pdd.ad.api.plan.update.max.cost` |

出价依赖 `ad_targets`（同步 kinds 含 `ad_targets`）。无写权限时仍可建议 + 交付路径。

### 聚水潭 / CSV / 竞品 / 模型

- 有 JST 开放权限：设置填凭证后「从聚水潭同步」；否则导出 CSV（商家编码 + 成本价）。
- 竞品无官方接口，人工登记。
- 大模型可选，关掉不影响核算与规则。

## 目录

```
电商/
├── docs/运营自动化蓝图.md   # 产品北极星
├── 启动.bat
├── app/
│   ├── ops_loop.py         # 一日总控
│   ├── harness.py          # 核算快照 + 交付件
│   ├── roi_board.py        # 投产分档 + BE*
│   ├── overhead.py         # 固定开销
│   ├── rules.py / execution.py / advisor.py
│   ├── sync.py / pdd_api.py / costing.py
│   └── static/             # Vue 3 前端（js/ css/ vendor/）
├── knowledge/              # 投放方法文档（RAG 源）
├── tools/
│   ├── ops_daily.py        # 计划任务入口
│   ├── ingest_knowledge.py # 知识库入库 / 检索
│   ├── daily_workflow.py   # 顾问交付
│   ├── download_vue.py     # 离线下载 Vue 到 vendor
│   └── eval_harness.py     # 验收自检
└── data/deliverables/      # 当日交付件
```


## 常用命令

```bat
python -m app.server
python tools/ops_daily.py --sync
python tools/eval_harness.py
python -m unittest discover -s tests -v
```

## 路线图（摘要）

详见蓝图 §6。P0：总控 + ad_targets + 统一今日动作（进行中/已落地主干）。  
P1：定时失败告警、投产写能力探测、复盘 UI。  
不做：MMS 爬虫、竞品站外采集、无人 live。

## 安全

- 默认只监听本机；`data/ec.db` 含密钥勿外传。
- live 等于交出改价权，先设护栏与每日执行上限。
