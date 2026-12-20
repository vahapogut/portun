"""Experiment 3's preregistration matches the files it freezes, and Portun is v0.7.1.

``src/portun`` is compared with the tag ``v0.7.1`` as git stores it. A clone without the tag (a
shallow clone) skips that comparison.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

import preregister3
from portun_agentdojo import experiment3, freeze

TAG = "v0.7.1"


CLOSED_AT = "9ff20ef05bac0097190eba8231b5ef4de27e3904"
REGISTERED = "docs/agentdojo/preregistration-3.md"


def archive(ref: str, tree: Path, *files: str) -> None:
    """Read the registered files without modifying this checkout."""
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")
    command = [git, "-C", str(freeze.ROOT)]
    found = subprocess.run(  # noqa: S603
        [*command, "cat-file", "-e", f"{ref}^{{commit}}"], capture_output=True, check=False
    )
    if found.returncode:
        shallow = subprocess.check_output(  # noqa: S603
            [*command, "rev-parse", "--is-shallow-repository"]
        )
        if shallow.strip() == b"true":
            pytest.skip(f"shallow clone without {ref}")
        pytest.fail(f"missing experiment 3 revision {ref}")
    result = subprocess.run(  # noqa: S603
        [*command, "archive", "--format=tar", ref, *files], capture_output=True, check=True
    )
    with tarfile.open(fileobj=io.BytesIO(result.stdout)) as tar:
        tar.extractall(tree, filter="data")


def test_preregistered_files_at_the_run_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive(CLOSED_AT, tmp_path, REGISTERED, *experiment3.FROZEN_3)
    original = tmp_path / REGISTERED
    then = original.read_text(encoding="utf-8")
    now = experiment3.PREREGISTRATION_3.read_text(encoding="utf-8")
    assert now.startswith(then)
    assert CLOSED_AT in now[len(then) :]
    assert freeze.registered(original) == freeze.registered(experiment3.PREREGISTRATION_3)
    monkeypatch.setattr(freeze, "ROOT", tmp_path)
    assert preregister3.render(then) == then
    assert preregister3.render(now) == now
    assert experiment3.changed(original) == []
    assert set(freeze.registered(original)) == set(experiment3.FROZEN_3)


def test_registered_portun_is_the_code_of_the_tag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive(f"refs/tags/{TAG}", tmp_path, "src/portun", "docs/llm-guide.md")
    registered = freeze.registered(experiment3.PREREGISTRATION_3)
    monkeypatch.setattr(freeze, "ROOT", tmp_path)
    for path in ("src/portun", "docs/llm-guide.md"):
        assert freeze.digest(path) == registered[path]
