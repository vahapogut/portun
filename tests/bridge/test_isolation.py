"""Process isolation for pure modules (``[python] isolation = "process"``, ADR-0061).

The worker process gives the same answers as the in-process window: every program below runs
in both modes and must print the same output and stop with the same error. On top of that, a
worker that dies or lies makes the run fail closed, objects never cross between runs, and the
sandbox command (bubblewrap) is built with no network, no writable mount and no environment.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from portun.driver import run_source
from portun.runtime.context import Services
from portun.runtime.isolation import (
    IsolationUnavailable,
    ProcessModules,
    bubblewrap_command,
    require_bubblewrap,
)
from portun.runtime.python_bridge import PureModules
from portun.runtime.values import Fault, Group
from portun.source import Source
from portun.testing import run_program, unsandboxed

from .conftest import PYLIB

PURE = ("json", "re", "math", "datetime", "decimal", "portun_test_labels")

PROGRAMS = {
    "json": """\
import json
print(json.dumps({"a": [1, 2, (3, 4)], "b": None}))
d = json.loads('{"x": [1, 2.5, null, true]}')
print(d["x"], type(d["x"][1]))
""",
    "regular expressions": """\
import re
p = re.compile("a(b+)")
m = p.match("abbbc")
print(m.group(1), m.span())
for found in re.finditer("[0-9]+", "a1b22c333"):
    print(found.group(0))
""",
    "math": """\
import math
print(math.sqrt(16.0), math.pi > 3, math.floor(2.7))
""",
    "operators on objects": """\
import datetime
d = datetime.date(2024, 1, 2)
print(f"{d:%Y}", d.isoformat(), repr(d))
print((d - datetime.date(2024, 1, 1)).days, d > datetime.date(2023, 1, 1))
print((-datetime.timedelta(days=1)).days)
""",
    "conversions": """\
import decimal
x = decimal.Decimal("2.5")
print(float(x), int(decimal.Decimal("7")), str(x))
""",
    "objects with state": """\
import portun_test_labels as m
b = m.Box("x")
b.put("y")
print(b.get(), len(b), b.size())
b[0] = "z"
print(b[0], "z" in b)
if b:
    print("a box is true")
m.remember("one")
print(m.recall())
for i in m.Stream(3):
    print(i)
print(m.nested(), m.numbers())
print(str(m.Box("a") + m.Box("b")))
""",
    "comprehensions over objects": """\
import portun_test_labels as m
print([i * 2 for i in m.Stream(3) if i])
print({str(i): b.get() for i, b in [(1, m.Box("x"))]})
print([b.size() for b in m.boxes()], [n for n in m.numbers() if n > 1])
""",
    "a python error": """\
import portun_test_labels as m
m.fail()
""",
    "a network connection": """\
import portun_test_labels as m
m.connect()
""",
    "a process": """\
import portun_test_labels as m
m.spawn()
""",
    "a file write": """\
import portun_test_labels as m
m.write("written.txt")
""",
    "an object without a truth value": """\
import portun_test_labels as m
if m.NoTruth():
    print("never")
