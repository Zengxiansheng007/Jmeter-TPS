"""Display native readings and compare a completed repeat without rounding it."""

from decimal import Decimal, ROUND_HALF_UP, localcontext


REPEAT_MIN_PCT = 90


def reproduced(first, repeat):
    """Compare two Decimal TPS readings using the confirmed percentage exactly."""
    with localcontext() as context:
        context.prec = len(first.as_tuple().digits) + len(str(REPEAT_MIN_PCT))
        return repeat >= first * Decimal(REPEAT_MIN_PCT).scaleb(-2)


def dashboard_display(value):
    """Match toFixed(2) on the dashboard's nearest binary64 number."""
    with localcontext() as context:
        context.prec = 315  # binary64 has at most 309 digits before the decimal point
        return str(Decimal.from_float(float(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
