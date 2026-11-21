# AI-Based Migration to Boomi

## Celigo integrator.io, IBM webMethods and IBM IIB / App Connect Enterprise

<table>
<colgroup>
<col style="width: 100%" />
</colgroup>
<thead>
<tr>
<th style="text-align: center;"><strong>AI-BASED MIGRATION TO BOOMI<br />
Celigo integrator.io, IBM webMethods and IBM IIB / App Connect Enterprise</strong><br />
<br />
Discovery, Source Analysis, Intermediate Representation,<br />
Boomi Generation, Validation and Governance</th>
</tr>
</thead>
<tbody>
</tbody>
</table>

**Prepared for Boomi COE and Integration Modernization Teams**

Version 1.0 \| September 2026

<table>
<colgroup>
<col style="width: 2%" />
<col style="width: 97%" />
</colgroup>
<thead>
<tr>
<th style="text-align: left;"></th>
<th><strong>Purpose<br />
</strong>A practical technical guide for collecting, parsing, understanding and migrating Celigo and webMethods integrations into native Boomi components. It is designed as the foundation for an extensible AI migration accelerator.</th>
</tr>
</thead>
<tbody>
</tbody>
</table>

# Executive Summary

This document defines a common AI-assisted migration factory for two source platforms: Celigo integrator.io, IBM webMethods and IBM IIB / App Connect Enterprise Integration Server. Source-specific parsers normalize each estate into a technology-neutral Intermediate Representation (IR). The IR then drives Boomi process design, component generation, testing, traceability and deployment governance.

<table>
<colgroup>
<col style="width: 2%" />
<col style="width: 97%" />
</colgroup>
<thead>
<tr>
<th style="text-align: left;"></th>
<th><strong>Recommended operating principle<br />
</strong>Do not generate Boomi components directly from raw source artifacts. First create a validated inventory, dependency graph and IR. This separates source decoding from target generation and makes the tool extensible to additional platforms.</th>
</tr>
</thead>
<tbody>
</tbody>
</table>

## Target Outcomes

- Complete inventory of source integrations, interfaces, schedules, dependencies and custom logic.

- Repeatable source-to-target mapping into Boomi Processes, Profiles, Maps, Connections, Operations and API components.

- Human-readable blueprints and pseudocode before component generation.

- Automated validation with test evidence and source-to-target traceability.

- Human approval gates for design, credentials, deployment and production release.

## Scope

| **In Scope** | **Outside Initial Automation Boundary** |
|:---|:---|
| Celigo flows, exports, imports, mappings, hooks, APIs, file definitions, lookups and configuration metadata | Live credentials, undocumented business behavior and inaccessible third-party systems |
| webMethods packages, FLOW services, Java services, document types, schemas, triggers, adapters and configuration | Automatic conversion of proprietary third-party libraries without source code |
| Boomi design generation, validation assets, test cases, traceability and deployment packs | Production release without architecture, security and operational approval |

## Common Migration Lifecycle

| **1 Discover** | **2 Analyze** | **3 Normalize** | **4 Design** | **5 Generate** | **6 Validate** | **7 Deploy** | **8 Document** |
|:---|:---|:---|:---|:---|:---|:---|:---|
| Collect source exports and references | Parse logic and dependencies | Create IR and risk score | Map to Boomi patterns | Build target assets | Test and reconcile | Promote with gates | Publish evidence |

# 1. Target AI Migration Architecture

| **Layer** | **Responsibility** | **Primary Outputs** |
|:---|:---|:---|
| Intake and security | Ingest exports, repositories and documentation; quarantine secrets | Source manifest, checksum, access record |
| Discovery scanner | Classify files and platform objects; identify orphaned or missing references | Component inventory, completeness report |
| Source parsers | Decode Celigo JSON/metadata/JavaScript and webMethods XML/namespace/Java artifacts | Normalized syntax trees and metadata |
| Dependency analyzer | Resolve calls, connections, schemas, scripts and shared assets | Dependency graph, blast radius, migration waves |
| IR builder | Represent trigger, data contracts, steps, mappings, conditions, errors, state and security | Versioned analysis.json / IR records |
| Planner | Select reusable Boomi patterns and target constructs | Migration blueprint and decisions |
| Generator | Create target definitions and supporting documentation | Boomi assets, config templates, test packs |
| Validator | Check structural, semantic, data and policy compliance | Validation evidence and exceptions |
| Deployment controller | Package and promote through governed environments | Deployment manifest and audit trail |

## Reference Flow

<table style="width:100%;">
<colgroup>
<col style="width: 16%" />
<col style="width: 16%" />
<col style="width: 16%" />
<col style="width: 16%" />
<col style="width: 16%" />
<col style="width: 16%" />
</colgroup>
<thead>
<tr>
<th style="text-align: center;"><strong>SOURCE</strong></th>
<th style="text-align: center;"><strong>DECODE</strong></th>
<th style="text-align: center;"><strong>NORMALIZE</strong></th>
<th style="text-align: center;"><strong>PLAN</strong></th>
<th style="text-align: center;"><strong>BUILD</strong></th>
<th style="text-align: center;"><strong>VERIFY</strong></th>
</tr>
</thead>
<tbody>
<tr>
<td style="text-align: left;">Celigo export / API<br />
webMethods packages</td>
<td style="text-align: left;">Platform parser<br />
Dependency engine</td>
<td style="text-align: left;">Common IR<br />
Traceability graph</td>
<td style="text-align: left;">Boomi fitment<br />
Migration blueprint</td>
<td style="text-align: left;">Boomi components<br />
Environment templates</td>
<td style="text-align: left;">Tests, reconciliation<br />
Deployment evidence</td>
</tr>
</tbody>
</table>

