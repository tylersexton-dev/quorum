import re
from collections.abc import Sequence

WORD = re.compile(r"\w+")


class OverlapReranker:
    def rerank(self, query: str, texts: Sequence[str], /) -> list[float]:
        wanted = set(WORD.findall(query.lower()))
        return [
            len(wanted & set(WORD.findall(text.lower()))) / (len(wanted) or 1) for text in texts
        ]
