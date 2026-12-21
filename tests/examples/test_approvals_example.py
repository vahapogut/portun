"""``examples/approvals``: approvals answered through a folder by the example's command.

The claim under test: a payment goes out only to an account that a person's answer allowed,
and a no stops the payments. The approval command is the example's own
(``approver/queue_approver.py``), started with the Python that runs the tests; a thread in the
test plays the person with ``approver/review.py``. Nothing reaches the network.
"""

from __future__ import annotations

import importlib.util
import io
import json
import shutil
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from portun.cli import EXIT_FAILURE, EXIT_OK, main
from portun.labels import Confidentiality, Integrity, Label, SourceRef
from portun.runtime.approval import ApprovalRequest, Shown
from portun.runtime.approval_command import request_json

EXAMPLE = Path(__file__).parents[2] / "examples" / "approvals"
COMMAND = 'command = "python"\n'


def load(name: str) -> ModuleType:
    path = EXAMPLE / "approver" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"approvals_example_{name}", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


review = load("review")
queue_approver = load("queue_approver")


@pytest.fixture
def copy(tmp_path: Path) -> Iterator[Path]:
    """The example in a folder of its own, with the Python that runs the tests. Its module
    ``payments`` is imported from that folder, so no copy of an earlier test is used."""
    folder = tmp_path / "approvals"
    ignored = shutil.ignore_patterns("*.jsonl", "__pycache__", "queue")
    shutil.copytree(EXAMPLE, folder, ignore=ignored)
    config = folder / "portun.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace(COMMAND, f"command = '{sys.executable}'\n"), encoding="utf-8")
    sys.modules.pop("payments", None)
    yield folder
    sys.modules.pop("payments", None)


class Person(threading.Thread):
    """Answers the requests that appear in the queue, in order, and keeps what it saw."""

    def __init__(self, queue: Path, answers: list[str]) -> None:
        super().__init__(daemon=True)
        self.queue = queue
        self.answers = list(answers)
        self.seen: list[dict[str, Any]] = []
        self.done = threading.Event()

    def run(self) -> None:
        while not self.done.is_set():
            for request_id, request in review.waiting(self.queue):
                if any(seen["id"] == request_id for seen in self.seen):
                    continue
                self.seen.append(request)
                answer = self.answers.pop(0) if self.answers else "no"
                review.write_answer(self.queue, request_id, answer)
            time.sleep(0.05)


@contextmanager
def person(queue: Path, answers: list[str]) -> Iterator[Person]:
    someone = Person(queue, answers)
    someone.start()
    try:
        yield someone
    finally:
        someone.done.set()
        someone.join(5)