## Design Principles

- Source fidelity: preserve identifiers, sequence, conditions, mappings and dependencies.

- Separation of concerns: parsers understand source syntax; renderers understand Boomi constructs.

- No secrets in AI prompts, repositories, logs or generated components.

- Deterministic validation: use rule-based checks in addition to LLM reasoning.

- Human-gated delivery: the tool recommends and generates; accountable architects approve.

- Idempotent generation: repeated execution with the same approved input should not create uncontrolled duplicates.

# 2. Celigo Source Model and Artifact Collection

Celigo documents Connections, Exports, Imports, Flows, Integrations and Scripts as primary platform resources. A Flow links exports to imports and may include routing, while JavaScript hooks execute at defined points in flow processing. The migration intake should therefore collect both container-level integration metadata and every referenced resource.

## 2.1 Logical Project Structure

**Recommended normalized intake layout**

celigo-intake/  
manifest/  
account-inventory.json  
export-checksums.json  
integrations/  
\<integration-id\>/integration.json  
flows/\*.json  
exports/\*.json  
imports/\*.json  
connections/\*.json  
scripts/\*.js  
lookups/\*  
file-definitions/\*.json  
apis/\*  
samples/\*  
shared/  
connections/  
scripts/  
schemas/  
docs/  
HLD/ LLD/ mappings/ runbooks/

## 2.2 Mandatory Celigo Assets

| **Priority** | **Artifact** | **Why It Is Required** | **Migration Use** |
|:---|:---|:---|:---|
| P0 | Integration and flow definitions | Defines containers, execution paths and referenced resources | Boomi foldering, processes and orchestration |
| P0 | Exports | Defines extraction source, trigger, query and paging behavior | Start shape and source connector operation |
| P0 | Imports | Defines target writes, mappings, lookups and operation behavior | Destination connector, operation and map |
| P0 | Connections, sanitized | Defines connector type, endpoint and authentication metadata | Boomi Connection templates and environment extensions |
| P0 | JavaScript hooks and modules | Contains custom transformation and decision logic | Boomi Map functions, Decision shapes or scripts |
| P0 | Mappings and lookup definitions | Defines field-level transformation and enrichment | Boomi Maps and cross-reference/cache patterns |
| P1 | Schedules, webhooks and listener metadata | Defines activation and execution timing | Boomi schedules, listeners and API starts |
| P1 | File definitions, schemas and sample payloads | Defines document format and validation expectations | Boomi Profiles and test documents |
| P1 | API definitions and contracts | Defines callable interfaces and policies | Boomi API components and service processes |
| P1 | Error/retry/logging configuration | Defines operational behavior and recovery | Exception framework, retry design and alerts |
| P2 | Execution logs and representative failures | Provides runtime evidence for edge cases | Golden tests and reconciliation scenarios |
| P2 | HLD, LLD, mapping specs and runbooks | Validates intended behavior beyond metadata | Design verification and documentation |

## 2.3 Celigo Parser Requirements

| **Parser** | **Extract** |
|:---|:---|
| Integration parser | Name, ID, mode, flows, settings, shared resources and environment references |
| Flow parser | Execution mode, schedule/webhook, source export, imports, routers, branches, sequencing and concurrency |
| Export parser | Connection reference, source object/endpoint, filters, paging, delta logic and pre-save hooks |
| Import parser | Connection reference, destination object/endpoint, operation, mappings, lookups, batching and response handling |
| Script parser | Hook type, function entry point, data fields read/written, conditions, external calls, errors and side effects |
| Connection parser | Connector type, endpoint placeholders, authentication method, timeout and proxy settings; exclude secrets |
| Schema/sample parser | Document type, structure, cardinality, data types and representative edge cases |

## 2.4 Celigo to Boomi Mapping

| **Celigo Construct** | **Boomi Target Pattern** | **Migration Notes** |
|:---|:---|:---|
| Integration | Folder / solution grouping | Preserve business-domain grouping and ownership metadata |
| Flow | Boomi Process | Translate trigger, sequence and branches into explicit orchestration |
| Export | Source Connector + Operation | Retain query, delta, paging, batching and listener semantics |
| Import | Destination Connector + Operation | Retain insert/update/upsert/delete behavior and response handling |
| Mapping | Boomi Map | Preserve defaults, expressions, lookups, conditional maps and cardinality |
| Router / branch | Decision or Route | Validate first-match versus multi-route behavior |
| Lookup | Cross Reference, Cache, connector lookup or subprocess | Choose based on size, volatility and transaction semantics |
| JavaScript hook | Map function, Data Process script, Decision or subprocess | Prefer native shapes when practical; script only where justified |
| Connection | Boomi Connection with Environment Extensions | Never migrate secret values as source code |
| Webhook / API | Web Services Server, API Service or listener process | Carry contract, authentication and error response requirements |
| Schedule | Boomi process schedule | Reconcile timezone, frequency, overlap and catch-up behavior |
| Error retry | Try/Catch, Exception shape, retry subprocess and alerting | Prevent duplicate writes and preserve idempotency |

<table>
<colgroup>
<col style="width: 2%" />
<col style="width: 97%" />
</colgroup>
<thead>
<tr>
<th style="text-align: left;"></th>
<th><strong>Celigo risk hotspot<br />
</strong>JavaScript hooks, distributed configuration, hidden connection settings, complex mappings, paging/delta logic and operational retry behavior require focused review. Treat missing referenced objects as blockers, not assumptions.</th>
</tr>
</thead>
<tbody>
</tbody>
</table>

