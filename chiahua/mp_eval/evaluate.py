"""Evaluate one generated test file against one benchmark case.

    python -m mp_eval.evaluate --case flask-01 --test path/to/test_generated.py

Prints a JSON report with the pass rate, line and branch coverage of the function
under test, and its mutation score. Tests that fail on the unmodified code are
excluded from coverage and mutation, and counted in the pass rate.

The test file is executed as-is in a subprocess. It is not sandboxed: run
untrusted (LLM-generated) tests inside a container.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .cases import Case, load_cases
from .scope import workflow_functions

SCHEMA_VERSION = "2.0"
TEST_FILE = "tests/test_generated.py"
CONFTEST = Path(__file__).with_name("_conftest_template.py")

# Same mapping as mutmut.stats.status_by_exit_code (mutmut 3.10).
MUTMUT_STATUS = {
    1: "killed",
    3: "killed",
    0: "survived",
    5: "no_tests",
    33: "no_tests",
    34: "skipped",
    35: "suspicious",
    36: "timeout",
    37: "killed",
    -24: "timeout",
    24: "timeout",
    152: "timeout",
    255: "timeout",
    -11: "segfault",
    -9: "segfault",
    None: "not_checked",
}
# Printed by mutmut 3.10 when the selected tests execute none of the mutated code.
NO_COVERING_TESTS = "could not find any test case for any mutant"
# A mutant counts as detected when the tests fail on it or hang on it.
DETECTED = {"killed", "timeout"}


class EvaluationError(RuntimeError):
    """The evaluator itself could not run (bad case, missing repo, ...)."""


# --------------------------------------------------------------------------- helpers


def _kill_group(proc):
    """Kill the process and everything it started (mutmut workers, processes a test spawned)."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _run(cmd, cwd, env, timeout):
    """Run cmd in its own process group. Returns (exit code or None on timeout, output, seconds).

    The whole group is killed afterwards, so nothing a test started outlives its run.
    """
    start = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    try:
        out, _ = proc.communicate(timeout=timeout)
        code = proc.returncode
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        out, _ = proc.communicate()
        code = None
    finally:
        _kill_group(proc)  # also children left behind by a run that finished
    return code, out.decode("utf-8", "replace"), time.monotonic() - start


# Only these variables reach the tests. Anything else in the caller's shell (FLASK_APP,
# FLASK_DEBUG, PYTHONPATH, ...) could change what the tests do and so the scores.
_KEPT_ENV = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TEMP",
    "TMP",
    "SYSTEMROOT",
    "USERPROFILE",
)


def _base_env():
    env = {k: os.environ[k] for k in _KEPT_ENV if k in os.environ}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONHASHSEED"] = "0"  # same set and dict-of-set order on every run
    return env


def _find_function(tree: ast.AST, qualname: str):
    node = tree
    for part in qualname.split("."):
        # The last definition wins, as at import time. This skips typing.overload stubs.
        matches = [
            child
            for child in getattr(node, "body", [])
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and child.name == part
        ]
        if not matches:
            return None
        node = matches[-1]
    return node if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else None


def function_body_range(source: str, qualname: str) -> tuple[int, int]:
    """First and last line of the function body (the def line and decorators excluded)."""
    func = _find_function(ast.parse(source), qualname)
    if func is None:
        raise EvaluationError(f"function {qualname!r} not found in the target file")
    return func.body[0].lineno, func.end_lineno


def mutmut_prefix(module: str, qualname: str) -> str:
    """Name mutmut gives the mutants of a function, without the trailing number."""
    parts = qualname.split(".")
    if len(parts) == 1:
        mangled = f"x_{parts[0]}"
    elif len(parts) == 2:
        mangled = f"x\u01c1{parts[0]}\u01c1{parts[1]}"
    else:
        raise EvaluationError(f"nested classes are not supported: {qualname!r}")
    return f"{module}.{mangled}__mutmut_"


def _percent(part: int, whole: int):
    return round(100.0 * part / whole, 2) if whole else None


# --------------------------------------------------------------------------- workspace


def _build_workspace(case: Case, test_file: Path, ws: Path) -> str:
    """Copy the package and the test into ws. Returns the source dir relative to ws."""
    repo = case.repo
    source_dir = (
        repo.source_root
        if repo.source_root not in (".", "")
        else Path(case.file).parts[0]
    )
    src = repo.path / source_dir
    if not src.exists():
        raise EvaluationError(
            f"{src} not found. Run `python -m mp_eval.setup_repos {repo.name}` first."
        )
    shutil.copytree(
        src, ws / source_dir, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
    )
    (ws / "tests").mkdir()
    shutil.copyfile(test_file, ws / TEST_FILE)
    shutil.copyfile(CONFTEST, ws / "tests" / "conftest.py")
    (ws / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\n"
        'addopts = "-p no:cacheprovider"\n\n'
        "[tool.mutmut]\n"
        'process_isolation = "forkserver"\n'
        'forkserver_warmup = "import"\n'
        'preload_modules = ["pytest"]\n'
        f"source_paths = [{json.dumps(source_dir)}]\n"
        f"only_mutate = {json.dumps(sorted({f.file for f in workflow_functions(case)}))}\n"
        f"pytest_add_cli_args_test_selection = [{json.dumps(TEST_FILE)}]\n",
        encoding="utf-8",
    )
    return source_dir


