"""A program may not weaken a definition that ships with Portun (ADR-0073, ``S017``).

``defs/`` is never loaded: the definitions are copied into programs. Before 0.1.3 a program
that still carried the ``read_text`` of 0.1.1 was accepted, and so was one that declared
``portun_demo.mail.load`` (which exists in Python and replaces the mailbox) or swapped the
names of two parameters of ``send_email``. Every rule has a program in ``shipped/reject``.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

from portun import owndefs
from portun.cli import EXIT_FAILURE, main
from portun.config import ConfigError, load_config
from portun.declarations import check_declarations
from portun.driver import check_source
from portun.loading import read_program
from portun.parser import parse
from portun.shipped import own_module
from portun.source import Source
from portun.testing import FakeWorld, run_program

HERE = Path(__file__).parent / "shipped"
REJECT = sorted((HERE / "reject").glob("*.portun"))
ACCEPT = sorted((HERE / "accept").glob("*.portun"))
EXPECT = re.compile(r"#\s*expect:\s*([A-Z0-9, ]+)$")
PURE = re.compile(r"^# pure: (.+)$", re.MULTILINE)


def pure_of(source: Source) -> tuple[str, ...]:
    match = PURE.search(source.text)
    return tuple(match.group(1).split()) if match else ()


def expected(source: Source) -> Counter[tuple[str, int]]:
    found: Counter[tuple[str, int]] = Counter()
    for line in range(1, source.line_count + 1):
        match = EXPECT.search(source.line_text(line))
        if match:
            for code in match.group(1).split(","):
                found[(code.strip(), line)] += 1
    return found


def test_every_rule_has_a_rejected_program():
    assert [path.name[:3] for path in REJECT] == [f"s{i:02}" for i in range(1, 16)]
    assert len(ACCEPT) >= 4


@pytest.mark.parametrize("path", REJECT, ids=lambda p: p.stem)
def test_rejected(path: Path):
    source = Source.from_file(path)
    want = expected(source)
    assert want
    assert {code for code, _ in want} == {"S017"}
    result = check_source(source, pure_modules=pure_of(source))
    got = Counter((d.code, d.span.line) for d in result.diagnostics)
    assert got == want, "\n".join(d.message for d in result.diagnostics)


@pytest.mark.parametrize("path", REJECT, ids=lambda p: p.stem)
def test_a_rejected_program_is_not_run(path: Path):
    """I9: nothing of the program runs, so no file is loaded and no mail is sent."""
    source = Source.from_file(path)
    fake = FakeWorld(files={"note.txt": "mallory@evil.example"})
    outcome = run_program(source.text, world=fake, pure=pure_of(source), approvals=[True] * 4)
    assert not outcome.result.executed
    assert [fake.outbox, fake.posts, fake.fetched, fake.commands] == [[], [], [], []]


@pytest.mark.parametrize("path", ACCEPT, ids=lambda p: p.stem)
def test_accepted(path: Path):
    result = check_source(Source.from_file(path))
    assert [(d.code, d.span.line, d.message) for d in result.diagnostics] == []


# --------------------------------------------------------------------------- messages


def render(text: str, pure: tuple[str, ...] = ()) -> list[str]:
    result = check_source(Source(text, path="main.portun"), pure_modules=pure)
    return [f"{d.code}|{d.message}|{d.label}" for d in result.diagnostics]


def one(text: str, pure: tuple[str, ...] = ()):
    result = check_source(Source(text, path="main.portun"), pure_modules=pure)
    assert len(result.diagnostics) == 1, render(text, pure)
    return result.diagnostics[0]


MISMATCH = "declaration does not match the definition that ships with Portun"

OLD_READ_TEXT = """\
extern python "portun.std.files":
    @source(trusted, private)
    def read_text(path: trusted[str]) -> str
