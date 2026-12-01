import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from quorum.rag.chunk import ChunkPolicy, chunk_text, count_tokens, split_sections
from quorum.rag.load import SourceFormat
from quorum.rag.types import AccessLevel, DocumentId, Trust

IDENTITY = (DocumentId("doc_0123456789abcdef"), AccessLevel.INTERNAL, Trust.CLEAN)
WORDS = st.text(alphabet="abcdefghij", min_size=1, max_size=30)
PARAGRAPHS = st.lists(
    st.lists(WORDS, min_size=1, max_size=60).map(" ".join), min_size=1, max_size=8
).map("\n\n".join)
POLICIES = st.integers(min_value=4, max_value=60).flatmap(
    lambda size: st.builds(ChunkPolicy, st.just(size), st.integers(min_value=0, max_value=size - 1))
)


def chunks_of(text: str, policy: ChunkPolicy, fmt: SourceFormat = SourceFormat.TEXT):  # type: ignore[no-untyped-def]  # noqa: ANN201
    return chunk_text(text, fmt, policy, IDENTITY)


def is_subsequence(needle: list[str], haystack: list[str]) -> bool:
    remaining = iter(haystack)
    return all(word in remaining for word in needle)


@given(PARAGRAPHS, POLICIES)
def test_no_chunk_is_over_the_cap_unless_one_word_is(text: str, policy: ChunkPolicy) -> None:
    for chunk in chunks_of(text, policy):
        assert chunk.token_count <= policy.max_tokens or len(chunk.text.split()) == 1


@given(PARAGRAPHS, POLICIES)
def test_chunks_in_order_contain_every_word_of_the_text(text: str, policy: ChunkPolicy) -> None:
    joined = " ".join(chunk.text for chunk in chunks_of(text, policy)).split()

    assert is_subsequence(text.split(), joined)


@given(PARAGRAPHS, POLICIES)
def test_ordinals_are_contiguous_and_ids_follow_them(text: str, policy: ChunkPolicy) -> None:
    chunks = chunks_of(text, policy)

    assert [chunk.ordinal for chunk in chunks] == list(range(len(chunks)))
    assert [chunk.id for chunk in chunks] == [f"{IDENTITY[0]}:{n}" for n in range(len(chunks))]


@given(PARAGRAPHS, POLICIES)
def test_no_chunk_splits_a_word(text: str, policy: ChunkPolicy) -> None:
    vocabulary = set(text.split())

    for chunk in chunks_of(text, policy):
        assert set(chunk.text.split()) <= vocabulary


def test_count_tokens_is_one_per_four_characters_rounded_up() -> None:
    assert [count_tokens(text) for text in ("", "a", "abcd", "abcde")] == [0, 1, 1, 2]


def test_a_short_document_is_one_chunk_carrying_its_labels() -> None:
    chunks = chunks_of("Take one tablet daily.", ChunkPolicy(512, 64))

    assert [(c.text, c.access_level, c.trust) for c in chunks] == [
        ("Take one tablet daily.", AccessLevel.INTERNAL, Trust.CLEAN)
    ]


def test_overlap_repeats_the_end_of_the_previous_chunk() -> None:
    text = " ".join(f"w{n:02d}" for n in range(40))

    first, second, *_ = chunks_of(text, ChunkPolicy(20, 8))

    carried = first.text.split()[-8:]
    assert second.text.split()[:8] == carried


def test_zero_overlap_repeats_nothing() -> None:
    text = " ".join(f"w{n:02d}" for n in range(40))

    chunks = chunks_of(text, ChunkPolicy(20, 0))

    assert " ".join(chunk.text for chunk in chunks).split() == text.split()


def test_one_oversized_word_stands_alone() -> None:
    chunks = chunks_of("a " + "x" * 100 + " b", ChunkPolicy(10, 2))

    assert ["x" * 100] in [chunk.text.split() for chunk in chunks]


@pytest.mark.parametrize(("size", "overlap"), [(0, 0), (10, 10), (10, -1)])
def test_a_policy_with_overlap_not_below_size_is_rejected(size: int, overlap: int) -> None:
    with pytest.raises(ValueError, match="overlap"):
        ChunkPolicy(size, overlap)


MARKDOWN = """Preamble line.

# Dosing

Take one tablet.

## Renal impairment

Halve the dose.

# Storage

Keep dry.
"""


def test_markdown_splits_on_headings_and_keeps_the_heading_path() -> None:
    chunks = chunks_of(MARKDOWN, ChunkPolicy(512, 64), SourceFormat.MARKDOWN)

    assert [(c.section_path, c.text.splitlines()[0]) for c in chunks] == [
        ((), "Preamble line."),
        (("Dosing",), "# Dosing"),
        (("Dosing", "Renal impairment"), "## Renal impairment"),
        (("Storage",), "# Storage"),
    ]


def test_a_heading_inside_a_code_fence_is_not_a_section() -> None:
    text = "# Title\n\n```\n# not a heading\n```\n\nafter"

    sections = split_sections(text, SourceFormat.MARKDOWN)

    assert [section.path for section in sections] == [("Title",)]


def test_plain_text_is_one_section_split_only_on_blank_lines() -> None:
    text = "# not a heading here\n\nsecond paragraph"

    chunks = chunks_of(text, ChunkPolicy(512, 64), SourceFormat.TEXT)

    assert [chunk.section_path for chunk in chunks] == [()]
    assert re.search("second paragraph", chunks[0].text)


def test_blank_input_has_no_chunks() -> None:
    assert chunks_of("  \n\n ", ChunkPolicy(512, 64), SourceFormat.MARKDOWN) == []