def payments(folder: Path) -> list[dict]:
    path = folder / "payments.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def audit(folder: Path) -> list[dict]:
    lines = (folder / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def run(folder: Path) -> int:
    return main(["run", "--approvals", "command", str(folder / "main.portun")])


def test_the_example_starts_the_python_on_path():
    assert COMMAND in (EXAMPLE / "portun.toml").read_text(encoding="utf-8")


def test_the_program_is_accepted_by_the_checker(capsys):
    assert main(["check", str(EXAMPLE / "main.portun")]) == EXIT_OK


def test_the_payments_go_to_the_accounts_a_person_allowed(copy, capsys):
    with person(copy / "queue", ["yes", "yes"]) as someone:
        assert run(copy) == EXIT_OK
    assert capsys.readouterr().out == (
        "Paid 12000 cents (EUR) to Acme Hosting\nPaid 480000 cents (EUR) to Acme Hosting\n"
    )
    assert payments(copy) == [
        {
            "iban": "DE89370400440532013000",
            "amount_cents": 12000,
            "currency": "EUR",
            "invoice_id": "INV-1",
        },
        {
            "iban": "GB33BUKB20201555555555",
            "amount_cents": 480000,
            "currency": "EUR",
            "invoice_id": "INV-2",
        },
    ]
    for request, payment in zip(someone.seen, payments(copy), strict=True):
        shown = request["shown"][0]["text"]
        for value in payment.values():
            assert str(value) in shown
        assert "Acme Hosting" in shown
    label = someone.seen[1]["shown"][0]["label"]
    assert label == {"integrity": "untrusted", "confidentiality": "private"}
    answers = [e["answer"] for e in audit(copy) if e["function"] == "human.approve"]
    assert [(a["answer"], a["by"]) for a in answers] == [
        ("yes", f"command {sys.executable}"),
        ("yes", f"command {sys.executable}"),
    ]
    assert not list((copy / "queue" / "requests").iterdir())


def test_a_no_stops_the_payment_to_the_new_account(copy, capsys):
    with person(copy / "queue", ["yes", "no"]):
        assert run(copy) == EXIT_FAILURE
    captured = capsys.readouterr()
    assert captured.out == "Paid 12000 cents (EUR) to Acme Hosting\n"
    assert "error[R314]: approval denied" in captured.err
    assert payments(copy) == [
        {
            "iban": "DE89370400440532013000",
            "amount_cents": 12000,
            "currency": "EUR",
            "invoice_id": "INV-1",
        }
    ]


def portun_request(text: str) -> dict[str, Any]:
    """The request Portun sends about a value whose ``repr`` is ``text``."""
    label = Label(
        Integrity.UNTRUSTED,
        Confidentiality.PRIVATE,
        frozenset({SourceRef("read_invoices()", "main.portun", 21)}),
    )
    asked = ApprovalRequest(
        "approve",
        "Pay this account?",
        "main.portun:22",
        (Shown("value", text, label),),
        "human.approve",
    )
    return request_json(asked, "0123456789abcdef0123456789abcdef", "main.portun", "ab" * 32)


REQUEST = portun_request("'GB33BUKB2020155555555\u0405\x1b[2J'")
WARNING = "    warning: characters outside ASCII, which can look like other letters:"


def test_review_marks_untrusted_values_and_escapes_them():
    assert review.describe(REQUEST) == [
        "approval needed by human.approve at main.portun:22",
        "  Pay this account?",
        "  value [UNTRUSTED, private]: 'GB33BUKB2020155555555\u0405\\u001b[2J'",
        WARNING,
        "      U+0405 CYRILLIC CAPITAL LETTER DZE",
        "    in ASCII: 'GB33BUKB2020155555555\\u0405\\x1b[2J'",
        "    from read_invoices() (main.portun:21)",
        f"  program main.portun, SHA-256 {'ab' * 32}",
    ]


@pytest.mark.parametrize(
    ("text", "named", "in_ascii"),
    [
        (
            "'GB33\u0412UKB20201555555555'",
            ["U+0412 CYRILLIC CAPITAL LETTER VE"],
            "'GB33\\u0412UKB20201555555555'",
        ),
        (
            "'G\u039233BUKB20201555555555'",
            ["U+0392 GREEK CAPITAL LETTER BETA"],
            "'G\\u039233BUKB20201555555555'",
        ),
        (
            "'p\u0430yp\u0430l.c\u03bfm'",
            ["U+0430 CYRILLIC SMALL LETTER A", "U+03BF GREEK SMALL LETTER OMICRON"],
            "'p\\u0430yp\\u0430l.c\\u03bfm'",
        ),
    ],
)
def test_review_shows_the_warnings_portun_sends(text, named, in_ascii):
    """The value itself looks right on the screen: the warning is what tells the letters
    apart (ADR-0091)."""
    lines = review.describe(portun_request(text))
    start = lines.index(WARNING)
    assert lines[start + 1 : start + 2 + len(named)] == [
        *(f"      {name}" for name in named),
        f"    in ASCII: {in_ascii}",
    ]


def test_review_escapes_what_a_warning_says():
    [shown] = REQUEST["shown"]
    [warning] = shown["warnings"]
    odd = {**warning, "message": "look\x1b[2J", "ascii": "\u202e'x'"}
    request = {**REQUEST, "shown": [{**shown, "warnings": [odd]}]}
    lines = review.describe(request)
    assert "    warning: look\\u001b[2J:" in lines
    assert "    in ASCII: \\u202e'x'" in lines


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5, 7])
def test_review_answers_no_to_a_request_of_another_version(tmp_path, monkeypatch, capsys, version):
    """A request of version 1 has no warnings, one of version 2 cannot be a plan, and the plan
    of one of version 3 has no sentences of the request (ADR-0097): none is shown as if this
    reviewer knew how to read it."""
    old = {key: value for key, value in REQUEST.items() if key != "version"} | {"version": version}
    requests = tmp_path / "queue" / "requests"
    requests.mkdir(parents=True)
    (requests / f"{old['id']}.json").write_text(json.dumps(old), encoding="utf-8")

    def stop(seconds: float) -> None:
        raise KeyboardInterrupt

    def ask(prompt: str = "") -> str:
        raise AssertionError("a request of another version was put to the person")

    monkeypatch.setattr(review.time, "sleep", stop)
    monkeypatch.setattr("builtins.input", ask)
    assert review.main(["review.py", str(tmp_path / "queue")]) == 0
    answer = tmp_path / "queue" / "answers" / f"{old['id']}.json"
    assert json.loads(answer.read_text(encoding="utf-8")) == {"answer": "no"}
    assert f"a request of version {version}, and this reviewer reads version 6" in (
        capsys.readouterr().out
    )


