<!-- Source-specific guide. Loaded by the prompts when source_type == "webmethods".
     Edit this file freely: it affects ONLY webMethods migrations. Cross-source rules live in
     ../copilot-instructions.md. -->

# webMethods → Boomi — Source Guide

## webMethods Source Artifact Model

A webMethods Integration Server package (see `webmethods-source/README.md`) is a directory:
`manifest.v3` (identity/dependencies/startup/shutdown), `ns/<namespace>/node.ndf`+`node.idf`
(element metadata/signatures), `ns/<namespace>/flow.xml` (FLOW service steps), `java.frag` +
`code/source` (Java services), IS document types/WSDL/XSD/DTD, adapter/messaging/security
config. Parsed by `scripts/webmethods_parser.py`.

### What the parser gives you (use all of it in the plan)

| Output (IR) | Content |
|---|---|
| `consolidation.node_inventory` | Every node classified from `node.ndf`: flow, java, adapter, connection, document, trigger, wsd, spec, folder, unknown |
| `consolidation.service_outlines` | Each FLOW service as an indented step tree: SEQUENCE exit-on, BRANCH switch and labels, LOOP arrays, REPEAT count / back-off, EXIT signal and message, transformers, disabled steps, comments (`--outline` prints it) |
| `steps[].config` | Per step: depth, parent, branch label, `map` (copies / sets / drops / transformers), INVOKE `input_map` / `output_map`, `builtin` native-Boomi hint, `leaf_kind` (adapter / java) |
| `mappings` | Real field mappings: MAPCOPY from → to (with condition), MAPSET constants, transformer inputs → outputs with the transformer service as the function |
| `contracts`, `consolidation.document_types` / `signatures` | Document-type field trees and service input / output signatures, which feed the profiles |
| `consolidation.integrations[]` | Entry service, trigger (`listener` from a trigger / web-service descriptor, `startup`, or unknown = BLOCKER), inlined flows, `calls_shared`, `uses_leaf_services` |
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
| `pub.security:*`, `pub.scheduler:*`, `pub.remote:*` | Platform feature: redesign |

### webMethods construct → Boomi target

| webMethods Construct | Boomi Target Pattern | Migration Notes |
|---|---|---|
| Package / namespace | Folder hierarchy and component naming | Retain traceable source identifiers |
| FLOW service | Boomi Process or subprocess | Preserve pipeline, order, branching and invocation boundaries |
| `MAP` step | Boomi Map / Set Properties | Separate document transformation from process metadata |
| `INVOKE` | Process Call or connector operation | Resolve service dependency and transaction context |
| `BRANCH` | Decision or Route | Preserve switch, evaluate-label and default behavior |
| `LOOP` / `REPEAT` | Document flow, Map looping, Flow Control or process loop | Confirm collection scope and termination conditions |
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
- **Entry points** = flows no other flow calls, plus manifest startup services
  (override with `--entry`). Each becomes **one Boomi process**.
- Flows reachable from only one entry point are **folded into that process** (20 callee
  flows → still one process), redesigned where Boomi offers a better structure.
- Flows used by **2+ integrations** become **common subprocesses**, built once, called via
  Process Call, declared as shared dependencies (`{{component:Common_<name>}}`).
- Build order: common subprocesses first, then integration processes.
- Recursive flows, cycles with no entry point and `INVOKE`s of services outside the package
  are BLOCKERS in the gap report (WmPublic built-ins are REVIEW: translated to native Boomi functions).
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


## Missing values → placeholders; missing logic → BLOCKER (no skeletons)

- **Placeholder** (built, tracked via `scripts/placeholder_registry.py`): adapter connection details, endpoints, credentials, global variable values.
- **BLOCKER** (integration not built, gap reported for the architect): INVOKEs of services outside the package (non-WmPublic), a Java service without source, unreachable or unbounded-recursive flows, missing document types.
  `build_readiness.py` classifies them. `/migration-plan` asks for the missing information.
  Nothing is ever generated as a skeleton, dummy process or stub. Never guess, never fabricate.
