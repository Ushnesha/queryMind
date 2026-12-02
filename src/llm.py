"""Provider boundary; the starter deliberately uses deterministic offline SQL."""

from __future__ import annotations

import json
import os
import re
import ssl
from typing import Protocol
import urllib.error
import urllib.request
from urllib.parse import urlsplit


class SQLProvider(Protocol):
    """Replaceable SQL generation contract, independent of an SDK or model."""

    def generate(self, question: str, schema_context: str) -> str:
        """Return SQL for a question, or raise ValueError if unsupported."""
        ...


class MockProvider:
    """Answer only documented demo templates without an API key or network."""

    def generate(self, question: str, schema_context: str) -> str:
        """Generate deterministic demo SQL; unsupported input is refused."""
        normalized = " ".join(question.lower().strip().rstrip("?!.").split())
        top_customers = re.fullmatch(
            r"who are the top ([1-9][0-9]?) customers by total spending", normalized
        )
        if top_customers:
            return (
                "SELECT c.name, SUM(o.amount) AS total_spending "
                "FROM customers AS c JOIN orders AS o ON c.customer_id = o.customer_id "
                "GROUP BY c.customer_id, c.name "
                "ORDER BY total_spending DESC, c.customer_id "
                f"LIMIT {int(top_customers.group(1))}"
            )
        if normalized in {"how many customers are there", "how many customers"}:
            return "SELECT COUNT(*) AS customer_count FROM customers"
        raise ValueError(
            "The offline mock supports only 'Who are the top 3 customers by total spending?' "
            "and 'How many customers are there?'. A real SQL provider is a future implementation."
        )


def tls_context() -> ssl.SSLContext:
    """Return a verifying TLS context that works without per-machine setup.

    Some macOS Python builds ship without a usable CA store, so urllib fails with
    CERTIFICATE_VERIFY_FAILED. An explicit SSL_CERT_FILE wins; otherwise certifi's
    bundle is used when installed, else the interpreter's default store.
    """
    if os.environ.get("SSL_CERT_FILE"):
        return ssl.create_default_context()
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def token_usage(provider: SQLProvider | None) -> tuple[int, int] | None:
    """Return cumulative (prompt, completion) tokens, or None when not reported."""
    if provider is None or isinstance(provider, MockProvider) or getattr(provider, "is_mock", False) is True:
        return None
    values = (getattr(provider, "prompt_tokens", None), getattr(provider, "completion_tokens", None))
    if all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in values):
        return values[0], values[1]
    return None


def model_call_count(provider: SQLProvider) -> int | None:
    """Return measured API attempts; unknown provider counters stay unknown."""
    if isinstance(provider, MockProvider) or getattr(provider, "is_mock", False) is True:
        return 0
    value = getattr(provider, "llm_calls", None)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


