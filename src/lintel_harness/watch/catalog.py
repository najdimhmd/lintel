"""Local workspace provider discovery. Never forward raw SDK or CLI responses."""

import json
import os
import subprocess
import tempfile
from pathlib import Path

from ..config import ModelConfig
from ..onboard import parse_env
from ..providers import make_provider
from .studio import PROVIDERS, local_url

KEYS = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}


def configuration() -> dict:
    legacy = {}
    if not os.getenv("LINTEL_ENV_FILE") and not os.getenv("LINTEL_PROVIDER"):
        try:
            legacy = dict(parse_env((Path.home() / ".config/lintel/env").read_text()))
        except (OSError, UnicodeError):
            pass
    provider = os.getenv("LINTEL_PROVIDER") or legacy.get("LINTEL_PROVIDER")
    model = os.getenv("LINTEL_MODEL") or legacy.get("LINTEL_MODEL", "")
    enabled = [p for p, key in KEYS.items() if os.getenv(key)]
    if provider not in PROVIDERS:
        provider = next(iter(enabled), "claude-code")
    if not model and provider == "claude-code":
        model = ModelConfig().model
    return {
        "provider": provider,
        "model": model,
        "enabled": list(dict.fromkeys([provider, *enabled])),
    }


def claude_models(binary: str) -> dict:
    request = {
        "type": "control_request",
        "request_id": "models",
        "request": {"subtype": "initialize"},
    }
    with tempfile.TemporaryDirectory() as cwd:
        result = subprocess.run(
            [
                binary,
                "-p",
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--verbose",
                "--no-session-persistence",
                "--strict-mcp-config",
                "--tools",
                "",
                "--disable-slash-commands",
                "--setting-sources",
                "user",
            ],
            input=json.dumps(request) + "\n",
            text=True,
            capture_output=True,
            timeout=12,
            env={k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"},
            cwd=cwd,
        )
    for line in result.stdout.splitlines():
        message = json.loads(line)
        reply = message.get("response", {})
        if message.get("type") != "control_response" or reply.get("request_id") != "models":
            continue
        data = reply["response"]
        models = {}
        for row in data["models"]:
            model = row.get("resolvedModel") or row.get("value")
            if model and model != "default":
                models.setdefault(
                    model,
                    [
                        level
                        for level in row.get("supportedEffortLevels", [])
                        if level in ("low", "medium", "high", "xhigh", "max")
                    ],
                )
        return {"models": models, "version": str(data.get("claude_code_version", ""))}
    raise ValueError("No initialization response")


def discover(body: dict) -> dict:
    provider = body.get("provider")
    if not isinstance(provider, str) or provider not in PROVIDERS:
        raise ValueError("Unknown provider")
    if provider == "scripted":
        return {"models": {"scripted": []}}
    endpoint = os.getenv("LINTEL_BASE_URL") if provider == os.getenv("LINTEL_PROVIDER") else None
    if provider == "local":
        endpoint = local_url(body.get("base_url") or endpoint or "")
    try:
        adapter = make_provider(ModelConfig(provider=provider, base_url=endpoint))
        if provider == "claude-code":
            result = claude_models(adapter.binary)
        else:
            with adapter.client as client:
                page = client.models.list(timeout=10)
                result = {"models": {item.id: [] for item in page.data}}
        if result["models"]:
            return result
    except Exception:
        # Provider exceptions can contain authentication headers or account details.
        return {"models": {}, "error": "Could not load models. Check provider setup and refresh."}
    return {"models": {}, "error": "The provider returned no models."}
