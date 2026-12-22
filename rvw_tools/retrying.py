"""Retries with exponential backoff, full jitter and a retry budget (P02-T06)."""

import logging
import random
import time
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

log = logging.getLogger("rvw.client")
RETRY_STATUS = {429, 502, 503, 504}  # P01-T12's contract: may succeed later
SAFE_METHODS = {"GET", "HEAD", "PUT", "DELETE", "OPTIONS"}
_rng = random.Random()


class RetryBudget:
    """Retries may be at most `ratio` of the requests made so far, plus `floor`."""

    def __init__(self, ratio: float = 0.1, floor: int = 3) -> None:
        self.ratio, self.floor = ratio, floor
        self.requests = self.retries = self.scheduled = 0

    def allows(self) -> bool:
        return self.retries < self.floor + self.ratio * self.requests


def backoff(attempt: int, base: float = 0.5, cap: float = 8.0, rng: random.Random | None = None) -> float:
    """Full jitter: a random wait from 0 to base x 2^attempt seconds, never above cap."""
    return (rng or _rng).uniform(0, min(cap, base * 2**attempt))


def retry_after(response: httpx.Response | None) -> float | None:
    """Seconds from a Retry-After header, written as seconds or as an HTTP date."""
    value = response.headers.get("Retry-After") if response is not None else None
    if not value:
        return None
    if value.isdigit():
        return float(value)
    return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())


def send(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    attempts: int = 4,
    budget: RetryBudget | None = None,
    max_wait: float = 60,
    rng: random.Random | None = None,
    **kw: Any,
) -> httpx.Response:
    """Send a request, retrying only what can succeed later and only when it is safe."""
    if attempts < 1:
        raise ValueError("attempts must be at least 1")
    budget = budget if budget is not None else RetryBudget()
    if method not in SAFE_METHODS and "Idempotency-Key" not in kw.get("headers", {}):
        attempts = 1  # a repeated POST could do the work twice
    error: httpx.TransportError | None = None
    for attempt in range(1, attempts + 1):
        budget.requests += 1
        response: httpx.Response | None = None
        try:
            response = client.request(method, url, **kw)
        except httpx.TransportError as e:  # timeouts, refused, reset, cut short
            error, why = e, type(e).__name__
        else:
            if response.status_code not in RETRY_STATUS:
                return response  # success, or an error a retry cannot fix
            why = f"{response.status_code} {response.reason_phrase}"
        asked = retry_after(response)
        scheduled = asked is not None  # the server said when: not a guess
        wait = asked if asked is not None else backoff(attempt - 1, rng=rng)
        spent = not scheduled and not budget.allows()
        if attempt == attempts or spent or wait > max_wait:
            reason = "budget spent" if spent else f"{attempt} attempt(s)"
            log.warning("giving up (%s): %s", reason, why)
            if response is None:
                assert error is not None
                raise error
            return response
        if scheduled:
            budget.scheduled += 1  # the budget limits guessed retries only
        else:
            budget.retries += 1
        log.info("attempt %d: %s; retrying in %.2f s", attempt, why, wait)
        time.sleep(wait)
    raise AssertionError("unreachable: the loop always returns or raises")
