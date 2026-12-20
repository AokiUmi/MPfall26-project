"""Copied into the evaluation workspace as tests/conftest.py. Do not import directly.

It does three things for the evaluator:
  * makes the tests import the workspace copy of the package under test, even when an
    installed copy is already loaded (mutmut itself imports click, for example);
  * keeps only the tests listed in _mp_eval_keep.json (tests that passed on the unmodified code);
  * records one outcome per test to the file named by $MP_EVAL_REPORT, as the run goes.
"""

import json
import os
import sys
from pathlib import Path

_HERE = Path(__file__).parent
_outcomes = {}


def _forget_outside_copies():
    root = _HERE.parent.resolve()
    ours = {init.parent.name for pattern in ("*/__init__.py", "*/*/__init__.py")
            for init in root.glob(pattern) if init.parent.name != "tests"}
    for name, module in list(sys.modules.items()):
        if name.partition(".")[0] not in ours:
            continue
        path = getattr(module, "__file__", None)
        if path and not Path(path).resolve().is_relative_to(root):
            del sys.modules[name]


_forget_outside_copies()


def pytest_collection_modifyitems(config, items):
    """Keep only the tests listed in _mp_eval_keep.json (the ones that passed the first run)."""
    listing = _HERE / "_mp_eval_keep.json"
    if not listing.exists():
        return
    ordered_ids = json.loads(listing.read_text(encoding="utf-8"))
    rank = {nodeid: index for index, nodeid in enumerate(ordered_ids)}
    wanted = set(rank)
    keep = [item for item in items if item.nodeid in wanted]
    drop = [item for item in items if item.nodeid not in wanted]
    if drop:
        config.hook.pytest_deselected(items=drop)
    # mutmut supplies selected node IDs in set order. Preserve the original
    # passing suite order rather than introducing new order-dependent failures.
    items[:] = sorted(keep, key=lambda item: rank[item.nodeid])


# Outcomes are written after every test, so they survive if the run is killed by the timeout:
# the test that was running (setup, call or teardown) stays "running", and tests never reached
# stay "not_run".

def _save():
    out = os.environ.get("MP_EVAL_REPORT")
    if out:
        Path(out).write_text(json.dumps(_outcomes, indent=1), encoding="utf-8")


def pytest_collection_finish(session):
    for item in session.items:
        _outcomes.setdefault(item.nodeid, "not_run")
    _save()


def pytest_runtest_logstart(nodeid, location):
    _outcomes[nodeid] = "running"
    _save()


_pending = {}


def pytest_runtest_logreport(report):
    # The outcome is only final once teardown has finished (pytest_runtest_logfinish):
    # a test whose teardown hangs must not count as passed.
    current = _pending.get(report.nodeid)
    if report.when == "call":
        if current is None:
            _pending[report.nodeid] = report.outcome  # passed, failed or skipped (xfail)
    elif report.outcome == "failed":
        _pending[report.nodeid] = "error"            # setup or teardown blew up
    elif report.outcome == "skipped" and current is None:
        _pending[report.nodeid] = "skipped"


def pytest_runtest_logfinish(nodeid, location):
    _outcomes[nodeid] = _pending.pop(nodeid, "error")
    _save()
