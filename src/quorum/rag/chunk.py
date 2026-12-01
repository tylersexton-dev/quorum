import re
from collections.abc import Iterator
from dataclasses import dataclass

from quorum.rag.load import SourceFormat
from quorum.rag.types import AccessLevel, Chunk, DocumentId, Section, Trust, chunk_id_for

HEADING = re.compile(r"^(?P<marks>#{1,6})[ \t]+(?P<title>.+?)[ \t]*#*[ \t]*$")
FENCE = re.compile(r"^(?:`{3,}|~{3,})")
PARAGRAPH_BREAK = re.compile(r"\n[ \t]*\n")
CHARACTERS_PER_TOKEN = 4
HEADING_TREE_FORMATS = frozenset({SourceFormat.MARKDOWN, SourceFormat.HTML})


def count_tokens(text: str) -> int:
    return -(-len(text) // CHARACTERS_PER_TOKEN)


@dataclass(frozen=True, slots=True)
class ChunkPolicy:
    max_tokens: int
    overlap_tokens: int

    def __post_init__(self) -> None:
        if self.max_tokens < 1 or not 0 <= self.overlap_tokens < self.max_tokens:
            message = "chunk overlap must be at least 0 and below a chunk size of at least 1"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class Atom:
    text: str
    joiner: str


def split_sections(text: str, fmt: SourceFormat) -> list[Section]:
    if fmt not in HEADING_TREE_FORMATS:
        return [Section((), text)]
    sections: list[Section] = []
    path: list[tuple[int, str]] = []
    current: list[str] = []
    current_path: tuple[str, ...] = ()
    fenced = False
    for line in text.split("\n"):
        if FENCE.match(line):
            fenced = not fenced
        heading = None if fenced else HEADING.match(line)
        if heading:
            sections.append(Section(current_path, "\n".join(current)))
            level = len(heading["marks"])
            path = [(lvl, title) for lvl, title in path if lvl < level]
            path.append((level, heading["title"]))
            current_path = tuple(title for _, title in path)
            current = []
        current.append(line)
    sections.append(Section(current_path, "\n".join(current)))
    return [section for section in sections if section.text.strip()]


def atoms_of(text: str, max_tokens: int) -> Iterator[Atom]:
    first = True
    for paragraph in PARAGRAPH_BREAK.split(text):
        stripped = paragraph.strip()
        if not stripped:
            continue
        joiner = "" if first else "\n\n"
        first = False
        if count_tokens(stripped) <= max_tokens:
            yield Atom(stripped, joiner)
            continue
        for index, word in enumerate(stripped.split()):
            yield Atom(word, joiner if index == 0 else " ")


def render(atoms: list[Atom]) -> str:
    head, *rest = atoms
    return head.text + "".join(atom.joiner + atom.text for atom in rest)


def overlap_tail(atoms: list[Atom], policy: ChunkPolicy) -> list[Atom]:
    tail: list[Atom] = []
    for atom in reversed(atoms):
        if count_tokens(render([atom, *tail])) > policy.overlap_tokens:
            break
        tail.insert(0, atom)
    return tail


def pack(text: str, policy: ChunkPolicy) -> list[str]:
    packed: list[str] = []
    current: list[Atom] = []
    carried = 0
    for atom in atoms_of(text, policy.max_tokens):
        if current and count_tokens(render([*current, atom])) > policy.max_tokens:
            packed.append(render(current))
            current = overlap_tail(current, policy)
            carried = len(current)
            if current and count_tokens(render([*current, atom])) > policy.max_tokens:
                current, carried = [], 0
        current.append(atom)
    if len(current) > carried:
        packed.append(render(current))
    return packed


def chunk_text(
    text: str,
    fmt: SourceFormat,
    policy: ChunkPolicy,
    identity: tuple[DocumentId, AccessLevel, Trust],
) -> list[Chunk]:
    document_id, access_level, trust = identity
    pieces = [
        (section.path, piece)
        for section in split_sections(text, fmt)
        for piece in pack(section.text, policy)
    ]
    return [
        Chunk(
            id=chunk_id_for(document_id, ordinal),
            document_id=document_id,
            ordinal=ordinal,
            section_path=path,
            text=piece,
            token_count=count_tokens(piece),
            access_level=access_level,
            trust=trust,
        )
        for ordinal, (path, piece) in enumerate(pieces)
    ]
