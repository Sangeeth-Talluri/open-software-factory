"""v0.2 providers: Gemini, Azure OpenAI, token usage, error re-exports."""

import pytest

from opensoftwarefactory import errors
from opensoftwarefactory.models import (AnthropicProvider, AzureOpenAIProvider,
                                          GeminiProvider, Message, ModelError,
                                          ModelNotConfigured,
                                          OpenAICompatibleProvider,
                                          ScriptedProvider, Usage,
                                          provider_from_config)


def test_model_error_is_shared_provider_error():
    assert ModelError is errors.ProviderError
    assert ModelNotConfigured is errors.ModelNotConfigured
    assert issubclass(ModelNotConfigured, ModelError)


def test_usage_total_property():
    u = Usage(input_tokens=3, output_tokens=4)
    assert u.total == 7
    assert Usage().total == 0


# ----------------------------------------------------------------------
# Gemini
# ----------------------------------------------------------------------

def gemini_transport(captured, response=None):
    def transport(url, headers, payload, timeout):
        captured.update(url=url, headers=headers, payload=payload)
        return response if response is not None else {
            "candidates": [{"content": {"parts": [{"text": "Hello, "},
                                                   {"text": "world"}]}}],
            "usageMetadata": {"promptTokenCount": 11,
                              "candidatesTokenCount": 7,
                              "totalTokenCount": 18},
        }
    return transport


def test_gemini_roundtrip_shape_and_usage():
    captured = {}
    p = GeminiProvider(model="gemini-x", api_key="k",
                       transport=gemini_transport(captured))
    out = p.complete([Message("system", "be terse"),
                      Message("user", "hi"),
                      Message("assistant", "hey"),
                      Message("user", "again")])
    assert out.text == "Hello, world"  # parts joined
    assert out.family == "google"
    assert captured["url"].endswith("/v1beta/models/gemini-x:generateContent")
    assert captured["headers"]["x-goog-api-key"] == "k"
    assert captured["payload"]["systemInstruction"] == {"parts": [{"text": "be terse"}]}
    assert captured["payload"]["contents"] == [
        {"role": "user", "parts": [{"text": "hi"}]},
        {"role": "model", "parts": [{"text": "hey"}]},  # assistant -> model
        {"role": "user", "parts": [{"text": "again"}]},
    ]
    assert captured["payload"]["generationConfig"]["maxOutputTokens"] == 4096
    assert out.usage == Usage(input_tokens=11, output_tokens=7)
    assert out.usage.total == 18


def test_gemini_missing_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    p = GeminiProvider(transport=gemini_transport({}))
    with pytest.raises(ModelNotConfigured, match="GEMINI_API_KEY"):
        p.complete([Message("user", "hi")])


def test_gemini_malformed_response():
    p = GeminiProvider(api_key="k", transport=gemini_transport({}, response={"nope": 1}))
    with pytest.raises(ModelError, match="unexpected response shape"):
        p.complete([Message("user", "hi")])


def test_gemini_usage_absent_is_none():
    response = {"candidates": [{"content": {"parts": [{"text": "x"}]}}]}
    p = GeminiProvider(api_key="k", transport=gemini_transport({}, response=response))
    out = p.complete([Message("user", "hi")])
    assert out.text == "x"
    assert out.usage is None


# ----------------------------------------------------------------------
# Azure OpenAI
# ----------------------------------------------------------------------

