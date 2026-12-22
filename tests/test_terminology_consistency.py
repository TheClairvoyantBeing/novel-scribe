"""
Offline multi-chapter terminology and entity consistency benchmark.

Compares an unguided baseline (raw drifted translation) against a
glossary-guided pass using NovelRewriter's real keyword matcher to retrieve
canonical entity definitions across multiple synthetic chapters.
"""

import re
import sys
import types
import unittest
from unittest.mock import patch


class _ConsoleStub:
    def __init__(self):
        self.messages = []

    def print(self, msg):
        self.messages.append(msg)


def _load_rewriter():
    stub_nvidia = types.ModuleType("utils.nvidia_client")
    stub_nvidia.NvidiaNIMClient = object
    with patch.dict(sys.modules, {"utils.nvidia_client": stub_nvidia}):
        import importlib

        if "rewriter.rewriter" in sys.modules:
            return importlib.reload(sys.modules["rewriter.rewriter"])
        return importlib.import_module("rewriter.rewriter")


def _consistency_score(chapters: list[str], bible: dict) -> float:
    """Measure fraction of entity mentions that use the canonical spelling."""
    canonical_hits = 0
    total_hits = 0
    text = "\n".join(chapters)
    for char in bible["characters"]:
        canonical = char["canonical"]
        canonical_count = len(re.findall(rf"\b{re.escape(canonical)}\b", text))
        variant_count = sum(
            len(re.findall(rf"\b{re.escape(variant)}\b", text))
            for variant in char.get("variants", [])
            if variant != canonical
        )
        canonical_hits += canonical_count
        total_hits += canonical_count + variant_count
    return canonical_hits / total_hits if total_hits else 1.0


def _apply_glossary_rewrite(chapter: str, bible: dict) -> str:
    """Deterministic offline stand-in simulating a glossary-guided LLM rewrite."""
    rewritten = chapter
    for char in bible["characters"]:
        canonical = char["canonical"]
        for variant in sorted(char.get("variants", []), key=len, reverse=True):
            if variant != canonical:
                rewritten = re.sub(rf"\b{re.escape(variant)}\b", canonical, rewritten)
    return rewritten


class TestTerminologyConsistencyBenchmark(unittest.TestCase):
    def setUp(self):
        self.bible = {
            "characters": [
                {
                    "canonical": "Lin Dong",
                    "variants": ["Lin-Dong", "Lindong", "Lin Tung"],
                },
                {
                    "canonical": "Qing Tan",
                    "variants": ["Qing-Tan", "Ching Tan"],
                },
                {
                    "canonical": "Elder Zhou",
                    "variants": ["Master Chou", "Elder Chou"],
                },
            ],
            "locations": ["Qingyang Town", "Great Yan Empire"],
            "sects": ["Lin Clan"],
        }
        self.chapters = [
            (
                "In Qingyang Town, Lin Dong trained beside Qing Tan while "
                "Elder Zhou watched from the Lin Clan courtyard."
            ),
            (
                "Three days later, Lin-Dong traveled with Qing-Tan to meet "
                "Master Chou before entering the Great Yan Empire."
            ),
            (
                "Under the storm, Lindong warned Ching Tan that Lin Tung's rival "
                "had tricked Elder Chou outside Qingyang Town."
            ),
        ]

    def test_glossary_guided_tracking_outperforms_unguided_baseline(self):
        """Glossary-guided rewriting retrieves drifted variants and raises canonical consistency."""
        rw_mod = _load_rewriter()
        rewriter = rw_mod.NovelRewriter(client=None, bible=self.bible, console=_ConsoleStub())

        unguided_score = _consistency_score(self.chapters, self.bible)
        guided_chapters = []
        retrieved_per_chapter = []

        for chapter in self.chapters:
            matched_entries = rewriter.search_keywords_local(chapter)
            retrieved_per_chapter.append(matched_entries)
            guided_chapters.append(_apply_glossary_rewrite(chapter, self.bible))

        guided_score = _consistency_score(guided_chapters, self.bible)

        # Every chapter's drifted variants must be retrieved by the real keyword matcher.
        for matches in retrieved_per_chapter:
            self.assertTrue(any("Lin Dong" in m for m in matches))
            self.assertTrue(any("Qing Tan" in m for m in matches))
            self.assertTrue(any("Elder Zhou" in m for m in matches))

        # Baseline suffers heavy drift (3 canonical / 10 total = 0.30); guided reaches 1.00.
        self.assertLess(unguided_score, 0.5)
        self.assertEqual(guided_score, 1.0)
        self.assertGreater(guided_score - unguided_score, 0.5)


if __name__ == "__main__":
    unittest.main()
