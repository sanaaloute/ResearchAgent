"""Thin, provider-agnostic LLM client built on an OpenAI-compatible endpoint.

All model access in the project goes through ``LLMClient``.  JSON-producing
prompts are parsed defensively: we extract the first JSON value from the
completion, validate it with Pydantic, and retry with the parse/validation
error fed back to the model.  There are no canned answers anywhere — every
call hits the real configured model.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import TypeVar

import httpx
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ValidationError

from .config import Settings, get_settings
from .logging_config import get_logger

log = get_logger("llm")

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    """Raised when the model cannot be reached or its output is unusable."""


_JSON_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_json(text: str) -> str:
    """Extract the first JSON object/array from a completion."""
    fenced = _JSON_FENCE.search(text)
    candidate = fenced.group(1) if fenced else text
    for opener, closer in (("{", "}"), ("[", "]")):
        start = candidate.find(opener)
        end = candidate.rfind(closer)
        if start != -1 and end > start:
            return candidate[start : end + 1]
    raise LLMError(f"No JSON value found in model output: {text[:200]!r}")


class LLMClient:
    """Real LLM calls + strict JSON validation with bounded retries."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._provider = self.settings.llm_provider
        self._chat = self._build_chat_client()
        # Accumulated token usage across all calls on this client (best-effort;
        # providers that do not report usage leave the counters at 0).
        self.total_input_tokens: int = 0
        self.total_output_tokens: int = 0

    @property
    def model_name(self) -> str:
        return self.settings.llm_model

    def _build_chat_client(self) -> ChatOpenAI:
        """Build the LangChain chat client for the configured provider."""
        common_kwargs = {
            "base_url": self.settings.llm_base_url,
            "api_key": self.settings.llm_api_key,
            "model": self.settings.llm_model,
            "temperature": self.settings.llm_temperature,
            "timeout": self.settings.llm_timeout_seconds,
            "max_retries": self.settings.llm_max_retries,
        }
        if self._provider == "openrouter":
            # OpenRouter is OpenAI-compatible but requires attribution headers
            # for app rankings (optional but recommended). Values are read from
            # `.env` so the root env file remains the source of truth.
            import os

            common_kwargs["default_headers"] = {
                "HTTP-Referer": os.environ.get(
                    "OPENROUTER_HTTP_REFERER", "https://research-agent.local"
                ),
                "X-Title": os.environ.get("OPENROUTER_X_TITLE", "Research Agent"),
            }
        return ChatOpenAI(**common_kwargs)

    # -- raw completion ------------------------------------------------------
    def invoke(self, system: str, user: str) -> str:
        if self._provider == "ollama":
            return self._invoke_ollama(system, user)
        # openai, openrouter, and grok all expose an OpenAI-compatible endpoint.
        return self._invoke_openai(system, user)

    def _invoke_openai(self, system: str, user: str) -> str:
        messages = [("system", system), ("user", user)]
        try:
            resp = self._chat.invoke(messages)
        except (httpx.HTTPError, ConnectionError, TimeoutError, ValueError) as exc:
            log.error("llm.invoke_failed", provider=self._provider, error=str(exc))
            raise LLMError(f"LLM call failed: {exc}") from exc
        usage = getattr(resp, "usage_metadata", None) or {}
        self.total_input_tokens += int(usage.get("input_tokens") or 0)
        self.total_output_tokens += int(usage.get("output_tokens") or 0)
        content = self._content_text(resp.content)
        return content

    def _invoke_ollama(self, system: str, user: str) -> str:
        """Native Ollama chat API (/api/chat) used by Ollama Cloud."""
        import json as _json

        base = self.settings.llm_base_url.rstrip("/")
        url = f"{base}/api/chat"
        headers = {"Content-Type": "application/json"}
        if self.settings.llm_api_key:
            headers["Authorization"] = f"Bearer {self.settings.llm_api_key}"

        payload = {
            "model": self.settings.llm_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "options": {"temperature": self.settings.llm_temperature},
        }

        for attempt in range(self.settings.llm_max_retries + 1):
            try:
                resp = httpx.post(
                    url,
                    headers=headers,
                    json=payload,
                    timeout=self.settings.llm_timeout_seconds,
                )
                resp.raise_for_status()
                data = resp.json()
                self.total_input_tokens += int(data.get("prompt_eval_count") or 0)
                self.total_output_tokens += int(data.get("eval_count") or 0)
                return str(data.get("message", {}).get("content", ""))
            except (httpx.HTTPError, ConnectionError, TimeoutError) as exc:
                log.error("llm.ollama_invoke_failed", attempt=attempt, error=str(exc))
                if attempt == self.settings.llm_max_retries:
                    raise LLMError(f"Ollama LLM call failed: {exc}") from exc
                import time

                time.sleep(2 ** attempt)
            except _json.JSONDecodeError as exc:
                raise LLMError(f"Ollama returned invalid JSON: {exc}") from exc

        # Unreachable, but keeps type checkers happy.
        raise LLMError("Ollama LLM call exhausted retries")

    # -- streaming completion --------------------------------------------------
    def stream(self, system: str, user: str) -> Iterator[str]:
        """Yield answer tokens as the provider produces them.

        Token usage reported by the provider is accumulated into the same
        counters as ``invoke`` (providers that report nothing leave them
        unchanged).  Errors raised before the first token surface as
        ``LLMError``, exactly like the non-streaming path.
        """
        if self._provider == "ollama":
            yield from self._stream_ollama(system, user)
            return
        # openai, openrouter, and grok all expose an OpenAI-compatible endpoint.
        yield from self._stream_openai(system, user)

    @staticmethod
    def _content_text(content: object) -> str:
        """Flatten a chunk's content (str or content-block list) to text."""
        if isinstance(content, list):  # provider returned content blocks
            return "".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in content
            )
        return str(content)

    def _stream_openai(self, system: str, user: str) -> Iterator[str]:
        messages = [("system", system), ("user", user)]
        try:
            for chunk in self._chat.stream(messages):
                # Providers that report usage attach it to the final chunk.
                usage = getattr(chunk, "usage_metadata", None) or {}
                self.total_input_tokens += int(usage.get("input_tokens") or 0)
                self.total_output_tokens += int(usage.get("output_tokens") or 0)
                text = self._content_text(chunk.content)
                if text:
                    yield text
        except (httpx.HTTPError, ConnectionError, TimeoutError, ValueError) as exc:
            log.error("llm.stream_failed", provider=self._provider, error=str(exc))
            raise LLMError(f"LLM stream failed: {exc}") from exc

    def _stream_ollama(self, system: str, user: str) -> Iterator[str]:
        """Native Ollama chat API (/api/chat) with NDJSON streaming.

        Retries (like ``_invoke_ollama``) only while no token has been
        emitted yet; once tokens are flowing a failure raises immediately —
        mid-stream retries would duplicate already-delivered text.
        """
        base = self.settings.llm_base_url.rstrip("/")
        url = f"{base}/api/chat"
        headers = {"Content-Type": "application/json"}
        if self.settings.llm_api_key:
            headers["Authorization"] = f"Bearer {self.settings.llm_api_key}"

        payload = {
            "model": self.settings.llm_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": True,
            "options": {"temperature": self.settings.llm_temperature},
        }

        emitted = False
        for attempt in range(self.settings.llm_max_retries + 1):
            try:
                with httpx.stream(
                    "POST",
                    url,
                    headers=headers,
                    json=payload,
                    timeout=self.settings.llm_timeout_seconds,
                ) as resp:
                    resp.raise_for_status()
                    for line in resp.iter_lines():
                        if not line:
                            continue
                        data = json.loads(line)
                        content = str(data.get("message", {}).get("content") or "")
                        if content:
                            emitted = True
                            yield content
                        if data.get("done"):
                            self.total_input_tokens += int(data.get("prompt_eval_count") or 0)
                            self.total_output_tokens += int(data.get("eval_count") or 0)
                            return
                return
            except (httpx.HTTPError, ConnectionError, TimeoutError) as exc:
                log.error("llm.ollama_stream_failed", attempt=attempt, error=str(exc))
                if emitted or attempt == self.settings.llm_max_retries:
                    raise LLMError(f"Ollama LLM stream failed: {exc}") from exc
                import time

                time.sleep(2 ** attempt)
            except json.JSONDecodeError as exc:
                raise LLMError(f"Ollama returned invalid JSON: {exc}") from exc

        # Unreachable, but keeps type checkers happy.
        raise LLMError("Ollama LLM stream exhausted retries")

    # -- validated JSON completion -------------------------------------------
    def invoke_json(self, system: str, user: str, model: type[T], retries: int = 1) -> T:
        """Call the model and return a Pydantic-validated JSON payload.

        On parse/validation failure the error is fed back to the model and the
        call is retried at most ``retries`` times.  Raises ``LLMError``
        afterwards — callers decide how to degrade.
        """
        last_error: Exception | None = None
        feedback = ""
        for attempt in range(retries + 1):
            prompt = user + feedback
            raw = self.invoke(system, prompt)
            try:
                payload = json.loads(extract_json(raw))
                return model.model_validate(payload)
            except (LLMError, json.JSONDecodeError, ValidationError) as exc:
                last_error = exc
                log.warning(
                    "llm.json_retry",
                    attempt=attempt + 1,
                    error=str(exc)[:300],
                )
                feedback = (
                    "\n\nYour previous reply was invalid. Error: "
                    f"{str(exc)[:500]}\nReply again with ONLY the corrected "
                    "JSON value, no prose, no markdown fences."
                )
        raise LLMError(
            f"Model did not produce valid {model.__name__} after "
            f"{retries + 1} attempts: {last_error}"
        )
