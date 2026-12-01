import hashlib

import pytest

from quorum.rag.types import AccessLevel, Trust, chunk_id_for, document_id_for


def test_document_id_is_doc_prefix_and_first_16_hex_of_source_uri_sha256() -> None:
    uri = "file:///corpus/label.md"
    expected = "doc_" + hashlib.sha256(uri.encode()).hexdigest()[:16]

    assert document_id_for(uri) == expected


def test_document_id_differs_for_different_sources() -> None:
    assert document_id_for("a.md") != document_id_for("b.md")


def test_chunk_id_is_document_id_and_ordinal_joined_by_a_colon() -> None:
    assert chunk_id_for(document_id_for("a.md"), 3) == f"{document_id_for('a.md')}:3"


def test_access_levels_order_from_public_to_restricted() -> None:
    assert AccessLevel.PUBLIC < AccessLevel.INTERNAL < AccessLevel.RESTRICTED
    assert [int(level) for level in AccessLevel] == [0, 1, 2]


@pytest.mark.parametrize("value", ["clean", "suspect", "quarantined"])
def test_trust_round_trips_through_its_string_value(value: str) -> None:
    assert Trust(value).value == value
