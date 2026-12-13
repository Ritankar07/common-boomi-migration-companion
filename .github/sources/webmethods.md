<!-- Source-specific guide. Loaded by the prompts when source_type == "webmethods".
     Edit this file freely: it affects ONLY webMethods migrations. Cross-source rules live in
     ../copilot-instructions.md. -->

# webMethods → Boomi — Source Guide

## webMethods Source Artifact Model

A webMethods Integration Server package (see `webmethods-source/README.md`) is a directory.
Parsed by `scripts/webmethods_parser.py`; checked against the IBM webMethods / Software AG
documentation (Integration Server Administrator's Guide "How the Server Stores Package
Information", Service Development Help "webMethods Flow Steps" and "Working with REST",
Deployer "Building Composites") and the official SoftwareAG GitHub packages
(`webmethods-sample-project-layout`, `WxNewRelicAgent`, `WmVCS`).

| Path | What it is | Parser |
|---|---|---|
| `manifest.v3` | XML `<Values>`: enabled, system_package, version, description, `startup_services` / `shutdown_services` (records of `<null name="folder:service"/>`), `requires` (record of `<value name="Package">version</value>`) | Startup services become entries; `requires` marks library packages and missing dependencies |
| `ns/<folder>/node.idf` | Folder (interface) node | Namespace only |
| `ns/<folder>/<service>/node.ndf` | Element metadata: `svc_type` (flow, java, ...), `node_type`, signature `sig_in` / `sig_out`, document fields `rec_fields` | Classified: flow, java, adapter, connection, document, trigger, wsd, rest, notification, xslt, spec |
| `ns/<folder>/<service>/flow.xml` | Flow steps: MAP, INVOKE, BRANCH, LOOP, REPEAT (stored as `<RETRY COUNT LOOP-ON BACK-OFF>`), SEQUENCE, EXIT, and since IS 10.3 TRY / CATCH / FINALLY | All read, nested; an unknown step type is reported and its children still read |
| `ns/<folder>/<service>/java.frag` | Marks a Java service | Linked to its source class |
| `code/source/<folder path>.java` | Java services: one class per IS folder, one `public static void <service>(IData)` per service | One finding per class (services, systems reached from its imports, jars); no source = missing logic |
| `code/classes`, `code/jars`, `lib` | Compiled classes, libraries | Listed |
| `config/`, `resources/`, `pub/`, `web/`, `doc/`, `templates/` | Package config (ACLs `*_pkg.conf`), resources, web content | Not migrated (ACL intent goes to API security) |
| legacy REST folder | Services named `_get` `_post` `_put` `_patch` `_delete` `_default` in a resource folder | API trigger `REST <METHOD> /rest/<folder path>`; process named after the resource (`MAIN_OrdersPost`) |
| REST v2 resource / REST API descriptor / web service descriptor | Nodes that reference the services they expose | API trigger |
| messaging / JMS trigger | Node referencing the service it invokes | Listener trigger |
| adapter notification | Polling / listener notification publishing a document | Reported as an event source |

**Where packages come from** (all handled; point `/source-connect` at the folder):
- one package folder;
- an Integration Server packages folder (`IntegrationServer/instances/<instance>/packages/`);
- a project repository, e.g. the official sample layout `assets/IS/Packages/<Pkg>` (with
  `assets/IS/Tests/` test projects), or one Git repository per package (Local Service
  Development with "Enforce a single Git repository");
- package ZIPs: a Designer "Export package" or a Deployer / Asset Build Environment
  composite `<Package>.zip` (next to `<Package>.acdl`). They are unpacked (path-traversal
  safe) into `.migration-staging/_wm_unpacked/`. `isconfiguration.zip` (administrative
  assets) is listed, not parsed.
- System / product packages (`Wm*`, `system_package` yes) are skipped: their services are
  built-ins. `.bak`, `.project`, `.settings` are ignored.

**Common components and shared logic across packages.** The IS namespace is server-wide, so
every package found is parsed into **one** call graph:
- a **library package** is one that another provided package `requires`, or one named like
  common / util / shared / framework / helper / foundation / toolkit / lib / core;
- a **library folder** is a namespace folder named common, commons, util(s), utility,
  utilities, shared, framework, lib(s), library, helper(s), tools, toolkit, foundation or core;
- library services are never integration entry points by themselves. Used by 2+
  integrations: a `Common_` subprocess; used by one: folded into it; used by none: listed as
  not built;
- library services named like an error or audit handler (handleError, logError, logAudit,
  audit, ...) are reported as the project's **common handlers**: `/migration-plan` maps calls
  to them onto the handler slots (Process Route, C03 / C04) instead of rebuilding them;
- a `requires` dependency that isn't in the folder is reported; the INVOKEs into it are the gaps.

