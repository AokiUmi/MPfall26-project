# Expanded study results

Evaluated 270 final suites; expected 270; missing 0. Detailed infrastructure and test outcomes are retained outside Git in the full analysis.json while independent review is pending.

| Arm | Suites | Entire suite passes | Raw workflow score = 1 | Missing primary score |
| --- | ---: | ---: | ---: | ---: |
| A | 90 | 59 | 8 | 0 |
| B | 90 | 59 | 14 | 0 |
| C | 90 | 58 | 13 | 0 |

Paired differences use usable workflow mutation score, averaged within case and repository with equal repository weights.

- us.moonshotai.kimi-k3.1:C-A: -0.0065; 95% case-bootstrap interval [-0.1004, 0.0833]; 90 pairs across 30 cases and 3 repositories.

- us.moonshotai.kimi-k3.1:C-B: -0.0143; 95% case-bootstrap interval [-0.0689, 0.0390]; 90 pairs across 30 cases and 3 repositories.

Initial detector feedback was available for 90 paired units; 13 had a warning or review; 2 concerned target/internal replacement candidates. Empty or state-only feedback is not by itself evidence of harmful callable-mock repair.

Mutant timeouts count as detected. Other statuses remain in the denominator without counting as detected; counts are retained in the detailed CSV and JSON; aggregate counts are in summary.json. These repeated mutant observations are not independent benchmark cases.

A positive estimate alone does not establish a reliable improvement. Read the interval, missing results, pass rates, ceiling rate and selected-repository limitations together. Independent human annotations are still required for precision, recall and agreement.
