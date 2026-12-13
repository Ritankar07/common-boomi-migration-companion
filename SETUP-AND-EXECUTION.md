# Setup and Execution — Common Boomi Migration Companion

This workspace runs in **VS Code with GitHub Copilot Chat in Agent mode**. Every migration
step is a slash command (a prompt file in `.github/prompts/`, or an Agent Skill in
`.github/skills/`), and the commands run the Python scripts in `scripts/` in VS Code's terminal.
Nothing here needs Claude Code or any Claude plugin.

The quickest route: open the folder, install the recommended extensions, then type
**`/setup-environment`** in Copilot Chat. It checks everything below and fixes what it safely
can. The rest of this page is the same setup done by hand, plus troubleshooting.

## Prerequisites

| What | Why | Check |
|---|---|---|
| **VS Code**, current stable release | Prompt files with `agent:` front matter and Agent Skills need a recent version | Help → About |
| **GitHub Copilot** access, signed in to VS Code | Copilot Chat in Agent mode runs the commands | Copilot icon in the status bar |
| **Python 3.10 – 3.14** on PATH (tested on 3.14) | Every script | `python --version` (or `py -3.14 --version`) |
| A **Boomi AtomSphere** account with API access | Push, deploy, logs (username + API token, not a password) | — |
| **git** (optional) | `/repo-connect` | `git --version` |
| **GitHub CLI** `gh` (optional) | `/repo-connect` fallback | `gh --version` |
| **poppler `pdftotext`** (optional) | Best text extraction from PDF TDDs (`pypdf` is the fallback) | `pdftotext -v` |

On Windows, install Python from python.org and tick **"Add python.exe to PATH"**. PowerShell is
**not** needed: the workspace runs every terminal, including Copilot's, in Command Prompt
(`cmd.exe`) — see [Windows without PowerShell](#windows-without-powershell). Organisation
policy can switch off Copilot agent mode or prompt files. If `/` shows no workspace commands
after the steps below, ask your GitHub / VS Code administrator.

## 1. Open the folder in VS Code

```bat
git clone https://github.com/YOUR-ORG/common-boomi-migration-companion
cd common-boomi-migration-companion
code .
```

(Or unzip the workspace and `cd` into it.)

Or use **File → Open Folder…** and choose the **workspace root** (the folder that holds
`.github/`, `scripts/` and `README.md`). Open the folder itself, not a parent folder, otherwise
VS Code won't find `.github/prompts/` and `.github/skills/`.

When VS Code asks **"Do you trust the authors of the files in this folder?"**, choose **Trust**.
In Restricted Mode, chat customisations and terminal commands are disabled.

## 2. Install the recommended extensions

The workspace recommends its extensions in `.vscode/extensions.json`. Accept the
**"Install recommended extensions"** prompt, or open the Extensions view, filter by
`@recommended` and install:
- **GitHub Copilot** and **GitHub Copilot Chat** (sign in with your GitHub account);
- **Python** and **Pylance** (Microsoft).

## 3. Run `/setup-environment`

1. Open Copilot Chat: `Ctrl+Alt+I` (Windows / Linux), `Ctrl+Cmd+I` (macOS), or the chat icon
   in the title bar.
2. In the mode picker at the bottom of the chat box, choose **Agent**.
3. Type `/setup-environment` and press Enter. Approve the terminal commands Copilot asks to run.

The skill runs `python scripts/setup_environment.py`, then `--fix`. That:
- creates the `.venv` virtual environment and installs `requirements.txt` into it;
- creates `.env` from `.env.template` if it doesn't exist (it never overwrites or reads your
  values);
- adds any missing `.vscode` settings and extension recommendations;
- creates missing source folders and `migration-output/.gitkeep`;
- checks Python, git, gh, pdftotext, the `.env` keys (names only, never values), the handler
  settings, every prompt file and skill, and that all scripts compile.

It finishes with **READY** or **NOT READY** and the one thing to do next. You can run the same
checks without chat:

```bat
python scripts\setup_environment.py
python scripts\setup_environment.py --fix
python scripts\setup_environment.py --test-auth
```

(check only and change nothing / set up or repair / add a read-only Boomi connection test.
Forward slashes work too. If `python` isn't found but the launcher is installed, use
`py -3.14` instead of `python`.)

They're also under **Terminal → Run Task…** as "Boomi companion: check environment",
"set up / repair environment" and "test Boomi connection".

### Doing it by hand instead

```bat
REM Windows - Command Prompt (cmd.exe)
python -m venv .venv
.venv\Scripts\activate.bat
python -m pip install --prefer-binary -r requirements.txt
copy .env.template .env
```

