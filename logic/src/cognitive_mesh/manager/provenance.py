"""Where a value came from. Every value in a proposed change must be traceable.

Sources:
    user    the user's own messages in this chat (the current one and earlier ones)
    read    a read tool's result in THIS turn (an email, an event, a sheet, a page)
    memory  facts and contacts the user explicitly asked the app to remember
    draft   post text the Writer agent saved with save_draft (this turn or earlier in the chat)

The user decided (2026-12-06) that read results may fill another app's write, because the
approval card shows the exact values. Some fields stay stricter: email recipients must come from
the user or memory, never from read content (see STRICT_SOURCES). Published post text must be
the user's own words or a draft the Writer saved (POST_SOURCES); the card shows it word for word.
"""

import re
from dataclasses import dataclass, field
from typing import Literal

Source = Literal["user", "read", "memory", "draft"]
ANY_SOURCE: frozenset[Source] = frozenset({"user", "read", "memory", "draft"})
# Who receives something can never come from outside content.
STRICT_SOURCES: frozenset[Source] = frozenset({"user", "memory"})
# What gets published: the user's own words, or a draft the Writer saved for the approval card.
POST_SOURCES: frozenset[Source] = frozenset({"user", "draft"})
_SPACE = re.compile(r"\s+")


def normalize(text: str) -> str:
    return _SPACE.sub(" ", text).strip().casefold()


class UngroundedValueError(ValueError):
    """A proposed value does not appear in any allowed source."""

    def __init__(self, field_name: str, value: str, allowed: frozenset[Source]) -> None:
        sources = " or ".join(sorted(allowed))
        super().__init__(
            f"{field_name} {value!r} does not appear in the {sources} data. Use the exact value "
            "from the user's words or a read result, or ask the user."
        )
        self.field_name = field_name
        self.value = value


@dataclass(frozen=True)
class Evidence:
    source: Source
    label: str  # e.g. "user message", "gmail: latest email"
    text: str


@dataclass
class Provenance:
    _items: list[Evidence] = field(default_factory=list)

    def add(self, source: Source, label: str, text: str) -> None:
        if text.strip():
            self._items.append(Evidence(source, label, text))

    @property
    def items(self) -> tuple[Evidence, ...]:
        return tuple(self._items)

    def find(self, value: str, allowed: frozenset[Source] = ANY_SOURCE) -> Evidence | None:
        """The first allowed source that contains `value` (case and spacing ignored)."""
        wanted = normalize(value)
        if not wanted:
            return None
        for evidence in self._items:
            if evidence.source in allowed and wanted in normalize(evidence.text):
                return evidence
        return None

    def require(
        self, field_name: str, value: str, allowed: frozenset[Source] = ANY_SOURCE
    ) -> Evidence:
        evidence = self.find(value, allowed)
        if evidence is None:
            raise UngroundedValueError(field_name, value, allowed)
        return evidence
