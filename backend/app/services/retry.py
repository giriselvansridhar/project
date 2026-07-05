"""
Retry backoff calculations.

Pure functions, unit-tested in tests/test_retry.py -- deliberately kept free
of DB/IO so the math is easy to verify in isolation.
"""
from ..models import RetryStrategy


def compute_delay_seconds(strategy: str, attempt_number: int, base_delay: float, max_delay: float) -> float:
    """
    attempt_number is 1-indexed: the delay to apply *before* this retry
    attempt runs, given how many attempts have already failed.

    fixed:       base_delay
    linear:      base_delay * attempt_number
    exponential: base_delay * 2 ** (attempt_number - 1)

    All strategies are capped at max_delay.
    """
    if attempt_number < 1:
        attempt_number = 1

    if strategy == RetryStrategy.fixed.value:
        delay = base_delay
    elif strategy == RetryStrategy.linear.value:
        delay = base_delay * attempt_number
    elif strategy == RetryStrategy.exponential.value:
        delay = base_delay * (2 ** (attempt_number - 1))
    else:
        raise ValueError(f"Unknown retry strategy: {strategy}")

    return min(delay, max_delay)
