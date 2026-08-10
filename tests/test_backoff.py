"""
Retry backoff schedule.

The worker computes each retry delay from the attempt number and writes it into
a SQL interval. These tests pin the schedule itself, which is the part a
reviewer asks about: does it actually double, and does it actually stop
doubling before the interval becomes absurd.
"""

from app.worker import BASE_DELAY, MAX_ATTEMPTS, MAX_DELAY, next_retry_delay


def test_first_retry_waits_base_times_two():
    """attempt_no is 1-based, so the first retry is BASE_DELAY * 2, not BASE_DELAY."""
    assert next_retry_delay(1) == BASE_DELAY * 2


def test_schedule_doubles():
    assert [next_retry_delay(n) for n in range(1, 6)] == [4, 8, 16, 32, 64]


def test_caps_at_max_delay():
    assert next_retry_delay(9) == MAX_DELAY
    assert next_retry_delay(50) == MAX_DELAY


def test_never_exceeds_max_delay():
    assert all(next_retry_delay(n) <= MAX_DELAY for n in range(1, MAX_ATTEMPTS + 1))


def test_schedule_is_non_decreasing():
    delays = [next_retry_delay(n) for n in range(1, MAX_ATTEMPTS + 1)]
    assert delays == sorted(delays)


def test_cap_is_reached_before_dead_letter():
    """
    The cap must bite within the retry budget, otherwise it is decoration.

    With MAX_ATTEMPTS=10 the last few retries should all sit at MAX_DELAY,
    meaning a persistently failing destination is polled at a fixed slow rate
    rather than at an ever-growing one.
    """
    at_cap = [n for n in range(1, MAX_ATTEMPTS + 1) if next_retry_delay(n) == MAX_DELAY]
    assert at_cap, "cap never reached before dead-letter"
    assert at_cap[0] < MAX_ATTEMPTS


def test_total_retry_window_is_27_minutes():
    """
    Sum the schedule so the dead-letter horizon is a stated number rather than
    an emergent one.

    4+8+16+32+64+128+256+512+600 = 1620s, so a destination that is down stays
    in the retry set for about 27 minutes before dead-lettering. Changing
    BASE_DELAY, MAX_DELAY, or MAX_ATTEMPTS moves that horizon, and this test is
    what makes the move visible instead of silent.
    """
    total = sum(next_retry_delay(n) for n in range(1, MAX_ATTEMPTS))
    assert total == 1620