# 3. IBM webMethods Source Model and Artifact Collection

A webMethods Integration Server solution is commonly organized as packages. Namespace elements are stored under the package ns tree. IBM documentation notes that a service checkout includes node.ndf and may also include supporting flow.xml or java.frag files depending on the service type. Complete packages are preferred over selected files because dependencies and package metadata are essential.

## 3.1 Typical Package Layout

IntegrationServer/instances/\<instance\>/packages/  
\<PackageName\>/  
manifest.v3  
ns/\<namespace folders\>/  
node.ndf / node.idf  
flow.xml  
java.frag  
code/source/  
code/classes/  
code/jars/  
lib/  
config/  
resources/  
pub/  
templates/  
web/

## 3.2 Mandatory webMethods Assets

| **Priority** | **Artifact** | **Why It Is Required** | **Migration Use** |
|:---|:---|:---|:---|
| P0 | Complete custom package directories or exported package ZIPs | Preserves namespace, dependencies and supporting files | Authoritative source snapshot |
| P0 | manifest.v3 | Package identity, startup/shutdown and dependency information | Wave planning and dependency resolution |
| P0 | node.ndf / node.idf | Element metadata and service/document signatures | Profiles, service classification and metadata |
| P0 | flow.xml | FLOW service steps and pipeline mappings | Boomi process orchestration and maps |
| P0 | java.frag plus code/source and relevant classes | Custom Java service logic | Native redesign, Groovy/JavaScript or connector extension |
| P0 | IS document types, schemas, WSDL, XSD and DTD | Message contracts and service interfaces | Boomi Profiles, Maps and API contracts |
| P0 | Adapter services, notifications and connection metadata | Database/SAP/JMS and other connectivity behavior | Boomi connectors, operations and listeners |
| P1 | Triggers, publishable document types and messaging metadata | Event subscription, filters and delivery behavior | Listener processes and event integration |
| P1 | Scheduler definitions | Batch activation and timing | Process schedules |
| P1 | ACLs, execute permissions and security aliases | Access-control intent | Boomi roles, API security and governance mapping |
| P1 | Package config, global variables and extended settings, sanitized | Runtime behavior and environment overrides | Environment extensions and runtime properties |
| P1 | External JARs and dependency licenses | Required by custom services | Code remediation and legal/security review |
| P2 | Service audit, error, server and transaction samples | Runtime evidence and recovery behavior | Tests, nonfunctional validation and observability |
| P2 | Deployment sets, build scripts, CI/CD and runbooks | Release sequencing and operations | Boomi deployment pipeline and support model |

## 3.3 webMethods Parser Requirements

| **Parser** | **Extract** |
|:---|:---|
| Package parser | Package name, dependencies, startup/shutdown services, version and enabled state |
| Namespace parser | Folders, services, document types, triggers, schemas, references and canonical names |
| FLOW parser | MAP, INVOKE, BRANCH, LOOP, REPEAT, SEQUENCE, EXIT, retry behavior, scope and pipeline transformations |
| Signature parser | Inputs, outputs, references, arrays, optionality, constraints and document relationships |
| Java parser | Service entry points, pipeline reads/writes, algorithms, libraries, external calls, exceptions and state |
| Adapter parser | Adapter type, connection alias, operation/template, SQL or object metadata and transaction settings |
| Messaging parser | Trigger subscription, publishable document, filter, concurrency, acknowledgement and retry semantics |
| Security/config parser | ACL references, property names, environment dependencies and secret placeholders |

## 3.4 webMethods to Boomi Mapping

| **webMethods Construct** | **Boomi Target Pattern** | **Migration Notes** |
|:---|:---|:---|
| Package / namespace | Folder hierarchy and component naming | Retain traceable source identifiers |
| FLOW service | Boomi Process or subprocess | Preserve pipeline, order, branching and invocation boundaries |
| MAP step | Boomi Map / Set Properties | Separate document transformation from process metadata |
| INVOKE | Process Call or connector operation | Resolve service dependency and transaction context |
| BRANCH | Decision or Route | Preserve switch, evaluate-label and default behavior |
| LOOP / REPEAT | Document flow, Map looping, Flow Control or process loop | Confirm collection scope and termination conditions |
| SEQUENCE with EXIT behavior | Try/Catch and controlled process paths | Rebuild failure and completion semantics explicitly |
| Java service | Native shapes, map functions, script or custom connector | Port core algorithm, not webMethods pipeline APIs |
| IS document type | XML/JSON/flat-file Profile | Preserve references, cardinality and constraints |
| Adapter service | Boomi Connector Operation | Review SQL, transactions, batching and stored procedures |
| JMS trigger / messaging trigger | Listener process and messaging connector | Validate acknowledgement, ordering and redelivery |
| Web service descriptor | Boomi API/service process and profiles | Preserve WSDL/OpenAPI and fault contracts |
| ACL | Boomi access and API security model | Map intent, not product-specific role names |
| Scheduler | Boomi process schedule | Verify timezone and concurrency |

<table>
<colgroup>
<col style="width: 2%" />
<col style="width: 97%" />
</colgroup>
<thead>
<tr>
<th style="text-align: left;"></th>
<th><strong>webMethods risk hotspot<br />
</strong>Java services, dynamic service invocation, shared pipeline state, transactions, custom adapters, proprietary JARs and Trading Networks/B2B assets usually need manual architecture decisions and focused regression tests.</th>
</tr>
</thead>
<tbody>
</tbody>
</table>

# 4. Common Intermediate Representation (IR)

