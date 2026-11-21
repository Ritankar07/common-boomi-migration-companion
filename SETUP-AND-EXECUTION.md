# Setup and Execution — Common Boomi Migration Companion

## Prerequisites

- Python 3.10+
- VS Code (or Visual Studio 2022 17.10+/2026) with GitHub Copilot Chat — this workspace is
  built for GitHub Copilot, not Claude Code; nothing here requires Claude Code or the Claude
  plugin system
- A Boomi AtomSphere account with API access (username + API token, not a login password)
- Source artifacts (or exports) from IBM IIB/ACE, IBM webMethods, Celigo integrator.io, TIBCO
  BusinessWorks or a Java / .NET / Python microservice, or a Technical Design Document to build
  from. They are copied into this repo, or cloned with `/repo-connect` (see step 6)
- For `/repo-connect` only: `git` (and optionally the `gh` CLI, used as a fallback), already
  authenticated through a credential helper, SSH key or `gh auth login`

## 1. Install dependencies

```bash
pip install requests python-dotenv lxml openpyxl pypdf   # openpyxl: Excel mapping files, pypdf: PDF fallback (pdftotext preferred)
```

`lxml` is required (not just `xml.etree`) because the IIB msgflow / DFDL parsers, the
webMethods and TIBCO parsers, the handler configuration and the process quality gate all need
namespace-aware XML handling.

## 2. Clone and open

```bash
git clone https://github.com/YOUR-ORG/common-boomi-migration-companion
cd common-boomi-migration-companion
code .
```

## 3. Configure credentials

```bash
cp .env.template .env
```

Fill in:
- `BOOMI_API_URL`, `BOOMI_USERNAME`, `BOOMI_API_TOKEN`, `BOOMI_ACCOUNT_ID` — required
- `BOOMI_TARGET_FOLDER`, `BOOMI_ENVIRONMENT_ID_STG`, `BOOMI_ENVIRONMENT_ID_PROD`,
  `BOOMI_TEST_ATOM_ID` — required before `/migrate`/`/push`/`/deploy`
- `CONFLUENCE_*` — only needed for `/document --confluence`

There's no source-path variable to configure. Each source platform's artifacts live inside
this repo and are selected per session with `/source-connect` or `/repo-connect` (see step 6).

Verify:

```bash
python scripts/boomi_env_check.py --test-auth
```

## 3a. Configure the common error and audit handlers

If the project already has a common error handler and/or audit handler, set
`ERROR_HANDLER_MODE=process_route` / `AUDIT_HANDLER_MODE=process_route` in `.env`, plus:
- the Process Route component ID(s);
- the route key(s);
- `HANDLER_PROPERTY_MAP`: the dynamic process or document properties the handlers read.

If it has none, set the modes to `placeholder`. Then run:

```
python scripts/handler_config.py status
```

If you leave the modes blank, `/migration-plan` asks for this before anything is built.

## 4. Enable Copilot prompt files

