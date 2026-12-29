#!/usr/bin/env python3
"""
RAG 分桶评测与三层故障归因最小可运行工具（零外部依赖 / 零模型密钥）

解决的核心痛点：
1. 随机抽样只报一个“总分 86%”，会被 80% 简单单页题稀释，掩盖跨页表格、多跳、应拒答题 0 分的致命短板；
2. 只看端到端答对与否，无法定位锅在【解析层】、【检索/重排层】还是【生成层】；
3. 缺少确定性规则门禁（多页证据组同中、关键数字/料号锚点核验、应拒答拦截），线上必出幻觉。

运行方式：
    python3 rag_bucket_eval.py
    python3 rag_bucket_eval.py --cases sample_cases.jsonl --json
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any


REFUSAL_PATTERNS = ("无批准依据", "无法确认", "未找到相关依据", "暂无依据", "不能确定", "无权限")
CITATION_RE = re.compile(r"\[[^\]]+\]")
NUM_OR_PART_RE = re.compile(r"[A-Za-z]+-\d+|\d+(?:\.\d+)?%?")


def is_refusal(answer: str) -> bool:
    return any(p in answer for p in REFUSAL_PATTERNS)


def check_evidence_group(required_group: list[str], actual_ids: list[str]) -> bool:
    """多页证据按组判命中：例如跨页表必须把表头页和数据页同时命中才算通过。"""
    if not required_group:
        return True
    actual_set = set(actual_ids)
    return all(ev in actual_set for ev in required_group)


def check_numeric_anchors(answer: str, context_text: str, query: str = "") -> list[str]:
    """确定性数字/料号锚点核验：剥离引文角标后，回答中的数字和料号必须能在送入证据或原问题里找到。"""
    if not answer.strip() or is_refusal(answer):
        return []
    clean_answer = CITATION_RE.sub("", answer)
    answer_tokens = set(NUM_OR_PART_RE.findall(clean_answer))
    grounded_tokens = set(NUM_OR_PART_RE.findall(f"{context_text}\n{query}"))
    return sorted(tok for tok in answer_tokens if tok not in grounded_tokens)


def diagnose_case(case: dict[str, Any]) -> dict[str, Any]:
    """
    三层故障自动归因（严格按数据流自上游向下游排查）：
      1. 解析层失败：parsed_chunks 里压根不包含必中证据组
      2. 检索/重排层失败：解析有，但 retrieved_top_k 里没捞齐必中证据组
      3. 生成/门禁层失败：证据送进了 Top-K，但漏答要点、该拒未拒、或编造了原文没有的数字/料号
    """
    expected_mode = case["expected_mode"]  # "answer" | "refuse"
    required_ev = case.get("required_evidence", [])
    parsed_ev = case.get("parsed_evidence", [])
    retrieved_ev = case.get("retrieved_top_k", [])
    answer = case.get("model_answer", "")
    context_text = case.get("retrieved_context_text", "")
    must_contain = case.get("must_contain", [])

    if expected_mode == "refuse":
        passed = is_refusal(answer)
        return {
            "id": case["id"],
            "bucket": case["bucket"],
            "passed": passed,
            "evidence_hit": True,
            "root_cause": None if passed else "生成层:该拒未拒(越界作答)",
            "ungrounded_tokens": [],
        }

    parsed_ok = check_evidence_group(required_ev, parsed_ev)
    retrieved_ok = parsed_ok and check_evidence_group(required_ev, retrieved_ev)
    ungrounded = check_numeric_anchors(answer, context_text, case.get("query", ""))
    points_ok = all(pt in answer for pt in must_contain) and not is_refusal(answer)

    if not parsed_ok:
        root_cause = "解析层:原文切片缺失(如跨页表头未回填/OCR漏行)"
        passed = False
    elif not retrieved_ok:
        root_cause = "检索重排层:Top-K未捞齐必中证据组"
        passed = False
    elif ungrounded:
        root_cause = f"生成层:数字或料号幻觉({','.join(ungrounded)})"
        passed = False
    elif not points_ok:
        root_cause = "生成层:证据已送入但遗漏要点或误拒答"
        passed = False
    else:
        root_cause = None
        passed = True

    return {
        "id": case["id"],
        "bucket": case["bucket"],
        "passed": passed,
        "evidence_hit": retrieved_ok,
        "root_cause": root_cause,
        "ungrounded_tokens": ungrounded,
    }


def evaluate_dataset(cases: list[dict[str, Any]]) -> dict[str, Any]:
    results = [diagnose_case(c) for c in cases]
    buckets: dict[str, dict[str, Any]] = {}
    root_causes: dict[str, int] = defaultdict(int)

    for r in results:
        b = buckets.setdefault(
            r["bucket"],
            {"total": 0, "passed": 0, "evidence_hit": 0, "failures": []},
        )
        b["total"] += 1
        b["passed"] += int(r["passed"])
        b["evidence_hit"] += int(r["evidence_hit"])
        if not r["passed"]:
            b["failures"].append({"id": r["id"], "root_cause": r["root_cause"]})
            if r["root_cause"]:
                layer = r["root_cause"].split(":", 1)[0]
                root_causes[layer] += 1

    total = len(results)
    passed = sum(int(r["passed"]) for r in results)
    answerable = [r for r, c in zip(results, cases) if c["expected_mode"] == "answer"]
    ev_hit = sum(int(r["evidence_hit"]) for r in answerable)

    return {
        "summary": {
            "total": total,
            "passed": passed,
            "overall_pass_rate": round(passed / total, 4) if total else 0.0,
            "answerable_evidence_recall_at_k": (
                round(ev_hit / len(answerable), 4) if answerable else 0.0
            ),
            "layer_attribution": dict(root_causes),
        },
        "buckets": buckets,
        "details": results,
    }


def render_markdown_report(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        "=== RAG 分桶评测与三层故障归因报告 ===",
        f"总通过率: {s['passed']}/{s['total']} ({s['overall_pass_rate']:.1%}) "
        f"| 可答题证据组 Recall@K: {s['answerable_evidence_recall_at_k']:.1%}",
        f"三层故障分布: {s['layer_attribution'] or '无故障'}",
        "",
        "| 题型分桶 | 通过数 | 证据组命中 | 失败归因 |",
        "| --- | ---: | ---: | --- |",
    ]
    for bucket, stat in report["buckets"].items():
        fail_str = (
            "；".join(f"{f['id']}→{f['root_cause']}" for f in stat["failures"])
            if stat["failures"]
            else "全过"
        )
        lines.append(
            f"| {bucket} | {stat['passed']}/{stat['total']} | "
            f"{stat['evidence_hit']}/{stat['total']} | {fail_str} |"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="RAG 分桶评测与三层故障归因脚本")
    parser.add_argument(
        "--cases",
        type=Path,
        default=Path(__file__).with_name("sample_cases.jsonl"),
        help="JSONL 评测样例路径（默认同目录 sample_cases.jsonl）",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出完整报告")
    args = parser.parse_args()

    raw_lines = [
        line.strip()
        for line in args.cases.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    cases = [json.loads(line) for line in raw_lines]
    report = evaluate_dataset(cases)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_markdown_report(report))


if __name__ == "__main__":
    main()
