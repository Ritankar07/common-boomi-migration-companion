"""
placeholder_registry.py — tracks every placeholder value used in place of a missing source
configuration value (requirement #7), so the migration report can list exactly what needs
attention without the migration having stopped to ask for it.

This applies to cross references, process properties, connection parameters,
environment-specific values, URLs, hosts, usernames, passwords, API keys, tokens, file
paths, queue/topic names, and any other environment-specific configuration the source
didn't provide an actual value for.

Placeholder naming convention (must be unmistakable, never confusable with a real value):
    <PLACEHOLDER_API_URL>
    <PLACEHOLDER_USERNAME>
    <PLACEHOLDER_PASSWORD>
    <PLACEHOLDER_API_KEY>
    <PLACEHOLDER_QUEUE_NAME>
    <PLACEHOLDER_CONNECTION_SECRET>
    ... (see PLACEHOLDER_KINDS below for the full set; add new kinds here, not ad hoc in
    generation code, so the validator and report always recognize every placeholder used)

Registry file: migration-output/<flow>/placeholders.json
[
  {"component": "CustomerAPI", "field": "url", "kind": "API_URL", "value": "<PLACEHOLDER_API_URL>", "reason": "..."},
  ...
]
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import boomi_common as common

PLACEHOLDER_KINDS = {
    "API_URL": "<PLACEHOLDER_API_URL>",
    "USERNAME": "<PLACEHOLDER_USERNAME>",
    "PASSWORD": "<PLACEHOLDER_PASSWORD>",
    "API_KEY": "<PLACEHOLDER_API_KEY>",
    "TOKEN": "<PLACEHOLDER_TOKEN>",
    "HOST": "<PLACEHOLDER_HOST>",
    "QUEUE_NAME": "<PLACEHOLDER_QUEUE_NAME>",
    "TOPIC_NAME": "<PLACEHOLDER_TOPIC_NAME>",
    "FILE_PATH": "<PLACEHOLDER_FILE_PATH>",
    "CROSS_REFERENCE_VALUE": "<PLACEHOLDER_CROSS_REFERENCE_VALUE>",
    "PROCESS_PROPERTY_VALUE": "<PLACEHOLDER_PROCESS_PROPERTY_VALUE>",
    "CONNECTION_SECRET": "<PLACEHOLDER_CONNECTION_SECRET>",
    "ENVIRONMENT_VALUE": "<PLACEHOLDER_ENVIRONMENT_VALUE>",
    # Connection-level values only. Unknown PROCESS LOGIC is never a placeholder value: it is a
    # BLOCKER reported by build_readiness.py and the integration is not built, unless the
    # gap is built as a placeholder process (automatic under C22, or MODIFY PLAN) (kind PLACEHOLDER_PROCESS).
    "CONNECTOR": "<PLACEHOLDER_CONNECTOR>",
    # A whole placeholder subprocess the architect requested in place of missing logic
    # (scripts/placeholder_process.py). Must be replaced before PROD.
    "PLACEHOLDER_PROCESS": "<PLACEHOLDER_PROCESS>",
    # No common handler in this project: a labelled Notify sits in the handler slot.
    "AUDIT_HANDLER": "<PLACEHOLDER_AUDIT_HANDLER>",
    "ERROR_HANDLER": "<PLACEHOLDER_ERROR_HANDLER>",
}


@dataclass
class PlaceholderEntry:
    component: str
    field: str
    kind: str
    value: str
    reason: str = ""


def _path(flow_name: str) -> Path:
    return common.plan_dir(flow_name) / "placeholders.json"


def load(flow_name: str) -> list[dict]:
    p = _path(flow_name)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return []


def _save(flow_name: str, entries: list[dict]) -> None:
    _path(flow_name).write_text(json.dumps(entries, indent=2), encoding="utf-8")


def placeholder_value(kind: str) -> str:
    """Look up the canonical placeholder literal for a kind. Raises KeyError for an unknown
    kind rather than inventing a new format ad hoc — add it to PLACEHOLDER_KINDS first."""
    return PLACEHOLDER_KINDS[kind]


def record(flow_name: str, component: str, field_name: str, kind: str, reason: str = "") -> str:
    """Record that `component`.`field_name` was set to a placeholder because the source
    didn't provide an actual value, and return the placeholder literal to use. This is the
    single call site generation code should use — never construct a placeholder string
    inline, so every one is tracked and shows up in the validation report."""
    value = placeholder_value(kind)
    entries = load(flow_name)
    entries.append(asdict(PlaceholderEntry(component=component, field=field_name, kind=kind, value=value, reason=reason)))
    _save(flow_name, entries)
    common.log_activity("placeholder_recorded", {"flow_name": flow_name, "component": component, "field": field_name, "kind": kind})
    return value


def all_for_component(flow_name: str, component: str) -> list[dict]:
    return [e for e in load(flow_name) if e["component"] == component]


def report_section(flow_name: str) -> str:
    """Render the 'Configuration requiring attention' section for the migration report,
    exactly matching the format from requirement #7."""
    entries = load(flow_name)
    if not entries:
        return ""
    lines = ["Configuration requiring attention:", ""]
    for e in entries:
        lines.append(f"{e['component']}.{e['field']}")
        lines.append(f"    Value: {e['value']}")
        if e.get("reason"):
            lines.append(f"    Reason: {e['reason']}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def warning_lines(flow_name: str) -> list[str]:
    """One-line-per-placeholder summaries for the validation report's Warnings list."""
    entries = load(flow_name)
    return [f"{e['component']} {e['field']} uses placeholder value." for e in entries]
