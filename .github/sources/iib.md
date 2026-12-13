<!-- Source-specific guide. Loaded by the prompts when source_type == "iib".
     Edit this file freely: it affects ONLY IIB / ACE migrations. Cross-source rules live in
     ../copilot-instructions.md. -->

# IIB / ACE → Boomi — Source Guide

## IIB / ACE Source Artifact Model

An IIB/ACE application is a tree of these artifact types. Always identify all four before
scoring a flow:

1. **Message Flow (`.msgflow`)** — EMF/XMI-based XML. The node graph: node types
   (`MQInput`, `HTTPInput`, `SOAPInput`, `Compute`, `Filter`, `RouteToLabel`, `JavaCompute`,
   `MQOutput`, `HTTPRequest`, `SOAPRequest`, `Collector`, `Aggregate`, `TryCatch`, etc.) and
   the `<connections>` between their terminals.
2. **ESQL (`.esql`)** — modules attached to `Compute`/`Filter`/`Database` nodes. Declarative
   statements: `SET`, `IF`/`CASE`, `FOR`, `WHILE`, `THROW`, `CALL`, `CREATE FIELD`,
   `DECLARE`, `PROPAGATE`.
3. **JavaCompute (`.java`)** — custom Java classes implementing `MbJavaComputeNode`, attached
   to `JavaCompute` nodes in a flow.
4. **DFDL (`.xsd` with DFDL annotations)** — physical data format schemas for non-XML
   (fixed-width, delimited, COBOL copybook-derived, binary) payloads.

Also check for: **Subflows** (`.subflow` — treat as Boomi sub-processes), **Message Sets**
(legacy MRM — treat like DFDL), and **`.project`/`.bar` metadata** (deployment descriptors —
inform environment/queue/endpoint config, not logic).

### What the parser gives you (use all of it in the plan)

Run `python scripts/iib_ir_adapter.py <app-folder> --outline [--json]` for the whole application.

| Output (IR) | Content |
|---|---|
| `consolidation.flow_outlines` | Each flow / subflow in execution order, following wired terminals (`[out]`, `[failure]`, `[catch]`, `[true]`, `[false]`, labels), with node settings (queue, URL, data source, filter expression, label) and the linked ESQL module / Java class / subflow |
| `consolidation.integrations[]` | One per flow with an input node (`trigger` listener / schedule / file); `calls_shared` lists the `Common_` subflows |
| `consolidation.shared_subprocesses` | Subflows used by 2+ flows (single-use subflows are folded in) |
| `steps[].config` | `node_type`, `properties`, `wired` terminals; `esql` (conditions, db_operations, propagates, throws, calls); `java` (classification, Boomi target, external I/O) |
| `mappings` | ESQL `SET` target ← source as copy / constant / function / expression, with REFERENCE aliases and `FOR` loops resolved (`loop over …`) and domain prefixes (`XMLNSC`, `JSON.Data`, `DFDL`, …) removed |
| `connections` | Database tables touched by ESQL (`INSERT` / `UPDATE` / `DELETE` / `SELECT` / `PASSTHRU`) |
| gaps | Missing ESQL module / Java class / subflow / CALLed procedure, and unrecognised node types → BLOCKER. JavaCompute with external I/O and Java procedures → REVIEW. UDPs / `EXTERNAL` variables → process properties (placeholder values) |

User subflows (`xmi:type="com/acme/Audit.subflow:…"`) are recognised as subflow calls, not as
unknown node types.

### Msgflow node → Boomi shape

