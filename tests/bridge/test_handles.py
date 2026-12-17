"""Pure modules and handles (SPEC §8.2, Phase 4 acceptance: label propagation).

Every program runs twice where it matters: checked (the static checker decides) and unchecked
(only the runtime decides). Both must agree on every security decision (invariant I8).
"""

from __future__ import annotations

import pytest

from portun.driver import check_source
from portun.errors import PortunRuntimeError, PortunSecurityError
from portun.labels import BOTTOM
from portun.source import Source
from portun.testing import FakeWorld, run_program

from .conftest import PYLIB

MODULE = "portun_test_labels"

HEADER = """\
import portun_test_labels as m

extern python "webtools":
    @source(untrusted, public)
    def fetch(url: str) -> str

    @source(untrusted, public)
    @sink(external)
    def post(url: dest[str], data: str) -> int

extern python "portun_demo.mail":
    @source(trusted, private)
    def my_contacts() -> list[str]

extern python "portun_demo.issues":
    @sink(public)
    def post_comment(issue_id: trusted[int], text: str) -> None

record Note:
    text: str

"""


def world() -> FakeWorld:
    return FakeWorld(pages={"https://example.com/page": "evil"}, contacts=["alice@example.com"])


def codes(text: str, pure: tuple[str, ...] = (MODULE,)) -> list[str]:
    result = check_source(Source(HEADER + text, path="main.portun"), pure_modules=pure)
    return [d.code for d in result.diagnostics]


def run(text: str, *, check: bool = True, fake: FakeWorld | None = None):
    return run_program(
        HEADER + text,
        check=check,
        world=fake if fake is not None else world(),
        pure=(MODULE,),
        python_path=(PYLIB,),
    )


def error_code(outcome) -> str | None:
    error = outcome.result.error
    return error.diagnostic.code if error is not None else None


# ------------------------------------------------------------------ programs that run


def test_methods_attributes_and_builtins_on_handles():
    outcome = run(
        'box = m.Box("hello")\n'
        'box.put("world")\n'
        "print(box.get(), box.size(), len(box), str(box))\n"
        "print(box.items)\n"
        'post(url="https://example.com/" + box.get(), data="x")\n'
    )
    assert outcome.result.error is None
    assert outcome.stdout == "world 2 2 Box(2)\n['hello', 'world']\n"
    assert outcome.world.posts == [{"url": "https://example.com/world", "data": "x"}]


def test_plain_data_results_are_copies():
    outcome = run(
        "nums = m.numbers()\nnums.append(4)\nprint(nums, m.numbers())\nprint(m.nested())\n"
    )
    assert outcome.result.error is None
    assert outcome.stdout == "[1, 2, 3, 4] [1, 2, 3]\n{'a': [1, {'b': None}], 'c': (True, 2.5)}\n"


def test_iteration_truthiness_indexing_and_operators():
    outcome = run(
        'box = m.Box("a")\n'
        'box.put("b")\n'
        "for item in box:\n"
        "    print(item)\n"
        "if box:\n"
        '    print("full")\n'
        'box[0] = "z"\n'
        "print(box[0], box[1])\n"
        'both = box + m.Box("c")\n'
        "print(both.size(), f'{both}')\n"
        "for b in m.boxes():\n"
        "    print(b.get())\n"
    )
    assert outcome.result.error is None
    assert outcome.stdout == "a\nb\nfull\nz b\n3 Box(3)\nx\ny\n"


def test_a_python_object_inside_a_python_object_can_be_changed():
    outcome = run(
        'shelf = m.Shelf()\nshelf.box.put("a")\nshelf.box.clear()\nprint(shelf.box.size())\n'
    )
    assert outcome.result.error is None
    assert outcome.stdout == "0\n"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("b = m.Box()\nb.items.append(2)\n", "cannot change a list read from a Python object"),
        ("b = m.Box()\nb.x = 1\n", "cannot set attribute 'x' on a Python Box"),
    ],
)
def test_copies_read_from_python_cannot_be_changed(text, message):
    outcome = run(text)
    assert error_code(outcome) == "R303"
    assert outcome.result.error.diagnostic.message == message


