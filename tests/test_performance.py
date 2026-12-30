from datetime import date
from decimal import Decimal

import pytest

from comdirect_mcp.domain.models import DepotPosition, DepotTransaction
from comdirect_mcp.performance import money_weighted_return, summarize_performance

ISIN = "DE0007164600"
TODAY = date(2026, 1, 1)


def _move(day, type_, quantity, value, isin=ISIN, currency="EUR", **kwargs):
    return DepotTransaction(
        depot_id="d",
        booking_status="BOOKED",
        booking_date=day,
        isin=isin,
        instrument_name="Share",
        quantity=Decimal(quantity),
        transaction_value=Decimal(value) if value is not None else None,
        transaction_value_currency=currency,
        direction="OUT" if type_ in ("SELL", "TRANSFER_OUT") else "IN",
        type=type_,
        **kwargs,
    )


def _hold(quantity, value, cost, isin=ISIN):
    fields = dict.fromkeys(DepotPosition.__dataclass_fields__)
    fields |= {
        "isin": isin,
        "quantity": Decimal(quantity),
        "current_value": Decimal(value),
        "current_value_currency": "EUR",
        "purchase_value": Decimal(cost),
        "purchase_value_currency": "EUR",
    }
    return DepotPosition(**fields)


def _summary(movements, positions, start=date(2025, 1, 1), limit=10):
    return summarize_performance("d", movements, positions, start, TODAY, limit, today=TODAY)


def test_first_in_first_out_across_lots():
    movements = [
        _move(date(2025, 6, 1), "SELL", "15", "300"),  # the bank sends newest first
        _move(date(2024, 6, 1), "BUY", "10", "200"),
        _move(date(2024, 1, 1), "BUY", "10", "100"),
    ]
    result = _summary(movements, [_hold("5", "110", "100")])
    (sale,) = result.sales
    assert (sale.cost, sale.gain) == (Decimal("200.00"), Decimal("100.00"))
    assert result.realised_gain == Decimal("100.00") and result.sales_without_gain == 0
    assert result.unrealised_gain == Decimal("10")
    assert result.return_percent > 0 and result.return_percent_per_year is not None


def test_sales_before_the_period_use_up_lots_but_are_not_listed():
    movements = [
        _move(date(2023, 1, 1), "BUY", "10", "100"),
        _move(date(2023, 2, 1), "BUY", "10", "200"),
        _move(date(2024, 1, 1), "SELL", "10", "150"),
        _move(date(2025, 2, 1), "SELL", "10", "250"),
    ]
    result = _summary(movements, [])
    assert [(s.booking_date, s.gain) for s in result.sales] == [(date(2025, 2, 1), Decimal("50.00"))]


@pytest.mark.parametrize(
    "movements, positions, problem",
    [
        ([_move(date(2025, 2, 1), "SELL", "10", "250")], [], "not in the movements"),
        (
            [_move(date(2024, 1, 1), "TRANSFER_IN", "10", "90"), _move(date(2025, 2, 1), "SELL", "10", "250")],
            [],
            "not in the movements",
        ),
        (
            [_move(date(2024, 1, 1), "BUY", "10", "90"), _move(date(2025, 2, 1), "SELL", "5", "250")],
            [_hold("50", "1", "1")],
            "do not add up",
        ),
        ([_move(date(2024, 1, 1), "BUY", "1", "90"), _move(date(2025, 2, 1), "SELL", "1", None)], [], "no value"),
    ],
)
def test_unknown_gains_are_never_guessed(movements, positions, problem):
    result = _summary(movements, positions)
    (sale,) = result.sales
    assert sale.gain is None and problem in sale.problem
    assert result.sales_without_gain == 1 and result.realised_gain == 0
    assert result.return_percent is None and result.return_unavailable


def test_split_leaves_the_gain_unknown():
    movements = [
        _move(date(2024, 1, 1), "BUY", "10", "100"),
        _move(date(2024, 6, 1), "OTHER", "10", "0"),
        _move(date(2025, 2, 1), "SELL", "5", "100"),
    ]
    result = _summary(movements, [_hold("15", "300", "100")])
    assert "split" in result.sales[0].problem and result.sales[0].gain is None


def test_mixed_currencies_and_missing_dates_are_rejected():
    with pytest.raises(ValueError, match="several currencies"):
        _summary([_move(date(2024, 1, 1), "BUY", "1", "1", currency="USD")], [_hold("1", "1", "1")])
    with pytest.raises(ValueError, match="booking date"):
        _summary([_move(None, "BUY", "1", "1")], [])


def test_money_weighted_return():
    year = [(date(2025, 1, 1), Decimal(-100)), (TODAY, Decimal(110))]
    assert money_weighted_return(year, TODAY) == (Decimal("10.00"), Decimal("10.00"))
    loss = [(date(2024, 1, 2), Decimal(-100)), (TODAY, Decimal(25))]
    assert money_weighted_return(loss, TODAY) == (Decimal("-75.00"), Decimal("-50.00"))
    assert money_weighted_return([(TODAY, Decimal(-100))], TODAY) is None
    assert money_weighted_return([], TODAY) is None


def test_short_history_has_no_yearly_return():
    result = _summary([_move(date(2025, 10, 1), "BUY", "1", "100")], [_hold("1", "105", "100")])
    assert result.return_percent == Decimal("5.00") and result.return_percent_per_year is None
