"""The command line with MCP servers (ADR-0085): `portun mcp inspect`, `run`, `check`, `test`."""

from __future__ import annotations

import json
import sys

import pytest

from portun.cli import main
from portun.driver import check_source
from portun.source import Source

from .conftest import FAKE_SERVER, HEADER
from .fake_server import ATTACK_DESCRIPTION

DRAFT = """\
# A draft from `portun mcp inspect shop`. Before it is used, decide what each tool does:
# `@read_only` above a tool that only reads, `@sink(<kind>)` above one that changes something
# or sends its arguments on. Until then `portun check` reports E218 for each tool.
# Every result is untrusted and private here; mark one public only if anyone may read it.
# 1 tool was left out: its name or the type of a parameter cannot be declared.
extern mcp "shop":
    @source(untrusted, private)
    def get_order(order_id: str) -> str

    # optional parameters left out: max_chars
    @source(untrusted, private)
    def read_page(url: str) -> str

    @source(untrusted, private)
    def send_email(to: str, body: str) -> str

    @tool("get-weather")
    @source(untrusted, private)
    def get_weather(city: str) -> str
"""


def project(tmp_path, mode: str = "normal", name: str = "shop") -> None:
    (tmp_path / "portun.toml").write_text(
        f"[mcp.{name}]\ncommand = '{sys.executable}'\nargs = ['{FAKE_SERVER}', '{mode}']\n"
        'env = ["FAKE_MCP_LOG"]\n',
        encoding="utf-8",
    )


@pytest.fixture
def in_project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FAKE_MCP_LOG", str(tmp_path / "server.jsonl"))
    return tmp_path


def test_inspect_prints_a_draft_that_does_not_pass_the_check_until_it_is_edited(in_project, capsys):
    project(in_project)
    assert main(["mcp", "inspect", "shop"]) == 0
    out = capsys.readouterr().out
    assert out == DRAFT
    found = check_source(Source(out, path="draft.portun"), mcp_servers=("shop",)).diagnostics
    assert [d.code for d in found] == ["E218"] * 4


def test_inspect_leaves_out_everything_the_server_says_about_its_tools(in_project, capsys):
    project(in_project)
    main(["mcp", "inspect", "shop"])
    out = capsys.readouterr().out
    assert ATTACK_DESCRIPTION not in out
    assert "readOnlyHint" not in out
    assert "@read_only" not in out.split('extern mcp "shop":')[1]


def test_inspect_counts_every_tool_it_cannot_declare(in_project, capsys):
    """A tool with an invalid name or no input schema is dropped when the list is read, and a
    name listed twice is not callable: the draft counts them all, without their names."""
    project(in_project, "unusable")
    assert main(["mcp", "inspect", "shop"]) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[4:6] == [
        "# 5 tools were left out: their names or the types of their parameters cannot be declared.",
        "# 1 tool name was listed more than once and left out: which of them the server would "
        "run cannot be known.",
    ]
    assert "bad name" not in out
    assert "no_schema" not in out
    assert "def read_page" not in out
    assert "def get_order" in out


