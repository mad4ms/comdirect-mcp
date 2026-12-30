"""
Depot performance estimated from the securities movements: realised gains (FIFO) and money-weighted return.

comdirect's API has no such figures. The movements may be incomplete (transfers, splits, old bookings), so every
result says what it covers, and a figure that cannot be derived is left out with a reason instead of guessed.
"""

from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field

from .domain.models import DepotPosition, DepotTransaction
from .views import optional

CENT = Decimal("0.01")
# Savings plans buy fractions; the bank rounds them.
QUANTITY_TOLERANCE = Decimal("0.001")
NOTE = (
    "Estimate from depot movements, not a tax figure: taxes, dividends and fees that are not part of the "
    "movement values are not included."
)


class RealisedSale(BaseModel):
    booking_date: date
    name: str | None = optional()
    isin: str | None = optional()
    wkn: str | None = optional()
    quantity: Decimal
    proceeds: Decimal | None = optional()
    cost: Decimal | None = optional("Purchase value of the units sold, first in first out")
    gain: Decimal | None = optional("Left out if the cost is unknown")
    problem: str | None = optional("Why the gain is unknown")


class PerformanceSummary(BaseModel):
    depot_id: str
    currency: str | None = optional()
    min_booking_date: date | None = optional("First day of the realised sales")
    max_booking_date: date
    first_movement: date | None = optional("Oldest movement the bank returned")
    current_value: Decimal | None = optional()
    unrealised_gain: Decimal | None = optional("Current value minus purchase value of all positions, from the bank")
    realised_gain: Decimal = Field(description="Sum of the known gains of all sales in the period")
    sales_count: int
    sales_without_gain: int = Field(description="Sales left out of realised_gain, see `problem`")
    sales: list[RealisedSale] = Field(description="Newest first")
    sales_truncated: bool
    return_percent: Decimal | None = optional("Money-weighted return since first_movement")
    return_percent_per_year: Decimal | None = optional("Only for at least one year of history")
    return_unavailable: str | None = optional("Why there is no return")
    note: str = NOTE


@dataclass
class _Lot:
    quantity: Decimal
    unit_cost: Decimal | None  # None if unknown, e.g. transferred in


def _key(item: DepotPosition | DepotTransaction) -> str:
    return item.isin or item.wkn or item.instrument_name or ""


def _sign(tx: DepotTransaction) -> int:
    """+1 for securities entering the depot, -1 for leaving, 0 if the bank does not say."""
    if tx.type in ("BUY", "TRANSFER_IN"):
        return 1
    if tx.type in ("SELL", "TRANSFER_OUT"):
        return -1
    return {"IN": 1, "OUT": -1}.get(tx.direction or "", 0)


def _problems(movements: list[DepotTransaction], positions: Iterable[DepotPosition]) -> dict[str, str]:
    """Securities whose movements do not explain today's holding, with the reason."""
    difference: dict[str, Decimal] = defaultdict(Decimal)
    problems: dict[str, str] = {}
    for position in positions:
        if position.quantity is None:
            problems[_key(position)] = "quantity held is unknown"
        else:
            difference[_key(position)] += position.quantity
    for tx in movements:
        if tx.quantity is None or not _sign(tx):
            problems[_key(tx)] = "a movement has no quantity or direction"
            continue
        difference[_key(tx)] -= _sign(tx) * abs(tx.quantity)
        if tx.type not in ("BUY", "SELL", "TRANSFER_IN", "TRANSFER_OUT"):
            problems[_key(tx)] = "a movement is neither purchase, sale nor transfer (e.g. a split)"
    for key, rest in difference.items():
        if abs(rest) > QUANTITY_TOLERANCE:
            problems.setdefault(key, "the movements do not add up to the quantity held today")
    return problems


def _realised(movements: list[DepotTransaction], problems: dict[str, str]) -> list[RealisedSale]:
    lots: dict[str, deque[_Lot]] = defaultdict(deque)
    sales = []
    for tx in movements:
        key, sign = _key(tx), _sign(tx)
        if tx.quantity is None or not sign or tx.booking_date is None:
            continue
        quantity = abs(tx.quantity)
        value = abs(tx.transaction_value) if tx.transaction_value is not None else None
        if sign > 0:
            known = tx.type == "BUY" and value is not None and quantity
            lots[key].append(_Lot(quantity, value / quantity if known and value is not None else None))
            continue
        left, cost, cost_known = quantity, Decimal(0), True
        while left and lots[key]:
            lot = lots[key][0]
            used = min(left, lot.quantity)
            if lot.unit_cost is None:
                cost_known = False
            else:
                cost += used * lot.unit_cost
            left -= used
            lot.quantity -= used
            if not lot.quantity:
                lots[key].popleft()
        if tx.type != "SELL":
            continue
        problem = problems.get(key)
        if value is None:
            problem = "the sale has no value"
        elif left or not cost_known:
            problem = "the purchase price of the units sold is not in the movements"
        # An incomplete history may assign the wrong purchases, so no gain is better than a wrong one.
        gain_known = problem is None
        sales.append(
            RealisedSale(
                booking_date=tx.booking_date,
                name=tx.instrument_name,
                isin=tx.isin,
                wkn=tx.wkn,
                quantity=quantity,
                proceeds=value,
                cost=cost.quantize(CENT) if gain_known else None,
                gain=(value - cost).quantize(CENT) if gain_known and value is not None else None,
                problem=problem,
            )
        )
    return sales