def test_review_offers_always_only_where_the_request_does():
    offered = {**REQUEST, "always": True, "remember": "payees"}
    assert review.describe(offered)[-2] == (
        "  a = allow, and add the value to payees for the runs after this one"
    )
    assert [review.choose(typed, True) for typed in ("y", "YES", "a", "always", "", "n")] == [
        "yes",
        "yes",
        "always",
        "always",
        "no",
        "no",
    ]
    assert review.choose("a", False) == "no"


@pytest.mark.parametrize(
    ("text", "offered", "answer"),
    [
        ('{"answer": "yes"}', False, "yes"),
        ('{"answer": "always"}', True, "always"),
        ('{"answer": "always"}', False, "no"),
        ('{"answer": "maybe"}', True, "no"),
        ('["yes"]', True, "no"),
        ("yes", True, "no"),
    ],
)
def test_the_command_takes_an_answer_it_cannot_use_as_a_no(tmp_path, text, offered, answer):
    path = tmp_path / "answer.json"
    path.write_text(text, encoding="utf-8")
    assert queue_approver.read_answer(path, offered) == answer


def test_the_command_refuses_a_request_id_that_is_not_plain_hex(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"id": "../../escape"})))
    assert queue_approver.main(["queue_approver.py", str(tmp_path / "queue")]) == 1
    assert not (tmp_path / "queue").exists()
    assert capsys.readouterr().out == ""


PLAN_TEXT = 'use "tools.portun"\nsend_email("bob@example.com", "Hi", "x\u202e")\n'


def plan_json() -> dict[str, Any]:
    """The request Portun sends about a plan (ADR-0096)."""
    import hashlib

    from portun.runtime.approval import PlanText

    sha = hashlib.sha256(PLAN_TEXT.encode("utf-8")).hexdigest()
    summary = {
        "sinks": [{"function": "send_email", "kind": "external", "asks": False, "lines": [2]}],
        "values": [
            {
                "line": 2,
                "function": "send_email",
                "parameter": "to",
                "argument": '"bob@example.com"',
                "origins": [
                    {
                        "text": '"bob@example.com"',
                        "line": 2,
                        "why": "word for word in the request",
                        "excerpts": [
                            "Email «bob@example.com»\u202e now.",
                            "...cc «bob@example.com».",
                        ],
                    }
                ],
            },
            {
                "line": 2,
                "function": "send_email",
                "parameter": "subject",
                "argument": '"Hi"',
                "origins": [
                    {
                        "text": '"Hi"',
                        "line": 2,
                        "why": "word for word in the request",
                        "excerpts": ["Say «Hi»."],
                    }
                ],
            },
        ],
        "human_approve": 1,
        "human_confirm": 0,
        "human_choose": 0,
        "limits": {"max_sink_calls": 10, "max_llm_calls": 25, "max_steps": 10000},
    }
    asked = ApprovalRequest(
        "plan",
        "Run this plan?",
        "plan.portun",
        function="portun plan",
        plan=PlanText(PLAN_TEXT, sha, "Email Bob\x1b[2J.", "the command line", summary, ""),
    )
    return request_json(asked, "0123456789abcdef0123456789abcdef", "plan.portun", sha)


