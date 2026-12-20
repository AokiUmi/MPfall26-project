# LLM Test Generation and Guided Repair

This folder contains the prompting pipeline for the project. It generates pytest suites, revises them through self-review, and uses findings from the detector in `adeline/` to guide repairs. Requests, responses, generated tests, and detector reports are saved so that each attempt can be inspected and evaluated later.

Test execution happens after generation and revision. The model receives source code and review feedback, but no pytest failures, coverage results, or mutation results.

## Setup

Use Python 3.9 or newer. Run all commands below from the repository root.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e ./adeline -e ./ismayil pytest==8.3.5
```

For Amazon Bedrock Converse with IAM credentials, install the optional SDK:

```sh
.venv/bin/python -m pip install -e './ismayil[bedrock]'
```

Run the regression tests:

```sh
.venv/bin/python -m unittest discover -s adeline/tests -v
.venv/bin/python -m unittest discover -s ismayil/tests -v
```

## Offline example

```sh
.venv/bin/mock-test-pipeline validate ismayil/examples/demo.json
.venv/bin/mock-test-pipeline run ismayil/examples/demo.json \
  --offline-demo --models synthetic-demo --rounds 1 --out ../runs/demo
```

The offline example uses fixed responses to exercise all three paths without making API calls. These runs are marked `synthetic`, and the offline provider accepts only demo cases. Use it to check the setup before running a live model.

## Live Bedrock run

We tested the pipeline with **Kimi K3.1 Pro — Highspeed**, using the `us.moonshotai.kimi-k3.1` profile through Converse in `us-east-2`. The commands below keep the model's default maximum reasoning enabled. The output-token limit covers both reasoning and the test file.

Set `AWS_ACCESS_KEY_ID` and the matching `AWS_SECRET_ACCESS_KEY` in the environment. If you use temporary credentials, also set `AWS_SESSION_TOKEN`. The Converse provider signs requests with IAM/SigV4 and disables automatic SDK retries. It does not save credentials in the experiment files.

Clone the pilot repository at the version used in our tests:

```sh
git clone --depth 1 --branch v2.32.5 \
  https://github.com/psf/requests.git ../benchmarks/requests
```

The manifest expects a clean checkout at revision `b25c87d7cb8d6a18a37fa12442b5f883f9e41741`. Check the inputs and planned API calls before starting a live run:

```sh
.venv/bin/mock-test-pipeline validate ismayil/examples/requests-pilot.json
.venv/bin/mock-test-pipeline plan ismayil/examples/requests-pilot.json \
  --provider bedrock-converse --region us-east-2 \
  --models us.moonshotai.kimi-k3.1 --rounds 1 --max-output-tokens 32768
```

Start a live run in a new output directory:

```sh
.venv/bin/mock-test-pipeline run ismayil/examples/requests-pilot.json \
  --provider bedrock-converse --region us-east-2 \
  --models us.moonshotai.kimi-k3.1 --rounds 1 --max-output-tokens 32768 \
  --out ../runs/requests-kimi-comparison
