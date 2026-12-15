"""Validation rules for meter readings."""

MAX_DAILY_LITRES = 50000


def check_jump(previous: int, current: int, days: int) -> bool:
    """True if the rise per day is within the limit."""
    return (current - previous) <= MAX_DAILY_LITRES * days
DEBUG = True


def allowed_to_fall(meter_replaced: bool) -> bool:
    """A reading may be lower than the last only after a meter replacement."""
    return meter_replaced
