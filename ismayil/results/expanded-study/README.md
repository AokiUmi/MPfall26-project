# Expanded study

The corrected Kimi experiment is complete: 30 cases from three pinned repositories, three repetitions, one revision round, and 270 final suites. All 270 workflow mutation scores are available. The 360 scheduled responses have distinct provider request IDs; 89 were verified same-stage imports and 271 were new responses. The model used its documented default maximum reasoning with a 32,768-token output allowance.

| Arm | Entire suites passing | Mean usable workflow mutation score |
| --- | ---: | ---: |
| A — Zero-shot | 59/90 | 56.40% |
| B — Self-review | 59/90 | 57.17% |
| C — Guided repair | 58/90 | 55.75% |

A usable workflow score requires the entire nonempty suite to pass; otherwise it is zero. Raw scores from passing subsets remain available in the detailed analysis.

- **C−B:** −1.43 percentage points; 95% case-bootstrap interval **[−6.89, +3.90]**.
- **C−A:** −0.65 percentage points; interval **[−10.04, +8.33]**.

Both comparisons contain all 90 paired repetitions across 30 cases. Repetitions are averaged within cases, then within repositories, with equal repository weights. The intervals use 10,000 bootstrap draws (seed 2026) and describe selected cases, not Python projects generally. These results do not establish a reliable advantage for guided repair.

The detector identified internal-replacement candidates in only 2/90 shared initial suites. Candidates are not ground-truth harmful mocks, and detector misses remain possible. Independent human review is needed to assess that distinction. The [controlled helper-mocking example](../helper-regression/) demonstrates the metric's purpose separately: target scores remain identical while workflow scores fall from 95% to 70% when the helper is mocked. It is not a natural-model result for C.

## Verification and provenance

The [audit](audit.json) checks all 270 identities, test hashes, common policies, within-case mutation universes, and unchanged generation source. All 78 component regression tests passed. All responses ended normally; one initial suite had a syntax error, and all 270 finals were syntactically valid. The [protocol](../../study/PROTOCOL.md) records detector development, exact-request reuse, fresh mutation-worker inputs, and restored test order. Requested Docker limits and the observed shared Cloud limits are recorded separately.

See [aggregate data](summary.json), [provenance](provenance.json), [response identities](generation-identity-audit.json), [runtime observations](observed-runtime.json), and [test output](regression-tests.txt).

## Costs and pending reviews

Estimated new token charges for the corrected run are **$75.01**. Including retired development responses and the correction pilot, known charges for this expansion are **$96.20**. Earlier one-case pilots are separate, and three interrupted development requests have unknown billing. These are US Standard token estimates, not an AWS invoice; see [costs](costs.json).

Nikola and Ismayil still need to complete the [90-suite blinded review packets](../../study/review-packets/) independently and adjudicate disagreements after locking their sheets. No study precision, recall, or agreement is claimed. Per-suite analysis, raw generations, and the private mapping are retained outside Git during review. The aggregate release intentionally omits per-suite outcome rows and per-arm detector findings.
