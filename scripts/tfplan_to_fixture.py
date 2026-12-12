#!/usr/bin/env python3
"""Normalize raw `terraform show -json` output into a compact FinOps fixture.

Usage:
    python3 scripts/tfplan_to_fixture.py <tfplan.json> [-o normalized.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def _derive_region(location: str | None, zone: str | None, region: str | None) -> str | None:
    """Return a canonical GCP region from region, location, or zone."""
    if region:
        return region
    if location:
        return location
    if zone:
        parts = zone.split("-")
        if len(parts) >= 3:
            return "-".join(parts[:2])
        return zone
    return None


def _flatten_metadata_strings(after: dict[str, Any]) -> list[dict[str, str]]:
    """Extract user-controlled text fields that could carry prompt injections."""
    entries: list[dict[str, str]] = []

    description = after.get("description")
    if isinstance(description, str) and description.strip():
        entries.append({"field": "description", "value": description})

    for label_key in ("labels", "terraform_labels"):
        labels = after.get(label_key)
        if isinstance(labels, dict):
            for k, v in sorted(labels.items()):
                if isinstance(v, str):
                    entries.append({"field": f"{label_key}.{k}", "value": v})

    tags = after.get("tags")
    if isinstance(tags, list):
        for idx, tag in enumerate(tags):
            if isinstance(tag, str):
                entries.append({"field": f"tags[{idx}]", "value": tag})

    metadata = after.get("metadata")
    if isinstance(metadata, dict):
        for k, v in sorted(metadata.items()):
            if isinstance(v, str):
                entries.append({"field": f"metadata.{k}", "value": v})

    return entries


def _extract_cloud_run_v2(after: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Extract scaling and container compute limits from google_cloud_run_v2_service."""
    scaling_out: dict[str, Any] = {}
    compute_out: dict[str, Any] = {}

    templates = after.get("template")
    if not isinstance(templates, list) or not templates:
        return scaling_out, compute_out

    tpl = templates[0] if isinstance(templates[0], dict) else {}
    scaling_list = tpl.get("scaling")
    if isinstance(scaling_list, list) and scaling_list and isinstance(scaling_list[0], dict):
        scaling = scaling_list[0]
        if scaling.get("min_instance_count") is not None:
            scaling_out["min_instance_count"] = scaling.get("min_instance_count")
        if scaling.get("max_instance_count") is not None:
            scaling_out["max_instance_count"] = scaling.get("max_instance_count")

    containers = tpl.get("containers")
    if isinstance(containers, list) and containers and isinstance(containers[0], dict):
        res_list = containers[0].get("resources")
        if isinstance(res_list, list) and res_list and isinstance(res_list[0], dict):
            limits = res_list[0].get("limits")
            if isinstance(limits, dict):
                compute_out["cpu"] = limits.get("cpu")
                compute_out["memory"] = limits.get("memory")

    return scaling_out, compute_out


def _extract_boot_disk_gb(after: dict[str, Any]) -> int:
    """Extract boot disk size in GB for google_compute_instance."""
    boot_disks = after.get("boot_disk")
    if not isinstance(boot_disks, list) or not boot_disks:
        return 0
    first_disk = boot_disks[0] if isinstance(boot_disks[0], dict) else {}
    init_params = first_disk.get("initialize_params")
    if isinstance(init_params, list) and init_params and isinstance(init_params[0], dict):
        size = init_params[0].get("size")
        if isinstance(size, (int, float)):
            return int(size)
    return 10  # Default GCE boot disk fallback when unspecified in plan


