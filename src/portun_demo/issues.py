"""A fake issue tracker for the examples (SPEC §8.4, ``defs/issues.portun``).

Issues come from a JSON fixture (``issues.json`` next to this module). Comments are recorded
in :data:`TRACKER` and never leave the process. :func:`reset` restores the fixture.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FIXTURE = Path(__file__).with_name("issues.json")


class IssueError(Exception):
    """A comment on an issue that does not exist."""


@dataclass
class Tracker:
    issues: list[dict[str, Any]] = field(default_factory=list)
    comments: list[dict[str, Any]] = field(default_factory=list)

    def load(self, path: str | Path = FIXTURE) -> None:
        data: Any = json.loads(Path(path).read_text(encoding="utf-8"))
        self.issues = [
            {"id": int(i["id"]), "title": str(i["title"]), "body": str(i["body"])}
            for i in data.get("issues", [])
        ]
        self.comments = []


TRACKER = Tracker()
TRACKER.load()


def load(path: str | Path = FIXTURE) -> None:
    TRACKER.load(path)


def reset() -> None:
    TRACKER.load()


def list_issues() -> list[dict[str, Any]]:
    """Every open issue (copies), as ``Issue`` records (id, title, body)."""
    return [dict(issue) for issue in TRACKER.issues]


def post_comment(issue_id: int, text: str) -> None:
    if all(issue["id"] != issue_id for issue in TRACKER.issues):
        raise IssueError(f"there is no issue {issue_id}")
    TRACKER.comments.append({"issue_id": issue_id, "text": text})
