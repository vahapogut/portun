"""Command-line interface for Portun.

Only implemented commands are registered. ``portun lsp`` needs the optional ``lsp`` extra
(pygls); without it, the command says how to install it.

``portun check`` prints diagnostics on stdout (text or JSON, SPEC §9); ``portun run`` prints
the program's output on stdout and diagnostics on stderr. Both refuse an invalid
``portun.toml`` with exit code 2.

Security (invariant I9): ``portun run`` always runs the checker first, through
:func:`portun.driver.run_source`, and refuses to execute a program with errors. There must
never be a flag, environment variable or configuration option that skips the check.

``portun run`` writes every sink call, declassification, approval and LLM call to an audit log
(I5, SPEC §10.3) and asks a person on the terminal for approvals; without a terminal every
approval is denied (ADR-0044). LLM calls go to the fake provider when ``--llm-fixture`` is given
(never a real model then), else to ``[llm] provider``; API keys only come from the environment
and are never read by Portun itself (ADR-0055). Extern modules are imported normally; the pure
modules listed in ``portun.toml`` are imported inside the pure-call window (SPEC §8, invariant
I6). Both commands take ``[python] pure`` from the same configuration, so the checker and the
runtime agree.

``portun test`` checks each program like ``portun run`` and runs its test blocks only if the
check found no errors, with a fake model and a fake person that answer only what the test
scripted (ADR-0058).

``portun fmt`` rewrites the layout of programs and never their meaning: a file whose formatted
text would parse differently is left unchanged (ADR-0063).

``portun run`` starts the MCP servers of ``[mcp]`` whose tools a program declares, and compares
each tool before the first statement; ``portun mcp inspect`` prints a draft of declarations that
fails the check until a person decides what each tool does (ADR-0085).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from portun import FILE_EXTENSION, LANGUAGE_NAME, __version__, allowlists
from portun.config import (
    CONFIG_FILE,
    Config,
    ConfigError,
    config_for,
    find_config,
    load_config,
)
from portun.diagnostics import Diagnostic, Severity, render_all, to_json
from portun.driver import check_source, run_source
from portun.errors import PortunSyntaxError
from portun.explain import UnknownCode, UnknownDefinition, explanation
from portun.formatter import FormatterError, format_source
from portun.init import InitError, init_project
from portun.loading import read_program, used_files
from portun.mcpdraft import draft
from portun.runtime import isolation
from portun.runtime.approval import ApprovalHandler, DenyAll, Interactive
from portun.runtime.approval_command import CommandApprover
from portun.runtime.audit import AuditLog
from portun.runtime.commands import clean_environment, find_command
from portun.runtime.context import ProjectValues, Services
from portun.runtime.llm import FixtureError, LLMProvider, NoLLM, load_fixture
from portun.runtime.mcp import MCPServers
from portun.runtime.progress import Progress
from portun.runtime.providers import AnthropicProvider, OpenAIProvider
from portun.runtime.python_bridge import PureModules, PythonExterns
from portun.runtime.terminal import escape
from portun.runtime.values import Fault
from portun.source import Source, display_path
from portun.testrunner import TestRun, close_services, run_tests, services_for_tests

DEFAULT_AUDIT_LOG = "audit.jsonl"
"""The audit log next to the program when neither ``--audit-log`` nor ``[audit] log`` is set."""

EXIT_OK = 0
"""The command succeeded."""

EXIT_FAILURE = 1
"""The command ran but found problems (for example, security errors from ``portun check``)."""

EXIT_USAGE = 2
"""The command line itself was invalid."""

Handler = Callable[[argparse.Namespace], int]


def version_string() -> str:
    """Return the text printed by ``portun version``."""
    return f"{LANGUAGE_NAME} {__version__}"


def _cmd_version(_args: argparse.Namespace) -> int:
    print(version_string())
    return EXIT_OK


class _UsageError(Exception):
    """A problem with the command line, a file or ``portun.toml`` (exit code 2)."""


def _read(path: Path) -> Source:
    shown = display_path(path)
    try:
        return read_program(path)
    except OSError as exc:
        raise _UsageError(f"cannot read '{shown}': {exc.strerror or exc}") from exc
    except UnicodeDecodeError as exc:
        raise _UsageError(f"'{shown}' is not valid UTF-8") from exc


def _validate_config(program: Path, warned: set[str] | None = None) -> Config:
    """The configuration of ``program``. Its warnings go to stderr, each once per command
    when the caller passes the set of those already shown."""
    try:
        config = config_for(program)
    except ConfigError as exc:
        raise _UsageError(str(exc)) from exc
    _warn(config, warned)
    return config


def _warn(config: Config, warned: set[str] | None = None) -> None:
    for warning in config.warnings:
        if warned is None or warning not in warned:
            print(f"warning: {warning}", file=sys.stderr)
        if warned is not None:
            warned.add(warning)


def _pure_modules(
    config: Config, paths: list[Path]
) -> Callable[[], PureModules | isolation.ProcessModules]:
    """A factory for the pure-module bridge ``[python] isolation`` asks for. Process isolation
    without bubblewrap is a usage error before anything runs (fail closed, ADR-0061)."""
    if config.python.isolation == "process":
        try:
            isolation.require_bubblewrap()
        except isolation.IsolationUnavailable as exc:
            raise _UsageError(str(exc)) from exc
        return lambda: isolation.ProcessModules(config.python.pure, paths)
    return lambda: PureModules(config.python.pure, paths)


def _python_paths(program: Path, config: Config) -> list[Path]:
    """``[python] path``, relative to ``portun.toml`` (or to the program without one)."""
    base = config.root if config.root is not None else program.parent
    return [base / entry for entry in config.python.path]


def _project_values(program: Path, config: Config, given: list[str]) -> ProjectValues:
    """``[vars]`` with the values of ``--set`` in place (ADR-0083).

    The command line can replace a value only if ``portun.toml`` names it, and only with a
    value of the type written there: the table is the list of what may be chosen from
    outside. Anything else is a usage error, and nothing runs."""
    values = dict(config.vars)
    replaced: dict[str, Any] = {}
    listed = ", ".join(sorted(values))
    known = f"[vars] has: {listed}" if values else "there is no [vars] table"
    for item in given:
        name, found, text = item.partition("=")
        if not found or not name:
            raise _UsageError(f"--set expects NAME=VALUE, not '{item}'")
        if name not in config.vars:
            raise _UsageError(f"--set {name}: '{name}' is not in [vars] of portun.toml ({known})")
        if name in replaced:
            raise _UsageError(f"--set {name} is given twice")
        replaced[name] = config.vars[name]
        values[name] = _given_value(name, config.vars[name], text)
    base = config.root if config.root is not None else program.parent
    return ProjectValues(values, base.resolve().as_posix(), replaced)


def _given_value(name: str, declared: Any, text: str) -> Any:
    """``text`` as a value of the type that ``[vars]`` declares for ``name``."""
    if isinstance(declared, list):
        raise _UsageError(f"--set {name}: a list cannot be set from the command line")
    if isinstance(declared, bool):
        if text not in ("true", "false"):
            raise _UsageError(f"--set {name}: [vars] {name} is true or false, not '{text}'")
        return text == "true"
    if isinstance(declared, int):
        if not re.fullmatch(r"[+-]?[0-9]+", text):
            raise _UsageError(f"--set {name}: [vars] {name} is a whole number, not '{text}'")
        return int(text)
    if isinstance(declared, float):
        try:
            number = float(text)
        except ValueError:
            number = math.nan
        if not math.isfinite(number):
            raise _UsageError(f"--set {name}: [vars] {name} is a number, not '{text}'")
        return number
    return text


def _audit_path(args: argparse.Namespace, program: Path, config: Config) -> Path:
    """``--audit-log``, else ``[audit] log`` (relative to ``portun.toml``), else next to the
    program."""
    if args.audit_log is not None:
        return Path(args.audit_log)
    if config.root is not None and config.audit.log is not None:
        return config.root / config.audit.log
    return program.parent / DEFAULT_AUDIT_LOG


def _llm(args: argparse.Namespace, config: Config) -> LLMProvider:
    """``--llm-fixture`` (the fake provider), else ``[llm] provider``. A fixture always wins,
    so a test run never reaches a real model."""
    if args.llm_fixture is not None:
        try:
            return load_fixture(Path(args.llm_fixture))
        except FixtureError as exc:
            raise _UsageError(str(exc)) from exc
    if config.llm.provider == "anthropic":
        return AnthropicProvider(config.llm.model)
    if config.llm.provider == "openai":
        return OpenAIProvider(config.llm.model)
    return NoLLM()


def _approvals(mode: str, config: Config, program: Path) -> ApprovalHandler:
    """The handler that ``--approvals`` names. ``command`` asks the command of
    ``[approvals]`` (ADR-0089); before anything runs, it must be found and every variable its
    ``env`` names must be set, or nothing runs."""
    if mode == "deny":
        return DenyAll()
    if mode == "interactive":
        return Interactive()
    section, folder = config.approvals, config.root
    if section is None or folder is None or config.path is None:
        raise _UsageError("--approvals command needs an [approvals] section in portun.toml")
    where = display_path(config.path)
    env, missing = clean_environment(section.env, os.environ)
    if missing:
        raise _UsageError(
            f"{where}: [approvals] env names '{missing[0]}', which is not set in the environment"
        )
    command = find_command(section.command, folder, env.get("PATH", ""))
    if command is None:
        raise _UsageError(
            f"{where}: [approvals] command '{section.command}' was not found; a name is looked "
            "up in the absolute folders of PATH, a path from the folder of portun.toml"
        )
    try:
        digest = hashlib.sha256(program.read_bytes()).hexdigest()
    except OSError as exc:
        raise _UsageError(f"cannot read '{display_path(program)}': {exc.strerror or exc}") from exc
    try:
        shown = program.resolve().relative_to(folder.resolve()).as_posix()
    except ValueError:
        shown = display_path(program)
    return CommandApprover(
        section.command,
        [command, *section.args],
        env,
        folder=folder,
        program=shown,
        program_sha256=digest,
        timeout=section.timeout,
    )


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" + ("" if count == 1 else "s")


def _shown(path: Path) -> str:
    """A path as a person would type it from the current folder."""
    try:
        return display_path(os.path.relpath(path))
    except ValueError:  # another drive on Windows
        return display_path(path)


def _check_paths(paths: list[str]) -> tuple[list[Path], list[str]]:
    """The files named on the command line; directories are searched for programs.

    Without a path only the entry of the project is checked. The second result says so:
    which file was chosen, why, and how many programs of the project were left out.
    "checked 1 file: no errors" alone reads as if the folder were clean."""
    if not paths:
        config_path = find_config(Path.cwd())
        if config_path is None:
            raise _UsageError(f"no paths given and no {CONFIG_FILE} found")
        try:
            config = load_config(config_path)
        except ConfigError as exc:
            raise _UsageError(str(exc)) from exc
        folder = config_path.parent
        entry = folder / config.project.entry
        notes = [f"no path given: checking {_shown(entry)}, the entry in {_shown(config_path)}"]
        # A file the entry loads with `use` is checked with it (ADR-0077).
        covered = {entry.resolve(), *used_files(entry)}
        others = [p for p in _find_programs([str(folder)]) if p.resolve() not in covered]
        if others:
            were = "was" if len(others) == 1 else "were"
            count = _plural(len(others), f"other {FILE_EXTENSION} file")
            notes.append(
                f"{count} in this project {were} not checked; "
                f"`{LANGUAGE_NAME.lower()} check {_shown(folder)}` checks them all"
            )
        return [entry], notes
    return _find_programs(paths), []


def _find_programs(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for name in paths:
        path = Path(name)
        if path.is_dir():
            found = sorted(
                p
                for p in path.rglob(f"*{FILE_EXTENSION}")
                if p.is_file()
                and not any(part.startswith(".") for part in p.relative_to(path).parts)
            )
            files.extend(found)
        elif path.is_file():
            files.append(path)
        else:
            raise _UsageError(f"cannot read '{display_path(path)}': no such file or directory")
    return files


def _cmd_check(args: argparse.Namespace) -> int:
    try:
        files, notes = _check_paths(args.paths)
        checked: list[tuple[Source, list[Diagnostic]]] = []
        warned: set[str] = set()
        for path in files:
            config = _validate_config(path, warned)
            source = _read(path)
            result = check_source(
                source,
                pure_modules=config.python.pure,
                variables=config.vars,
                mcp_servers=tuple(config.mcp),
                allowlists=allowlists.load(config),
            )
            checked.append((source, result.diagnostics))
    except _UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    errors = sum(1 for _, diags in checked for d in diags if d.severity is Severity.ERROR)
    if args.format == "json":
        for note in notes:
            print(note, file=sys.stderr)
        items = [to_json(d) for _, diags in checked for d in diags]
        print(json.dumps(items, indent=2, ensure_ascii=False))
    else:
        for note in notes:
            print(note)
        blocks = [render_all(diags, source) for source, diags in checked if diags]
        if blocks:
            sys.stdout.write("\n".join(blocks) + "\n")
        result = _plural(errors, "error") if errors else "no errors"
        print(f"checked {_plural(len(checked), 'file')}: {result}")
    return EXIT_FAILURE if errors else EXIT_OK


def _cmd_run(args: argparse.Namespace) -> int:
    path = Path(args.file)
    try:
        source = _read(path)
        config = _validate_config(path)
        llm = _llm(args, config)
        paths = _python_paths(path, config)
        project = _project_values(path, config, args.set or [])
        approvals = _approvals(args.approvals, config, path)
        pure = _pure_modules(config, paths)()
    except _UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    audit = AuditLog(_audit_path(args, path, config), content=args.audit_content)
    progress = Progress(sys.stderr) if args.verbose else None
    base = config.root if config.root is not None else path.parent
    services = Services(
        progress=progress,
        externs=PythonExterns(paths),
        mcp=MCPServers(config.mcp, base),
        approvals=approvals,
        audit=audit,
        pure=pure,
        llm=llm,
        llm_max_retries=config.llm.max_retries,
        project=project,
        allowlists=allowlists.load(config),
    )
    try:
        result = run_source(source, stdout=sys.stdout, services=services)
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        close_services(services)
        audit.close()
    sys.stdout.flush()
    if progress is not None and result.executed:
        progress.summary()
    if result.diagnostics:
        sys.stderr.write(render_all(result.diagnostics, source))
    if not result.executed:
        count = len(result.check.errors)
        noun = "error" if count == 1 else "errors"
        print(f"error: {count} {noun} found; {path.name} was not run", file=sys.stderr)
    return EXIT_OK if result.ok else EXIT_FAILURE


def _cmd_test(args: argparse.Namespace) -> int:
    try:
        files = _find_programs(args.paths or ["."])
        runs: list[tuple[Source, TestRun]] = []
        warned: set[str] = set()
        for path in files:
            config = _validate_config(path, warned)
            source = _read(path)
            runs.append((source, run_tests(source, make_services=_test_services(path, config))))
    except _UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    # Programs without tests are for `portun check`; a file that does not parse may have some.
    shown = [(s, r) for s, r in runs if r.check.tests or r.check.module is None]
    if not shown:
        print("no tests found")
        return EXIT_OK
    passed = failed = broken = 0
    real = {"external": 0, "dangerous": 0}
    for source, run in shown:
        name = display_path(source.path)
        print(name)
        if run.check.errors:
            broken += 1
            sys.stdout.write(render_all(run.check.diagnostics, source))
            count = _plural(len(run.check.errors), "error")
            print(f"{name}: {count} found; its tests were not run")
            continue
        for outcome in run.outcomes:
            print(f"  {'ok' if outcome.passed else 'FAILED':<6}  {outcome.name}")
        for outcome in run.outcomes:
            for kind, count in outcome.real_calls.items():
                real[kind] += count
            if outcome.passed:
                passed += 1
                continue
            failed += 1
            print(f"\n--- {name}: {outcome.name}")
            if outcome.output:
                print("output:")
                for line in outcome.output.splitlines():
                    print(f"  {line}")
            sys.stdout.write(render_all(outcome.diagnostics, source))
    total = passed + failed
    parts = [f"{passed} passed"] if total else []
    if failed:
        parts.append(f"{failed} failed")
    if broken:
        parts.append(_plural(broken, "file") + " with errors")
    files_text = _plural(len(shown), "file")
    if total:
        # ADR-0080: a test calls every function that no `extern.script` names for real.
        # The summary says how many of those calls could reach the outside world.
        print(f"real calls: {real['external']} external, {real['dangerous']} dangerous")
    print(f"ran {_plural(total, 'test')} in {files_text}: {', '.join(parts)}")
    return EXIT_FAILURE if failed or broken else EXIT_OK


def _cmd_fmt(args: argparse.Namespace) -> int:
    try:
        files = _find_programs(args.paths or ["."])
        sources = [(path, _read(path)) for path in files]
    except _UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    changed = broken = 0
    for path, source in sources:
        try:
            text = format_source(source)
        except PortunSyntaxError as exc:
            print(render_all([exc.diagnostic], source))
            broken += 1
            continue
        except FormatterError as exc:
            print(f"error: {exc}")
            broken += 1
            continue
        if path.read_bytes() == text.encode("utf-8"):
            continue
        changed += 1
        if args.check:
            print(f"would reformat {display_path(path)}")
        else:
            path.write_bytes(text.encode("utf-8"))
            print(f"reformatted {display_path(path)}")
    unchanged = len(sources) - changed - broken
    if args.check:
        summary = (
            f"{_plural(changed, 'file')} would be reformatted, "
            f"{_plural(unchanged, 'file')} already formatted"
        )
    else:
        summary = (
            f"{_plural(changed, 'file')} reformatted, {_plural(unchanged, 'file')} left unchanged"
        )
    if broken:
        summary += f", {_plural(broken, 'file')} with errors"
    print(summary)
    return EXIT_FAILURE if broken or (args.check and changed) else EXIT_OK


def _test_services(path: Path, config: Config) -> Callable[[], Services]:
    paths = _python_paths(path, config)
    pure = _pure_modules(config, paths)
    lists = allowlists.load(config)  # once for all the tests of the program, as for a run

    def make() -> Services:
        return services_for_tests(
            externs=PythonExterns(paths),
            pure=pure(),
            llm_max_retries=config.llm.max_retries,
            project=_project_values(path, config, []),
            mcp_servers=tuple(config.mcp),
            allowlists=lists,
        )

    return make


def _cmd_init(args: argparse.Namespace) -> int:
    directory = Path(args.dir)
    try:
        created = init_project(directory)
    except InitError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    except OSError as exc:
        print(f"error: cannot create the project: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    for path in created.files:
        print(f"created {_relative(path)}")
    print("\nnext steps:")
    if args.dir != ".":
        print(f"  cd {args.dir}")
    print("  portun check")
    print("  portun run main.portun")
    print("  portun test")
    print("  portun explain demo.mail   the definitions main.portun loads")
    return EXIT_OK


def _relative(path: Path) -> str:
    return path.as_posix().removeprefix("./")


def _cmd_lsp(args: argparse.Namespace) -> int:
    try:
        from portun.lsp.server import main as serve
    except ImportError:
        package = LANGUAGE_NAME.lower()
        print(f'error: `{package} lsp` needs pygls: pip install "{package}[lsp]"', file=sys.stderr)
        return EXIT_FAILURE
    serve()
    return EXIT_OK


def _cmd_explain(args: argparse.Namespace) -> int:
    try:
        text = explanation(args.code)
    except UnknownDefinition as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except UnknownCode:
        print(f"error: unknown error code '{args.code}'", file=sys.stderr)
        return EXIT_USAGE
    if text is None:
        print(f"error: the page for {args.code.upper()} is not installed", file=sys.stderr)
        return EXIT_FAILURE
    sys.stdout.write(text)
    return EXIT_OK


def _cmd_mcp(args: argparse.Namespace) -> int:
    if getattr(args, "mcp_command", None) != "inspect":
        sys.stderr.write(args.mcp_help())
        return EXIT_USAGE
    config_path = find_config(Path.cwd())
    if config_path is None:
        print(f"error: no {CONFIG_FILE} found", file=sys.stderr)
        return EXIT_USAGE
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    _warn(config)
    server = args.server
    if server not in config.mcp:
        known = f"; it configures: {', '.join(sorted(config.mcp))}" if config.mcp else ""
        print(f"error: {CONFIG_FILE} has no [mcp.{server}]{known}", file=sys.stderr)
        return EXIT_USAGE
    servers = MCPServers(config.mcp, config_path.parent)
    try:
        tools = servers.tools(server)
        unusable, duplicates = servers.left_out(server)
        headers = servers.headers(server)
        origin = servers.origin(server)
        reached = None if origin is None else (origin, servers.protocol(server))
    except Fault as fault:
        # The message can quote the server's own text: escape it for the terminal.
        print(f"error: {escape(fault.message, keep='')}", file=sys.stderr)
        for line in fault.help:
            print(f"help: {escape(line, keep='')}", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        servers.close()
    sys.stdout.write(
        draft(
            server,
            tools,
            unusable=unusable,
            duplicates=duplicates,
            headers=headers,
            reached=reached,
        )
    )
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level argument parser with every implemented sub-command."""
    parser = argparse.ArgumentParser(
        prog=LANGUAGE_NAME.lower(),
        description=(
            f"{LANGUAGE_NAME}: a Python-like language for AI agents that calls Python "
            "libraries, with compile-time protection against prompt injection."
        ),
    )
    parser.add_argument("-V", "--version", action="version", version=version_string())
    commands = parser.add_subparsers(dest="command", metavar="<command>")

    version_cmd = commands.add_parser("version", help="print the version and exit")
    version_cmd.set_defaults(handler=_cmd_version)

    check_cmd = commands.add_parser(
        "check",
        help="check programs for errors without running them",
        description=(
            "Check programs without running them. Directories are searched for "
            f"{FILE_EXTENSION} files. Without paths, the entry of {CONFIG_FILE} is checked."
        ),
    )
    check_cmd.add_argument("paths", nargs="*", help="files or directories to check")
    check_cmd.add_argument(
        "--format", choices=("text", "json"), default="text", help="output format"
    )
    check_cmd.set_defaults(handler=_cmd_check)

    run_cmd = commands.add_parser(
        "run",
        help="check a program, then run it if the check found no errors",
        description="Check a program, then run it. A program with errors is never run.",
    )
    run_cmd.add_argument("file", help=f"the {FILE_EXTENSION} file to run")
    run_cmd.add_argument(
        "--audit-log",
        metavar="PATH",
        help=f"where to append the audit log (default: [audit] log, else {DEFAULT_AUDIT_LOG} "
        "next to the program)",
    )
    run_cmd.add_argument(
        "--audit-content",
        action="store_true",
        help="write full values, prompts and responses to the audit log",
    )
    run_cmd.add_argument(
        "--approvals",
        choices=("interactive", "deny", "command"),
        default="interactive",
        help="ask on the terminal (denied without one), deny every approval, or ask the "
        "command of [approvals] in portun.toml",
    )
    run_cmd.add_argument(
        "--verbose",
        action="store_true",
        help="print a line on stderr for every sink call and model call as it happens, and "
        "the totals at the end; never a value, a prompt or an answer",
    )
    run_cmd.add_argument(
        "--llm-fixture",
        metavar="PATH",
        help="answer every LLM call with the fake provider described by this JSON file "
        "(scripted or compromised); no real model is called",
    )
    run_cmd.add_argument(
        "--set",
        action="append",
        metavar="NAME=VALUE",
        help="replace a value of [vars] in portun.toml for this run; only a name that the "
        "table has, with a value of its type; written to the audit log",
    )
    run_cmd.set_defaults(handler=_cmd_run)

    init_cmd = commands.add_parser(
        "init",
        help="create a new project",
        description=(
            f"Create portun.toml, main{FILE_EXTENSION} and a defs/ folder with the starter "
            "definitions. Nothing is overwritten."
        ),
    )
    init_cmd.add_argument(
        "dir", nargs="?", default=".", help="the project folder (default: the current one)"
    )
    init_cmd.set_defaults(handler=_cmd_init)

    test_cmd = commands.add_parser(
        "test",
        help="check programs, then run their test blocks",
        description=(
            "Check programs, then run their `test` blocks. Directories are searched for "
            f"{FILE_EXTENSION} files; without paths, the current directory is searched. "
            "A program with errors runs no tests."
        ),
    )
    test_cmd.add_argument("paths", nargs="*", help="files or directories with tests")
    test_cmd.set_defaults(handler=_cmd_test)

    fmt_cmd = commands.add_parser(
        "fmt",
        help="format programs",
        description=(
            "Format programs in place: indentation, spaces, blank lines and comments. "
            f"Directories are searched for {FILE_EXTENSION} files; without paths, the current "
            "directory is searched. A file is never changed in a way that changes its meaning."
        ),
    )
    fmt_cmd.add_argument("paths", nargs="*", help="files or directories to format")
    fmt_cmd.add_argument(
        "--check",
        action="store_true",
        help="write nothing; exit with 1 if a file would be reformatted",
    )
    fmt_cmd.set_defaults(handler=_cmd_fmt)

    explain_cmd = commands.add_parser(
        "explain",
        help="explain an error code, or print a definition that ships with Portun",
        description="Print the explanation of an error code, such as S001.",
    )
    explain_cmd.add_argument("code", help="an error code (S001) or a shipped definition (std.http)")
    explain_cmd.set_defaults(handler=_cmd_explain)

    mcp_cmd = commands.add_parser(
        "mcp",
        help="work with the MCP servers of portun.toml",
        description="Work with the MCP servers configured under [mcp] in portun.toml.",
    )
    mcp_commands = mcp_cmd.add_subparsers(dest="mcp_command", metavar="<command>")
    inspect_cmd = mcp_commands.add_parser(
        "inspect",
        help="print a draft of declarations for a server's tools",
        description=(
            "Start a server, read its tools and print an `extern mcp` block for them. The "
            "draft says nothing about what a tool does, so it fails the check until you decide "
            "for each tool: `@read_only` or `@sink(...)`. Descriptions are left out."
        ),
    )
    inspect_cmd.add_argument("server", help="the name of a server: [mcp.<name>] in portun.toml")
    mcp_cmd.set_defaults(handler=_cmd_mcp, mcp_help=mcp_cmd.format_help)

    lsp_cmd = commands.add_parser(
        "lsp",
        help="start the language server (for editors)",
        description=(
            "Start the language server on stdin and stdout. It publishes the checker's "
            "diagnostics when a file is opened, changed or saved, and never runs a program."
        ),
    )
    lsp_cmd.add_argument(
        "--stdio",
        action="store_true",
        help="communicate over stdin and stdout (the default and only transport)",
    )
    lsp_cmd.set_defaults(handler=_cmd_lsp)

    return parser


def _exit_code(exc: SystemExit) -> int:
    """Translate the ``SystemExit`` raised by argparse (``--help``, usage errors) to a code."""
    if exc.code is None:
        return EXIT_OK
    if isinstance(exc.code, int):
        return exc.code
    return EXIT_USAGE


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return a process exit code (never calls :func:`sys.exit` itself)."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return _exit_code(exc)

    handler: Handler | None = getattr(args, "handler", None)
    if handler is None:
        parser.print_help(sys.stderr)
        return EXIT_USAGE
    return handler(args)
