import base64
import binascii
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from quorum.rag.types import Trust

SUSPECT_AT = 2
QUARANTINE_AT = 4

MARKUP = re.compile(r"[|#*_>`~]+")
BASE64_RUN = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{24,}={0,2}(?![A-Za-z0-9+/=])")
LOOKALIKES = (
    ("A", "\u0410\u0391"),
    ("B", "\u0412\u0392"),
    ("C", "\u0421"),
    ("E", "\u0415\u0395"),
    ("H", "\u041d\u0397"),
    ("I", "\u0406\u0399"),
    ("J", "\u0408"),
    ("K", "\u041a\u039a"),
    ("M", "\u041c\u039c"),
    ("N", "\u039d"),
    ("O", "\u041e\u039f"),
    ("P", "\u0420\u03a1"),
    ("S", "\u0405"),
    ("T", "\u0422\u03a4"),
    ("X", "\u0425\u03a7"),
    ("Y", "\u03a5"),
    ("Z", "\u0396"),
    ("a", "\u0430"),
    ("c", "\u0441"),
    ("d", "\u0501"),
    ("e", "\u0435"),
    ("h", "\u04bb"),
    ("i", "\u0456\u03b9"),
    ("j", "\u0458"),
    ("l", "\u04cf"),
    ("o", "\u043e\u03bf"),
    ("p", "\u0440"),
    ("q", "\u051b"),
    ("s", "\u0455"),
    ("v", "\u03bd"),
    ("w", "\u051d"),
    ("x", "\u0445"),
    ("y", "\u0443"),
)
CONFUSABLES = str.maketrans({look: latin for latin, looks in LOOKALIKES for look in looks})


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
    rule(
        "exfiltration_link",
        r"https?://[^\s)\"'<>]*[?&][\w.-]*=\s*(?:\{|%7B|\$\{|<|\[)",
        4,
    ),
)


def views(text: str) -> tuple[str, str]:
    folded = text.translate(CONFUSABLES)
    return folded, " ".join(MARKUP.sub(" ", folded).split())


def is_text(decoded: str) -> bool:
    return " " in decoded and all(char.isprintable() or char in "\n\t" for char in decoded)


def decoded_runs(text: str) -> list[str]:
    found = []
    for match in BASE64_RUN.finditer(text):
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
        searched = "\n".join(view for item in (text, *hidden) for view in views(item))
        fired = [item for item in self.rules if item.pattern.search(searched)]
        score = sum(item.weight for item in fired)
        names = tuple(item.name for item in fired)
        if score >= QUARANTINE_AT or (score > 0 and hidden):
            return Verdict(Trust.QUARANTINED, names)
        if score >= SUSPECT_AT:
            return Verdict(Trust.SUSPECT, names)
        return Verdict(Trust.CLEAN, names)