""",
}


def outcome(text: str, isolation: str) -> tuple[str, tuple[str, str] | None]:
    run = run_program(text, pure=PURE, python_path=[PYLIB], isolation=isolation)
    error = run.result.error
    return run.stdout, (error.diagnostic.code, error.diagnostic.message) if error else None


@pytest.mark.parametrize("name", list(PROGRAMS))
def test_a_worker_process_gives_the_same_answers(name: str):
    text = PROGRAMS[name]
    in_process = outcome(text, "audit-hook")
    isolated = outcome(text, "process")
    assert isolated == in_process
    if name in ("json", "objects with state"):
        assert in_process[1] is None


def test_blocked_effects_are_s011_in_both_modes():
    _, error = outcome(PROGRAMS["a network connection"], "process")
    assert error is not None
    assert error[0] == "S011"


# ---------------------------------------------------------------------- failing closed


def write_module(tmp_path: Path, name: str, body: str) -> None:
    (tmp_path / f"{name}.py").write_text(textwrap.dedent(body), encoding="utf-8")


def test_a_worker_that_dies_stops_the_run(tmp_path: Path):
    write_module(
        tmp_path,
        "portun_test_dies",
        """\
        import os

        def die():
            os._exit(3)
        """,
    )
    text = "import portun_test_dies as d\nd.die()\nprint('never')\n"
    run = run_program(text, pure=("portun_test_dies",), python_path=[tmp_path], isolation="process")
    error = run.result.error
    assert error is not None
    assert (error.diagnostic.code, error.diagnostic.message) == (
        "R317",
        "the isolated Python process stopped unexpectedly",
    )
    assert run.stdout == ""


def without_more_hooks(argv: list[str], roots: list[str]) -> list[str]:
    """Starts the worker in a Python whose own audit hook takes no later one (PEP 578), as an
    installation does from its `sitecustomize`."""
    veto = (
        "import sys\n"
        "def veto(event, args):\n"
        "    if event == 'sys.addaudithook':\n"
        "        raise RuntimeError('this Python takes no more audit hooks')\n"
        "sys.addaudithook(veto)\n"
    )
    code = argv.index("-c") + 1
    return [*argv[:code], veto + argv[code], *argv[code + 1 :]]


def test_a_worker_whose_python_refuses_the_hook_runs_no_python_code(tmp_path: Path):
    """The window of the worker would see nothing of what a module does. The worker says so
    before it imports the module, and the run stops with that error (I7, ADR-0130)."""
    loaded = tmp_path / "loaded.txt"
    write_module(tmp_path, "portun_test_loads", f"open({str(loaded)!r}, 'w').close()\n")
    bridge = ProcessModules(("portun_test_loads",), [tmp_path], launcher=without_more_hooks)
    try:
        with pytest.raises(Fault) as info:
            bridge.load("portun_test_loads")
        assert (info.value.code, info.value.message, info.value.help) == (
            "S028",
            "this Python refuses the audit hook of Portun",
            [
                "Portun checks Python code through an audit hook, and a hook that was there "
                "before refuses it",
                "run the program with a Python that takes another audit hook",
            ],
        )
    finally:
        bridge.close()
    assert not loaded.exists()


def fake_worker(reply: str):
    """A launcher whose 'worker' answers every request with ``reply``."""
    script = f"import sys\nfor line in sys.stdin:\n    print({reply!r}, flush=True)\n"

    def launch(argv: list[str], roots: list[str]) -> list[str]:
        return [sys.executable, "-c", script]

    return launch


@pytest.mark.parametrize(
    "reply",
    [
        "not json",
        "[1, 2]",
        '{"ok": {"x": 1}}',
        '{"ok": {"h": "one", "t": "Python x"}}',
        '{"fault": ["S001", "forged", []]}',
        '{"fault": ["R317", 5, []]}',
        '{"ok": ' + "[" * 300 + "]" * 300 + "}",
    ],
)
def test_a_worker_that_lies_stops_the_run(reply: str):
    bridge = ProcessModules(("json",), launcher=fake_worker(reply))
    try:
        with pytest.raises(Fault) as info:
            bridge.load("json")
        assert (info.value.code, info.value.message) == (
            "R317",
            "internal error: the isolated Python process sent an unreadable reply",
        )
    finally:
        bridge.close()


def test_the_type_name_from_a_worker_is_cleaned():
    reply = json.dumps({"ok": {"h": 1, "t": "Python \x1b[31mevil" + "x" * 200}})
    bridge = ProcessModules(("json",), launcher=fake_worker(reply))
    try:
        handle = bridge.load("json")
        assert handle.python_type == "Python ??31mevil" + "x" * 71
    finally:
        bridge.close()


def test_objects_never_cross_between_runs():
    first = ProcessModules(("json",), launcher=unsandboxed)
    second = ProcessModules(("json",), launcher=unsandboxed)
    try:
        module = first.load("json")
        with pytest.raises(Fault) as info:
            second.apply(Group(), getattr, [module, "dumps"])
        assert (info.value.code, info.value.message) == (
            "R303",
            "a Python object from another run cannot be used here",
        )
        in_process = PureModules(("json",)).load("json")
        with pytest.raises(Fault) as info:
            first.apply(Group(), getattr, [in_process, "dumps"])
        assert info.value.code == "R303"
    finally:
        first.close()
        second.close()


def test_only_known_operations_run_in_the_worker():
    bridge = ProcessModules(("json",), launcher=unsandboxed)
    try:
        module = bridge.load("json")
        with pytest.raises(Fault) as info:
            bridge.apply(Group(), print, [module])
        assert (info.value.code, info.value.message) == (
            "R303",
            "internal error: this Python operation cannot run in an isolated process",
        )
    finally:
        bridge.close()


def test_undeclared_modules_are_refused_before_the_worker_starts():
    bridge = ProcessModules(("json",), launcher=fake_worker("never asked"))
    with pytest.raises(Fault) as info:
        bridge.load("os")
    assert info.value.code == "S010"
    bridge.close()


def test_the_worker_is_started_lazily_and_stopped_on_close():
    bridge = ProcessModules(("json",), launcher=unsandboxed)
    assert bridge.process is None
    bridge.load("json")
    process = bridge.process
    assert process is not None
    assert process.poll() is None
    bridge.close()
    assert process.poll() is not None
    assert bridge.process is None


# ---------------------------------------------------------------------- the sandbox


def test_the_bubblewrap_command_has_no_network_no_writes_and_no_environment():
    argv = [sys.executable, "-I", "-B", "-c", "pass"]
    command = bubblewrap_command("/usr/bin/bwrap", argv, ["/opt/venv", "/srv/project/mod.py"])
    assert command[0] == "/usr/bin/bwrap"
    for flag in ("--unshare-all", "--die-with-parent", "--new-session", "--clearenv"):
        assert flag in command
    assert command[command.index("--cap-drop") + 1] == "ALL"
    assert command[-len(argv) - 1 :] == ["--", *argv]
    binds = [command[i + 1] for i, part in enumerate(command) if part == "--ro-bind-try"]
    assert "/opt/venv" in binds
    assert "/srv/project/mod.py" in binds
    for unsafe in ("--bind", "--bind-try", "--dev-bind", "--share-net", "--setenv HOME"):
        assert unsafe not in command
    assert "/home" not in binds


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_bubblewrap_is_linux_only(platform: str):
    with pytest.raises(IsolationUnavailable) as info:
        require_bubblewrap(platform=platform)
    assert str(info.value) == (
        '[python] isolation = "process" needs bubblewrap (bwrap) on Linux, '
        "and it is not available here"
    )


def test_bubblewrap_must_be_installed(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(IsolationUnavailable):
        require_bubblewrap(platform="linux")


def bubblewrap_works() -> bool:
    path = shutil.which("bwrap")
    if not sys.platform.startswith("linux") or path is None:
        return False
    probe = bubblewrap_command(path, ["/bin/true"], [])
    return subprocess.run(probe, check=False, capture_output=True).returncode == 0


# CI sets this on Linux, so the real sandbox is tested there instead of skipped.
REQUIRED = os.environ.get("PORTUN_REQUIRE_BUBBLEWRAP") == "1"


@pytest.mark.skipif(not REQUIRED and not bubblewrap_works(), reason="bubblewrap is not usable here")
def test_a_program_runs_inside_bubblewrap():
    bridge = ProcessModules(("json", "portun_test_labels"), [PYLIB])
    out = io.StringIO()
    text = "import json\nimport portun_test_labels as m\nprint(json.dumps([1]))\nm.connect()\n"
    try:
        result = run_source(Source(text), stdout=out, services=Services(pure=bridge))
    finally:
        bridge.close()
    assert out.getvalue() == "[1]\n"
    assert result.error is not None
    assert result.error.diagnostic.code == "S011"


def test_a_reply_too_large_to_encode_is_an_error_not_a_crash(tmp_path: Path):
    write_module(tmp_path, "portun_test_big", "def big():\n    return 10 ** 5000\n")
    text = "import portun_test_big as b\nprint(b.big() > 0)\n"
    run = run_program(text, pure=("portun_test_big",), python_path=[tmp_path], isolation="process")
    error = run.result.error
    assert error is not None
    assert error.diagnostic.code == "R317"
    assert error.diagnostic.message.startswith("internal error in the isolated process")


def test_the_sandbox_can_read_python_and_portun_but_not_the_user_site():
    seen: list[list[str]] = []

    def record(argv: list[str], roots: list[str]) -> list[str]:
        seen.append(roots)
        return argv

    bridge = ProcessModules(("json", "portun_test_labels"), [PYLIB], launcher=record)
    try:
        bridge.load("portun_test_labels")
    finally:
        bridge.close()
    (roots,) = seen
    norm = [os.path.normcase(os.path.abspath(r)) for r in roots]
    assert os.path.normcase(os.path.abspath(sys.prefix)) in norm
    assert any(r.endswith("portun_test_labels.py") for r in norm)
    import portun

    # The installed package may be a wheel or an editable checkout.
    portun_root = os.path.normcase(str(Path(portun.__file__).resolve().parent.parent))
    assert portun_root in norm
    user_site = os.path.normcase(os.path.abspath(__import__("site").getusersitepackages()))
    assert user_site not in norm


SANDBOX_PROBE = """\
import json, os, socket, sys
home, readonly = sys.argv[1], sys.argv[2]
try:
    with open(os.path.join(readonly, "written-by-the-sandbox"), "w") as f:
        f.write("x")
    writable = True
