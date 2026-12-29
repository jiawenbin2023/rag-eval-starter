#!/usr/bin/env python3
"""开源 Starter 工具包全套自动化不变量单测（python3 -m unittest -v）。"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from context_compaction_demo import (
    AtomicTurnBlock,
    compact_history_hysteresis,
    offload_tool_output,
)
from cross_page_table_demo import merge_table_page
from rag_bucket_eval import evaluate_dataset


ROOT = Path(__file__).resolve().parent.parent


class TestStarterSuite(unittest.TestCase):
    def test_rag_bucket_eval_attribution(self) -> None:
        cases = [
            json.loads(line)
            for line in (ROOT / "sample_cases.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        report = evaluate_dataset(cases)
        self.assertEqual(report["summary"]["total"], 8)
        self.assertEqual(report["summary"]["passed"], 4)
        self.assertEqual(
            report["summary"]["layer_attribution"],
            {"解析层": 1, "检索重排层": 1, "生成层": 2},
        )
        by_id = {item["id"]: item for item in report["details"]}
        self.assertTrue(by_id["Q01"]["passed"])
        self.assertTrue(by_id["Q04"]["passed"])
        self.assertTrue(by_id["Q07"]["passed"])
        self.assertIn("解析层", by_id["Q03"]["root_cause"])
        self.assertIn("检索重排层", by_id["Q05"]["root_cause"])
        self.assertIn("10%", by_id["Q06"]["root_cause"])
        self.assertIn("该拒未拒", by_id["Q08"]["root_cause"])

    def test_cross_page_table_four_gates(self) -> None:
        p12 = [["料号", "名称", "未税单价", "起订量"], ["P-16", "标准滤芯", "320", "10"]]
        rec12, st12, _ = merge_table_page(p12, 12, "附表B 备件报价单")
        self.assertEqual(len(rec12), 1)
        self.assertIsNotNone(st12)

        # 正例：相邻页 + 显式续标 + 同标题 + 同列数
        rec13, st13, _ = merge_table_page(
            [["P-17", "精密滤芯", "480", "20"]], 13, "附表B 备件报价单（续）", st12
        )
        self.assertEqual(len(rec13), 1)
        self.assertEqual(rec13[0]["pages"], (12, 13))
        self.assertEqual(rec13[0]["fields"]["未税单价"], "480")

        # 反例 1：隔页
        rec_gap, _, msg_gap = merge_table_page(
            [["P-19", "高压阀", "990", "5"]], 15, "附表B 备件报价单（续）", st13
        )
        self.assertEqual(rec_gap, [])
        self.assertIn("页码不连续", msg_gap)

        # 反例 2：异名表
        rec_name, _, msg_name = merge_table_page(
            [["M-01", "巡检", "2026-07-01", "正常"]], 14, "附表C 巡检表（续）", st13
        )
        self.assertEqual(rec_name, [])
        self.assertIn("标题不同源", msg_name)

        # 反例 3：缺少续标
        rec_mark, _, msg_mark = merge_table_page(
            [["P-21", "阀门", "100", "2"]], 14, "附表B 备件报价单", st13
        )
        self.assertEqual(rec_mark, [])
        self.assertIn("缺少显式续表标记", msg_mark)

        # 反例 4：列数不齐
        rec_col, _, msg_col = merge_table_page(
            [["P-20", "密封圈", "80"]], 14, "附表B 备件报价单（续）", st13
        )
        self.assertEqual(rec_col, [])
        self.assertIn("列数不对齐", msg_col)

    def test_context_offload_and_hysteresis(self) -> None:
        store: dict[str, str] = {}
        raw = "告警联系人 13912345678 " + ("传感器日志明细_" * 30)
        brief = offload_tool_output(raw, store, limit_chars=120)
        self.assertIn("ref=artifact_001", brief)
        self.assertNotIn("13912345678", store["artifact_001"])
        self.assertIn("[PHONE_REDACTED]", store["artifact_001"])

        # 孤立 tool 回包必须直接抛异常拦截
        bad_block = AtomicTurnBlock(
            block_id="broken",
            messages=[{"role": "tool", "content": "orphan tool output"}],
        )
        with self.assertRaises(ValueError):
            compact_history_hysteresis([bad_block])

        # 正常滞回防抖动验证
        blocks = [
            AtomicTurnBlock("pin", [{"role": "system", "content": "锁死原始任务与红线"}], pinned=True),
            *[
                AtomicTurnBlock(
                    f"t{i}",
                    [
                        {"role": "assistant_tool_call", "content": f"call_tool({i})"},
                        {"role": "tool", "content": "很长的工具返回摘要内容_" * 12},
                    ],
                )
                for i in range(5)
            ],
        ]
        compacted, triggered = compact_history_hysteresis(blocks, high_watermark=300, low_watermark=160)
        self.assertTrue(triggered)
        self.assertEqual(compacted[0].block_id, "pin")
        self.assertEqual(compacted[-1].block_id, "t4")

        # 再次调用处于高低水位之间，不应重复抖动压缩
        _, triggered_again = compact_history_hysteresis(compacted, high_watermark=300, low_watermark=160)
        self.assertFalse(triggered_again)


if __name__ == "__main__":
    unittest.main()
