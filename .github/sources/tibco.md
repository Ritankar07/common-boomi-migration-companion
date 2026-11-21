<!-- Source-specific guide. Loaded by the prompts when source_type == "tibco".
     Edit this file freely: it affects ONLY TIBCO migrations. Cross-source rules live in
     ../copilot-instructions.md. -->

# TIBCO BusinessWorks → Boomi — Source Guide

> **Status: DRAFT mapping.** The authoritative mapping document
> (`references/migration-mapping/`) covers Celigo, webMethods and IIB only. The tables below
> were written from BusinessWorks product knowledge and must be validated against a real
> project export and your Boomi standards before production migrations. When a real TIBCO
> mapping doc/skill is supplied, it replaces these tables.

## TIBCO Source Artifact Model

**BW 5.x** project (`scripts/tibco_parser.py` handles both):

| Artifact | Contents |
|---|---|
| `*.process` | `pd:ProcessDefinition`: `pd:starter` (event source), `pd:activity`, `pd:group` (loop/critical section/catch), `pd:transition` (always / xpath / otherwise / error) |
| `*.substvar` | Global variables → Boomi process properties |
| Shared resources (`*.sharedjdbc`, `*.sharedhttp`, `*.sharedjmscon`, `*.httpConnection`, …) | Connections — endpoints/credentials never migrated |
| `*.xsd` / `*.wsdl` / `*.dtd` | Schemas → Boomi XML/JSON Profiles |
| `*.archive`, `*.projlib` | Deployment/library packaging (not parsed — export the project instead) |

**BW 6.x / CE** module: `*.bwp` (BPEL-style: `receive`, `invoke`, `if`, `forEach`, `while`,
`scope`/`catch`/`catchAll`, plus `tibex:activityExtension` activities identified by
`activityTypeID` such as `bw.jdbc.JDBCQuery`), `*.substvar`, `*.xsd`/`*.wsdl`, module
descriptors.

### What the parser gives you (use all of it in the plan)

Run `python scripts/tibco_parser.py <project> --outline [--json]`.

| Output (IR) | Content |
|---|---|
| `consolidation.process_outlines` | BW5: the process in transition order from the starter, labelled with XPath conditions, `otherwise` and `error` paths. BW6: the BPEL scope tree |
| `mappings` | Mapper / activity input bindings: `xsl:value-of` / `copy-of` select → target element path, with `for-each` loop context and `if` / `when` conditions (BW6 escaped `inputBinding` expressions are parsed too) |
| `steps[].config.config` | Activity configuration (SQL statement, destination, URL, path, file name, operation, timeout). Credentials are never included |
| gaps | A mapper with no bindings, unknown plugin activity, or Call Process outside the project → BLOCKER. Java activities → REVIEW. Shared resources and global variables → placeholders |

## TIBCO construct → Boomi target (DRAFT)

| TIBCO Construct | Boomi Target Pattern | Migration Notes |
|---|---|---|
| Process with starter (HTTP/SOAP/REST/JMS event source, BW6 receive) | Listener process: thin listener + Passthrough-Start `MAIN_<Name>` | Apply listener + audit architecture; API → API Service Component |
| Timer / scheduler starter | `MAIN_<Name>` with Boomi process schedule | Verify timezone and concurrency |
| File poller / FTP starter | Disk/FTP/SFTP listen or scheduled get | Confirm polling interval, archive/delete behavior |
| Mapper / Assign / XSLT activity | Boomi Map (one Map per input message) | Merge related mapper activities and per-field service calls into one map where feasible |
| Parse/Render XML, JSON, Data | Profiles + Map | Preserve schema, cardinality, namespaces |
| Call Process | Folded into `MAIN_` process (single-use) or `Common_` subprocess (shared by 2+ integrations) | Resolved via call graph; external target → BLOCKER (add the project, or give the component ID of an existing Boomi process) |
| JDBC Query/Update/Call Procedure | Database connector operation | Review SQL, transactions, batching |
| JMS / EMS / RV / Kafka send-receive | Messaging connector operation | Validate acknowledgement, ordering, redelivery |
| HTTP / SOAP / REST invoke | HTTP Client (preferred) / SOAP connector | Follow HTTP Client vs REST Client rule |
| Mail / File / FTP activities | Mail / Disk / FTP / SFTP connector operations | |
| Transition conditions (xpath / otherwise) | Decision or Route | Preserve evaluation order and default path |
| Group: Iterate / Repeat-Until / While | Document flow, Map looping or process loop | Confirm collection scope and termination |
| Group: Critical Section, Lock, Wait/Notify, Sleep | Controlled process paths / Flow Control | Re-design synchronization explicitly |
| Catch group, error transition, Generate Error, Rethrow, BW6 catch/catchAll/throw | Try/Catch + Exception | Standard error-handling pattern on every process |
| Checkpoint / transactional groups (XA) | **No direct equivalent — RED** | Redesign recovery/idempotency |
| Java Code / Java Method activity | Data Process / Groovy / Map function — port the algorithm | Flag AMBER; never auto-translated |
| Write To Log | Notify / Message shape | |
| Global variables (`*.substvar`) | Process properties | Values `<PLACEHOLDER_PROCESS_PROPERTY_VALUE>` |
| Unrecognised/custom plugin activity | — | BLOCKER until its behaviour is described |