```

Live requests are billed by the provider. You can add a dollar cap using the options below; otherwise the run is limited by its configured call and token budgets. Specify `--models` explicitly when running an experiment, since the Converse provider defaults to Nova 2 Lite.

Other providers are supported:

| Provider | API and authentication |
| --- | --- |
| `openai` | OpenAI Responses; `OPENAI_API_KEY` |
| `bedrock` | Bedrock OpenAI-compatible Responses; `AWS_BEARER_TOKEN_BEDROCK` and region |
| `bedrock-converse` | Bedrock Converse; IAM credentials and region |

Choose a model or inference-profile ID supported by the endpoint you are using. A model appearing in the catalog does not guarantee that the account can invoke it. See the [Bedrock integration notes](../docs/BEDROCK.md) for setup details.

## Optional cost guard

To set a dollar cap, add the following options to the live-run command. Use the current prices for your model and inference tier:

```text
--max-cost-usd 1
--input-price-per-million 4.4
--output-price-per-million 22
--cache-read-price-per-million 0.22
--cache-write-price-per-million 5.5
```

The example uses the Standard US Kimi prices from our pilot, in USD per million tokens. Cost estimates include automatic cache reads and writes. If an earlier development attempt has already incurred charges, use `--already-spent-usd` to count them against the new run's budget.

Before sending a request, the guard checks whether a conservative estimate fits within the remaining budget. It uses the input size, request overhead, and full output allowance, then updates the estimate from the returned usage. Truncated responses are counted too. A small cap may stop a run before all three arms finish. The guard estimates model-token charges; it is not an AWS billing limit, and charges for interrupted requests may need to be checked separately.

## Experimental arms

| Arm | Calls after the shared initial generation | Final candidate |
| --- | --- | --- |
| A — Zero-shot | Independent generations without previous tests or feedback | Last fixed-index generation |
| B — Self-review | Combined review/rewrite of B's previous test | Last B revision |
| C — Guided repair | Review/rewrite of C's previous test using detector feedback | Last C revision |

All three arms start with the same generated suite. With `--rounds R`, each arm has a budget of `1 + R` model calls. Because the initial generation is shared, the pipeline sends `1 + 3R` API requests per case, model, and repetition. Use `--repetitions` to repeat the experiment. Final candidates come from the last scheduled round, without using execution results to choose between them. The original one-shot suite is also saved under `initial/` and can be analyzed separately at its lower cost.

All arms receive the same source context, objective, testing instructions, and output allowance. Only C receives detector findings. By default, its feedback includes `warning` and `review` findings. Add `--include-unknown` to include unresolved findings, and keep that choice consistent across the study. Boundary findings are saved even though they are not sent as repair feedback.

`OM001` identifies a patch of the function under test. `OM002` and other review findings need to be checked against the source; they do not establish that a mock is harmful. Similarly, an empty report does not prove that a test is good. The pipeline keeps detector errors and invalid outputs, without silently retrying them or stopping early when warnings disappear. B combines self-review and rewriting in one call, so it is a self-review baseline rather than an exact reproduction of Self-Refine.

## Benchmark manifest

See [the pinned Requests case](examples/requests-pilot.json) and [synthetic example](examples/demo.json). Each case defines:

- A unique `id`, `kind` (`benchmark` or `demo`), and `scope` (`function`, `module`, or `integration`).
- `repository_root`, `source_root`, fully qualified `target`, and testing `objective`.
- `context_files`, optional `context_symbols` for explicit source excerpts, and optional approved `boundaries`.
- For benchmark cases: `repository_url`, a full 40-character `revision`, and an `environment` description.

`repository_root` is resolved relative to the manifest. Source and context paths are resolved relative to that checkout. Validation checks the Git revision, working tree, source paths, and context size. Missing inputs or oversized context produce an error instead of silently dropping source code. The benchmark environment must be set up separately.

Each case declares one target, as required by the detector, but its objective and source context can cover classes, helpers, and multiple modules. Keep the output directory outside the source checkout so that generated files do not affect source indexing.

## Artifacts and recovery

| Artifact | Contents |
| --- | --- |
| `run.json` | Configuration, provenance, source/pipeline hashes, budgets, and status |
| Per-stage files | Request, raw response, generated test, detector report, usage, and latency |
| `stages.json` | All logical attempts, including the shared initial generation |
| `finals.json` / `finals.csv` | Predeclared final candidates for evaluation |
| `annotation_template.csv` | Detected instances using Nikola's annotation schema |

The annotation export is a starting point. Reviewers still need to look for mocks the detector missed before recall can be measured. The shared initial file should also be counted as one output, not three independent observations.

The pipeline records transport failures, incomplete responses, refusals, and guardrail stops without automatically retrying them. For a run without a dollar cap, repeat the original command with `--resume` to reuse completed stages. Resume checks that the source, configuration, provider, pipeline code, and saved requests, tests, and detector reports have not changed.

Cost-guarded runs cannot be resumed automatically: an interrupted request may already have been billed, so its cost needs to be reconciled first.

## Evaluate the Requests pilot

The published pilot used Python 3.12.14. To reproduce the evaluation, create a separate Python 3.12 environment with the pinned dependencies:

```sh
python3 -m venv ../evaluation-venv
../evaluation-venv/bin/python -m pip install \
  -r ismayil/examples/requests-pilot-requirements.txt