**Schedules.** IS scheduled tasks are **not stored in packages** (they live in the IS
database, table IS_USER_TASKS, or a Deployer `isconfiguration` composite). The parser reads a
startup service that calls `pub.scheduler:addRepeatingTask` / `addComplexTask` /
`addOneTimeTask` as the schedule of the service it registers (interval included); that
startup service is then replaced by the Boomi process schedule. Otherwise an entry with no
trigger asks how it is started (REVIEW: `MAIN_` is built without a listener or schedule).
A service that sets its own HTTP response (`pub.flow:setResponse*`) is read as HTTP-invoked
(`/invoke/<folder>/<service>`, marked "inferred").

### What the parser gives you (use all of it in the plan)

| Output (IR) | Content |
|---|---|
| `consolidation.packages` | Each package: version, `requires`, startup / shutdown services, library or not, required by, path |
| `consolidation.node_inventory` | Every node classified from `node.ndf`: flow, java, adapter, connection, document, trigger, wsd, rest, notification, xslt, spec, folder, unknown |
| `consolidation.library_services`, `unused_library`, `handler_candidates` | Common / utility services; those no integration calls; the framework services that look like the project's error / audit handlers |
| `consolidation.schedules`, `schedule_registrars` | Schedules registered by startup services, and the startup services that only do that |
| `consolidation.global_variables` | Global variables (`%NAME%` in MAP sets with global-variable substitution): become process properties with placeholder values |
| `consolidation.notes` | What discovery found: unpacked ZIPs, ACDL descriptors, skipped system packages, test projects, duplicates |
| `consolidation.service_outlines` | Each FLOW service as an indented step tree: SEQUENCE exit-on, BRANCH switch and labels, LOOP arrays, REPEAT count / back-off, EXIT signal and message, transformers, disabled steps, comments (`--outline` prints it) |
| `steps[].config` | Per step: depth, parent, branch label, `map` (copies / sets / drops / transformers), INVOKE `input_map` / `output_map`, `builtin` native-Boomi hint, `leaf_kind` (adapter / java) |
| `mappings` | Real field mappings: MAPCOPY from → to (with condition), MAPSET constants, transformer inputs → outputs with the transformer service as the function |
| `contracts`, `consolidation.document_types` / `signatures` | Document-type field trees and service input / output signatures, which feed the profiles |
| `consolidation.integrations[]` | Entry service, package, trigger (REST method and path, SOAP / REST descriptor, messaging trigger, schedule registered at startup, startup, HTTP-invoked (inferred), or unknown), inlined flows, `calls_shared`, `uses_leaf_services` |
| `consolidation.leaf_services` | Adapter / Java services and which integrations use them. A connector operation or script is reused across integrations, never a `Common_` subprocess |

Names are readable: the last name segment in PascalCase (`com.acme.orders:createOrder` →
`MAIN_CreateOrder`), widened with a parent segment only when two would collide.

### WmPublic built-ins → native Boomi

| Built-in | Boomi |
|---|---|
| `pub.string:*`, `pub.math:*`, `pub.date:*`, `pub.list:*`, `pub.document:*` | Map functions / Set Properties |
| `pub.json:*`, `pub.xml:*`, `pub.flatFile:*` | Profiles + Map (parse / serialise is implicit) |
| `pub.client:http` | HTTP Client connector operation |
| `pub.client:soap*` | Web Services SOAP Client |
| `pub.client:ftp/sftp/smtp` | FTP / SFTP / Mail connector |
| `pub.flow:debugLog` | Notify (metadata only) |
| `pub.flow:getLastError` | Try/Catch message (`meta.base.catcherrorsmessage`) |
| `pub.flow:throwExceptionForRetry` | Exception shape / connector-level retry |
| `pub.flow:savePipeline` / `restorePipeline` / `clearPipeline` | Not needed: drop with reason |
| `pub.cache:*` / `pub.storage:*` | Document Cache / persisted process property |
| `pub.jms:*`, `pub.publish:*` | JMS / Event Streams connector |
| `pub.flow:setResponse*` / `setResponseCode` / `setResponseHeaders` | API response: Return Documents, status and headers on the listener |
| `pub.flow:getTransportInfo` | Listener request properties |
| `pub.scheduler:add*Task` | The Boomi process schedule of the scheduled process (`/deploy`, ProcessSchedules API) |
| `pub.security:*`, other `pub.scheduler:*`, `pub.remote:*` | Platform feature: redesign |
| `wm.server.*` (IS administration) | No Boomi equivalent: drop with reason or redesign (Boomi Platform API) |

### webMethods construct → Boomi target

