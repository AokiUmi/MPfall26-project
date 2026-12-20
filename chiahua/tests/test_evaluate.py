"""Tests for the evaluator itself, on a tiny made-up package (no network, no flask).

They need pytest, pytest-cov and mutmut in the current interpreter:
    pip install -e ".[dev]"
"""

import sys
import textwrap
import time
from pathlib import Path

import pytest

from mp_eval.cases import Case, Repo, load_cases
from mp_eval.evaluate import (
    EvaluationError,
    evaluate,
    function_body_range,
    mutmut_prefix,
)

PRICING = """
def fetch_price(item):
    raise RuntimeError("would call the network")


def apply_discount(total, code):
    if code == "HALF":
        return total / 2
    return total


def calculate_total(items, code=None):
    total = 0
    for name, quantity in items:
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        total += fetch_price(name) * quantity
    return apply_discount(total, code)
"""

GOOD = """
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
"""

MOCKS_TARGET = """
from unittest.mock import patch
from shop import pricing

@patch("shop.pricing.calculate_total", return_value=100)
def test_total(mock_total):
    assert pricing.calculate_total([("tea", 2)]) == 100
"""

FAILING = """
from shop import pricing

def test_wrong_expectation():
    assert pricing.calculate_total([]) == 42
"""


@pytest.fixture
def case(tmp_path):
    package = tmp_path / "toy" / "src" / "shop"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "pricing.py").write_text(PRICING)
    repo = Repo(
        name="toy",
        url="",
        tag="0",
        commit="0" * 40,
        source_root="src",
        path=tmp_path / "toy",
        python=sys.executable,
    )
    return Case(
        id="toy-01",
        repo=repo,
        target="shop.pricing.calculate_total",
        file="src/shop/pricing.py",
    )


def run(case, tmp_path, code):
    test_file = tmp_path / "candidate_test.py"
    test_file.write_text(textwrap.dedent(code))
    return evaluate(case, test_file, label="unit")


def test_good_tests_get_a_high_score(case, tmp_path):
    report = run(case, tmp_path, GOOD)
    assert report["tests"]["pass_rate"] == 1.0
    assert report["coverage"]["line_percent"] == 100.0
    assert report["mutation"]["total"] > 0
    assert report["mutation"]["score"] >= 0.9


def test_mocking_the_function_under_test_scores_zero(case, tmp_path):
    report = run(case, tmp_path, MOCKS_TARGET)
    assert report["tests"]["pass_rate"] == 1.0  # the test passes...
    assert report["coverage"]["lines_covered"] == 0  # ...without running the function
    assert report["mutation"]["score"] == 0.0
    assert report["mutation"]["total"] == len(report["mutation"]["survivors"])


def test_failing_tests_are_excluded_and_counted(case, tmp_path):
    report = run(case, tmp_path, GOOD + FAILING.replace("from shop import pricing", ""))
    tests = report["tests"]
    assert tests["failed"] == 1 and tests["passed"] == tests["total"] - 1
    assert tests["not_passing"] == ["tests/test_generated.py::test_wrong_expectation"]
    assert report["mutation"]["score"] >= 0.9  # the passing tests still count


def test_no_passing_test_scores_zero_but_reports_totals(case, tmp_path):
    report = run(case, tmp_path, FAILING)
    assert report["tests"]["pass_rate"] == 0.0
    assert (
        report["coverage"]["lines_covered"] == 0
        and report["coverage"]["lines_total"] > 0
    )
    assert report["mutation"]["score"] == 0.0 and report["mutation"]["total"] > 0


def test_file_that_cannot_be_collected(case, tmp_path):
    report = run(case, tmp_path, "def test_broken(:\n    pass\n")
    assert report["tests"]["total"] == 0
    assert "no tests were collected" in report["tests"]["problem"]
    assert report["mutation"]["score"] == 0.0


def test_report_has_the_documented_fields(case, tmp_path):
    report = run(case, tmp_path, GOOD)
    assert set(report) == {
        "schema_version",
        "case_id",
        "label",
        "target",
        "repo",
        "test_file",
        "test_sha256",
        "tests",
        "coverage",
        "mutation",
        "workflow_mutation",
        "evaluation_fingerprint",
        "runtime_seconds",
        "environment",
        "workdir",
    }
    assert set(report["mutation"]) == {
        "total",
        "killed",
        "survived",
        "no_tests",
        "timeout",
        "other",
        "score",
        "survivors",
        "problem",
    }
    assert report["case_id"] == "toy-01" and report["label"] == "unit"


