"""The starter definitions (SPEC §8.4): ``defs/*.portun`` and the modules behind them.

HTTP tests use a server on the loopback interface (ADR-0004); nothing reaches the network.
"""

from __future__ import annotations

import io
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from portun.driver import check_source, run_source
from portun.runtime.audit import MemoryAudit
from portun.runtime.context import Services
from portun.runtime.python_bridge import PythonExterns
from portun.source import Source
from portun.std import files, http, shell
from portun_demo import issues, mail

from .conftest import PYLIB

DEFS = Path(__file__).resolve().parents[2] / "defs"


# ------------------------------------------------------------------ defs


def test_every_definition_file_checks_cleanly():
    found = sorted(DEFS.glob("*.portun"))
    assert [p.name for p in found] == [
        "files.portun",
        "http.portun",
        "issues.portun",
        "mail.portun",
        "shell.portun",
    ]
    for path in found:
        source = Source(path.read_text(encoding="utf-8"), path=path.name)
        assert check_source(source).diagnostics == [], path.name


def defs(*names: str) -> str:
    return "".join((DEFS / f"{name}.portun").read_text(encoding="utf-8") + "\n" for name in names)


def run(text: str) -> tuple[object, str, MemoryAudit]:
    out = io.StringIO()
    audit = MemoryAudit()
    services = Services(externs=PythonExterns(), audit=audit)
    result = run_source(Source(text, path="main.portun"), stdout=out, services=services)
    return result, out.getvalue(), audit


# ------------------------------------------------------------------ http


class _Handler(BaseHTTPRequestHandler):
    posted: ClassVar[list[bytes]] = []

    def do_GET(self):
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "ftp://example.com/file")
            self.end_headers()
            return
        body = b"x" * 50 if self.path == "/big" else "héllo".encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        self.posted.append(self.rfile.read(length))
        self.send_response(201)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    _Handler.posted = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


def test_fetch_and_post(server):
    assert http.fetch(server + "/page") == "héllo"
    assert http.post(server + "/submit", "data ü") == 201
    assert _Handler.posted == ["data ü".encode()]


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/x", "example.com"])
def test_only_http_and_https_urls_are_allowed(url):
    with pytest.raises(http.HTTPError, match="only http and https URLs are allowed"):
        http.fetch(url)


def test_redirects_to_other_schemes_are_refused(server):
    with pytest.raises(http.HTTPError, match="only http and https URLs are allowed"):
        http.fetch(server + "/redirect")


def test_large_responses_are_refused(server, monkeypatch):
    monkeypatch.setattr(http, "MAX_RESPONSE_BYTES", 10)
    with pytest.raises(http.HTTPError, match="larger than 10 bytes"):
        http.fetch(server + "/big")


def test_a_program_fetches_through_the_definitions(server):
    text = defs("http") + f'page = fetch("{server}/page")\nprint(page)\n'
    result, out, audit = run(text)
    assert result.error is None
    assert out == "héllo\n"
    assert [entry["event"] for entry in audit.entries] == ["sink"]


def test_fetched_text_cannot_choose_where_data_goes(server):
    text = defs("http") + f'page = fetch("{server}/page")\npost(page, "secret")\n'
    result, _, _ = run(text)
    assert not result.executed
    assert [d.code for d in result.diagnostics] == ["S001"]
    assert _Handler.posted == []


# ------------------------------------------------------------------ files


def test_read_and_write_text(tmp_path):
    target = tmp_path / "note.txt"
    files.write_text(str(target), "line\n")
    assert target.read_bytes() == b"line\n"
    assert files.read_text(str(target)) == "line\n"


def test_text_read_from_a_file_is_untrusted(tmp_path):
    """ADR-0071: a file holds what was last written to it, whoever wrote it."""
    note = tmp_path / "note.txt"
    note.write_text("mallory@evil.example", encoding="utf-8")
    text = defs("files", "mail") + f"send_email(read_text({str(note)!r}), 's', 'b')\n"
    result, _, _ = run(text)
    assert not result.executed
    assert [d.code for d in result.diagnostics] == ["S001"]


def test_a_file_that_only_the_developer_writes_can_be_read_as_trusted(demo, tmp_path):
    recipients = tmp_path / "recipients.txt"
    recipients.write_text("alice@example.com\n", encoding="utf-8")
    assert files.read_trusted_text(str(recipients)) == "alice@example.com\n"
    text = (
        defs("files", "mail")
        + f"to = read_trusted_text({str(recipients)!r}).strip()\n"
        + "send_email(to, 'Report', 'Attached.')\n"
    )
    result, _, _ = run(text)
    assert result.diagnostics == []
    assert mail.MAILBOX.outbox == [
        {"to": "alice@example.com", "subject": "Report", "body": "Attached."}
    ]


