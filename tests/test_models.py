import pytest

from opensoftwarefactory.models import (AnthropicProvider, Message,
                                          ModelNotConfigured,
                                          OpenAICompatibleProvider,
                                          ScriptedProvider,
                                          provider_from_config)


def fake_openai_transport(captured):
    def transport(url, headers, payload, timeout):
        captured.update(url=url, headers=headers, payload=payload)
        return {"choices": [{"message": {"content": "hello from model"}}]}
    return transport


def test_openai_compatible_roundtrip():
    captured = {}
    p = OpenAICompatibleProvider(model="m1", family="openai", api_key="k",
                                 transport=fake_openai_transport(captured))
    out = p.complete([Message("user", "hi")])
    assert out.text == "hello from model"
    assert out.family == "openai"
    assert captured["url"].endswith("/chat/completions")
    assert captured["payload"]["model"] == "m1"
    assert captured["headers"]["Authorization"] == "Bearer k"


def test_openai_compatible_missing_key_is_clear_error(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    p = OpenAICompatibleProvider(model="m1")  # default api.openai.com
    with pytest.raises(ModelNotConfigured, match="OPENAI_API_KEY"):
        p.complete([Message("user", "hi")])


def test_local_endpoint_needs_no_key():
    captured = {}
    p = OpenAICompatibleProvider(model="llama", family="local",
                                 base_url="http://localhost:11434/v1",
                                 api_key_env=None,
                                 transport=fake_openai_transport(captured))
    out = p.complete([Message("user", "hi")])
    assert out.text == "hello from model"
    assert "Authorization" not in captured["headers"]


def test_anthropic_roundtrip_and_system_split():
    captured = {}

    def transport(url, headers, payload, timeout):
        captured.update(url=url, headers=headers, payload=payload)
        return {"content": [{"type": "text", "text": "claude says hi"},
                             {"type": "tool_use", "name": "x"}]}

    p = AnthropicProvider(model="claude-x", api_key="k", transport=transport)
    out = p.complete([Message("system", "be terse"), Message("user", "hi")])
    assert out.text == "claude says hi"
    assert out.family == "anthropic"
    assert captured["payload"]["system"] == "be terse"
    assert captured["payload"]["messages"] == [{"role": "user", "content": "hi"}]
    assert captured["headers"]["x-api-key"] == "k"


def test_anthropic_missing_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    p = AnthropicProvider()
    with pytest.raises(ModelNotConfigured, match="ANTHROPIC_API_KEY"):
        p.complete([Message("user", "hi")])


def test_scripted_provider_order_and_callable():
    p = ScriptedProvider(["one", "two"], family="fam")
    assert p.complete([Message("user", "a")]).text == "one"
    assert p.complete([Message("user", "b")]).text == "two"
    assert p.complete([Message("user", "c")]).text == "two"  # last repeats
    q = ScriptedProvider(lambda msgs: f"saw {len(msgs)}", family="fam")
    assert q.complete([Message("user", "a"), Message("user", "b")]).text == "saw 2"


def test_provider_from_config_families():
    a = provider_from_config({"provider": "ollama", "model": "llama3"})
    assert a.family == "local"
    b = provider_from_config({"provider": "anthropic", "model": "claude-x"})
    assert b.family == "anthropic"
    c = provider_from_config({"provider": "scripted", "family": "zzz", "responses": []})
    assert c.family == "zzz"
