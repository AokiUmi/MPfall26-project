# Integration notes

## Benchmark input

For each case, provide:

- Repository commit and Python environment.
- Source import root, such as `/path/repo/src`.
- Fully qualified function under test, such as `package.module.function`.
- Generated test file path.
- Optional boundary prefixes agreed during annotation.

The expanded benchmark now contains 30 pinned cases across Flask, Click and Requests. See `ismayil/study/PROTOCOL.md` for the fixed scopes and analysis plan.

## Pipeline call

After installing the detector from the repository root:

```bash
python3 -m pip install -e ./adeline
mock-detector /path/test_generated.py \
  --source-root /path/repo/src \
  --target package.module.function \
  --format json
```

Alternatively, run `python3 -m mock_detector` from `adeline/` without installing.

Use one target/test case per invocation. Add `--boundary package.client.fetch_remote` for an approved boundary. Multiple targets in one invocation apply to every inspected test.

JSON schema version is `1.0`. Top-level fields are `schema_version`, `files_scanned`, `findings`, and `errors`.

Each finding has:

- `file`, `line`, `column`, `test`: location and function/class context. Lines and columns start at 1; columns are UTF-8 byte offsets.
- `syntax`: patch, object, multiple, or dict.
- `target`, `resolved_target`: patch location and import-resolved target; may be null.
- `rule_id`, `status`, `severity`: classification.
- `message`, `suggestion`: feedback for revision.

Suggested initial feedback: send `warning` and `review` findings to the model, explaining that review candidates are uncertain. Preserve all findings in experiment logs. Agree in advance whether unknown findings are included in prompts. Exit code 2 means inspection failed, not that no mocks were found.

The detector does not run tests or manage LLM attempts. The pipeline should handle generation, revision budgets, execution, coverage, and mutation scores.

## Annotation and evaluation

Agree on harmful, legitimate, and uncertain labels before evaluation. OM001 is a direct target replacement; OM002 only identifies an internal target for review. Decide the binary prediction mapping in advance, or report OM001 and OM001 + OM002 separately.

Count `patch.multiple` attributes as separate instances. Independently enumerate mocks when measuring recall, including mocks the detector misses. Keep unknown cases visible and report resolution coverage. Compute Cohen's kappa from independent annotations before resolving disagreements.

## Continuing development

### LLM pipeline integration

The implementation now lives in `ismayil/`. See its README for setup, manifest schema, paired A/B/C budgets, OpenAI/Bedrock configuration, and resume behavior. It calls `analyze` directly and saves the same JSON envelope (`schema_version`, `files_scanned`, `findings`, `errors`). Generation/revision use static feedback only; tests are not executed inside the prompting loop.

`finals.csv` and `finals.json` give evaluation paths keyed by case/model/repetition/arm. Their evaluation status is explicitly `not_run`. `annotation_template.csv` follows Nikola's column schema but contains only detected instances; annotators must independently enumerate misses. The `initial/` test is shared by all arms, while budget-matched A uses fresh independent generations for subsequent calls. Do not count the shared file as three independent observations.

A synthetic multi-module smoke fixture and one pinned real Requests module/workflow pilot are included. These are not the full expanded benchmark. Follow `docs/RESEARCH.md` to select broader real cases and predeclare evaluation metrics and inclusion criteria.

The Requests case has now completed a live Kimi K3.1 Pro — Highspeed pilot with maximum reasoning: A/B/C suites passed 22/22, 24/24, and 25/25 tests. A separate controlled OM001 repair check restored real target execution and caught an injected fault. See `docs/KIMI_PILOT_RESULTS.md` and `ismayil/results/kimi-pilot/summary.json`. This is integration evidence, not the expanded study or a mutation-score comparison. The provider supports IAM Converse, optional new-run cost guards, cache accounting, and runs without a dollar cap after validation.

Detector changes belong in `adeline/`; other components can use their own top-level folders. Keep each component's dependencies and run instructions in that folder. Run `python3 -m unittest discover -s tests -v` from `adeline/` after detector changes.


## Permanent evaluator handoff

The pipeline exports its completed, non-synthetic finals directly through the adapter; manual directory conversion is unnecessary:

```bash
python -m llm_pipeline.handoff manifest --cases-file chiahua/benchmark/cases.yaml --out work/manifest.json
python -m llm_pipeline.handoff export work/study/case-model --out work/export
```

Use `python -m llm_pipeline.handoff --help` for the exact arguments supported by the installed version. Export metadata preserves case, model, repetition, arm and test hashes. Incomplete stages and duplicate identities are rejected.

`ismayil/tools/evaluate_study.py` watches completed cases, exports their finals and evaluates them in isolated containers. `ismayil/tools/analyze_study.py` reports full-suite validity, target-only and declared-workflow mutation, missing infrastructure outcomes, costs and paired uncertainty. The evaluator uses fresh test-module imports for mutation workers, including iterator and file inputs; its fingerprint includes source, tool versions and runtime limits. Generated tests never run in the credential-bearing prompting process.

For independent human review, use the corrected-study blinded Q packets, rather than the detector-populated pipeline annotation template. Both reviewers independently inventory replacements. `ismayil/tools/reconcile_annotations.py` validates and locks their original sheets before preparing adjudication. Agreement and detector accuracy remain pending until genuine independent labels and adjudication are supplied.
