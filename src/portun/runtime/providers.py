"""The real LLM providers (SPEC §7.3): ``anthropic`` and ``openai``, optional extras.

Security reasoning:

* **I4, no tools.** Each request is built from a fixed set of parameters
  (:data:`ANTHROPIC_PARAMS`, :data:`OPENAI_PARAMS`). Nothing that can describe a tool, a function
  or a server-side capability is in either set, and :func:`checked_request` refuses any other
  key before the request leaves the process, so a later change cannot add one by mistake.
* **Keys.** Portun never reads, accepts or stores an API key. The SDK client finds its own
  credentials in the environment (``ANTHROPIC_API_KEY``, ``OPENAI_API_KEY``); there is no
  configuration key or command-line flag for one (ADR-0055).
* **Nothing secret in errors.** A failed call becomes ``R319`` with the exception's type name and
  HTTP status only, never its message, so a key or a prompt echoed by a server cannot reach the
  terminal or the audit log.
* **Fail closed.** A refusal, a cut-off answer or an empty answer stops the program (``R319``);
  ``llm.extract`` validates every answer itself, whatever the provider promises.

The SDKs are imported on the first call, so a program that never calls an LLM runs without
them. Real calls are never made by the test suite; ``scripts/smoke_real_llm.py`` makes them
by hand.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Mapping
from typing import Any, Final

from portun.runtime.llm import CALL_FAILED, TextModel, is_strict
from portun.runtime.values import Fault

ANTHROPIC_DEFAULT_MODEL: Final = "claude-opus-5-5"
MAX_TOKENS: Final = 16_000
TIMEOUT_SECONDS: Final = 120.0
SDK_RETRIES: Final = 2

ANTHROPIC_PARAMS: Final = frozenset(
    {"model", "max_tokens", "system", "messages", "output_config", "betas", "fallbacks"}
)
OPENAI_PARAMS: Final = frozenset({"model", "messages", "response_format"})
FALLBACK_BETA: Final = "server-side-fallback-2026-07-01"


def checked_request(provider: str, params: Mapping[str, Any], allowed: frozenset[str]) -> None:
    """Refuse a request with any parameter outside ``allowed`` (I4: never tools)."""
    extra = sorted(set(params) - allowed)
    if extra:
        raise Fault(
            CALL_FAILED, f"refusing to send the {provider} request: unexpected '{extra[0]}'"
        )


def describe_failure(exc: BaseException) -> str:
    """The exception's type name and HTTP status, never its message."""
    status = getattr(exc, "status_code", None)
    name = type(exc).__name__
    return f"{name} (HTTP {status})" if type(status) is int else name


def _import_sdk(module: str, extra: str) -> Any:
    try:
        return importlib.import_module(module)
    except ImportError:
        raise Fault(
            CALL_FAILED,
            f"the {module} package is not installed",
            [f'install it with: pip install "portun[{extra}]"'],
        ) from None


