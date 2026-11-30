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


class ModelError(RuntimeError):
    """A provider could not produce an answer (config, network, API)."""


class ModelNotConfigured(ModelError):
    """The provider is missing required configuration (e.g. API key)."""


@dataclass
class Message:
    role: str  # "system" | "user" | "assistant"
    content: str


@dataclass
class Completion:
    text: str
    model: str
    family: str
    raw: dict = field(default_factory=dict)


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
        return Completion(text=text or "", model=self.model, family=self.family, raw=data)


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
        return Completion(text=text, model=self.model, family=self.family, raw=data)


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
        return Completion(text=text, model=self.model, family=self.family, raw={})


def provider_from_config(cfg: dict) -> ModelProvider:
    """Build a provider from a factory.yaml stage mapping."""
    kind = str(cfg.get("provider", "openai-compatible")).lower()
    if kind in ("openai-compatible", "openai", "ollama", "groq", "together"):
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
    if kind == "scripted":
        return ScriptedProvider(list(cfg.get("responses", [])), family=str(cfg.get("family", "scripted")))
    raise ModelError(f"unknown provider kind in config: {kind!r}")
