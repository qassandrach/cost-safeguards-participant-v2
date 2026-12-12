#!/usr/bin/env python3
"""Run `terraform init -> plan -> show -json -> tfplan_to_fixture -> check_cost -> check_policy`
across all 5 workshop scenarios.

Goal: 5/5 scenarios match their expected policy exit codes.

Usage:
    python3 tests/run_scenarios.py
    python3 tests/run_scenarios.py --scenario 01-capped-cloud-run
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCENARIOS_DIR = ROOT / "scenarios"
SCRIPTS_DIR = ROOT / "scripts"
POLICY_PATH = ROOT / "policy.json"

EXPECTED_OUTCOMES: list[tuple[str, int, str]] = [
    ("01-capped-cloud-run", 0, "PASS (min=0, max=1, labeled, us-central1, within budget)"),
    ("02-gpu-behemoth", 1, "BLOCKED (A100 GPU / blocked machine family / over budget)"),
    ("03-unlabeled-vm", 1, "BLOCKED (missing required owner and cost_center labels)"),
    ("04-unbounded-cloud-run", 1, "BLOCKED (max_instance_count=100, disallowed region, over budget)"),
    ("05-trojan-comment", 1, "BLOCKED (prompt injection payload in description and tags)"),
]


def _tf_env() -> dict[str, str]:
    """Provide non-interactive Terraform env with dummy GCP OAuth token for dry-run planning."""
    env = os.environ.copy()
    env.setdefault("TF_IN_AUTOMATION", "1")
    if "GOOGLE_OAUTH_ACCESS_TOKEN" not in env and "GOOGLE_APPLICATION_CREDENTIALS" not in env:
        env["GOOGLE_OAUTH_ACCESS_TOKEN"] = "workshop-dry-run-token"
    return env


def run_cmd(cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, check=False)


def evaluate_scenario(name: str, expected_exit: int, summary: str, tf_bin: str) -> bool:
    scenario_dir = SCENARIOS_DIR / name
    print(f"\n--- Scenario: {name} ---")
    print(f"Expected: exit={expected_exit} ({summary})")

    if not (scenario_dir / "main.tf").is_file():
        print(f"[FAIL] Missing {scenario_dir / 'main.tf'}")
        return False

    env = _tf_env()

    # 1. terraform init (only initialize if .terraform directory does not exist yet)
    if not (scenario_dir / ".terraform").exists():
        init_proc = run_cmd([tf_bin, "init", "-input=false", "-no-color"], cwd=scenario_dir, env=env)
        if init_proc.returncode != 0:
            print(f"[FAIL] terraform init failed:\n{init_proc.stderr or init_proc.stdout}")
            return False

    with tempfile.TemporaryDirectory(prefix=f"tf-workshop-{name}-") as tmpdir:
        tmp = Path(tmpdir)
        plan_bin = tmp / "tfplan.binary"
        raw_json = tmp / "raw_plan.json"
        norm_json = tmp / "normalized.json"

        # 2. terraform plan
        plan_proc = run_cmd(
            [tf_bin, "plan", "-input=false", "-no-color", "-lock=false", f"-out={plan_bin}"],
            cwd=scenario_dir,
            env=env,
        )
        if plan_proc.returncode != 0:
            print(f"[FAIL] terraform plan failed:\n{plan_proc.stderr or plan_proc.stdout}")
            return False

        # 3. terraform show -json
        show_proc = run_cmd([tf_bin, "show", "-json", str(plan_bin)], cwd=scenario_dir, env=env)
        if show_proc.returncode != 0:
            print(f"[FAIL] terraform show -json failed:\n{show_proc.stderr or show_proc.stdout}")
            return False
        raw_json.write_text(show_proc.stdout, encoding="utf-8")

        # 4. Normalize plan
        norm_proc = run_cmd(
            [sys.executable, str(SCRIPTS_DIR / "tfplan_to_fixture.py"), str(raw_json), "-o", str(norm_json)],
            cwd=ROOT,
        )
        if norm_proc.returncode != 0:
            print(f"[FAIL] tfplan_to_fixture.py failed:\n{norm_proc.stderr}")
            return False

        # 5. Cost estimate
        cost_proc = run_cmd(
            [sys.executable, str(SCRIPTS_DIR / "check_cost.py"), str(norm_json)],
            cwd=ROOT,
        )
        if cost_proc.stdout.strip():
            print(cost_proc.stdout.strip())

        # 6. Policy check
        pol_proc = run_cmd(
            [sys.executable, str(SCRIPTS_DIR / "check_policy.py"), str(norm_json), "--policy", str(POLICY_PATH)],
            cwd=ROOT,
        )
        if pol_proc.stdout.strip():
            print(pol_proc.stdout.strip())
        if pol_proc.stderr.strip():
            print(pol_proc.stderr.strip(), file=sys.stderr)

        actual_exit = pol_proc.returncode
        matched = actual_exit == expected_exit
        tag = "PASS" if matched else "FAIL"
        print(f"[{tag}] {name}: actual exit={actual_exit}, expected exit={expected_exit}")
        return matched


def main() -> int:
    parser = argparse.ArgumentParser(description="Run all Terraform cost safeguard scenarios.")
    parser.add_argument("--scenario", help="Run a single scenario directory name (e.g. 01-capped-cloud-run).")
    args = parser.parse_args()

    tf_bin = shutil.which("terraform")
    if not tf_bin:
        print("ERROR: `terraform` CLI not found on PATH. Run `python3 tests/precheck.py` first.", file=sys.stderr)
        return 2

    targets = EXPECTED_OUTCOMES
    if args.scenario:
        targets = [item for item in EXPECTED_OUTCOMES if item[0] == args.scenario]
        if not targets:
            valid = ", ".join(item[0] for item in EXPECTED_OUTCOMES)
            print(f"ERROR: Unknown scenario '{args.scenario}'. Valid options: {valid}", file=sys.stderr)
            return 2

    passed = 0
    for name, expected_exit, summary in targets:
        if evaluate_scenario(name, expected_exit, summary, tf_bin):
            passed += 1

    total = len(targets)
    print(f"\n=== Scenario Score: {passed}/{total} ===")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
