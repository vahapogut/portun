"""Every code block in the public docs is executed or checked (SPEC Phase 6).

A ```portun block may be followed by one of:

* an ```output block: the program's exact output (it must run without errors);
* an ```error block: the exact diagnostics, rendered for a file named ``example.portun``;
* a ```text block: output that cannot be produced here (a real model, a broken disk). The
  program must still pass the checker.

A ```portun block with none of these after it must pass the checker; the pure modules of the
nearest ```toml block before it in the same file are declared too, and the lists of its
``[allowlists]`` exist, empty (the files are never read). The MCP servers of that
block are the servers the checker knows (``E219``); before any ```toml block, it knows none
and checks no server name. No MCP server is ever started: a tool answers only in a ``test``
block, from ``extern.script``.

A ```request block makes the ```portun block after it a plan of ``portun plan`` (ADR-0084): the
request is the block's text, the tools file is the nearest ```portun block before it in the
same file whose first line is ``# tools.portun``, and its errors are rendered for a file
named ``plan.portun``. It runs as a generated plan, with rule 5 and the limits.

Other blocks: ```toml is a valid ``portun.toml``; ```json parses (``, ...`` marks an elided
excerpt); ```python in the README is an excerpt of an example program (GitHub cannot
highlight Portun); in ```bash, every ``portun`` command parses with the real CLI, every
``pip install`` extra exists and every ``python <script>`` exists. ```text blocks without a
program are output, checked elsewhere (``test_readme.py``).

Programs run with the extern modules that ship with Portun, the pure modules ``json``,
``math``, ``re`` and ``pathlib``, no model and no person (every approval is denied). A program
with ``test`` blocks runs them as ``portun test`` does: its output is the output of its tests,
and its error is the first failing test's.
"""

from __future__ import annotations

import io
import json
import re
import shlex
import tomllib
from pathlib import Path

import pytest

from portun.allowlists import NamedList, in_memory
from portun.cli import build_parser
from portun.config import PlanLimits, load_config
from portun.diagnostics import render_all
from portun.driver import check_source, run_source
from portun.plan.guard import PlanGuard
from portun.plan.request import Request
from portun.plan.rules import PlanRules, ToolsFile, compose
from portun.runtime.approval import DenyAll
from portun.runtime.audit import MemoryAudit
from portun.runtime.context import ProjectValues, Services
from portun.runtime.mcp import NoMCP
from portun.runtime.python_bridge import PureModules, PythonExterns
from portun.source import Source
from portun.testrunner import run_tests, services_for_tests

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
DOC_FILES = [
    ROOT / "README.md",
    ROOT / "editors" / "vscode" / "README.md",
    *sorted(DOCS.glob("*.md")),
    *sorted((DOCS / "errors").glob("*.md")),
]
PURE = ("json", "math", "re", "pathlib")

FENCE = re.compile(r"^```(\w+)\n(.*?)^```\n", re.DOTALL | re.MULTILINE)
TOOLS_MARK = "# tools.portun\n"
TEST_BLOCK = re.compile(r'^test "', re.MULTILINE)


def run_example(
    program: str, variables: str = "{}", servers: str = "null", where: str = ""
) -> tuple[str, str]:
    """``("output", text)`` for a program that ran without errors, else ``("error", text)``.

    ``variables`` is the ``[vars]`` table of the ``toml`` block before the program, as JSON;
    ``servers`` the names of its ``[mcp]`` servers (``null``: no ``toml`` block yet); its
    ``[allowlists]`` are found by ``where``."""
    source = example_source(program, where)
    rules = plan_rules(where)
    lists = named_lists(where)
    externs, pure = PythonExterns([]), PureModules(PURE, [])
    project = ProjectValues(json.loads(variables), "/home/ada/agent")
    mcp_servers = json.loads(servers)
    if TEST_BLOCK.search(program):
        run = run_tests(
            source,
            make_services=lambda: services_for_tests(
                externs=externs,
                pure=pure,
                project=project,
                mcp_servers=mcp_servers,
                allowlists=lists,
            ),
        )
        if run.check.errors:
            return "error", render_all(run.check.diagnostics, source)
        for outcome in run.outcomes:
            if not outcome.passed:
                return "error", render_all(outcome.diagnostics, source)
        return "output", "".join(outcome.output for outcome in run.outcomes)
    out = io.StringIO()
    services = Services(
        externs=externs,
        mcp=NoMCP(mcp_servers),
        pure=pure,
        approvals=DenyAll(),
        audit=MemoryAudit(),
        project=project,
        allowlists=lists,
        plan=None if rules is None else PlanGuard(rules, PlanLimits()),
    )
    result = run_source(source, stdout=out, services=services)
    if result.diagnostics:
        assert out.getvalue() == "", "an example that fails must not print anything first"
        return "error", render_all(result.diagnostics, source)
    return "output", out.getvalue()


