"""Regression tests for A8 order_from_any action mapping."""

from __future__ import annotations

import pytest

from apex.paper.models import Order, PaperOrderError, order_from_any


def test_order_passthrough_unchanged() -> None:
    order = Order("BTC/USD", "buy", 1.0)
    assert order_from_any(order) is order


def test_side_only_mapping_unchanged() -> None:
    order = order_from_any({"symbol": "BTC/USD", "side": "buy", "quantity": 2.0})
    assert isinstance(order, Order)
    assert order.symbol == "BTC/USD"
    assert order.side == "buy"
    assert order.quantity == 2.0


def test_string_input_unchanged() -> None:
    order = order_from_any("BTC/USD sell")
    assert order.side == "sell"
    assert order.quantity == 1.0


@pytest.mark.parametrize(
    ("action", "side"),
    [
        ("buy", "buy"),
        ("sell", "sell"),
        ("hold", "hold"),
        ("BUY", "buy"),
        ("Sell", "sell"),
        ("HOLD", "hold"),
    ],
)
def test_action_mapping_supported(action: str, side: str) -> None:
    order = order_from_any(
        {"symbol": "BTC/USD", "action": action, "quantity": 2.0}
    )
    assert order.normalized_side == side
    if side == "hold":
        assert order.quantity == 0.0
    else:
        assert order.quantity == 2.0


def test_action_mapping_preserves_order_fields() -> None:
    order = order_from_any(
        {
            "symbol": "BTC/USD",
            "action": "BUY",
            "quantity": 2.0,
            "order_type": "limit",
            "limit_price": 100.0,
            "reduce_only": True,
            "timestamp": "2026-01-01T00:00:00Z",
        }
    )
    assert order.normalized_side == "buy"
    assert order.quantity == 2.0
    assert order.order_type == "limit"
    assert order.limit_price == 100.0
    assert order.reduce_only is True
    assert order.timestamp == "2026-01-01T00:00:00Z"


@pytest.mark.parametrize(
    ("side", "action"),
    [
        ("buy", "BUY"),
        ("sell", "Sell"),
        ("hold", "HOLD"),
    ],
)
def test_matching_side_and_action_succeed(side: str, action: str) -> None:
    order = order_from_any(
        {
            "symbol": "BTC/USD",
            "side": side,
            "action": action,
            "quantity": 2.0,
        }
    )
    assert order.normalized_side == side.lower()
    assert order.quantity == (0.0 if side.lower() == "hold" else 2.0)


def test_conflicting_side_and_action_raise() -> None:
    with pytest.raises(PaperOrderError, match="conflicting"):
        order_from_any(
            {
                "symbol": "BTC/USD",
                "side": "buy",
                "action": "sell",
                "quantity": 1.0,
            }
        )


class _BuyString:
    def __str__(self) -> str:
        return "buy"


def test_non_string_action_is_not_coerced() -> None:
    with pytest.raises(PaperOrderError, match="action must be"):
        order_from_any(
            {"symbol": "BTC/USD", "action": _BuyString(), "quantity": 1.0}
        )


def test_non_string_side_is_rejected() -> None:
    with pytest.raises(PaperOrderError, match="side must be"):
        order_from_any(
            {
                "symbol": "BTC/USD",
                "side": 1,
                "action": "buy",
                "quantity": 1.0,
            }
        )


def test_empty_side_is_rejected() -> None:
    with pytest.raises(PaperOrderError, match="side must be"):
        order_from_any(
            {
                "symbol": "BTC/USD",
                "side": "",
                "action": "buy",
                "quantity": 1.0,
            }
        )


def test_missing_side_and_action_raise() -> None:
    with pytest.raises(PaperOrderError, match="side.*action"):
        order_from_any({"symbol": "BTC/USD", "quantity": 1.0})


@pytest.mark.parametrize("action", ["hover", "", None, 1, ["buy"], {"buy": True}])
def test_invalid_action_raises(action: object) -> None:
    with pytest.raises(PaperOrderError):
        order_from_any({"symbol": "BTC/USD", "action": action, "quantity": 1.0})


@pytest.mark.parametrize(
    "payload",
    [
        {"symbol": "", "side": "buy", "quantity": 1.0},
        {"symbol": "BTC/USD", "side": "buy", "quantity": 0.0},
        {"symbol": "BTC/USD", "side": "buy", "quantity": -1.0},
        {"symbol": "BTC/USD", "side": "hover", "quantity": 1.0},
        {
            "symbol": "BTC/USD",
            "side": "buy",
            "quantity": 1.0,
            "order_type": "limit",
            "limit_price": 0.0,
        },
    ],
)
def test_malformed_values_raise(payload: dict[str, object]) -> None:
    with pytest.raises(PaperOrderError):
        order_from_any(payload)


def test_unsupported_input_type_raises() -> None:
    with pytest.raises(PaperOrderError):
        order_from_any(123)  # type: ignore[arg-type]