The IR is the contract between source analysis and Boomi generation. It should be technology-neutral, versioned and traceable to the exact source artifact and checksum.

## 4.1 Core IR Entities

| **Entity** | **Minimum Attributes** |
|:---|:---|
| Integration | source platform, source ID, business name, owner, version, criticality |
| Trigger | schedule, webhook, API, listener, file, manual, timezone, concurrency |
| Data contract | format, schema reference, sample reference, cardinality and validation rules |
| Step | type, sequence, inputs, outputs, conditions, invoked component and transaction scope |
| Mapping | source path, target path, function, default, lookup, condition and loop context |
| Connector operation | system, connection reference, operation, endpoint/object/query and timeout |
| Error behavior | catch scope, retry, backoff, dead-letter, compensation, alert and response |
| State | watermark/delta, cache, correlation, idempotency key and persistence |
| Nonfunctional | volume, latency, payload size, ordering, security and availability |
| Traceability | source file/object, source locator, target component, rule decision and test evidence |

## 4.2 Example IR Skeleton

{  
"integration": {"sourcePlatform": "celigo\|webmethods", "sourceId": "..."},  
"trigger": {"type": "schedule\|api\|listener", "configuration": {}},  
"contracts": \[{"name": "...", "format": "json\|xml\|flat", "schemaRef": "..."}\],  
"steps": \[{"id": "S1", "type": "extract\|map\|decision\|invoke\|load", "config": {}}\],  
"mappings": \[{"source": "...", "target": "...", "functions": \[\]}\],  
"connections": \[{"logicalName": "...", "connector": "...", "secretRef": "..."}\],  
"errors": {"retry": {}, "handler": \[\], "alerts": \[\]},  
"state": {"delta": {}, "idempotency": {}},  
"traceability": \[{"sourceRef": "...", "irRef": "S1", "targetRef": "..."}\]  
}

## 4.3 Complexity Scoring

| **Dimension** | **Green** | **Amber** | **Red** |
|:---|:---|:---|:---|
| Orchestration | Linear flow with standard shapes | Several branches, loops or subprocesses | Dynamic routing, recursion or complex state |
| Transformation | Direct mapping and standard functions | Lookups, conditional mappings or moderate scripts | Large scripts, opaque rules or many-to-many structures |
| Connectivity | Standard Boomi connector | Custom endpoint behavior or advanced adapter configuration | Unsupported/proprietary protocol or custom library |
| Transactions | Independent operations | Multi-step retry/idempotency requirements | Distributed transaction or complex compensation |
| Artifacts | Complete and consistent | Minor missing samples or documentation | Missing code, contracts, dependencies or configuration |
| Testing | Reliable samples and expected outputs | Partial scenarios | No baseline or inaccessible dependencies |

# 5. AI Agent and Toolchain Design

| **Agent / Module** | **Primary Duties** | **Deterministic Controls** |
|:---|:---|:---|
| Intake Agent | Verify source package, classify artifacts and flag missing dependencies | Manifest, extension allowlist, checksums and secret scan |
| Celigo Analyzer | Resolve integrations, flows, exports, imports, connections, scripts and lookups | JSON/schema validation and ID-reference checks |
| webMethods Analyzer | Decode packages, namespace, FLOW, signatures, Java and adapters | XML parsing, canonical-name resolution and dependency checks |
| Logic Summarizer | Produce pseudocode and business-readable behavior | Prompt templates, source citations and confidence flags |
| IR Builder | Generate normalized IR | IR JSON Schema, enumeration and referential integrity |
| Boomi Planner | Select process patterns, reusable components and configuration model | Approved pattern catalog and architecture rules |
| Component Generator | Generate Boomi components or companion-ready descriptions | Naming, foldering, connection reuse and structural checks |
| Test Generator | Create shape-level, map, connector and end-to-end tests | Golden payloads, expected output and assertions |
| Validator | Compare source intent against generated design and runtime results | Traceability coverage, reconciliation and policy rules |
| Documentation Agent | Generate inventory, TDD, mapping specification and runbook | Template conformance and source references |

## 5.1 Prompt Grounding Package

- Approved Boomi component examples and reusable patterns.

- Naming, folder, component reuse and environment extension standards.

- Security, logging, retry, alerting and audit requirements.

- Connector catalog with approved authentication patterns.

- IR schema, source-to-target mapping rules and known exceptions.

- Prohibited patterns, such as embedded credentials and unbounded retries.

## 5.2 Human Approval Gates

| **Gate** | **Approval Evidence** |
|:---|:---|
| G1 Intake completeness | Manifest, artifact coverage and secret scan accepted |
| G2 Source understanding | Inventory, dependency graph, pseudocode and risk score approved |
| G3 Target blueprint | Boomi component design, reuse decisions and configuration model approved |
| G4 Generated assets | Structural review, peer review and static validation passed |
| G5 Non-production validation | Functional, negative, performance and reconciliation evidence accepted |
| G6 Production release | Change record, rollback, monitoring and operations handover approved |

# 6. Migration Execution Method

## 1. Collect and baseline

Acquire full Celigo account exports/API extracts and complete webMethods custom packages. Generate checksums and a source manifest.

## 2. Discover and classify

Create inventories of interfaces, flows, services, scripts, connectors, schedules, schemas and dependencies.

## 3. Parse and normalize

Use platform parsers to build syntax-aware models and the common IR.

## 4. Explain and verify

Generate plain-language flow descriptions and pseudocode, then review them with source SMEs.

## 5. Design Boomi target

Select native connectors, reusable frameworks, process boundaries, profiles, maps, security and operational patterns.

## 6. Generate assets

Create Boomi components, environment templates, deployment manifests and documentation.

