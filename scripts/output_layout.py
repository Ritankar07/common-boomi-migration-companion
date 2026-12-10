"""
output_layout.py — session/project naming and /migrate Step 0 (output folder creation).

migration-output/ contains only .gitkeep until a migration runs. Analysis and planning write
to .migration-staging/<plan-key>/MigrationPlan/ (plus .migration-staging/_inventory/).
/migrate Step 0 then creates, per interface:

  migration-output/<ProjectShort>_<Interface>/      e.g. OrderMgmt_CustomerOrder
      processes/ connections/ profiles/ maps/ properties/
      MigrationPlan/ TestCases/ Documentations/ logs/

  <Interface> = the MAIN_ process name without "MAIN_".
  <ProjectShort>_ is used only when the interface is part of a project. /source-connect and
  /repo-connect record it in session.json without asking: by default the source subfolder is
  the project and its suggested short name is the prefix. It is listed as consideration C01 in
  the plan, and MODIFY PLAN changes it with `set-prefix` (any time before Step 0). The
  staging key stays as analysed, so changing the prefix never orphans the analysis.
  Components shared by 2+ interfaces of the project (Common_ subprocesses, shared
  connections/profiles) go to migration-output/<ProjectShort>_Shared/.

Each Step-0 folder gets MigrationPlan/project.json: which project/plan it came from, which
interface it holds, and which folder(s) its shared dependencies live in.

Usage:
  python scripts/output_layout.py suggest-short --name "Order Management Services"
  python scripts/output_layout.py set-session --source-type webmethods --subfolder OrderPkg \
        --project-name "Order Management" --project-short OrderMgmt      # or --standalone
  python scripts/output_layout.py set-prefix --prefix OrderMgmt     # or --standalone (MODIFY PLAN, before Step 0)
  python scripts/output_layout.py show
  python scripts/output_layout.py plan-key --source-id OrderPkg
  python scripts/output_layout.py folder --main MAIN_CustomerOrder
  python scripts/output_layout.py step0 --plan-key OrderMgmt [--interface MAIN_CustomerOrder ...]
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

import boomi_common as common

SESSION_FILE = common.INVENTORY_DIR / "session.json"
NOISE = {"pkg", "package", "project", "proj", "app", "application", "integration", "integrations",
         "service", "services", "svc", "module", "repo", "repository", "the", "and", "of", "for", "api"}
PLAN_FILES = ["source-ir.json", "coverage.json", "readiness.json", "gap-report.md", "handlers.json",
              "considerations.json", "considerations.md"]


def _pascal(text: str) -> str:
    parts = re.findall(r"[A-Z]+(?=[A-Z][a-z]|\b|[0-9_\-\s])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+", text)
    return "".join(p[:1].upper() + p[1:] for p in parts)


def suggest_short(name: str) -> str:
    """A suggestion only — the architect confirms or edits it at /source-connect."""
    words = [w for w in re.findall(r"[A-Z]+(?=[A-Z][a-z]|\b|[0-9_\-\s])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+", name)]
    kept = [w for w in words if w.lower() not in NOISE] or words
    short = "".join(w[:1].upper() + w[1:] for w in kept)
    return short[:24] or "Project"


def load_session() -> dict:
    if not SESSION_FILE.exists():
        return {}
    return json.loads(SESSION_FILE.read_text(encoding="utf-8"))


def save_session(**kw) -> dict:
    common.INVENTORY_DIR.mkdir(parents=True, exist_ok=True)
    s = load_session()
    s.update({k: v for k, v in kw.items() if v is not None})
    SESSION_FILE.write_text(json.dumps(s, indent=2), encoding="utf-8")
    return s


def interface_name(main_name: str) -> str:
    return common.safe_name(re.sub(r"^(MAIN_|LISTENER_)", "", main_name))


def folder_prefix(session: dict | None = None) -> str:
    """The output-folder prefix: a MODIFY PLAN override (`folder_prefix`, "" = standalone), else
    the project short name when the source is part of a project, else none."""
    s = session if session is not None else load_session()
    if "folder_prefix" in s:
        return common.safe_name(s["folder_prefix"]) if s["folder_prefix"] else ""
    if s.get("part_of_project") and s.get("project_short"):
        return common.safe_name(s["project_short"])
    return ""


def folder_for(main_name: str, session: dict | None = None) -> str:
    iface = interface_name(main_name)
    pre = folder_prefix(session)
    return f"{pre}_{iface}" if pre else iface


def shared_folder(session: dict | None = None, plan_key: str = "") -> str:
    pre = folder_prefix(session)
    return f"{pre or common.safe_name(plan_key) or 'Project'}_Shared"


def plan_key(source_id: str, session: dict | None = None) -> str:
    """The staging key analysis/planning use: the project short name for multi-interface
    sources; the interface folder name for single-interface sources (e.g. one IIB flow)."""
    s = session if session is not None else load_session()
    if s.get("part_of_project") and s.get("project_short"):
        return common.safe_name(s["project_short"])
    return common.safe_name(source_id)


def step0(key: str, interfaces: list[str] | None = None) -> list[dict]:
    """Create the output folder(s) for the approved, buildable interfaces of plan `key`."""
    s = load_session()
    if not s.get("source_type"):
        raise RuntimeError("No session — run /source-connect or /repo-connect first.")
    staged = common.STAGING_DIR / common.safe_name(key) / "MigrationPlan"
    if not staged.is_dir():
        raise FileNotFoundError(f"{staged} not found — /analyze and /migration-plan must run first.")
    readiness = json.loads((staged / "readiness.json").read_text(encoding="utf-8")) if (staged / "readiness.json").exists() else {}
    comps = readiness.get("components", {})
    buildable = set(readiness.get("buildable", [])) | set(readiness.get("accepted_review", []))
    mains = interfaces or sorted(c for c in buildable if comps.get(c, {}).get("kind") == "integration")
    if not mains:
        raise RuntimeError("No buildable interfaces in readiness.json — nothing to create.")
    not_ok = [m for m in mains if m in comps and m not in buildable]
    if not_ok:
        raise RuntimeError(f"Not buildable (BLOCKED/unaccepted REVIEW): {', '.join(not_ok)}")

    commons = sorted({u for m in mains for u in comps.get(m, {}).get("uses", []) if u in buildable})
    import placeholder_process  # placeholder processes for a Common_ or several integrations live in the shared folder
    shared_ph = sorted(p for p, v in placeholder_process.placement(readiness).items()
                       if v["where"] == "shared" and (not v["components"] or set(v["components"]) & (set(mains) | set(commons))))
    created = []
    shared = shared_folder(s, key) if commons or shared_ph else None

    def make(folder: str, kind: str, members: list[str]):
        root = common.create_output_structure(folder)
        mp = root / "MigrationPlan"
        for f in PLAN_FILES:
            if (staged / f).exists():
                shutil.copy2(staged / f, mp / f)
        for bp in staged.glob("blueprint*.md"):
            if bp.name == "blueprint.md" or any(m in bp.name for m in members):
                shutil.copy2(bp, mp / bp.name)
        asis = staged.parent / "AsIs"          # /as-is-doc output, if it was run
        if asis.is_dir():
            picked = [f for f in asis.iterdir() if f.is_file() and (
                f.stem in ("as-is-overview", "as-is-landscape") or any(f.stem == f"as-is-{m}" for m in members))]
            if picked:
                (root / "Documentations" / "as-is").mkdir(parents=True, exist_ok=True)
                for f in picked:
                    shutil.copy2(f, root / "Documentations" / "as-is" / f.name)
        meta = {
            "project_name": s.get("project_name", ""), "project_short": s.get("project_short", ""),
            "part_of_project": bool(s.get("part_of_project")), "source_type": s.get("source_type"),
            "source_ref": s.get("subfolder") or s.get("repo_url", ""), "source_commit": s.get("repo_commit", ""),
            "plan_key": key, "folder": folder, "kind": kind, "members": members,
            "dependency_folders": [shared] if (shared and kind == "interface") else [],
        }
        (mp / "project.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        common.log_activity("output_step0", {"flow_name": folder, "kind": kind, "members": members, "plan_key": key})
        created.append({"folder": folder, "kind": kind, "members": members, "path": str(root)})

    if shared:
        make(shared, "shared", commons + shared_ph)
    listeners = set()
    if (staged / "source-ir.json").exists():
        cons = json.loads((staged / "source-ir.json").read_text(encoding="utf-8")).get("consolidation", {}) or {}
        listeners = {i["process"] for i in cons.get("integrations", []) if i.get("is_listener") or i.get("kind") == "api"}
    own_ph = {v["main"]: [] for v in placeholder_process.placement(readiness).values() if v["where"] == "interface"}
    for p, v in placeholder_process.placement(readiness).items():
        if v["where"] == "interface":
            own_ph[v["main"]].append(p)
    for m in mains:
        members = [m] + ([f"LISTENER_{interface_name(m)}"] if m in listeners else []) + sorted(own_ph.get(m, []))
        make(folder_for(m, s), "interface", members)
    return created


def project_meta(flow_name: str) -> dict:
    p = common.plan_dir(flow_name) / "project.json" if common.output_exists(flow_name) else None
    return json.loads(p.read_text(encoding="utf-8")) if p and p.exists() else {}


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("suggest-short").add_argument("--name", required=True)
    ss = sub.add_parser("set-session")
    ss.add_argument("--source-type", required=True, choices=sorted(common.SOURCE_DIRS))
    ss.add_argument("--subfolder")
    ss.add_argument("--repo-url"); ss.add_argument("--repo-commit"); ss.add_argument("--repo-branch")
    g = ss.add_mutually_exclusive_group(required=True)
    g.add_argument("--project-short", help="short project name (folder prefix); defaults to suggest-short of the subfolder")
    g.add_argument("--standalone", action="store_true", help="interface is not part of a project: no prefix")
    ss.add_argument("--project-name")
    sp = sub.add_parser("set-prefix")
    gp = sp.add_mutually_exclusive_group(required=True)
    gp.add_argument("--prefix", help="output-folder prefix (2-24 letters/digits)")
    gp.add_argument("--standalone", action="store_true", help="no prefix")
    sub.add_parser("show")
    sub.add_parser("plan-key").add_argument("--source-id", required=True)
    sub.add_parser("folder").add_argument("--main", required=True)
    s0 = sub.add_parser("step0"); s0.add_argument("--plan-key", required=True); s0.add_argument("--interface", action="append")
    a = ap.parse_args()

    if a.cmd == "suggest-short":
        print(suggest_short(a.name)); return 0
    if a.cmd == "set-session":
        if a.project_short and not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{1,23}", a.project_short):
            print("ERROR: --project-short must be 2–24 letters/digits, starting with a letter (e.g. OrderMgmt)", file=sys.stderr)
            return 1
        s = save_session(source_type=a.source_type, subfolder=a.subfolder, repo_url=a.repo_url,
                         repo_commit=a.repo_commit, repo_branch=a.repo_branch, project_name=a.project_name,
                         project_short=a.project_short if not a.standalone else "", part_of_project=not a.standalone)
        print(json.dumps(s, indent=2)); return 0
    if a.cmd == "set-prefix":
        if a.prefix and not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{1,23}", a.prefix):
            print("ERROR: --prefix must be 2-24 letters/digits, starting with a letter (e.g. OrderMgmt)", file=sys.stderr)
            return 1
        made = [d.name for d in common.MIGRATION_OUTPUT_DIR.iterdir() if d.is_dir()] if common.MIGRATION_OUTPUT_DIR.exists() else []
        if made:
            print(f"ERROR: Step 0 has already created {', '.join(made)} - the prefix can only change before /migrate.", file=sys.stderr)
            return 1
        s = save_session(folder_prefix="" if a.standalone else a.prefix)
        print(f"Output-folder prefix: {folder_prefix(s) or '(none - standalone)'}"); return 0
    if a.cmd == "show":
        print(json.dumps(load_session(), indent=2)); return 0
    if a.cmd == "plan-key":
        print(plan_key(a.source_id)); return 0
    if a.cmd == "folder":
        print(folder_for(a.main)); return 0
    try:
        for c in step0(a.plan_key, a.interface):
            print(f"Created migration-output/{c['folder']}/  ({c['kind']}: {', '.join(c['members'])})")
    except (RuntimeError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr); return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
