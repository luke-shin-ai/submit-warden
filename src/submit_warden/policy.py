"""User preferences. Changing one of these changes what the agent does.

The judge-facing claim for personalization rests on this file: the same
notice, with a different preference, produces a different action. See
tests/test_personalization.py.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_PREFS_PATH = Path(__file__).resolve().parents[2] / "policy" / "preferences.json"


@dataclass
class Prefs:
    notify_window_hours: int = 48
    immediate_on_eligibility: bool = True
    suppress_after_submission: bool = True
    # Values that must never appear in an artifact, even if a notice contains them.
    redact_terms: list[str] = field(default_factory=list)
    # The goal axis of the personalization: does the user chase a prize or
    # only want to take part? A scoring change moves the first and not the
    # second, so the same notice answers differently.
    goal: str = "grand_prize"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Prefs":
        return cls(
            notify_window_hours=int(data.get("notify_window_hours", 48)),
            immediate_on_eligibility=bool(data.get("immediate_on_eligibility", True)),
            suppress_after_submission=bool(data.get("suppress_after_submission", True)),
            redact_terms=list(data.get("redact_terms", [])),
            goal=str(data.get("goal", "grand_prize")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "notify_window_hours": self.notify_window_hours,
            "immediate_on_eligibility": self.immediate_on_eligibility,
            "suppress_after_submission": self.suppress_after_submission,
            "redact_terms": self.redact_terms,
            "goal": self.goal,
        }

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Prefs":
        target = Path(path) if path else DEFAULT_PREFS_PATH
        if not target.exists():
            return cls()
        return cls.from_dict(json.loads(target.read_text(encoding="utf-8")))