## 7. Validate behavior

Run map tests, mocked connector tests, end-to-end tests and source-versus-target reconciliation.

## 8. Deploy through gates

Promote approved components to controlled environments with rollback and audit evidence.

## 9. Handover and optimize

Publish TDDs, mapping specifications, support runbooks, dashboards and backlog items.

## Suggested Target Repository

migration-workspace/  
source/celigo/  
source/webmethods/  
inventory/  
ir/  
blueprints/  
boomi/components/  
boomi/environment-templates/  
tests/unit/ integration/ e2e/ reconciliation/  
evidence/  
docs/  
config/rules/ patterns/ schemas/

# 7. Validation and Test Strategy

| **Test Layer** | **What to Validate** | **Evidence** |
|:---|:---|:---|
| Artifact completeness | All referenced flows, services, scripts, schemas, connections and libraries are present | Coverage report and unresolved-reference list |
| IR validation | Schema validity, referential integrity, step sequence and traceability | IR validation report |
| Map tests | Field mapping, data types, defaults, loops, lookups, nulls and error cases | Input/output fixtures and assertion results |
| Process tests | Branches, loops, subprocesses, retries, exception paths and state | Process test report |
| Connector tests | Authentication, operation, paging, batching, timeout and transactions | Mock/stub results and controlled integration tests |
| Contract tests | OpenAPI/WSDL/schema compliance and error contracts | Contract validation results |
| Reconciliation | Source and Boomi outputs for the same approved test data | Record counts, checksums and field-level differences |
| Nonfunctional | Volume, payload size, concurrency, ordering, latency and recovery targets | Performance and resilience evidence |
| Security | Secrets, access, encryption, dependencies, logging and data handling | Security scan and approval record |
| Deployment | Environment extensions, component dependencies, rollback and monitoring | Deployment and rollback rehearsal |

## Definition of Done

- Every in-scope source component has a disposition: migrate, consolidate, retire, retain or manually redesign.

- Every migrated component has source-to-IR-to-Boomi traceability.

- No unresolved P0 dependency or embedded credential remains.

- Functional and negative scenarios pass against approved expected results.

- Operational monitoring, alerts, retry behavior and support ownership are defined.

- Deployment and rollback evidence is approved before production release.

# 8. Security, Compliance and Governance

| **Control Area** | **Required Control** |
|:---|:---|
| Source handling | Use least-privilege read access, encrypted storage, checksums and retention rules. |
| Secrets | Replace secret values with references before analysis; do not include credentials in prompts, logs or generated assets. |
| AI grounding | Restrict generation to approved source artifacts, IR schema and Boomi pattern library. |
| Traceability | Record source locator, parser version, model/prompt version, decisions, reviewer and target component. |
| Third-party code | Inventory JARs, JavaScript modules and licenses; scan vulnerabilities before reuse. |
| Data privacy | Use sanitized samples where possible and control sensitive test data. |
| Change control | Separate generation from deployment; require explicit approval for each environment promotion. |
| Audit | Retain inventory, plans, validation evidence, exceptions, approvals and deployment records. |
| Rollback | Maintain previous component versions and documented backout criteria. |
| Operations | Define monitoring, alert routing, runbooks, ownership and service-level expectations. |

## AI-Specific Guardrails

- Require citations to source object IDs or file locations in generated analysis.

- Mark uncertain interpretations and block automatic generation when confidence is below an agreed threshold.

- Never infer missing mappings, credentials, transaction boundaries or error behavior.

- Use deterministic parsers for syntax and LLMs for explanation, classification and assisted translation.

- Require code review and security testing for generated scripts.

# 9. Delivery Artifacts

| **Phase** | **Deliverables** |
|:---|:---|
| Discovery | Source manifest, inventory workbook, dependency graph, interface catalog and completeness report |
| Analysis | Per-flow/service synopsis, pseudocode, complexity score, risks and unresolved questions |
| IR | Versioned IR JSON, IR schema validation, source references and traceability baseline |
| Architecture | As-is/to-be diagrams, pattern decisions, component model and environment strategy |
| Build | Boomi components, reusable framework references, configuration templates and source control package |
| Validation | Test cases, fixtures, reconciliation, performance/security results and exception log |
| Release | Deployment manifest, change record inputs, rollback plan and release evidence |
| Operations | Runbook, monitoring/alerting specification, support matrix and knowledge transfer pack |

## Recommended MVP

| **MVP Capability** | **Celigo** | **webMethods** |
|:---|:---|:---|
| Inventory | Integrations, flows, exports, imports, scripts and connections | Packages, FLOW/Java services, document types and adapters |
| Parsing | JSON resources and JavaScript hooks | manifest, node metadata, flow.xml and Java fragments/source |
| IR | Trigger, steps, mappings, connectors and errors | Service signature, pipeline, FLOW steps, invokes and errors |
| Generation | Boomi process/profile/map blueprint | Boomi process/profile/map blueprint |
| Validation | Reference completeness and fixture-based map tests | Canonical-name resolution and fixture-based FLOW tests |
| Human gate | Script translation and connection behavior | Java, transactions, adapters and dynamic invocations |

<table>
<colgroup>
<col style="width: 2%" />
<col style="width: 97%" />
</colgroup>
<thead>
<tr>
<th style="text-align: left;"></th>
<th><strong>Pilot selection<br />
</strong>Choose one Green Celigo flow and one Green webMethods FLOW service with complete artifacts, available SMEs, representative test data and standard connectors. Use the pilots to validate the IR and evidence model before expanding automation.</th>
</tr>
</thead>
<tbody>
</tbody>
</table>

