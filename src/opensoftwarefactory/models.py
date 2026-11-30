"""Model providers: one interface, any model, tagged by family.

The factory is model-agnostic. A provider is configured per pipeline
stage (build, critic) and carries a ``family`` tag (e.g. ``openai``,
``anthropic``, ``meta``, ``local``). The factory enforces that the
critic's family differs from the builder's — a model does not grade
its own family's homework.

Providers:

- :class:`OpenAICompatibleProvider` — anything that speaks the
  OpenAI chat-completions API: OpenAI, Groq, Together, Fireworks,
  a local llama.cpp / vLLM / LM Studio server, and Ollama (via its
  ``/v1`` endpoint, no key needed).
- :class:`AnthropicProvider` — the Anthropic Messages API.
- :class:`GeminiProvider` — the native Google Gemini API.
- :class:`AzureOpenAIProvider` — Azure OpenAI deployments.
- :class:`ScriptedProvider` — canned responses for tests and demos.

No API keys exist in the factory's own environment story: keys come
from environment variables named in the config, and an unconfigured
provider fails with a clear setup message, never a fake answer.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Optional


from .errors import ModelNotConfigured, ProviderError

# Backwards-compatible names: the shared taxonomy lives in .errors.
# ``ModelError`` is the provider error; ``ModelNotConfigured`` is the
# missing-configuration subclass of it.
ModelError = ProviderError

__all__ = [
    "AnthropicProvider",
    "AzureOpenAIProvider",
    "Completion",
    "GeminiProvider",
    "Message",
    "ModelError",
    "ModelNotConfigured",
    "ModelProvider",
    "OpenAICompatibleProvider",
    "ScriptedProvider",
    "Transport",
    "Usage",
    "http_transport",
    "provider_from_config",
]


@dataclass
class Message:
    role: str  # "system" | "user" | "assistant"
    content: str


@dataclass
class Usage:
    """Token counts for one completion, as reported by the provider.

    Providers that do not report usage leave ``Completion.usage`` as
    ``None`` — the factory never invents numbers it was not given.
    (The one exception is :class:`ScriptedProvider`, whose synthetic
    counts are deterministic estimates for tests and demos.)
    """

    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class Completion:
    text: str
    model: str
    family: str
    raw: dict = field(default_factory=dict)
    usage: Usage | None = None


def _usage_from(raw, *key_pairs: tuple[str, str]) -> Usage | None:
    """Build a Usage from a provider's usage mapping.

    ``key_pairs`` are (input_key, output_key) spellings to try, in
    order. Missing or malformed usage returns None.
    """
    if not isinstance(raw, dict):
        return None
    for in_key, out_key in key_pairs:
        if in_key in raw or out_key in raw:
            try:
                return Usage(input_tokens=int(raw.get(in_key) or 0),
                             output_tokens=int(raw.get(out_key) or 0))
            except (TypeError, ValueError):
                return None
    return None


# A transport takes (url, headers, json_payload, timeout) and returns
# the decoded JSON response. Tests inject a fake; production uses HTTP.
Transport = Callable[[str, dict, dict, float], dict]


def http_transport(url: str, headers: dict, payload: dict, timeout: float) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:500]
        raise ModelError(f"HTTP {exc.code} from {url}: {body}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ModelError(f"could not reach {url}: {exc}") from exc


class ModelProvider:
    """Interface every provider implements."""

    name: str = "base"
    family: str = "unknown"
    model: str = ""

    def complete(self, messages: list[Message], *, temperature: float = 0.0,
                 max_tokens: int = 4096, timeout: float = 300.0) -> Completion:
        raise NotImplementedError

    def describe(self) -> str:
        return f"{self.name}:{self.model or '?'} (family: {self.family})"


class OpenAICompatibleProvider(ModelProvider):
    """Any OpenAI-compatible chat-completions endpoint."""

    name = "openai-compatible"

    def __init__(self, *, model: str, family: str = "openai",
                 base_url: str = "https://api.openai.com/v1",
                 api_key_env: str | None = "OPENAI_API_KEY",
                 api_key: str | None = None,
                 transport: Transport | None = None):
        self.model = model
        self.family = family
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self._api_key = api_key
        self._transport = transport or http_transport

    def _key(self) -> str | None:
        if self._api_key:
            return self._api_key
        if self.api_key_env:
            return os.environ.get(self.api_key_env)
        return None

    def complete(self, messages, *, temperature=0.0, max_tokens=4096, timeout=300.0):
        key = self._key()
        # Local servers (Ollama, llama.cpp) need no key; hosted ones do.
        is_local = any(h in self.base_url for h in ("localhost", "127.0.0.1", "0.0.0.0"))
        if not key and not is_local:
            raise ModelNotConfigured(
                f"no API key: set the {self.api_key_env} environment variable "
                f"(provider {self.name}, endpoint {self.base_url})"
            )
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        payload = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        data = self._transport(f"{self.base_url}/chat/completions", headers, payload, timeout)
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelError(f"unexpected response shape from {self.base_url}: {str(data)[:300]}") from exc
        usage = _usage_from(data.get("usage"),
                            ("prompt_tokens", "completion_tokens"),
                            ("input_tokens", "output_tokens"))
        return Completion(text=text or "", model=self.model, family=self.family,
                          raw=data, usage=usage)


class AnthropicProvider(ModelProvider):
    """The Anthropic Messages API."""

    name = "anthropic"
    family = "anthropic"

    def __init__(self, *, model: str = "claude-sonnet-4-5",
                 api_key_env: str | None = "ANTHROPIC_API_KEY",
                 api_key: str | None = None,
                 base_url: str = "https://api.anthropic.com",
                 transport: Transport | None = None):
        self.model = model
        self.api_key_env = api_key_env
        self._api_key = api_key
        self.base_url = base_url.rstrip("/")
        self._transport = transport or http_transport

    def _key(self) -> str | None:
        if self._api_key:
            return self._api_key
        if self.api_key_env:
            return os.environ.get(self.api_key_env)
        return None

    def complete(self, messages, *, temperature=0.0, max_tokens=4096, timeout=300.0):
        key = self._key()
        if not key:
            raise ModelNotConfigured(
                f"no API key: set the {self.api_key_env} environment variable "
                "(provider anthropic)"
            )
        system = "\n".join(m.content for m in messages if m.role == "system")
        turns = [{"role": m.role, "content": m.content} for m in messages if m.role != "system"]
        payload = {"model": self.model, "max_tokens": max_tokens,
                   "temperature": temperature, "messages": turns}
        if system:
            payload["system"] = system
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        data = self._transport(f"{self.base_url}/v1/messages", headers, payload, timeout)
        try:
            text = "".join(
                block.get("text", "") for block in data["content"] if block.get("type") == "text"
            )
        except (KeyError, TypeError) as exc:
            raise ModelError(f"unexpected response shape from Anthropic: {str(data)[:300]}") from exc
        usage = _usage_from(data.get("usage"), ("input_tokens", "output_tokens"))
        return Completion(text=text, model=self.model, family=self.family,
                          raw=data, usage=usage)


class ScriptedProvider(ModelProvider):
    """Canned responses, for tests and the offline demo.

    ``responses`` is either a list of strings (consumed in order; the
    last one repeats) or a callable ``(messages) -> str``.
    """

    name = "scripted"

    def __init__(self, responses, *, family: str = "scripted", model: str = "scripted-1"):
        self.family = family
        self.model = model
        self._responses = responses
        self._idx = 0
        self.calls: list[list[Message]] = []

    def complete(self, messages, *, temperature=0.0, max_tokens=4096, timeout=300.0):
        self.calls.append(list(messages))
        if callable(self._responses):
            text = self._responses(messages)
        else:
            if not self._responses:
                raise ModelError("ScriptedProvider has no responses configured")
            text = self._responses[min(self._idx, len(self._responses) - 1)]
            self._idx += 1
        # Deterministic synthetic usage (~4 chars per token), so tests
        # and demos can exercise usage reporting without a real API.
        usage = Usage(
            input_tokens=max(1, sum(len(m.content) for m in messages) // 4),
            output_tokens=max(1, len(text) // 4),
        )
        return Completion(text=text, model=self.model, family=self.family,
                          raw={}, usage=usage)


class GeminiProvider(ModelProvider):
    """The native Google Gemini API (generateContent)."""

    name = "gemini"
    family = "google"

    def __init__(self, *, model: str = "gemini-2.5-flash",
                 base_url: str = "https://generativelanguage.googleapis.com",
                 api_key_env: str | None = "GEMINI_API_KEY",
                 api_key: str | None = None,
                 transport: Transport | None = None):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self._api_key = api_key
        self._transport = transport or http_transport

    def _key(self) -> str | None:
        if self._api_key:
            return self._api_key
        if self.api_key_env:
            return os.environ.get(self.api_key_env)
        return None

    def complete(self, messages, *, temperature=0.0, max_tokens=4096, timeout=300.0):
        key = self._key()
        if not key:
            raise ModelNotConfigured(
                f"no API key: set the {self.api_key_env} environment variable "
                "(provider gemini)"
            )
        system = "\n".join(m.content for m in messages if m.role == "system")
        contents = [
            {"role": "model" if m.role == "assistant" else "user",
             "parts": [{"text": m.content}]}
            for m in messages if m.role != "system"
        ]
        payload: dict = {
            "contents": contents,
            "generationConfig": {"temperature": temperature,
                                 "maxOutputTokens": max_tokens},
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        headers = {"x-goog-api-key": key}
        url = f"{self.base_url}/v1beta/models/{self.model}:generateContent"
        data = self._transport(url, headers, payload, timeout)
        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(part.get("text", "") for part in parts)
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ModelError(f"unexpected response shape from Gemini: {str(data)[:300]}") from exc
        usage = _usage_from(data.get("usageMetadata"),
                            ("promptTokenCount", "candidatesTokenCount"))
        return Completion(text=text, model=self.model, family=self.family,
                          raw=data, usage=usage)


class AzureOpenAIProvider(ModelProvider):
    """Azure OpenAI: OpenAI-shaped API behind a deployment URL.

    ``model`` is the Azure *deployment* name. Authentication uses the
    ``api-key`` header (not a Bearer token), and every request carries
    the ``api-version`` query parameter.
    """

    name = "azure-openai"

    def __init__(self, *, model: str, family: str = "openai",
                 base_url: str | None = None,
                 api_version: str = "2024-10-21",
                 api_key_env: str | None = "AZURE_OPENAI_API_KEY",
                 api_key: str | None = None,
                 transport: Transport | None = None):
        self.model = model
        self.family = family
        self.base_url = base_url.rstrip("/") if base_url else None
        self.api_version = api_version
        self.api_key_env = api_key_env
        self._api_key = api_key
        self._transport = transport or http_transport

    def _key(self) -> str | None:
        if self._api_key:
            return self._api_key
        if self.api_key_env:
            return os.environ.get(self.api_key_env)
        return None

    def complete(self, messages, *, temperature=0.0, max_tokens=4096, timeout=300.0):
        if not self.base_url:
            raise ModelNotConfigured(
                "no base_url: set the Azure resource endpoint "
                "(e.g. https://myres.openai.azure.com) in the provider config "
                "(provider azure-openai)"
            )
        key = self._key()
        if not key:
            raise ModelNotConfigured(
                f"no API key: set the {self.api_key_env} environment variable "
                "(provider azure-openai)"
            )
        headers = {"api-key": key}
        payload = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        url = (f"{self.base_url}/openai/deployments/{self.model}/chat/completions"
               f"?api-version={self.api_version}")
        data = self._transport(url, headers, payload, timeout)
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelError(f"unexpected response shape from {self.base_url}: {str(data)[:300]}") from exc
        usage = _usage_from(data.get("usage"),
                            ("prompt_tokens", "completion_tokens"),
                            ("input_tokens", "output_tokens"))
        return Completion(text=text or "", model=self.model, family=self.family,
                          raw=data, usage=usage)


def provider_from_config(cfg: dict) -> ModelProvider:
    """Build a provider from a factory.yaml stage mapping."""
    kind = str(cfg.get("provider", "openai-compatible")).lower()
    if kind in ("openai-compatible", "openai", "ollama", "groq", "together",
                "mistral", "cohere"):
        base_url = cfg.get("base_url")
        if kind == "ollama" and not base_url:
            base_url = "http://localhost:11434/v1"
        return OpenAICompatibleProvider(
            model=str(cfg.get("model", "")),
            family=str(cfg.get("family", "openai" if kind != "ollama" else "local")),
            base_url=str(base_url or "https://api.openai.com/v1"),
            api_key_env=cfg.get("api_key_env", "OPENAI_API_KEY"),
        )
    if kind == "anthropic":
        return AnthropicProvider(
            model=str(cfg.get("model", "claude-sonnet-4-5")),
            api_key_env=cfg.get("api_key_env", "ANTHROPIC_API_KEY"),
        )
    if kind in ("gemini", "google"):
        return GeminiProvider(
            model=str(cfg.get("model", "gemini-2.5-flash")),
            base_url=str(cfg.get("base_url") or "https://generativelanguage.googleapis.com"),
            api_key_env=cfg.get("api_key_env", "GEMINI_API_KEY"),
        )
    if kind in ("azure", "azure-openai"):
        return AzureOpenAIProvider(
            model=str(cfg.get("model", "")),
            family=str(cfg.get("family", "openai")),
            base_url=cfg.get("base_url"),
            api_version=str(cfg.get("api_version", "2024-10-21")),
            api_key_env=cfg.get("api_key_env", "AZURE_OPENAI_API_KEY"),
        )
    if kind == "scripted":
        return ScriptedProvider(list(cfg.get("responses", [])), family=str(cfg.get("family", "scripted")))
    raise ModelError(f"unknown provider kind in config: {kind!r}")