# --------------------------------------------------------------------------- the three runs


def _run_tests(python, ws, pythonpath, timeout):
    report = ws / "_outcomes.json"
    env = _base_env()
    env["PYTHONPATH"] = str(pythonpath)
    env["MP_EVAL_REPORT"] = str(report)
    code, output, seconds = _run(
        [str(python), "-m", "pytest", TEST_FILE, "-q"], ws, env, timeout
    )
    try:
        outcomes = (
            json.loads(report.read_text(encoding="utf-8")) if report.exists() else {}
        )
    except ValueError:  # killed while writing the file
        outcomes = {}
    statuses = ("passed", "failed", "error", "skipped", "running", "not_run")
    counts = {k: sum(1 for v in outcomes.values() if v == k) for k in statuses}
    total = len(outcomes)
    problem = None
    if code is None:
        running = sorted(k for k, v in outcomes.items() if v == "running")
        problem = f"test run timed out after {timeout}s" + (
            f" in {', '.join(running)}" if running else ""
        )
    elif total == 0:
        problem = "no tests were collected: " + output.strip()[-800:]
    tests = {
        "total": total,
        "passed": counts["passed"],
        "failed": counts["failed"],
        "errors": counts["error"],
        "skipped": counts["skipped"],
        "timed_out": counts["running"],
        "not_run": counts["not_run"],
        "pass_rate": round(counts["passed"] / total, 4) if total else 0.0,
        "not_passing": sorted(k for k, v in outcomes.items() if v != "passed"),
        "problem": problem,
    }
    passed_ids = sorted(k for k, v in outcomes.items() if v == "passed")
    return tests, passed_ids, seconds


def _run_coverage(case, python, ws, source_dir, pythonpath, timeout):
    env = _base_env()
    env["PYTHONPATH"] = str(pythonpath)
    cov_json = ws / "_coverage.json"
    cmd = [
        str(python),
        "-m",
        "pytest",
        TEST_FILE,
        "-q",
        f"--cov={source_dir}",
        "--cov-branch",
        "--cov-report=",
        f"--cov-report=json:{cov_json}",
    ]
    code, output, seconds = _run(cmd, ws, env, timeout)
    first, last = function_body_range(
        (ws / case.file).read_text(encoding="utf-8"), case.qualname
    )
    empty = {
        "line_percent": None,
        "lines_covered": 0,
        "lines_total": 0,
        "branch_percent": None,
        "branches_covered": 0,
        "branches_total": 0,
        "problem": None,
    }
    if code is None:
        empty["problem"] = f"coverage run timed out after {timeout}s"
        return empty, seconds
    if code != 0:
        # Only tests that passed the first run take part, so they should all pass again.
        # If not (flaky or order-dependent tests), the numbers would describe a broken run.
        empty["problem"] = (
            f"coverage run failed (pytest exit code {code}): " + output.strip()[-400:]
        )
        return empty, seconds
    if not cov_json.exists():
        empty["problem"] = "coverage run produced no report: " + output.strip()[-400:]
        return empty, seconds
    files = json.loads(cov_json.read_text(encoding="utf-8"))["files"]
    data = files.get(case.file) or files.get(case.file.replace("/", os.sep))
    if data is None:
        empty["problem"] = f"{case.file} is missing from the coverage report"
        return empty, seconds

    def inside(line):
        return first <= line <= last

    hit = [n for n in data["executed_lines"] if inside(n)]
    miss = [n for n in data["missing_lines"] if inside(n)]
    b_hit = [b for b in data.get("executed_branches", []) if inside(b[0])]
    b_miss = [b for b in data.get("missing_branches", []) if inside(b[0])]
    return {
        "line_percent": _percent(len(hit), len(hit) + len(miss)),
        "lines_covered": len(hit),
        "lines_total": len(hit) + len(miss),
        "branch_percent": _percent(len(b_hit), len(b_hit) + len(b_miss)),
        "branches_covered": len(b_hit),
        "branches_total": len(b_hit) + len(b_miss),
        "problem": None,
    }, seconds