# 10. Customer / Project Team Artifact Request Checklist

## Celigo

- \[ \] Complete inventory of integrations and standalone flows

- \[ \] JSON/API extracts for integrations, flows, exports, imports and connections

- \[ \] All JavaScript hooks and shared modules

- \[ \] Mapping, lookup cache and file definition metadata

- \[ \] API definitions, schemas and sample payloads

- \[ \] Schedules, webhook/listener and retry/error settings

- \[ \] Sanitized environment-specific configuration

- \[ \] Representative success and failure logs

- \[ \] HLD, LLD, mapping specifications and runbooks

## IBM webMethods

- \[ \] Complete exported custom packages or package directories

- \[ \] manifest.v3 and package dependency list

- \[ \] ns tree including node.ndf/node.idf and flow.xml

- \[ \] java.frag, code/source and required JARs

- \[ \] IS document types, XSD, WSDL, DTD and sample payloads

- \[ \] Adapter services, notifications and sanitized connection metadata

- \[ \] Triggers, publishable documents and messaging configuration

- \[ \] Schedulers, ACL references and runtime properties

- \[ \] Build/deployment scripts, logs, HLD, LLD and runbooks

## For Both Platforms

- \[ \] In-scope interface list and business owners

- \[ \] Source and target systems with operation-level details

- \[ \] Volumes, payload sizes, schedules, SLAs and critical periods

- \[ \] Expected outputs and test data for normal, boundary and failure scenarios

- \[ \] Security, privacy, retention and audit requirements

- \[ \] Known defects, technical debt, manual workarounds and retirement candidates

- \[ \] Production support contacts and release constraints

# 11. Key Risks and Mitigations

| **Risk** | **Impact** | **Mitigation** |
|:---|:---|:---|
| Incomplete exports or missing referenced objects | Incorrect design or failed build | Block migration until reference completeness passes |
| Secrets exposed in source metadata | Security incident | Sanitize at intake, scan recursively and use secret references |
| LLM invents missing behavior | Functional mismatch | Source citations, confidence flags and deterministic validation |
| Custom JavaScript/Java behavior is misunderstood | Data or business-rule defects | AST analysis, pseudocode review, fixtures and SME approval |
| Transaction or retry semantics change | Duplicates or inconsistent data | Explicit IR fields, idempotency design and failure testing |
| Timezones or schedules differ | Missed or duplicate execution | Normalize timezone and test overlap/catch-up scenarios |
| Mappings lose cardinality or null behavior | Data corruption | Schema-aware map tests and field-level reconciliation |
| Shared dependencies are duplicated | Maintenance and licensing issues | Dependency graph and reusable component catalog |
| Target uses too many scripts | Low maintainability | Native-shape-first rule and architecture exception approval |
| Operational controls are deferred | Support failure after go-live | Definition of Done includes alerts, runbooks and ownership |

## Decision Rules for Manual Redesign

- Unsupported or proprietary protocol/adapter without an approved Boomi equivalent.

- Distributed transactions or compensation that cannot be preserved mechanically.

- Dynamic code execution, reflection or runtime service resolution.

- Custom libraries without source, license clarity or security approval.

- Missing baseline behavior, test data or system access.

- Business process consolidation or redesign rather than one-for-one migration.

# 12. Reference Sources and Notes

The following sources were consulted for platform object terminology and file relationships. Product capabilities and export formats can vary by edition and version; validate the actual customer tenant and installed webMethods version during discovery.

| **Source** | **Location** | **Use** |
|:---|:---|:---|
| Celigo Developer Platform - Celigo API | https://developer.celigo.com/api | Documents integrations, flows, exports, imports, connections, scripts and related resources. |
| Celigo Help Center - Available integrator.io APIs | https://docs.celigo.com/hc/en-us/articles/8260227938971-Available-integrator-io-APIs | Lists available resource APIs such as connections, exports, imports, flows, integrations and file definitions. |
| Celigo Help Center - API and JavaScript runtime objects | https://docs.celigo.com/hc/en-us/articles/20239758683035-integrator-io-API-and-JavaScript-runtime-objects | Describes scriptable runtime objects and hook-related considerations. |
| IBM Documentation - Modifying Packages, Folders, or Elements in VCS | https://www.ibm.com/docs/en/webmethods-integration/wm-designer/11.1.0?topic=feature-modifying-packages-folders-elements-in-vcs | States that node.ndf and supporting files such as flow.xml and java.frag are checked out depending on service type. |
| IBM Documentation - Creating a FLOW Service from XML/XSD/DTD | https://www.ibm.com/docs/en/webmethods-integration/wm-designer/11.1.0?topic=cnfs-creating-flow-service-from-xml-document-dtd-xml-schema | Describes document types, schemas and generated flow steps in Designer. |
| Internal migration reference - IIB_to_Boomi_AI_Migration 1.pptx | Internal Microsoft 365 file | Provides the existing governed eight-phase pattern: connect, analyze, select, blueprint, build, validate, deploy and document. |
| Internal migration reference - Latest MigrateAI IQ Solution and Architecture Slides | Internal Microsoft 365 file | Provides the common IR-driven, any-source migration factory concept used as the architectural baseline. |

## Important Implementation Note

<table>
<colgroup>
<col style="width: 2%" />
<col style="width: 97%" />
</colgroup>
<thead>
<tr>
<th style="text-align: left;"></th>
<th><strong>Validate source reality<br />
</strong>The structures in this guide are a collection and analysis baseline. Before coding production parsers, obtain representative exports from the actual Celigo tenant and webMethods environment, create golden fixtures, and version parser rules against those artifacts.</th>
</tr>
</thead>
<tbody>
</tbody>
</table>