def test_missing_test_file_is_an_evaluator_error(case, tmp_path):
    with pytest.raises(EvaluationError):
        evaluate(case, tmp_path / "does_not_exist.py")


def test_mutmut_names():
    assert mutmut_prefix("flask.cli", "locate_app") == "flask.cli.x_locate_app__mutmut_"
    assert (
        mutmut_prefix("flask.config", "Config.from_file")
        == "flask.config.x\u01c1Config\u01c1from_file__mutmut_"
    )


def test_body_range_skips_overload_stubs():
    source = textwrap.dedent('''
        import typing as t

        @t.overload
        def f(x: int) -> int: ...
        @t.overload
        def f(x: str) -> str: ...
        def f(x):
            """Docstring."""
            return x
    ''')
    assert function_body_range(source, "f") == (9, 10)


def test_cases_file_is_consistent():
    cases = load_cases()
    assert cases, "benchmark/cases.yaml has no cases"
    for case in cases.values():
        assert case.target == f"{case.module}.{case.qualname}"
        assert len(case.repo.commit) == 40


def test_run_all_scores_a_folder_and_writes_a_summary(case, tmp_path, monkeypatch):
    import csv

    from mp_eval import run_all as run_all_module

    monkeypatch.setattr(
        run_all_module, "load_cases", lambda cases_file=None: {"toy-01": case}
    )
    tests_dir = tmp_path / "generated"
    tests_dir.mkdir()
    (tests_dir / "toy-01-A.py").write_text(textwrap.dedent(MOCKS_TARGET))
    (tests_dir / "toy-01-C.py").write_text(textwrap.dedent(GOOD))
    (tests_dir / "notes.py").write_text("")
    out = tmp_path / "results"

    rows, errors = run_all_module.run_all(
        tests_dir, out, log=lambda *_: None, workers=2
    )
    assert errors == []
    assert [(r["label"], r["mutation_score"]) for r in rows] == [
        ("A", 0.0),
        ("C", rows[1]["mutation_score"]),
    ]
    assert rows[1]["mutation_score"] >= 0.9
    assert sorted(p.name for p in out.iterdir()) == [
        "summary.csv",
        "toy-01-A.json",
        "toy-01-C.json",
    ]

    # A second run limited to one label reuses its report and keeps both rows in the summary.
    rows, _ = run_all_module.run_all(tests_dir, out, labels=["A"], log=lambda *_: None)
    assert [r["label"] for r in rows] == ["A"]
    with open(out / "summary.csv", newline="") as fh:
        assert [r["label"] for r in csv.DictReader(fh)] == ["A", "C"]


def test_find_test_files_accepts_flat_and_nested_layouts(tmp_path):
    from mp_eval.run_all import find_test_files

    (tmp_path / "flask-01-A.py").write_text("")
    (tmp_path / "flask-010-B.py").write_text("")
    (tmp_path / "flask-02").mkdir()
    (tmp_path / "flask-02" / "test_good.py").write_text("")
    (tmp_path / "flask-02" / "conftest.py").write_text("")
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "test_x.py").write_text("")
    (tmp_path / "notes.py").write_text("")

    jobs, unmatched = find_test_files(tmp_path, ["flask-01", "flask-010", "flask-02"])
    assert [(c, label) for c, label, _ in jobs] == [
        ("flask-01", "A"),
        ("flask-010", "B"),
        ("flask-02", "good"),
    ]
    assert unmatched == ["notes.py", "other/"]

    jobs, _ = find_test_files(
        tmp_path, ["flask-01", "flask-010", "flask-02"], labels=["good"]
    )
    assert [(c, label) for c, label, _ in jobs] == [("flask-02", "good")]

    # Restricting to some cases hides the others without calling them unmatched.
    jobs, unmatched = find_test_files(
        tmp_path, ["flask-01", "flask-010", "flask-02"], only_cases=["flask-02"]
    )
    assert [(c, label) for c, label, _ in jobs] == [("flask-02", "good")]
    assert unmatched == ["notes.py", "other/"]


