---
name: feasibility-study
description: "Can the selected integrations be built in Boomi? Reference-backed feasibility report with verdicts, complexity, blockers, conditions and indicative effort"
agent: agent
argument-hint: "[integration names]  (default: the /select-flows selection, else all)"
---

# /feasibility-study [names]

## Goal
Decide, per integration, whether it can be built in Boomi, and back every "yes" with the
official Boomi reference material in `references/` (the `boomi-integration` skill's references,
synced from `OfficialBoomi/bc-integration`). The output is a complete report: verdict,
complexity, blockers, conditions and risks, redesign needs, and an indicative effort size.
Run it after `/analyze` (before or after `/select-flows`). It's read-only and needs no Boomi
credentials.

## Source guide (load first)
Take the session's `source_type` (from `.migration-staging/_inventory/session.json`), then
load **`.github/sources/<source_type>.md`** before anything else. It holds that platform's
construct → Boomi tables and scoring. Never apply another platform's guide.

## Steps

1. **Check the references are current.** Read `references/.last-sync`. If it's older than about
   two months, say so and suggest `/sync-references` (don't block on it).

2. **Run the reference check:**
   ```
   python scripts/feasibility_report.py --flow-name <plan-key> [--integration MAIN_x ...]
   ```
   For each integration it maps every source step to a Boomi capability and cites the
   reference file that documents it (steps/, components/, guides/). It maps every connection
   (by the protocol the source declares) to a Boomi connector reference. Then it combines this
   with the analysis: complexity tier and dimensions, readiness gaps (blockers and review items)
   and RED patterns. It writes `MigrationPlan/feasibility-report.md` and `.json` with one verdict
   per integration:
   - **FEASIBLE**: every construct and connector maps to a documented Boomi capability.
   - **FEASIBLE WITH CONDITIONS**: buildable, but with review items, connectors without a bundled
     reference, or AMBER complexity.
   - **FEASIBLE AFTER REDESIGN**: e.g. checkpoint/restart or distributed (XA) transactions;
     Boomi has neither.
   - **FEASIBLE WITH PLACEHOLDERS**: buildable now; some logic is unknown and is built as
     placeholder processes (with notes) that must be replaced before PROD.
   - **PENDING DOCUMENTATION LOOKUP**: a gap about a well-known application hasn't been looked
     up in official documentation yet: do it (as `/analyze` describes), then rerun.
   - **BLOCKED - MOST LOGIC UNKNOWN**: more of the logic is unknown than C22 allows; not built.
   - **BLOCKED - INFORMATION NEEDED**: blocked for another reason (nothing to put a placeholder
     in, or kept blocking by the architect).
   - **NOT FEASIBLE IN BOOMI AS-IS**: a pattern Boomi doesn't support (streaming sockets, ML
     inference, session state, OS calls).

3. **Expert review: check what the script couldn't confirm.** For each integration, in order:
   - **Read the cited references** for the constructs that carry conditions, at minimum:
     - custom code → `steps/data_process_custom_scripting.md`;
     - loops and batching → `steps/flow_control_step.md`;
     - transactions → the database connector operation reference and `BOOMI_THINKING.md`;
     - listeners → `components/web_services_server_start_shape_operation.md` and
       `components/api_service_component.md`;
     - plus `guides/boomi_patterns.md` and `guides/boomi_platform_reference.md` for platform
       limits.
     Confirm or correct the capability the script chose, quoting the reference briefly.
   - **Custom code** (IIB JavaCompute, webMethods Java service, Celigo hook, TIBCO Java,
     microservice logic): read the code. Say whether it is a pure transformation (map functions
     / Groovy), an external call (connector), or an algorithm needing manual porting. Quote the
     import or call that decides it.
   - **Connectors marked "no bundled reference"**: check the Boomi connector catalogue with
     `/marketplace` (or say which standard connector applies, e.g. JMS, IBM MQ, Kafka, SOAP
     client) and note version or broker constraints.
   - **Complex control flow** (ESQL FOR/WHILE/THROW, webMethods BRANCH/LOOP/REPEAT/EXIT, TIBCO
     group/iterate, Celigo router): show the construct and its Boomi target.
   - **Volumes and non-functional needs** the source shows (large files, high message rates,
     ordering, long-running waits): check them against the references and flag any limit.
   - For one integration in depth, re-run its parser on just that item (as in `/analyze`, e.g.
     `microservice_parser.py <dir> --include <Class.method> --outline`, `tibco_parser.py --entry`).

4. **Complete the report.** Add an **"Expert review"** section to `feasibility-report.md` for each
   integration. It holds the confirmed or corrected verdict with the reason, the custom-code
   classification, connector findings, redesign proposals (what changes in Boomi and why), and
   any change to the effort size.
   - **Changing a verdict:** never move one to a more favourable verdict without a reference or
     source evidence. A BLOCKED integration stays BLOCKED until its information is supplied (or C22 changes).
   - **Summary at the top:** counts per verdict, the top blockers across the selection, and the
     recommended order to migrate (FEASIBLE first, then WITH CONDITIONS, redesign items last).

5. **Present it:** the summary table (integration, verdict, complexity, blockers, conditions,
   effort), the main blockers with what's needed, and the link to the report.
   - **Next step:** `/select-flows`, which proposes FEASIBLE and WITH CONDITIONS first.
   - **Blocked integrations:** their information can be supplied later in `/migration-plan`
     with `MODIFY PLAN: <gap id> ...`.
   - **Score changes:** offer to update `analysis-report.md` if the review changed a score.

## Notes
- Read-only against the source. Writes only `feasibility-report.md` / `.json` (and
  `analysis-report.md` if the architect agrees to a score change).
- The effort size is an indicative T-shirt size (S / M / L / XL) from step count, complexity
  and conditions; label it as indicative, not an estimate.
