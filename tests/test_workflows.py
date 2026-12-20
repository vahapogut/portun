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


def test_release_tests_the_kept_distributions_in_a_job_of_their_own():
    # The test installs tools from PyPI. In the build job they could change the files before
    # they are kept; in a job of their own they test the kept files and change nothing.
    release = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
    build = release.split("\n  build:\n", 1)[1].split("\n  check:\n", 1)[0]
    check = release.split("\n  check:\n", 1)[1].split("\n  publish:\n", 1)[0]
    assert "check_dist.sh" not in build
    assert "actions/upload-artifact" in build
    assert "needs: build" in check
    assert check.index("actions/download-artifact") < check.index("bash scripts/check_dist.sh")
    assert "id-token" not in check
    assert "needs: [build, check]" in release.split("\n  publish:\n", 1)[1]