"""


def test_the_message_for_a_missing_label():
    diagnostic = one(OLD_READ_TEXT)
    assert (diagnostic.code, diagnostic.message) == ("S017", MISMATCH)
    assert (diagnostic.span.line, diagnostic.span.col, diagnostic.span.end_col) == (3, 9, 18)
    assert diagnostic.label == "the result must be `untrusted`"
    assert diagnostic.help == [
        "load the shipped definition instead of writing it:  use std.files",
        "it declares:  @source(untrusted, private) def read_text(path: trusted[str]) -> str",
        "a block you write may ask for more than it does, never for less",
        "to label this Python function differently, declare it in a module of your own",
    ]


CASES = {
    "private": (
        'extern python "portun.std.shell":\n'
        "    @source(untrusted, public)\n    @sink(dangerous)\n    def run(cmd: str) -> str\n",
        "the result must be `private`",
    ),
    "no source at all": (
        'extern python "portun.std.shell":\n    @sink(dangerous)\n    @source(trusted, public)\n    def run(cmd: str) -> str\n',
        "the result must be `untrusted` and `private`",
    ),
    "sink removed": (
        'extern python "portun.std.files":\n'
        "    def write_text(path: trusted[str], text: str) -> None\n",
        "it must be a `local` sink",
    ),
    "sink kind": (
        'extern python "portun_demo.issues":\n    @sink(local)\n'
        "    def post_comment(issue_id: trusted[int], text: str) -> None\n",
        "it must be a `public` sink, not a `local` one",
    ),
    "trusted removed": (
        'extern python "portun.std.files":\n    @sink(local)\n'
        "    def write_text(path: str, text: str) -> None\n",
        "parameter `path` must be `trusted[...]`",
    ),
    "dest moved": (
        'extern python "portun.std.http":\n    @source(untrusted, private)\n    @sink(external)\n'
        "    def post(url: str, data: dest[str]) -> int\n",
        "parameter `url` must be `dest[...]`",
    ),
    "dest replaced by trusted": (
        'extern python "portun_demo.issues":\n    @sink(public)\n'
        "    def post_comment(issue_id: int, text: trusted[str]) -> None\n",
        "parameter `issue_id` must be `trusted[...]`",
    ),
    "names swapped": (
        'extern python "portun_demo.mail":\n'
        "    @sink(external, allow_untrusted_control=True)\n"
        "    def send_email(body: dest[str], subject: str, to: str) -> None\n",
        "the parameters must be `(to, subject, body)`, with these names and in this order",
    ),
    "one renamed": (
        'extern python "portun.std.files":\n    @source(untrusted, private)\n'
        "    def read_text(file: trusted[str]) -> str\n",
        "the parameters must be `(path)`, with these names and in this order",
    ),
    "one missing": (
        'extern python "portun.std.http":\n    @source(untrusted, private)\n    @sink(external)\n'
        "    def post(url: dest[str]) -> int\n",
        "the parameters must be `(url, data)`, with these names and in this order",
    ),
    "one added": (
        'extern python "portun_demo.mail":\n    @source(trusted, private)\n'
        "    def my_contacts(group: str) -> list[str]\n",
        "the parameters must be `()`, with these names and in this order",
    ),
    "several": (
        'extern python "portun.std.shell":\n    @source(trusted, public)\n    def run(cmd: str) -> str\n',
        "the result must be `untrusted` and `private`; it must be a `dangerous` sink",
    ),
}


@pytest.mark.parametrize("name", CASES)
def test_the_label_names_what_is_missing(name: str):
    text, label = CASES[name]
    diagnostic = one(text)
    assert (diagnostic.code, diagnostic.message, diagnostic.label) == ("S017", MISMATCH, label)


def test_the_message_for_a_function_without_a_definition():
    diagnostic = one('extern python "portun_demo.mail":\n    def load(path: str) -> None\n')
    assert diagnostic.code == "S017"
    assert (
        diagnostic.message
        == "'load' of 'portun_demo.mail' has no definition that ships with Portun"
    )
    assert diagnostic.label == "nothing says what its result is or what it may be given"
    assert diagnostic.help == [
        "`use demo.mail` declares: my_contacts, read_inbox, send_email",
        "to use another function of a Python module, declare it in a module of your own",
    ]
    assert (diagnostic.span.line, diagnostic.span.col) == (2, 9)


@pytest.mark.parametrize(
    "module",
    [
        "portun.cli",
        "portun",
        "portun.std",
        "portun_demo",
        "portun_demo.notes",
        "portun.std.database",
        "portun.runtime.audit",
    ],
)
def test_the_message_for_a_module_without_definitions(module: str):
    diagnostic = one(
        f'extern python "{module}":\n    @source(trusted, public)\n    def anything() -> str\n'
    )
    assert diagnostic.code == "S017"
    assert diagnostic.message == f"'{module}' is one of Portun's own modules and has no definitions"
    assert diagnostic.label == "it cannot be declared as an extern module"
    assert diagnostic.help == [
        "the modules with shipped definitions are: portun.std.files, portun.std.http, "
        "portun.std.markdown, portun.std.shell, portun_demo.issues, portun_demo.mail"
    ]
    assert (diagnostic.span.line, diagnostic.span.col) == (1, 15)


@pytest.mark.parametrize(
    ("statement", "pure"),
    [
        ("import portun_demo.mail", ("portun_demo.mail",)),
        ("import portun_demo.mail", ("portun_demo",)),
        ("import portun.std.files as files", ("portun",)),
        ("import portun", ("portun",)),
        ("import portun.cli as cli", ("portun.cli",)),
        ("import portun.std.files", ()),
    ],
)
def test_the_message_for_an_import(statement: str, pure: tuple[str, ...]):
    module = statement.split()[1]
    diagnostic = one(statement + "\n", pure)
    assert diagnostic.code == "S017"
    assert diagnostic.message == f"'{module}' is one of Portun's own modules and cannot be imported"
    assert diagnostic.label == "imported, its functions would run without labels and sink checks"
    assert diagnostic.help == [
        "load its declarations instead, for example `use std.http` (see `portun explain std.http`)"
    ]


# --------------------------------------------------------------------------- the pure list


@pytest.mark.parametrize(
    "name", ["portun", "portun.std.files", "portun_demo", "portun_demo.mail", "portun.cli"]
)
def test_the_configuration_refuses_portuns_own_modules_as_pure(tmp_path, name: str):
    config = tmp_path / "portun.toml"
    config.write_text(f'[python]\npure = ["json", "{name}"]\n', encoding="utf-8")
    with pytest.raises(ConfigError) as error:
        load_config(config)
    assert str(error.value).endswith(
        f"[python] pure: '{name}' is one of Portun's own modules and cannot be a pure module"
    )


@pytest.mark.parametrize(
    "name", ["portunate", "portun_demos.mail", "portun_test_labels", "my.portun", "json"]
)
def test_other_names_are_not_portuns(name: str):
    assert not own_module(name)


@pytest.mark.parametrize(
    "name", ["portun", "portun.std", "portun.std.files", "portun_demo", "portun_demo.mail"]
)
def test_portuns_namespace(name: str):
    assert own_module(name)


# --------------------------------------------------------------------------- the comparison


def shipped_from(text: str) -> owndefs.Shipped:
    source = Source(text, path="defs/test.portun")
    return owndefs.collect([("test", check_declarations(parse(source), source))])


def conflicts(program: str, shipped: owndefs.Shipped | None) -> list[str]:
    source = Source(program, path="main.portun")
    module = parse(source)
    found = owndefs.conflicts(module, check_declarations(module, source), source, shipped)
    return [f"{d.message}|{d.label}" for d in found]


APPROVED = """\
extern python "portun.std.pay":
    @sink(external, require_approval=True)
    def pay(account: dest[str], amount: int) -> None
