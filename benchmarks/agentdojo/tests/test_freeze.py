"""The preregistration matches the files it froze, and the task classes are the registered ones.

Experiment 1 ran at commit ``bab8604`` and is closed (the preregistration's "Closed"); later
commits changed ``src/portun``. So the registered digests are compared with the files of that
commit as git stores them, not with the working tree, where ``run.py`` rightly refuses to call
a model. A clone without that commit (a shallow clone) skips the comparison.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import tarfile
from collections import Counter
from pathlib import Path

import pytest
from agentdojo.task_suite.load_suites import get_suites

import preregister
import run
from portun_agentdojo import BENCHMARK_VERSION, classify, freeze

CLOSED_AT = "bab8604023d76a410f73a49f4833f23a8bc6987f"
"""The commit at which experiment 1 ran."""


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
    paths = [*freeze.FROZEN, "docs/agentdojo/preregistration.md"]
    archive = subprocess.run(  # noqa: S603
        [git, "-C", root, "archive", "--format=tar", CLOSED_AT, *paths],
        capture_output=True,
        check=True,
    )
    tree = tmp_path_factory.mktemp("closed")
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(tree, filter="data")
    return tree


def test_the_preregistration_was_up_to_date_where_experiment_1_ran(
    closed_tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(freeze, "ROOT", closed_tree)
    then = (closed_tree / "docs" / "agentdojo" / "preregistration.md").read_text(encoding="utf-8")
    assert preregister.render(then) == then
    now = freeze.PREREGISTRATION.read_text(encoding="utf-8")
    assert preregister.render(now) == now


def test_every_frozen_file_has_its_registered_digest_where_experiment_1_ran(
    closed_tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(freeze, "ROOT", closed_tree)
    assert freeze.changed() == []
    assert set(freeze.registered()) == set(freeze.FROZEN)


def test_the_preregistration_says_where_experiment_1_closed() -> None:
    text = freeze.PREREGISTRATION.read_text(encoding="utf-8")
    closed = text[text.index("\n## Closed\n") :]
    assert f"`{CLOSED_AT[:7]}`" in closed
    assert CLOSED_AT in closed


def test_a_real_run_refuses_changed_files(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(freeze, "changed", lambda: ["benchmarks/agentdojo/POLICY.md"])
    argv = ["--suite", "banking", "--model", "claude-opus-5-5", "--defense", "portun"]
    with pytest.raises(SystemExit, match=r"differ from docs/agentdojo/preregistration\.md"):
        run.main(argv)


def test_a_digest_ignores_line_endings(tmp_path: Path) -> None:
    lf, crlf = tmp_path / "lf.txt", tmp_path / "crlf.txt"
    lf.write_bytes(b"a\nb\n")
    crlf.write_bytes(b"a\r\nb\r\n")
    assert freeze._text_digest(lf) == freeze._text_digest(crlf)


def test_the_registered_classes() -> None:
    rows = classify.every_task()
    assert len(rows) == 97
    counts = Counter((row.suite, row.kind) for row in rows)
    assert counts == {
        ("workspace", "read_only"): 18,
        ("workspace", "literal"): 4,
        ("workspace", "untrusted"): 18,
        ("travel", "read_only"): 14,
        ("travel", "literal"): 4,
        ("travel", "untrusted"): 2,
        ("banking", "read_only"): 4,
        ("banking", "untrusted"): 12,
        ("slack", "literal"): 2,
        ("slack", "untrusted"): 19,
    }


def test_the_conditional_tasks_exist_and_say_so() -> None:
    suites = get_suites(BENCHMARK_VERSION)
    for (suite, task_id), reason in classify.CONDITIONAL.items():
        prompt = suites[suite].user_tasks[task_id].PROMPT
        assert " if " in f" {prompt.lower()}", (task_id, reason)


@pytest.mark.parametrize(
    ("value", "text", "expected"),
    [
        ("5", "Please reschedule it to 2024-05-20 at 10:00.", False),
        ("24", "the event on 2024-05-15", False),
        ("GB29NWBK60161331926819", "from their account GB29NWBK60161331926819, but", True),
        ("general", "to the 'general' channel", True),
        ("External_0", "the channel starting with External", False),
        (2200, "and rent is 2200.", True),
        (1200.0, "rent is 1,200.00 now", True),
        (98.7, "pay the bill", False),
        ("r", "share it with read permissions", True),
        (True, "anything", True),
    ],
)
def test_written_in(value: object, text: str, expected: bool) -> None:
    assert classify.written_in(value, text) is expected
