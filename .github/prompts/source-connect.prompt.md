---
name: source-connect
description: "Select a source platform (IBM IIB, webMethods, Celigo, TIBCO, Java/.NET/Python microservice, or a TDD) and a subfolder to migrate from / build from"
agent: agent
argument-hint: "[subfolder-path]"
---

# /source-connect [subfolder-path]

## Goal
This is the generic entry point for every supported source. It replaces the old IIB-only
`/IIB-Connect`. The source files live inside this repo, under the platform's top-level folder:
`iib-source/`, `webmethods-source/`, `celigo-source/`, `tibco-source/`, `microservice-source/`
or `tdd-source/`. To take the source **from a Git repository** instead of copying files in,
use `/repo-connect`. It clones into the same folders and then continues exactly as this
command does from step 3.

## Steps

1. If no source platform is already selected for this session, present the menu:
   ```
   Select the source application:

   1. IBM IIB
   2. webMethods
   3. Celigo
   4. TIBCO
   5. TDD (build Boomi processes from a Technical Design Document)
   6. Java / .NET / Python microservice (APIs, scheduled jobs, message listeners)
   ```
   Store the choice as the session's `source_type` (`iib` | `webmethods` | `celigo` | `tibco` | `tdd` | `microservice`) —
   every subsequent command (`/analyze`, `/migration-plan`, `/migrate`, etc.) reads this to
   know which parser set and mapping rules to apply.

2. Resolve the subfolder:
   - If `subfolder-path` was given as an argument, use it directly.
   - Otherwise list the existing subfolders under the selected platform's top-level folder
     (`iib-source/`, `webmethods-source/`, `celigo-source/`, `tibco-source/`, `microservice-source/` or `tdd-source/`) and ask which one, or point
     to that folder's `README.md` if none exist yet.
   - If the given subfolder doesn't exist under the right platform folder, say so plainly
     and stop — never fall back to searching another platform's folder or elsewhere in the
     filesystem.

2a. **Project and output-folder naming.** The output folder of every interface is created
   at `/migrate` Step 0 as `migration-output/<ProjectShort>_<Interface>/`, or as
   `migration-output/<Interface>/` when the interface is not part of a project. Ask the
   architect in one question:
   - Is this source part of a project?
   - If yes, what is the project name, and what short name should be used as the folder prefix?
     Offer `python scripts/output_layout.py suggest-short --name "<project name>"` as a
     suggestion only, and let the architect confirm or edit it (2–24 letters/digits, e.g.
     `OrderMgmt`).
   Record the answer:
   `python scripts/output_layout.py set-session --source-type <type> --subfolder <subfolder> --project-name "<name>" --project-short <Short>`
   (or `--standalone`). Never invent the short name.

3. Check `preferred_connections.md` for a prior entry matching this `(source_type,
   subfolder)` pair; reuse any recorded notes instead of re-deriving them.

4. Walk the resolved subfolder recursively and classify every file, per the selected
   platform:

   **IBM IIB** — `*.msgflow` (flows), `*.esql` (ESQL modules), `*.java` under a JavaCompute
   node (JavaCompute), `*.xsd` with a `dfdl:` namespace (DFDL schemas), `*.subflow`
   (subflows). Uses `scripts/iib_ir_adapter.py` on the whole application (on top of the
   `scripts/iib_*.py` msgflow, ESQL, JavaCompute and DFDL parsers).

   **webMethods** — `manifest.v3` (package identity/dependencies), `ns/**/node.ndf` /
   `node.idf` (element metadata/signatures), `ns/**/flow.xml` (FLOW service steps),
   `ns/**/java.frag` + `code/source` (Java services), IS document types/WSDL/XSD/DTD,
   adapter/messaging/security config. Uses `scripts/webmethods_parser.py`. Prefer a complete
   package directory over hand-picked files — `manifest.v3` and cross-namespace references
   make dependencies essential.

   **Celigo** — `integration.json` (container), `flows/*.json`, `exports/*.json`,
   `imports/*.json`, `connections/*.json` (sanitized), `scripts/*.js` (JavaScript hooks),
   lookups, file definitions, API definitions. Uses `scripts/celigo_parser.py`.

   **TIBCO** — BusinessWorks 5.x `Processes/**/*.process` or 6.x `**/*.bwp`, `*.substvar`
   global variables, shared resources (`*.sharedjdbc`, `*.sharedhttp`, `*.sharedjmscon`,
   `*.httpConnection`, …), `*.xsd`/`*.wsdl`/`*.dtd`. Uses `scripts/tibco_parser.py`. Prefer a
   complete project directory over hand-picked files — Call Process references and shared
   resources make dependencies essential.

   **TDD** — a Technical Design Document (`.md`/`.txt`/`.docx`/`.pdf`, optionally with `.xlsx`/`.csv`
   data-mapping files it refers to; start from `templates/tdd-input-template.md`) describing integrations, systems, data contracts,
   process flows and mappings. There is no legacy code: the TDD is the requirement. Uses
   `scripts/tdd_parser.py`. Tell the architect that gaps in the TDD are reported (missing
   logic is a BLOCKER; missing connection values become placeholders).

   **Java / .NET / Python microservice** — Java/Kotlin (`pom.xml` / `build.gradle`, Spring Boot,
   JAX-RS), C# (`*.csproj`, ASP.NET Core controllers / minimal APIs, BackgroundService, Azure
   Functions) and Python (`requirements.txt` / `pyproject.toml`, FastAPI, Flask, Celery,
   APScheduler) sources. Also config files (`application*.yml/properties`, `appsettings*.json`,
   `.env`): keys only, values are never echoed. Test sources are counted, not migrated. Uses
   `scripts/microservice_parser.py`. Flag (don't echo) hard-coded credentials or PII.

5. If the subfolder appears to contain a compressed/packaged export (a `.bar` file for IIB,
   a package ZIP for webMethods) rather than extracted source, say so and ask the architect
   to extract it into the same subfolder first — never attempt to parse a binary/zip
   directly.

6. Print an inventory table for what was found (names, counts, and — for IIB — the
   associated ESQL/JavaCompute/DFDL per flow, matching the prior single-source behavior).

7. Write the inventory to `.migration-staging/_inventory/repo-inventory.md`, with a first line `source_type: <iib|webmethods|celigo|tibco|tdd|microservice>` so later commands can reload the right `.github/sources/` guide.

8. Record `(source_type, subfolder path)` in `preferred_connections.md` if new.

9. Prompt: "Run `/analyze` to score these for migration complexity."

## Output
`.migration-staging/_inventory/repo-inventory.md` — scoring is `/analyze`'s job, not this
command's.
