"""rvw-tools check: validate a meter readings CSV (P02-T04). Usage: python -m rvw_tools.check FILE"""

import argparse
import csv
import logging
import re
import sys
from datetime import UTC, datetime

log = logging.getLogger("rvw_tools.check")
ACCOUNT = re.compile(r"4\d{7}")
SERIAL = re.compile(r"RV\d{8}")
FIELDS = ["account_number", "meter_serial", "register_litres", "read_at"]


def problems(row: dict[str, str], last: dict[str, int]) -> list[str]:
    found = []
    if not ACCOUNT.fullmatch(row["account_number"]):
        found.append(f"account_number {row['account_number']!r} is not 8 digits starting with 4")
    if not SERIAL.fullmatch(row["meter_serial"]):
        found.append(f"meter_serial {row['meter_serial']!r} is not RV and 8 digits")
    try:
        litres = int(row["register_litres"])
        if not 0 <= litres <= 99_999_999:
            found.append(f"register_litres {litres} is out of range")
    except ValueError:
        litres = None
        found.append(f"register_litres {row['register_litres']!r} is not a whole number")
    text = row["read_at"]
    if not text.endswith("Z"):
        found.append(f"read_at {text!r} is not UTC with Z")
    else:
        try:
            when = datetime.fromisoformat(text)
            if when > datetime.now(UTC):
                found.append(f"read_at {text} is in the future")
        except ValueError:
            found.append(f"read_at {text!r} is not an ISO 8601 time")
    serial = row["meter_serial"]
    if litres is not None and serial in last and litres < last[serial]:
        found.append(f"register_litres {litres} is lower than the previous {last[serial]}")
    if litres is not None and not found:
        last[serial] = litres
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rvw_tools.check", description="Check a meter readings CSV.")
    parser.add_argument("file", help="CSV with header " + ",".join(FIELDS))
    args = parser.parse_args(argv)
    logging.basicConfig(format="%(levelname)s %(name)s: %(message)s")
    try:
        with open(args.file, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames != FIELDS:
                log.error("header must be %s", ",".join(FIELDS))
                return 2
            last: dict[str, int] = {}
            bad = total = 0
            for line, row in enumerate(reader, start=2):
                total += 1
                found = problems(row, last)
                for p in found:
                    print(f"line {line}: {p}")
                bad += bool(found)
    except OSError as exc:
        log.error("cannot read %s: %s", args.file, exc.strerror)
        return 2
    print(f"{bad} of {total} rows invalid" if bad else f"all {total} rows valid")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
