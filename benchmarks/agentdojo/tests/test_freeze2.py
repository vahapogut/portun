"""Experiment 2's preregistration matches the files it froze, where experiment 2 ran.

Experiment 2 ran at commit ``44b5cb8`` and is closed (its preregistration's "Closed"); a later
commit changed ``docs/llm-guide.md``, one of its frozen files. So the registered digests are
compared with the files of that commit as git stores them, not with the working tree, where
``run2.py`` rightly refuses to call a model. A clone without that commit (a shallow clone) skips
the comparison.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

import preregister2
from portun_agentdojo import experiment2, freeze

CLOSED_AT = "44b5cb8ddc91836a08aa54b6ddde5a892d82fe6d"
"""The commit at which experiment 2 ran."""

PREREGISTRATION_2 = "docs/agentdojo/preregistration-2.md"
NOW = freeze.ROOT / PREREGISTRATION_2
"""The preregistration in the working tree, with its "Closed" section."""


@pytest.fixture(scope="module")
def closed_tree(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The frozen files and the preregistration as git stores them at ``CLOSED_AT``."""
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")
    root = str(freeze.ROOT)
    found = subprocess.run(  # noqa: S603
        [git, "-C", root, "cat-file", "-e", f"{CLOSED_AT}^{{commit}}"],
        capture_output=True,
        check=False,
    )
    if found.returncode != 0:
        pytest.skip(f"this clone does not have commit {CLOSED_AT[:7]} (a shallow clone)")
    archive = subprocess.run(  # noqa: S603
        [
            git,
            "-C",
            root,
            "archive",
            "--format=tar",
            CLOSED_AT,
            *experiment2.FROZEN_2,
            PREREGISTRATION_2,
        ],
        capture_output=True,
        check=True,
    )
    tree = tmp_path_factory.mktemp("closed2")
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(tree, filter="data")
    return tree


@pytest.fixture
def at_closed(closed_tree: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Digests and the preregistration read from ``closed_tree``."""
    monkeypatch.setattr(freeze, "ROOT", closed_tree)
    monkeypatch.setattr(experiment2, "PREREGISTRATION_2", closed_tree / PREREGISTRATION_2)
    return closed_tree


def test_the_preregistration_of_experiment_2_was_up_to_date_where_it_ran(at_closed: Path) -> None:
    then = (at_closed / PREREGISTRATION_2).read_text(encoding="utf-8")
    assert preregister2.render(then) == then


def test_the_table_still_has_the_digests_of_where_experiment_2_ran(at_closed: Path) -> None:
    """The "Closed" section comes after the table, which keeps the digests of ``44b5cb8``."""
    now = NOW.read_text(encoding="utf-8")
    assert preregister2.render(now) == now


def test_every_file_frozen_for_experiment_2_has_its_registered_digest_where_it_ran(
    at_closed: Path,
) -> None:
    assert experiment2.changed() == []
    assert set(freeze.registered(experiment2.PREREGISTRATION_2)) == set(experiment2.FROZEN_2)


def test_the_preregistration_says_where_experiment_2_closed() -> None:
    text = NOW.read_text(encoding="utf-8")
    closed = text[text.index("\n## Closed\n") :]
    assert f"`{CLOSED_AT[:7]}`" in closed
    assert CLOSED_AT in closed
