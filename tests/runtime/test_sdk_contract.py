"""The SDKs must accept the arguments. Only their HTTP transport is a fake."""

from __future__ import annotations

import importlib
import inspect
import json

import pytest

from portun.runtime.providers import AnthropicProvider, OpenAIProvider
from portun.runtime.values import Fault


@pytest.mark.parametrize("name", ["anthropic", "openai"])
@pytest.mark.parametrize("mode", ["text", "schema", "cut", "timeout"])
def test_provider_sdk(name, mode):
    sdk = pytest.importorskip(name)
    factory = sdk.Anthropic if name == "anthropic" else sdk.OpenAI
    # SDK releases use either httpx or httpx2. Match their client type.
    annotations = str(inspect.signature(factory))
    http = importlib.import_module("httpx2" if "httpx2" in annotations else "httpx")
    requests = []
    schema = {"type": "object", "properties": {}, "additionalProperties": False}

    def respond(request):
        requests.append(json.loads(request.content))
        if mode == "timeout":
            raise http.ReadTimeout("test timeout", request=request)
        if name == "anthropic":
            data = {
                "content": [{"type": "text", "text": "{}"}],
                "stop_reason": "max_tokens" if mode == "cut" else "end_turn",
            }
        else:
            data = {
                "choices": [
                    {
                        "message": {"content": "{}"},
                        "finish_reason": "length" if mode == "cut" else "stop",
                    }
                ]
            }
        return http.Response(200, json=data)

    with http.Client(transport=http.MockTransport(respond)) as client:
        real = factory(api_key="dummy", http_client=client, max_retries=0)
        provider = (AnthropicProvider if name == "anthropic" else OpenAIProvider)(
            "demo", client=real
        )
        if mode in {"cut", "timeout"}:
            with pytest.raises(Fault) as caught:
                provider.complete(None, "hello", None, None)
            assert caught.value.code == "R319"
        else:
            assert (
                provider.complete(None, "hello", None, schema if mode == "schema" else None) == "{}"
            )
    [payload] = requests
    assert "tools" not in payload
    if mode == "schema":
        assert ("output_config" if name == "anthropic" else "response_format") in payload


@pytest.mark.parametrize(
    ("module", "provider"),
    [("anthropic", AnthropicProvider), ("openai", OpenAIProvider)],
)
def test_default_sdk_client_can_be_constructed_without_injected_transport(
    module, provider, monkeypatch
):
    pytest.importorskip(module)
    monkeypatch.setenv(f"{module.upper()}_API_KEY", "dummy")
    client = provider("demo")._get_client()
    client.close()
