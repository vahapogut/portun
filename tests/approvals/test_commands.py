"""How a configured command is found and what environment it gets (ADR-0085, ADR-0089).

MCP servers and the approval command share these rules: a bare name is looked up in the
absolute folders of PATH and never in the current folder, a path is relative to the folder of
``portun.toml``, and the process gets only what it needs to start plus the variables named.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from portun.runtime.commands import BASE_ENVIRONMENT, clean_environment, find_command

NAME = "portun-test-tool"
FILE = NAME + (".cmd" if sys.platform == "win32" else "")


def tool(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / FILE
    path.write_text("exit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def same(found: str | None, path: Path) -> bool:
    """Windows adds the extension from PATHEXT in its own case."""
    return found is not None and os.path.normcase(found) == os.path.normcase(str(path))


def test_a_bare_name_is_found_in_an_absolute_folder_of_path(tmp_path):
    found = tool(tmp_path / "bin")
    assert same(find_command(NAME, tmp_path, str(tmp_path / "bin")), found)


def test_a_relative_folder_of_path_is_skipped(tmp_path, monkeypatch):
    tool(tmp_path / "bin")
    monkeypatch.chdir(tmp_path)
    assert find_command(NAME, tmp_path, "bin") is None
    assert find_command(NAME, tmp_path, os.pathsep + "bin") is None


def test_the_current_folder_is_never_searched(tmp_path, monkeypatch):
    tool(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert find_command(NAME, tmp_path, str(tmp_path / "empty")) is None


def test_a_path_is_relative_to_the_folder_of_portun_toml(tmp_path, monkeypatch):
    found = tool(tmp_path / "project" / "approver")
    monkeypatch.chdir(tmp_path)
    assert same(find_command(f"approver/{FILE}", tmp_path / "project", ""), found)
    assert find_command(f"approver/{FILE}", tmp_path, "") is None


def test_an_absolute_path_is_used_as_it_is(tmp_path):
    found = tool(tmp_path / "elsewhere")
    assert same(find_command(str(found), tmp_path / "project", ""), found)


def test_the_environment_has_what_a_process_needs_and_the_names_given():
    environ = {"PATH": "/bin", "TOKEN": "t", "OTHER": "o"}
    env, missing = clean_environment(("TOKEN",), environ)
    assert env == {"PATH": "/bin", "TOKEN": "t"}
    assert missing == []


def test_names_that_are_not_set_are_reported_in_order():
    env, missing = clean_environment(("B", "PATH", "A"), {"PATH": "/bin"})
    assert env == {"PATH": "/bin"}
    assert missing == ["B", "A"]


@pytest.mark.parametrize("name", ["PATH", "SYSTEMROOT" if sys.platform == "win32" else "HOME"])
def test_the_base_environment_has_what_a_process_needs(name):
    assert name in BASE_ENVIRONMENT
