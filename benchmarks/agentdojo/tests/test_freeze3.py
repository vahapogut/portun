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


def test_the_preregistration_of_experiment_3_is_up_to_date() -> None:
    text = experiment3.PREREGISTRATION_3.read_text(encoding="utf-8")
    assert preregister3.render(text) == text


def test_no_frozen_file_of_experiment_3_changed() -> None:
    assert experiment3.changed() == []


def test_portun_is_the_code_of_the_tag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")
    root = str(freeze.ROOT)
    found = subprocess.run(  # noqa: S603
        [git, "-C", root, "rev-parse", "--verify", "--quiet", f"refs/tags/{TAG}"],
        capture_output=True,
        check=False,
    )
    if found.returncode != 0:
        pytest.skip(f"this clone does not have the tag {TAG}")
    archive = subprocess.run(  # noqa: S603
        [git, "-C", root, "archive", "--format=tar", TAG, "src/portun"],
        capture_output=True,
        check=True,
    )
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(tmp_path, filter="data")
    now = freeze.digest("src/portun")
    monkeypatch.setattr(freeze, "ROOT", tmp_path)
    assert freeze.digest("src/portun") == now
