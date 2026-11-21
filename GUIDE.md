# Full Workflow Guide — Common Boomi Migration Companion

This walks through one migration wave end to end for any source platform,
what to expect at each step, and how each command's output feeds the next.

## 1. Connect

First, add your source artifacts to a subfolder under the right platform folder — see
[`iib-source/README.md`](iib-source/README.md), [`webmethods-source/README.md`](webmethods-source/README.md),
[`celigo-source/README.md`](celigo-source/README.md),
[`tibco-source/README.md`](tibco-source/README.md), or — to build from a
Technical Design Document — [`tdd-source/README.md`](tdd-source/README.md). There's no external repo to clone;
the source lives inside this repo.

```
/source-connect
```

Choose the platform (IBM IIB / webMethods / Celigo / TIBCO / TDD), then the subfolder. This classifies
every file into the platform's own artifact types and writes
`.migration-staging/_inventory/repo-inventory.md`. Nothing is scored yet.

## 2. Analyze and score

```
/analyze
```

Builds a `common_ir.IntegrationIR` per flow/service/integration, regardless of platform:
- **IIB**: runs the existing `iib_msgflow_parser.py`/`iib_esql_parser.py`/
  `iib_javacompute_scanner.py`/`iib_dfdl_parser.py`/`iib_scorer.py` (unchanged), wrapped by
  `iib_ir_adapter.py`.
- **webMethods**: `webmethods_parser.py` reads `manifest.v3`, walks every `flow.xml`
  (MAP/INVOKE/BRANCH/LOOP/REPEAT/SEQUENCE/EXIT), and flags any `java.frag` for manual
  review.
- **TDD**: `tdd_parser.py` reads a Technical Design Document (`.md`/`.docx`/`.pdf`)
  and builds the same IR from its integrations, flows, mappings, systems and contracts;
  ambiguities become placeholders instead of guesses.
- **TIBCO**: `tibco_parser.py` reads BW 5.x `*.process` / BW 6.x `*.bwp`, builds a call graph
  (entry process = has a starter or nothing calls it), and flags Java activities, checkpoints,
  unrecognised plugins and shared resources for the gap report.
- **Celigo**: `celigo_parser.py` reads `integration.json`, every flow's export/import/router
  structure, and scans JavaScript hooks for complexity signals — never auto-translating
  them.

Either way you get a single scored table (GREEN/AMBER/RED), with the specific rule that
drove each score, written to `.migration-staging/_inventory/analysis-report.md`.

If one item looks borderline, drill in first:

```
/feasibility-detail OrderProcessingFlow
```

## 3. Select a wave

```
/select-flows
```

Pick items for this wave — start with GREEN for wave 1. You must type **`YES MIGRATE`**
before the tool proceeds.

## 4. Generate the blueprint

```
/migration-plan
```

(Renamed from the original `/plan`.) Produces a full blueprint per item: component-by-component
mapping, transformation-logic translation, HTTP Client vs REST Client connector selection,
custom-logic (JavaCompute/Java service/JS hook) classification, error-handling plan,
listener/API architecture plan (Passthrough-Start subprocess + isolated audit branches) for
anything that's a listener/API process, API Service Component specifics for API processes,
and a placeholder plan for every configuration value the source doesn't provide. Review it
carefully — this is the last checkpoint before anything is generated. Type
**`APPROVE PLAN`** to proceed.

## 5. Migrate — generate, push, resolve dependencies, validate

```
/migrate OrderProcessingFlow
```

This is the one command that does the most work, and it runs to completion automatically
once approved — it does not stop to ask for confirmation after every component:

1. Generates each component's XML locally, writing dependency references as
   `{{component:<name>}}` tokens rather than guessed IDs.
2. Fills any missing configuration with a tracked placeholder
   (`<PLACEHOLDER_API_URL>` etc.) via `placeholder_registry.py` — never blocks on a missing
   value it can placeholder instead.
3. Runs `dependency_resolver.py`, which topologically sorts components, pushes leaves
   (connections, profiles, maps) before the processes that reference them, substitutes each
   dependency's **real** componentId into dependents just before they're pushed, and
   reuses an existing componentId from a prior run instead of re-creating it.
4. **Automatically validates** — no separate command needed — via `migration_validator.py`,
   checking component completeness, reference resolution, and process structure (error
   handling present, audit branch present for listener/API processes).
5. Prints the validation report and the placeholder report together.

If everything came back clean, you're done with this step. If the report flags a gap,
that's what step 6 is for.

## 6. Fix anything flagged, explicitly

```
/push OrderProcessingFlow
```

