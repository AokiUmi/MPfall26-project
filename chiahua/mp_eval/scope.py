"""Resolve an explicit first-party workflow scope without importing benchmark code.

This is a declared helper closure, not a claim to discover every dynamic call.
Classes in the helper list expand to their locally defined methods.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Function:
    file: str
    module: str
    qualname: str

    @property
    def target(self):
        return f"{self.module}.{self.qualname}"


def resolve(repo, dotted):
    source = repo.path / repo.source_root
    parts = dotted.split(".")
    for cut in range(len(parts) - 1, 0, -1):
        base = source.joinpath(*parts[:cut])
        for path in (base.with_suffix(".py"), base / "__init__.py"):
            if not path.is_file():
                continue
            node = ast.parse(path.read_text(encoding="utf-8"))
            for part in parts[cut:]:
                matches = [
                    n
                    for n in getattr(node, "body", [])
                    if isinstance(
                        n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
                    )
                    and n.name == part
                ]
                if not matches:
                    raise ValueError(f"{dotted}: {part} is not defined in {path}")
                node = matches[-1]
            file, module, name = (
                path.relative_to(repo.path).as_posix(),
                ".".join(parts[:cut]),
                ".".join(parts[cut:]),
            )
            if isinstance(node, ast.ClassDef):
                # Last overload wins; inherited methods must be declared explicitly.
                methods = {
                    n.name: n
                    for n in node.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                }
                return [
                    Function(file, module, f"{name}.{method}") for method in methods
                ]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return [Function(file, module, name)]
    raise ValueError(f"{dotted}: no first-party source definition found")


def workflow_functions(case):
    target = Function(case.file, case.module, case.qualname)
    result = {target.target: target}
    for helper in case.internal_helpers:
        for function in resolve(case.repo, helper):
            result.setdefault(function.target, function)
    return list(result.values())