def azure_transport(captured):
    def transport(url, headers, payload, timeout):
        captured.update(url=url, headers=headers, payload=payload)
        return {"choices": [{"message": {"content": "azure says hi"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 3,
                          "total_tokens": 8}}
    return transport


def test_azure_roundtrip_url_header_and_usage():
    captured = {}
    p = AzureOpenAIProvider(model="my-deployment", api_key="k",
                            base_url="https://myres.openai.azure.com",
                            transport=azure_transport(captured))
    out = p.complete([Message("user", "hi")])
    assert out.text == "azure says hi"
    assert captured["url"] == (
        "https://myres.openai.azure.com/openai/deployments/my-deployment"
        "/chat/completions?api-version=2024-10-21")
    assert captured["headers"]["api-key"] == "k"
    assert "Authorization" not in captured["headers"]  # api-key, not Bearer
    assert out.usage == Usage(input_tokens=5, output_tokens=3)


def test_azure_missing_base_url():
    p = AzureOpenAIProvider(model="dep", api_key="k",
                            transport=azure_transport({}))
    with pytest.raises(ModelNotConfigured, match="base_url"):
        p.complete([Message("user", "hi")])


def test_azure_missing_key(monkeypatch):
    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
    p = AzureOpenAIProvider(model="dep",
                            base_url="https://myres.openai.azure.com",
                            transport=azure_transport({}))
    with pytest.raises(ModelNotConfigured, match="AZURE_OPENAI_API_KEY"):
        p.complete([Message("user", "hi")])


# ----------------------------------------------------------------------
# Usage on existing providers
# ----------------------------------------------------------------------

def test_openai_usage_parsed_prompt_completion_keys():
    def transport(url, headers, payload, timeout):
        return {"choices": [{"message": {"content": "hi"}}],
                "usage": {"prompt_tokens": 9, "completion_tokens": 4}}

    p = OpenAICompatibleProvider(model="m", api_key="k", transport=transport)
    out = p.complete([Message("user", "hi")])
    assert out.usage == Usage(input_tokens=9, output_tokens=4)


def test_openai_usage_parsed_input_output_keys():
    def transport(url, headers, payload, timeout):
        return {"choices": [{"message": {"content": "hi"}}],
                "usage": {"input_tokens": 6, "output_tokens": 2}}

    p = OpenAICompatibleProvider(model="m", api_key="k", transport=transport)
    out = p.complete([Message("user", "hi")])
    assert out.usage == Usage(input_tokens=6, output_tokens=2)


def test_openai_usage_absent_is_none():
    def transport(url, headers, payload, timeout):
        return {"choices": [{"message": {"content": "hi"}}]}

    p = OpenAICompatibleProvider(model="m", api_key="k", transport=transport)
    out = p.complete([Message("user", "hi")])
    assert out.usage is None  # never invented


def test_anthropic_usage_parsed():
    def transport(url, headers, payload, timeout):
        return {"content": [{"type": "text", "text": "hi"}],
                "usage": {"input_tokens": 12, "output_tokens": 5}}

    p = AnthropicProvider(model="c", api_key="k", transport=transport)
    out = p.complete([Message("user", "hi")])
    assert out.usage == Usage(input_tokens=12, output_tokens=5)


def test_scripted_usage_is_deterministic():
    p = ScriptedProvider(["abcdefgh"], family="fam")
    out = p.complete([Message("user", "12345678"), Message("system", "abcd")])
    # input: (8 + 4) chars // 4 = 3; output: 8 chars // 4 = 2
    assert out.usage == Usage(input_tokens=3, output_tokens=2)
    q = ScriptedProvider(["abcdefgh"], family="fam")
    assert q.complete([Message("user", "12345678"),
                       Message("system", "abcd")]).usage == out.usage


def test_scripted_usage_minimum_one():
    p = ScriptedProvider(["x"], family="fam")
    out = p.complete([Message("user", "")])
    assert out.usage == Usage(input_tokens=1, output_tokens=1)


# ----------------------------------------------------------------------
# provider_from_config
# ----------------------------------------------------------------------

def test_provider_from_config_gemini_and_google():
    for kind in ("gemini", "google"):
        p = provider_from_config({"provider": kind, "model": "gemini-x"})
        assert isinstance(p, GeminiProvider)
        assert p.family == "google"
        assert p.model == "gemini-x"


def test_provider_from_config_azure():
    for kind in ("azure", "azure-openai"):
        p = provider_from_config({"provider": kind, "model": "dep",
                                  "base_url": "https://r.openai.azure.com",
                                  "api_version": "2024-02-01"})
        assert isinstance(p, AzureOpenAIProvider)
        assert p.base_url == "https://r.openai.azure.com"
        assert p.api_version == "2024-02-01"
        assert p.family == "openai"


def test_provider_from_config_openai_compatible_aliases():
    for kind in ("mistral", "cohere"):
        p = provider_from_config({"provider": kind, "model": "m",
                                  "base_url": "https://example.invalid/v1"})
        assert isinstance(p, OpenAICompatibleProvider)