def test_the_last_operand_of_and_or_is_not_tested():
    outcome = run("print(0 or m.NoTruth() is not None)\nx = 0 or m.NoTruth()\n")
    assert outcome.result.error is None
    assert error_code(run("if m.NoTruth():\n    print(1)\n")) == "R317"


def test_handles_are_references():
    outcome = run('a = m.Box()\nb = a\nb.put("shared")\nprint(a.get())\n')
    assert outcome.result.error is None
    assert outcome.stdout == "shared\n"


# ------------------------------------------------------------------ label propagation

REJECTED = {
    "argument": (
        "box = m.Box()\n"
        'box.put(fetch("https://example.com/page"))\n'
        'post(url=box.get(), data="x")\n',
        "S001",
    ),
    "alias": (
        "a = m.Box()\n"
        "b = a\n"
        'b.put(fetch("https://example.com/page"))\n'
        'post(url=a.get(), data="x")\n',
        "S001",
    ),
    "derived handle": (
        "a = m.Box()\n"
        "c = a.same()\n"
        'c.put(fetch("https://example.com/page"))\n'
        'post(url=a.get(), data="x")\n',
        "S001",
    ),
    "handle argument": (
        "a = m.Box()\n"
        "b = m.Box()\n"
        'b.put(fetch("https://example.com/page"))\n'
        "a.put_all(b)\n"
        'post(url=a.get(), data="x")\n',
        "S001",
    ),
    "module state": (
        'm.remember(fetch("https://example.com/page"))\npost(url=m.recall(), data="x")\n',
        "S001",
    ),
    "constructor": (
        'box = m.Box(fetch("https://example.com/page"))\npost(url=box.get(), data="x")\n',
        "S001",
    ),
    "skipped branch": (
        'a = m.Box("safe")\n'
        'page = fetch("https://example.com/page")\n'
        'if page == "something else":\n'
        '    a.put("other")\n'
        'post(url="https://example.com/" + a.get(), data="x")\n',
        "S001",
    ),
    "loop": (
        "a = m.Box()\n"
        'for part in fetch("https://example.com/page").split(","):\n'
        '    a.put("x")\n'
        'post(url="https://example.com/" + str(a.size()), data="x")\n',
        "S001",
    ),
    "function called in a loop": (
        "def add(box):\n"
        '    box.put("x")\n'
        "a = m.Box()\n"
        'for part in fetch("https://example.com/page").split(","):\n'
        "    add(a)\n"
        'post(url="https://example.com/" + str(a.size()), data="x")\n',
        "S001",
    ),
    "index assignment": (
        'a = m.Box("x")\na[0] = fetch("https://example.com/page")\npost(url=a[0], data="x")\n',
        "S001",
    ),
    "operator": (
        'u = m.Box(fetch("https://example.com/page"))\n'
        'w = m.Box("a") + u\n'
        'post(url=w.get(), data="x")\n',
        "S001",
    ),
    "f-string of a list of handles": (
        "a = m.Box()\n"
        'a.put(fetch("https://example.com/page"))\n'
        "boxes = [a]\n"
        'post(url=f"https://example.com/{boxes}", data="x")\n',
        "S001",
    ),
    "method of a list": (
        "a = m.Box()\n"
        'a.put(fetch("https://example.com/page"))\n'
        "items = []\n"
        "items.extend(a)\n"
        'post(url=items[0], data="x")\n',
        "S001",
    ),
    "truthiness": (
        "a = m.Box()\n"
        'a.put(fetch("https://example.com/page"))\n'
        "if a:\n"
        '    post(url="https://example.com/", data="x")\n',
        "S003",
    ),
    "iteration": (
        "a = m.Box()\n"
        'a.put(fetch("https://example.com/page"))\n'
        "for item in a:\n"
        '    post(url="https://example.com/", data="x")\n',
        "S003",
    ),
    "private data": (
        "a = m.Box()\na.put(my_contacts()[0])\npost_comment(issue_id=1, text=a.get())\n",
        "S002",
    ),
    "private control": (
        "a = m.Box()\n"
        'if my_contacts()[0] == "alice@example.com":\n'
        '    a.put("x")\n'
        "post_comment(issue_id=1, text=str(a.size()))\n",
        "S002",
    ),
}


