"""
sync_references.py — refresh references/ from the official Boomi Companion repositories.

Sources (each can be a downloaded .zip, an extracted folder, or fetched from GitHub):
  bc-integration  OfficialBoomi/bc-integration   skills/boomi-integration/references/  -> references/
  bc-apim         OfficialBoomi/bc-apim          skills/<skill>/references/          -> references/apim/<area>/

Only the reference material is copied (Markdown + the licence). The upstream bash scripts
(*.sh) are not copied: this workspace's own Python scripts do that work on every OS.
Files this workspace owns are never touched: references/README.md, references/migration-mapping/.

Usage:
  python scripts/sync_references.py --bc-integration path\\to\\bc-integration-main.zip --bc-apim path\\to\\bc-apim-main.zip
  python scripts/sync_references.py --download                 # both, from GitHub (main branch)
  python scripts/sync_references.py --download --dry-run       # show what would change
  python scripts/sync_references.py ... --json

Writes references/.last-sync (date, repositories, skill versions) and prints added / changed /
removed files. Exit 1 if a source can't be read.
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import datetime
import io
import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REF = ROOT / "references"

REPOS = {
    "bc-integration": "OfficialBoomi/bc-integration",
    "bc-apim": "OfficialBoomi/bc-apim",
}
# Upstream reference folders that this workspace mirrors 1:1 (deletions included).
INTEGRATION_MANAGED = ["BOOMI_THINKING.md", "components", "guides", "platform_entities", "steps"]
APIM_AREAS = {  # upstream skill folder -> references/apim/<area>
    "boomi-api-gateway": "api-gateway",
    "boomi-api-control-plane": "api-control-plane",
    "boomi-cloud-api-management": "cloud-api-management",
}


def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    root = dest.resolve()
    for m in zf.infolist():
        target = (dest / m.filename).resolve()
        if root not in target.parents and target != root:
            raise ValueError(f"unsafe path in archive: {m.filename}")
    zf.extractall(dest)


def _open_source(spec: str | None, repo_key: str, download: bool, work: Path) -> Path:
    """Return the repository root folder (the one holding skills/)."""
    dest = work / repo_key
    dest.mkdir(parents=True, exist_ok=True)
    if spec:
        p = Path(spec)
        if p.is_dir():
            src = p
        elif p.is_file() and p.suffix.lower() == ".zip":
            with zipfile.ZipFile(p) as zf:
                _safe_extract(zf, dest)
            src = dest
        else:
            raise FileNotFoundError(f"{spec}: not a folder or .zip")
    elif download:
        import requests
        url = f"https://codeload.github.com/{REPOS[repo_key]}/zip/refs/heads/main"
        r = requests.get(url, timeout=120)
        if r.status_code != 200:
            raise RuntimeError(f"download of {REPOS[repo_key]} failed: HTTP {r.status_code}")
        with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
            _safe_extract(zf, dest)
        src = dest
    else:
        raise ValueError(f"no source given for {repo_key}")
    hits = [d.parent for d in src.rglob("skills") if d.is_dir()]
    if not hits:
        raise FileNotFoundError(f"{repo_key}: no skills/ folder found in {spec or 'download'}")
    return sorted(hits, key=lambda d: len(d.parts))[0]


def _files(base: Path) -> dict[str, bytes]:
    return {str(p.relative_to(base)).replace("\\", "/"): p.read_bytes()
            for p in sorted(base.rglob("*")) if p.is_file() and p.suffix.lower() == ".md"}


def _mirror(src_files: dict[str, bytes], dest: Path, managed: list[str] | None, dry: bool, report: dict, label: str) -> None:
    """Make dest match src_files for the managed paths: add / change / remove."""
    cur = _files(dest) if dest.exists() else {}
    if managed is not None:
        def inside(rel: str) -> bool:
            return any(rel == m or rel.startswith(m + "/") for m in managed)
        cur = {k: v for k, v in cur.items() if inside(k)}
        src_files = {k: v for k, v in src_files.items() if inside(k)}
    for rel, data in src_files.items():
        if rel not in cur:
            report["added"].append(f"{label}{rel}")
        elif cur[rel] != data:
            report["changed"].append(f"{label}{rel}")
        else:
            continue
        if not dry:
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            (dest / rel).write_bytes(data)
    for rel in cur:
        if rel not in src_files:
            report["removed"].append(f"{label}{rel}")
            if not dry:
                (dest / rel).unlink()


def _version(skill_dir: Path) -> str:
    v = skill_dir / "VERSION"
    return v.read_text(encoding="utf-8").strip() if v.exists() else "unknown"


def sync(bci: str | None, apim: str | None, download: bool, dry: bool) -> dict:
    report = {"added": [], "changed": [], "removed": [], "sources": []}
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        if bci or download:
            repo = _open_source(bci, "bc-integration", download, work)
            skill = repo / "skills" / "boomi-integration"
            _mirror(_files(skill / "references"), REF, INTEGRATION_MANAGED, dry, report, "references/")
            lic = repo / "LICENSE"
            if lic.exists() and not dry:
                shutil.copyfile(lic, REF / "LICENSE-bc-integration.txt")
            report["sources"].append(f"{REPOS['bc-integration']} @ main (skills/boomi-integration {_version(skill)})")
        if apim or download:
            repo = _open_source(apim, "bc-apim", download, work)
            versions = []
            for skill_name, area in APIM_AREAS.items():
                skill = repo / "skills" / skill_name
                if not (skill / "references").is_dir():
                    continue
                files = _files(skill / "references")
                if (skill / "SKILL.md").exists():   # the skill's own guide: the object model and workflows
                    files["SKILL-upstream.md"] = (skill / "SKILL.md").read_bytes()
                _mirror(files, REF / "apim" / area, None, dry, report, f"references/apim/{area}/")
                versions.append(f"{skill_name} {_version(skill)}")
            lic = repo / "LICENSE"
            if lic.exists() and not dry:
                (REF / "apim").mkdir(exist_ok=True)
                shutil.copyfile(lic, REF / "apim" / "LICENSE-bc-apim.txt")
            report["sources"].append(f"{REPOS['bc-apim']} @ main ({', '.join(versions)})")
    if not dry and report["sources"]:
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        prev = (REF / ".last-sync").read_text(encoding="utf-8").splitlines() if (REF / ".last-sync").exists() else []
        keep = [l for l in prev[1:] if not any(l.startswith(REPOS[k]) for k in REPOS
                                                if any(s.startswith(REPOS[k]) for s in report["sources"]))
                and not l.startswith("OfficialBoomi/boomi-integration")]
        (REF / ".last-sync").write_text("\n".join([stamp, *report["sources"], *keep]) + "\n", encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bc-integration", help="bc-integration .zip or folder")
    ap.add_argument("--bc-apim", help="bc-apim .zip or folder")
    ap.add_argument("--download", action="store_true", help="fetch any source not given from GitHub (main)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if not (a.bc_integration or a.bc_apim or a.download):
        ap.print_help()
        return 1
    try:
        rep = sync(a.bc_integration, a.bc_apim, a.download, a.dry_run)
    except Exception as e:  # noqa: BLE001 - report any source problem plainly
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps(rep, indent=2))
        return 0
    print(("DRY RUN - nothing written\n" if a.dry_run else "") + "Sources: " + "; ".join(rep["sources"]))
    for k in ("added", "changed", "removed"):
        print(f"{k.capitalize()}: {len(rep[k])}")
        for f in rep[k]:
            print(f"  {f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
