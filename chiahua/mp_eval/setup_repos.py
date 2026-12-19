"""Clone every benchmark repo at its pinned commit and build its virtualenv.

    python -m mp_eval.setup_repos            # all repos in benchmark/cases.yaml
    python -m mp_eval.setup_repos flask      # only one
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from .cases import ROOT, Repo, load_cases, venv_python


def run(cmd: list[str], cwd: Path | None = None) -> str:
    print("  $", " ".join(str(c) for c in cmd))
    proc = subprocess.run(cmd, cwd=cwd, text=True, capture_output=True)
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + proc.stderr)
        raise SystemExit(f"command failed with exit code {proc.returncode}")
    return proc.stdout.strip()


def setup_repo(repo: Repo, root: Path, python: str) -> None:
    print(f"[{repo.name}] {repo.url} @ {repo.tag}")
    if not (repo.path / ".git").exists():
        repo.path.parent.mkdir(parents=True, exist_ok=True)
        run(["git", "clone", "--quiet", "--depth", "1", "--branch", repo.tag, repo.url, str(repo.path)])
    head = run(["git", "rev-parse", "HEAD"], cwd=repo.path)
    if head != repo.commit:
        raise SystemExit(
            f"[{repo.name}] checkout is at {head}, but cases.yaml pins {repo.commit}. "
            f"Delete {repo.path} and run again, or fix cases.yaml."
        )

    venv = root / ".venvs" / repo.name
    py = venv_python(venv)
    if not py.exists():
        run([python, "-m", "venv", str(venv)])
    version = run([str(py), "-c", "import sys; print('%d.%d' % sys.version_info[:2])"])

    # A lock file for this Python version, if present, pins every dependency.
    lock = root / "benchmark" / "locks" / f"{repo.name}-py{version}.txt"
    cmd = [str(py), "-m", "pip", "install", "--quiet", "-e", str(repo.path),
           "-r", str(root / "requirements-tools.txt")]
    if lock.exists():
        cmd += ["-c", str(lock)]
    run(cmd)
    if not lock.exists():
        frozen = run([str(py), "-m", "pip", "freeze", "--exclude-editable"])
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(frozen + "\n", encoding="utf-8")
        print(f"  wrote {lock.relative_to(root)}")
    print(f"[{repo.name}] ready: Python {version}, commit {head[:12]}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repos", nargs="*", help="repo names from cases.yaml (default: all)")
    parser.add_argument("--python", default=sys.executable,
                        help="interpreter used to create the virtualenvs (default: the current one)")
    args = parser.parse_args(argv)

    repos = {c.repo.name: c.repo for c in load_cases().values()}
    unknown = set(args.repos) - set(repos)
    if unknown:
        parser.error(f"unknown repo(s): {', '.join(sorted(unknown))}")
    for name in args.repos or repos:
        setup_repo(repos[name], ROOT, args.python)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
