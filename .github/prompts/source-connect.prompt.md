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

Ask as little as possible. Work out the platform and subfolder yourself when the answer is
unambiguous, and never ask about the project name: it is defaulted (step 2a) and listed in the
plan, where the architect can change it with `MODIFY PLAN`.

1. **Platform.** If the argument is a path under a platform folder (e.g. `webmethods-source/OrderPkg`),
   or only one platform folder contains a subfolder, use that platform without asking. Otherwise,
   if no source platform is already selected for this session, present the menu:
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
   - Otherwise, if the platform folder holds exactly one subfolder, use it. If it holds several,
     list them and ask which one (the only question in this command). If none exist yet, point
     to that folder's `README.md`.
   - If the given subfolder doesn't exist under the right platform folder, say so plainly
     and stop — never fall back to searching another platform's folder or elsewhere in the
     filesystem.

2a. **Project and output-folder naming (no question).** The output folder of every interface is
   created at `/migrate` Step 0 as `migration-output/<ProjectShort>_<Interface>/`. Default, as
   the industry convention of one source package / application / repository = one project:
   - project name = the source subfolder name;
   - short name = `python scripts/output_layout.py suggest-short --name "<subfolder>"`;
   - if the architect's message already names a project or short name, use that instead.
   Record it:
   `python scripts/output_layout.py set-session --source-type <type> --subfolder <subfolder> --project-name "<name>" --project-short <Short>`
   Say in one line which prefix will be used. It appears in the plan as consideration **C01**;
   `MODIFY PLAN: C01 <ShortName>` or `MODIFY PLAN: C01 standalone` changes it any time before
   `/migrate`.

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
   adapter/messaging/security config. Uses `scripts/webmethods_parser.py`. The subfolder can
   be one package, several packages (include the common / utility packages the integrations
   call), an IS `packages` folder, a repository (`assets/IS/Packages/<Pkg>`) or package ZIPs;
   every package inside is found. Prefer complete packages over hand-picked files:
   `manifest.v3` `requires` and cross-package INVOKEs make dependencies essential. Scheduled
   tasks are not in packages: ask the architect how each entry service is started only if
   `/analyze` can't tell.

   **Celigo** — `integration.json` (container), `flows/*.json`, `exports/*.json`,
   `imports/*.json`, `connections/*.json` (sanitized), `scripts/*.js` (JavaScript hooks),
   lookups, file definitions, API definitions. Uses `scripts/celigo_parser.py`.

   **TIBCO** — a BusinessWorks 5.x Designer project (`**/*.process`, `*.serviceagent`,
   `defaultVars/**/*.substvar`, shared resources `*.sharedjdbc` / `*.sharedhttp` /
   `*.sharedjmscon` / …) or a 6.x / CE application module (`**/*.bwp`, `META-INF/module.bwm`,
   `Resources/**/*Resource`, `*.substvar`), plus `*.xsd` / `*.wsdl` / service descriptors. An
   `.ear` / module `.jar` is unpacked automatically. Uses `scripts/tibco_parser.py`. Ask for the
   complete project (BW 6: with its `.application` project and shared modules) rather than
   hand-picked files: Call Process references, service bindings and shared resources make the
   dependencies essential. See `tibco-source/README.md`.

   **TDD** — a Technical Design Document (`.md`/`.txt`/`.docx`/`.pdf`, optionally with `.xlsx`/`.csv`
   data-mapping files it refers to; start from `templates/tdd-input-template.md`) describing integrations, systems, data contracts,
   process flows and mappings. There is no legacy code: the TDD is the requirement. Uses
   `scripts/tdd_parser.py`. Tell the architect that gaps in the TDD are reported (missing
   logic becomes a placeholder process with a note, or blocks the integration when most of it is
   unknown; missing connection values become placeholders).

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
