# Boomi Production Design Standards

Every process this workspace generates, from migration or from a TDD, is designed the way a
senior Boomi developer designs for production. **It is not a skeleton and not a mechanical
translation.** Copilot applies this file in `/migration-plan` (the design) and `/migrate` (the
build). `scripts/process_quality.py` enforces the mechanical parts before anything is pushed.

## 1. Build what is known; never guess what isn't

| Unknown | Outcome |
|---|---|
| Connection properties, credentials, endpoints, hosts, queue/topic names, environment values, process-property values | **Built.** Value is `<PLACEHOLDER_*>` (via `placeholder_registry.record`), set later as environment extensions through the Platform API (`boomi_platform.py extensions`). |
| A detail of a well-known application (Salesforce object, SAP BAPI / IDoc, ServiceNow table, ...; `scripts/known_apps.py`) | **Looked up first**, in the local Boomi references, then the vendor's and Boomi's official documentation on the web. Found: used, with the source recorded. Not found: treated as missing logic (next row). |
| Source/target system, input/output data contract, the business logic of a step, a called service that isn't available, mapping rules | **Built with a placeholder process** in that step's place, with a note, and the rest of the integration is built, as long as no more than the C22 share (default 50%) of the integration's logic is unknown. |
| Most of an integration's logic (above C22), or there is nothing to put a placeholder in (no source, unreachable flow, no business logic found) | **Not built.** The integration is `BLOCKED` in `readiness.json` and reported with what the architect must supply. |
| Trigger | **Built** as `MAIN_` with its Passthrough start; no listener or schedule until the trigger is supplied. |

`build_readiness.py` classifies every gap and works out each integration's unknown-logic share.
Missing logic is never guessed: it is a named, tracked placeholder process or, when most of an
integration is unknown, a blocked integration. **No unnamed skeleton, no dummy process, no
"NOT IMPLEMENTED" shapes.** The architect replaces a placeholder by supplying the information
(`MODIFY PLAN: <gap> <information>`), keeps a gap blocking (`MODIFY PLAN: <gap> block`), changes
the threshold (`MODIFY PLAN: C22 70%`) or forces placeholders on a mostly-unknown integration
(`MODIFY PLAN: <gap> placeholder`). Everything else follows the standard defaults in §8.

**Placeholder process.** A `PLACEHOLDER_<Subject>_<gap id>` subprocess in the missing step's
place (`scripts/placeholder_process.py`), built automatically under C22 or at the architect's
request:
- Passthrough start, Try/Catch, a `[PLACEHOLDER-PROCESS]` Notify naming the gap, then an
  Exception (`fail`, the default) or Return Documents (`passthrough`). The catch path re-throws.
- Its "Done" return path is wired into the caller, so only the subprocess changes when the real
  logic arrives.
- Its description carries the note: what it stands in for, and whether it was automatic.
- A checkpoint's placeholder passes documents through (the recovery is redesigned); others raise
  the error.
- It is recorded in `placeholders.json` and refused for PROD by `/deploy`.
- It exists only for a gap listed in `readiness.json`; no other stub is ever built.

## 2. Modular structure

```
LISTENER_<Name>      (only for API / listener triggers; thin)
   Start (WSS / listener operation)
   Try/Catch ── Try ─> Process Call MAIN_<Name> (Passthrough, wait) ─> Return Documents (response)
              └ Catch ─> Set error response props ─> Return Documents (error response, mapped status code)

MAIN_<Name>          (all business logic & mappings of one integration; Passthrough start when
                      called by a listener, otherwise the connector/schedule start)
   Start
   Set Properties  "Set execution context"   integration name, correlation id (CORRELATION_ID_SOURCE)
   Branch ── 1 ─> AUDIT START   (own branch path → Stop continue=true)
          └─ 2 ─> Try/Catch
                    Try   ─> business logic (Decision / Map / connector ops / Process Call Common_*)
                          ─> Branch ── 1 ─> AUDIT END (own path → Stop continue=true)
                                    └─ 2 ─> Return Documents / Stop continue=true
                    Catch ─> Branch ── 1 ─> AUDIT ERROR
                                     ├─ 2 ─> ERROR HANDLER
                                     └─ 3 ─> Exception (non-API: execution marked failed)
                                             or Return Documents "Error" (when MAIN_ is called by a
                                             listener: MAIN_ has two Return Documents shapes, Success and
                                             Error, so the listener's Process Call gets two return paths
                                             and maps each to the right response)

Common_<Name>        (logic genuinely shared by 2+ integrations; Passthrough start)
   Start (Passthrough) ─> Try/Catch
       Try   ─> logic ─> Return Documents
       Catch ─> Exception (re-throw with context to the calling MAIN_)  — MAIN_ audits and calls
                the error handler once; no double handling
```

