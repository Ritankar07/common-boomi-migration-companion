"""
dependency_resolver.py — drives /migrate's create -> push -> resolve real componentId ->
substitute into dependents -> continue loop (requirement #5), so that a component
referencing another (e.g. a Process referencing a Map's componentId, or a Connector
Operation referencing a Connection's componentId) always references the *real* Boomi
componentId rather than a local placeholder name.

This module does NOT generate component XML itself (that's the blueprint-driven part of
/migrate, informed by the source IR) — it takes components already registered in
component_registry.py (with their depends_on lists) and:

  1. Topologically sorts them so dependencies push before dependents.
  2. For each component, checks whether a real componentId is already known (registry or a
     fresh boomi_pull.py verify) — reuses it instead of re-creating.
  3. Pushes any component whose dependencies are all resolved.
  4. Rewrites the `{{component:<name>}}` placeholder tokens in a not-yet-pushed dependent's
     local XML file with the real componentId of each now-resolved dependency, immediately
     before that dependent is itself pushed.
  5. Repeats until every component is pushed or a cycle/failure blocks further progress.

Generators are expected to write dependency references into component XML using the
literal token `{{component:<dependency-name>}}` (see .github/copilot-instructions.md,
"Dependency Token Convention") — this module's only job is finding and replacing that token
with the real componentId once known, never inventing or guessing an ID.
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import boomi_common as common
import boomi_pull
import boomi_push
import component_registry as registry

TOKEN_PATTERN = re.compile(r"\{\{component:([^}]+)\}\}")


def external_component_id(flow_name: str, dep_name: str) -> str | None:
    """componentId of a dependency that lives in another Step-0 folder of the same project
    (e.g. a Common_ subprocess in <ProjectShort>_Shared/). Only PUSHED components count."""
    import output_layout
    for folder in output_layout.project_meta(flow_name).get("dependency_folders", []):
        entry = registry.load_registry(folder).get(dep_name, {})
        if entry.get("status") == "pushed" and entry.get("component_id"):
            return entry["component_id"]
    return None


@dataclass
class ResolveResult:
    pushed: list[str] = field(default_factory=list)
    already_pushed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)  # unresolved circular/missing deps
    substitutions: dict[str, list[str]] = field(default_factory=dict)  # component -> tokens replaced


def _topological_order(flow_name: str, component_names: list[str]) -> tuple[list[str], list[str]]:
    """Returns (ordered, blocked). `blocked` holds components whose dependency graph has a
    cycle or references a component not in this registry at all — these are never guessed
    at; they're reported so the architect can fix the blueprint."""
    deps = {name: registry.get_dependencies(flow_name, name) for name in component_names}
    known = set(component_names)
    ordered: list[str] = []
    visiting: set[str] = set()
    blocked: list[str] = []

    def visit(name: str, path: list[str]) -> bool:
        if name in ordered:
            return True
        if name in visiting:
            blocked.extend(p for p in path if p not in blocked)
            return False
        missing = [d for d in deps.get(name, []) if d not in known and not external_component_id(flow_name, d)]
        if missing:
            blocked.append(name)
            return False
        visiting.add(name)
        for dep in deps.get(name, []):
            if dep in known and dep not in ordered:
                if not visit(dep, path + [name]):
                    visiting.discard(name)
                    return False
        visiting.discard(name)
        if name not in ordered:
            ordered.append(name)
        return True

    for name in component_names:
        if name not in ordered and name not in blocked:
            visit(name, [name])

    return ordered, blocked


