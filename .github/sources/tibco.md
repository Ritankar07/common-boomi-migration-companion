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

**BW 5.x** Designer project (multi-file format, the folder holding `vcrepo.dat`):

| Artifact | What the parser reads |
|---|---|
| `*.process` | `pd:ProcessDefinition`: `pd:starter` (event source), `pd:activity`, `pd:group`, `pd:transition` (always / xpath / otherwise / error), `pd:startType` / `pd:endType` (process input / output schema). Activities inside groups are parsed in their own transition order |
| Groups | The kind comes from `config/pd:groupType`, because every BW 5 group has `pd:type` LoopGroup: `inputLoop` / `repeat` / `while` / `errorLoop` → loop; `criticalSection` and transaction groups → transaction; `simpleGroup` → container only |
| Catch activities | Each one roots its own error path, shown as `(catch path)` in the outline |
| `*.serviceagent` | SOAP Service Agent: each operation's implementing process becomes a SOAP listener entry point (WSDL and operation recorded) |
| `defaultVars/**/defaultVars.substvar` | Global variables, named with their folder prefix (`DB/URL`). Password-typed ones are flagged as credentials. Values are never read |
| Shared resources (`*.sharedjdbc`, `*.sharedhttp`, `*.sharedjmscon`, `*.sharedjmsapp`, `*.sharedftp`, `*.sharedvariable`, `*.jobsharedvariable`, `*.id`, `*.httpProxy`, `*.rvtransport`, …) | Kind, database vendor (from the driver class) and the `%%global variables%%` they use. Never values |
| `*.xsd` / `*.wsdl` / `*.dtd` / `*.aeschema` | Schemas → Boomi XML/JSON Profiles |
| `*.ear` / `*.par` / `*.zip` | Unpacked automatically when the folder has no process files. The full project is better |

**BW 6.x / CE** application module (plus its `.application` project and shared modules):

