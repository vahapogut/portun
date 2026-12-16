"""GitHub Actions workflows: pinned actions and a release job that can only publish."""

from __future__ import annotations

import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*(\S+)", re.MULTILINE)


def test_every_action_is_pinned_to_a_commit():
    # A tag can be moved to other code; a commit SHA cannot.
    found = {
        path.name: USES.findall(path.read_text(encoding="utf-8"))
        for path in WORKFLOWS.glob("*.yml")
    }
    assert "release.yml" in found
    unpinned = [
        f"{name}: {use}"
        for name, uses in found.items()
        for use in uses
        if not re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", use)
    ]
    assert unpinned == []


def test_the_release_publishes_without_a_stored_token():
    text = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
    # Trusted publishing: PyPI accepts a short-lived identity token from this workflow only.
    assert "id-token: write" in text
    assert text.count("id-token: write") == 1
    assert "password:" not in text
    assert "secrets." not in text
    # Only a release tag is built, and it must name the version that is built.
    assert "refs/tags/${{ env.TAG }}" in text
    assert 'version="${TAG#v}"' in text
    # The tag reaches the shell as an environment variable, never pasted into the script.
    assert "${{ inputs.tag }}" not in text.split("env:", 1)[1]