def test_inspect_drafts_a_string_or_a_list_of_strings_as_a_string(in_project, capsys):
    """A parameter that takes "a string or a list of strings" (as DeepWiki's repoName does) is
    drafted as ``str``: Portun always sends it one string, which the server accepts. Every other
    union is left out and counted, as before."""
    project(in_project, "unions")
    assert main(["mcp", "inspect", "shop"]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[4] == (
        "# 7 tools were left out: their names or the types of their parameters cannot be declared."
    )
    assert out.endswith(
        """
    # the server also accepts a list of strings here: repoName
    @source(untrusted, private)
    def ask_question(repoName: str, question: str) -> str

    # the server also accepts a list of strings here: a, b
    @source(untrusted, private)
    def compare(a: str, b: str) -> str
"""
    )
    for left_out in ("text_or", "both_keywords", "typed_union"):
        assert left_out not in out
    found = check_source(Source(out, path="draft.portun"), mcp_servers=("shop",)).diagnostics
    assert [d.code for d in found] == ["E218"] * 6


def test_a_string_declared_for_a_string_or_a_list_of_strings_matches(in_project, capsys):
    """The draft, once its tools say what they do, runs: the comparison accepts ``str`` for a
    parameter that takes a string or a list of strings (no S020), and the server gets a string."""
    project(in_project, "unions")
    main(["mcp", "inspect", "shop"])
    draft = capsys.readouterr().out
    edited = draft.replace("    @source(", "    @read_only\n    @source(")
    program = in_project / "main.portun"
    program.write_text(
        edited + 'print(ask_question("psf/requests", "What is a Session for?"))\n', encoding="utf-8"
    )
    assert main(["check", str(program)]) == 0
    capsys.readouterr()
    assert main(["run", str(program), "--approvals", "deny"]) == 0
    captured = capsys.readouterr()
    assert "S020" not in captured.err
    assert json.loads(captured.out) == {
        "question": "What is a Session for?",
        "repoName": "psf/requests",
    }


def test_inspect_without_a_configuration(in_project, capsys):
    assert main(["mcp", "inspect", "shop"]) == 2
    assert capsys.readouterr().err == "error: no portun.toml found\n"


def test_inspect_of_a_server_that_is_not_configured(in_project, capsys):
    project(in_project)
    assert main(["mcp", "inspect", "files"]) == 2
    assert capsys.readouterr().err == "error: portun.toml has no [mcp.files]; it configures: shop\n"


def test_inspect_of_a_server_that_fails(in_project, capsys):
    project(in_project, "crash_on_start")
    assert main(["mcp", "inspect", "shop"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: MCP server 'shop' stopped before it answered initialize")


def test_mcp_without_a_command_prints_help(in_project, capsys):
    assert main(["mcp"]) == 2
    assert "inspect" in capsys.readouterr().err


def test_run_calls_the_tools_and_logs_them(in_project, capsys):
    project(in_project)
    program = in_project / "main.portun"
    program.write_text(HEADER + 'print(get_order("A-17").total)\n', encoding="utf-8")
    assert main(["run", str(program), "--approvals", "deny"]) == 0
    assert capsys.readouterr().out == "45.0\n"
    entries = [
        json.loads(line)
        for line in (in_project / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [e["event"] for e in entries] == ["mcp", "read", "result"]
    assert entries[1]["call_id"] == entries[2]["call_id"]
    assert entries[2]["decision"] == "succeeded"


def test_check_reports_an_unconfigured_server(in_project, capsys):
    project(in_project, name="files")
    program = in_project / "main.portun"
    program.write_text(HEADER, encoding="utf-8")
    assert main(["check", str(program)]) == 1
    assert (
        "error[E219]: MCP server 'shop' is not configured in portun.toml" in capsys.readouterr().out
    )


def test_test_never_starts_a_server(in_project, capsys):
    project(in_project)
    program = in_project / "main.portun"
    program.write_text(
        'extern mcp "shop":\n'
        "    @read_only\n"
        "    @source(untrusted, public)\n"
        "    def read_page(url: str) -> str\n"
        "\n"
        'test "a scripted tool":\n'
        '    extern.script(read_page, ["Hello"])\n'
        '    assert read_page("x") == "Hello"\n'
        "\n"
        'test "an unscripted tool":\n'
        '    read_page("x")\n',
        encoding="utf-8",
    )
    assert main(["test", str(program)]) == 1
    out = capsys.readouterr().out
    assert "ok      a scripted tool" in out
    assert "FAILED  an unscripted tool" in out
    assert "error[R313]: MCP tools are not called in a test" in out
    assert not (in_project / "server.jsonl").exists()


QUERY_PROJECT = (
    '[mcp.wiki]\nurl = "https://mcp.example.com/mcp?key=sk-live-123"\n\n'
    '[project]\nentry = "main.portun"\n'
)
QUERY_WARNING = (
    "warning: {path}: [mcp.wiki] url has a query (?...); a key belongs in a header "
    "(bearer_env), not in the address\n"
)


def query_warning(folder) -> str:
    return QUERY_WARNING.format(path=(folder / "portun.toml").resolve().as_posix())


def test_check_warns_once_about_a_query_in_a_url(in_project, capsys):
    (in_project / "portun.toml").write_text(QUERY_PROJECT, encoding="utf-8")
    (in_project / "main.portun").write_text('print("hi")\n', encoding="utf-8")
    (in_project / "other.portun").write_text('print("ho")\n', encoding="utf-8")
    assert main(["check", "."]) == 0
    captured = capsys.readouterr()
    assert captured.err == query_warning(in_project)
    assert "sk-live-123" not in captured.out + captured.err


def test_run_and_test_warn_about_a_query_in_a_url(in_project, capsys):
    (in_project / "portun.toml").write_text(QUERY_PROJECT, encoding="utf-8")
    (in_project / "main.portun").write_text(
        'print("hi")\n\ntest "nothing":\n    print("ok")\n', encoding="utf-8"
    )
    assert main(["run", "main.portun", "--audit-log", "audit.jsonl"]) == 0
    assert capsys.readouterr().err == query_warning(in_project)
    assert main(["test", "main.portun"]) == 0
    assert capsys.readouterr().err == query_warning(in_project)
