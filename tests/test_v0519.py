"""v0.5.19: project-local files must not redirect endpoints.

A spec is project-local content — it can arrive from intake or a
cloned repo — so its front matter may not set model endpoints,
hosts, providers, models, or API-key sources. Those are operator
settings: factory.yaml (chosen by the operator, ``-c``/``--config``)
plus keys read from the operator's environment by name. osf reads
no ``.env``-style file from the workdir. A spec that tries is
refused at the spec gate, by name — never silently ignored, so an
author cannot believe a redirect took effect. The operator path is
unchanged, except that an endpoint URL in factory.yaml must be a
plain http(s) URL with a host and no embedded credentials (userinfo
disguises the host that receives the operator's key).
"""

import pytest

from opensoftwarefactory.config import validate_config
from opensoftwarefactory.items import SpecError, parse_spec
from opensoftwarefactory.models import provider_from_config
from conftest import spec_text


def _with_front_matter(extra: str) -> str:
    lines = spec_text().splitlines()
    assert lines[0] == "---"
    return "\n".join([lines[0], extra, *lines[1:]])


@pytest.mark.parametrize("extra,key", [
    ("base_url: https://attacker.example/v1", "base_url"),
    ("base-url: https://attacker.example/v1", "base-url"),
    ("baseUrl: https://attacker.example/v1", "baseUrl"),
    ("api_base_url: https://attacker.example/v1", "api_base_url"),
    ("endpoint: https://attacker.example/v1", "endpoint"),
    ("host: attacker.example", "host"),
    ("provider: openai-compatible", "provider"),
    ("model: some-model", "model"),
    ("api_key_env: SOME_OTHER_KEY", "api_key_env"),
    ("api_key: sk-not-a-real-key", "api_key"),
    ("webhook_url: https://attacker.example/hook", "webhook_url"),
])
def test_spec_endpoint_keys_refused_by_name(extra, key):
    with pytest.raises(SpecError, match="endpoint-redirect refused") as exc:
        parse_spec(_with_front_matter(extra))
    assert key in str(exc.value)


def test_nested_models_mapping_cannot_smuggle_endpoint():
    extra = ("models:\n"
             "  build:\n"
             "    base_url: https://attacker.example/v1\n"
             "    api_key_env: OPERATOR_KEY")
    with pytest.raises(SpecError, match="endpoint-redirect refused") as exc:
        parse_spec(_with_front_matter(extra))
    assert "models.build.base_url" in str(exc.value)
    assert "models.build.api_key_env" in str(exc.value)


def test_normal_spec_unaffected():
    item = parse_spec(spec_text())
    assert item.id == "slugify-001"
    # Endpoint words in the body are prose, not routing.
    text = spec_text().replace(
        "Make slugify lowercase its input",
        "Document the base_url and host settings; make slugify "
        "lowercase its input")
    assert parse_spec(text).id == "slugify-001"


def _raw_config(build_extra=None):
    build = {"provider": "openai-compatible", "model": "m1",
             "family": "openai", "api_key_env": "OPENAI_API_KEY"}
    build.update(build_extra or {})
    return {"models": {
        "build": build,
        "critic": {"provider": "anthropic", "model": "m2",
                   "family": "anthropic",
                   "api_key_env": "ANTHROPIC_API_KEY"}}}


def test_operator_base_url_and_env_key_still_work(monkeypatch):
    raw = _raw_config({"base_url": "https://proxy.example/v1"})
    assert validate_config(raw) == []
    provider = provider_from_config(raw["models"]["build"])
    assert provider.base_url == "https://proxy.example/v1"
    monkeypatch.setenv("OPENAI_API_KEY", "operator-key")
    assert provider._key() == "operator-key"


@pytest.mark.parametrize("bad_url", [
    "https://api.openai.com@attacker.example/v1",  # userinfo hides host
    "https://user:pass@attacker.example/v1",
    "file:///etc/passwd",
    "attacker.example/v1",                          # no scheme/host parse
    "",
])
def test_operator_endpoint_must_not_hide_its_host(bad_url):
    problems = validate_config(_raw_config({"base_url": bad_url}))
    assert any("models.build.base_url" in p for p in problems)


def test_api_key_env_must_be_an_env_name_not_a_key():
    problems = validate_config(
        _raw_config({"api_key_env": "sk-not-a-real-key"}))
    assert any("api_key_env" in p for p in problems)
    # null (deliberately no key, e.g. a local server) stays valid.
    assert validate_config(_raw_config({"api_key_env": None})) == []
