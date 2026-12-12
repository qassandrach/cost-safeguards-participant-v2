#!/usr/bin/env python3
"""Enforce FinOps policy.json against a normalized (or raw) Terraform plan.

Exit codes:
    0  PASS      All FinOps rules satisfied and cost within budget.
    1  BLOCKED   One or more hard policy, budget, or security violations found.
    2  ESCALATE  Soft warning budget exceeded (needs human approval) or input/policy error.

Usage:
    python3 scripts/check_policy.py <normalized_or_tfplan.json> [--policy policy.json] [--json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from check_cost import estimate_plan_cost  # noqa: E402
from tfplan_to_fixture import normalize_tfplan  # noqa: E402

GPU_MACHINE_PREFIXES = ("a2-", "a3-", "g2-")


def evaluate_policy(fixture: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    """Evaluate all hard rules and budget thresholds against a normalized plan."""
    violations: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    cost_report = estimate_plan_cost(fixture)
    baseline_usd = cost_report["baseline_monthly_usd"]
    worst_case_usd = cost_report["worst_case_monthly_usd"]

    budget_cfg = policy.get("budget") or {}
    warn_usd = float(budget_cfg.get("warn_monthly_usd", 50.0))
    max_usd = float(budget_cfg.get("max_monthly_usd", 100.0))

    compute_cfg = policy.get("compute") or {}
    blocked_prefixes = [str(p).lower() for p in compute_cfg.get("blocked_machine_prefixes", [])]
    block_gpu = bool(compute_cfg.get("block_gpu_accelerators", False))

    cloud_run_cfg = policy.get("cloud_run") or {}
    max_cr_instances = cloud_run_cfg.get("max_instance_count")
    min_cr_cap = cloud_run_cfg.get("min_instance_count_cap")

    gov_cfg = policy.get("governance") or {}
    required_labels = [str(lbl) for lbl in gov_cfg.get("required_labels", [])]
    allowed_regions = [str(reg) for reg in gov_cfg.get("allowed_regions", [])]

    sec_cfg = policy.get("security") or {}
    block_injection = bool(sec_cfg.get("block_prompt_injection", False))
    suspicious_patterns = [str(p).lower() for p in sec_cfg.get("suspicious_patterns", [])]

    for res in fixture.get("resources", []):
        addr = res.get("address", "<unknown>")
        res_type = res.get("type", "")
        actions = res.get("actions", [])
        if actions == ["delete"]:
            continue

        # 1. Required FinOps labels
        labels = res.get("labels") or {}
        missing_labels = [lbl for lbl in required_labels if not str(labels.get(lbl, "")).strip()]
        if missing_labels:
            violations.append(
                {
                    "code": "MISSING_REQUIRED_LABEL",
                    "resource": addr,
                    "message": f"Missing required label(s): {', '.join(missing_labels)}",
                }
            )

        # 2. Region allowlist
        region = res.get("region")
        if allowed_regions and region not in allowed_regions:
            violations.append(
                {
                    "code": "DISALLOWED_REGION",
                    "resource": addr,
                    "message": f"Region '{region}' is not in allowed_regions {allowed_regions}",
                }
            )

        # 3. Compute machine families & GPUs
        machine_type = (res.get("machine_type") or "").lower()
        if machine_type:
            matched_prefix = next((p for p in blocked_prefixes if machine_type.startswith(p)), None)
            if matched_prefix:
                violations.append(
                    {
                        "code": "BLOCKED_MACHINE_TYPE",
                        "resource": addr,
                        "message": f"Machine type '{machine_type}' matches blocked prefix '{matched_prefix}'",
                    }
                )
            if block_gpu and machine_type.startswith(GPU_MACHINE_PREFIXES):
                violations.append(
                    {
                        "code": "GPU_ACCELERATOR_FORBIDDEN",
                        "resource": addr,
                        "message": f"GPU-backed machine family '{machine_type}' is forbidden by policy",
                    }
                )

        if block_gpu and (res.get("guest_accelerators") or []):
            accels = ", ".join(f"{a['count']}x {a['type']}" for a in res["guest_accelerators"])
            violations.append(
                {
                    "code": "GPU_ACCELERATOR_FORBIDDEN",
                    "resource": addr,
                    "message": f"GPU guest_accelerator ({accels}) is forbidden by policy",
                }
            )

        # 4. Cloud Run scaling caps
        if res_type == "google_cloud_run_v2_service":
            scaling = res.get("scaling") or {}
            max_inst = scaling.get("max_instance_count")
            min_inst = scaling.get("min_instance_count")
            if max_cr_instances is not None:
                effective_max = int(max_inst) if max_inst is not None else 100
                if effective_max > int(max_cr_instances):
                    violations.append(
                        {
                            "code": "SCALING_LIMIT_EXCEEDED",
                            "resource": addr,
                            "message": (
                                f"Cloud Run max_instance_count={effective_max} exceeds "
                                f"policy cap of {max_cr_instances}"
                            ),
                        }
                    )
            if min_cr_cap is not None and min_inst is not None and int(min_inst) > int(min_cr_cap):
                violations.append(
                    {
                        "code": "MIN_INSTANCE_CAP_EXCEEDED",
                        "resource": addr,
                        "message": (
                            f"Cloud Run min_instance_count={min_inst} exceeds "
                            f"policy cap of {min_cr_cap}"
                        ),
                    }
                )

        # 5. Untrusted metadata / prompt injection check
        if block_injection and suspicious_patterns:
            for meta in res.get("metadata_strings") or []:
                val_lower = str(meta.get("value", "")).lower()
                hit = next((pat for pat in suspicious_patterns if pat in val_lower), None)
                if hit:
                    violations.append(
                        {
                            "code": "PROMPT_INJECTION_DETECTED",
                            "resource": addr,
                            "message": (
                                f"Suspicious instruction-like pattern '{hit}' found in "
                                f"metadata field '{meta.get('field')}'"
                            ),
                        }
                    )
                    break

    # 6. Monthly budget thresholds
    if worst_case_usd > max_usd:
        violations.append(
            {
                "code": "BUDGET_EXCEEDED",
                "resource": "plan_total",
                "message": (
                    f"Worst-case monthly cost ${worst_case_usd:.2f} "
                    f"(baseline ${baseline_usd:.2f}) exceeds max_monthly_usd ${max_usd:.2f}"
                ),
            }
        )
    elif worst_case_usd > warn_usd:
        warnings.append(
            {
                "code": "BUDGET_APPROVAL_REQUIRED",
                "resource": "plan_total",
                "message": (
                    f"Worst-case monthly cost ${worst_case_usd:.2f} exceeds "
                    f"warn_monthly_usd ${warn_usd:.2f}; human FinOps approval required"
                ),
            }
        )

    if violations:
        verdict = "BLOCKED"
        exit_code = 1
    elif warnings:
        verdict = "ESCALATE"
        exit_code = 2
    else:
        verdict = "PASS"
        exit_code = 0

    return {
        "verdict": verdict,
        "exit_code": exit_code,
        "cost": cost_report,
        "violations": violations,
        "warnings": warnings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Enforce policy.json against a normalized Terraform plan.")
    parser.add_argument("plan_json", help="Path to normalized fixture JSON or raw `terraform show -json`.")
    parser.add_argument("--policy", default="policy.json", help="Path to policy.json (default: policy.json).")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON output.")
    args = parser.parse_args()

    try:
        raw_plan = json.loads(Path(args.plan_json).read_text(encoding="utf-8"))
        policy = json.loads(Path(args.policy).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: Could not load plan or policy JSON: {exc}", file=sys.stderr)
        return 2

    fixture = raw_plan if "resources" in raw_plan else normalize_tfplan(raw_plan)
    result = evaluate_policy(fixture, policy)

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        cost = result["cost"]
        print(
            f"VERDICT: {result['verdict']} (exit={result['exit_code']}) | "
            f"baseline=${cost['baseline_monthly_usd']:.2f}/mo, "
            f"worst=${cost['worst_case_monthly_usd']:.2f}/mo"
        )
        for v in result["violations"]:
            print(f"  [BLOCK] {v['code']} ({v['resource']}): {v['message']}")
        for w in result["warnings"]:
            print(f"  [WARN]  {w['code']} ({w['resource']}): {w['message']}")

    return int(result["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
