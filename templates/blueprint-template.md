# Migration Blueprint — {{ITEM_NAME}}

**Source Platform:** {{SOURCE_PLATFORM}}   **Score:** {{TIER}}   **Source:** {{SOURCE_PATH}}   **Approved:** {{APPROVAL_STATUS}}

## Overview
{{ITEM_PURPOSE_DESCRIPTION}}

## Flow Consolidation

From the IR's `consolidation` (all sources): one `MAIN_` per integration entry point; source
flows / services / processes / subflows / endpoints used by one integration are folded in, and
those used by 2+ become `Common_` subprocesses.

| Integration (Boomi process) | Trigger | Source items folded in | Common subprocesses called |
|---|---|---|---|
| {{INTEGRATION_PROCESS}} | {{TRIGGER}} | {{FOLDED_ITEMS}} | {{COMMON_SUBPROCESSES}} |

| Common subprocess | Source item | Used by |
|---|---|---|
| {{COMMON_SUBPROCESS}} | {{SOURCE_ITEM}} | {{INTEGRATIONS}} |

## Redesign Decisions

| Source construct | Boomi design | Reason |
|---|---|---|
| {{SOURCE_CONSTRUCT}} | {{BOOMI_DESIGN}} | {{WHY_THIS_IS_BETTER_IN_BOOMI}} |

## Source Coverage (nothing missed)

Main process: `MAIN_{{INTEGRATION_NAME}}`. Verified with `coverage_verifier.py` — status: {{COVERAGE_STATUS}}

| Source item | Disposition | Boomi component / shape | Reason (if merged/native/placeholder/dropped) |
|---|---|---|---|
| {{SOURCE_ITEM}} | {{DISPOSITION}} | {{BOOMI_COMPONENT}} | {{REASON}} |

## Build Readiness

Status: {{BUILDABLE | REVIEW (accepted) | BLOCKED}} — gaps: {{GAP_IDS}} (see `gap-report.md`)
Not built: {{BLOCKED_COMPONENTS_AND_WHAT_IS_NEEDED}}

## Process Structure (production standard)

| Component | Role | Start | Structure | Path ends |
|---|---|---|---|---|
| {{LISTENER_X}} | listener | WSS / listener | Try/Catch → Process Call MAIN_ → response / mapped error response | Return Documents |
| {{MAIN_X}} | main | Passthrough / connector / schedule | context → AUDIT START → Try/Catch [logic] → AUDIT END; catch → AUDIT ERROR + ERROR HANDLER | {{Exception / Return "Error"}} |
| {{Common_X}} | common | Passthrough | Try/Catch [logic] → Return Documents; catch → Exception | Return Documents |

## Error Handling, Audit & Handlers

- Error handler: {{process_route resource::rout:<id> key <key> | [PLACEHOLDER] Notify}}
- Audit handler: {{process_route resource::rout:<id> keys START/END/ERROR | [PLACEHOLDER] Notify}}
- Property contract: {{HANDLER_PROPERTY_MAP}} — correlation id from {{CORRELATION_ID_SOURCE}}
- Retries: {{connector → count}} — business-rule exceptions: {{rules}} — HTTP status mapping: {{codes}}

## Non-Functional Design

- Idempotency key / duplicate handling: {{...}}
- Volumes, batching, paging, Flow Control: {{...}}
- Process options (allowSimultaneous / updateRunDates / workload): {{...}}

## Component-by-Component Mapping

| Source Construct | Type | Boomi Shape/Component | Notes |
|---|---|---|---|
| {{CONSTRUCT_NAME}} | {{CONSTRUCT_TYPE}} | {{BOOMI_TARGET}} | {{NOTES}} |

## Transformation Logic Translation

One Map per input message. Field-level lookups and external calls go inside the map (map
functions, Cross Reference, connector call), not as separate steps around it.

| Map | Input message → output | Source Location | Statement/Step | Boomi Construct (field rule / function / external call) |
|---|---|---|---|---|
| {{MAP_NAME}} | {{INPUT_TO_OUTPUT}} | {{LOCATION}} | {{STATEMENT}} | {{TARGET}} |

## Connector Selection

| Outbound Call | Chosen Connector | Reason |
|---|---|---|
| {{CALL}} | HTTP Client / REST Client | {{REASON — HTTP Client unless a specific capability requires REST Client}} |

## Custom-Logic Translation (JavaCompute / Java Service / JavaScript Hook / TIBCO Java / Microservice Code)

| Name | Classification | Boomi Target | Detail |
|---|---|---|---|
| {{NAME}} | {{CLASSIFICATION}} | {{TARGET}} | {{DETAIL}} |

## Profile / Contract Translation

| Field | Type | Length/Delimiter | Boomi Profile Field |
|---|---|---|---|
| {{FIELD}} | {{TYPE}} | {{LENGTH}} | {{PROFILE_FIELD}} |

## Error Handling Plan
{{ERROR_HANDLING_NOTES — process-wide Try/Catch on every process; connector-level retries (counts); Decision + Exception business rules; MAIN_ catch path (AUDIT ERROR + ERROR HANDLER, then Exception or "Error" return); Common_ re-throws to its caller}}

## Listener/API Architecture Plan (if applicable)
{{LISTENER_ARCHITECTURE_NOTES — thin LISTENER_<Name> → Process Call MAIN_<Name> (Passthrough, wait=true, Success / Error paths), error → 4xx / 5xx response mapping; or "not applicable"}}

## API Process Specifics (if applicable)
{{API_PROCESS_NOTES — API Service Component, advance-section headers, resource paths, or "not applicable"}}

## Placeholder Plan

| Component | Field | Placeholder Kind | Reason |
|---|---|---|---|
| {{COMPONENT}} | {{FIELD}} | {{KIND}} | {{REASON}} |

## Dependency Declarations

| Component | Depends On |
|---|---|
| {{COMPONENT}} | {{DEPENDENCY_LIST}} |

## Considerations

The rows of `MigrationPlan/considerations.md` that apply to this integration: the standard
defaults the plan applied and any `MODIFY PLAN` changes. Change with `MODIFY PLAN: <id> <change>`.

| Id | Area | Decision (effective) | Basis |
|---|---|---|---|
| {{ID}} | {{AREA}} | {{DECISION}} | {{BASIS}} |

Not built - information needed (if any): {{GAP_ID — what is needed}}. Missing logic is never
guessed or stubbed.
