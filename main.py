import json
import os
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import typer
from dotenv import load_dotenv
from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TaskProgressColumn, TextColumn

from chunker.chunker import chunk_text, load_progress, save_progress

app = typer.Typer()
console = Console()
load_dotenv()


@dataclass(frozen=True)
class ProcessConfig:
    """Configuration bundle shared across novel-scribe pipeline stages."""

    input_file: str
    output_dir: str
    chunk_size: int = 4000
    overlap: int = 400
    neutralize: bool = True
    workers: int = 5

    @property
    def progress_file(self) -> str:
        return os.path.join(self.output_dir, "progress.json")

    @property
    def raw_dir(self) -> str:
        return os.path.join(self.output_dir, "chapters", "raw")

    @property
    def rewritten_dir(self) -> str:
        return os.path.join(self.output_dir, "chapters", "rewritten")

    @property
    def bible_path(self) -> str:
        return os.path.join(self.output_dir, "novel_bible.json")

    @property
    def chroma_path(self) -> str:
        return os.path.join(self.output_dir, "chroma_db")


def _make_progress() -> Progress:
    return Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console,
    )


def _run_ingestion(cfg: ProcessConfig, progress: dict) -> bool:
    """Stage 0: Parse EPUB or PDF chapters into raw text files."""
    console.print("[bold blue]Stage 0: Ingestion & Parsing[/bold blue]")
    if cfg.input_file.endswith(".epub"):
        from parser.epub_parser import extract_epub_chapters

        count = extract_epub_chapters(cfg.input_file, cfg.raw_dir)
    elif cfg.input_file.endswith(".pdf"):
        from parser.pdf_parser import extract_pdf_chapters

        count = extract_pdf_chapters(cfg.input_file, cfg.raw_dir)
    else:
        console.print("[red]Error: Unsupported file format. Use .epub or .pdf.[/red]")
        return False

    console.print(f"Extracted {count} chapters to {cfg.raw_dir}")
    progress["master_status"] = "ingestion_done"
    save_progress(progress, cfg.progress_file)
    return True


def _run_chunking(cfg: ProcessConfig, progress: dict) -> None:
    """Stage 1: Split extracted chapters into overlapping chunks."""
    console.print("[bold blue]Stage 1: Chunking[/bold blue]")
    chapter_files = sorted(f for f in os.listdir(cfg.raw_dir) if f.endswith(".txt"))
    all_chunks = []

    with _make_progress() as bar:
        task = bar.add_task("Chunking chapters...", total=len(chapter_files))
        for filename in chapter_files:
            match = re.search(r"(\d+)", filename)
            if not match:
                console.print(f"[yellow]Skipping chapter file without numeric index: {filename}[/yellow]")
                bar.update(task, advance=1)
                continue
            with open(os.path.join(cfg.raw_dir, filename), encoding="utf-8") as fh:
                content = fh.read()
            all_chunks.extend(chunk_text(content, int(match.group(1)), cfg.chunk_size, cfg.overlap))
            bar.update(task, advance=1)

    progress["chunks"] = all_chunks
    progress["master_status"] = "chunking_done"
    save_progress(progress, cfg.progress_file)
    console.print(f"Created {len(all_chunks)} chunks total.")


def _run_bible_generation(cfg: ProcessConfig, progress: dict) -> None:
    """Stage 2: Extract and cluster entities into a canonical Novel Bible."""
    from bible.clusterer import BibleClusterer
    from bible.extractor import BibleExtractor
    from utils.nvidia_client import NvidiaNIMClient
    from utils.vector_store import VectorStore

    console.print("[bold blue]Stage 2: Novel Bible Generation[/bold blue]")
    client = NvidiaNIMClient()
    raw_bible_data = BibleExtractor(client, console).extract_all_chunks(progress["chunks"])
    bible = BibleClusterer(client).consolidate_bible(raw_bible_data)

    with open(cfg.bible_path, "w", encoding="utf-8") as fh:
        json.dump(bible, fh, indent=4)

    console.print("[dim]Updating Vector Database...[/dim]")
    VectorStore(cfg.chroma_path).import_from_json(cfg.bible_path)

    progress["master_status"] = "bible_generated"
    save_progress(progress, cfg.progress_file)
    console.print(f"Bible generated and saved to {cfg.bible_path}")
    console.print(
        "[yellow]MANDATORY: Please review novel_bible.json and run 'python main.py confirm-bible' when ready.[/yellow]"
    )


