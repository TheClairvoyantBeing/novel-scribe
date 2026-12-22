import json
import os
import time

from openai import OpenAI


def _extract_status_code(exc: Exception) -> int | None:
    """Extract an HTTP status code from SDK/HTTP exceptions if present."""
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    response = getattr(exc, "response", None)
    resp_code = getattr(response, "status_code", None)
    return resp_code if isinstance(resp_code, int) else None


def _is_retryable_error(exc: Exception) -> bool:
    """Return True for HTTP 429 rate limits and transient 5xx server failures."""
    code = _extract_status_code(exc)
    return code == 429 or (code is not None and 500 <= code < 600)


def _retry_after_seconds(exc: Exception) -> float | None:
    """Read numeric Retry-After header from an HTTP response if available."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return None


def call_with_backoff(
    operation,
    *,
    max_retries: int = 4,
    base_delay: float = 1.0,
    max_delay: float = 16.0,
    sleep_fn=time.sleep,
):
    """Execute an API call with bounded exponential backoff on 429/5xx errors."""
    for attempt in range(max_retries + 1):
        try:
            return operation()
        except Exception as exc:
            if attempt >= max_retries or not _is_retryable_error(exc):
                raise
            retry_after = _retry_after_seconds(exc)
            delay = min(max_delay, base_delay * (2**attempt))
            if retry_after is not None:
                delay = min(max_delay, max(delay, retry_after))
            sleep_fn(delay)


class NvidiaNIMClient:
    def __init__(
        self,
        api_key=None,
        max_retries: int = 4,
        base_delay: float = 1.0,
        max_delay: float = 16.0,
        sleep_fn=time.sleep,
    ):
        self.api_key = api_key or os.getenv("NVIDIA_API_KEY")
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.sleep_fn = sleep_fn
        self.client = OpenAI(
            base_url="https://integrate.api.nvidia.com/v1",
            api_key=self.api_key,
        )

    def _run_with_retry(self, operation):
        return call_with_backoff(
            operation,
            max_retries=self.max_retries,
            base_delay=self.base_delay,
            max_delay=self.max_delay,
            sleep_fn=self.sleep_fn,
        )

    def extract_entities(self, text, model="qwq-32b"):
        """
        Uses qwq-32b to extract entities from a text chunk.
        """
        prompt = f"""
        You are a specialized entity extractor for Chinese-to-English translated web novels.
        Extract character names (and spelling variants), places, cultivation ranks, sect names, and honorifics.
        Return the result ONLY as a structured JSON object.

        Chunk text:
        {text}

        Format:
        {{
            "characters": [{{ "name": "...", "variants": ["...", "..."], "description": "..." }}],
            "locations": ["...", "..."],
            "ranks": ["...", "..."],
            "sects": ["...", "..."],
            "terms": ["...", "..."]
        }}
        """

        response = self._run_with_retry(
            lambda: self.client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1,
                max_tokens=2048,
                response_format={"type": "json_object"},
            )
        )

        return json.loads(response.choices[0].message.content)

    def get_embeddings(self, texts, model="nvidia/bge-m3"):
        """
        Uses bge-m3 to get embeddings for a list of strings.
        """
        response = self._run_with_retry(
            lambda: self.client.embeddings.create(
                input=texts,
                model=model,
            )
        )
        return [data.embedding for data in response.data]