In VS Code: **Settings → search "prompt files"**. Depending on your VS Code version you'll
see either a `chat.promptFiles` boolean to switch on, or `.github/prompts` already listed
(and enabled) under `chat.promptFilesLocations` — either way, `.github/prompts/` is the
correct, out-of-the-box location this workspace uses (some blog posts suggest
`.github/copilot/prompts/`; that path is **not** recognized by VS Code or Visual Studio
without extra config, so don't move the prompt files there). Restart VS Code if commands
don't appear immediately.

In Visual Studio 2022 17.10+ or Visual Studio 2026, `.github/prompts/` is picked up
automatically with no setting to toggle.

Open Copilot Chat (`Ctrl+Shift+I` in VS Code). Typing `/` should list every command in
`.github/prompts/`, including `/source-connect`, `/analyze`, `/migration-plan`, `/migrate`.

## 5. Install the official Boomi Companion skill (optional but recommended)

Boomi Companion ships two ways: a **Claude Code plugin** (`bc-integration` — not usable
here since you're on GitHub Copilot) and a **standalone Agent Skill**
(`OfficialBoomi/boomi-integration`) that works in any tool supporting the open Agent Skills
standard, including GitHub Copilot. Use the standalone skill:

```bash
gh skill install OfficialBoomi/boomi-integration
gh skill install OfficialBoomi/boomi-marketplace
```

`gh skill install` resolves the correct target directory for your agent automatically — for
Copilot at project scope that's `.github/skills/<skill-name>/`. If you don't have the `gh`
CLI's skill support, install manually instead: clone or download
[`OfficialBoomi/boomi-integration`](https://github.com/OfficialBoomi/boomi-integration) and
copy its skill contents into `.github/skills/boomi-integration/` in this repo (needs a
`SKILL.md` whose `name` field matches the folder name — see the repo's own README for
specifics).

**What this does and doesn't give you:** the Agent Skills open standard doesn't support
commands, so Boomi Companion's own commands (`/freshies`, `/tidy-up`, etc.) won't be
available even with the skill installed — that's fine, this workspace's own commands in
`.github/prompts/` are unrelated and unaffected either way. What you *do* get is broader
Boomi platform knowledge Copilot can draw on beyond this workspace's own scripts and
`references/` folder (which is itself a synced copy of this same skill's reference material
— see `references/README.md`).

Then run `/sync-references` once to refresh `references/` if it's been a while since this
workspace was set up.

## 6. Add your source and run a first pass

Copy or extract your source artifacts into a new subfolder under the right platform folder:

```bash
# IBM IIB / ACE
mkdir -p iib-source/OrderProcessingApp
# copy your .msgflow, .esql, JavaCompute .java, and DFDL .xsd files in

# IBM webMethods
mkdir -p webmethods-source/OrderProcessingPkg
# copy your manifest.v3, ns/ tree (node.ndf/node.idf/flow.xml/java.frag), etc. in

# TIBCO BusinessWorks (5.x or 6.x)
mkdir -p tibco-source/OrderProject
# copy Processes/**/*.process (or **/*.bwp), *.substvar, shared resources, schemas in

# Java / .NET / Python microservice — copy it in …
mkdir -p microservice-source/order-service
# … or clone it (shallow, git-ignored, commit SHA recorded):
python scripts/repo_connect.py --repo https://github.com/acme/order-service --branch main

# Technical Design Document (see templates/tdd-input-template.md)
mkdir -p tdd-source/OrderPlatform
# copy your TDD (.md / .docx / .pdf), any Excel/CSV data-mapping files and schemas in

# Celigo integrator.io
mkdir -p celigo-source/OrderProcessingIntegration
# copy your integration.json, flows/exports/imports/connections/*.json, scripts/*.js in
```

Then:

```
/source-connect
/analyze
```

To clone instead of copying, run `/repo-connect <git-url>` in Copilot Chat. It continues like
`/source-connect`.

`/source-connect` asks:
- which platform and which subfolder;
- whether the source is part of a project, and the project's **short name** (e.g. `OrderMgmt`),
  which becomes the prefix of the output folders. A standalone interface gets no prefix.

`/analyze` then writes the scored inventory and the gap report to `.migration-staging/`.
Review them before selecting anything for migration.

This is read-only against the source and writes nothing to Boomi, so it's safe to run
repeatedly. `migration-output/` stays empty (only `.gitkeep`) until `/migrate` Step 0 creates the
interface folders. You can analyze several sources across platforms in the same session by
re-running `/source-connect` with a different platform and subfolder.

The end-to-end walkthrough is in [`GUIDE.md`](GUIDE.md).

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `/` shows no commands in Copilot Chat | Prompt files setting not enabled, VS Code not restarted, or the files ended up in `.github/copilot/prompts/` instead of the correct `.github/prompts/` |
| `boomi_env_check.py --test-auth` fails with HTTP 401/403 | Wrong `BOOMI_USERNAME`/`BOOMI_API_TOKEN`, or token doesn't have API access enabled for the account |
| `iib_msgflow_parser.py` reports many `unrecognized-type` nodes | Custom/vendor IIB nodes not in the canonical mapping table — add them to `NODE_TYPE_TO_BOOMI` in `scripts/iib_msgflow_parser.py` and to the conversion table in `.github/sources/iib.md` |
| `webmethods_parser.py` finds no `flow.xml`/`java.frag` | Confirm the subfolder is a complete package directory (`manifest.v3` at its root, `ns/` tree beneath it), not a partial file selection |
| `celigo_parser.py` reports "No flow JSON files found" | Flow definitions must sit in a folder named `flows/` (at any depth under the subfolder, e.g. `integrations/<id>/flows/*.json`). Check the export is complete |
| `/repo-connect` refuses with "The repository URL contains credentials" | Intentional. Remove the user name / token from the URL and authenticate with your git credential helper, SSH key or `gh auth login` |
| `/repo-connect` fails with "gh fallback also failed" | Both `git clone` and `gh repo clone` failed: check network access to the Git host, the branch name and your authentication. Or copy the code in and use `/source-connect` |
| `migration-output/<folder>/ does not exist yet` | Expected before `/migrate`. Analysis and plan files live in `.migration-staging/<plan-key>/MigrationPlan/`; interface folders are created only by `/migrate` Step 0 |
| `coverage_verifier.py check` reports FAIL | A source step, mapping, connection or contract isn't mapped to a Boomi component or given a merged / native / dropped / blocked disposition. `/migration-plan` fixes the design before showing the plan |
| An integration is BLOCKED in the gap report | Its core logic is unknown (trigger, system, data contract, a step's behaviour, mapping rules, a missing called service). Supply the information at `/migration-plan`; it is never built as a skeleton |
| `/migrate` reports components stuck in `blocked` | A dependency cycle, or a `{{component:X}}` token referencing a component not in this run — fix the blueprint via `/migration-plan`, don't hand-edit the token |
| `/deploy --env prod` refuses to run | STG deployment for that item hasn't been confirmed successful in the current session, or an unresolved placeholder credential was found — both intentional |
| `[QUALITY GATE] <process> not pushed` | `process_quality.py` found a production defect (missing Try/Catch, audit or handler slot, unwired path, skeleton, secret). Fix the process XML and re-run `/push`; never remove the error handling or audit slots to pass the gate |
| `handlers.json not found` | `/migration-plan` did not finish the handler step. Run `python scripts/handler_config.py verify --flow-name <name>` (or `freeze` for placeholder mode) |
| `ModuleNotFoundError: openpyxl` / `pypdf` | `pip install openpyxl pypdf` — needed only for TDD input with Excel mapping files or PDFs (`pdftotext`, from poppler-utils, is used first for PDFs) |
| `ModuleNotFoundError: lxml` | Run `pip install lxml` — required for the IIB msgflow/DFDL parsers and the webMethods `flow.xml` parser |
| `/source-connect <name>` says the subfolder doesn't exist | Add it under the right platform folder first — see that folder's `README.md`; it never searches outside that platform's own folder |
| A script under `scripts/` throws a traceback | Expected behavior is for Copilot to diagnose, fix, log the fix to `.activity-log/script-fixes.md`, and retry automatically — see the "Self-Correcting Scripts" section of `.github/copilot-instructions.md`. If it stops and reports instead, the failure was ambiguous enough to need your input |