def _rewrite_single_chunk(chunk: dict, rewriter, rewritten_dir: str) -> bool:
    """Rewrite one chunk and persist its output file."""
    try:
        rewritten_text = rewriter.rewrite_chunk(chunk)
        if not rewritten_text:
            return False
        chapter_dir = os.path.join(rewritten_dir, f"chapter_{chunk['chapter_num']:04d}")
        os.makedirs(chapter_dir, exist_ok=True)
        out_path = os.path.join(chapter_dir, f"chunk_{chunk['chunk_index']:04d}.txt")
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(rewritten_text)
        chunk["status"] = "done"
        return True
    except Exception as exc:
        console.print(f"[red]Error in thread: {exc}[/red]")
        return False


def _run_rewrite_pass(cfg: ProcessConfig, progress: dict) -> None:
    """Stage 3: Rewrite pending chunks in parallel against the confirmed Bible."""
    from rewriter.rewriter import NovelRewriter
    from utils.nvidia_client import NvidiaNIMClient
    from utils.vector_store import VectorStore

    console.print("[bold blue]Stage 3: Rewrite Pass[/bold blue]")
    with open(cfg.bible_path, encoding="utf-8") as fh:
        bible = json.load(fh)

    sensitivity_config = "utils/sensitivity_config.json" if cfg.neutralize else None
    rewriter = NovelRewriter(
        NvidiaNIMClient(),
        bible,
        console,
        vector_store=VectorStore(cfg.chroma_path),
        sensitivity_config=sensitivity_config,
    )
    os.makedirs(cfg.rewritten_dir, exist_ok=True)

    pending = [c for c in progress["chunks"] if c.get("status") == "pending"]
    with _make_progress() as bar:
        task = bar.add_task("Rewriting chunks...", total=len(progress["chunks"]))
        bar.update(task, advance=len(progress["chunks"]) - len(pending))

        def _worker(chunk: dict) -> bool:
            ok = _rewrite_single_chunk(chunk, rewriter, cfg.rewritten_dir)
            bar.update(task, advance=1)
            return ok

        with ThreadPoolExecutor(max_workers=cfg.workers) as executor:
            list(executor.map(_worker, pending))

    progress["master_status"] = "rewrite_complete"
    save_progress(progress, cfg.progress_file)
    console.print("Rewrite pass completed.")


def _run_validation_pass(cfg: ProcessConfig, progress: dict) -> None:
    """Stage 4: Validate terminology consistency across rewritten chunks."""
    from validator.validator import NovelValidator

    console.print("[bold blue]Stage 4: Validation Pass[/bold blue]")
    with open(cfg.bible_path, encoding="utf-8") as fh:
        bible = json.load(fh)

    report_path = os.path.join(cfg.output_dir, "validation_report.txt")
    flag_count = NovelValidator(bible, console).run_validation(cfg.rewritten_dir, report_path)
    progress["master_status"] = "validation_done"
    save_progress(progress, cfg.progress_file)
    console.print(f"Validation completed. Generated report with {flag_count} flags at {report_path}")


def _run_merge_and_summary(cfg: ProcessConfig, progress: dict) -> None:
    """Stages 5-6: Merge chapters into TXT/PDF outputs and write summary.json."""
    if progress["master_status"] == "validation_done":
        from merger.merger import NovelMerger

        console.print("[bold blue]Stage 5: Merge & Output[/bold blue]")
        out_txt = os.path.join(cfg.output_dir, "novel_cleaned.txt")
        out_pdf = os.path.join(cfg.output_dir, "novel_cleaned.pdf")
        NovelMerger(console).merge_chapters(cfg.rewritten_dir, out_txt, out_pdf)
        progress["master_status"] = "output_generated"
        save_progress(progress, cfg.progress_file)
        console.print(f"Final outputs generated: {out_txt}, {out_pdf}")

    if progress["master_status"] == "output_generated":
        console.print("[bold blue]Stage 6: Summary Report[/bold blue]")
        chunks = progress.get("chunks", [])
        summary = {
            "total_chapters": len({c["chapter_num"] for c in chunks}),
            "total_chunks": len(chunks),
            "status": "completed",
            "output_files": ["novel_cleaned.txt", "novel_cleaned.pdf"],
        }
        summary_path = os.path.join(cfg.output_dir, "summary.json")
        with open(summary_path, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=4)
        progress["master_status"] = "complete"
        save_progress(progress, cfg.progress_file)
        console.print(f"Project completed. Summary saved to {summary_path}")