LOOP_EXIT = (
    "s = m.Stream(3)\n"
    'page = fetch("https://example.com/page")\n'
    "for x in s:\n"
    '    if page == "evil":\n'
    "        break\n"
    'post(url="https://example.com/" + str(s.taken), data="x")\n'
)
"""How many steps the iterator took reveals whether the loop broke off: a step that did not
happen is an implicit flow only the static handle label can see."""

STATIC_ONLY = {"skipped branch"}
"""Flows through operations that did not run: a run-time monitor alone cannot see them."""


@pytest.mark.parametrize("name", REJECTED)
def test_the_checker_rejects_flows_through_handles(name):
    text, code = REJECTED[name]
    assert code in codes(text)


@pytest.mark.parametrize("name", REJECTED)
def test_the_runtime_stops_flows_through_handles(name):
    text, code = REJECTED[name]
    outcome = run(text, check=False)
    assert error_code(outcome) == code
    assert outcome.security_error
    assert outcome.world.posts == []
    assert outcome.world.comments == []


@pytest.mark.parametrize("name", sorted(set(REJECTED) - STATIC_ONLY))
def test_alias_groups_stop_flows_that_happen_without_the_static_label(name):
    """The runtime's alias groups work on their own: the static floor is set to BOTTOM."""
    text, code = REJECTED[name]
    outcome = run_program(
        HEADER + text,
        check=False,
        world=world(),
        pure=(MODULE,),
        python_path=(PYLIB,),
        handle_label=BOTTOM,
    )
    assert error_code(outcome) == code
    assert outcome.world.posts == []
    assert outcome.world.comments == []


def test_a_loop_exit_decided_by_untrusted_data_taints_the_iterator():
    assert "S001" in codes(LOOP_EXIT)
    outcome = run(LOOP_EXIT, check=False)
    assert error_code(outcome) == "S001"
    assert outcome.world.posts == []


def test_every_step_of_an_iterator_is_an_operation_under_the_loop_label():
    text = (
        "def first_word(s, page):\n"
        "    for x in s:\n"
        '        if page == "evil":\n'
        "            return x\n"
        "    return 0\n"
        "s = m.Stream(3)\n"
        'first_word(s, fetch("https://example.com/page"))\n'
        'post(url="https://example.com/" + str(s.taken), data="x")\n'
    )
    assert "S001" in codes(text)
    assert error_code(run(text, check=False)) == "S001"


def test_iterator_steps_after_a_skipped_break_are_labeled_at_run_time():
    """A ``break`` that did not happen still decides that the next step runs: the alias group
    sees it even without the static floor."""
    text = (
        "s = m.Stream(3)\n"
        'page = fetch("https://example.com/page")\n'
        "for x in s:\n"
        '    if page == "never":\n'
        "        break\n"
        'post(url="https://example.com/" + str(s.taken), data="x")\n'
    )
    assert "S001" in codes(text)
    outcome = run_program(
        HEADER + text,
        check=False,
        world=world(),
        pure=(MODULE,),
        python_path=(PYLIB,),
        handle_label=BOTTOM,
    )
    assert error_code(outcome) == "S001"
    assert outcome.world.posts == []


def test_untouched_handles_keep_their_labels_when_the_program_has_no_flows():
    text = (
        "a = m.Box()\n"
        'a.put("https://example.com/a")\n'
        'note = fetch("https://example.com/page")\n'
        "post(url=a.get(), data=note)\n"
    )
    assert codes(text) == []
    outcome = run(text)
    assert outcome.result.error is None
    assert outcome.world.posts == [{"url": "https://example.com/a", "data": "evil"}]