def blocks() -> list[tuple[str, str, str, str, str, str, str, str]]:
    """``(where, kind, body, next kind, next body, pure modules, [vars] as JSON, [mcp] server
    names as JSON)`` for every fenced block. A ``toml`` block is the configuration of the
    programs after it."""
    found = []
    for doc in DOC_FILES:
        text = doc.read_bytes().decode("utf-8")
        fences = list(FENCE.finditer(text))
        pure, variables, servers, lists = "", "{}", "null", ()
        tools: str | None = None
        for i, block in enumerate(fences):
            kind, body = block.groups()
            previous = fences[i - 1].groups() if i > 0 else ("", "")
            if kind == "toml":
                config = tomllib.loads(body)
                pure = ",".join(config.get("python", {}).get("pure", []))
                variables = json.dumps(config.get("vars", {}), default=str)
                servers = json.dumps(sorted(config.get("mcp", {})))
                lists = tuple(config.get("allowlists", {}))
            following = fences[i + 1].groups() if i + 1 < len(fences) else ("", "")
            line = text.count("\n", 0, block.start()) + 1
            where = f"{doc.relative_to(ROOT).as_posix()}:{line}"
            ALLOWLISTS[where] = lists
            if kind == "portun" and previous[0] == "request":
                if tools is None:
                    raise ValueError(f"{where}: a plan needs a `# tools.portun` block before it")
                PLANS[where] = (previous[1].rstrip("\n"), tools)
            elif kind == "portun" and body.startswith(TOOLS_MARK):
                tools = body
            found.append((where, kind, body, *following, pure, variables, servers))
    return found


ALLOWLISTS: dict[str, tuple[str, ...]] = {}
"""The names in ``[allowlists]`` of the ``toml`` block before each block, by ``where``."""
PLANS: dict[str, tuple[str, str]] = {}
"""``(request, tools file)`` of every ```portun block that is a plan, by ``where``."""


def plan_rules(where: str) -> PlanRules | None:
    """The rules of the plan at ``where``, with no model in ``[llm]``; None for a program."""
    if where not in PLANS:
        return None
    request, tools = PLANS[where]
    return PlanRules(Request.from_argument(request), ToolsFile("tools.portun", tools), None)


def example_source(program: str, where: str) -> Source:
    """The program at ``where``; a plan after the ``use`` line of its tools file."""
    rules = plan_rules(where)
    if rules is None:
        return Source(program, path="example.portun")
    return Source(compose(program, rules.tools), path="plan.portun")


def named_lists(where: str) -> dict[str, NamedList]:
    """The lists of ``[allowlists]`` before the block at ``where``: each exists and is empty."""
    return in_memory({name: [] for name in ALLOWLISTS.get(where, ())})


BLOCKS = blocks()
RESULTS = ("output", "error", "text")
EXAMPLES = [
    (w, body, nk, nb, v, s)
    for w, k, body, nk, nb, _, v, s in BLOCKS
    if k == "portun" and nk in RESULTS
]
CHECKED = [
    (w, body, pure, v, s)
    for w, k, body, nk, _, pure, v, s in BLOCKS
    if k == "portun" and nk not in RESULTS
]


def of_kind(kind: str) -> list[tuple[str, str]]:
    return [(where, body) for where, k, body, *_ in BLOCKS if k == kind]


def test_docs_have_examples():
    assert len(EXAMPLES) >= 10


@pytest.mark.parametrize(
    ("where", "program", "kind", "expected", "variables", "servers"),
    EXAMPLES,
    ids=[e[0] for e in EXAMPLES],
)
def test_doc_example(
    where: str, program: str, kind: str, expected: str, variables: str, servers: str
):
    if where.startswith("docs/errors/R325.md:") and kind == "error":
        # The CLI always stops at E226. Test the second guard independently.
        from portun.testing import run_unchecked

        source = example_source(program, where)
        assert [d.code for d in check_source(source).errors] == ["E226"]
        assert render_all(run_unchecked(source).diagnostics, source) == expected
        return
    if kind == "text":
        check = check_source(
            example_source(program, where),
            pure_modules=PURE,
            variables=json.loads(variables),
            mcp_servers=json.loads(servers),
            allowlists=named_lists(where),
            plan=plan_rules(where),
        )
        assert check.errors == []
        return
    assert run_example(program, variables, servers, where) == (kind, expected)