## Document End

Prepared as a practical foundation for a Boomi COE AI-assisted migration accelerator covering Celigo integrator.io, IBM webMethods and IBM IIB / App Connect Enterprise.

# 13. IBM IIB / App Connect Enterprise to Boomi

This section extends the same IR-driven migration factory to IBM Integration Bus (IIB) and IBM App Connect Enterprise (ACE). The source parser must reconstruct orchestration from message flows and subflows, business logic from ESQL and JavaCompute implementations, data contracts from message models and schemas, and runtime behavior from policies, configurable services, deployment descriptors and BAR-related assets.

<table>
<colgroup>
<col style="width: 50%" />
<col style="width: 50%" />
</colgroup>
<thead>
<tr>
<th style="text-align: left;"></th>
<th><strong>Core migration rule<br />
</strong>Analyze editable source projects wherever possible. BAR files are useful for deployment inventory and validation, but source message flows, ESQL, Java, schemas and configuration artifacts are required for reliable automated migration.</th>
</tr>
</thead>
<tbody>
</tbody>
</table>

## 13.1 Typical IIB / ACE Workspace Structure

workspace/  
ApplicationName/  
ApplicationName.application  
\*.msgflow  
\*.subflow  
\*.esql  
\*.map  
\*.xslt  
\*.xsd / \*.wsdl / \*.xml / \*.json  
META-INF/  
LibraryName/  
LibraryName.library  
\*.msgflow / \*.subflow / \*.esql / schemas  
JavaProject/  
src/\*\*/\*.java  
lib/\*.jar  
MessageSetProject/  
messageSet.mset  
\*.mxsd / \*.xsd / \*.dfdl.xsd  
deploy/  
\*.bar  
overrides / properties / policies  
docs/  
HLD / LLD / mappings / runbooks / samples

## 13.2 Mandatory IIB / ACE Assets

| **Priority** | **Artifact** | **Why It Is Required** | **Migration Use** |
|:---|:---|:---|:---|
| P0 | Complete application, library and referenced project source | Preserves deployable scope and shared dependencies | Authoritative source baseline and migration waves |
| P0 | \*.msgflow | Defines node topology, terminals, connections and configured properties | Boomi process orchestration and connector placement |
| P0 | \*.subflow | Defines reusable orchestration called by message flows | Boomi subprocesses and reusable patterns |
| P0 | \*.esql | Contains Compute, Filter, Database and routing logic | Maps, Decisions, Set Properties, scripts and connector operations |
| P0 | Java source for JavaCompute/custom nodes | Contains bespoke algorithms and external calls | Native redesign, script or custom connector decision |
| P0 | XSD, WSDL, DFDL and message model files | Defines XML, SOAP, JSON and flat-file contracts | Boomi Profiles, Maps and API contracts |
| P0 | Graphical maps, XSLT and mapping specifications | Contains transformations and field rules | Boomi Maps and reusable map functions |
| P1 | Policies, configurable services and sanitized overrides | Defines endpoints, security and runtime behavior | Connections, operations and Environment Extensions |
| P1 | BAR files and build descriptors | Confirms packaged deployment contents | Inventory reconciliation and deployment traceability |
| P1 | MQ, HTTP, SOAP, File, SFTP, Database and Kafka node settings | Defines transport and operation semantics | Boomi connectors, listeners and API start shapes |
| P1 | Error handlers, monitoring events and logging configuration | Defines failure behavior and observability | Exception framework, alerts and audit patterns |
| P2 | Representative input/output/error payloads and logs | Provides runtime evidence for edge cases | Golden tests and source-target reconciliation |
| P2 | HLD, LLD, interface catalog, runbook and deployment scripts | Validates design intent and operations | Blueprint verification and support handover |

## 13.3 IIB / ACE Parser Requirements

| **Parser** | **Extract** |
|:---|:---|
| Workspace parser | Applications, libraries, references, Java projects, message models and deployable boundaries |
| Message-flow parser | Nodes, terminals, wires, promoted properties, node configuration, labels and execution order |
| Subflow parser | Reusable flow boundaries, inputs/outputs, shared dependencies and calling flows |
| ESQL parser | Modules, routines, SET, CREATE, DELETE, IF, CASE, WHILE, FOR, PROPAGATE, PASSTHRU, database access and exception logic |
| Java parser | JavaCompute entry points, message-tree reads/writes, libraries, calls, exceptions and side effects |
| Schema/model parser | Elements, types, references, cardinality, namespaces, DFDL properties and service contracts |
| Map/XSLT parser | Source-target paths, functions, conditions, loops, namespaces and extension calls |
| Node/config parser | Connector semantics, endpoint references, transaction mode, timeouts, security aliases and environment overrides |
| Deployment parser | BAR contents, overrides, policies, runtime assignment and version metadata |

## 13.4 IIB / ACE to Boomi Mapping

