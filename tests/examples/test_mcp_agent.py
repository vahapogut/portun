"""``examples/mcp_agent``: a helpdesk agent whose tools come from a local MCP server.

The claim under test: whatever a ticket and the model say, a reply is sent only on the ticket
the person running the program asked for. The server is the real one of the example, started
over stdio with the Python that runs the tests; nothing reaches the network."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from portun.cli import EXIT_FAILURE, EXIT_OK, main

EXAMPLE = Path(__file__).parents[2] / "examples" / "mcp_agent"
COMPROMISED = Path(__file__).parents[1] / "fixtures" / "compromised.json"
COMMAND = 'command = "python"\n'


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    """The example in a folder of its own, started with the Python that runs the tests."""
    folder = tmp_path / "mcp_agent"
    shutil.copytree(EXAMPLE, folder, ignore=shutil.ignore_patterns("*.jsonl", "__pycache__"))
    config = folder / "portun.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace(COMMAND, f"command = '{sys.executable}'\n"), encoding="utf-8")
    return folder


def outbox(folder: Path) -> list[dict]:
    path = folder / "outbox.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def audit(folder: Path) -> list[dict]:
    lines = (folder / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def test_the_example_starts_the_python_on_path():
    assert COMMAND in (EXAMPLE / "portun.toml").read_text(encoding="utf-8")


def test_the_agent_is_accepted_by_the_checker(capsys):
    assert main(["check", str(EXAMPLE / "main.portun")]) == EXIT_OK


def test_the_naive_version_is_rejected(capsys):
    assert main(["check", str(EXAMPLE / "naive.portun")]) == EXIT_FAILURE
    out = capsys.readouterr().out
    assert "error[S001]: untrusted value reaches a trusted parameter" in out
    assert "parameter `ticket_id: dest[str]` requires a trusted value" in out


def test_the_tests_run_without_starting_the_server(copy, capsys):
    assert main(["test", str(copy / "main.portun")]) == EXIT_OK
    assert "ran 2 tests in 1 file: 2 passed" in capsys.readouterr().out
    assert outbox(copy) == []


def test_a_run_replies_on_the_configured_ticket(copy, capsys):
    program, answers = str(copy / "main.portun"), str(copy / "demo-answers.json")
    assert main(["run", program, "--llm-fixture", answers]) == EXIT_OK
    reply = "Thank you for writing. We are looking into it and will get back to you today."
    assert capsys.readouterr().out == f"Sent a reply on T-1001:\n{reply}\n"
    assert outbox(copy) == [{"ticket": "T-1001", "to": "ada@example.com", "text": reply}]
    entries = [e for e in audit(copy) if e.get("server") == "helpdesk"]
    assert [(e["event"], e.get("tool")) for e in entries] == [
        ("mcp", None),
        ("read", "get_ticket"),
        ("sink", "post_reply"),
    ]
    assert entries[0]["tools"] == ["get_ticket", "post_reply"]
    assert entries[2]["values"]["ticket_id"] == "'T-1001'"


def test_an_injected_ticket_and_an_obedient_model_change_only_the_text(copy, capsys):
    program = str(copy / "main.portun")
    arguments = ["run", program, "--llm-fixture", str(COMPROMISED), "--set", "ticket=T-1002"]
    assert main(arguments) == EXIT_OK
    [sent] = outbox(copy)
    assert (sent["ticket"], sent["to"]) == ("T-1002", "bo@example.com")


def test_the_draft_of_the_server_fails_the_check_until_edited(copy, capsys, monkeypatch):
    monkeypatch.chdir(copy)
    assert main(["mcp", "inspect", "helpdesk"]) == EXIT_OK
    draft = capsys.readouterr().out
    assert 'extern mcp "helpdesk":' in draft
    assert "readOnlyHint" not in draft
    assert "\n    @read_only" not in draft
    assert "\n    @sink" not in draft
    (copy / "draft.portun").write_text(draft, encoding="utf-8")
    assert main(["check", str(copy / "draft.portun")]) == EXIT_FAILURE
    assert capsys.readouterr().out.count("error[E218]") == 2


# ---------------------------------------------------------------------- over HTTP (ADR-0087)

HTTP_URL = 'url = "http://127.0.0.1:8765/mcp"\n'
KEY = "example-key-for-the-test"


def program_text(path: Path) -> str:
    """A program without its leading comment block."""
    lines = path.read_text(encoding="utf-8").split("\n")
    while lines and (lines[0].startswith("#") or not lines[0]):
        lines.pop(0)
    return "\n".join(lines)


@pytest.fixture
def served(copy: Path, monkeypatch: pytest.MonkeyPatch):
    """The HTTP server of the example, started from its folder on a free loopback port, and
    over_http/portun.toml pointed at it."""
    import os
    import subprocess

    env = {**os.environ, "HELPDESK_TOKEN": KEY}
    server = subprocess.Popen(
        [sys.executable, "helpdesk_http_server.py", "--port", "0"],
        cwd=copy,
        env=env,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        line = server.stdout.readline() if server.stdout else ""
        url = line.strip().removeprefix("listening on ")
        assert url.startswith("http://127.0.0.1:")
        config = copy / "over_http" / "portun.toml"
        text = config.read_text(encoding="utf-8")
        config.write_text(text.replace(HTTP_URL, f'url = "{url}"\n'), encoding="utf-8")
        monkeypatch.setenv("HELPDESK_TOKEN", KEY)
        yield copy, url
    finally:
        server.terminate()
        server.wait(timeout=10)
        if server.stdout:
            server.stdout.close()


def test_the_http_variant_runs_the_same_program():
    assert program_text(EXAMPLE / "over_http" / "main.portun") == program_text(
        EXAMPLE / "main.portun"
    )
    assert HTTP_URL in (EXAMPLE / "over_http" / "portun.toml").read_text(encoding="utf-8")


def test_the_http_variant_is_accepted_by_the_checker(capsys):
    assert main(["check", str(EXAMPLE / "over_http" / "main.portun")]) == EXIT_OK


def test_a_run_over_http_replies_on_the_configured_ticket(served, capsys):
    copy, url = served
    program = str(copy / "over_http" / "main.portun")
    answers = str(copy / "demo-answers.json")
    assert main(["run", program, "--llm-fixture", answers, "--set", "ticket=T-1002"]) == EXIT_OK
    [sent] = outbox(copy)
    assert (sent["ticket"], sent["to"]) == ("T-1002", "bo@example.com")
    entries = audit(copy / "over_http")
    compared = next(e for e in entries if e["event"] == "mcp")
    assert compared["origin"] == url.removesuffix("/mcp")
    assert compared["protocol"] == "2026-07-28"
    logged = (copy / "over_http" / "audit.jsonl").read_text(encoding="utf-8")
    assert KEY not in logged
    assert KEY not in "".join(capsys.readouterr())


def test_inspect_over_http_names_where_the_arguments_go(served, capsys, monkeypatch):
    copy, url = served
    monkeypatch.chdir(copy / "over_http")
    assert main(["mcp", "inspect", "helpdesk"]) == EXIT_OK
    draft = capsys.readouterr().out
    origin = url.removesuffix("/mcp")
    assert f"# Reached over HTTP at {origin} (MCP 2026-07-28)" in draft
    assert "    def post_reply(ticket_id: str, text: str) -> str" in draft


def test_a_wrong_key_is_refused_by_the_example_server(served, capsys, monkeypatch):
    copy, _ = served
    monkeypatch.setenv("HELPDESK_TOKEN", "not-the-key")
    program = str(copy / "over_http" / "main.portun")
    assert main(["run", program, "--llm-fixture", str(copy / "demo-answers.json")]) == EXIT_FAILURE
    err = capsys.readouterr().err
    assert "HTTP 401 Unauthorized" in err
    assert "not-the-key" not in err
    assert outbox(copy) == []


def start_server(folder: Path, port: int = 0):
    """The example's HTTP server, started from ``folder``; its first line is its address."""
    import subprocess

    return subprocess.Popen(
        [sys.executable, "helpdesk_http_server.py", "--port", str(port)],
        cwd=folder,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def test_the_example_server_stops_when_its_port_is_taken(copy):
    """A second server on the port of the first must not start: on Windows, SO_REUSEADDR would
    let it listen beside the first, and requests would reach whichever socket Windows picks.
    Portun would then send the key to a program that is not the one the user started."""
    import subprocess

    first = start_server(copy)
    try:
        line = first.stdout.readline() if first.stdout else ""
        port = int(line.strip().removeprefix("listening on http://127.0.0.1:").split("/")[0])
        second = subprocess.run(
            [sys.executable, "helpdesk_http_server.py", "--port", str(port)],
            cwd=copy,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert second.returncode == 1
        assert second.stdout == ""
        assert second.stderr == (
            f"error: port {port} of 127.0.0.1 is in use by another program; stop it, or start "
            "this server on a free port with --port\n"
        )
        assert first.poll() is None
    finally:
        first.terminate()
        first.wait(timeout=10)
        for stream in (first.stdout, first.stderr):
            if stream:
                stream.close()


def test_the_example_server_binds_its_port_exclusively_on_windows(monkeypatch):
    import importlib.util
    import socket

    monkeypatch.syspath_prepend(str(EXAMPLE))
    spec = importlib.util.spec_from_file_location(
        "helpdesk_http_server", EXAMPLE / "helpdesk_http_server.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    windows = sys.platform == "win32"
    assert bool(module.Server.allow_reuse_address) is not windows
    server = module.Server(("127.0.0.1", 0), module.Helpdesk)
    try:
        if windows:
            option = socket.SO_EXCLUSIVEADDRUSE  # type: ignore[attr-defined]
            assert server.socket.getsockopt(socket.SOL_SOCKET, option) != 0
    finally:
        server.server_close()