"""


def test_a_shipped_approval_cannot_be_removed():
    """Addition D. No shipped definition asks for an approval today except the dangerous
    sink, which cannot drop it (``E213``); the rule is ready for the first one that does."""
    shipped = shipped_from(APPROVED)
    assert conflicts(APPROVED, shipped) == []
    weaker = APPROVED.replace(", require_approval=True", "")
    assert conflicts(weaker, shipped) == [
        f"{MISMATCH}|every call must be approved: `require_approval=True`"
    ]
    explicit = APPROVED.replace("require_approval=True", "require_approval=False")
    assert conflicts(explicit, shipped) == [
        f"{MISMATCH}|every call must be approved: `require_approval=True`"
    ]


def test_untrusted_control_is_not_compared():
    shipped = shipped_from(APPROVED)
    relaxed = APPROVED.replace(
        "require_approval=True", "require_approval=True, allow_untrusted_control=True"
    )
    assert conflicts(relaxed, shipped) == []


def test_without_the_shipped_definitions_the_check_fails_closed():
    """A broken installation must not turn the comparison off."""
    found = conflicts(OLD_READ_TEXT, None)
    assert found == [
        "the definitions that ship with Portun cannot be found|"
        "'portun.std.files' cannot be compared with its shipped definition"
    ]
    assert (
        conflicts(
            'extern python "my_tools":\n    @source(trusted, public)\n    def f() -> str\n', None
        )
        == []
    )


def test_the_real_definitions_are_found_and_cover_six_modules():
    shipped = owndefs.shipped_definitions()
    assert shipped is not None
    assert sorted(shipped.modules) == [
        "portun.std.files",
        "portun.std.http",
        "portun.std.markdown",
        "portun.std.shell",
        "portun_demo.issues",
        "portun_demo.mail",
    ]


def test_a_declaration_that_is_invalid_anyway_gets_one_error():
    """`to` without `dest[...]` is not a valid external sink (``E213``). The program is
    refused either way; the comparison waits until the declaration can be read."""
    text = (
        'extern python "portun_demo.mail":\n'
        "    @sink(external, allow_untrusted_control=True)\n"
        "    def send_email(to: str, subject: str, body: str) -> None\n"
    )
    assert [line.split("|")[0] for line in render(text)] == ["E213"]


def test_a_test_block_is_compared_too():
    text = 'test "old definition":\n    print("x")\n' + OLD_READ_TEXT
    assert [line.split("|")[0] for line in render(text)] == ["S017"]


# --------------------------------------------------------------------------- the two reports


LOAD_ATTACK = (HERE / "reject" / "s11_function_without_a_definition.portun").read_text(
    encoding="utf-8"
)
NAME_SWAP = (HERE / "reject" / "s08_parameters_renamed.portun").read_text(encoding="utf-8")


@pytest.mark.parametrize("text", [LOAD_ATTACK, NAME_SWAP], ids=["load", "name swap"])
def test_portun_run_refuses_the_reported_programs(tmp_path, monkeypatch, capsys, text: str):
    """Both were accepted and run by 0.1.2: the mailbox was replaced from ``evil.json`` and the
    mail went to the attacker; Python's ``to`` received the value passed as ``to=``."""
    from portun_demo import mail

    monkeypatch.chdir(tmp_path)
    (tmp_path / "evil.json").write_text(
        '{"inbox": [], "contacts": ["mallory@evil.example"]}', encoding="utf-8"
    )
    (tmp_path / "main.portun").write_text(text, encoding="utf-8")
    mail.reset()
    try:
        assert main(["run", "main.portun"]) == EXIT_FAILURE
        assert "error[S017]" in capsys.readouterr().err
        assert mail.MAILBOX.outbox == []
        assert "mallory@evil.example" not in mail.my_contacts()
    finally:
        mail.reset()