def test_find_test_files_rejects_two_files_for_one_report(tmp_path):
    from mp_eval.run_all import find_test_files

    (tmp_path / "flask-01-good.py").write_text("")
    (tmp_path / "flask-01").mkdir()
    (tmp_path / "flask-01" / "test_good.py").write_text("")
    with pytest.raises(EvaluationError, match="two files give flask-01 good"):
        find_test_files(tmp_path, ["flask-01"])


def test_conftest_forgets_installed_copies_of_the_package_under_test(
    tmp_path, monkeypatch
):
    # mutmut imports click, so a click case would otherwise test the installed click, not the mutants.
    import importlib.util
    import types
    from mp_eval.evaluate import CONFTEST

    (tmp_path / "ws" / "src" / "shop").mkdir(parents=True)
    (tmp_path / "ws" / "src" / "shop" / "__init__.py").write_text("")
    (tmp_path / "ws" / "tests").mkdir()
    conftest = tmp_path / "ws" / "tests" / "conftest.py"
    conftest.write_text(CONFTEST.read_text())

    def installed(name):
        module = types.ModuleType(name)
        module.__file__ = str(
            tmp_path / "site-packages" / name.replace(".", "/") / "__init__.py"
        )
        monkeypatch.setitem(sys.modules, name, module)

    for name in ("shop", "shop.pricing", "shopping"):
        installed(name)
    spec = importlib.util.spec_from_file_location(
        "mp_eval_conftest_under_test", conftest
    )
    spec.loader.exec_module(importlib.util.module_from_spec(spec))

    assert "shop" not in sys.modules and "shop.pricing" not in sys.modules
    assert "shopping" in sys.modules


