"""Remove margin line numbers that PDF text extraction mixes into the body.

Draft FDA guidances number every line in the margin, and pypdf extracts those
numbers inline with the prose. They form long runs of consecutive integers in
reading order, spaced about one line apart, which ordinary numbers in the prose
never do. The longest such run is removed until no run of MIN_RUN or more
remains. When a prose number could stand in for a line number ("21 CFR" just
before line 21), the candidate whose spacing best matches the run so far wins.
"""

import re
from collections import defaultdict
from dataclasses import dataclass

MIN_RUN = 25
TOKEN = re.compile(r"(?:(?<=\s)|^)(\d{1,4})(?=\s|$)")


@dataclass(frozen=True, slots=True)
class Link:
    length: int
    position: int
    gap: int | None
    previous: int | None


def irregularity(candidate: Link, position: int) -> int:
    gap = position - candidate.position
    return 0 if candidate.gap is None else abs(gap - candidate.gap)


def longest_run(tokens: list[tuple[int, int]]) -> list[int]:
    """Indexes of the longest regular chain v, v+1, v+2... from (value, position) tokens."""
    links: list[Link] = []
    by_value: defaultdict[int, list[int]] = defaultdict(list)
    for index, (value, position) in enumerate(tokens):
        candidates = by_value.get(value - 1, [])
        before = min(
            candidates,
            key=lambda c: (-links[c].length, irregularity(links[c], position)),
            default=None,
        )
        if before is None:
            links.append(Link(1, position, None, None))
        else:
            link = links[before]
            links.append(Link(link.length + 1, position, position - link.position, before))
        by_value[value].append(index)
    if not links:
        return []
    cursor: int | None = max(range(len(links)), key=lambda index: links[index].length)
    chain: list[int] = []
    while cursor is not None:
        chain.append(cursor)
        cursor = links[cursor].previous
    return chain[::-1]


def strip_line_numbers(text: str) -> str:
    while True:
        matches = list(TOKEN.finditer(text))
        run = longest_run([(int(match.group(1)), match.start()) for match in matches])
        if len(run) < MIN_RUN:
            return text
        pieces: list[str] = []
        cursor = 0
        for index in run:
            match = matches[index]
            pieces.append(text[cursor : match.start()])
            cursor = match.end()
            if cursor < len(text) and text[cursor] == " ":
                cursor += 1
        pieces.append(text[cursor:])
        text = "".join(pieces)