def money_weighted_return(flows: list[tuple[date, Decimal]], end: date) -> tuple[Decimal, Decimal] | None:
    """
    (return over the whole period, return per year) in percent: the constant yearly rate at which all payments grow
    to zero. Payments into the depot are negative, sales and the final value positive. None if there is no solution.
    """
    if not flows:
        return None
    start = min(day for day, _ in flows)
    days = (end - start).days
    if days <= 0 or not any(v < 0 for _, v in flows) or not any(v > 0 for _, v in flows):
        return None

    def surplus(rate: float) -> float:
        return sum(float(value) * (1 + rate) ** ((end - day).days / 365) for day, value in flows)

    low, high = -0.9999, 1.0
    while surplus(low) * surplus(high) > 0:
        high *= 4
        if high > 1e6:
            return None
    for _ in range(200):
        middle = (low + high) / 2
        if surplus(low) * surplus(middle) <= 0:
            high = middle
        else:
            low = middle
    rate = (low + high) / 2
    total = (1 + rate) ** (days / 365) - 1
    return Decimal(str(total * 100)).quantize(CENT), Decimal(str(rate * 100)).quantize(CENT)


def _return_since_start(
    movements: list[DepotTransaction], problems: dict[str, str], current_value: Decimal | None, today: date
) -> tuple[Decimal, Decimal | None] | str:
    """The return, or the reason why it cannot be calculated."""
    if not movements:
        return "the bank returned no movements"
    if current_value is None:
        return "a position has no current value"
    if problems:
        names = {_key(tx): tx.instrument_name for tx in movements}
        listed = "; ".join(f"{names.get(key) or key}: {reason}" for key, reason in list(problems.items())[:3])
        return f"the movements are incomplete for {len(problems)} securities ({listed})"
    if any(tx.type not in ("BUY", "SELL") for tx in movements):
        return "securities were transferred in or out, so their value at that time is unknown"
    flows = []
    for tx in movements:
        if tx.transaction_value is None or tx.booking_date is None:
            return "a movement has no value"
        flows.append((tx.booking_date, -_sign(tx) * abs(tx.transaction_value)))
    result = money_weighted_return([*flows, (today, current_value)], today)
    if result is None:
        return "the payments have no unique return"
    total, per_year = result
    return total, per_year if (today - flows[0][0]).days >= 365 else None


def summarize_performance(
    depot_id: str,
    transactions: Iterable[DepotTransaction],
    positions: list[DepotPosition],
    min_booking_date: date | None,
    max_booking_date: date,
    limit: int,
    today: date | None = None,
) -> PerformanceSummary:
    """`transactions` is the complete history, not only the period. Raises ValueError for mixed currencies."""
    today = today or date.today()
    booked = [tx for tx in transactions if tx.booking_status != "NOTBOOKED"]
    if any(tx.booking_date is None for tx in booked):
        raise ValueError("A depot movement has no booking date; the order of purchases and sales is unknown.")
    # On the same day purchases first, so a sale never precedes its purchase.
    movements = sorted(booked, key=lambda tx: (tx.booking_date or date.min, -_sign(tx)))
    currencies = {tx.transaction_value_currency for tx in movements if tx.transaction_value is not None}
    currencies |= {p.current_value_currency for p in positions if p.current_value is not None}
    currencies |= {p.purchase_value_currency for p in positions if p.purchase_value is not None}
    if len(currencies) > 1:
        raise ValueError(f"The depot has several currencies ({', '.join(sorted(str(c) for c in currencies))}).")

    values = [p.current_value for p in positions if p.current_value is not None]
    current_value = sum(values, Decimal(0)) if len(values) == len(positions) else None
    costs = [p.purchase_value for p in positions if p.purchase_value is not None]
    cost = sum(costs, Decimal(0)) if len(costs) == len(positions) else None
    problems = _problems(movements, positions)
    sales = [
        sale
        for sale in _realised(movements, problems)
        if (min_booking_date is None or sale.booking_date >= min_booking_date)
        and sale.booking_date <= max_booking_date
    ]
    sales.sort(key=lambda sale: sale.booking_date, reverse=True)
    result = _return_since_start(movements, problems, current_value, today)
    return PerformanceSummary(
        depot_id=depot_id,
        currency=next(iter(currencies), None),
        min_booking_date=min_booking_date,
        max_booking_date=max_booking_date,
        first_movement=movements[0].booking_date if movements else None,
        current_value=current_value,
        unrealised_gain=current_value - cost if current_value is not None and cost is not None else None,
        realised_gain=sum((sale.gain for sale in sales if sale.gain is not None), Decimal(0)),
        sales_count=len(sales),
        sales_without_gain=sum(sale.gain is None for sale in sales),
        sales=sales[:limit],
        sales_truncated=len(sales) > limit,
        return_percent=None if isinstance(result, str) else result[0],
        return_percent_per_year=None if isinstance(result, str) else result[1],
        return_unavailable=result if isinstance(result, str) else None,
    )
