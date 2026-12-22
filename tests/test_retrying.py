"""Unit tests for rvw_tools.retrying. respx answers at httpx's transport, so the real client code runs."""

import random

import httpx
import pytest
import respx

from rvw_tools import retrying
from rvw_tools.retrying import RetryBudget, backoff, retry_after, send

URL = "https://api.test/v1/readings"


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    """Record each wait instead of sleeping, so these tests take milliseconds."""
    recorded = []
    monkeypatch.setattr(retrying.time, "sleep", recorded.append)
    return recorded


@pytest.fixture
def client():
    with httpx.Client() as c:
        yield c


def test_backoff_stays_under_its_ceiling():
    rng = random.Random(1)
    for attempt in range(10):
        assert 0 <= backoff(attempt, rng=rng) <= min(8.0, 0.5 * 2**attempt)


@pytest.mark.parametrize("headers, expected", [({"Retry-After": "3"}, 3.0), ({}, None)])
def test_retry_after_reads_seconds(headers, expected):
    assert retry_after(httpx.Response(429, headers=headers)) == expected


@respx.mock
def test_two_503s_then_success_are_retried(client, waits):
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(503), httpx.Response(200, json={"items": []})]
    )
    assert send(client, "GET", URL).status_code == 200
    assert route.call_count == 3
    assert len(waits) == 2


@respx.mock
def test_a_422_comes_back_at_once(client, waits):
    route = respx.get(URL).mock(return_value=httpx.Response(422))
    assert send(client, "GET", URL).status_code == 422
    assert route.call_count == 1
    assert waits == []


@respx.mock
def test_retry_after_is_honoured(client, waits):
    respx.get(URL).mock(side_effect=[httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(200)])
    assert send(client, "GET", URL).status_code == 200
    assert waits == [3.0]


@respx.mock
def test_a_post_without_an_idempotency_key_is_sent_once(client):
    route = respx.post(URL).mock(return_value=httpx.Response(503))
    assert send(client, "POST", URL, json={}).status_code == 503
    assert route.call_count == 1


@respx.mock
def test_a_post_with_an_idempotency_key_is_retried(client):
    route = respx.post(URL).mock(side_effect=[httpx.Response(503), httpx.Response(201)])
    r = send(client, "POST", URL, json={}, headers={"Idempotency-Key": "k-1"})
    assert r.status_code == 201
    assert route.call_count == 2


@respx.mock
def test_a_spent_budget_stops_guessed_retries(client):
    route = respx.get(URL).mock(side_effect=[httpx.Response(503), httpx.Response(200)])
    assert send(client, "GET", URL, budget=RetryBudget(ratio=0, floor=0)).status_code == 503
    assert route.call_count == 1


@respx.mock
def test_waits_the_server_asks_for_do_not_spend_the_budget(client):
    respx.get(URL).mock(side_effect=[httpx.Response(429, headers={"Retry-After": "1"}), httpx.Response(200)])
    assert send(client, "GET", URL, budget=RetryBudget(ratio=0, floor=0)).status_code == 200


@respx.mock
def test_transport_errors_are_retried_then_raised(client):
    route = respx.get(URL).mock(side_effect=httpx.ConnectTimeout("no answer"))
    with pytest.raises(httpx.ConnectTimeout):
        send(client, "GET", URL)
    assert route.call_count == 4


def test_zero_attempts_is_refused(client):
    with pytest.raises(ValueError):
        send(client, "GET", URL, attempts=0)