| Artifact | What the parser reads |
|---|---|
| `*.bwp` | BPEL process. The parts:<br>• `scope` / `flow` with **links**: transition order and conditions from `tibex:linkType` (SUCCESS, SUCCESSWITHCONDITION + `transitionCondition`, SUCCESSWITHNOCONDITION = otherwise, ERROR);<br>• `pick` / `receive` with `createInstance` (service entry, or the start of a callable subprocess);<br>• `tibex:receiveEvent` (process starters: timer, JMS, file poller, HTTP receiver …);<br>• `tibex:activityExtension`: the palette activity type comes from its `bwext:BWActivity/@activityTypeID` (e.g. `bw.jdbc.JDBCQuery`), and its configuration (SQL, destination, timer interval, resource) from the `value` attributes;<br>• `invoke`: Call Process when its partner link has a `tibex:ReferenceWire processName`, otherwise a REST / SOAP reference binding (path, HTTP method, HTTP client resource);<br>• `forEach` / `while` / `repeatUntil` / `if`, and `faultHandlers` (`catch` / `catchAll`);<br>• `tibex:ProcessInterface` input / output |
| `META-INF/module.bwm` | Components (which processes are entry points), REST / SOAP **service bindings**, and module properties. For each binding: base path, path, every operation's HTTP method, query / path parameters and response codes, the listener connector and the Swagger descriptor. One process can serve several services; each `pick` / `onMessage` branch is labelled with its operation (e.g. `api — POST /api/v1/messages; GET /api/v1/messages; GET /api/v1/ping`) |
| `src/**/*.java`, `lib/*.jar` | Java Invoke / Java Method activities are linked to their class source. The packages it imports tell which system it reaches (e.g. `io.nats.client` → NATS); the jars are listed. A class found only compiled in a project jar is REVIEW; a class found nowhere is a BLOCKER |
| `META-INF/*.substvar`, `.application/META-INF/*.substvar` | Module / application properties (names only; an application override `//<module>//NAME` is the module's NAME). TIBCO engine properties (`BW.APPNODE.NAME`, `BW.HOST.NAME`, `BW.MODULE.*` …) are runtime values, not configuration: listed under `engine_variables`, not migrated |
| `Resources/**/*.<kind>Resource` | Shared resources: kind, database vendor, module properties used (`substitutionBindings`) |
| `Schemas/*.xsd`, `Service Descriptors/*.wsdl` / `*.json` / `*.yaml` | Contracts (XML profiles; Swagger / OpenAPI for REST) |

### What the parser gives you (use all of it in the plan)

Run `python scripts/tibco_parser.py <project> --outline [--json]`.

| Output (IR) | Content |
|---|---|
| `consolidation.integrations[]` | One per entry point, with `trigger` and `trigger_detail` (`api — POST /orders`, `soap — operation GetOrder`, `schedule — timer every 15 Minute`, `http — HTTP Receiver on /Processes/...`, `listener — ... <destination>`) |
| `consolidation.process_outlines` | Each process in transition order from its starter: XPath / `otherwise` / `error` labels, group bodies, catch paths (BW 5); link conditions, fault handlers and loop bodies (BW 6) |
| `consolidation.shared_resources` | Every shared resource used: kind, vendor, global variables / module properties it uses |
| `consolidation.global_variables`, `secret_variables` | Variable / property names, and which ones hold credentials |
| `mappings` | Mapper / activity input bindings: `xsl:value-of` / `copy-of` select → target element path, with `for-each` loop context and `if` / `when` conditions (BW 6 escaped `inputBinding` expressions are parsed too). Each activity's own bindings only |
| `steps[].config` | `tibco_activity_type`, Boomi target, `config` (SQL statement, destination, URL / path, HTTP method, file name, operation, timer interval, timeout), `resources`, `resource_kinds`, `database_vendor`. Credentials are never included |
| `contracts` | Schema files, service descriptors, and each process's input / output |
| gaps | **Missing logic** (placeholder process, or blocked when most of the integration is unknown):<br>• a mapper with no bindings;<br>• an unknown plugin activity (looked up first when it fronts SAP, Salesforce, ...);<br>• a Call Process outside the project;<br>• a checkpoint (pass-through placeholder, recovery redesigned).<br>**REVIEW:** Java activities, OS / engine commands, ActiveEnterprise adapters, shared / job variables, spawned Call Process.<br>**Placeholders:** shared resources and global variables |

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
| Write To Log, Inspector | Notify / Message shape (Inspector is debugging only: usually dropped) | |
| Send HTTP Response, SOAP Send Reply / Fault, JMS Reply, BW6 `reply` | Return Documents in the `LISTENER_` / `MAIN_` (mapped response) | Not an outbound call |
| Shared Variable / Job Shared Variable, Get / Set Context | Dynamic Process Property (job scope) or persisted Process Property / Document Cache / Cross Reference (engine scope) | Boomi keeps no memory between executions |
| Execute External Command, Engine Command | No direct equivalent: a connector or script | REVIEW |
| Java Invoke / Java Method calling a client library (NATS, MQ, Kafka, …) | The Boomi connector for that system if one exists (`/marketplace`); otherwise a Groovy script with the library as a Custom Library | REVIEW: port the class's algorithm from its source |
| HTTP Connector resource of a REST / SOAP service binding | Boomi's shared web server / API Gateway (`LISTENER_` + API Service component). Not a connection | |
| ActiveEnterprise adapter activities (`plugin.ae.*`) | The matching Boomi connector (SAP, Siebel, …) | Check `/marketplace` |
| Null / Empty / internal start-end | Nothing (outline only) | |
| Global variables (`*.substvar`) | Process properties | Values `<PLACEHOLDER_PROCESS_PROPERTY_VALUE>` |
| Unrecognised/custom plugin activity | — | Looked up first when it fronts a well-known application (SAP, Salesforce, ...); otherwise a placeholder process until its behaviour is described |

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
  a gap-report entry: a placeholder process in its place, or a blocked integration when most
  of its logic is unknown (C22); recursion has no step to stand in for and blocks.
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

## Missing values → placeholders; missing logic → placeholder process or BLOCKER (no skeletons)

- **Placeholder** (built, tracked via `scripts/placeholder_registry.py`): shared-resource endpoints and credentials, global-variable (.substvar) values.
- **Missing logic** (gap reported for the architect): Call Process targets outside the project, unrecognised plugin activities, checkpoint/XA redesign without an agreed approach, missing schemas.
  Each is built as a `PLACEHOLDER_<Subject>_<gap id>` **placeholder process** with a note in the
  missing step's place, and the rest of the integration is built (C22). The integration is not
  built only when most of its logic is unknown (above C22, default 50%) or there is nothing to
  put a placeholder in. A gap about a well-known application (Salesforce, SAP, ServiceNow, ...)
  is first looked up in the official vendor and Boomi documentation in `/analyze`.
  `build_readiness.py` classifies them, and `/migration-plan` lists what is needed. Nothing is
  generated as a skeleton, dummy process or stub on Copilot's initiative. Never guess, never
  fabricate.
- **Placeholder process** (automatic under C22, or `MODIFY PLAN: <gap id> placeholder` for a
  mostly-unknown integration): a `PLACEHOLDER_<Subject>_<gap id>` subprocess where the missing
  logic belongs, e.g. `PLACEHOLDER_GetPrice_G1a2b3c` for a Call Process into a library that isn't in
  the folder. It raises an error naming the gap until replaced, or passes documents through
  with `placeholder passthrough` (automatic for a checkpoint). `/deploy` refuses PROD while it remains.
- **SAP, Salesforce and other adapter / plugin activities**: the TIBCO palette activity is
  unknown to the parser, but the application interface behind it is published. `/analyze` looks
  it up (function module / IDoc, object, operation) in the Boomi for SAP / Salesforce references
  and the vendor's documentation before it is treated as missing logic.
