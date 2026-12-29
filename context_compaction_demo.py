#!/usr/bin/env python3
"""
Agent 上下文双水位滞回压缩 + 长工具回包脱敏卸载最小可运行示例（零外部依赖）

演示生产级 Agent 长对话治理的三条硬约束：
1. 长工具回包（超过 limit 字符）先 PII 脱敏再落盘到外部存储，窗口只保留极短摘要 + artifact 引用 ID；
2. 双水位滞回压缩（高水位触发、一口气压到低水位以下），保护 Prefix Cache 避免每轮抖动重压；
3. assistant(tool_calls) 与对应的 tool 回包绑定为不可拆分的原子块，绝不拆散导致 API 400 报错。

运行方式：
    python3 context_compaction_demo.py
"""

from __future__ import annotations

import re
from dataclasses import dataclass


PHONE_RE = re.compile(r"1[3-9]\d{9}")


def redact_pii(text: str) -> str:
    return PHONE_RE.sub("[PHONE_REDACTED]", text)


def estimate_tokens(text: str) -> int:
    """教学用确定性近似 Token 计量（生产环境请替换为 tiktoken）。"""
    return max(1, len(text) // 2)


def offload_tool_output(
    raw_output: str,
    artifact_store: dict[str, str],
    limit_chars: int = 200,
) -> str:
    """超长工具回包先脱敏落盘，窗口内只留短预览与可回查指针。"""
    sanitized = redact_pii(raw_output)
    if len(sanitized) <= limit_chars:
        return sanitized
    artifact_id = f"artifact_{len(artifact_store) + 1:03d}"
    artifact_store[artifact_id] = sanitized
    preview = sanitized[:60].replace("\n", " ")
    return f"{preview}... [offloaded ref={artifact_id}, chars={len(sanitized)}]"


@dataclass
class AtomicTurnBlock:
    """一个不可拆分的对话原子块（如 system/task，或一组 assistant tool_call + 全部 tool 回包）。"""

    block_id: str
    messages: list[dict[str, str]]
    pinned: bool = False

    def validate(self) -> None:
        roles = [m["role"] for m in self.messages]
        has_tool_call = any(m.get("role") == "assistant_tool_call" for m in self.messages)
        has_tool_result = any(m.get("role") == "tool" for m in self.messages)
        if has_tool_call != has_tool_result:
            raise ValueError(f"非法原子块 {self.block_id}: tool_call 与 tool 回包不成对 ({roles})")

    @property
    def tokens(self) -> int:
        return sum(estimate_tokens(m["content"]) for m in self.messages)


def compact_history_hysteresis(
    blocks: list[AtomicTurnBlock],
    high_watermark: int = 350,
    low_watermark: int = 180,
) -> tuple[list[AtomicTurnBlock], bool]:
    """
    双水位滞回压缩：
    - 仅当总 Token >= high_watermark 时触发；
    - 永远锁死 pinned 保护区（如 System Prompt + 原始任务）与最后一个活动原子块；
    - 弹出最旧的中间原子块并汇总为结构化状态摘要，直到总 Token <= low_watermark。
    """
    for blk in blocks:
        blk.validate()

    total = sum(b.tokens for b in blocks)
    if total < high_watermark:
        return blocks, False

    pinned = [b for b in blocks if b.pinned]
    dynamic = [b for b in blocks if not b.pinned]
    if len(dynamic) <= 1:
        return blocks, False

    latest = dynamic[-1]
    middle = dynamic[:-1]
    archived_ids: list[str] = []

    kept_middle: list[AtomicTurnBlock] = []
    # 从最新往最旧保留，为摘要块预留约 55 Token，确保压缩后严格回落到低水位以下
    fixed_tokens = sum(b.tokens for b in pinned) + latest.tokens + 55
    running = fixed_tokens
    for blk in reversed(middle):
        if running + blk.tokens <= low_watermark:
            kept_middle.insert(0, blk)
            running += blk.tokens
        else:
            archived_ids.append(blk.block_id)

    archived_ids.reverse()
    if not archived_ids:
        return blocks, False

    summary_block = AtomicTurnBlock(
        block_id="summary_state",
        messages=[
            {
                "role": "system_summary",
                "content": (
                    f"[结构化状态摘要] 已归档原子块={archived_ids}；"
                    "保留约束=原始任务与禁止条件锁定在 pinned 块，完整工具原文可按 artifact ref 回查。"
                ),
            }
        ],
        pinned=False,
    )
    return pinned + [summary_block] + kept_middle + [latest], True


def run_demo() -> None:
    store: dict[str, str] = {}
    raw_log = (
        "联系人张三 13800138000 反馈 M7 泵告警；"
        + "详细传感器采样日志_温度85C_压力正常_" * 20
    )
    compact_tool_text = offload_tool_output(raw_log, store, limit_chars=200)
    print("=== 1. 长回包脱敏卸载演示 ===")
    print("原始长度:", len(raw_log), "字符 -> 窗口保留:", compact_tool_text)
    print("落盘是否已脱敏手机号:", "13800138000" not in store["artifact_001"])

    blocks = [
        AtomicTurnBlock(
            block_id="pin_task",
            messages=[{"role": "system", "content": "禁止编造报价；当前任务：核查 M7 泵 P-17 替代方案与库存。"}],
            pinned=True,
        ),
        *[
            AtomicTurnBlock(
                block_id=f"turn_{i}",
                messages=[
                    {"role": "assistant_tool_call", "content": f"call search_manual(step={i})"},
                    {"role": "tool", "content": f"第 {i} 轮巡检结果：" + ("设备参数校验正常；" * 10)},
                ],
            )
            for i in range(1, 6)
        ],
    ]

    before_tok = sum(b.tokens for b in blocks)
    compacted, triggered = compact_history_hysteresis(blocks, high_watermark=300, low_watermark=180)
    after_tok = sum(b.tokens for b in compacted)

    print("\n=== 2. 双水位滞回压缩演示 ===")
    print(f"压缩前 Token={before_tok} (高水位=300) -> 触发压缩={triggered} -> 压缩后 Token={after_tok} (低水位=180)")
    print("压缩后保留块 ID:", [b.block_id for b in compacted])

    # 再追加 1 轮小对话，验证不会在高低水位之间反复抖动重压
    compacted.append(
        AtomicTurnBlock(
            block_id="turn_6",
            messages=[
                {"role": "assistant_tool_call", "content": "call check_stock(P-18)"},
                {"role": "tool", "content": "P-18 库存充足，需配 S2 密封件。"},
            ],
        )
    )
    _, triggered_again = compact_history_hysteresis(compacted, high_watermark=300, low_watermark=180)
    print(f"追加 1 轮后 Token={sum(b.tokens for b in compacted)} -> 是否抖动重压={triggered_again} (期望 False)")


if __name__ == "__main__":
    run_demo()