Rules:
- **Audit and error-handler calls sit on their own Branch path** ending in `Stop continue="true"`.
  A Process Route replaces the document with whatever the handler returns, so it is never put
  inline on the business path.
- Split a `MAIN_` into further `Common_`-style subprocesses only for real reuse, or when one
  stage is large enough to be tested on its own (Passthrough start). Don't fragment it for the
  sake of it.
- Each Decision has both paths wired. Each Route has its Default path wired. Every path ends in
  an explicit `Stop` (with `continue`), `Return Documents` or `Exception`. Nothing is left
  unwired (`toShape="unset"`).
- **One Map per input message.** Field-level lookups and external calls go inside the map
  (map functions, connector-call functions, cross-reference lookups).
- No hard-coded environment values. Use process properties or connection/operation extensions.

## 3. Error handling (every process)

- A process-wide Try/Catch directly after Start (after the AUDIT START branch on `MAIN_`).
  `catchAll="true"`.
- **Retries go on the connector operation's Try/Catch, not on the process-wide one.** Network and
  HTTP: 2–3 retries. Database writes: at most 1, and only when the write is idempotent. Never
  retry transformations.
- **Business validation failures:** a Decision followed by an `Exception` shape with a
  meaningful, parameterised message (business error). **Technical failures** are caught by
  Try/Catch. Both reach the catch path.
- Catch path on `MAIN_`: AUDIT ERROR, then the ERROR HANDLER (both carry
  `meta.base.catcherrorsmessage`). Then either fail the execution (Exception) or return the error
  to the listener.
- API errors are mapped to HTTP status codes by the listener (`4xx` for validation, `5xx` for
  technical). The response body never contains a stack trace.

## 4. Message auditing (metadata only)

- `MAIN_` audits at **START**, **END** and **ERROR**.
- The record contains integration name, process name, execution id, correlation id, status,
  event time and record count, plus the error message on ERROR. **The payload is never
  logged.** Notify shapes never log `current` documents in production paths.
- **Common handlers exist** (`.env` `*_HANDLER_MODE=process_route`): Set Properties (the
  handler's property contract from `HANDLER_PROPERTY_MAP`) → Process Route
  `resource::rout:<id>` with a static route key → Stop continue=true on every return path and
  on Default.
- **No common handlers** (`*_HANDLER_MODE=placeholder`): a `[PLACEHOLDER] AUDIT START|END|ERROR`
  or `[PLACEHOLDER] ERROR HANDLER` Notify in the same slot, carrying the same metadata. It is
  reported for replacement, and swapping in the real handler later changes nothing else.
- Generate these slots with `handler_config.render_handler_block(...)`; never hand-write them.

## 5. Idempotency, volumes and state

- **Inbound duplicates:** for messages that can arrive twice (listeners, queues, file polls),
  design an idempotency check using the source's natural key (Decision + Cross Reference /
  Document Cache / target lookup), or record in the blueprint why it isn't needed.
- **Volumes:** for large data sets, use Flow Control (batch / parallel units) and paging on
  connector queries. Profile each data contract with its real cardinality.
- **Delta / last-run state:** use the date parameter `lastsuccessful`
  (`updateRunDates="true"`), or a persisted process property. Never a hard-coded date.
- **Process options:** set `allowSimultaneous`, `updateRunDates` and `workload` deliberately per
  `references/components/process_component.md`. Listeners allow simultaneous executions;
  schedulers with state usually don't.

## 6. Naming

Processes: `LISTENER_<Integration>`, `MAIN_<Integration>`, `Common_<Function>`. The interface
folder is `<ProjectShort>_<Integration>`. Everything else follows the LTM Interop naming
convention (underscore separators, PascalCase segments):

| Component | Pattern | Example |
|---|---|---|
| API Service | `<Domain> <API Name> API` | `Policy Management API` |
| Process Route | `ROUTE_<Purpose>` | `ROUTE_PolicyOperations` |
| Map | `MAP_<Source>_TO_<Target>` | `MAP_Request_TO_GWPolicy` |
| Profile | `<Entity>_<Direction>_<Format>` (Request / Response / Inbound / Outbound; JSON / XML / CSV / Flat) | `Policy_Request_JSON` |
| Connection | `CONN_<System>` (system only, no protocol suffix) | `CONN_Guidewire` |
| Operation | `<Action>_<Object>` | `GET_Policy`, `UPSERT_Claim` |
| Process Property | `PP_<Purpose>` | `PP_API_Config` |
| Environment Extension | `EXT_<Property>` | `EXT_BaseURL` |
| Cross Reference | `XREF_<Source>_<Target>` | `XREF_ProductCode` |
| Document Cache | `CACHE_<Purpose>` | `CACHE_AccessToken` |