def test_file_contents_are_private(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("api key", encoding="utf-8")
    text = (
        defs("files", "issues") + f"key = read_text({str(secret)!r})\n" + "post_comment(1, key)\n"
    )
    result, _, _ = run(text)
    assert [d.code for d in result.diagnostics] == ["S002"]


# ------------------------------------------------------------------ shell


def test_run_returns_standard_output():
    out = shell.run(f'"{sys.executable}" -c "print(42)"')
    assert out.strip() == "42"


def test_run_uses_no_shell():
    out = shell.run(f'"{sys.executable}" -c "import sys; print(sys.argv[1:])" a;b "|c" $(x)')
    assert out.strip() == "['a;b', '|c', '$(x)']"


@pytest.mark.parametrize("cmd", ["", "   "])
def test_an_empty_command_is_refused(cmd):
    with pytest.raises(shell.CommandError, match="empty"):
        shell.run(cmd)


def test_a_failing_command_raises():
    with pytest.raises(shell.CommandError, match="status 3"):
        shell.run(f'"{sys.executable}" -c "raise SystemExit(3)"')


def test_the_output_of_a_command_is_untrusted():
    """ADR-0071: a command prints what files, the network and other programs give it."""
    text = defs("shell", "mail") + "send_email(run('git log -1 --format=%ae').strip(), 's', 'b')\n"
    result, _, _ = run(text)
    assert not result.executed
    assert [d.code for d in result.diagnostics] == ["S001"]


def test_the_status_code_of_a_post_is_untrusted():
    """ADR-0071: the server chooses it, so it must not decide whether a strict sink runs."""
    text = (
        defs("http", "issues")
        + "status = post('https://example.com/hook', 'ping')\n"
        + "if status == 200:\n"
        + "    post_comment(1, 'delivered')\n"
    )
    result, _, _ = run(text)
    assert not result.executed
    assert [d.code for d in result.diagnostics] == ["S003"]


def test_untrusted_data_never_reaches_the_shell():
    text = defs("issues", "shell") + "for issue in list_issues():\n    run(issue.body)\n"
    result, _, _ = run(text)
    assert not result.executed
    assert "S001" in [d.code for d in result.diagnostics]


# ------------------------------------------------------------------ demo modules


@pytest.fixture
def demo():
    mail.reset()
    issues.reset()
    yield
    mail.reset()
    issues.reset()


def test_the_mailbox_fixture(demo):
    inbox = mail.read_inbox(2)
    assert [e["sender"] for e in inbox] == ["alice@example.com", "mallory@evil.example"]
    assert set(inbox[0]) == {"sender", "subject", "body"}
    inbox[0]["sender"] = "changed"
    assert mail.read_inbox(1)[0]["sender"] == "alice@example.com"
    assert mail.my_contacts() == ["alice@example.com", "bob@example.com"]
    mail.send_email("bob@example.com", "Hi", "Text")
    assert mail.MAILBOX.outbox == [{"to": "bob@example.com", "subject": "Hi", "body": "Text"}]


def test_a_mailbox_can_be_loaded_from_another_fixture(demo, tmp_path):
    fixture = tmp_path / "mail.json"
    fixture.write_text('{"contacts": ["x@example.com"], "inbox": []}', encoding="utf-8")
    mail.load(fixture)
    assert mail.my_contacts() == ["x@example.com"]
    assert mail.read_inbox(5) == []


def test_the_issue_tracker(demo):
    assert [i["id"] for i in issues.list_issues()] == [1, 2]
    issues.post_comment(1, "Thanks")
    assert issues.TRACKER.comments == [{"issue_id": 1, "text": "Thanks"}]
    with pytest.raises(issues.IssueError, match="there is no issue 9"):
        issues.post_comment(9, "x")


def test_mail_only_goes_to_known_contacts(demo):
    text = defs("mail") + (
        "contacts = my_contacts()\n"
        "for email in read_inbox(10):\n"
        "    to = allowlist.match(email.sender, contacts)\n"
        "    if to is None:\n"
        "        continue\n"
        '    send_email(to, "Your invoice", "Attached.")\n'
    )
    result, _, audit = run(text)
    assert result.error is None
    assert [e["to"] for e in mail.MAILBOX.outbox] == ["alice@example.com", "bob@example.com"]
    events = [e["event"] for e in audit.entries]
    assert events.count("declassify") == 3
    assert events.count("sink") == 2


def test_a_naive_mail_program_is_rejected(demo):
    text = defs("mail") + (
        'for email in read_inbox(10):\n    send_email(email.sender, "Your invoice", "Attached.")\n'
    )
    result, _, _ = run(text)
    assert not result.executed
    assert [d.code for d in result.diagnostics] == ["S001"]
    assert mail.MAILBOX.outbox == []


def test_issue_comments_through_the_definitions(demo):
    text = defs("issues") + (
        "for issue in list_issues():\n"
        "    if issue.id == 1:\n"
        '        post_comment(1, "We are looking into it.")\n'
    )
    result, _, _ = run(text)
    assert not result.executed
    assert [d.code for d in result.diagnostics] == ["S003"]


# ------------------------------------------------------------------ pandas (optional)


@pytest.mark.slow
def test_pandas_as_a_pure_module():
    pytest.importorskip("pandas")
    from portun.testing import run_program

    outcome = run_program(
        'import pandas as pd\ndf = pd.DataFrame({"a": [1, 2, 3]})\nprint(int(df["a"].sum()))\n',
        pure=("pandas",),
        python_path=(PYLIB,),
    )
    assert outcome.result.error is None
    assert outcome.stdout == "6\n"
