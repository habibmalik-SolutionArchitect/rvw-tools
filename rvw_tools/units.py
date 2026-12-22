from decimal import Decimal


def litres_to_m3(litres: int) -> Decimal:
    return Decimal(litres) / 1000