Shape labels say what the step does in business terms.

## 7. Deployment notes

- Process Route participants (the handler route component and its subprocesses) are **not**
  bundled with the parent. `/deploy` verifies they are already deployed in the target
  environment and never deploys them on the project's behalf.
- A process containing a Process Route step can't be packaged in a process library,
  integration pack or bundle.

## 8. Standard defaults (plan considerations)

`/migration-plan` applies these instead of asking, and lists each as a numbered consideration
(`scripts/plan_considerations.py`, which encodes this table). The source wins where it states
the behaviour; `MODIFY PLAN: <id> <change>` overrides any of them, for all integrations or
`for MAIN_x`.

| Id | Area | Applies to | Default |
|---|---|---|---|
| C01 | Output folders | all | Prefix = the source subfolder's suggested short name (`<Short>_<Interface>`); `standalone` = no prefix |
| C02 | Process structure | all | `LISTENER_` (API / listener only) → `MAIN_` → `Common_` for logic used by 2+ integrations (§2) |
| C03 / C04 | Error / audit handler | all | The project's handlers via Process Route when `.env` configures them and they verify; otherwise `[PLACEHOLDER]` Notify slots (§4) |
| C05 | Correlation id | all | Boomi execution id, unless the source message carries a business correlation id |
| C06 | Error behaviour | API | JSON error body; 4xx validation / business, 500 technical, 503 / 504 downstream unavailable / timeout; no stack traces |
| C07 | Error behaviour | event / listener | The message fails the execution after AUDIT ERROR + ERROR HANDLER, so the listener's redelivery / dead-letter policy applies |
| C08 | Error behaviour | scheduled / batch | Failing documents caught individually; execution marked failed; successful documents not rolled back |
| C09 | Retries | all | Connector-level: HTTP / network 3; database writes 1 only if idempotent; transformations never (§3) |
| C10 | Timeouts | all | Connect 10 s; read 25 s in API integrations, 120 s in event / batch |
| C11 | Idempotency | event, batch | Natural business key: upsert, or Cross Reference / Document Cache / target lookup before insert (§5) |
| C12 | Idempotency | API | None beyond HTTP semantics (GET / PUT / DELETE idempotent; POST as in the source) |
| C13 | Ordering | all | Preserved only where the source enforced it (that listener: `allowSimultaneous=false`) |
| C14 | Volumes and paging | all | All queries paged; Flow Control (100 per unit) only where the source batches or shows large volumes |
| C15 | Delta state | batch | `lastsuccessful` date parameter or a persisted process property; never a hard-coded date |
| C16 | Process options | all | Boomi's recommendation per start-step type (`references/components/process_component.md`); `workload=general` |
| C17 | Logging and data protection | all | No payload logging; credentials and environment values via extensions |
| C18 | Connectors and mapping | all | HTTP Client for REST / HTTP; Marketplace connector when one exists; one Map per input message |
| C19 | Naming | all | §6 |
| C20 | Trigger type unknown | those integrations | The event / listener defaults (C07, C11) |
| C21 | Unknown values | all | `<PLACEHOLDER_*>`, set later as environment extensions through the Platform API (`/deploy` step 6a) |
| C22 | Missing logic | all | Built as placeholder processes with notes; an integration is blocked only when more than 50% of its logic is unknown. Well-known applications are looked up in official documentation first |
| G… | Review items | as listed | Standard handling per category (`build_readiness.DEFAULT_HANDLING`), e.g. custom code translated per the source guide, health endpoints dropped |
| G… | Project-wide gaps | all integrations | Applied to every integration until `MODIFY PLAN: G… applies to MAIN_x` narrows it |
| G… | Documentation lookups | as listed | Done by Copilot in `/analyze`; `APPROVE PLAN` waits until none is pending |
| G… | Missing logic | as listed | Placeholder process (C22), listed under "Built with a placeholder process"; `MODIFY PLAN: <G-id> block` keeps it blocking |
| G… | Blockers | as listed | **Not defaulted.** Listed as "Not built"; `MODIFY PLAN: <G-id> <information>` resolves it, `MODIFY PLAN: <G-id> placeholder` forces a placeholder |
