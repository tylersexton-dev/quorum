import pytest
from support.embedders import HashEmbedder

from quorum.rag.embed import EmbedderMismatch, require_registered


def test_matching_dims_pass() -> None:
    require_registered(HashEmbedder("hash64", 64), 64)


def test_other_dims_name_both_sides() -> None:
    with pytest.raises(EmbedderMismatch, match=r"hash64.*32 dims but the index holds 64"):
        require_registered(HashEmbedder("hash64", 32), 64)


def test_an_embedder_with_no_registered_row_is_refused() -> None:
    with pytest.raises(EmbedderMismatch, match="no vectors in this index"):
        require_registered(HashEmbedder("fresh", 64), None)
