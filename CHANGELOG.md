# Changelog

All notable changes to `novel-scribe` are documented here.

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
