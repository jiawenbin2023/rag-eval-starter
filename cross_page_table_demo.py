#!/usr/bin/env python3
"""
跨页续表合并与「四重防串表门禁」最小可运行示例（零外部依赖）

演示生产级 PDF 表格入库的两个核心原则：
1. 正例合并：同文档、相邻页(prev_page + 1 == page)、显式续表标记、去续标后标题一致且列数对齐，
   才允许继承旧表头，并保留 (表头页, 数据页) 双页锚点与「列名:值」自包含切片。
2. 反例防呆：隔页出现(P12→P14)、标题不同源或列数不齐，强制拒绝继承旧表头，防止串表输出假价格。

运行方式：
    python3 cross_page_table_demo.py
"""

from __future__ import annotations

from dataclasses import dataclass


CONTINUE_MARKERS = ("（续）", "(续)", "续表", "(Continued)", "（续表）")


@dataclass
class HeaderState:
    title: str
    columns: list[str]
    header_page: int
    last_page: int


def has_continue_marker(section_title: str) -> bool:
    return any(marker in section_title for marker in CONTINUE_MARKERS)


def normalize_table_title(section_title: str) -> str:
    clean = section_title
    for marker in CONTINUE_MARKERS:
        clean = clean.replace(marker, "")
    return clean.strip()


def merge_table_page(
    rows: list[list[str]],
    page: int,
    section_title: str,
    prev_header: HeaderState | None = None,
    header_indicator: str = "料号",
) -> tuple[list[dict], HeaderState | None, str]:
    """
    返回: (结构化行记录列表, 更新后的 HeaderState, 处理结论说明)
    """
    if not rows:
        return [], prev_header, "跳过:空表格"

    norm_title = normalize_table_title(section_title)

    # 情况 1：当前页自带完整表头，开启新表上下文
    if header_indicator in rows[0]:
        state = HeaderState(
            title=norm_title,
            columns=list(rows[0]),
            header_page=page,
            last_page=page,
        )
        body = rows[1:]
        records = _bind_rows(body, state, page)
        return records, state, f"新表入库:表头页P{page},生成{len(records)}条记录"

    # 情况 2：无表头页，必须通过「四重防串表校验」才能继承上一页表头
    if prev_header is None:
        return [], None, "拒绝合并:无上游表头状态"
    if not has_continue_marker(section_title):
        return [], None, "拒绝合并:缺少显式续表标记"
    if prev_header.last_page + 1 != page:
        return [], None, f"拒绝合并:页码不连续(P{prev_header.last_page}→P{page})"
    if prev_header.title != norm_title:
        return [], None, f"拒绝合并:表标题不同源({prev_header.title}≠{norm_title})"

    valid_rows = [r for r in rows if len(r) == len(prev_header.columns)]
    if len(valid_rows) != len(rows):
        return [], None, f"拒绝合并:列数不对齐(期望{len(prev_header.columns)}列)"

    updated_state = HeaderState(
        title=prev_header.title,
        columns=prev_header.columns,
        header_page=prev_header.header_page,
        last_page=page,
    )
    records = _bind_rows(valid_rows, updated_state, page)
    return (
        records,
        updated_state,
        f"跨页续表合并成功:继承P{updated_state.header_page}表头至P{page},保留双页锚点({updated_state.header_page},{page})",
    )


def _bind_rows(rows: list[list[str]], state: HeaderState, data_page: int) -> list[dict]:
    records = []
    for row in rows:
        if len(row) != len(state.columns):
            continue
        kv = dict(zip(state.columns, row))
        kv_text = " | ".join(f"{k}: {v}" for k, v in kv.items())
        records.append(
            {
                "table_title": state.title,
                "pages": (state.header_page, data_page),
                "fields": kv,
                "chunk_text": f"[{state.title} | P{state.header_page}-P{data_page}] {kv_text}",
            }
        )
    return records


def run_demo() -> None:
    print("=== 跨页续表合并与四重防串表门禁演示 ===\n")

    # 1. 第 12 页：表头 + 首行数据
    p12_rows = [
        ["料号", "名称", "未税单价(元/件)", "起订量(件)"],
        ["P-16", "标准滤芯", "320", "10"],
    ]
    rec12, state, msg12 = merge_table_page(p12_rows, page=12, section_title="附表B 备件报价单")
    print(f"[P12] {msg12}")
    for r in rec12:
        print("   ", r["chunk_text"])

    # 2. 正例：第 13 页同标题续表，成功继承 P12 表头并保留 (12, 13) 双页码
    p13_rows = [["P-17", "精密滤芯", "480", "20"]]
    rec13, state13, msg13 = merge_table_page(
        p13_rows, page=13, section_title="附表B 备件报价单（续）", prev_header=state
    )
    print(f"[P13 正例] {msg13}")
    for r in rec13:
        print("   ", r["chunk_text"])

    # 3. 反例 A：隔页（P13→P15），强制拒绝继承
    _, _, msg_gap = merge_table_page(
        [["P-19", "高压阀", "990", "5"]],
        page=15,
        section_title="附表B 备件报价单（续）",
        prev_header=state13,
    )
    print(f"[P15 反例-隔页] {msg_gap}")

    # 4. 反例 B：异名续表，强制拒绝继承
    _, _, msg_title = merge_table_page(
        [["M-01", "巡检记录", "2026-07-01", "正常"]],
        page=14,
        section_title="附表C 巡检记录表（续）",
        prev_header=state13,
    )
    print(f"[P14 反例-异名] {msg_title}")

    # 5. 反例 C：列数不齐，强制拒绝继承
    _, _, msg_col = merge_table_page(
        [["P-20", "密封圈", "80"]],
        page=14,
        section_title="附表B 备件报价单（续）",
        prev_header=state13,
    )
    print(f"[P14 反例-列数不齐] {msg_col}")


if __name__ == "__main__":
    run_demo()
