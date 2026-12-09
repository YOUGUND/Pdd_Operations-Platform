# 方法知识库

这里的 Markdown / TXT 是 RAG 的材料源。Agent 给今日投产建议时，会按当前分档检索相关段落。

## 当前文档（精编，非网页原文粘贴）

| 文件 | 内容 | 主要参考 |
| --- | --- | --- |
| 01 | 搜索+推荐流量结构 | 营销书院商品推广口径 |
| 02 | 目标投产比调控纪律 | 项目 Skill + 官方方向 |
| 03 | 周节奏与止损加投 | 项目运营纪律 |
| 04 | 稳定成本 vs 全店托管 | 产品合并公开报道 + 书院 |
| 05 | 测款测词与放量 | 公开测品流程共识 |
| 06 | 食品类目注意 | 项目类目约束 |
| 07 | 官方目标投产比 FAQ 精编 | [营销书院 1759](https://shuyuan.pinduoduo.com/courseDetail/1759) 等 |
| 08 | 托管×稳定成本组合计划 | 书院全店托管 + 公开组合打法 |
| 09 | 提投产稳流量清单 | 公开提投产实操共识 |
| 10 | 测款→放量标准计划 | 公开起链接/测品流程 |
| 11 | 拖价实操 | 阿虎讲运营《如何拖价》 |
| 12 | 切车玩法 | 阿虎讲运营《切车玩法》等 |
| 13 | 冷启动与托管三玩法 | 阿虎讲运营《冷启动》《托管三种玩法》 |
| 14 | 断流诊断急救 | 阿虎/老虎讲运营断流系列 |

优先信官方书院口径；大神文只作「可执行清单」精编入库（不整页粘贴），数字一律以本中台 BE0/BE\* 为准。

### 公开来源（可继续手工入库）

- https://www.woshipm.com/operate/5836816.html （拖价）
- https://www.woshipm.com/share/6407604.html （切车）
- https://www.woshipm.com/share/6484576.html （冷启动）
- https://www.woshipm.com/share/6234713.html （托管三玩法）
- https://www.woshipm.com/share/6276257.html （断流）
- https://www.woshipm.com/share/6245136.html （二阶段断流）


## 怎么加材料

1. 把推广方法文档（`.md` / `.txt`）放进本目录，或子目录。
2. 设置页点「重建知识库」，或命令行：

```bat
python tools/ingest_knowledge.py --dir knowledge
```

从网页入库（请自行确认版权与可用性）：

```bat
python tools/ingest_knowledge.py --url "https://example.com/pdd-ads-guide"
```

检索冒烟：

```bat
python tools/ingest_knowledge.py --query "搜索场景 先收 加投"
```

## 写作建议

- 一篇一个主题；用 `#` / `##` 标题，便于按段切块。
- 写可执行纪律，少写空泛口号；数字案例要写清前提。
- 不要把店铺密钥、客户数据写进知识库。