class AnthropicProvider(TextModel):
    """Claude through the Anthropic SDK. ``llm.extract`` asks for structured output when the
    record's schema allows it; the answer is validated either way."""

    name = "anthropic"

    def __init__(
        self,
        model: str = "",
        *,
        client: Any = None,
        client_factory: Callable[[], Any] | None = None,
        fallbacks: bool = True,
    ) -> None:
        self.default_model = model or ANTHROPIC_DEFAULT_MODEL
        self._client = client
        self._factory = client_factory
        self._fallbacks = fallbacks

    def _get_client(self) -> Any:
        if self._client is None:
            if self._factory is not None:
                self._client = self._factory()
            else:
                sdk = _import_sdk("anthropic", "anthropic")
                self._client = sdk.Anthropic(timeout=TIMEOUT_SECONDS, max_retries=SDK_RETRIES)
        return self._client

    def request(
        self, system: str | None, user: str, model: str | None, schema: dict[str, Any] | None
    ) -> dict[str, Any]:
        """The request parameters for one call (tested without a client)."""
        params: dict[str, Any] = {
            "model": model or self.default_model,
            "max_tokens": MAX_TOKENS,
            "messages": [{"role": "user", "content": user}],
        }
        if system is not None:
            params["system"] = system
        if schema is not None and is_strict(schema):
            params["output_config"] = {"format": {"type": "json_schema", "schema": schema}}
        if self._fallbacks:
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        checked_request(self.name, params, ANTHROPIC_PARAMS)
        return params

    def complete(
        self, system: str | None, user: str, model: str | None, schema: dict[str, Any] | None
    ) -> str:
        params = self.request(system, user, model, schema)
        try:
            client = self._get_client()
            messages = client.beta.messages if self._fallbacks else client.messages
            response = messages.create(**params)
        except Fault:
            raise
        except Exception as exc:  # any SDK failure; the message is never shown
            raise Fault(
                CALL_FAILED, f"the anthropic call failed: {describe_failure(exc)}"
            ) from None
        usage = getattr(response, "usage", None)
        self.count(getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None))
        stop = getattr(response, "stop_reason", None)
        if stop == "refusal":
            raise Fault(CALL_FAILED, "the model declined to answer (stop_reason: refusal)")
        if stop == "max_tokens":
            raise Fault(CALL_FAILED, f"the answer was cut off at {MAX_TOKENS} tokens")
        text = "".join(
            block.text for block in getattr(response, "content", []) if block.type == "text"
        )
        if not text:
            raise Fault(CALL_FAILED, "the model's answer contained no text")
        return text


class OpenAIProvider(TextModel):
    """A model through the OpenAI SDK (chat completions). There is no default model: set
    ``[llm] model`` or pass ``model=`` in the program."""

    name = "openai"

    def __init__(
        self,
        model: str = "",
        *,
        client: Any = None,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.default_model = model or None
        self._client = client
        self._factory = client_factory

    def _get_client(self) -> Any:
        if self._client is None:
            if self._factory is not None:
                self._client = self._factory()
            else:
                sdk = _import_sdk("openai", "openai")
                self._client = sdk.OpenAI(timeout=TIMEOUT_SECONDS, max_retries=SDK_RETRIES)
        return self._client

    def request(
        self,
        system: str | None,
        user: str,
        model: str | None,
        schema: dict[str, Any] | None,
    ) -> dict[str, Any]:
        chosen = model or self.default_model
        if not chosen:
            raise Fault(
                CALL_FAILED,
                "the openai provider needs a model",
                ['set [llm] model in portun.toml, or pass model="..." in the program'],
            )
        messages = [] if system is None else [{"role": "system", "content": system}]
        messages.append({"role": "user", "content": user})
        params: dict[str, Any] = {"model": chosen, "messages": messages}
        if schema is not None and is_strict(schema):
            params["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "record", "schema": schema, "strict": True},
            }
        checked_request(self.name, params, OPENAI_PARAMS)
        return params

    def complete(
        self, system: str | None, user: str, model: str | None, schema: dict[str, Any] | None
    ) -> str:
        params = self.request(system, user, model, schema)
        try:
            response = self._get_client().chat.completions.create(**params)
        except Fault:
            raise
        except Exception as exc:  # any SDK failure; the message is never shown
            raise Fault(CALL_FAILED, f"the openai call failed: {describe_failure(exc)}") from None
        usage = getattr(response, "usage", None)
        self.count(getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None))
        choices = getattr(response, "choices", None) or []
        if not choices:
            raise Fault(CALL_FAILED, "the model's answer contained no choices")
        choice = choices[0]
        if getattr(choice, "finish_reason", None) == "length":
            raise Fault(CALL_FAILED, "the answer was cut off by the model's length limit")
        message = choice.message
        if getattr(message, "refusal", None):
            raise Fault(CALL_FAILED, "the model declined to answer")
        text = getattr(message, "content", None)
        if type(text) is not str or not text:
            raise Fault(CALL_FAILED, "the model's answer contained no text")
        return text
