"""
Novel-Scribe Core Pipeline & Entity Standardization Test Suite.
Validates chunking, progress checkpoints, real clusterer/parser/merger/rewriter
modules (with mocked external clients/heavy dependencies), and sensitivity logic.
"""

import importlib
import os
import re
import sys
import tempfile
import types
import unittest
import zipfile
from unittest.mock import patch


def _import_with_stubs(module_name: str, stubs: dict):
    """Import or reload a module while temporarily injecting lightweight stubs."""
    with patch.dict(sys.modules, stubs):
        if module_name in sys.modules:
            return importlib.reload(sys.modules[module_name])
        return importlib.import_module(module_name)


class _ConsoleStub:
    def __init__(self):
        self.messages = []

    def print(self, msg):
        self.messages.append(msg)


class TestNovelScribePipeline(unittest.TestCase):
    def setUp(self):
        self.sample_story = (
            "In the Great Yan Empire, Lin Dong discovered a mysterious stone talisman. "
            "The talisman radiated soft light, refining his martial arts skills. "
            "Lin-Dong practiced diligently every morning in Qingyang Town. "
            "Master Lin Dong defeated his rival in the martial contest."
        )

    def test_chunking_with_overlap(self):
        """Chunker must split text into overlapping windows without dropping words."""
        from chunker.chunker import chunk_text

        chunks = chunk_text(self.sample_story, chapter_num=1, chunk_size=10, overlap=3)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(chunks[0]["chapter_num"], 1)
        self.assertEqual(chunks[0]["chunk_index"], 0)
        self.assertEqual(chunks[0]["status"], "pending")
        self.assertGreater(chunks[0]["token_count"], 0)

        c0_words = chunks[0]["content"].split()
        c1_words = chunks[1]["content"].split()
        self.assertEqual(c0_words[-3:], c1_words[:3])

    def test_progress_persistence_and_checkpoint_resume(self):
        """Pipeline must persist stage states and resume accurately from disk."""
        from chunker.chunker import load_progress, save_progress

        with tempfile.TemporaryDirectory() as tmpdir:
            progress_path = os.path.join(tmpdir, "progress.json")
            p1 = load_progress(progress_path)
            self.assertEqual(p1["master_status"], "initialized")
            self.assertEqual(p1["chunks"], [])

            p1["master_status"] = "chunking_done"
            p1["chunks"] = [{"id": 1, "status": "done"}]
            save_progress(p1, progress_path)

            p2 = load_progress(progress_path)
            self.assertEqual(p2["master_status"], "chunking_done")
            self.assertEqual(len(p2["chunks"]), 1)
            self.assertEqual(p2["chunks"][0]["status"], "done")

    def test_bible_clusterer_module(self):
        """Real BibleClusterer clusters similar embeddings and consolidates fields."""
        stub_nvidia = types.ModuleType("utils.nvidia_client")
        stub_nvidia.NvidiaNIMClient = object

        stub_np = types.ModuleType("numpy")
        stub_np.array = lambda x: x

        class _FakeClustering:
            def __init__(self, n_clusters=None, distance_threshold=0.15, metric="cosine", linkage="average"):
                self.distance_threshold = distance_threshold

            def fit_predict(self, embeddings):
                return [0 if vec[0] > 0.5 else 1 for vec in embeddings]

        stub_sklearn = types.ModuleType("sklearn")
        stub_cluster = types.ModuleType("sklearn.cluster")
        stub_cluster.AgglomerativeClustering = _FakeClustering
        stub_metrics = types.ModuleType("sklearn.metrics")
        stub_pairwise = types.ModuleType("sklearn.metrics.pairwise")
        stub_pairwise.cosine_similarity = lambda a, b=None: a

        clusterer_mod = _import_with_stubs(
            "bible.clusterer",
            {
                "utils.nvidia_client": stub_nvidia,
                "numpy": stub_np,
                "sklearn": stub_sklearn,
                "sklearn.cluster": stub_cluster,
                "sklearn.metrics": stub_metrics,
                "sklearn.metrics.pairwise": stub_pairwise,
            },
        )

        class _EmbedClient:
            def get_embeddings(self, names):
                return [[1.0, 0.0] if "lin" in n.lower() else [0.0, 1.0] for n in names]

        clusterer = clusterer_mod.BibleClusterer(_EmbedClient())
        self.assertEqual(clusterer.cluster_names([]), {})

        raw = [
            {
                "characters": [{"name": "Lin Dong", "variants": ["Lin-Dong", "Elder Zhou"]}],
                "locations": ["Qingyang Town"],
                "ranks": ["Earth Yuan"],
                "sects": ["Lin Clan"],
            }
        ]
        bible = clusterer.consolidate_bible(raw)
        canonicals = {c["canonical"] for c in bible["characters"]}
        self.assertEqual(canonicals, {"Lin Dong", "Elder Zhou"})
        self.assertEqual(bible["locations"], ["Qingyang Town"])
        self.assertEqual(bible["ranks"], ["Earth Yuan"])
        self.assertEqual(bible["sects"], ["Lin Clan"])

    def test_epub_parser_zipfile_fallback(self):
        """Real extract_epub_chapters falls back to zipfile when ebooklib fails."""
        stub_ebooklib = types.ModuleType("ebooklib")
        stub_ebooklib.ITEM_DOCUMENT = 9
        stub_epub = types.ModuleType("ebooklib.epub")

        def _fail_read(_path):
            raise RuntimeError("malformed epub")

        stub_epub.read_epub = _fail_read
        stub_ebooklib.epub = stub_epub

        stub_bs4 = types.ModuleType("bs4")

        class _MiniSoup:
            def __init__(self, content, _parser):
                self._text = re.sub(r"<[^>]+>", " ", content.decode("utf-8"))

            def __call__(self, _tags):
                return []

            def get_text(self):
                return self._text

        stub_bs4.BeautifulSoup = _MiniSoup

        epub_mod = _import_with_stubs(
            "parser.epub_parser",
            {"ebooklib": stub_ebooklib, "ebooklib.epub": stub_epub, "bs4": stub_bs4},
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            epub_path = os.path.join(tmpdir, "sample.epub")
            out_dir = os.path.join(tmpdir, "raw")
            body = "<html><body><p>" + ("Lin Dong trained steadily. " * 10) + "</p></body></html>"
            with zipfile.ZipFile(epub_path, "w") as zf:
                zf.writestr("OEBPS/toc.xhtml", "<html><body>nav</body></html>")
                zf.writestr("OEBPS/ch01.xhtml", body)
            count = epub_mod.extract_epub_chapters(epub_path, out_dir)
            self.assertEqual(count, 1)
            self.assertTrue(os.path.exists(os.path.join(out_dir, "chapter_0001.txt")))

    def test_pdf_parser_module(self):
        """Real extract_pdf_chapters splits text on Chapter headers and writes preface."""
        class _FakePage:
            def __init__(self, text):
                self._text = text

            def get_text(self):
                return self._text

        stub_fitz = types.ModuleType("fitz")
        preface = "A" * 120
        ch1 = "Opening scene in Qingyang Town."
        stub_fitz.open = lambda _p: [_FakePage(f"{preface}\nChapter 1\n{ch1}\nChapter 2\nSecond battle begins.")]

        pdf_mod = _import_with_stubs("parser.pdf_parser", {"fitz": stub_fitz})
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = os.path.join(tmpdir, "raw")
            count = pdf_mod.extract_pdf_chapters("dummy.pdf", out_dir)
            self.assertEqual(count, 3)
            self.assertTrue(os.path.exists(os.path.join(out_dir, "chapter_0001_preface.txt")))
            with open(os.path.join(out_dir, "chapter_0002.txt"), encoding="utf-8") as fh:
                self.assertIn("Chapter 1", fh.read())

    def test_merger_module(self):
        """Real NovelMerger stitches chapter chunks into TXT and invokes PDF builder."""
        built = {}
        stub_reportlab = types.ModuleType("reportlab")
        stub_lib = types.ModuleType("reportlab.lib")
        stub_pagesizes = types.ModuleType("reportlab.lib.pagesizes")
        stub_pagesizes.letter = (612, 792)
        stub_styles = types.ModuleType("reportlab.lib.styles")
        stub_styles.getSampleStyleSheet = lambda: {"Heading1": "H1", "Normal": "N"}
        stub_platypus = types.ModuleType("reportlab.platypus")

        class _FakeDoc:
            def __init__(self, path, pagesize=None):
                built["path"] = path

            def build(self, elements):
                built["count"] = len(elements)

        stub_platypus.SimpleDocTemplate = _FakeDoc
        stub_platypus.Paragraph = lambda text, style: (style, text)
        stub_platypus.Spacer = lambda w, h: ("SPACER", w, h)

        merger_mod = _import_with_stubs(
            "merger.merger",
            {
                "reportlab": stub_reportlab,
                "reportlab.lib": stub_lib,
                "reportlab.lib.pagesizes": stub_pagesizes,
                "reportlab.lib.styles": stub_styles,
                "reportlab.platypus": stub_platypus,
            },
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            ch1_dir = os.path.join(tmpdir, "rewritten", "chapter_0001")
            os.makedirs(ch1_dir, exist_ok=True)
            with open(os.path.join(ch1_dir, "chunk_0000.txt"), "w", encoding="utf-8") as fh:
                fh.write("Lin Dong opened his eyes.")
            with open(os.path.join(ch1_dir, "chunk_0001.txt"), "w", encoding="utf-8") as fh:
                fh.write("The talisman glowed brightly.")

            out_txt = os.path.join(tmpdir, "novel_cleaned.txt")
            out_pdf = os.path.join(tmpdir, "novel_cleaned.pdf")
            count = merger_mod.NovelMerger(_ConsoleStub()).merge_chapters(
                os.path.join(tmpdir, "rewritten"), out_txt, out_pdf
            )
            self.assertEqual(count, 1)
            with open(out_txt, encoding="utf-8") as fh:
                merged = fh.read()
            self.assertIn("Chapter 1", merged)
            self.assertIn("Lin Dong opened his eyes.", merged)
            self.assertIn("The talisman glowed brightly.", merged)
            self.assertEqual(built["path"], out_pdf)
            self.assertGreaterEqual(built["count"], 4)

    def test_sensitivity_replacement_mapping(self):
        """Sensitivity dictionary safely replaces real-world entities with fantasy equivalents."""
        sensitivity_map = {
            "China": "Celestial Empire",
            "Beijing": "Capital Citadel",
            "Great Yan Empire": "Great Solar Dynasty",
        }
        text = "From Beijing to the provinces of China, news spread across the Great Yan Empire."
        for real_entity, fantasy_entity in sensitivity_map.items():
            text = re.compile(rf"\b{re.escape(real_entity)}\b").sub(fantasy_entity, text)
        self.assertNotIn("China", text)
        self.assertNotIn("Beijing", text)
        self.assertIn("Celestial Empire", text)
        self.assertIn("Capital Citadel", text)
        self.assertIn("Great Solar Dynasty", text)

    def test_chunk_text_rejects_invalid_bounds(self):
        """Chunker must raise ValueError for invalid chunk_size or overlap bounds."""
        from chunker.chunker import chunk_text

        invalid_cases = [
            (0, 0),
            (-10, 0),
            (10, -1),
            (10, 10),
            (10, 15),
        ]
        for size, overlap in invalid_cases:
            with self.subTest(chunk_size=size, overlap=overlap):
                with self.assertRaises(ValueError):
                    chunk_text(self.sample_story, chapter_num=1, chunk_size=size, overlap=overlap)

    def test_nvidia_client_backoff_retries_429_and_5xx(self):
        """call_with_backoff retries HTTP 429/5xx with exponential backoff and respects Retry-After."""
        stub_openai = types.ModuleType("openai")
        stub_openai.OpenAI = object
        client_mod = _import_with_stubs("utils.nvidia_client", {"openai": stub_openai})

        class _HttpError(Exception):
            def __init__(self, status_code, retry_after=None):
                super().__init__(f"HTTP {status_code}")
                self.status_code = status_code
                headers = {"Retry-After": str(retry_after)} if retry_after is not None else {}
                self.response = types.SimpleNamespace(status_code=status_code, headers=headers)

        delays = []
        attempts = {"count": 0}

        def _flaky():
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise _HttpError(429, retry_after=2)
            if attempts["count"] == 2:
                raise _HttpError(503)
            return "ok"

        result = client_mod.call_with_backoff(
            _flaky,
            max_retries=3,
            base_delay=1.0,
            max_delay=8.0,
            sleep_fn=delays.append,
        )
        self.assertEqual(result, "ok")
        self.assertEqual(attempts["count"], 3)
        self.assertEqual(delays, [2.0, 2.0])

        # Non-retryable 400 fails immediately without sleeping.
        no_sleep = []
        with self.assertRaises(_HttpError):
            client_mod.call_with_backoff(
                lambda: (_ for _ in ()).throw(_HttpError(400)),
                max_retries=3,
                sleep_fn=no_sleep.append,
            )
        self.assertEqual(no_sleep, [])

        # Exhausting max_retries on repeated 429 re-raises the error.
        exhaust_delays = []
        with self.assertRaises(_HttpError):
            client_mod.call_with_backoff(
                lambda: (_ for _ in ()).throw(_HttpError(429)),
                max_retries=2,
                base_delay=1.0,
                max_delay=4.0,
                sleep_fn=exhaust_delays.append,
            )
        self.assertEqual(exhaust_delays, [1.0, 2.0])

    def test_rewriter_module_success_and_error_handling(self):
        """Import real NovelRewriter with mocked client and verify rewrite_chunk behavior."""
        stub_nvidia = types.ModuleType("utils.nvidia_client")
        stub_nvidia.NvidiaNIMClient = object
        rw_mod = _import_with_stubs("rewriter.rewriter", {"utils.nvidia_client": stub_nvidia})

        captured_prompts = []
        ns = types.SimpleNamespace
        resp = ns(choices=[ns(message=ns(content="Rewritten chapter text."))])

        def _make_client(fn):
            return ns(client=ns(chat=ns(completions=ns(create=fn))))

        def _ok(**kw):
            captured_prompts.append(kw["messages"][1]["content"])
            return resp

        def _boom(**kw):
            raise RuntimeError("API unavailable")

        bible = {
            "characters": [{"canonical": "Lin Dong", "variants": ["Lin-Dong"]}],
            "locations": ["Qingyang Town"],
            "sects": [],
        }
        chunk = {"chunk_index": 0, "token_count": 20, "content": "Lin Dong visited Qingyang Town."}

        console_ok = _ConsoleStub()
        rw_ok = rw_mod.NovelRewriter(_make_client(_ok), bible, console_ok)
        self.assertEqual(
            rw_ok.search_keywords_local(chunk["content"]),
            ["Character: Lin Dong (Variants: Lin-Dong)", "Location: Qingyang Town"],
        )
        self.assertEqual(rw_ok.rewrite_chunk(chunk), "Rewritten chapter text.")
        self.assertEqual(len(captured_prompts), 1)
        self.assertIn("<source_chapter>\nLin Dong visited Qingyang Town.\n</source_chapter>", captured_prompts[0])
        self.assertEqual(console_ok.messages, [])

        console_err = _ConsoleStub()
        rw_err = rw_mod.NovelRewriter(_make_client(_boom), bible, console_err)
        self.assertIsNone(rw_err.rewrite_chunk(chunk))
        self.assertEqual(len(console_err.messages), 1)
        self.assertIn("API unavailable", console_err.messages[0])


if __name__ == "__main__":
    unittest.main()