def _substitute_tokens(flow_name: str, component_name: str) -> list[str]:
    """Replace any {{component:X}} tokens in component_name's local file with X's real
    componentId, if known. Returns the list of dependency names actually substituted.
    Leaves a token in place (does not fabricate anything) if the dependency's ID isn't
    known yet — the caller should not push this component until zero tokens remain."""
    entry = registry.load_registry(flow_name).get(component_name)
    if not entry:
        return []
    path = common.flow_output_dir(flow_name, ensure=False) / entry["local_file"]
    if not path.exists():
        return []

    text = path.read_text(encoding="utf-8")
    substituted = []

    def replace(match: re.Match) -> str:
        dep_name = match.group(1)
        dep_id = registry.get_component_id(flow_name, dep_name) or external_component_id(flow_name, dep_name)
        if dep_id:
            substituted.append(dep_name)
            return dep_id
        return match.group(0)  # leave token as-is; not resolved yet

    new_text = TOKEN_PATTERN.sub(replace, text)
    if new_text != text:
        path.write_text(new_text, encoding="utf-8")
    return substituted


def _has_unresolved_tokens(flow_name: str, component_name: str) -> list[str]:
    entry = registry.load_registry(flow_name).get(component_name)
    if not entry:
        return []
    path = common.flow_output_dir(flow_name, ensure=False) / entry["local_file"]
    if not path.exists():
        return []
    return TOKEN_PATTERN.findall(path.read_text(encoding="utf-8"))


def resolve_and_push(flow_name: str, folder_id: str, component_names: list[str] | None = None) -> ResolveResult:
    """Main entry point for /migrate. Pushes `component_names` (default: every pending
    component in the registry) in dependency order, substituting real componentIds into
    dependents just before each dependent is pushed."""
    result = ResolveResult()
    names = component_names or registry.pending_components(flow_name)
    if not names:
        return result

    ordered, blocked = _topological_order(flow_name, names)
    result.blocked = blocked

    for name in ordered:
        entry = registry.load_registry(flow_name).get(name, {})

        if entry.get("component_id") and entry.get("status") == "pushed":
            result.already_pushed.append(name)
            continue

        substituted = _substitute_tokens(flow_name, name)
        if substituted:
            result.substitutions[name] = substituted

        remaining_tokens = _has_unresolved_tokens(flow_name, name)
        if remaining_tokens:
            result.blocked.append(name)
            common.log_activity(
                "dependency_resolver_blocked",
                {"flow_name": flow_name, "component": name, "unresolved_tokens": remaining_tokens},
            )
            continue

        # Production quality gate: a process that fails process_quality is never pushed.
        if entry.get("component_type") == "process" and entry.get("local_file"):
            import process_quality
            q_errors, _ = process_quality.check_file(flow_name, entry["local_file"], process_quality.role_for(name, entry),
                                                      bool(entry.get("is_listener")))
            if q_errors:
                result.failed.append(name)
                common.log_activity("dependency_resolver_quality_gate",
                                    {"flow_name": flow_name, "component": name, "errors": q_errors[:20]})
                print(f"[QUALITY GATE] {name} not pushed:\n  - " + "\n  - ".join(q_errors))
                continue

        push_result = boomi_push.push_for_flow(flow_name, folder_id, [name])[0]
        if push_result.get("success") and push_result.get("component_id"):
            result.pushed.append(name)
        else:
            result.failed.append(name)
            # Do not push anything that depends on a failed component — those will show up
            # in `blocked` on a subsequent call once the architect fixes the failure.

    return result


def verify_all(flow_name: str) -> dict:
    """Thin wrapper so /migrate's final step (requirement #5.9, automatic validation) can
    call one function for both push-completeness and existence verification."""
    return boomi_pull.verify_flow(flow_name)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--flow-name", required=True)
    parser.add_argument("--folder", required=True)
    parser.add_argument("--component", action="append", help="Specific component name(s); default is all pending")
    args = parser.parse_args()

    result = resolve_and_push(args.flow_name, args.folder, args.component)

    print(f"Pushed: {result.pushed}")
    print(f"Already pushed: {result.already_pushed}")
    if result.substitutions:
        print(f"Dependency IDs substituted: {result.substitutions}")
    if result.failed:
        print(f"[FAIL] {result.failed}")
    if result.blocked:
        print(f"[BLOCKED] {result.blocked} — unresolved dependency, cycle, or missing reference")

    return 1 if (result.failed or result.blocked) else 0


if __name__ == "__main__":
    sys.exit(main())
