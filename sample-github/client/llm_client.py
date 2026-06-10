"""
LLM abstraction layer for HTTP API calls via thin proxy.

Client-facing: all requests go through our proxy. Users never touch a provider
API key. The proxy routes to DeepSeek V4 models and enforces licence, rate,
cost, and quality controls.

Supported backends:
  - proxy     (RoleRunner proxy, default for client-facing)
  - deepseek_direct (server/dev only; requires DEEPSEEK_API_KEY)
  - composer  (Cursor Composer 2.5, personal sandbox/dev only)

Pricing model:
  - USD $5 incl GST where applicable per 200 RoleRunner credits
  - No monthly reset and no daily application quota
"""

from __future__ import annotations

import json
import hashlib
import hmac
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from client.http_headers import ROLERUNNER_USER_AGENT


@dataclass
class LLMResponse:
    """Unified response from any LLM backend."""
    text: str = ""
    json_data: dict | None = None
    ok: bool = False
    error: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    backend: str = ""
    latency_ms: int = 0


class LLMClient:
    """
    Unified LLM client routes client-facing calls through the RoleRunner proxy.

    Usage:
        client = LLMClient(backend="proxy", licence_key="sub_...")
        resp = client.complete("Write a cover letter for...")
        resp = client.complete_json("Rate this job fit...", schema={...})
    """

    BACKENDS = ("proxy", "deepseek_direct", "composer")

    def __init__(
        self,
        backend: str = "proxy",
        api_key: str = "",
        licence_key: str = "",
        proxy_url: str = "",
        model: str = "",
        timeout: int = 60,
    ):
        self.backend = backend.lower().strip()
        if self.backend not in self.BACKENDS:
            raise ValueError(
                f"Unknown LLM backend: {self.backend}. "
                f"Supported: {', '.join(self.BACKENDS)}"
            )
        self.api_key = api_key or self._env_key()
        self.licence_key = licence_key or os.environ.get("SEEKBOT_LICENCE_KEY", "")
        self.proxy_url = (proxy_url or os.environ.get("SEEKBOT_PROXY_URL", "")).rstrip("/")
        self.model = model or self._default_model()
        self.timeout = timeout

        if self.backend == "proxy" and (not self.proxy_url or not self.licence_key):
            try:
                from client.config_store import get_config

                cfg = get_config()
                self.proxy_url = self.proxy_url or str(cfg.get("proxy_url", "")).rstrip("/")
                self.licence_key = self.licence_key or cfg.licence_key
            except Exception:
                pass

        if self.backend == "proxy" and (not self.proxy_url or not self.licence_key):
            raise ValueError(
                "Service URL and licence key are required. Open Settings and "
                "enter your RoleRunner service URL and licence key."
            )

        if self.backend != "proxy" and not self.api_key:
            raise ValueError(
                f"No API key for {self.backend}. "
                f"Set {self._env_key_name()} environment variable."
            )

    def _env_key_name(self) -> str:
        return {
            "proxy": "SEEKBOT_LICENCE_KEY",
            "deepseek_direct": "DEEPSEEK_API_KEY",
            "composer": "CURSOR_API_KEY",
        }[self.backend]

    def _env_key(self) -> str:
        return os.environ.get(self._env_key_name(), "")

    def _default_model(self) -> str:
        return {
            "proxy": "",
            "deepseek_direct": "deepseek-v4-flash",
            "composer": "composer-2.5",
        }[self.backend]

    def complete(
        self,
        prompt: str,
        *,
        system: str = "",
        resume_context: str = "",
        temperature: float = 0.3,
        max_tokens: int = 2048,
    ) -> LLMResponse:
        """Send a text completion request.

        Args:
            resume_context: Stable prefix (resume/profile). Sent as a separate
                message BEFORE the task prompt so DeepSeek caches it server-side.
                After the 1st call, this prefix is 50-120x cheaper on input.
        """
        t0 = time.time()
        try:
            if self.backend == "proxy":
                resp = self._proxy_complete(
                    prompt,
                    system=system,
                    resume_context=resume_context,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_format="text",
                    schema=None,
                )
            elif self.backend == "deepseek_direct":
                resp = self._openai_compat_complete(
                    prompt, system, temperature, max_tokens,
                    base_url="https://api.deepseek.com/v1",
                    resume_context=resume_context,
                )
            elif self.backend == "composer":
                resp = self._composer_complete(prompt, system, temperature, max_tokens)
            else:
                resp = LLMResponse(error=f"Backend {self.backend} not implemented")
        except Exception as exc:
            resp = LLMResponse(error=str(exc)[:500])

        resp.backend = self.backend
        resp.latency_ms = int((time.time() - t0) * 1000)
        return resp

    def complete_json(
        self,
        prompt: str,
        *,
        schema: dict | None = None,
        system: str = "",
        resume_context: str = "",
        temperature: float = 0.1,
        max_tokens: int = 2048,
    ) -> LLMResponse:
        """Send a completion request expecting JSON output."""
        if self.backend == "proxy":
            resp = self._proxy_complete(
                prompt,
                system=system,
                resume_context=resume_context,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format="json",
                schema=schema,
            )
        else:
            json_instruction = (
                "\n\nRespond with valid JSON only. No markdown, no explanation."
            )
            if schema:
                json_instruction += f"\nExpected schema: {json.dumps(schema)}"

            full_prompt = prompt + json_instruction
            resp = self.complete(
                full_prompt, system=system, resume_context=resume_context,
                temperature=temperature, max_tokens=max_tokens,
            )
        if resp.ok and resp.text:
            resp.json_data = _extract_json(resp.text)
            if resp.json_data is None:
                resp.error = "Failed to parse JSON from LLM response"
                resp.ok = False
        return resp

    def _proxy_complete(
        self,
        prompt: str,
        *,
        system: str,
        resume_context: str,
        temperature: float,
        max_tokens: int,
        response_format: str,
        schema: dict | None,
    ) -> LLMResponse:
        """Call the RoleRunner proxy, not the model provider directly."""
        import urllib.request
        import urllib.error

        url = f"{self.proxy_url}/v1/complete"
        task = getattr(self, "_current_task", "general")
        body = {
            "prompt": prompt,
            "system": system,
            "resume_context": resume_context,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "task": task,
            "response_format": response_format,
            "schema": schema,
        }
        data = json.dumps(body).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Licence-Key": self.licence_key,
            "User-Agent": ROLERUNNER_USER_AGENT,
            "X-Nonce": secrets.token_hex(16),
        }
        signing_secret = os.environ.get("SEEKBOT_HMAC_SECRET", "")
        if signing_secret:
            timestamp = str(int(time.time()))
            body_hash = hashlib.sha256(data).hexdigest()
            signing_payload = "\n".join(
                (
                    "POST",
                    "/v1/complete",
                    self.licence_key,
                    timestamp,
                    headers["X-Nonce"],
                    body_hash,
                )
            )
            headers["X-Timestamp"] = timestamp
            headers["X-Signature"] = hmac.new(
                signing_secret.encode(),
                signing_payload.encode(),
                hashlib.sha256,
            ).hexdigest()
        req = urllib.request.Request(
            url,
            data=data,
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                result = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
            return LLMResponse(error=f"Proxy HTTP {exc.code}: {err_body}")
        except Exception as exc:
            return LLMResponse(error=f"Proxy request failed: {exc}")

        return LLMResponse(
            text=str(result.get("text", "")).strip(),
            json_data=result.get("json_data"),
            ok=bool(result.get("ok")),
            error=str(result.get("error", "")),
            tokens_in=int(result.get("tokens_in", 0) or 0),
            tokens_out=int(result.get("tokens_out", 0) or 0),
        )

    # ── OpenAI-compatible backend (DeepSeek V4 uses this format) ──

    def _openai_compat_complete(
        self, prompt: str, system: str, temperature: float, max_tokens: int,
        base_url: str = "https://api.openai.com/v1",
        resume_context: str = "",
    ) -> LLMResponse:
        import urllib.request
        import urllib.error

        url = f"{base_url}/chat/completions"
        # Message order is critical for DeepSeek cache optimization:
        # 1. System (stable) → 2. Resume context (stable) → 3. Task prompt (varies)
        # DeepSeek caches the prefix. Messages 1+2 are identical across a user's
        # applications, so repeated runs get cache-hit pricing (50-120x cheaper).
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        if resume_context:
            messages.append({"role": "user", "content": f"=== CANDIDATE CONTEXT ===\n{resume_context}"})
        messages.append({"role": "user", "content": prompt})

        body = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            url, data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                result = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
            return LLMResponse(error=f"HTTP {exc.code}: {err_body}")
        except Exception as exc:
            return LLMResponse(error=f"Request failed: {exc}")

        try:
            text = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError):
            return LLMResponse(error=f"Unexpected response: {json.dumps(result)[:300]}")

        usage = result.get("usage", {})
        return LLMResponse(
            text=text.strip(), ok=True,
            tokens_in=usage.get("prompt_tokens", 0),
            tokens_out=usage.get("completion_tokens", 0),
        )

    # ── Cursor Composer backend ─────────────────────────────────────

    def _composer_complete(
        self, prompt: str, system: str, temperature: float, max_tokens: int
    ) -> LLMResponse:
        import urllib.request
        import urllib.error

        url = "https://api.cursor.com/v1/chat/completions"
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        body = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            url, data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                result = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
            return LLMResponse(error=f"Composer HTTP {exc.code}: {err_body}")
        except Exception as exc:
            return LLMResponse(error=f"Composer request failed: {exc}")

        try:
            text = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError):
            return LLMResponse(
                error=f"Unexpected Composer response: {json.dumps(result)[:300]}"
            )

        usage = result.get("usage", {})
        return LLMResponse(
            text=text.strip(), ok=True,
            tokens_in=usage.get("prompt_tokens", 0),
            tokens_out=usage.get("completion_tokens", 0),
        )


