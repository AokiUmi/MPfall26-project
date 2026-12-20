"""Evaluate completed pipeline runs in offline, unprivileged Docker containers.

Run after generation, or while it is running with --wait. No cloud credentials or
network reach generated tests. Each case uses a fresh export and result directory.
"""

import argparse
import hashlib
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import time

from llm_pipeline.handoff import export_runs


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("study")
    p.add_argument("--out", required=True)
    p.add_argument("--image", default="mp-eval-study:workflow")
    p.add_argument(
        "--workers",
        type=int,
        default=1,
        help="simultaneous containers; use 1 on small disks",
    )
    p.add_argument(
        "--evaluation-workers",
        type=int,
        default=3,
        help="parallel suites inside each container",
    )
    p.add_argument("--cpus", type=float, default=2)
    p.add_argument("--memory", default="3g")
    p.add_argument("--wait", action="store_true")
    args = p.parse_args()
    if args.workers < 1 or args.evaluation_workers < 1 or args.cpus <= 0:
        p.error("workers and CPU limit must be positive")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("AWS_", "OPENAI_", "GH_", "GITHUB_", "DOCKER_"))
    }
    image_id = subprocess.check_output(
        [
            "docker",
            "--host=unix:///var/run/docker.sock",
            "image",
            "inspect",
            "--format",
            "{{.Id}}",
            args.image,
        ],
        env=env,
        text=True,
    ).strip()
    policy = {
        "image_id": image_id,
        "cpus": args.cpus,
        "memory": args.memory,
        "parallel_suites": args.evaluation_workers,
        "network": "none",
    }
    study = Path(args.study).resolve()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    config = json.loads((study / "study.json").read_text())
    manifest = json.loads(Path(config["manifest"]).read_text())
    expected = {c["id"] for c in manifest["cases"]}
    (out / "evaluation_plan.json").write_text(
        json.dumps(
            {
                "cases": sorted(expected),
                "repetitions": config["repetitions"],
                "model": config["model"],
                "expected_suites": len(expected) * config["repetitions"] * 3,
                "image": args.image,
                "execution_policy": policy,
                "case_definition_sha256": hashlib.sha256(
                    (
                        Path(__file__).resolve().parents[2]
                        / "chiahua/benchmark/cases.yaml"
                    ).read_bytes()
                ).hexdigest(),
            },
            indent=2,
        )
        + "\n"
    )
    done = set()
    errors = []
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("AWS_", "OPENAI_", "GH_", "GITHUB_", "DOCKER_"))
    }

    def evaluate_case(root):
        dest = out / root.name
        dest.mkdir(exist_ok=True)
        export = dest / "exported"
        if not export.exists():
            export_runs([root], export)
        results = dest / "results"
        results.mkdir(exist_ok=True)
        results.chmod(0o777)
        cmd = [
            "docker",
            "--host=unix:///var/run/docker.sock",
            "run",
            "--rm",
            "--network",
            "none",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--pids-limit",
            "256",
            "--memory",
            args.memory,
            "--cpus",
            str(args.cpus),
            "--env",
            "MP_EVAL_EXECUTION_POLICY=" + json.dumps(policy, sort_keys=True),
            "--read-only",
            "--tmpfs",
            "/tmp:rw,nosuid,size=1g",
            "-v",
            f"{export}:/tests:ro",
            "-v",
            f"{results}:/results",
            "-v",
            f"{Path(__file__).resolve().parents[2] / 'chiahua/mp_eval'}:/opt/chiahua/mp_eval:ro",
            "-v",
            f"{Path(__file__).resolve().parents[2] / 'chiahua/benchmark/cases.yaml'}:/opt/chiahua/benchmark/cases.yaml:ro",
            args.image,
            "python",
            "-m",
            "mp_eval.run_all",
            "--tests-dir",
            "/tests",
            "--out",
            "/results",
            "--test-timeout",
            "120",
            "--mutation-timeout",
            "900",
            "--workers",
            str(args.evaluation_workers),
        ]
        with (dest / "evaluation.log").open("w") as log:
            result = subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT)
        if result.returncode:
            return {
                "case_id": root.name,
                "exit_code": result.returncode,
                "log": str(dest / "evaluation.log"),
            }
        return None

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        active = {}
        while True:
            for root in sorted(study.iterdir()):
                meta = root / "run.json"
                if not meta.is_file() or root.name in done:
                    continue
                data = json.loads(meta.read_text())
                if (
                    data["status"] == "completed"
                    and (root / "finals.json").exists()
                    and (root / "stages.json").exists()
                ):
                    active[pool.submit(evaluate_case, root)] = root.name
                    done.add(root.name)
                elif not args.wait and data["status"] in ("failed", "budget_stopped"):
                    errors.append(
                        {"case_id": root.name, "generation_status": data["status"]}
                    )
                    done.add(root.name)
            finished = [f for f in active if f.done()]
            for f in finished:
                name = active.pop(f)
                try:
                    error = f.result()
                except Exception as exc:
                    error = {"case_id": name, "error": str(exc)}
                if error:
                    errors.append(error)
                print(name + (": error" if error else ": evaluated"), flush=True)
                (out / "status.json").write_text(
                    json.dumps(
                        {
                            "submitted": sorted(done),
                            "active": list(active.values()),
                            "errors": errors,
                        },
                        indent=2,
                    )
                    + "\n"
                )
            if not active and (not args.wait or done == expected):
                break
            time.sleep(5)
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())
