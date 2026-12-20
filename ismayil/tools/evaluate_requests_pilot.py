"""Evaluate the pinned Requests pilot after generation; never feeds results to the LLM."""

import argparse
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('run_root')
parser.add_argument('--python', default=sys.executable, help='Interpreter with pinned Requests pilot dependencies')
parser.add_argument('--allow-partial', action='store_true', help='Development analysis only; not a complete comparison')
args = parser.parse_args()
run_root = Path(args.run_root).resolve()
evaluation_python = str(Path(args.python).absolute())
metadata = json.loads((run_root / 'run.json').read_text())
if metadata['status'] != 'completed' and not args.allow_partial:
    raise SystemExit('Only evaluate a completed generation run; no execution feedback enters prompting')
rows = json.loads((run_root / ('finals.json' if metadata['status'] == 'completed' else 'stages.json')).read_text())
finals, seen = [], set()
for row in rows:
    if row['test_file'] not in seen:
        finals.append(row)
        seen.add(row['test_file'])
results = []
for index, row in enumerate(finals):
    destination = run_root / 'evaluation' / f'{index:03d}_{row["arm"]}'
    destination.mkdir(parents=True, exist_ok=False)
    test_file = Path(row['test_file'])
    tree = ast.parse(test_file.read_text())
    environment = {
        'PATH': str(Path(evaluation_python).parent) + os.pathsep + os.defpath,
        'PYTHONPATH': row['source_root'],
        'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1',
        'LANG': 'C.UTF-8',
    }
    coverage = destination / 'coverage.json'
    junit = destination / 'junit.xml'
    command = [
        evaluation_python, '-m', 'pytest', str(test_file),
        '-p', 'pytest_cov', '-q', '--tb=short', '--cov=requests.sessions', '--cov-branch',
        '--cov-report=json:' + str(coverage), '--junitxml=' + str(junit),
        '--basetemp=' + str(destination / 'tmp'), '-o', 'cache_dir=' + str(destination / 'cache'),
    ]
    result = {key: row[key] for key in ['case_id', 'model', 'repetition', 'arm', 'round', 'test_file']}
    result['generation_run_status'] = metadata['status']
    result['command'] = command
    result['credentials_in_environment'] = False
    result['assert_statements'] = sum(isinstance(n, ast.Assert) for n in ast.walk(tree))
    try:
        completed = subprocess.run(command, env=environment, cwd=destination, capture_output=True,
                                   text=True, timeout=90)
        (destination / 'pytest.log').write_text(completed.stdout + completed.stderr)
        result['exit_code'] = completed.returncode
        if junit.exists():
            tests = list(ET.parse(junit).getroot().iter('testcase'))
            result.update(tests=len(tests), failed=sum(t.find('failure') is not None for t in tests),
                          errors=sum(t.find('error') is not None for t in tests),
                          skipped=sum(t.find('skipped') is not None for t in tests))
            result['passed'] = result['tests'] - result['failed'] - result['errors'] - result['skipped']
        if coverage.exists():
            data = json.loads(coverage.read_text())
            for file, details in data['files'].items():
                if file.endswith('requests/sessions.py'):
                    result['sessions_module_coverage'] = details['summary']
                    for name, function in details.get('functions', {}).items():
                        if name.endswith('Session.merge_environment_settings'):
                            result['target_function_coverage'] = function['summary']
    except subprocess.TimeoutExpired:
        result.update(exit_code=None, timeout_seconds=90)
    results.append(result)
(run_root / 'evaluation.json').write_text(json.dumps(results, indent=2) + '\n')
print(json.dumps(results, indent=2))