class OpenAICompatibleProvider:
    """OpenAI-compatible chat completion provider using the standard library."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        temperature: float = 0.0,
        timeout: float = 15.0,
        max_attempts: int = 3,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1.")
        self.api_key = api_key
        self.base_url = base_url
        self.model = model
        self.temperature = temperature
        self.timeout = timeout
        # Total tries per call; only timeouts are retried (the gateway sometimes stalls).
        self.max_attempts = max_attempts
        self.llm_calls = 0
        # Cumulative usage reported by the gateway; responses without usage are counted separately.
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.calls_without_usage = 0
        # Every gateway failure raised, whichever node made the call. Later nodes
        # (judges, optimizer, answer writer) fall back silently, so evaluation reads
        # this to retry the record instead of scoring a degraded run (see
        # src/evaluation/stakeholder.py).
        self.provider_errors: list[str] = []

    def _fail(self, message: str, exc: BaseException) -> ValueError:
        self.provider_errors.append(message[:500])
        error = ValueError(message)
        error.__cause__ = exc
        return error

    def _resolve_api_key(self) -> str:
        key = (
            self.api_key
            or os.environ.get("OPENCODE_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
        )
        if not key:
            raise ValueError(
                "API key not found. Set OPENCODE_API_KEY or OPENAI_API_KEY in the environment or .env."
            )
        return key.strip()

    def _resolve_base_url(self) -> str:
        url = (
            self.base_url
            or os.environ.get("OPENCODE_BASE_URL")
            or os.environ.get("OPENAI_BASE_URL")
            or "https://openai.rc.asu.edu/v1"
        )
        return url.strip().rstrip("/")

    def _resolve_model(self) -> str:
        model = (
            self.model
            or os.environ.get("COMPLETION_MODEL")
            or os.environ.get("OPENCODE_MODEL")
            or os.environ.get("OPENAI_MODEL")
        )
        if not model:
            raise ValueError(
                "Model name not found. Set COMPLETION_MODEL, OPENCODE_MODEL, or OPENAI_MODEL in the environment or .env."
            )
        return model.strip()

    def _record_usage(self, usage: object) -> None:
        prompt = usage.get("prompt_tokens") if isinstance(usage, dict) else None
        completion = usage.get("completion_tokens") if isinstance(usage, dict) else None
        if isinstance(prompt, int) and isinstance(completion, int):
            self.prompt_tokens += prompt
            self.completion_tokens += completion
        else:
            self.calls_without_usage += 1

    def _send(self, req: urllib.request.Request) -> str:
        """Return the response body, retrying timeouts up to ``max_attempts`` tries.

        Each try counts in ``llm_calls``. A timeout that a later try recovers from
        is not a provider error; the last one propagates to ``generate``.
        """
        for attempt in range(1, self.max_attempts + 1):
            try:
                self.llm_calls += 1
                with urllib.request.urlopen(req, timeout=self.timeout, context=tls_context()) as response:
                    return response.read().decode("utf-8")
            except OSError as exc:
                # A connect timeout arrives wrapped in URLError; a read timeout does not.
                timed_out = isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError)
                if not timed_out or attempt == self.max_attempts:
                    raise
        raise AssertionError("unreachable")

    def generate(self, question: str, schema_context: str, *, max_tokens: int | None = None) -> str:
        """Call OpenAI-compatible chat completion and return the generated text.

        ``max_tokens`` caps the completion length (used by the answer writer, R6);
        ``None`` leaves the gateway default, so SQL generation is unchanged.
        """
        api_key = self._resolve_api_key()
        base_url = self._resolve_base_url()
        model = self._resolve_model()
        # ASU lists bare IDs; openai/ is a client routing prefix there.
        # Other gateways may require provider prefixes, so preserve them.
        if urlsplit(base_url).hostname == "openai.rc.asu.edu":
            model = model.removeprefix("openai/")

        endpoint = f"{base_url}/chat/completions"
        payload = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": f"{schema_context}\n\nUser Question:\n{question}",
                }
            ],
            "temperature": self.temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = int(max_tokens)
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "QueryMind/1.0",
            },
            method="POST",
        )

        try:
            body = self._send(req)
            res_json = json.loads(body)
            self._record_usage(res_json.get("usage"))
            choices = res_json.get("choices")
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace") if hasattr(exc, "read") else ""
            raise self._fail(f"Provider HTTP error {exc.code}: {err_body or exc.reason}", exc) from exc
        except urllib.error.URLError as exc:
            raise self._fail(f"Provider network error: {exc.reason}", exc) from exc
        except (TimeoutError, OSError) as exc:
            raise self._fail(f"Provider connection error: {exc}", exc) from exc
        except json.JSONDecodeError as exc:
            raise self._fail(f"Provider returned invalid response format: {exc}", exc) from exc
        if not choices or not isinstance(choices, list):
            raise self._fail(f"Provider returned invalid response format: {body[:200]}", ValueError(body[:200]))
        message = choices[0].get("message", {})
        content = message.get("content", "")
        return (content or "").strip()


def get_provider(name: str = "mock") -> SQLProvider:
    """Return the explicitly selected provider; never silently enable network."""
    normalized = name.lower().strip()
    if normalized == "mock":
        return MockProvider()
    if normalized in {"opencode", "openai", "openai-compatible", "live"}:
        return OpenAICompatibleProvider()
    raise ValueError(
        f"Provider {name!r} is not implemented; use 'mock', 'opencode', or 'openai'."
    )