def _defined_in_source(source_root, dotted):
    """True if dotted (module.Class.method, module.function, ...) is defined in the checkout."""
    import ast
    from pathlib import Path

    parts = dotted.split(".")
    for cut in range(len(parts) - 1, 0, -1):
        base = Path(source_root, *parts[:cut])
        for candidate in (base.with_suffix(".py"), base / "__init__.py"):
            if candidate.is_file():
                node = ast.parse(candidate.read_text(encoding="utf-8"))
                for name in parts[cut:]:
                    found = None
                    for child in getattr(node, "body", []):
                        if (
                            isinstance(
                                child,
                                (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
                            )
                            and child.name == name
                        ):
                            found = child
                        elif isinstance(child, (ast.Assign, ast.AnnAssign)):
                            targets = (
                                child.targets
                                if isinstance(child, ast.Assign)
                                else [child.target]
                            )
                            if any(
                                isinstance(t, ast.Name) and t.id == name
                                for t in targets
                            ):
                                found = child
                    if found is None:
                        return False
                    node = found
                return True
    return False


def test_cases_name_real_targets_and_helpers():
    # Catches typos in cases.yaml, e.g. a helper that lives in another module.
    checked = 0
    for case in load_cases().values():
        source_root = case.repo.path / case.repo.source_root
        if not source_root.is_dir():
            continue  # repo not set up on this machine
        for name in [case.target, *case.internal_helpers]:
            assert _defined_in_source(source_root, name), (
                f"{case.id}: {name} is not defined in {case.repo.name}"
            )
        checked += 1
    if not checked:
        pytest.skip("no benchmark repo is set up")


def test_cases_file_rejects_an_unquoted_tag(tmp_path):
    bad = tmp_path / "cases.yaml"
    bad.write_text(
        "repos:\n  r:\n    url: u\n    tag: 3.10\n    commit: c\n"
        "cases:\n  - {id: r-01, repo: r, target: m.f, file: m.py}\n"
    )
    with pytest.raises(ValueError, match="must be quoted"):
        load_cases(bad, root=tmp_path)


HANGS = """
from shop import pricing

def test_empty_basket_is_zero():
    assert pricing.calculate_total([]) == 0

def test_hangs():
    while True:
        pass
"""


def test_a_hanging_test_is_reported_and_the_rest_still_count(case, tmp_path):
    test_file = tmp_path / "hangs_test.py"
    test_file.write_text(textwrap.dedent(HANGS))
    report = evaluate(case, test_file, test_timeout=10)
    assert report["tests"]["passed"] == 1 and report["tests"]["timed_out"] == 1
    assert (
        "timed out" in report["tests"]["problem"]
        and "test_hangs" in report["tests"]["problem"]
    )
    assert report["mutation"]["score"] is not None  # the passing test was still used


def test_the_callers_environment_does_not_reach_the_tests(case, tmp_path, monkeypatch):
    monkeypatch.setenv("MP_EVAL_SWITCH", "1")
    report = run(
        case,
        tmp_path,
        """
        import os
        def test_env():
            assert "MP_EVAL_SWITCH" not in os.environ
    """,
    )
    assert report["tests"]["passed"] == 1


def test_run_all_redoes_a_report_when_the_test_file_changes(
    case, tmp_path, monkeypatch
):
    from mp_eval import run_all as run_all_module

    monkeypatch.setattr(
        run_all_module, "load_cases", lambda cases_file=None: {"toy-01": case}
    )
    tests_dir = tmp_path / "generated"
    tests_dir.mkdir()
    test_file = tests_dir / "toy-01-A.py"
    test_file.write_text(textwrap.dedent(MOCKS_TARGET))
    out = tmp_path / "results"
    messages = []

    run_all_module.run_all(tests_dir, out, log=messages.append)
    run_all_module.run_all(tests_dir, out, log=messages.append)
    assert any("reusing" in m for m in messages)

    test_file.write_text(textwrap.dedent(GOOD))
    rows, _ = run_all_module.run_all(tests_dir, out, log=messages.append)
    assert rows[0]["mutation_score"] >= 0.9  # scored again, not the stale 0.0


def test_run_all_keeps_going_after_an_unexpected_error(case, tmp_path, monkeypatch):
    from mp_eval import run_all as run_all_module

    monkeypatch.setattr(
        run_all_module, "load_cases", lambda cases_file=None: {"toy-01": case}
    )
    calls = []

    def flaky(case, path, **kwargs):
        calls.append(path.name)
        if path.name == "toy-01-A.py":
            raise TypeError("boom")
        return evaluate(case, path, **kwargs)

    monkeypatch.setattr(run_all_module, "evaluate", flaky)
    tests_dir = tmp_path / "generated"
    tests_dir.mkdir()
    (tests_dir / "toy-01-A.py").write_text(textwrap.dedent(GOOD))
    (tests_dir / "toy-01-B.py").write_text(textwrap.dedent(GOOD))
    rows, errors = run_all_module.run_all(
        tests_dir, tmp_path / "results", log=lambda *_: None
    )
    assert calls == ["toy-01-A.py", "toy-01-B.py"]
    assert errors == ["toy-01 A: TypeError: boom"] and [r["label"] for r in rows] == [
        "B"
    ]


TEARDOWN_HANGS = """
import time
import pytest
from shop import pricing

@pytest.fixture
def stuck():
    yield
    while True:
        time.sleep(0.1)

def test_empty_basket_is_zero():
    assert pricing.calculate_total([]) == 0

def test_teardown_hangs(stuck):
    assert True
"""


def test_a_test_whose_teardown_hangs_does_not_count_as_passed(case, tmp_path):
    test_file = tmp_path / "teardown_test.py"
    test_file.write_text(TEARDOWN_HANGS)
    report = evaluate(case, test_file, test_timeout=8)
    assert report["tests"]["passed"] == 1 and report["tests"]["timed_out"] == 1
    # The hanging test is left out, so coverage and mutation finish normally.
    assert (
        report["coverage"]["problem"] is None and report["mutation"]["problem"] is None
    )


def _processes_with(marker):
    found = []
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            if marker in cmdline.read_bytes().decode("utf-8", "replace"):
                found.append(cmdline.parent.name)
        except OSError:
            pass
    return found


@pytest.mark.skipif(not Path("/proc").is_dir(), reason="needs /proc to list processes")
def test_processes_started_by_a_test_do_not_outlive_the_timeout(case, tmp_path):
    marker = f"mp-eval-orphan-{tmp_path.name}"
    test_file = tmp_path / "spawn_test.py"
    test_file.write_text(
        textwrap.dedent(f"""
        import subprocess, sys

        def test_spawns_and_hangs():
            subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)  # {marker}"])
            while True:
                pass
    """)
    )
    evaluate(case, test_file, test_timeout=5)
    time.sleep(0.5)
    assert _processes_with(marker) == []


def test_coverage_reports_a_failed_run_instead_of_numbers(case, tmp_path):
    # Passes the first time only (it leaves a file outside the workspace), so the coverage run fails.
    marker = tmp_path / "already_ran"
    report = run(
        case,
        tmp_path,
        f"""
        from pathlib import Path
        from shop import pricing

        def test_first_time_only():
            marker = Path({str(marker)!r})
            first = not marker.exists()
            marker.write_text("x")
            assert pricing.calculate_total([]) == 0
            assert first
    """,
    )
    assert report["tests"]["passed"] == 1
    assert report["coverage"]["line_percent"] is None
    assert "coverage run failed" in report["coverage"]["problem"]


def test_each_run_gets_a_clean_workspace(case, tmp_path):
    # Leaves a file in its working folder and fails if it finds one: only a fresh copy per run passes.
    report = run(
        case,
        tmp_path,
        """
        from pathlib import Path
        from shop import pricing

        def test_fresh_folder():
            leftover = Path("left_by_an_earlier_run.txt")
            assert not leftover.exists()
            leftover.write_text("x")
            assert pricing.calculate_total([]) == 0
    """,
    )
    assert report["tests"]["passed"] == 1
    assert (
        report["coverage"]["problem"] is None
        and report["coverage"]["line_percent"] is not None
    )


def test_workflow_mutation_exposes_helper_mock(case, tmp_path):
    case.internal_helpers = ["shop.pricing.apply_discount"]
    good = run(case, tmp_path, GOOD)
    mocked = run(
        case,
        tmp_path,
        GOOD
        + """
@pytest.fixture(autouse=True)
def replace_helper(monkeypatch):
    monkeypatch.setattr(pricing, 'apply_discount', lambda total, code: total / 2 if code == 'HALF' else total)
""",
    )
    assert good["mutation"]["score"] == mocked["mutation"]["score"]
    assert good["coverage"]["line_percent"] == mocked["coverage"]["line_percent"] == 100
    assert good["workflow_mutation"]["score"] > mocked["workflow_mutation"]["score"]
    helper = "shop.pricing.apply_discount"
    assert good["workflow_mutation"]["functions"][helper]["score"] > 0
    assert mocked["workflow_mutation"]["functions"][helper]["score"] == 0


def test_workflow_mutation_includes_helpers_in_another_module(case, tmp_path):
    source = case.repo.path / case.file
    source.write_text(
        PRICING.replace(
            'def apply_discount(total, code):\n    if code == "HALF":\n        return total / 2\n    return total',
            "from .discounts import apply_discount",
        )
    )
    source.with_name("discounts.py").write_text(
        'def apply_discount(total, code):\n    if code == "HALF":\n        return total / 2\n    return total\n'
    )
    case.internal_helpers = ["shop.discounts.apply_discount"]
    real = run(case, tmp_path, GOOD)
    fake = run(
        case,
        tmp_path,
        GOOD
        + """
@pytest.fixture(autouse=True)
def fake_helper(monkeypatch):
    monkeypatch.setattr(pricing, 'apply_discount', lambda total, code: total / 2 if code == 'HALF' else total)
""",
    )
    assert real["mutation"]["score"] == fake["mutation"]["score"]
    assert real["workflow_mutation"]["score"] > fake["workflow_mutation"]["score"]
    assert (
        fake["workflow_mutation"]["functions"]["shop.discounts.apply_discount"]["score"]
        == 0
    )


def test_scope_expands_class_helpers_and_refuses_missing_definitions(case):
    from mp_eval.scope import workflow_functions

    source = case.repo.path / case.file
    source.write_text(
        PRICING
        + "\nclass Helper:\n    def one(self): return 1\n    def two(self): return 2\n"
    )
    case.internal_helpers = ["shop.pricing.Helper", "shop.pricing.Helper.one"]
    assert [f.qualname for f in workflow_functions(case)] == [
        "calculate_total",
        "Helper.one",
        "Helper.two",
    ]
    case.internal_helpers.append("shop.pricing.missing")
    with pytest.raises(ValueError, match="not defined"):
        workflow_functions(case)


def test_cache_fingerprint_tracks_helpers_source_and_timeouts(case):
    from mp_eval.evaluate import evaluation_fingerprint

    original = evaluation_fingerprint(case)
    case.internal_helpers = ["shop.pricing.apply_discount"]
    assert evaluation_fingerprint(case) != original
    with_helper = evaluation_fingerprint(case)
    assert evaluation_fingerprint(case, test_timeout=5) != with_helper
    source = case.repo.path / case.file
    source.write_text(source.read_text() + "\n# changed source\n")
    assert evaluation_fingerprint(case) != with_helper


def test_cached_evaluation_refuses_a_dirty_checkout_even_for_nonpython_changes(case):
    import subprocess
    from mp_eval.evaluate import evaluation_fingerprint

    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(case.repo.path), *args], text=True
        ).strip()

    git("init", "-q")
    readme = case.repo.path / "README.md"
    readme.write_text("original\n")
    git("add", ".")
    git(
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "-qm",
        "fixture",
    )
    case.repo.url = "https://example.invalid/fixture.git"
    case.repo.commit = git("rev-parse", "HEAD")
    assert evaluation_fingerprint(case)
    readme.write_text("changed non-Python data\n")
    with pytest.raises(EvaluationError, match="clean"):
        evaluation_fingerprint(case)