**Risk hotspots**: Java activities, checkpoints and transactional/XA groups, custom plugins,
dynamic Call Process targets, shared pipeline/process-variable state, and BW5 process
engines relying on `Wait For`/`Notify` coordination — flag per the scorer.

### TIBCO Complexity Scoring (six dimensions)

Scored by `tibco_parser.py` across the dimensions in `scripts/common_ir.COMPLEXITY_DIMENSIONS`;
the overall tier is the **worst** dimension.

| Dimension | Green | Amber | Red |
|---|---|---|---|
| Orchestration | Linear process, standard activities | Conditional transitions, loops, parallel flows | Recursion or complex state |
| Transformation | Mapper/Assign/Parse-Render only | Java activities, heavy XSLT | Large scripts, opaque rules |
| Connectivity | Standard Boomi connectors | Custom endpoint behavior | Unsupported/proprietary plugin |
| Transactions | Independent operations | Critical sections, error handling, retry | Checkpoints, XA/distributed transactions |
| Artifacts | Complete project | Unrecognised activities | Missing processes, schemas or resources |
| Testing | Reliable samples | Partial scenarios | No baseline |

### Flow consolidation (one process per integration)

- `tibco_parser.py` builds a call graph over every process and records a **proposed**
  grouping in the IR `consolidation` block (reusing the webMethods call-graph logic).
- **Entry points** = processes with a starter or that nothing else calls (override with
  `--entry`). Each becomes **one `MAIN_<Name>` Boomi process** with its trigger kind recorded
  (`listener` / `schedule` / `file`; listeners get the listener + audit architecture).
- Single-use called processes are **folded into** the MAIN process; processes used by **2+
  integrations** become `Common_<name>` subprocesses (built once, shared dependency).
- Build order: common subprocesses first, then MAIN processes.
- Recursive processes, orphan cycles and Call Process targets outside the project get
  a BLOCKER gap-report entry; the affected integration isn't built until it is resolved.
- Traceability: every source process/activity maps to its Boomi component
  (`service_to_component`).

## Main process rule (MAIN_) and source-coverage check

- Every integration gets **one main process named `MAIN_<IntegrationName>`** holding all its
  logic and mappings; only functionality shared with other integrations is a `Common_<name>`
  subprocess. For listener/API integrations the thin listener wraps `MAIN_<Name>` as its
  Passthrough-Start subprocess.
- After the redesign, verify nothing was missed: `/migration-plan` fills
  `MigrationPlan/coverage.json` (every activity, mapping, connection, contract and process
  mapped to a Boomi component, or merged / native / dropped **with a reason** (`placeholder` only for connection items, `blocked` for items of a BLOCKED integration));
  `python scripts/coverage_verifier.py check --flow-name <name>` must PASS before
  `APPROVE PLAN`. After approval `/migrate` only reports coverage.

## Mapping rule: one Map per input message

Where several field transformations (some via external calls: lookups, services, functions)
act on one input message, design **one Boomi Map per input message** with the external calls
inside the map per field. Fall back to separate maps only when a call changes the document
structure, and record why.

## Error handling and auditing on every process

Every process gets the production pattern in `.github/boomi-production-standards.md`:
- a process-wide Try/Catch;
- `MAIN_` audits START / END / ERROR (metadata only) and calls the ERROR HANDLER on the catch
  path, using the common handlers from `handlers.json` (Process Route) or `[PLACEHOLDER]`
  Notify slots when the project has none;
- `Common_` re-throws to its caller;
- `LISTENER_` returns a mapped error response.

`process_quality.py` enforces this before push.

## Redesign vs. as-is (TIBCO)

The goal is a **well-designed native Boomi integration**, not a copy of the BusinessWorks
process graph. In `/migration-plan`, redesign from Boomi's perspective where it gives a
better solution (e.g. collapse chains of Mapper/Assign activities into one Map, replace
Wait/Notify with Boomi-native flow control, turn transition spaghetti into Decision/Route),
and state each redesign and why for architect review. Preserve business behavior.

## Missing values → placeholders; missing logic → BLOCKER (no skeletons)

- **Placeholder** (built, tracked via `scripts/placeholder_registry.py`): shared-resource endpoints and credentials, global-variable (.substvar) values.
- **BLOCKER** (integration not built, gap reported for the architect): Call Process targets outside the project, unrecognised plugin activities, checkpoint/XA redesign without an agreed approach, missing schemas.
  `build_readiness.py` classifies them. `/migration-plan` asks for the missing information.
  Nothing is ever generated as a skeleton, dummy process or stub. Never guess, never fabricate.
