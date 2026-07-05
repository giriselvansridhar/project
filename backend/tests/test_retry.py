import pytest

from app.services.retry import compute_delay_seconds


def test_fixed_strategy_is_constant():
    for attempt in [1, 2, 3, 10]:
        assert compute_delay_seconds("fixed", attempt, base_delay=5, max_delay=3600) == 5


def test_linear_strategy_scales_with_attempt():
    assert compute_delay_seconds("linear", 1, base_delay=5, max_delay=3600) == 5
    assert compute_delay_seconds("linear", 2, base_delay=5, max_delay=3600) == 10
    assert compute_delay_seconds("linear", 4, base_delay=5, max_delay=3600) == 20


def test_exponential_strategy_doubles_each_attempt():
    assert compute_delay_seconds("exponential", 1, base_delay=5, max_delay=3600) == 5
    assert compute_delay_seconds("exponential", 2, base_delay=5, max_delay=3600) == 10
    assert compute_delay_seconds("exponential", 3, base_delay=5, max_delay=3600) == 20
    assert compute_delay_seconds("exponential", 4, base_delay=5, max_delay=3600) == 40


def test_delay_is_capped_at_max_delay():
    assert compute_delay_seconds("exponential", 20, base_delay=5, max_delay=100) == 100
    assert compute_delay_seconds("linear", 1000, base_delay=5, max_delay=50) == 50


def test_unknown_strategy_raises():
    with pytest.raises(ValueError):
        compute_delay_seconds("bogus", 1, base_delay=5, max_delay=100)


def test_attempt_number_below_one_is_clamped():
    # attempt_number 0 or negative should behave like attempt 1, not crash or go negative
    assert compute_delay_seconds("linear", 0, base_delay=5, max_delay=3600) == 5