| IIB Node | Boomi Shape | Notes |
|---|---|---|
| `MQInput` | Connector Listener (Start Shape, MQ connector) | |
| `HTTPInput` | Connector Listener (Start Shape, Web Services Server / HTTP) | |
| `SOAPInput` | Connector Listener (Start Shape, Web Services Server / SOAP) | |
| `Compute` | Map Shape (if pure transform) or Data Process Shape (if procedural) | Depends on ESQL content — see below |
| `Filter` | Decision Shape | Boolean ESQL condition → Decision shape condition |
| `RouteToLabel` | Route Shape or Decision Shape chain | Multiple labels → Route Shape branches |
| `JavaCompute` | Map Shape / Groovy Script Shape / Data Process Shape / Custom Extension | See JavaCompute rules below |
| `MQOutput` | Connector Shape (Send, MQ connector) | |
| `HTTPRequest` | Connector Shape (Send, HTTP Client connector) | Per "Boomi Connector Selection" below |
| `SOAPRequest` | Connector Shape (Send, Web Services Client connector) | |
| `TryCatch` | Try/Catch Shape | |
| `Collector` / `Aggregate` | Data Process Shape with custom scripting, or flag RED for manual review | Aggregation semantics rarely map 1:1 |
| `Database` (ESQL `PASSTHRU`) | Connector Shape (Database connector) | Raw SQL passthrough carries over largely as-is |

### ESQL statement → Boomi construct

| ESQL | Boomi | Difficulty |
|---|---|---|
| `SET OutputRoot.* = InputRoot.*` | Map field-to-field | Easy |
| `SET` with function/expression | Map with formula function | Easy–Moderate |
| `IF` / `CASE` | Decision Shape | Moderate |
| `FOR ... AS ... IN` (looping over a repeating structure) | Map looping function (or Business Rules loop) | Moderate |
| `WHILE` | Data Process Shape (Groovy) — Boomi has no native WHILE primitive | Moderate–Hard |
| `THROW USER EXCEPTION` | Exception connector + Try/Catch | Moderate |
| `CALL <procedure>` | Sub-process invocation | Moderate |
| `CREATE FIELD` | New target field in Map | Easy |
| `DECLARE` (variable) | Process/Document property | Easy |

### JavaCompute → Boomi

Classify the Java class body before choosing a target:

- **Pure tree/field mapping** (getters/setters copying `MbMessage` fields) → **Map Shape**.
- **Self-contained business algorithm** (no external I/O, deterministic transform/calc) →
  **Groovy Script Shape**, transliterated from Java.
- **Payload restructuring / string-heavy processing** → **Data Process Shape** (custom scripting
  step).
- **External library calls, JDBC outside the standard connector pattern, proprietary SDKs,
  reflection, threading** → flag **RED**, recommend **Custom Extension** (Boomi Groovy/Java
  custom library) and mandatory architect review. Do not attempt to auto-migrate these.

### DFDL → Boomi Profile

| DFDL | Boomi | Notes |
|---|---|---|
| Fixed-width DFDL (`dfdl:lengthKind="explicit"`) | Flat File Profile, fixed-width | Map field lengths directly |
| Delimited DFDL (`dfdl:separator`) | Flat File Profile, delimited | Map delimiter/escape chars |
| Nested `complexType` | Profile segment/group hierarchy | Preserve nesting depth |
| Binary/COBOL copybook-derived DFDL | Flat File Profile, fixed-width + EBCDIC considerations | Flag AMBER — verify encoding handling |

### IIB / ACE Complexity Scoring (GREEN / AMBER / RED)

Score each flow, not each artifact. A flow's score is the **maximum** severity of any
artifact it contains, per this rubric (implemented, unchanged, in `scripts/iib_scorer.py`):

**GREEN** — eligible for largely automated migration:
- Msgflow uses only nodes with a direct 1:1 Boomi shape mapping.
- ESQL is limited to `SET`, `IF`/`CASE`, `CREATE FIELD`, `DECLARE`.
- No JavaCompute nodes, or JavaCompute is pure field mapping only.
- DFDL (if present) is simple fixed-width or delimited, no nested binary structures.

**AMBER** — automated blueprint + generation, but requires focused architect review:
- ESQL includes `FOR`/`WHILE` loops, `CALL` to subroutines, or `THROW`.
- JavaCompute is a self-contained business algorithm (Groovy Script candidate).
- `Collector`/`Aggregate` nodes present.
- DFDL includes nested complex types or binary/copybook-derived formats.

