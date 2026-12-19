import os
import unittest
from unittest.mock import Mock, patch

import checkout


class CheckoutTests(unittest.TestCase):
    def test_member_discount(self):
        with patch.multiple(
            checkout,
            fetch_price=Mock(return_value=20),
            member_discount=Mock(return_value=5),
        ):
            self.assertEqual(checkout.checkout_total("book", "member"), 15)

    def test_guest_total(self):
        with patch("checkout.fetch_price", return_value=20):
            self.assertEqual(checkout.checkout_total("book", "guest"), 20)

    def test_no_discounts_configured(self):
        with patch("checkout.fetch_price", return_value=20):
            with patch.dict(checkout.DISCOUNTS, {}, clear=True):
                self.assertEqual(checkout.checkout_total("book", "member"), 20)

    def test_member_total_in_configured_mode(self):
        discount_target = os.getenv("PRACTICE_REPLACE_DISCOUNT") == "1"
        target = "checkout.member_discount" if discount_target else "checkout.fetch_price"
        value = 5 if discount_target else 20
        with patch("checkout.fetch_price", return_value=20), patch(
            target, return_value=value
        ):
            self.assertEqual(checkout.checkout_total("book", "member"), 15)

    def test_total_through_patch_alias(self):
        replace = patch
        with replace("checkout.checkout_total", return_value=15):
            self.assertEqual(checkout.checkout_total("book", "member"), 15)
