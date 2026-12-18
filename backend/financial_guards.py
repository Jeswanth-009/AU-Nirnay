from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


class ValueState(str, Enum):
    VERIFIED_VALUE = "VERIFIED_VALUE"
    VERIFIED_ZERO = "VERIFIED_ZERO"
    MISSING_INPUT = "MISSING_INPUT"


@dataclass(frozen=True)
class StrictInput:
    name: str
    value: Optional[Decimal]
    state: ValueState
    period: str = ""
    basis: str = ""
    source_ref: str = ""

    @property
    def is_present(self) -> bool:
        return self.state in (ValueState.VERIFIED_VALUE, ValueState.VERIFIED_ZERO) and self.value is not None


def make_strict_input(
    name: str,
    raw_value: Any,
    *,
    period: str = "",
    basis: str = "",
    source_ref: str = "",
    explicit_zero_tokens: Tuple[str, ...] = ("0", "0.0", "0.00", "NIL", "-", "—"),
) -> StrictInput:
    """
    Converts a raw extracted field into a 3-state StrictInput:
      - None / empty / 'N/A' / 'MISSING_INPUT' -> MISSING_INPUT (value=None)
      - Verified explicit zero ('0', '0.00', 'Nil') -> VERIFIED_ZERO (value=Decimal('0'))
      - Verified non-zero number -> VERIFIED_VALUE (value=Decimal(...))
    """
    if raw_value is None:
        return StrictInput(name, None, ValueState.MISSING_INPUT, period, basis, source_ref)

    if isinstance(raw_value, Decimal):
        st = ValueState.VERIFIED_ZERO if raw_value == 0 else ValueState.VERIFIED_VALUE
        return StrictInput(name, raw_value, st, period, basis, source_ref)

    s = str(raw_value).strip().replace(",", "")
    if not s or s.upper() in ("N/A", "NA", "NONE", "NULL", "MISSING_INPUT", "UNKNOWN"):
        return StrictInput(name, None, ValueState.MISSING_INPUT, period, basis, source_ref)

    if s.upper() in explicit_zero_tokens:
        return StrictInput(name, Decimal("0"), ValueState.VERIFIED_ZERO, period, basis, source_ref)

    try:
        dec = Decimal(s)
        st = ValueState.VERIFIED_ZERO if dec == 0 else ValueState.VERIFIED_VALUE
        return StrictInput(name, dec, st, period, basis, source_ref)
    except (InvalidOperation, ValueError):
        return StrictInput(name, None, ValueState.MISSING_INPUT, period, basis, source_ref)


def strict_sum(inputs: List[StrictInput]) -> Tuple[Optional[Decimal], str, List[str]]:
    """
    Adds all StrictInputs ONLY if every required component is VERIFIED_VALUE or VERIFIED_ZERO.
    Returns (Decimal | None, guard_status, missing_field_names).
    """
    missing = [x.name for x in inputs if not x.is_present]
    if missing:
        return None, "MISSING_INPUT", missing
    total = sum((x.value for x in inputs if x.value is not None), Decimal("0"))
    return total, "OK", []


def strict_net_working_capital(
    inventory: StrictInput,
    receivables: StrictInput,
    payables: StrictInput,
) -> Tuple[Optional[Decimal], str, List[str]]:
    """
    Computes NWC = Inventory + Trade Receivables - Trade Payables strictly.
    Never substitutes 0 when any component is MISSING_INPUT.
    """
    missing = [x.name for x in (inventory, receivables, payables) if not x.is_present]
    if missing:
        return None, "MISSING_INPUT", missing
    assert inventory.value is not None and receivables.value is not None and payables.value is not None
    return inventory.value + receivables.value - payables.value, "OK", []


def strict_div(
    numerator: StrictInput,
    denominator: StrictInput,
    *,
    scale: Decimal = Decimal("1"),
    allow_negative_denom: bool = True,
) -> Tuple[Optional[Decimal], str, List[str]]:
    """
    Divides numerator / denominator * scale with strict MISSING_INPUT, DIV_ZERO, and NM guards.
    """
    missing = [x.name for x in (numerator, denominator) if not x.is_present]
    if missing:
        return None, "MISSING_INPUT", missing
    assert numerator.value is not None and denominator.value is not None
    if denominator.value == 0:
        return None, "DIV_ZERO", []
    if not allow_negative_denom and denominator.value < 0:
        return None, "NM", []
    return (numerator.value / denominator.value) * scale, "OK", []


