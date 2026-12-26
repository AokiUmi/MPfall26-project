# Detecting and Reducing Over-Mocking in LLM-Generated Unit Tests

LLM-generated unit tests can pass without exercising the code they are supposed to check. For example, a test that mocks the function under test may only confirm the return value configured on the mock.

We investigate whether static feedback can help models avoid this problem. Our detector flags patches that replace the function under test and identifies internal mocks that need a closer look. We compare zero-shot generation, self-review, and detector-guided revision using the same source context and model-call budget. The goal is to improve test effectiveness, rather than simply reduce the number of mocks.

## Components

| Directory | Component | Documentation |
| --- | --- | --- |
| `adeline/` | AST-based mock detector and regression tests | [Detector README](adeline/README.md) |
| `chiahua/` | Pinned benchmark, coverage, and mutation evaluator | [Evaluation README](chiahua/README.md) |
| `ismayil/` | LLM generation, self-review, guided repair, and experiment artifacts | [Pipeline README](ismayil/README.md) |
| `nikola/` | Human annotations and detector evaluation | [Annotation README](nikola/README.md) |
| `docs/` | Integration notes, related work, and pilot results | [Integration handoff](docs/HANDOFF.md) |

## Experimental design

- **A — Zero-shot:** generate independent test candidates without revision feedback.
- **B — Self-review:** revise the previous test suite using model self-review.
- **C — Detector-guided repair:** revise the previous suite using static mock findings and explanations.

All three arms start with the same generated test suite. With `R` revision rounds, each arm has a budget of `1 + R` model calls. Sharing the initial generation reduces the actual number of API requests to `1 + 3R`. We use the candidate from the final scheduled round, without selecting it based on test results. Tests are run after generation and revision are complete.

The detector warns when a patch replaces the declared function under test (`OM001`). An internal mock is not necessarily harmful, so `OM002` asks for review rather than assigning a harmful-mock label. See the [detector documentation](adeline/README.md) for supported syntax and limitations.

## Quick start

Use Python 3.9 or newer and run the following commands from the repository root:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e ./adeline -e ./ismayil pytest==8.3.5

.venv/bin/python -m unittest discover -s adeline/tests -v
.venv/bin/python -m unittest discover -s ismayil/tests -v
```

Run the offline pipeline example without model credentials or API charges:

```sh
.venv/bin/mock-test-pipeline run ismayil/examples/demo.json \
  --offline-demo --models synthetic-demo --rounds 1 --out ../runs/demo
```

The offline example uses fixed responses to check that the components work together. Its outputs are marked as synthetic and are kept separate from the live model results.

## Run the detector

```sh
.venv/bin/mock-detector adeline/examples/test_shop.py \
  --source-root adeline/examples \
  --target shop.calculate_total \
  --boundary shop.fetch_price \
  --format json
```

For live generation, follow the [pipeline guide](ismayil/README.md). It explains how to configure a provider, prepare benchmark cases, set call and cost budgets, and evaluate the generated tests.

## Pilot results

We ran a pilot on a Requests workflow at a fixed Git revision, using Kimi K3.1 Pro — Highspeed on Amazon Bedrock with maximum reasoning enabled.

| Final suite | Tests passed | Target-method line / branch coverage |
| --- | ---: | ---: |
| A — Zero-shot | 22/22 | 100% / 100% |
| B — Self-review | 24/24 | 100% / 100% |
| C — Detector-guided repair | 25/25 | 100% / 100% |

We also checked guided repair with a deliberately over-mocked test. The repaired suite removed the target mock, passed all 13 tests against the real code, and caught an injected fault that the original test missed. All 78 detector, pipeline, and evaluator regression tests pass.

The pilot covers one benchmark case and shows that the pipeline works end to end. It does not establish that detector-guided repair is generally better than self-review, or measure detector accuracy. See the [pilot report](docs/KIMI_PILOT_RESULTS.md) and [saved test artifacts](ismayil/results/kimi-pilot/) for details.

## Expanded study

We completed 30 cases across Flask, Click, and Requests, with three repetitions per case and 270 final suites. The cases cover request dispatch, redirects, command execution, and preparation workflows. Their declared mutation scopes contain 99 distinct first-party functions; 13 cases include helpers in multiple files. The evaluator reports both target-only and workflow mutation scores, and a permanent adapter connects generation outputs to evaluation.

| Arm | Entire suites passing | Mean usable workflow mutation score |
| --- | ---: | ---: |
| A — Zero-shot | 59/90 | 56.40% |
| B — Self-review | 59/90 | 57.17% |
| C — Guided repair | 58/90 | 55.75% |

The usable score is zero when the submitted suite does not pass in full. Guided repair scored 1.43 percentage points below self-review, with a 95% case-bootstrap interval from −6.89 to +3.90 points. The experiment does not establish a reliable advantage for guided repair. The controlled helper-mocking example demonstrates why workflow mutation is needed; it is separate from these comparative results.

The [study report](ismayil/results/expanded-study/) includes the results, audit, costs, and provenance. The [protocol](ismayil/study/PROTOCOL.md) records the fixed analysis and infrastructure amendments.

See the [proposal](Proposal.md), [research notes](docs/RESEARCH.md), and [pipeline instructions](ismayil/README.md).

## Detector evaluation

**Results.** The detector matched 95 of 103 mock sites across 40 manually reviewed suites. All 103 were legitimate. In the controlled evaluation - synthetic dataset, `OM001` and `OM002` together flagged 29 of 30 harmful mocks and 1 of 30 legitimate mocks, for 96.7% precision and recall. Five uncertain cases were excluded from those metrics.

Set up the pinned source checkouts, then run both evaluations from the repository root. [Checkout instructions](nikola/README.md#run-the-detector-on-the-review-packets)

```sh
evaluation_dir="$(mktemp -d)"

PYTHONPATH=adeline python3 nikola/evaluate_review_packets.py nikola/review/Q0001-Q0040 \
  --findings-dir "$evaluation_dir/findings" --out "$evaluation_dir/review" &&
  python3 nikola/score.py "$evaluation_dir/review/scored_annotations.csv"

PYTHONPATH=adeline:nikola python3 nikola/synthetic_mocks/prepare_scores.py \
  --natural-controls 30 --out "$evaluation_dir/synthetic" &&
  python3 nikola/score.py "$evaluation_dir/synthetic/scored_annotations.csv" --detector-only
```

See the [saved review scoring CSV](nikola/review/Q0001-Q0040/results/scored_annotations.csv), [combined reviewer annotations](nikola/README.md#human-review-of-q0001q0040), and [synthetic test setup](nikola/README.md#evaluate-on-synthetic-harmful-mocks).

## Team responsibilities

| Member | Responsibility |
| --- | --- |
| Chiahua Chang | Benchmark selection, environment setup, and mutation testing |
| Adeline Li | AST detector and mock-target resolution |
| Ismayil Abdullazade | LLM generation, self-review, and guided-repair pipeline |
| Nikola Zadorozhny | Annotation guidelines, agreement, and analysis |
