---
name: unittest
description: "Generate test cases for a migrated integration and run them on STG through the Boomi Platform API"
agent: agent
argument-hint: "<flow-name> [--run]"
---

# /unittest <flow-name> [--run]

## Goal
Produce test cases that exercise the migrated item's logic paths, mapped from the original
source branches so nothing the source handled goes untested — source-agnostic. Then run them
on STG through the Boomi Platform API (`scripts/boomi_platform.py`) and read the results and
process logs from the API. Nobody opens the Boomi UI, Test mode or Process Reporting.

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
   `copilot-instructions.md`), test through the listener endpoint (`api-test`, step 8). The
   parent's process log contains the `MAIN_` subprocess output, so the audit checks still
   apply. A standalone `MAIN_` run (`execute`) is only meaningful when the process carries the
   official isolation harness (`references/guides/process_testing_guide.md`, Subprocess
   Testing Strategy); ExecutionRequest cannot inject a document.
6. Write test cases to `migration-output/<folder>/TestCases/test-cases.md`.
7. For each test case, record how it runs: `execute` (scheduled / batch `MAIN_`, with any
   `--property` values the case needs), `api-test` (listener / API), or "needs harness" (a
   case that needs an inbound document on a non-listener process without the harness; say so
   plainly instead of inventing a way). Also record the log text it expects (step 8).
8. **Run on STG with `--run`** (or when the architect asks), through the Platform API only:
   - Prerequisites, all by API: `python scripts/boomi_platform.py deployments --flow-name <f>
     --component <MAIN_x> --env stg` must PASS (deployed to STG); `atoms --env stg` shows the
     test runtime `BOOMI_TEST_ATOM_ID` ONLINE. If either fails, stop and say what to deploy.
   - Scheduled / batch / event `MAIN_`:
     ```
     python scripts/boomi_platform.py execute --flow-name <f> --process <MAIN_x> --logs ^
       --expect "AUDIT START" --expect "AUDIT END" [--property NAME=VALUE ...]
     ```
     It runs the process (ExecutionRequest), waits for the execution record, downloads the
     process log (ProcessLog) to `logs/`, and checks the expected text. For error-path cases
     expect `AUDIT ERROR` and `ERROR HANDLER` instead. With `[PLACEHOLDER]` slots the Notify text
     is in the log. With Process Route handlers the check looks for the slot's shape label; if
     it reports "not found", read the saved log before calling the case a failure.
   - Listener / API: `python scripts/boomi_platform.py api-test --folder
     migration-output/<folder>/TestCases/<Interface>_API_<Verb>_<Resource>/ --env stg --flow-name <f>`
     sends every case in `test-data-*.json` to the deployed endpoint, checks
     `expected_status` and `expected_fields`, and lists the executions the calls produced. For
     each execution, `logs --execution-id <id> --flow-name <f> --expect "AUDIT START" ...`.
   - Tests never run on PROD: the script refuses a runtime attached to the PROD environment.
   - Write `migration-output/<folder>/TestCases/test-results.md`: one row per case (id, how
     run, status, execution id, audit checks, PASS / FAIL) from the JSON the script saved in
     `TestCases/`. A FAIL goes to `/debug <flow> --execution-id <id>`.

## Notes
- Without `--run` this command writes the test cases and test data only. With `--run` it
  runs them on STG through the Platform API and reports results; it never changes a component
  or a deployment.

## API test collections (listener / API integrations)
For every API integration, write the following to
`migration-output/<folder>/TestCases/<Interface>_API_<Verb>_<Resource>/`:
- `api.json`: `{"method": "<VERB>", "path": "<path from the IR>"}`. Take it from the source; never
  invent it.
  Add `"boomi_path"` (the deployed path on the shared web server, from the API Service component
  or WSS operation: `/ws/rest/...` or `/ws/simple/...`) and `"process_id"` (the listener's
  componentId from the component registry) so `api-test` can call it and find its executions.
- `test-data-positive.json`, `test-data-negative.json` and `test-data-edge.json`, each a list of
  `{id, description, expected_status, request_body, query_params, path_override, extra_headers,
  expected_fields}`. Then generate a Postman v2.1 collection:
```
python scripts/export_postman.py --folder migration-output/<folder>/TestCases/<Interface>_API_<Verb>_<Resource>/
```
`api-test` runs the same files through the Platform API flow above; the Postman collection
stays available for anyone who wants it. Payloads in test data are synthetic. Never copy
production data into them.

