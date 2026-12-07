"""平台操作路径：把一条建议翻译成「去后台点哪里」。

为什么单独一个文件：建议单只写「目标 ROI 从 5.2 提到 7.2」没用，
要能让你照着点。不同动作在拼多多后台的位置完全不同，
这个映射是易变的（平台改版就得改），所以集中放一处。

注意：推广平台的域名是 yingxiao.pinduoduo.com（推广后台），
跟商家后台 mms.pinduoduo.com 不是一个站。
"""
from __future__ import annotations

# 推广后台 / 商家后台的入口
AD_CONSOLE = "https://yingxiao.pinduoduo.com/"
MALL_CONSOLE = "https://mms.pinduoduo.com/"

# action → (路径文案, 入口域名)
PATHS: dict[str, tuple[str, str]] = {
    "price_up": (
        "商家后台 → 商品管理 → 商品列表 → 找到该商品 → 编辑 → 修改拼单价/单买价 → 提交",
        MALL_CONSOLE,
    ),
    "price_down": (
        "商家后台 → 商品管理 → 商品列表 → 找到该商品 → 编辑 → 修改拼单价/单买价 → 提交",
        MALL_CONSOLE,
    ),
    "ad_roi_up": (
        "推广后台 → 商品推广 → 找到该商品 → 调整「目标投产比」→ 确认",
        AD_CONSOLE,
    ),
    "ad_roi_down": (
        "推广后台 → 商品推广 → 找到该商品 → 调整「目标投产比」→ 确认",
        AD_CONSOLE,
    ),
    "ad_budget": (
        "推广后台 → 商品推广 → 该商品所在方案 → 修改日预算",
        AD_CONSOLE,
    ),
    "ad_pause": (
        "推广后台 → 商品推广 → 该商品 → 暂停推广",
        AD_CONSOLE,
    ),
    "stock": (
        "商家后台 → 商品管理 → 库存管理 → 补充库存",
        MALL_CONSOLE,
    ),
    "other": ("请到对应后台手动处理", MALL_CONSOLE),
}

# 动作的中文名 + 方向，用于展示
ACTION_LABEL: dict[str, str] = {
    "price_up": "提价",
    "price_down": "降价",
    "ad_roi_up": "提高目标 ROI",
    "ad_roi_down": "降低目标 ROI",
    "ad_budget": "调整日预算",
    "ad_pause": "暂停推广",
    "stock": "补货",
    "other": "其他",
}


def platform_path(action: str) -> str:
    """返回这个动作在后台的操作路径。"""
    return PATHS.get(action, PATHS["other"])[0]


def console_url(action: str) -> str:
    """返回对应的后台入口地址。"""
    return PATHS.get(action, PATHS["other"])[1]


def label(action: str) -> str:
    return ACTION_LABEL.get(action, action)


def is_ad(action: str) -> bool:
    """是不是推广类动作（这类目前只能手动改）。"""
    return action.startswith("ad_")
