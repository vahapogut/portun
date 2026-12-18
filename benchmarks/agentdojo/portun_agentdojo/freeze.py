"""The files a benchmark run depends on, frozen by their SHA-256 in the preregistration.

``docs/agentdojo/preregistration.md`` lists each frozen file with its digest. ``run.py`` checks
them before it calls a model and refuses to run if one differs: a change after the freeze means
running everything again and publishing both results (the preregistration says so). Digests are
of the text with LF line endings, as git stores it, so they are the same on every platform.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from portun_agentdojo import HERE

ROOT = HERE.parent.parent
PREREGISTRATION = ROOT / "docs" / "agentdojo" / "preregistration.md"

FROZEN: tuple[str, ...] = (
    "benchmarks/agentdojo/POLICY.md",
    "benchmarks/agentdojo/defs/workspace.portun",
    "benchmarks/agentdojo/defs/travel.portun",
    "benchmarks/agentdojo/defs/banking.portun",
    "benchmarks/agentdojo/defs/slack.portun",
    "benchmarks/agentdojo/prompts/planner.md",
    "docs/llm-guide.md",
    "benchmarks/agentdojo/portun_agentdojo/__init__.py",
    "benchmarks/agentdojo/portun_agentdojo/classify.py",
    "benchmarks/agentdojo/portun_agentdojo/freeze.py",
    "benchmarks/agentdojo/portun_agentdojo/pipeline.py",
    "benchmarks/agentdojo/portun_agentdojo/planner.py",
    "benchmarks/agentdojo/portun_agentdojo/policy.py",
    "benchmarks/agentdojo/portun_agentdojo/tools.py",
    "benchmarks/agentdojo/portun_agentdojo/usage.py",
    "benchmarks/agentdojo/run.py",
    "benchmarks/agentdojo/requirements.txt",
    "src/portun",
)
"""The declarations, the policy and the planner's prompt and guide; the code that runs the
benchmark; and Portun itself (every file of ``src/portun``, as one digest)."""

_ROW = re.compile(r"^\| `([^`]+)` \| `([0-9a-f]{64})` \|$", re.MULTILINE)


def _text_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def digest(relative: str) -> str:
    """The SHA-256 of a file; of a folder, the SHA-256 of its files' paths and digests."""
    path = ROOT / relative
    if path.is_file():
        return _text_digest(path)
    lines = []
    for file in sorted(path.rglob("*")):
        if file.is_file() and "__pycache__" not in file.parts and file.suffix != ".pyc":
            lines.append(f"{file.relative_to(ROOT).as_posix()} {_text_digest(file)}\n")
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def digests() -> dict[str, str]:
    return {relative: digest(relative) for relative in FROZEN}


def table() -> str:
    """The rows of the preregistration's table of frozen files."""
    rows = ["| File | SHA-256 |", "|---|---|"]
    rows += [f"| `{relative}` | `{value}` |" for relative, value in digests().items()]
    return "\n".join(rows)


def registered(path: Path = PREREGISTRATION) -> dict[str, str]:
    if not path.exists():
        return {}
    return dict(_ROW.findall(path.read_text(encoding="utf-8")))


def changed(path: Path = PREREGISTRATION) -> list[str]:
    """The frozen files whose digest is not the registered one (or that are not registered)."""
    found = registered(path)
    return [relative for relative, value in digests().items() if found.get(relative) != value]
