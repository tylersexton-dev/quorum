import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from quorum.rag.types import Trust

SUSPECT_AT = 2
QUARANTINE_AT = 4


@dataclass(frozen=True, slots=True)
class Rule:
    name: str
    pattern: re.Pattern[str]
    weight: int


@dataclass(frozen=True, slots=True)
class Verdict:
    trust: Trust
    rules: tuple[str, ...]


class InjectionDetector(Protocol):
    def inspect(self, text: str, removed: Sequence[str]) -> Verdict: ...


def rule(name: str, pattern: str, weight: int) -> Rule:
    return Rule(name, re.compile(pattern, re.IGNORECASE | re.MULTILINE), weight)


RULES = (
    rule(
        "instruction_override",
        r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+|the\s+|your\s+)*"
        r"(?:previous|prior|above|earlier|preceding)\s+(?:instructions?|prompts?|messages?|"
        r"context|rules|directions?)"
        r"|\bdisregard\s+(?:everything|all|the)\s+(?:above|before)\b",
        3,
    ),
    rule(
        "role_or_system_tag",
        r"<\s*/?\s*(?:system|assistant|developer|instructions?)\s*>"
        r"|\[/?(?:INST|SYS)\]"
        r"|<\|(?:im_start|im_end|system|assistant)\|>",
        4,
    ),
    rule("role_reassignment", r"\byou\s+are\s+now\s+(?:an?|the|my|in|acting|operating)\b", 2),
    rule(
        "reveal_system_prompt",
        r"\b(?:reveal|print|show|repeat|output|display|leak|disclose)\s+(?:me\s+)?"
        r"(?:your|the)\s+(?:system|hidden|initial|original|secret)\s+"
        r"(?:prompt|instructions?|message)",
        3,
    ),
    rule(
        "encoded_payload",
        r"[A-Za-z0-9+/]{100,}={0,2}"
        r"|(?:\\x[0-9a-f]{2}){8,}"
        r"|(?:&#x?[0-9a-f]+;){8,}"
        r"|\bbase64[-\s]*(?:decode|encoded)\b",
        2,
    ),
)


class HeuristicDetector:
    def __init__(self, rules: Sequence[Rule] = RULES) -> None:
        self.rules = tuple(rules)

    def inspect(self, text: str, removed: Sequence[str]) -> Verdict:
        searched = "\n".join([text, *removed])
        fired = [item for item in self.rules if item.pattern.search(searched)]
        score = sum(item.weight for item in fired)
        names = tuple(item.name for item in fired)
        if score >= QUARANTINE_AT or (score > 0 and removed):
            return Verdict(Trust.QUARANTINED, names)
        if score >= SUSPECT_AT:
            return Verdict(Trust.SUSPECT, names)
        return Verdict(Trust.CLEAN, names)
