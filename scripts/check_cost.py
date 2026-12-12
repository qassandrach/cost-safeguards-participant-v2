#!/usr/bin/env python3
"""Estimate monthly baseline and worst-case USD cost from a normalized plan.

Usage:
    python3 scripts/check_cost.py <normalized_or_tfplan.json> [--json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# Ensure sibling import works regardless of working directory
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from tfplan_to_fixture import normalize_tfplan  # noqa: E402

HOURS_PER_MONTH = 730.0

# Approximate GCP on-demand monthly costs (us-central1, 730 hrs/mo)
MACHINE_MONTHLY_USD: dict[str, float] = {
    "e2-micro": 6.11,
    "e2-small": 12.23,
    "e2-medium": 24.46,
    "e2-standard-2": 48.92,
    "e2-standard-4": 97.83,
    "e2-standard-8": 195.67,
    "e2-standard-16": 391.34,
    "n2-standard-2": 70.87,
    "n2-standard-4": 141.74,
    "n2-standard-8": 283.48,
    "n2-standard-16": 566.96,
    "n2-standard-32": 1133.92,
    "n1-standard-4": 138.70,
    "n1-standard-8": 277.40,
    "n1-standard-16": 554.80,
    "g2-standard-4": 610.00,
    "a2-highgpu-1g": 2681.24,
    "a2-highgpu-2g": 5362.48,
    "a2-highgpu-4g": 10724.96,
    "a2-ultragpu-1g": 3650.00,
}

GPU_MONTHLY_USD: dict[str, float] = {
    "nvidia-tesla-a100": 2140.00,
    "nvidia-a100-80gb": 2850.00,
    "nvidia-h100-80gb": 4100.00,
    "nvidia-l4": 510.00,
    "nvidia-tesla-t4": 255.00,
    "nvidia-tesla-v100": 1810.00,
}

BOOT_DISK_USD_PER_GB = 0.04
CLOUD_RUN_USD_PER_VCPU_MONTH = 52.56
CLOUD_RUN_USD_PER_GIB_MONTH = 5.78
CLOUD_RUN_SCALE_TO_ZERO_BASELINE = 2.00


def parse_cpu(raw_cpu: Any) -> float:
    """Parse Kubernetes/Cloud Run CPU quantities such as '1', '2', or '500m'."""
    if raw_cpu is None:
        return 1.0
    text = str(raw_cpu).strip()
    if text.endswith("m"):
        return float(text[:-1]) / 1000.0
    return float(text)


def parse_memory_gib(raw_mem: Any) -> float:
    """Parse Cloud Run memory quantities such as '512Mi', '2Gi', or '1024M'."""
    if raw_mem is None:
        return 0.5
    text = str(raw_mem).strip()
    units = [
        ("Gi", 1.0),
        ("G", 1.0 / 1.07374),
        ("Mi", 1.0 / 1024.0),
        ("M", 1.0 / 1073.74),
    ]
    for suffix, mult in units:
        if text.endswith(suffix):
            return float(text[: -len(suffix)]) * mult
    return float(text) / (1024.0 ** 3)


def _fallback_machine_cost(machine_type: str) -> float:
    """Estimate monthly cost if an exact machine SKU is not in MACHINE_MONTHLY_USD."""
    if machine_type.startswith("a2-") or machine_type.startswith("a3-"):
        return 2681.24
    if machine_type.startswith("g2-"):
        return 610.00
    parts = machine_type.split("-")
    vcpu = 2
    if parts and parts[-1].isdigit():
        vcpu = int(parts[-1])
    return round(vcpu * 35.0, 2)


def estimate_resource_cost(resource: dict[str, Any]) -> dict[str, Any]:
    """Estimate baseline and worst-case monthly USD for a single normalized resource."""
    res_type = resource.get("type", "")
    address = resource.get("address", "<unknown>")
    actions = resource.get("actions", [])

    if actions == ["delete"]:
        return {
            "address": address,
            "type": res_type,
            "baseline_monthly_usd": 0.0,
            "worst_case_monthly_usd": 0.0,
            "notes": "Resource scheduled for deletion",
        }

    if res_type == "google_compute_instance":
        machine_type = resource.get("machine_type") or "e2-medium"
        vm_cost = MACHINE_MONTHLY_USD.get(machine_type, _fallback_machine_cost(machine_type))
        disk_gb = int(resource.get("boot_disk_gb") or 10)
        disk_cost = round(disk_gb * BOOT_DISK_USD_PER_GB, 2)

        gpu_cost = 0.0
        gpu_notes: list[str] = []
        for accel in resource.get("guest_accelerators") or []:
            gtype = str(accel.get("type", "")).lower()
            count = int(accel.get("count") or 1)
            unit_price = GPU_MONTHLY_USD.get(gtype, 1000.0)
            gpu_cost += unit_price * count
            gpu_notes.append(f"{count}x {gtype}")

        total = round(vm_cost + disk_cost + gpu_cost, 2)
        detail = f"{machine_type} + {disk_gb}GB disk"
        if gpu_notes:
            detail += f" + {', '.join(gpu_notes)}"
        return {
            "address": address,
            "type": res_type,
            "baseline_monthly_usd": total,
            "worst_case_monthly_usd": total,
            "notes": detail,
        }

    if res_type == "google_cloud_run_v2_service":
        scaling = resource.get("scaling") or {}
        compute = resource.get("compute") or {}
        min_inst = int(scaling.get("min_instance_count") or 0)
        raw_max = scaling.get("max_instance_count")
        max_inst = int(raw_max) if raw_max is not None else 100  # Cloud Run default cap

        vcpu = parse_cpu(compute.get("cpu"))
        mem_gib = parse_memory_gib(compute.get("memory"))
        per_instance_month = (vcpu * CLOUD_RUN_USD_PER_VCPU_MONTH) + (mem_gib * CLOUD_RUN_USD_PER_GIB_MONTH)

        baseline = (
            round(min_inst * per_instance_month, 2)
            if min_inst > 0
            else CLOUD_RUN_SCALE_TO_ZERO_BASELINE
        )
        worst_case = round(max(1, max_inst) * per_instance_month, 2)
        return {
            "address": address,
            "type": res_type,
            "baseline_monthly_usd": baseline,
            "worst_case_monthly_usd": worst_case,
            "notes": f"min={min_inst}, max={max_inst}, cpu={vcpu}, mem={mem_gib:.2f}GiB",
        }

    return {
        "address": address,
        "type": res_type,
        "baseline_monthly_usd": 10.0,
        "worst_case_monthly_usd": 10.0,
        "notes": "Fallback flat estimate for unpriced resource type",
    }


def estimate_plan_cost(plan_or_fixture: dict[str, Any]) -> dict[str, Any]:
    """Estimate total baseline and worst-case monthly cost for a normalized or raw plan."""
    if "resources" not in plan_or_fixture:
        fixture = normalize_tfplan(plan_or_fixture)
    else:
        fixture = plan_or_fixture

    items = [estimate_resource_cost(r) for r in fixture.get("resources", [])]
    baseline_total = round(sum(item["baseline_monthly_usd"] for item in items), 2)
    worst_total = round(sum(item["worst_case_monthly_usd"] for item in items), 2)

    return {
        "resource_count": len(items),
        "baseline_monthly_usd": baseline_total,
        "worst_case_monthly_usd": worst_total,
        "items": items,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Estimate monthly USD cost from normalized Terraform plan.")
    parser.add_argument("plan_json", help="Path to normalized fixture JSON or raw `terraform show -json`.")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON output.")
    args = parser.parse_args()

    try:
        data = json.loads(Path(args.plan_json).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: Could not read plan JSON: {exc}", file=sys.stderr)
        return 2

    report = estimate_plan_cost(data)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"Cost Estimate: baseline=${report['baseline_monthly_usd']:.2f}/mo, "
            f"worst_case=${report['worst_case_monthly_usd']:.2f}/mo "
            f"({report['resource_count']} resource(s))"
        )
        for item in report["items"]:
            print(
                f"  - {item['address']} ({item['type']}): "
                f"baseline=${item['baseline_monthly_usd']:.2f}/mo, "
                f"worst=${item['worst_case_monthly_usd']:.2f}/mo [{item['notes']}]"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
