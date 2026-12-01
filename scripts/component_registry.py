"""
component_registry.py — tracks local component name -> Boomi componentId, per flow, so
/migrate, /push, and /pull-component always resolve the correct component instead of
guessing create-vs-update or losing track of what's already been migrated across sessions.

Registry file: migration-output/<flow>/component-registry.json

{
  "OrderFlow_Process": {
    "component_id": "abc-123-guid",
    "local_file": "processes/OrderFlow_Process.xml",
    "component_type": "process",
    "depends_on": ["OrderFlow_Map1", "OrderFlow_Connection1"],
    "status": "pushed",       # new | pushed | changed | verify_failed
    "last_pushed": "2026-08-18T12:00:00+00:00",
    "last_verified": "2026-08-18T12:05:00+00:00"
  },
  ...
}

Status meanings:
  new           — generated locally by /migrate, never pushed
  pushed        — pushed successfully, componentId captured
  changed       — pushed before, but the local file has been regenerated/edited since
  verify_failed — pushed, but a later /migrate verification pull could not confirm it exists
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import boomi_common as common


def registry_path(flow_name: str) -> Path:
    return common.plan_dir(flow_name) / "component-registry.json"


def load_registry(flow_name: str) -> dict:
    path = registry_path(flow_name)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def save_registry(flow_name: str, registry: dict) -> None:
    path = registry_path(flow_name)
    path.write_text(json.dumps(registry, indent=2, sort_keys=True), encoding="utf-8")


def _file_hash(local_file: Path) -> str | None:
    if not local_file.exists():
        return None
    return hashlib.sha256(local_file.read_bytes()).hexdigest()[:16]


def get_component_id(flow_name: str, component_name: str) -> str | None:
    entry = load_registry(flow_name).get(component_name)
    return entry.get("component_id") if entry else None


def register_generated(
    flow_name: str,
    component_name: str,
    local_file: str,
    component_type: str = "process",
    depends_on: list[str] | None = None,
    metadata: dict | None = None,
) -> None:
    """Called by /migrate right after a component XML file is written locally. Marks it
    'new' unless it already has a componentId and the file content hasn't changed since the
    last push, in which case its 'pushed' status is preserved.

    component_type is one of boomi_common.COMPONENT_TYPE_SUBFOLDER's keys (process,
    connection, profile, map, property, crossreference, plan, test, doc) and determines
    which migration-output/<flow>/<subfolder>/ local_file is expected to live under.

    depends_on lists the *names* of other registered components this one references by
    componentId (e.g. a process depending on a map and a connection) — used by
    dependency_resolver.py to push components in a safe order and substitute real
    componentIds before a dependent component is itself pushed.

    metadata is merged into the entry and drives process validation, e.g.
    {"role": "main"|"common"|"listener", "is_listener": True, "integration": "MAIN_X"}."""
    registry = load_registry(flow_name)
    full_path = common.flow_output_dir(flow_name, ensure=False) / local_file
    new_hash = _file_hash(full_path)
    entry = registry.get(component_name)

    if entry and entry.get("component_id") and entry.get("content_hash") == new_hash:
        # Unchanged since last push — still refresh type/deps in case they were corrected.
        entry["component_type"] = component_type
        entry["depends_on"] = depends_on or entry.get("depends_on", [])
        entry.update(metadata or {})
        registry[component_name] = entry
        save_registry(flow_name, registry)
        return

    status = "changed" if (entry and entry.get("component_id")) else "new"
    registry[component_name] = {
        **(entry or {}),
        "local_file": local_file,
        "component_type": component_type,
        "depends_on": depends_on or [],
        "status": status,
        "content_hash": new_hash,
        **(metadata or {}),
    }
    save_registry(flow_name, registry)


def mark_pushed(flow_name: str, component_name: str, component_id: str) -> None:
    registry = load_registry(flow_name)
    entry = registry.get(component_name, {})
    entry.update(
        {
            "component_id": component_id,
            "status": "pushed",
            "last_pushed": datetime.now(timezone.utc).isoformat(),
        }
    )
    registry[component_name] = entry
    save_registry(flow_name, registry)


def mark_verified(flow_name: str, component_name: str, success: bool) -> None:
    registry = load_registry(flow_name)
    entry = registry.get(component_name)
    if not entry:
        return
    entry["last_verified"] = datetime.now(timezone.utc).isoformat()
    if not success:
        entry["status"] = "verify_failed"
    save_registry(flow_name, registry)


def pending_components(flow_name: str) -> list[str]:
    """Component names with status new/changed — i.e. not yet reflected in Boomi."""
    registry = load_registry(flow_name)
    return [name for name, entry in registry.items() if entry.get("status") in ("new", "changed")]


def new_only(flow_name: str) -> list[str]:
    registry = load_registry(flow_name)
    return [name for name, entry in registry.items() if entry.get("status") == "new"]


def changed_only(flow_name: str) -> list[str]:
    registry = load_registry(flow_name)
    return [name for name, entry in registry.items() if entry.get("status") == "changed"]


def all_components(flow_name: str) -> list[str]:
    return list(load_registry(flow_name).keys())


def get_dependencies(flow_name: str, component_name: str) -> list[str]:
    entry = load_registry(flow_name).get(component_name, {})
    return entry.get("depends_on", [])


def get_component_type(flow_name: str, component_name: str) -> str:
    entry = load_registry(flow_name).get(component_name, {})
    return entry.get("component_type", "process")


def summary_table(flow_name: str) -> str:
    registry = load_registry(flow_name)
    if not registry:
        return "(no components registered yet)"
    lines = ["Component | Type | Status | componentId | Depends On | Last Pushed", "---|---|---|---|---|---"]
    for name, entry in sorted(registry.items()):
        deps = ", ".join(entry.get("depends_on", [])) or "(none)"
        lines.append(
            f"{name} | {entry.get('component_type', '?')} | {entry.get('status', '?')} | "
            f"{entry.get('component_id', '(none)')} | {deps} | {entry.get('last_pushed', '(never)')}"
        )
    return "\n".join(lines)
