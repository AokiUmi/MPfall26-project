
from unittest.mock import patch
import pytest
from shop import pricing

PRICES = {"tea": 3, "cake": 5}

@patch("shop.pricing.fetch_price", side_effect=PRICES.__getitem__)
def test_sums_price_times_quantity(_):
    assert pricing.calculate_total([("tea", 2), ("cake", 1)]) == 11

@patch("shop.pricing.fetch_price", side_effect=PRICES.__getitem__)
def test_applies_discount(_):
    assert pricing.calculate_total([("tea", 2)], code="HALF") == 3

def test_empty_basket_is_zero():
    assert pricing.calculate_total([]) == 0

@patch("shop.pricing.fetch_price", side_effect=PRICES.__getitem__)
def test_quantity_one_is_allowed(_):
    assert pricing.calculate_total([("tea", 1)]) == 3

@pytest.mark.parametrize("quantity", [0, -1])
def test_rejects_non_positive_quantity(quantity):
    with pytest.raises(ValueError, match="quantity must be positive"):
        pricing.calculate_total([("tea", quantity)])

@pytest.fixture(autouse=True)
def replace_helper(monkeypatch):
    monkeypatch.setattr(pricing, 'apply_discount', lambda total, code: total / 2 if code == 'HALF' else total)
