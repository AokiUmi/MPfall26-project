# Detecting and Reducing Over-Mocking in LLM-Generated Unit Tests

**Members:** Chiahua Chang (cchan156@jhu.edu), Ismayil Abdullazade (iabdull5@jh.edu), Nikola Zadorozhny (nzadoro1@jh.edu), Adeline Li (xli436@jhu.edu)

## 1. Motivation

In machine programming, generated unit tests serve as executable specifications that check whether code works as intended. However, LLMs often create tests that achieve high coverage by over-mocking internal functions. As a result, tests pass by simply asserting values set up by mocks rather than checking genuine program logic, allowing real bugs to slip through. Hora and Robbes [1] pointed out that coding agents rely on mocks much more than human developers do, raising concerns about test quality. 

Feedback can help models write stronger tests. For example, MuTAP [2] runs mutation testing to find surviving mutants and prompts the LLM to kill them. However, running mutation loops is computationally heavy and fails to explain *why* a test is weak. We address this problem by building a static, AST-based detector that flags internal mocks before tests are executed. Unlike [1], which only measures mock frequency, we identify harmful mocks that bypass application logic (such as patching the function under test or internal helpers) while allowing genuine boundary mocks (such as network or file I/O). Unlike [2], our tool provides targeted explanations through static analysis without running tests during feedback generation.

## 2. Expected Outcomes

- **Over-Mocking Detector:** A lightweight Python CLI that parses `unittest.mock` and `pytest-mock` ASTs. It resolves patch paths against imports, flags mocks on internal logic, and prints clear warnings.
- **Benchmark:** 12–15 isolated functions from 2–3 open-source Python repositories (such as BugsInPy [3] or `httpie`). We will pin environments to modern Python so we do not run into broken dependency issues.
- **Experimental Comparison:** Using an LLM (such as `gpt-4o`), we will compare three setups under the same attempt budget: **(A)** zero-shot tests, **(B)** tests revised through self-review, and **(C)** tests revised using our detector warnings.
- **Evaluation & Success Criteria:** Two team members will manually label 40–60 mock instances to measure agreement (Cohen's $\kappa$) and report detector precision and recall. Across all test suites, we will measure pass rates, branch coverage (`pytest-cov`), mutation scores (`mutmut`), and runtime. We expect detector-guided revision (C) to kill more mutants than self-review (B) without hurting valid pass rates.

## 3. Division of Work

| Member | Responsibility |
|---|---|
| Chiahua Chang | Benchmark selection, container setup, and mutation testing (`mutmut`). |
| Adeline Li | AST detector development, mock-target resolution, and warning rules. |
| Ismayil Abdullazade | LLM prompting pipeline for generation, self-review, and guided repair. |
| Nikola Zadorozhny | Annotation guidelines, manual mock labeling, Cohen's $\kappa$, and analysis. |

## References

1. A. Hora and R. Robbes. *Are Coding Agents Generating Over-Mocked Tests? An Empirical Study.* MSR 2026. arXiv:2602.00409.
2. A. M. Dakhel, A. Nikanjam, V. Majdinasab, F. Khomh, and M. C. Desmarais. *Effective Test Generation Using Pre-trained Large Language Models and Mutation Testing.* *IST*, 2024. arXiv:2308.16557.
3. R. Widyasari et al. *BugsInPy: A Database of Existing Bugs in Python Programs to Enable Controlled Testing and Debugging Studies.* ESEC/FSE 2020. https://doi.org/10.1145/3368089.3417943