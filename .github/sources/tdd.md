<!-- Source-specific guide. Loaded by the prompts when source_type == "tdd".
     Edit this file freely: it affects ONLY TDD-driven builds. Cross-source rules
     live in ../copilot-instructions.md. -->

# TDD → Boomi — Source Guide

There is **no legacy system**: the Technical Design Document is the requirement. The goal is a
well-designed native Boomi solution that satisfies the TDD, built through the same pipeline
(`/analyze` → `/migration-plan` → `/migrate` → `/push` → validation), with the same human
gates, placeholders, error handling and coverage verification.

## TDD artifact model

`scripts/tdd_parser.py` reads `.md`/`.txt`/`.docx`/`.pdf` — plus `.xlsx`/`.xlsm`/`.csv` data-mapping
files — from `tdd-source/<subfolder>/` and produces an `IntegrationIR` (`source_platform == "tdd"`). Structure it recognises (template:
`templates/tdd-input-template.md`):

| TDD element | IR / Boomi target |
|---|---|
| `Integration: <Name>` heading | one integration → `MAIN_<Name>` process |
| `Common: <Name>` heading / `[call: <Name>]` | common subprocess `Common_<Name>` + Process Call |
| Trigger (api / schedule / listener / file / manual) | Start shape; api & listener integrations use the listener + audit architecture |
| Process Flow steps | trigger, map, connector (HTTP Client preferred), call, decision, loop, error, script, reply, log |
| Mappings table, or an Excel/CSV mapping sheet the TDD refers to | Boomi Map — **one Map per input message**, field-level external lookups inside the map |
| Systems and Connections table | Boomi connections; credentials/endpoints gaps → `<PLACEHOLDER_*>` |
| Data Contracts table | JSON/XML/flat-file Profiles |
| Error Handling / Test Scenarios | error design / `/unittest` |

Step classification is keyword-based and **best-effort**: a step the parser can't classify is
`unknown` (ambiguous) — it never guesses; it becomes missing logic in the gap report: a placeholder process with a note until the TDD is clarified (or a blocked integration when most of it is unclear).

## Input formats

| Format | Handling |
|---|---|
| `.md` / `.txt` | Markdown follows the template; plain text gets headings re-detected |
| `.docx` | Heading styles, numbered/bulleted lists and tables are read; `Integration: X` lines work even without heading styles |
| `.pdf` | `pdftotext -layout` (pypdf fallback); headings and column-aligned tables are rebuilt best-effort — a verification note is always added to the gap report |
| `.xlsx` / `.xlsm` / `.csv` | **Data-mapping files** referenced by the TDD. Header row = a Source column + a Target column (optional: rule/transformation, default, lookup, condition, types, required). Each sheet is assigned to an integration by sheet name, or by the sheet/file being mentioned in that integration's section; a sheet that can't be assigned uniquely is kept as `(unassigned)` and listed in the gap report — never guessed. Cover/Notes/History sheets are skipped. |
| `.xls` | Not read — save as `.xlsx` |

Referenced-but-missing mapping files (named in the TDD, absent from the folder) are gap-report
entries and become placeholders. Mapping files present but not referenced are used and flagged.
When reading a TDD, Copilot should also open the mapping workbook itself for anything the parser
could not classify (e.g. lookups to cross-reference tables, multi-row rules).

## Scoring (six dimensions)

Orchestration (decisions/loops), Transformation (mappings, scripts, missing field rules),
Connectivity (systems, unnamed systems), Transactions (error-handling design), Artifacts
(missing/ambiguous steps; no steps = RED), Testing (test scenarios present?). Overall tier =
worst dimension. Tiers for a TDD mostly measure **design completeness**, not legacy risk.

## TDD rules

- **Design from Boomi's perspective.** Apply Boomi best practice directly (`references/`,
  `BOOMI_THINKING.md`); where the TDD is silent on *how*, choose the standard Boomi pattern and
  record it as a design decision in the blueprint. Where it is silent on *what* (missing system,
  schema, rule, trigger), do **not** invent it: it is a BLOCKER for that integration. Missing credentials and endpoints are placeholders.
- **Never silently change requirements.** Anything the TDD states is a requirement; coverage
  verification treats every TDD step, mapping, connection, contract and integration as a source
  item that must map to a Boomi component (or be merged/native/dropped with a reason).
- **Ambiguity → gap report.** `/analyze` lists ambiguous steps, missing triggers, missing
  schemas and unnamed systems. `/migration-plan` lists each blocker in the plan's considerations
  instead of asking; the architect supplies it with `MODIFY PLAN: <gap id> <information>`. A
  missing error design takes the standard defaults (C06-C09). A blocker without information
  keeps that integration unbuilt, and `/migrate` never asks.
- **Feedback loop.** After `/migrate`, `/document` produces the **as-built** TDD from
  `templates/tdd-template.md`; reconcile it with the source TDD (the TDD remains the authority
  for requirements; the as-built TDD records what Boomi actually implements and the placeholders
  still open).

## Main process rule (MAIN_) and source-coverage check

- One `MAIN_<IntegrationName>` process per integration holding all its logic and mappings;
  only functionality shared by 2+ integrations (TDD "Common" sections) is a `Common_<name>`
  subprocess. Listener/API integrations: thin listener wraps `MAIN_<Name>` (Passthrough-Start).
- `/migration-plan` fills `MigrationPlan/coverage.json` and
  `python scripts/coverage_verifier.py check --flow-name <name>` must PASS before `APPROVE PLAN`;
  after approval `/migrate` only reports coverage.

## Mapping rule: one Map per input message

Where several field transformations (some via external lookups/calls) act on one input message,
design **one Boomi Map** with the external calls inside it per field; fall back to separate maps
only when a call changes the document structure, and record why.

## Error handling and auditing on every process

Every process gets the production pattern in `.github/boomi-production-standards.md`:
- a process-wide Try/Catch;
- `MAIN_` audits START / END / ERROR (metadata only) and calls the ERROR HANDLER on the catch
  path, using the common handlers from `handlers.json` (Process Route) or `[PLACEHOLDER]`
  Notify slots when the project has none;
- `Common_` re-throws to its caller;
- `LISTENER_` returns a mapped error response.

`process_quality.py` enforces this before push.

## Missing values → placeholders; missing logic → placeholder process or BLOCKER (no skeletons)

- **Placeholder** (built, tracked via `scripts/placeholder_registry.py`): credentials, endpoints and environment values the TDD leaves out.
- **Missing logic** (gap reported for the architect): an ambiguous step, a missing trigger, a system or data contract not specified, mapping rules missing, an undefined common subprocess.
  `build_readiness.py` classifies them. `/migration-plan` lists them; `MODIFY PLAN` supplies the information.
  Each is built as a `PLACEHOLDER_<Subject>_<gap id>` **placeholder process** with a note in the
  missing step's place, and the rest of the integration is built (C22). The integration is not
  built only when most of its logic is unknown (above C22, default 50%) or there is nothing to
  put a placeholder in. A gap about a well-known application (Salesforce, SAP, ServiceNow, ...)
  is first looked up in the official vendor and Boomi documentation in `/analyze`.
  Nothing is ever generated as a skeleton, dummy process or stub. Never guess, never fabricate.