```bash
# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --prefer-binary -r requirements.txt
cp .env.template .env
```

On Python 3.14, `lxml` must be **6.0.2 or later** (the first release with ready-made 3.14
wheels); `requirements.txt` pins that, and `--prefer-binary` stops pip from trying to compile an
older version, which would fail without a C compiler.

On a corporate network, pip needs access to PyPI. Set `HTTPS_PROXY`, or configure your company
index in `pip.ini` (Windows) / `pip.conf` (macOS, Linux).

## 4. Select the interpreter

`Ctrl+Shift+P` → **Python: Select Interpreter** → choose the one in `.venv`
(`.venv\Scripts\python.exe` on Windows). Then open a **new** terminal (`Ctrl+Shift+``). It opens
as Command Prompt, and its prompt should start with `(.venv)`. Copilot's commands run in these
terminals, so they pick up the right packages.

### Windows without PowerShell

VS Code's default terminal on Windows is PowerShell. This workspace switches it, and the
terminal Copilot uses for its commands, to Command Prompt in `.vscode/settings.json`:

```json
"terminal.integrated.defaultProfile.windows": "Command Prompt",
"terminal.integrated.agentHostProfile.windows": "Command Prompt",
"chat.tools.terminal.terminalProfile.windows": { "path": "C:\\Windows\\System32\\cmd.exe" },
"terminal.integrated.env.windows": { "PYTHONUTF8": "1" }
```

- `PYTHONUTF8=1` puts Python in UTF-8 mode in those terminals, so scripts read and print UTF-8
  correctly whatever the Windows code page. Every script also guards its own output
  (`scripts/console_safe.py`), so a character the console can't show is replaced instead of
  stopping the script.
- The **Run Task…** entries start Python directly, with no shell at all.
- The Python extension activates `.venv` with `activate.bat` in Command Prompt; no execution
  policy is involved.
- If your VS Code still opens PowerShell (an older version, or a user setting that overrides
  the workspace), choose **Command Prompt** from the terminal dropdown → **Select Default
  Profile**, then **Developer: Reload Window**.
- On macOS and Linux nothing changes: your usual shell is used.

## 5. Fill in `.env`

Open `.env` in the editor and fill it in yourself. Never paste credentials into chat. The file
is git-ignored, and the workspace settings make Copilot ask before editing it.

| Keys | When needed |
|---|---|
| `BOOMI_API_URL`, `BOOMI_USERNAME`, `BOOMI_API_TOKEN` (raw, not base64), `BOOMI_ACCOUNT_ID` | Before `/migration-plan` (handler check) and anything that talks to Boomi |
| `BOOMI_TARGET_FOLDER`, `BOOMI_ENVIRONMENT_ID_STG`, `BOOMI_ENVIRONMENT_ID_PROD`, `BOOMI_TEST_ATOM_ID` | Before `/migrate`, `/push`, `/deploy` |
| `ERROR_HANDLER_*`, `AUDIT_HANDLER_*`, `HANDLER_PROPERTY_MAP`, `CORRELATION_ID_SOURCE` | Common error / audit handlers (below) |
| `BOOMI_SHARED_SERVER_URL_STG`, `BOOMI_SHARED_SERVER_USER`, `BOOMI_SHARED_SERVER_TOKEN` | Only for `/unittest --run` on API / listener integrations |
| `EXT_<COMPONENT>_<FIELD>` | Secret environment-extension values set by `/deploy` (names listed in `extension-values.<env>.json`) |
| `CONFLUENCE_*` | Only for `/document --confluence` |

Source folders are **not** configured here. Sources live inside the repo and are chosen per
session with `/source-connect` or `/repo-connect`.

**Common error and audit handlers.** If the project already has a common error handler and/or
audit handler:
- set `ERROR_HANDLER_MODE=process_route` / `AUDIT_HANDLER_MODE=process_route`;
- add the Process Route component ID(s) and the route key(s);
- add `HANDLER_PROPERTY_MAP`: the dynamic process or document properties the handlers read.

If it has none, set the modes to `placeholder`, or leave them blank: the plan then uses
placeholder slots by default (considerations C03 / C04), which you can change with `MODIFY PLAN`.

Then verify the connection:

```bash
python scripts/setup_environment.py --test-auth
```

or run `/setup-environment` again. A 401 / 403 means a wrong user name or token, or no API
access on the account. A connection or proxy error means the network can't reach the Boomi API.

## 6. Reload and check the slash commands

`Ctrl+Shift+P` → **Developer: Reload Window**. In Copilot Chat (**Agent** mode), type `/`.
You should see all 20 workspace commands:

| Stage | Commands |
|---|---|
| Set up | `/setup-environment` |
| Connect & analyze | `/source-connect`, `/repo-connect`, `/analyze`, `/as-is-doc`, `/feasibility-study`, `/select-flows` |
| Plan & build | `/migration-plan`, `/migrate`, `/mapping`, `/push`, `/pull-component`, `/marketplace` |
| Run & support | `/deploy`, `/boomi-apim`, `/unittest`, `/document`, `/debug` |
| Housekeeping | `/sync-references`, `/tidy` |

Type text after a command to pass arguments, e.g. `/deploy OrderMgmt_CreateOrder --env stg`.
The hint shown in the chat box gives each command's arguments.

**What makes them appear:**
- Every prompt file has `name`, `description`, `agent: agent` and `argument-hint` front matter.
- Each skill's `name` matches its folder (`setup-environment`, `as-is-doc`, `boomi-apim`).
- `.vscode/settings.json` turns on prompt files (`chat.promptFiles`,
  `chat.promptFilesLocations`), Agent Skills (`chat.useAgentSkills`) and the custom instructions
  (`github.copilot.chat.codeGeneration.useInstructionFiles`). Newer VS Code versions have these
  on by default and may grey out the older setting names; that's harmless.
- `/skills` (a built-in command) opens the skills list, where the three skills should appear.

**Visual Studio 2022 17.10+ / 2026** also picks up `.github/prompts/` and
`.github/copilot-instructions.md`. The workspace is built and tested for VS Code.

**Optional: fewer approval prompts.** Copilot asks before each terminal command. To
auto-approve only this workspace's local setup and analysis scripts, you can add a rule like
the one below to your **user** settings. These scripts read the source and write only inside
the workspace; the only Boomi call among them is the read-only connection test of
`setup_environment.py --test-auth`. Leave push, deploy and anything that changes Boomi on
manual approval. Your organisation may manage this setting.

```json
"chat.tools.terminal.autoApprove": {
  "/^(\\.venv[\\\\/](bin|Scripts)[\\\\/])?python(3)? scripts[\\\\/](setup_environment|iib_ir_adapter|webmethods_parser|celigo_parser|tibco_parser|microservice_parser|tdd_parser|coverage_verifier|build_readiness|output_layout|asis_doc|feasibility_report)\\.py\\b/": true
}
```

## 7. Boomi reference material (already included)

`references/` already holds the official Boomi Companion reference material, synced from
[`OfficialBoomi/bc-integration`](https://github.com/OfficialBoomi/bc-integration) (the
`boomi-integration` skill) and [`OfficialBoomi/bc-apim`](https://github.com/OfficialBoomi/bc-apim)
(API management, in `references/apim/`). Nothing needs installing. To refresh it, run
`/sync-references`, or in the terminal:

```bat
python scripts\sync_references.py --download
python scripts\sync_references.py --bc-integration bc-integration-main.zip --bc-apim bc-apim-main.zip
```

The second form uses `.zip` files downloaded from GitHub (**Code → Download ZIP**), for networks
that block downloads from scripts.

The upstream repositories are Claude Code plugins whose commands are bash scripts. This
workspace has Python equivalents for all of them, so **don't** copy the upstream skill folders
into `.github/skills/` on a Windows machine without bash: Copilot would try to run their `.sh`
commands.

### API management (optional, for `/boomi-apim`)

| Product | What `.env` needs |
|---|---|
| Boomi API Gateway | Nothing extra: it uses `BOOMI_USERNAME`, `BOOMI_API_TOKEN`, `BOOMI_ACCOUNT_ID` |
| API Control Plane | Nothing extra by default. `ACP_BASE_URL` only for a tenant outside the `na` region; `ACP_TOKEN` (a personal access token) only to use a narrower scope |
| Cloud API Management (Mashery) | `CAM_API_KEY`, `CAM_API_SECRET` (a "Mashery API: V2 + V3" key), `CAM_USERNAME`, `CAM_PASSWORD` (an area user), `CAM_AREA_UUID` (Control Center → ? → Area Information) |

Check with `python scripts\apim.py check`. It shows which products the credentials reach,
naming missing variables but never their values.

## 8. Add a source and run a first pass

Copy or extract your source artifacts into a new subfolder under the right platform folder
(create it in the VS Code Explorer, File Explorer, or with `mkdir webmethods-source\OrderPkg` in
Command Prompt). Each folder's `README.md` describes the layout it expects:

| Source | Example subfolder | What goes in it |
|---|---|---|
| IIB / ACE | `iib-source\OrderProcessingApp` | `.msgflow`, `.subflow`, `.esql`, JavaCompute `.java`, DFDL `.xsd` |
| webMethods | `webmethods-source\OrderProcessingPkg` | `manifest.v3`, `ns\` tree (`node.ndf`, `flow.xml`, `java.frag`) |
| Celigo | `celigo-source\OrderProcessingIntegration` | `integration.json`, `flows\`, `exports\`, `imports\`, `scripts\` |
| TIBCO | `tibco-source\OrderProject` | `*.process` (BW5) or `*.bwp` (BW6), `*.substvar`, schemas |
| Microservice | `microservice-source\order-service` | the source tree, or clone with `/repo-connect <git-url>` |
| TDD | `tdd-source\OrderPlatform` | `.md` / `.docx` / `.pdf` + Excel / CSV mapping sheets |

Then, in Copilot Chat (Agent mode):

```
/source-connect          (or /repo-connect <git-url>)
/analyze
```

`/source-connect` works out the platform and subfolder when that's unambiguous, and asks only
when there are several to choose from. It defaults the project's **short name** (e.g.
`OrderMgmt`, from the subfolder name) as the prefix of the output folders, without asking. You
can change it later in the plan (`MODIFY PLAN: C01 <Short>` or `C01 standalone`).

`/analyze` writes the scored inventory and the gap report to `.migration-staging/`. Review them
before selecting anything for migration.

This is read-only against the source and writes nothing to Boomi, so it's safe to run
repeatedly. `migration-output/` stays empty (only `.gitkeep`) until `/migrate` Step 0 creates the
interface folders. The end-to-end walkthrough is in [`GUIDE.md`](GUIDE.md).

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `/` shows no workspace commands in Copilot Chat | Wrong folder opened (open the workspace root, not its parent); workspace not trusted (Restricted Mode); window not reloaded; VS Code or Copilot Chat out of date; or an organisation policy disables prompt files / agent mode. Run `python scripts/setup_environment.py`: it validates every prompt file and skill |
| Commands appear but Copilot only describes the steps instead of running them | Chat is in **Ask** mode. Switch the mode picker to **Agent** |
| `/setup-environment` is missing but the other commands appear | Agent Skills are off or unsupported in your VS Code version. Update VS Code, check `chat.useAgentSkills`, or run `python scripts/setup_environment.py --fix` in the terminal (or **Run Task…**) |
| `ModuleNotFoundError: No module named 'encodings'` (Python stops at start-up) | Python can't find its standard library. Two causes: (1) **a stale `.venv`**, created with a Python that was since upgraded, moved or uninstalled. Run `python scripts\setup_environment.py --fix` with the system Python; it detects this and recreates `.venv` (nothing is lost), then re-select the interpreter. If even that fails, close the terminals, delete the `.venv` folder and run `--fix` again. (2) **`PYTHONHOME` or `PYTHONPATH` set** in Windows' environment variables. Check with `set PYTHON` in Command Prompt; remove them under *System Properties → Environment Variables* (user and system) and restart VS Code. If `python --version` itself fails with this error, it's cause (2) or a broken Python install: repair it from *Settings → Apps* or reinstall from python.org |
| `python` is not recognised (Windows) | Python isn't on PATH. Reinstall from python.org with "Add python.exe to PATH" ticked, or use the launcher (`py -3.14`), then reopen VS Code |
| Copilot's commands fail with "powershell is not recognized" / "pwsh not found" | VS Code is still trying to use PowerShell. Check the four Windows terminal settings above are in `.vscode/settings.json` (`python scripts\setup_environment.py --fix` adds them), set **Command Prompt** as the default profile, and reload the window |
| `UnicodeEncodeError` / garbled arrows in script output | The terminal isn't in UTF-8 mode. Open a new VS Code terminal (the workspace sets `PYTHONUTF8=1`) or run `set PYTHONUTF8=1` first |
| `pip install` tries to build `lxml` and fails ("Microsoft Visual C++ 14.0 is required") | pip picked an lxml version without a Python 3.14 wheel. Use `python -m pip install --prefer-binary "lxml>=6.0.2"`; if your company PyPI mirror doesn't have 6.0.2+, ask for it to be added |
| `ModuleNotFoundError` from a script | The terminal isn't using `.venv`. Select the `.venv` interpreter, open a new terminal, or run `/setup-environment` |
| `pip install` fails with a proxy / SSL error | Corporate network: set `HTTPS_PROXY` or your company's PyPI index in `pip.ini` / `pip.conf`, then run `--fix` again |
| `boomi_env_check.py --test-auth` fails with HTTP 401/403 | Wrong `BOOMI_USERNAME`/`BOOMI_API_TOKEN`, or token doesn't have API access enabled for the account |
| `iib_msgflow_parser.py` reports many `unrecognized-type` nodes | Custom/vendor IIB nodes not in the canonical mapping table — add them to `NODE_TYPE_TO_BOOMI` in `scripts/iib_msgflow_parser.py` and to the conversion table in `.github/sources/iib.md` |
| `webmethods_parser.py` finds no `flow.xml`/`java.frag` | Confirm the subfolder is a complete package directory (`manifest.v3` at its root, `ns/` tree beneath it), not a partial file selection |
| `celigo_parser.py` reports "No flow JSON files found" | Flow definitions must sit in a folder named `flows/` (at any depth under the subfolder, e.g. `integrations/<id>/flows/*.json`). Check the export is complete |
| `/repo-connect` refuses with "The repository URL contains credentials" | Intentional. Remove the user name / token from the URL and authenticate with your git credential helper, SSH key or `gh auth login` |
| `/repo-connect` fails with "gh fallback also failed" | Both `git clone` and `gh repo clone` failed: check network access to the Git host, the branch name and your authentication. Or copy the code in and use `/source-connect` |
| `migration-output/<folder>/ does not exist yet` | Expected before `/migrate`. Analysis and plan files live in `.migration-staging/<plan-key>/MigrationPlan/`; interface folders are created only by `/migrate` Step 0 |
| `coverage_verifier.py check` reports FAIL | A source step, mapping, connection or contract isn't mapped to a Boomi component or given a merged / native / dropped / blocked / stand-in disposition. `/migration-plan` fixes the design before showing the plan |
| An integration is BLOCKED in the gap report | Its core logic is unknown (trigger, system, data contract, a step's behaviour, mapping rules, a missing called service). The plan lists it under "Not built - information needed"; supply it with `MODIFY PLAN: <gap id> <information>`, or build it now around a placeholder process with `MODIFY PLAN: <gap id> placeholder` (refused for PROD until replaced). It is never built as a skeleton unasked |
| `/deploy` says `REFUSED: ... placeholder process(es)` | A gap was overridden with `MODIFY PLAN: <gap id> placeholder`. Supply the logic (`MODIFY PLAN: <gap id> <information>`), run `/migrate`, then deploy to PROD |
| `/migrate` reports components stuck in `blocked` | A dependency cycle, or a `{{component:X}}` token referencing a component not in this run — fix the blueprint via `/migration-plan`, don't hand-edit the token |
| `/deploy --env prod` refuses to run | STG deployment for that item hasn't been confirmed successful in the current session, or an unresolved placeholder credential was found — both intentional |
| `[QUALITY GATE] <process> not pushed` | `process_quality.py` found a production defect (missing Try/Catch, audit or handler slot, unwired path, skeleton, secret). Fix the process XML and re-run `/push`; never remove the error handling or audit slots to pass the gate |
| `handlers.json not found` | `/migration-plan` did not finish the handler step. Run `python scripts/handler_config.py auto --flow-name <plan-key>` |
| The plan used placeholder handler slots although `.env` configures handlers | `handler_config.py auto` couldn't verify them in Boomi (wrong ID / route key, incomplete `HANDLER_PROPERTY_MAP`, or no Boomi access). The reason is in consideration C03 / C04. Fix `.env` and send `MODIFY PLAN: C03 …` or re-run `/migration-plan` |
| `ModuleNotFoundError: openpyxl` / `pypdf` | `pip install openpyxl pypdf` — needed only for TDD input with Excel mapping files or PDFs (`pdftotext`, from poppler-utils, is used first for PDFs) |
| `ModuleNotFoundError: lxml` | Run `pip install lxml` — required for the IIB msgflow/DFDL parsers and the webMethods `flow.xml` parser |
| `/source-connect <name>` says the subfolder doesn't exist | Add it under the right platform folder first — see that folder's `README.md`; it never searches outside that platform's own folder |
| A script under `scripts/` throws a traceback | Expected behavior is for Copilot to diagnose, fix, log the fix to `.activity-log/script-fixes.md`, and retry automatically — see the "Self-Correcting Scripts" section of `.github/copilot-instructions.md`. If it stops and reports instead, the failure was ambiguous enough to need your input |
