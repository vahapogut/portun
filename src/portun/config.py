"""``portun.toml`` loading and validation (SPEC §10.2, ADR-0034).

The file is found by walking up from the program's directory. Every section, key, type and
value is validated, and anything unknown is an error: a typo such as ``[pyhton]`` must never
silently change how a program runs. ``isolation = "process"`` is accepted here; a machine
that cannot provide the sandbox refuses to run the program (ADR-0061).
"""

from __future__ import annotations

import math
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from portun.shipped import own_module
from portun.source import display_path

CONFIG_FILE = "portun.toml"
PROVIDERS = ("fake", "anthropic", "openai")
MAX_RETRIES_LIMIT = 10
_VALUE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
VALUE_TYPES = "a string, a number, true or false, or a list of those"
"""What a value of ``[vars]`` may be (ADR-0083)."""
_MODULE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")
SERVER_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
"""The name of an MCP server: ``[mcp.<name>]`` and ``extern mcp "<name>"`` (ADR-0085)."""
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
MCP_KEYS = ("command", "args", "env", "timeout")
MCP_TIMEOUT_LIMIT = 600


class ConfigError(Exception):
    """``portun.toml`` is invalid. The message starts with the file path."""


@dataclass(frozen=True, slots=True)
class ProjectConfig:
    name: str = ""
    entry: str = "main.portun"


@dataclass(frozen=True, slots=True)
class PythonConfig:
    pure: tuple[str, ...] = ()
    path: tuple[str, ...] = (".",)
    isolation: str = "audit-hook"


def declares_pure(declared: tuple[str, ...] | list[str], module: str) -> bool:
    """Whether ``[python] pure`` allows importing ``module``: it is declared itself, or it is a
    submodule of a declared package (SPEC §8.2, ADR-0049)."""
    return any(module == name or module.startswith(name + ".") for name in declared)


@dataclass(frozen=True, slots=True)
class LLMConfig:
    provider: str = "fake"
    model: str = ""
    max_retries: int = 2


@dataclass(frozen=True, slots=True)
class AuditConfig:
    log: str | None = None


@dataclass(frozen=True, slots=True)
class MCPServerConfig:
    """``[mcp.<name>]``: how to start one MCP server over stdio (ADR-0085).

    ``env`` holds names of environment variables, never values: a key stays in the
    environment and reaches only the server that names it, and nothing here is written to
    the audit log."""

    command: str
    args: tuple[str, ...] = ()
    env: tuple[str, ...] = ()
    timeout: int = 60
    """Seconds to wait for one answer of the server."""


@dataclass(frozen=True, slots=True)
class Config:
    path: Path | None = None
    project: ProjectConfig = field(default_factory=ProjectConfig)
    python: PythonConfig = field(default_factory=PythonConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)
    audit: AuditConfig = field(default_factory=AuditConfig)
    vars: dict[str, Any] = field(default_factory=dict)
    """``[vars]``: the values a program reads with ``vars.get("name")`` (ADR-0083). The
    developer writes them, so they are trusted; the program cannot change them."""
    mcp: dict[str, MCPServerConfig] = field(default_factory=dict)
    """``[mcp.<name>]``: the MCP servers whose tools ``extern mcp`` blocks declare."""

    @property
    def root(self) -> Path | None:
        """The directory that holds ``portun.toml``."""
        return None if self.path is None else self.path.parent


_KEYS: dict[str, tuple[str, ...]] = {
    "project": ("name", "entry"),
    "python": ("pure", "path", "isolation"),
    "llm": ("provider", "model", "max_retries"),
    "audit": ("log",),
}


