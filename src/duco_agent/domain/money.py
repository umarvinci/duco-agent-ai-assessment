"""Money helpers. All amounts are INR ``Decimal`` values; floats are rejected.

Rounding policy (A-008): insurer benefit per line is rounded to the paisa with
ROUND_HALF_UP immediately after coinsurance is applied. No other step rounds.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

PAISA = Decimal("0.01")
ZERO = Decimal("0.00")


def money(value: Decimal | int | str) -> Decimal:
    """Build a money value. Floats are refused so binary rounding can never leak in."""
    if isinstance(value, float):  # pragma: no cover - defensive, typed callers never do this
        raise TypeError("money values must not be built from float")
    return Decimal(value).quantize(PAISA, rounding=ROUND_HALF_UP)


def round_money(value: Decimal) -> Decimal:
    return value.quantize(PAISA, rounding=ROUND_HALF_UP)


def format_inr(amount: Decimal, *, paise: bool = False) -> str:
    """Indian digit grouping, e.g. ``INR 4,80,000`` (``paise=True`` keeps ``.00``)."""
    value = round_money(amount)
    sign = "-" if value < 0 else ""
    whole, _, fraction = f"{abs(value):.2f}".partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join([*groups, tail])
    return f"{sign}INR {whole}" + (f".{fraction}" if paise else "")