def _mutation_result(mine, problem=None):
    result = {
        "total": len(mine),
        "killed": 0,
        "survived": 0,
        "no_tests": 0,
        "timeout": 0,
        "other": 0,
        "score": None,
        "survivors": [],
        "problem": problem,
    }
    for status in mine.values():
        result[
            status
            if status in ("killed", "survived", "no_tests", "timeout")
            else "other"
        ] += 1
    if "not_checked" in mine.values():
        result["problem"] = problem or "some mutants were not checked"
    elif mine and not problem:
        result["score"] = round(
            sum(s in DETECTED for s in mine.values()) / len(mine), 4
        )
    result["survivors"] = sorted(k for k, s in mine.items() if s not in DETECTED)
    return result


def _run_mutation(case, python, ws, timeout):
    functions = workflow_functions(case)
    prefixes = [mutmut_prefix(f.module, f.qualname) for f in functions]
    env = _base_env()
    # Trampoline source is generated once and remains unchanged across mutants.
    # Cache compiled code in this disposable workspace, but import test modules
    # afresh in each child so iterators and kernel file offsets are not shared.
    env.pop("PYTHONDONTWRITEBYTECODE", None)
    code, output, seconds = _run(
        [
            str(python),
            "-m",
            "mutmut",
            "run",
            "--max-children",
            "2",
            *[p + "*" for p in prefixes],
        ],
        ws,
        env,
        timeout,
    )
    problem = f"mutation run timed out after {timeout}s" if code is None else None
    exit_codes = {}
    missing_meta = []
    for file in {f.file for f in functions}:
        meta = ws / "mutants" / (file + ".meta")
        if meta.exists():
            exit_codes.update(
                json.loads(meta.read_text(encoding="utf-8"))["exit_code_by_key"]
            )
        else:
            missing_meta.append(file)
    if missing_meta:
        problem = problem or "missing mutation metadata for: " + ", ".join(
            sorted(missing_meta)
        )
    if not exit_codes:
        problem = problem or "mutmut produced no results: " + output.strip()[-800:]
    by_function, all_mine = {}, {}
    for function, prefix in zip(functions, prefixes):
        mine = {
            k: MUTMUT_STATUS.get(v, "suspicious")
            for k, v in exit_codes.items()
            if k.startswith(prefix)
        }
        if NO_COVERING_TESTS in output:
            mine = {k: "no_tests" for k in mine}
        by_function[function.target] = _mutation_result(mine, problem)
        all_mine.update(mine)
    target = by_function[case.target]
    workflow = _mutation_result(all_mine, problem)
    workflow["functions"] = by_function
    workflow["tool_exit_code"] = code
    workflow["diagnostic_tail"] = output[-6000:] if workflow["problem"] else None
    workflow["process_isolation"] = "forkserver"
    workflow["test_order"] = "original passing-suite order within each selected subset"
    workflow["bytecode_cache"] = "enabled in disposable mutation workspace"
    workflow["forkserver_warmup"] = "pytest only; test modules imported in each child"
    workflow["scope"] = [f.target for f in functions]
    workflow["scope_policy"] = (
        "declared target and internal helpers; classes expand to defined methods"
    )
    return target, workflow, seconds