def _execute_pipeline(cfg: ProcessConfig) -> str:
    """Run all remaining pipeline stages sequentially based on checkpoint state."""
    os.makedirs(cfg.output_dir, exist_ok=True)
    progress = load_progress(cfg.progress_file)

    if progress["master_status"] == "initialized" and not _run_ingestion(cfg, progress):
        return progress["master_status"]
    if progress["master_status"] == "ingestion_done":
        _run_chunking(cfg, progress)
    if progress["master_status"] == "chunking_done":
        _run_bible_generation(cfg, progress)
    if progress["master_status"] == "bible_confirmed":
        _run_rewrite_pass(cfg, progress)
    if progress["master_status"] == "rewrite_complete":
        _run_validation_pass(cfg, progress)
    _run_merge_and_summary(cfg, progress)
    return progress["master_status"]


@app.command()
def process(
    input_file: str = typer.Option(..., "--input", "-i", help="Path to the .epub or .pdf novel file"),
    output_dir: str = typer.Option("output", "--output", "-o", help="Directory for output files"),
    chunk_size: int = typer.Option(4000, help="Chunk size in words"),
    overlap: int = typer.Option(400, help="Overlap size in words"),
    neutralize: bool = typer.Option(True, "--neutralize", help="Enable anonymization of real-world references"),
    workers: int = typer.Option(5, "--workers", "-w", help="Number of parallel workers for LLM tasks"),
):
    """Standardize a novel by fixing naming and phrasing inconsistencies."""
    cfg = ProcessConfig(
        input_file=input_file,
        output_dir=output_dir,
        chunk_size=chunk_size,
        overlap=overlap,
        neutralize=neutralize,
        workers=workers,
    )
    final_status = _execute_pipeline(cfg)
    console.print(f"\n[green]Current Status: {final_status}[/green]")


@app.command()
def confirm_bible(output_dir: str = typer.Option("output", "--output", "-o")):
    """Confirm the generated novel bible to proceed to rewrite pass."""
    progress_file = os.path.join(output_dir, "progress.json")
    progress = load_progress(progress_file)
    if progress.get("master_status") != "bible_generated":
        console.print("[red]Error: Bible must be generated first.[/red]")
        return

    progress["master_status"] = "bible_confirmed"
    save_progress(progress, progress_file)
    console.print("[green]Bible confirmed. You can now run 'python main.py process' to start the rewrite pass.[/green]")


@app.command()
def status(output_dir: str = typer.Option("output", "--output", "-o")):
    """Show the current progress status."""
    progress_file = os.path.join(output_dir, "progress.json")
    if not os.path.exists(progress_file):
        console.print("[yellow]No project progress found in this directory.[/yellow]")
        return
    progress = load_progress(progress_file)
    console.print(f"Master Status: [bold]{progress.get('master_status', 'Not Started')}[/bold]")
    console.print(f"Total Chunks: {len(progress.get('chunks', []))}")


@app.command()
def env():
    """Setup the environment variables by copying .env.example to .env."""
    if os.path.exists(".env") and not typer.confirm(".env file already exists. Overwrite?"):
        return

    if not os.path.exists(".env.example"):
        console.print("[red]Error: .env.example not found. Please ensure it exists in the root directory.[/red]")
        return

    shutil.copy(".env.example", ".env")
    console.print("[green]Created .env from .env.example[/green]")
    api_key = typer.prompt("Enter your NVIDIA API Key (optional, press Enter to skip)", default="", show_default=False)
    if api_key:
        with open(".env", encoding="utf-8") as fh:
            lines = fh.readlines()
        with open(".env", "w", encoding="utf-8") as fh:
            for line in lines:
                fh.write(f"NVIDIA_API_KEY={api_key}\n" if line.strip().startswith("NVIDIA_API_KEY=") else line)
        console.print("[green]NVIDIA API Key updated in .env[/green]")


@app.command()
def reindex(output_dir: str = typer.Option("output", "--output", "-o")):
    """Rebuild the vector database from novel_bible.json."""
    bible_path = os.path.join(output_dir, "novel_bible.json")
    if not os.path.exists(bible_path):
        console.print(f"[red]Error: {bible_path} not found.[/red]")
        return

    from utils.vector_store import VectorStore

    db_path = os.path.join(output_dir, "chroma_db")
    vs = VectorStore(db_path)
    console.print(f"Reindexing Bible into {db_path}...")
    vs.clear()
    vs.import_from_json(bible_path)
    console.print("[green]Reindexing complete.[/green]")


if __name__ == "__main__":
    app()