def _extract_json(text: str) -> dict | None:
    """Best-effort JSON extraction from LLM output (handles markdown fences)."""
    # Try direct parse first
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Strip markdown code fence
    stripped = re.sub(r"^```(?:json)?\s*\n?", "", text.strip())
    stripped = re.sub(r"\n?```\s*$", "", stripped)
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass

    # Find first { ... } block
    match = re.search(r"\{[\s\S]*\}", text)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass

    return None


def create_client_from_env(*, task: str = "general") -> LLMClient:
    """
    Create an LLMClient using environment variables/config store.

    Args:
        task: "cover_letter", "resume_focus", or "keywords" → V4 Pro.
              "forms" or "fit" → V4 Flash.
              "general" → V4 Flash (default).

    Reads:
      LLM_BACKEND (default: proxy)
      SEEKBOT_PROXY_URL
      SEEKBOT_LICENCE_KEY

    USD $5 / 500-credit pricing:
      V4 Pro for cover letters, resume.txt focusing, and search keywords.
      V4 Flash for fit scoring and form answers.
      Credits are consumed server-side on successful cover_letter,
      resume_focus, keywords, fit, and forms tasks. Fit costs 0.5 credits per
      assessed Quick Apply role. Forms cost 0.05 credits per paid form-answer
      LLM call.
    """
    backend = os.environ.get("LLM_BACKEND", "proxy").strip().lower()
    allow_dev_backends = os.environ.get("SEEKBOT_ALLOW_DEV_LLM_BACKENDS", "").lower() in {
        "1",
        "true",
        "yes",
    }
    if not allow_dev_backends:
        backend = "proxy"
    elif backend == "deepseek":
        backend = "proxy"
    if backend not in LLMClient.BACKENDS:
        backend = "proxy"

    model = os.environ.get("LLM_MODEL", "")

    # The proxy enforces the real model. This local value is legacy metadata only.
    if not model:
        if task in ("cover_letter", "resume_focus", "keywords"):
            model = "deepseek-v4-pro"
        else:
            model = ""  # uses default (deepseek-v4-flash)

    client = LLMClient(backend=backend, model=model)
    client._current_task = task
    return client
