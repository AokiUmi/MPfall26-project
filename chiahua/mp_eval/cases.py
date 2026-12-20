"""Load benchmark cases from benchmark/cases.yaml."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# chiahua/ is the parent of this package. Override with MP_EVAL_ROOT if needed.
ROOT = Path(os.environ.get("MP_EVAL_ROOT", Path(__file__).resolve().parent.parent))


@dataclass
class Repo:
    name: str
    url: str
    tag: str
    commit: str
    source_root: str = "."
    path: Path = field(default_factory=Path)      # checkout directory
    python: Path = field(default_factory=Path)    # interpreter of the repo's virtualenv


@dataclass
class Case:
    id: str
    repo: Repo
    target: str            # fully qualified, e.g. flask.config.Config.from_file
    file: str              # path of the module inside the repo, e.g. src/flask/config.py
    internal_helpers: list[str] = field(default_factory=list)
    boundaries: list[str] = field(default_factory=list)
    notes: str = ""
    context_symbols: dict[str, list[str]] = field(default_factory=dict)

    @property
    def module(self) -> str:
        """Dotted module name derived from file and the repo's source_root."""
        rel = Path(self.file).with_suffix("")
        root = Path(self.repo.source_root)
        if self.repo.source_root not in (".", ""):
            rel = rel.relative_to(root)
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts.pop()
        return ".".join(parts)

    @property
    def qualname(self) -> str:
        """Name inside the module, e.g. Config.from_file or locate_app."""
        prefix = self.module + "."
        if not self.target.startswith(prefix):
            raise ValueError(f"{self.id}: target {self.target!r} is not inside module {self.module!r}")
        return self.target[len(prefix):]


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def load_cases(cases_file: Path | None = None, root: Path | None = None) -> dict[str, Case]:
    root = Path(root) if root else ROOT
    cases_file = Path(cases_file) if cases_file else root / "benchmark" / "cases.yaml"
    data = yaml.safe_load(cases_file.read_text(encoding="utf-8"))

    repos: dict[str, Repo] = {}
    for name, r in data["repos"].items():
        if not isinstance(r["tag"], str):
            # YAML reads 3.10 as the number 3.1, which would clone the wrong tag.
            raise ValueError(f"repos.{name}.tag must be quoted, e.g. tag: \"{r['tag']}\"")
        repos[name] = Repo(
            name=name,
            url=r["url"],
            tag=r["tag"],
            commit=r["commit"],
            source_root=r.get("source_root", "."),
            path=root / "benchmark" / "repos" / name,
            python=venv_python(root / ".venvs" / name),
        )

    cases: dict[str, Case] = {}
    for c in data["cases"]:
        if c["id"] in cases:
            raise ValueError(f"duplicate case id {c['id']!r}")
        missing = [k for k in ("id", "repo", "target", "file") if k not in c]
        if missing:
            raise ValueError(f"case {c.get('id', '?')!r} is missing {', '.join(missing)}")
        if c["repo"] not in repos:
            raise ValueError(f"case {c['id']!r} uses unknown repo {c['repo']!r}")
        cases[c["id"]] = Case(
            id=c["id"],
            repo=repos[c["repo"]],
            target=c["target"],
            file=c["file"],
            internal_helpers=c.get("internal_helpers", []),
            boundaries=c.get("boundaries", []),
            notes=c.get("notes", ""),
            context_symbols=c.get("context_symbols", {}),
        )
    return cases
