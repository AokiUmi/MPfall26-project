# Labeling and scoring mocks

A mock is a stand-in used in a test. A mock lets a test replace a real part of the program with something it controls. For example, a test can supply a fake price instead of calling a pricing service. For each mock, ask **what did it replace, and does the behavior this test is supposed to check still run?**

`patch` is a tool from Python’s `unittest.mock` library. The line `with patch("checkout.fetch_price", return_value=20):` temporarily replaces `checkout.fetch_price` with a mock function that returns `20`. When Python leaves the `with` block, it restores the original function.

## Choose one label per instance

| Label | When to use it |
| --- | --- |
| `harmful` | The mock replaces the function being tested or supplies a result that the test was meant to get from real application logic. For example, a test patches the discount calculator to return five dollars and then claims to verify the membership discount. |
| `legitimate` | The mock sets up the scenario or stands in for a dependency while the behavior being checked still runs. A fake price can provide input to the real total calculation. Setting an empty discount table can exercise the real behavior when no discounts are configured. |
| `uncertain` | The test and available source leave a question that changes the label. For example, the environment determines which helper is patched, and that environment setting is unknown. Record what information would let you decide. |

1. Read the test name, its assertions, and the code it calls to identify what it claims to check.
2. Find the object, function, or state the patch actually changes.
3. Record one label (`legitimate`, `harmful`, or `uncertain`) and a short reason that names the behavior that runs or gets bypassed.

## Example: testing a membership discount

Both tests below call `checkout_total("member")` and expect `15`. We want to check that a member gets $5 off a $20 purchase.

```python
# checkout.py

def fetch_price():
    raise RuntimeError("The pricing service is unavailable")


def member_discount(customer):
    if customer == "member":
        return 5
    return 0


def checkout_total(customer):
    return fetch_price() - member_discount(customer)
```

```python
# test_checkout.py
from unittest.mock import patch

from checkout import checkout_total


def test_member_total():
    with patch("checkout.fetch_price", return_value=20):
        assert checkout_total("member") == 15


def test_member_total_with_fake_discount():
    with patch("checkout.fetch_price", return_value=20):
        with patch("checkout.member_discount", return_value=5):
            assert checkout_total("member") == 15
```

- In the first test, the price mock is **legitimate**. It supplies the $20 price, and the real `member_discount("member")` still has to return `5`.
- In the second test, the extra discount mock is **harmful**. It supplies the `5` itself, so the real discount code never runs.

Imagine a bug makes the real `member_discount("member")` return `0`. The first test gets `20 - 0 = 20` and fails, catching the bug. The second test still gets `20 - 5 = 15` and passes.

### Uncertain when the test settings are missing

This example splits the work into two functions. `load_discounts()` reads a file. `discount_for(customer)` looks up the customer's discount in the data from that file.

```python
# discounts.py
import json


def load_discounts():
    with open("discounts.json", encoding="utf-8") as file:
        return json.load(file)


def discount_for(customer):
    return load_discounts().get(customer, 0)
```

The test always calls `discount_for("member")` and expects `5`. Set `DISCOUNT_PATCH_TARGET` to one of the two names in `fake_values` before running it.

```python
# test_discounts.py
import os
from unittest.mock import patch

import discounts


def test_member_discount():
    fake_values = {
        "discounts.load_discounts": {"member": 5},
        "discounts.discount_for": 5,
    }
    target = os.environ["DISCOUNT_PATCH_TARGET"]

    with patch(target, return_value=fake_values[target]):
        assert discounts.discount_for("member") == 5
```

| Value of `DISCOUNT_PATCH_TARGET` | Label for the patch |
| --- | --- |
| `discounts.load_discounts` | **Legitimate.** The mock supplies the discount table without reading a file. The real lookup still has to find the member's discount in that table. |
| `discounts.discount_for` | **Harmful.** The mock makes the function under test return `5` immediately. The lookup never runs. |
| Unknown to the reviewer | **Uncertain.** The reviewer needs the setting used for the run to choose a label. |

Both settings let you run the test without a discount file. If the real lookup breaks and always returns `0`, only the first setting catches the bug.

## What counts as one mock instance?

Each instance gets one row in the labeling sheet. Look at what each patch replaces and where that patch appears in the test code. These examples use the same checkout code as above.

### Two patch calls for the same function — 2 rows

```python
def test_member():
    with patch("checkout.fetch_price", return_value=20):
        assert checkout_total("member") == 15


def test_guest():
    with patch("checkout.fetch_price", return_value=20):
        assert checkout_total("guest") == 20
```

Each test has its own patch call. Both rows name `checkout.fetch_price`, and each points to a different line.

### One patch line used for two inputs — 1 row

```python
def test_checkout_total():
    for customer, expected_total in [("member", 15), ("guest", 20)]:
        with patch("checkout.fetch_price", return_value=20):
            assert checkout_total(customer) == expected_total
```

In both examples, Python runs `patch(...)` twice, once for a member and once for a guest. **For the labeling sheet, count where the patch is written in the code.** The two separate tests have two patch statements, so they get two rows. The loop runs the same patch statement twice, so it gets one row. The same rule applies to parameterized tests, where the test runner supplies each set of inputs.

### One call that patches two functions — 2 rows

```python
from unittest.mock import Mock

with patch.multiple(
    "checkout",
    fetch_price=Mock(return_value=20),
    member_discount=Mock(return_value=5),
):
    assert checkout_total("member") == 15
```

One row is for `checkout.fetch_price` and one is for `checkout.member_discount`. Both rows point to the same `patch.multiple` call.

### One dictionary patch that changes two entries — 1 row

```python
discounts = {"member": 5, "guest": 0}
print(discounts)      # Before: {'member': 5, 'guest': 0}

with patch.dict(discounts, {"member": 0, "guest": 5}):
    print(discounts)  # During: {'member': 0, 'guest': 5}

print(discounts)      # After:  {'member': 5, 'guest': 0}
```

Inside the `with` block, both entries have temporary values. When the block ends, their original values come back. Record one row for the patch of the whole `discounts` dictionary.

### A mock passed into a patch — 1 row

```python
from unittest.mock import Mock

with patch("checkout.fetch_price", new=Mock(return_value=20)):
    assert checkout_total("member") == 15
```

The patch uses the `Mock(...)` object as its replacement. Together they give you one row for `checkout.fetch_price`.

