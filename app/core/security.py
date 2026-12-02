"""Input limits and secret redaction.

Redaction runs before code is analysed, stored, logged or sent to the LLM. Masks keep the
original length and line breaks, so AST ranges computed on redacted code still line up with
the code the user sees in the editor.
"""

import re
from dataclasses import dataclass

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import InputTooLargeError, problem_response

REDACTION_LABEL = "REDACTED"
REDACTION_FILL = "*"


@dataclass(frozen=True, slots=True)
class InputLimits:
    """Maximum accepted snippet size."""

    max_bytes: int
    max_lines: int


@dataclass(frozen=True, slots=True)
class RedactionResult:
    """Redacted text plus what was found (kinds only, never values)."""

    text: str
    count: int
    kinds: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _SecretPattern:
    kind: str
    regex: re.Pattern[str]
    group: int  # which group holds the secret value (0 = the whole match)


_SECRET_PATTERNS: tuple[_SecretPattern, ...] = (
    _SecretPattern(
        "private_key",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
        0,
    ),
    _SecretPattern("aws_access_key_id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), 0),
    _SecretPattern(
        "github_token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{22,255})\b"),
        0,
    ),
    _SecretPattern("groq_api_key", re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"), 0),
    _SecretPattern("sk_api_key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}"), 0),
    _SecretPattern("stripe_key", re.compile(r"\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}\b"), 0),
    _SecretPattern("slack_token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"), 0),
    _SecretPattern("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}"), 0),
    _SecretPattern(
        "jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), 0
    ),
    _SecretPattern("bearer_token", re.compile(r"(?i)\bbearer\s+([A-Za-z0-9._~+/=-]{16,})"), 1),
    _SecretPattern(
        "url_credentials",
        re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s:/@'\"`]+:([^\s@/'\"`]+)@"),
        1,
    ),
    _SecretPattern(
        "assigned_secret",
        re.compile(
            r"(?i)\b[\w.-]*(?:password|passwd|pwd|secret|api[_-]?key|apikey|access[_-]?key"
            r"|auth[_-]?token|access[_-]?token|token|private[_-]?key|client[_-]?secret)[\w.-]*"
            r"['\"]?\]?\s*[:=]\s*(['\"`])([^'\"`\n]{4,})\1"
        ),
        2,
    ),
)


def mask_secret(secret: str) -> str:
    """Mask `secret` with `REDACTED***…`, keeping its length and its line breaks."""
    masked: list[str] = []
    visible = 0
    for char in secret:
        if char == "\n":
            masked.append(char)
            continue
        masked.append(
            REDACTION_LABEL[visible] if visible < len(REDACTION_LABEL) else REDACTION_FILL
        )
        visible += 1
    return "".join(masked)


def redact_secrets(text: str) -> RedactionResult:
    """Mask credentials, keys and tokens in `text`. Never returns the secret values."""
    count = 0
    kinds: set[str] = set()
    for pattern in _SECRET_PATTERNS:

        def _replace(
            match: re.Match[str], kind: str = pattern.kind, group: int = pattern.group
        ) -> str:
            nonlocal count
            start, end = match.start(group) - match.start(), match.end(group) - match.start()
            whole = match.group(0)
            secret = whole[start:end]
            masked = mask_secret(secret)
            if secret == masked:
                return whole  # already masked by an earlier, more specific pattern
            count += 1
            kinds.add(kind)
            return whole[:start] + masked + whole[end:]

        text = pattern.regex.sub(_replace, text)
    return RedactionResult(text=text, count=count, kinds=tuple(sorted(kinds)))


def enforce_limits(code: str, limits: InputLimits) -> None:
    """Raise `InputTooLargeError` if `code` exceeds the byte or line limit.

    Call before parsing, so oversized input never reaches the parsers.
    """
    size = len(code.encode("utf-8", "replace"))
    if size > limits.max_bytes:
        raise InputTooLargeError(
            f"Code is {size} bytes; the limit is {limits.max_bytes} bytes.",
            extensions={"limit": limits.max_bytes, "unit": "bytes"},
        )
    lines = len(code.splitlines())
    if lines > limits.max_lines:
        raise InputTooLargeError(
            f"Code has {lines} lines; the limit is {limits.max_lines} lines.",
            extensions={"limit": limits.max_lines, "unit": "lines"},
        )


class RequestSizeLimitMiddleware:
    """Reject request bodies larger than `max_bytes` with 413, before JSON parsing."""

    def __init__(self, app: ASGIApp, *, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = dict(scope.get("headers", [])).get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.max_bytes:
            await self._reject()(scope, receive, send)
            return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise InputTooLargeError(self._detail())
            return message

        await self.app(scope, limited_receive, send)

    def _detail(self) -> str:
        return f"Request body exceeds {self.max_bytes} bytes."

    def _reject(self) -> ASGIApp:
        return problem_response(
            status=InputTooLargeError.status,
            type_slug=InputTooLargeError.type_slug,
            title=InputTooLargeError.title,
            detail=self._detail(),
        )
