"""``portun.toml`` loading and validation (SPEC §10.2, ADR-0034).

The file is found by walking up from the program's directory. Every section, key, type and
value is validated, and anything unknown is an error: a typo such as ``[pyhton]`` must never
silently change how a program runs. ``isolation = "process"`` is accepted here; a machine
that cannot provide the sandbox refuses to run the program (ADR-0061).
"""

from __future__ import annotations

import ipaddress
import math
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from urllib.parse import SplitResult, urlsplit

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
MCP_KEYS = ("command", "args", "env", "timeout", "url", "bearer_env")
MCP_TIMEOUT_LIMIT = 600
APPROVAL_TIMEOUT_LIMIT = 86400
"""The longest an approval command may take to answer one request: a day (ADR-0089)."""
APPROVAL_TIMEOUT_DEFAULT = 300
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")
"""The hosts a server may be reached at over plain ``http://`` (ADR-0087)."""
_HOST_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9])?")


class ConfigError(Exception):
    """``portun.toml`` is invalid. The message starts with the file path."""


@dataclass(frozen=True, slots=True)
class Budget:
    calls: int
    parameter: str | None
    maximum: int | float | None
    failures: int | None


@dataclass(frozen=True, slots=True)
class Operator:
    limits: dict[str, int] = field(default_factory=dict)
    budgets: dict[str, Budget] = field(default_factory=dict)
    allowed_sinks: tuple[str, ...] | None = None
    allowed_tools: tuple[str, ...] | None = None

    def summary(self) -> str:
        parts = []
        for key, names in (
            ("allowed_sinks", self.allowed_sinks),
            ("allowed_tools", self.allowed_tools),
        ):
            if names is not None:
                parts.append(f"{key}=[{','.join(names)}]")
        parts.extend(f"{key}={value}" for key, value in self.limits.items())
        for name, b in self.budgets.items():
            item = f"{name}(calls={b.calls}"
            if b.parameter:
                item += f",sum({b.parameter})<={b.maximum}"
            if b.failures:
                item += f",failures={b.failures}"
            parts.append(item + ")")
        return " ".join(parts)


@dataclass(frozen=True, slots=True)
class PlanLimits:
    """``[plan]`` (ADR-0095): how much a generated plan may do before it is stopped (rule 9
    of ADR-0084). The call that would go past a limit is not made, and the run stops."""

    max_sink_calls: int = 10
    """Sink calls, counted when a call is about to happen, before a person is asked."""
    max_llm_calls: int = 25
    """Calls of ``llm.ask`` and ``llm.extract``."""
    max_steps: int = 10_000
    """Statements executed and iterations of comprehensions."""

    def json(self) -> dict[str, int]:
        return {
            "max_sink_calls": self.max_sink_calls,
            "max_llm_calls": self.max_llm_calls,
            "max_steps": self.max_steps,
        }


PLAN_LIMIT_RANGES: dict[str, int] = {
    "max_sink_calls": 1000,
    "max_llm_calls": 1000,
    "max_steps": 1_000_000,
}
"""The largest value of each key of ``[plan]``; the smallest is 1."""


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
class ApprovalsConfig:
    """``[approvals]``: the command that ``portun run --approvals command`` asks (ADR-0089).

    It is found and started like an MCP server's command (ADR-0085): ``env`` holds names of
    environment variables, never values, and the command gets those and nothing else of
    Portun's environment."""

    command: str
    args: tuple[str, ...] = ()
    env: tuple[str, ...] = ()
    timeout: int = APPROVAL_TIMEOUT_DEFAULT
    """Seconds the command has to answer one request; then the answer is no."""


