import re
from collections.abc import Collection
from dataclasses import dataclass, field
from functools import cache
from typing import Protocol

CONFIRMATION_WORDS = frozenset(
    {
        "delete",
        "remove",
        "clear",
        "cancel",
        "reset",
        "send",
        "pay",
        "transfer",
        "shutdown",
        "shut_down",
        "purchase",
        "forget",
        "erase",
        "wipe",
        "unlock",
        "revoke",
    }
)
NAME_SEPARATORS = re.compile(r"[^a-z0-9]+")
CAMEL_CASE_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
DOMAIN_SEPARATOR = "."


class ToolAnnotations(Protocol):
    destructive_hint: bool | None


def words_in(tool_name: str) -> str:
    own_name = tool_name.split(DOMAIN_SEPARATOR, 1)[-1]
    spaced = CAMEL_CASE_BOUNDARY.sub("_", own_name).lower()
    return NAME_SEPARATORS.sub("_", spaced).strip("_")


@cache
def pattern_for(words: frozenset[str]) -> re.Pattern[str]:
    alternatives = "|".join(re.escape(word) for word in sorted(words))
    return re.compile(rf"(?:^|_)(?:{alternatives})(?:_|$)")


def names_from(values: Collection[str]) -> frozenset[str]:
    return frozenset(value.strip() for value in values if value.strip())


@dataclass(frozen=True)
class PermissionPolicy:
    confirmation_words: frozenset[str] = CONFIRMATION_WORDS
    always_confirm: frozenset[str] = field(default_factory=frozenset)
    always_safe: frozenset[str] = field(default_factory=frozenset)

    def needs_confirmation(
        self, tool_name: str, annotations: ToolAnnotations | None = None
    ) -> bool:
        if tool_name in self.always_confirm:
            return True
        if tool_name in self.always_safe:
            return False
        if pattern_for(self.confirmation_words).search(words_in(tool_name)):
            return True
        return annotations is not None and annotations.destructive_hint is True
