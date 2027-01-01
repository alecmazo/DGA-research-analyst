"""DGA Value is the mean of the saved Grok, Claude, and Astra targets.

A missing engine is left out. One available target is the value. Local
notes stay off this mean.
"""

from __future__ import annotations


def _positive(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number <= 0:
        return None
    return number


def dga_value_from_engine_targets(grok=None, claude=None, astra=None) -> float | None:
    """Mean of whichever of Grok, Claude, and Astra have a positive target."""
    values = [n for n in (_positive(grok), _positive(claude), _positive(astra)) if n is not None]
    if not values:
        return None
    return round(sum(values) / len(values), 2)