class _Reader:
    def __init__(self, path: Path) -> None:
        self.path = path

    def error(self, message: str) -> ConfigError:
        return ConfigError(f"{display_path(self.path)}: {message}")

    def read(self) -> Config:
        try:
            data = tomllib.loads(self.path.read_text(encoding="utf-8-sig"))
        except tomllib.TOMLDecodeError as exc:
            raise self.error(f"invalid TOML: {exc}") from None
        except (OSError, UnicodeDecodeError) as exc:
            raise self.error(f"cannot read the file: {exc}") from None
        for key, value in data.items():
            if key in ("vars", "mcp"):
                continue  # their keys are names the developer chose: see `values`, `servers`
            if key not in _KEYS:
                if not isinstance(value, dict):
                    raise self.error(
                        f"unknown key '{key}' at the top level; "
                        "put it in a section such as [project]"
                    )
                raise self.error(f"unknown section [{key}]")
            if not isinstance(value, dict):
                raise self.error(f"[{key}] must be a table")
            for name in value:
                if name not in _KEYS[key]:
                    raise self.error(f"unknown key '{name}' in [{key}]")
        project = data.get("project", {})
        python = data.get("python", {})
        llm = data.get("llm", {})
        audit = data.get("audit", {})
        return Config(
            path=self.path,
            project=ProjectConfig(
                name=self.string(project, "project", "name", ""),
                entry=self.string(project, "project", "entry", "main.portun"),
            ),
            python=PythonConfig(
                pure=self.modules(python),
                path=self.strings(python, "python", "path", (".",)),
                isolation=self.isolation(python),
            ),
            llm=LLMConfig(
                provider=self.provider(llm),
                model=self.string(llm, "llm", "model", ""),
                max_retries=self.retries(llm),
            ),
            audit=AuditConfig(log=self.optional_string(audit, "audit", "log")),
            vars=self.values(data.get("vars", {})),
            mcp=self.servers(data.get("mcp", {})),
        )

    def servers(self, table: Any) -> dict[str, MCPServerConfig]:
        """``[mcp.<name>]`` sections (ADR-0085). ``env`` names variables; a value written
        there is refused without being repeated, since it is likely a key pasted by mistake
        and an error message ends up in terminals and CI logs."""
        if not isinstance(table, dict):
            raise self.error("[mcp] must be a table of servers, such as [mcp.files]")
        found: dict[str, MCPServerConfig] = {}
        for name, server in table.items():
            if not isinstance(server, dict):
                raise self.error(f"[mcp] {name}: each server is a section, such as [mcp.{name}]")
            if not SERVER_NAME.fullmatch(name):
                raise self.error(
                    f"[mcp] '{name}' is not a valid server name: use letters, digits, '_' and "
                    "'-', starting with a letter"
                )
            section = f"mcp.{name}"
            for key in server:
                if key not in MCP_KEYS:
                    raise self.error(f"unknown key '{key}' in [{section}]")
            command = self.string(server, section, "command", "")
            if not command:
                raise self.error(f"[{section}] needs a command")
            env = self.strings(server, section, "env", ())
            for number, item in enumerate(env, start=1):
                variable, assigned, _ = item.partition("=")
                if assigned and _ENV_NAME.fullmatch(variable):
                    raise self.error(
                        f"[{section}] env holds names of environment variables, not values: "
                        f"write {variable} and set it in the environment"
                    )
                if not _ENV_NAME.fullmatch(item):
                    raise self.error(
                        f"[{section}] env: item {number} is not the name of an environment variable"
                    )
            found[name] = MCPServerConfig(
                command=command,
                args=self.strings(server, section, "args", ()),
                env=env,
                timeout=self.timeout(server, section),
            )
        return found

    def timeout(self, table: dict[str, Any], section: str) -> int:
        value = table.get("timeout", 60)
        valid = isinstance(value, int) and not isinstance(value, bool)
        if not valid or not 1 <= value <= MCP_TIMEOUT_LIMIT:
            raise self.error(
                f"[{section}] timeout must be a whole number of seconds from 1 to "
                f"{MCP_TIMEOUT_LIMIT}"
            )
        return value

    def values(self, table: Any) -> dict[str, Any]:
        """``[vars]``: plain values only, so that what a program reads is exactly what a
        person sees in the file. A date or a nested table has no value in the language."""
        if not isinstance(table, dict):
            raise self.error("[vars] must be a table")
        for name, value in table.items():
            if not _VALUE_NAME.fullmatch(name):
                raise self.error(f"[vars] '{name}' is not a valid name")
            items = value if isinstance(value, list) else [value]
            if not all(_plain(item) for item in items):
                raise self.error(f"[vars] {name} must be {VALUE_TYPES}")
        return dict(table)

    def string(self, table: dict[str, Any], section: str, key: str, default: str) -> str:
        value = table.get(key, default)
        if not isinstance(value, str):
            raise self.error(f"[{section}] {key} must be a string")
        return value

    def optional_string(self, table: dict[str, Any], section: str, key: str) -> str | None:
        if key not in table:
            return None
        return self.string(table, section, key, "")

    def strings(
        self, table: dict[str, Any], section: str, key: str, default: tuple[str, ...]
    ) -> tuple[str, ...]:
        value = table.get(key, list(default))
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise self.error(f"[{section}] {key} must be a list of strings")
        return tuple(value)

    def modules(self, table: dict[str, Any]) -> tuple[str, ...]:
        names = self.strings(table, "python", "pure", ())
        for name in names:
            if not _MODULE_NAME.fullmatch(name):
                raise self.error(f"[python] pure: '{name}' is not a valid module name")
            if own_module(name):
                # ADR-0073: imported, Portun's sources and sinks would run as pure calls.
                raise self.error(
                    f"[python] pure: '{name}' is one of Portun's own modules and cannot be "
                    "a pure module"
                )
        return names

    def isolation(self, table: dict[str, Any]) -> str:
        value = self.string(table, "python", "isolation", "audit-hook")
        if value not in ("audit-hook", "process"):
            raise self.error('[python] isolation must be "audit-hook" or "process"')
        return value

    def provider(self, table: dict[str, Any]) -> str:
        value = self.string(table, "llm", "provider", "fake")
        if value not in PROVIDERS:
            choices = ", ".join(f'"{p}"' for p in PROVIDERS)
            raise self.error(f"[llm] provider must be one of {choices}")
        return value

    def retries(self, table: dict[str, Any]) -> int:
        value = table.get("max_retries", 2)
        valid = isinstance(value, int) and not isinstance(value, bool)
        if not valid or not 0 <= value <= MAX_RETRIES_LIMIT:
            raise self.error(
                f"[llm] max_retries must be a whole number from 0 to {MAX_RETRIES_LIMIT}"
            )
        return value


def _plain(value: Any) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    return isinstance(value, str | int | bool)


def load_config(path: Path) -> Config:
    """Read and validate one ``portun.toml``. Raises :class:`ConfigError`."""
    return _Reader(path).read()


def find_config(start: Path) -> Path | None:
    """The nearest ``portun.toml`` in ``start`` or one of its parent directories."""
    directory = start.resolve()
    for candidate in (directory, *directory.parents):
        path = candidate / CONFIG_FILE
        if path.is_file():
            return path
    return None


def config_for(program: Path) -> Config:
    """The configuration that applies to a program file (defaults if there is none)."""
    path = find_config(program.parent)
    return Config() if path is None else load_config(path)
