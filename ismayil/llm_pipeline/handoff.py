"""Permanent adapters between the pinned evaluator benchmark and the A/B/C pipeline.

python -m llm_pipeline.handoff manifest --out work/manifest.json
python -m llm_pipeline.handoff export RUN_DIRECTORY --out work/exported
"""
import argparse
import ast
import hashlib
import json
import re
from pathlib import Path


def make_manifest(cases, destination):
    from mp_eval.scope import workflow_functions
    rows = []
    for case in cases:
        selections = {}
        for function in workflow_functions(case):
            selections.setdefault(function.file, []).append(function.qualname)
        for file, symbols in case.context_symbols.items():
            selections.setdefault(file, []).extend(symbols)
        # Constructors and immediate same-class callees provide setup contracts.
        for file, symbols in list(selections.items()):
            tree = ast.parse((case.repo.path / file).read_text())
            classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
            for name in list(symbols):
                if '.' not in name:
                    continue
                cls, method = name.split('.', 1)
                node = classes.get(cls)
                if node is None:
                    continue
                methods = {n.name: n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
                if '__init__' in methods:
                    symbols.append(cls + '.__init__')
                if method in methods:
                    for call in ast.walk(methods[method]):
                        if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name) and call.func.value.id in ('self', 'cls') and call.func.attr in methods:
                            symbols.append(cls + '.' + call.func.attr)
            selections[file] = list(dict.fromkeys(symbols))
        rows.append({
            'id': case.id, 'kind': 'benchmark', 'scope': 'integration' if case.internal_helpers else 'function',
            'repository_root': str(case.repo.path.resolve()), 'repository_url': case.repo.url,
            'revision': case.repo.commit, 'source_root': case.repo.source_root, 'target': case.target,
            'context_files': list(selections), 'context_symbols': selections, 'boundaries': case.boundaries,
            'objective': case.notes + ' Test observable behavior through the real workflow and supplied internal helpers. Use temporary files or in-process clients where useful. No live network calls.',
            'environment': f'Python 3.13, pytest 9.2.0, {case.repo.name} {case.repo.tag}; dependencies pinned in chiahua/benchmark/locks/{case.repo.name}-py3.13.txt. Offline evaluation. Only pytest, standard library and installed project dependencies are available.',
        })
    result = {'schema_version': '1.0', 'cases': rows}
    Path(destination).parent.mkdir(parents=True, exist_ok=True)
    Path(destination).write_text(json.dumps(result, indent=2) + '\n')
    return result


def export_runs(runs, destination):
    """Export only scheduled finals, with stable model/rep/arm identities and hashes.

    Partial runs are refused. Intermediate tests are never silently evaluated.
    Duplicate identities are errors, even if their content happens to match.
    """
    destination = Path(destination)
    pending, seen = [], set()
    for root in map(Path, runs):
        meta = json.loads((root / 'run.json').read_text())
        if meta['status'] != 'completed' or meta.get('synthetic'):
            raise ValueError(f'Only completed, non-synthetic runs can be exported: {root}')
        finals = json.loads((root / 'finals.json').read_text())
        budget = meta['budget']
        expected = budget['cases'] * len(budget['models']) * budget['repetitions'] * 3
        if len(finals) != expected:
            raise ValueError(f'Incomplete finals index: {root}')
        for row in finals:
            if row['arm'] not in 'ABC' or row['round'] != budget['revision_rounds']:
                raise ValueError(f'Unexpected final identity: {row}')
            identity = (row['case_id'], row['model'], row['repetition'], row['arm'])
            if identity in seen:
                raise ValueError(f'Duplicate final: {identity}')
            seen.add(identity)
            model = hashlib.sha256(row['model'].encode()).hexdigest()[:12]
            label = f"m{model}-r{row['repetition']:03d}-{row['arm']}"
            name = f"{row['case_id']}-{label}.py"
            if not re.fullmatch(r'[\w.-]+', name):
                raise ValueError('Unsafe case identifier')
            source = Path(row['test_file'])
            content = source.read_bytes()
            pending.append((name, content, dict(row, label=label, exported_file=name,
                           test_sha256=hashlib.sha256(content).hexdigest(), run=str(root.resolve()))))
    destination.mkdir(parents=True, exist_ok=False)
    for name, content, _ in pending:
        (destination / name).write_bytes(content)
    index = [row for _, _, row in pending]
    (destination / 'mapping.json').write_text(json.dumps(index, indent=2) + '\n')
    return index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    manifest = sub.add_parser('manifest')
    manifest.add_argument('--cases-file')
    manifest.add_argument('--cases', nargs='+')
    manifest.add_argument('--out', required=True)
    export = sub.add_parser('export')
    export.add_argument('runs', nargs='+')
    export.add_argument('--out', required=True)
    args = parser.parse_args()
    if args.command == 'manifest':
        from mp_eval.cases import load_cases
        cases = load_cases(args.cases_file)
        make_manifest([cases[c] for c in args.cases] if args.cases else cases.values(), args.out)
    else:
        export_runs(args.runs, args.out)


if __name__ == '__main__':
    main()