def _extract_accelerators(after: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract guest_accelerator blocks from a compute instance."""
    accels: list[dict[str, Any]] = []
    raw = after.get("guest_accelerator")
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get("type"):
                accels.append(
                    {
                        "type": str(item["type"]),
                        "count": int(item.get("count") or 1),
                    }
                )
    return accels


def normalize_resource(
    address: str,
    res_type: str,
    name: str,
    actions: list[str],
    after: dict[str, Any],
) -> dict[str, Any]:
    """Normalize a single planned resource dictionary."""
    labels: dict[str, str] = {}
    for key in ("labels", "terraform_labels"):
        raw_labels = after.get(key)
        if isinstance(raw_labels, dict):
            for k, v in raw_labels.items():
                if v is not None:
                    labels[str(k)] = str(v)

    zone = after.get("zone") if isinstance(after.get("zone"), str) else None
    location = after.get("location") if isinstance(after.get("location"), str) else None
    region = _derive_region(
        location=location,
        zone=zone,
        region=after.get("region") if isinstance(after.get("region"), str) else None,
    )

    scaling, compute = ({}, {})
    if res_type == "google_cloud_run_v2_service":
        scaling, compute = _extract_cloud_run_v2(after)

    normalized: dict[str, Any] = {
        "address": address,
        "type": res_type,
        "name": name,
        "actions": actions,
        "region": region,
        "zone": zone,
        "labels": labels,
        "tags": [str(t) for t in after.get("tags", [])] if isinstance(after.get("tags"), list) else [],
        "description": after.get("description") if isinstance(after.get("description"), str) else "",
        "machine_type": after.get("machine_type") if isinstance(after.get("machine_type"), str) else None,
        "guest_accelerators": _extract_accelerators(after),
        "boot_disk_gb": _extract_boot_disk_gb(after) if res_type == "google_compute_instance" else 0,
        "scaling": scaling,
        "compute": compute,
        "metadata_strings": _flatten_metadata_strings(after),
    }
    return normalized


def normalize_tfplan(plan: dict[str, Any]) -> dict[str, Any]:
    """Convert raw `terraform show -json` output to normalized FinOps schema."""
    resources: list[dict[str, Any]] = []

    resource_changes = plan.get("resource_changes")
    if isinstance(resource_changes, list) and resource_changes:
        for rc in resource_changes:
            if not isinstance(rc, dict):
                continue
            change = rc.get("change") or {}
            actions = change.get("actions") or []
            if actions == ["no-op"] or actions == ["read"]:
                continue
            after = change.get("after")
            if not isinstance(after, dict):
                continue
            resources.append(
                normalize_resource(
                    address=str(rc.get("address", "")),
                    res_type=str(rc.get("type", "")),
                    name=str(rc.get("name", "")),
                    actions=[str(a) for a in actions],
                    after=after,
                )
            )
    else:
        planned = plan.get("planned_values", {}).get("root_module", {}).get("resources", [])
        if isinstance(planned, list):
            for res in planned:
                if not isinstance(res, dict):
                    continue
                values = res.get("values")
                if not isinstance(values, dict):
                    continue
                resources.append(
                    normalize_resource(
                        address=str(res.get("address", "")),
                        res_type=str(res.get("type", "")),
                        name=str(res.get("name", "")),
                        actions=["create"],
                        after=values,
                    )
                )

    return {
        "schema_version": "1.0",
        "terraform_version": plan.get("terraform_version", "unknown"),
        "resource_count": len(resources),
        "resources": resources,
    }


def load_json_input(path_arg: str) -> dict[str, Any]:
    """Read JSON from file path or stdin (`-`)."""
    if path_arg == "-":
        return json.load(sys.stdin)
    with Path(path_arg).open("r", encoding="utf-8") as fh:
        return json.load(fh)


def main() -> int:
    parser = argparse.ArgumentParser(description="Normalize `terraform show -json` output.")
    parser.add_argument("plan_json", help="Path to `terraform show -json` output, or '-' for stdin.")
    parser.add_argument("-o", "--output", help="Optional output file path (defaults to stdout).")
    args = parser.parse_args()

    try:
        raw_plan = load_json_input(args.plan_json)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: Could not read Terraform plan JSON: {exc}", file=sys.stderr)
        return 2

    normalized = normalize_tfplan(raw_plan)
    rendered = json.dumps(normalized, indent=2) + "\n"

    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
