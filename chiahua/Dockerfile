# Evaluation image: Python 3.13, flask and click checked out at their pinned commits,
# one virtualenv per repo, and the evaluator. Build once; running needs no network.
#
#   docker build -t mp-eval .
#   docker run --rm --network none -v "$PWD/generated:/tests:ro" -v "$PWD/results:/results" mp-eval
#
# Python 3.13 matches benchmark/locks/*-py3.13.txt, so every dependency is pinned.
FROM python:3.13-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# Generated tests are untrusted code: run them as an ordinary user, not root.
# (As root, os.access() says every file is readable and writable.)
RUN useradd --create-home --uid 1000 eval \
    && mkdir -p /opt/chiahua /tests /results \
    && chown eval:eval /opt/chiahua /tests /results
USER eval
WORKDIR /opt/chiahua
ENV PATH=/opt/chiahua/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# 1. The evaluator.
COPY --chown=eval:eval pyproject.toml requirements-tools.txt ./
COPY --chown=eval:eval mp_eval mp_eval
RUN python -m venv .venv && pip install --quiet -e ".[dev]"

# 2. The benchmark repos and their virtualenvs (needs network, at build time only).
COPY --chown=eval:eval benchmark/cases.yaml benchmark/cases.yaml
COPY --chown=eval:eval benchmark/locks benchmark/locks
RUN python -m mp_eval.setup_repos

# 3. The evaluator's own tests, so the image can check itself:
#    docker run --rm mp-eval python -m pytest tests -q
COPY --chown=eval:eval tests tests
COPY --chown=eval:eval README.md README.md

# Default: score every test file in /tests, write reports to /results.
CMD ["python", "-m", "mp_eval.run_all", "--tests-dir", "/tests", "--out", "/results"]
