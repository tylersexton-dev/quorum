from collections.abc import Sequence
from dataclasses import dataclass
from html import escape

from quorum.rag.chunk import count_tokens
from quorum.rag.types import ChunkId, DocumentId, Hit

BLOCK_SEPARATOR = "\n\n"


@dataclass(frozen=True, slots=True)
class Context:
    blocks: tuple[str, ...]
    chunk_ids: tuple[ChunkId, ...]

    @property
    def text(self) -> str:
        return BLOCK_SEPARATOR.join(self.blocks)


def render_block(hit: Hit) -> str:
    chunk = hit.chunk
    attributes = (
        f'id="{escape(chunk.id)}" title="{escape(hit.title)}" trust="{escape(chunk.trust.value)}"'
    )
    return f"<evidence {attributes}>\n{escape(chunk.text, quote=False)}\n</evidence>"


def assemble_context(hits: Sequence[Hit], max_tokens: int) -> Context:
    seen: set[tuple[DocumentId, tuple[str, ...]]] = set()
    blocks: list[str] = []
    chunk_ids: list[ChunkId] = []
    used = 0
    for hit in hits:
        section = (hit.chunk.document_id, hit.chunk.section_path)
        if section in seen:
            continue
        block = render_block(hit)
        used += count_tokens(block)
        if used > max_tokens:
            break
        seen.add(section)
        blocks.append(block)
        chunk_ids.append(hit.chunk.id)
    return Context(tuple(blocks), tuple(chunk_ids))
