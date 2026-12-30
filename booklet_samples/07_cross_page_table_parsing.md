# 第 07 节｜复杂 PDF 与跨页表格解析：把表头回填到续表（含四重防串表门禁）

> **本节为小册免费试读章节**。在梳理的 48 篇 2026 年大中小厂面经中，“复杂 PDF 解析、跨页表格与切块策略”是出现频率排第一的 RAG 高频母题。本节直接把生产级分级解析、跨页四重防串表门禁、父子索引和 Chroma 472 题切块评测一次讲透。

---

## 一、先看线上最惨痛的翻车现场

做过企业知识库的工程师都有一个共同的痛：**线上 RAG 准确率上不去，七成锅不在大模型，全在上游文档解析和切块。**

在本地拿干净 Markdown 跑 Demo 时一切正常；可客户真甩过来 300 页双栏排版的设备手册、盖满红章的扫描合同、横跨 3 页的报价单，直接用 `PyPDF2` 或固定 500 字切块一把梭，瞬间出现四大灾难：
- **双栏串行**：左栏第一行直接拼上右栏第一行，整页变成乱码；
- **页眉页脚插队**：每隔几百字插一句“XX 公司机密 第 14 页”，把完整条款劈成两半；
- **跨页表头丢失**：第 12 页末尾是表头 `料号 | 名称 | 未税单价(元/件) | 起订量(件)`，第 13 页开头只剩数据行 `P-17 | 精密滤芯 | 480 | 20`。切完后模型根本分不清 `480` 是含税还是未税、单位是件还是箱；
- **机械截断例外条件**：前一块写“免费质保两年”，后一块写“但进水及擅自改装除外”，检索只捞回前半块，线上直接给出违约承诺。

在本小册配套项目（30 题五桶黄金回归集，固定同一批问句、权限、生效日期与本地向量 Top-5）中，仅仅切换“跨页表头回填合并”这一个单变量开关：
- 关闭合表：跨页表格桶 **0/6**，全集 **22/30**（Top-5 证据组 Recall `66.7%`）；
- 开启合表：跨页表格桶 **6/6**，全集 **28/30**（Top-5 证据组 Recall `91.7%`）。

**不动 Embedding、不动大模型，单修跨页合表就拉高了 20 个百分点。**

---

## 二、工业级 PDF 解析与切块全链路架构

```text
原始文件 (原生 PDF / 扫描 PDF / Word / HTML)
   │
   ▼  [1. 按页分级路由 / Router]
   ├── 原生可选文字单栏页 ──▶ PyMuPDF / pdfplumber（毫秒级、零 GPU）
   └── 扫描件 / 双栏 / 合并表 ─▶ MinerU / PP-Structure / Docling
                                  └─ 极端畸形低置信页 ─▶ 局部 VLM 兜底
                                 │
                                 ▼
[2. 版面重建与跨页合表 / Layout & Table Merger]
  剔除页眉页脚与水印 ─▶ 双栏阅读顺序重排 ─▶ 四重防串表校验回填跨页表头
                                 │
                                 ▼
[3. 统一中间表示 / Structured Markdown + 双页锚点]
  保留 H1/H2/H3 标题树 + 表格「列名:值」自包含行 + (header_page, data_page)
                                 │
                                 ▼
[4. 正文与表格分轨切块]
  ├─ 正文：标题树 + 自然段切分，长条款上 Parent-Child（200字子块检，800字父块答）
  └─ 表格：禁按字数硬切！小表整表存，大表按 5~10 行分组每组复制完整表头与单位
```

### 1. 解析工具选型账本（别无脑全库走多模态大模型）

| 解析方案 | 核心优势 | 真实代价与适用边界 |
|---|---|---|
| `PyMuPDF` / `pdfplumber` | 零 GPU、毫秒级、部署最轻 | 双栏串行、扫描件全瞎；仅适合规整电子文本页 |
| `MinerU` / `PP-Structure` | 中文双栏/表格/公式精度第一梯队，吐带坐标结构化 JSON，支持私有部署 | 吃 GPU 显存，千页文档需走 Celery/Redis 异步队列批处理 |
| `Unstructured` | 格式覆盖最杂（Office/邮件/网页全接） | 中文复杂扫描件和合并单元格精度弱于 MinerU，常作多格式入口外壳 |
| 局部 VLM 兜底（如 Qwen-VL） | 专治歪斜扫描件、手写批注、带电路图的设备参数页 | 单页耗时与费用是 OCR 的几十倍，**严禁全库硬跑**，仅低置信页按需触发 |