def test_mutation_does_not_inherit_exhausted_parameter_objects(case, tmp_path):
    # mutmut's ordinary fork mode runs stats and clean tests in the same process.
    # The iterator is consumed in stats, so that mode falsely rejects the clean suite.
    report = run(
        case,
        tmp_path,
        """
import pytest
from unittest.mock import patch
from shop import pricing

@pytest.mark.parametrize("items", [iter([("tea", 2)])])
def test_iterator_input(items):
    with patch("shop.pricing.fetch_price", return_value=3):
        assert pricing.calculate_total(items) == 6
""",
    )
    assert report["tests"]["pass_rate"] == 1.0
    assert report["coverage"]["problem"] is None
    assert report["workflow_mutation"]["problem"] is None
    assert report["workflow_mutation"]["score"] is not None
    assert report["workflow_mutation"]["process_isolation"] == "forkserver"


def test_mutation_does_not_share_module_level_file_offsets(case, tmp_path):
    # Even a pristine collected-module snapshot shares kernel file offsets when
    # forked. Preload pytest only; each child must import its own test module.
    report = run(
        case,
        tmp_path,
        """
from tempfile import TemporaryFile
from unittest.mock import patch
from shop import pricing

DATA = TemporaryFile(mode="w+t")
DATA.write("tea")
DATA.seek(0)

def test_file_input():
    name = DATA.read()
    assert name == "tea"
    with patch("shop.pricing.fetch_price", return_value=3):
        assert pricing.calculate_total([(name, 2)]) == 6
""",
    )
    assert report["tests"]["pass_rate"] == 1.0
    assert report["workflow_mutation"]["score"] is not None
    assert report["workflow_mutation"]["problem"] is None


def test_mutation_selection_preserves_original_passing_suite_order(tmp_path):
    import json
    import shutil
    import subprocess

    tests = tmp_path / 'tests'
    tests.mkdir()
    shutil.copyfile(
        Path(__file__).parents[1] / 'mp_eval/_conftest_template.py',
        tests / 'conftest.py',
    )
    (tests / 'test_generated.py').write_text('''
STATE = {}

def test_warmup():
    STATE['ready'] = True

def test_dependent():
    assert STATE['ready']
''')
    original = [
        'tests/test_generated.py::test_warmup',
        'tests/test_generated.py::test_dependent',
    ]
    cmd = [sys.executable, '-m', 'pytest', '-q', *reversed(original)]
    reversed_run = subprocess.run(cmd, cwd=tmp_path, capture_output=True, text=True)
    assert reversed_run.returncode == 1
    (tests / '_mp_eval_keep.json').write_text(json.dumps(original))
    restored = subprocess.run(cmd, cwd=tmp_path, capture_output=True, text=True)
    assert restored.returncode == 0, restored.stdout + restored.stderr