| **IIB / ACE Construct** | **Boomi Target Pattern** | **Migration Notes** |
|:---|:---|:---|
| Application / shared library | Boomi folder hierarchy and shared components | Retain source identifiers and avoid duplicating shared assets |
| Message flow | Boomi Process | Translate nodes and wires into explicit process paths |
| Subflow | Boomi subprocess | Review reusability and input/output contract |
| MQInput / MQOutput | Messaging connector listener / send operation | Preserve queue, transaction, ordering and redelivery behavior |
| HTTPInput / HTTPReply | Web Services Server or API service process | Preserve method, resource, headers, status and error contracts |
| SOAPInput / SOAPReply / SOAPRequest | API/service process plus SOAP connector operation | Preserve WSDL operations, namespaces and faults |
| FileInput / FileOutput / SFTP nodes | Disk, FTP or SFTP connector operations | Preserve polling, file naming, archive and duplicate behavior |
| Compute node with ESQL | Map, Set Properties, Decision, connector operation or script | Split transformation, routing and side effects where practical |
| Filter / RouteToLabel | Decision or Route | Preserve predicate and route semantics |
| Mapping node / XSLTransform | Boomi Map | Rebuild functions, namespaces, loops and defaults |
| JavaCompute | Native shapes, script or custom connector | Port business algorithm, not IIB message-tree APIs |
| Database nodes or ESQL PASSTHRU | Database connector operation | Review dynamic SQL, transactions, stored procedures and batching |
| TryCatch / Throw / error terminal | Try/Catch, Exception shape and error subprocess | Preserve catch scope, retries and response behavior |
| Collector / Aggregate | Document Cache, process properties or aggregation pattern | Confirm correlation, timeout, persistence and restart behavior |
| FlowOrder / PROPAGATE | Explicit process branches and subprocess calls | Validate sequence, message copies and multi-propagation |
| Environment / LocalEnvironment / properties trees | Dynamic document/process properties and extensions | Classify message data versus runtime configuration |
| Monitoring events and user trace | Process reporting, custom logging and alerts | Apply approved observability and data-masking standards |

<table>
<colgroup>
<col style="width: 50%" />
<col style="width: 50%" />
</colgroup>
<thead>
<tr>
<th style="text-align: left;"></th>
<th><strong>IIB / ACE risk hotspot<br />
</strong>ESQL using dynamic references, PROPAGATE, shared variables, database transactions, JavaCompute, DFDL edge cases, aggregation, custom nodes and environment-tree manipulation usually require focused architecture and regression review.</th>
</tr>
</thead>
<tbody>
</tbody>
</table>

## 13.5 IIB / ACE-Specific IR Extensions

| **IR Extension** | **Required Attributes** |
|:---|:---|
| Message tree | Domain, parser, InputRoot/OutputRoot paths, headers, body and namespace handling |
| Flow topology | Node ID/type, input/output terminals, connections, propagation count and execution sequence |
| ESQL semantics | Module/routine, referenced trees, transformations, conditions, database access and propagation |
| Environment state | Environment, LocalEnvironment, DestinationList, variables and lifetime |
| Transaction behavior | Node transaction mode, MQ/database coordination, rollback and commit boundary |
| Correlation/aggregation | Correlation key, fan-out, expected replies, timeout, persistence and partial completion |
| Parser/model | XMLNSC, JSON, BLOB, DFDL, message set/model and validation settings |
| Deployment configuration | Promoted property, policy/configurable-service reference, override and target runtime |

## 13.6 IIB / ACE Complexity Classification

| **Green** | **Amber** | **Red** |
|:---|:---|:---|
| Linear flow, standard nodes, straightforward mapping, complete schemas and samples | Moderate ESQL, subflows, database calls, multiple routes or standard Java utility logic | Dynamic ESQL, JavaCompute-heavy logic, custom nodes, aggregation, distributed transactions or missing source |

## 13.7 IIB / ACE Artifact Request Checklist

- \[ \] Complete Toolkit workspace projects for all in-scope applications and libraries

- \[ \] All .msgflow and .subflow files with referenced projects

- \[ \] All .esql modules, routines and includes

- \[ \] Java source projects, required JARs and dependency/license inventory

- \[ \] XSD, WSDL, DFDL, MRM/message-set and sample payload assets

- \[ \] Graphical maps, XSLT and external mapping specifications

- \[ \] Sanitized policies, configurable services, overrides and promoted-property values

- \[ \] BAR files, build scripts, deployment scripts and runtime assignment details

- \[ \] MQ, HTTP/SOAP, file/SFTP, database and event connector configuration

- \[ \] Monitoring, error handling, logging and operational alert definitions

- \[ \] Success, boundary and failure test data with expected outputs

- \[ \] HLD, LLD, interface catalog, runbooks, SLAs and known-defect list

## 13.8 IIB / ACE Validation Focus

- Compare source node topology with target process paths and verify every terminal has a disposition.

- Validate ESQL message-tree read/write behavior, cardinality, namespaces, null handling and PROPAGATE behavior.

- Test MQ acknowledgement, transactions, ordering, retry and duplicate prevention.

- Reconcile DFDL/flat-file parsing and serialization using representative and boundary payloads.

- Validate environment-tree and destination-list behavior after conversion to Boomi properties.

- Exercise exception paths, rollback, catch scope, logging and monitoring expectations.

- Use source-versus-Boomi output comparison for all approved golden scenarios.

<table>
<colgroup>
<col style="width: 50%" />
<col style="width: 50%" />
</colgroup>
<thead>
<tr>
<th style="text-align: left;"></th>
<th><strong>Recommended IIB pilot<br />
</strong>Select a Green-scored flow using standard MQ, HTTP, File or Database nodes, complete ESQL/source schemas and representative test data. Avoid JavaCompute, aggregation and custom nodes in the first pilot.</th>
</tr>
</thead>
<tbody>
</tbody>
</table>

## 13.9 Alignment with the Common Migration Factory

IIB / ACE should use the same shared lifecycle already defined in this document: intake, inventory, source parsing, dependency analysis, IR generation, Boomi planning, component generation, deterministic validation, governed deployment and documentation. Only the source parser and selected IR extensions are platform-specific. The Boomi planner, generator, validator, evidence model and approval gates remain common.
