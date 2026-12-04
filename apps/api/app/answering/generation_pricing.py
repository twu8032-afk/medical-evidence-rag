"""Pure-local pricing and cost calculation for controlled generation calls."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_CEILING


MICRO_USD_PER_USD = Decimal("1000000")
APPROVED_GENERATION_PROVIDER = "siliconflow"
APPROVED_GENERATION_MODEL = "Qwen/Qwen3.5-35B-A3B"


class GenerationPricingError(ValueError):
    """Raised when usage or a pricing snapshot is not safe to price."""


class UsageIncompleteError(GenerationPricingError):
    """Raised when provider usage cannot support a trustworthy settlement."""


class PricingValidationError(GenerationPricingError):
    """Raised when a pricing snapshot is not an approved, valid snapshot."""


def _validate_optional_token_count(field_name: str, value: int | None) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise GenerationPricingError(f"{field_name} must be a non-negative integer or None")


@dataclass(frozen=True)
class GenerationUsage:
    """Provider-reported usage; None preserves an unknown value without guessing zero."""

    prompt_tokens: int | None = None
    cached_input_tokens: int | None = None
    completion_tokens: int | None = None
    reasoning_tokens: int | None = None

    def __post_init__(self) -> None:
        _validate_optional_token_count("prompt_tokens", self.prompt_tokens)
        _validate_optional_token_count("cached_input_tokens", self.cached_input_tokens)
        _validate_optional_token_count("completion_tokens", self.completion_tokens)
        _validate_optional_token_count("reasoning_tokens", self.reasoning_tokens)

        if self.cached_input_tokens is not None:
            if self.prompt_tokens is None:
                raise GenerationPricingError("cached_input_tokens requires known prompt_tokens")
            if self.cached_input_tokens > self.prompt_tokens:
                raise GenerationPricingError("cached_input_tokens must not exceed prompt_tokens")
        if self.reasoning_tokens is not None:
            if self.completion_tokens is None:
                raise GenerationPricingError("reasoning_tokens requires known completion_tokens")
            if self.reasoning_tokens > self.completion_tokens:
                raise GenerationPricingError("reasoning_tokens must not exceed completion_tokens")


def _validate_price(field_name: str, value: Decimal) -> None:
    if not isinstance(value, Decimal) or not value.is_finite() or value <= Decimal("0"):
        raise PricingValidationError(f"{field_name} must be a positive Decimal")


def usd_to_micro_usd(amount_usd: Decimal) -> int:
    """Convert a non-negative Decimal USD amount to conservative micro USD."""

    if not isinstance(amount_usd, Decimal) or not amount_usd.is_finite() or amount_usd < Decimal("0"):
        raise GenerationPricingError("USD amount must be a non-negative finite Decimal")
    return int((amount_usd * MICRO_USD_PER_USD).to_integral_value(rounding=ROUND_CEILING))


@dataclass(frozen=True)
class PricingSnapshot:
    """A versioned, locally declared price schedule for the authorized generation model."""

    provider: str
    model: str
    currency: str
    standard_input_price_per_million: Decimal
    cached_input_price_per_million: Decimal
    output_price_per_million: Decimal
    pricing_version: str
    verified_at: date
    source_url: str

    def __post_init__(self) -> None:
        if self.provider != APPROVED_GENERATION_PROVIDER:
            raise PricingValidationError("provider is not approved for controlled generation pricing")
        if self.model != APPROVED_GENERATION_MODEL:
            raise PricingValidationError("model is not approved for controlled generation pricing")
        if self.currency != "USD":
            raise PricingValidationError("currency must be USD")
        _validate_price("standard_input_price_per_million", self.standard_input_price_per_million)
        _validate_price("cached_input_price_per_million", self.cached_input_price_per_million)
        _validate_price("output_price_per_million", self.output_price_per_million)
        if not self.pricing_version.strip():
            raise PricingValidationError("pricing_version must not be blank")
        if not self.source_url.strip():
            raise PricingValidationError("source_url must not be blank")


SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01 = PricingSnapshot(
    provider=APPROVED_GENERATION_PROVIDER,
    model=APPROVED_GENERATION_MODEL,
    currency="USD",
    standard_input_price_per_million=Decimal("0.24"),
    cached_input_price_per_million=Decimal("0.15"),
    output_price_per_million=Decimal("1.80"),
    pricing_version="siliconflow-qwen3.5-35b-a3b-2026-12-01",
    verified_at=date(2026, 12, 1),
    source_url="https://www.siliconflow.com/models/qwen3-5-35b-a3b",
)


def calculate_generation_cost_micro_usd(
    usage: GenerationUsage,
    pricing_snapshot: PricingSnapshot,
) -> int:
    """Calculate a conservative cost in integer micro USD from complete provider usage."""

    if usage.prompt_tokens is None:
        raise UsageIncompleteError("prompt_tokens is required for cost calculation")
    if usage.completion_tokens is None:
        raise UsageIncompleteError("completion_tokens is required for cost calculation")

    cached_input_tokens = usage.cached_input_tokens or 0
    standard_input_tokens = usage.prompt_tokens - cached_input_tokens
    cost_usd = (
        Decimal(standard_input_tokens) * pricing_snapshot.standard_input_price_per_million / MICRO_USD_PER_USD
        + Decimal(cached_input_tokens) * pricing_snapshot.cached_input_price_per_million / MICRO_USD_PER_USD
        + Decimal(usage.completion_tokens) * pricing_snapshot.output_price_per_million / MICRO_USD_PER_USD
    )
    return usd_to_micro_usd(cost_usd)
