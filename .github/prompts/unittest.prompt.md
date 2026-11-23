---
name: unittest
description: "Generate test cases and a Boomi Test mode checklist for a migrated flow/service/integration"
agent: agent
argument-hint: "<flow-name>"
---

# /unittest <flow-name>

## Goal
Produce test cases that exercise the migrated item's logic paths, mapped from the original
source branches so nothing the source handled goes untested — source-agnostic.

## Source guide (load first)
Take the session's `source_type` (set by `/source-connect`; also the `source_type` in `.migration-staging/_inventory/session.json`, also the first line of `.migration-staging/_inventory/repo-inventory.md`), then load
**`.github/sources/<source_type>.md`** (`iib`, `webmethods`, `celigo`, `tibco`, `tdd` or `microservice`) before doing
anything else. It holds that platform's artifact model, construct→Boomi tables, scoring,
redesign guidance and placeholder rules. Never apply another platform's guide.

## Steps

1. Enumerate logic branches from the blueprint, per platform:
   - IIB: every ESQL `IF`/`CASE`/`FOR` condition, every `THROW`, every JavaCompute
     conditional path.
   - webMethods: every `BRANCH` case, every `LOOP`/`REPEAT` iteration boundary, every
     `SEQUENCE`/`EXIT` failure path.
   - Microservice: every endpoint's happy path, each validation rule (one negative case per `if` that rejects input), every exception → status mapping from `@ControllerAdvice` / `HTTPException`, and the source's own unit tests as a baseline where they exist.
   - TDD: every scenario in the TDD's Test Scenarios section first, then every decision/loop/error step in its Process Flow.
   - TIBCO: every transition condition (xpath/otherwise), every Group loop boundary, every error transition and catch path, every Call Process outcome.
   - Celigo: every router/branch condition, every JavaScript hook conditional, every
     export/import delta or paging edge case.
2. For each branch, define a test case: input payload shape, expected routing/output,
   expected exception (if applicable).
3. For every `MAIN_`, include tests asserting that AUDIT START and AUDIT END fire on the happy
   path, and that AUDIT ERROR and the ERROR HANDLER fire with the error message on failure
   (Process Route handlers, or the `[PLACEHOLDER]` Notify output).
4. Include at least one negative test per Try/Catch shape (malformed input, downstream
   connector failure simulation) and one test per placeholder-configured connection
   (confirm the process fails gracefully or is clearly blocked from running against a real
   endpoint until the placeholder is replaced).
5. For a listener/API process built with the Passthrough-Start subprocess architecture (see
   `copilot-instructions.md`), include a test that runs the subprocess directly in Boomi
   Test Mode, independent of the listener Start Shape.
6. Write test cases to `migration-output/<folder>/TestCases/test-cases.md`.
7. Produce a Boomi **Test mode checklist**: which shapes to step through, which connectors to
   point at test endpoints/mock services before running Test mode, and what to check in the
   Process Reporting execution log after each run.

## Notes
- This command does not execute tests — it produces the test plan and checklist for the
  architect (or `/debug`) to run against Boomi Test mode or a deployed Atom.

## API test collections (listener / API integrations)
For every API integration, write the following to
`migration-output/<folder>/TestCases/<Interface>_API_<Verb>_<Resource>/`:
- `api.json`: `{"method": "<VERB>", "path": "<path from the IR>"}`. Take it from the source; never
  invent it.
- `test-data-positive.json`, `test-data-negative.json` and `test-data-edge.json`, each a list of
  `{id, description, expected_status, request_body, query_params, path_override, extra_headers,
  expected_fields}`. Then generate a Postman v2.1 collection:
```
python scripts/export_postman.py --folder migration-output/<folder>/TestCases/<Interface>_API_<Verb>_<Resource>/
```
Payloads in test data are synthetic. Never copy production data into them.

