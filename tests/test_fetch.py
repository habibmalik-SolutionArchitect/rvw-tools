"""Integration tests: rvw-tools fetch against the readings mock over real HTTP on localhost."""

import json
import os
import threading

import httpx
import pytest

KEY = "test-key-not-a-secret"
os.environ.setdefault("RVW_MOCK_KEY", KEY)  # the mock reads it when imported
from rvw_tools import fetch  # noqa: E402
from tests.support import rvw_mock  # noqa: E402

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def api():
    """Start the mock on a free port for this module's tests; stop it afterwards."""
    server = rvw_mock.Server(("127.0.0.1", 0), rvw_mock.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture
def env(api, monkeypatch):
    httpx.post(f"{api}/_faults", json={"mode": "reset"}).raise_for_status()
    monkeypatch.setenv("RVW_API", api)
    monkeypatch.setenv("RVW_API_KEY", KEY)
    return api


def fault(api, **settings):
    httpx.post(f"{api}/_faults", json=settings).raise_for_status()


def test_fetch_writes_every_reading_once(env, tmp_path):
    out = tmp_path / "readings.jsonl"
    assert fetch.main(["--out", str(out)]) == 0
    ids = [json.loads(line)["reading_id"] for line in out.read_text().splitlines()]
    assert len(ids) == 1234
    assert len(set(ids)) == 1234


def test_fetch_rides_out_one_503(env, tmp_path):
    fault(env, mode="fail", status=503, n=1)
    assert fetch.main(["--out", str(tmp_path / "r.jsonl")]) == 0


def test_fetch_writes_nothing_during_an_outage(env, tmp_path):
    fault(env, mode="fail", status=503, n=1000)
    out = tmp_path / "r.jsonl"
    assert fetch.main(["--out", str(out)]) == 1
    assert not out.exists()
    assert not (tmp_path / "r.jsonl.part").exists()


def test_fetch_stops_before_calling_when_the_key_is_missing(env, tmp_path, monkeypatch):
    monkeypatch.delenv("RVW_API_KEY")
    assert fetch.main(["--out", str(tmp_path / "r.jsonl")]) == 2
