from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from app.answering.generation_pricing import (
    APPROVED_GENERATION_MODEL,
    APPROVED_GENERATION_PROVIDER,
    SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01,
    GenerationPricingError,
    GenerationUsage,
    PricingSnapshot,
    PricingValidationError,
    UsageIncompleteError,
    calculate_generation_cost_micro_usd,
)


PRICING = SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01


def make_pricing(**overrides: object) -> PricingSnapshot:
    values: dict[str, object] = {
        "provider": APPROVED_GENERATION_PROVIDER,
        "model": APPROVED_GENERATION_MODEL,
        "currency": "USD",
        "standard_input_price_per_million": Decimal("0.24"),
        "cached_input_price_per_million": Decimal("0.15"),
        "output_price_per_million": Decimal("1.80"),
        "pricing_version": "test-pricing-v1",
        "verified_at": date(2026, 12, 1),
        "source_url": "https://example.test/pricing",
    }
    values.update(overrides)
    return PricingSnapshot(**values)  # type: ignore[arg-type]


def test_cost_calculation_matches_the_authorized_8000_input_1000_output_example():
    usage = GenerationUsage(prompt_tokens=8000, cached_input_tokens=0, completion_tokens=1000)

    assert calculate_generation_cost_micro_usd(usage, PRICING) == 3720


def test_cost_calculation_prices_standard_and_cached_input_separately():
    usage = GenerationUsage(prompt_tokens=1_000_000, cached_input_tokens=250_000, completion_tokens=0)

    assert calculate_generation_cost_micro_usd(usage, PRICING) == 217_500


def test_missing_cached_input_usage_receives_no_unverified_cache_discount():
    usage = GenerationUsage(prompt_tokens=1_000_000, completion_tokens=0)

    assert calculate_generation_cost_micro_usd(usage, PRICING) == 240_000


def test_cost_is_rounded_up_to_whole_micro_usd():
    usage = GenerationUsage(prompt_tokens=1, completion_tokens=0)

    assert calculate_generation_cost_micro_usd(usage, PRICING) == 1


def test_large_token_counts_use_exact_decimal_arithmetic():
    usage = GenerationUsage(prompt_tokens=1_000_000, cached_input_tokens=0, completion_tokens=1_000_000)

    assert calculate_generation_cost_micro_usd(usage, PRICING) == 2_040_000


@pytest.mark.parametrize(
    "usage",
    [
        GenerationUsage(),
        GenerationUsage(prompt_tokens=None, completion_tokens=0),
        GenerationUsage(prompt_tokens=0, completion_tokens=None),
    ],
)
def test_incomplete_usage_cannot_be_silently_priced(usage: GenerationUsage):
    with pytest.raises(UsageIncompleteError):
        calculate_generation_cost_micro_usd(usage, PRICING)


def test_cached_input_cannot_exceed_prompt_tokens():
    with pytest.raises(GenerationPricingError, match="must not exceed"):
        GenerationUsage(prompt_tokens=4, cached_input_tokens=5, completion_tokens=0)


def test_reasoning_tokens_cannot_exceed_completion_tokens():
    with pytest.raises(GenerationPricingError, match="must not exceed"):
        GenerationUsage(prompt_tokens=0, completion_tokens=4, reasoning_tokens=5)


@pytest.mark.parametrize("value", [-1, True, 1.5])
def test_known_usage_tokens_must_be_nonnegative_integer_values(value: object):
    with pytest.raises(GenerationPricingError):
        GenerationUsage(prompt_tokens=value, completion_tokens=0)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "overrides",
    [
        {"standard_input_price_per_million": Decimal("0")},
        {"cached_input_price_per_million": Decimal("-0.15")},
        {"output_price_per_million": 1.80},
        {"currency": "CNY"},
    ],
)
def test_pricing_snapshot_rejects_invalid_prices_and_currency(overrides: dict[str, object]):
    with pytest.raises(PricingValidationError):
        make_pricing(**overrides)


@pytest.mark.parametrize(
    "overrides",
    [
        {"provider": "other-provider"},
        {"model": "other-model"},
    ],
)
def test_pricing_snapshot_allows_only_the_authorized_provider_and_model(overrides: dict[str, object]):
    with pytest.raises(PricingValidationError, match="not approved"):
        make_pricing(**overrides)


def test_price_snapshot_is_versioned_and_uses_decimal_values():
    assert PRICING.verified_at == date(2026, 12, 1)
    assert PRICING.source_url == "https://www.siliconflow.com/models/qwen3-5-35b-a3b"
    assert all(
        isinstance(value, Decimal)
        for value in (
            PRICING.standard_input_price_per_million,
            PRICING.cached_input_price_per_million,
            PRICING.output_price_per_million,
        )
    )


def test_reasoning_tokens_are_a_completion_breakdown_not_an_additional_charge():
    usage_without_reasoning = GenerationUsage(prompt_tokens=100, completion_tokens=160)
    usage_with_reasoning = GenerationUsage(prompt_tokens=100, completion_tokens=160, reasoning_tokens=129)

    assert calculate_generation_cost_micro_usd(usage_with_reasoning, PRICING) == calculate_generation_cost_micro_usd(
        usage_without_reasoning,
        PRICING,
    )


def test_pricing_snapshot_rejects_blank_version_and_source_url():
    with pytest.raises(PricingValidationError, match="pricing_version"):
        replace(PRICING, pricing_version="   ")
    with pytest.raises(PricingValidationError, match="source_url"):
        replace(PRICING, source_url="   ")
