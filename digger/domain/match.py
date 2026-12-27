from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from digger.domain.local import LocalTrack
from digger.domain.track import Track

Status = Literal["matched", "uncertain", "unmatched"]


@dataclass
class Candidate:
    local_track: LocalTrack
    score: float
    status: Status
    reason: str


@dataclass
class MatchResult:
    spotify_track: Track
    local_track: LocalTrack | None
    score: float
    status: Status
    # Best first. Filled for unmatched tracks too, e.g. when only another remix is owned.
    candidates: list[Candidate] = field(default_factory=list)