def evaluation_fingerprint(case, test_timeout=120, mutation_timeout=900):
    """Invalidate cached reports when source, tools, scope, or evaluator changes."""
    if case.repo.url:

        def git(*args):
            return subprocess.run(
                ["git", "-C", str(case.repo.path), *args],
                text=True,
                capture_output=True,
                check=True,
            ).stdout.strip()

        if git("rev-parse", "HEAD") != case.repo.commit or git("status", "--porcelain"):
            raise EvaluationError(
                "benchmark checkout must be clean and match its pinned revision"
            )
    sources = {
        p.relative_to(case.repo.path).as_posix(): hashlib.sha256(
            p.read_bytes()
        ).hexdigest()
        for p in sorted((case.repo.path / case.repo.source_root).rglob("*.py"))
    }
    tools = subprocess.run(
        [
            str(case.repo.python),
            "-c",
            "import sys,importlib.metadata as m; print(sys.version,sorted((d.metadata['Name'],d.version) for d in m.distributions()))",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    payload = {
        "source": sources,
        "helpers": case.internal_helpers,
        "boundaries": case.boundaries,
        "target": case.target,
        "timeouts": [test_timeout, mutation_timeout],
        "tools": tools,
        "execution_policy": os.environ.get("MP_EVAL_EXECUTION_POLICY"),
        "evaluator": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in Path(__file__).parent.glob("*.py")
        },
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


# --------------------------------------------------------------------------- public API


def evaluate(
    case: Case,
    test_file,
    *,
    label: str | None = None,
    python=None,
    test_timeout: int = 120,
    mutation_timeout: int = 900,
    keep_workdir: bool = False,
) -> dict:
    """Run test_file against case and return the report as a dict."""
    test_file = Path(test_file).resolve()
    if not test_file.is_file():
        raise EvaluationError(f"test file not found: {test_file}")
    python = Path(python) if python else case.repo.python
    if not Path(python).exists():
        raise EvaluationError(
            f"{python} not found. Run `python -m mp_eval.setup_repos {case.repo.name}` first."
        )

    fingerprint = evaluation_fingerprint(case, test_timeout, mutation_timeout)
    started = time.monotonic()
    root = Path(tempfile.mkdtemp(prefix=f"mp_eval_{case.id}_"))

    def fresh(name):
        """A clean copy of the package and the test for one run, so no run sees files an earlier
        run created or changed (tests can write anywhere in their working folder)."""
        ws = root / name
        ws.mkdir()
        source_dir = _build_workspace(case, test_file, ws)
        pythonpath = (
            ws if case.repo.source_root in (".", "") else ws / case.repo.source_root
        )
        if name != "tests":
            if passed_ids:
                # Only passing tests take part in coverage and mutation; a test that failed or
                # hung on the unmodified code would make every mutant look killed (or hang mutmut).
                (ws / "tests" / "_mp_eval_keep.json").write_text(
                    json.dumps(passed_ids), encoding="utf-8"
                )
            else:
                # Nothing passes, so nothing can cover the function or kill a mutant. A no-op test
                # keeps both tools running so the totals (lines, mutants) are still reported.
                (ws / TEST_FILE).write_text(
                    "def test_mp_eval_placeholder():\n    pass\n", encoding="utf-8"
                )
        return ws, source_dir, pythonpath

    try:
        passed_ids = []
        ws, _, pythonpath = fresh("tests")
        tests, passed_ids, t_tests = _run_tests(python, ws, pythonpath, test_timeout)

        ws, source_dir, pythonpath = fresh("coverage")
        coverage, t_cov = _run_coverage(
            case, python, ws, source_dir, pythonpath, test_timeout
        )

        ws, _, _ = fresh("mutation")
        mutation, workflow_mutation, t_mut = _run_mutation(
            case, python, ws, mutation_timeout
        )

        versions = subprocess.run(
            [
                str(python),
                "-c",
                "import sys, importlib.metadata as m; "
                "print(sys.version.split()[0], m.version('pytest'), m.version('coverage'), m.version('mutmut'))",
            ],
            text=True,
            capture_output=True,
        ).stdout.split()
        versions += ["unknown"] * (4 - len(versions))

        return {
            "schema_version": SCHEMA_VERSION,
            "case_id": case.id,
            "label": label,
            "target": case.target,
            "repo": {
                "name": case.repo.name,
                "tag": case.repo.tag,
                "commit": case.repo.commit,
            },
            "test_file": str(test_file),
            "test_sha256": hashlib.sha256(test_file.read_bytes()).hexdigest(),
            "tests": tests,
            "coverage": coverage,
            "mutation": mutation,
            "workflow_mutation": workflow_mutation,
            "evaluation_fingerprint": fingerprint,
            "runtime_seconds": {
                "tests": round(t_tests, 2),
                "coverage": round(t_cov, 2),
                "mutation": round(t_mut, 2),
                "total": round(time.monotonic() - started, 2),
            },
            "environment": {
                "python": versions[0],
                "pytest": versions[1],
                "coverage": versions[2],
                "mutmut": versions[3],
                "platform": platform.platform(),
                "execution_policy": os.environ.get("MP_EVAL_EXECUTION_POLICY"),
            },
            "workdir": str(root) if keep_workdir else None,
        }
    finally:
        if not keep_workdir:
            shutil.rmtree(root, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--case", required=True, help="case id from benchmark/cases.yaml, e.g. flask-01"
    )
    parser.add_argument("--test", required=True, help="path of the generated test file")
    parser.add_argument(
        "--label", help="free text stored in the report, e.g. A, B or C"
    )
    parser.add_argument("--out", help="also write the JSON report to this file")
    parser.add_argument("--cases-file", help="alternative cases.yaml")
    parser.add_argument(
        "--test-timeout",
        type=int,
        default=120,
        help="seconds for each pytest run (default 120)",
    )
    parser.add_argument(
        "--mutation-timeout",
        type=int,
        default=900,
        help="seconds for the mutmut run (default 900)",
    )
    parser.add_argument(
        "--keep-workdir",
        action="store_true",
        help="keep the temporary workspace, e.g. to run `mutmut show <mutant>` in it",
    )
    args = parser.parse_args(argv)

    cases = load_cases(args.cases_file)
    if args.case not in cases:
        parser.error(f"unknown case {args.case!r}; known: {', '.join(cases)}")
    try:
        report = evaluate(
            cases[args.case],
            args.test,
            label=args.label,
            test_timeout=args.test_timeout,
            mutation_timeout=args.mutation_timeout,
            keep_workdir=args.keep_workdir,
        )
    except EvaluationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
