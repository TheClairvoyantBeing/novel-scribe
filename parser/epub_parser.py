import os
import zipfile

import ebooklib
from bs4 import BeautifulSoup
from ebooklib import epub


def _read_epub_zip_fallback(epub_path):
    """Fallback EPUB reader using zipfile for malformed archives."""
    excluded = ("nav.xhtml", "toc.xhtml", "cover.xhtml", "titlepage.xhtml")
    with zipfile.ZipFile(epub_path, "r") as zf:
        file_list = sorted(
            name
            for name in zf.namelist()
            if name.lower().endswith((".xhtml", ".html", ".htm"))
            and not any(ex in name.lower() for ex in excluded)
        )
        return [zf.read(name) for name in file_list]


def _read_epub_documents(epub_path):
    """Read raw HTML document bytes via ebooklib with zipfile fallback."""
    try:
        book = epub.read_epub(epub_path)
        return [
            item.get_content()
            for item in book.get_items()
            if item.get_type() == ebooklib.ITEM_DOCUMENT
        ]
    except Exception as exc:
        print(f"[!] EbookLib failed: {exc}. Attempting robust fallback parsing...")
        try:
            return _read_epub_zip_fallback(epub_path)
        except Exception as fallback_exc:
            print(f"[!] Fallback also failed: {fallback_exc}")
            return []


def _html_to_clean_text(raw_content):
    """Convert raw HTML/XHTML bytes to normalized plain text."""
    soup = BeautifulSoup(raw_content, "html.parser")
    for tag in soup(["script", "style"]):
        tag.extract()
    text = soup.get_text()
    lines = (line.strip() for line in text.splitlines())
    phrases = (phrase.strip() for line in lines for phrase in line.split("  "))
    return "\n".join(phrase for phrase in phrases if phrase)


def extract_epub_chapters(epub_path, output_dir):
    """
    Extracts chapters from an EPUB file and saves them as plaintext files.
    """
    chapters = _read_epub_documents(epub_path)
    if not chapters:
        return 0

    os.makedirs(output_dir, exist_ok=True)
    chapter_count = 0
    for raw_content in chapters:
        text = _html_to_clean_text(raw_content)
        if len(text.strip()) < 100:
            continue
        chapter_count += 1
        chapter_filename = f"chapter_{chapter_count:04d}.txt"
        with open(os.path.join(output_dir, chapter_filename), "w", encoding="utf-8") as fh:
            fh.write(text)

    return chapter_count


if __name__ == "__main__":
    pass
