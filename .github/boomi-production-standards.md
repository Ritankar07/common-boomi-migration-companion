# Boomi Production Design Standards

Every process this workspace generates, from migration or from a TDD, is designed the way a
senior Boomi developer designs for production. **It is not a skeleton and not a mechanical
translation.** Copilot applies this file in `/migration-plan` (the design) and `/migrate` (the
build). `scripts/process_quality.py` enforces the mechanical parts before anything is pushed.

## 1. Build only what is fully known

| Unknown | Outcome |
|---|---|
| Connection properties, credentials, endpoints, hosts, queue/topic names, environment values, process-property values | **Built.** Value is `<PLACEHOLDER_*>` (via `placeholder_registry.record`), set later by environment extensions. |
| Trigger, source/target system, input/output data contract, the business logic of any step, a called service that isn't available, mapping rules | **Not built.** The integration is `BLOCKED` in `readiness.json`. The gap is reported with what the architect must supply. **No skeleton, no dummy process, no "NOT IMPLEMENTED" shapes.** |

`build_readiness.py` classifies every gap; `/migration-plan` resolves blockers only with the
architect's answers. A process that cannot be built completely is reported, not stubbed.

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
