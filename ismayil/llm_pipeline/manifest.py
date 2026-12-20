"""Validate benchmark inputs without importing or executing project code."""

import hashlib
import ast
import json
import re
import subprocess
from pathlib import Path


def digest(data):
    return hashlib.sha256(data).hexdigest()


def within(root, name):
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"Path escapes repository root: {name}")
    return path


def git(root, *args):
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
        )
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"Cannot validate Git checkout at {root}: {exc.stderr.strip()}") from None
    return result.stdout.strip()


def load_manifest(path, max_context_chars=120000):
    path = Path(path).resolve()
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != "1.0" or not data.get("cases"):
        raise ValueError("Manifest needs schema_version '1.0' and nonempty cases")
    cases, ids = [], set()
    for raw in data["cases"]:
        case = dict(raw)
        name = case["id"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", name) or name in ids:
            raise ValueError(f"Invalid or duplicate case id: {name}")
        ids.add(name)
        if case.get("kind") not in {"demo", "benchmark"}:
            raise ValueError(f"{name}: kind must be demo or benchmark")
        if case.get("scope") not in {"function", "module", "integration"}:
            raise ValueError(f"{name}: scope must be function, module, or integration")
        if not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+", case["target"]):
            raise ValueError(f"{name}: expected a fully qualified target")
        if not isinstance(case.get("objective"), str) or not case["objective"].strip():
            raise ValueError(f"{name}: objective is required")
        root = (path.parent / case["repository_root"]).resolve()
        source = within(root, case["source_root"])
        if not root.is_dir() or not source.is_dir():
            raise ValueError(f"{name}: repository/source import root is missing")
        if case["kind"] == "benchmark":
            revision = case.get("revision", "")
            if not re.fullmatch(r"[0-9a-f]{40}", revision):
                raise ValueError(f"{name}: pin a full 40-character Git revision")
            if not case.get("repository_url") or not case.get("environment"):
                raise ValueError(f"{name}: repository_url and environment are required")
            if Path(git(root, "rev-parse", "--show-toplevel")).resolve() != root:
                raise ValueError(f"{name}: repository_root must be a Git checkout root")
            if git(root, "rev-parse", "HEAD") != revision:
                raise ValueError(f"{name}: checkout does not match pinned revision")
            # Include untracked files: they can change import resolution too.
            if git(root, "status", "--porcelain"):
                raise ValueError(f"{name}: benchmark checkout must be clean")
        files = case.get("context_files")
        if not isinstance(files, list) or not files or len(files) != len(set(files)):
            raise ValueError(f"{name}: provide unique context_files")
        context, hashes = [], {}
        selections = case.get("context_symbols", {})
        if not isinstance(selections, dict) or any(name not in files for name in selections):
            raise ValueError(f"{name}: context_symbols must name entries in context_files")
        for relative in files:
            file = within(root, relative)
            content = file.read_text(encoding="utf-8")
            symbols = selections.get(relative)
            entry = {"path": relative, "content": content}
            if symbols is not None:
                if not isinstance(symbols, list) or not symbols or len(symbols) != len(set(symbols)):
                    raise ValueError(f"{name}: context symbols must be a unique nonempty list")
                tree, lines = ast.parse(content), content.splitlines(keepends=True)
                nodes = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign))]
                for symbol in symbols:
                    body, selected = tree.body, None
                    for part in symbol.split("."):
                        selected = next((n for n in reversed(body) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name == part), None)
                        if selected is None:
                            raise ValueError(f"{name}: source symbol not found: {relative}:{symbol}")
                        body = selected.body
                    nodes.append(selected)
                excerpts = []
                for node in sorted(nodes, key=lambda n: n.lineno):
                    start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
                    excerpts.append(f"# Original lines {start}-{node.end_lineno}\n" + "".join(lines[start-1:node.end_lineno]))
                entry.update(content="\n\n".join(excerpts), selected_symbols=symbols,
                             note="Source excerpts with original indentation and imports; omitted code is not shown")
            context.append(entry)
            hashes[relative] = digest(file.read_bytes())
        if sum(len(f["content"]) for f in context) > max_context_chars:
            raise ValueError(f"{name}: context exceeds limit; select files explicitly (no truncation)")
        boundaries = case.get("boundaries", [])
        if not isinstance(boundaries, list) or any(not isinstance(b, str) or not b for b in boundaries):
            raise ValueError(f"{name}: boundaries must be a list of dotted prefixes")
        case.update(repository_root=str(root), source_root=str(source), context=context,
                    source_hashes=hashes, boundaries=boundaries)
        cases.append(case)
    return cases, digest(path.read_bytes())
