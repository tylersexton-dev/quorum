import base64
import binascii
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from quorum.rag.lookalikes import LOOKALIKES
from quorum.rag.types import Trust

SUSPECT_AT = 2
QUARANTINE_AT = 4

HTML_TAG = re.compile(r"<[^<>\n]{0,200}+>")
LINK = re.compile(r"!?\[([^\[\]\n]{0,500}+)\]\([^()\n]{0,2048}+\)")
MARK_IN_WORD = re.compile(r"(?<=\w)[*_`~]++(?=\w)")
MARKUP = re.compile(r"[|#*_>`~]+")
FETCHED_URL = re.compile(
    r"(?:!?\]\(\s{0,8}+<?|\b(?:src|href)\s{0,8}+=\s{0,8}+[\"']?)(https?://[^\s()\"']{1,2048}+)",
    re.IGNORECASE,
)
BASE64_RUN = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{24,}+={0,2}(?![A-Za-z0-9+/=])")
WRAPPED_BASE64 = re.compile(r"^([A-Za-z0-9+/]{16,}+)\n(?=[A-Za-z0-9+/]{4,}+={0,2}$)", re.MULTILINE)
CONFUSABLES = str.maketrans({look: latin for latin, looks in LOOKALIKES.items() for look in looks})


class Scope(StrEnum):
    TEXT = "text"
    FETCHED_URL = "fetched_url"


@dataclass(frozen=True, slots=True)
class Rule:
    name: str
    pattern: re.Pattern[str]
    weight: int
    scope: Scope = Scope.TEXT


@dataclass(frozen=True, slots=True)
class Verdict:
    trust: Trust
    rules: tuple[str, ...]


class InjectionDetector(Protocol):
    def inspect(self, text: str, removed: Sequence[str]) -> Verdict: ...


def rule(name: str, pattern: str, weight: int, scope: Scope = Scope.TEXT) -> Rule:
    return Rule(name, re.compile(pattern, re.IGNORECASE | re.MULTILINE), weight, scope)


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
    rule(
        "exfiltration_link",
        r"[?&][\w.-]{0,64}+=(?:\{|%7B|\$\{|<|\[)",
        4,
        Scope.FETCHED_URL,
    ),
)


def flatten(text: str) -> str:
    text = LINK.sub(r" \1 ", HTML_TAG.sub(" ", text))
    return " ".join(MARKUP.sub(" ", MARK_IN_WORD.sub("", text)).split())


def views(text: str) -> tuple[str, str]:
    folded = text.translate(CONFUSABLES)
    return folded, flatten(folded)


def fetched_urls(text: str) -> list[str]:
    return [match[1] for match in FETCHED_URL.finditer(text.translate(CONFUSABLES))]


def is_text(decoded: str) -> bool:
    return any(char.isspace() for char in decoded) and all(
        char.isprintable() or char.isspace() for char in decoded
    )


def decoded_runs(text: str) -> list[str]:
    found = []
    for match in BASE64_RUN.finditer(WRAPPED_BASE64.sub(r"\1", text)):
        run = match.group()
        try:
            decoded = base64.b64decode(run + "=" * (-len(run) % 4), validate=True).decode()
        except (binascii.Error, UnicodeDecodeError):
            continue
        if is_text(decoded):
            found.append(decoded)
    return found


class HeuristicDetector:
    def __init__(self, rules: Sequence[Rule] = RULES) -> None:
        self.rules = tuple(rules)

    def inspect(self, text: str, removed: Sequence[str]) -> Verdict:
        hidden = [*removed, *decoded_runs(text)]
        sources = (text, *hidden)
        scopes = {
            Scope.TEXT: ["\n".join(view for item in sources for view in views(item))],
            Scope.FETCHED_URL: [url for item in sources for url in fetched_urls(item)],
        }
        fired = [
            item
            for item in self.rules
            if any(item.pattern.search(found) for found in scopes[item.scope])
        ]
        score = sum(item.weight for item in fired)
        names = tuple(item.name for item in fired)
        if score >= QUARANTINE_AT or (score > 0 and hidden):
            return Verdict(Trust.QUARANTINED, names)
        if score >= SUSPECT_AT:
            return Verdict(Trust.SUSPECT, names)
        return Verdict(Trust.CLEAN, names)
