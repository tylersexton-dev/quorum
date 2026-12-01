import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace

from quorum.rag.types import ChunkId, Hit


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[ChunkId]], k: int
) -> list[tuple[ChunkId, float]]:
    contributions: defaultdict[ChunkId, list[float]] = defaultdict(list)
    for ranking in rankings:
        for rank, chunk_id in enumerate(dict.fromkeys(ranking), start=1):
            contributions[chunk_id].append(1.0 / (k + rank))
    scored = [(chunk_id, math.fsum(parts)) for chunk_id, parts in contributions.items()]
    return sorted(scored, key=lambda item: (-item[1], item[0]))


def fuse_hits(rankings: Sequence[Sequence[Hit]], k: int) -> list[Hit]:
    by_id: dict[ChunkId, Hit] = {}
    for ranking in rankings:
        for hit in ranking:
            by_id.setdefault(hit.chunk.id, hit)
    fused = reciprocal_rank_fusion([[hit.chunk.id for hit in ranking] for ranking in rankings], k)
    return [replace(by_id[chunk_id], score=score, stage="fused") for chunk_id, score in fused]
