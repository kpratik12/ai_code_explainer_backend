"""ModelRegistry: loads `config/models.yaml`, tracks per-model availability, builds fallbacks.

This is the ONLY module that reads `models.yaml`.
"""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal, Self

import structlog
import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.clock import Clock
from app.core.errors import ValidationError
from app.llm.provider import ModelSpec, RateLimitSnapshot

log = structlog.get_logger(__name__)

MIN_PRODUCTION_GROUNDING = 0.90
EVAL_GROUNDING_DECIMALS = 3

# Line patterns for editing `models.yaml` in place (our own config file, not LLM output).
_ENTRY_ID_LINE = re.compile(r"^\s*-\s+id:\s*['\"]?(?P<id>[^'\"#\s]+)['\"]?\s*(?:#.*)?$")
_TOP_LEVEL_KEY = re.compile(r"^[A-Za-z_]")
_GROUNDING_LINE = re.compile(
    r"^(?P<key>\s*eval_grounding:\s*)(?P<value>[^#\r\n]*?)(?P<comment>\s+#[^\r\n]*)?(?=\r?\n|$)"
)

UnavailableReason = Literal["rate_limited", "circuit_open", "disabled"]


class ModelRegistryError(Exception):
    """`models.yaml` is invalid; the app must not start."""


class ModelEntry(BaseModel):
    """One allowlisted Groq model."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    description: str | None = None
    status: Literal["production", "preview"]
    enabled: bool
    strict_json_schema: bool
    max_output_tokens: int = Field(gt=0)
    eval_grounding: float | None = Field(default=None, ge=0.0, le=1.0)


class ModelsConfig(BaseModel):
    """The validated content of `models.yaml`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    default: str
    fallback_order: list[str]
    models: list[ModelEntry]

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        ids = [entry.id for entry in self.models]
        if len(ids) != len(set(ids)):
            raise ValueError("model ids must be unique")
        enabled = {entry.id for entry in self.models if entry.enabled}
        if self.default not in enabled:
            raise ValueError(f"default model {self.default!r} is missing or disabled")
        for entry in self.models:
            if entry.enabled and not entry.strict_json_schema:
                raise ValueError(f"enabled model {entry.id!r} must have strict_json_schema: true")
        for model_id in self.fallback_order:
            if model_id not in enabled:
                raise ValueError(f"fallback_order names unknown or disabled model {model_id!r}")
        return self


@dataclass(frozen=True, slots=True)
class ModelAvailability:
    """Whether a model can be called right now, and if not, why and until when."""

    available: bool
    available_after: datetime | None
    reason: UnavailableReason | None


@dataclass(slots=True)
class _ModelState:
    blocked_until: datetime | None = None
    blocked_reason: UnavailableReason | None = None
    consecutive_failures: int = 0
    disabled: bool = False


@dataclass(frozen=True, slots=True)
class BreakerPolicy:
    """Per-model circuit breaker: open after `failure_threshold` failures for `open_s`."""

    failure_threshold: int
    open_s: float