| webMethods Construct | Boomi Target Pattern | Migration Notes |
|---|---|---|
| Package / namespace | Folder hierarchy and component naming | Retain traceable source identifiers |
| FLOW service | Boomi Process or subprocess | Preserve pipeline, order, branching and invocation boundaries |
| `MAP` step | Boomi Map / Set Properties | Separate document transformation from process metadata |
| `INVOKE` | Process Call or connector operation | Resolve service dependency and transaction context |
| `BRANCH` | Decision or Route | Preserve switch, evaluate-label and default behavior |
| `LOOP` / `REPEAT` | Document flow, Map looping, Flow Control or process loop | Confirm collection scope and termination conditions |
| `TRY` / `CATCH` / `FINALLY` (IS 10.3+) | Try/Catch; FINALLY steps run after it on both paths | Each CATCH's failure filter is kept in the outline |
| `SEQUENCE` with `EXIT` behavior | Try/Catch and controlled process paths | The try/catch idiom (outer SEQUENCE exit-on DONE → inner "try" SEQUENCE exit-on FAILURE + "catch" SEQUENCE with `getLastError`) maps to Try/Catch. `EXIT $flow FAILURE` maps to an Exception with the source message |
| Java service | Native shapes, map functions, script or custom connector | Port core algorithm, not webMethods pipeline APIs |
| IS document type | XML/JSON/flat-file Profile | Preserve references, cardinality and constraints |
| Adapter service | Boomi Connector Operation | Review SQL, transactions, batching and stored procedures |
| JMS trigger / messaging trigger | Listener process and messaging connector | Validate acknowledgement, ordering and redelivery |
| Web service descriptor | Boomi API/service process and profiles | Preserve WSDL/OpenAPI and fault contracts |
| ACL | Boomi access and API security model | Map intent, not product-specific role names |
| Scheduler | Boomi process schedule | Verify timezone and concurrency |

### Flow consolidation (one process per integration)

A webMethods integration is usually a main flow that calls many other flow services. Boomi
gets one process per integration, designed from Boomi's perspective:

- `webmethods_parser.py` builds a call graph over every flow service and records a
  **proposed** grouping in the IR `consolidation` block (starting point, not a mandate).
- **Entry points** = flows no other flow calls (library services excluded), plus manifest
  startup services and every service a trigger, descriptor, REST folder or registered schedule
  starts (override with `--entry`). Each becomes **one Boomi process**.
- Flows reachable from only one entry point are **folded into that process** (20 callee
  flows → still one process), redesigned where Boomi offers a better structure.
- Flows used by **2+ integrations** become **common subprocesses**, built once, called via
  Process Call, declared as shared dependencies (`{{component:Common_<name>}}`).
- Build order: common subprocesses first, then integration processes.
- Recursive flows, cycles with no entry point and `INVOKE`s of services in no provided package
  are gaps (missing logic: placeholder process, or blocked when most of the integration is
  unknown; WmPublic built-ins are REVIEW: translated to native Boomi functions).
- Traceability: every source flow maps to its Boomi process/subprocess
  (`service_to_component`).

**Risk hotspot**: Java services, dynamic service invocation, shared pipeline state,
transactions, custom adapters, proprietary JARs, and Trading Networks/B2B assets usually
need manual architecture decisions and focused regression tests — flag RED, per
`scripts/webmethods_parser.py`'s Java-service handling.

### webMethods Complexity Scoring (six dimensions)

Unlike IIB's node/artifact-specific rubric, webMethods and Celigo are scored across the six
dimensions in `scripts/common_ir.COMPLEXITY_DIMENSIONS`, per the mapping document section
4.3. An item's overall tier is the **worst** dimension tier:

| Dimension | Green | Amber | Red |
|---|---|---|---|
| Orchestration | Linear flow with standard shapes | Several branches, loops or subprocesses | Dynamic routing, recursion or complex state |
| Transformation | Direct mapping and standard functions | Lookups, conditional mappings or moderate scripts | Large scripts, opaque rules or many-to-many structures |
| Connectivity | Standard Boomi connector | Custom endpoint behavior or advanced adapter configuration | Unsupported/proprietary protocol or custom library |
| Transactions | Independent operations | Multi-step retry/idempotency requirements | Distributed transaction or complex compensation |
| Artifacts | Complete and consistent | Minor missing samples or documentation | Missing code, contracts, dependencies or configuration |
| Testing | Reliable samples and expected outputs | Partial scenarios | No baseline or inaccessible dependencies |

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

## Redesign vs. as-is (webMethods)

The goal is a **well-designed native Boomi integration**, not a one-for-one copy of the flow
services. `/migration-plan` analyzes the package structure and then designs from Boomi's
perspective: redesign where it gives a better Boomi solution, and state each redesign (and
why) in the blueprint for architect review. Business behavior is preserved; webMethods
structure is not sacred.


## Missing values → placeholders; missing logic → placeholder process or BLOCKER (no skeletons)

- **Placeholder** (built, tracked via `scripts/placeholder_registry.py`): adapter connection details, endpoints, credentials, global variable values.
- **Missing logic** (gap reported for the architect): INVOKEs of services outside the package (non-WmPublic), a Java service without source, unreachable or unbounded-recursive flows, missing document types.
  `build_readiness.py` classifies them. `/migration-plan` lists them; `MODIFY PLAN` supplies the information.
  Each is built as a `PLACEHOLDER_<Subject>_<gap id>` **placeholder process** with a note in the
  missing step's place, and the rest of the integration is built (C22). The integration is not
  built only when most of its logic is unknown (above C22, default 50%) or there is nothing to
  put a placeholder in. A gap about a well-known application (Salesforce, SAP, ServiceNow, ...)
  is first looked up in the official vendor and Boomi documentation in `/analyze`.
  Nothing is ever generated as a skeleton, dummy process or stub. Never guess, never fabricate.