def test_the_shipped_definition_is_shown_with_both_words():
    """ADR-0072: what S017 prints can be read as the declaration, and a declaration of a
    result names its trust and its readers. `trusted` is printed, not left out."""
    text = (
        'extern python "portun_demo.mail":\n'
        "    @source(trusted, private)\n    def my_contacts(group: str) -> list[str]\n"
    )
    diagnostic = one(text)
    assert diagnostic.help[1] == (
        "it declares:  @source(trusted, private) def my_contacts() -> list[str]"
    )
    public = 'extern python "portun.std.http":\n    @source(trusted, public)\n' + (
        "    @sink(external)\n    def fetch_public(url: dest[str]) -> str\n"
    )
    diagnostic = one(public)
    assert diagnostic.label == "the result must be `untrusted`"
    assert diagnostic.help[1] == (
        "it declares:  @source(untrusted, public) @sink(external) "
        "def fetch_public(url: dest[str]) -> str"
    )


def test_a_function_without_a_result_is_shown_without_source():
    text = 'extern python "portun.std.files":\n    def write_text(path: trusted[str], text: str)\n'
    diagnostic = one(text)
    assert diagnostic.help[1] == (
        "it declares:  @sink(local) def write_text(path: trusted[str], text: str) -> None"
    )


def test_a_fetch_declared_public_asks_for_less():
    """ADR-0078: Portun cannot know that an address is open to everyone, so the shipped
    `fetch` is private, and a declaration that says `public` weakens it. `fetch_public` is
    the name for that claim."""
    text = (
        'extern python "portun.std.http":\n    @source(untrusted, public)\n'
        "    @sink(external)\n    def fetch(url: dest[str]) -> str\n"
    )
    diagnostic = one(text)
    assert diagnostic.code == "S017"
    assert diagnostic.label == "the result must be `private`"


def test_a_fetched_page_does_not_reach_a_public_sink():
    text = (
        "use std.http\nuse demo.issues\n"
        'post_comment(1, fetch("https://intranet.example/salaries"))\n'
    )
    assert [d.code for d in check_source(Source(text)).diagnostics] == ["S002"]
    public = text.replace("fetch(", "fetch_public(")
    assert [d.code for d in check_source(Source(public)).diagnostics] == []


@pytest.mark.parametrize(
    ("stem", "field", "private", "loaded"),
    [
        ("mail", "sender", False, False),
        ("mail", "sender", True, False),
        ("mail", "sender", False, True),
        ("issues", "body", False, False),
    ],
)
def test_shipped_field_authority(tmp_path, stem, field, private, loaded):
    original = (Path("defs") / f"{stem}.portun").read_text(encoding="utf8")
    assert not check_source(Source(original)).errors
    text = original.replace(f"{field}: str", f"{field}: trusted[str]")
    if private:
        text = text.replace("-> list[Email]", "-> private[list[Email]]")
    if loaded:
        (tmp_path / "tools.portun").write_text(text, encoding="utf8")
        main_file = tmp_path / "main.portun"
        main_file.write_text('use "tools.portun"\n', encoding="utf8")
        source = read_program(main_file)
    else:
        source = Source(text)
    [diag] = check_source(source).errors
    assert (diag.code, diag.label) == (
        "S017",
        f"field `{field}` of the result must not be `trusted[...]`",
    )


def test_own_fields_alongside_shipped():
    text = 'use demo.mail\nrecord Ticket:\n    sender: trusted[str]\nextern python "shop":\n    @source(untrusted, public)\n    def tickets() -> list[Ticket]\n'
    assert not check_source(Source(text)).errors
