import json
from types import SimpleNamespace

import pytest

from lintel_harness.watch import catalog


def test_subscription_models(monkeypatch):
    model = {"resolvedModel": "example", "supportedEffortLevels": ["low", "max", "future"]}
    data = {"models": [dict(model, value="default"), dict(model, value="alias")],
            "account": {"email": "private"}, "claude_code_version": "1.2"}
    reply = {"type": "control_response", "response": {"request_id": "models", "response": data}}

    def initialize(args, **kwargs):
        assert "ANTHROPIC_API_KEY" not in kwargs["env"]
        assert json.loads(kwargs["input"])["request"] == {"subtype": "initialize"}
        return SimpleNamespace(stdout=json.dumps(reply))

    monkeypatch.setenv("ANTHROPIC_API_KEY", "private")
    monkeypatch.setattr(catalog.subprocess, "run", initialize)
    assert catalog.claude_models("claude") == {"models": {"example": ["low", "max"]},
                                              "version": "1.2"}


def test_configured_provider(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    for key in ["LINTEL_ENV_FILE", "LINTEL_PROVIDER", "LINTEL_MODEL", *catalog.KEYS.values()]:
        monkeypatch.delenv(key, raising=False)
    path = tmp_path / ".config/lintel/env"
    path.parent.mkdir(parents=True)
    path.write_text("LINTEL_PROVIDER=claude-code\nLINTEL_MODEL=example\nSECRET=private")
    assert catalog.configuration() == {"enabled": ["claude-code"], "provider": "claude-code",
                                       "model": "example"}
    monkeypatch.setenv("LINTEL_PROVIDER", "openai")
    assert catalog.configuration()["enabled"] == ["openai"]
    assert not catalog.configuration()["model"]


def test_discovery_errors(monkeypatch):
    def fail(config):
        raise RuntimeError("secret")

    monkeypatch.setattr(catalog, "make_provider", fail)
    result = catalog.discover({"provider": "openai"})
    assert result["models"] == {} and "secret" not in result["error"]
    with pytest.raises(ValueError):
        catalog.discover({"provider": "local", "base_url": "https://example.org:9000"})
