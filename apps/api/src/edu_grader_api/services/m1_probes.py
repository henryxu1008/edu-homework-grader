"""Numeric test cases shared by M1 authoring and candidate verification."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext

M1_TEXT_LIMIT = 100


@dataclass(frozen=True)
class M1Probe:
    name: str
    text: str
    expects_acceptance: bool


def m1_probes(expected: int | float, tolerance: int | float) -> tuple[M1Probe, ...]:
    try:
        expected_decimal = Decimal(str(expected))
        tolerance_decimal = Decimal(str(tolerance))
    except (InvalidOperation, ValueError) as error:
        raise ValueError("M1 probe construction failed") from error
    if not expected_decimal.is_finite() or not tolerance_decimal.is_finite():
        raise ValueError("M1 probe values must be finite")
    unit = Decimal(1)
    with localcontext() as context:
        context.prec = _m1_probe_precision(expected_decimal, tolerance_decimal, unit)
        lower_boundary = expected_decimal - tolerance_decimal
        upper_boundary = expected_decimal + tolerance_decimal
        values = (
            ("expected_answer", expected_decimal, True),
            ("empty_answer", None, False),
            ("lower_tolerance_boundary", lower_boundary, True),
            ("upper_tolerance_boundary", upper_boundary, True),
            ("below_tolerance_boundary", lower_boundary - unit, False),
            ("above_tolerance_boundary", upper_boundary + unit, False),
        )
    probes = tuple(
        M1Probe(name, "" if value is None else _m1_probe_text(value), accepts)
        for name, value, accepts in values
    )
    if any(len(probe.text) > M1_TEXT_LIMIT for probe in probes):
        raise ValueError("M1 probe exceeds the numeric answer envelope")
    return probes


def _m1_probe_precision(*values: Decimal) -> int:
    nonzero_values = tuple(value for value in values if value)
    significant_precision = (
        max(value.adjusted() for value in nonzero_values)
        - min(value.as_tuple().exponent for value in nonzero_values)
        + 1
    )
    precision = significant_precision + 1
    if precision > M1_TEXT_LIMIT + 1:
        raise ValueError("M1 probe precision exceeds the numeric answer envelope")
    return max(precision, 1)


def _m1_probe_text(value: Decimal) -> str:
    if not value.is_finite():
        raise ValueError("M1 probe value must be finite")
    with localcontext() as context:
        context.prec = max(len(value.as_tuple().digits), 1)
        normalized = value.normalize()
    return "0" if normalized == 0 else str(normalized)