@dataclass(frozen=True, slots=True)
class MCPServerConfig:
    """``[mcp.<name>]``: how to start one MCP server over stdio (ADR-0085), or where to reach
    it over Streamable HTTP (ADR-0087): ``command`` or ``url``, never both.

    ``env`` and ``bearer_env`` hold names of environment variables, never values: a key
    stays in the environment and reaches only the server that names it, and nothing here
    is written to the audit log but the origin of a url."""

    command: str = ""
    args: tuple[str, ...] = ()
    env: tuple[str, ...] = ()
    timeout: int = 60
    """Seconds to wait for one answer of the server (over HTTP: for the whole request)."""
    url: str | None = None
    bearer_env: str | None = None
    """The variable whose value is sent as ``Authorization: Bearer ...`` to the url."""

    @property
    def origin(self) -> str | None:
        """``scheme://host:port`` of the url, the only part of it that is ever logged."""
        if self.url is None:
            return None
        return url_origin(urlsplit(self.url))


def url_origin(parts: SplitResult) -> str:
    """The origin of a valid url: lowercase scheme and host, the port always written."""
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port or (443 if scheme == "https" else 80)
    shown = f"[{host}]" if ":" in host else host
    return f"{scheme}://{shown}:{port}"


def url_problem(url: str) -> str | None:
    """Why ``url`` cannot be the address of an MCP server, or None (ADR-0087). The message
    never repeats the url: a user name, a password or a key may be in it."""
    if not all("!" <= char <= "~" for char in url):
        return "may hold only visible ASCII characters, without spaces"
    try:
        parts = urlsplit(url)
    except ValueError:  # brackets around something that is not an IPv6 address
        return "has an invalid host"
    scheme = parts.scheme.lower()
    if scheme not in ("https", "http") or not url.lower().startswith(f"{scheme}://"):
        return "must start with https://"
    if "@" in parts.netloc:
        return "holds a user name or password; give a key with bearer_env instead"
    host = parts.hostname
    if not host:
        return "has no host"
    if parts.netloc.startswith("["):
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            return "has an invalid host"
        if "%" in host:  # a zone id names an interface of this machine, not a server
            return "has an invalid host"
        after = parts.netloc.split("]", 1)[1]
        if after and not after.startswith(":"):
            return "has an invalid host"
    elif not _HOST_NAME.fullmatch(host):
        return "has an invalid host"
    try:
        port = parts.port
    except ValueError:
        return "has an invalid port"
    if port == 0:
        return "has an invalid port"
    if "#" in url:
        return "has a fragment (#...), which is never sent to a server"
    if scheme == "http" and host.lower() not in LOOPBACK_HOSTS:
        return "uses http:// for a host other than 127.0.0.1, ::1 or localhost; use https://"
    return None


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
    approvals: ApprovalsConfig | None = None
    """``[approvals]``: the command that answers approval requests, if there is one."""
    allowlists: dict[str, str] = field(default_factory=dict)
    """``[allowlists]``: the files ``allowlist.named("name")`` reads, each a path relative to
    ``portun.toml`` with ``/`` (ADR-0090)."""
    operator: Operator = field(default_factory=Operator)
    plan: PlanLimits = field(default_factory=PlanLimits)
    """``[plan]``: the limits of a plan that ``portun plan`` generated (ADR-0095)."""
    warnings: tuple[str, ...] = ()
    """Problems that do not stop a program, each starting with the file path."""

    @property
    def root(self) -> Path | None:
        """The directory that holds ``portun.toml``."""
        return None if self.path is None else self.path.parent


_KEYS: dict[str, tuple[str, ...]] = {
    "project": ("name", "entry"),
    "python": ("pure", "path", "isolation"),
    "llm": ("provider", "model", "max_retries"),
    "audit": ("log",),
    "approvals": ("command", "args", "env", "timeout"),
    "limits": ("max_sink_calls", "max_llm_calls", "max_steps"),
    "policy": ("allowed_sinks", "allowed_tools"),
    "plan": tuple(PLAN_LIMIT_RANGES),
}


def _tool_name(name: object) -> bool:
    return isinstance(name, str) and bool(re.fullmatch(r"[A-Za-z0-9_.-]+", name))


