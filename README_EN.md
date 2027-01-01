# rag-eval-starter — Production RAG Eval, Cross-Page Table & Agent Context Guardrails

[English](./README_EN.md) | [中文](./README.md)

> Zero external dependencies, zero API keys required. Pure Python standard library + automated invariant unit tests covering the **3 highest-impact production guardrails** in enterprise RAG & AI Agent systems:
> 1. **Bucketed RAG Evaluation & 3-Layer Root-Cause Attribution** (Parsing vs. Retrieval/Rerank vs. Generation + deterministic numeric anchor verification)
> 2. **4-Gate Cross-Page PDF Table Merger** (prevents broken table headers AND prevents false table merges across non-adjacent or mismatched tables)
> 3. **Agent Context Governance** (PII-redacted offloading for large tool payloads + dual-watermark hysteresis compaction + atomic `tool_call`/`tool` pair protection)

---

## 30-Second Local Verification

Requires **Python 3.10+** (no `pip install`, no API keys).

```bash
# 1. Run bucketed RAG eval & 3-layer attribution (supports --json for CI)
python3 rag_bucket_eval.py

# 2. Run 4-gate cross-page table continuation demo (positive + 4 rejection cases)
python3 cross_page_table_demo.py

# 3. Run PII-redacted offloading + dual-watermark hysteresis compaction demo
python3 context_compaction_demo.py

# 4. Run full automated invariant unit test suite
python3 -m unittest discover -s tests -v
```

### Sample Output (`rag_bucket_eval.py`)

```text
=== RAG 分桶评测与三层故障归因报告 ===
总通过率: 4/8 (50.0%) | 可答题证据组 Recall@K: 66.7%
三层故障分布: {'解析层': 1, '检索重排层': 1, '生成层': 2}
```

*(Note: Built-in JSONL sample cases are bilingual/Chinese synthetic equipment & contract scenarios; replace `--cases /path/to/your_cases.jsonl` with your own English or multilingual evaluation dataset using the exact same JSONL schema.)*

---

## Repository Structure (MIT Licensed)

| File | What It Demonstrates |
| --- | --- |
| `rag_bucket_eval.py` | 4-bucket evaluation engine: multi-page evidence-group matching, 3-layer root-cause attribution (Parsing / Retrieval / Generation), citation-stripped numeric & part-ID hallucination detection, and abstention enforcement |
| `sample_cases.jsonl` | 8-case synthetic golden benchmark across 4 buckets (single-page facts, cross-page tables, cross-document multi-hop, forbidden/must-abstain) |
| `cross_page_table_demo.py` | 4-gate continuation check (adjacent page, explicit continuation marker, normalized title match, column-count match) preserving dual-page anchors `(header_page, data_page)` |
| `context_compaction_demo.py` | PII-redacted offloading of oversized tool payloads + dual-watermark hysteresis compaction (prevents Prefix Cache thrashing) + orphan tool-message validation |
| `tests/test_starter_suite.py` | Automated `unittest` suite verifying all core invariants across all 3 guardrails |
| `rag_eval_checklist.md` | 12-point pre-production RAG evaluation & auditing checklist |

---

## Verified Full-Pipeline Benchmarks (Reference Systems)

These minimal guardrails are extracted from two larger local production reference systems:

1. **Industrial Equipment Manual & B2B Contract RAG (30-question 5-bucket regression, fixed ACL/effective-date/Top-5)**
   - Dense Vector Baseline: `22/30` (Evidence Recall@5 `66.7%`, Cross-Page Tables `0/6`)
   - `+` 4-Gate Cross-Page Table Merging: `28/30` (Evidence Recall@5 `91.7%`, **Cross-Page Tables `0/6 → 6/6`**)
   - `+` Hybrid Search (BM25 + RRF) & Rerank: `28/30` (re-ordered 18 queries; bottleneck shifted to directed cross-doc dependencies)
   - `+` Directed Knowledge Graph (with `PROHIBITS` edges & human review ledger): `30/30` (Evidence Recall@5 `100%`, **Multi-Hop Substitution `4/6 → 6/6`**, Must-Abstain `10/10`)
2. **Multi-Turn Agent Context Governance (10-turn tool-heavy replay, 11 LLM calls measured with `tiktoken o200k_base`)**
   - Full-History Baseline: `299,277` cumulative input tokens (peak `34,367`)
   - Dual-Watermark Compaction + Offloading: **`19,800` cumulative input tokens (`-93.38%`)**, peak `2,670`, only 1 compaction triggered, identical final answer.

---

## About the Author

**Jarvin** — Senior AI Application Engineer based in Beijing specializing in production RAG, document parsing & citation auditing, lightweight knowledge graphs, and cost-controlled AI agent workflows (Python / FastAPI). Open to tightly scoped RAG evaluation pilots, production retrieval fixes, and backend AI engineering collaborations.
