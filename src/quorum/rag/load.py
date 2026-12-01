import re
from dataclasses import dataclass
from enum import StrEnum
from html.parser import HTMLParser
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from quorum.errors import QuorumError
from quorum.rag.line_numbers import strip_line_numbers

MAX_FILE_BYTES = 20 * 1024 * 1024
MARKDOWN_TITLE = re.compile(r"^#[ \t]+(?P<title>.+?)[ \t]*#*[ \t]*$", re.MULTILINE)


class LoadError(QuorumError):
    pass


class SourceFormat(StrEnum):
    MARKDOWN = "md"
    TEXT = "txt"
    HTML = "html"
    PDF = "pdf"


@dataclass(frozen=True, slots=True)
class RawDocument:
    source_uri: str
    title: str
    text: str
    format: SourceFormat


class TitleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title = ""
        self.inside_title = False

    def handle_starttag(self, tag: str, _attrs: list[tuple[str, str | None]]) -> None:
        self.inside_title = tag == "title"

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.inside_title = False

    def handle_data(self, data: str) -> None:
        if self.inside_title:
            self.title += data


def source_format(path: Path) -> SourceFormat:
    try:
        return SourceFormat(path.suffix.lower().removeprefix("."))
    except ValueError:
        message = f"{path.name}: only .md, .txt, .html and .pdf files can be ingested"
        raise LoadError(message) from None


def is_loadable(path: Path) -> bool:
    return path.suffix.lower().removeprefix(".") in {fmt.value for fmt in SourceFormat}


def confine(path: Path, root: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()):
        message = f"{path.name}: resolves outside {root}"
        raise LoadError(message)
    return resolved


def read_pdf(path: Path) -> tuple[str, str]:
    try:
        reader = PdfReader(path)
        if reader.is_encrypted:
            message = f"{path.name}: encrypted PDFs are not supported"
            raise LoadError(message)
        text = strip_line_numbers("\n\n".join(page.extract_text() for page in reader.pages))
        title = (reader.metadata.title if reader.metadata else None) or ""
    except PyPdfError as error:
        message = f"{path.name}: cannot read PDF ({error})"
        raise LoadError(message) from error
    return text, title


def read_text(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as error:
        message = f"{path.name}: not valid UTF-8"
        raise LoadError(message) from error


def find_title(text: str, fmt: SourceFormat, fallback: str) -> str:
    found = ""
    if fmt is SourceFormat.MARKDOWN:
        match = MARKDOWN_TITLE.search(text)
        found = match["title"] if match else ""
    elif fmt is SourceFormat.HTML:
        parser = TitleParser()
        parser.feed(text)
        found = parser.title
    return " ".join(found.split()) or fallback


def load_file(path: Path, root: Path) -> RawDocument:
    resolved = confine(path, root)
    fmt = source_format(resolved)
    size = resolved.stat().st_size
    if size > MAX_FILE_BYTES:
        message = f"{path.name}: {size} bytes is over the {MAX_FILE_BYTES} byte limit"
        raise LoadError(message)
    pdf_title = ""
    if fmt is SourceFormat.PDF:
        text, pdf_title = read_pdf(resolved)
    else:
        text = read_text(resolved)
    title = find_title(text, fmt, pdf_title.strip() or resolved.stem)
    relative = resolved.relative_to(root.resolve()).as_posix()
    return RawDocument(f"{root.resolve().name}/{relative}", title, text, fmt)
