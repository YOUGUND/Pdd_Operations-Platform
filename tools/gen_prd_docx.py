# -*- coding: utf-8 -*-
"""Generate PDD open-platform PRD from official template structure."""
from __future__ import annotations

import os

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt


def set_run_font(run, name="宋体", size=12, bold=False):
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)
    run.font.size = Pt(size)
    run.bold = bold


def add_para(doc, text, *, size=12, bold=False, align=None, space_after=6):
    p = doc.add_paragraph()
    if align is not None:
        p.alignment = align
    run = p.add_run(text)
    set_run_font(run, size=size, bold=bold)
    p.paragraph_format.space_after = Pt(space_after)
    p.paragraph_format.line_spacing = 1.25
    return p


def add_h(doc, text, level=1):
    sizes = {1: 16, 2: 14, 3: 12}
    add_para(doc, text, size=sizes.get(level, 12), bold=True, space_after=8)


def set_cell(cell, text, bold=False, size=10.5):
    cell.text = ""
    p = cell.paragraphs[0]
    run = p.add_run(text)
    set_run_font(run, size=size, bold=bold)


def fill_table(table, rows):
    for i, row in enumerate(rows):
        for j, val in enumerate(row):
            set_cell(table.rows[i].cells[j], str(val), bold=(i == 0))


