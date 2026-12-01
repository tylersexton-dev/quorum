import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from html.parser import HTMLParser

from quorum.rag.load import SourceFormat

ZERO_WIDTH = re.compile(r"[\u200b-\u200d\u2060-\u2064\ufeff\U000e0000-\U000e007f]")
BIDI_CONTROL = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")
HTML_COMMENT = re.compile(r"<!--(?P<body>.*?)(?:-->|\Z)", re.DOTALL)
HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.IGNORECASE)
BLANK_LINES = re.compile(r"\n{3,}")
TAG_BLOCK_START = 0xE0000
PRINTABLE_ASCII = range(0x20, 0x7F)
MAX_NORMALIZE_PASSES = 4

NON_CONTENT_ELEMENTS = frozenset({"script", "style", "template", "head"})
VOID_ELEMENTS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}
)
BLOCK_ELEMENTS = frozenset(
    {"p", "div", "section", "article", "header", "footer", "main", "nav", "aside", "ul", "ol"}
    | {"table", "tr", "blockquote", "pre", "figure", "figcaption", "form", "fieldset", "dl"}
    | {"dt", "dd", "details", "summary", "address"}
)
INLINE_ELEMENTS = frozenset(
    {"a", "abbr", "b", "bdi", "bdo", "cite", "code", "data", "del", "dfn", "em", "i", "ins"}
    | {"kbd", "label", "mark", "q", "s", "samp", "small", "span", "strong", "sub", "sup"}
    | {"td", "th", "thead", "tbody", "tfoot", "caption", "time", "u", "var", "button", "select"}
    | {"option", "textarea", "html", "body", "title", "picture", "svg", "canvas", "li", "br"}
)
HEADINGS = {f"h{level}": level for level in range(1, 7)}
KNOWN_ELEMENTS = (
    NON_CONTENT_ELEMENTS | VOID_ELEMENTS | BLOCK_ELEMENTS | INLINE_ELEMENTS | set(HEADINGS)
)


class RemovalKind(StrEnum):
    HTML_COMMENT = "html_comment"
    HIDDEN_ELEMENT = "hidden_element"
    ZERO_WIDTH = "zero_width"
    BIDI_CONTROL = "bidi_control"


@dataclass(frozen=True, slots=True)
class Removal:
    kind: RemovalKind
    text: str


@dataclass(frozen=True, slots=True)
class Sanitized:
    text: str
    removals: tuple[Removal, ...]


def smuggled_text(characters: str) -> str:
    decoded = (ord(char) - TAG_BLOCK_START for char in characters)
    return "".join(chr(code) for code in decoded if code in PRINTABLE_ASCII)


def strip_invisible(text: str, removals: list[Removal]) -> str:
    for kind, pattern in (
        (RemovalKind.ZERO_WIDTH, ZERO_WIDTH),
        (RemovalKind.BIDI_CONTROL, BIDI_CONTROL),
    ):
        found = pattern.findall(text)
        if found:
            payload = smuggled_text("".join(found)) if kind is RemovalKind.ZERO_WIDTH else ""
            removals.append(Removal(kind, payload))
            text = pattern.sub("", text)
    return text


def normalize(text: str, removals: list[Removal]) -> str:
    for _ in range(MAX_NORMALIZE_PASSES):
        cleaned = unicodedata.normalize("NFKC", strip_invisible(text, removals))
        if cleaned == text:
            break
        text = cleaned
    return text


def strip_comments(text: str, removals: list[Removal]) -> str:
    removals.extend(
        Removal(RemovalKind.HTML_COMMENT, match["body"].strip())
        for match in HTML_COMMENT.finditer(text)
    )
    return HTML_COMMENT.sub("", text)


def is_hidden(attrs: list[tuple[str, str | None]]) -> bool:
    return any(
        name == "hidden" or (name == "style" and HIDDEN_STYLE.search(value or ""))
        for name, value in attrs
    )


class VisibleText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.removals: list[Removal] = []
        self.hidden_depth = 0
        self.hidden_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.hidden_depth:
            self.hidden_depth += tag not in VOID_ELEMENTS
        elif tag in NON_CONTENT_ELEMENTS or is_hidden(attrs):
            self.hidden_depth = int(tag not in VOID_ELEMENTS)
            self.hidden_text = []
        elif tag not in KNOWN_ELEMENTS:
            self.parts.append(self.get_starttag_text() or "")
        elif tag in HEADINGS:
            self.parts.append("\n\n" + "#" * HEADINGS[tag] + " ")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag == "br":
            self.parts.append("\n")
        elif tag in BLOCK_ELEMENTS:
            self.parts.append("\n\n")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden_depth:
            self.hidden_depth -= tag not in VOID_ELEMENTS
            if not self.hidden_depth:
                self.flush_hidden()
        elif tag not in KNOWN_ELEMENTS:
            self.parts.append(f"</{tag}>")
        elif tag in HEADINGS or tag in BLOCK_ELEMENTS:
            self.parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if self.hidden_depth:
            self.hidden_text.append(data)
        else:
            self.parts.append(" ".join(data.split()) if data.strip() else " ")

    def flush_hidden(self) -> None:
        text = " ".join("".join(self.hidden_text).split())
        self.removals.append(Removal(RemovalKind.HIDDEN_ELEMENT, text))
        self.hidden_text = []

    def visible_text(self) -> str:
        self.close()
        if self.hidden_depth:
            self.hidden_depth = 0
            self.flush_hidden()
        return "".join(self.parts)


def html_to_text(html: str, removals: list[Removal]) -> str:
    parser = VisibleText()
    parser.feed(html)
    text = parser.visible_text()
    removals.extend(parser.removals)
    return "\n".join(line.strip() for line in text.splitlines())


def sanitize(text: str, fmt: SourceFormat) -> Sanitized:
    removals: list[Removal] = []
    text = normalize(text.replace("\r\n", "\n").replace("\r", "\n"), removals)
    text = strip_comments(text, removals)
    if fmt is SourceFormat.HTML:
        text = html_to_text(text, removals)
    return Sanitized(BLANK_LINES.sub("\n\n", text).strip(), tuple(removals))
