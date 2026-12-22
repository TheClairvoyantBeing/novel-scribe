# Evaluation: Offline Terminology & Entity Consistency Benchmark

This document describes the reproducible, offline evaluation included in
[`tests/test_terminology_consistency.py`](../tests/test_terminology_consistency.py).

## Purpose

Earlier versions of `novel-scribe` claimed terminology consistency improvements
without a reproducible benchmark fixture. This offline benchmark provides a
deterministic regression test for:

1. **Glossary-guided retrieval**: Verifies that `NovelRewriter.search_keywords_local`
   detects both canonical entity names and drifted spelling variants across chapters.
2. **Consistency delta**: Measures canonical mention ratio
   `canonical_mentions / (canonical_mentions + variant_mentions)` on a 3-chapter
   synthetic corpus containing drifted translations.

## Synthetic Fixture

| Canonical Entity | Drifted Variants |
|---|---|
| `Lin Dong` | `Lin-Dong`, `Lindong`, `Lin Tung` |
| `Qing Tan` | `Qing-Tan`, `Ching Tan` |
| `Elder Zhou` | `Master Chou`, `Elder Chou` |

## Results

| Mode | Canonical Mentions | Total Mentions | Consistency Ratio |
|---|---:|---:|---:|
| Unguided baseline (raw chapters) | 3 | 10 | **0.30 (30%)** |
| Glossary-guided (deterministic stand-in) | 10 | 10 | **1.00 (100%)** |

> **Scope note:** This offline test validates glossary retrieval and scoring logic
> deterministically without calling live NVIDIA NIM APIs. It is a structural
> regression check, not a claim about zero-shot LLM rewrite accuracy on arbitrary
> unseen novels.

## Running

```bash
python -m unittest tests/test_terminology_consistency.py -v
```
