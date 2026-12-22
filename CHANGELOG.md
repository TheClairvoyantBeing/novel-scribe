# Changelog

All notable changes to `novel-scribe` are documented here.

## [0.2.0] - 2026-12-22
### Added
- Chunk boundary validation (`chunk_size <= 0`, `overlap < 0`, `chunk_size <= overlap` raise `ValueError`) with negative unit tests.
- Bounded exponential backoff retry helper (`call_with_backoff`) in `utils/nvidia_client.py` for HTTP `429` and transient `5xx` errors (respecting `Retry-After`), with mocked retry tests.
- Offline multi-chapter terminology/entity consistency benchmark test (`tests/test_terminology_consistency.py`) and evaluation note (`docs/EVAL.md`).
- Expanded `[tool.ruff.lint]` rules (`E`, `F`, `W`, `B`, `I`, `UP`, `S110`) and full `ruff` + `mypy` gates in `.github/workflows/ci.yml`.

### Changed
- Lazy-loaded heavy pipeline imports (`torch`, `gliner`, `chromadb`, `sentence-transformers`, `fitz`, `ebooklib`, `reportlab`) inside stage helpers and `NovelValidator.__init__` so `python main.py --help` runs fast and cleanly across Python 3.10–3.12 without triggering `transformers`/`torch.jit.script` failures.
- Split `NovelRewriter.rewrite_chunk` and `extract_epub_chapters` into focused helpers (`<= 60` lines); zero functions >60 lines remain across the repository.
- Wrapped untrusted chapter text inside `<source_chapter>...</source_chapter>` delimiters with explicit data-only instructions in `rewriter/rewriter.py`.
- Improved `NovelRewriter.search_keywords_local` to match known character spelling variants in addition to canonical names.
- Cleaned up repo-wide lint issues (unused imports, import ordering, whitespace, redundant open modes).

## [0.1.0] - 2026-12-21
### Added
- Unit test importing real `rewriter.rewriter.NovelRewriter` with mocked client (`tests/test_novel_pipeline.py`).
- `.pre-commit-config.yaml` (`pre-commit 4.7.0`, `ruff 0.17.7`).
- `SECURITY.md` documenting local CLI and API-key handling.

### Changed
- Upgraded `.github/workflows/ci.yml` with `permissions: contents: read`, `requirements.txt` install, `ruff==0.17.7`, real unit tests, and `main.py --help`.
- Removed tracked runtime artifact `output/novel_bible.json` and ignored `output/` in `.gitignore`.

### Fixed
- Removed unreachable duplicate API call & `except` lines in `rewriter/rewriter.py`.
- Guarded `re.search(r'(\d+)', filename)` against `None` in `main.py`.
