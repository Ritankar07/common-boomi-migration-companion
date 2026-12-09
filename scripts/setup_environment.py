"""
setup_environment.py — check (and optionally set up) everything the Common Boomi Migration
Companion needs to run in VS Code with GitHub Copilot.

Standard library only, so it runs before any package is installed.

Usage (from the workspace root):
    python scripts/setup_environment.py               # check only, changes nothing
    python scripts/setup_environment.py --fix         # set up / repair what can be done safely
    python scripts/setup_environment.py --test-auth   # also test the Boomi connection
    python scripts/setup_environment.py --json        # machine-readable result

What --fix does (idempotent, never overwrites or deletes anything):
    - creates the .venv virtual environment if it is missing
    - installs / repairs the packages in requirements.txt into .venv
    - copies .env.template to .env if .env does not exist (values stay empty for you to fill in)
    - creates .vscode/settings.json and extensions.json, or adds missing keys to them
    - creates missing source folders and migration-output/.gitkeep

What it never does: read or print credential values, edit an existing .env value, install
system software (git, gh, poppler), or change anything in Boomi.

Exit code: 0 = ready (warnings allowed), 1 = at least one FAIL.
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
MIN_PY = (3, 10)
TESTED_PY = (3, 14)
WINDOWS = os.name == "nt"

REQUIRED_PACKAGES = {"requests": "requests", "dotenv": "python-dotenv", "lxml": "lxml"}
OPTIONAL_PACKAGES = {"openpyxl": "openpyxl (Excel mapping files in a TDD)",
                     "pypdf": "pypdf (PDF TDDs, fallback when pdftotext is absent)"}

ENV_REQUIRED = ["BOOMI_API_URL", "BOOMI_USERNAME", "BOOMI_API_TOKEN", "BOOMI_ACCOUNT_ID"]
ENV_BEFORE_MIGRATE = ["BOOMI_TARGET_FOLDER", "BOOMI_ENVIRONMENT_ID_STG",
                      "BOOMI_ENVIRONMENT_ID_PROD", "BOOMI_TEST_ATOM_ID"]
HANDLER_MODES = {"", "process_route", "placeholder"}

SOURCE_FOLDERS = ["iib-source", "webmethods-source", "celigo-source", "tibco-source",
                  "microservice-source", "tdd-source"]

VSCODE_SETTINGS = {
    "chat.promptFiles": True,
    "chat.promptFilesLocations": {".github/prompts": True},
    "chat.useAgentSkills": True,
    "github.copilot.chat.codeGeneration.useInstructionFiles": True,
    "chat.tools.edits.autoApprove": {"**/.env": False},
    "python.terminal.activateEnvironment": True,
    # Windows without PowerShell: every terminal (yours and Copilot's) is Command Prompt.
    "terminal.integrated.defaultProfile.windows": "Command Prompt",
    "terminal.integrated.agentHostProfile.windows": "Command Prompt",
    "chat.tools.terminal.terminalProfile.windows": {"path": "C:\\Windows\\System32\\cmd.exe"},
    "terminal.integrated.env.windows": {"PYTHONUTF8": "1"},
}
VSCODE_EXTENSIONS = ["github.copilot", "github.copilot-chat", "ms-python.python",
                     "ms-python.vscode-pylance"]

# Built-in chat commands a workspace command must not shadow.
BUILTIN_SLASH = {"clear", "new", "compact", "help", "explain", "fix", "tests", "doc", "init",
                 "setuptests", "fixtestfailure", "search", "startdebugging", "agents",
                 "skills", "models", "tools", "plan", "create-prompt", "create-skill",
                 "create-agent", "create-instructions"}
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


# --------------------------------------------------------------------------- results
class Report:
    def __init__(self) -> None:
        self.items: list[dict] = []
        self.actions: list[str] = []

    def add(self, status: str, area: str, message: str, fix: str = "") -> None:
        self.items.append({"status": status, "area": area, "message": message, "fix": fix})

    def ok(self, area, msg): self.add("OK", area, msg)
    def info(self, area, msg, fix=""): self.add("INFO", area, msg, fix)
    def warn(self, area, msg, fix=""): self.add("WARN", area, msg, fix)
    def fail(self, area, msg, fix=""): self.add("FAIL", area, msg, fix)

    @property
    def failed(self) -> bool:
        return any(i["status"] == "FAIL" for i in self.items)


def venv_python() -> Path:
    if os.name == "nt":
        return VENV / "Scripts" / "python.exe"
    return VENV / "bin" / "python"


def run(cmd: list[str], timeout: int = 600) -> tuple[int, str]:
    try:
        exe = shutil.which(cmd[0]) or cmd[0]   # Windows: 'code' is code.cmd; resolve it explicitly
        p = subprocess.run([exe, *cmd[1:]], cwd=ROOT, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


# --------------------------------------------------------------------------- python
def check_python(r: Report) -> None:
    v = sys.version_info
    label = f"{v.major}.{v.minor}.{v.micro}"
    if (v.major, v.minor) < MIN_PY:
        r.fail("Python", f"Python {label} is too old (3.10+ needed)",
               "Install Python 3.10 or later from python.org, then re-run this script with it")
    else:
        r.ok("Python", f"Python {label} ({platform.system()})")
        if (v.major, v.minor) > TESTED_PY:
            r.info("Python", f"Python {label} is newer than the tested version "
                             f"({TESTED_PY[0]}.{TESTED_PY[1]}); report any script failure")
    for var in ("PYTHONHOME", "PYTHONPATH"):
        if os.environ.get(var):
            (r.fail if var == "PYTHONHOME" else r.warn)("Python", f"{var} is set in the environment (value not shown). It makes Python load its "
                             "standard library from the wrong folder (\"No module named 'encodings'\")",
                   f"Remove {var}: Windows Settings > System > About > Advanced system settings > "
                   "Environment Variables (user and system), then restart VS Code. For this window only: "
                   f"set {var}=")
    if WINDOWS and os.environ.get("PYTHONUTF8") != "1":
        r.info("Python", "PYTHONUTF8 is not set in this terminal (the workspace terminals set it)",
               "Open a new VS Code terminal after --fix, or run: set PYTHONUTF8=1")


def venv_health(py: Path) -> str:
    """'' when .venv's Python starts and matches this Python's version, else the reason."""
    cfg = VENV / "pyvenv.cfg"
    if cfg.exists():
        for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
            key, _, val = line.partition("=")
            if key.strip() == "home" and val.strip() and not Path(val.strip()).exists():
                return ("it was created with a Python that is no longer installed at its original "
                        "location (pyvenv.cfg 'home' folder is missing)")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH")}
    try:
        p = subprocess.run([str(py), "-c", "import encodings, sys; print('%d.%d' % sys.version_info[:2])"],
                           cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"its Python does not start ({e})"
    if p.returncode != 0:
        tail = [ln for ln in (p.stdout + p.stderr).splitlines() if ln.strip()][-1:] or ["no output"]
        return f"its Python does not start: {tail[0][:160]}"
    mine = "%d.%d" % sys.version_info[:2]
    if p.stdout.strip() != mine:
        return f"it uses Python {p.stdout.strip()}, but this script runs on Python {mine}"
    return ""


def check_venv(r: Report, fix: bool) -> None:
    py = venv_python()
    if py.exists():
        problem = venv_health(py)
        if problem and fix:
            # .venv is derived (rebuilt from requirements.txt), so recreating it loses nothing.
            code, out = run([sys.executable, "-m", "venv", "--clear", str(VENV)])
            if code != 0:
                r.fail("Virtual env", f".venv is broken ({problem}) and could not be recreated", out[-400:]
                       + "\nClose VS Code terminals using .venv, delete the .venv folder, and run --fix again")
                return
            r.actions.append(f"Recreated .venv with Python {sys.version.split()[0]} (it was broken: {problem})")
            r.actions.append("Re-select the interpreter: Ctrl+Shift+P > 'Python: Select Interpreter' > .venv")
        elif problem:
            r.fail("Virtual env", f".venv is broken: {problem}",
                   "Run: python scripts/setup_environment.py --fix  (recreates .venv; nothing is lost)")
            return
    if not py.exists() and fix:
        # A .venv folder without a working interpreter (e.g. its base Python was removed) is rebuilt.
        code, out = run([sys.executable, "-m", "venv", "--clear", str(VENV)])
        if code == 0:
            r.actions.append("Created the .venv virtual environment")
        else:
            r.fail("Virtual env", "Could not create .venv", out[-400:])
            return
    if not py.exists():
        r.fail("Virtual env", ".venv exists but has no working Python (rebuild it)" if VENV.exists()
               else ".venv does not exist",
               "Run: python scripts/setup_environment.py --fix")
        return
    r.ok("Virtual env", f".venv found ({py.relative_to(ROOT)})")
    in_venv = Path(sys.prefix).resolve() == VENV.resolve()
    if not in_venv:
        r.info("Virtual env", "This script is not running inside .venv",
               "In VS Code: Ctrl+Shift+P > 'Python: Select Interpreter' > .venv, then open a new terminal"
               + ("\nOr in Command Prompt: .venv\\Scripts\\activate.bat" if WINDOWS else
                  "\nOr: source .venv/bin/activate"))

    def missing() -> tuple[list[str], list[str]]:
        req, opt = [], []
        for mod, pkg in REQUIRED_PACKAGES.items():
            if run([str(py), "-c", f"import {mod}"])[0] != 0:
                req.append(pkg)
        for mod, pkg in OPTIONAL_PACKAGES.items():
            if run([str(py), "-c", f"import {mod}"])[0] != 0:
                opt.append(pkg)
        return req, opt

    req, opt = missing()
    if (req or opt) and fix:
        code, out = run([str(py), "-m", "pip", "install", "--disable-pip-version-check", "-q",
                         "--prefer-binary", "-r", str(ROOT / "requirements.txt")], timeout=1200)
        if code == 0:
            r.actions.append("Installed the packages in requirements.txt into .venv")
        else:
            hint = "\nCheck network / proxy access to PyPI (set HTTPS_PROXY or pip.ini if needed)"
            if "lxml" in out and ("error" in out.lower() or "wheel" in out.lower()):
                hint += ("\nlxml must come as a ready-made wheel: Python 3.14 needs lxml 6.0.2+; "
                         "make sure your PyPI mirror has it (no C compiler is needed then)")
            r.fail("Packages", "pip install failed", out[-600:] + hint)
        req, opt = missing()
    if req:
        r.fail("Packages", "Missing in .venv: " + ", ".join(req),
               "Run: python scripts/setup_environment.py --fix")
    else:
        r.ok("Packages", "requests, python-dotenv, lxml installed in .venv")
    for p in opt:
        r.warn("Packages", "Optional package missing: " + p,
               "Run: python scripts/setup_environment.py --fix")


# --------------------------------------------------------------------------- tools
def check_tools(r: Report) -> None:
    git = shutil.which("git")
    if git:
        r.ok("git", run(["git", "--version"])[1].splitlines()[0])
    else:
        r.warn("git", "git not found (needed only for /repo-connect)",
               "Install Git from git-scm.com and reopen VS Code")
    gh = shutil.which("gh")
    if gh:
        ver = run(["gh", "--version"])[1].splitlines()[0]
        r.ok("gh", ver)
        if run(["gh", "auth", "status"], timeout=30)[0] != 0:
            r.info("gh", "gh is not signed in", "Run: gh auth login")
    else:
        r.info("gh", "GitHub CLI not found (optional: /repo-connect fallback)",
               "Install from cli.github.com")
    if shutil.which("pdftotext"):
        r.ok("pdftotext", "poppler pdftotext found (best PDF extraction for TDDs)")
    else:
        r.info("pdftotext", "pdftotext not found (optional; pypdf is used instead)")
    code_cli = shutil.which("code")
    if code_cli:
        out = run(["code", "--version"], timeout=30)[1].splitlines()
        r.ok("VS Code", "VS Code " + (out[0] if out else "found"))
        exts = run(["code", "--list-extensions"], timeout=60)[1].lower().split()
        if exts:
            for e in ("github.copilot-chat", "ms-python.python"):
                if e not in exts:
                    r.warn("VS Code", f"Extension not installed: {e}",
                           f"Run: code --install-extension {e}  (or accept the workspace recommendation)")
    else:
        r.info("VS Code", "'code' command not on PATH (fine; extensions are not checked)")


# --------------------------------------------------------------------------- .env
def parse_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        val = val.split(" #", 1)[0].strip().strip('"').strip("'")
        values[key.strip()] = val
    return values


def check_env(r: Report, fix: bool) -> None:
    env, tmpl = ROOT / ".env", ROOT / ".env.template"
    gi = (ROOT / ".gitignore").read_text(encoding="utf-8") if (ROOT / ".gitignore").exists() else ""
    if not re.search(r"(?m)^\.env\s*$", gi):
        r.fail(".env", ".env is not listed in .gitignore", "Add a line '.env' to .gitignore")
    if not env.exists() and fix and tmpl.exists():
        shutil.copyfile(tmpl, env)
        r.actions.append("Created .env from .env.template (fill in the values yourself)")
    if not env.exists():
        r.fail(".env", ".env does not exist", "Run: python scripts/setup_environment.py --fix")
        return
    vals = parse_env(env)
    defaults = parse_env(tmpl) if tmpl.exists() else {}

    def unset(k: str) -> bool:  # empty, or still the template's sample value
        v = vals.get(k, "")
        return v == "" or (k in defaults and defaults[k] != "" and v == defaults[k]
                           and k != "BOOMI_API_URL")

    todo = [k for k in ENV_REQUIRED if unset(k)]
    if todo:
        r.warn(".env", "Not filled in yet: " + ", ".join(todo),
               "Open .env in the editor and fill them in (never paste credentials into chat)")
    else:
        r.ok(".env", "Boomi API credentials are filled in (values not shown)")
    later = [k for k in ENV_BEFORE_MIGRATE if unset(k)]
    if later:
        r.info(".env", "Needed before /migrate, /push, /deploy: " + ", ".join(later))
    for kind in ("ERROR", "AUDIT"):
        mode = vals.get(f"{kind}_HANDLER_MODE", "")
        if mode not in HANDLER_MODES:
            r.fail("Handlers", f"{kind}_HANDLER_MODE must be process_route, placeholder or blank")
        elif mode == "":
            r.info("Handlers", f"{kind}_HANDLER_MODE is blank: the plan uses placeholder slots (change with MODIFY PLAN)")
        elif mode == "process_route":
            keys = [f"{kind}_HANDLER_PROCESS_ROUTE_ID"]
            need = [k for k in keys if not vals.get(k)]
            has_key = vals.get(f"{kind}_HANDLER_ROUTE_KEY") or (
                kind == "AUDIT" and all(vals.get(f"AUDIT_HANDLER_ROUTE_KEY_{e}")
                                        for e in ("START", "END", "ERROR")))
            if need or not has_key:
                r.warn("Handlers", f"{kind} handler is process_route but its Process Route ID or route key is empty",
                       "Fill them in .env, then run: python scripts/handler_config.py status")
            else:
                r.ok("Handlers", f"{kind} handler: process_route configured")
        else:
            r.ok("Handlers", f"{kind} handler: placeholder Notify slots")


# --------------------------------------------------------------------------- Copilot
def front_matter(path: Path) -> dict[str, str] | None:
    text = path.read_text(encoding="utf-8", errors="replace")
    m = re.match(r"---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
    if not m:
        return None
    out = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith(" "):
            k, _, v = line.partition(":")
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def check_copilot(r: Report) -> list[tuple[str, str, str]]:
    commands: list[tuple[str, str, str]] = []
    if (ROOT / ".github" / "copilot-instructions.md").exists():
        r.ok("Copilot", ".github/copilot-instructions.md present (read automatically)")
    else:
        r.fail("Copilot", ".github/copilot-instructions.md is missing")

    prompts = sorted((ROOT / ".github" / "prompts").glob("*.prompt.md"))
    bad = []
    for p in prompts:
        stem = p.name[: -len(".prompt.md")]
        fm = front_matter(p)
        if fm is None:
            bad.append(f"{p.name}: no front matter")
            continue
        name = fm.get("name", stem)
        problems = []
        if name != stem:
            problems.append(f"name '{name}' differs from file name")
        if not fm.get("description"):
            problems.append("no description")
        if fm.get("agent", fm.get("mode", "")) != "agent":
            problems.append("agent is not 'agent' (commands must run scripts)")
        if name.lower() in BUILTIN_SLASH:
            problems.append("clashes with a built-in chat command")
        if problems:
            bad.append(f"{p.name}: " + "; ".join(problems))
        commands.append(("/" + name, "prompt", fm.get("description", "")))

    skills_dir = ROOT / ".github" / "skills"
    for sk in sorted(skills_dir.glob("*/SKILL.md")) if skills_dir.exists() else []:
        fm = front_matter(sk) or {}
        name, folder = fm.get("name", ""), sk.parent.name
        problems = []
        if not NAME_RE.match(name) or len(name) > 64:
            problems.append("name must be lowercase letters, digits and hyphens (max 64)")
        if name != folder:
            problems.append(f"name '{name}' must match folder '{folder}'")
        if not fm.get("description") or len(fm.get("description", "")) > 1024:
            problems.append("description missing or over 1024 characters")
        if problems:
            bad.append(f"skills/{folder}/SKILL.md: " + "; ".join(problems))
        if fm.get("user-invocable", "true").lower() != "false":
            commands.append(("/" + (name or folder), "skill", fm.get("description", "")))

    names = [c[0] for c in commands]
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        bad.append("duplicate slash command names: " + ", ".join(dupes))
    for b in bad:
        r.fail("Commands", b, "Fix the file's front matter (see SETUP-AND-EXECUTION.md)")
    if not bad:
        n_p = sum(1 for c in commands if c[1] == "prompt")
        n_s = sum(1 for c in commands if c[1] == "skill")
        r.ok("Commands", f"{len(commands)} slash commands valid ({n_p} prompt files, "
                         f"{n_s} skill{'s' if n_s != 1 else ''})")
    return commands


def merge_json(path: Path, wanted: dict, r: Report, fix: bool, label: str) -> None:
    current: dict = {}
    if path.exists():
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            r.warn("VS Code", f"{label} has comments or is not plain JSON; not checked",
                   f"Compare it with the keys listed in SETUP-AND-EXECUTION.md")
            return
    missing = {k: v for k, v in wanted.items() if k not in current}
    if missing and fix:
        existed = path.exists()
        current.update(missing)
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        r.actions.append(f"{'Updated' if existed else 'Created'} {label}: " + ", ".join(missing))
        missing = {}
    if missing:
        r.warn("VS Code", f"{label} is missing: " + ", ".join(missing),
               "Run: python scripts/setup_environment.py --fix")
    else:
        r.ok("VS Code", f"{label} OK")


def check_vscode(r: Report, fix: bool) -> None:
    merge_json(ROOT / ".vscode" / "settings.json", VSCODE_SETTINGS, r, fix, ".vscode/settings.json")
    ext = ROOT / ".vscode" / "extensions.json"
    try:
        recs = json.loads(ext.read_text(encoding="utf-8")).get("recommendations", []) if ext.exists() else []
    except json.JSONDecodeError:
        recs = None
    if recs is None:
        r.warn("VS Code", ".vscode/extensions.json is not plain JSON; not checked")
        return
    missing = [e for e in VSCODE_EXTENSIONS if e not in recs]
    if missing and fix:
        ext.parent.mkdir(exist_ok=True)
        ext.write_text(json.dumps({"recommendations": recs + missing}, indent=2) + "\n", encoding="utf-8")
        r.actions.append("Added extension recommendations: " + ", ".join(missing))
        missing = []
    if missing:
        r.warn("VS Code", "extensions.json does not recommend: " + ", ".join(missing),
               "Run: python scripts/setup_environment.py --fix")
    else:
        r.ok("VS Code", ".vscode/extensions.json OK")


# --------------------------------------------------------------------------- workspace
def check_workspace(r: Report, fix: bool) -> None:
    missing = [f for f in SOURCE_FOLDERS if not (ROOT / f).is_dir()]
    keep = ROOT / "migration-output" / ".gitkeep"
    if fix:
        for f in missing:
            (ROOT / f).mkdir()
            r.actions.append(f"Created {f}/")
        if not keep.exists():
            keep.parent.mkdir(exist_ok=True)
            keep.touch()
            r.actions.append("Created migration-output/.gitkeep")
        missing = []
    if missing:
        r.warn("Workspace", "Missing source folders: " + ", ".join(missing),
               "Run: python scripts/setup_environment.py --fix")
    else:
        r.ok("Workspace", "Source folders present: " + ", ".join(SOURCE_FOLDERS))
    if not keep.exists():
        r.warn("Workspace", "migration-output/.gitkeep missing", "Run with --fix")

    broken = []
    for s in sorted((ROOT / "scripts").glob("*.py")):
        try:
            compile(s.read_text(encoding="utf-8"), str(s), "exec")
        except (SyntaxError, ValueError, UnicodeDecodeError):
            broken.append(s.name)
    if broken:
        r.fail("Scripts", "Syntax errors in: " + ", ".join(broken))
    else:
        r.ok("Scripts", f"{len(list((ROOT / 'scripts').glob('*.py')))} scripts compile")


def test_auth(r: Report) -> None:
    py = venv_python()
    if not py.exists():
        r.fail("Boomi", "Cannot test the connection: .venv is missing")
        return
    code, out = run([str(py), str(ROOT / "scripts" / "boomi_env_check.py"), "--test-auth"], timeout=120)
    last = [l for l in out.splitlines() if l.strip()][-1:] or ["no output"]
    if code == 0:
        r.ok("Boomi", "Connection test passed")
    else:
        r.fail("Boomi", "Connection test failed: " + last[0],
               "Check BOOMI_* values in .env and network / proxy access to the Boomi API")


# --------------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fix", action="store_true", help="set up / repair what can be done safely")
    ap.add_argument("--test-auth", action="store_true", help="also test the Boomi connection")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    args = ap.parse_args()

    r = Report()
    check_python(r)
    if sys.version_info[:2] >= MIN_PY:
        check_venv(r, args.fix)
    check_tools(r)
    check_env(r, args.fix)
    commands = check_copilot(r)
    check_vscode(r, args.fix)
    check_workspace(r, args.fix)
    if args.test_auth:
        test_auth(r)

    ready = not r.failed
    if args.json:
        print(json.dumps({"ready": ready, "actions": r.actions, "checks": r.items,
                          "commands": [{"command": c, "kind": k} for c, k, _ in commands]}, indent=2))
        return 0 if ready else 1

    print("Common Boomi Migration Companion - environment check")
    print("=" * 60)
    if r.actions:
        print("Changes made:")
        for a in r.actions:
            print(f"  + {a}")
        print("-" * 60)
    for i in r.items:
        print(f"[{i['status']:<4}] {i['area']:<12} {i['message']}")
        if i["fix"] and i["status"] != "OK":
            for line in i["fix"].splitlines():
                print(f"{'':20}-> {line}")
    print("-" * 60)
    print("Slash commands for Copilot Chat (Agent mode): " + " ".join(c for c, _, _ in commands))
    counts = {s: sum(1 for i in r.items if i["status"] == s) for s in ("FAIL", "WARN")}
    print(f"Result: {'READY' if ready else 'NOT READY'}  "
          f"({counts['FAIL']} fail, {counts['WARN']} warning)")
    creds_open = any(i["area"] == ".env" and i["status"] == "WARN" for i in r.items)
    if ready and creds_open:
        print("Ready to connect and analyze sources. Fill in the Boomi credentials in .env before "
              "/migration-plan, then re-run with --test-auth.")
    if ready:
        print("Next: reload VS Code (Ctrl+Shift+P > 'Developer: Reload Window'), select the .venv "
              "interpreter, then run /source-connect in Copilot Chat (Agent mode).")
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(main())
