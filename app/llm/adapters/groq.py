"""GroqProvider — the ONLY module that imports the `groq` SDK.

One shared `AsyncGroq` client (created in `lifespan`) with SDK retries disabled; retries and
fallback are handled by `services.llm_runner`. Never logs message content or headers.
"""

import re
import time
from collections.abc import Mapping, Sequence

import groq
import httpx
import structlog
from groq import AsyncGroq
from groq.types.chat import ChatCompletion, ChatCompletionMessageParam
from pydantic import SecretStr

from app.core.errors import ModelRateLimitedError, ModelUnavailableError, UpstreamLLMError
from app.llm.provider import (
    ChatMessage,
    JsonSchemaSpec,
    ModelSpec,
    RateLimitSnapshot,
    StructuredResult,
)

log = structlog.get_logger(__name__)

MS_PER_SECOND = 1000
_MODEL_GONE_CODES = frozenset({"model_not_found", "model_decommissioned"})
_INVALID_OUTPUT_CODES = frozenset({"json_validate_failed"})
_DURATION_PART = re.compile(r"([0-9]+(?:\.[0-9]+)?)(ms|h|m|s)")
_UNIT_SECONDS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}
_SERVER_ERROR_MIN_STATUS = 500


def create_groq_client(api_key: SecretStr, timeout_s: float) -> AsyncGroq:
    """The shared client: explicit timeout, no SDK-level retries."""
    return AsyncGroq(api_key=api_key.get_secret_value(), timeout=timeout_s, max_retries=0)


def parse_duration_s(value: str | None) -> float | None:
    """Parse Groq reset durations such as `2m59.56s`, `7.66s` or `120ms` into seconds."""
    if not value:
        return None
    parts = _DURATION_PART.findall(value.strip())
    if not parts:
        return None
    return sum(float(amount) * _UNIT_SECONDS[unit] for amount, unit in parts)


def _parse_int(value: str | None) -> int | None:
    return int(value) if value is not None and value.strip().isdigit() else None


def _parse_float(value: str | None) -> float | None:
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def rate_limit_snapshot(headers: Mapping[str, str]) -> RateLimitSnapshot:
    """Read Groq's rate-limit headers (missing or malformed values become None)."""
    return RateLimitSnapshot(
        remaining_requests=_parse_int(headers.get("x-ratelimit-remaining-requests")),
        remaining_tokens=_parse_int(headers.get("x-ratelimit-remaining-tokens")),
        reset_requests_s=parse_duration_s(headers.get("x-ratelimit-reset-requests")),
        reset_tokens_s=parse_duration_s(headers.get("x-ratelimit-reset-tokens")),
        retry_after_s=_parse_float(headers.get("retry-after")),
    )


def _error_code(body: object) -> str | None:
    if not isinstance(body, Mapping):
        return None
    nested = body.get("error")
    container = nested if isinstance(nested, Mapping) else body
    code = container.get("code")
    return code if isinstance(code, str) else None


class GroqProvider:
    """`LLMProvider` backed by Groq chat completions with strict JSON-schema output."""

    def __init__(self, client: AsyncGroq) -> None:
        self._client = client

    async def complete_structured(
        self,
        *,
        system: str,
        messages: Sequence[ChatMessage],
        schema: JsonSchemaSpec,
        model: ModelSpec,
        max_tokens: int,
        temperature: float,
    ) -> StructuredResult:
        """One structured-output call. Maps SDK errors to domain errors (§7.2)."""
        payload: list[ChatCompletionMessageParam] = [{"role": "system", "content": system}]
        for message in messages:
            if message.role == "user":
                payload.append({"role": "user", "content": message.content})
            else:
                payload.append({"role": "assistant", "content": message.content})
        started = time.perf_counter()
        try:
            raw = await self._client.chat.completions.with_raw_response.create(
                model=model.id,
                messages=payload,
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema.name,
                        "strict": True,
                        "schema": dict(schema.json_schema),
                    },
                },
                temperature=temperature,
                max_completion_tokens=max_tokens,
                stream=False,
            )
            headers, completion = raw.headers, await raw.parse()
        except groq.APIStatusError as exc:
            return self._handle_status_error(exc, model, started)
        except groq.APIConnectionError as exc:
            raise UpstreamLLMError(
                "Groq request failed or timed out.", retryable=True, model=model.id
            ) from exc
        except Exception as exc:
            log.exception("llm.adapter_unexpected_error", model=model.id)
            raise UpstreamLLMError(
                "Unexpected LLM adapter error.", retryable=False, model=model.id
            ) from exc

        if not isinstance(completion, ChatCompletion):
            # The SDK returns the raw body when it is not JSON; never surface or log it.
            raise UpstreamLLMError("Groq returned a malformed response.", retryable=False)
        usage = completion.usage
        content = completion.choices[0].message.content if completion.choices else None
        return StructuredResult(
            content=content or "",
            model=model.id,
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
            latency_ms=_elapsed_ms(started),
            rate_limit=rate_limit_snapshot(headers),
        )

    def _handle_status_error(
        self, exc: groq.APIStatusError, model: ModelSpec, started: float
    ) -> StructuredResult:
        status, code = exc.status_code, _error_code(exc.body)
        headers = exc.response.headers if isinstance(exc.response, httpx.Response) else {}
        if status == httpx.codes.TOO_MANY_REQUESTS:
            raise ModelRateLimitedError(
                model.id, rate_limit_snapshot(headers).retry_after_s
            ) from exc
        if status == httpx.codes.NOT_FOUND or code in _MODEL_GONE_CODES:
            raise ModelUnavailableError(model.id, permanent=True) from exc
        if code in _INVALID_OUTPUT_CODES:
            # The model broke the schema: treat as an invalid answer (validator repair path).
            return StructuredResult(
                content="",
                model=model.id,
                input_tokens=0,
                output_tokens=0,
                latency_ms=_elapsed_ms(started),
                rate_limit=rate_limit_snapshot(headers),
            )
        retryable = status >= _SERVER_ERROR_MIN_STATUS
        raise UpstreamLLMError(
            f"Groq returned HTTP {status}.", retryable=retryable, model=model.id
        ) from exc


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * MS_PER_SECOND)
