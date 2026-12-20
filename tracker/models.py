"""The record every source produces, so the rest of the tracker can treat them alike."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

# Status values, in the order the site shows them.
OPEN = "open"
COMING_SOON = "coming_soon"
CLOSED = "closed"
UNKNOWN = "unknown"
STATUSES = (OPEN, COMING_SOON, CLOSED, UNKNOWN)

PROVIDER_KEYS = {
    "tuath": "Tuath Housing",
    "cluid": "Clúid Housing",
    "respond": "Respond",
    "circle": "Circle VHA",
    "oaklee": "Oaklee",
    "lda": "Land Development Agency",
    "council": "Local authority",
    "other": "Other",
}


def provider_key(name: str | None) -> str:
    n = (name or "").lower()
    for key, words in (
        ("tuath", ("tuath",)),
        ("cluid", ("clúid", "cluid")),
        ("respond", ("respond",)),
        ("circle", ("circle",)),
        ("oaklee", ("oaklee",)),
        ("lda", ("land development", "lda")),
        ("council", ("council", "comhairle", "local authority")),
    ):
        if any(w in n for w in words):
            return key
    return "other" if n else ""


@dataclass
class Scheme:
    id: str                       # "<source>:<slug>", stable across runs
    source: str                   # portal | cluid | respond | circle | oaklee | tuath | lda
    name: str
    url: str
    status: str = UNKNOWN
    provider: str = ""            # display name, e.g. "Tuath Housing"
    provider_key: str = ""        # tuath | cluid | ...
    location: str = ""
    county: str | None = None
    rent_from: float | None = None
    rents: list[dict[str, Any]] = field(default_factory=list)  # [{type, homes, rent}]
    bedrooms: str = ""
    units: int | None = None
    ber: str = ""
    listed: str | None = None     # ISO date the scheme was advertised
    opens: str | None = None      # ISO datetime applications open
    closes: str | None = None     # ISO datetime applications close
    apply_url: str = ""
    lat: float | None = None
    lon: float | None = None
    notes: list[str] = field(default_factory=list)
    also_on: list[dict[str, str]] = field(default_factory=list)  # [{source, url}]
    aliases: list[str] = field(default_factory=list)              # merged provider ids

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Scheme":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass
class SourceResult:
    source: str
    schemes: list[Scheme] = field(default_factory=list)
    ok: bool = True
    blocked: bool = False
    error: str = ""
    requests: int = 0
