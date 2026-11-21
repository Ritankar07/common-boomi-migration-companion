# Common Boomi Migration Companion

> One Copilot-native companion for moving integrations to Boomi from **any** source: IBM IIB/ACE,
> IBM webMethods, TIBCO BusinessWorks, Celigo, Java / .NET / Python microservices, or a
> Technical Design Document. Repository / folder name: `common-boomi-migration-companion`.

### GitHub Copilot + Boomi AtomSphere — IBM IIB/ACE, webMethods, Celigo, TIBCO and Java / .NET / Python microservice migration — or build from a Technical Design Document

> AI-assisted workflow for migrating IBM Integration Bus / App Connect Enterprise, IBM
> webMethods, TIBCO BusinessWorks, Celigo integrator.io and Java / .NET / Python microservices into native Boomi
> AtomSphere components, through a **single unified migration framework**: one common
> Intermediate Representation, one dependency-resolved generation/push pipeline, one
> automatic validation phase, with source-specific parsing as the only thing that differs
> per platform. Built entirely on GitHub Copilot's own customization features — prompt
> files (`.github/prompts/`) for slash commands and custom instructions
> (`.github/copilot-instructions.md`) for the shared knowledge base — plus the standalone
> Boomi Companion Agent Skill for platform knowledge. No Claude Code or Claude plugin
> system required anywhere in this workspace.
> Sibling workspace to [`aina-services-interop-boomi-companion`](https://github.com/Ritankar07/aina-services-interop-boomi-companion)
> (Java/.NET/Python → Boomi). Built for LTM (Arch Insurance) Interop Team / Center for Enablement.

---

## Core Migration Concept

This started as an IIB-only accelerator and has been extended into a genuine multi-source
framework rather than separate per-platform tools. Each platform has its own source folder and
parser, but everything downstream — blueprint generation, dependency-resolved component
creation, push, and automatic validation — is shared:

```
                    Migration Framework
                           |
          +----------------+----------------+
          |                |                |
        IIB Adapter    webMethods Parser  Celigo Parser
          |                |                |
          v                v                v
   (wraps existing)   flow.xml/manifest  JSON resources
          |                |                |
          +----------------+----------------+
                           |
              Common Intermediate Representation
                    (scripts/common_ir.py)
                           |
              /migration-plan -> /migrate -> validate
```

There is no separate source repository for any platform — you drop artifacts into a
subfolder under that platform's own folder inside this repo, then point `/source-connect`
at it:

| Platform | Source folder | Source artifacts |
|---|---|---|
| IBM IIB / ACE | [`iib-source/`](iib-source/) | `.msgflow`, `.esql`, JavaCompute `.java`, DFDL `.xsd` |
| IBM webMethods | [`webmethods-source/`](webmethods-source/) | `manifest.v3`, `flow.xml`, `node.ndf`/`node.idf`, `java.frag` |
| Celigo integrator.io | [`celigo-source/`](celigo-source/) | `integration.json`, `flows/exports/imports/*.json`, `scripts/*.js` |
| Technical Design Document (TDD) | [`tdd-source/`](tdd-source/) | `.md` / `.docx` / `.pdf` TDD plus optional `.xlsx`/`.csv` data-mapping files (template: [`templates/tdd-input-template.md`](templates/tdd-input-template.md)) |
| Java / .NET / Python microservice | [`microservice-source/`](microservice-source/) | Spring / JAX-RS, ASP.NET Core / Azure Functions, FastAPI / Flask / Celery code + build and config files. Copy in (`/source-connect`) **or** clone from Git (`/repo-connect`) |
| TIBCO BusinessWorks 5.x / 6.x | [`tibco-source/`](tibco-source/) | `Processes/**/*.process` (BW5), `**/*.bwp` (BW6), `*.substvar`, shared resources, `*.xsd`/`*.wsdl` |

The authoritative mapping specification for IIB, webMethods and Celigo is vendored at
[`references/migration-mapping/celigo-webmethods-iib-mapping.md`](references/migration-mapping/celigo-webmethods-iib-mapping.md) —
`.github/copilot-instructions.md`'s conversion tables are a working summary of it.

---

## Three-Pillar Architecture

**1. GitHub Copilot (AI Engine)** — custom slash commands (`.github/prompts/*.prompt.md`)
drive parsing, blueprint generation, and architect-facing summaries; `.github/copilot-instructions.md`
is auto-loaded into every chat so generated components match platform conventions across
every source platform.

**2. Official Boomi Skill (Knowledge Base)** — uses the standalone
[`boomi-integration`](https://github.com/OfficialBoomi/boomi-integration) Agent Skill (the
GitHub Copilot-compatible form of Boomi Companion — see "Official Boomi Companion" below)
for component definitions and platform-approved structures. `references/` is a synced local
copy of this skill's reference material, so validation works even without installing the
skill itself.

**3. Python Automation (Platform Integration)** — `scripts/` contains the source-side
parsers (`iib_ir_adapter.py`, `webmethods_parser.py`, `celigo_parser.py`, `tibco_parser.py`, `tdd_parser.py`), the common IR
(`common_ir.py`), the dependency-resolved push pipeline (`dependency_resolver.py`), the
automatic validator (`migration_validator.py`), the placeholder tracker
(`placeholder_registry.py`), and the AtomSphere API automation (`boomi_*.py`).

---

## Enterprise Governance & Control

- **Human gates** — nothing is auto-promoted. Explicit typed approvals (`YES MIGRATE`,
  `APPROVE PLAN`) are required before blueprint generation and before component generation
  begins. Once approved, `/migrate` runs end-to-end automatically — it does not stop to ask
  for confirmation after every component (see "Important Operating Principles").
- **Full audit trail** — every run writes a scored analysis report, migration plan,
  generated components, dependency-resolution log, and an automatic post-migration
  validation report to `migration-output/<ProjectShort>_<Interface>/`, versionable in Git.
- **Credential security** — credentials live only in a gitignored `.env`; nothing is
  embedded in generated components; missing source configuration becomes a tracked,
  unmistakable placeholder (`<PLACEHOLDER_...>`) rather than a fabricated real-looking
  value or a blocked migration.
- **Platform-spec compliance** — generated components are checked against official Boomi
  reference materials before any push.
- **Self-correcting automation** — if a script under `scripts/` fails, Copilot diagnoses and
  fixes the script itself (never credentials, gates, scoring rules, or validation logic —
  see `.github/copilot-instructions.md`), logs the fix to `.activity-log/script-fixes.md`,
  and retries, rather than just reporting the failure back.

---

## Migration Journey

| Step | Command | What happens |
|---|---|---|
| 1. Select source & connect | `/source-connect` or `/repo-connect` | Choose IBM IIB, webMethods, Celigo, TIBCO, microservice or TDD, then a subfolder (or clone a Git repo into it); confirm the project short name used as folder prefix |
| 2. Discover & score | `/analyze` | Parse everything into a common IR; classify **GREEN / AMBER / RED** — rubric differs by platform, output shape doesn't |
| 3. Select | `/select-flows` | Architect picks what migrates now — confirms `YES MIGRATE` |
| 4. Generate blueprint | `/migration-plan` | Full component-by-component blueprint, connector selection, error-handling/audit/listener architecture plan, placeholder plan — `APPROVE PLAN` gate |
| 5. Migrate | `/migrate` | Identifies all components + dependencies, generates them, pushes in dependency-resolved order (real componentIds substituted into dependents), then **automatically validates** — no separate step needed |
| 6. Fix anything flagged | `/push` (only if the validation report shows gaps) | Explicit, choice-driven re-push |
| 7. Deploy | `/deploy` | Controlled promotion: Dev → Staging → Production |
| 8. Document | `/document` | TDD, mapping spec, migration report (including the validation report and placeholder list) → Markdown or Confluence |

```
/source-connect (pick platform + subfolder)
       ↓
     /analyze (scores inline, any platform)
       ↓
   /select-flows → YES MIGRATE
       ↓
   /migration-plan → APPROVE PLAN
       ↓
   /migrate  — generate → push in dependency order → resolve real componentIds →
              substitute into dependents → continue until all created →
              AUTOMATIC VALIDATION → report
       ↓ shows: "What next? /push (only if the report flagged gaps) /document /unittest"
   /push     (explicit — choice menu: all pending / new only / changed only / one component)
       ↓ shows: "What next? /deploy /document /unittest /debug"
   /deploy   (package + deploy to STG then PROD)
       ↓ shows: "What next? /debug /document /unittest"
   /debug    (if something fails)
```

---

## Technical Artifact Decoding

Full conversion tables for every platform — msgflow/ESQL/JavaCompute/DFDL for IIB,
FLOW steps/Java services for webMethods, flows/exports/imports/JS hooks for Celigo — live in
`.github/copilot-instructions.md`, matched 1:1 against the reference docs under
`references/steps/` and `references/components/` so `/migrate`'s validation step has
something concrete to check against. See that file for the full tables; the summary:

| Platform | Complex logic construct | Boomi target |
|---|---|---|
| IIB | JavaCompute (external I/O) | Custom Extension — flagged RED, manual review |
| IIB | ESQL `FOR`/`WHILE`/`THROW` | Map looping / Data Process / Try-Catch |
| webMethods | Java service | Native shapes/Groovy/custom connector — flagged for review |
| webMethods | `BRANCH`/`LOOP`/`REPEAT`/`SEQUENCE`/`EXIT` | Decision/Route/document flow/connector retry/Try-Catch, designed shape by shape from the parsed step tree (`--outline`) |
| webMethods | MAP (MAPCOPY / MAPSET / transformers), adapter services, document types | Real field-level Map lines, connector operations, profiles from document-type fields |
| webMethods | Main flow + many called flow services | **One Boomi process per integration entry point**; single-use callees folded in; flows shared by 2+ integrations become common subprocesses (proposed in the plan; redesigned from Boomi's perspective where better) |
| TIBCO | Process with starter + Call Process chain | **One `MAIN_` Boomi process per integration**; single-use called processes folded in; processes shared by 2+ integrations become `Common_` subprocesses (grouping proposed in the plan) |
| TIBCO | Mapper/Assign, Java, checkpoint, custom plugin | Map (one per input message) / port algorithm (AMBER) / redesign (RED) / unknown plugin → BLOCKER (reported, not built) |
| Microservice | REST endpoint / `@Scheduled` / message listener | `LISTENER_` + `MAIN_<Handler>` per entry point; API Service Component per controller; HTTP Client / Database / Event Streams / JMS operations from the code's I/O; DTOs → profiles; MapStruct / AutoMapper / setters → Map; `@ControllerAdvice` → error responses; WebSocket / SSE / ML → BLOCKER |
| Celigo | JavaScript hook | Map function/Data Process/Decision/subprocess — never auto-translated |
| Celigo | Router/branch | Decision or Route |

**Connector preference (all platforms)**: outbound REST/HTTP calls default to Boomi
**HTTP Client**; **REST Client** is used only when HTTP Client can't satisfy a specific
requirement, with the reasoning recorded in the blueprint. See
`.github/copilot-instructions.md`'s "Boomi Connector Selection".

**Every listener/API process** gets: an API Service Component with headers/resource paths
declared, the Passthrough-Start subprocess architecture (business logic never embedded
directly in the listener), and a thin `LISTENER_` that calls the `MAIN_` process — see "Boomi API Processes" and
"Listener Process Architecture" in `.github/copilot-instructions.md`.

**Every process** is built to [`.github/boomi-production-standards.md`](.github/boomi-production-standards.md):
- **Structure:** modular `LISTENER_` / `MAIN_` / `Common_` processes.
- **Error handling:** Try/Catch on every process, with connector-level retries.
- **Auditing:** every `MAIN_` audits START / END / ERROR, metadata only.
- **Common handlers:** the error and audit handlers are called through a Process Route
  configured in `.env`, or are `[PLACEHOLDER]` Notify slots when the project has none.
- **Quality gate:** `scripts/process_quality.py` blocks the push of any process without Try/Catch,
  audit or handler slots, or with unwired paths, skeleton content or hard-coded secrets.
- **No skeletons:** an integration whose core logic is unknown is **not built**. It is reported
  as BLOCKED with its gaps (`scripts/build_readiness.py`).

**Migration pattern**: `Analyze → IR → Blueprint (approve) → Generate → Push (dependency-resolved) → Validate (automatic) → Document`

---

## Automatic Post-Migration Validation

`/migrate` runs `scripts/migration_validator.py` itself — no separate command needed —
checking component completeness, reference resolution, and process structure, and produces
a report like:

```
Migration Validation
====================

Status: PASSED WITH WARNINGS

Components:
  Created:     24
  Expected:    24
  Missing:      0

References:
  Valid:       37
  Broken:       0

Processes:
  Valid:       8
  Warnings:    2
  Errors:      0

Warnings:
  - CustomerAPI password uses placeholder value.
  - Cross Reference value was not available and was created with placeholder.

Overall Status: PASSED WITH WARNINGS
```

Every placeholder used because the source didn't have a real value shows up here and in
`scripts/placeholder_registry.py`'s report section — the migration never stops to ask for
each one individually.

---

## Quick Start

```bash
pip install requests python-dotenv lxml openpyxl pypdf

git clone https://github.com/YOUR-ORG/common-boomi-migration-companion
cd common-boomi-migration-companion
code .

cp .env.template .env
# Fill in BOOMI_API_URL, BOOMI_USERNAME, BOOMI_API_TOKEN, BOOMI_ACCOUNT_ID, etc.

python scripts/boomi_env_check.py --test-auth

# Add source artifacts to the relevant platform folder, e.g.:
mkdir -p iib-source/MyIibApp            # or webmethods-source/MyPackage, celigo-source/MyIntegration, tibco-source/MyProject, tdd-source/MyDesign
```

Then in VS Code: **Settings → search "prompt files" → enable the prompt files setting
(`chat.promptFiles`, or confirm `.github/prompts` is listed under
`chat.promptFilesLocations` on newer VS Code builds) → restart VS Code if it doesn't pick
them up immediately.** Open Copilot Chat, type `/source-connect`, and continue with `/` to
see the rest of the commands (they live in `.github/prompts/`, VS Code and Visual Studio's
real default location for prompt files — not `.github/copilot/prompts/`, which some blog
posts suggest but isn't recognized out of the box).

---

## Slash Commands

| Command | What It Does |
|---|---|
| `/source-connect` | Choose a source platform (IIB / webMethods / Celigo / TIBCO / TDD / microservice) and a subfolder of files copied into this repo |
| `/repo-connect` | Clone a Git repository (or copy a local checkout) into the platform's source folder, record origin + commit SHA, then continue like `/source-connect` |
| `/analyze` | Parse everything for the connected platform into the common IR; score GREEN/AMBER/RED |
| `/select-flows` | Pick what to migrate now; confirm `YES MIGRATE` |
| `/migration-plan` | Full blueprint — components, connector selection, error/audit/listener architecture, placeholders — before anything is generated |
| `/migrate` | Generate components, push in dependency-resolved order, then automatically validate |
| `/mapping` | Build/fix a Boomi Map component — standalone or auto-invoked by `/migrate` |
| `/push` | Explicit, choice-driven push for anything not yet in Boomi or changed since its last push |
| `/deploy` | Package + deploy to STG or PROD |
| `/document` | TDD, mapping spec, migration report (incl. validation + placeholders) → Markdown or Confluence |
| `/unittest` | Test cases + Boomi Test mode checklist |
| `/debug` | Fetch execution logs, diagnose failures |
| `/pull-component` | Modify an existing AtomSphere component |
| `/marketplace` | Search Boomi Marketplace before hand-migrating a connector |
| `/feasibility-detail` | Deeper re-assessment of one item beyond the `/analyze` summary score |
| `/sync-references` | Refresh local copy of official Boomi reference docs |
| `/tidy` | Clean workspace artifacts |

---

## Credential Model (shared with sibling workspace)

```
BOOMI_API_URL=https://api.boomi.com      # root URL only
BOOMI_USERNAME=your.email@company.com    # separate from token
BOOMI_API_TOKEN=raw_token_here           # raw, NOT base64 — encoded at runtime
BOOMI_ACCOUNT_ID=your_account_id
BOOMI_TARGET_FOLDER=folder_guid_here     # default folder for new components
BOOMI_ENVIRONMENT_ID_STG=...
BOOMI_ENVIRONMENT_ID_PROD=...
BOOMI_TEST_ATOM_ID=atom_guid
```

Source is not a credential — it's selected per-session via `/source-connect` against one of
the source folders inside this repo.

Full reference: [`.env.template`](.env.template). Verify with `python scripts/boomi_env_check.py --test-auth`.

---

## Folder Structure

```
iib-source/                   ← IBM IIB/ACE artifacts, one subfolder per app
webmethods-source/            ← IBM webMethods packages, one subfolder per package
celigo-source/                ← Celigo integrations, one subfolder per integration
tibco-source/                 ← TIBCO BusinessWorks projects (BW 5.x / 6.x), one subfolder per project
tdd-source/                   ← Technical Design Documents (+ Excel/CSV mapping sheets), one subfolder per project
microservice-source/          ← Java / .NET / Python services (copied in, or cloned by /repo-connect — clones are git-ignored)
.github/
  copilot-instructions.md     ← Multi-source knowledge base + scoring rules + self-correction policy (auto-read by Copilot)
  prompts/                     ← All slash commands (.github/prompts/*.prompt.md — the real default location)
  skills/                      ← (optional) Agent Skills you install, e.g. boomi-integration
.migration-staging/           ← Analysis + plan before /migrate Step 0 (inventory, source IR, gap report, blueprints)
migration-output/             ← Only .gitkeep until /migrate Step 0 creates, per interface:
  <ProjectShort>_<Interface>/  ← e.g. OrderMgmt_CustomerOrder (no prefix for a standalone interface)
    processes/  connections/  profiles/  maps/  properties/   ← generated Boomi component XML, by type
    MigrationPlan/             ← blueprint, plan files, project.json, component-registry.json, placeholders.json
    TestCases/                 ← test cases, API test data, Postman collections
    Documentations/            ← TDD, mapping spec, migration report
    logs/                      ← activity.jsonl, generation summary, validation report, deploy/debug logs
  <ProjectShort>_Shared/       ← Common_ subprocesses and connections/profiles shared by 2+ interfaces
scripts/                      ← Python automation
  common_ir.py                 ← Shared Intermediate Representation (all source platforms)
  iib_ir_adapter.py             ← Wraps the existing, unmodified IIB parsers into the common IR
  iib_msgflow_parser.py / iib_esql_parser.py / iib_javacompute_scanner.py / iib_dfdl_parser.py / iib_scorer.py
  webmethods_parser.py          ← webMethods package: node inventory, structured flow tree, MAP field mappings, adapters, triggers, document types
  celigo_parser.py               ← Parses integration/flow/export/import/JS-hook JSON into the common IR
  microservice_parser.py         ← Java / .NET / Python: endpoints, jobs, listeners, reached code, I/O, DTOs, mappings
  repo_connect.py                ← /repo-connect: shallow, git-ignored clone into <platform>-source/, commit SHA recorded
  output_layout.py               ← Project short name, plan key, /migrate Step 0 (per-interface output folders)
  export_postman.py              ← Postman v2.1 collections from API test data in TestCases/
  build_readiness.py             ← Classifies gaps (BLOCKER / PLACEHOLDER / REVIEW) and decides what can be built
  handler_config.py              ← Common error/audit handler config (.env), Process Route verification, slot XML
  process_quality.py             ← Production quality gate on generated process XML (run before every push)
  tdd_parser.py                  ← Parses a TDD (.md/.docx/.pdf + .xlsx/.csv mapping files) into the common IR
  tibco_parser.py                ← Parses BW5 .process / BW6 .bwp projects (call graph, activities, resources) into the common IR
  dependency_resolver.py        ← Create → push → resolve real componentId → substitute → continue
  migration_validator.py        ← Automatic post-migration validation report
  placeholder_registry.py       ← Tracks every placeholder used for missing source configuration
  component_registry.py         ← componentId/type/dependency/status tracking per item
  boomi_*.py                    ← AtomSphere API automation (push/deploy/pull/logs/etc.)
  confluence_push.py            ← Publish documentation to Confluence Cloud
templates/                    ← Blueprint, TDD, and mapping-spec templates
references/                   ← Synced official Boomi reference material + the mapping specification
  migration-mapping/           ← celigo-webmethods-iib-mapping.md (authoritative source-to-Boomi spec)
.activity-log/
  script-fixes.md               ← Log of any self-correction Copilot applied to a script
preferred_connections.md      ← Connection reuse registry (per platform + subfolder)
.env                          ← Credentials (gitignored — create from .env.template)
```

---

## Relationship to the Java/.NET/Python Companion

This workspace is deliberately structured to mirror
[`aina-services-interop-boomi-companion`](https://github.com/Ritankar07/aina-services-interop-boomi-companion)
so the two can share the Boomi-side scripts (`boomi_push.py`, `boomi_deploy.py`, etc.), the
credential model, the governance gates, and the documentation pipeline. Only the
**source-side parsing layer** (`iib_ir_adapter.py`, `webmethods_parser.py`,
`celigo_parser.py`, `common_ir.py`) and the `/analyze`–`/migration-plan`–`/migrate` logic
differ, because each platform's artifact model is fundamentally different from a REST
codebase's (controllers/services/DTOs) — that's exactly why the common IR exists, so the
rest of the pipeline (blueprint format, dependency resolution, validation, documentation)
doesn't have to differ per platform.

## Official Boomi Companion (GitHub Copilot install)

Boomi Companion is built primarily as a **Claude Code plugin**; the full plugin experience
(marketplace, commands like `/freshies`) is Claude-only. For GitHub Copilot, install the
underlying **standalone Agent Skill** instead — same platform knowledge, no plugin
commands:

```bash
gh skill install OfficialBoomi/boomi-integration
gh skill install OfficialBoomi/boomi-marketplace
```

This installs to `.github/skills/<skill-name>/` (Copilot's project-scope default for `gh
skill install`). If your `gh` CLI doesn't support skill installs, clone
[`OfficialBoomi/boomi-integration`](https://github.com/OfficialBoomi/boomi-integration)
manually and copy its contents into `.github/skills/boomi-integration/`.

This workspace adds the multi-source migration-specific layer (flow analysis, feasibility
scoring, selection, blueprint generation, dependency-resolved generation, automatic
validation) on top — that layer lives entirely in `.github/prompts/` and `scripts/`, and
works whether or not you install the Boomi skill. The skill is a knowledge boost for
Copilot, not a dependency of this workspace's commands.

## Documentation

- [`GUIDE.md`](GUIDE.md) — full workflow guide
- [`SETUP-AND-EXECUTION.md`](SETUP-AND-EXECUTION.md) — step-by-step setup
- [`preferred_connections.md`](preferred_connections.md) — connection reuse registry
- [`references/migration-mapping/celigo-webmethods-iib-mapping.md`](references/migration-mapping/celigo-webmethods-iib-mapping.md) — the authoritative source-to-Boomi mapping specification

## License

Custom-built for LTM internal use. The Boomi Companion skill and reference material vendored
under `references/` are licensed under
[BSD-2-Clause](https://github.com/OfficialBoomi/boomi-integration/blob/main/LICENSE) (see
also `references/LICENSE-boomi-integration.txt`).

## Per-source guides

Source-specific behavior lives in separate files so one platform can be changed without
affecting the others: [`.github/sources/iib.md`](.github/sources/iib.md),
[`.github/sources/webmethods.md`](.github/sources/webmethods.md),
[`.github/sources/celigo.md`](.github/sources/celigo.md),
[`.github/sources/tdd.md`](.github/sources/tdd.md) (TDD input),
[`.github/sources/tibco.md`](.github/sources/tibco.md) (draft mapping — not in the authoritative mapping doc). Cross-source rules stay in
`.github/copilot-instructions.md`.

## Main processes and coverage check

Each integration is built as one `MAIN_<IntegrationName>` process holding all its logic and
mappings; only functionality shared across integrations becomes a `Common_<name>` subprocess.
After the redesign, `scripts/coverage_verifier.py` checks `MigrationPlan/coverage.json` so no
source step, mapping, connection, data contract or webMethods flow service is missed — each
is mapped to a Boomi component or explicitly merged/native/placeholder/dropped with a reason.

## Building from a Technical Design Document (TDD → Boomi)

The same pipeline also builds **new** integrations: write a Technical Design Document from
[`templates/tdd-input-template.md`](templates/tdd-input-template.md), drop it (plus any Excel/CSV data-mapping files it references) in
`tdd-source/<project>/`, run `/source-connect` → "TDD", then `/analyze` →
`/migration-plan` → `/migrate`. Gaps in the TDD (missing endpoints, schemas, rules, ambiguous
steps) are reported as BLOCKERS (connection/credential/environment values become placeholders) — never guesses, never skeleton processes — and `/document` produces the
as-built TDD afterwards.

## Common error and audit handlers

Set them once in `.env`:
- `ERROR_HANDLER_MODE` and `AUDIT_HANDLER_MODE`: `process_route` or `placeholder`.
- The Process Route component IDs and route keys.
- `HANDLER_PROPERTY_MAP`: which dynamic properties your handlers read.

Then check the configuration:

```
python scripts/handler_config.py status
python scripts/handler_config.py verify --flow-name <name>   # pulls the Process Route, checks route keys
```

If the modes are blank, `/migration-plan` asks before building anything. If the project has no
handlers, every slot is a labelled `[PLACEHOLDER]` Notify, so the real handler can be dropped in
later without redesigning the process.

## Output folders

`migration-output/` holds only `.gitkeep` until a migration runs. `/analyze` and `/migration-plan`
work in `.migration-staging/`. `/migrate` Step 0 (`scripts/output_layout.py step0`) then creates
one folder per approved interface: `migration-output/<ProjectShort>_<Interface>/`, with
`processes/ connections/ profiles/ maps/ properties/ MigrationPlan/ TestCases/ Documentations/ logs/`.
`<ProjectShort>` is the short project name the architect confirmed at `/source-connect` or
`/repo-connect`, and is omitted for a standalone interface. Components shared by several
interfaces go to `<ProjectShort>_Shared/`.
