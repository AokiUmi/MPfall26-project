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

## Demo on ten mock instances

I (Nikola) am Reviewer A (`reviewer_a`) in the [demo annotation sheet](demo_annotations.csv). Reviewer B (`reviewer_b`) is simulated. The disagreement is scripted for the demo. The findings come from running the detector on the example tests.

`demo_annotations.csv` is the finished sheet for the whole demo. It already shows the original reviewer labels from step 2, the final labels from step 3, and the detector columns filled in after the scans in step 4.

### 1. Demo cases and mock counts

For the demo, we selected two test files. The [shop tests](../adeline/examples/test_shop.py) contain two mock instances, and the [checkout tests](examples/test_checkout.py) contain eight. See [What counts as one mock instance?](#what-counts-as-one-mock-instance) above for how we counted them.

### 2. Reviewer labels and agreement

My labels as Reviewer A matched the simulated Reviewer B’s labels on **9 of 10 mock instances (90%)**. Cohen’s κ was **0.821**, accounting for how much agreement would be expected by chance.

With `--agreement-only`, the scorer compares the original labels in `reviewer_a` and `reviewer_b`, as recorded before the disagreement was resolved. It treats `uncertain` as a third label and ignores `detector_rule` and `detector_resolved_target`. Both detector columns can be blank at this step. To reproduce the result, run this from the repository root.

```sh
python nikola/score.py nikola/demo_annotations.csv --agreement-only
```

### 3. Final labels and the reviewer disagreement

As Reviewer A, I labeled the checkout discount calculator mock `harmful`. The simulated Reviewer B marked it `uncertain`. The final label is `harmful` because the mock supplies the membership discount that the test claims to check. The sheet shows both original labels alongside each final label and its reason.

### 4. Detector scans and matched findings

We ran the detector once per test file. It reads the test and source code to find patches. For the shop scan, `--boundary shop.fetch_price` tells the detector to treat the pricing service as an allowed boundary. We left that option out of the checkout scan.

```sh
PYTHONPATH=adeline python -m mock_detector adeline/examples/test_shop.py --source-root adeline/examples --target shop.calculate_total --boundary shop.fetch_price --format json
PYTHONPATH=adeline python -m mock_detector nikola/examples/test_checkout.py --source-root nikola/examples --target checkout.checkout_total --format json
```

These commands print JSON to the terminal. Add `> checkout_detector.json` to the checkout command to save its full output. For the demo, we matched the findings to the .csv by hand, using the file, line, and column where each patch call starts. We copied the detector’s `rule_id` into `detector_rule` and `resolved_target` (the name after following any imports it could resolve) into `detector_resolved_target`.

One [checkout patch call](examples/test_checkout.py#L10) replaces two functions. Both findings point to line 10, column 14, because that is where the shared `patch.multiple(...)` call starts. The target tells us which row to fill in.

| Patch target | Detector rule | Final human label |
| --- | --- | --- |
| `checkout.fetch_price` | `OM002` | `legitimate` |
| `checkout.member_discount` | `OM002` | `harmful` |

The harmful patch on checkout line 37 had no matching finding. We entered `MISSED` in the detector rule column and left the resolved target blank.

### 5. Detector precision and recall

We used the scoring script to compare the detector findings with the final annotations.

```sh
python nikola/score.py nikola/demo_annotations.csv
```

The scorer prints the report to standard output. Add `> results.txt` to the command to save the output to a file.

| What counts as a flag | Precision | Recall |
| --- | --- | --- |
| `OM001` | 1 of 1 flags was harmful (100.0%) | 1 of 3 harmful mocks was flagged (33.3%) |
| `OM001` or `OM002` | 2 of 6 flags were harmful (33.3%) | 2 of 3 harmful mocks were flagged (66.7%) |

Here, adding `OM002` catches the harmful discount mock and flags four legitimate pricing mocks. The detector found 9 of the 10 mock instances and returned a resolved target for 7. The demo excludes one final `uncertain` label from precision and recall. See the [saved demo results](demo_results.txt) and the [scoring script](score.py).

## Apply the same workflow to the benchmark

The expanded study uses independent reviews by Ismayil Abdullazade and Nikola Zadorozhny. The simulated demo above remains a demonstration and is excluded from study agreement and detector accuracy.

Generate blinded packets with `ismayil/tools/prepare_annotations.py` after generation completes. Each reviewer receives the same test suites and source contracts, a separate blank label sheet, and an inventory sheet for recording that every suite was inspected, including suites with no replacements. The packet names hide the model, arm, repetition and detector output. Source code may still suggest a testing strategy, so this is procedural blinding rather than a guarantee that the condition cannot be inferred.

Keep the private mapping and the other reviewer’s sheet out of the review packet. Reviewers independently enumerate all replacement instances before labeling them, so detector misses can enter the inventory. Do not use the detector export as the complete list of mocks. Lock and preserve the original sheets, reconcile instance inventories, then adjudicate label disagreements with reasons. Record inventory disagreements separately from label agreement.

Use this scorer’s documented columns for the reconciled sheet. Preserve original `reviewer_a` and `reviewer_b` labels, fill the adjudicated `final_label`, and match detector findings only after independent review. Include `MISSED` for human-identified mocks without a matching detector finding. A detector-only finding adjudicated as `not_a_mock` must retain its detector rule, with both reviewer-label fields blank. Report uncertain labels, inventory exclusions and undefined metrics explicitly. No precision, recall, or agreement result should be claimed until real sheets have been completed.

See the [expanded protocol](../ismayil/study/PROTOCOL.md) and [pipeline commands](../ismayil/README.md#run-the-expanded-study).

The [reconciliation tool](../ismayil/tools/reconcile_annotations.py) checks that both inventories cover the complete sample, locks the inputs by hash, and prepares `adjudication.csv`. Original labels remain available even when only one reviewer found an instance. Report those inventory disagreements separately: Cohen’s kappa on jointly enumerated instances does not measure agreement about missed instances. Detector-only rows and unresolved target matches need manual adjudication before scoring.