python3 ismayil/tools/evaluate_requests_pilot.py ../runs/requests-kimi-comparison \
  --python ../evaluation-venv/bin/python
```

This helper evaluates the Requests pilot after generation has finished. It runs pytest in a minimal environment without model or AWS credentials and saves the test results, logs, and branch coverage. Coverage for the target method is reported separately from coverage for the whole module. Use `--allow-partial` only to inspect development outputs; those results are not a completed A/B/C comparison.

## Validation and results

In the live Kimi pilot, the final A, B, and C suites passed 22/22, 24/24, and 25/25 tests. In a separate controlled check, guided repair removed a target mock and produced a suite that passed all 13 tests on the real code and caught an injected fault. All 78 detector, pipeline, and evaluator regression tests pass. The [pilot report](../docs/KIMI_PILOT_RESULTS.md) explains the setup and results, and the [generated test files](results/kimi-pilot/) are available for inspection.

The expanded generation and evaluation run is complete: 30 pinned cases across Flask, Click, and Requests, three repetitions, 360 separate generation responses, and 270 evaluated finals. All 270 workflow mutation scores are available. Entire suites passed in 59/90 A runs, 59/90 B runs, and 58/90 C runs. On usable workflow mutation score, C−B was −1.43 percentage points (95% interval −6.89 to +3.90); C−A was −0.65 points (−10.04 to +8.33). These results do not establish a reliable advantage for guided repair.

The [study report](results/expanded-study/) contains the aggregate results, audit, cost estimates, and provenance. The [review packets](study/review-packets/) contain 90 blinded suites and separate blank sheets for Nikola and Ismayil. Real independent labels and adjudication are still required for detector precision, recall, and agreement.

## Run the expanded study

Install the evaluator alongside the pipeline, then set up its pinned checkouts. Use Python 3.13 for the supplied dependency locks. Run from the repository root:

```sh
python -m pip install -e ./adeline -e './ismayil[bedrock]' -e './chiahua[dev]'
python -m mp_eval.setup_repos
python -m llm_pipeline.handoff manifest --out ../runs/benchmark.json
python -m llm_pipeline.study ../runs/benchmark.json \
  --out ../runs/kimi-study --workers 3