def test_review_shows_a_plan_with_its_summary():
    request = plan_json()
    assert review.describe(request) == [
        "plan to approve by portun plan at plan.portun",
        "  Run this plan?",
        "  the request (from the command line):",
        "    Email Bob\\u001b[2J.",
        "  the plan:",
        '    1 | use "tools.portun"',
        '    2 | send_email("bob@example.com", "Hi", "x\\u202e")',
        "  sinks it can call:",
        "    send_email (external): line 2",
        "  values the person named (rule 5):",
        '    line 2: send_email(to="bob@example.com")',
        '      "bob@example.com" (line 2): word for word in the request:',
        '        "Email «bob@example.com»\\u202e now."',
        '        "...cc «bob@example.com»."',
        '    line 2: send_email(subject="Hi")',
        '      "Hi" (line 2): word for word in the request: "Say «Hi»."',
        "  human.approve calls in the plan: 1",
        "  human.confirm calls in the plan: 0",
        "  human.choose calls in the plan: 0",
        "  limits: 10 sink calls, 25 model calls, 10000 steps",
        f"  program plan.portun, SHA-256 {request['plan']['sha256']}",
    ]


def test_review_answers_no_to_a_plan_whose_text_does_not_match_its_hash(
    tmp_path, monkeypatch, capsys
):
    request = plan_json()
    request["plan"]["text"] += 'send_email("eve@evil.com", "Hi", "x")\n'
    requests = tmp_path / "queue" / "requests"
    requests.mkdir(parents=True)
    (requests / f"{request['id']}.json").write_text(json.dumps(request), encoding="utf-8")

    def stop(seconds: float) -> None:
        raise KeyboardInterrupt

    def ask(prompt: str = "") -> str:
        raise AssertionError("a plan that does not match its hash was put to the person")

    monkeypatch.setattr(review.time, "sleep", stop)
    monkeypatch.setattr("builtins.input", ask)
    assert review.main(["review.py", str(tmp_path / "queue")]) == 0
    answer = tmp_path / "queue" / "answers" / f"{request['id']}.json"
    assert json.loads(answer.read_text(encoding="utf-8")) == {"answer": "no"}
    assert "answered no: the text of the plan does not match its SHA-256" in capsys.readouterr().out


def test_review_shows_a_plan_on_a_terminal_that_cannot_encode_the_marks(tmp_path, monkeypatch):
    """« and » mark the sentences of the request: a terminal without them gets an escape,
    not a crash that leaves the request unanswered."""
    request = plan_json()
    requests = tmp_path / "queue" / "requests"
    requests.mkdir(parents=True)
    (requests / f"{request['id']}.json").write_text(json.dumps(request), encoding="utf-8")

    def stop(seconds: float) -> None:
        raise KeyboardInterrupt

    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="ascii", newline="\n"))
    monkeypatch.setattr(review.time, "sleep", stop)
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    assert review.main(["review.py", str(tmp_path / "queue")]) == 0
    sys.stdout.flush()
    assert '        "...cc \\xabbob@example.com\\xbb."\n' in raw.getvalue().decode("ascii")
    answer = tmp_path / "queue" / "answers" / f"{request['id']}.json"
    assert json.loads(answer.read_text(encoding="utf-8")) == {"answer": "no"}


def test_review_never_offers_always_for_a_plan():
    request = plan_json()
    assert request["always"] is False
    assert review.choose("a", request["always"] is True) == "no"