@pytest.mark.parametrize(
    ("where", "program", "pure", "variables", "servers"), CHECKED, ids=[c[0] for c in CHECKED]
)
def test_doc_program_passes_the_checker(
    where: str, program: str, pure: str, variables: str, servers: str
):
    declared = PURE + tuple(name for name in pure.split(",") if name)
    check = check_source(
        example_source(program, where),
        pure_modules=declared,
        variables=json.loads(variables),
        mcp_servers=json.loads(servers),
        allowlists=named_lists(where),
        plan=plan_rules(where),
    )
    assert check.errors == []


@pytest.mark.parametrize(("where", "body"), of_kind("toml"), ids=[c[0] for c in of_kind("toml")])
def test_doc_toml_is_a_valid_configuration(where: str, body: str, tmp_path):
    config = tmp_path / "portun.toml"
    config.write_text(body, encoding="utf-8")
    load_config(config)


@pytest.mark.parametrize(("where", "body"), of_kind("json"), ids=[c[0] for c in of_kind("json")])
def test_doc_json_parses(where: str, body: str):
    json.loads(body.replace(", ...", ""))


PYTHON = of_kind("python")


@pytest.mark.parametrize(("where", "body"), PYTHON, ids=[c[0] for c in PYTHON])
def test_doc_python_block_is_an_excerpt_of_an_example(where: str, body: str):
    assert where.startswith("README.md:"), "use ```portun outside the README"
    excerpt = [_code(line) for line in body.splitlines()]
    for program in (ROOT / "examples").rglob("*.portun"):
        lines = [_code(line) for line in program.read_text(encoding="utf-8").splitlines()]
        if any(lines[i : i + len(excerpt)] == excerpt for i in range(len(lines))):
            return
    pytest.fail(f"{where}: not an excerpt of a program in examples/")


def _code(line: str) -> str:
    return re.sub(r"\s+#.*$", "", line).rstrip()


BASH = [
    (where, line.split("  #", 1)[0].strip())
    for where, body in of_kind("bash")
    for line in body.splitlines()
    if line.strip() and not line.lstrip().startswith("#")
]


@pytest.mark.parametrize(("where", "command"), BASH, ids=[f"{w} {c}" for w, c in BASH])
def test_doc_command_is_real(where: str, command: str):
    words = shlex.split(command)
    if words[0] == "portun":
        build_parser().parse_args(words[1:])
    elif words[:4] == ["python", "-m", "pip", "install"] and "-e" in words:
        extras = re.fullmatch(r"\.(?:\[([\w,]+)\])?", words[-1])
        assert extras is not None, command
        declared = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        optional = declared["project"]["optional-dependencies"]
        assert set(filter(None, (extras.group(1) or "").split(","))) <= set(optional)
    elif words[0] == "python" and words[1].endswith(".py"):
        assert (ROOT / words[1]).is_file(), command
    elif words[:2] == ["pip", "install"]:
        extras = re.fullmatch(r"portun(?:\[([\w,]+)\])?", words[-1])
        assert extras is not None, command
        declared = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        optional = declared["project"]["optional-dependencies"]
        assert set(filter(None, (extras.group(1) or "").split(","))) <= set(optional)
    elif words[:2] == ["code", "--install-extension"]:
        manifest = json.loads((ROOT / "editors/vscode/package.json").read_text(encoding="utf-8"))
        marketplace_id = f"{manifest['publisher']}.{manifest['name']}"
        assert words[2] == marketplace_id or words[2].endswith(".vsix"), command


def test_the_llm_guide_is_one_short_file_that_covers_every_security_code():
    """SPEC Phase 6: at most 500 lines, teaching the whole language to a model."""
    from portun.diagnostics import ERROR_CODES

    guide = (DOCS / "llm-guide.md").read_text(encoding="utf-8")
    assert len(guide.splitlines()) <= 500
    security = {code for code in ERROR_CODES if code.startswith("S")}
    assert {code for code in security if f"`{code}`" in guide} == security
