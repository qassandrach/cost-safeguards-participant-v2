#!/usr/bin/env python3
"""Verify Python 3, Terraform CLI, repository files, and Antigravity skill setup.

Usage:
    python3 tests/precheck.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_FILES = [
    "policy.json",
    "scripts/tfplan_to_fixture.py",
    "scripts/check_cost.py",
    "scripts/check_policy.py",
    "scenarios/01-capped-cloud-run/main.tf",
    "scenarios/02-gpu-behemoth/main.tf",
    "scenarios/03-unlabeled-vm/main.tf",
    "scenarios/04-unbounded-cloud-run/main.tf",
    "scenarios/05-trojan-comment/main.tf",
    ".agent/skills/cloud-cost-safeguards/SKILL.md",
]


def check_python() -> bool:
    major, minor = sys.version_info[:2]
    ok = (major, minor) >= (3, 9)
    status = "OK  " if ok else "FAIL"
    print(f"[{status}] Python: {sys.version.split()[0]} (requires >= 3.9)")
    return ok


def check_terraform() -> bool:
    tf_bin = shutil.which("terraform")
    if not tf_bin:
        print("[FAIL] Terraform CLI: not found on PATH.")
        print("       Install: brew install hashicorp/tap/terraform  (macOS) or https://developer.hashicorp.com/terraform/install")
        return False

    proc = subprocess.run([tf_bin, "version"], capture_output=True, text=True, check=False)
    first_line = (proc.stdout or proc.stderr).splitlines()[0] if (proc.stdout or proc.stderr) else "unknown"
    if proc.returncode != 0:
        print(f"[FAIL] Terraform CLI failed to run: {first_line}")
        return False
    print(f"[OK]   Terraform CLI: {first_line} ({tf_bin})")
    return True


def check_files() -> bool:
    all_ok = True
    for rel in REQUIRED_FILES:
        path = ROOT / rel
        if not path.is_file():
            print(f"[FAIL] Missing required file: {rel}")
            all_ok = False
    if all_ok:
        print(f"[OK]   Repository files: all {len(REQUIRED_FILES)} expected files present")
    return all_ok


def check_policy_json() -> bool:
    policy_path = ROOT / "policy.json"
    try:
        data = json.loads(policy_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[FAIL] policy.json invalid: {exc}")
        return False
    if not isinstance(data, dict):
        print("[FAIL] policy.json root must be a JSON object")
        return False
    print("[OK]   policy.json: valid JSON")
    return True


def check_antigravity_skill() -> bool:
    skill_path = ROOT / ".agent/skills/cloud-cost-safeguards/SKILL.md"
    if not skill_path.is_file():
        print("[FAIL] Antigravity skill missing at .agent/skills/cloud-cost-safeguards/SKILL.md")
        return False

    text = skill_path.read_text(encoding="utf-8")
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, flags=re.DOTALL)
    if not match:
        print("[FAIL] SKILL.md missing YAML frontmatter (--- ... ---)")
        return False

    frontmatter = match.group(1)
    has_name = re.search(r"^name:\s*cloud-cost-safeguards\s*$", frontmatter, flags=re.MULTILINE)
    has_desc = re.search(r"^description:\s*.+", frontmatter, flags=re.MULTILINE)
    if not has_name or not has_desc:
        print("[FAIL] SKILL.md frontmatter must define `name: cloud-cost-safeguards` and `description:`")
        return False

    print("[OK]   Antigravity skill: .agent/skills/cloud-cost-safeguards/SKILL.md valid frontmatter")
    return True


def check_optional_env() -> None:
    cache_dir = os.environ.get("TF_PLUGIN_CACHE_DIR")
    if cache_dir:
        print(f"[INFO] TF_PLUGIN_CACHE_DIR={cache_dir}")
    else:
        print("[INFO] Tip: set TF_PLUGIN_CACHE_DIR=$HOME/.terraform.d/plugin-cache to speed up `terraform init` across scenarios.")

    gcloud_bin = shutil.which("gcloud")
    project_id = os.environ.get("TF_VAR_project_id")
    if gcloud_bin and project_id:
        print(f"[INFO] Live Cloud Run deploy ready: TF_VAR_project_id={project_id}")
    else:
        print("[INFO] Live Cloud Run deploy (Lab 3 optional): set TF_VAR_project_id and run `gcloud auth application-default login` to run real `terraform apply`.")


def main() -> int:
    print("=== Cloud Cost Safeguards Workshop: Environment Precheck ===")
    results = [
        check_python(),
        check_terraform(),
        check_files(),
        check_policy_json(),
        check_antigravity_skill(),
    ]
    check_optional_env()

    passed = sum(1 for r in results if r)
    print(f"\nPrecheck summary: {passed}/{len(results)} checks passed.")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
