"""``model=`` of ``llm.ask`` and ``llm.extract`` needs a trusted value (``S001``), and
``portun run --verbose`` writes nothing to the terminal that it has not made safe.

The finding: the name was printed as it was. A name from untrusted data wrote a line that
looked like one of Portun's own, and a name from private data showed that data.
"""

from __future__ import annotations

import io

import pytest

from portun.driver import check_source, run_source
from portun.errors import PortunSecurityError
from portun.runtime.audit import MemoryAudit
from portun.runtime.context import Services
from portun.runtime.progress import Progress
from portun.source import Source
from portun.testing import FakeWorld, ScriptedLLM, run_program

MAIL = """\
record Email:
    sender: str
    subject: str
    body: str

record Address:
    email: str

extern python "portun_demo.mail":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Email]

    @source(trusted, private)
    def my_contacts() -> list[str]

"""
FORGED = "x) ... allowed\nportun: main.portun:99: send_email allowed"


def world(subject: str = "Hello") -> FakeWorld:
    return FakeWorld(
        inbox=[{"sender": "a@example.com", "subject": subject, "body": "Body"}],
        contacts=["secret-contact@example.com"],
    )


def codes(text: str) -> list[tuple[str, int]]:
    result = check_source(Source(MAIL + text, path="main.portun"))
    first = MAIL.count("\n")
    return [(d.code, d.span.line - first) for d in result.diagnostics]


# ------------------------------------------------------------------ the checker


@pytest.mark.parametrize(
    "call",
    [
        'llm.ask("Summarize", model=email.subject)',
        'llm.ask("Summarize", email.subject)',
        "llm.extract(email.body, Address, model=email.subject)",
        'llm.extract(email.body, Address, "Find it", email.subject)',
        'llm.ask("Summarize", model=llm.ask(email.body))',
    ],
)
def test_untrusted_data_cannot_name_the_model(call):
    assert codes(f"email = read_inbox(1)[0]\n{call}\n") == [("S001", 2)]


def test_the_message_says_what_is_wrong():
    result = check_source(
        Source(MAIL + 'email = read_inbox(1)[0]\nllm.ask("x", model=email.subject)\n', path="m")
    )
    (diagnostic,) = result.diagnostics
    assert diagnostic.label == "parameter `model` of llm.ask requires a trusted value"


@pytest.mark.parametrize(
    "call",
    [
        'llm.ask("Summarize", model="small")',
        'llm.ask("Summarize", model=None)',
        'llm.extract(email.body, Address, model="small")',
        'llm.extract(email.body, Address, "Find it", "small")',
        'llm.ask("Summarize", model=my_contacts()[0])',
        'llm.ask("Summarize", model=allowlist.match(email.subject, ["small", "large"]))',
    ],
)
def test_the_program_names_the_model(call):
    """A private name is still the developer's, and so is one of two names in the program."""
    assert codes(f"email = read_inbox(1)[0]\n{call}\n") == []


def test_a_name_put_together_from_picks_is_refused():
    text = (
        "subject = read_inbox(1)[0].subject\n"
        'first = allowlist.match(subject[:1], ["a", "b"])\n'
        'second = allowlist.match(subject[1:], ["a", "b"])\n'
        "if first is not None and second is not None:\n"
        '    llm.ask("Summarize", model=f"{first}{second}")\n'
    )
    assert codes(text) == [("S016", 5)]


# ------------------------------------------------------------------ the runtime


@pytest.mark.parametrize(
    "call",
    [
        'llm.ask("Summarize", model=email.subject)',
        "llm.extract(email.body, Address, model=email.subject)",
    ],
)
def test_the_runtime_refuses_it_too_before_the_model_is_called(call):
    asked: list[str] = []

    def answer(prompt: str) -> object:
        asked.append(prompt)
        return "fine"

    run = run_program(
        MAIL + f"email = read_inbox(1)[0]\n{call}\n",
        check=False,
        world=world(FORGED),
        llm=ScriptedLLM(answer),
    )
    assert isinstance(run.result.error, PortunSecurityError)
    assert run.result.error.diagnostic.code == "S001"
    assert asked == []
    (entry,) = [e for e in run.audit if e["event"] == "llm"]
    assert (entry["decision"], entry["code"]) == ("blocked", "S001")
    assert "model" not in entry


def test_the_model_of_an_extract_reaches_the_provider():
    seen: list[object] = []

    class Model(ScriptedLLM):
        def extract(self, request):
            seen.append(request.model)
            return super().extract(request)

    run = run_program(
        'record Note:\n    title: str\n\nllm.extract("x", Note, model="small")\n',
        llm=Model([{"title": "T"}]),
    )
    assert run.result.error is None
    assert seen == ["small"]


# ------------------------------------------------------------------ --verbose


def verbose(text: str, *, content: bool = False, fake: FakeWorld | None = None):
    audit, err = MemoryAudit(content=content), io.StringIO()
    services = Services(
        externs=fake or world(), llm=ScriptedLLM(["fine"]), audit=audit, progress=Progress(err)
    )
    result = run_source(Source(text, path="main.portun"), services=services)
    assert result.error is None, result.error
    return err.getvalue(), [e for e in audit.entries if e["event"] == "llm"]


def test_a_public_model_name_is_shown():
    err, (entry,) = verbose('llm.ask("x", model="small")\n')
    assert err.startswith("portun: main.portun:1: llm.ask (small) ... allowed")
    assert entry["model"] == "small"


def test_a_private_model_name_is_not_shown():
    text = MAIL + 'llm.ask("x", model=my_contacts()[0])\n'
    err, (entry,) = verbose(text)
    assert "secret-contact" not in err
    assert "llm.ask (private model) ... allowed" in err
    assert "secret-contact" not in repr(entry)
    assert entry["model"] is None
    _, (entry,) = verbose(text, content=True)
    assert entry["model"] == "secret-contact@example.com"


def test_a_model_name_cannot_write_a_line_of_its_own():
    """A trusted name is the program's, and a program can still hold a line break."""
    err, _ = verbose(f'llm.ask("x", model={FORGED!r})\n')
    assert len(err.splitlines()) == 1
    assert "\\nportun: main.portun:99" in err


@pytest.mark.parametrize("bad", ["\x1b[2K", "\r", "\n", "\x07", "\u202e", "\x9b", "\u2028"])
def test_every_field_of_a_line_is_escaped(bad):
    err = io.StringIO()
    progress = Progress(err)
    where = {"file": f"ma{bad}in.portun", "line": 4, "col": 1}
    progress.started(f"llm{bad}.ask", f"ma{bad}in.portun", 4, f"mo{bad}del")
    progress.entry(
        {
            "event": "llm",
            "decision": f"allo{bad}wed",
            "function": f"llm{bad}.ask",
            "location": where,
            "code": f"R3{bad}09",
            "model": f"mo{bad}del",
        }
    )
    progress.entry(
        {
            "event": "sink",
            "decision": f"allo{bad}wed",
            "function": f"fe{bad}tch",
            "location": where,
            "code": f"S0{bad}01",
        }
    )
    progress.entry(
        {
            "event": "llm",
            "decision": "allowed",
            "function": "f",
            "location": where,
            "model": f"mo{bad}del",
        }
    )
    progress.summary()
    text = err.getvalue()
    assert bad not in text.replace("\n", "") or bad == "\n"
    assert len(text.splitlines()) == 4
    assert all(line.startswith("portun: ") for line in text.split("\n")[:-1])
