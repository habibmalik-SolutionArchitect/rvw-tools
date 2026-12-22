"""rvw-tools fetch: read every reading from the readings API into a JSON Lines file (P02-T06)."""

import argparse
import json
import logging
import os
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx

from rvw_tools.retrying import RetryBudget, send

log = logging.getLogger("rvw_tools.fetch")


def iter_readings(client: httpx.Client, budget: RetryBudget, limit: int) -> Iterator[dict[str, Any]]:
    """Yield every reading, following next_cursor."""
    params, number = {"limit": limit}, 0
    while True:
        r = send(client, "GET", "/v1/readings", params=params, budget=budget)
        r.raise_for_status()
        page, number = r.json(), number + 1
        log.info("page %d: %d readings rid=%s", number, len(page["items"]), r.headers.get("X-Request-ID"))
        yield from page["items"]
        if page["next_cursor"] is None:
            return
        params["cursor"] = page["next_cursor"]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="rvw-tools fetch")
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--limit", type=int, default=100)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        base, key = os.environ["RVW_API"], os.environ["RVW_API_KEY"]
    except KeyError as e:
        log.error("missing environment variable %s", e)
        return 2

    def add_id(request: httpx.Request) -> None:
        request.headers["X-Request-ID"] = str(uuid.uuid4())

    budget = RetryBudget()
    tmp = args.out.with_suffix(args.out.suffix + ".part")
    timeout = httpx.Timeout(10, connect=3)
    try:
        with (
            httpx.Client(
                base_url=base, headers={"X-API-Key": key}, timeout=timeout, event_hooks={"request": [add_id]}
            ) as client,
            tmp.open("w") as f,
        ):
            n = 0
            for reading in iter_readings(client, budget, args.limit):
                f.write(json.dumps(reading) + "\n")
                n += 1
    except (httpx.HTTPStatusError, httpx.TransportError) as e:
        tmp.unlink(missing_ok=True)
        log.error("fetch failed, nothing written: %s", e)
        return 1
    tmp.replace(args.out)  # the file appears only when complete
    log.info(
        "wrote %d readings to %s: %d requests, %d retries after failures, %d waits the server asked for",
        n,
        args.out,
        budget.requests,
        budget.retries,
        budget.scheduled,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
