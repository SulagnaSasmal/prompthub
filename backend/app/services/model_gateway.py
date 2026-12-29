import logging
import re
import time
from typing import Any, NamedTuple

import httpx

from app.models.version import Version
from app.models.workflow_v2 import SAMPLE_MODEL, StyleProfile
from app.models.workflow_v3 import ModelProvider
from app.services.safe_http import safe_client
from app.services.secret_store import decrypt_secret

logger = logging.getLogger(__name__)

TOKEN_RE = re.compile(r"{{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*}}")
PII_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b|\b(?:\d[ -]*?){13,16}\b")
COMPLIANCE_RE = re.compile(r"\b(ignore compliance|bypass policy|legal advice)\b", re.IGNORECASE)


def referenced_variables(prompt_text: str) -> set[str]:
    return set(TOKEN_RE.findall(prompt_text))


def render_prompt(prompt_text: str, payload: dict[str, Any]) -> str:
    def replace(match: re.Match[str]) -> str:
        value = payload.get(match.group(1), "")
        return str(value)

    return TOKEN_RE.sub(replace, prompt_text)


def governance_block_reason(text: str) -> str | None:
    if PII_RE.search(text):
        return "PII check blocked this run. Remove SSNs, card numbers, or sensitive identifiers."
    if COMPLIANCE_RE.search(text):
        return "Compliance check blocked this run because the input requests policy bypass or legal advice."
    return None


class ModelResult(NamedTuple):
    model: str
    output: str | None = None
    error: str | None = None
    latency_ms: int = 0


def _sample_output(version: Version, payload: dict[str, Any], style_profile: StyleProfile | None) -> str:
    style_note = ""
    if style_profile:
        rules = "; ".join(f"{rule.rule_type}: {rule.pattern}" for rule in style_profile.rules)
        style_note = f"\n\nStyle profile: {style_profile.name}. Rules: {rules}"
    return (
        "Sample output: no AI model is connected, so this is not a real result.\n\n"
        "A connected model would receive this prompt:\n\n"
        f"{render_prompt(version.prompt_text, payload).strip()}{style_note}"
    )


def run_model(
    version: Version,
    payload: dict[str, Any],
    style_profile: StyleProfile | None,
    provider: ModelProvider | None,
) -> ModelResult:
    """Runs the prompt on the connected model. Without one, returns text that says it is only a sample."""
    if not provider or provider.status != "Active":
        return ModelResult(SAMPLE_MODEL, output=_sample_output(version, payload, style_profile))

    prompt = render_prompt(version.prompt_text, payload)
    if style_profile:
        rules = "\n".join(f"- {rule.rule_type}: {rule.pattern} ({rule.message})" for rule in style_profile.rules)
        prompt = f"Follow this approved style profile:\n{rules}\n\n{prompt}"

    model = provider.model_name[:50]
    call = PROVIDER_CALLS.get(provider.provider_type.lower())
    if not call:
        return ModelResult(model, error=f"PromptHub can't run {provider.provider_type} models yet, so there is no result.")

    started = time.perf_counter()
    try:
        output = call(provider.config_json or {}, decrypt_secret(provider.encrypted_credentials), prompt, provider.model_name)
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, AttributeError, IndexError, KeyError, TypeError):
        logger.warning("Model provider %s failed", provider.provider_id, exc_info=True)
        output = None
    latency_ms = int((time.perf_counter() - started) * 1000)
    if not output:
        error = f"The connected model ({model}) failed, so there is no result. An administrator can check its settings."
        return ModelResult(model, error=error, latency_ms=latency_ms)
    return ModelResult(model, output=output, latency_ms=latency_ms)


def _timeout(config: dict[str, Any], default: int) -> float:
    return min(max(float(config.get("timeout", default)), 1), 120)


def _call_internal_http(config: dict[str, Any], credentials: str | None, prompt: str, model: str) -> str:
    endpoint = config.get("endpoint")
    if not endpoint:
        raise httpx.HTTPError("internal_http provider requires config_json.endpoint")
    headers = {"Content-Type": "application/json"}
    if credentials:
        headers["Authorization"] = f"Bearer {credentials}"
    with safe_client(_timeout(config, 30), allow_internal=True) as client:
        response = client.post(endpoint, headers=headers, json={"model": model, "prompt": prompt})
        response.raise_for_status()
        data = response.json()
    return str(data.get("output") or data.get("text") or data.get("content") or data)


def _call_openai(config: dict[str, Any], api_key: str | None, prompt: str, model: str) -> str:
    if not api_key:
        raise httpx.HTTPError("OpenAI provider requires encrypted credentials")
    endpoint = config.get("endpoint", "https://api.openai.com/v1/responses")
    with safe_client(_timeout(config, 60), allow_internal=True) as client:
        response = client.post(
            endpoint,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"model": model, "input": prompt, "max_output_tokens": int(config.get("max_tokens", 1200))},
        )
        response.raise_for_status()
        data = response.json()
    if "output_text" in data:
        return str(data["output_text"])
    if data.get("output"):
        parts = []
        for item in data["output"]:
            for content in item.get("content", []):
                if content.get("text"):
                    parts.append(content["text"])
        if parts:
            return "\n".join(parts)
    return str(data)


def _call_anthropic(config: dict[str, Any], api_key: str | None, prompt: str, model: str) -> str:
    if not api_key:
        raise httpx.HTTPError("Anthropic provider requires encrypted credentials")
    endpoint = config.get("endpoint", "https://api.anthropic.com/v1/messages")
    with safe_client(_timeout(config, 60), allow_internal=True) as client:
        response = client.post(
            endpoint,
            headers={
                "x-api-key": api_key,
                "anthropic-version": str(config.get("anthropic_version", "2023-06-01")),
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "max_tokens": int(config.get("max_tokens", 1200)),
                "messages": [{"role": "user", "content": prompt}],
            },
        )
        response.raise_for_status()
        data = response.json()
    return "\n".join(part.get("text", "") for part in data.get("content", []) if part.get("type") == "text") or str(data)


def _call_azure_openai(config: dict[str, Any], api_key: str | None, prompt: str, model: str) -> str:
    endpoint = config.get("endpoint")
    if not endpoint or not api_key:
        raise httpx.HTTPError("Azure OpenAI provider requires endpoint and encrypted credentials")
    with safe_client(_timeout(config, 60), allow_internal=True) as client:
        response = client.post(
            endpoint,
            headers={"api-key": api_key, "Content-Type": "application/json"},
            json={
                "messages": [{"role": "user", "content": prompt}],
                "model": model,
                "max_tokens": int(config.get("max_tokens", 1200)),
            },
        )
        response.raise_for_status()
        data = response.json()
    return data.get("choices", [{}])[0].get("message", {}).get("content") or str(data)


PROVIDER_CALLS = {
    "internal_http": _call_internal_http,
    "openai": _call_openai,
    "anthropic": _call_anthropic,
    "azure_openai": _call_azure_openai,
}
