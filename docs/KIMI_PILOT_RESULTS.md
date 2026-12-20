# Kimi pipeline validation

The generation, combined self-review/rewrite, and static detector-guided repair pipeline completed a live integration pilot using **Kimi K3.1 Pro — Highspeed**, profile `us.moonshotai.kimi-k3.1`, in `us-east-2`. IAM/SigV4 authentication worked. The model's documented **maximum reasoning default was retained throughout**.

This validates the implementation on one real repository workflow. It is not the expanded benchmark or evidence that detector-guided repair generally outperforms self-review.

## Configuration and reproducibility

- Pipeline implementation commit: `6643827`; prompt version `1.1`. The saved experiment's pipeline source hashes match this implementation.
- Repository: `psf/requests`, revision `b25c87d7cb8d6a18a37fa12442b5f883f9e41741` (v2.32.5).
- Target: `requests.sessions.Session.merge_environment_settings`.
- Context: session defaults, merge logic, and relevant proxy/environment helpers from two source modules, selected explicitly using `context_symbols`. Full source-file hashes remain recorded.
- Objective: explicit/environment/session proxy precedence, environment bypass, CA-bundle precedence, stream/verify/cert defaults, and real helper interactions.
- One case, one repetition, one revision round; one shared initial generation and three subsequent calls. Two logical calls per arm, four physical calls total.
- Full comparison output allowance: 32,768 tokens per call, including reasoning. No dollar cap for this run, as authorized after capped validation. The run is finite and completed; no background model job remains.
- Evaluation: Python 3.12.14 with `ismayil/examples/requests-pilot-requirements.txt`; minimal subprocess environment without AWS/model credentials. Evaluation occurred after all generation calls, without sending execution/coverage results to the model.

See [the pipeline runbook](../ismayil/README.md) for generation and evaluation commands. The manifest is `ismayil/examples/requests-pilot.json`. Model outputs and a machine-readable result summary are saved under `ismayil/results/kimi-pilot/`; the artifact filenames deliberately avoid automatic test discovery.

## Complete A/B/C comparison

| Final candidate | Passed | Failed / skipped | Target lines | Target branches |
| --- | ---: | ---: | ---: | ---: |
| A: independent zero-shot candidate | 22/22 | 0 / 0 | 12/12 | 6/6 |
| B: self-reviewed revision | 24/24 | 0 / 0 | 12/12 | 6/6 |
| C: detector-guided revision | 25/25 | 0 / 0 | 12/12 | 6/6 |

These counts are parameterized test instances across three suites on the **same case**, not distinct benchmark cases. Coverage is for the declared target method; it is not whole-repository coverage. Whole-module coverage is separately retained in the JSON summary.

The detector returned no recognized patch instances for the shared initial suite or subsequent A/B/C outputs. C therefore exercised the empty-findings feedback path. This comparison cannot establish a benefit from repairing harmful mocks or measure detector precision/recall. More tests or fewer warnings alone are not evidence of stronger bug detection.

## Controlled guided-repair check

To validate the nonempty feedback path, a separate hand-written seed test deliberately patched the target method and asserted a value supplied by that mock. This seed is not a zero-shot model output and is not pooled with A/B/C results.

- Before repair: one `OM001` direct-target replacement finding.
- Kimi received the seed, source context, and detector warning; no execution feedback.
- After repair: zero `OM001` findings and no parse errors.
- Repaired suite: **13/13 tests pass** against the real source.
- A local copy of the source was then changed so the target raises an exception. The seed test still passed, while **9 repaired tests failed**, showing that repair restored execution of the real target.

This is one controlled fault-injection sanity check, not a mutation score. The pinned benchmark checkout was not modified. The before/after test artifacts are `repair_before.py` and `repair_after.py`.

## Development, costs, and safeguards

The first 4,096-token attempt used the model's default maximum reasoning and truncated. It was retained as a failed development attempt. Raising the allowance and reducing irrelevant source context allowed complete suites without reducing reasoning effort. The capped development run produced two suites, both passing 20/20 tests, then stopped locally before another request could exceed its conservative remaining reservation.

| Activity | Estimated USD |
| --- | ---: |
| Connectivity and capped development, including the truncated response | $0.6612 |
| Complete four-call A/B/C comparison | $1.0759 |
| Controlled guided-repair check | $0.2958 |
| **Total Kimi estimate** | **$2.0329** |

Estimates use the supplied Standard US rates per million tokens: $4.40 uncached input, $22 output, $0.22 cache reads, and $5.50 cache writes. Automatic cache charges are included. These are usage-based estimates, not an AWS invoice; taxes and unrelated AWS activity are excluded.

Pilot-driven improvements include cache-aware accounting for successful and truncated responses, charging prior development spend against a new budget, distinguishing a local budget stop from an actual physical request, explicit source-context selection, environment isolation in prompts/evaluation, and preservation of incomplete provider outputs. All **32 detector/pipeline regression tests pass**. Paid requests are not automatically retried.

## Remaining study work

The pipeline is ready for benchmark integration. The full empirical study still needs the team-owned expanded manifest: roughly 30–60 preselected module/workflow cases from at least three repositories is the research recommendation, not an implemented or instructor-mandated count. TestGenEval Lite is one concrete source. It also needs pinned environments for those cases, repeated/model comparisons, mutation evaluation, independent mock annotation, agreement, and statistical analysis.

The single live case and controlled repair check establish functional readiness; they do not establish model parity with GPT-5.4, detector accuracy, or general improvement in generated-test quality.