class ModelRegistry:
    """Enabled models, the default, the fallback chain and in-memory availability."""

    def __init__(
        self,
        config: ModelsConfig,
        clock: Clock,
        breaker: BreakerPolicy,
        *,
        default_override: str | None = None,
    ) -> None:
        self._entries = {entry.id: entry for entry in config.models if entry.enabled}
        self._fallback_order = list(config.fallback_order)
        self._clock = clock
        self._breaker = breaker
        self._states = {model_id: _ModelState() for model_id in self._entries}
        if default_override is not None and default_override not in self._entries:
            raise ModelRegistryError(
                f"LLM_DEFAULT_MODEL {default_override!r} is not enabled in models.yaml"
            )
        self._default = default_override or config.default

    @classmethod
    def from_file(
        cls,
        path: Path,
        clock: Clock,
        breaker: BreakerPolicy,
        *,
        default_override: str | None = None,
        require_eval: bool = False,
    ) -> "ModelRegistry":
        """Load and validate `models.yaml`. Raises `ModelRegistryError` if invalid."""
        config = load_models_config(path)
        if require_eval:
            _require_eval_grounding(config)
        return cls(config, clock, breaker, default_override=default_override)

    @property
    def default_id(self) -> str:
        """ID of the default model."""
        return self._default

    def enabled_entries(self) -> list[ModelEntry]:
        """Enabled models in file order, excluding models disabled at runtime."""
        return [e for e in self._entries.values() if not self._states[e.id].disabled]

    def resolve(self, model_id: str | None) -> ModelSpec:
        """The spec for a client-requested model (default if None). 422 if not enabled."""
        chosen = model_id or self._default
        entry = self._entries.get(chosen)
        if entry is None or self._states[chosen].disabled:
            raise ValidationError(
                "Unknown or disabled model.", extensions={"errors": [{"loc": ["body", "model"]}]}
            )
        return ModelSpec(id=entry.id, max_output_tokens=entry.max_output_tokens)

    def availability(self, model_id: str) -> ModelAvailability:
        """Current availability of an enabled model."""
        state = self._states[model_id]
        if state.disabled:
            return ModelAvailability(available=False, available_after=None, reason="disabled")
        if state.blocked_until is not None and state.blocked_until > self._clock.now():
            return ModelAvailability(
                available=False, available_after=state.blocked_until, reason=state.blocked_reason
            )
        return ModelAvailability(available=True, available_after=None, reason=None)

    def is_available(self, model_id: str) -> bool:
        """Whether the model can be called now."""
        return model_id in self._states and self.availability(model_id).available

    def first_available_fallback(self, exclude: str) -> ModelSpec | None:
        """The first available model in `fallback_order` other than `exclude`."""
        for model_id in self._fallback_order:
            if model_id != exclude and self.is_available(model_id):
                entry = self._entries[model_id]
                return ModelSpec(id=entry.id, max_output_tokens=entry.max_output_tokens)
        return None

    def mark_rate_limited(self, model_id: str, retry_after_s: float | None) -> None:
        """Block a model after a 429 until the provider says it may be retried."""
        self._block(model_id, retry_after_s or self._breaker.open_s, "rate_limited")

    def update_rate_limits(self, model_id: str, snapshot: RateLimitSnapshot) -> None:
        """Block a model proactively when its request or token budget is exhausted."""
        if snapshot.remaining_requests == 0 and snapshot.reset_requests_s is not None:
            self._block(model_id, snapshot.reset_requests_s, "rate_limited")
        if snapshot.remaining_tokens == 0 and snapshot.reset_tokens_s is not None:
            self._block(model_id, snapshot.reset_tokens_s, "rate_limited")

    def record_success(self, model_id: str) -> None:
        """Reset the circuit breaker's failure count."""
        if model_id in self._states:
            self._states[model_id].consecutive_failures = 0

    def record_failure(self, model_id: str) -> None:
        """Count a failure; open the breaker after the threshold."""
        state = self._states.get(model_id)
        if state is None:
            return
        state.consecutive_failures += 1
        if state.consecutive_failures >= self._breaker.failure_threshold:
            state.consecutive_failures = 0
            self._block(model_id, self._breaker.open_s, "circuit_open")
            log.warning("llm.circuit_opened", model=model_id, open_s=self._breaker.open_s)

    def disable(self, model_id: str) -> None:
        """Disable a model in memory (e.g. Groq says it no longer exists)."""
        state = self._states.get(model_id)
        if state is not None and not state.disabled:
            state.disabled = True
            log.error("llm.model_disabled", model=model_id)

    def _block(self, model_id: str, seconds: float, reason: UnavailableReason) -> None:
        state = self._states.get(model_id)
        if state is None:
            return
        until = self._clock.now() + timedelta(seconds=seconds)
        if state.blocked_until is None or until > state.blocked_until:
            state.blocked_until = until
            state.blocked_reason = reason


def load_models_config(path: Path) -> ModelsConfig:
    """Read and validate `models.yaml`. Raises `ModelRegistryError` if invalid."""
    return _parse_models_config(_read_registry_text(path), path)


def _read_registry_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ModelRegistryError(f"Cannot read model registry {path.name}: {exc}") from exc


def _parse_models_config(text: str, path: Path) -> ModelsConfig:
    try:
        return ModelsConfig.model_validate(yaml.safe_load(text))
    except (yaml.YAMLError, ValueError) as exc:
        raise ModelRegistryError(f"Invalid model registry {path.name}: {exc}") from exc


def write_eval_grounding(path: Path, model_id: str, score: float) -> None:
    """Set `eval_grounding` for one model in `models.yaml`, keeping comments and layout.

    Edits only that entry's existing `eval_grounding:` line, then re-validates the whole file
    before writing. Raises `ModelRegistryError` if the model or the line is missing.
    """
    if not 0.0 <= score <= 1.0:
        raise ModelRegistryError(f"eval_grounding must be within [0, 1], got {score}")
    text = _read_registry_text(path)
    lines = text.splitlines(keepends=True)
    start = _entry_start(lines, model_id)
    index = _grounding_line(lines, start)
    lines[index] = _GROUNDING_LINE.sub(
        lambda match: f"{match['key']}{score:.{EVAL_GROUNDING_DECIMALS}f}{match['comment'] or ''}",
        lines[index],
        count=1,
    )
    updated = "".join(lines)
    written = {entry.id: entry for entry in _parse_models_config(updated, path).models}
    if written[model_id].eval_grounding != round(score, EVAL_GROUNDING_DECIMALS):
        raise ModelRegistryError(f"Could not set eval_grounding for {model_id!r}")
    path.write_text(updated, encoding="utf-8")


def _entry_start(lines: list[str], model_id: str) -> int:
    for index, line in enumerate(lines):
        match = _ENTRY_ID_LINE.match(line)
        if match and match["id"] == model_id:
            return index
    raise ModelRegistryError(f"Model {model_id!r} is not in the model registry")


def _grounding_line(lines: list[str], start: int) -> int:
    for index in range(start + 1, len(lines)):
        if _ENTRY_ID_LINE.match(lines[index]) or _TOP_LEVEL_KEY.match(lines[index]):
            break
        if _GROUNDING_LINE.match(lines[index]):
            return index
    raise ModelRegistryError("The model entry has no `eval_grounding:` line; add one first")


def _require_eval_grounding(config: ModelsConfig) -> None:
    for entry in config.models:
        if entry.enabled and (
            entry.eval_grounding is None or entry.eval_grounding < MIN_PRODUCTION_GROUNDING
        ):
            raise ModelRegistryError(
                f"Enabled model {entry.id!r} needs eval_grounding >= {MIN_PRODUCTION_GROUNDING}"
            )