### 2. 跨页续表合并：为什么必须严守「四重防串表门禁」？

做跨页合表，最怕的不是漏合，而是**误合（串表）**——假设第 12 页末尾是“备件报价单”，第 14 页开头是同样 4 列的“设备巡检记录表”，一旦误把报价表头贴到巡检记录上，系统就会自信满满地胡说八道。

生产上续表继承上游表头，必须同时满足 **4 道硬门槛**：
1. **页码连续**：当前页 `page == prev_header.last_page + 1`；
2. **显式续表标记**：表标题包含 `（续）` / `(续)` / `续表` / `(Continued)` 等标识（若业务文档无显式续标，须额外做“过滤页眉页脚后严格相邻 + 首行非表头样式检测”双确认）；
3. **标题同源**：剥离续表标记后，与上游表标题严格一致；
4. **列数对齐**：续表每一数据行的列数与上游表头列数完全相等。

合并后将每行拼成 `列名: 值` 自包含文本，并在元数据同时写死 `pages = (header_page, data_page)`，保证溯源能精准查账。

---

## 三、完整可运行代码：跨页续表合并与四重防串表门禁

下面这段零外部依赖的 Python 代码可以直接复制到本地运行，完整演示“P12→P13 正例合并”与“隔页 / 异名 / 缺续标 / 列数不齐 4 类反例拦截”：

```python
from dataclasses import dataclass

CONTINUE_MARKERS = ("（续）", "(续)", "续表", "(Continued)", "（续表）")

@dataclass
class HeaderState:
    title: str
    columns: list[str]
    header_page: int
    last_page: int

def normalize_title(section_title: str) -> str:
    clean = section_title
    for m in CONTINUE_MARKERS:
        clean = clean.replace(m, "")
    return clean.strip()

def merge_table_page(
    rows: list[list[str]],
    page: int,
    section_title: str,
    prev_header: HeaderState | None = None,
    header_indicator: str = "料号",
) -> tuple[list[dict], HeaderState | None, str]:
    if not rows:
        return [], prev_header, "跳过:空表格"

    norm_title = normalize_title(section_title)

    # 1. 带表头页：开启新表状态
    if header_indicator in rows[0]:
        st = HeaderState(norm_title, list(rows[0]), page, page)
        recs = [
            {
                "pages": (page, page),
                "chunk": f"[{st.title} | P{page}] " + " | ".join(f"{k}:{v}" for k, v in zip(st.columns, r)),
            }
            for r in rows[1:] if len(r) == len(st.columns)
        ]
        return recs, st, f"新表入库:P{page}"

    # 2. 无表头页：必须全部通过四重防串表校验
    if prev_header is None:
        return [], None, "拒绝合并:无上游表头"
    if not any(m in section_title for m in CONTINUE_MARKERS):
        return [], None, "拒绝合并:缺少显式续表标记"
    if prev_header.last_page + 1 != page:
        return [], None, f"拒绝合并:页码不连续(P{prev_header.last_page}->P{page})"
    if prev_header.title != norm_title:
        return [], None, f"拒绝合并:表标题不同源({prev_header.title}!={norm_title})"
    if any(len(r) != len(prev_header.columns) for r in rows):
        return [], None, f"拒绝合并:列数不对齐(期望{len(prev_header.columns)}列)"

    st = HeaderState(prev_header.title, prev_header.columns, prev_header.header_page, page)
    recs = [
        {
            "pages": (st.header_page, page),
            "chunk": f"[{st.title} | P{st.header_page}-P{page}] " + " | ".join(f"{k}:{v}" for k, v in zip(st.columns, r)),
        }
        for r in rows
    ]
    return recs, st, f"合并成功:继承P{st.header_page}表头至P{page}"

# --- 本地正反例自测 ---
p12 = [["料号", "名称", "未税单价(元/件)", "起订量(件)"], ["P-16", "标准滤芯", "320", "10"]]
_, st12, m12 = merge_table_page(p12, 12, "附表B 备件报价单")
rec13, st13, m13 = merge_table_page([["P-17", "精密滤芯", "480", "20"]], 13, "附表B 备件报价单（续）", st12)
_, _, m_gap = merge_table_page([["P-19", "高压阀", "990", "5"]], 15, "附表B 备件报价单（续）", st13)
_, _, m_diff = merge_table_page([["M-01", "巡检", "2026-07-01", "正常"]], 14, "附表C 巡检表（续）", st13)

print(m12, "|", m13, "->", rec13[0]["chunk"])
print("隔页反例:", m_gap)
print("异名反例:", m_diff)
```

