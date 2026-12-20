# A helper mock that target-only mutation misses

Both handwritten suites call the real `calculate_total` and stub its external price lookup. The second suite also replaces the internal discount helper with an equivalent lambda.

| Suite | Passing tests | Target coverage | Target mutants detected | Helper mutants detected | Workflow score |
| --- | ---: | ---: | ---: | ---: | ---: |
| Real helper | 6/6 | 100% | 14/15 | 5/5 | 19/20 (95%) |
| Mocked helper | 6/6 | 100% | 14/15 | 0/5 | 14/20 (70%) |

The original metric cannot distinguish the suites. The workflow metric can: faults in the real helper remain invisible when a fixture replaces it. Detector 0.2 also reports the helper replacement as an `OM002` review candidate. That rule requests a behavioral review; it does not label every internal mock harmful.

`real.json` and `mocked.json` contain the evaluator results. `detector.json` records static findings. The `shop/` folder provides the handwritten source fixture. These are controlled diagnostics, not generated benchmark samples or independent human labels.

From the repository root, run the meaningful evaluator regressions with the evaluator environment:

```sh
python -m pytest chiahua/tests -k workflow_mutation -q
```

To inspect the fixture suites directly, use the installed pytest environment:

```sh
PYTHONPATH=ismayil/results/helper-regression python -m pytest \
  ismayil/results/helper-regression/real.py \
  ismayil/results/helper-regression/mocked.py -q
```