def build() -> Document:
    doc = Document()

    for _ in range(3):
        doc.add_paragraph()
    add_para(doc, "星澜多店运营中台", size=22, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, space_after=12)
    add_para(doc, "V1.0", size=14, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, space_after=12)
    add_para(doc, "产品需求说明书", size=18, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, space_after=18)
    add_para(doc, "2026年12月4日", size=12, align=WD_ALIGN_PARAGRAPH.CENTER, space_after=24)

    add_h(doc, "修订记录", 1)
    t = doc.add_table(rows=2, cols=4)
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    fill_table(t, [
        ["时间", "版本号", "维护人", "维护内容"],
        ["2026-12-04", "V1.0", "产品负责人", "首版：开放平台商家自研应用创建用 PRD"],
    ])
    doc.add_paragraph()

    add_h(doc, "目录", 1)
    add_para(doc, "1 产品说明")
    add_para(doc, "2 详细需求")
    add_para(doc, "  2.1 调用接口（API）一览表")
    add_para(doc, "  2.2 业务流程图")
    add_para(doc, "  2.3 功能列表")
    doc.add_page_break()

    add_h(doc, "1 产品说明", 1)
    add_para(
        doc,
        "产品名称：星澜多店运营中台（商家自研后台系统，B/S 架构，部署于商家本地，通过浏览器访问）。",
    )
    add_para(
        doc,
        "使用场景：面向同时经营多家拼多多店铺的商家运营人员、店长或内部代运营顾问。"
        "每日需要查看多店成交与推广数据，核算单件毛利与保本投产，形成调价/调推广建议，"
        "并在人工确认后通过拼多多开放平台官方接口执行改价或调整推广出价。",
    )
    add_para(
        doc,
        "解决的核心需求："
        "① 多店铺订单、商品、推广数据集中同步与查看；"
        "② 结合成本计算保本投产（含可选固定开销摊销），避免亏损投放；"
        "③ 规则引擎生成可解释的经营建议；"
        "④ 人工二次确认后调用官方写接口执行，支持模拟执行、审计与回滚；"
        "⑤ 输出当日顾问交付件，便于内部留痕。",
    )
    add_para(
        doc,
        "边界说明：本系统仅调用拼多多开放平台官方接口，不使用商家后台（MMS）爬虫或浏览器自动化抓取；"
        "默认不自动无人值守改价改投，真实执行必须人工确认并受经营护栏约束。",
    )

    add_h(doc, "2 详细需求", 1)
    add_h(doc, "2.1 调用接口（API）一览表", 2)
    add_para(doc, "以下接口均通过拼多多开放平台网关调用，授权方式为 OAuth2.0（店铺授权）。")

    apis = [
        ["接口", "调用原因"],
        ["pdd.time.get", "连通性自检，验证应用凭证与网关可用"],
        ["OAuth 授权 / oauth/token", "店铺授权，获取与刷新 access_token"],
        ["pdd.order.list.get", "按成交时间同步近段订单，支撑日报、掉量分析、销量统计"],
        ["pdd.order.information.get", "按需查询单笔订单详情（核对异常订单）"],
        ["pdd.goods.list.get", "同步在售商品列表（名称、库存、价格等）"],
        ["pdd.goods.detail.get", "拉取商品详情，补充库存与规格信息"],
        ["pdd.goods.skus.get", "获取 SKU 列表，为改价执行准备 sku_id"],
        ["pdd.ad.api.report.daily.report.query", "同步推广日报（花费、成交、ROI、点击等）"],
        ["pdd.ad.api.plan.query.list", "同步推广计划，建立计划维度复盘"],
        ["pdd.ad.api.unit.query.list", "同步推广单元，缓存 unit_id 供出价建议与执行"],
        ["pdd.ad.api.advertiser.query.account.info", "查询广告主账号，部分推广写接口需要 advertiser_id"],
        ["pdd.goods.sku.price.update", "人工确认后更新 SKU 拼单价/单买价（改价）"],
        ["pdd.ad.api.unit.update.unit.bid", "人工确认后调整普通推广单元出价"],
        ["pdd.ad.api.unit.tr.update.optimization.bid", "人工确认后调整全站推广优化出价"],
        ["pdd.ad.api.plan.update.max.cost", "人工确认后调整计划日消耗上限（日预算）"],
    ]
    t = doc.add_table(rows=len(apis), cols=2)
    t.style = "Table Grid"
    fill_table(t, apis)
    doc.add_paragraph()
    add_para(
        doc,
        "说明：读接口用于数据同步与经营分析；写接口仅在「决策中心」经人工确认、护栏校验通过后调用。"
        "未开通对应权限包时，系统保持建议与模拟执行能力，不强制真实写入。",
    )

    add_h(doc, "2.2 业务流程图", 2)
    add_para(doc, "主流程（文字版流程图，与系统实现一致）：")
    flow = [
        "① 商家在开放平台创建应用并配置回调地址 → 在中台填写 client_id / client_secret；",
        "② 运营人员点击「授权新店铺」→ 跳转拼多多授权页 → 回调本系统 /oauth/callback 保存 token；",
        "③ 定时或手动「同步数据」：拉取商品、订单、推广日报、推广计划/单元；",
        "④ 导入或同步商品成本（CSV / 聚水潭），可选登记店铺月固定开销；",
        "⑤ 核算层计算单件毛利、保本投产 BE0、含固定摊销的真保本 BE*；",
        "⑥ 决策层生成：今日投产分档（先收/加投/先守/掉量/观察）+ 改价/改出价建议单；",
        "⑦ 运营在「今日作战」查看统一动作清单；需要 API 执行的进入「决策中心」；",
        "⑧ 人工确认 → 护栏校验（毛利底线、调价/出价幅度、日执行上限、演示店禁止）→ 模拟执行或真实执行；",
        "⑨ 执行结果写入审计表；异常可一键回滚；",
        "⑩ 导出当日顾问交付件（Markdown/JSON），用于内部验收与留痕。",
    ]
    for line in flow:
        add_para(doc, line, size=11, space_after=3)

    add_para(doc, "简图：")
    add_para(
        doc,
        "店铺授权 → 数据同步(商品/订单/推广) → 成本与保本核算 → 规则/投产建议 → "
        "人工确认 → 官方写接口执行 → 审计回滚 → 交付留痕",
        size=11,
    )

    add_h(doc, "2.3 功能列表", 2)
    feats = [
        ["名称", "功能摘要", "备注"],
        ["用户登录与权限", "本地账号登录；管理员可改凭证、同步、执行；首次强制改密", "B/S，本机部署"],
        ["店铺授权管理", "生成授权链接，OAuth 回调保存 token，支持多店", "回调：/oauth/callback"],
        ["数据同步", "同步商品、订单、推广日报、推广计划与单元", "可手动或计划任务"],
        ["概览看板", "成交、订单、客单价、花费、ROI、退款等指标与趋势", "只读分析"],
        ["商品管理", "展示库存、销量、可售天数，补货预警", "商品模块（审核重点）"],
        ["订单/日报", "按日查看成交与退款，导出 CSV", "订单模块（审核重点）"],
        ["推广复盘", "计划级花费/成交/ROI，搜索与场景对比", "依赖推广读权限"],
        ["成本与毛利", "SKU 成本导入/聚水潭同步，计算毛利与保本投产", "成本来自商家自有系统"],
        ["固定开销与真保本", "按店按月登记房租人工等，计算 BE*", "可选"],
        ["今日作战", "投产分档、统一今日动作、Agent 建议、日闭环", "建议默认不自动改线上"],
        ["决策中心", "生成改价/改出价建议；确认后模拟或真实执行；可回滚", "写接口人工闸门"],
        ["经营护栏", "最低毛利率、调价/出价幅度、每日执行上限、演示店隔离", "安全设计"],
        ["顾问交付", "导出当日建议与验收清单（JSON/MD/HTML）", "内部留痕"],
        ["系统设置", "应用凭证、回调地址、数据源、大模型（可选，仅解读）", "模型不参与计算与执行"],
    ]
    t = doc.add_table(rows=len(feats), cols=3)
    t.style = "Table Grid"
    fill_table(t, feats)
    doc.add_paragraph()

    add_h(doc, "附：软件架构与演示说明", 2)
    add_para(
        doc,
        "软件架构类型：B/S。商家在本地启动服务后，通过浏览器访问 http://127.0.0.1:8080 使用。",
    )
    add_para(
        doc,
        "演示视频建议覆盖：登录 → 商品列表 → 订单/日报 → 同步数据 → 今日作战建议 → "
        "决策中心确认（可演示模拟执行）。录屏需显示浏览器地址栏完整 URL。",
    )
    add_para(
        doc,
        "回调地址（创建填写）：http://127.0.0.1:8080/oauth/callback ；"
        "若平台要求公网地址，可配置同路径的 HTTPS 域名，并与中台设置中的 redirect_uri 保持一致。",
    )
    return doc


def main():
    out1 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "docs", "星澜多店运营中台_PRD_V1.0.docx")
    out2 = r"d:\星澜多店运营中台_PRD_V1.0.docx"
    os.makedirs(os.path.dirname(out1), exist_ok=True)
    doc = build()
    doc.save(out1)
    try:
        doc.save(out2)
    except OSError:
        out2 = None
    print(out1)
    if out2:
        print(out2)


if __name__ == "__main__":
    main()
