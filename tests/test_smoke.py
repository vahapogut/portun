"""Phase 0 smoke tests: the package installs, exposes its name and version, and the CLI runs."""

from __future__ import annotations

import importlib.metadata
import re
import socket
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

import portun
from portun import FILE_EXTENSION, LANGUAGE_NAME, __version__
from portun.cli import EXIT_OK, EXIT_USAGE, main, version_string

# PEP 440 public version identifiers (enough for our release scheme).
PEP440 = re.compile(r"^\d+(\.\d+)*((a|b|rc)\d+)?(\.post\d+)?(\.dev\d+)?$")


def test_language_name_is_a_single_constant():
    assert LANGUAGE_NAME == "Portun"
    assert FILE_EXTENSION == ".portun"


def test_version_is_pep440():
    assert PEP440.match(__version__), __version__


def test_installed_metadata_matches_source_version():
    assert importlib.metadata.version("portun") == __version__


def test_console_script_is_registered():
    (entry,) = importlib.metadata.entry_points(group="console_scripts", name="portun")
    assert entry.value == "portun.cli:main"


def test_version_command_prints_version(capsys: pytest.CaptureFixture[str]):
    assert main(["version"]) == EXIT_OK
    captured = capsys.readouterr()
    assert captured.out == f"{LANGUAGE_NAME} {__version__}\n"
    assert captured.err == ""


def test_version_flag_matches_version_command(capsys: pytest.CaptureFixture[str]):
    assert main(["--version"]) == EXIT_OK
    assert capsys.readouterr().out.strip() == version_string()


def test_no_command_prints_help_and_signals_usage_error(capsys: pytest.CaptureFixture[str]):
    assert main([]) == EXIT_USAGE
    assert "usage: portun" in capsys.readouterr().err


def test_unknown_command_is_a_usage_error(capsys: pytest.CaptureFixture[str]):
    assert main(["no-such-command"]) == EXIT_USAGE
    assert "invalid choice" in capsys.readouterr().err


def test_python_dash_m_portun_version():
    result = subprocess.run(
        [sys.executable, "-m", "portun", "version"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == version_string()


def test_installed_portun_executable_prints_version():
    """The acceptance check from SPEC Phase 0: `portun version` works after installation."""
    name = "portun.exe" if sys.platform == "win32" else "portun"
    executable = Path(sysconfig.get_path("scripts")) / name
    if not executable.exists():
        pytest.skip(f"console script not installed at {executable}")
    result = subprocess.run(
        [str(executable), "version"], capture_output=True, text=True, check=False, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == version_string()


def test_package_is_typed():
    assert (Path(portun.__file__).parent / "py.typed").is_file()


def test_network_guard_blocks_outbound_connections():
    """SPEC §0.5: the shared conftest guard must stop any real network access in tests."""
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(RuntimeError, match="must not access the network"),
    ):
        sock.connect(("203.0.113.1", 80))  # TEST-NET-3: guaranteed non-routable documentation range


def test_network_guard_blocks_dns_lookups():
    with pytest.raises(RuntimeError, match="must not resolve host names"):
        socket.getaddrinfo("example.com", 443)