**RED** — flag for manual redesign; do not attempt full auto-generation:
- JavaCompute makes external library/JDBC/SDK calls outside standard connector patterns.
- Custom Java threading, reflection, or stateful in-memory caching across messages.
- Message flow topology includes dynamic routing computed at runtime in ways that don't
  reduce to a finite Decision/Route shape set.
- More than one architecturally distinct concern per flow (recommend splitting before migrating).

## Main process rule (MAIN_) and source-coverage check

- Every integration gets **one main process named `MAIN_<IntegrationName>`**. It holds all of
  that integration's logic and mappings, and calls common subprocesses only for functionality
  shared with other integrations (named `Common_<name>`, built once, declared as shared
  dependencies). For listener/API integrations the thin listener wraps `MAIN_<Name>` as its
  Passthrough-Start subprocess, so `MAIN_<Name>` still holds the business logic.
- After the redesign, **verify nothing in the source was missed**: `/migration-plan` fills
  `MigrationPlan/coverage.json` (every source step, mapping, connection, data contract —
  and every flow service for webMethods — mapped to a Boomi component/shape, or marked
  merged / native / dropped **with a reason** (`placeholder` only for connection items, `blocked` for items of a BLOCKED integration)). Run
  `python scripts/coverage_verifier.py check --flow-name <name>`; it must PASS before
  `APPROVE PLAN` is requested, and is re-checked (`--stage built`) by `/migrate` and the
  validation report.

## Mapping rule: one Map per input message

Where the source performs several field transformations, some through external calls
(lookups, service calls, functions), design **one Boomi Map per input message**, with the
external calls made inside the map per field (map functions / connector lookups) rather than
a chain of separate steps. Verify feasibility during `/migration-plan`; fall back to
separate maps only when a call changes the document structure, and record why.

## Error handling and auditing on every process

Every process gets the production pattern in `.github/boomi-production-standards.md`:
- a process-wide Try/Catch;
- `MAIN_` audits START / END / ERROR (metadata only) and calls the ERROR HANDLER on the catch
  path, using the common handlers from `handlers.json` (Process Route) or `[PLACEHOLDER]`
  Notify slots when the project has none;
- `Common_` re-throws to its caller;
- `LISTENER_` returns a mapped error response.

`process_quality.py` enforces this before push.

## Redesign vs. as-is (IIB)

The goal is a **well-designed native Boomi integration**, not a node-for-node copy of the
msgflow. In `/migration-plan`, where the IIB design is a poor fit for Boomi (e.g. chains of
Compute/Filter nodes that collapse into one Map or Decision, ESQL loops that become Map
looping, MQ plumbing that Boomi handles natively), propose the Boomi-idiomatic design and
state what changed and why in the blueprint. Preserve business behavior, never the IIB
structure for its own sake. Flag every redesign for architect review at `APPROVE PLAN`.

## Missing values → placeholders; missing logic → placeholder process or BLOCKER (no skeletons)

- **Placeholder** (built, tracked via `scripts/placeholder_registry.py`): unknown queue managers/queue names, HTTP endpoints, credentials, DB data sources, user-defined property values.
- **Missing logic** (gap reported for the architect): a JavaCompute/ESQL module whose source isn't in the folder, a subflow or library that's missing, an unknown message model, a node type with no known behaviour.
  `build_readiness.py` classifies them. `/migration-plan` lists them; `MODIFY PLAN` supplies the information.
  Each is built as a `PLACEHOLDER_<Subject>_<gap id>` **placeholder process** with a note in the
  missing step's place, and the rest of the integration is built (C22). The integration is not
  built only when most of its logic is unknown (above C22, default 50%) or there is nothing to
  put a placeholder in. A gap about a well-known application (Salesforce, SAP, ServiceNow, ...)
  is first looked up in the official vendor and Boomi documentation in `/analyze`.
  Nothing is ever generated as a skeleton, dummy process or stub. Never guess, never fabricate.
