"""
repo_connect.py — bring source code from a Git repository (or a local folder) into this
workspace for /repo-connect. The alternative to /source-connect (files copied in by hand);
both end in the same place: <platform>-source/<name>/ + a session in
.migration-staging/_inventory/session.json.

  python scripts/repo_connect.py --repo https://github.com/acme/order-service [--branch main] \
         [--source-type microservice] [--subdir services/orders] [--name order-service]
  python scripts/repo_connect.py --repo acme/order-service          # GitHub shorthand
  python scripts/repo_connect.py --repo /path/to/local/checkout     # local path
  python scripts/repo_connect.py --refresh --name order-service      # git pull an existing clone

Rules:
  - Credentials are never accepted in the URL (https://user:token@...). Authentication uses
    the developer's own git credential helper / SSH agent / `gh auth login`.
  - Clones are shallow (--depth 1) unless --full is given, and are added to .gitignore — this
    workspace never commits another repository. The origin URL, branch and commit SHA are
    recorded for traceability (repo-source.json next to the clone and in the session).
  - --subdir limits analysis to a sub-folder of the repository (mono-repos).
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import boomi_common as common

CRED_IN_URL = re.compile(r"^https?://[^/@\s]+:[^/@\s]+@|^https?://[^/@\s]*(ghp_|github_pat_|glpat-)[^/@\s]*@")


def _run(cmd: list[str], cwd: Path | None = None) -> str:
    exe = shutil.which(cmd[0]) or cmd[0]   # Windows: resolve gh.exe / git.exe (and .cmd shims) explicitly
    r = subprocess.run([exe, *cmd[1:]], cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=900)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:3])} failed: {r.stderr.strip()[-800:]}")
    return r.stdout.strip()


def normalise(repo: str) -> tuple[str, str]:
    """-> (kind, url_or_path)"""
    if Path(repo).expanduser().exists():
        return "local", str(Path(repo).expanduser().resolve())
    if CRED_IN_URL.search(repo):
        raise ValueError("The repository URL contains credentials. Remove them and authenticate with your git credential "
                         "helper, SSH key or `gh auth login` instead — credentials are never stored by this workspace.")
    if re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        return "git", f"https://github.com/{repo}.git"
    if re.match(r"^(https://|git@|ssh://)", repo):
        return "git", repo
    raise ValueError(f"'{repo}' is not a local path, an org/repo shorthand, an https:// URL or an SSH git URL.")


def _ignore(rel: str) -> None:
    gi = common.REPO_ROOT / ".gitignore"
    text = gi.read_text(encoding="utf-8") if gi.exists() else ""
    line = f"/{rel.strip('/')}/"
    if line not in text.splitlines():
        gi.write_text(text.rstrip("\n") + f"\n# cloned by /repo-connect (not committed; see repo-source.json)\n{line}\n", encoding="utf-8")


def connect(repo: str, source_type: str = "microservice", branch: str | None = None, name: str | None = None,
            subdir: str | None = None, full: bool = False) -> dict:
    if source_type not in common.SOURCE_DIRS:
        raise ValueError(f"unknown source type {source_type}; expected one of {sorted(common.SOURCE_DIRS)}")
    kind, where = normalise(repo)
    base = common.SOURCE_DIRS[source_type]
    base.mkdir(parents=True, exist_ok=True)
    name = common.safe_name(name or re.sub(r"\.git$", "", Path(where.rstrip("/")).name))
    dest = base / name
    info = {"source_type": source_type, "name": name, "origin": where if kind == "git" else f"local:{where}",
            "branch": branch or "", "commit": "", "subdir": subdir or ""}
    if kind == "local":
        src = Path(where)
        if common.REPO_ROOT in src.parents or src == common.REPO_ROOT:
            dest = src  # already inside the workspace — use in place
        else:
            if dest.exists():
                raise FileExistsError(f"{dest} already exists — pass --name to choose another folder.")
            shutil.copytree(src, dest, ignore=shutil.ignore_patterns(".git", "node_modules", "target", "bin", "obj", ".venv", "venv"))
        try:
            info["commit"] = _run(["git", "rev-parse", "HEAD"], cwd=src)
            info["branch"] = info["branch"] or _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=src)
        except Exception:  # noqa: BLE001 — not a git checkout; fine
            pass
    else:
        if dest.exists():
            raise FileExistsError(f"{dest} already exists — use --refresh --name {name} to update it, or --name for a new folder.")
        cmd = ["git", "clone"] + ([] if full else ["--depth", "1"]) + (["--branch", branch] if branch else []) + [where, str(dest)]
        try:
            _run(cmd)
        except RuntimeError as git_err:
            # Private GitHub repos: fall back to the GitHub CLI's own authentication.
            if not (shutil.which("gh") and "github.com" in where):
                raise
            shutil.rmtree(dest, ignore_errors=True)
            slug = re.sub(r"^(https://github\.com/|git@github\.com:)|\.git$", "", where)
            try:
                _run(["gh", "repo", "clone", slug, str(dest), "--"] + ([] if full else ["--depth", "1"]) + (["--branch", branch] if branch else []))
            except RuntimeError as gh_err:
                raise RuntimeError(f"{git_err}\n(gh fallback also failed: {gh_err})") from None
        info["commit"] = _run(["git", "rev-parse", "HEAD"], cwd=dest)
        info["branch"] = info["branch"] or _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=dest)
        _ignore(dest.relative_to(common.REPO_ROOT).as_posix())
    analysis_root = dest / subdir if subdir else dest
    if not analysis_root.is_dir():
        raise FileNotFoundError(f"--subdir {subdir} not found in {dest}")
    info["path"] = str(analysis_root.relative_to(common.REPO_ROOT)) if common.REPO_ROOT in analysis_root.parents else str(analysis_root)
    (dest / "repo-source.json").write_text(json.dumps(info, indent=2), encoding="utf-8") if dest != Path(where) else None
    common.log_activity("repo_connect", {k: v for k, v in info.items() if k != "origin"} | {"origin_host": re.sub(r"^\w+://([^/]+).*", r"\1", info["origin"])})
    return info


def refresh(name: str, source_type: str = "microservice") -> dict:
    dest = common.SOURCE_DIRS[source_type] / name
    meta_f = dest / "repo-source.json"
    if not (dest / ".git").exists():
        raise FileNotFoundError(f"{dest} is not a git clone made by /repo-connect.")
    _run(["git", "pull", "--ff-only"], cwd=dest)
    info = json.loads(meta_f.read_text(encoding="utf-8")) if meta_f.exists() else {"name": name}
    info["commit"] = _run(["git", "rev-parse", "HEAD"], cwd=dest)
    meta_f.write_text(json.dumps(info, indent=2), encoding="utf-8")
    return info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo")
    ap.add_argument("--source-type", default="microservice", choices=sorted(common.SOURCE_DIRS))
    ap.add_argument("--branch"); ap.add_argument("--name"); ap.add_argument("--subdir")
    ap.add_argument("--full", action="store_true", help="full history instead of a shallow clone")
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    try:
        info = refresh(a.name, a.source_type) if a.refresh else connect(a.repo, a.source_type, a.branch, a.name, a.subdir, a.full)
    except (ValueError, RuntimeError, FileExistsError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