except OSError:
    writable = False
print(json.dumps({
    "env": sorted(os.environ),
    "interfaces": sorted(name for _, name in socket.if_nameindex()),
    "home": sorted(os.listdir(home)) if os.path.isdir(home) else None,
    "writable": writable,
    "tmp": os.listdir("/tmp"),
}))
"""


def only_ways_to_roots(directory: str, entries: list[str] | None, roots: list[str]) -> list[str]:
    """Entries of ``directory`` seen in the sandbox that do not lead to a bound root.

    bubblewrap creates the parent directories of every bind, so a project inside the home
    directory makes an empty skeleton of it appear; anything else would be a leak."""
    return [e for e in entries or [] if not any(r.startswith(f"{directory}/{e}") for r in roots)]


@pytest.mark.skipif(not REQUIRED and not bubblewrap_works(), reason="bubblewrap is not usable here")
def test_the_sandbox_has_no_network_no_environment_no_home_and_no_writes():
    """The bubblewrap layer on its own, without the audit hook: what a C extension that
    bypasses the hook would find."""
    from portun.runtime.sandbox import library_roots

    roots = [*library_roots(), str(PYLIB)]
    argv = [sys.executable, "-I", "-c", SANDBOX_PROBE, str(Path.home()), str(PYLIB)]
    command = bubblewrap_command(require_bubblewrap(), argv, roots)
    found = json.loads(subprocess.run(command, check=True, capture_output=True).stdout)
    assert set(found["env"]) <= {"PATH", "LANG", "LC_CTYPE", "PWD"}
    assert found["interfaces"] == ["lo"]
    assert only_ways_to_roots(str(Path.home()), found["home"], roots) == []
    assert found["writable"] is False
    # /tmp is a fresh, empty tmpfs; only roots that live under /tmp (a venv there) appear.
    tmp = "/tmp"  # noqa: S108 - the path inside the sandbox, not a file we create
    assert only_ways_to_roots(tmp, found["tmp"], roots) == []
    assert not (PYLIB / "written-by-the-sandbox").exists()


@pytest.mark.skipif(sys.platform != "linux", reason="Linux bubblewrap paths")
def test_managed_python_alias_only_targets_an_existing_mount(tmp_path, monkeypatch):
    installation = tmp_path / "python-3.12.16"
    (installation / "bin").mkdir(parents=True)
    (installation / "bin/python3.12").touch()
    # python -> python3.12 traverses the same directory alias twice.
    (installation / "bin/python").symlink_to("python3.12")
    alias = tmp_path / "python-3.12"
    alias.symlink_to(installation, target_is_directory=True)
    python = tmp_path / "venv-python"
    python.symlink_to(alias / "bin/python")
    monkeypatch.setattr(sys, "executable", str(python))
    command = bubblewrap_command("bwrap", [str(python)], [str(installation)])
    assert command.count("--symlink") == 1
    i = command.index("--symlink")
    assert command[i + 1 : i + 3] == [str(installation), str(alias)]
    assert "--symlink" not in bubblewrap_command("bwrap", [str(python)], [])