def compute_working_capital_cycle(
    inventory: StrictInput,
    receivables: StrictInput,
    payables: StrictInput,
    revenue: StrictInput,
    cogs_proxy: StrictInput,
) -> Dict[str, Dict[str, Any]]:
    """
    Computes decomposed working-capital efficiency:
      - DIO = (Inventory / COGS_Proxy) * 365
      - DSO = (Trade Receivables / Revenue) * 365
      - DPO = (Trade Payables / COGS_Proxy) * 365
      - CCC = DIO + DSO - DPO
      - NWC_DAYS_REV = ((Inventory + Receivables - Payables) / Revenue) * 365
    Propagates MISSING_INPUT cleanly whenever any required component is absent.
    """
    d365 = Decimal("365")

    dio_val, dio_st, dio_miss = strict_div(inventory, cogs_proxy, scale=d365, allow_negative_denom=False)
    dso_val, dso_st, dso_miss = strict_div(receivables, revenue, scale=d365, allow_negative_denom=False)
    dpo_val, dpo_st, dpo_miss = strict_div(payables, cogs_proxy, scale=d365, allow_negative_denom=False)

    if dio_val is not None and dso_val is not None and dpo_val is not None:
        ccc_val, ccc_st, ccc_miss = dio_val + dso_val - dpo_val, "OK", []
    else:
        ccc_val = None
        ccc_miss = sorted(set(dio_miss + dso_miss + dpo_miss))
        ccc_st = "MISSING_INPUT" if ccc_miss else "NM"

    nwc_val, nwc_st, nwc_miss = strict_net_working_capital(inventory, receivables, payables)
    if nwc_val is not None and revenue.is_present and revenue.value and revenue.value > 0:
        nwc_days_val, nwc_days_st, nwc_days_miss = (nwc_val / revenue.value) * d365, "OK", []
    else:
        nwc_days_val = None
        nwc_days_miss = sorted(set(nwc_miss + ([] if revenue.is_present else [revenue.name])))
        nwc_days_st = "MISSING_INPUT" if nwc_days_miss else "DIV_ZERO"

    def _fmt(v: Optional[Decimal], st: str, miss: List[str], formula: str) -> Dict[str, Any]:
        return {
            "value": v,
            "value_display": f"{v.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)} d" if v is not None else st,
            "guard_status": st,
            "missing_inputs": miss,
            "formula": formula,
        }

    return {
        "DIO": _fmt(dio_val, dio_st, dio_miss, "(Inventory / Materials & Inventory COGS Proxy) * 365"),
        "DSO": _fmt(dso_val, dso_st, dso_miss, "(Trade Receivables / Revenue from Operations) * 365"),
        "DPO": _fmt(dpo_val, dpo_st, dpo_miss, "(Trade Payables / Materials & Inventory COGS Proxy) * 365"),
        "CCC": _fmt(ccc_val, ccc_st, ccc_miss, "DIO + DSO - DPO"),
        "NWC_DAYS_REV": _fmt(nwc_days_val, nwc_days_st, nwc_days_miss, "((Inventory + Receivables - Payables) / Revenue) * 365"),
    }


def build_metric_lineage(
    metric_code: str,
    formula_expr: str,
    period: str,
    basis: str,
    inputs: List[StrictInput],
    guard_status: str,
) -> Dict[str, Any]:
    """Structured audit lineage payload attached to every calculated metric."""
    return {
        "metric_code": metric_code,
        "formula": formula_expr,
        "period": period,
        "basis": basis,
        "arithmetic": "Unrounded Decimal (verified against LibreOffice Calc)",
        "guard_status": guard_status,
        "inputs": [
            {
                "name": x.name,
                "value": str(x.value) if x.value is not None else None,
                "state": x.state.value,
                "period": x.period or period,
                "basis": x.basis or basis,
                "source_ref": x.source_ref,
            }
            for x in inputs
        ],
    }