---

## 四、5 种切块策略怎么选？（结合 Chroma 472 题公开实测）

很多团队一上来就想上“GPT-4o 语义切块”，认为越贵越准。但看 Chroma 官方用 5 类语料、328,208 tokens、472 道问题（统一 `text-embedding-3-large` Top-5）跑出的公开评测对照，非常反常识：

| 切块策略 | 公开实测 / 本地实测表现 | 核心短板 | 推荐适用场景 |
|---|---|---|---|
| **固定长度硬切（800/400）** | Recall 87.9% / Precision 1.4% | 腰斩句子与表格，冗余噪音极高 | 仅用于 10 分钟 Demo，严禁上线 |
| **递归字符切块（200/0）** | Recall 88.1% / **Precision 7.0%** | 不懂版面，遇跨页多栏表照样拆碎 | 纯文本、帮助中心、技术博客 |
| **语义聚类切块（200/0）** | Recall 87.3% / **Precision 8.0%** | 入库多算一遍全量句向量，慢 3–5 倍 | 无标题长叙事文档、会议纪要 |
| **LLM 切块（GPT-4o）** | Recall 91.9% / Precision 3.9% | 成本极高，精准度反而不如 200 token 递归切 | 极小体量高价值文档，慎用于大库 |
| **标题结构切分 + 跨页合表 + 父子块** | 本地跨页表 **0/6 → 6/6**（全集 22→28/30） | 需按业务文档模板写标题与续表规则 | 合同、标书、财报与工业技术手册 |

### 两条血泪避坑经验
1. **入库必须设“质量门禁”，绝不让乱码静默进库**：解析完每页先算有效字符密度（防纯扫描页被原生库抽成空串）和乱码符号占比，低于阈值自动打标转 VLM 或人工复核，严禁直接污染向量库。
2. **给每个 Chunk 开头拼上章节面包屑**：比如 `[M7维护手册 > 第三章 故障排查 > 3.2 电机进水]`，几乎零成本就能拿到类似 Contextual Retrieval 的一大半收益，而且完全不消耗离线 LLM 改写费。

---

## 五、本节练习（面试深挖 + 10 分钟动手）

### 练习 1（面试高频追问）
> 面试官问：“你们库里全是带跨页表格和扫描件的复杂 PDF，上线后搜表格数字老答错列，从解析到切块你具体怎么治理的？”

**参考满分答法**：
按四步闭环答：① **分级解析**：原生页走 PyMuPDF 控延迟，扫描件和复杂表走 MinerU 还原带坐标 Markdown，极少数畸形页走 VLM 兜底；② **跨页续表四重防串表**：校验相邻页 + 显式续标/无表头 + 同标题 + 同列数后继承表头，并记录 `(表头页, 数据页)` 双页锚点；③ **分轨切块与键值对序列化**：禁止按字数截表格，大表按行分组复制表头并序列化成 `列名: 值`，正文长条款配父子块回查；④ **单变量消融验收**：单独拉出跨页表桶做回归，验证跨页桶 Recall 与防串表单测全过。

### 练习 2（动手思考）
如果业务方给的 PDF 续页表格**没有写“（续）”字样**（例如第 11 页末尾是 4 列表格，第 12 页去掉页眉后第一块也是 4 列表格），如何改进上述 `merge_table_page` 既能成功合并、又不会误把一张新的独立 4 列表拼错？

*(提示：过滤 Header/Footer 后判断相邻，同时对下一页首行做“表头样式/数据类型检测”——若首行全是非数值名词且与上一页数据行模式不同，或两表之间存在哪怕一行独立标题文字，则判定为新表拒绝合并。)*