class _Reader:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.warnings: list[str] = []

    def error(self, message: str) -> ConfigError:
        return ConfigError(f"{display_path(self.path)}: {message}")

    def warn(self, message: str) -> None:
        self.warnings.append(f"{display_path(self.path)}: {message}")

    def operator(self, data: dict[str, Any]) -> Operator:
        limits = data.get("limits", {})
        for key, count in limits.items():
            if type(count) is not int or count < 0:
                raise self.error(f"limits.{key} must be a nonnegative integer")
        policy = data.get("policy", {})
        sinks = policy.get("allowed_sinks")
        tools = policy.get("allowed_tools")
        if sinks is not None and (
            not isinstance(sinks, list)
            or any(k not in ("local", "external", "public", "dangerous") for k in sinks)
        ):
            raise self.error("policy.allowed_sinks must be a list of sink kinds")
        if tools is not None and (
            not isinstance(tools, list) or not all(_tool_name(t) for t in tools)
        ):
            raise self.error("policy.allowed_tools must be a list of tool names")
        budgets = {}
        raw = data.get("budgets", {})
        if not isinstance(raw, dict):
            raise self.error("[budgets] must be a table")
        for name, table in raw.items():
            if not _tool_name(name) or not isinstance(table, dict):
                raise self.error("each budget must be a table with a tool name")
            path = f"budgets.{name}"
            for key in table:
                if key not in ("calls", "sum", "max", "failures"):
                    raise self.error(f"unknown key '{key}' in [{path}]")
            if "calls" not in table:
                raise self.error(f"{path} requires calls")
            calls = table["calls"]
            if type(calls) is not int or calls < 0:
                raise self.error(f"{path}.calls must be a nonnegative integer")
            failures = table.get("failures")
            if failures is not None and (type(failures) is not int or failures < 1):
                raise self.error(f"{path}.failures must be a positive integer")
            parameter, maximum = table.get("sum"), table.get("max")
            if (parameter is None) != (maximum is None):
                raise self.error(f"{path} requires sum and max together")
            if parameter is not None:
                if not isinstance(parameter, str) or not _VALUE_NAME.fullmatch(parameter):
                    raise self.error(f"{path}.sum must be a parameter name")
                if (
                    type(maximum) not in (int, float)
                    or maximum < 0
                    or (type(maximum) is float and not math.isfinite(maximum))
                ):
                    raise self.error(f"{path}.max must be a finite nonnegative number")
            budgets[name] = Budget(calls, parameter, maximum, failures)
        return Operator(
            limits,
            budgets,
            None if sinks is None else tuple(sinks),
            None if tools is None else tuple(tools),
        )

    def read(self) -> Config:
        try:
            data = tomllib.loads(self.path.read_text(encoding="utf-8-sig"))
        except tomllib.TOMLDecodeError as exc:
            raise self.error(f"invalid TOML: {exc}") from None
        except (OSError, UnicodeDecodeError) as exc:
            raise self.error(f"cannot read the file: {exc}") from None
        for key, value in data.items():
            if key in ("vars", "mcp", "allowlists", "budgets"):
                continue  # their keys are names the developer chose: `values`, `servers`, ...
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
            operator=self.operator(data),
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
            approvals=self.approvals(data.get("approvals")),
            allowlists=self.allowlists(data.get("allowlists", {})),
            plan=self.plan_limits(data.get("plan", {})),
            warnings=tuple(self.warnings),
        )

    def plan_limits(self, table: dict[str, Any]) -> PlanLimits:
        """``[plan]`` (ADR-0095): whole numbers from 1 up to the limit of each key."""
        found: dict[str, int] = {}
        for key, largest in PLAN_LIMIT_RANGES.items():
            if key not in table:
                continue
            value = table[key]
            if type(value) is not int or not 1 <= value <= largest:
                raise self.error(f"[plan] {key} must be a whole number from 1 to {largest}")
            found[key] = value
        return PlanLimits(**found)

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
            if "command" in server and "url" in server:
                raise self.error(f"[{section}] has both a command and a url; give one of them")
            if "url" in server:
                found[name] = self.url_server(server, section)
                continue
            command = self.string(server, section, "command", "")
            if not command:
                raise self.error(f"[{section}] needs a command or a url")
            if "bearer_env" in server:
                raise self.error(
                    f"[{section}] bearer_env is for a server at a url; a server started by a "
                    "command gets its key through env"
                )
            found[name] = MCPServerConfig(
                command=command,
                args=self.strings(server, section, "args", ()),
                env=self.env_names(server, section),
                timeout=self.timeout(server, section),
            )
        return found

    def approvals(self, table: dict[str, Any] | None) -> ApprovalsConfig | None:
        """``[approvals]`` (ADR-0089): validated like the section of an MCP server started by
        a command, with a time limit of up to a day, since a person may answer from a phone."""
        if table is None:
            return None
        command = self.string(table, "approvals", "command", "")
        if not command:
            raise self.error("[approvals] needs a command")
        return ApprovalsConfig(
            command=command,
            args=self.strings(table, "approvals", "args", ()),
            env=self.env_names(table, "approvals"),
            timeout=self.timeout(
                table, "approvals", APPROVAL_TIMEOUT_LIMIT, APPROVAL_TIMEOUT_DEFAULT
            ),
        )

    def allowlists(self, table: Any) -> dict[str, str]:
        """``[allowlists]`` (ADR-0090): a name for each list file of the project. A path stays
        inside the folder of ``portun.toml``, so the files that decide destinations are found
        and reviewed with the program; ``\\`` is read as ``/``."""
        if not isinstance(table, dict):
            raise self.error("[allowlists] must be a table")
        found: dict[str, str] = {}
        for name, value in table.items():
            if not _VALUE_NAME.fullmatch(name):
                raise self.error(f"[allowlists] '{name}' is not a valid name")
            if not isinstance(value, str) or not value.strip():
                raise self.error(
                    f"[allowlists] {name} must be the path of a file, relative to portun.toml"
                )
            path = value.replace("\\", "/")
            if (
                PurePosixPath(path).is_absolute()
                or PureWindowsPath(value).drive
                or ".." in PurePosixPath(path).parts
            ):
                raise self.error(
                    f"[allowlists] {name} must stay inside the folder of portun.toml: "
                    "no absolute path and no '..'"
                )
            found[name] = path
        return found

    def env_names(self, table: dict[str, Any], section: str) -> tuple[str, ...]:
        """``env``: names of environment variables. A value written there is refused without
        being repeated, since it is likely a key pasted by mistake and an error message ends
        up in terminals and CI logs."""
        env = self.strings(table, section, "env", ())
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
        return env

    def url_server(self, server: dict[str, Any], section: str) -> MCPServerConfig:
        """A server reached over Streamable HTTP (ADR-0087). Nothing in a message repeats
        the url or the value given for ``bearer_env``: either may hold a key."""
        url = self.string(server, section, "url", "")
        if not url:
            raise self.error(f"[{section}] needs a command or a url")
        problem = url_problem(url)
        if problem is not None:
            raise self.error(f"[{section}] url {problem}")
        for key in ("args", "env"):
            if key in server:
                raise self.error(
                    f"[{section}] {key} is for a server started by a command, not for one at a url"
                )
        bearer = self.optional_string(server, section, "bearer_env")
        if bearer is not None and not _ENV_NAME.fullmatch(bearer):
            raise self.error(f"[{section}] bearer_env is not the name of an environment variable")
        if urlsplit(url).query or "?" in url:
            self.warn(
                f"[{section}] url has a query (?...); a key belongs in a header (bearer_env), "
                "not in the address"
            )
        return MCPServerConfig(url=url, bearer_env=bearer, timeout=self.timeout(server, section))

    def timeout(
        self,
        table: dict[str, Any],
        section: str,
        limit: int = MCP_TIMEOUT_LIMIT,
        default: int = 60,
    ) -> int:
        value = table.get("timeout", default)
        valid = isinstance(value, int) and not isinstance(value, bool)
        if not valid or not 1 <= value <= limit:
            raise self.error(
                f"[{section}] timeout must be a whole number of seconds from 1 to {limit}"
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