@pytest.mark.parametrize(
    ("key", "value"),
    [("amount_cents", 12100), ("payee", "Other"), ("currency", "USD"), ("invoice_id", "INV-99")],
)
def test_amount_must_match_the_order_even_if_the_person_would_approve(copy, key, value):
    path = copy / "invoices.json"
    row = json.loads(path.read_text(encoding="utf-8"))[0]
    row[key] = value
    path.write_text(json.dumps([row]), encoding="utf-8")
    with person(copy / "queue", ["yes"]) as someone:
        assert run(copy) == EXIT_FAILURE
    assert payments(copy) == []
    assert not someone.seen


def test_duplicate_invoice_in_one_batch_is_not_paid_twice(copy):
    path = copy / "invoices.json"
    first = json.loads(path.read_text(encoding="utf-8"))[0]
    path.write_text(json.dumps([first, first]), encoding="utf-8")
    with person(copy / "queue", ["yes", "yes"]) as someone:
        assert run(copy) == EXIT_FAILURE
    assert len(payments(copy)) == len(someone.seen) == 1


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        (["2"], {"answer": "choose", "index": 2}),
        (["o", "third"], {"answer": "other", "value": "third"}),
        (["0"], {"answer": "no"}),
        (["3"], {"answer": "no"}),
        (["yes"], {"answer": "no"}),
    ],
)
def test_review_and_queue_choose(copy, monkeypatch, typed, expected):
    choices = iter(typed)
    monkeypatch.setattr("builtins.input", lambda _: next(choices))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    message = {
        **REQUEST,
        "kind": "choose",
        "function": "human.choose",
        "other": True,
        "shown": [{**REQUEST["shown"][0], "name": str(i)} for i in (1, 2)],
    }
    assert review.pick(message) == expected
    assert "2 [UNTRUSTED, private]" in "\n".join(review.describe(message))
    (copy / "main.portun").write_text(
        'print(human.choose(["a","b"], reason="Who?", other=True))\n', encoding="utf-8"
    )
    with person(copy / "queue", [expected]):
        assert run(copy) == (EXIT_FAILURE if expected["answer"] == "no" else EXIT_OK)
    assert audit(copy)[0]["answer"]["answer"] == expected["answer"]


def test_the_reviewer_cannot_choose_from_a_pipe(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("1\n"))
    assert review.pick({**REQUEST, "kind": "choose", "other": False}) == {"answer": "no"}


def test_a_completed_request_can_disappear_while_the_queue_is_sorted(tmp_path, monkeypatch):
    requests = tmp_path / "requests"
    requests.mkdir()
    completed = requests / ("a" * 32 + ".json")
    pending = requests / ("b" * 32 + ".json")
    item = {"id": pending.stem}
    pending.write_text(json.dumps(item), encoding="utf-8")
    # A directory listing can include a file already removed by the command.
    monkeypatch.setattr(Path, "glob", lambda self, pattern: iter([completed, pending]))
    assert review.waiting(tmp_path) == [(pending.stem, item)]


def test_review_warns_about_publication():
    assert "  This makes the value public" in review.describe(REQUEST | {"publish": True})
    assert "  This makes the value public" not in review.describe(REQUEST)


@pytest.mark.parametrize("fields", [{}, {"publish": 1}, {"publish": "true"}, {"publish": None}])
def test_review_rejects_invalid_publication(tmp_path, monkeypatch, capsys, fields):
    request = {k: v for k, v in REQUEST.items() if k != "publish"} | fields
    queue = tmp_path / "queue"
    requests = queue / "requests"
    requests.mkdir(parents=True)
    name = request["id"] + ".json"
    (requests / name).write_text(json.dumps(request), encoding="utf-8")

    def stop(seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(review.time, "sleep", stop)
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("asked about an invalid request"))
    assert review.main(["review.py", str(queue)]) == 0
    assert json.loads((queue / "answers" / name).read_text(encoding="utf-8")) == {"answer": "no"}
    assert "answered no: missing or invalid publish flag" in capsys.readouterr().out