`/push` always shows a menu first: push all pending, new-only, changed-only, or a specific
component by name — it never assumes scope. This is the one command that's explicitly
opt-in; `/migrate` already handled the happy path automatically, going through the same
dependency-aware resolver so tokens are substituted correctly here too.

## 7. Deploy

```
/deploy OrderProcessingFlow --env stg
```

Deploy packages and promotes to STG first; PROD requires a confirmed STG run in the same
session, and a check that no unresolved placeholder credential is being deployed. Deployment
status is polled, not assumed from the initial API response.

## 8. Test and document

```
/unittest OrderProcessingFlow
/document OrderProcessingFlow --confluence
```

Test cases are derived from the blueprint's logic branches (per platform: IIB
`IF`/`CASE`/`FOR`/`THROW`, webMethods `BRANCH`/`LOOP`/`REPEAT`/`SEQUENCE`/`EXIT`, Celigo
router/branch/JS-hook conditions), plus a dedicated test for any Passthrough-Start
subprocess so business logic can be tested in Boomi Test Mode independent of the listener.
Documentation (TDD, mapping spec, migration report) goes to
`migration-output/OrderMgmt_OrderProcessing/Documentations/`, test cases to `TestCases/`, and
optionally to Confluence.

## If something breaks

```
/debug OrderProcessingFlow --execution-id <id>
```

Pulls the execution record, maps the failing shape back to the originating source
construct using the blueprint, and applies the BOOMI_THINKING framework (Boundary /
Original intent / Observed-vs-expected / Mapping / Infra) to propose a fix — including
checking whether a placeholder value is still in place where a real one is now needed.

## If a script itself fails

Any command in this workflow can hit a script-level bug rather than a migration problem.
Per `.github/copilot-instructions.md`, Copilot is expected to diagnose and fix the script
itself (never the credentials, the human gates, the scoring rubric, or validation logic),
log the fix to `.activity-log/script-fixes.md`, and retry — rather than just handing you a
traceback. If it can't resolve it after one fix attempt, it stops and reports rather than
guessing further.

## Common patterns per platform

- **IIB simple pass-through**: `HTTPInput → Compute (SET only) → HTTPRequest`. Almost
  always GREEN — a single Map Shape does the work.
- **IIB routing gateway**: `MQInput → Filter/RouteToLabel → multiple MQOutput`.
  GREEN-to-AMBER; becomes a Decision or Route Shape fan-out.
- **webMethods branch-heavy service**: a `FLOW` service with `BRANCH`/`SEQUENCE`/`EXIT` for
  multiple order types. AMBER by default (orchestration + transactions dimensions) —
  becomes a Decision-shape fan-out with Try/Catch per branch.
- **webMethods Java service**: always flagged for manual review (`transformation` dimension
  AMBER minimum) — port the algorithm, not the pipeline APIs.
- **Celigo simple sync flow**: schedule-triggered export → import with straight field
  mappings. Usually GREEN.
- **Celigo flow with JavaScript hook**: any hook with loops, async calls, or `try/catch`
  patterns is flagged RED for the `transformation` dimension — never auto-translated.
- **Any platform, batch/aggregate logic** (IIB `Collector`/`Aggregate`, webMethods complex
  `LOOP` with external state, Celigo delta/paging logic): treat as RED by default; these
  rarely have a clean 1:1 Boomi equivalent and usually need a redesigned approach rather
  than a literal port.

## Production build rules (all sources)

- Every process is designed to `.github/boomi-production-standards.md`: `LISTENER_` / `MAIN_` /
  `Common_` structure, Try/Catch on every process, metadata-only audit at START / END / ERROR,
  and the error handler on the catch path.
- Common error and audit handlers come from `.env` (Process Route) or become `[PLACEHOLDER]`
  Notify slots. `/migration-plan` asks when they aren't configured.
- `/analyze` classifies every gap. Missing **values** become placeholders. Missing **logic**
  makes the integration BLOCKED: it is reported, never built as a skeleton. `/migration-plan`
  asks for the missing information in one batch before designing.
- `process_quality.py` refuses to push a process that falls short of the standard.

## Microservices and repositories

Java / .NET / Python services can be copied into `microservice-source/` (`/source-connect`, then
choose 6) or cloned from Git (`/repo-connect`). `microservice_parser.py` finds every endpoint,
scheduled job and message listener, follows the code each one reaches, and proposes one `MAIN_`
per entry point, `Common_` candidates and an API Service Component per controller. Copilot also
reads the code with `@workspace`. The same gap, plan and quality-gate rules apply.

## Output folders

Nothing appears under `migration-output/` before `/migrate`. Step 0 creates
`<ProjectShort>_<Interface>/` per approved interface, plus `<ProjectShort>_Shared/` when needed.
Analysis and plan files live in `.migration-staging/` until then.