```

This is a paid, finite run: 30 cases, three repetitions, one revision round, and 360 physical requests. It uses Kimi’s default maximum reasoning and a 32,768-token output allowance. It has no dollar cap. Configure IAM credentials as environment secrets and check your Bedrock allowance before starting. `progress.json` records token usage and estimated US Standard costs. Generated responses and transport failures are not retried automatically. After an infrastructure interruption, repeat the command with `--resume`; completed stages are verified and reused. Lower `--workers` if Bedrock throttles requests.

The permanent handoff exports only scheduled finals:

```sh
python -m llm_pipeline.handoff export ../runs/kimi-study/*/ \
  --out ../runs/exported
```

Each exported filename includes a stable model identifier, repetition, and arm. `mapping.json` preserves full metadata and content hashes. Partial runs and duplicate identities are rejected.

Build the evaluation image using [Chiahua’s instructions](../chiahua/README.md), then evaluate, analyze, and prepare independent review packets:

```sh
python ismayil/tools/evaluate_study.py ../runs/kimi-study \
  --image mp-eval --out ../runs/evaluation
python ismayil/tools/analyze_study.py ../runs/evaluation \
  --out ../runs/analysis
python ismayil/tools/prepare_annotations.py ../runs/kimi-study \
  --out ../runs/annotations
```

Evaluation runs in an offline, unprivileged container with cloud credentials excluded. The helper defaults to one container and three parallel suites. Set `--cpus`, `--memory`, and `--evaluation-workers` before starting. The corrected run requested three CPUs and 3 GiB memory; processes saw the shared Cloud limits of two CPUs and 8 GiB. The report records both. Requested limits and the image ID enter the evaluation fingerprint. It mounts the current evaluator read-only so the evaluator code hash appears in the report’s fingerprint. Use `--wait` to evaluate cases as generation completes, and rerun the command to reuse unchanged reports.

The analysis reports complete-suite validity, raw target and workflow scores, paired C−B/C−A differences, case-bootstrap intervals, ceiling rates, and missing results. Review packets contain source code, task descriptions, and randomly named test suites without model, arm, detector findings, or outcome scores. Keep `PRIVATE_mapping.json` separate from both reviewers. The blank sheets are preparation, not independent annotations. See the [study protocol](study/PROTOCOL.md).

Explicit Bedrock rate-limit rejections can be recovered with an audited, paced operator after the original study process has stopped:

```sh
python ismayil/tools/resume_throttled_study.py ../runs/kimi-study \
  --workers 3 --min-request-interval 20
```

The operator verifies the frozen generation code and manifest, reuses completed stages, logs every rescheduled throttle, and caps each call at eight rejected attempts. It does not retry a model response or an ambiguous provider failure. Scheduling changes do not change the model request or reasoning allowance.

To start human review while generation continues, add `--allow-partial` to the annotation command and use `--resume` on later updates. The packet identities and sampled repetitions are fixed from the manifest before considering outcomes. Existing human sheets are preserved. `reviewer_a_packet.zip` is for Nikola; `reviewer_b_packet.zip` is for Ismayil. Each contains the ready suites, source context, labeling guide and only that reviewer’s sheets. Never distribute the private plan or mapping.

The corrected detector recognizes pytest `monkeypatch` and follows package re-exports and module import bindings. This matters because a boundary such as `os.access` can be patched through a project module without becoming internal application logic. See the [detector guide](../adeline/README.md).

For a corrected run that preserves identical paid draws from a development run:

```sh
python -m llm_pipeline.study ../runs/benchmark.json \
  --out ../runs/corrected-study --workers 3 --request-interval 20 \
  --reuse-from ../runs/development-study
```

Reuse is restricted to the same scheduled stage and exact request. The runner recomputes detector findings and sends a new C request when feedback changes. It rejects ambiguous or edited source artifacts. Reports distinguish imported responses, new API attempts, incremental charges and equivalent generation cost. It never picks responses by test or mutation scores. The [protocol amendment](study/PROTOCOL.md#detector-correction-and-response-reuse) explains the development exposure and accounting.

Use `--prefix Q` when preparing corrected-study review packets so they cannot be confused with the earlier development packets. Preserve earlier human sheets; identical files can be matched by hash during reconciliation. The generation dependency versions are recorded in [generation-requirements-py3.12.txt](study/generation-requirements-py3.12.txt), separately from the evaluator’s Python 3.13 locks.

After you and Nikola complete both independent sheets and inventories, lock them and prepare adjudication:

```sh
python ismayil/tools/reconcile_annotations.py ../runs/annotations \
  --out ../runs/adjudication
```

The tool refuses incomplete inventories, preserves the two original labels and input hashes, and records instances found by only one reviewer. Those inventory disagreements remain available for final detector evaluation and are reported separately from label agreement. Resolve the remaining labels and detector matches in `adjudication.csv`, then run Nikola’s scorer as described in `NEXT_STEPS.md`. Empty templates cannot produce study scores.

Completed human sheets, per-suite outcomes, and the private arm mapping stay outside Git until both independent reviews are locked.