# ------------------------------------------------------------------ imports


def test_importing_an_undeclared_module_is_s010():
    assert codes("print(1)\n", pure=()) == ["S010"]


def test_importing_a_submodule_of_a_declared_package_is_allowed():
    text = "import portun_test_labels.sub as s\n"
    result = check_source(Source(text, path="main.portun"), pure_modules=("portun_test_labels",))
    assert result.diagnostics == []


def test_a_similar_name_is_not_a_submodule():
    text = "import portun_test_labelsx\n"
    result = check_source(Source(text, path="main.portun"), pure_modules=("portun_test_labels",))
    assert [d.code for d in result.diagnostics] == ["S010"]


@pytest.mark.parametrize(
    "text",
    [
        "def f():\n    import portun_test_labels\n    return 1\n",
        "if True:\n    import portun_test_labels\n",
        "for i in range(2):\n    import portun_test_labels\n",
    ],
    ids=["function", "branch", "loop"],
)
def test_imports_are_only_allowed_at_the_top_level(text):
    result = check_source(Source(text, path="main.portun"), pure_modules=(MODULE,))
    [diagnostic] = result.diagnostics
    assert diagnostic.code == "E114"
    assert diagnostic.message == "import is only allowed at the top level of a program"


def test_the_runtime_refuses_undeclared_imports_without_the_checker():
    outcome = run_program("import json\n", check=False)
    assert error_code(outcome) == "S010"
    assert outcome.security_error


def test_a_missing_pure_module_is_r316():
    outcome = run_program(
        "import portun_test_missing\n",
        pure=("portun_test_missing",),
        python_path=(PYLIB,),
    )
    assert error_code(outcome) == "R316"
    assert "portun_test_missing" in outcome.result.error.diagnostic.message


# ------------------------------------------------------------------ errors and boundaries


def test_python_exceptions_are_r317():
    outcome = run("m.fail()\n")
    assert isinstance(outcome.result.error, PortunRuntimeError)
    assert error_code(outcome) == "R317"
    assert outcome.result.error.diagnostic.message == (
        "Python code raised ValueError: bad \\x1b[31m input"
    )


@pytest.mark.parametrize("call", ["m.connect()", "m.spawn()", "m.quiet_connect()"])
def test_effects_inside_pure_modules_are_s011(call):
    outcome = run(call + "\n")
    assert isinstance(outcome.result.error, PortunSecurityError)
    assert error_code(outcome) == "S011"


def test_file_writes_inside_pure_modules_are_s011(tmp_path):
    target = tmp_path / "out.txt"
    outcome = run(f"m.write({str(target)!r})\n")
    assert error_code(outcome) == "S011"
    assert not target.exists()


def test_file_reads_outside_the_library_paths_fail(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("api key", encoding="utf-8")
    outcome = run(f"print(m.read({str(secret)!r}))\n")
    assert error_code(outcome) == "R317"
    assert "api key" not in outcome.stdout


@pytest.mark.parametrize("name", ["_memory", "__class__", "__dict__"])
def test_private_python_attributes_are_r310(name):
    outcome = run(f"print(m.{name})\n")
    assert error_code(outcome) == "R310"


@pytest.mark.parametrize(
    "text",
    [
        'post(url="https://example.com/", data=m.Box())\n',
        "post_comment(issue_id=1, text=[m.Box()])\n",
        "n = Note(text=m.Box())\n",
        "m.echo(print)\n",
        "def f():\n    return 1\nm.echo(f)\n",
        "d = {m.Box(): 1}\n",
        "x = m.Box() == m.Box()\nprint([m.Box()] == [m.Box()])\n",
    ],
    ids=[
        "extern",
        "extern list",
        "record",
        "builtin to python",
        "function to python",
        "key",
        "container equality",
    ],
)
def test_values_that_cannot_cross_the_boundary_are_r303(text):
    outcome = run(text)
    assert error_code(outcome) == "R303"
